import assert from 'node:assert/strict';
import test from 'node:test';
import { artifactUrl, readResult } from './results.js';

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
