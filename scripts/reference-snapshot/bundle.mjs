// Reference implementation of bundle(choices, manifest) for the docs: look a choice set up in a
// reference snapshot's manifest.json, fetch its files by sha256, check each one, write the zip and
// check it against the sha256 the manifest records. No resolution rule lives here: every choice
// set was resolved when the snapshot was built (snapshot.py), by the generator of its family.
//
// Runs unchanged in a browser and in Node 20+ (Web Crypto, no dependency). It imports no Node
// module and reads no `process`, so a browser bundler (webpack, as in Docusaurus) takes it as is;
// test_snapshot.py checks that. The command line lives in bundle-cli.mjs.

export const SCHEMA = "camunda-reference-snapshot/v1";
export const DOCS_SCHEMA = "camunda-reference-docs-manifest/v1";

const encoder = new TextEncoder();

export async function sha256Hex(bytes) {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

// Parse manifest.json after checking its bytes against the sha256 the docs build pinned.
export async function loadManifest(bytes, expectedSha256) {
  const actual = await sha256Hex(bytes);
  if (actual !== expectedSha256) throw new Error(`manifest.json is ${actual}, expected ${expectedSha256}`);
  const manifest = JSON.parse(new TextDecoder().decode(bytes));
  if (manifest.schema !== SCHEMA) throw new Error(`manifest schema ${manifest.schema}, this code reads ${SCHEMA}`);
  return manifest;
}

// Parse a release's docs-manifest.json after checking its bytes against the sha256 the docs build pinned.
export async function loadDocsManifest(bytes, expectedSha256) {
  const actual = await sha256Hex(bytes);
  if (actual !== expectedSha256) throw new Error(`docs-manifest.json is ${actual}, expected ${expectedSha256}`);
  const docs = JSON.parse(new TextDecoder().decode(bytes));
  if (docs.schema !== DOCS_SCHEMA) throw new Error(`docs manifest schema ${docs.schema}, this code reads ${DOCS_SCHEMA}`);
  return docs;
}

// The lookup key of a choice set: its values on the axes, as compact JSON.
export function choiceKey(axes, choices) {
  return JSON.stringify(axes.map((axis) => (axis in choices ? choices[axis] : null)));
}

// { bundle: name } or { refused: [reason, ...] }. Choices the family does not read are ignored.
export function lookup(manifest, familyId, choices) {
  const family = manifest.families[familyId];
  if (!family) return { refused: [`unknown family ${familyId}`] };
  for (const [axis, spec] of Object.entries(family.choices)) {
    if (axis in choices && !spec.values.some((v) => JSON.stringify(v) === JSON.stringify(choices[axis]))) {
      return { refused: [`${axis} = ${JSON.stringify(choices[axis])} is not one of ${JSON.stringify(spec.values)}`] };
    }
  }
  const selector = family.selector;
  let hit = selector.entries[choiceKey(selector.axes, choices)];
  if (!hit) return { refused: [`missing choice: one of ${selector.axes.join(", ")}`] };
  if (hit.refused) return { refused: hit.refused.map((i) => manifest.reasons[i]) };
  const target = family.targets[hit.target];
  const missing = target.axes.filter((axis) => !(axis in choices));
  if (missing.length) return { refused: [`missing choices: ${missing.join(", ")}`] };
  hit = target.entries[choiceKey(target.axes, choices)];
  if (!hit) return { refused: ["no entry for these choices"] };
  if (hit.refused) return { refused: hit.refused.map((i) => manifest.reasons[i]) };
  return { bundle: hit.bundle };
}

// The release asset of a choice set, from a docs manifest: { name, url, sha256, size, status } or
// { refused: [...] }. The URL is the immutable asset of the release tag; the docs link to it as is.
export function download(docs, familyId, choices) {
  const found = lookup(docs, familyId, choices);
  if (found.refused) return found;
  const entry = docs.bundles[found.bundle];
  const url = `https://github.com/${docs.reference.repository.replace("https://github.com/", "")}/releases/download/${docs.release.tag}/${found.bundle}.zip`;
  if (!entry.asset || entry.asset.name !== `${found.bundle}.zip` || entry.asset.url !== url) {
    throw new Error(`${found.bundle}: no release asset at ${url}`);
  }
  return { name: found.bundle, url, sha256: entry.zip.sha256, size: entry.zip.size, status: entry.status };
}

// The zip of a choice set. fetchBlob(sha256) returns the bytes of blobs/<sha256> (Uint8Array).
// Resolves to { name, zip, sha256, status } or { refused: [...] }; throws when a byte is off.
export async function bundle(choices, manifest, { family, fetchBlob }) {
  const found = lookup(manifest, family, choices);
  if (found.refused) return found;
  const entry = manifest.bundles[found.bundle];
  const listing = [...entry.files, ...entry.sets.flatMap((id) => manifest.sets[id])];
  const files = await Promise.all(
    listing.map(async ([path, mode, digest]) => {
      const data = await fetchBlob(digest);
      if ((await sha256Hex(data)) !== digest) throw new Error(`${found.bundle}: ${path} does not match its sha256`);
      return { path, mode: parseInt(mode, 8), data };
    }),
  );
  const archive = zip(found.bundle, files);
  const digest = await sha256Hex(archive);
  if (digest !== entry.zip.sha256 || archive.length !== entry.zip.size) {
    throw new Error(`${found.bundle}: the zip is ${digest}, the manifest says ${entry.zip.sha256}`);
  }
  return { name: found.bundle, zip: archive, sha256: digest, status: entry.status };
}

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

export function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

// Store-only zip, the bytes Python's zipfile writes for the same entries: `name/path` sorted by
// path (code unit order, as Python sorts these ASCII paths), dated 1980-01-01 00:00, made by Unix
// (version 3.20), the mode in the external attributes, no extra field, no comment.
export function zip(name, files) {
  const sorted = [...files].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  const DOS_TIME = 0;
  const DOS_DATE = (0 << 9) | (1 << 5) | 1;
  const chunks = [];
  const central = [];
  let offset = 0;
  for (const file of sorted) {
    const entryName = encoder.encode(`${name}/${file.path}`);
    const utf8 = entryName.some((b) => b > 0x7f) ? 0x800 : 0;
    const crc = crc32(file.data);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(6, utf8, true);
    local.setUint16(8, 0, true);
    local.setUint16(10, DOS_TIME, true);
    local.setUint16(12, DOS_DATE, true);
    local.setUint32(14, crc, true);
    local.setUint32(18, file.data.length, true);
    local.setUint32(22, file.data.length, true);
    local.setUint16(26, entryName.length, true);
    local.setUint16(28, 0, true);
    chunks.push(new Uint8Array(local.buffer), entryName, file.data);
    const header = new DataView(new ArrayBuffer(46));
    header.setUint32(0, 0x02014b50, true);
    header.setUint16(4, (3 << 8) | 20, true);
    header.setUint16(6, 20, true);
    header.setUint16(8, utf8, true);
    header.setUint16(10, 0, true);
    header.setUint16(12, DOS_TIME, true);
    header.setUint16(14, DOS_DATE, true);
    header.setUint32(16, crc, true);
    header.setUint32(20, file.data.length, true);
    header.setUint32(24, file.data.length, true);
    header.setUint16(28, entryName.length, true);
    header.setUint16(30, 0, true);
    header.setUint16(32, 0, true);
    header.setUint16(34, 0, true);
    header.setUint16(36, 0, true);
    header.setUint32(38, ((0o100000 | file.mode) << 16) >>> 0, true);
    header.setUint32(42, offset, true);
    central.push(new Uint8Array(header.buffer), entryName);
    offset += 30 + entryName.length + file.data.length;
  }
  const centralSize = central.reduce((n, c) => n + c.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, sorted.length, true);
  end.setUint16(10, sorted.length, true);
  end.setUint32(12, centralSize, true);
  end.setUint32(16, offset, true);
  const parts = [...chunks, ...central, new Uint8Array(end.buffer)];
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
}
