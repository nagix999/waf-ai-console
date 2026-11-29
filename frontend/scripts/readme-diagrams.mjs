// Editable source for the README diagrams. Renders locally without a service,
// database, model call, package download or external resource request.
// Run: node frontend/scripts/readme-diagrams.mjs
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const output = fileURLToPath(new URL('../../assets/diagrams/', import.meta.url));
const colors = {
  ink: '#1b2b45', muted: '#62738b', blue: '#3567d6', blueSoft: '#edf3ff',
  teal: '#16877f', tealSoft: '#eaf7f4', purple: '#7354b8', purpleSoft: '#f3effb',
  border: '#dce5f0', line: '#8b9fbc', surface: '#ffffff', background: '#f5f7fc',
};
const xml = value => String(value).replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' }[char]));
const rect = (x, y, width, height, fill, stroke = 'none', radius = 18, extra = '') =>
  `<rect x="${x}" y="${y}" width="${width}" height="${height}" rx="${radius}" fill="${fill}" stroke="${stroke}" ${extra}/>`;
const text = (x, y, value, size = 23, fill = colors.ink, weight = 400, extra = '') =>
  `<text x="${x}" y="${y}" font-size="${size}" font-weight="${weight}" fill="${fill}" ${extra}>${xml(value)}</text>`;
const path = (d, { color = colors.line, dashed = false, both = false, arrow = true } = {}) =>
  `<path d="${d}" fill="none" stroke="${color}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" ${dashed ? 'stroke-dasharray="7 7"' : ''} ${both ? 'marker-start="url(#arrow-start)"' : ''} ${arrow ? 'marker-end="url(#arrow-end)"' : ''}/>`;
const glyphs = {
  web: '<rect x="2" y="3" width="28" height="25" rx="4"/><path d="M2 10h28M7 7h.1M11 7h.1M10 17l-4 3 4 3M22 17l4 3-4 3M18 15l-4 10"/>',
  integration: '<path d="M12 4H7a3 3 0 0 0-3 3v5M20 4h5a3 3 0 0 1 3 3v5M4 20v5a3 3 0 0 0 3 3h5M28 20v5a3 3 0 0 1-3 3h-5M11 11l-5 5 5 5M21 11l5 5-5 5M18 10l-4 12"/>',
  api: '<path d="M16 2l12 5v9c0 7-5 11-12 14C9 27 4 23 4 16V7zM10 16l4 4 8-9"/>',
  database: '<ellipse cx="16" cy="6" rx="12" ry="4"/><path d="M4 6v20c0 5 24 5 24 0V6M4 16c0 5 24 5 24 0"/>',
  worker: '<rect x="6" y="6" width="20" height="20" rx="5"/><path d="M12 1v5M20 1v5M12 26v5M20 26v5M1 12h5M1 20h5M26 12h5M26 20h5M12 12h8v8h-8z"/>',
  check: '<path d="M7 3h18v26H7zM12 10h8M12 16l2 2 5-5M12 24h8"/>',
  server: '<rect x="3" y="3" width="26" height="11" rx="3"/><rect x="3" y="18" width="26" height="11" rx="3"/><path d="M8 8h.1M8 23h.1M14 8h9M14 23h9"/>',
  cloud: '<path d="M8 25a7 7 0 0 1-1-14A10 10 0 0 1 26 9a8 8 0 0 1-1 16zM11 20l4-4-4-4M18 20h5"/>',
  input: '<path d="M9 3h12l7 7v19H9zM21 3v7h7M2 17h16M12 12l6 5-6 5"/>',
  primary: '<path d="M13 3a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM21 21l8 8M8 13h10M13 8v10"/>',
  verifier: '<path d="M16 3L3 10v12l13 7 13-7V10zM3 10l13 7 13-7M16 17v12M11 10l4 3 7-4"/>',
  policy: '<path d="M5 3h22v26H5zM11 10h10M11 16h10M11 22h5M20 22l2 2 5-6"/>',
  evidence: '<rect x="3" y="4" width="19" height="23" rx="3"/><path d="M9 10h7M9 16h7M9 22h4M23 14h6v15H15v-2"/>',
};
const icon = (name, x, y, color = colors.blue) =>
  `<g transform="translate(${x} ${y})" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${glyphs[name]}</g>`;
const chip = (x, y, width, label, color = colors.blue, fill = colors.blueSoft) =>
  rect(x, y, width, 34, fill, 'none', 9) + text(x + width / 2, y + 23, label, 17, color, 600, 'text-anchor="middle"');
