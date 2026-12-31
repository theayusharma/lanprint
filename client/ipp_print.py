#!/usr/bin/env python3
import concurrent.futures
import datetime
import getpass
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

TAG_OPERATION_ATTRS = 0x01
TAG_JOB_ATTRS = 0x02
TAG_END = 0x03
TAG_PRINTER_ATTRS = 0x04
TAG_UNSUPPORTED_ATTRS = 0x05

TAG_UNSUPPORTED = 0x10
TAG_UNKNOWN = 0x12
TAG_NO_VALUE = 0x13
TAG_INTEGER = 0x21
TAG_BOOLEAN = 0x22
TAG_ENUM = 0x23
TAG_OCTET_STRING = 0x30
TAG_DATETIME = 0x31
TAG_RESOLUTION = 0x32
TAG_RANGE_OF_INTEGER = 0x33
TAG_BEG_COLLECTION = 0x34
TAG_TEXT_WITH_LANG = 0x35
TAG_NAME_WITH_LANG = 0x36
TAG_END_COLLECTION = 0x37
TAG_TEXT = 0x41
TAG_NAME = 0x42
TAG_KEYWORD = 0x44
TAG_URI = 0x45
TAG_URI_SCHEME = 0x46
TAG_CHARSET = 0x47
TAG_NATURAL_LANG = 0x48
TAG_MIME_TYPE = 0x49
TAG_MEMBER_ATTR_NAME = 0x4A

OP_PRINT_JOB = 0x0002
OP_GET_JOBS = 0x000A
OP_GET_PRINTER_ATTRIBUTES = 0x000B
OP_CUPS_GET_PRINTERS = 0x4002

PRINTER_STATES = {
    3: "idle",
    4: "processing",
    5: "stopped",
}

JOB_STATES = {
    3: "pending",
    4: "pending-held",
    5: "processing",
    6: "processing-stopped",
    7: "canceled",
    8: "aborted",
    9: "completed",
}

STATUS_CODES = {
    0x0000: "successful-ok",
    0x0001: "successful-ok-ignored-or-substituted-attributes",
    0x0002: "successful-ok-conflicting-attributes",
    0x0400: "client-error-bad-request",
    0x0401: "client-error-forbidden",
    0x0402: "client-error-not-authenticated",
    0x0403: "client-error-not-authorized",
    0x0404: "client-error-not-possible",
    0x0405: "client-error-timeout",
    0x0406: "client-error-not-found",
    0x0407: "client-error-gone",
    0x0408: "client-error-request-entity-too-large",
    0x0409: "client-error-request-value-too-long",
    0x040A: "client-error-document-format-not-supported",
    0x040B: "client-error-attributes-or-values-not-supported",
    0x040C: "client-error-uri-scheme-not-supported",
    0x040D: "client-error-charset-not-supported",
    0x040E: "client-error-conflicting-attributes",
    0x040F: "client-error-compression-not-supported",
    0x0410: "client-error-compression-error",
    0x0411: "client-error-document-format-error",
    0x0412: "client-error-document-access-error",
    0x0500: "server-error-internal-error",
    0x0501: "server-error-operation-not-supported",
    0x0502: "server-error-service-unavailable",
    0x0503: "server-error-version-not-supported",
    0x0504: "server-error-device-error",
    0x0505: "server-error-temporary-error",
    0x0506: "server-error-not-accepting-jobs",
    0x0507: "server-error-busy",
    0x0508: "server-error-job-canceled",
    0x0509: "server-error-multiple-document-jobs-not-supported",
}

MIME_MAP = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".ps": "application/postscript",
    ".eps": "application/postscript",
    ".txt": "text/plain",
    ".text": "text/plain",
    ".log": "text/plain",
    ".csv": "text/plain",
}

GROUP_NAMES = {
    TAG_OPERATION_ATTRS: "operation-attributes",
    TAG_JOB_ATTRS: "job-attributes",
    TAG_PRINTER_ATTRS: "printer-attributes",
    TAG_UNSUPPORTED_ATTRS: "unsupported-attributes",
}


def status_name(code):
    return STATUS_CODES.get(code, f"0x{code:04x}")


def detect_mime(filepath):
    ext = os.path.splitext(filepath)[1].lower()
    return MIME_MAP.get(ext, "application/octet-stream")


