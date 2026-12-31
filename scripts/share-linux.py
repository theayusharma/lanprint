#!/usr/bin/env python3
import argparse
import datetime
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request

CUPSD_CONF = "/etc/cups/cupsd.conf"
BACKUP_PREFIX = "/etc/cups/cupsd.conf.bak."
PRIVATE_CIDRS = ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12")
MDNS_ADDR = "224.0.0.251"
IPPTOOL_TEST = "/usr/share/cups/ipptool/get-printer-attributes.test"
VIRTUAL_IF_PREFIXES = ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "wg")
RESTRICTED_LOCATIONS = ("/admin", "/admin/conf", "/admin/log")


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


def read_os_release():
    data = {}
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                data[key] = val.strip().strip('"').strip("'")
    except OSError:
        pass
    return data


def detect_distro_family():
    info = read_os_release()
    tokens = " ".join([info.get("ID", ""), info.get("ID_LIKE", "")]).lower().split()
    name = info.get("PRETTY_NAME") or info.get("ID") or "Linux"
    if any(t in tokens for t in ("arch", "manjaro", "endeavouros", "cachyos", "garuda")):
        return "arch", name, "sudo pacman -S cups avahi"
    if any(t in tokens for t in ("debian", "ubuntu", "linuxmint", "pop", "raspbian")):
        return "debian", name, "sudo apt update && sudo apt install -y cups avahi-daemon"
    if any(t in tokens for t in ("fedora", "rhel", "centos", "rocky", "almalinux")):
        return "fedora", name, "sudo dnf install -y cups avahi"
    return "unknown", name, "Install cups and avahi using your distribution package manager"


def find_binary(name, require_exec=True):
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/usr/sbin", "/sbin", "/usr/bin", "/bin"):
        candidate = os.path.join(prefix, name)
        if os.path.isfile(candidate):
            if not require_exec or os.access(candidate, os.X_OK):
                return candidate
    return None


def check_dependencies():
    family, distro_name, install_cmd = detect_distro_family()
    missing = []
    for binary in ("cupsd", "lpadmin", "cupsctl", "lpstat"):
        if find_binary(binary, require_exec=False) is None:
            missing.append(f"cups ({binary})")
    if find_binary("avahi-daemon", require_exec=False) is None:
        missing.append("avahi (avahi-daemon)")
    return family, distro_name, install_cmd, missing


def list_printers():
    rc, out, _ = run_cmd(["lpstat", "-p"])
    printers = []
    if rc == 0:
        for line in out.splitlines():
            match = re.match(r"^printer\s+(\S+)\s+", line.strip())
            if match:
                printers.append(match.group(1))
    return printers


def get_default_printer():
    rc, out, _ = run_cmd(["lpstat", "-d"])
    if rc == 0:
        match = re.search(r":\s*(\S+)\s*$", out.strip())
        if match:
            return match.group(1)
    return None


def resolve_printer(requested):
    printers = list_printers()
    if requested:
        if printers and requested not in printers:
            print(f"Warning: printer '{requested}' not listed by lpstat -p (found: {', '.join(printers)})", file=sys.stderr)
        return requested
    default = get_default_printer()
    if default:
        return default
    if len(printers) == 1:
        return printers[0]
    if not printers:
        return None
    print(f"Error: multiple printers found ({', '.join(printers)}); pass --printer NAME", file=sys.stderr)
    return None


def is_private_ipv4(addr):
    try:
        ip = ipaddress.ip_address(addr)
        return ip.version == 4 and ip.is_private and not ip.is_loopback
    except ValueError:
        return False


def get_lan_ip():
    rc, out, _ = run_cmd(["ip", "-4", "route", "get", "1.1.1.1"])
    if rc == 0:
        match = re.search(r"\bsrc\s+(\d+\.\d+\.\d+\.\d+)", out)
        if match and is_private_ipv4(match.group(1)):
            return match.group(1)
    rc, out, _ = run_cmd(["ip", "-4", "-o", "addr", "show", "scope", "global"])
    candidates = []
    if rc == 0:
        for line in out.splitlines():
            match = re.match(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/", line.strip())
            if not match:
                continue
            iface, addr = match.group(1), match.group(2)
            if any(iface.startswith(p) for p in VIRTUAL_IF_PREFIXES):
                continue
            if is_private_ipv4(addr):
                candidates.append(addr)
    if candidates:
        return candidates[0]
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("192.0.2.1", 80))
        addr = sock.getsockname()[0]
        sock.close()
        if is_private_ipv4(addr):
            return addr
    except OSError:
        pass
    return "127.0.0.1"


