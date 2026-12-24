"""Synthetic contact requests and local delivery failures. Never use an actual address."""

import os
import re
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from http_check import BASE, check

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/transfer"))
from target import Target

PUBLIC = "/api/reader/contact"
STAFF = "/api/inquiries"
ORIGIN = {"Origin": BASE, "X-Econ-Reader": "1"}


def send(body, status=202):
    reply = check("POST", PUBLIC, body, status, ORIGIN)
    if status == 202:
        assert reply == {"accepted": True, "sent": False, "rehearsal": True}
    return reply


def details(ident):
    return check("GET", f"{STAFF}/{ident}")


def mutate(row, action, status=200):
    return check("POST", f"{STAFF}/{row['id']}", dict(version=row["version"], action=action), status)


def wait_for_state(ident, state):
    end = time.monotonic() + 14
    while time.monotonic() < end:
        row = details(ident)
        if row["delivery"] == state:
            return row
        time.sleep(0.25)
    raise AssertionError("Timed out waiting for local delivery state " + state)


def main():
    assert os.environ["ECON_INTEGRATION_TEST"] == "disposable"
    t = Target("disposable")
    page = check("GET", "/contact/").decode()
    [policy] = re.findall('data-policy="([a-f0-9]{64})"', page)
    item = dict(
        request=str(uuid.uuid4()),
        form=3,
        policy=policy,
        website="",
        name="모의 독자",
        email="@".join(["review", "example.test"]),
        consent=True,
        message="정정 요청입니다.\n본문을 확인해 주세요.",
    )

    def new(**updates):
        return {**item, "request": str(uuid.uuid4()), **updates}

    check("POST", PUBLIC, item, 403, headers={})
    check("POST", STAFF + "/export", {}, 403, headers=ORIGIN)
    for invalid in [
        dict(name=" "),
        dict(form=4),
        dict(consent=False),
        dict(email="a"),
        dict(message=" "),
        dict(message="가" * 5001),
        dict(email="@".join(["demo", "example.org"])),
        dict(request="no"),
    ]:
        send({**item, **invalid}, 422)
    for extra in ["extra", "state", "delivery", "receipt", "unknown-field-marker"]:
        rejected = send(new(**{extra: "private-input-marker"}), 422)
        assert set(rejected) == {"error"}
        assert "private-input-marker" not in rejected["error"] and "unknown-field-marker" not in rejected["error"]
    send(new(policy="0" * 64), 409)
    assert check("GET", STAFF)["total"] == 0
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(send, [item] * 6))
    send(dict(item, message="변경"), 409)
    first = check("GET", STAFF)
    assert first["total"] == 1 and first["rehearsal"]
    [row] = first["items"]
    assert row["state"] == "pending" and "email" not in row and "message" not in row
    done = wait_for_state(row["id"], "captured")
    assert (
        done["email"] == item["email"]
        and done["message"] == item["message"]
        and done["policy"] == policy
    )
    assert done["attempts"] == 1 and len(done["history"]) >= 2
    mutate(done, "resolve")
    mutate(done, "spam", 409)
    assert check("GET", STAFF + "?state=resolved")["total"] == 1
    closed = details(row["id"])
    mutate(closed, "spam")
    mutate(details(row["id"]), "restore")
    assert details(row["id"])["state"] == "resolved"
    mutate(details(row["id"]), "reopen")
    assert details(row["id"])["state"] == "pending"
    assert t.sql("SELECT count(*) FROM inquiry_mailbox") == "1"
    check("GET", STAFF + "?state=bad", status=422)
    check("GET", STAFF + "/99999", status=404)
    send(new(website="trap"))
    spam = new(message="https://first.invalid/ https://second.invalid/ https://third.invalid/")
    send(spam)
    blocked = check("GET", STAFF + "?state=spam")
    assert blocked["total"] == 2 and all(x["delivery"] == "held" for x in blocked["items"])
    quarantine = blocked["items"][0]
    mutate(quarantine, "restore")
    assert wait_for_state(quarantine["id"], "captured")["attempts"] == 1
    exported = check("POST", STAFF + "/export", dict(state="pending", page=1))
    assert exported["total"] == len(exported["items"]) == 2
    assert all(x["state"] == "pending" and x["email"] == item["email"] for x in exported["items"])
    t.sql("""CREATE FUNCTION rehearsal_mail_unavailable() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN RAISE EXCEPTION 'offline test mailbox'; END $$;
        CREATE TRIGGER test_mail_unavailable BEFORE INSERT ON inquiry_mailbox
        FOR EACH ROW EXECUTE FUNCTION rehearsal_mail_unavailable();""")
    try:
        send(new(message="오류 시 접수 보존"))
        waiting = check("GET", STAFF)["items"][0]
        stalled = wait_for_state(waiting["id"], "retry")
        assert stalled["message"] == "오류 시 접수 보존" and stalled["attempts"] == 1
    finally:
        t.sql(
            "DROP TRIGGER test_mail_unavailable ON inquiry_mailbox; DROP FUNCTION rehearsal_mail_unavailable();"
        )
    mutate(stalled, "retry")
    delivered = wait_for_state(waiting["id"], "captured")
    assert delivered["attempts"] == 2 and delivered["state"] == "pending"
    mutate(delivered, "retry", 409)
    send(new(message="보호 한도 확인"))
    send(new(message="빈도 제한"), 429)
    send(item)
    assert t.sql("SELECT count(*) FROM inquiries") == "5"
    assert t.sql("SELECT count(*) FROM inquiry_mailbox WHERE inquiry_id=" + str(waiting["id"])) == "1"
    assert (
        t.sql(
            "SELECT has_table_privilege('newsroom','inquiries','DELETE') OR has_table_privilege('newsroom','inquiry_events','UPDATE')"
        )
        == "f"
    )
    print(
        "Contact consent, inbox, spam restore, duplicate prevention, throttling, local delivery fault and retry OK"
    )


if __name__ == "__main__":
    main()
