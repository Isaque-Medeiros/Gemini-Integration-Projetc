import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import express from 'express';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const DOCS_DIR = path.join(__dirname, 'docs');

const app = express();
const PORT = Number(process.env.PORT) || 3000;
const HOST = '0.0.0.0';

app.disable('x-powered-by');

app.use('/.well-known', express.static(path.join(__dirname, '.well-known')));

app.get(['/docs', '/docs/'], async (_req, res) => {
  try {
    const entries = await fs.readdir(DOCS_DIR, { withFileTypes: true });
    const files = entries
      .filter((entry) => entry.isFile() && entry.name.endsWith('.md'))
      .map((entry) => entry.name)
      .sort((a, b) => a.localeCompare(b));

    const items = files
      .map((name) => {
        const safe = encodeURIComponent(name);
        return `<li><strong>${name}</strong> — <a href="/docs/${safe}?view=1">Abrir no navegador</a> · <a href="/docs/${safe}" download="${name}">Baixar .md</a></li>`;
      })
      .join('\n');

    res.type('html').send(`<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Climo — Documentos (/docs)</title>
  <style>
    body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;max-width:760px;margin:40px auto;padding:0 20px;color:#0b1b33;background:#eef4ff}
    main{background:#fff;border:1px solid #d3dded;border-radius:16px;padding:24px}
    h1{margin:0 0 8px;font-size:1.35rem}
    p{color:#5a6b85;margin:0 0 18px}
    li{margin:10px 0;line-height:1.6}
    a{color:#0a5cff;text-decoration:none;font-weight:600}
    a:hover{text-decoration:underline}
  </style>
</head>
<body>
  <main>
    <h1>Pasta /docs — Climo</h1>
    <p>Arquivos de documentação disponíveis no projeto:</p>
    <ul>${items}</ul>
  </main>
</body>
</html>`);
  } catch {
    res.status(404).sendFile(path.join(__dirname, 'index.html'));
  }
});

app.get('/docs/:filename', async (req, res, next) => {
  if (req.query.view !== '1') {
    return next();
  }
  const safeName = path.basename(req.params.filename);
  if (!safeName.endsWith('.md')) {
    return next();
  }
  try {
    const content = await fs.readFile(path.join(DOCS_DIR, safeName), 'utf8');
    res.setHeader('Content-Type', 'text/plain; charset=utf-8');
    return res.send(content);
  } catch {
    return next();
  }
});

app.use(express.static(__dirname, { dotfiles: 'ignore', index: 'index.html' }));

app.get('/health', (_req, res) => {
  res.json({ status: 'ok' });
});

app.use((_req, res) => {
  res.status(404).sendFile(path.join(__dirname, 'index.html'));
});

app.listen(PORT, HOST, () => {
  console.log(`Climo static server listening on http://${HOST}:${PORT}`);
});