def get_local_hostname():
    host = socket.gethostname().split(".")[0]
    return host or "localhost"


def print_lan_urls(printer_name):
    lan_ip = get_lan_ip()
    host = get_local_hostname()
    print(f"HTTP URL:   http://{lan_ip}:631/printers/{printer_name}")
    print(f"IPP URL:    ipp://{lan_ip}:631/printers/{printer_name}")
    print(f"mDNS URL:   ipp://{host}.local:631/printers/{printer_name}")


def unit_exists(unit_name):
    rc, out, _ = run_cmd(["systemctl", "list-unit-files", unit_name, "--no-legend"])
    return rc == 0 and bool(out.strip())


def unit_state(unit_name):
    _, enabled, _ = run_cmd(["systemctl", "is-enabled", unit_name])
    _, active, _ = run_cmd(["systemctl", "is-active", unit_name])
    return enabled.strip() or "unknown", active.strip() or "unknown"


def transform_cupsd_enable(content):
    lines = content.splitlines()
    out = []
    in_location = None
    location_has_allow_local = False
    location_has_order = False
    seen_port = False
    seen_alias = False
    seen_browsing = False
    seen_protocols = False

    loc_open_re = re.compile(r"^\s*<Location\s+([^>]+)>\s*$", re.IGNORECASE)
    loc_close_re = re.compile(r"^\s*</Location>\s*$", re.IGNORECASE)

    for line in lines:
        stripped = line.strip()
        if in_location is None:
            m_open = loc_open_re.match(line)
            if m_open:
                in_location = m_open.group(1).strip()
                location_has_allow_local = False
                location_has_order = False
                out.append(line)
                continue
            if re.match(r"^(?:Listen\s+(?:localhost|127\.0\.0\.1|\[::1\]):631|Port\s+631)\s*$", stripped, re.IGNORECASE):
                if not seen_port:
                    out.append("Port 631")
                    seen_port = True
                continue
            if re.match(r"^ServerAlias\b", stripped, re.IGNORECASE):
                if not seen_alias:
                    out.append("ServerAlias *")
                    seen_alias = True
                continue
            if re.match(r"^Browsing\b", stripped, re.IGNORECASE):
                if not seen_browsing:
                    out.append("Browsing Yes")
                    seen_browsing = True
                continue
            if re.match(r"^BrowseLocalProtocols\b", stripped, re.IGNORECASE):
                if not seen_protocols:
                    out.append("BrowseLocalProtocols dnssd")
                    seen_protocols = True
                continue
            out.append(line)
        else:
            if loc_close_re.match(line):
                if in_location == "/":
                    if not location_has_order:
                        out.append("  Order allow,deny")
                    if not location_has_allow_local:
                        out.append("  Allow @LOCAL")
                out.append(line)
                in_location = None
                continue
            if in_location == "/":
                if re.match(r"^Order\b", stripped, re.IGNORECASE):
                    location_has_order = True
                if re.match(r"^Allow\s+@LOCAL\s*$", stripped, re.IGNORECASE):
                    location_has_allow_local = True
                out.append(line)
            elif in_location in RESTRICTED_LOCATIONS:
                if re.match(r"^Allow\s+(?:@LOCAL|all)\s*$", stripped, re.IGNORECASE):
                    continue
                out.append(line)
            else:
                out.append(line)

    additions = []
    if not seen_port:
        additions.append("Port 631")
    if not seen_alias:
        additions.append("ServerAlias *")
    if not seen_browsing:
        additions.append("Browsing Yes")
    if not seen_protocols:
        additions.append("BrowseLocalProtocols dnssd")
    if additions:
        out = additions + out

    return "\n".join(out).rstrip("\n") + "\n"


