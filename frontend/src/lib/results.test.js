import assert from 'node:assert/strict';
import test from 'node:test';
import { artifactUrl, r0Preview, readResult, summarizeVerdict } from './results.js';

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

function tool(state, name = 'strings', flags = []) {
  return { state, tool: name, flags };
}

test('terminal submissions with missing planned results cannot claim no findings or all skipped', () => {
  for (const status of ['done', 'completed']) {
    for (const state of ['nothing', 'skipped']) {
      const result = summarizeVerdict([tool(state)], {
        status, total_tools: 2, completed_tools: 2,
      });
      assert.equal(result.title, 'Analysis incomplete');
      assert.equal(result.seal, 'Review');
      assert.equal(result.missing, 1);
      assert.equal(result.count, '0 of 2 tools');
    }
  }
});

test('terminal submissions with zero returned rows distinguish missing work from no planned work', () => {
  const incomplete = summarizeVerdict([], { status: 'done', total_tools: 2 });
  assert.equal(incomplete.title, 'Analysis incomplete');
  assert.equal(incomplete.missing, 2);
  assert.equal(summarizeVerdict([], { status: 'done', total_tools: 0 }).title, 'No results');
});

test('full coverage retains clean no-finding and all-skipped verdicts', () => {
  const done = { status: 'done', total_tools: 2 };
  assert.equal(summarizeVerdict([tool('nothing'), tool('skipped', 'exiftool')], done).title,
    'No findings');
  const skipped = summarizeVerdict([tool('skipped'), tool('skipped', 'exiftool')], done);
  assert.equal(skipped.title, 'All tools skipped');
  assert.equal(skipped.missing, 0);
});

test('errors and timeouts remain incomplete even with every result present', () => {
  for (const state of ['error', 'timeout']) {
    const result = summarizeVerdict([tool('nothing'), tool(state, 'exiftool')], {
      status: 'done', total_tools: 2,
    });
    assert.equal(result.title, 'Analysis incomplete');
    assert.equal(result.errors, true);
    assert.equal(result.missing, 0);
  }
});

test('positive partial findings and flags remain visible while recording missing results', () => {
  const done = { status: 'done', total_tools: 2 };
  const found = summarizeVerdict([tool('found')], done);
  assert.equal(found.title, 'Findings detected');
  assert.equal(found.missing, 1);
  assert.equal(found.count, '1 of 2 tools');
  const flagged = summarizeVerdict([tool('found', 'strings', ['FLAG{example}'])], done);
  assert.equal(flagged.title, 'Flag found');
  assert.deepEqual(flagged.flags, ['FLAG{example}']);
  assert.equal(flagged.missing, 1);
});

test('queued, running and failed states keep their status even when rows are missing', () => {
  for (const [status, title, seal] of [
    ['queued', 'Queued', 'Running'],
    ['running', 'Analyzing…', 'Running'],
    ['failed', 'Analysis failed', 'Failed'],
  ]) {
    const result = summarizeVerdict([tool('skipped')], { status, total_tools: 2 });
    assert.equal(result.title, title);
    assert.equal(result.seal, seal);
    assert.equal(result.missing, 1);
  }
});

test('legacy snapshots without planned totals fall back to the returned tool count', () => {
  const result = summarizeVerdict([tool('nothing')], { status: 'done' });
  assert.equal(result.title, 'No findings');
  assert.equal(result.count, '0 of 1 tool');
  assert.equal(result.missing, 0);
});
