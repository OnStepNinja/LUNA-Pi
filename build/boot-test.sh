#!/bin/bash
# boot-test.sh <root> <boot> <work> - starts the system of the image in a container and checks LUNA-Pi from inside
# The container uses an overlay in memory and a copy of the boot partition, so the image is not changed
# It has no Wi-Fi chip, so this also checks what happens when the Wi-Fi does not start
#
# History:
#   2026-12-01  0.0.4: without a Pi nothing must be touched or restarted. Also starts the test of the Wi-Fi recovery
#   2026-11-30  0.0.3: waits for the memory limit test and checks the stop order
#   2026-11-30  also checks that systemd-firstboot does not start
#   2026-11-30  first version
set -euo pipefail
R=$1 B=$2 W=$3
M=luna-stage0-test
BOOT=$W/boot-copy
LOG=$W/container.log
rm -rf "$BOOT"; cp -r "$B" "$BOOT"
echo "log of the boot before" > "$BOOT/LUNA_BOOT_LOG.txt"

systemd-nspawn -q -D "$R" -M "$M" --volatile=overlay --private-network --bind="$BOOT:/boot/firmware" \
  --console=pipe --boot < /dev/null > "$LOG" 2>&1 &
NSPAWN=$!
finish() {
  code=$?
  if kill -0 "$NSPAWN" 2>/dev/null; then machinectl terminate "$M" 2>/dev/null || kill "$NSPAWN" 2>/dev/null || true; wait "$NSPAWN" 2>/dev/null || true; fi
  if [ "$code" != 0 ]; then echo "--- last lines of the container"; tail -60 "$LOG"; fi
}
trap finish EXIT

PID=
for _ in $(seq 60); do
  PID=$(machinectl show "$M" -p Leader --value 2>/dev/null || true)
  [ -n "$PID" ] && break
  sleep 1
done
[ -n "$PID" ] || { echo "the container did not start"; exit 1; }
inside() { nsenter -t "$PID" -a "$@"; }

# The program waits 60 s for a Wi-Fi chip. Then the page must say that the Wi-Fi is not running
inside /usr/bin/python3 -B - <<'EOF'
import http.client, json, time
def get(path, host='192.168.44.1'):
    c = http.client.HTTPConnection('127.0.0.1', 80, timeout=5)
    c.putrequest('GET', path, skip_host=True); c.putheader('Host', host); c.endheaders()
    r = c.getresponse(); return r.status, r.read()
last = None
for _ in range(180):
    try:
        code, body = get('/api/status'); last = code
        if code == 200: break
    except OSError as e:
        last = repr(e)
    time.sleep(1)
else:
    raise SystemExit('no status from the page: %s' % last)
s = json.loads(body)
print({k: s[k] for k in ('release', 'up', 'error', 'boots', 'tries', 'mem_total_mb', 'disk_total_mb')})
assert s['up'] is False and s['boots'] == 1 and 'not found' in s['error'] and s['history'][0]['ap_s'] is None, s
assert get('/')[0] == 200 and get('/', 'evil.example')[0] == 421
assert s['fix'] == ['driver:skip', 'chip:skip', 'chip:skip'] and s['auto_reboots'] == 0, s
print('page: ok')
EOF

echo "--- memory limit test (this is the kernel of the build server, not the kernel of the Pi)"
inside /usr/bin/python3 -B - <<'EOF'
import http.client, json, time
for _ in range(60):
    c = http.client.HTTPConnection('127.0.0.1', 80, timeout=5)
    c.putrequest('GET', '/api/status', skip_host=True); c.putheader('Host', '192.168.44.1'); c.endheaders()
    m = json.loads(c.getresponse().read())['mem_limit']
    if m: break
    time.sleep(1)
print('mem_limit:', m)
assert m in ('works', 'off', 'not working'), m
EOF
inside journalctl -u luna-net.service --no-pager -o cat | grep 'memory limit test'
inside systemctl show -p After --value luna-net.service | tr ' ' '\n' | grep -x wpa_supplicant.service

