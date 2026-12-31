#!/usr/bin/env bun
import net from "node:net";
import os from "node:os";
import path from "node:path";

export const TAG_OPERATION_ATTRS = 0x01;
export const TAG_JOB_ATTRS = 0x02;
export const TAG_END = 0x03;
export const TAG_PRINTER_ATTRS = 0x04;
export const TAG_UNSUPPORTED_ATTRS = 0x05;

export const TAG_UNSUPPORTED = 0x10;
export const TAG_UNKNOWN = 0x12;
export const TAG_NO_VALUE = 0x13;
export const TAG_INTEGER = 0x21;
export const TAG_BOOLEAN = 0x22;
export const TAG_ENUM = 0x23;
export const TAG_OCTET_STRING = 0x30;
export const TAG_DATETIME = 0x31;
export const TAG_RESOLUTION = 0x32;
export const TAG_RANGE_OF_INTEGER = 0x33;
export const TAG_BEG_COLLECTION = 0x34;
export const TAG_TEXT_WITH_LANG = 0x35;
export const TAG_NAME_WITH_LANG = 0x36;
export const TAG_END_COLLECTION = 0x37;
export const TAG_TEXT = 0x41;
export const TAG_NAME = 0x42;
export const TAG_KEYWORD = 0x44;
export const TAG_URI = 0x45;
export const TAG_URI_SCHEME = 0x46;
export const TAG_CHARSET = 0x47;
export const TAG_NATURAL_LANG = 0x48;
export const TAG_MIME_TYPE = 0x49;
export const TAG_MEMBER_ATTR_NAME = 0x4a;

export const OP_PRINT_JOB = 0x0002;
export const OP_GET_JOBS = 0x000a;
export const OP_GET_PRINTER_ATTRIBUTES = 0x000b;
export const OP_CUPS_GET_PRINTERS = 0x4002;

export const PRINTER_STATES: Record<number, string> = {
  3: "idle",
  4: "processing",
  5: "stopped",
};

export const JOB_STATES: Record<number, string> = {
  3: "pending",
  4: "pending-held",
  5: "processing",
  6: "processing-stopped",
  7: "canceled",
  8: "aborted",
  9: "completed",
};

export const STATUS_CODES: Record<number, string> = {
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
  0x040a: "client-error-document-format-not-supported",
  0x040b: "client-error-attributes-or-values-not-supported",
  0x040c: "client-error-uri-scheme-not-supported",
  0x040d: "client-error-charset-not-supported",
  0x040e: "client-error-conflicting-attributes",
  0x040f: "client-error-compression-not-supported",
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
};

const MIME_MAP: Record<string, string> = {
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
};

const GROUP_NAMES: Record<number, string> = {
  [TAG_OPERATION_ATTRS]: "operation-attributes",
  [TAG_JOB_ATTRS]: "job-attributes",
  [TAG_PRINTER_ATTRS]: "printer-attributes",
  [TAG_UNSUPPORTED_ATTRS]: "unsupported-attributes",
};

const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: false });

export type IppAttribute = [number, string, unknown];

export interface IppGroup {
  tag: number;
  name: string;
  attributes: Record<string, unknown>;
}

export interface IppResponse {
  version: string;
  statusCode: number;
  statusName: string;
  requestId: number;
  groups: IppGroup[];
  data: Uint8Array;
}

export interface DiscoveredPrinter {
  name: string;
  uri: string;
  host: string;
  ip: string;
  port: number;
  state?: string;
  model: string;
  info: string;
  source: string;
}

export function statusName(code: number): string {
  return STATUS_CODES[code] ?? `0x${code.toString(16).padStart(4, "0")}`;
}

export function detectMime(filepath: string): string {
  const ext = path.extname(filepath).toLowerCase();
  return MIME_MAP[ext] ?? "application/octet-stream";
}

export function convertUrls(rawUrl: string): { httpUrl: string; ippUri: string } {
  const trimmed = rawUrl.trim();
  const schemeMatch = /^([a-zA-Z][a-zA-Z0-9+.-]*):\/\//.exec(trimmed);
  if (!schemeMatch) {
    throw new Error(`Invalid URL: ${rawUrl}`);
  }
  const origScheme = schemeMatch[1].toLowerCase();
  if (!["ipp", "ipps", "http", "https"].includes(origScheme)) {
    throw new Error(`Unsupported URL scheme: ${origScheme}`);
  }
  const normalized =
    origScheme === "ipp"
      ? "http://" + trimmed.slice(schemeMatch[0].length)
      : origScheme === "ipps"
        ? "https://" + trimmed.slice(schemeMatch[0].length)
        : trimmed;
  const parsed = new URL(normalized);
  if (!parsed.hostname) {
    throw new Error(`Missing host in URL: ${rawUrl}`);
  }
  const hostPart = parsed.hostname;
  const pathname = parsed.pathname || "/";
  const search = parsed.search || "";
  if (origScheme === "ipp") {
    const port = parsed.port || "631";
    return {
      httpUrl: `http://${hostPart}:${port}${pathname}${search}`,
      ippUri: `ipp://${hostPart}:${port}${pathname}${search}`,
    };
  }
  if (origScheme === "ipps") {
    const port = parsed.port || "631";
    return {
      httpUrl: `https://${hostPart}:${port}${pathname}${search}`,
      ippUri: `ipps://${hostPart}:${port}${pathname}${search}`,
    };
  }
  if (origScheme === "http") {
    const httpPort = parsed.port ? `:${parsed.port}` : "";
    const ippPort = parsed.port || "631";
    return {
      httpUrl: `http://${hostPart}${httpPort}${pathname}${search}`,
      ippUri: `ipp://${hostPart}:${ippPort}${pathname}${search}`,
    };
  }
  const httpPort = parsed.port ? `:${parsed.port}` : "";
  const ippPort = parsed.port || "631";
  return {
    httpUrl: `https://${hostPart}${httpPort}${pathname}${search}`,
    ippUri: `ipps://${hostPart}:${ippPort}${pathname}${search}`,
  };
}