def convert_urls(raw_url):
    parsed = urllib.parse.urlsplit(raw_url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("ipp", "ipps", "http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme}")
    host = parsed.hostname
    if not host:
        raise ValueError(f"Missing host in URL: {raw_url}")
    if ":" in host and not host.startswith("["):
        host_part = f"[{host}]"
    else:
        host_part = host
    port = parsed.port
    path = parsed.path or "/"
    if scheme == "ipp":
        http_scheme = "http"
        ipp_scheme = "ipp"
        eff_port = port if port is not None else 631
        http_netloc = f"{host_part}:{eff_port}"
        ipp_netloc = f"{host_part}:{eff_port}"
    elif scheme == "ipps":
        http_scheme = "https"
        ipp_scheme = "ipps"
        eff_port = port if port is not None else 631
        http_netloc = f"{host_part}:{eff_port}"
        ipp_netloc = f"{host_part}:{eff_port}"
    elif scheme == "http":
        http_scheme = "http"
        ipp_scheme = "ipp"
        http_netloc = f"{host_part}:{port}" if port is not None else host_part
        ipp_netloc = f"{host_part}:{port}" if port is not None else f"{host_part}:631"
    else:
        http_scheme = "https"
        ipp_scheme = "ipps"
        http_netloc = f"{host_part}:{port}" if port is not None else host_part
        ipp_netloc = f"{host_part}:{port}" if port is not None else f"{host_part}:631"
    http_url = urllib.parse.urlunsplit((http_scheme, http_netloc, path, parsed.query, ""))
    ipp_uri = urllib.parse.urlunsplit((ipp_scheme, ipp_netloc, path, parsed.query, ""))
    return http_url, ipp_uri


def current_user():
    try:
        user = getpass.getuser()
        if user:
            return user
    except Exception:
        pass
    return os.environ.get("USER") or os.environ.get("USERNAME") or "ipp-client"


def encode_value(tag, value):
    if tag in (TAG_INTEGER, TAG_ENUM):
        return struct.pack(">i", int(value))
    if tag == TAG_BOOLEAN:
        return struct.pack(">B", 1 if value else 0)
    if tag == TAG_RANGE_OF_INTEGER:
        return struct.pack(">ii", int(value[0]), int(value[1]))
    if tag == TAG_RESOLUTION:
        return struct.pack(">iiB", int(value[0]), int(value[1]), int(value[2]))
    if tag == TAG_DATETIME:
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
        raise ValueError("dateTime value must be bytes")
    if tag in (TAG_UNSUPPORTED, TAG_UNKNOWN, TAG_NO_VALUE, TAG_BEG_COLLECTION, TAG_END_COLLECTION):
        return b""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return str(value).encode("utf-8")


def encode_attr(buf, tag, name, value):
    if isinstance(value, list):
        for idx, item in enumerate(value):
            attr_name = name if idx == 0 else ""
            name_bytes = attr_name.encode("utf-8")
            val_bytes = encode_value(tag, item)
            buf.extend(struct.pack(">BH", tag, len(name_bytes)))
            buf.extend(name_bytes)
            buf.extend(struct.pack(">H", len(val_bytes)))
            buf.extend(val_bytes)
    else:
        name_bytes = name.encode("utf-8")
        val_bytes = encode_value(tag, value)
        buf.extend(struct.pack(">BH", tag, len(name_bytes)))
        buf.extend(name_bytes)
        buf.extend(struct.pack(">H", len(val_bytes)))
        buf.extend(val_bytes)


def encode_request(operation_id, operation_attrs, job_attrs=None, data=b"", request_id=1, version=(1, 1)):
    buf = bytearray()
    buf.extend(struct.pack(">BBHI", version[0], version[1], operation_id, request_id))
    buf.append(TAG_OPERATION_ATTRS)
    for tag, name, value in operation_attrs:
        encode_attr(buf, tag, name, value)
    if job_attrs:
        buf.append(TAG_JOB_ATTRS)
        for tag, name, value in job_attrs:
            encode_attr(buf, tag, name, value)
    buf.append(TAG_END)
    if data:
        buf.extend(data)
    return bytes(buf)


def decode_datetime(raw):
    if len(raw) != 11:
        return raw.hex()
    year, month, day, hour, minute, second, deci, direction, tz_h, tz_m = struct.unpack(">HBBBBBBcBB", raw)
    sign = direction.decode("ascii", errors="replace")
    return f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}.{deci}{sign}{tz_h:02d}:{tz_m:02d}"


