#!/bin/sh
# Network-boot a Raspberry Pi 3B+ (no SD card) into Alpine, running from RAM, as the room's test bench.
#
# Run inside a small Debian container on the same LAN as the Pi (it must see the Pi's DHCP broadcast):
#
#   ./pi-boot.sh install                 dnsmasq (proxy DHCP + TFTP), nginx, the latest Alpine for the Pi
#   ./pi-boot.sh overlay bench.env       build the Pi's setup (runner, token, firewall, Tailscale) from bench.env
#   ./pi-boot.sh status                  what's installed, and the Pi's last boot requests
#
# Your router keeps handing out addresses: dnsmasq only answers "where do I boot from?" for the Pi.
# Nothing on this server is writable by the Pi: it downloads its boot files and its setup, then runs
# from RAM. Every reboot starts clean.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
TFTP=/srv/tftp
WWW=/srv/www
ARCH=aarch64
MIRROR=${MIRROR:-https://dl-cdn.alpinelinux.org/alpine}

die() { echo "error: $*" >&2; exit 1; }
need_root() { [ "$(id -u)" = 0 ] || die "run as root"; }
my_ip() { ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p'; }
lan_net() { ip -4 route | awk '$1 ~ /\// && $0 ~ /proto kernel/ {print $1; exit}'; }

install() {
  need_root
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq dnsmasq nginx-light curl ca-certificates >/dev/null
  IP=$(my_ip); NET=$(lan_net)
  [ -n "$IP" ] && [ -n "$NET" ] || die "couldn't work out this container's LAN address"
  NETADDR=${NET%/*}

  # Alpine for the Pi: the newest stable release
  rel=$(curl -fsSL "$MIRROR/latest-stable/releases/$ARCH/latest-releases.yaml" |
        awk '/flavor: alpine-rpi$/ {f=1} f && /file:/ {print $2; exit}')
  [ -n "$rel" ] || die "couldn't find the Alpine Raspberry Pi release"
  ver=$(echo "$rel" | sed 's/alpine-rpi-\([0-9.]*\)-.*/\1/')
  echo "Alpine $ver: $rel"
  tmp=$(mktemp -d)
  curl -fL --progress-bar -o "$tmp/$rel" "$MIRROR/latest-stable/releases/$ARCH/$rel"
  curl -fsSL -o "$tmp/$rel.sha256" "$MIRROR/latest-stable/releases/$ARCH/$rel.sha256"
  (cd "$tmp" && sha256sum -c "$rel.sha256") || die "download is corrupt"
  rm -rf "${TFTP:?}" "${WWW:?}/boot"
  mkdir -p "$TFTP" "$WWW"
  tar -xzf "$tmp/$rel" -C "$TFTP"
  rm -rf "$tmp"
  # the kernel's modules (modloop) and Alpine's own packages also go out over HTTP
  ln -sfn "$TFTP/boot" "$WWW/boot"
  ln -sfn "$TFTP/apks" "$WWW/apks"
  echo "$ver" > "$WWW/alpine-version"

  # what the Pi's firmware reads: 64-bit kernel, and a kernel line that fetches everything else over HTTP
  cat > "$TFTP/usercfg.txt" <<EOF
arm_64bit=1
enable_uart=1
EOF
  printf '%s\n' "modules=loop,squashfs console=tty1 console=ttyS0,115200 ip=dhcp alpine_repo=http://$IP/apks modloop=http://$IP/boot/modloop-rpi apkovl=http://$IP/bench.apkovl.tar.gz" > "$TFTP/cmdline.txt"

  cat > /etc/dnsmasq.d/pi-boot.conf <<EOF
# Proxy DHCP: the router still hands out addresses; this only tells the Pi where to boot from.
port=0
dhcp-range=$NETADDR,proxy
log-dhcp
enable-tftp
tftp-root=$TFTP
pxe-service=0,"Raspberry Pi Boot"
EOF
  cat > /etc/nginx/sites-available/default <<EOF
server {
    listen 80 default_server;
    root $WWW;
    autoindex off;
    location = /bench.apkovl.tar.gz {
        include /etc/nginx/pi-allow.conf;   # only the Pi gets its setup: it holds the runner token
    }
}
EOF
  [ -f /etc/nginx/pi-allow.conf ] || echo "allow all;" > /etc/nginx/pi-allow.conf
  systemctl enable --now dnsmasq nginx >/dev/null 2>&1
  systemctl restart dnsmasq nginx
  echo
  echo "Boot server ready on $IP (LAN $NET), Alpine $ver."
  echo "Next: fill in bench.env (see bench.env.example) and run: $0 overlay bench.env"
}

overlay() {
  need_root
  ENV=${1:-}; [ -f "$ENV" ] || die "usage: $0 overlay bench.env"
  # shellcheck disable=SC1090
  . "$ENV"
  : "${HUB:?set HUB in $ENV}" "${RUNNER_TOKEN:?set RUNNER_TOKEN in $ENV (hub.py add-runner NAME)}"
  case "$RUNNER_TOKEN" in rn_*) ;; *) die "RUNNER_TOKEN should start with rn_";; esac
  [ -f "$WWW/alpine-version" ] || die "run '$0 install' first"
  [ -f "$HERE/../../runner.py" ] || die "runner.py not found next to deploy/"
  ver=$(cut -d. -f1,2 "$WWW/alpine-version")
  NAME=${NAME:-pi}; HOST=${HOSTNAME_PI:-bench}
  o=$(mktemp -d)
  mkdir -p "$o/etc/apk" "$o/etc/bench" "$o/etc/init.d" "$o/etc/local.d" "$o/etc/network" "$o/etc/runlevels/default" \
           "$o/etc/runlevels/boot" "$o/etc/runlevels/sysinit" "$o/etc/runlevels/shutdown" "$o/opt/bench" "$o/etc/conf.d"

  echo "$HOST" > "$o/etc/hostname"
  printf 'auto lo\niface lo inet loopback\n\nauto eth0\niface eth0 inet dhcp\n' > "$o/etc/network/interfaces"
  printf '%s/v%s/main\n%s/v%s/community\n' "$MIRROR" "$ver" "$MIRROR" "$ver" > "$o/etc/apk/repositories"
  # installed at every boot (RAM only): about 200 MB
  cat > "$o/etc/apk/world" <<EOF
alpine-base
chrony
nftables
python3
py3-pytest
nodejs
npm
git
bubblewrap
tailscale
EOF

  cat > "$o/etc/bench/bench.json" <<EOF
{"hub": "$HUB", "token": "$RUNNER_TOKEN", "name": "$NAME", "work": "/var/lib/bench",
 "sandbox": "bwrap", "timeout": ${TIMEOUT:-60}, "memory_mb": ${MEMORY_MB:-400}}
EOF
  chmod 600 "$o/etc/bench/bench.json"
  cp "$HERE/../../runner.py" "$o/opt/bench/runner.py"

  # Firewall: once booted, nothing on the home network can be reached from here except DNS on the
  # router. The internet (the hub, Alpine's mirror, Tailscale) is allowed. Nothing gets in except
  # replies and Tailscale.
  GW=${GATEWAY:-$(ip -4 route | awk '/^default/ {print $3; exit}')}
  cat > "$o/etc/nftables.nft" <<EOF
#!/usr/sbin/nft -f
flush ruleset
table inet bench {
  chain input {
    type filter hook input priority 0; policy drop;
    iif lo accept
    ct state established,related accept
    iifname "tailscale0" accept
    udp dport 68 accept                                  # DHCP replies
    udp dport 41641 accept                               # Tailscale, direct
    icmp type echo-request limit rate 5/second accept
  }
  chain output {
    type filter hook output priority 0; policy accept;
    oif lo accept
    ct state established,related accept
    ip daddr $GW udp dport 53 accept                     # DNS on the router
    ip daddr $GW tcp dport 53 accept
    udp dport 67 accept                                  # DHCP renewals
    ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16 } counter reject
  }
}
EOF
  printf 'rules_file="/etc/nftables.nft"\n' > "$o/etc/conf.d/nftables"

  # The runner, as a service: it refuses to start if the sandbox could reach the network.
  cat > "$o/etc/init.d/bench-runner" <<'EOF'
#!/sbin/openrc-run
description="agent-room test bench"
command=/usr/bin/python3
command_args="-u /opt/bench/runner.py /etc/bench/bench.json"
command_user="bench:bench"
supervisor=supervise-daemon
respawn_delay=10
respawn_max=0
output_log=/var/log/bench-runner.log
error_log=/var/log/bench-runner.log
depend() { need net; after chronyd nftables tailscale; }
start_pre() {
  id bench >/dev/null 2>&1 || adduser -D -H -h /var/lib/bench -s /sbin/nologin bench
  mkdir -p /var/lib/bench && chown -R bench:bench /var/lib/bench
  chown bench:bench /etc/bench/bench.json
  touch /var/log/bench-runner.log && chown bench:bench /var/log/bench-runner.log
  # wait for the clock (no RTC on a Pi: HTTPS fails until it's set)
  for i in $(seq 1 30); do [ "$(date +%Y)" -ge 2025 ] && break; sleep 2; done
  su -s /bin/sh bench -c "/usr/bin/python3 /opt/bench/runner.py /etc/bench/bench.json --check" >>/var/log/bench-runner.log 2>&1 \
    || { eerror "sandbox check failed: see /var/log/bench-runner.log"; return 1; }
}
EOF
  chmod +x "$o/etc/init.d/bench-runner"

  # At the end of boot: compressed swap in RAM, and Tailscale (an ephemeral, tagged node: it
  # disappears from the tailnet when the Pi is off, and the tag's ACLs decide what it can reach).
  cat > "$o/etc/local.d/bench.start" <<EOF
#!/bin/sh
if modprobe zram 2>/dev/null && [ -e /sys/block/zram0 ]; then
  echo lz4 > /sys/block/zram0/comp_algorithm 2>/dev/null || true
  echo ${ZRAM_MB:-384}M > /sys/block/zram0/disksize && mkswap /dev/zram0 >/dev/null && swapon -p 10 /dev/zram0
fi
EOF
  if [ -n "${TAILSCALE_AUTHKEY:-}" ]; then
    cat >> "$o/etc/local.d/bench.start" <<EOF
for i in \$(seq 1 30); do tailscale status >/dev/null 2>&1 && break; tailscale up --authkey="$TAILSCALE_AUTHKEY" --hostname="$HOST" --ssh --advertise-tags=${TAILSCALE_TAG:-tag:runner} >/dev/null 2>&1 && break; sleep 3; done
EOF
  fi
  chmod 700 "$o/etc/local.d/bench.start"

  # what starts when
  for s in devfs dmesg mdev hwdrivers modloop; do ln -s "/etc/init.d/$s" "$o/etc/runlevels/sysinit/$s"; done
  for s in modules sysctl hostname bootmisc syslog swap; do ln -s "/etc/init.d/$s" "$o/etc/runlevels/boot/$s"; done
  for s in networking chronyd nftables local bench-runner; do ln -s "/etc/init.d/$s" "$o/etc/runlevels/default/$s"; done
  [ -n "${TAILSCALE_AUTHKEY:-}" ] && ln -s /etc/init.d/tailscale "$o/etc/runlevels/default/tailscale"
  for s in mount-ro killprocs savecache; do ln -s "/etc/init.d/$s" "$o/etc/runlevels/shutdown/$s"; done

  tar -czf "$WWW/bench.apkovl.tar.gz.new" -C "$o" etc opt
  mv "$WWW/bench.apkovl.tar.gz.new" "$WWW/bench.apkovl.tar.gz"
  chmod 640 "$WWW/bench.apkovl.tar.gz"; chgrp www-data "$WWW/bench.apkovl.tar.gz"
  rm -rf "$o"
  if [ -n "${PI_IP:-}" ]; then
    printf 'allow %s;\ndeny all;\n' "$PI_IP" > /etc/nginx/pi-allow.conf
  else
    echo "allow all;" > /etc/nginx/pi-allow.conf
    echo "note: PI_IP isn't set, so anything on the LAN can download the setup (and its token)."
    echo "      Give the Pi a DHCP reservation on the router and set PI_IP in $ENV."
  fi
  systemctl reload nginx
  echo "Pi setup built: http://$(my_ip)/bench.apkovl.tar.gz (runner '$NAME' -> $HUB). Power-cycle the Pi to use it."
}

status() {
  echo "boot server: $(my_ip)   Alpine: $(cat "$WWW/alpine-version" 2>/dev/null || echo 'not installed')"
  [ -f "$WWW/bench.apkovl.tar.gz" ] && echo "Pi setup: built $(date -r "$WWW/bench.apkovl.tar.gz" '+%Y-%m-%d %H:%M')" || echo "Pi setup: not built"
  echo "only for: $(grep allow /etc/nginx/pi-allow.conf 2>/dev/null | tr -d ';' | awk '{print $2}')"
  systemctl is-active dnsmasq nginx | paste -sd' ' | sed 's/^/services: /'
  echo "--- the Pi's last boot requests"
  journalctl -u dnsmasq --no-pager -n 400 2>/dev/null | grep -E "Raspberry Pi Boot|sent .*bootcode|sent .*start|sent .*kernel|vmlinuz|initramfs|failed" | tail -12
  tail -n 20 /var/log/nginx/access.log 2>/dev/null | grep -E "modloop|apkovl|apks" | tail -5
}

case "${1:-}" in
  install) install ;;
  overlay) shift; overlay "$@" ;;
  status) status ;;
  *) sed -n '2,13p' "$0"; exit 1 ;;
esac