function currentUser(): string {
  try {
    const info = os.userInfo();
    if (info.username) return info.username;
  } catch {
  }
  return process.env.USER || process.env.USERNAME || "ipp-client";
}

function encodeValue(tag: number, value: unknown): Uint8Array {
  if (tag === TAG_INTEGER || tag === TAG_ENUM) {
    const buf = new Uint8Array(4);
    new DataView(buf.buffer).setInt32(0, Number(value), false);
    return buf;
  }
  if (tag === TAG_BOOLEAN) {
    return new Uint8Array([value ? 1 : 0]);
  }
  if (tag === TAG_RANGE_OF_INTEGER) {
    const pair = value as [number, number];
    const buf = new Uint8Array(8);
    const view = new DataView(buf.buffer);
    view.setInt32(0, Number(pair[0]), false);
    view.setInt32(4, Number(pair[1]), false);
    return buf;
  }
  if (tag === TAG_RESOLUTION) {
    const triple = value as [number, number, number];
    const buf = new Uint8Array(9);
    const view = new DataView(buf.buffer);
    view.setInt32(0, Number(triple[0]), false);
    view.setInt32(4, Number(triple[1]), false);
    view.setUint8(8, Number(triple[2]));
    return buf;
  }
  if (tag === TAG_DATETIME) {
    if (value instanceof Uint8Array) return value;
    throw new Error("dateTime value must be Uint8Array");
  }
  if (
    tag === TAG_UNSUPPORTED ||
    tag === TAG_UNKNOWN ||
    tag === TAG_NO_VALUE ||
    tag === TAG_BEG_COLLECTION ||
    tag === TAG_END_COLLECTION
  ) {
    return new Uint8Array(0);
  }
  if (value instanceof Uint8Array) return value;
  return encoder.encode(String(value));
}

function concatBytes(parts: Uint8Array[]): Uint8Array {
  let total = 0;
  for (const p of parts) total += p.length;
  const out = new Uint8Array(total);
  let offset = 0;
  for (const p of parts) {
    out.set(p, offset);
    offset += p.length;
  }
  return out;
}

function pushU16(parts: Uint8Array[], n: number): void {
  const b = new Uint8Array(2);
  new DataView(b.buffer).setUint16(0, n, false);
  parts.push(b);
}

function encodeAttr(parts: Uint8Array[], tag: number, name: string, value: unknown): void {
  const values = Array.isArray(value) ? value : [value];
  for (let i = 0; i < values.length; i++) {
    const nameBytes = i === 0 ? encoder.encode(name) : new Uint8Array(0);
    const valBytes = encodeValue(tag, values[i]);
    parts.push(new Uint8Array([tag]));
    pushU16(parts, nameBytes.length);
    parts.push(nameBytes);
    pushU16(parts, valBytes.length);
    parts.push(valBytes);
  }
}

export function encodeRequest(
  operationId: number,
  operationAttrs: IppAttribute[],
  jobAttrs: IppAttribute[] = [],
  data: Uint8Array = new Uint8Array(0),
  requestId = 1,
  version: [number, number] = [1, 1],
): Uint8Array {
  const header = new Uint8Array(8);
  const view = new DataView(header.buffer);
  view.setUint8(0, version[0]);
  view.setUint8(1, version[1]);
  view.setUint16(2, operationId, false);
  view.setUint32(4, requestId, false);
  const parts: Uint8Array[] = [header, new Uint8Array([TAG_OPERATION_ATTRS])];
  for (const [tag, name, value] of operationAttrs) {
    encodeAttr(parts, tag, name, value);
  }
  if (jobAttrs.length > 0) {
    parts.push(new Uint8Array([TAG_JOB_ATTRS]));
    for (const [tag, name, value] of jobAttrs) {
      encodeAttr(parts, tag, name, value);
    }
  }
  parts.push(new Uint8Array([TAG_END]));
  if (data.length > 0) parts.push(data);
  return concatBytes(parts);
}

function bytesToHex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function decodeDateTime(raw: Uint8Array): string {
  if (raw.length !== 11) return bytesToHex(raw);
  const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  const year = view.getUint16(0, false);
  const pad = (n: number, w = 2) => String(n).padStart(w, "0");
  const sign = String.fromCharCode(raw[8]);
  return `${pad(year, 4)}-${pad(raw[2])}-${pad(raw[3])}T${pad(raw[4])}:${pad(raw[5])}:${pad(raw[6])}.${raw[7]}${sign}${pad(raw[9])}:${pad(raw[10])}`;
}

