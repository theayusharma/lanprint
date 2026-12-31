#!/usr/bin/env python3
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys

CANON_PACKAGES = ("cndrvcups-lb-bin", "cnrdrvcups-lb-bin", "cnrdrvcups-lb")
CANON_PATHS = (
    "/usr/bin/cnpkbidi",
    "/usr/lib32/libcanonufr2.so.1.0.0",
    "/usr/lib/cups/filter/pstoufr2cpca",
)
CANON_GLOBS = (
    "/usr/lib32/libcanon*.so*",
    "/usr/lib/libcanon*.so*",
    "/usr/lib/cups/filter/*ufr*",
    "/usr/lib/cups/filter/*canon*",
)
SERVICES = ("cups.service", "cups.socket", "avahi-daemon.service")


def run_cmd(args, timeout=15):
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"command not found: {args[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"command timed out: {' '.join(args)}"


def check_usb_devices():
    issues = []
    if shutil.which("lsusb") is None:
        return {"available": False, "canon_devices": [], "mf3010_detected": False}, ["lsusb not installed"]
    rc, out, err = run_cmd(["lsusb"])
    if rc != 0:
        return {"available": True, "error": (err or out).strip(), "canon_devices": [], "mf3010_detected": False}, ["lsusb failed"]
    canon = []
    mf3010 = False
    for line in out.splitlines():
        if "04a9:2759" in line.lower():
            canon.append(line.strip())
            mf3010 = True
        elif "04a9:" in line.lower() or "canon" in line.lower() or "printer" in line.lower():
            canon.append(line.strip())
    if not mf3010:
        issues.append("Canon MF3010 (04a9:2759) not detected on USB")
    return {"available": True, "canon_devices": canon, "mf3010_detected": mf3010}, issues


def check_cnusb():
    path = "/usr/lib/cups/backend/cnusb"
    if not os.path.exists(path):
        return {"present": False, "output": ""}, []
    rc, out, err = run_cmd([path], timeout=10)
    output = (out or err).strip()
    issues = []
    if rc != 0:
        issues.append(f"{path} exited with code {rc}")
    elif not output:
        issues.append(f"{path} returned no devices")
    return {"present": True, "rc": rc, "output": output}, issues


def check_services():
    results = {}
    issues = []
    if shutil.which("systemctl") is None:
        return results, ["systemctl not available"]
    for unit in SERVICES:
        _, enabled, _ = run_cmd(["systemctl", "is-enabled", unit])
        _, active, _ = run_cmd(["systemctl", "is-active", unit])
        e_val = enabled.strip() or "unknown"
        a_val = active.strip() or "unknown"
        results[unit] = {"enabled": e_val, "active": a_val}
        if e_val not in ("enabled", "static", "indirect", "alias"):
            issues.append(f"{unit} is not enabled ({e_val})")
        if a_val != "active":
            issues.append(f"{unit} is not active ({a_val})")
    return results, issues


def check_canon_packages():
    found = {}
    manager = None
    if shutil.which("pacman") is not None:
        manager = "pacman"
        for pkg in CANON_PACKAGES:
            rc, out, _ = run_cmd(["pacman", "-Q", pkg])
            if rc == 0:
                found[pkg] = out.strip()
    elif shutil.which("dpkg-query") is not None:
        manager = "dpkg"
        for pkg in CANON_PACKAGES:
            rc, out, _ = run_cmd(["dpkg-query", "-W", "-f=${Package} ${Version}\n", pkg])
            if rc == 0 and out.strip():
                found[pkg] = out.strip()
    elif shutil.which("rpm") is not None:
        manager = "rpm"
        for pkg in CANON_PACKAGES:
            rc, out, _ = run_cmd(["rpm", "-q", pkg])
            if rc == 0:
                found[pkg] = out.strip()
    issues = []
    if not found:
        issues.append(f"No Canon UFR II driver package found (checked: {', '.join(CANON_PACKAGES)})")
    return {"manager": manager, "installed": found}, issues


