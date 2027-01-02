import assert from 'node:assert/strict';
import { test } from 'node:test';
import { getPageWindow, PAGE_BYTES, toHexRows } from './hexView.js';

const encode = (text) => new TextEncoder().encode(text);

test('prints offsets, bytes and readable text', () => {
  const [row] = toHexRows(new Uint8Array([0x50, 0x4b, 0x03, 0x04]), { base: 0x10 });
  assert.equal(row.offset, '00000010');
  assert.deepEqual(row.segments, [{ hex: '50 4B 03 04', text: 'PK..', flag: false }]);
});

test('breaks into rows and keeps the short last one', () => {
  const rows = toHexRows(new Uint8Array(20), { perRow: 8 });
  assert.deepEqual(rows.map((row) => row.offset), ['00000000', '00000008', '00000010']);
  assert.equal(rows[2].segments[0].text, '....');
  assert.deepEqual(toHexRows(new Uint8Array()), []);
});

test('marks every flag, also across rows', () => {
  const rows = toHexRows(encode('..CTF{one}..CTF{two}'), {
    flags: ['CTF{two}', 'CTF{one}'],
    perRow: 8,
  });
  const marked = rows.flatMap((row) => row.segments).filter((segment) => segment.flag);
  assert.equal(marked.map((segment) => segment.text).join(''), 'CTF{one}CTF{two}');
});

test('marks a flag that crosses a page edge on both pages', () => {
  const flag = 'CTF{crosses_the_edge}';
  const file = new Uint8Array(PAGE_BYTES * 2);
  file.set(encode(flag), PAGE_BYTES - 5);
  const marked = [0, 1].map((page) => {
    const { from, to, start, end } = getPageWindow(page);
    return toHexRows(file.slice(from, to), { base: from, start, end, flags: [flag] })
      .flatMap((row) => row.segments)
      .filter((segment) => segment.flag)
      .map((segment) => segment.text)
      .join('');
  });
  assert.deepEqual(marked, [flag.slice(0, 5), flag.slice(5)]);
});
