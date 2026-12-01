# test_stage0.py - tests that do not need a Pi:  python tests/test_stage0.py
# With --serve it only shows the test page with sample data (http://127.0.0.1:8794)
import http.client, json, os, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, '..', 'rootfs', 'usr', 'lib', 'luna-stage0')
sys.path.insert(0, LIB)
sys.dont_write_bytecode = True
import luna_net as net
import luna_wifi as wifi

PORT = 8794
HOST = '127.0.0.1:%d' % PORT
SAMPLE = {
    'version': '0.0.4', 'release': 'LUNA-Pi stage 0, 0.0.4 (sample)', 'model': 'Raspberry Pi Zero 2 W Rev 1.0 (sample)',
    'up': True, 'ssid': 'LUNA-PI-ABCD', 'mode': 'WPA2', 'address': '192.168.44.1', 'error': '', 'boots': 3, 'ap_s': 24.6,
    'tries': 1, 'drops': 0, 'uptime': 754.2, 'mem_limit': 'works', 'fix': ['driver:ng', 'chip:ok'], 'rsts': 'get_rsts=1000', 'auto_reboots': 0,
    'wifitest': {'boot': 3, 'result': 'ok', 'driver': 'ok', 'driver_s': 3.1, 'chip': 'ok', 'chip_s': 5.2, 'ap': 'ok', 'ap_s': 4.0}, 'mem_total_mb': 418, 'mem_free_mb': 262, 'disk_total_mb': 29300,
    'disk_free_mb': 26900, 'temp_c': 46.2,
    'history': [{'n': 1, 'ap_s': 41.3, 'mode': 'WPA2', 'tries': 1, 'drops': 0, 'fix': []},
                {'n': 2, 'ap_s': None, 'mode': None, 'tries': 0, 'drops': 0, 'fix': ['driver:ng', 'chip:ng', 'chip:ng', 'reboot']},
                {'n': 3, 'ap_s': 24.6, 'mode': 'WPA2', 'tries': 1, 'drops': 0, 'fix': ['driver:ng', 'chip:ok']}],
    'clients': [{'ip': '192.168.44.57', 'name': 'esp32-B580', 'signal': -48},
                {'ip': '192.168.44.80', 'name': '<img src=x onerror=alert(1)>', 'signal': None}]}


def start_web(run_dir):
    os.makedirs(os.path.join(run_dir, 'req'), exist_ok=True)
    env = {**os.environ, 'LUNA_PORT': str(PORT), 'LUNA_ADDRESS': '127.0.0.1', 'LUNA_RUN': run_dir}
    return subprocess.Popen([sys.executable, '-B', os.path.join(LIB, 'luna_web.py')], env=env)


def request(method, path, headers=None, body=None):
    c = http.client.HTTPConnection('127.0.0.1', PORT, timeout=5)
    c.putrequest(method, path, skip_host=True)
    h = {'Host': HOST, **(headers or {})}
    if body is not None:
        h.setdefault('Content-Length', str(len(body)))
    for k, v in h.items():
        c.putheader(k, v)
    c.endheaders(body)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, dict(r.getheaders()), data


