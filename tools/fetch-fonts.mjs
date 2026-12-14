import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const cssUrl = 'https://fonts.googleapis.com/css2?family=Figtree:wght@400..800&family=Plus+Jakarta+Sans:wght@500..800&display=swap';
const ua = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36';

async function getText(url) {
  const r = await fetch(url, { headers: { 'User-Agent': ua } });
  if (!r.ok) throw new Error(`${r.status} ${url}`);
  return r.text();
}

async function getBuf(url) {
  const r = await fetch(url, { headers: { 'User-Agent': ua } });
  if (!r.ok) throw new Error(`${r.status} ${url}`);
  return Buffer.from(await r.arrayBuffer());
}

const assetsFonts = path.join(root, 'assets', 'fonts');
const toolFonts = path.join(root, 'tools', '_fonts');
fs.mkdirSync(assetsFonts, { recursive: true });
fs.mkdirSync(toolFonts, { recursive: true });

const css = await getText(cssUrl);
fs.writeFileSync(path.join(toolFonts, 'google-fonts.css'), css);

// Parse latin @font-face blocks (unicode-range includes U+0000-00FF)
const blocks = css.split('@font-face').slice(1).map((b) => '@font-face' + b);
const latin = blocks.filter((b) => /U\+0000-00FF/.test(b));
const picked = [];
for (const b of latin) {
  const family = (b.match(/font-family:\s*'([^']+)'/) || [])[1];
  const url = (b.match(/url\(([^)]+)\)/) || [])[1];
  if (!family || !url) continue;
  const weight = (b.match(/font-weight:\s*([^;]+)/) || [])[1].trim();
  const slug = family.toLowerCase().replace(/\s+/g, '-');
  const filename = `${slug}-${weight.replace(/[^0-9]/g, '')}-latin.woff2`;
  const buf = await getBuf(url);
  fs.writeFileSync(path.join(assetsFonts, filename), buf);
  picked.push({ family, weight, filename });
  console.log('WOFF2', filename, buf.length);
}

// TTF for Pillow rendering
const ttf = [
  ['Figtree', 'https://raw.githubusercontent.com/google/fonts/main/ofl/figtree/Figtree%5Bwght%5D.ttf'],
  ['PlusJakartaSans', 'https://raw.githubusercontent.com/google/fonts/main/ofl/plusjakartasans/PlusJakartaSans%5Bwght%5D.ttf'],
];
for (const [name, url] of ttf) {
  try {
    const buf = await getBuf(url);
    fs.writeFileSync(path.join(toolFonts, `${name}-Variable.ttf`), buf);
    console.log('TTF', name, buf.length);
  } catch (e) {
    console.log('TTF_FAIL', name, e.message);
  }
}

// OFL licenses
const licenses = [
  ['Figtree', 'https://raw.githubusercontent.com/google/fonts/main/ofl/figtree/OFL.txt'],
  ['PlusJakartaSans', 'https://raw.githubusercontent.com/google/fonts/main/ofl/plusjakartasans/OFL.txt'],
];
for (const [name, url] of licenses) {
  try {
    const txt = await getText(url);
    fs.writeFileSync(path.join(assetsFonts, `${name.toLowerCase()}-OFL.txt`), txt);
    console.log('LICENSE', name);
  } catch (e) {
    console.log('LICENSE_FAIL', name, e.message);
  }
}

console.log('DONE', JSON.stringify(picked, null, 2));
