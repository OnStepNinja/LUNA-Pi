#!/bin/bash
# build.sh - makes the LUNA-Pi stage 0 image from the official Raspberry Pi OS Lite image
#   sudo build/build.sh        (arm64 Linux only: programs of the image are run in a chroot. Used by GitHub Actions)
# Result: work/luna-pi-stage0-<version>.img.xz and .sha256
#
# History:
#   2026-12-01  0.0.4: checks the tools and drivers of the Wi-Fi recovery
#   2026-11-30  0.0.3: turns on memory limits (cgroup) and checks that WPS is off
#   2026-11-30  systemd-firstboot is off (it could stop the start and wait for an answer). Stronger compression
#   2026-11-30  first version
set -euo pipefail
cd "$(dirname "$0")/.."
REPO=$PWD
. build/base-image.env
VERSION=$(sed -n "s/^VERSION = '\([0-9.]*\)'$/\1/p" rootfs/usr/lib/luna-stage0/luna_net.py)
[ -n "$VERSION" ] || { echo "no version"; exit 1; }
[ "$(uname -m)" = aarch64 ] || { echo "arm64 Linux is needed"; exit 1; }
NAME=luna-pi-stage0-$VERSION
IMG=$REPO/work/$NAME.img
B=$REPO/work/boot
R=$REPO/work/root
LOOP=

step() { echo; echo "##### $*"; }
cleanup() {
  set +e
  for m in "$R/mnt" "$R/proc" "$R/dev" "$B" "$R"; do mountpoint -q "$m" && umount "$m"; done
  [ -n "$LOOP" ] && losetup -d "$LOOP"
}
trap cleanup EXIT

step "official image"
mkdir -p "$B" "$R"
curl -fsSL --retry 3 -o work/base.img.xz "$BASE_URL"
echo "$BASE_SHA256  work/base.img.xz" | sha256sum -c -
xz -dc -T0 work/base.img.xz > "$IMG"
rm work/base.img.xz
LOOP=$(losetup -Pf --show "$IMG")
mount "${LOOP}p2" "$R"
mount "${LOOP}p1" "$B"

step "add the files of LUNA-Pi"
(cd rootfs && find . -type f -print0 | while IFS= read -r -d '' f; do
  mode=644; [ "${f##*/}" = luna-power ] && mode=755
  install -D -o root -g root -m "$mode" "$f" "$R/$f"
done)
echo "LUNA-Pi stage 0, $VERSION (${GITHUB_SHA:-local}), $BASE_NAME" | sed -E 's/\(([0-9a-f]{7})[0-9a-f]+\)/(\1)/' > "$R/etc/luna-release"
cat "$R/etc/luna-release"
chroot "$R" /usr/sbin/useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin luna-web

step "settings"
# Wi-Fi: the official image keeps it off until a country is set
sed -i -E "1s/\s*cfg80211\.ieee80211_regdom=\S*//; 1s/\s*$/ cfg80211.ieee80211_regdom=$WIFI_COUNTRY/" "$B/cmdline.txt"
# Memory limits: the boot firmware adds cgroup_disable=memory. These options come later on the line and turn it on again
sed -i -E '1s/\s*$/ cgroup_enable=memory cgroup_memory=1/' "$B/cmdline.txt"
cat "$B/cmdline.txt"
grep -qE ' cgroup_enable=memory cgroup_memory=1$' "$B/cmdline.txt"
if grep -H cgroup_disable "$B/cmdline.txt" "$B/config.txt"; then exit 1; fi
[ "$(grep -c . "$B/cmdline.txt")" = 1 ]   # must stay one line
sed -i 's/^WirelessEnabled=.*/WirelessEnabled=true/' "$R/var/lib/NetworkManager/NetworkManager.state"
grep -qx 'WirelessEnabled=true' "$R/var/lib/NetworkManager/NetworkManager.state"
# No first-boot questions, no cloud-init, no SSH, no mDNS, no automatic updates (there is no internet in this test)
touch "$R/etc/cloud/cloud-init.disabled"
for u in userconfig.service systemd-firstboot.service sshswitch.service ssh.service ssh.socket avahi-daemon.service avahi-daemon.socket \
         apt-daily.timer apt-daily-upgrade.timer; do
  systemctl --root="$R" disable "$u" 2>/dev/null || true
  rm -f "$R/etc/systemd/system/$u"
  ln -s /dev/null "$R/etc/systemd/system/$u"
