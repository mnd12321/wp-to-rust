"""Hold the last INSERT in a throwaway DB to exercise both request orders."""

import os
import select
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from time import monotonic

from http_check import check, req

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from target import Target

WRITE = "/api/articles"
RESOLVE = WRITE + "/settle"


@contextmanager
def pending_insert(target):
    command = target.command(["site/ops/psql.sh", "-qAt"])
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as db:
        try:
            db.stdin.write(
                "BEGIN; SET LOCAL idle_in_transaction_session_timeout='12s'; "
                "LOCK TABLE requests IN SHARE MODE; SELECT 1;\n"
            )
            db.stdin.flush()
            assert select.select([db.stdout], [], [], 7)[0] and db.stdout.readline().strip() == "1"
            yield
        finally:
            db.communicate("ROLLBACK;\n", timeout=10)
            assert db.returncode == 0


def wait_for(target, pending, condition):
    end = monotonic() + 6
    while monotonic() < end:
        assert not pending.done(), "Command ended before reaching the expected database wait"
        if target.sql(f"SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted AND {condition})") == "t":
            return
    raise AssertionError("Expected database wait missing")


def run():
    if (
        not __debug__
        or os.environ.get("ECON_INTEGRATION_TEST") != "disposable"
        or os.environ.get("ECON_LOOP_PORT") != "4281"
    ):
        raise RuntimeError("Only disposable tests")
    target = Target("disposable")
    doc = dict(
        title="응답 복구 시험",
        author="편집국",
        slug="reply-check",
        category="economy",
        blocks=[{"kind": "paragraph", "html": "자동 저장 복구 시험입니다."}],
    )
    before = int(target.sql("SELECT count(*) FROM articles"))
    for write_first in (True, False):
        original = req(doc)
        check("POST", RESOLVE, original, 403, {})
        status = 200 if write_first else 409
        with ThreadPoolExecutor(2) as pool:
            with pending_insert(target):
                first = pool.submit(check, "POST", WRITE if write_first else RESOLVE, original)
                wait_for(target, first, "relation='requests'::regclass AND mode='RowExclusiveLock'")
                second = pool.submit(check, "POST", RESOLVE if write_first else WRITE, original, status)
                wait_for(target, second, "locktype='advisory'")
                assert not first.done()
            result = (second if write_first else first).result()
            written = (first if write_first else second).result()
        for _ in range(3):
            assert check("POST", RESOLVE, original) == result
        check("POST", RESOLVE, dict(original, doc=dict(doc, title="다른 입력")), 409)
        if write_first:
            assert result == {"state": "stored", "article": written, "savedVersion": 1}
            saved = written
        else:
            assert result["state"] == "cancelled" and result["retry"] != original["request"]
            check("POST", WRITE, original, 409)
            retry = dict(req(dict(doc, title="확인 후 저장")), request=result["retry"])
            with ThreadPoolExecutor(2) as pool:
                copies = list(pool.map(lambda _: check("POST", WRITE, retry), range(2)))
            assert copies[0] == copies[1]
            check("POST", WRITE, dict(retry, doc=doc), 409)
        before += 1
        assert int(target.sql("SELECT count(*) FROM articles")) == before
    print(
        "Simultaneous original/settlement in both orders, stable cancellation and repeated receipts OK"
    )

    publish = req(doc, "publish", saved)
    live = check("POST", WRITE, publish)
    hidden = check("POST", WRITE, req(doc, "unpublish", live))
    assert hidden["liveVersion"] is None
    check("GET", live["livePath"], status=404)
    proof = check("POST", RESOLVE, publish)
    assert proof == {"state": "stored", "article": hidden, "savedVersion": live["version"]}
    assert check("POST", WRITE, publish) == live
    assert check("GET", WRITE + "/" + str(saved["id"])) == hidden
    check("GET", live["livePath"], status=404)
    assert (
        target.sql(
            "SELECT count(*) FROM events WHERE action='published' AND article_id=" + str(saved["id"])
        )
        == "1"
    )
    never = req(doc, "publish", hidden)
    assert check("POST", RESOLVE, never)["state"] == "cancelled"
    check("POST", WRITE, never, 409)
    check("GET", live["livePath"], status=404)
    print("Withdrawn publication remains private, one publication event, late publish rejected OK")


if __name__ == "__main__":
    run()