def decode_value(tag, raw):
    if tag in (TAG_INTEGER, TAG_ENUM):
        if len(raw) == 4:
            return struct.unpack(">i", raw)[0]
        return raw.hex()
    if tag == TAG_BOOLEAN:
        return len(raw) >= 1 and raw[0] != 0
    if tag == TAG_RANGE_OF_INTEGER:
        if len(raw) == 8:
            low, high = struct.unpack(">ii", raw)
            return {"lower": low, "upper": high}
        return raw.hex()
    if tag == TAG_RESOLUTION:
        if len(raw) == 9:
            cross, feed, units = struct.unpack(">iiB", raw)
            unit_name = "dpi" if units == 3 else "dpcm" if units == 4 else str(units)
            return {"cross": cross, "feed": feed, "units": unit_name}
        return raw.hex()
    if tag == TAG_DATETIME:
        return decode_datetime(raw)
    if tag in (TAG_TEXT_WITH_LANG, TAG_NAME_WITH_LANG):
        if len(raw) >= 4:
            lang_len = struct.unpack(">H", raw[:2])[0]
            lang = raw[2 : 2 + lang_len].decode("utf-8", errors="replace")
            rest = raw[2 + lang_len :]
            if len(rest) >= 2:
                text_len = struct.unpack(">H", rest[:2])[0]
                text = rest[2 : 2 + text_len].decode("utf-8", errors="replace")
                return {"language": lang, "value": text}
        return raw.decode("utf-8", errors="replace")
    if tag in (
        TAG_TEXT,
        TAG_NAME,
        TAG_KEYWORD,
        TAG_URI,
        TAG_URI_SCHEME,
        TAG_CHARSET,
        TAG_NATURAL_LANG,
        TAG_MIME_TYPE,
        TAG_MEMBER_ATTR_NAME,
    ):
        return raw.decode("utf-8", errors="replace")
    if tag in (TAG_UNSUPPORTED, TAG_UNKNOWN, TAG_NO_VALUE):
        return None
    if tag == TAG_OCTET_STRING:
        return raw.decode("utf-8", errors="replace")
    return raw.hex()


def append_attr_value(target, name, val):
    if name in target:
        existing = target[name]
        if isinstance(existing, list):
            existing.append(val)
        else:
            target[name] = [existing, val]
    else:
        target[name] = val


def read_collection(data, pos):
    col = {}
    current_member = None
    while pos < len(data):
        tag = data[pos]
        pos += 1
        if pos + 2 > len(data):
            raise ValueError("Truncated IPP collection attribute name length")
        name_len = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        if pos + name_len > len(data):
            raise ValueError("Truncated IPP collection attribute name")
        pos += name_len
        if pos + 2 > len(data):
            raise ValueError("Truncated IPP collection attribute value length")
        val_len = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        if pos + val_len > len(data):
            raise ValueError("Truncated IPP collection attribute value")
        raw_val = data[pos : pos + val_len]
        pos += val_len
        if tag == TAG_END_COLLECTION:
            return col, pos
        if tag == TAG_MEMBER_ATTR_NAME:
            current_member = raw_val.decode("utf-8", errors="replace")
        elif tag == TAG_BEG_COLLECTION:
            nested, pos = read_collection(data, pos)
            if current_member is not None:
                append_attr_value(col, current_member, nested)
        else:
            val = decode_value(tag, raw_val)
            if current_member is not None:
                append_attr_value(col, current_member, val)
    return col, pos


