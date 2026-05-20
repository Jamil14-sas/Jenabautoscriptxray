#!/bin/bash
set -euo pipefail

APP_SRC="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="/opt/autoscript-webpanel"
ENV_DIR="/etc/autoscriptvpn"
ENV_FILE="${ENV_DIR}/webpanel.env"
SERVICE_FILE="/etc/systemd/system/autoscript-webpanel.service"
NGINX_CONF="/etc/nginx/conf.d/xray.conf"
PORT="2053"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this installer as root."
  exit 1
fi

mkdir -p "${APP_DIR}" "${ENV_DIR}"
cp -f "${APP_SRC}/app.py" "${APP_DIR}/app.py"
rm -rf "${APP_DIR}/static"
cp -r "${APP_SRC}/static" "${APP_DIR}/static"
chmod 755 "${APP_DIR}/app.py"

if [[ ! -f "${ENV_FILE}" ]]; then
  PANEL_PASSWORD="$(openssl rand -hex 9)"
  PANEL_SECRET="$(openssl rand -hex 24)"
  cat > "${ENV_FILE}" <<EOF
WEBPANEL_USERNAME=admin
WEBPANEL_PASSWORD=${PANEL_PASSWORD}
WEBPANEL_FORCE_PASSWORD_CHANGE=1
WEBPANEL_SECRET=${PANEL_SECRET}
WEBPANEL_HOST=127.0.0.1
WEBPANEL_PORT=${PORT}
WEBPANEL_COOKIE_PATH=/panel
WEBPANEL_COOKIE_SECURE=1
EOF
  chmod 600 "${ENV_FILE}"
else
  PANEL_PASSWORD="$(grep '^WEBPANEL_PASSWORD=' "${ENV_FILE}" | cut -d= -f2- || true)"
fi

cp -f "${APP_SRC}/autoscript-webpanel.service" "${SERVICE_FILE}"

python3 - "${NGINX_CONF}" "${PORT}" <<'PY'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
port = sys.argv[2]
text = path.read_text(encoding="utf-8")
marker = "AutoscriptXRAY WebPanel"

if marker in text:
    raise SystemExit(0)

def find_server_blocks(source):
    blocks = []
    for match in re.finditer(r"server\s*\{", source):
        start = match.start()
        depth = 0
        for index in range(match.end() - 1, len(source)):
            char = source[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    blocks.append((start, index + 1, source[start:index + 1]))
                    break
    return blocks

http_snippet = f"""
    # {marker}
    location = /panel {{
        return 301 https://$host/panel/;
    }}

    location /panel/ {{
        return 301 https://$host$request_uri;
    }}

"""

https_snippet = f"""
    # {marker}
    location = /panel {{
        return 301 /panel/;
    }}

    location /panel/ {{
        proxy_pass http://127.0.0.1:{port}/;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Script-Name /panel;
    }}

"""

edits = []
for start, end, block in find_server_blocks(text):
    if re.search(r"listen\s+(?:\[::\]:)?80\b", block) and "ssl" not in block:
        edits.append((end - 1, http_snippet))
    if re.search(r"listen\s+(?:\[::\]:)?443\b", block):
        edits.append((end - 1, https_snippet))

if not any("https" in snippet for _, snippet in edits):
    raise SystemExit("Could not find nginx HTTPS server block in " + str(path))

for index, snippet in sorted(edits, reverse=True):
    text = text[:index] + snippet + text[index:]

backup = path.with_suffix(path.suffix + ".webpanel.bak")
backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
path.write_text(text, encoding="utf-8")
PY

python3 -c "import py_compile; py_compile.compile('${APP_DIR}/app.py', cfile='/tmp/autoscript-webpanel.pyc', doraise=True)"
nginx -t
systemctl daemon-reload
systemctl enable --now autoscript-webpanel
systemctl reload nginx

DOMAIN="$(cat /etc/xray/domain 2>/dev/null || hostname -f)"

echo ""
echo "AutoscriptXRAY WebPanel installed."
echo "URL      : https://${DOMAIN}/panel/"
echo "Username : admin"
echo "Password : ${PANEL_PASSWORD}"
