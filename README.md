# LUNA-Pi (stage 0: Wi-Fi test image)

An experiment for LUNA on Raspberry Pi. **This is a test, not a product.** It only checks that a Raspberry Pi Zero 2 W can

- start its own Wi-Fi network without SSH or any commands,
- show one web page at `http://192.168.44.1`,
- write a start-up log that can be read on a Windows PC (`LUNA_BOOT_LOG.txt` on the boot partition).

LUNA Base itself is not in this repository.

The image is the official **Raspberry Pi OS Lite (64-bit)** with the files in `rootfs/` added. The official image and its SHA-256 are pinned in `build/base-image.env`. Images are built by GitHub Actions, only when started by hand, and are kept for 3 days.

Do not use the test image on a network you do not trust, and do not keep important data on the SD card.

## License

The files in this repository: see `LICENSE`. Raspberry Pi OS and its packages keep their own licenses. Their license files are in the image under `/usr/share/doc/*/copyright`, and the sources are provided by [Raspberry Pi](https://archive.raspberrypi.com/debian/) and [Debian](https://www.debian.org/distrib/packages).

Raspberry Pi is a trademark of Raspberry Pi Ltd. This project is not affiliated with or endorsed by Raspberry Pi Ltd.
