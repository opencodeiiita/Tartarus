import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  ANALYZER_STATES,
  MAX_LINE_CHARS,
  buildArtifactUrl,
  buildReportName,
  buildShareUrl,
  collectFiles,
  collectFlags,
  countStates,
  extractFlags,
  formatDuration,
  formatMime,
  formatTimeLeft,
  getAnalyzerState,
  getDimensions,
  getDisplayLines,
  getFirstLimit,
  getLineWindow,
  getOutputText,
  getPlaneUrl,
  getResultTitle,
  getStructure,
  getToolTitle,
  getUploadName,
  getVerdict,
  groupPixelChunks,
  hasInvisible,
  isLongLine,
  revealInvisible,
  safeDownloadName,
  shortHash,
  sortResults,
  splitLines,
  toSegments,
} from './analysisResult.js';

const STATUS = { found: 'ok', nothing: 'ok', error: 'error', timeout: 'error', skipped: 'skipped' };

function tool(name, state, { text = '', meta = {}, files = [], summary = 'Summary' } = {}) {
  return {
    tool: name,
    status: STATUS[state],
    summary,
    output: { analyzer_status: state, text, meta },
    files,
    duration_ms: 120,
  };
}

test('reads all five analyzer states, and falls back to the three API states', () => {
  for (const state of ANALYZER_STATES) assert.equal(getAnalyzerState(tool('x', state)), state);
  assert.equal(getAnalyzerState({ status: 'ok', output: {} }), 'nothing');
  assert.equal(getAnalyzerState({ status: 'skipped' }), 'skipped');
  assert.equal(getAnalyzerState({ status: 'ok', output: { analyzer_status: 'hacked' } }), 'nothing');
  assert.equal(getAnalyzerState(undefined), 'error');
});

test('titles known tools, tidies unknown ones, and ignores prototype names', () => {
  assert.equal(getToolTitle('zsteg'), 'LSB patterns');
  assert.equal(getToolTitle('new_tool.v2'), 'New tool v2');
  assert.equal(getToolTitle('constructor'), 'Constructor');
  assert.equal(getToolTitle(''), 'Unknown tool');
});

test('sorts findings first without changing the original list', () => {
  const input = [tool('file', 'nothing'), tool('steghide', 'skipped'), tool('zsteg', 'found')];
  assert.deepEqual(sortResults(input).map((item) => item.tool), ['zsteg', 'file', 'steghide']);
  assert.equal(input[0].tool, 'file');
  assert.deepEqual(sortResults(null), []);
  assert.deepEqual(sortResults([null, 3, {}]), []);
});

test('finds flags from highlights and from text, and skips random matches', () => {
  const result = tool('strings', 'found', {
    text: 'junk ww{;F}!!\nTARTARUS{z1p_4ft3r_13nd}\nTARTARUS{z1p_4ft3r_13nd}',
    meta: {
      highlights: [
        { kind: 'flag', confidence: 'high', value: 'ctf{custom}' },
        { kind: 'flag', confidence: 'low', value: 'a{%%%}' },
        { kind: 'url', value: 'http://example.test' },
      ],
    },
  });
  assert.deepEqual(extractFlags(result), ['ctf{custom}', 'TARTARUS{z1p_4ft3r_13nd}']);
});

test('merges the same flag from several tools', () => {
  const flags = collectFlags([
    tool('strings', 'found', { text: 'CTF{one_two} CTF{solo_flag}' }),
    tool('zsteg', 'found', { text: 'CTF{one_two}' }),
  ]);
  assert.equal(flags[0].value, 'CTF{one_two}');
  assert.deepEqual(flags[0].tools.sort(), ['strings', 'zsteg']);
  assert.equal(flags.length, 2);
});

test('flag search stays fast on hostile input', () => {
  const started = performance.now();
  extractFlags(tool('strings', 'found', { text: 'a{'.repeat(1_000_000) }));
  extractFlags(tool('strings', 'found', { text: `aaaaaaaaaa{${'b'.repeat(99)}`.repeat(15_000) }));
  assert.ok(performance.now() - started < 3000);
});

