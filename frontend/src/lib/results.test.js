import assert from 'node:assert/strict';
import test from 'node:test';
import { artifactUrl, r0Preview, readResult } from './results.js';

const full = 'bitplanes/r_bit_0.png';
const thumb = 'bitplanes/previews/r_bit_0.png';
const url = path => artifactUrl('test', path);

test('verdict prefers the backend R0 preview even when the full plane is first', () => {
  const preview = 'bitplanes/small/r0.png';
  const meta = { views: { r_bit_0: { preview, full } } };
  assert.deepEqual(r0Preview('test', { files: [full, thumb], output: { meta } }),
    { src: url(preview), fallback: url(full) });
});

test('legacy file lists prefer thumbnails regardless of ordering', () => {
  for (const files of [[full, thumb], [thumb, full]]) {
    assert.deepEqual(r0Preview('test', { files }), { src: url(thumb), fallback: url(full) });
  }
});

test('missing or invalid thumbnails fall back safely without retrying the same image', () => {
  for (const preview of [undefined, full, '../invalid.png']) {
    const meta = { views: { r_bit_0: { preview, full } } };
    assert.deepEqual(r0Preview('test', { output: { meta } }), { src: url(full), fallback: null });
  }
  assert.deepEqual(r0Preview('test'), { src: null, fallback: null });
});

test('preserves detailed analyzer states inside the public status envelope', () => {
  for (const [state, status] of Object.entries({
    found: 'ok', nothing: 'ok', error: 'error', timeout: 'error', skipped: 'skipped',
  })) {
    assert.equal(readResult({ tool: 'strings', status, output: { analyzer_status: state } }).state, state);
  }
});

test('deduplicates flags and retains detections outside the preview', () => {
  const result = readResult({
    tool: 'strings', status: 'ok', summary: 'FLAG{first}',
    output: { text: 'FLAG{first}', meta: { highlights: [
      { kind: 'flag', value: 'FLAG{second}' }, { kind: 'url', value: 'example' },
    ] } },
  });
  assert.deepEqual(result.flags, ['FLAG{second}', 'FLAG{first}']);
  assert.equal(result.state, 'found');
});

test('only constructs same-origin artifact URLs with safe relative path segments', () => {
  assert.equal(artifactUrl('a', 'files/a #1'), '/api/submissions/a/files/files/a%20%231');
  for (const path of ['../data', '/etc', 'a/../b', 'https://example.org/file']) {
    assert.equal(artifactUrl('a', path), null);
  }
});
