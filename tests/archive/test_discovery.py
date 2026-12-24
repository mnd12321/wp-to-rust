import hashlib
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as XML

from increment_output import page_set
from search import ORIGIN
from target import TransferError
from verify_sitemaps import compare_news


class Discovery(unittest.TestCase):
    @unittest.skipUnless(shutil.which("xsltproc"), "requires an offline XSLT processor")
    def test_readable_news_listing_and_same_host_navigation(self):
        sheet = Path(__file__).resolve().parents[2] / "site/src/sitemap.xsl"
        sm = "http://www.sitemaps.org/schemas/sitemap/0.9"
        news = "http://www.google.com/schemas/sitemap-news/0.9"
        stamp = "2026-01-01T00:00:00+00:00"

        def html(xml):
            return subprocess.check_output(
                ["xsltproc", "--nonet", "--nowrite", str(sheet), "-"], input=xml.encode()
            ).decode()

        index = html(f"""<sitemapindex xmlns="{sm}">
           <sitemap><loc>{ORIGIN}/news-sitemap.xml</loc></sitemap>
           <sitemap><loc>{ORIGIN}/news-sitemap2.xml</loc></sitemap>
           <sitemap><loc>{ORIGIN}/post-sitemap1.xml</loc><lastmod>{stamp}</lastmod></sitemap>
           </sitemapindex>""")
        self.assertEqual(index.count("최근 48시간"), 2)
        self.assertIn(f"<time>{stamp}</time>", index)
        self.assertIn('href="/news-sitemap2.xml"', index)
        self.assertNotIn(f'href="{ORIGIN}', index)
        self.assertNotIn("<time></time>", index)
        unsafe = html(f"""<urlset xmlns="{sm}"><url><loc>{ORIGIN}//example.org/</loc></url>
           <url><loc>https://example.org/</loc></url></urlset>""")
        self.assertNotIn('href="//', unsafe)
        self.assertNotIn('href="https:', unsafe)
        article = f"""<url><loc>{ORIGIN}/news/example/</loc>
           <news:news><news:title>기사 &amp; 사진</news:title>
           <news:publication_date>{stamp}</news:publication_date></news:news></url>"""
        for content in ("", article):
            page = html(f'<urlset xmlns="{sm}" xmlns:news="{news}">{content}</urlset>')
            self.assertIn("<h1>뉴스 사이트맵</h1>", page)
            self.assertIn("최근 48시간", page)
            if content:
                self.assertIn(f"<time>{stamp}</time>", page)
                self.assertIn('href="/news/example/"', page)
                self.assertIn("기사 &amp; 사진", page)
            else:
                self.assertIn("0개 주소", page)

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
