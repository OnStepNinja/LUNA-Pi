#!/usr/bin/python3
# luna_net.py - LUNA-Pi stage 0: starts the Wi-Fi access point, watches it and writes the start-up log. Runs as root
#
# History:
#   0.0.4  2026-12-01  When wlan0 is missing: loads the driver again, switches the chip off and on (luna_wifi.py), then
#                      restarts the Pi (at most 2 times in a row). Records it, and a test of the recovery can be started
#                      from the page. LUNA_WIFI_FAIL_nnn.txt keeps the log of each start without wlan0
#   0.0.3  2026-11-30  WPS is off (Windows asked for an 8-digit PIN instead of the password). Tests if a memory limit really
#                      works. The log also has the output of "iw station dump" (the signal was empty on a Pi Zero 2 W)
#   0.0.2  2026-11-30  same program as 0.0.1. The image no longer starts systemd-firstboot (it could wait for an answer)
#   0.0.1  2026-11-30  first version
#
# - SSID "LUNA-PI-xxxx" (last 4 digits of the Wi-Fi MAC address), WPA2, address 192.168.44.1
#   (not 192.168.4.1: that is the address of the access point of the ESP32 boards)
# - If WPA2 does not start after 3 tries, an open network "LUNA-PI-xxxx-OPEN" is started. This is only for finding the
#   cause in this test: the image has no settings and no private data. A product must not do this
# - The profile is kept in memory only (save no)
# - Log: LUNA_BOOT_LOG.txt on the boot partition (readable on Windows). The log of the boot before is kept as
#   LUNA_BOOT_LOG_PREV.txt. MAC addresses are hidden
import json, os, re, signal, subprocess, sys, time

from luna_wifi import WifiChip, word

VERSION = '0.0.4'
IFACE = 'wlan0'
ADDRESS = '192.168.44.1'
PASSWORD = 'luna-pi-test'          # a public test password, the same in every test image
CON = 'luna-ap'
RUN_DIR = '/run/luna-stage0'
STATE_FILE = '/var/lib/luna-stage0/state.json'
BOOT_DIR = '/boot/firmware'
LOG_NAME, PREV_NAME = 'LUNA_BOOT_LOG.txt', 'LUNA_BOOT_LOG_PREV.txt'
LEASES = '/var/lib/NetworkManager/dnsmasq-%s.leases' % IFACE
TRIES = 3
HISTORY = 30
MAX_REBOOTS = 2                    # automatic restarts in a row. Set to 0 again when the access point is up
CHIP_STEPS = ('driver', 'chip', 'chip')
FAIL_FILES = 30                    # at most this many LUNA_WIFI_FAIL_nnn.txt files
TEST_REQUEST = RUN_DIR + '/wifitest'


