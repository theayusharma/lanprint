import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  OP_GET_JOBS,
  OP_GET_PRINTER_ATTRIBUTES,
  OP_PRINT_JOB,
  TAG_BEG_COLLECTION,
  TAG_BOOLEAN,
  TAG_CHARSET,
  TAG_DATETIME,
  TAG_END,
  TAG_END_COLLECTION,
  TAG_ENUM,
  TAG_INTEGER,
  TAG_JOB_ATTRS,
  TAG_KEYWORD,
  TAG_MEMBER_ATTR_NAME,
  TAG_MIME_TYPE,
  TAG_NAME,
  TAG_NATURAL_LANG,
  TAG_OPERATION_ATTRS,
  TAG_PRINTER_ATTRS,
  TAG_RANGE_OF_INTEGER,
  TAG_RESOLUTION,
  TAG_TEXT,
  TAG_URI,
  convertUrls,
  decodeResponse,
  detectMime,
  encodeRequest,
} from "../client/ipp-print";

const encoder = new TextEncoder();

function concat(parts: Uint8Array[]): Uint8Array {
  const total = parts.reduce((acc, p) => acc + p.length, 0);
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) {
    out.set(p, off);
    off += p.length;
  }
  return out;
}

function u16(n: number): Uint8Array {
  const b = new Uint8Array(2);
  new DataView(b.buffer).setUint16(0, n, false);
  return b;
}

function i32(n: number): Uint8Array {
  const b = new Uint8Array(4);
  new DataView(b.buffer).setInt32(0, n, false);
  return b;
}

function attrBytes(tag: number, name: string, value: Uint8Array): Uint8Array {
  const nb = encoder.encode(name);
  return concat([new Uint8Array([tag]), u16(nb.length), nb, u16(value.length), value]);
}

function strAttr(tag: number, name: string, val: string): Uint8Array {
  return attrBytes(tag, name, encoder.encode(val));
}

function setAttr(tag: number, name: string, vals: string[]): Uint8Array {
  return concat(vals.map((v, i) => strAttr(tag, i === 0 ? name : "", v)));
}

function intAttr(tag: number, name: string, val: number): Uint8Array {
  return attrBytes(tag, name, i32(val));
}

function boolAttr(name: string, val: boolean): Uint8Array {
  return attrBytes(TAG_BOOLEAN, name, new Uint8Array([val ? 1 : 0]));
}

function buildIppResponse(statusCode: number, requestId: number, groups: Uint8Array[]): Uint8Array {
  const header = new Uint8Array(8);
  const view = new DataView(header.buffer);
  view.setUint8(0, 1);
  view.setUint8(1, 1);
  view.setUint16(2, statusCode, false);
  view.setUint32(4, requestId, false);
  return concat([header, ...groups, new Uint8Array([TAG_END])]);
}

function parseIncomingRequest(body: Uint8Array) {
  const view = new DataView(body.buffer, body.byteOffset, body.byteLength);
  const opId = view.getUint16(2, false);
  const reqId = view.getUint32(4, false);
  const decoded = decodeResponse(body);
  return { opId, reqId, decoded };
}

describe("IPP utilities", () => {
  test("convertUrls handles ipp, ipps, http, https", () => {
    expect(convertUrls("ipp://192.168.1.10/printers/Test")).toEqual({
      httpUrl: "http://192.168.1.10:631/printers/Test",
      ippUri: "ipp://192.168.1.10:631/printers/Test",
    });
    expect(convertUrls("ipps://printer.local:8443/ipp/print")).toEqual({
      httpUrl: "https://printer.local:8443/ipp/print",
      ippUri: "ipps://printer.local:8443/ipp/print",
    });
    expect(convertUrls("http://10.0.0.2:631/printers/MF3010")).toEqual({
      httpUrl: "http://10.0.0.2:631/printers/MF3010",
      ippUri: "ipp://10.0.0.2:631/printers/MF3010",
    });
    expect(convertUrls("https://10.0.0.2:631/printers/Secure")).toEqual({
      httpUrl: "https://10.0.0.2:631/printers/Secure",
      ippUri: "ipps://10.0.0.2:631/printers/Secure",
    });
    expect(() => convertUrls("ftp://10.0.0.2/printer")).toThrow();
  });

  test("detectMime identifies supported extensions and falls back", () => {
    expect(detectMime("doc.PDF")).toBe("application/pdf");
    expect(detectMime("/tmp/photo.jpg")).toBe("image/jpeg");
    expect(detectMime("photo.jpeg")).toBe("image/jpeg");
    expect(detectMime("img.png")).toBe("image/png");
    expect(detectMime("page.ps")).toBe("application/postscript");
    expect(detectMime("note.txt")).toBe("text/plain");
    expect(detectMime("blob.bin")).toBe("application/octet-stream");
  });
});