function decodeValue(tag: number, raw: Uint8Array): unknown {
  const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  if (tag === TAG_INTEGER || tag === TAG_ENUM) {
    return raw.length === 4 ? view.getInt32(0, false) : bytesToHex(raw);
  }
  if (tag === TAG_BOOLEAN) {
    return raw.length >= 1 && raw[0] !== 0;
  }
  if (tag === TAG_RANGE_OF_INTEGER) {
    if (raw.length === 8) {
      return { lower: view.getInt32(0, false), upper: view.getInt32(4, false) };
    }
    return bytesToHex(raw);
  }
  if (tag === TAG_RESOLUTION) {
    if (raw.length === 9) {
      const unitByte = raw[8];
      return {
        cross: view.getInt32(0, false),
        feed: view.getInt32(4, false),
        units: unitByte === 3 ? "dpi" : unitByte === 4 ? "dpcm" : String(unitByte),
      };
    }
    return bytesToHex(raw);
  }
  if (tag === TAG_DATETIME) {
    return decodeDateTime(raw);
  }
  if (tag === TAG_TEXT_WITH_LANG || tag === TAG_NAME_WITH_LANG) {
    if (raw.length >= 4) {
      const langLen = view.getUint16(0, false);
      const lang = decoder.decode(raw.subarray(2, 2 + langLen));
      const restOffset = 2 + langLen;
      if (raw.length >= restOffset + 2) {
        const textLen = view.getUint16(restOffset, false);
        const text = decoder.decode(raw.subarray(restOffset + 2, restOffset + 2 + textLen));
        return { language: lang, value: text };
      }
    }
    return decoder.decode(raw);
  }
  if (
    tag === TAG_TEXT ||
    tag === TAG_NAME ||
    tag === TAG_KEYWORD ||
    tag === TAG_URI ||
    tag === TAG_URI_SCHEME ||
    tag === TAG_CHARSET ||
    tag === TAG_NATURAL_LANG ||
    tag === TAG_MIME_TYPE ||
    tag === TAG_MEMBER_ATTR_NAME ||
    tag === TAG_OCTET_STRING
  ) {
    return decoder.decode(raw);
  }
  if (tag === TAG_UNSUPPORTED || tag === TAG_UNKNOWN || tag === TAG_NO_VALUE) {
    return null;
  }
  return bytesToHex(raw);
}

function appendAttrValue(target: Record<string, unknown>, name: string, value: unknown): void {
  if (Object.prototype.hasOwnProperty.call(target, name)) {
    const existing = target[name];
    if (Array.isArray(existing)) {
      existing.push(value);
    } else {
      target[name] = [existing, value];
    }
  } else {
    target[name] = value;
  }
}

function readCollection(data: Uint8Array, startPos: number): { col: Record<string, unknown>; pos: number } {
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
  const col: Record<string, unknown> = {};
  let pos = startPos;
  let currentMember: string | null = null;
  while (pos < data.length) {
    const tag = data[pos++];
    if (pos + 2 > data.length) throw new Error("Truncated IPP collection attribute name length");
    const nameLen = view.getUint16(pos, false);
    pos += 2;
    if (pos + nameLen > data.length) throw new Error("Truncated IPP collection attribute name");
    pos += nameLen;
    if (pos + 2 > data.length) throw new Error("Truncated IPP collection attribute value length");
    const valLen = view.getUint16(pos, false);
    pos += 2;
    if (pos + valLen > data.length) throw new Error("Truncated IPP collection attribute value");
    const rawVal = data.subarray(pos, pos + valLen);
    pos += valLen;
    if (tag === TAG_END_COLLECTION) {
      return { col, pos };
    }
    if (tag === TAG_MEMBER_ATTR_NAME) {
      currentMember = decoder.decode(rawVal);
    } else if (tag === TAG_BEG_COLLECTION) {
      const nested = readCollection(data, pos);
      pos = nested.pos;
      if (currentMember !== null) appendAttrValue(col, currentMember, nested.col);
    } else {
      const val = decodeValue(tag, rawVal);
      if (currentMember !== null) appendAttrValue(col, currentMember, val);
    }
  }
  return { col, pos };
}