def transform_cupsd_disable(content):
    lines = content.splitlines()
    out = []
    in_location = None
    seen_listen = False

    loc_open_re = re.compile(r"^\s*<Location\s+([^>]+)>\s*$", re.IGNORECASE)
    loc_close_re = re.compile(r"^\s*</Location>\s*$", re.IGNORECASE)

    for line in lines:
        stripped = line.strip()
        if in_location is None:
            m_open = loc_open_re.match(line)
            if m_open:
                in_location = m_open.group(1).strip()
                out.append(line)
                continue
            if re.match(r"^Port\s+631\s*$", stripped, re.IGNORECASE):
                if not seen_listen:
                    out.append("Listen localhost:631")
                    seen_listen = True
                continue
            if re.match(r"^ServerAlias\s+\*\s*$", stripped, re.IGNORECASE):
                continue
            if re.match(r"^Browsing\b", stripped, re.IGNORECASE):
                out.append("Browsing No")
                continue
            out.append(line)
        else:
            if loc_close_re.match(line):
                in_location = None
                out.append(line)
                continue
            if re.match(r"^Allow\s+@LOCAL\s*$", stripped, re.IGNORECASE):
                continue
            out.append(line)

    return "\n".join(out).rstrip("\n") + "\n"


def latest_backup():
    cups_dir = os.path.dirname(CUPSD_CONF)
    prefix = os.path.basename(BACKUP_PREFIX)
    try:
        matches = sorted(
            os.path.join(cups_dir, name)
            for name in os.listdir(cups_dir)
            if name.startswith(prefix)
        )
    except OSError:
        return None
    return matches[-1] if matches else None


def require_root():
    if os.geteuid() != 0:
        print("Error: this operation requires root privileges. Re-run with sudo.", file=sys.stderr)
        return False
    return True


def apply_firewall_rules(dry_run=False):
    has_ufw = find_binary("ufw") is not None
    has_fw = find_binary("firewall-cmd") is not None
    if not has_ufw and not has_fw:
        print("Firewall: neither ufw nor firewall-cmd found; skipping firewall rules.")
        return True
    if has_ufw:
        rc, out, _ = run_cmd(["ufw", "status"])
        if dry_run:
            state = "active" if (rc == 0 and "Status: active" in out) else "status unknown/inactive"
            print(f"Firewall (ufw, {state}) planned private-LAN rules:")
            for cidr in PRIVATE_CIDRS:
                print(f"  ufw allow in proto tcp from {cidr} to any port 631")
                print(f"  ufw allow in proto udp from {cidr} to any port 5353")
                print(f"  ufw allow in proto udp from {cidr} to {MDNS_ADDR} port 5353")
            return True
        if rc != 0 or "Status: active" not in out:
            print("Firewall: ufw is installed but inactive; skipping firewall rule changes.")
            return True
        ok = True
        for cidr in PRIVATE_CIDRS:
            for cmd in (
                ["ufw", "allow", "in", "proto", "tcp", "from", cidr, "to", "any", "port", "631"],
                ["ufw", "allow", "in", "proto", "udp", "from", cidr, "to", "any", "port", "5353"],
                ["ufw", "allow", "in", "proto", "udp", "from", cidr, "to", MDNS_ADDR, "port", "5353"],
            ):
                crc, cout, cerr = run_cmd(cmd)
                if crc != 0:
                    print(f"Warning: failed {' '.join(cmd)}: {(cerr or cout).strip()}", file=sys.stderr)
                    ok = False
        return ok
    rc, out, _ = run_cmd(["firewall-cmd", "--state"])
    if dry_run:
        state = "running" if (rc == 0 and "running" in out) else "status unknown/not running"
        print(f"Firewall (firewalld, {state}) planned private-LAN rules:")
        for cidr in PRIVATE_CIDRS:
            print(f'  firewall-cmd --permanent --add-rich-rule=rule family="ipv4" source address="{cidr}" port port="631" protocol="tcp" accept')
            print(f'  firewall-cmd --permanent --add-rich-rule=rule family="ipv4" source address="{cidr}" port port="5353" protocol="udp" accept')
            print(f'  firewall-cmd --permanent --add-rich-rule=rule family="ipv4" source address="{cidr}" destination address="{MDNS_ADDR}" port port="5353" protocol="udp" accept')
        print("  firewall-cmd --reload")
        return True
    if rc != 0 or "running" not in out:
        print("Firewall: firewalld is installed but not running; skipping firewall rule changes.")
        return True
    ok = True
    cmds = []
    for cidr in PRIVATE_CIDRS:
        cmds.append(["firewall-cmd", "--permanent", f'--add-rich-rule=rule family="ipv4" source address="{cidr}" port port="631" protocol="tcp" accept'])
        cmds.append(["firewall-cmd", "--permanent", f'--add-rich-rule=rule family="ipv4" source address="{cidr}" port port="5353" protocol="udp" accept'])
        cmds.append(["firewall-cmd", "--permanent", f'--add-rich-rule=rule family="ipv4" source address="{cidr}" destination address="{MDNS_ADDR}" port port="5353" protocol="udp" accept'])
    cmds.append(["firewall-cmd", "--reload"])
    for cmd in cmds:
        crc, cout, cerr = run_cmd(cmd)
        if crc != 0:
            print(f"Warning: failed {' '.join(cmd)}: {(cerr or cout).strip()}", file=sys.stderr)
            ok = False
    return ok