describe("IPP binary codec", () => {
  test("encodeRequest builds valid RFC 8011 binary payload", () => {
    const doc = encoder.encode("HELLO");
    const req = encodeRequest(
      OP_PRINT_JOB,
      [
        [TAG_CHARSET, "attributes-charset", "utf-8"],
        [TAG_NATURAL_LANG, "attributes-natural-language", "en"],
        [TAG_URI, "printer-uri", "ipp://127.0.0.1:631/printers/Mock"],
        [TAG_NAME, "job-name", "test-doc"],
        [TAG_MIME_TYPE, "document-format", "text/plain"],
      ],
      [
        [TAG_INTEGER, "copies", 2],
        [TAG_KEYWORD, "sides", "two-sided-long-edge"],
      ],
      doc,
      42,
      [1, 1],
    );
    const view = new DataView(req.buffer, req.byteOffset, req.byteLength);
    expect(view.getUint8(0)).toBe(1);
    expect(view.getUint8(1)).toBe(1);
    expect(view.getUint16(2, false)).toBe(OP_PRINT_JOB);
    expect(view.getUint32(4, false)).toBe(42);
    const decoded = decodeResponse(req);
    expect(decoded.groups[0].attributes["attributes-charset"]).toBe("utf-8");
    expect(decoded.groups[0].attributes["printer-uri"]).toBe("ipp://127.0.0.1:631/printers/Mock");
    expect(decoded.groups[1].attributes["copies"]).toBe(2);
    expect(decoded.groups[1].attributes["sides"]).toBe("two-sided-long-edge");
    expect(new TextDecoder().decode(decoded.data)).toBe("HELLO");
  });

  test("decodeResponse handles 1setOf, range, resolution, dateTime, and collections", () => {
    const dt = new Uint8Array([0x07, 0xea, 12, 31, 10, 15, 30, 0, "+".charCodeAt(0), 0, 0]);
    const range = concat([i32(1), i32(999)]);
    const res = concat([i32(600), i32(600), new Uint8Array([3])]);
    const col = concat([
      attrBytes(TAG_BEG_COLLECTION, "media-col", new Uint8Array(0)),
      strAttr(TAG_MEMBER_ATTR_NAME, "", "media-type"),
      strAttr(TAG_KEYWORD, "", "stationery"),
      attrBytes(TAG_END_COLLECTION, "", new Uint8Array(0)),
    ]);
    const respBytes = buildIppResponse(0x0000, 7, [
      concat([
        new Uint8Array([TAG_OPERATION_ATTRS]),
        strAttr(TAG_CHARSET, "attributes-charset", "utf-8"),
        strAttr(TAG_NATURAL_LANG, "attributes-natural-language", "en"),
      ]),
      concat([
        new Uint8Array([TAG_PRINTER_ATTRS]),
        strAttr(TAG_NAME, "printer-name", "MockPrinter"),
        intAttr(TAG_ENUM, "printer-state", 3),
        boolAttr("printer-is-accepting-jobs", true),
        setAttr(TAG_MIME_TYPE, "document-format-supported", ["application/pdf", "image/jpeg"]),
        attrBytes(TAG_RANGE_OF_INTEGER, "copies-supported", range),
        attrBytes(TAG_RESOLUTION, "printer-resolution-default", res),
        attrBytes(TAG_DATETIME, "printer-current-time", dt),
        col,
        intAttr(TAG_INTEGER, "queued-job-count", 4),
      ]),
    ]);
    const decoded = decodeResponse(respBytes);
    expect(decoded.statusCode).toBe(0);
    expect(decoded.statusName).toBe("successful-ok");
    const attrs = decoded.groups[1].attributes;
    expect(attrs["printer-name"]).toBe("MockPrinter");
    expect(attrs["printer-state"]).toBe(3);
    expect(attrs["printer-is-accepting-jobs"]).toBe(true);
    expect(attrs["document-format-supported"]).toEqual(["application/pdf", "image/jpeg"]);
    expect(attrs["copies-supported"]).toEqual({ lower: 1, upper: 999 });
    expect(attrs["printer-resolution-default"]).toEqual({ cross: 600, feed: 600, units: "dpi" });
    expect(attrs["printer-current-time"]).toBe("2026-12-31T10:15:30.0+00:00");
    expect(attrs["media-col"]).toEqual({ "media-type": "stationery" });
    expect(attrs["queued-job-count"]).toBe(4);
  });
});