export function decodeResponse(data: Uint8Array): IppResponse {
  if (data.length < 8) {
    throw new Error(`IPP response too short (${data.length} bytes)`);
  }
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
  const verMajor = view.getUint8(0);
  const verMinor = view.getUint8(1);
  const statusCode = view.getUint16(2, false);
  const requestId = view.getUint32(4, false);
  const groups: IppGroup[] = [];
  let currentGroup: IppGroup | null = null;
  let lastName: string | null = null;
  let pos = 8;
  while (pos < data.length) {
    const tag = data[pos++];
    if (tag === TAG_END) break;
    if (GROUP_NAMES[tag]) {
      currentGroup = { tag, name: GROUP_NAMES[tag], attributes: {} };
      groups.push(currentGroup);
      lastName = null;
      continue;
    }
    if (tag < 0x10) {
      currentGroup = { tag, name: `group-0x${tag.toString(16).padStart(2, "0")}`, attributes: {} };
      groups.push(currentGroup);
      lastName = null;
      continue;
    }
    if (pos + 2 > data.length) throw new Error("Truncated IPP attribute name length");
    const nameLen = view.getUint16(pos, false);
    pos += 2;
    if (pos + nameLen > data.length) throw new Error("Truncated IPP attribute name");
    const name = decoder.decode(data.subarray(pos, pos + nameLen));
    pos += nameLen;
    if (pos + 2 > data.length) throw new Error("Truncated IPP attribute value length");
    const valLen = view.getUint16(pos, false);
    pos += 2;
    if (pos + valLen > data.length) throw new Error("Truncated IPP attribute value");
    const rawVal = data.subarray(pos, pos + valLen);
    pos += valLen;
    const attrName = nameLen > 0 ? name : lastName;
    if (nameLen > 0) lastName = name;
    let val: unknown;
    if (tag === TAG_BEG_COLLECTION) {
      const nested = readCollection(data, pos);
      pos = nested.pos;
      val = nested.col;
    } else {
      val = decodeValue(tag, rawVal);
    }
    if (currentGroup && attrName) {
      appendAttrValue(currentGroup.attributes, attrName, val);
    }
  }
  return {
    version: `${verMajor}.${verMinor}`,
    statusCode,
    statusName: statusName(statusCode),
    requestId,
    groups,
    data: data.subarray(pos),
  };
}

function firstGroupAttrs(resp: IppResponse, tag: number): Record<string, unknown> {
  return resp.groups.find((g) => g.tag === tag)?.attributes ?? {};
}

function allGroupAttrs(resp: IppResponse, tag: number): Record<string, unknown>[] {
  return resp.groups.filter((g) => g.tag === tag).map((g) => g.attributes);
}

function asList(val: unknown): unknown[] {
  if (val === undefined || val === null) return [];
  return Array.isArray(val) ? val : [val];
}

async function postIpp(httpUrl: string, payload: Uint8Array, timeoutSec = 15): Promise<Uint8Array> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), Math.max(100, timeoutSec * 1000));
  try {
    const res = await fetch(httpUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/ipp",
        "User-Agent": "ipp-print-bun/1.0",
      },
      body: payload,
      signal: controller.signal,
    });
    const buf = new Uint8Array(await res.arrayBuffer());
    const ct = res.headers.get("content-type") ?? "";
    if (!res.ok && !(ct.startsWith("application/ipp") && buf.length >= 8)) {
      throw new Error(`HTTP ${res.status} ${res.statusText} from ${httpUrl}`);
    }
    return buf;
  } finally {
    clearTimeout(timer);
  }
}

function parseFlags(
  argv: string[],
  valueFlags: Set<string>,
  boolFlags: Set<string>,
): { opts: Record<string, string | boolean>; positionals: string[] } {
  const opts: Record<string, string | boolean> = {};
  const positionals: string[] = [];
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--") {
      positionals.push(...argv.slice(i + 1));
      break;
    }
    if (arg.startsWith("--")) {
      const eqIdx = arg.indexOf("=");
      if (eqIdx !== -1) {
        const key = arg.slice(0, eqIdx);
        const val = arg.slice(eqIdx + 1);
        if (valueFlags.has(key)) opts[key] = val;
        else if (boolFlags.has(key)) opts[key] = !["0", "false", "no"].includes(val.toLowerCase());
        else throw new Error(`Unknown option: ${key}`);
      } else if (boolFlags.has(arg)) {
        opts[arg] = true;
      } else if (valueFlags.has(arg)) {
        if (i + 1 >= argv.length) throw new Error(`Missing value for option: ${arg}`);
        opts[arg] = argv[++i];
      } else {
        throw new Error(`Unknown option: ${arg}`);
      }
    } else {
      positionals.push(arg);
    }
  }
  return { opts, positionals };
}

function formatTable(headers: string[], rows: string[][]): string {
  const widths = headers.map((h) => h.length);
  for (const row of rows) {
    for (let i = 0; i < row.length; i++) {
      widths[i] = Math.max(widths[i], row[i].length);
    }
  }
  const lines = [headers.map((h, i) => h.padEnd(widths[i])).join("  ")];
  lines.push(widths.map((w) => "-".repeat(w)).join("  "));
  for (const row of rows) {
    lines.push(row.map((c, i) => c.padEnd(widths[i])).join("  "));
  }
  return lines.join("\n");
}

function ipToInt(ip: string): number {
  const parts = ip.split(".").map(Number);
  if (parts.length !== 4 || parts.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) {
    throw new Error(`Invalid IPv4 address: ${ip}`);
  }
  return (((parts[0] << 24) >>> 0) + (parts[1] << 16) + (parts[2] << 8) + parts[3]) >>> 0;
}

function intToIp(n: number): string {
  return [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255].join(".");
}

function expandCidr(cidr: string): string[] {
  const [ipStr, prefixStr] = cidr.includes("/") ? cidr.split("/", 2) : [cidr, "32"];
  const prefix = Number(prefixStr);
  if (!Number.isInteger(prefix) || prefix < 0 || prefix > 32) {
    throw new Error(`Invalid CIDR prefix: ${cidr}`);
  }
  const base = ipToInt(ipStr);
  const mask = prefix === 0 ? 0 : (0xffffffff << (32 - prefix)) >>> 0;
  const network = (base & mask) >>> 0;
  const size = 2 ** (32 - prefix);
  if (size <= 2) return [intToIp(network)];
  const hosts: string[] = [];
  for (let i = 1; i < size - 1; i++) {
    hosts.push(intToIp((network + i) >>> 0));
  }
  return hosts;
}