def http_status(url, timeout=5):
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, ""
    except urllib.error.HTTPError as exc:
        return exc.code, str(exc.reason)
    except Exception as exc:
        return None, str(exc)


def do_enable(printer_arg, dry_run):
    family, distro_name, install_cmd, missing = check_dependencies()
    if missing:
        print(f"Missing dependencies on {distro_name} ({family}): {', '.join(missing)}", file=sys.stderr)
        print(f"Install with: {install_cmd}", file=sys.stderr)
        if not dry_run:
            return 1

    printer = resolve_printer(printer_arg)
    if not printer:
        print("Error: no CUPS printer found to share. Configure a printer first or pass --printer NAME.", file=sys.stderr)
        if not dry_run:
            return 1
        printer = "<printer-name>"

    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = f"{BACKUP_PREFIX}{timestamp}"
    has_cups_socket = unit_exists("cups.socket")

    if dry_run:
        print(f"Dry run mode (no changes applied) on {distro_name} ({family})")
        print(f"Target printer: {printer}")
        print(f"Planned backup: {CUPSD_CONF} -> {backup_path}")
        print("Planned cupsd.conf directives:")
        print("  Port 631")
        print("  ServerAlias *")
        print("  Browsing Yes")
        print("  BrowseLocalProtocols dnssd")
        print("  <Location /> -> add Allow @LOCAL")
        print("  <Location /admin>, /admin/conf, /admin/log -> keep restricted (remove Allow @LOCAL/all if present)")
        try:
            with open(CUPSD_CONF, "r", encoding="utf-8") as fh:
                original = fh.read()
            updated = transform_cupsd_enable(original)
            if updated == original:
                print("cupsd.conf already matches target sharing configuration.")
            else:
                print("cupsd.conf would be updated.")
        except PermissionError:
            print(f"Note: cannot read {CUPSD_CONF} without root; exact diff skipped in dry-run.")
        except OSError as exc:
            print(f"Note: could not read {CUPSD_CONF}: {exc}")
        print("Planned commands:")
        print("  cupsd -t")
        print("  systemctl enable --now avahi-daemon.service")
        if has_cups_socket:
            print("  systemctl enable --now cups.socket")
        print("  systemctl enable --now cups.service")
        print("  systemctl restart cups.service")
        print(f"  lpadmin -p {printer} -o printer-is-shared=true")
        print("  cupsctl --share-printers")
        apply_firewall_rules(dry_run=True)
        print("Expected LAN URLs:")
        print_lan_urls(printer)
        return 0

    if not require_root():
        return 1

    try:
        with open(CUPSD_CONF, "r", encoding="utf-8") as fh:
            original = fh.read()
    except OSError as exc:
        print(f"Error reading {CUPSD_CONF}: {exc}", file=sys.stderr)
        return 1

    try:
        shutil.copy2(CUPSD_CONF, backup_path)
        print(f"Backup saved to {backup_path}")
    except OSError as exc:
        print(f"Error creating backup {backup_path}: {exc}", file=sys.stderr)
        return 1

    updated = transform_cupsd_enable(original)
    try:
        with open(CUPSD_CONF, "w", encoding="utf-8") as fh:
            fh.write(updated)
    except OSError as exc:
        print(f"Error writing {CUPSD_CONF}: {exc}", file=sys.stderr)
        return 1

    cupsd_bin = find_binary("cupsd") or "cupsd"
    rc, out, err = run_cmd([cupsd_bin, "-t"])
    if rc != 0:
        print("Error: cupsd -t validation failed; restoring backup.", file=sys.stderr)
        print((out + "\n" + err).strip(), file=sys.stderr)
        shutil.copy2(backup_path, CUPSD_CONF)
        return 1
    print("Validated configuration with cupsd -t.")

    services = [["systemctl", "enable", "--now", "avahi-daemon.service"]]
    if has_cups_socket:
        services.append(["systemctl", "enable", "--now", "cups.socket"])
    services.append(["systemctl", "enable", "--now", "cups.service"])
    services.append(["systemctl", "restart", "cups.service"])
    for cmd in services:
        rc, out, err = run_cmd(cmd)
        if rc != 0:
            print(f"Error running {' '.join(cmd)}: {(err or out).strip()}", file=sys.stderr)
            return 1

    for cmd in (
        ["lpadmin", "-p", printer, "-o", "printer-is-shared=true"],
        ["cupsctl", "--share-printers"],
    ):
        rc, out, err = run_cmd(cmd)
        if rc != 0:
            print(f"Error running {' '.join(cmd)}: {(err or out).strip()}", file=sys.stderr)
            return 1

    apply_firewall_rules(dry_run=False)
    print(f"Sharing enabled for printer: {printer}")
    print_lan_urls(printer)
    return 0


