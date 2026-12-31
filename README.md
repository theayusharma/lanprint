# lanprint

Share a USB printer (including the Canon MF3010) from a Linux host over your local Wi-Fi using CUPS + Avahi (IPP, AirPrint, Mopria), and print from any other device on the same network including Android Termux, Linux, macOS, and Windows.

## What is included

- `scripts/setup-mf3010-arch.py` - Reproducible end-to-end Canon MF3010 setup on Arch Linux (packages, `lib32-libxml2-legacy` / `libxml2-legacy`, CUPS queue, LAN sharing, `doctor.py` check, optional `--test-print`).
- `scripts/bootstrap.sh` - Single entrypoint that detects Android Termux, Arch Linux (`--mf3010`), or another Linux host.
- `scripts/share-linux.py` and `scripts/install-host.sh` - Safely configures CUPS + Avahi LAN sharing (`@LOCAL` only, keeping `/admin` localhost-only), backs up `/etc/cups/cupsd.conf`, validates with `cupsd -t`, enables services, shares the printer, and adds private-LAN firewall rules (`ufw` / `firewalld`).
- `scripts/doctor.py` - Read-only diagnostic script for USB detection, CUPS/Avahi services, Canon MF3010 driver shared library checks (`libxml2.so.2`), listening ports, and mDNS advertisement.
- `client/ipp_print.py` - Zero-dependency Python 3 RFC 8011 IPP client (`discover`, `status`, `print`, `jobs`). Works on Android Termux, Linux, macOS, and Windows without root or CUPS.
- `client/ipp-print.ts` - Zero-dependency Bun TypeScript IPP client with the same subcommands (`bun run discover`, `bun run status`, `bun run print`, `bun run jobs`).
- `scripts/termux-setup.sh` - No-root setup helper for Android Termux that installs `lanprint` into `$PREFIX/bin/lanprint`.
- `tests/ipp.test.ts` - Unit and end-to-end tests against a mock IPP server for both the Bun and Python clients (`bun test`).

## 1. Reproducible setup

Use the single bootstrap entrypoint on any device:

```bash
sudo ./scripts/bootstrap.sh --mf3010 --test-print
```

- On **Arch Linux** with `--mf3010`, it runs `scripts/setup-mf3010-arch.py` to install missing packages, fix `libxml2.so.2` (`lib32-libxml2-legacy` for legacy `cndrvcups-lb-bin` or `libxml2-legacy` for 64-bit `cnrdrvcups-lb-bin`), create/enable the `Canon_MF3010` queue, enable LAN sharing, run `scripts/doctor.py`, and optionally print a test page.
- On **any other Linux host**, it runs `scripts/install-host.sh` to share an existing CUPS printer on your Wi-Fi.
- On **Android Termux**, it runs `scripts/termux-setup.sh` without root.

Preview changes safely with `--dry-run` (no root required):

```bash
python3 scripts/setup-mf3010-arch.py --dry-run
```

## 2. Host setup (Linux connected to the USB printer)

Diagnose your printer and driver first:

```bash
python3 scripts/doctor.py
```

Preview changes without modifying the system:

```bash
python3 scripts/share-linux.py --dry-run
```

Enable LAN sharing (auto-detects the default or only printer, or pass `--printer NAME`):

```bash
sudo ./scripts/install-host.sh --printer Canon_MF3010
```

Check sharing status or revert changes:

```bash
python3 scripts/share-linux.py --status
sudo python3 scripts/share-linux.py --disable
```

### Canon MF3010 on Arch Linux

If the Canon MF3010 accepts jobs in CUPS and completes with `total 0` and no physical printout:

- Check `scripts/doctor.py` output for missing `libxml2.so.2`.
- Legacy 32-bit driver `cndrvcups-lb-bin` (`3.70-2`) needs `lib32-libxml2-legacy` from the AUR so `/usr/lib32/libxml2.so.2` exists for `/usr/bin/cnpkbidi` and `/usr/lib32/libcanonufr2.so.1.0.0`.
- Newer 64-bit native driver `cnrdrvcups-lb-bin` (`6.x`) uses 64-bit `libxml2-legacy` from Arch `extra` (and `libjpeg6-turbo` from the AUR) without 32-bit libraries.
- Ensure `cups.service` and `cups.socket` are enabled (`sudo systemctl enable --now cups.service cups.socket`).

## 3. Printing from other devices on the same Wi-Fi

Once the host is sharing the printer:

- **Android (GUI)**: Open **Settings -> Connected devices -> Connection preferences -> Printing -> Default Print Service** (or Mopria Print Service). The printer appears automatically over mDNS (`_ipp._tcp`).
- **iOS / macOS**: Open Share -> Print (AirPrint discovers `_universal._sub._ipp._tcp` automatically when CUPS advertises `URF=`).
- **Windows 10/11**: Settings -> Bluetooth & devices -> Printers & scanners -> Add device, or add manually via `http://<host-ip>:631/printers/Canon_MF3010` with Microsoft IPP Class Driver.
- **Linux**: Auto-discovered via Avahi, or add `ipp://<host-ip>:631/printers/Canon_MF3010`.

## 4. Printing from Android Termux (no root)

```bash
./scripts/termux-setup.sh --url ipp://<host-ip>:631/printers/Canon_MF3010
lanprint discover
lanprint status --url ipp://<host-ip>:631/printers/Canon_MF3010
lanprint print --url ipp://<host-ip>:631/printers/Canon_MF3010 ~/storage/downloads/file.pdf
lanprint jobs --url ipp://<host-ip>:631/printers/Canon_MF3010
```

Termux discovery works without Avahi by scanning TCP port 631 on the local `/24` subnet and querying IPP directly.

### Can you plug the Canon MF3010 directly into an Android phone via USB OTG?

Not reliably without root and a Linux `glibc` container:

- The Canon MF3010 is a host-based UFR II LT printer (it does not accept raw PDF, PostScript, PCL, or IPP over USB).
- Canon's Linux ARM64 driver binaries target GNU/Linux `glibc`, not Android's Bionic libc used by Termux.
- Android does not expose `/dev/usb/lp0` to non-root apps; `termux-usb` only hands a USB file descriptor to custom `libusb` code, not to CUPS's `usb` backend.

To keep printing available from Termux and every device on Wi-Fi without keeping your laptop on, attach the MF3010 to any low-power Linux host (for example a 64-bit Raspberry Pi running CUPS + `cnrdrvcups-lb` and `scripts/install-host.sh`).

## 5. Using the Bun client

```bash
bun test
bun run discover
bun run status -- --url ipp://<host-ip>:631/printers/Canon_MF3010
bun run print -- --url ipp://<host-ip>:631/printers/Canon_MF3010 ./file.pdf
bun run jobs -- --url ipp://<host-ip>:631/printers/Canon_MF3010
```

## Security notes

- `scripts/share-linux.py` adds `Allow @LOCAL` only to `<Location />` and keeps `<Location /admin>`, `<Location /admin/conf>`, and `<Location /admin/log>` restricted to localhost.
- Firewall rules only allow TCP `631` and UDP `5353` from private RFC 1918 LAN subnets (`192.168.0.0/16`, `10.0.0.0/8`, `172.16.0.0/12`) plus mDNS multicast (`224.0.0.251:5353/udp`).
- Note that `mDNS` does not cross VLANs or guest Wi-Fi isolation without an mDNS reflector; clients on the same LAN can still print directly using the host IP URL.