def decode_response(data):
    if len(data) < 8:
        raise ValueError(f"IPP response too short ({len(data)} bytes)")
    ver_major, ver_minor, status_code, request_id = struct.unpack(">BBHI", data[:8])
    pos = 8
    groups = []
    current_group = None
    last_name = None
    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == TAG_END:
            break
        if tag in GROUP_NAMES:
            current_group = {"tag": tag, "name": GROUP_NAMES[tag], "attributes": {}}
            groups.append(current_group)
            last_name = None
            continue
        if tag < 0x10:
            current_group = {"tag": tag, "name": f"group-0x{tag:02x}", "attributes": {}}
            groups.append(current_group)
            last_name = None
            continue
        if pos + 2 > len(data):
            raise ValueError("Truncated IPP attribute name length")
        name_len = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        if pos + name_len > len(data):
            raise ValueError("Truncated IPP attribute name")
        name = data[pos : pos + name_len].decode("utf-8", errors="replace")
        pos += name_len
        if pos + 2 > len(data):
            raise ValueError("Truncated IPP attribute value length")
        val_len = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        if pos + val_len > len(data):
            raise ValueError("Truncated IPP attribute value")
        raw_val = data[pos : pos + val_len]
        pos += val_len
        attr_name = name if name_len > 0 else last_name
        if name_len > 0:
            last_name = name
        if tag == TAG_BEG_COLLECTION:
            val, pos = read_collection(data, pos)
        else:
            val = decode_value(tag, raw_val)
        if current_group is not None and attr_name:
            append_attr_value(current_group["attributes"], attr_name, val)
    return {
        "version": f"{ver_major}.{ver_minor}",
        "status_code": status_code,
        "status_name": status_name(status_code),
        "request_id": request_id,
        "groups": groups,
        "data": data[pos:],
    }


def first_group_attrs(resp, tag):
    for g in resp["groups"]:
        if g["tag"] == tag:
            return g["attributes"]
    return {}


def all_group_attrs(resp, tag):
    return [g["attributes"] for g in resp["groups"] if g["tag"] == tag]


def as_list(val):
    if val is None:
        return []
    if isinstance(val, list):
        return val
    return [val]