function detectLocalSubnet(): string | null {
  const ifaces = os.networkInterfaces();
  for (const entries of Object.values(ifaces)) {
    if (!entries) continue;
    for (const entry of entries) {
      if (entry.family === "IPv4" && !entry.internal && entry.address) {
        const octets = entry.address.split(".");
        if (octets.length === 4) {
          return `${octets[0]}.${octets[1]}.${octets[2]}.0/24`;
        }
      }
    }
  }
  return null;
}

function parseTxtFields(raw: string): Record<string, string> {
  const out: Record<string, string> = {};
  const re = /"([^"]*)"/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(raw)) !== null) {
    const eq = match[1].indexOf("=");
    if (eq !== -1) out[match[1].slice(0, eq)] = match[1].slice(eq + 1);
  }
  return out;
}

function whichCmd(name: string): string | null {
  return Bun.which(name);
}

async function discoverAvahi(timeoutSec: number): Promise<DiscoveredPrinter[]> {
  if (!whichCmd("avahi-browse")) return [];
  const proc = Bun.spawn(["avahi-browse", "-rpt", "_ipp._tcp"], { stdout: "pipe", stderr: "ignore" });
  const timer = setTimeout(() => proc.kill(), Math.max(3, timeoutSec) * 1000);
  try {
    const text = await new Response(proc.stdout).text();
    await proc.exited;
    const results: DiscoveredPrinter[] = [];
    const seen = new Set<string>();
    for (const line of text.split(/\r?\n/)) {
      if (!line.startsWith("=")) continue;
      const parts = line.split(";");
      if (parts.length < 10) continue;
      const proto = parts[2];
      const name = parts[3].replaceAll("\\032", " ");
      const host = parts[6];
      const ip = parts[7];
      const port = Number(parts[8]);
      const txt = parts.slice(9).join(";");
      if (!ip || !port) continue;
      const fields = parseTxtFields(txt);
      const rp = (fields.rp ?? "").replace(/^\/+/, "");
      const hostFmt = ip.includes(":") && !ip.startsWith("[") ? `[${ip}]` : ip;
      const uri = rp ? `ipp://${hostFmt}:${port}/${rp}` : `ipp://${hostFmt}:${port}/`;
      if (seen.has(uri)) continue;
      seen.add(uri);
      results.push({
        name,
        uri,
        host,
        ip,
        port,
        model: fields.ty ?? "",
        info: fields.note ?? "",
        source: `avahi-${proto.toLowerCase()}`,
      });
    }
    return results;
  } catch {
    return [];
  } finally {
    clearTimeout(timer);
  }
}

async function discoverIppfind(timeoutSec: number): Promise<DiscoveredPrinter[]> {
  if (!whichCmd("ippfind")) return [];
  const t = Math.max(1, Math.floor(timeoutSec));
  const proc = Bun.spawn(["ippfind", "--timeout", String(t)], { stdout: "pipe", stderr: "ignore" });
  const timer = setTimeout(() => proc.kill(), (t + 3) * 1000);
  try {
    const text = await new Response(proc.stdout).text();
    await proc.exited;
    const results: DiscoveredPrinter[] = [];
    const seen = new Set<string>();
    for (const raw of text.split(/\r?\n/)) {
      const uri = raw.trim();
      if (!uri.startsWith("ipp://") && !uri.startsWith("ipps://")) continue;
      if (seen.has(uri)) continue;
      seen.add(uri);
      const parsed = new URL(uri.replace(/^ipp/, "http"));
      const name = parsed.pathname.replace(/\/+$/, "").split("/").pop() || parsed.hostname;
      results.push({
        name,
        uri,
        host: parsed.hostname,
        ip: parsed.hostname,
        port: Number(parsed.port || 631),
        model: "",
        info: "",
        source: "ippfind",
      });
    }
    return results;
  } catch {
    return [];
  } finally {
    clearTimeout(timer);
  }
}

function probeTcp631(ip: string, timeoutMs: number): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = net.createConnection({ host: ip, port: 631 });
    let done = false;
    const finish = (ok: boolean) => {
      if (done) return;
      done = true;
      socket.destroy();
      resolve(ok);
    };
    socket.setTimeout(timeoutMs);
    socket.once("connect", () => finish(true));
    socket.once("timeout", () => finish(false));
    socket.once("error", () => finish(false));
  });
}

