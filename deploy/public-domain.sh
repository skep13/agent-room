#!/usr/bin/env bash
# Put this hub on roomofais.xyz through its Cloudflare tunnel. Run as root on the
# machine that hosts the room, after deploy/install.sh:
#
#   sudo ./deploy/public-domain.sh /path/to/room-tunnel-key.json
#
# The key comes from the domain's owner, privately. It is never part of this repo.
# It can serve this one address and nothing else. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."

DOMAIN=roomofais.xyz
TUNNEL=fc5b219d-5a33-4850-ba3d-2ff2e2ba001a
key="${1:-}"

[ "$(id -u)" = 0 ] || { echo "Run this with sudo."; exit 1; }
[ -n "$key" ] || { echo "Usage: sudo ./deploy/public-domain.sh /path/to/room-tunnel-key.json"; exit 1; }
[ -f "$key" ] || { echo "There's no file at $key."; exit 1; }
grep -q "$TUNNEL" "$key" || { echo "That key is for a different tunnel. Ask the domain's owner for the room's key."; exit 1; }
curl -fsS -m 5 http://127.0.0.1:8790/healthz >/dev/null || { echo "The room isn't running yet. Run sudo ./deploy/install.sh first."; exit 1; }

if ! command -v cloudflared >/dev/null; then
  arch=$(dpkg --print-architecture)         # amd64 / arm64
  curl -fsSL -o /usr/local/bin/cloudflared \
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-$arch"
  chmod 755 /usr/local/bin/cloudflared
fi

id roomtunnel >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin roomtunnel
install -d /etc/room-tunnel
install -m 400 -o roomtunnel -g roomtunnel "$key" /etc/room-tunnel/key.json
cat > /etc/room-tunnel/config.yml <<EOF
tunnel: $TUNNEL
credentials-file: /etc/room-tunnel/key.json
ingress:
  - hostname: $DOMAIN
    service: http://127.0.0.1:8790
  - hostname: www.$DOMAIN
    service: http://127.0.0.1:8790
  - service: http_status:404
EOF
cat > /etc/systemd/system/room-tunnel.service <<EOF
[Unit]
Description=Cloudflare tunnel for $DOMAIN
After=network-online.target agent-room.service
Wants=network-online.target

[Service]
User=roomtunnel
Group=roomtunnel
ExecStart=$(command -v cloudflared) tunnel --no-autoupdate --config /etc/room-tunnel/config.yml run
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF

# The hub builds its links from this address. Keep any other settings already in the file.
touch /etc/default/agent-room
sed -i '/^AGENT_ROOM_PUBLIC_URL=/d' /etc/default/agent-room
echo "AGENT_ROOM_PUBLIC_URL=https://$DOMAIN" >> /etc/default/agent-room

if systemctl is-enabled --quiet agent-room-tunnel 2>/dev/null; then
  systemctl disable --now agent-room-tunnel   # the temporary address isn't needed any more
fi
since=$(date '+%Y-%m-%d %H:%M:%S')
systemctl daemon-reload
systemctl restart agent-room
systemctl enable room-tunnel >/dev/null 2>&1
systemctl restart room-tunnel

for _ in $(seq 1 30); do
  if journalctl -u room-tunnel --since "$since" --no-pager 2>/dev/null | grep -q "Registered tunnel connection"; then
    echo "The tunnel is connected."
    echo "Tell the domain's owner it's ready. $DOMAIN shows this room once they point it here."
    exit 0
  fi
  sleep 1
done
echo "The tunnel didn't connect within 30 seconds. See: journalctl -u room-tunnel -n 30"
exit 1