describe("End-to-end mock IPP server", () => {
  let server: ReturnType<typeof Bun.serve>;
  let baseIppUrl = "";
  let tmpDir = "";
  let sampleFile = "";
  const receivedJobs: Array<{
    printerUri: unknown;
    jobName: unknown;
    mime: unknown;
    copies: unknown;
    sides: unknown;
    body: string;
  }> = [];

  beforeAll(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "ipp-test-"));
    sampleFile = path.join(tmpDir, "hello.txt");
    fs.writeFileSync(sampleFile, "Hello mock IPP printer\n");

    server = Bun.serve({
      port: 0,
      hostname: "127.0.0.1",
      async fetch(req) {
        const body = new Uint8Array(await req.arrayBuffer());
        const { opId, reqId, decoded } = parseIncomingRequest(body);
        const opAttrs = decoded.groups.find((g) => g.tag === TAG_OPERATION_ATTRS)?.attributes ?? {};
        const jobAttrs = decoded.groups.find((g) => g.tag === TAG_JOB_ATTRS)?.attributes ?? {};

        if (opId === OP_GET_PRINTER_ATTRIBUTES) {
          const resp = buildIppResponse(0x0000, reqId, [
            concat([
              new Uint8Array([TAG_OPERATION_ATTRS]),
              strAttr(TAG_CHARSET, "attributes-charset", "utf-8"),
              strAttr(TAG_NATURAL_LANG, "attributes-natural-language", "en"),
            ]),
            concat([
              new Uint8Array([TAG_PRINTER_ATTRS]),
              strAttr(TAG_NAME, "printer-name", "Mock_MF3010"),
              intAttr(TAG_ENUM, "printer-state", 3),
              boolAttr("printer-is-accepting-jobs", true),
              strAttr(TAG_KEYWORD, "printer-state-reasons", "none"),
              intAttr(TAG_INTEGER, "queued-job-count", 1),
              setAttr(TAG_MIME_TYPE, "document-format-supported", ["application/pdf", "text/plain"]),
              strAttr(TAG_TEXT, "printer-make-and-model", "Mock LaserJet"),
            ]),
          ]);
          return new Response(resp, { headers: { "Content-Type": "application/ipp" } });
        }

        if (opId === OP_GET_JOBS) {
          const resp = buildIppResponse(0x0000, reqId, [
            concat([
              new Uint8Array([TAG_OPERATION_ATTRS]),
              strAttr(TAG_CHARSET, "attributes-charset", "utf-8"),
              strAttr(TAG_NATURAL_LANG, "attributes-natural-language", "en"),
            ]),
            concat([
              new Uint8Array([TAG_JOB_ATTRS]),
              intAttr(TAG_INTEGER, "job-id", 101),
              strAttr(TAG_NAME, "job-name", "report.pdf"),
              intAttr(TAG_ENUM, "job-state", 5),
              strAttr(TAG_NAME, "job-originating-user-name", "alice"),
              intAttr(TAG_INTEGER, "job-k-octets", 12),
            ]),
          ]);
          return new Response(resp, { headers: { "Content-Type": "application/ipp" } });
        }

        if (opId === OP_PRINT_JOB) {
          if (opAttrs["job-name"] === "force-error") {
            const errResp = buildIppResponse(0x040a, reqId, [
              concat([
                new Uint8Array([TAG_OPERATION_ATTRS]),
                strAttr(TAG_CHARSET, "attributes-charset", "utf-8"),
                strAttr(TAG_NATURAL_LANG, "attributes-natural-language", "en"),
                strAttr(TAG_TEXT, "status-message", "Unsupported format"),
              ]),
            ]);
            return new Response(errResp, { headers: { "Content-Type": "application/ipp" } });
          }
          receivedJobs.push({
            printerUri: opAttrs["printer-uri"],
            jobName: opAttrs["job-name"],
            mime: opAttrs["document-format"],
            copies: jobAttrs["copies"],
            sides: jobAttrs["sides"],
            body: new TextDecoder().decode(decoded.data),
          });
          const id = 200 + receivedJobs.length;
          const resp = buildIppResponse(0x0000, reqId, [
            concat([
              new Uint8Array([TAG_OPERATION_ATTRS]),
              strAttr(TAG_CHARSET, "attributes-charset", "utf-8"),
              strAttr(TAG_NATURAL_LANG, "attributes-natural-language", "en"),
              strAttr(TAG_TEXT, "status-message", "Job accepted"),
            ]),
            concat([
              new Uint8Array([TAG_JOB_ATTRS]),
              intAttr(TAG_INTEGER, "job-id", id),
              intAttr(TAG_ENUM, "job-state", 3),
              strAttr(TAG_URI, "job-uri", `${baseIppUrl}/${id}`),
            ]),
          ]);
          return new Response(resp, { headers: { "Content-Type": "application/ipp" } });
        }

        return new Response("Unsupported", { status: 400 });
      },
    });
    baseIppUrl = `ipp://127.0.0.1:${server.port}/printers/Mock_MF3010`;
  });

  afterAll(() => {
    server.stop(true);
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  const clients: Array<{ label: string; cmd: string[] }> = [
    { label: "bun", cmd: ["bun", "run", path.resolve("client/ipp-print.ts")] },
    { label: "python", cmd: ["python3", path.resolve("client/ipp_print.py")] },
  ];

  for (const client of clients) {
    test(`${client.label}: status`, async () => {
      const proc = Bun.spawn([...client.cmd, "status", "--url", baseIppUrl, "--json"], {
        stdout: "pipe",
        stderr: "pipe",
      });
      const [out, err, code] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
        proc.exited,
      ]);
      expect(err).toBe("");
      expect(code).toBe(0);
      const data = JSON.parse(out);
      expect(data.name).toBe("Mock_MF3010");
      expect(data.state).toBe("idle");
      expect(data.accepting_jobs).toBe(true);
      expect(data.queued_job_count).toBe(1);
      expect(data.document_formats_supported).toEqual(["application/pdf", "text/plain"]);
    });

    test(`${client.label}: jobs`, async () => {
      const proc = Bun.spawn([...client.cmd, "jobs", "--url", baseIppUrl, "--json"], {
        stdout: "pipe",
        stderr: "pipe",
      });
      const [out, err, code] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
        proc.exited,
      ]);
      expect(err).toBe("");
      expect(code).toBe(0);
      const data = JSON.parse(out);
      expect(data).toHaveLength(1);
      expect(data[0].job_id).toBe(101);
      expect(data[0].name).toBe("report.pdf");
      expect(data[0].state).toBe("processing");
      expect(data[0].user).toBe("alice");
    });

    test(`${client.label}: print success`, async () => {
      const before = receivedJobs.length;
      const proc = Bun.spawn(
        [
          ...client.cmd,
          "print",
          "--url",
          baseIppUrl,
          sampleFile,
          "--copies",
          "2",
          "--title",
          `job-${client.label}`,
          "--sides",
          "two-sided-long-edge",
          "--json",
        ],
        { stdout: "pipe", stderr: "pipe" },
      );
      const [out, err, code] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
        proc.exited,
      ]);
      expect(err).toBe("");
      expect(code).toBe(0);
      const data = JSON.parse(out);
      expect(data.status).toBe("successful-ok");
      expect(data.job_id).toBe(200 + before + 1);
      expect(data.job_state).toBe("pending");
      expect(data.status_message).toBe("Job accepted");
      const recorded = receivedJobs[before];
      expect(recorded.printerUri).toBe(baseIppUrl);
      expect(recorded.jobName).toBe(`job-${client.label}`);
      expect(recorded.mime).toBe("text/plain");
      expect(recorded.copies).toBe(2);
      expect(recorded.sides).toBe("two-sided-long-edge");
      expect(recorded.body).toBe("Hello mock IPP printer\n");
    });

    test(`${client.label}: print error exits non-zero`, async () => {
      const proc = Bun.spawn(
        [...client.cmd, "print", "--url", baseIppUrl, sampleFile, "--title", "force-error"],
        { stdout: "pipe", stderr: "pipe" },
      );
      const [, err, code] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
        proc.exited,
      ]);
      expect(code).not.toBe(0);
      expect(err).toContain("client-error-document-format-not-supported");
    });
  }
});