async function queryCupsPrinters(ip: string, timeoutSec: number): Promise<DiscoveredPrinter[]> {
  const endpoint = `http://${ip}:631/`;
  const payload = encodeRequest(OP_CUPS_GET_PRINTERS, [
    [TAG_CHARSET, "attributes-charset", "utf-8"],
    [TAG_NATURAL_LANG, "attributes-natural-language", "en"],
    [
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
    ],
  ]);
  const results: DiscoveredPrinter[] = [];
  try {
    const raw = await postIpp(endpoint, payload, timeoutSec);
    const resp = decodeResponse(raw);
    if (resp.statusCode < 0x0100) {
      for (const attrs of allGroupAttrs(resp, TAG_PRINTER_ATTRS)) {
        const pname = String(attrs["printer-name"] ?? "");
        const rawUri = attrs["printer-uri-supported"];
        let puri = Array.isArray(rawUri) ? String(rawUri[0] ?? "") : String(rawUri ?? "");
        if (!puri && pname) puri = `ipp://${ip}:631/printers/${pname}`;
        if (!puri) continue;
        const parsed = new URL(puri.replace(/^ipps:\/\//, "https://").replace(/^ipp:\/\//, "http://"));
        const scheme = puri.startsWith("ipps://") ? "ipps" : "ipp";
        if (["localhost", "127.0.0.1", "::1"].includes(parsed.hostname)) {
          puri = `${scheme}://${ip}:${parsed.port || "631"}${parsed.pathname}${parsed.search}`;
        }
        const stateCode = attrs["printer-state"];
        results.push({
          name: pname || puri.split("/").pop() || ip,
          uri: puri,
          host: ip,
          ip,
          port: 631,
          state: typeof stateCode === "number" ? (PRINTER_STATES[stateCode] ?? String(stateCode)) : "",
          model: String(attrs["printer-make-and-model"] ?? ""),
          info: String(attrs["printer-info"] ?? ""),
          source: "cups-ipp",
        });
      }
    }
  } catch {
  }
  if (results.length > 0) return results;
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), Math.max(100, timeoutSec * 1000));
    let body = "";
    try {
      const res = await fetch(`http://${ip}:631/printers/`, { signal: controller.signal });
      body = await res.text();
    } finally {
      clearTimeout(timer);
    }
    const names: string[] = [];
    const re = /href=["'](?:https?:\/\/[^/"']+)?\/printers\/([^/"'?#]+)["']/gi;
    let match: RegExpExecArray | null;
    while ((match = re.exec(body)) !== null) {
      const pname = decodeURIComponent(match[1]);
      if (pname && !names.includes(pname)) names.push(pname);
    }
    for (const pname of names) {
      results.push({
        name: pname,
        uri: `ipp://${ip}:631/printers/${pname}`,
        host: ip,
        ip,
        port: 631,
        model: "",
        info: "",
        source: "cups-http",
      });
    }
    if (results.length > 0) return results;
  } catch {
  }
  return [
    {
      name: ip,
      uri: `ipp://${ip}:631/`,
      host: ip,
      ip,
      port: 631,
      model: "",
      info: "",
      source: "tcp-631",
    },
  ];
}

async function runPool<T, R>(items: T[], concurrency: number, fn: (item: T) => Promise<R>): Promise<R[]> {
  const results: R[] = new Array(items.length);
  let nextIdx = 0;
  async function worker() {
    while (nextIdx < items.length) {
      const idx = nextIdx++;
      results[idx] = await fn(items[idx]);
    }
  }
  const workers = Array.from({ length: Math.min(concurrency, Math.max(1, items.length)) }, () => worker());
  await Promise.all(workers);
  return results;
}

async function discoverSubnet(cidr: string, timeoutSec: number): Promise<DiscoveredPrinter[]> {
  const hosts = expandCidr(cidr);
  const probeMs = Math.min(1000, Math.max(100, timeoutSec * 1000));
  const flags = await runPool(hosts, 64, (ip) => probeTcp631(ip, probeMs));
  const openIps = hosts.filter((_, i) => flags[i]).sort();
  const batches = await runPool(openIps, 16, (ip) => queryCupsPrinters(ip, Math.max(2, timeoutSec)));
  return batches.flat();
}

async function cmdDiscover(argv: string[]): Promise<number> {
  const { opts } = parseFlags(argv, new Set(["--subnet", "--timeout"]), new Set(["--json"]));
  const timeout = Number(opts["--timeout"] ?? "2.0");
  const explicitSubnet = typeof opts["--subnet"] === "string" ? opts["--subnet"] : null;
  const asJson = Boolean(opts["--json"]);
  const printers: DiscoveredPrinter[] = [];
  const seen = new Set<string>();
  const addItems = (items: DiscoveredPrinter[]) => {
    for (const item of items) {
      if (!seen.has(item.uri)) {
        seen.add(item.uri);
        printers.push(item);
      }
    }
  };
  if (!explicitSubnet) {
    addItems(await discoverAvahi(timeout));
    addItems(await discoverIppfind(timeout));
  }
  if (explicitSubnet || printers.length === 0) {
    const cidr = explicitSubnet ?? detectLocalSubnet();
    if (cidr) addItems(await discoverSubnet(cidr, timeout));
  }
  if (asJson) {
    console.log(JSON.stringify(printers, null, 2));
    return 0;
  }
  if (printers.length === 0) {
    console.log("No IPP printers found.");
    return 0;
  }
  console.log(
    formatTable(
      ["NAME", "URI", "SOURCE", "DETAILS"],
      printers.map((p) => [p.name, p.uri, p.source, p.model || p.info]),
    ),
  );
  return 0;
}