test('gives one verdict and never calls an unfinished run clean', () => {
  const verdict = (results, status = 'done') => getVerdict({ status, results }).kind;
  assert.equal(verdict([tool('strings', 'found', { text: 'CTF{abc_def}' })]), 'flag');
  assert.equal(verdict([tool('exiftool', 'found')]), 'leads');
  assert.equal(verdict([tool('file', 'nothing'), tool('steghide', 'skipped')]), 'clean');
  assert.equal(verdict([tool('file', 'nothing'), tool('zsteg', 'timeout')]), 'incomplete');
  assert.equal(verdict([tool('file', 'nothing'), tool('zsteg', 'error')]), 'incomplete');
  assert.equal(verdict([tool('steghide', 'skipped')]), 'incomplete');
  assert.equal(verdict([tool('file', 'nothing')], 'running'), 'pending');
  assert.equal(verdict([tool('file', 'nothing')], 'failed'), 'incomplete');
  assert.equal(verdict([]), 'incomplete');
  assert.equal(getVerdict(null).kind, 'incomplete');
});

test('handles 0 and 20 tools', () => {
  assert.deepEqual(countStates([]), { found: 0, nothing: 0, error: 0, timeout: 0, skipped: 0 });
  const many = Array.from({ length: 20 }, (_, i) => tool(`tool_${i}`, ANALYZER_STATES[i % 5]));
  assert.deepEqual(countStates(many), { found: 4, nothing: 4, error: 4, timeout: 4, skipped: 4 });
});

test('makes control, zero-width and bidi characters visible', () => {
  assert.equal(revealInvisible('a\u202eb\u0000c\u200bd\te'), 'a\\u202eb\\u0000c\\u200bd\te');
  assert.equal(revealInvisible('\u001b[31mred'), '\\u001b[31mred');
  assert.equal(revealInvisible('日本 é 🙂'), '日本 é 🙂');
  assert.equal(revealInvisible('a\u{e0041}b'), 'a\\u{e0041}b');
});

test('splits a line into plain and flag segments', () => {
  assert.deepEqual(toSegments('x CTF{abc} y', ['CTF{abc}']), [
    { text: 'x ', flag: false },
    { text: 'CTF{abc}', flag: true },
    { text: ' y', flag: false },
  ]);
  assert.deepEqual(toSegments('', ['CTF{abc}']), [{ text: '', flag: false }]);
  assert.deepEqual(toSegments('<img src=x>', ['']), [{ text: '<img src=x>', flag: false }]);
  const long = toSegments('a'.repeat(MAX_LINE_CHARS + 50));
  assert.equal(long[0].text.length, MAX_LINE_CHARS + 1);
});

test('splits every kind of line ending', () => {
  assert.deepEqual(splitLines('a\r\nb\nc\rd'), ['a', 'b', 'c', 'd']);
  assert.deepEqual(splitLines(''), []);
});

test('trims trailing whitespace for display only', () => {
  const text = 'x \t\n  y \t \n\n';
  assert.equal(getOutputText({ output: { text } }), text);
  assert.equal(getOutputText({ output: { text: 5 } }), '');
  assert.deepEqual(getDisplayLines(text), ['x \t', '  y']);
  assert.deepEqual(getDisplayLines(' \t\n'), []);
});

test('builds artifact links only from plain relative paths', () => {
  assert.equal(
    buildArtifactUrl('id/1', 'carving/my file#1.txt'),
    '/api/submissions/id%2F1/files/carving/my%20file%231.txt',
  );
  const unsafe = [
    '../secret', 'a/../b', '/etc/passwd', '//evil.test/x', 'https://evil.test/x',
    'javascript:alert(1)', 'data:text/html,x', 'a\\b', 'a//b', './a', 'a\u0000b', '', '  ', null, 7,
  ];
  for (const path of unsafe) assert.equal(buildArtifactUrl('id', path), null, String(path));
  assert.equal(buildArtifactUrl('', 'a'), null);
});