class NetTest(unittest.TestCase):
    def test_ssid(self):
        self.assertEqual(net.ssid_for('b8:27:eb:12:ab:cd'), 'LUNA-PI-ABCD')
        self.assertEqual(net.ssid_for('b8:27:eb:12:ab:cd', False), 'LUNA-PI-ABCD-OPEN')
        for bad in ('', '00:00:00:00:00:00', 'x'):
            self.assertEqual(net.ssid_for(bad), 'LUNA-PI-0000')

    def test_profile(self):
        a = net.profile_args('S', True)
        self.assertEqual(len(a) % 2, 0)
        d = dict(zip(a[::2], a[1::2]))
        self.assertEqual(d['ipv4.addresses'], '192.168.44.1/24')
        self.assertEqual(d['wifi-sec.psk'], net.PASSWORD)
        self.assertTrue(8 <= len(net.PASSWORD) <= 63)
        self.assertFalse([x for x in net.profile_args('S', False) if 'wifi-sec' in x])

    def test_wps_is_off(self):
        a = net.profile_args('S', True)
        self.assertEqual(dict(zip(a[::2], a[1::2]))['wifi-sec.wps-method'], '1')

    def test_memory_result(self):
        on, off = 'cpuset cpu io memory pids', 'cpuset cpu io pids'
        for want, args in (('works', (on, 137, 'START')), ('works', (on, 255, 'START\nKilled')),
                           ('not working', (on, 0, 'START\nDONE')), ('off', (off, 0, 'START\nDONE')),
                           ('unknown', (on, 1, 'Failed to start transient service unit')), ('unknown', (on, 0, 'START')),
                           ('unknown', (on, 124, 'timeout after 40 s')), ('unknown', (off, 1, 'START')),
                           ('unknown', ('', 127, ''))):
            self.assertEqual(net.memory_result(*args), want, args)

    def test_hide(self):
        t = net.hide('a b8:27:eb:12:ab:cd B8-27-EB-12-AB-CD x_b8:27:eb:12:ab:cd ' + net.PASSWORD + ' 192.168.44.57')
        self.assertNotIn('27', t.replace('192.168.44.57', '').lower())
        self.assertNotIn(net.PASSWORD, t)
        self.assertIn('192.168.44.57', t)

    def test_parsers(self):
        self.assertEqual(net.parse_leases('1 AA:BB:CC:00:11:22 192.168.44.57 esp32 *\n2 aa:bb:cc:00:11:23 192.168.44.58 * *\nbad'),
                         {'aa:bb:cc:00:11:22': ('192.168.44.57', 'esp32'), 'aa:bb:cc:00:11:23': ('192.168.44.58', '')})
        self.assertEqual(net.parse_stations('Station aa:bb:cc:00:11:22 (on wlan0)\n\tsignal:  \t-48 [-48] dBm\n'
                                            'Station aa:bb:cc:00:11:23 (on wlan0)\n\trx bytes: 1\n'),
                         [('aa:bb:cc:00:11:22', -48), ('aa:bb:cc:00:11:23', None)])
        self.assertEqual(net.parse_stations(''), [])

    def test_boots(self):
        s = net.load_state('')
        self.assertTrue(net.next_boot(s, 'a'))
        self.assertFalse(net.next_boot(s, 'a'))   # the program was started again in the same boot
        s = net.load_state(json.dumps(s))
        for i in range(40):
            self.assertTrue(net.next_boot(s, 'b%d' % i))
        self.assertEqual((s['boots'], len(s['history']), s['history'][-1]['n']), (41, net.HISTORY, 41))

    def test_broken_state(self):
        for bad in ('{', '[]', '{"boots":"x"}', '{"history":[1]}', '{"history":[{"n":1}]}', 'null', '{"auto_reboots":"x"}'):
            s = net.load_state(bad)
            self.assertEqual(s, {}, bad)
            self.assertTrue(net.next_boot(s, 'a'))

    def test_write_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'log.txt')
            net.write_atomic(p, 'a\nb\n', newline='\r\n', encoding='utf-8-sig')
            net.write_atomic(p, 'c\nd\n', newline='\r\n', encoding='utf-8-sig')
            with open(p, 'rb') as f:
                self.assertEqual(f.read(), b'\xef\xbb\xbfc\r\nd\r\n')
            self.assertEqual(os.listdir(d), ['log.txt'])


    def test_old_state(self):
        s = net.load_state('{"boots":1,"history":[{"n":1,"ap_s":2,"mode":"WPA2","tries":1,"drops":0}]}')   # from 0.0.3
        self.assertEqual((s['history'][0]['fix'], s['history'][0]['rsts'], s['history'][0]['ap_s']), ([], '', 2))

    def test_may_reboot(self):
        for want, args in ((True, ({}, True, False)), (True, ({'auto_reboots': 1}, True, False)),
                           (False, ({'auto_reboots': 2}, True, False)), (False, ({'auto_reboots': 2}, True, False, True)),
                           (False, ({}, False, False)), (False, ({}, False, True, True)),
                           (False, ({}, True, True)), (True, ({}, True, True, True))):
            self.assertEqual(net.may_reboot(*args), want, args)


