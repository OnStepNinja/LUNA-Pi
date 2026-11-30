# LUNA-Pi (stage 0: Wi-Fi test image)

An experiment for LUNA on Raspberry Pi. **This is a test, not a product.** It only checks that a Raspberry Pi Zero 2 W can

- start its own Wi-Fi network without SSH or any commands,
- show one web page at `http://192.168.44.1`,
- write a start-up log that can be read on a Windows PC (`LUNA_BOOT_LOG.txt` on the boot partition).

LUNA Base itself is not in this repository.

The image is the official **Raspberry Pi OS Lite (64-bit)** with the files in `rootfs/` added. The official image and its SHA-256 are pinned in `build/base-image.env`. Images are built by GitHub Actions, only when started by hand, and are kept for 3 days.

## How to use the test image

1. Write `luna-pi-stage0-*.img.xz` to a microSD card (16 GB or larger) with Raspberry Pi Imager ("Use custom"). Do not use its settings. **Everything on the card is erased.**
2. Put the card in the Pi and switch it on. The first start takes longer.
3. Connect a phone or PC to the Wi-Fi `LUNA-PI-xxxx`. The password is `luna-pi-test` (a public test password).
   If you see `LUNA-PI-xxxx-OPEN` instead, WPA2 did not start and the network has no password.
4. Stay connected even if the phone says that there is no internet, and open `http://192.168.44.1`.
5. Use "Shut down" on the page before you unplug the power.

The Wi-Fi country is set to Japan (`JP`) in `build/base-image.env`. Anyone connected to this Wi-Fi can restart the Pi.

Do not use the test image on a network you do not trust, and do not keep important data on the SD card.

## License

The files in this repository: see `LICENSE`. Raspberry Pi OS and its packages keep their own licenses. Their license files are in the image under `/usr/share/doc/*/copyright`, and the sources are provided by [Raspberry Pi](https://archive.raspberrypi.com/debian/) and [Debian](https://www.debian.org/distrib/packages).

Raspberry Pi is a trademark of Raspberry Pi Ltd. This project is not affiliated with or endorsed by Raspberry Pi Ltd.