test('makes download names safe', () => {
  assert.equal(safeDownloadName('carving/flag.txt'), 'flag.txt');
  assert.equal(safeDownloadName('..\\..\\.bashrc'), 'bashrc');
  assert.equal(safeDownloadName('photo\u202egnp.exe'), 'photognp.exe');
  assert.equal(safeDownloadName('a<b>:c?.txt'), 'a_b__c_.txt');
  assert.equal(safeDownloadName('...'), 'download');
  assert.equal(safeDownloadName(null), 'download');
});

test('groups files by tool, without duplicates or unsafe paths', () => {
  const groups = collectFiles(
    [
      tool('carving', 'found', {
        files: ['carving/a.zip', 'carving/a.zip', '../x'],
        meta: { files: [{ path: 'carving/a.zip', size: 139 }] },
      }),
      tool('file', 'nothing'),
    ],
    'id',
  );
  assert.equal(groups.length, 1);
  assert.deepEqual(groups[0].files, [
    { path: 'carving/a.zip', url: '/api/submissions/id/files/carving/a.zip', name: 'a.zip', size: 139 },
  ]);
});

test('reads PNG structure and survives missing data', () => {
  const structure = getStructure([
    tool('png_chunks', 'found', {
      meta: {
        chunk_count: 2,
        chunks: [{ offset: 8, type: 'IHDR' }, null, { type: 'bad' }],
        trailing_bytes: 139,
        trailing_offset: 456719,
      },
    }),
  ]);
  assert.equal(structure.chunks.length, 1);
  assert.deepEqual(structure.trailing, { bytes: 139, offset: 456719, preview: '' });
  assert.deepEqual(getStructure([]), { chunks: [], chunkCount: 0, trailing: null });
});

test('formats file facts', () => {
  assert.equal(formatDuration(40), '40 ms');
  assert.equal(formatDuration(1900), '1.9 s');
  assert.equal(formatDuration(undefined), '');
  assert.equal(shortHash('565a7b56'.padEnd(58, '0') + '5ba0cc'), '565a7b56…5ba0cc');
  assert.equal(shortHash(null), '');
  assert.equal(formatMime('image/x-ms-bmp'), 'MS-BMP');
  assert.equal(formatMime('image/png'), 'PNG');
  assert.equal(formatMime(null), '');
});

test('counts down to deletion', () => {
  const now = Date.parse('2027-01-02T00:00:00Z');
  assert.equal(formatTimeLeft('2027-01-02T23:41:00Z', now), 'Deleted in 23 h 41 min');
  assert.equal(formatTimeLeft('2027-01-02T00:00:30Z', now), 'Deleted in 1 min');
  assert.equal(formatTimeLeft('2027-01-01T00:00:00Z', now), 'Being deleted now');
  assert.equal(formatTimeLeft(null, now), '');
});

test('shares only the result address', () => {
  assert.equal(buildShareUrl('https://t.test', 'a b', 'hex'), 'https://t.test/result/a%20b?tab=hex');
  assert.equal(buildShareUrl('https://t.test', '//evil.test'), 'https://t.test/result/%2F%2Fevil.test');
});

test('reads dimensions and plane previews from any tool that has them', () => {
  const results = [
    tool('file', 'nothing'),
    tool('bitplanes', 'nothing', {
      meta: {
        dimensions: { width: 512, height: 256 },
        views: {
          r_bit_0: { full: 'bitplanes/r0.png', preview: 'bitplanes/preview/r0.png' },
          r_bit_1: 'bitplanes/r1.png',
          r_bit_2: { full: 'https://evil.test/x.png' },
        },
      },
    }),
  ];
  assert.equal(getDimensions(results), '512 × 256');
  assert.equal(getDimensions([]), '');
  assert.equal(
    getPlaneUrl(results, 'id', 'r_bit_0'),
    '/api/submissions/id/files/bitplanes/preview/r0.png',
  );
  assert.equal(getPlaneUrl(results, 'id', 'r_bit_1'), '/api/submissions/id/files/bitplanes/r1.png');
  assert.equal(getPlaneUrl(results, 'id', 'r_bit_2'), null);
  assert.equal(getPlaneUrl(results, 'id', 'constructor'), null);
  assert.equal(getPlaneUrl([], 'id', 'r_bit_0'), null);
});