class FakeChip(wifi.WifiChip):
    """A Pi in a temporary folder ("_" instead of ":" in names, for Windows). "behave" says what works. self.did: the actions"""
    def __init__(self, root, behave=(), model=wifi.MODEL, pin=True):
        super().__init__(root, sleep=lambda s: None)
        self.behave, self.pin, self.did = set(behave), pin, []
        self.put('proc/device-tree/compatible', model + '\0brcm,bcm2837\0')
        self.put('sys/bus/platform/drivers/mmc-bcm2835/3f300000.mmcnr', '')
        self.put('sys/bus/platform/devices/3f300000.mmcnr/mmc_host/mmc1/mmc1_0001/type', 'SDIO')
        self.put('sys/bus/platform/devices/3f202000.mmc/mmc_host/mmc0/mmc0_0001/block/mmcblk0/size', '1')   # the SD card

    def put(self, p, text=None):
        p = self.path(*p.split('/'))
        if text is None:
            if os.path.exists(p):
                os.remove(p)
            return
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='ascii', newline='') as f:
            f.write(text)

    def wlan(self, on):
        self.put('sys/class/net/wlan0', '' if on else None)

    def command(self, *cmd, timeout=15):
        if cmd[0] == 'modprobe' and cmd[1] == '-r':
            self.did.append('unload ' + cmd[2])
            if 'hang' in self.behave:
                return None
            if cmd[2] == 'brcmfmac' and 'stuck' not in self.behave:
                self.wlan(False)
        elif cmd[0] == 'modprobe':
            self.did.append('load')
            if 'driver' in self.behave or ('chip' in self.behave and 'pin high' in self.did):
                self.wlan(True)
        elif cmd[0] == 'pinctrl':
            assert cmd[1:4] == ('set', '41', 'op'), cmd
            self.did.append('pin ' + {'dh': 'high', 'dl': 'low'}[cmd[4]])
        elif cmd[0] == '/bin/sh':
            name, path = cmd[-2:]
            assert name == '3f300000.mmcnr' and 'mmc-bcm2835' in path, cmd
            action = os.path.basename(path)
            self.did.append(action)
            if action not in self.behave:   # "unbind" in behave = unbind does not work
                self.put('sys/bus/platform/drivers/mmc-bcm2835/' + name, '' if action == 'bind' else None)
        else:
            raise AssertionError(cmd)
        return 0

    def wl_on_ready(self):
        return self.pin


class ChipTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def chip(self, *a, **k):
        return FakeChip(self.tmp.name, *a, **k)

    def test_driver(self):
        c = self.chip(['driver'])
        self.assertIs(c.reload_driver(), True)
        self.assertEqual(c.did[-2:], ['unload brcmfmac', 'load'])
        self.assertIs(self.chip([]).reload_driver(), False)

    def test_chip_order(self):
        c = self.chip(['chip'])
        self.assertIs(c.power_cycle_chip(), True)
        self.assertEqual(c.did[-6:], ['unload brcmfmac', 'unbind', 'pin low', 'pin high', 'bind', 'load'])
        self.assertIs(self.chip([]).power_cycle_chip(), False)

    def test_working_chip_must_go_away_first(self):
        c = self.chip(['driver', 'stuck'])
        c.wlan(True)
        self.assertIs(c.reload_driver(), False)
        self.assertIs(c.power_cycle_chip(), False)
        self.assertFalse([x for x in c.did if x.startswith('pin') or x in ('bind', 'unbind')])

    def test_no_power_off_when_unbind_fails(self):
        c = self.chip(['chip', 'unbind'])
        self.assertIs(c.power_cycle_chip(), False)
        self.assertFalse([x for x in c.did if x.startswith('pin')])
        self.assertEqual(c.did[-1], 'load')

    def test_hanging_command(self):
        c = self.chip(['hang'])
        self.assertIs(c.reload_driver(), False)
        self.assertIs(c.power_cycle_chip(), False)
        self.assertFalse([x for x in c.did if x.startswith('pin') or x in ('bind', 'unbind')])

    def test_nothing_is_touched(self):
        other = self.chip(['driver', 'chip'], model='raspberrypi,5-model-b')
        self.assertIsNone(other.reload_driver())
        self.assertIsNone(other.power_cycle_chip())
        wrong_pin = self.chip(['chip'], pin=False)
        self.assertIsNone(wrong_pin.power_cycle_chip())
        disk = self.chip(['chip'])
        disk.put('sys/bus/platform/devices/3f300000.mmcnr/mmc_host/mmc1/mmc1_0001/block/mmcblk0/size', '1')
        self.assertIsNone(disk.host())
        self.assertIsNone(disk.power_cycle_chip())
        self.assertEqual(other.did + wrong_pin.did + disk.did, [])

    def test_host_must_be_the_only_one(self):
        c = self.chip()
        self.assertEqual(c.host(), '3f300000.mmcnr')
        c.put('sys/bus/platform/devices/3f400000.mmcnr/uevent', '')
        self.assertIsNone(c.host())

    def test_pin_line(self):
        for want, line in ((True, '41: op dh pn | hi // WL_ON = output\n'), (True, '41: op -- pn | hi // WL_ON/GPIO41 = output\n'),
                           (False, '41: ip    pn | hi // WL_ON = input\n'), (False, '41: op dh pn | hi // GPIO41 = output\n'),
                           (False, '42: op dh pn | hi // WL_ON = output\n'), (False, ''),
                           (False, '41: op dh pn | hi // WL_ON = output\n42: op dh pn | hi // BT_ON = output\n')):
            self.assertEqual(wifi.wl_on_line(line), want, line)