def post_ipp(http_url, payload, timeout=15):
    req = urllib.request.Request(
        http_url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/ipp",
            "User-Agent": "ipp-print-py/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read()
        if exc.headers.get("Content-Type", "").startswith("application/ipp") and len(body) >= 8:
            return body
        raise RuntimeError(f"HTTP {exc.code} {exc.reason} from {http_url}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Connection failed to {http_url}: {exc.reason}") from exc


def parse_flags(argv, value_flags, bool_flags):
    opts = {}
    positionals = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--":
            positionals.extend(argv[i + 1 :])
            break
        if arg.startswith("--"):
            if "=" in arg:
                key, val = arg.split("=", 1)
                if key in value_flags:
                    opts[key] = val
                elif key in bool_flags:
                    opts[key] = val.lower() not in ("0", "false", "no")
                else:
                    raise ValueError(f"Unknown option: {key}")
            elif arg in bool_flags:
                opts[arg] = True
            elif arg in value_flags:
                if i + 1 >= len(argv):
                    raise ValueError(f"Missing value for option: {arg}")
                i += 1
                opts[arg] = argv[i]
            else:
                raise ValueError(f"Unknown option: {arg}")
        else:
            positionals.append(arg)
        i += 1
    return opts, positionals


def detect_local_subnet():
    ip = None
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        ip = sock.getsockname()[0]
    except OSError:
        pass
    finally:
        sock.close()
    if not ip or ip.startswith("127."):
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            ip = None
    if ip and not ip.startswith("127."):
        return str(ipaddress.IPv4Network(f"{ip}/24", strict=False))
    return None


def parse_txt_fields(txt_raw):
    fields = {}
    for match in re.finditer(r'"([^"]*)"', txt_raw):
        item = match.group(1)
        if "=" in item:
            k, v = item.split("=", 1)
            fields[k] = v
    return fields


def discover_avahi(timeout):
    if not shutil.which("avahi-browse"):
        return []
    try:
        proc = subprocess.run(
            ["avahi-browse", "-rpt", "_ipp._tcp"],
            capture_output=True,
            text=True,
            timeout=max(timeout, 3),
        )
    except (subprocess.SubprocessError, OSError):
        return []
    results = []
    seen = set()
    for line in proc.stdout.splitlines():
        if not line.startswith("="):
            continue
        parts = line.split(";", 9)
        if len(parts) < 10:
            continue
        _, _, proto, name, _, _, host, ip, port, txt = parts
        if not ip or not port:
            continue
        fields = parse_txt_fields(txt)
        rp = fields.get("rp", "").lstrip("/")
        host_fmt = f"[{ip}]" if ":" in ip and not ip.startswith("[") else ip
        uri = f"ipp://{host_fmt}:{port}/{rp}" if rp else f"ipp://{host_fmt}:{port}/"
        if uri in seen:
            continue
        seen.add(uri)
        results.append(
            {
                "name": name.replace("\\032", " "),
                "uri": uri,
                "host": host,
                "ip": ip,
                "port": int(port),
                "model": fields.get("ty", ""),
                "info": fields.get("note", ""),
                "source": f"avahi-{proto.lower()}",
            }
        )
    return results


def discover_ippfind(timeout):
    if not shutil.which("ippfind"):
        return []
    try:
        proc = subprocess.run(
            ["ippfind", "--timeout", str(max(int(timeout), 1))],
            capture_output=True,
            text=True,
            timeout=max(timeout, 3) + 2,
        )
    except (subprocess.SubprocessError, OSError):
        return []
    results = []
    seen = set()
    for line in proc.stdout.splitlines():
        uri = line.strip()
        if not uri.startswith(("ipp://", "ipps://")):
            continue
        if uri in seen:
            continue
        seen.add(uri)
        parsed = urllib.parse.urlsplit(uri)
        name = parsed.path.rstrip("/").split("/")[-1] or parsed.hostname or uri
        results.append(
            {
                "name": name,
                "uri": uri,
                "host": parsed.hostname or "",
                "ip": parsed.hostname or "",
                "port": parsed.port or 631,
                "model": "",
                "info": "",
                "source": "ippfind",
            }
        )
    return results


def query_cups_printers(ip, timeout):
    endpoint = f"http://{ip}:631/"
    payload = encode_request(
        OP_CUPS_GET_PRINTERS,
        [
            (TAG_CHARSET, "attributes-charset", "utf-8"),
            (TAG_NATURAL_LANG, "attributes-natural-language", "en"),
            (
                TAG_KEYWORD,
                "requested-attributes",
                [
                    "printer-name",
                    "printer-uri-supported",
                    "printer-info",
                    "printer-make-and-model",
                    "printer-state",
                    "printer-is-accepting-jobs",
                ],
            ),
        ],
    )
    results = []
    try:
        raw = post_ipp(endpoint, payload, timeout=timeout)
        resp = decode_response(raw)
        if resp["status_code"] < 0x0100:
            for attrs in all_group_attrs(resp, TAG_PRINTER_ATTRS):
                pname = attrs.get("printer-name", "")
                puri = attrs.get("printer-uri-supported", "")
                if isinstance(puri, list):
                    puri = puri[0]
                if not puri and pname:
                    puri = f"ipp://{ip}:631/printers/{pname}"
                if puri:
                    parsed = urllib.parse.urlsplit(puri)
                    if parsed.hostname in ("localhost", "127.0.0.1", "::1"):
                        puri = urllib.parse.urlunsplit(
                            (parsed.scheme or "ipp", f"{ip}:{parsed.port or 631}", parsed.path, parsed.query, "")
                        )
                    state_code = attrs.get("printer-state")
                    results.append(
                        {
                            "name": pname or puri.rsplit("/", 1)[-1],
                            "uri": puri,
                            "host": ip,
                            "ip": ip,
                            "port": 631,
                            "state": PRINTER_STATES.get(state_code, str(state_code)) if state_code is not None else "",
                            "model": attrs.get("printer-make-and-model", ""),
                            "info": attrs.get("printer-info", ""),
                            "source": "cups-ipp",
                        }
                    )
    except Exception:
        pass
    if results:
        return results
    try:
        req = urllib.request.Request(f"http://{ip}:631/printers/", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as http_resp:
            body = http_resp.read().decode("utf-8", errors="replace")
        names = []
        for match in re.finditer(r'href=["\'](?:https?://[^/"\']+)?/printers/([^/"\'?#]+)["\']', body, re.I):
            pname = urllib.parse.unquote(html.unescape(match.group(1)))
            if pname and pname not in names:
                names.append(pname)
        for pname in names:
            results.append(
                {
                    "name": pname,
                    "uri": f"ipp://{ip}:631/printers/{pname}",
                    "host": ip,
                    "ip": ip,
                    "port": 631,
                    "model": "",
                    "info": "",
                    "source": "cups-http",
                }
            )
        if not results:
            results.append(
                {
                    "name": ip,
                    "uri": f"ipp://{ip}:631/",
                    "host": ip,
                    "ip": ip,
                    "port": 631,
                    "model": "",
                    "info": "",
                    "source": "tcp-631",
                }
            )
    except Exception:
        results.append(
            {
                "name": ip,
                "uri": f"ipp://{ip}:631/",
                "host": ip,
                "ip": ip,
                "port": 631,
                "model": "",
                "info": "",
                "source": "tcp-631",
            }
        )
    return results


def probe_ip_631(ip_str, timeout):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((ip_str, 631))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def discover_subnet(cidr, timeout):
    net = ipaddress.IPv4Network(cidr, strict=False)
    hosts = [str(ip) for ip in net.hosts()]
    if not hosts:
        hosts = [str(net.network_address)]
    open_ips = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(64, max(1, len(hosts)))) as pool:
        future_map = {pool.submit(probe_ip_631, ip, min(timeout, 1.0)): ip for ip in hosts}
        for fut in concurrent.futures.as_completed(future_map):
            if fut.result():
                open_ips.append(future_map[fut])
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, max(1, len(open_ips)))) as pool:
        for found in pool.map(lambda ip: query_cups_printers(ip, max(timeout, 2.0)), sorted(open_ips)):
            results.extend(found)
    return results