def elf_bits(path):
    try:
        with open(path, "rb") as fh:
            header = fh.read(5)
        if len(header) >= 5 and header[:4] == b"\x7fELF":
            if header[4] == 1:
                return 32
            if header[4] == 2:
                return 64
    except OSError:
        pass
    if "/lib32/" in path:
        return 32
    return 64


def collect_canon_binaries():
    seen_real = set()
    targets = []
    candidates = list(CANON_PATHS)
    for pattern in CANON_GLOBS:
        candidates.extend(sorted(glob.glob(pattern)))
    for path in candidates:
        if not os.path.isfile(path):
            continue
        real = os.path.realpath(path)
        if real in seen_real:
            continue
        seen_real.add(real)
        targets.append(path)
    return targets


def check_canon_ldd():
    results = []
    issues = []
    fixes = []
    if shutil.which("ldd") is None:
        return {"available": False, "binaries": [], "fixes": []}, ["ldd not available"]
    for path in collect_canon_binaries():
        bits = elf_bits(path)
        rc, out, err = run_cmd(["ldd", path])
        missing = []
        xml2_line = ""
        for line in (out + "\n" + err).splitlines():
            stripped = line.strip()
            if "libxml2.so.2" in stripped:
                xml2_line = stripped
            if "not found" in stripped:
                lib_name = stripped.split("=>", 1)[0].strip()
                missing.append(lib_name)
                if lib_name == "libxml2.so.2":
                    fix_pkg = "lib32-libxml2-legacy" if bits == 32 else "libxml2-legacy"
                    fix_msg = f"Install {fix_pkg} to satisfy {bits}-bit libxml2.so.2 required by {path}"
                    if fix_msg not in fixes:
                        fixes.append(fix_msg)
        if missing:
            issues.append(f"{path} ({bits}-bit) missing shared libraries: {', '.join(missing)}")
        results.append({
            "path": path,
            "bits": bits,
            "rc": rc,
            "missing": missing,
            "libxml2": xml2_line,
        })
    return {"available": True, "binaries": results, "fixes": fixes}, issues


def check_sockets():
    issues = []
    rc, out, _ = run_cmd(["ss", "-tuln"])
    tool = "ss"
    if rc != 0:
        rc, out, _ = run_cmd(["netstat", "-tuln"])
        tool = "netstat"
    if rc != 0:
        return {"tool": tool, "port_631": [], "port_5353": []}, ["Neither ss nor netstat succeeded"]
    p631 = [line.strip() for line in out.splitlines() if re.search(r":631\b", line)]
    p5353 = [line.strip() for line in out.splitlines() if re.search(r":5353\b", line)]
    if not p631:
        issues.append("No listening socket found on port 631 (CUPS)")
    if not p5353:
        issues.append("No listening socket found on port 5353 (mDNS/Avahi)")
    return {"tool": tool, "port_631": p631, "port_5353": p5353}, issues


def check_lpstat():
    issues = []
    rc, out, err = run_cmd(["lpstat", "-t"])
    text = (out or err).strip()
    if rc != 0:
        issues.append("lpstat -t failed")
    elif "scheduler is running" not in text:
        issues.append("CUPS scheduler is not running")
    shared = {}
    prc, pout, _ = run_cmd(["lpstat", "-p"])
    if prc == 0:
        for line in pout.splitlines():
            match = re.match(r"^printer\s+(\S+)\s+", line.strip())
            if match:
                name = match.group(1)
                orc, oout, _ = run_cmd(["lpoptions", "-p", name])
                sm = re.search(r"printer-is-shared=(true|false)", oout) if orc == 0 else None
                shared[name] = sm.group(1) if sm else "unknown"
                if shared[name] == "false":
                    issues.append(f"Printer {name} has printer-is-shared=false")
    return {"rc": rc, "output": text, "shared": shared}, issues


