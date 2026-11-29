// Current React screens, Light theme and Korean. All content is fictional.
// Uses only an existing development browser; no service, database or model calls.
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readdirSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { readmeScreenshotFixture } from './readme-screenshot-fixture.mjs';

const output = fileURLToPath(new URL('../../assets/screenshots/', import.meta.url));
const matrixVariants = process.argv.includes('--matrix-variants');
mkdirSync(output, { recursive: true });
const bundle = await build({
  entryPoints: [fileURLToPath(new URL('../src/main.jsx', import.meta.url))],
  plugins: [{ name: 'offline-readme-api', setup(builder) {
    builder.onLoad({ filter: /\/api\.js$/ }, () => ({ contents: readmeScreenshotFixture(), loader: 'js' }));
  } }],
  bundle: true, write: false, outfile: join(output, 'bundle.js'), platform: 'browser', format: 'iife', jsx: 'automatic',
  define: { 'process.env.NODE_ENV': '"production"' }, loader: { '.md': 'text', '.woff2': 'dataurl' }, logLevel: 'silent',
});
const archive = join(homedir(), '.cache/uv/archive-v0');
const driver = process.env.PLAYWRIGHT_MODULE || (existsSync(archive) ? readdirSync(archive).map(name => join(archive, name, 'playwright/driver/package/index.mjs')).find(existsSync) : null);
if (!driver) throw Error('A cached development Playwright is required. No download is attempted.');
const executablePath = process.env.CHROMIUM_PATH || join(homedir(), '.cache/ms-playwright/chromium-1208/chrome-linux64/chrome');
if (!existsSync(executablePath)) throw Error('An existing development Chromium is required. No download is attempted.');
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath, headless: true, args: ['--no-sandbox'] });
const errors = [], requests = [], screenshots = [];
let page;
try {
  page = await browser.newPage({ viewport: { width: 1600, height: 1150 }, reducedMotion: 'reduce', timezoneId: 'Asia/Seoul' });
  page.setDefaultTimeout(15000);
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
  await page.route('**/*', route => {
    if (route.request().url().split('#')[0] === 'https://fixture.invalid/') return route.fulfill({ contentType: 'text/html', body: '<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><div id="root"></div></body></html>' });
    requests.push(route.request().url()); return route.abort();
  });
  await page.goto('https://fixture.invalid/#overview');
  await page.evaluate(() => {
    localStorage.setItem('waf-console-theme', 'light');
    localStorage.setItem('waf-console-locale', 'ko');
  });
  await page.addStyleTag({ content: bundle.outputFiles.find(file => file.path.endsWith('.css')).text });
  await page.addScriptTag({ content: bundle.outputFiles.find(file => file.path.endsWith('.js')).text });
  await page.locator('.r3-overview').waitFor();
  const go = hash => page.evaluate(hash => { location.hash = hash; scrollTo(0, 0); }, hash);
  const snap = async name => {
    await page.evaluate(async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); });
    assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'light', name + ' must use Light');
    assert.equal(await page.evaluate(() => document.documentElement.lang), 'ko', name + ' must use Korean');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, name + ' must fit the page');
    assert.equal(await page.getByRole('alert').count(), 0, name + ' must not show an error');
    await page.screenshot({ path: join(output, name + '.png'), fullPage: false });
    screenshots.push(name);
  };
  await go('#analyses/11111111-1111-4111-8111-111111111111');
  await page.locator('.analysis-workspace .decision-hero-summary').waitFor();
  await page.getByRole('button', { name: '근거 1 원문 보기', exact: true }).click();
  await page.locator('.test-payload-panel mark').waitFor();
  assert.match(await page.locator('.test-payload-panel mark').innerText(), /OR 1=1/);
  assert.equal(await page.locator('.test-results-pane').count(), 1);
  assert.equal(await page.locator('.test-input-pane').count(), 1);
  await snap('analysis');

  await go('#evaluate/tests/00000008-1111-4111-8111-111111111111');
  await page.locator('.test-run-detail').waitFor();
  await page.getByRole('tab', { name: '평가 상세', exact: true }).click();
  await page.locator('.oe-matrix-grid').waitFor();
  assert.equal(await page.locator('[data-matrix-cell]').count(), 9);
  const matrixColors = await page.evaluate(() => Object.fromEntries(['tp', 'fp'].map(key => {
    const style = getComputedStyle(document.querySelector(`[data-matrix-cell="${key}"]`));
    return [key, { color: style.color, background: style.backgroundColor }];
  })));
  assert.deepEqual(matrixColors, {
    tp: { color: 'rgb(56, 105, 200)', background: 'rgb(237, 243, 255)' },
    fp: { color: 'rgb(189, 63, 84)', background: 'rgb(255, 240, 242)' },
  }, 'Light matrix must use the selected blue match and red mismatch palette');
  await snap('evaluation');
  if (matrixVariants) {
    const variants = [ ['purple', '#5b48c9', '#f0edff'], ['blue', '#3869c8', '#edf3ff'] ];
    const paths = [];
    for (const [name, ink, background] of variants) {
      await page.evaluate(({ ink, background }) => {
        document.documentElement.style.setProperty('--matrix-match-text', ink);
        document.documentElement.style.setProperty('--matrix-match-soft', background);
      }, { ink, background });
      const path = join(tmpdir(), 'preview-matrix-' + name + '.png');
      await page.locator('.oe-matrix-panel').screenshot({ path }); paths.push(path);
    }
    await page.evaluate(() => {
      document.documentElement.style.removeProperty('--matrix-match-text');
      document.documentElement.style.removeProperty('--matrix-match-soft');
    });
    console.log(JSON.stringify({ matrixVariants: paths, matchOnly: true, theme: 'Light', locale: 'KR' }));
  }

  await page.getByRole('tab', { name: '통계 요약', exact: true }).click();
  await page.locator('.test-stat-table .tabulator-row').first().waitFor();
  await page.getByRole('button', { name: '기준 추가', exact: true }).click();
  await page.getByRole('button', { name: '기준 추가', exact: true }).click();
  await page.getByRole('combobox', { name: '집계 기준 3', exact: true }).selectOption('waf_action');
  await page.waitForFunction(() => fixture.statisticsReads.at(-1)?.group_by === 'signature,company_name,waf_action');
  await page.locator('.oe-stat-group-panel').evaluate(node => { scrollTo(0, node.getBoundingClientRect().top + scrollY - 90); });
  await snap('statistics');

  await go('#configure/parsers/sessions/00000640-1111-4111-8111-111111111111/formats');
  await page.locator('.pw-v2-review').waitFor();
  await page.locator('.pw-log-table .tabulator-row').first().waitFor();
  await page.locator('.pw-raw-source').waitFor();
  assert.match(await page.locator('.pw-raw-source').innerText(), /username/);
  assert.match(await page.locator('.pw-normalized-fields').innerText(), /본문/);
  assert.equal(await page.locator('.pw-v2-compare').count(), 1);
  await page.getByRole('combobox', { name: '로그 형식', exact: true }).selectOption('body-literal');
  await page.locator('.pw-v2-case-heading').evaluate(node => { scrollTo(0, node.getBoundingClientRect().top + scrollY - 90); });
  await snap('parser');

  assert.deepEqual(errors, []); assert.deepEqual(requests, []);
  assert.deepEqual(await page.evaluate(() => fixture.unknown), []);
  assert.equal(await page.evaluate(() => fixture.writes.length + fixture.workbench.writes.length), 0);
  assert.equal(await page.evaluate(() => fixture.reads.some(row => row.name === 'rawEvent')), true);
  assert.equal(await page.evaluate(() => fixture.reads.some(row => row.name === 'agentRuns')), false);
  assert.equal(await page.evaluate(() => fixture.blockedFetches.length), 0);
  console.log(JSON.stringify({ status: 'passed', screenshots, theme: 'Light', locale: 'KR', viewport: '1600x1150', output, externalRequests: requests.length, errors, writes: 0 }));
} catch (error) {
  if (page) console.error(JSON.stringify({ hash: await page.evaluate(() => location.hash), text: await page.locator('body').innerText(), errors }));
  throw error;
} finally { await browser.close(); }