const node = ({ x, y, width, height, title, lines = [], symbol, accent = colors.blue, soft = colors.blueSoft, badge }) => {
  const titleY = y + 39;
  return `<g data-node="${xml(title)}">` +
    rect(x, y, width, height, colors.surface, colors.border, 18, 'filter="url(#card-shadow)"') +
    rect(x + 21, y + 23, 52, 52, soft, 'none', 15) + icon(symbol, x + 31, y + 33, accent) +
    text(x + 91, titleY, title, 27, colors.ink, 700) +
    lines.map((line, index) => text(x + 91, y + 75 + index * 30, line, 21, colors.muted)).join('') +
    (badge ? chip(x + width - badge.width - 22, y + 19, badge.width, badge.label, accent, soft) : '') + '</g>';
};

function diagram({ title, subtitle, height, body, description }) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="${height}" viewBox="0 0 1280 ${height}" role="img" aria-labelledby="diagram-title diagram-description">
<title id="diagram-title">${xml(title)}</title><desc id="diagram-description">${xml(description)}</desc>
<defs>
  <filter id="card-shadow" x="-10%" y="-15%" width="120%" height="140%"><feDropShadow dx="0" dy="4" stdDeviation="7" flood-color="#243d6c" flood-opacity=".045"/></filter>
  <marker id="arrow-end" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M2 1.5 8.5 5 2 8.5" fill="none" stroke="${colors.line}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></marker>
  <marker id="arrow-start" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M8 1.5 1.5 5 8 8.5" fill="none" stroke="${colors.line}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></marker>
