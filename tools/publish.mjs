import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

const OWNER = 'Isaque-Medeiros';
const REPO = 'Gemini-Integration-Projetc';
const BRANCH = 'main';
const TOKEN = process.env.GH_TOKEN;

if (!TOKEN) {
  console.error('GH_TOKEN não definido');
  process.exit(1);
}

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const skipDirs = new Set([
  '_pw', '_npm-cache', '_fonts', '_cert', '__pycache__', 'dist', 'research', 'logs',
  '.pytest_cache', '.ruff_cache', '.git', 'venv', '.venv', 'node_modules', 'pip-cache',
  'queue', 'state', 'projects', 'ChromeProfile',
]);
const include = ['index.html', '404.html', 'README.md', 'robots.txt', 'sitemap.xml', '.gitignore', '.nojekyll', '.well-known', 'assets', 'downloads', 'docs', 'mobile', 'preview', 'source', 'tools'];

function isSensitive(relative) {
  const nome = path.posix.basename(relative).toLowerCase();
  if (nome === '.env.example') return false;
  if (nome === '.env' || nome.startsWith('.env.')) return true;
  if (nome.endsWith('.log') || nome.endsWith('.pyc') || nome.endsWith('.tmp')) return true;
  if (/\.(pem|key|pfx|p12)$/.test(nome)) return true;
  if (nome === 'thumbs.db' || nome === 'desktop.ini' || nome === '.ds_store') return true;
  return false;
}

function walk(relative, out) {
  const absolute = path.join(root, relative);
  const stat = fs.statSync(absolute);
  if (stat.isDirectory()) {
    if (skipDirs.has(path.basename(relative))) return;
    for (const entry of fs.readdirSync(absolute).sort()) {
      walk(path.posix.join(relative, entry), out);
    }
    return;
  }
  if (isSensitive(relative)) return;
  if (relative.split('/').some((part) => skipDirs.has(part))) return;
  out.push(relative);
}

const localFiles = [];
for (const entry of include) walk(entry, localFiles);

const headers = {
  Authorization: 'Bearer ' + TOKEN,
  Accept: 'application/vnd.github+json',
  'User-Agent': 'Climo-Publisher',
  'X-GitHub-Api-Version': '2022-11-28',
};

async function api(method, endpoint, body) {
  const response = await fetch('https://api.github.com' + endpoint, {
    method,
    headers: { ...headers, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await response.text();
  let data;
  try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
  if (!response.ok) {
    throw new Error(`${method} ${endpoint} -> ${response.status} ${data.message || response.statusText}`);
  }
  return data;
}

function gitBlobSha(buffer) {
  const header = Buffer.from(`blob ${buffer.length}\0`, 'utf8');
  return crypto.createHash('sha1').update(Buffer.concat([header, buffer])).digest('hex');
}

async function main() {
  const me = await api('GET', '/user');
  console.log('TOKEN_USER', me.login);

  const ref = await api('GET', `/repos/${OWNER}/${REPO}/git/ref/heads/${BRANCH}`);
  const parentSha = ref.object.sha;
  const parent = await api('GET', `/repos/${OWNER}/${REPO}/git/commits/${parentSha}`);
  const baseTree = await api('GET', `/repos/${OWNER}/${REPO}/git/trees/${parent.tree.sha}?recursive=1`);
  const baseByPath = new Map((baseTree.tree || []).filter((t) => t.type === 'blob').map((t) => [t.path, t]));

  const localByPath = new Map(localFiles.map((rel) => [rel, path.join(root, rel)]));
  const entries = [];
  let uploaded = 0;

  // new / changed
  for (const rel of localFiles) {
    if (isSensitive(rel)) throw new Error(`Arquivo sensível não pode ser publicado: ${rel}`);
    const buffer = fs.readFileSync(localByPath.get(rel));
    const base = baseByPath.get(rel);
    if (base && base.sha === gitBlobSha(buffer)) continue;
    const blob = await api('POST', `/repos/${OWNER}/${REPO}/git/blobs`, {
      content: buffer.toString('base64'),
      encoding: 'base64',
    });
    entries.push({ path: rel, mode: '100644', type: 'blob', sha: blob.sha });
    uploaded += 1;
  }

  // deletions (paths in base that no longer exist locally)
  for (const [rel, item] of baseByPath) {
    if (!localByPath.has(rel)) {
      entries.push({ path: rel, mode: item.mode || '100644', type: 'blob', sha: null });
    }
  }

  console.log('FILES', localFiles.length, 'UPLOADED', uploaded, 'DELETED', entries.filter((e) => e.sha === null).length);

  const tree = await api('POST', `/repos/${OWNER}/${REPO}/git/trees`, {
    base_tree: parent.tree.sha,
    tree: entries,
  });

  const commit = await api('POST', `/repos/${OWNER}/${REPO}/git/commits`, {
    message: [
      'feat: remasteriza funcionamento do agente e prepara Climo 3.3.0',
      '',
      '- segurança: senha de ordem sanitizada, allowlists efetivas, DSH/shell/GUI protegidos',
      '- confiabilidade: lock único no --once, ledger com backup, timeout real e status correto',
      '- robustez: navegador, desktop, WhatsApp, Chrome e publicador com validações extras',
      '- testes: suíte pytest cobrindo fila, inbox, segurança, browser e executor',
      '- documentação da arquitetura e operação do agente',
    ].join('\n'),
    tree: tree.sha,
    parents: [parentSha],
  });

  await api('PATCH', `/repos/${OWNER}/${REPO}/git/refs/heads/${BRANCH}`, {
    sha: commit.sha,
    force: false,
  });
  console.log('COMMIT', commit.sha);
  console.log('COMMIT_URL', commit.html_url);

  try {
    const updated = await api('PATCH', `/repos/${OWNER}/${REPO}`, {
      description: 'Climo — Auto Agent para Windows. Automação local, controle visual e relatórios. Site, downloads e código-fonte.',
      homepage: 'https://isaque-medeiros.github.io/Gemini-Integration-Projetc/',
      topics: ['ai-agent', 'windows-automation', 'desktop-automation', 'python', 'uia', 'playwright'],
    });
    console.log('REPO_METADATA', updated.homepage);
  } catch (error) {
    console.log('REPO_METADATA_WARNING', error.message);
  }
}

main().catch((error) => {
  console.error('PUBLISH_FAILED', error.message);
  process.exit(1);
});