echo "--- services"
inside systemctl --no-pager show -p Id -p ActiveState -p User luna-net.service luna-web.service luna-power.path
for u in luna-net.service luna-web.service luna-power.path NetworkManager.service; do inside systemctl -q is-active "$u" || { echo "$u is not active"; exit 1; }; done
[ "$(inside ps -o user= -p "$(inside systemctl show -p MainPID --value luna-web.service)")" = luna-web ] || { echo "luna-web must not run as root"; exit 1; }
for u in ssh.service ssh.socket avahi-daemon.service userconfig.service; do
  if inside systemctl -q is-active "$u"; then echo "$u must not run"; exit 1; fi
done
if inside systemctl --failed --no-legend --plain | grep -E "firstboot|luna|NetworkManager"; then echo "a needed unit failed"; exit 1; fi
[ "$(inside systemctl is-enabled systemd-firstboot.service || true)" = masked ] || { echo "systemd-firstboot is not off"; exit 1; }
for p in 22 5353; do if inside ss -lntuH | awk '{print $5}' | grep -qE "[:.]$p\$"; then echo "port $p is open"; exit 1; fi; done
inside ss -lntuH

echo "--- start-up log"
for _ in $(seq 60); do grep -q 'Written after the start' "$BOOT/LUNA_BOOT_LOG.txt" && break; sleep 1; done
head -c 3 "$BOOT/LUNA_BOOT_LOG.txt" | od -An -tx1 | grep -q 'ef bb bf'
grep -q $'\r$' "$BOOT/LUNA_BOOT_LOG.txt"
grep -q 'Written after the start' "$BOOT/LUNA_BOOT_LOG.txt"
grep -qx 'log of the boot before' "$BOOT/LUNA_BOOT_LOG_PREV.txt"
tr -d '\r' < "$BOOT/LUNA_BOOT_LOG.txt" | head -50

echo "--- a wrong request must be refused"
inside /bin/sh -c 'echo rm > /run/luna-stage0/req/request'
for _ in $(seq 20); do inside test ! -e /run/luna-stage0/req/request && break; sleep 1; done
inside test ! -e /run/luna-stage0/req/request
inside journalctl -u luna-power.service --no-pager -o cat | grep -x 'request refused'

echo "--- the log of a start without wlan0"
grep -q 'after the Wi-Fi chip was missing' "$BOOT/LUNA_WIFI_FAIL_001.txt"

echo "--- the test of the Wi-Fi recovery (no Pi: every step must be skipped, and no restart)"
inside /bin/sh -c 'echo wifitest > /run/luna-stage0/req/request'
inside /usr/bin/python3 -B - <<'EOF'
import http.client, json, time
w = None
for _ in range(180):
    c = http.client.HTTPConnection('127.0.0.1', 80, timeout=5)
    c.putrequest('GET', '/api/status', skip_host=True); c.putheader('Host', '192.168.44.1'); c.endheaders()
    s = json.loads(c.getresponse().read()); w = s['wifitest']
    if w and w['result'] != 'running': break
    time.sleep(1)
print('wifitest:', w)
assert w and w['driver'] == 'skip' and w['result'] == 'ng' and s['auto_reboots'] == 0 and s['boots'] == 1, s
EOF
inside test ! -e /run/luna-stage0/wifitest

echo "--- the Shut down button"
inside /usr/bin/python3 -B - <<'EOF'
import http.client
c = http.client.HTTPConnection('127.0.0.1', 80, timeout=5)
c.putrequest('POST', '/api/power', skip_host=True)
for k, v in (('Host', '192.168.44.1'), ('Origin', 'http://192.168.44.1'), ('X-LUNA', '1'), ('Content-Length', '8')): c.putheader(k, v)
c.endheaders(b'poweroff')
r = c.getresponse(); assert r.status == 200, r.status
EOF
for _ in $(seq 150); do kill -0 "$NSPAWN" 2>/dev/null || break; sleep 1; done
if kill -0 "$NSPAWN" 2>/dev/null; then echo "the system did not shut down"; exit 1; fi
wait "$NSPAWN"
grep -q 'Written when this program was stopped' "$BOOT/LUNA_BOOT_LOG.txt" || { echo "no log at shutdown"; exit 1; }
echo "shut down: ok, and the log was written at shutdown"
rm -rf "$BOOT"
