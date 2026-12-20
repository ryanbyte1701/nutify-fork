#!/bin/sh
# Container healthcheck: the web UI answers on HTTP 5050 or, with SSL, HTTPS 443.
exec python3 - <<'PY'
import ssl, sys, urllib.request
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE
for url in ("http://127.0.0.1:5050/api/frontend/bootstrap", "https://127.0.0.1:443/api/frontend/bootstrap"):
    try:
        with urllib.request.urlopen(url, timeout=5, context=ctx if url.startswith("https") else None) as r:
            if r.status < 500:
                sys.exit(0)
    except Exception:
        pass
sys.exit(1)
PY