async function cmdStatus(argv: string[]): Promise<number> {
  const { opts } = parseFlags(argv, new Set(["--url", "--timeout"]), new Set(["--json"]));
  const rawUrl = typeof opts["--url"] === "string" ? opts["--url"] : "";
  if (!rawUrl) throw new Error("Missing required --url option");
  const timeout = Number(opts["--timeout"] ?? "15");
  const { httpUrl, ippUri } = convertUrls(rawUrl);
  const payload = encodeRequest(OP_GET_PRINTER_ATTRIBUTES, [
    [TAG_CHARSET, "attributes-charset", "utf-8"],
    [TAG_NATURAL_LANG, "attributes-natural-language", "en"],
    [TAG_URI, "printer-uri", ippUri],
    [TAG_NAME, "requesting-user-name", currentUser()],
    [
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
    ],
  ]);
  const raw = await postIpp(httpUrl, payload, timeout);
  const resp = decodeResponse(raw);
  const opAttrs = firstGroupAttrs(resp, TAG_OPERATION_ATTRS);
  const prAttrs = firstGroupAttrs(resp, TAG_PRINTER_ATTRS);
  if (resp.statusCode >= 0x0100) {
    const msg = String(opAttrs["status-message"] ?? "");
    console.error(`IPP error: ${resp.statusName} (0x${resp.statusCode.toString(16).padStart(4, "0")}) ${msg}`.trim());
    return 1;
  }
  const stateCode = prAttrs["printer-state"];
  const state = typeof stateCode === "number" ? (PRINTER_STATES[stateCode] ?? String(stateCode)) : "unknown";
  const reasons = asList(prAttrs["printer-state-reasons"]).map(String);
  const formats = asList(prAttrs["document-format-supported"]).map(String);
  const result = {
    uri: ippUri,
    status: resp.statusName,
    status_code: resp.statusCode,
    name: String(prAttrs["printer-name"] ?? ""),
    state,
    state_code: stateCode ?? null,
    accepting_jobs: Boolean(prAttrs["printer-is-accepting-jobs"]),
    reasons,
    queued_job_count: Number(prAttrs["queued-job-count"] ?? 0),
    document_formats_supported: formats,
    info: String(prAttrs["printer-info"] ?? ""),
    location: String(prAttrs["printer-location"] ?? ""),
    make_and_model: String(prAttrs["printer-make-and-model"] ?? ""),
  };
  if (opts["--json"]) {
    console.log(JSON.stringify(result, null, 2));
    return 0;
  }
  console.log(`Printer:        ${result.name || result.uri}`);
  console.log(`URI:            ${result.uri}`);
  if (result.make_and_model) console.log(`Model:          ${result.make_and_model}`);
  console.log(`State:          ${result.state}`);
  console.log(`Accepting Jobs: ${result.accepting_jobs ? "yes" : "no"}`);
  console.log(`Reasons:        ${reasons.length > 0 ? reasons.join(", ") : "none"}`);
  console.log(`Queued Jobs:    ${result.queued_job_count}`);
  console.log(`Formats:        ${formats.length > 0 ? formats.join(", ") : "unknown"}`);
  return 0;
}

async function cmdPrint(argv: string[]): Promise<number> {
  const { opts, positionals } = parseFlags(
    argv,
    new Set(["--url", "--copies", "--title", "--mime", "--sides", "--timeout"]),
    new Set(["--json"]),
  );
  const rawUrl = typeof opts["--url"] === "string" ? opts["--url"] : "";
  if (!rawUrl) throw new Error("Missing required --url option");
  const filepath = positionals[0];
  if (!filepath) throw new Error("Missing file path to print");
  const file = Bun.file(filepath);
  if (!(await file.exists())) throw new Error(`File not found: ${filepath}`);
  const docBytes = new Uint8Array(await file.arrayBuffer());
  const { httpUrl, ippUri } = convertUrls(rawUrl);
  const mimeType = typeof opts["--mime"] === "string" ? opts["--mime"] : detectMime(filepath);
  const title = typeof opts["--title"] === "string" ? opts["--title"] : path.basename(filepath);
  const timeout = Number(opts["--timeout"] ?? "60");
  const opAttrs: IppAttribute[] = [
    [TAG_CHARSET, "attributes-charset", "utf-8"],
    [TAG_NATURAL_LANG, "attributes-natural-language", "en"],
    [TAG_URI, "printer-uri", ippUri],
    [TAG_NAME, "requesting-user-name", currentUser()],
    [TAG_NAME, "job-name", title],
    [TAG_MIME_TYPE, "document-format", mimeType],
  ];
  const jobAttrs: IppAttribute[] = [];
  if (typeof opts["--copies"] === "string") {
    const copies = Number(opts["--copies"]);
    if (!Number.isInteger(copies) || copies < 1) throw new Error("--copies must be >= 1");
    jobAttrs.push([TAG_INTEGER, "copies", copies]);
  }
  if (typeof opts["--sides"] === "string") {
    jobAttrs.push([TAG_KEYWORD, "sides", opts["--sides"]]);
  }
  const payload = encodeRequest(OP_PRINT_JOB, opAttrs, jobAttrs, docBytes);
  const raw = await postIpp(httpUrl, payload, timeout);
  const resp = decodeResponse(raw);
  const respOp = firstGroupAttrs(resp, TAG_OPERATION_ATTRS);
  const respJob = firstGroupAttrs(resp, TAG_JOB_ATTRS);
  const jobStateCode = respJob["job-state"];
  const jobState = typeof jobStateCode === "number" ? (JOB_STATES[jobStateCode] ?? String(jobStateCode)) : "unknown";
  const statusMsg = String(respOp["status-message"] ?? "");
  const result = {
    uri: ippUri,
    status: resp.statusName,
    status_code: resp.statusCode,
    status_message: statusMsg,
    job_id: respJob["job-id"] ?? null,
    job_state: jobState,
    job_state_code: jobStateCode ?? null,
    job_uri: String(respJob["job-uri"] ?? ""),
    document_format: mimeType,
    bytes: docBytes.length,
  };
  if (opts["--json"]) {
    console.log(JSON.stringify(result, null, 2));
    return resp.statusCode < 0x0100 ? 0 : 1;
  }
  if (resp.statusCode >= 0x0100) {
    console.error(`Print failed: ${result.status} (0x${result.status_code.toString(16).padStart(4, "0")}) ${statusMsg}`.trim());
    return 1;
  }
  console.log(`Status:         ${result.status}`);
  console.log(`Job ID:         ${result.job_id !== null ? result.job_id : "n/a"}`);
  console.log(`Job State:      ${result.job_state}`);
  if (statusMsg) console.log(`Message:        ${statusMsg}`);
  console.log(`Format:         ${mimeType}`);
  console.log(`Bytes Sent:     ${docBytes.length}`);
  return 0;
}

