#!/usr/bin/env python3
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUR_LEGACY_LIBXML2 = "https://aur.archlinux.org/lib32-libxml2-legacy.git"
CANON_MF3010_USB_ID = "04a9:2759"
DEFAULT_PRINTER = "Canon_MF3010"


def run(cmd, check=False, capture=True, env=None, user=None):
    full_cmd = cmd
    if user and os.geteuid() == 0:
        full_cmd = ["su", "-s", "/bin/bash", user, "-c", " ".join(shell_quote(c) for c in cmd)]
    return subprocess.run(
        full_cmd,
        text=True,
        capture_output=capture,
        check=check,
        env=env,
    )


def shell_quote(arg):
    return "'" + arg.replace("'", "'\"'\"'") + "'"


def read_os_release():
    data = {}
    p = Path("/etc/os-release")
    if not p.exists():
        return data
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k] = v.strip().strip('"').strip("'")
    return data


def is_arch():
    osr = read_os_release()
    tokens = [osr.get("ID", "")] + osr.get("ID_LIKE", "").split()
    return "arch" in {t.lower() for t in tokens if t}


def pkg_installed(name):
    return subprocess.run(
        ["pacman", "-Q", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode == 0


def find_aur_helper():
    for helper in ("yay", "paru"):
        if shutil.which(helper):
            return helper
    return None


def ldd_missing_libs(path):
    p = Path(path)
    if not p.exists():
        return []
    r = run(["ldd", str(p)])
    missing = []
    for line in r.stdout.splitlines():
        if "not found" in line:
            lib = line.strip().split("=>", 1)[0].strip()
            if lib:
                missing.append(lib)
    return sorted(set(missing))


def check_legacy_32_missing():
    targets = [
        "/usr/bin/cnpkbidi",
        "/usr/lib32/libcanonufr2.so.1.0.0",
    ]
    missing = []
    for t in targets:
        for lib in ldd_missing_libs(t):
            missing.append((t, lib))
    return missing


def check_modern_64_missing():
    targets = [
        "/usr/lib/cups/filter/pstoufr2cpca",
        "/usr/lib/cups/filter/rastertoufr2",
        "/usr/bin/cnpkbidi",
        "/usr/lib/libcanonufr2.so.1.0.0",
    ]
    missing = []
    for t in targets:
        for lib in ldd_missing_libs(t):
            if "lib32" not in t:
                missing.append((t, lib))
    return missing


def detect_mf3010_usb():
    r = run(["lsusb"])
    return CANON_MF3010_USB_ID.lower() in r.stdout.lower()


def find_mf3010_uri():
    r = run(["lpinfo", "-v"])
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            m = re.search(r"(usb://Canon/MF3010[^\s]*)", line)
            if m:
                return m.group(1)
        for line in r.stdout.splitlines():
            m = re.search(r"(cnusb:/dev/usb/lp\d+)", line)
            if m:
                return m.group(1)
    if Path("/usr/lib/cups/backend/cnusb").exists():
        r = run(["/usr/lib/cups/backend/cnusb"])
        for line in r.stdout.splitlines():
            m = re.search(r"(cnusb:/dev/usb/lp\d+)", line)
            if m:
                return m.group(1)
    return None


def find_mf3010_ppd():
    candidates = []
    r = run(["lpinfo", "-m"])
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            if "mf3010" in line.lower() and "ppd" in line.lower():
                candidates.append(line.split()[0])
    if candidates:
        for c in candidates:
            if "CNCUPSMF3010ZK" in c:
                return c
        return candidates[0]
    for p in (
        "/usr/share/cups/model/CNCUPSMF3010ZK.ppd.gz",
        "/usr/share/cups/model/CNCUPSMF3010ZK.ppd",
    ):
        if Path(p).exists():
            return p
    return None


def printer_exists(name):
    return subprocess.run(
        ["lpstat", "-p", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode == 0


def build_install_lib32_libxml2_legacy(dry_run, build_user):
    print("Need AUR package: lib32-libxml2-legacy (provides /usr/lib32/libxml2.so.2)")
    if dry_run:
        print(f"DRY-RUN: git clone --depth 1 {AUR_LEGACY_LIBXML2} <tmpdir>/lib32-libxml2-legacy")
        print("DRY-RUN: makepkg -d --nocheck --noconfirm")
        print("DRY-RUN: pacman -U --noconfirm lib32-libxml2-legacy-*.pkg.tar.zst && ldconfig")
        return True
    if not shutil.which("git") or not shutil.which("makepkg"):
        print("Error: git and makepkg are required to build lib32-libxml2-legacy.", file=sys.stderr)
        return False
    if os.geteuid() == 0 and not build_user:
        print("Error: run with sudo from a normal user account so makepkg can build safely.", file=sys.stderr)
        return False
    with tempfile.TemporaryDirectory(prefix="lanprint-libxml2-") as tmp:
        os.chmod(tmp, 0o755)
        if build_user and os.geteuid() == 0:
            run(["chown", f"{build_user}:{build_user}", tmp])
        repo_dir = Path(tmp) / "lib32-libxml2-legacy"
        r = run(["git", "clone", "--depth", "1", AUR_LEGACY_LIBXML2, str(repo_dir)], user=build_user)
        if r.returncode != 0:
            print(r.stderr.strip() or "git clone failed", file=sys.stderr)
            return False
        build_cmd = f"cd {shell_quote(str(repo_dir))} && makepkg -d --nocheck --noconfirm"
        if build_user and os.geteuid() == 0:
            r = subprocess.run(["su", "-s", "/bin/bash", build_user, "-c", build_cmd], text=True)
        else:
            r = subprocess.run(["bash", "-c", build_cmd], text=True)
        if r.returncode != 0:
            print("Error: makepkg failed for lib32-libxml2-legacy.", file=sys.stderr)
            return False
        pkgs = sorted(
            p for p in repo_dir.glob("lib32-libxml2-legacy-*.pkg.tar.*")
            if "-debug-" not in p.name
        )
        if not pkgs:
            print("Error: built package archive not found.", file=sys.stderr)
            return False
        cmd = ["pacman", "-U", "--noconfirm", str(pkgs[-1])]
        if os.geteuid() != 0:
            cmd = ["sudo"] + cmd
        r = subprocess.run(cmd)
        if r.returncode != 0:
            return False
        ld_cmd = ["ldconfig"] if os.geteuid() == 0 else ["sudo", "ldconfig"]
        subprocess.run(ld_cmd)
    return True


def install_pacman_packages(packages, dry_run):
    missing = [p for p in packages if not pkg_installed(p)]
    if not missing:
        print(f"Core packages already installed: {', '.join(packages)}")
        return True
    print(f"Installing missing Arch packages: {', '.join(missing)}")
    if dry_run:
        print(f"DRY-RUN: pacman -S --needed --noconfirm {' '.join(missing)}")
        return True
    cmd = ["pacman", "-S", "--needed", "--noconfirm"] + missing
    if os.geteuid() != 0:
        cmd = ["sudo"] + cmd
    return subprocess.run(cmd).returncode == 0


def install_aur_package(pkg, dry_run, build_user):
    helper = find_aur_helper()
    if dry_run:
        if helper:
            print(f"DRY-RUN: {helper} -S --needed --noconfirm {pkg}")
        else:
            print(f"DRY-RUN: install AUR package {pkg} (yay/paru not found)")
        return True
    if not helper:
        print(f"Error: no AUR helper (yay/paru) found. Install {pkg} manually from AUR.", file=sys.stderr)
        return False
    if os.geteuid() == 0 and build_user:
        r = subprocess.run(["su", "-s", "/bin/bash", build_user, "-c", f"{helper} -S --needed --noconfirm {pkg}"])
        return r.returncode == 0
    if os.geteuid() == 0:
        print(f"Error: run with sudo from a non-root user to install AUR package {pkg}.", file=sys.stderr)
        return False
    return subprocess.run([helper, "-S", "--needed", "--noconfirm", pkg]).returncode == 0


def main():
    parser = argparse.ArgumentParser(prog="setup-mf3010-arch.py")
    parser.add_argument("--printer", default=DEFAULT_PRINTER)
    parser.add_argument("--driver", choices=("auto", "modern", "legacy"), default="auto")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-share", action="store_true")
    parser.add_argument("--test-print", action="store_true")
    args = parser.parse_args()

    if not is_arch():
        print("Error: setup-mf3010-arch.py targets Arch Linux.", file=sys.stderr)
        print("For other distros, install CUPS + Avahi + Canon UFR II driver, then run scripts/install-host.sh.", file=sys.stderr)
        return 1

    build_user = os.environ.get("SUDO_USER") if os.geteuid() == 0 else None
    if not args.dry_run and os.geteuid() != 0:
        print("Error: this operation requires root privileges. Re-run with sudo.", file=sys.stderr)
        return 1

    core_pkgs = ["cups", "cups-filters", "ghostscript", "avahi", "usbutils", "git", "meson", "python"]
    if not install_pacman_packages(core_pkgs, args.dry_run):
        return 1

    has_legacy = pkg_installed("cndrvcups-lb-bin")
    has_modern = pkg_installed("cnrdrvcups-lb-bin") or pkg_installed("cnrdrvcups-lb")

    if not has_legacy and not has_modern:
        target_driver = "cndrvcups-lb-bin" if args.driver == "legacy" else "cnrdrvcups-lb-bin"
        if target_driver == "cnrdrvcups-lb-bin":
            install_pacman_packages(["libxml2-legacy"], args.dry_run)
        if not install_aur_package(target_driver, args.dry_run, build_user):
            return 1
        has_legacy = target_driver == "cndrvcups-lb-bin"
        has_modern = target_driver == "cnrdrvcups-lb-bin"
    else:
        if has_legacy:
            print("Detected Canon driver: cndrvcups-lb-bin")
        if has_modern:
            print("Detected Canon driver: cnrdrvcups-lb / cnrdrvcups-lb-bin")

    if has_legacy:
        missing32 = check_legacy_32_missing()
        if any("libxml2.so.2" in lib for _, lib in missing32) or (args.dry_run and not pkg_installed("lib32-libxml2-legacy")):
            if not build_install_lib32_libxml2_legacy(args.dry_run, build_user):
                return 1
        else:
            print("32-bit libxml2.so.2 check: OK")

    if has_modern:
        missing64 = check_modern_64_missing()
        if any("libxml2.so.2" in lib for _, lib in missing64):
            if not install_pacman_packages(["libxml2-legacy"], args.dry_run):
                return 1
        else:
            print("64-bit libxml2.so.2 check: OK")

    if args.dry_run:
        print("DRY-RUN: systemctl enable --now cups.socket cups.service avahi-daemon.service")
    else:
        run(["systemctl", "enable", "--now", "cups.socket", "cups.service", "avahi-daemon.service"])

    usb_present = detect_mf3010_usb()
    print(f"USB Canon MF3010 ({CANON_MF3010_USB_ID}): {'detected' if usb_present else 'not detected'}")

    if printer_exists(args.printer):
        print(f"CUPS queue already exists: {args.printer}")
        if args.dry_run:
            print(f"DRY-RUN: cupsenable {args.printer} && cupsaccept {args.printer}")
            print(f"DRY-RUN: lpadmin -p {args.printer} -o printer-is-shared=true && lpadmin -d {args.printer}")
        else:
            run(["cupsenable", args.printer])
            run(["cupsaccept", args.printer])
            run(["lpadmin", "-p", args.printer, "-o", "printer-is-shared=true"])
            run(["lpadmin", "-d", args.printer])
    else:
        uri = find_mf3010_uri()
        ppd = find_mf3010_ppd()
        if not uri or not ppd:
            print(f"Warning: cannot auto-create queue {args.printer} (uri={uri}, ppd={ppd}).")
            if not usb_present:
                print("Plug in and power on the Canon MF3010, then re-run this script.")
        else:
            if args.dry_run:
                print(f"DRY-RUN: lpadmin -p {args.printer} -E -v {uri} -m {ppd} -o printer-is-shared=true")
                print(f"DRY-RUN: lpadmin -d {args.printer}")
            else:
                r = run(["lpadmin", "-p", args.printer, "-E", "-v", uri, "-m", ppd, "-o", "printer-is-shared=true"])
                if r.returncode != 0:
                    print(r.stderr.strip(), file=sys.stderr)
                    return 1
                run(["lpadmin", "-d", args.printer])

    if not args.skip_share:
        share_cmd = [sys.executable, str(ROOT / "scripts" / "share-linux.py"), "--printer", args.printer]
        if args.dry_run:
            share_cmd.append("--dry-run")
        r = subprocess.run(share_cmd)
        if r.returncode != 0:
            return r.returncode

    if args.test_print:
        test_file = "/usr/share/cups/data/testprint"
        if args.dry_run:
            print(f"DRY-RUN: lp -d {args.printer} {test_file}")
        else:
            if not Path(test_file).exists():
                print(f"Error: test file not found: {test_file}", file=sys.stderr)
                return 1
            r = subprocess.run(["lp", "-d", args.printer, test_file])
            if r.returncode != 0:
                return r.returncode

    if not args.dry_run:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "doctor.py")])
    return 0


if __name__ == "__main__":
    sys.exit(main())
