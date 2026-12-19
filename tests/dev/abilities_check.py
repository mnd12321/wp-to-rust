"""Machine tool contracts on synthetic accounts. This never receives a real service key."""

import hashlib
import json
import os
import secrets
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from http_check import check

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from target import Target, TransferError

READ = "/wp-json/wp-abilities/v1/"
MCP = "/wp-json/mcp/mcp-adapter-default-server"


def uid():
    return str(uuid.uuid4())


def digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def call(key, path, body=None, status=200, headers=None):
    h = {"Host": "localhost:4281", "Authorization": "Bearer " + key, **(headers or {})}
    return check("GET" if body is None else "POST", path, body, status, h)


def run(key, name, data, status=200, job=None, version=None):
    path = READ + "mcp/" + name + "/run"
    if name in ["create-post", "update-post"]:
        h = {"X-Econ-Job": job} if job else {}
        if version is not None:
            h["X-Econ-Base"] = str(version)
        return call(key, path, dict(input=data), status, h)
    return call(key, path + "?input=" + quote(json.dumps(data)), None, status)


def account(t, role, write=False, release=False, all_posts=False, stocks=False):
    assert role in ["editor", "author", "contributor"]
    key = secrets.token_hex(32)
    owner = uid()
    t.sql(f"""BEGIN; INSERT INTO staff_accounts(id,login,byline,role) VALUES('{owner}','sim{owner[:14]}','시험{owner[:8]}','{role}');
     INSERT INTO ability_keys(digest,account,epoch,can_write,can_publish,all_posts,stocks,expires)
     VALUES('{digest(key)}','{owner}',1,{write},{release},{all_posts},{stocks},now()+interval '1 hour');COMMIT;""")
    return key, owner


def stocks(t, normal):
    from urllib.parse import urlencode

    base = "/wp-json/related-stocks/v1/"
    s, _ = account(t, "author", True, True, False, True)
    e, _ = account(t, "editor", True, True, True, True)
    hidden, _ = account(t, "author", True, False, False, True)
    call(normal, base + "themes", status=403)
    call(s, base + "lookup", status=400)
    call(s, base + "lookup?theme_key=a&alias=a", status=400)
    call(s, base + "themes?per_page=101", status=400)
    token = uid()[:8]
    code = f"{secrets.randbelow(1000000):06}"
    theme = "이차전지 " + token
    alias = "시장 " + token
    original = dict(
        title="테마 " + token,
        content='<p>관련 기업</p><p>[tradingview_chart symbol="KRX:'
        + code
        + '" name="종목 테스트"]</p>',
        status="publish",
        meta={
            "_related_stocks_theme_key": "  이차전지   " + token.upper() + " ",
            "_related_stocks_theme_aliases": [alias, alias.upper()],
            "_related_stocks_content_type": "theme",
            "_related_stocks_version": "2",
            "_related_stocks_stock_code": "KRX:" + code,
            "_related_stocks_run_id": token,
        },
    )
    run(normal, "create-post", original, 403, uid())
    assert (
        run(
            s,
            "create-post",
            dict(original, meta={"_related_stocks_theme_aliases": ["별칭"]}),
            400,
            uid(),
        )["error"]
        == "theme_identity_required"
    )
    created = run(s, "create-post", original, 200, uid())
    ident = created["id"]
    info = run(s, "get-post", {"id": ident})
    assert info["meta"]["_related_stocks_theme_aliases"] == [alias]
    assert (
        "TradingView" in info["content"]
        and "[tradingview_chart" not in info["content"]
        and "<script" not in info["content"]
    )
    for name, term in [
        ("alias", alias.upper()),
        ("theme_key", theme),
        ("stock_code", code),
        ("run_id", token),
    ]:
        q = base + "lookup?" + urlencode({name: term})
        assert call(e, q)["posts"][0]["id"] == ident
        assert call(hidden, q)["posts"] == []
    assert call(hidden, base + "themes")["total"] == 0
    assert call(s, base + "themes?page=1&per_page=1")["themes"] == [
        dict(post_id=ident, theme_key=theme, aliases=[alias])
    ]
    before = t.sql("SELECT count(*) FROM articles")
    for meta, err in [
        ({"theme_key": theme}, "theme_key_conflict"),
        ({"theme_key": alias}, "theme_alias_collision"),
        ({"theme_key": "두번째 " + token, "theme_aliases": [theme]}, "theme_alias_collision"),
        ({"stock_code": code}, "stock_code_conflict"),
    ]:
        patch = {"_related_stocks_" + key: v for key, v in meta.items()}
        alt = dict(original, meta=patch)
        assert run(e, "create-post", alt, 409, uid())["error"] == err
    assert t.sql("SELECT count(*) FROM articles") == before
    change = dict(id=ident, meta={"_related_stocks_theme_key": "다음 " + token})
    run(s, "update-post", change, 200, uid(), 1)
    assert run(s, "get-post", {"id": ident})["meta"]["_related_stocks_stock_code"] == code
    # The current public theme remains reserved until a new publication.
    contender = dict(
        title="두 번째 주제", content="<p>새 글</p>", meta={"_related_stocks_theme_key": theme}
    )
    run(e, "create-post", contender, 409, uid())
    run(s, "update-post", dict(id=ident, status="publish"), 200, uid(), 2)

    def race(_):
        return run(e, "create-post", contender, (200, 409), uid())

    with ThreadPoolExecutor(4) as pool:
        attempts = list(pool.map(race, range(4)))
    assert sum(1 for r in attempts if "id" in r) == 1
    assert sum(r.get("error") == "theme_key_conflict" for r in attempts) == 3
    assert int(t.sql("SELECT count(*) FROM articles")) == int(before) + 1
    print(
        "Scoped stock lookup, historical claims, chart credit and concurrent transactional conflicts OK"
    )


