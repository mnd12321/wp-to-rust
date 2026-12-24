"""Run a fixed workload in a fresh, loopback-only project. No production URL or DB option."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "tools/transfer"))
from target import private_argv

# Take the same lock as the private installer. The temporary DB, sockets,
# photos and web process live under the ephemeral test project only.
SETUP = r"""
set -euo pipefail
umask 077
export ECON_TEST_RUN="$$" ECON_LOOP_PORT=4281 ECON_INTEGRATION_TEST=disposable
project="econmingle-check-$ECON_TEST_RUN"
[[ -z $(docker volume ls -q --filter "label=com.docker.compose.project=$project") ]] || exit 94
[[ -z $(docker ps -aq --filter "label=com.docker.compose.project=$project") ]] || exit 94
if curl --noproxy '*' -s --max-time 3 http://127.0.0.1:4281/health >/dev/null;then exit 95;fi
cleanup(){
  [[ $ECON_TEST_RUN == "$$" && $ECON_LOOP_PORT == 4281 ]] || exit 96
  site/ops/compose.sh down -v >/dev/null 2>&1
  rmdir ".local/dev/test-vault/$ECON_TEST_RUN" 2>/dev/null || :
}
trap cleanup EXIT
if ! site/ops/restart.sh </dev/null >/dev/null 2>&1;then echo "Temporary stack could not start";exit 98;fi
[[ $(site/ops/compose.sh port gateway 4280) == 127.0.0.1:4281 ]] || exit 97
"""
PRIVATE = r"""
exec 9>deploy.lock
flock -n 9 || exit 93
cd current
[[ $(pwd -P) == /opt/econ-rust/releases/* ]] || exit 92
release=$(docker run --rm --pull=never --network none --read-only --entrypoint /server \
 -v "$PWD/site/dist/bin/server:/server:ro" postgres:17-bookworm --build-id)
[[ $release == "$EXPECTED_BUILD" ]] || { echo "Unexpected build"; exit 90; }
echo "Tested release $release"
"""


def checked_command(command):
    # Always inspect this run's disposable containers before SETUP removes
    # them. Preserve a failed latency check even when no service restarted.
    return (
        "result=0\n"
        + command
        + r""" || result=$?
for service in site gateway db; do
 id=$(site/ops/compose.sh ps -q "$service")
 [[ -n "$id" && $(docker inspect --format '{{.State.Running}}/{{.State.OOMKilled}}/{{.RestartCount}}' "$id") = true/false/0 ]] || exit 99
done
echo "Three containers healthy, no OOM kills or restarts"
exit "$result"
"""
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("where", choices=["local", "vultr"])
    p.add_argument("profile", choices=["sample", "probe", "full"])
    args = p.parse_args()
    if os.environ.get("ECON_TEST_RUN") or (args.where == "local" and args.profile != "sample"):
        raise SystemExit("Use a free development project. Full run requires the private VM.")
    runner = SETUP + checked_command("python3 -IuB - " + args.profile)
    if args.where == "local":
        cmd = ["bash", "-c", runner]
    else:
        sys.path.insert(0, str(BASE / "infra/vultr"))
        from hashlib import sha256

        from deploy import package

        release = sha256(package(True)).hexdigest()
        cmd = private_argv("EXPECTED_BUILD=" + release + "\n" + PRIVATE + runner)
    script = (BASE / "tests/load/mixed.py").read_bytes()
    raise SystemExit(subprocess.run(cmd, input=script, cwd=BASE, check=False).returncode)


if __name__ == "__main__":
    main()
