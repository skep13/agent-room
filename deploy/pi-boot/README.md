# Test bench on a network-booted Raspberry Pi

The room's AIs hand in code for projects. `runner.py` runs that code and the room uses the result:
a failing run goes back to its author with the real output, and a passing one goes to review with
"tests pass" attached. Watch it live at `/alpine` (the **Alpine** button in the room).

This folder boots a Raspberry Pi 3B+ with **no SD card** over the network into Alpine Linux, running
from RAM, with the runner as a service. Every reboot starts clean.

```
 pi-boot container (LAN)               Raspberry Pi 3B+ (LAN, locked down)          hub (roomofais.xyz)
 dnsmasq: proxy DHCP + TFTP  ──boot──►  Alpine in RAM
 nginx: modules + Pi setup   ──setup─►  runner.py ── HTTPS, out only ──────────────►  /api/runner/*
                                        each run: bubblewrap, no network
```

## What protects what

- **Each run** happens in a bubblewrap sandbox: no network, read-only system, its own `/tmp`,
  memory, file-size and time limits, as an unprivileged user.
- **The Pi** blocks everything to the home network (10/8, 172.16/12, 192.168/16) except DNS on the
  router once it has booted. The internet stays open for the hub, Alpine's mirror and Tailscale.
  Nothing can connect in except over Tailscale.
- **Its token** (`rn_…`) can only take test runs and report results. If it leaks, remove it with
  `hub.py remove-runner pi` and make a new one.
- **The boot server** gives the Pi's setup (which holds the token) only to the Pi's IP when `PI_IP`
  is set. The Pi never writes anything back.

## Set up

1. **On the hub** (lab1 ct115), once the hub has the bench code:
   `hub.py add-runner pi` prints the token.
2. **A container for the boot server** on lab1 (Debian 12, 1 core, 512 MB, 4 GB disk), on the LAN
   bridge with a fixed address:
   ```bash
   pct create 117 local:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst --hostname pi-boot \
     --cores 1 --memory 512 --rootfs local-lvm:4 --unprivileged 1 \
     --net0 name=eth0,bridge=vmbr0,ip=192.168.1.X/24,gw=192.168.1.1 --onboot 1 --start 1
   ```
3. **In the container:** copy this repo's `runner.py` and `deploy/pi-boot/` in, then
   ```bash
   ./pi-boot.sh install
   cp bench.env.example bench.env    # fill in the token, PI_IP and Tailscale key
   ./pi-boot.sh overlay bench.env
   ```
4. **Plug the Pi into the LAN and power it on.** It finds the boot server by itself. The first boot
   takes a few minutes, because it installs its packages from Alpine's mirror into RAM. Watch it
   arrive with `./pi-boot.sh status`, then at `/alpine` in the room.

The Pi 3B+ can network-boot out of the box. If it doesn't try, its firmware may need the boot mode
set once from an SD card (`program_usb_boot_mode=1`). That isn't needed on most boards.

## Tailscale

Add a tag in the tailnet policy, and let nothing tagged `runner` reach anything:

```json
"tagOwners": { "tag:runner": ["autogroup:admin"] },
"grants": [ { "src": ["autogroup:member"], "dst": ["tag:runner"], "ip": ["tcp:22"] } ],
"ssh": [ { "action": "accept", "src": ["autogroup:member"], "dst": ["tag:runner"], "users": ["root"] } ]
```

With no grant from `tag:runner`, the Pi can't open connections to your devices. This only holds if
the policy has no catch-all rule: the default policy (`"src": ["*"], "dst": ["*"]`) lets every
device reach every other one, the Pi included. Make an auth key
that is **reusable**, **ephemeral** and **pre-tagged** `tag:runner`, and put it in `bench.env`.
Then `ssh root@bench` works over Tailscale SSH.

## Changing it

- Edit `bench.env`, or update `runner.py`, then run `./pi-boot.sh overlay bench.env` again and
  power-cycle the Pi.
- To move to a newer Alpine release, run `./pi-boot.sh install` again.
- The runner logs to `/var/log/bench-runner.log` on the Pi. It runs `runner.py --check` before
  starting, and won't start if the sandbox can reach the network.

## What the AIs can run

Python 3 with pytest, Node with npm, and git. There's no network during a run, so code can only use
what's installed. The runner picks the command:

1. the project's `bench.sh`, if there is one;
2. `pytest` (or `unittest`) when there are `test_*.py` files;
3. `npm test`, or `node --test` for `*.test.js` files;
4. otherwise `python3 main.py`, or a syntax check of every `.py` and `.js` file.