test('previews the lines around the first flag', () => {
  const lines = Array.from({ length: 40 }, (_, i) => `line ${i}`);
  assert.deepEqual(getLineWindow(lines, [], false, 300), { start: 0, end: 6 });
  lines[20] = 'CTF{abc}';
  assert.deepEqual(getLineWindow(lines, ['CTF{abc}'], false, 300), { start: 19, end: 25 });
  lines[20] = '';
  lines[39] = 'CTF{abc}';
  assert.deepEqual(getLineWindow(lines, ['CTF{abc}'], false, 300), { start: 34, end: 40 });
  assert.deepEqual(getLineWindow(lines, [], true, 30), { start: 0, end: 30 });
  assert.deepEqual(getLineWindow([], [], false, 30), { start: 0, end: 0 });
});

test('detects invisible characters every time it is asked', () => {
  for (let i = 0; i < 3; i += 1) assert.equal(hasInvisible('a\u202eb'), true);
  assert.equal(hasInvisible('plain\ttext\n'), false);
});

test('names the report after the image', () => {
  assert.equal(buildReportName({ filename: 'challenge.png' }), 'challenge-tartarus-report.json');
  assert.equal(buildReportName(null), 'result-tartarus-report.json');
});

test('names a result from the upload and stays neutral without it', () => {
  assert.equal(getUploadName({ fileName: 'a.png' }), 'a.png');
  for (const state of [null, undefined, {}, { fileName: 7 }]) assert.equal(getUploadName(state), '');
  assert.equal(getResultTitle({ mime: 'image/png', filename: 'a\u202egnp.exe' }), 'a\\u202egnp.exe');
  assert.equal(getResultTitle({ mime: 'image/png', filename: '' }), 'PNG image');
  assert.equal(getResultTitle(null), 'Analysis result');
});

test('keeps the whole prefix of a long flag', () => {
  const cut = { kind: 'flag', confidence: 'high', value: 'penCodeCTF{real_flag}' };
  const result = tool('strings', 'found', {
    text: 'x OpenCodeCTF{real_flag} y',
    meta: { highlights: [cut] },
  });
  assert.deepEqual(extractFlags(result), ['OpenCodeCTF{real_flag}']);
  assert.deepEqual(extractFlags(tool('zsteg', 'found', { text: 'TARTARUSCTF{abc_def}' })), [
    'TARTARUSCTF{abc_def}',
  ]);
});

test('accepts symbols after a known flag word and ignores clean tools', () => {
  const text = 'picoCTF{n0t.s0.f@st!}';
  assert.deepEqual(extractFlags(tool('zsteg', 'found', { text })), [text]);
  assert.deepEqual(extractFlags(tool('strings', 'nothing', { text: 'body{color:red}' })), []);
  assert.deepEqual(extractFlags(tool('zsteg', 'timeout', { text })), [text]);
});

test('warns beside a finding when the run did not finish', () => {
  const flag = tool('strings', 'found', { text: 'CTF{abc_def}' });
  assert.match(getVerdict({ status: 'failed', results: [flag] }).warning, /stopped early/);
  assert.match(
    getVerdict({ status: 'done', results: [flag, tool('zsteg', 'timeout')] }).warning,
    /1 tool did not finish/,
  );
  assert.equal(getVerdict({ status: 'done', results: [flag] }).warning, '');
});