def format_table(headers, rows):
    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], len(str(cell)))
    sep = "  "
    lines = [sep.join(str(h).ljust(widths[i]) for i, h in enumerate(headers))]
    lines.append(sep.join("-" * w for w in widths))
    for row in rows:
        lines.append(sep.join(str(c).ljust(widths[i]) for i, c in enumerate(row)))
    return "\n".join(lines)


def cmd_discover(argv):
    opts, _ = parse_flags(argv, {"--subnet", "--timeout"}, {"--json"})
    timeout = float(opts.get("--timeout", "2.0"))
    explicit_subnet = opts.get("--subnet")
    as_json = bool(opts.get("--json"))
    printers = []
    seen = set()

    def add_items(items):
        for item in items:
            key = item["uri"]
            if key not in seen:
                seen.add(key)
                printers.append(item)

    if not explicit_subnet:
        add_items(discover_avahi(timeout))
        add_items(discover_ippfind(timeout))

    if explicit_subnet or not printers:
        cidr = explicit_subnet or detect_local_subnet()
        if cidr:
            add_items(discover_subnet(cidr, timeout))

    if as_json:
        print(json.dumps(printers, indent=2))
        return 0

    if not printers:
        print("No IPP printers found.")
        return 0

    rows = [
        [p.get("name", ""), p.get("uri", ""), p.get("source", ""), p.get("model", "") or p.get("info", "")]
        for p in printers
    ]
    print(format_table(["NAME", "URI", "SOURCE", "DETAILS"], rows))
    return 0


def cmd_status(argv):
    opts, _ = parse_flags(argv, {"--url", "--timeout"}, {"--json"})
    raw_url = opts.get("--url")
    if not raw_url:
        raise ValueError("Missing required --url option")
    timeout = float(opts.get("--timeout", "15"))
    http_url, ipp_uri = convert_urls(raw_url)
    payload = encode_request(
        OP_GET_PRINTER_ATTRIBUTES,
        [
            (TAG_CHARSET, "attributes-charset", "utf-8"),
            (TAG_NATURAL_LANG, "attributes-natural-language", "en"),
            (TAG_URI, "printer-uri", ipp_uri),
            (TAG_NAME, "requesting-user-name", current_user()),
            (
                TAG_KEYWORD,
                "requested-attributes",
                [
                    "printer-name",
                    "printer-state",
                    "printer-state-reasons",
                    "printer-is-accepting-jobs",
                    "document-format-supported",
                    "queued-job-count",
                    "printer-info",
                    "printer-location",
                    "printer-make-and-model",
                ],
            ),
        ],
    )
    raw = post_ipp(http_url, payload, timeout=timeout)
    resp = decode_response(raw)
    op_attrs = first_group_attrs(resp, TAG_OPERATION_ATTRS)
    pr_attrs = first_group_attrs(resp, TAG_PRINTER_ATTRS)
    if resp["status_code"] >= 0x0100:
        msg = op_attrs.get("status-message", "")
        print(f"IPP error: {resp['status_name']} (0x{resp['status_code']:04x}) {msg}".strip(), file=sys.stderr)
        return 1
    state_code = pr_attrs.get("printer-state")
    state_str = PRINTER_STATES.get(state_code, str(state_code)) if state_code is not None else "unknown"
    reasons = [str(r) for r in as_list(pr_attrs.get("printer-state-reasons"))]
    formats = [str(f) for f in as_list(pr_attrs.get("document-format-supported"))]
    result = {
        "uri": ipp_uri,
        "status": resp["status_name"],
        "status_code": resp["status_code"],
        "name": pr_attrs.get("printer-name", ""),
        "state": state_str,
        "state_code": state_code,
        "accepting_jobs": bool(pr_attrs.get("printer-is-accepting-jobs", False)),
        "reasons": reasons,
        "queued_job_count": pr_attrs.get("queued-job-count", 0),
        "document_formats_supported": formats,
        "info": pr_attrs.get("printer-info", ""),
        "location": pr_attrs.get("printer-location", ""),
        "make_and_model": pr_attrs.get("printer-make-and-model", ""),
    }
    if opts.get("--json"):
        print(json.dumps(result, indent=2))
        return 0
    print(f"Printer:        {result['name'] or result['uri']}")
    print(f"URI:            {result['uri']}")
    if result["make_and_model"]:
        print(f"Model:          {result['make_and_model']}")
    print(f"State:          {result['state']}")
    print(f"Accepting Jobs: {'yes' if result['accepting_jobs'] else 'no'}")
    print(f"Reasons:        {', '.join(reasons) if reasons else 'none'}")
    print(f"Queued Jobs:    {result['queued_job_count']}")
    print(f"Formats:        {', '.join(formats) if formats else 'unknown'}")
    return 0


