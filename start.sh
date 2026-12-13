#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
umask 077
if [[ -f .env ]]; then set -a; source .env; set +a; fi
[[ -x bin/livekit-server && -x .venv/bin/python && -f frontend/dist/index.html ]] || { echo 'Run ./install.sh first.' >&2; exit 1; }
mkdir -p .runtime
# Prevent a second supervisor from replacing credentials/config beneath a running server.
command -v flock >/dev/null || { echo 'Missing flock (install util-linux)' >&2; exit 1; }
exec 9>.runtime/start.lock
flock -n 9 || { echo 'Already running in this directory.' >&2; exit 1; }
.venv/bin/python -m backend.config
.venv/bin/python - <<'PY'
import json
from backend.config import RUNTIME
n = json.loads((RUNTIME / 'network.json').read_text())
print(f"Open http://{n['public_ip'] or 'localhost'}:{n['public_app_port']} (receive-only)")
print(f"Signaling ws://{n['public_ip'] or 'localhost'}:{n['public_signal_port']}")
print(f"RTC TCP listener/advertised {n['rtc_tcp_port']} from {n['rtc_tcp_source']}; expected public {n['public_rtc_tcp_port']}")
print(f"RTC UDP listener/advertised {n['rtc_udp_port']} from {n['rtc_udp_source']}; expected public {n['public_rtc_udp_port']}; TURN OFF")
for warning in n['warnings']:
    print('WARNING:', warning)
PY
pids=()
cleanup() {
  trap - EXIT INT TERM
  if ((${#pids[@]})); then
    kill "${pids[@]}" 2>/dev/null || true
    for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || true; done
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
bin/livekit-server --config .runtime/livekit.yaml > >(tee .runtime/livekit.log) 2>&1 &
pids+=("$!")
.venv/bin/python - <<'PY'
import json, time, urllib.request
from backend.config import RUNTIME
port = json.loads((RUNTIME / 'network.json').read_text())['signal_port']
for _ in range(60):
    try:
        urllib.request.urlopen(f'http://127.0.0.1:{port}', timeout=1)
        break
    except Exception:
        time.sleep(.5)
else:
    raise SystemExit('LiveKit failed readiness check. Inspect .runtime/livekit.log')
PY
app_port="$(.venv/bin/python -c "import json; print(json.load(open('.runtime/network.json'))['app_port'])")"
.venv/bin/python -m uvicorn backend.main:app --host 0.0.0.0 --port "$app_port" --workers 1 > >(tee .runtime/backend.log) 2>&1 &
pids+=("$!")
echo 'Services running; Ctrl-C stops both. Logs: .runtime/livekit.log and .runtime/backend.log'
set +e
wait -n "${pids[@]}"
status=$?
set -e
echo "A service exited (status $status); stopping all services." >&2
# Even an unexpected clean service exit should cause container restart policies to fire.
((status == 0)) && status=1
exit "$status"
