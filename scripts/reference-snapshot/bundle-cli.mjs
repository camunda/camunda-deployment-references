// Command line of bundle.mjs (Node only), reading the blobs from an unpacked snapshot directory:
//   node bundle-cli.mjs <snapshot dir> <family> <choices.json> <out.zip>   exit 2 with the reasons when refused
//   node bundle-cli.mjs --check-all <snapshot dir>                          assemble every bundle of the manifest
// Kept apart from bundle.mjs so that a browser bundler never meets a node: import.

import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { bundle, loadManifest } from "./bundle.mjs";

async function cli(argv) {
  const snapshotName = async (dir) => {
    const sums = await readFile(path.join(dir, "SHA256SUMS"), "utf8");
    const line = sums.split("\n").find((l) => l.endsWith("/manifest.json"));
    const [digest, file] = line.split("  ");
    return { name: file.split("/")[0], digest };
  };
  const open = async (dir) => {
    const { name, digest } = await snapshotName(dir);
    const manifest = await loadManifest(await readFile(path.join(dir, name, "manifest.json")), digest);
    const fetchBlob = async (d) => new Uint8Array(await readFile(path.join(dir, name, "blobs", d)));
    return { manifest, fetchBlob };
  };
  if (argv[0] === "--check-all") {
    const { manifest, fetchBlob } = await open(argv[1]);
    let count = 0;
    for (const [bundleName, entry] of Object.entries(manifest.bundles)) {
      const result = await bundle(entry.choices, manifest, { family: entry.family, fetchBlob });
      if (result.name !== bundleName) throw new Error(`${bundleName}: its own choices look up ${result.name}`);
      count++;
    }
    console.log(`${count} bundles assembled, every zip matches the manifest`);
    return 0;
  }
  if (argv.length !== 4) {
    console.error("usage: bundle-cli.mjs <snapshot dir> <family> <choices.json> <out.zip> | --check-all <snapshot dir>");
    return 1;
  }
  const { manifest, fetchBlob } = await open(argv[0]);
  const choices = JSON.parse(await readFile(argv[2], "utf8"));
  const result = await bundle(choices, manifest, { family: argv[1], fetchBlob });
  if (result.refused) {
    console.error("No bundle for these choices:");
    for (const reason of result.refused) console.error(`- ${reason}`);
    return 2;
  }
  await writeFile(argv[3], result.zip);
  console.log(`${result.name} ${result.sha256}`);
  return 0;
}

process.exitCode = await cli(process.argv.slice(2));