def cmd_print(argv):
    opts, positionals = parse_flags(
        argv,
        {"--url", "--copies", "--title", "--mime", "--sides", "--timeout"},
        {"--json"},
    )
    raw_url = opts.get("--url")
    if not raw_url:
        raise ValueError("Missing required --url option")
    if not positionals:
        raise ValueError("Missing file path to print")
    filepath = positionals[0]
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"File not found: {filepath}")
    with open(filepath, "rb") as fh:
        doc_bytes = fh.read()
    http_url, ipp_uri = convert_urls(raw_url)
    mime_type = opts.get("--mime") or detect_mime(filepath)
    title = opts.get("--title") or os.path.basename(filepath)
    timeout = float(opts.get("--timeout", "60"))
    op_attrs = [
        (TAG_CHARSET, "attributes-charset", "utf-8"),
        (TAG_NATURAL_LANG, "attributes-natural-language", "en"),
        (TAG_URI, "printer-uri", ipp_uri),
        (TAG_NAME, "requesting-user-name", current_user()),
        (TAG_NAME, "job-name", title),
        (TAG_MIME_TYPE, "document-format", mime_type),
    ]
    job_attrs = []
    if "--copies" in opts:
        copies = int(opts["--copies"])
        if copies < 1:
            raise ValueError("--copies must be >= 1")
        job_attrs.append((TAG_INTEGER, "copies", copies))
    if "--sides" in opts:
        job_attrs.append((TAG_KEYWORD, "sides", opts["--sides"]))
    payload = encode_request(OP_PRINT_JOB, op_attrs, job_attrs=job_attrs, data=doc_bytes)
    raw = post_ipp(http_url, payload, timeout=timeout)
    resp = decode_response(raw)
    resp_op = first_group_attrs(resp, TAG_OPERATION_ATTRS)
    resp_job = first_group_attrs(resp, TAG_JOB_ATTRS)
    job_state_code = resp_job.get("job-state")
    job_state_str = JOB_STATES.get(job_state_code, str(job_state_code)) if job_state_code is not None else "unknown"
    status_msg = resp_op.get("status-message", "")
    result = {
        "uri": ipp_uri,
        "status": resp["status_name"],
        "status_code": resp["status_code"],
        "status_message": status_msg,
        "job_id": resp_job.get("job-id"),
        "job_state": job_state_str,
        "job_state_code": job_state_code,
        "job_uri": resp_job.get("job-uri", ""),
        "document_format": mime_type,
        "bytes": len(doc_bytes),
    }
    if opts.get("--json"):
        print(json.dumps(result, indent=2))
        return 0 if resp["status_code"] < 0x0100 else 1
    if resp["status_code"] >= 0x0100:
        print(f"Print failed: {result['status']} (0x{result['status_code']:04x}) {status_msg}".strip(), file=sys.stderr)
        return 1
    print(f"Status:         {result['status']}")
    print(f"Job ID:         {result['job_id'] if result['job_id'] is not None else 'n/a'}")
    print(f"Job State:      {result['job_state']}")
    if status_msg:
        print(f"Message:        {status_msg}")
    print(f"Format:         {mime_type}")
    print(f"Bytes Sent:     {len(doc_bytes)}")
    return 0


