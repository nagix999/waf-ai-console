import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { runInNewContext } from 'node:vm';
import { buildSync } from 'esbuild';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { requestSections, validSourceSpans, sourceTargetScrollTop } from './parserSourceViewer.js';
import { sourcePageSegments, findSourceMatches } from './parserSourcePaging.js';

function loadViewer() {
  const source = buildSync({ entryPoints: [fileURLToPath(new URL('./ParserSourceViewer.jsx', import.meta.url))],
    bundle: true, write: false, platform: 'node', format: 'cjs', packages: 'external',
    jsx: 'automatic', logLevel: 'silent' }).outputFiles[0].text;
  const module = { exports: {} };
  runInNewContext(source, { module, exports: module.exports, require: createRequire(import.meta.url) });
  return module.exports.default;
}

test('full source segments preserve exact Unicode text with verified spans and literal search', () => {
  const raw = '한😀글\r\n' + '<script>/@/\t😀'.repeat(2000) + '\n마지막😀';
  const length = Array.from(raw).length;
  const positions = validSourceSpans([{ start: 1, end: 2 }, { start: length - 4, end: length }], length);
  const exclusion = findSourceMatches(raw, '/@/', { limit: 1 });
  const parts = sourcePageSegments(raw, { start: 0, end: length }, positions, exclusion);
  assert.equal(parts.map(part => part.text).join(''), raw);
  assert.equal(parts.filter(part => part.highlighted).map(part => part.text).join(''), '😀마지막😀');
  assert.equal(parts.filter(part => part.excluded).map(part => part.text).join(''), '/@/');
});

test('invalid or repeated provenance spans neither invent excerpts nor alter offset order', () => {
  assert.deepEqual(validSourceSpans([
    { start: -1, end: 2 }, { start: 1.2, end: 2 }, { start: 0, end: 4 },
    { start: 1, end: 1 }, { start: 1, end: 3 }, { start: 1, end: 3 },
    { start: 0, end: 1 }, null,
  ], 3), [{ start: 1, end: 3 }, { start: 0, end: 1 }]);
  assert.deepEqual(validSourceSpans(null, 3), []);
});

test('search hit limit distinguishes exactly 500 hits from capped 500-plus results', () => {
  assert.equal(findSourceMatches('a'.repeat(500), 'a', { limit: 501 }).length, 500);
  assert.equal(findSourceMatches('a'.repeat(501), 'a', { limit: 501 }).length, 501);
});

test('local scroll target honors container geometry and clamps without document scrolling', () => {
  const geometry = { scrollTop: 300, scrollHeight: 1800, clientHeight: 200, containerTop: 400, clientTop: 1 };
  assert.equal(sourceTargetScrollTop({ ...geometry, targetTop: 470 }), 345);
  assert.equal(sourceTargetScrollTop({ ...geometry, targetTop: -10 }), 0);
  assert.equal(sourceTargetScrollTop({ ...geometry, targetTop: 9999 }), 1600);
  assert.equal(sourceTargetScrollTop({ ...geometry, scrollHeight: 120, targetTop: 800 }), 0);
  assert.equal(sourceTargetScrollTop({ ...geometry, targetTop: NaN }), 0);
});

test('full viewer safely renders complete source with native keyboard focus and no segment controls', () => {
  const Viewer = loadViewer(), raw = '한😀글\n<script>alert(1)</script> /@/ ' + 'LONG_VALUE '.repeat(1000) + 'END_OF_SOURCE';
  const html = renderToStaticMarkup(createElement(Viewer, { value: raw, label: '원문', searchable: true,
    highlighted: [{ start: 1, end: 2 }], excluded: [{ start: -1, end: 2 }] }));
  assert.match(html, /class="pw-source-viewer pw-source-viewer-tools /);
  assert.match(html, /aria-label="원문" tabindex="0"/);
  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.ok(html.includes('LONG_VALUE '.repeat(1000) + 'END_OF_SOURCE'));
  assert.ok(html.includes('/@/'));
  assert.ok(!html.includes('<script>'));
  assert.ok(!html.includes('<select'));
  assert.ok(!html.includes('구간 이동'));
  assert.ok(!html.includes('pw-excluded-source'));
  assert.match(html, /<mark[^>]*>😀<\/mark>/);
  const withoutExcerpt = renderToStaticMarkup(createElement(Viewer, { value: '추출값', label: '본문 추출값' }));
  assert.ok(!withoutExcerpt.includes('pw-source-navigation'));
});

test('v7 isolates device metadata by verified character range and rejects stale boundaries', () => {
  const metadata = "기기😀|기록||", request = "POST /orders HTTP/1.1";
  const n = Array.from(metadata).length;
  const row = { engine_version: 'generic-http-v7', valid_source_spans: true,
    parsed: { request_partition: { status: "separated", metadata_span: [0, n], request_span: [n, n + request.length] },
      raw_source_spans: { request_line: [[n, n + request.length]] } } };
  const data = { raw_payload: metadata + request, results: [row] };
  assert.equal(requestSections(data).request.text, request);
  assert.equal(requestSections(data).metadata.text, metadata);
  assert.equal(requestSections({ ...data, raw_payload: data.raw_payload + "x" }), null);
  assert.equal(requestSections({ ...data, results: [{ ...row, valid_source_spans: false }] }), null);
  assert.equal(requestSections({ ...data, results: [{ ...row, engine_version: 'generic-http-v6' }] }), null);
  row.parsed.request_partition.metadata_span[1]--;
  assert.equal(requestSections(data), null);
});
