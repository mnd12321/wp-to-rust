#!/bin/bash
# Run the ignored Rust integration test in the disposable compose project.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ ${ECON_TEST_RUN-} =~ ^[0-9]+$ && ${ECON_INTEGRATION_TEST-} = disposable && ${ECON_LOOP_PORT-} = 4281 ]] || exit 92
[[ $(site/ops/compose.sh port gateway 4280) = 127.0.0.1:4281 ]] || exit 93
exe=$(site/ops/cargo.sh test --locked --offline --no-run --test visitor --message-format=json -j 2 |
    python3 -IB -c 'import json,sys,re
files = [r["executable"] for r in map(json.loads,sys.stdin) if r.get("executable") and r["target"]["name"]=="visitor"]
if len(files)!=1 or not re.fullmatch("/build/debug/(?:deps|build/econmingle/[a-f0-9]{16}/out)/visitor-[a-f0-9]{16}",files[0]): sys.exit(1)
print(files[0])')
bin="$PWD/.local/dev$exe"
[[ -x "$bin" && ! -L "$bin" ]] || exit 94
site/ops/compose.sh run -T --rm --no-deps --entrypoint /test-visitor \
   -e ECON_INTEGRATION_TEST=disposable -v "$bin:/test-visitor:ro" site --ignored --exact visitor_submissions |
   awk '{print} /test result: ok. 1 passed/ {seen=1} END {if (!seen) exit 1}'
echo 'Anonymous reader forms, origin enforcement, replay, moderation and inbox isolation OK'