def check_avahi():
    issues = []
    if shutil.which("avahi-browse") is None:
        return {"available": False, "ipp_tcp": [], "universal_ipp_tcp": []}, ["avahi-browse not installed"]
    data = {"available": True}
    for key, svc in (("ipp_tcp", "_ipp._tcp"), ("universal_ipp_tcp", "_universal._sub._ipp._tcp")):
        rc, out, err = run_cmd(["avahi-browse", "-rt", svc], timeout=10)
        if rc != 0:
            data[key] = []
            issues.append(f"avahi-browse {svc} failed: {(err or out).strip()}")
            continue
        entries = [line.strip() for line in out.splitlines() if line.startswith("=")]
        data[key] = entries
        if not entries:
            issues.append(f"No Avahi {svc} advertisements found")
    return data, issues


def run_checks():
    report = {}
    all_issues = []

    sections = (
        ("usb", check_usb_devices),
        ("cnusb", check_cnusb),
        ("services", check_services),
        ("canon_packages", check_canon_packages),
        ("canon_ldd", check_canon_ldd),
        ("sockets", check_sockets),
        ("lpstat", check_lpstat),
        ("avahi", check_avahi),
    )
    for name, fn in sections:
        result, issues = fn()
        report[name] = result
        all_issues.extend(issues)

    report["issues"] = all_issues
    report["ok"] = len(all_issues) == 0
    return report


def print_human(report):
    usb = report["usb"]
    print("USB devices:")
    if not usb.get("available"):
        print("  lsusb not installed")
    elif usb["canon_devices"]:
        for line in usb["canon_devices"]:
            tag = " [Canon MF3010 detected]" if "04a9:2759" in line.lower() else ""
            print(f"  {line}{tag}")
    else:
        print("  no Canon/printer USB device detected")

    cnusb = report["cnusb"]
    print("cnusb backend:")
    if cnusb["present"]:
        print(f"  {cnusb['output'] or '(empty output)'}")
    else:
        print("  /usr/lib/cups/backend/cnusb not present")

    print("Services:")
    for unit, state in report["services"].items():
        print(f"  {unit}: enabled={state['enabled']} active={state['active']}")

    pkgs = report["canon_packages"]
    print(f"Canon driver packages ({pkgs['manager'] or 'unknown manager'}):")
    if pkgs["installed"]:
        for pkg, ver in pkgs["installed"].items():
            print(f"  {pkg}: {ver}")
    else:
        print("  none installed")

    ldd = report["canon_ldd"]
    print("Canon binary/library ldd checks:")
    for item in ldd.get("binaries", []):
        status = "OK" if not item["missing"] else f"MISSING: {', '.join(item['missing'])}"
        extra = f" | {item['libxml2']}" if item["libxml2"] else ""
        print(f"  {item['path']} ({item['bits']}-bit): {status}{extra}")
    for fix in ldd.get("fixes", []):
        print(f"  FIX: {fix}")

    socks = report["sockets"]
    print(f"Listening sockets ({socks['tool']}):")
    print(f"  631:  {len(socks['port_631'])} socket(s)")
    print(f"  5353: {len(socks['port_5353'])} socket(s)")

    lp = report["lpstat"]
    print("CUPS status (lpstat -t):")
    for line in lp["output"].splitlines():
        print(f"  {line}")
    for name, flag in lp["shared"].items():
        print(f"  {name}: printer-is-shared={flag}")

    av = report["avahi"]
    print("Avahi discovery:")
    if av.get("available"):
        print(f"  _ipp._tcp: {len(av['ipp_tcp'])} resolved record(s)")
        print(f"  _universal._sub._ipp._tcp: {len(av['universal_ipp_tcp'])} resolved record(s)")
    else:
        print("  avahi-browse not installed")

    print("")
    if report["ok"]:
        print("Result: OK (no issues found)")
    else:
        print(f"Result: {len(report['issues'])} issue(s) found:")
        for issue in report["issues"]:
            print(f"  - {issue}")


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="doctor.py")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    report = run_checks()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_human(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
