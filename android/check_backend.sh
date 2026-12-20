#!/usr/bin/env bash
set -euo pipefail
python - <<'PY'
import urllib.request, json, sys
url = "http://127.0.0.1:8000/health"
try:
    with urllib.request.urlopen(url, timeout=4) as r:
        body = json.loads(r.read().decode())
        print("Backend reachable:", body)
except Exception as e:
    print("Backend health check failed:", e)
    sys.exit(1)
PY
