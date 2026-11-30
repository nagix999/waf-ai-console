import test from 'node:test';
import assert from 'node:assert/strict';
import { sourcePages, sourcePageForOffset, findSourceMatches, sourcePageSegments, replaceSourceSegment } from './parserSourcePaging.js';

test('paging preserves every character and contiguous Python-compatible offsets', () => {
  for (const raw of ['', '한글😀/\u2028한글', 'a\r\nb\nc\rd', 'x'.repeat(20001), 'A\tB\tC', '<script>/@/</script>']) {
    const pages = sourcePages(raw, { columns: 9, linesPerPage: 2 });
    assert.equal(pages.map(page => page.text).join(''), raw);
    assert.equal(pages[0].start, 0);
    assert.equal(pages.at(-1).end, Array.from(raw).length);
    pages.forEach((page, index) => {
      assert.equal(page.text, Array.from(raw).slice(page.start, page.end).join(''));
      if (index) assert.equal(page.start, pages[index - 1].end);
    });
  }
});

test('one-line content wraps into bounded pages, with wide characters accounted for', () => {
  assert.equal(sourcePages('1234567890', { columns: 5, linesPerPage: 1 }).length, 2);
  assert.equal(sourcePages('가나다라마', { columns: 5, linesPerPage: 1 }).length, 3);
  assert.equal(sourcePages('😀😀😀😀😀', { columns: 5, linesPerPage: 1 }).length, 3);
  assert.deepEqual(sourcePages('a\r\nb\r\nc', { columns: 20, linesPerPage: 1 }).map(page => page.text), ['a\r\n', 'b\r\n', 'c']);
});

test('spans crossing a page boundary highlight only their exact original positions', () => {
  const raw = '한😀AB/@/CD\nEnd';
  const pages = sourcePages(raw, { columns: 5, linesPerPage: 1 });
  const marks = [{ start: 1, end: 8 }];
  const fragments = pages.flatMap(page => sourcePageSegments(raw, page, marks, [{ start: 4, end: 7 }]));
  assert.equal(fragments.map(part => part.text).join(''), raw);
  assert.equal(fragments.filter(part => part.highlighted).map(part => part.text).join(''), Array.from(raw).slice(1, 8).join(''));
  assert.equal(fragments.filter(part => part.excluded).map(part => part.text).join(''), '/@/');
  for (let i = 0; i < Array.from(raw).length; i++) {
    const index = sourcePageForOffset(pages, i);
    assert.ok(pages[index].start <= i && pages[index].end > i);
  }
  assert.equal(sourcePageForOffset(pages, 10000), pages.length - 1);
});

test('literal search returns code point offsets and never treats text as regex or HTML', () => {
  assert.deepEqual(findSourceMatches('😀a😀a', 'a'), [{ start: 1, end: 2 }, { start: 3, end: 4 }]);
  assert.deepEqual(findSourceMatches('a.*a /@/ /@/', '/@/'), [{ start: 5, end: 8 }, { start: 9, end: 12 }]);
  assert.deepEqual(findSourceMatches('a.*a', '.*'), [{ start: 1, end: 3 }]);
  assert.deepEqual(findSourceMatches('😀', '\ude00'), []);
  assert.equal(findSourceMatches('x'.repeat(10000), 'x').length, 500);
  assert.deepEqual(findSourceMatches('text', ''), []);
});

test('invalid spans never cause a guessed highlight or remove source data', () => {
  const raw = 'literal /@/ text', page = sourcePages(raw)[0];
  const spans = [{ start: -1, end: 2 }, { start: 1.5, end: 2 }, { start: 0, end: 999 }];
  const parts = sourcePageSegments(raw, page, spans, spans);
  assert.equal(parts.map(part => part.text).join(''), raw);
  assert.ok(parts.every(part => !part.highlighted && !part.excluded));
  assert.equal(sourcePageForOffset([], 10), 0);
  assert.equal(sourcePages('raw', { columns: -1, linesPerPage: 0 })[0].text, 'raw');
});

test('editing one segment retains every earlier and later Unicode character', () => {
  const raw = '앞🙂' + '값/@/\r\n'.repeat(500) + '마지막😀';
  const pages = sourcePages(raw, { columns: 16, linesPerPage: 2 });
  for (const segment of [pages[0], pages[Math.floor(pages.length / 2)], pages.at(-1)]) {
    assert.equal(replaceSourceSegment(raw, segment, segment.text), raw);
    const replacement = '수정😀\n새 값/@/';
    const actual = replaceSourceSegment(raw, segment, replacement);
    assert.equal(actual, Array.from(raw).slice(0, segment.start).join('') + replacement + Array.from(raw).slice(segment.end).join(''));
  }
  assert.equal(replaceSourceSegment('', { start: 0, end: 0, text: '' }, '새 값😀'), '새 값😀');
  assert.throws(() => replaceSourceSegment(raw, { ...pages[0], text: 'stale' }, 'x'), /invalid_source_segment/);
  assert.throws(() => replaceSourceSegment(raw, { start: -1, end: 2, text: '' }, 'x'), /invalid_source_segment/);
});