def main():
    assert __debug__ and os.environ.get("ECON_LOOP_PORT") == "4281"
    t = Target("disposable")
    assert t.sql("SELECT origin FROM staff_control") == "http://localhost:4281"
    call("1" * 64, READ + "abilities", status=401)
    t.sql(
        "INSERT INTO automation_terms(id,kind,name,slug) VALUES (314,'category','경제','economy') ON CONFLICT DO NOTHING"
    )
    writer, owner = account(t, "author", True)
    other, _ = account(t, "author", True, False, True)
    read, _ = account(t, "editor", False, False, True)
    editor, _ = account(t, "editor", True, True, True)
    helper, _ = account(t, "contributor", True)
    assert len(call(read, READ + "abilities")) == 4
    assert len(call(writer, READ + "abilities")) == 6
    call(writer, READ + "abilities", status=403, headers={"Host": "127.0.0.1:4281"})
    for k, v in [
        ("Origin", "http://localhost:4281"),
        ("Cookie", "x=1"),
        ("X-Econ-Editor", "1"),
        ("Sec-Fetch-Site", "same-origin"),
    ]:
        call(writer, READ + "abilities", status=403, headers={k: v})
    call(writer, "/api/articles", status=403)
    call(writer, "/wp-json/wp/v2/tags", {"name": "시험"}, 401)
    cats = run(writer, "list-categories", {})["categories"]
    assert any(r["id"] == 314 and r["slug"] == "economy" and r["parent"] == 0 for r in cats)
    name = "연결시험" + uid()[:9]
    entry = dict(
        title=name,
        content="<p>첫 문단입니다.</p>",
        excerpt="기사 요약",
        categories=[314],
        tags=["주식", "기술"],
        meta={"rank_math_description": "검색 설명"},
    )
    task = uid()
    run(read, "create-post", entry, 403, task)
    run(helper, "create-post", dict(entry, status="publish"), 403, task)
    run(writer, "create-post", entry, 400)
    run(writer, "create-post", dict(entry, status="publish"), 403, task)
    with ThreadPoolExecutor(5) as pool:
        rows = list(pool.map(lambda _: run(writer, "create-post", entry, 200, task), range(5)))
    assert all(x == rows[0] for x in rows)
    row = rows[0]
    ident = int(row["id"])
    assert row["status"] == "draft" and row["version"] == 1
    assert t.sql(f"SELECT count(*) FROM versions WHERE article_id={ident}") == "1"
    run(writer, "create-post", dict(entry, title="충돌"), 409, task)
    run(other, "create-post", entry, 409, task)
    run(other, "get-post", dict(id=ident), 404)
    assert run(other, "search-posts", dict(query=name))["total"] == 0
    assert run(writer, "list-posts", dict(status="draft", category=314, search=name))["total"] == 1
    assert run(writer, "list-posts", dict(search=name))["total"] == 0
    info = run(writer, "get-post", dict(id=ident))
    assert (
        "첫 문단" in info["content"] and info["tags"] == entry["tags"] and info["categories"] == ["경제"]
    )
    assert info["meta"]["rank_math_description"] == "검색 설명"
    assert run(read, "search-posts", dict(query=name))["total"] == 1
    run(other, "update-post", dict(id=ident, title=name), 404, uid(), 1)
    run(writer, "update-post", dict(id=ident, title=name), 400, uid())
    run(writer, "list-posts", dict(per_page=1000), 400)
    run(writer, "list-posts", dict(orderby="invalid"), 400)
    run(writer, "get-post", dict(id=ident, extra=1), 400)
    task2 = uid()
    change = dict(id=ident, title=name + " 수정")
    done = run(writer, "update-post", change, 200, task2, 1)
    assert done["version"] == 2
    assert done == run(writer, "update-post", change, 200, task2, 1)
    run(writer, "update-post", change, 409, uid(), 1)
    run(editor, "update-post", dict(id=ident, status="publish"), 409, uid(), 1)
    publish = run(editor, "update-post", dict(id=ident, status="publish"), 200, uid(), 2)
    assert publish["status"] == "publish" and publish["version"] == 3
    assert run(writer, "list-posts", dict(search=name))["total"] == 1
    assert (
        t.sql(f"SELECT count(*) FROM delivery_changes WHERE subject={ident} AND cause='published'")
        == "1"
    )
    assert t.sql(f"SELECT count(*) FROM version_actors WHERE article_id={ident}") == "3"

    assert (
        next(c for c in run(other, "list-categories", {})["categories"] if c["id"] == 314)["count"] == 0
    )
    assert (
        next(c for c in run(writer, "list-categories", {})["categories"] if c["id"] == 314)["count"] == 1
    )
    # The key has write access, but cannot publish a change to an existing story.
    private = run(writer, "update-post", dict(id=ident, title="비공개 수정"), 200, uid(), 3)
    assert private["version"] == 4 and private["live_version"] == 3
    run(writer, "update-post", dict(id=ident, status="publish"), 403, uid(), 4)
    run(writer, "update-post", dict(id=ident, status="future"), 400, uid(), 4)
    assert t.sql(f"SELECT live||':'||head FROM articles WHERE id={ident}") == "3:4"

    def simultaneous(i):
        return run(writer, "update-post", dict(id=ident, title=f"동시 편집 {i}"), (200, 409), uid(), 4)

    with ThreadPoolExecutor(2) as pool:
        changed = list(pool.map(simultaneous, range(2)))
    assert sorted(item.get("version", 0) for item in changed) == [0, 5]
    assert t.sql(f"SELECT live||':'||head FROM articles WHERE id={ident}") == "3:5"

    def rpc(method, data=None, i=123, key=writer):
        payload = {"jsonrpc": "2.0", "method": method, "params": data or {}}
        if i is not None:
            payload["id"] = i
        return call(
            key,
            MCP,
            payload,
            200 if i is not None else 202,
            {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"},
        )

    assert (
        rpc(
            "initialize",
            dict(
                protocolVersion="2025-11-25",
                capabilities={},
                clientInfo={"name": "test", "version": "1"},
            ),
        )["result"]["protocolVersion"]
        == "2025-11-25"
    )
    assert rpc("notifications/initialized", i=None) == b""
    assert len(rpc("tools/list")["result"]["tools"]) == 6
    assert len(rpc("tools/list", key=read)["result"]["tools"]) == 4
    out = rpc("tools/call", dict(name="mcp-get-post", arguments={"id": ident}))["result"]
    assert not out["isError"] and out["structuredContent"]["id"] == ident
    mcpdata = dict(entry, request_id=uid())
    msg = dict(name="mcp-create-post", arguments=mcpdata)
    a = rpc("tools/call", msg)["result"]
    assert a == rpc("tools/call", msg, i="retry")["result"] and not a["isError"]
    assert rpc("tools/call", msg, key=read)["result"]["isError"] is True
    assert "error" in rpc("tools/call", {"name": "unknown", "arguments": {}})
    assert "error" in rpc("unknown")
    # No mutation via notification, mismatched versions or a client-supplied HTML field.
    run(writer, "update-post", dict(id=ident, content='<script src="/test"></script>'), 400, uid(), 5)
    run(writer, "update-post", dict(id=ident, author="다른 이름"), 400, uid(), 5)
    run(writer, "update-post", dict(id=ident, title="첫 버전"), 409, uid(), 1)
    rpc_change = dict(
        name="mcp-update-post", arguments=dict(id=ident, title="같은 요청", version=5, request_id=uid())
    )
    call(
        writer,
        MCP,
        dict(jsonrpc="2.0", method="tools/call", params=rpc_change),
        400,
        {"Accept": "application/json, text/event-stream"},
    )
    assert t.sql(f"SELECT head FROM articles WHERE id={ident}") == "5"
    changed = rpc("tools/call", rpc_change)["result"]
    assert not changed["isError"] and changed["structuredContent"]["version"] == 6
    assert t.sql(f"SELECT live FROM articles WHERE id={ident}") == "3"
    assert rpc("tools/call", rpc_change)["result"] == changed
    call(writer, MCP, status=405)
    stocks(t, writer)
    t.sql(f"UPDATE staff_accounts SET own_only=true WHERE id='{owner}'")
    call(writer, READ + "abilities", status=401)
    run(writer, "create-post", entry, 401, task)
    call(
        writer,
        MCP,
        {"jsonrpc": "2.0", "id": 15, "method": "tools/call", "params": msg},
        401,
        {"Accept": "application/json, text/event-stream"},
    )
    t.sql(f"UPDATE ability_keys SET disabled=true WHERE digest='{digest(other)}'")
    call(other, READ + "abilities", status=401)
    t.sql(f"UPDATE ability_keys SET expires=now()-interval '1 hour' WHERE digest='{digest(read)}'")
    call(read, READ + "abilities", status=401)
    try:
        t.sql("SET ROLE newsroom; SELECT * FROM ability_keys")
    except TransferError:
        pass
    else:
        raise AssertionError("credential registry exposed")
    print(
        "Six authenticated abilities, REST and MCP, scoped writes, replay, revision conflicts and revocation OK"
    )


if __name__ == "__main__":
    main()