</defs>
<style>text{font-family:'Noto Sans CJK KR','Noto Sans KR',sans-serif;font-kerning:normal}text{letter-spacing:-.3px}</style>
${rect(1, 1, 1278, height - 2, colors.background, '#e4eaf3', 28)}
${rect(48, 43, 5, 22, colors.blue, 'none', 2)}
${text(66, 61, 'WAF AI CONSOLE', 16, colors.blue, 700, 'letter-spacing="1.5"')}
${text(48, 113, title, 37, colors.ink, 700)}
${text(48, 149, subtitle, 21, colors.muted)}
${body}
</svg>`;
}

const architecture = diagram({
  title: 'WAF 로그에서 분석 결과까지',
  subtitle: '접수, 비동기 처리, 결과 제공을 분리한 서비스 구성',
  height: 1170,
  description: '관리자 웹과 로그 수집기가 FastAPI를 통해 작업을 접수합니다. API와 분석 worker, 검증 및 파서 관리 worker는 SQLite WAL에 작업과 결과를 저장합니다. 두 worker는 지정된 프로필의 내부 vLLM 또는 승인된 OpenAI를 호출합니다. 원문과 Agent 입출력은 암호화 저장합니다.',
  body: [
    node({ x: 48, y: 192, width: 568, height: 104, title: '관리자 웹', lines: ['분석 확인 / 테스트와 평가 / 데이터 관리'], symbol: 'web' }),
    node({ x: 664, y: 192, width: 568, height: 104, title: '로그 수집기와 외부 서비스', lines: ['Production / Test API 키로 연동'], symbol: 'integration' }),
    path('M332 304 V344', { both: true }), path('M948 304 V344', { both: true }),
    node({ x: 48, y: 352, width: 1184, height: 104, title: '접수와 조회 API', lines: ['인증, 입력 검증, 분석 요청 접수와 결과 조회'], symbol: 'api', badge: { label: 'FastAPI', width: 112 } }),
    rect(48, 514, 1184, 320, '#eef2f8', colors.border, 22),
    text(76, 549, '작업과 저장', 18, colors.muted, 600),
    text(1204, 549, '작업 선점 / lease 기반 복구', 18, colors.muted, 400, 'text-anchor="end"'),
    path('M640 464 V565', { both: true }),
    node({ x: 76, y: 574, width: 1128, height: 92, title: 'SQLite WAL', lines: [], symbol: 'database', accent: colors.teal, soft: colors.tealSoft }),
    text(418, 612, '작업 큐 / 분석 결과 / 실행 설정', 22, colors.ink, 500),
    text(418, 643, '원문과 Agent 입출력은 암호화 저장', 20, colors.muted),
    path('M346 674 V706', { both: true }), path('M934 674 V706', { both: true }),
    node({ x: 76, y: 714, width: 548, height: 96, title: '분석 worker', lines: ['일반 분석과 별도 근거 정리 작업'], symbol: 'worker', accent: colors.teal, soft: colors.tealSoft }),
    node({ x: 656, y: 714, width: 548, height: 96, title: '검증과 파서 관리 worker', lines: ['모델 기능 검증 / 선택형 평가 / 규칙 작성'], symbol: 'check', accent: colors.teal, soft: colors.tealSoft }),
    path('M346 818 V856 Q346 868 358 868 H628 Q640 868 640 880 V930', { arrow: true }),
    path('M934 818 V856 Q934 868 922 868 H652 Q640 868 640 880', { arrow: false }),
    rect(48, 930, 1184, 170, colors.surface, colors.border, 22),
    text(76, 964, '역할별로 지정한 LLM 프로필', 19, colors.muted, 600),
    node({ x: 76, y: 984, width: 548, height: 92, title: '내부 vLLM', lines: ['허용된 사설 IP와 포트로만 연결'], symbol: 'server', accent: colors.purple, soft: colors.purpleSoft }),
    node({ x: 656, y: 984, width: 548, height: 92, title: 'OpenAI', lines: ['공식 HTTPS / 외부 전송 승인 필요'], symbol: 'cloud', accent: colors.purple, soft: colors.purpleSoft }),
    text(640, 1139, '지정한 프로필을 사용하며 다른 공급자로 자동 전환하지 않습니다.', 21, colors.muted, 400, 'text-anchor="middle"'),
  ].join(''),
});

const analysis = diagram({
  title: '요청의 동작을 해석하고, 근거로 판정',
  subtitle: '같은 입력을 독립적으로 검토하고 서버 정책으로 최종 결과를 결정',
  height: 1190,
  description: '원문과 파싱 및 디코딩 보조 정보를 준비한 뒤 Primary가 분석합니다. Verifier는 서버 정책에 따라 Primary의 답변 없이 같은 입력을 독립 분석합니다. 필수 Verifier 실패나 판정 불일치는 서버가 보류로 처리합니다. 필요하면 별도 근거 정리 모델이 반복 설명의 대표를 선택합니다. 핵심 근거가 준비된 뒤 웹과 API 및 보고서에 같은 결과를 제공합니다.',
  body: [
    node({ x: 48, y: 192, width: 1184, height: 110, title: '원문을 보존하고 분석 입력 준비', lines: ['HTTP 구조 확인 / 디코딩 보조 / 원문에 연결된 근거 후보 구성'], symbol: 'input', badge: { label: '코드 기반 처리', width: 153 } }),
    path('M640 310 V332 Q640 344 628 344 H344 Q332 344 332 356 V384'),
    path('M640 310 V332 Q640 344 652 344 H936 Q948 344 948 356 V384', { dashed: true }),
    chip(48, 350, 98, 'PRIMARY'), chip(664, 350, 112, 'VERIFIER', colors.purple, colors.purpleSoft),
    node({ x: 48, y: 392, width: 568, height: 156, title: '1차 위협 분석', lines: ['요청의 동작과 보안 의미를 해석', '판정, 심각도와 원문 근거 작성'], symbol: 'primary' }),
    node({ x: 664, y: 392, width: 568, height: 156, title: '조건부 독립 검증', lines: ['Primary의 답변 없이 같은 입력 분석', '실행 여부는 서버 정책으로 결정'], symbol: 'verifier', accent: colors.purple, soft: colors.purpleSoft }),
    path('M332 556 V576 Q332 588 344 588 H628 Q640 588 640 600 V614'),
    path('M948 556 V576 Q948 588 936 588 H652 Q640 588 640 600', { dashed: true, arrow: false }),
    node({ x: 48, y: 622, width: 1184, height: 110, title: '서버 정책으로 최종 판정', lines: ['필수 Verifier 실패 또는 판정 불일치는 보류 처리'], symbol: 'policy', accent: colors.teal, soft: colors.tealSoft, badge: { label: '판정 결합', width: 120 } }),
    path('M640 740 V792'),
    node({ x: 48, y: 800, width: 1184, height: 142, title: '중복을 줄이고 대표 근거 선택', lines: ['설정된 경우 별도 근거 정리 모델로 반복 설명의 대표를 선택', '원문과 역할별 이력은 보존하며 판정과 심각도는 변경하지 않음'], symbol: 'evidence', badge: { label: '정리 모델은 선택', width: 174 } }),
    path('M640 950 V1002'),
    rect(48, 1010, 1184, 110, '#203d72', 'none', 20),
    text(80, 1053, '동일한 핵심 근거로 결과 제공', 28, '#ffffff', 700),
    text(80, 1089, '표시할 근거가 준비된 뒤 완료 결과를 제공', 21, '#d5e2fb'),
    chip(822, 1048, 98, '웹 UI', '#ffffff', '#36598f'),
    chip(936, 1048, 98, 'API v3', '#ffffff', '#36598f'),
    chip(1050, 1048, 150, 'PDF / Excel', '#ffffff', '#36598f'),
    text(640, 1160, 'Verifier 분기는 입력 관계를 나타냅니다. 모든 분석에서 병렬 실행하는 것은 아닙니다.', 20, colors.muted, 400, 'text-anchor="middle"'),
  ].join(''),
});

// Reuse a development browser if already installed. Never install Chromium or
// add an application/runtime dependency just to render documentation assets.
const archive = join(homedir(), '.cache/uv/archive-v0');
const driver = process.env.PLAYWRIGHT_MODULE || (existsSync(archive)
  ? readdirSync(archive).map(name => join(archive, name, 'playwright/driver/package/index.mjs')).find(existsSync) : null);
assert.ok(driver, 'An existing development Playwright is required; no download is attempted.');
const executablePath = process.env.CHROMIUM_PATH || join(homedir(), '.cache/ms-playwright/chromium-1208/chrome-linux64/chrome');
assert.ok(existsSync(executablePath), 'An existing development Chromium is required; no download is attempted.');
const { chromium } = await import(pathToFileURL(driver).href);
const browser = await chromium.launch({ executablePath, headless: true, args: ['--no-sandbox'] });
const artifacts = [];
try {
  const page = await browser.newPage({ deviceScaleFactor: 2, reducedMotion: 'reduce' });
  const errors = [], requests = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => { requests.push(route.request().url()); return route.abort(); });
  mkdirSync(output, { recursive: true });
  for (const [name, source, height] of [ ['system-architecture', architecture, 1170], ['analysis-flow', analysis, 1190] ]) {
    await page.setViewportSize({ width: 1280, height });
    await page.setContent(`<!doctype html><html lang="ko"><meta charset="utf-8"><style>html,body{margin:0;background:white}svg{display:block}</style>${source}</html>`);
    await page.evaluate(() => document.fonts.ready);
    const overflow = await page.locator('svg text').evaluateAll(nodes => nodes.flatMap(node => {
      const bounds = node.getBBox(), parent = node.closest('[data-node]'), canvas = node.ownerSVGElement;
      const box = parent?.querySelector('rect');
      const left = box ? box.x.baseVal.value + 12 : 20;
      const right = box ? box.x.baseVal.value + box.width.baseVal.value - 12 : canvas.viewBox.baseVal.width - 20;
      return bounds.x < left || bounds.x + bounds.width > right || bounds.y < 0 || bounds.y + bounds.height > canvas.viewBox.baseVal.height
        ? [{ text: node.textContent, bounds: { x: bounds.x, width: bounds.width }, left, right }] : [];
    }));
    assert.deepEqual(overflow, [], name + ': text must fit its card and canvas');
    const overlaps = await page.locator('svg text').evaluateAll(nodes => nodes.flatMap((node, i) => {
      const a = node.getBBox();
      return nodes.slice(i + 1).flatMap(other => {
        const b = other.getBBox();
        return Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > 2 &&
          Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > 2
          ? [[node.textContent, other.textContent]] : [];
      });
    }));
    assert.deepEqual(overlaps, [], name + ': labels must not overlap');
    const png = await page.locator('svg').screenshot({ type: 'png', omitBackground: false });
    assert.equal(png.readUInt32BE(16), 2560);
    assert.equal(png.readUInt32BE(20), height * 2);
    writeFileSync(join(output, name + '.svg'), source + '\n');
    writeFileSync(join(output, name + '.png'), png);
    artifacts.push({ name, width: 2560, height: height * 2, bytes: png.length });
  }
  assert.deepEqual(errors, []);
  assert.deepEqual(requests, [], 'diagrams must not request any external resources');
  console.log(JSON.stringify({ status: 'passed', artifacts, externalRequests: requests.length }));
} finally {
  await browser.close();
}