class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.web = start_web(cls.tmp.name)
        for _ in range(50):
            try:
                request('GET', '/')
                return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError('the page did not start')

    @classmethod
    def tearDownClass(cls):
        cls.web.terminate()
        cls.web.wait()
        cls.tmp.cleanup()

    def setUp(self):
        self.req = os.path.join(self.tmp.name, 'req', 'request')
        if os.path.exists(self.req):
            os.remove(self.req)

    def power(self, body=b'reboot', **change):
        h = {'Origin': 'http://' + HOST, 'X-LUNA': '1'}
        for k, v in change.items():
            k = k.replace('_', '-')
            if v is None:
                h.pop(k, None)
            else:
                h[k] = v
        return request('POST', '/api/power', h, body)[0]

    def test_page_and_status(self):
        p = os.path.join(self.tmp.name, 'status.json')
        if os.path.exists(p):
            os.remove(p)
        self.assertEqual(request('GET', '/api/status')[0], 503)
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(SAMPLE, f)
        c, h, b = request('GET', '/api/status')
        self.assertEqual((c, json.loads(b)), (200, SAMPLE))
        c, h, b = request('GET', '/')
        self.assertEqual(c, 200)
        self.assertIn("default-src 'none'", h['Content-Security-Policy'])
        self.assertNotIn(b'innerHTML', b)
        for path in ('/../luna_net.py', '/luna_net.py', '/api/power', '/index.html'):
            self.assertEqual(request('GET', path)[0], 404, path)

    def test_wrong_host(self):
        for host in ('evil.example', '192.168.44.1', HOST + '.evil.example', ''):
            self.assertEqual(request('GET', '/', {'Host': host})[0], 421, host)
            self.assertEqual(self.power(Host=host), 421, host)
        self.assertFalse(os.path.exists(self.req))

    def test_power_refused(self):
        self.assertEqual(self.power(Origin=None), 403)
        self.assertEqual(self.power(Origin='http://evil.example'), 403)
        self.assertEqual(self.power(Origin='http://127.0.0.1:8080'), 403)   # another port of the same address
        self.assertEqual(self.power(X_LUNA=None), 403)
        for body in (b'halt', b'reboot;id', b'', b'\xff\xfe', b'x' * 17):
            self.assertEqual(self.power(body), 400, body)
        for n in ('-1', 'x', '99999999999'):
            self.assertEqual(self.power(Content_Length=n), 400, n)
        self.assertFalse(os.path.exists(self.req))

    def test_power_accepted(self):
        for body in (b'reboot', b'poweroff', b'wifitest'):
            self.assertEqual(self.power(body), 200)
            with open(self.req, 'rb') as f:
                self.assertEqual(f.read(), body)
            os.remove(self.req)


if __name__ == '__main__':
    if '--serve' in sys.argv:
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'status.json'), 'w', encoding='utf-8') as f:
                json.dump(SAMPLE, f)
            start_web(d).wait()
    else:
        unittest.main(verbosity=1)