def do_disable(printer_arg, dry_run):
    printer = resolve_printer(printer_arg)
    backup = latest_backup()
    if dry_run:
        print("Dry run mode (no changes applied)")
        if printer:
            print(f"  lpadmin -p {printer} -o printer-is-shared=false")
        else:
            print("  (no printer detected; pass --printer NAME to disable sharing on a specific queue)")
        if backup:
            print(f"  cp -p {backup} {CUPSD_CONF}")
        else:
            print(f"  edit {CUPSD_CONF}: remove Allow @LOCAL, switch Port 631 -> Listen localhost:631, set Browsing No")
        print("  cupsd -t")
        print("  systemctl restart cups.service")
        return 0

    if not require_root():
        return 1

    if printer:
        rc, out, err = run_cmd(["lpadmin", "-p", printer, "-o", "printer-is-shared=false"])
        if rc != 0:
            print(f"Warning: lpadmin failed for {printer}: {(err or out).strip()}", file=sys.stderr)
        else:
            print(f"Set printer-is-shared=false on {printer}")

    safety_backup = f"{BACKUP_PREFIX}pre-disable-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}"
    try:
        shutil.copy2(CUPSD_CONF, safety_backup)
    except OSError as exc:
        print(f"Error backing up {CUPSD_CONF}: {exc}", file=sys.stderr)
        return 1

    if backup:
        try:
            shutil.copy2(backup, CUPSD_CONF)
            print(f"Restored {CUPSD_CONF} from {backup}")
        except OSError as exc:
            print(f"Error restoring backup {backup}: {exc}", file=sys.stderr)
            return 1
    else:
        try:
            with open(CUPSD_CONF, "r", encoding="utf-8") as fh:
                original = fh.read()
            reverted = transform_cupsd_disable(original)
            with open(CUPSD_CONF, "w", encoding="utf-8") as fh:
                fh.write(reverted)
            print(f"Updated {CUPSD_CONF} to disable LAN sharing.")
        except OSError as exc:
            print(f"Error updating {CUPSD_CONF}: {exc}", file=sys.stderr)
            return 1

    cupsd_bin = find_binary("cupsd") or "cupsd"
    rc, out, err = run_cmd([cupsd_bin, "-t"])
    if rc != 0:
        print("Error: cupsd -t failed after revert; restoring pre-disable backup.", file=sys.stderr)
        print((out + "\n" + err).strip(), file=sys.stderr)
        shutil.copy2(safety_backup, CUPSD_CONF)
        return 1

    rc, out, err = run_cmd(["systemctl", "restart", "cups.service"])
    if rc != 0:
        print(f"Error restarting cups.service: {(err or out).strip()}", file=sys.stderr)
        return 1
    print("Printer sharing reverted and cups.service restarted.")
    return 0


