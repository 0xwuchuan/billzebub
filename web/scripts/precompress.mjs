// Writes .br and .gz siblings for compressible build output so the API can serve
// precompressed responses without a runtime compression dependency.
import { readdir, readFile, stat, writeFile } from "node:fs/promises";
import { extname, join, resolve } from "node:path";
import { brotliCompressSync, constants, gzipSync } from "node:zlib";

const COMPRESSIBLE = new Set([
  ".html",
  ".js",
  ".mjs",
  ".css",
  ".json",
  ".webmanifest",
  ".svg",
  ".txt",
  ".xml",
  ".map",
]);
const MIN_BYTES = 256;

const root = resolve(process.argv[2] ?? "dist");

async function* walk(dir) {
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) yield* walk(path);
    else if (entry.isFile()) yield path;
  }
}

let files = 0;
let raw = 0;
let br = 0;
let gz = 0;
for await (const path of walk(root)) {
  if (!COMPRESSIBLE.has(extname(path).toLowerCase())) continue;
  const source = await readFile(path);
  if (source.length < MIN_BYTES) continue;
  const brotli = brotliCompressSync(source, {
    params: {
      [constants.BROTLI_PARAM_QUALITY]: 11,
      [constants.BROTLI_PARAM_SIZE_HINT]: source.length,
    },
  });
  const gzip = gzipSync(source, { level: 9 });
  await writeFile(`${path}.br`, brotli);
  await writeFile(`${path}.gz`, gzip);
  files += 1;
  raw += source.length;
  br += brotli.length;
  gz += gzip.length;
}
await stat(root);
console.log(
  `precompress: ${files} files, ${raw} B raw, ${gz} B gzip, ${br} B brotli`,
);
