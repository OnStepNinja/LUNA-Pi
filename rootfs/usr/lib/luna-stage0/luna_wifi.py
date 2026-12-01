# luna_wifi.py - LUNA-Pi stage 0: starts the Wi-Fi chip again when wlan0 is missing. Used by luna_net.py (root)
#
# History:
#   0.0.4  2026-12-01  first version. On one start from power-off, a Pi Zero 2 W had no wlan0:
#                      "brcmf_sdio_verifymemory: Downloaded RAM image is corrupted", "dongle image file download failed"
#
# - reload_driver():    unloads the Wi-Fi driver (brcmfmac) and loads it again
# - power_cycle_chip(): also disconnects the SD host of the Wi-Fi chip and switches the power signal of the chip
#                       (GPIO41 "WL_ON") off and on. The kernel does not do this for the Zero 2 W (no mmc-pwrseq)
# - Results: True = wlan0 is back, False = it is not, None = skipped (not a Zero 2 W, or something is not as expected)
# - Only for the Pi Zero 2 W. The SD card uses another driver (sdhost-bcm2835). A host with a disk on it is never touched
# - The risky commands run without waiting forever: a command that hangs in the kernel cannot be stopped
import glob, os, re, subprocess, time

IFACE = 'wlan0'
MODEL = 'raspberrypi,model-zero-2-w'
WL_ON = '41'
DRIVER = 'mmc-bcm2835'
MODULES = ('brcmfmac_wcc', 'brcmfmac_cyw', 'brcmfmac_bca', 'brcmfmac')   # the first three use the last one


class WifiChip:
    def __init__(self, root='/', sleep=time.sleep):
        self.root, self.sleep = root, sleep

    def path(self, *p):
        return os.path.join(self.root, *p)

    def is_zero2w(self):
        try:
            with open(self.path('proc', 'device-tree', 'compatible'), 'rb') as f:
                return MODEL.encode() in f.read().split(b'\0')
        except OSError:
            return False

    def present(self):
        return os.path.exists(self.path('sys', 'class', 'net', IFACE))

    def wait(self, want, seconds):
        """Wait until wlan0 is there (want=True) or gone (want=False)."""
        for _ in range(seconds * 2):
            if self.present() == want:
                return True
            self.sleep(0.5)
        return self.present() == want

    def command(self, *cmd, timeout=15):
        """Run a command. Returns its exit code, or None when it did not finish in time (it is left alone)."""
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return 127
        for _ in range(timeout * 10):
            if p.poll() is not None:
                return p.returncode
            self.sleep(0.1)
        print('did not finish in %s s: %s' % (timeout, ' '.join(cmd)), flush=True)
        return None

    def host(self):
        """Name of the platform device of the Wi-Fi SD host, such as 3f300000.mmcnr. None when it is not safe to use."""
        base = self.path('sys', 'bus', 'platform', 'devices')
        try:
            names = [n for n in os.listdir(base) if re.fullmatch(r'[0-9a-f]+\.mmcnr', n)]
        except OSError:
            return None
        if len(names) != 1:
            return None
        if glob.glob(os.path.join(glob.escape(os.path.join(base, names[0])), 'mmc_host', '*', '*', 'block')):
            print('%s has a disk on it: not touched' % names[0], flush=True)
            return None
        return names[0]

    def bound(self, name):
        return os.path.exists(self.path('sys', 'bus', 'platform', 'drivers', DRIVER, name))

    def write(self, action, name):
        """Write the device name to the bind or unbind file of the driver."""
        return self.command('/bin/sh', '-c', 'printf %s "$1" > "$2"', 'sh', name,
                            self.path('sys', 'bus', 'platform', 'drivers', DRIVER, action)) == 0

    def wl_on_ready(self):
        """True only when GPIO41 is the WL_ON output, as expected on a Zero 2 W."""
        try:
            r = subprocess.run(['pinctrl', 'get', WL_ON], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return r.returncode == 0 and wl_on_line(r.stdout)

    def wl_on(self, high):
        return self.command('pinctrl', 'set', WL_ON, 'op', 'dh' if high else 'dl', timeout=5) == 0

    def unload(self):
        """Unload the driver. False when wlan0 does not go away (then nothing was proved)."""
        for m in MODULES:
            if self.command('modprobe', '-r', m) is None:
                return False
        return self.wait(False, 5)

    def load(self, seconds):
        return self.command('modprobe', 'brcmfmac') == 0 and self.wait(True, seconds)

    def reload_driver(self):
        if not self.is_zero2w():
            return None
        if not self.unload():
            return False
        return self.load(15)

    def power_cycle_chip(self):
        if not self.is_zero2w():
            return None
        name = self.host()
        if name is None or not self.wl_on_ready():
            return None
        if not self.unload():
            self.load(15)
            return False
        if self.bound(name) and not (self.write('unbind', name) and not self.bound(name)):
            self.load(15)
            return False   # the host is still in use: do not switch the power off
        try:
            off = self.wl_on(False)
            self.sleep(0.5)
        finally:
            on = self.wl_on(True)   # always on again
        self.sleep(0.5)
        bound = self.write('bind', name) and self.bound(name)
        return bool(self.load(20) and off and on and bound)


def wl_on_line(text):
    """Checks one line of "pinctrl get 41", such as: 41: op -- pn | hi // WL_ON/GPIO41 = output"""
    lines = text.strip().splitlines()
    return len(lines) == 1 and re.match(r'\s*41:\s+op\b', lines[0]) is not None and 'WL_ON' in lines[0]


def word(result):
    return {True: 'ok', False: 'ng', None: 'skip'}[result]
