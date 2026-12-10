#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
REPO=https://github.com/ermiraghaei-design/n8n-chatgpt-web-bridge.git
INSTALL_DIR=${INSTALL_DIR:-/opt/n8n-chatgpt-web-bridge}
BRIDGE_PORT=${BRIDGE_PORT:-8449}
BIND_ADDRESS=${BIND_ADDRESS:-0.0.0.0}
export DEBIAN_FRONTEND=noninteractive
fail(){ echo "ERROR: $*" >&2; exit 1; }
[[ ${EUID:-$(id -u)} == 0 ]] || fail 'Run with sudo: curl ... | sudo bash'
[[ $(uname -m) == x86_64 ]] || fail 'This release supports x86_64 Linux. ARM is not tested.'
[[ $INSTALL_DIR == /* && $INSTALL_DIR != / ]] || fail 'INSTALL_DIR must be an absolute installation directory.'
[[ $BRIDGE_PORT =~ ^[0-9]+$ && $BRIDGE_PORT -ge 1 && $BRIDGE_PORT -le 65535 ]] || fail 'Invalid BRIDGE_PORT.'
if command -v apt-get >/dev/null; then
  apt-get update -qq
  apt-get install -y -qq ca-certificates curl git openssl python3
elif command -v dnf >/dev/null; then
  dnf install -y ca-certificates curl git openssl python3
else
  fail 'Automatic dependency setup supports apt-get and dnf systems.'
fi
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  docker_installer=$(mktemp)
  curl --proto '=https' --tlsv1.2 -fsSL https://get.docker.com -o "$docker_installer"
  sh "$docker_installer"
  rm -f -- "$docker_installer"
fi
if command -v systemctl >/dev/null; then systemctl enable --now docker; fi
docker info >/dev/null || fail 'Docker daemon is unavailable.'
if [[ -d $INSTALL_DIR/.git ]]; then
  [[ $(git -C "$INSTALL_DIR" remote get-url origin) == "$REPO" ]] || fail 'Existing directory has another Git origin.'
  [[ -z $(git -C "$INSTALL_DIR" status --porcelain --untracked-files=no) ]] || fail 'Local source changes found. Back them up before upgrading.'
  git -C "$INSTALL_DIR" pull --ff-only
elif [[ -n ${BRIDGE_SOURCE_DIR:-} ]]; then
  [[ -f $BRIDGE_SOURCE_DIR/compose.yaml && -f $BRIDGE_SOURCE_DIR/app/server.py ]] || fail 'Invalid local source directory.'
  mkdir -p "$INSTALL_DIR"
  tar -C "$BRIDGE_SOURCE_DIR" --exclude=.git --exclude=data --exclude=certs --exclude=backups --exclude=.env --exclude=__pycache__ --exclude=test-results -cf - . | tar -C "$INSTALL_DIR" -xf -
else
  [[ ! -e $INSTALL_DIR ]] || fail 'Installation directory already exists and is not this repository.'
  git clone --depth=1 --branch=main "$REPO" "$INSTALL_DIR"
fi
cd "$INSTALL_DIR"
chmod 700 "$INSTALL_DIR"
mkdir -p data/app data/n8n certs backups
chmod 700 data data/app data/n8n certs backups
chown 1001:1001 data/app certs
chown 1000:1000 data/n8n
if [[ ! -f .env ]]; then
  printf 'BRIDGE_PORT=%s\nBIND_ADDRESS=%s\n' "$BRIDGE_PORT" "$BIND_ADDRESS" > .env
fi
# Preserve existing port choices on a second invocation.
BRIDGE_PORT=$(sed -n 's/^BRIDGE_PORT=//p' .env)
BIND_ADDRESS=$(sed -n 's/^BIND_ADDRESS=//p' .env)
export BRIDGE_PORT BIND_ADDRESS
PROJECT=n8n-chatgpt-web-bridge
if [[ -z $(docker compose -p "$PROJECT" ps -q gateway 2>/dev/null) ]]; then
  python3 - <<'PY'
import os,socket
s=socket.socket();s.bind((os.environ['BIND_ADDRESS'],int(os.environ['BRIDGE_PORT'])));s.close()
PY
fi
if [[ -z ${PUBLIC_URL:-} ]]; then
  detected_host=$(hostname -I | awk '{print $1}')
  PUBLIC_URL="https://${detected_host:-127.0.0.1}:$BRIDGE_PORT"
fi
export PUBLIC_URL
python3 - <<'PY'
import os,urllib.parse
from pathlib import Path
u=urllib.parse.urlsplit(os.environ['PUBLIC_URL'])
assert u.scheme=='https' and u.hostname and not u.username and not u.password and not u.query and not u.fragment,'PUBLIC_URL must be an HTTPS origin'
assert u.path in ('','/'),'Install on a dedicated origin, not under a subpath'
Path('data/app/public-url').write_text(os.environ['PUBLIC_URL'].rstrip('/'));os.chown('data/app/public-url',1001,1001)
PY
if [[ ! -f certs/fullchain.pem || ! -f certs/private.key ]]; then
  cert_host=$(python3 -c 'import os,urllib.parse; print(urllib.parse.urlsplit(os.environ["PUBLIC_URL"]).hostname)')
  cert_san=$(python3 -c 'import ipaddress,sys; v=sys.argv[1]; print(("IP:"+v) if all(c in "0123456789.:abcdefABCDEF" for c in v) and (":" in v or v.count(".")==3) else "DNS:"+v)' "$cert_host")
  openssl req -x509 -newkey rsa:3072 -nodes -days 365 -keyout certs/private.key -out certs/fullchain.pem -subj '/CN=ChatGPT Web Bridge' -addext "subjectAltName=$cert_san" 2>/dev/null
  chown 1001:1001 certs/fullchain.pem certs/private.key
  chmod 600 certs/fullchain.pem certs/private.key
fi
if [[ ${BRIDGE_NO_SWAP:-0} != 1 && $(awk '/SwapTotal:/ {print $2}' /proc/meminfo) == 0 ]]; then
  if [[ ! -e /swap-chatgpt-web-bridge ]]; then
    fallocate -l 2G /swap-chatgpt-web-bridge
    chmod 600 /swap-chatgpt-web-bridge
    mkswap /swap-chatgpt-web-bridge >/dev/null
    if swapon /swap-chatgpt-web-bridge; then
      grep -q '^/swap-chatgpt-web-bridge ' /etc/fstab || printf '\n/swap-chatgpt-web-bridge none swap sw 0 0\n' >> /etc/fstab
    else
      echo 'WARNING: Swap could not be enabled. At least 4GB RAM is recommended.' >&2
    fi
  fi
fi
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then ufw allow "$BRIDGE_PORT/tcp"; fi
if command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then firewall-cmd --permanent --add-port="$BRIDGE_PORT/tcp"; firewall-cmd --reload; fi
install -m 755 bridge-admin /usr/local/bin/bridge-admin
printf '%s\n' "$INSTALL_DIR" > /etc/chatgpt-web-bridge.path
chmod 600 /etc/chatgpt-web-bridge.path
docker compose -p "$PROJECT" up -d --build
for attempt in $(seq 1 90); do
  if curl -ksSf "https://127.0.0.1:$BRIDGE_PORT/health" >/dev/null; then
    echo 'Web bridge is running. Open this private setup link on your computer:'
    docker compose -p "$PROJECT" exec -T app python /app/admin.py setup-link
    echo 'The first certificate is self-signed. Replace it in Web Settings for your domain.'
    echo 'If unreachable, allow the chosen port in your hosting-provider firewall.'
    exit 0
  fi
  sleep 2
done
fail 'Startup did not finish. Run: sudo bridge-admin status'
