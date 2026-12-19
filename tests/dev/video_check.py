"""Prove private revision visibility without playing external videos or reading publisher data."""

import copy
import sys
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as XML

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from http_check import check
from ingest import apply
from reader_check import Markup
from sitemap_check import ORIGIN, Target, addresses
from target import TransferError

MAP = "/video-sitemap.xml"
FILE = "/wp-content/uploads/2025/02/sample-video.mp4"


def items():
    return XML.fromstring(check("GET", MAP)).findall("{*}url")


def main():
    target = Target("disposable")
    assert len(items()) == 0 and ORIGIN + MAP not in dict(addresses("/sitemap_index.xml"))
    path, poster = target.sql(
        "SELECT path,path_hash FROM wp_image_routes WHERE action='keep' ORDER BY path LIMIT 1"
    ).split("|")
    target.sql("""
      BEGIN;
      INSERT INTO articles(id,live_path,published_at) VALUES (88050,'/car/sample-video/',now()-interval '1 year');
      INSERT INTO versions(article_id,rev,doc,action) VALUES
       (88050,1,jsonb_build_object('title','시험 동영상','focus','시승,승용차','category','car','slug','sample-video','author','취재팀',
         'blocks',jsonb_build_array(jsonb_build_object('kind','legacy','sourceKey',repeat('f',64)))),'import'),
       (88050,2,jsonb_build_object('title','시험 수정','category','car','slug','sample-video','author','취재팀',
        'blocks',jsonb_build_array(jsonb_build_object('kind','paragraph','html','시험'))),'save');
      INSERT INTO paths(path,article_id,active) VALUES('/car/sample-video/',88050,true);
      INSERT INTO wp_imports(article_id,guid,source_digest) VALUES(88050,'test-video',repeat('a',64));
      INSERT INTO wp_blocks(article_id,token,source,projection)
       SELECT article_id,repeat('f',64),'<!-- wp:video {} --><video src="https://econmingle.com/wp-content/uploads/2025/02/sample-video.mp4"></video>',doc->'blocks'->0
       FROM versions WHERE article_id=88050 AND rev=1;
      UPDATE articles SET head=2,live=1 WHERE id=88050;
      COMMIT;
    """)
    content = b"\0\0\0\x14ftypisom\0\0\0\0isom"
    key = sha256(content).hexdigest()
    with target.stream() as out:
        out.write(f"write {key}-wp {key} {len(content)}\n".encode())
        out.write(content + b"end\n")
    raw = f'<!-- wp:video {{}} --><video src="{ORIGIN}{FILE}"></video>'
    data = {
        "file": {"path": FILE, "sha": key, "bytes": len(content)},
        "videos": [
            {
                "id": 88050,
                "path": "/car/sample-video/",
                "token": "f" * 64,
                "source": sha256(raw.encode()).hexdigest(),
                "poster": poster,
                "file": FILE,
                "info": {
                    "title": "설명 <문자> & 인용",
                    "description": "테스트용",
                    "poster": path,
                    "link": ORIGIN + FILE,
                    "caption": "출처",
                    "width": 640,
                    "height": 360,
                    "date": None,
                    "duration": 90,
                    "author": "취재팀",
                    "profile": ORIGIN + "/author/example/",
                    "tags": ["자동차", "뉴스"],
                },
            }
        ],
    }
    wrong = copy.deepcopy(data)
    wrong["videos"][0]["source"] = "0" * 64
    try:
        apply(target, "videos.sql", [wrong])
    except TransferError:
        pass
    else:
        raise AssertionError("unverified block was accepted")
    check("GET", FILE, status=404)
    assert apply(target, "videos.sql", [data]) == 1
    assert apply(target, "videos.sql", [data]) == 0
    assert ORIGIN + MAP in dict(addresses("/sitemap_index.xml"))
    (item,) = items()
    assert item.findtext("{*}video/{*}title") == "설명 <문자> & 인용"
    assert item.findtext("{*}video/{*}content_loc") == ORIGIN + FILE
    assert check("GET", FILE) == content
    assert b"<video controls" in check("GET", "/car/sample-video/")
    assert b"amp-video" in check("GET", "/car/sample-video/?amp=1")
    proof = {k: data["videos"][0][k] for k in ("id", "path", "token", "source")}
    proof.update(article=21, clip=22, hasKeywords=False)
    assert apply(target, "video_schema.sql", [proof]) == 1
    assert apply(target, "video_schema.sql", [proof]) == 0
    assert apply(target, "videos.sql", [data]) == 0
    for bad in [
        dict(clip=21),
        dict(clip=23),
        dict(article=24),
        dict(hasKeywords=True),
        dict(source="0" * 64),
        dict(path="/car/other/"),
        dict(token="0" * 64),
    ]:
        try:
            apply(target, "video_schema.sql", [{**proof, **bad}])
        except TransferError:
            pass
        else:
            raise AssertionError("Conflicting publication identity")
    route = "/car/sample-video/"
    for suffix in ("", "?amp=1"):
        page = Markup(check("GET", route + suffix).decode())
        (story,) = [n for n in page.structured if n["@type"] == "NewsArticle"]
        (clip,) = [n for n in page.structured if n["@type"] == "VideoObject"]
        assert story["@id"] == ORIGIN + route + "#schema-21"
        assert clip["@id"] == ORIGIN + route + "#schema-22"
        assert clip["isPartOf"]["@id"] == story["@id"]
        assert "keywords" not in story and page.one("meta", name="keywords")["content"] == "시승,승용차"
    target.sql("""
     BEGIN;
     INSERT INTO versions(article_id,rev,doc,action) SELECT article_id,3,doc||'{"focus":"추가"}'::jsonb,'save'
     FROM versions WHERE article_id=88050 AND rev=1;
     UPDATE articles SET head=3,live=3 WHERE id=88050;
     COMMIT;
    """)
    page = Markup(check("GET", route).decode())
    assert page.structured[0]["keywords"] == "추가"
    assert page.structured[0]["@id"] == ORIGIN + route + "#schema-21"
    target.sql("UPDATE articles SET head=2,live=1 WHERE id=88050")

    assert b"<video controls" not in check("GET", "/preview/88050")
    for change in ("live=2", "live=NULL", "in_trash=true"):
        target.sql(f"UPDATE articles SET {change} WHERE id=88050")
        assert len(items()) == 0 and ORIGIN + MAP not in dict(addresses("/sitemap_index.xml"))
    print("Video block proof, media identity, public/draft/removed and sitemap visibility OK")


if __name__ == "__main__":
    main()
