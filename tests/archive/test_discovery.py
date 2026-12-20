import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as XML

from increment_output import page_set
from search import ORIGIN
from target import TransferError
from verify_sitemaps import compare_news


class Discovery(unittest.TestCase):
    def test_only_news_after_the_rolling_cutoff(self):
        at = datetime(2026, 1, 2, tzinfo=timezone.utc)
        shifts = [
            timedelta(hours=-48),
            timedelta(hours=-48, microseconds=1),
            timedelta(hours=1),
            timedelta(),
            timedelta(),
        ]
        records = [
            dict(id=i, path=f"/news/{i}/", published=(at + shift).isoformat())
            for i, shift in enumerate(shifts)
        ]
        source = {r["id"]: f"제목 {r['id']}" for r in records}

        def node(i):
            return XML.fromstring(f"""<url><loc>{ORIGIN}{records[i]["path"]}</loc>
            <news><publication_date>{records[i]["published"]}</publication_date>
            <title>{source[i]}</title><publication><name>이콘밍글</name><language>ko</language></publication></news>
            </url>""")

        compare_news(records, source, list(map(node, [4, 3, 1])), at)
        for order in ([4, 3, 1, 0], [4, 3, 1, 2], [4, 3], [3, 4, 1], [4, 4, 1]):
            with self.assertRaises((AssertionError, ValueError)):
                compare_news(records, source, list(map(node, order)), at)

    def test_validators_reproduce_response_bytes(self):
        def check(mutate):
            def query(batch):
                out = []
                for q in batch:
                    text = q["path"]
                    sha = hashlib.sha256(text.encode()).hexdigest()
                    h = {"etag": 'W/"' + sha + '"', "cloudflare-cdn-cache-control": "no-store"}
                    reply = dict(
                        headers=h,
                        status=304 if "validator" in q else 200,
                        sha256=sha,
                        text="" if len(q) > 1 else text,
                        size=len(text.encode()),
                    )
                    mutate(q, reply)
                    out.append(reply)
                return out

            return page_set(query, ["/map.xml", "/feed/"])

        self.assertEqual(len(check(lambda *_: None)), 2)
        for change in [
            lambda q, r: r.update(text="changed"),
            lambda q, r: r.update(size=0),
            lambda q, r: r["headers"].update(age="1"),
            lambda q, r: r.update(status=200) if q.get("validator") else None,
            lambda q, r: r["headers"].update(etag="x") if q.get("head") else None,
        ]:
            with self.assertRaises(TransferError):
                check(change)
