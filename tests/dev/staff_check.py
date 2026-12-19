"""Exercise staff lockdown last, on the isolated test project only."""

import os
import sys
from pathlib import Path

from http_check import check

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from target import Target, TransferError

LOCAL = {"Host": "localhost:4281", "Origin": "http://localhost:4281", "X-Econ-Editor": "1"}


def run():
    assert __debug__ and os.environ.get("ECON_INTEGRATION_TEST") == "disposable"
    assert os.environ["ECON_LOOP_PORT"] == "4281"
    target = Target("disposable")
    profile = check("GET", "/api/session")
    assert profile["mode"] == "tunnel" and profile["canPublish"]
    assert (
        target.sql(
            "UPDATE staff_control SET origin='http://localhost:4281' WHERE singleton AND origin IS NULL RETURNING 1"
        )
        == "1"
    )
    for route in [
        "/api/session",
        "/api/comments",
        "/api/inquiries",
        "/api/inquiries/1",
        "/api/review",
        "/api/automation",
        "/api/delivery",
        "/api/distribution",
        "/api/operations",
        "/api/redirects",
        "/api/automation/1",
        "/api/articles",
        "/api/articles/21",
        "/api/articles/21/versions",
        "/api/articles/21/versions/1",
        "/api/media",
        "/api/media/1",
        "/preview/21/",
        "/preview/21/?amp=1",
    ]:
        for headers in (LOCAL, dict(LOCAL, Cookie="__Host-econ4281=bad")):
            check("GET", route, status=401, headers=headers)
    for path in ["/api/redirects","/api/operations","/api/delivery/1","/api/distribution/1","/api/articles", "/api/articles/settle", "/api/review/1", "/api/automation/1", "/api/inquiries/export", "/api/inquiries/1", "/api/comments/1", "/api/media", "/api/search-preview"]:
        check("POST", path, {}, 401, headers=LOCAL)
    check("PUT", "/api/media/1", {}, 401, headers=LOCAL)
    check("GET", "/desk", status=303, headers=LOCAL)
    check("GET", "/desk/new", status=303, headers=LOCAL)
    for page in ["delivery","distribution","operations","redirects"]:
        check("GET", "/desk/"+page,status=303,headers=LOCAL)
    check("GET", "/desk/sign-in", headers=LOCAL)
    check("GET", "/api/articles", status=401)
    check("GET", "/health")
    check(
        "POST",
        "/api/session/start",
        {"login": "guest"},
        403,
        headers={**LOCAL, "Origin": "http://localhost:4280"},
    )
    check("POST", "/api/session/start", {"login": "guest"}, 401, headers=LOCAL)
    check("POST", "/api/session/finish", {"ticket": "none", "credential": {}}, 401, headers=LOCAL)
    for sql in [
        "UPDATE staff_control SET origin=NULL",
        "SET ROLE newsroom; UPDATE staff_control SET origin=NULL",
        "SET ROLE newsroom; INSERT INTO staff_accounts(login,byline,role) VALUES('guest','test','admin')",
        "SET ROLE newsroom; DELETE FROM staff_audit",
        "SET ROLE newsroom; SELECT * FROM staff_invites",
        "SET ROLE newsroom; UPDATE staff_keys SET passkey='{}'",
        "SET ROLE newsroom; SELECT * FROM staff_new_invite('guest')",
    ]:
        try:
            target.sql(sql)
        except TransferError:
            pass
        else:
            raise AssertionError("Unprivileged management operation succeeded")
    assert target.sql("SELECT origin FROM staff_control") == "http://localhost:4281"
    print("Passkey mode, origin checks, anonymous requests and database privileges OK")


if __name__ == "__main__":
    run()
