"""Read archived routes against the public HTTP service in memory on the private release.
No public socket, editor login, external scripts, mail, or outbound requests.
"""

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "tests/dev"), str(BASE / "tools/transfer")]
from reader_check import Markup
from reader_http_check import render, verify
from target import Target

ORIGIN = "https://econmingle.com"


def main():
    assert __debug__ and len(sys.argv) == 1
    target = Target("vultr")
    line = target.sql("""BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
        SELECT json_build_array(p.id,p.path,m.path,r.path,t.slug, to_char(p.published_at AT TIME ZONE 'Asia/Seoul','YYYY/MM/DD')) FROM published p
        JOIN media m ON m.id=(p.doc->>'featured')::bigint
        JOIN public_index i ON (p.id,p.live)=(i.id,i.live)
        JOIN reader_authors r ON r.byline=i.byline
        CROSS JOIN LATERAL (SELECT slug FROM reader_tags WHERE lower(name)=ANY(i.tags)
           ORDER BY slug LIMIT 1) t
        WHERE m.wp_source AND EXISTS(SELECT 1 FROM jsonb_array_elements(p.doc->'blocks') AS b
          WHERE b->>'kind'='paragraph' AND length(trim(b->>'html'))>0)
        ORDER BY p.published_at DESC,p.id DESC LIMIT 1; COMMIT;""")
    ident, path, asset, profile, tag, day = json.loads(line)
    verify(target, path, asset, archived=True)
    cases = [
        ("/about/", True),
        ("/contact/", True),
        ("/privacy/", True),
        ("/terms/", True),
        ("/youthpolicy/", True),
        ("/editorial-guidelines/", True),
        (profile, True),
        ("/category/car/", False),
        ("/page/2/", False),
        ("/tag/" + tag + "/", False),
        ("/" + day + "/", False),
    ]
    inputs = [dict(path=p + suffix) for p, _ in cases for suffix in ("", "?amp=1")]
    rows = render(target, inputs)
    for n, entry in enumerate(rows):
        p, index = cases[n // 2]
        assert entry["status"] == 200 and "x-robots-tag" not in entry["headers"]
        html = entry["text"]
        assert ("<html amp" in html) == bool(n % 2)
        assert 'class="private"' not in html and 'href="/desk' not in html
        page = Markup(html)
        directives = page.one("meta", name="robots")["content"]
        assert ("noindex" not in directives) == index
        if index or n % 2:
            assert page.one("link", rel="canonical")["href"] == ORIGIN + p
        else:
            assert not page.all("link", rel="canonical")
    old = [f"/?p={ident}", f"/index.php?p={ident}", path.rstrip("/"), path + "amp/"]
    data = render(
        target,
        [dict(path=key) for key in old]
        + [dict(path="/?p=" + str(k)) for k in (9031, 7237, 10121, 10496)],
    )
    for i, item in enumerate(data[:4]):
        assert item["status"] == 301 and item["headers"]["location"] == path + (
            "?amp=1" if i == 3 else ""
        )
    assert all(r["status"] == 410 and "location" not in r["headers"] for r in data[4:])
    print(
        "Public author, 6 pages, category, tag, date, pagination, AMP, canonical, redirects and protected 410 status OK"
    )


if __name__ == "__main__":
    main()