done
systemctl --root="$R" enable luna-net.service luna-web.service luna-power.path

step "check: programs, units and the Wi-Fi settings, with the tools of the image"
mount -t proc proc "$R/proc"
mount --bind /dev "$R/dev"
mount --bind "$REPO" "$R/mnt"
mount -o remount,bind,ro "$R/mnt"
chroot "$R" /usr/bin/env PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B /mnt/tests/test_stage0.py
chroot "$R" /bin/sh -n /usr/lib/luna-stage0/luna-power
V=$(chroot "$R" /usr/bin/systemd-analyze --man=no verify /usr/lib/systemd/system/luna-net.service \
    /usr/lib/systemd/system/luna-web.service /usr/lib/systemd/system/luna-power.path 2>&1 || true)
echo "systemd-analyze verify: ${V:-no messages}"
if grep -q 'luna-' <<< "$V"; then exit 1; fi
P=$(chroot "$R" /usr/bin/python3 -B /usr/lib/luna-stage0/luna_net.py --print-profile)
echo "$P"
for want in mode=ap band=bg channel=6 powersave=2 key-mgmt=wpa-psk 'proto=rsn;' 'pairwise=ccmp;' 'group=ccmp;' pmf=1 wps-method=1 \
            method=shared ssid=LUNA-PI-ABCD ssid=LUNA-PI-ABCD-OPEN; do
  grep -qxF "$want" <<< "$P" || { echo "missing in the Wi-Fi profile: $want"; exit 1; }
done
[ "$(grep -cE '^address1=192\.168\.44\.1/24$' <<< "$P")" = 2 ] || { echo "wrong address"; exit 1; }
for t in pinctrl vcgencmd modprobe; do chroot "$R" /bin/sh -c "command -v $t" || { echo "missing: $t"; exit 1; }; done
K=$(basename "$(ls -d "$R"/usr/lib/modules/*-rpi-v8 | head -1)")   # the kernel of the Zero 2 W
for m in brcmfmac brcmfmac_wcc brcmfmac_cyw brcmfmac_bca; do
  echo "$m: $(chroot "$R" /usr/sbin/modinfo -k "$K" -F filename "$m")"
done
# Two different drivers: the Wi-Fi chip uses bcm2835-mmc (mmc-bcm2835), the SD card uses bcm2835 (sdhost-bcm2835)
for m in bcm2835-mmc bcm2835; do grep "/mmc/host/$m\.ko\$" "$R/usr/lib/modules/$K/modules.builtin" || { echo "missing in the kernel: $m"; exit 1; }; done
umount "$R/mnt" "$R/proc" "$R/dev"

step "check: start the system in a container (nothing is saved. There is no Wi-Fi chip here)"
build/boot-test.sh "$R" "$B" "$REPO/work"

step "check: no passwords, keys or unique IDs"
[ "$(cat "$R/etc/machine-id")" = uninitialized ]
if ls "$R"/etc/ssh/ssh_host_* 2>/dev/null; then exit 1; fi
if awk -F: '$2 !~ /^[*!]/ {print "has a password: " $1; bad = 1} END {exit !bad}' "$R/etc/shadow"; then exit 1; fi
[ -z "$(find "$R/etc/NetworkManager/system-connections" -type f)" ]
[ ! -e "$R/var/lib/luna-stage0" ]
if [ -n "$(find "$B" -maxdepth 1 -iname 'LUNA_*')" ]; then exit 1; fi
if find "$R/usr/lib/luna-stage0" -name '__pycache__' | grep .; then exit 1; fi
df -h "$R" "$B"

step "close and check the file systems"
sync
umount "$B" "$R"
fsck.vfat -n "${LOOP}p1"
e2fsck -fn "${LOOP}p2"
losetup -d "$LOOP"; LOOP=

step "compress"
time xz -T0 -9 "$IMG"
xz -t -T0 "$IMG.xz"
(cd work && sha256sum "$NAME.img.xz" | tee "$NAME.img.xz.sha256" && ls -l "$NAME.img.xz")
[ "$(stat -c %s "$IMG.xz")" -lt 2147483648 ]   # GitHub Releases: each file must be under 2 GiB
echo "name=$NAME.img.xz" >> "${GITHUB_OUTPUT:-/dev/null}"