def printer_shared_flag(printer_name):
    rc, out, _ = run_cmd(["lpoptions", "-p", printer_name])
    if rc != 0:
        return "unknown"
    match = re.search(r"printer-is-shared=(true|false)", out)
    return match.group(1) if match else "unknown"


def do_status(printer_arg):
    print("Services:")
    for unit in ("cups.service", "cups.socket", "avahi-daemon.service"):
        if unit_exists(unit) or unit != "cups.socket":
            enabled, active = unit_state(unit)
            print(f"  {unit}: enabled={enabled} active={active}")
        else:
            print(f"  {unit}: not present")

    print("Listening sockets (631, 5353):")
    rc, out, _ = run_cmd(["ss", "-tuln"])
    if rc != 0:
        rc, out, _ = run_cmd(["netstat", "-tuln"])
    matched_sockets = [line for line in out.splitlines() if re.search(r":(?:631|5353)\b", line)]
    if matched_sockets:
        for line in matched_sockets:
            print(f"  {line}")
    else:
        print("  none found")

    printers = list_printers()
    default_printer = get_default_printer()
    print("Printers:")
    if printers:
        for name in printers:
            shared = printer_shared_flag(name)
            marker = " (default)" if name == default_printer else ""
            print(f"  {name}{marker}: printer-is-shared={shared}")
    else:
        print("  none found")

    target = resolve_printer(printer_arg)
    lan_ip = get_lan_ip()
    host = get_local_hostname()
    print("LAN URLs:")
    print(f"  LAN IP:     {lan_ip}")
    print(f"  Hostname:   {host}.local")
    if target:
        print(f"  HTTP URL:   http://{lan_ip}:631/printers/{target}")
        print(f"  IPP URL:    ipp://{lan_ip}:631/printers/{target}")
        print(f"  mDNS URL:   ipp://{host}.local:631/printers/{target}")

    print("Avahi discovery:")
    for svc in ("_ipp._tcp", "_universal._sub._ipp._tcp"):
        if shutil.which("avahi-browse") is None:
            print(f"  {svc}: avahi-browse not installed")
            continue
        rc, out, err = run_cmd(["avahi-browse", "-rt", svc], timeout=10)
        if rc != 0:
            print(f"  {svc}: error ({(err or out).strip()})")
            continue
        entries = [line.strip() for line in out.splitlines() if line.startswith("=") and ("IPv4" in line or "IPv6" in line)]
        if entries:
            print(f"  {svc}: {len(entries)} resolved record(s)")
            for line in entries[:5]:
                print(f"    {line}")
        else:
            print(f"  {svc}: no records found")

    print("HTTP checks:")
    if target:
        p_url = f"http://{lan_ip}:631/printers/{target}"
        code, reason = http_status(p_url)
        state = "OK (expected 200)" if code == 200 else "UNEXPECTED (expected 200)"
        print(f"  {p_url} -> {code if code is not None else reason} [{state}]")
    a_url = f"http://{lan_ip}:631/admin/"
    code, reason = http_status(a_url)
    state = "OK (expected 403)" if code == 403 else "CHECK (expected 403)"
    print(f"  {a_url} -> {code if code is not None else reason} [{state}]")

    if target and shutil.which("ipptool") is not None and os.path.exists(IPPTOOL_TEST):
        print("ipptool check:")
        ipp_url = f"ipp://{lan_ip}:631/printers/{target}"
        rc, out, err = run_cmd(["ipptool", "-tv", ipp_url, IPPTOOL_TEST], timeout=15)
        result = "PASS" if rc == 0 else "FAIL"
        print(f"  {ipp_url} -> {result}")
        for line in out.splitlines():
            if any(k in line for k in ("status-code =", "printer-state (", "printer-is-shared (", "printer-is-accepting-jobs (")):
                print(f"    {line.strip()}")
        if rc != 0 and err.strip():
            print(f"    {err.strip()}")
    return 0


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="share-linux.py")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--enable", action="store_true")
    mode.add_argument("--disable", action="store_true")
    mode.add_argument("--status", action="store_true")
    parser.add_argument("--printer", metavar="NAME")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.status:
        return do_status(args.printer)
    if args.disable:
        return do_disable(args.printer, args.dry_run)
    return do_enable(args.printer, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