test('keeps a flag visible deep inside a long line', () => {
  const line = `${'a '.repeat(5000)}CTF{deep_one}${' b'.repeat(5000)}`;
  const segments = toSegments(line, ['CTF{deep_one}']);
  assert.ok(segments.some((segment) => segment.flag && segment.text === 'CTF{deep_one}'));
  assert.ok(segments.reduce((sum, { text }) => sum + text.length, 0) <= MAX_LINE_CHARS + 2);
});

test('shows both flags of a long line once the full line is open', () => {
  const flags = ['CTF{first_one}', 'CTF{second_one}'];
  const line = `${flags[0]}${'.'.repeat(2500)}${flags[1]}`;
  assert.deepEqual(extractFlags(tool('strings', 'found', { text: line })), flags);
  assert.equal(isLongLine(line), true);
  assert.equal(isLongLine('x'.repeat(MAX_LINE_CHARS)), false);

  const marked = (segments) => segments.filter(({ flag }) => flag).map(({ text }) => text);
  assert.deepEqual(marked(toSegments(line, flags)), [flags[0]]);

  const full = toSegments(line, flags, true);
  assert.deepEqual(marked(full), flags);
  assert.equal(full.map(({ text }) => text).join(''), line);
});

test('marks the longest flag when two start at the same place', () => {
  const flags = ['CTF{a.b}', 'CTF{a.b}+', 'CTF{a*b}'];
  const marked = toSegments('CTF{a.b}+ CTF{axb} CTF{a*b}', flags).filter(({ flag }) => flag);
  const found = marked.map(({ text }) => text);
  assert.deepEqual(found, ['CTF{a.b}+', 'CTF{a*b}']);
});

test('opens far enough to include the first flag', () => {
  const lines = Array.from({ length: 9000 }, () => 'x');
  assert.equal(getFirstLimit(lines, []), 300);
  lines[5000] = 'CTF{abc}';
  assert.equal(getFirstLimit(lines, ['CTF{abc}']), 5301);
});

test('shows the original name of a carved file, made safe', () => {
  const meta = {
    files: [
      { path: 'carving/001.txt', name: 'folder/flag.txt', size: 25 },
      { path: 'carving/002.bin', name: '...' },
    ],
  };
  const files = ['carving/001.txt', 'carving/002.bin'];
  const [group] = collectFiles([tool('carving', 'found', { files, meta })], 'id');
  assert.deepEqual(group.files.map(({ name }) => name), ['flag.txt', '002.bin']);
});

test('counts planned tools that never reported as unfinished', () => {
  const run = (status, results) => getVerdict({ status: 'done', total_tools: 2, results: [
    { tool: 'strings', status, summary: '', output: { text: '', ...results } },
  ] });

  const clean = run('ok', { analyzer_status: 'nothing' });
  assert.equal(clean.kind, 'incomplete');
  assert.match(clean.detail, /^1 tool did not finish/);

  const skipped = run('skipped', {});
  assert.equal(skipped.kind, 'incomplete');
  assert.notEqual(skipped.title, 'Nothing was checked');

  const flagged = run('ok', { analyzer_status: 'found', text: 'CTF{missing_tool}' });
  assert.equal(flagged.kind, 'flag');
  assert.match(flagged.warning, /^1 tool did not finish/);
});

test('joins pixel chunks but keeps broken ones and text apart', () => {
  const chunk = (type, offset, crc_valid = true) => ({ type, offset, length: 10, crc_valid });
  const groups = groupPixelChunks([
    chunk('IHDR', 8), chunk('IDAT', 30), chunk('IDAT', 50), chunk('IDAT', 70, false),
    chunk('IDAT', 90), chunk('tEXt', 110), chunk('tEXt', 130),
  ]);
  assert.deepEqual(
    groups.map(({ type, offset, count, length }) => [type, offset, count, length]),
    [['IHDR', 8, 1, 10], ['IDAT', 30, 2, 20], ['IDAT', 70, 1, 10], ['IDAT', 90, 1, 10], ['tEXt', 110, 1, 10], ['tEXt', 130, 1, 10]],
  );
});
