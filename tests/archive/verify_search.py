"""Check literal search, ordering and pagination on a private migrated archive."""

import json
import re
import sys
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from statistics import median
from time import perf_counter
from unicodedata import normalize
from urllib.parse import urlencode

from verify_lists import BASE, CARDS, HEAD, page_url

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/transfer"))
from target import Target

# Synthetic terms only. No visitor logs or access to a public address.
QUERIES = [
    "차",
    "세",
    "집",
    "전",
    "론",
    "현대",
    "경제",
    "금리",
    "주식",
    "시장",
    "청년",
    "산업",
    "한국",
    "자동차",
    "부동산",
    "서울 아파트",
    "ev",
    "EV",
    "5",
    "20",
    "10",
    "K",
    "A",
    "%",
    "_",
    "\\",
    "1%",
    "🚙",
    "증권사",
    "없는표현XYZ",
    normalize("NFD", "금리"),
    normalize("NFD", "차"),
]


def references(target):
    # Use a direct substring comparison, independent of the GIN operators
    # and the web code's wildcard escaping. The expected set is the live set.
    queries = [dict(i=i, word=q, section=s) for i, (q, s) in enumerate(cases())]
    packed = json.dumps(queries, ensure_ascii=False).encode("utf-8").hex()
    lines = target.sql(f"""
      BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
      SET LOCAL statement_timeout='90s';
      SELECT epoch FROM reader_freshness;
      WITH terms AS (
          SELECT * FROM jsonb_to_recordset(convert_from(decode('{packed}','hex'),'UTF8')::jsonb)
          AS words(i int,word text,section text)
      )
      SELECT json_build_array(t.i, ARRAY(
        SELECT id FROM reader_index r
         WHERE r.published_at<=statement_timestamp() AND (t.section='' OR t.section=ANY(r.categories))
          AND strpos(r.searchable,lower(normalize(t.word,NFC)))>0
         ORDER BY r.published_at DESC,r.id DESC))
        FROM terms t ORDER BY t.i;
      COMMIT;
    """).splitlines()
    assert len(lines) == 1 + len(queries)
    return lines[0], dict(json.loads(s) for s in lines[1:])


def cases():
    yield from ((q, "") for q in QUERIES)
    yield from ((q, "car") for q in ["차", "EV", "전기", "20", "중고차"])


def search_path(q, section, page):
    base = "/category/" + section + "/" if section else "/"
    return page_url(base, page) + "?" + urlencode({"s": q})


def verify_page(path, items, page, amp, status, body):
    expected = items[(page - 1) * 10 : page * 10]
    assert status == (200 if expected else 404), ("status", status)
    if not expected:
        assert b'rel="canonical"' not in body
        return
    head, closed, _ = body.partition(b"</head>")
    assert closed and b"<head>" in head and (b"<html amp" in head) == amp
    tags = re.findall(rb'<meta name="robots" content="([^"]*)">', head)
    assert len(tags) == 1
    directives = {item.strip().lower() for item in tags[0].split(b",")}
    assert b"noindex" in directives and b"index" not in directives
    ids = [int(i) for _, i in CARDS.findall(body)]
    assert ids == expected, "order"
    links = dict(HEAD.findall(head))
    assert len(links) == len(HEAD.findall(head))
    if amp:
        assert links.get(b"canonical") == (BASE + path).encode() and b"amphtml" not in links
    else:
        assert (
            links.get(b"amphtml") == (BASE + path + "&amp;amp=1").encode() and b"canonical" not in links
        )
    assert (b"next" in links) == (len(items) > page * 10)
    assert (b"prev" in links) == (page > 1)


def test(client, q, section, items, page, amp):
    path = search_path(q, section, page)
    start = perf_counter()
    client.request("GET", path + ("&amp=1" if amp else ""))
    reply = client.getresponse()
    body = reply.read(2_000_001)
    elapsed = (perf_counter() - start) * 1000
    assert len(body) <= 2_000_000
    assert "no-store" in reply.getheader("cache-control", "") and "noindex" in reply.getheader(
        "x-robots-tag", ""
    )
    verify_page(path, items, page, amp, reply.status, body)
    return elapsed


def main():
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in ("4280", "4281"):
        raise SystemExit("Pass 4280 for the tunnel or 4281 for a disposable archive")
    port = int(sys.argv[1])
    target = Target("vultr" if port == 4280 else "disposable")
    epoch, rows = references(target)
    assert any(len(items) > 10 for items in rows.values()) and any(not items for items in rows.values())
    times = []
    with closing(HTTPConnection("127.0.0.1", port, timeout=20)) as client:
        for n, (q, section) in enumerate(cases()):
            items = rows[n]
            for page in sorted({1, max(1, (len(items) + 9) // 10)}):
                for amp in (False, True):
                    try:
                        times.append(test(client, q, section, items, page, amp))
                    except Exception as exc:
                        raise RuntimeError(
                            f"Search mismatch in synthetic case {n}, page {page}, AMP {amp}"
                        ) from exc
    assert target.sql("SELECT epoch FROM reader_freshness") == epoch, "site changed during test"
    print(
        len(rows),
        "terms/sections,",
        len(times),
        "private responses, literal order, pagination and noindex OK",
        "ms median",
        round(median(times), 2),
        "max",
        round(max(times), 2),
    )


if __name__ == "__main__":
    main()