def cmd_jobs(argv):
    opts, _ = parse_flags(argv, {"--url", "--timeout"}, {"--json"})
    raw_url = opts.get("--url")
    if not raw_url:
        raise ValueError("Missing required --url option")
    timeout = float(opts.get("--timeout", "15"))
    http_url, ipp_uri = convert_urls(raw_url)
    payload = encode_request(
        OP_GET_JOBS,
        [
            (TAG_CHARSET, "attributes-charset", "utf-8"),
            (TAG_NATURAL_LANG, "attributes-natural-language", "en"),
            (TAG_URI, "printer-uri", ipp_uri),
            (TAG_NAME, "requesting-user-name", current_user()),
            (TAG_KEYWORD, "which-jobs", "not-completed"),
            (
                TAG_KEYWORD,
                "requested-attributes",
                [
                    "job-id",
                    "job-name",
                    "job-state",
                    "job-state-reasons",
                    "job-originating-user-name",
                    "job-k-octets",
                    "time-at-creation",
                ],
            ),
        ],
    )
    raw = post_ipp(http_url, payload, timeout=timeout)
    resp = decode_response(raw)
    op_attrs = first_group_attrs(resp, TAG_OPERATION_ATTRS)
    if resp["status_code"] >= 0x0100:
        msg = op_attrs.get("status-message", "")
        print(f"IPP error: {resp['status_name']} (0x{resp['status_code']:04x}) {msg}".strip(), file=sys.stderr)
        return 1
    jobs = []
    for attrs in all_group_attrs(resp, TAG_JOB_ATTRS):
        state_code = attrs.get("job-state")
        state_str = JOB_STATES.get(state_code, str(state_code)) if state_code is not None else "unknown"
        created = attrs.get("time-at-creation")
        created_str = ""
        if isinstance(created, int):
            created_str = datetime.datetime.fromtimestamp(created).isoformat(timespec="seconds")
        jobs.append(
            {
                "job_id": attrs.get("job-id"),
                "name": attrs.get("job-name", ""),
                "state": state_str,
                "state_code": state_code,
                "user": attrs.get("job-originating-user-name", ""),
                "size_kb": attrs.get("job-k-octets"),
                "created": created_str,
                "reasons": [str(r) for r in as_list(attrs.get("job-state-reasons"))],
            }
        )
    if opts.get("--json"):
        print(json.dumps(jobs, indent=2))
        return 0
    if not jobs:
        print("No active jobs.")
        return 0
    rows = [
        [
            j["job_id"] if j["job_id"] is not None else "",
            j["state"],
            j["user"],
            j["name"],
            j["size_kb"] if j["size_kb"] is not None else "",
            j["created"],
        ]
        for j in jobs
    ]
    print(format_table(["JOB ID", "STATE", "USER", "NAME", "KB", "CREATED"], rows))
    return 0


def print_usage():
    print(
        "Usage:\n"
        "  ipp_print.py discover [--subnet CIDR] [--timeout SEC] [--json]\n"
        "  ipp_print.py status --url URL [--timeout SEC] [--json]\n"
        "  ipp_print.py print --url URL <file> [--copies N] [--title TITLE] [--mime TYPE] [--sides MODE] [--timeout SEC] [--json]\n"
        "  ipp_print.py jobs --url URL [--timeout SEC] [--json]",
        file=sys.stderr,
    )


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] in ("-h", "--help"):
        print_usage()
        return 0 if args else 2
    cmd = args[0]
    rest = args[1:]
    try:
        if cmd == "discover":
            return cmd_discover(rest)
        if cmd == "status":
            return cmd_status(rest)
        if cmd == "print":
            return cmd_print(rest)
        if cmd == "jobs":
            return cmd_jobs(rest)
        print(f"Unknown command: {cmd}", file=sys.stderr)
        print_usage()
        return 2
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
