#!/usr/bin/env node
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const INIT_PY = path.join(ROOT, 'source', 'autoagent', '__init__.py');
const DOWNLOADS_DIR = path.join(ROOT, 'downloads');
const INDEX_HTML = path.join(ROOT, 'index.html');

function readVersion() {
  const txt = fs.readFileSync(INIT_PY, 'utf8');
  const m = txt.match(/__version__\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"/);
  if (!m) {
    throw new Error('Could not parse __version__ from source/autoagent/__init__.py');
  }
  return m[1];
}

function sha256File(filePath) {
  const hash = createHash('sha256');
  hash.update(fs.readFileSync(filePath));
  return hash.digest('hex');
}

function cleanStaleDownloads(targetExe, targetZip) {
  if (!fs.existsSync(DOWNLOADS_DIR)) {
    fs.mkdirSync(DOWNLOADS_DIR, { recursive: true });
    return;
  }
  const removed = [];
  for (const name of fs.readdirSync(DOWNLOADS_DIR)) {
    const isOldExe = /^Climo-Setup-.*\.exe$/i.test(name) && name !== targetExe;
    const isOldZip = /^Climo-.*\.zip$/i.test(name) && name !== targetZip;
    if (isOldExe || isOldZip) {
      fs.unlinkSync(path.join(DOWNLOADS_DIR, name));
      removed.push(name);
    }
  }
  if (removed.length > 0) {
    console.log('[sync_downloads] Removed obsolete files:', removed.join(', '));
  }
}

function main() {
  const args = new Set(process.argv.slice(2));
  const cleanOnly = args.has('--clean');
  const zipOnly = args.has('--zip-only');

  const ver = readVersion();
  const exeName = `Climo-Setup-${ver}.exe`;
  const zipName = `Climo-${ver}.zip`;

  cleanStaleDownloads(exeName, zipName);
  if (cleanOnly) return;

  const exePath = path.join(DOWNLOADS_DIR, exeName);
  const zipPath = path.join(DOWNLOADS_DIR, zipName);

  let html = fs.readFileSync(INDEX_HTML, 'utf8');

  // Keep version references in download links & hash commands aligned with current version
  html = html.replace(/downloads\/Climo-Setup-[0-9.]+\.exe/g, `downloads/${exeName}`);
  html = html.replace(/downloads\/Climo-[0-9.]+\.zip/g, `downloads/${zipName}`);
  html = html.replace(/Climo-Setup-[0-9.]+\.exe/g, exeName);
  html = html.replace(/Climo-[0-9.]+\.zip/g, zipName);

  if (!zipOnly && fs.existsSync(exePath)) {
    const exeHash = sha256File(exePath);
    html = html.replace(
      /(<code id="hash-exe">)[^<]*(<\/code>)/,
      `$1${exeHash}$2`,
    );
    console.log(`[sync_downloads] ${exeName} sha256: ${exeHash}`);
  }

  if (fs.existsSync(zipPath)) {
    const zipHash = sha256File(zipPath);
    html = html.replace(
      /(<code id="hash-zip">)[^<]*(<\/code>)/,
      `$1${zipHash}$2`,
    );
    console.log(`[sync_downloads] ${zipName} sha256: ${zipHash}`);
  }

  fs.writeFileSync(INDEX_HTML, html, 'utf8');
  console.log(`[sync_downloads] Synchronized index.html for Climo v${ver}`);
}

main();