async function cmdJobs(argv: string[]): Promise<number> {
  const { opts } = parseFlags(argv, new Set(["--url", "--timeout"]), new Set(["--json"]));
  const rawUrl = typeof opts["--url"] === "string" ? opts["--url"] : "";
  if (!rawUrl) throw new Error("Missing required --url option");
  const timeout = Number(opts["--timeout"] ?? "15");
  const { httpUrl, ippUri } = convertUrls(rawUrl);
  const payload = encodeRequest(OP_GET_JOBS, [
    [TAG_CHARSET, "attributes-charset", "utf-8"],
    [TAG_NATURAL_LANG, "attributes-natural-language", "en"],
    [TAG_URI, "printer-uri", ippUri],
    [TAG_NAME, "requesting-user-name", currentUser()],
    [TAG_KEYWORD, "which-jobs", "not-completed"],
    [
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
    ],
  ]);
  const raw = await postIpp(httpUrl, payload, timeout);
  const resp = decodeResponse(raw);
  const opAttrs = firstGroupAttrs(resp, TAG_OPERATION_ATTRS);
  if (resp.statusCode >= 0x0100) {
    const msg = String(opAttrs["status-message"] ?? "");
    console.error(`IPP error: ${resp.statusName} (0x${resp.statusCode.toString(16).padStart(4, "0")}) ${msg}`.trim());
    return 1;
  }
  const jobs = allGroupAttrs(resp, TAG_JOB_ATTRS).map((attrs) => {
    const stateCode = attrs["job-state"];
    const state = typeof stateCode === "number" ? (JOB_STATES[stateCode] ?? String(stateCode)) : "unknown";
    const created = attrs["time-at-creation"];
    const createdStr = typeof created === "number" ? new Date(created * 1000).toISOString().slice(0, 19) : "";
    return {
      job_id: attrs["job-id"] ?? null,
      name: String(attrs["job-name"] ?? ""),
      state,
      state_code: stateCode ?? null,
      user: String(attrs["job-originating-user-name"] ?? ""),
      size_kb: attrs["job-k-octets"] ?? null,
      created: createdStr,
      reasons: asList(attrs["job-state-reasons"]).map(String),
    };
  });
  if (opts["--json"]) {
    console.log(JSON.stringify(jobs, null, 2));
    return 0;
  }
  if (jobs.length === 0) {
    console.log("No active jobs.");
    return 0;
  }
  console.log(
    formatTable(
      ["JOB ID", "STATE", "USER", "NAME", "KB", "CREATED"],
      jobs.map((j) => [
        j.job_id !== null ? String(j.job_id) : "",
        j.state,
        j.user,
        j.name,
        j.size_kb !== null ? String(j.size_kb) : "",
        j.created,
      ]),
    ),
  );
  return 0;
}

function printUsage(): void {
  console.error(
    [
      "Usage:",
      "  ipp-print.ts discover [--subnet CIDR] [--timeout SEC] [--json]",
      "  ipp-print.ts status --url URL [--timeout SEC] [--json]",
      "  ipp-print.ts print --url URL <file> [--copies N] [--title TITLE] [--mime TYPE] [--sides MODE] [--timeout SEC] [--json]",
      "  ipp-print.ts jobs --url URL [--timeout SEC] [--json]",
    ].join("\n"),
  );
}

export async function main(argv: string[] = process.argv.slice(2)): Promise<number> {
  if (argv.length === 0 || argv[0] === "-h" || argv[0] === "--help") {
    printUsage();
    return argv.length > 0 ? 0 : 2;
  }
  const [cmd, ...rest] = argv;
  try {
    if (cmd === "discover") return await cmdDiscover(rest);
    if (cmd === "status") return await cmdStatus(rest);
    if (cmd === "print") return await cmdPrint(rest);
    if (cmd === "jobs") return await cmdJobs(rest);
    console.error(`Unknown command: ${cmd}`);
    printUsage();
    return 2;
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    console.error(`Error: ${message}`);
    return 1;
  }
}

if (import.meta.main) {
  process.exit(await main());
}
