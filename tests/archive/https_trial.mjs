// Run with https_trial.py only. Strict TLS to a temporary loopback-only Caddy.
// No external lookups, browser, analytics scripts, cookies or credential access.
import https from "node:https";
import http2 from "node:http2";
import { networkInterfaces } from "node:os";
import { createHash } from "node:crypto";
import { gunzipSync } from "node:zlib";
import { existsSync } from "node:fs";
import { once } from "node:events";

let seq = 0,
  kind = "start",
  mode = 0;
function check(ok, message) {
  if (!ok) {
    const err = new Error("Mismatch");
    err.rule = message;
    throw err;
  }
}
const sha = (data) => createHash("sha256").update(data).digest("hex");
const varies = (headers) =>
  headers.vary
    ?.toLowerCase()
    .split(",")
    .map((s) => s.trim())
    .includes("accept-encoding");
const origin = "econmingle.com";
const totalLimit = 10 * 1024 * 1024;
let input;
const requests = new Map();

async function connection(host) {
  check([origin, "www." + origin].includes(host), "hostname");
  const base = {
    host: "127.0.0.1",
    port: 18443,
    servername: host,
    ca: input.ca,
    rejectUnauthorized: true,
    minVersion: "TLSv1.2",
    timeout: 15000,
  };
  const key = mode + "-" + host;
  if (!requests.has(key)) {
    if (mode === 2) {
      const session = http2.connect("https://127.0.0.1:18443", base);
      session.on("error", () => {});
      await once(session, "connect");
      check(session.socket.authorized && session.alpnProtocol === "h2", "verified-h2");
      requests.set(key, session);
    } else {
      requests.set(key, new https.Agent({ ...base, keepAlive: true, ALPNProtocols: ["http/1.1"] }));
    }
  }
  return [base, requests.get(key)];
}
async function inspect(item, kindName, h = {}, method = "GET") {
  const { path, host = origin } = item;
  seq++;
  kind = kindName;
  check(/^\/(?!\/)[!-~]*$/.test(path) && !/[#\\]/.test(path), "path");
  const [tls, session] = await connection(host);
  let headers, status, stream;
  const query = { "accept-encoding": "identity", ...h };
  if (mode === 2) {
    stream = session.request({
      ":method": method,
      ":path": path,
      ":scheme": "https",
      ":authority": host,
      ...query,
    });
    stream.setTimeout(15000, () => stream.destroy(new Error("Timeout")));
    [headers] = await once(stream, "response");
    status = headers[":status"];
  } else {
    const call = https.request({ ...tls, path, agent: session, method, headers: { host, ...query } });
    call.setTimeout(15000, () => call.destroy(new Error("Timeout")));
    call.end();
    [stream] = await once(call, "response");
    check(stream.socket.authorized && stream.httpVersion === "1.1", "verified-h1");
    headers = stream.headers;
    status = stream.statusCode;
  }
  let size = 0;
  const chunks = [];
  for await (const chunk of stream) {
    size += chunk.length;
    check(size <= totalLimit, "size-limit");
    chunks.push(chunk);
  }
  const gzip = headers["content-encoding"] === "gzip";
  check(!headers["set-cookie"] && !headers.age, "state");
  if (method === "HEAD" || status === 304) check(size === 0, "empty");
  if (gzip && size) check(query["accept-encoding"] === "gzip", "identity");
  const raw = Buffer.concat(chunks);
  const body = gzip && size ? gunzipSync(raw, { maxOutputLength: totalLimit }) : raw;
  return { h: headers, status, bytes: body.length, hash: sha(body), gzip, size };
}
function flags(result, meta, notModified = false) {
  check(result.status === (notModified ? 304 : meta.status), "status");
  check(Boolean(result.h.date), "date");
  for (const [key, value] of Object.entries(meta.headers)) {
    if (notModified && !["cloudflare-cdn-cache-control", "cache-control"].includes(key)) continue;
    check((result.h[key] ?? null) === value, key);
  }
}
async function run() {
  seq = 0;
  let compressed = 0,
    fresh = 0,
    encoded = 0;
  for (const item of input.items) {
    const plain = await inspect(item, "plain");
    flags(plain, item);
    check(plain.bytes === item.size && plain.hash === item.digest, "identity-bytes");
    if (item.status !== 200) continue;
    const head = await inspect(item, "headers", {}, "HEAD");
    flags(head, item);
    const packed = await inspect(item, "gzip", { "accept-encoding": "gzip" });
    flags(packed, item);
    check(packed.bytes === item.size && packed.hash === item.digest, "decoded");
    if (packed.gzip) {
      check(varies(packed.h), "vary");
      check(varies(plain.h), "identity-vary");
      check(varies(head.h), "head-vary");
      compressed++;
    }
    if (item.etag) {
      check(plain.h.etag === item.etag && head.h.etag === item.etag, "identity-tag");
      const res = await inspect(item, "validate", { "if-none-match": plain.h.etag });
      flags(res, item, true);
      check(res.h.etag === plain.h.etag, "not-modified-tag");
      fresh++;
      if (packed.gzip) {
        // Weak validators cover semantic equivalence. Identity and gzip
        // MUST NOT share the same strong tag (RFC 9110, Entity Tags Varying on Content-Negotiated Resources).
        check(packed.h.etag, "gzip-has-tag");
        check(packed.h.etag !== plain.h.etag || plain.h.etag.startsWith('W/"'), "strong-tag-reuse");
        const repeat = await inspect(item, "recheck", {
          "if-none-match": packed.h.etag,
          "accept-encoding": "gzip",
        });
        flags(repeat, item, true);
        check(repeat.h.etag === packed.h.etag, "304-tag");
        check(varies(res.h) && varies(repeat.h), "304-vary");
        const changed = await inspect(item, "old-tag", {
          "if-none-match": 'W/"old-version"',
          "accept-encoding": "gzip",
        });
        flags(changed, item);
        check(
          changed.hash === item.digest && changed.h.etag === packed.h.etag && varies(changed.h),
          "old-tag",
        );
        encoded++;
      }
    }
  }
  check(compressed >= input.children && encoded >= input.children - 2, "coverage");
  for (const img of input.images) {
    const cdn = "max-age=3600, must-revalidate";
    const basic = await inspect(img, "image");
    check(
      basic.status === 200 &&
        basic.hash === img.digest &&
        basic.bytes === img.size &&
        basic.h["content-type"] === img.mime,
      "media",
    );
    check(basic.h["cloudflare-cdn-cache-control"] === cdn && !basic.h["x-robots-tag"], "photo-cache");
    const head = await inspect(img, "image-head", {}, "HEAD");
    check(
      head.status === 200 && head.h.etag === basic.h.etag && Number(head.h["content-length"]) === img.size,
      "photo-head",
    );
    const old = await inspect(img, "image-recheck", { "if-none-match": basic.h.etag });
    check(
      old.status === 304 &&
        old.h["cloudflare-cdn-cache-control"] === cdn &&
        old.h.etag === basic.h.etag &&
        Boolean(old.h.date) &&
        varies(old.h) &&
        varies(basic.h),
      "photo-tag",
    );
    const fromCache = await inspect(img, "image-stale", { "if-none-match": '"stale"' });
    check(fromCache.status === 200 && fromCache.hash === img.digest, "old-photo-tag");
    const part = await inspect(img, "range", { range: "bytes=0-7", "accept-encoding": "gzip" });
    check(
      part.status === 206 &&
        part.bytes === 8 &&
        part.h["content-range"] === "bytes 0-7/" + img.size &&
        !part.gzip &&
        part.h.etag === basic.h.etag &&
        varies(part.h) &&
        part.h["cloudflare-cdn-cache-control"] === "no-store",
      "partial",
    );
    const query = await inspect({ ...img, path: img.path + "?v=1" }, "image-query");
    check(
      query.status === 200 &&
        query.hash === img.digest &&
        query.h["cloudflare-cdn-cache-control"] === "no-store",
      "query",
    );
  }
  console.log(
    "HTTPS",
    mode,
    "requests",
    seq,
    "children",
    input.children,
    "gzip",
    compressed,
    "validators",
    fresh,
    "gzip-validators",
    encoded,
    "photos",
    input.images.length,
  );
}
try {
  check(
    process.getuid() !== 0 &&
      existsSync("/.dockerenv") &&
      Object.values(networkInterfaces())
        .flat()
        .every((x) => x.internal),
    "isolation",
  );
  const lines = [];
  for await (const row of process.stdin) lines.push(row);
  input = JSON.parse(Buffer.concat(lines));
  check(input.items.length > 0 && input.children > 5 && input.images.length >= 2, "evidence");
  for (mode of [1, 2]) await run();
} catch (err) {
  const reason =
    err.rule ?? (typeof err.code === "string" ? err.code.replace(/[^A-Za-z0-9-]/g, "-") : "runner");
  const line = err.stack?.match(/trial\.mjs:(\d+):/)?.[1] || "0";
  console.log("Failed", mode, seq, kind, reason, "line", line);
  process.exitCode = 1;
} finally {
  for (const value of requests.values()) value.destroy();
}