def run(*cmd, timeout=30):
    """Run a command. Returns (exit code, output)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=timeout,
                           env={**os.environ, 'LC_ALL': 'C'})
        return r.returncode, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, 'timeout after %s s' % timeout
    except OSError as e:
        return 127, str(e)


def read(path, default=''):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read().replace('\0', '').strip()
    except OSError:
        return default


def write_atomic(path, text, mode=0o644, newline='\n', encoding='utf-8'):
    """Write a temporary file first, so that a power cut never leaves a half-written file."""
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding=encoding, newline=newline) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def uptime():
    return round(float((read('/proc/uptime') or '0').split()[0]), 1)


def ssid_for(mac, secure=True):
    h = re.sub(r'[^0-9a-fA-F]', '', mac or '')
    tail = h[-4:].upper() if len(h) == 12 and h != '0' * 12 else '0000'
    return 'LUNA-PI-' + tail + ('' if secure else '-OPEN')


def profile_args(ssid, secure):
    """Arguments after 'nmcli connection add'."""
    a = ['type', 'wifi', 'ifname', IFACE, 'con-name', CON, 'autoconnect', 'no', 'ssid', ssid,
         '802-11-wireless.mode', 'ap', '802-11-wireless.band', 'bg', '802-11-wireless.channel', '6',
         '802-11-wireless.powersave', '2',
         'ipv4.method', 'shared', 'ipv4.addresses', ADDRESS + '/24', 'ipv6.method', 'disabled']
    if secure:
        # WPA2 (RSN, CCMP) only. 802.11w (pmf) is off, to keep the test simple
        a += ['wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.proto', 'rsn', 'wifi-sec.pairwise', 'ccmp',
              'wifi-sec.group', 'ccmp', 'wifi-sec.pmf', '1', 'wifi-sec.wps-method', '1',   # 1 = WPS is off
              'wifi-sec.psk', PASSWORD]
    return a


def hide(text):
    """Hide MAC addresses and the test password."""
    text = re.sub(r'(?i)(?<![0-9a-f])(?:[0-9a-f]{2}[:_-]){5}[0-9a-f]{2}(?![0-9a-f])', 'xx:xx:xx:xx:xx:xx', text)
    return text.replace(PASSWORD, '********')


def parse_leases(text):
    """dnsmasq leases: expiry mac ip name client-id  ->  {mac: (ip, name)}"""
    out = {}
    for line in text.splitlines():
        p = line.split()
        if len(p) >= 4:
            out[p[1].lower()] = (p[2], '' if p[3] == '*' else p[3][:40])
    return out


def parse_stations(text):
    """iw station dump  ->  [(mac, signal in dBm or None)]"""
    out = []
    for block in re.split(r'(?m)^Station ', text)[1:]:
        s = re.search(r'signal:\s*(-?\d+)', block)
        out.append((block.split()[0].lower(), int(s.group(1)) if s else None))
    return out


def memory_result(controllers, code, out):
    """Result of memory_test(): 'works', 'off' (no memory controller), 'not working' or 'unknown'."""
    words, on = out.split(), 'memory' in controllers.split()
    if 'DONE' in words:
        return 'not working' if on else 'off'
    return 'works' if on and 'START' in words and code not in (0, 124) else 'unknown'


def memory_test():
    """Use 80 MB in a service that may use only 30 MB. If limits work, the system stops it before it prints DONE."""
    code, out = run('systemd-run', '--quiet', '--wait', '--pipe', '--collect', '-p', 'User=luna-web',
                    '-p', 'MemoryMax=30M', '-p', 'MemorySwapMax=0', '-p', 'RuntimeMaxSec=20',
                    '/usr/bin/python3', '-B', '-c',
                    "print('START', flush=True); x = b'x' * (80 << 20); print('DONE', flush=True)", timeout=40)
    result = memory_result(read('/sys/fs/cgroup/cgroup.controllers'), code, out)
    print('memory limit test: %s (exit code %s, output %r)' % (result, code, out[-200:]), flush=True)
    return result


def new_record(n):
    # fix = what was done when wlan0 was missing, such as ['driver:ng', 'chip:ok']. rsts = reset status of the Pi
    return {'n': n, 'ap_s': None, 'mode': None, 'tries': 0, 'drops': 0, 'fix': [], 'rsts': ''}


def load_state(text):
    """The saved state, or a new one when the file is missing or broken."""
    try:
        s = json.loads(text or '{}')
        ok = isinstance(s, dict) and isinstance(s.get('boots', 0), int) and isinstance(s.get('history', []), list) \
            and isinstance(s.get('auto_reboots', 0), int) \
            and all(isinstance(h, dict) and {'n', 'ap_s', 'mode', 'tries', 'drops'} <= set(h)
                    and isinstance(h.get('fix', []), list) for h in s.get('history', []))
        if not ok:
            return {}
        s['history'] = [{**new_record(0), **h} for h in s.get('history', [])]   # add the fields of newer versions
        return s
    except ValueError:
        return {}


def next_boot(state, boot_id):
    """Count a boot once, even when this program is started again in the same boot."""
    if state.get('boot_id') == boot_id and state.get('history'):
        return False
    state['boot_id'] = boot_id
    state['boots'] = state.get('boots', 0) + 1
    state['history'] = (state.get('history', []) + [new_record(state['boots'])])[-HISTORY:]
    return True


def may_reboot(state, zero2w, ap_was_up, forced=False):
    """An automatic restart is allowed only on a Pi Zero 2 W, before the access point was up (or in the test of the
    recovery), and at most MAX_REBOOTS times in a row."""
    return zero2w and (forced or not ap_was_up) and state.get('auto_reboots', 0) < MAX_REBOOTS


class Net:
    def __init__(self):
        self.chip = WifiChip()
        self.state = load_state(read(STATE_FILE))
        self.prev_kept = not next_boot(self.state, read('/proc/sys/kernel/random/boot_id', '?'))
        self.now = self.state['history'][-1]
        self.ssid, self.error, self.stop = '', '', False
        self.mem_limit = ''   # result of memory_test(). Empty = not tested yet
        self.state.setdefault('auto_reboots', 0)
        if not self.now['rsts']:
            c, o = run('vcgencmd', 'get_rsts', timeout=5)
            self.now['rsts'] = o[-40:] if c == 0 else '?'

    def save(self):
        try:
            write_atomic(STATE_FILE, json.dumps(self.state))
            return True
        except OSError as e:
            print('cannot save the state:', e, flush=True)
            return False

    def note(self, text):
        if len(self.now['fix']) < 12:
            self.now['fix'].append(text)
        print('Wi-Fi chip: ' + text, flush=True)
        self.save()

    def fix_chip(self):
        """wlan0 is missing: try to start the Wi-Fi chip again. True when wlan0 is back."""
        print('%s is missing. Trying to start the Wi-Fi chip again' % IFACE, flush=True)
        for step in CHIP_STEPS:
            if self.stop:
                return False
            result = self.chip.reload_driver() if step == 'driver' else self.chip.power_cycle_chip()
            self.note(step + ':' + word(result))
            if self.chip.present():
                return True
        return False

    def reboot(self, forced=False):
        """Restart the Pi when it is allowed and the count could be saved. Then wait for the shutdown."""
        if self.stop or not may_reboot(self.state, self.chip.is_zero2w(), self.now['ap_s'] is not None, forced):
            return
        count = self.state['auto_reboots'] + 1
        self.state['auto_reboots'] = count
        self.note('reboot')
        # Read the count back from the card: without it the Pi could restart again and again
        if not self.save() or load_state(read(STATE_FILE)).get('auto_reboots') != count:
            print('the count could not be saved: no restart', flush=True)
            return
        st = self.status(False)
        self.write_status(st)
        self.write_log('before automatic restart %d of %d' % (count, MAX_REBOOTS), st)
        self.write_fail_log(st)
        run('systemctl', '--no-block', 'reboot')
        for _ in range(180):
            if self.stop:
                return
            time.sleep(1)

    def self_test(self):
        """Started from the page: try both ways to start the chip again while it works."""
        print('test of the Wi-Fi recovery', flush=True)
        test = self.state['wifitest'] = {'boot': self.state['boots'], 'result': 'running'}
        self.save()
        run('nmcli', 'connection', 'down', 'id', CON, timeout=40)
        for name, step in (('driver', self.chip.reload_driver), ('chip', self.chip.power_cycle_chip)):
            t = time.monotonic()
            test[name] = word(step())
            test[name + '_s'] = round(time.monotonic() - t, 1)
            print('test %s: %s in %s s' % (name, test[name], test[name + '_s']), flush=True)
            self.save()
            if not self.chip.present():
                break
        t = time.monotonic()
        up = self.bring_up()
        test['ap'], test['ap_s'] = word(up), round(time.monotonic() - t, 1)
        test['result'] = 'ok' if up and test.get('driver') == 'ok' and test.get('chip') == 'ok' else 'ng'
        self.save()
        self.write_log('after the test of the Wi-Fi recovery', self.status(up))
        if not up and not self.chip.present():
            self.reboot(forced=True)
        return up

    def ap_ok(self):
        c, o = run('iw', 'dev', IFACE, 'info', timeout=10)
        if c or 'type AP' not in o:
            return False
        c, o = run('ip', '-4', '-o', 'addr', 'show', 'dev', IFACE, timeout=10)
        return c == 0 and (' ' + ADDRESS + '/') in o

    def start_ap(self, secure):
        self.ssid = ssid_for(read('/sys/class/net/%s/address' % IFACE), secure)
        run('nmcli', 'connection', 'delete', 'id', CON)   # an old one from before a restart of this program, if any
        c, o = run('nmcli', 'connection', 'add', 'save', 'no', *profile_args(self.ssid, secure))
        if c == 0:
            c, o = run('nmcli', '-w', '40', 'connection', 'up', 'id', CON, 'ifname', IFACE, timeout=50)
        if c == 0:
            for _ in range(10):
                if self.ap_ok():
                    return True
                time.sleep(1)
            o = 'NetworkManager reported success, but the access point is not up'
        self.error = hide(o)[-300:]
        print('AP failed (%s): %s' % ('WPA2' if secure else 'open', self.error), flush=True)
        return False

    def bring_up(self):
        for _ in range(60):   # wait for NetworkManager
            if self.stop:
                return False
            if run('nmcli', '-t', '-f', 'RUNNING', 'general')[1] == 'running':
                break
            time.sleep(1)
        else:
            self.error = 'NetworkManager did not start within 60 s'
            print(self.error, flush=True)
            return False
        # Normally wlan0 is there before this program starts
        for _ in range(15):
            if self.stop or self.chip.present():
                break
            time.sleep(1)
        if self.stop:
            return False
        if not self.chip.present():
            back = self.fix_chip()
            if self.stop:
                return False
            if not back:
                self.error = 'the Wi-Fi chip (%s) was not found' % IFACE
                print(self.error, flush=True)
                self.reboot()
                self.write_fail_log(self.status(False))
                return False
            self.write_fail_log(self.status(False))
            time.sleep(2)
        # Wi-Fi is off in the official image until a country is set. The country is on the kernel command line
        run('rfkill', 'unblock', 'wifi')
        run('nmcli', 'radio', 'wifi', 'on')
        for _ in range(20):   # until NetworkManager can use the Wi-Fi (30 = disconnected, 100 = connected)
            if self.stop or run('nmcli', '-g', 'GENERAL.STATE', 'device', 'show', IFACE)[1].split(' ')[0] in ('30', '100'):
                break
            time.sleep(1)
        for secure in [True] * TRIES + [False]:
            if self.stop:
                return False
            self.now['tries'] += 1
            if self.start_ap(secure):
                self.error = ''
                self.state['auto_reboots'] = 0
                self.now['mode'] = 'WPA2' if secure else 'OPEN'
                if self.now['ap_s'] is None:
                    self.now['ap_s'] = uptime()
                print('AP is up: %s (%s), %s s after power on' % (self.ssid, self.now['mode'], uptime()), flush=True)
                return True
            time.sleep(3)
        return False

    def clients(self):
        leases = parse_leases(read(LEASES))
        out = []
        for mac, sig in parse_stations(run('iw', 'dev', IFACE, 'station', 'dump', timeout=10)[1]):
            ip, name = leases.get(mac, ('', ''))
            out.append({'ip': ip, 'name': name, 'signal': sig})
        return out

    def status(self, up):
        mem = dict(re.findall(r'(?m)^(\w+):\s+(\d+)', read('/proc/meminfo')))
        temp = read('/sys/class/thermal/thermal_zone0/temp')
        s = os.statvfs('/')
        return {'version': VERSION, 'release': read('/etc/luna-release'), 'model': read('/proc/device-tree/model', '?'),
                'up': up, 'ssid': self.ssid, 'mode': self.now['mode'] if up else None, 'address': ADDRESS, 'error': self.error,
                'boots': self.state['boots'], 'ap_s': self.now['ap_s'], 'tries': self.now['tries'], 'drops': self.now['drops'],
                'uptime': uptime(), 'mem_limit': self.mem_limit, 'fix': self.now['fix'], 'rsts': self.now['rsts'],
                'auto_reboots': self.state['auto_reboots'], 'wifitest': self.state.get('wifitest'),
                'mem_total_mb': int(mem.get('MemTotal', 0)) // 1024, 'mem_free_mb': int(mem.get('MemAvailable', 0)) // 1024,
                'disk_total_mb': s.f_blocks * s.f_frsize // 1048576, 'disk_free_mb': s.f_bavail * s.f_frsize // 1048576,
                'temp_c': round(int(temp) / 1000, 1) if temp.isdigit() else None,
                'history': self.state['history'], 'clients': self.clients() if up else []}

    def write_status(self, st):
        try:
            write_atomic(RUN_DIR + '/status.json', json.dumps(st))
        except OSError as e:
            print('cannot write the status:', e, flush=True)

    def console(self, up):
        """One message on the HDMI screen (English: the console has no Japanese font)."""
        if up:
            t = 'LUNA-Pi stage 0: Wi-Fi "%s" is ready. Open http://%s' % (self.ssid, ADDRESS)
        else:
            t = 'LUNA-Pi stage 0: Wi-Fi did NOT start. See %s on the SD card' % LOG_NAME
        try:
            with open('/dev/tty1', 'w') as f:
                f.write('\r\n\n*** %s ***\r\n\n' % t)
        except OSError:
            pass

    def write_fail_log(self, st):
        """Keep the log of a start without wlan0. One file for each boot."""
        name = 'LUNA_WIFI_FAIL_%03d.txt' % self.state['boots']
        try:
            if len([n for n in os.listdir(BOOT_DIR) if n.startswith('LUNA_WIFI_FAIL_') and n != name]) < FAIL_FILES:
                self.write_log('after the Wi-Fi chip was missing', st, name)
        except OSError as e:
            print('cannot write %s: %s' % (name, e), flush=True)

    def write_log(self, why, st, name=LOG_NAME):
        """Write the start-up log to the boot partition."""
        if not os.path.ismount(BOOT_DIR):
            print('the boot partition is not mounted: no log', flush=True)
            return
        out = ['LUNA-Pi stage 0: start-up log',
               'Written %s, %s s after power on. (The clock is not set on a Pi without internet)' % (why, uptime()), '']
        out += ['%s: %s' % (k, v) for k, v in st.items() if k not in ('history', 'clients')]
        out += ['clients: %d' % len(st['clients']), '',
                '--- boots (ap_s = seconds until the Wi-Fi was ready. None = it was not ready)']
        out += ['boot %(n)s: ap_s=%(ap_s)s mode=%(mode)s tries=%(tries)s drops=%(drops)s fix=%(fix)s rsts=%(rsts)s' % h for h in self.state['history']]
        for title, cmd in (
                ('kernel', ['uname', '-a']),
                ('start-up time', ['systemd-analyze']),
                ('failed units', ['systemctl', '--failed', '--no-legend', '--plain']),
                ('power and temperature (0x0 = no problem)', ['vcgencmd', 'get_throttled']),
                ('rfkill', ['rfkill']),
                ('country', ['iw', 'reg', 'get']),
                ('devices', ['nmcli', 'device']),
                ('Wi-Fi', ['iw', 'dev', IFACE, 'info']),
                ('connected devices (iw station dump)', ['iw', 'dev', IFACE, 'station', 'dump']),
                ('addresses', ['ip', '-4', 'addr']),
                ('cgroup controllers (memory limits need "memory")', ['cat', '/sys/fs/cgroup/cgroup.controllers']),
                ('kernel command line', ['cat', '/proc/cmdline']),
                ('disk', ['df', '-h', '/', BOOT_DIR])):
            out += ['', '--- ' + title, run(*cmd, timeout=15)[1]]
        units = [x for u in ('NetworkManager', 'wpa_supplicant', 'luna-net', 'luna-web', 'luna-power') for x in ('-u', u)]
        out += ['', '--- log of NetworkManager, Wi-Fi and LUNA',
                run('journalctl', '-b', '--no-pager', '-o', 'short-monotonic', '-n', '350', *units, timeout=20)[1],
                '', '--- kernel log (Wi-Fi, SD card, power, memory)']
        k = run('journalctl', '-b', '-k', '--no-pager', '-o', 'short-monotonic', timeout=20)[1]
        want = re.compile(r'brcm|cfg80211|ieee80211|wlan|mmc|EXT4|FAT-fs|voltage|throttl|out of memory|oom', re.I)
        out += [x for x in k.splitlines() if want.search(x)][-120:]
        path = os.path.join(BOOT_DIR, name)
        try:
            if name == LOG_NAME and not self.prev_kept:
                if os.path.exists(path):
                    os.replace(path, os.path.join(BOOT_DIR, PREV_NAME))
                self.prev_kept = True
            write_atomic(path, hide('\n'.join(out))[:400000] + '\n', newline='\r\n', encoding='utf-8-sig')
            os.sync()
        except OSError as e:
            print('cannot write the log:', e, flush=True)

    def main(self):
        signal.signal(signal.SIGTERM, lambda *a: setattr(self, 'stop', True))
        self.save()
        up = self.bring_up()
        self.save()
        st = self.status(up)
        self.write_status(st)
        self.console(up)
        self.write_log('after the start', st)
        if not self.stop:
            self.mem_limit = memory_test()
            st = self.status(up)
            self.write_status(st)
        started, retry_at, second, tick = time.monotonic(), time.monotonic() + 60, False, 0
        while not self.stop:
            time.sleep(1)
            tick += 1
            if tick % 3:
                continue
            if os.path.exists(TEST_REQUEST):
                try:
                    os.remove(TEST_REQUEST)
                except OSError as e:   # without this, the test would start again and again
                    print('cannot remove the request:', e, flush=True)
                else:
                    up = self.self_test()
                    retry_at = time.monotonic() + 60
            was, up = up, self.ap_ok()
            if was and not up:
                self.now['drops'] += 1
                print('the AP stopped. Starting it again', flush=True)
            if not up and (was or time.monotonic() >= retry_at):
                up = self.bring_up()
                retry_at = time.monotonic() + 60
                self.save()
                self.write_log('after trying to start the Wi-Fi again', self.status(up))
            st = self.status(up)
            self.write_status(st)
            if not second and time.monotonic() - started > 180:
                second = True
                self.write_log('3 minutes after the start', st)
        self.save()
        self.write_log('when this program was stopped', st)


def main():
    if '--print-profile' in sys.argv:   # the build uses this to check the settings with the nmcli of the image
        for secure in (True, False):
            c, o = run('nmcli', '--offline', 'connection', 'add', *profile_args(ssid_for('00:11:22:33:ab:cd', secure), secure))
            print(hide(o))
            if c:
                return c
        return 0
    Net().main()
    return 0


if __name__ == '__main__':
    sys.exit(main())
