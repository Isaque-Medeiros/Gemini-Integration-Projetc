import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from './_pw/node_modules/playwright-core/index.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const url = pathToFileURL(path.join(root, 'index.html')).href;
const out = path.join(root, 'research');
fs.mkdirSync(out, { recursive: true });

const chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe';

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: chrome,
    args: ['--disable-crash-reporter', '--disable-breakpad', '--disable-features=Crashpad'],
  });

  const errors = [];
  const desktop = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await desktop.newPage();
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
  await page.goto(url, { waitUntil: 'load' });
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(2200);

  const desktopCheck = await page.evaluate(() => {
    const cs = (el) => getComputedStyle(el);
    const heroCard = document.querySelector('.hero-card');
    const primaryBtn = document.querySelector('.download-card--primary .btn-primary') || document.querySelector('.btn-primary');
    return {
      title: document.title,
      h1: document.querySelector('h1').innerText.replace(/\s+/g, ' '),
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      pageHeight: document.documentElement.scrollHeight,
      bodyBg: cs(document.body).backgroundColor,
      heroCardBg: cs(heroCard).backgroundImage.slice(0, 80),
      primaryBtnBg: cs(primaryBtn).backgroundColor,
      revealVisible: document.querySelectorAll('.reveal.is-visible').length,
      revealTotal: document.querySelectorAll('.reveal').length,
      demoStatus: document.querySelector('[data-demo-status]')?.textContent,
      statValues: [...document.querySelectorAll('.stat-value')].map((s) => s.textContent),
    };
  });
  console.log('DESKTOP_CHECK', JSON.stringify(desktopCheck));

  await page.screenshot({ path: path.join(out, 'climo-desktop-top.png') });

  // scroll to load lazy images and reveal
  await page.evaluate(async () => {
    const step = 700;
    for (let y = 0; y < document.body.scrollHeight; y += step) {
      window.scrollTo(0, y);
      await new Promise((r) => setTimeout(r, 100));
    }
    window.scrollTo(0, document.body.scrollHeight);
  });
  await page.waitForTimeout(800);
  const imagesCheck = await page.evaluate(() => ({
    galleryImagesLoaded: [...document.querySelectorAll('.gallery-card img')].every((img) => img.complete && img.naturalWidth > 0),
    revealsAfterScroll: document.querySelectorAll('.reveal.is-visible').length,
    revealsTotal: document.querySelectorAll('.reveal').length,
  }));
  console.log('IMAGES_CHECK', JSON.stringify(imagesCheck));

  // copy button
  await page.locator('.copy-btn').first().click();
  await page.waitForTimeout(300);
  const copy = await page.evaluate(async () => ({
    label: document.querySelector('.copy-btn .copy-label').textContent,
    copied: document.querySelector('.copy-btn').classList.contains('is-copied'),
    live: document.getElementById('live-region').textContent,
  }));
  console.log('COPY_CHECK', JSON.stringify(copy));

  await desktop.close();

  const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const mp = await mobile.newPage();
  await mp.goto(url, { waitUntil: 'load' });
  await mp.evaluate(() => document.fonts.ready);
  await mp.waitForTimeout(600);
  const mobileCheck = await mp.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
    menuToggle: getComputedStyle(document.querySelector('.menu-toggle')).display,
    navDisplay: getComputedStyle(document.getElementById('site-nav')).display,
    h1Size: getComputedStyle(document.querySelector('h1')).fontSize,
  }));
  console.log('MOBILE_CHECK', JSON.stringify(mobileCheck));
  await mp.locator('.menu-toggle').click();
  const navOpen = await mp.evaluate(() => ({
    expanded: document.querySelector('.menu-toggle').getAttribute('aria-expanded'),
    navDisplay: getComputedStyle(document.getElementById('site-nav')).display,
  }));
  console.log('MOBILE_NAV', JSON.stringify(navOpen));
  await mp.screenshot({ path: path.join(out, 'climo-mobile-top.png') });
  await mobile.close();

  console.log('ERRORS', JSON.stringify(errors));
  await browser.close();
})().catch((e) => {
  console.error('QA_FAILED', e);
  process.exit(1);
});
