import assert from 'node:assert/strict';
import test from 'node:test';

import {
  buildArtifactDownloadUrl,
  buildDemoSubmission,
  computeOverallVerdict,
  extractFlagsFromText,
  extractSubmissionSummaryMeta,
  formatToolOutput,
  getLocalSubmissionFilename,
  normalizeToolResults,
  resolveAnalyzerStatus,
  saveLocalSubmissionFilename,
  splitLineFlagSegments,
} from './results/resultHelpers.js';

test('resolveAnalyzerStatus maps all 5 tool statuses cleanly', () => {
  assert.equal(
    resolveAnalyzerStatus({ status: 'ok', output: { analyzer_status: 'found' } }),
    'found',
  );
  assert.equal(
    resolveAnalyzerStatus({ status: 'ok', output: { analyzer_status: 'nothing' } }),
    'nothing',
  );
  assert.equal(
    resolveAnalyzerStatus({ status: 'error', output: { analyzer_status: 'error' } }),
    'error',
  );
  assert.equal(
    resolveAnalyzerStatus({ status: 'error', output: { analyzer_status: 'timeout' } }),
    'timeout',
  );
  assert.equal(
    resolveAnalyzerStatus({ status: 'skipped', output: { analyzer_status: 'skipped' } }),
    'skipped',
  );

  // Heuristic fallbacks when analyzer_status is absent
  assert.equal(
    resolveAnalyzerStatus(
      { status: 'error', summary: 'Command timed out after 60 s' },
      { text: '' },
    ),
    'timeout',
  );
  assert.equal(
    resolveAnalyzerStatus(
      { status: 'ok', files: [] },
      { detectedFlags: ['TARTARUS{abc}'] },
    ),
    'found',
  );
});

test('extractSubmissionSummaryMeta uses local session filename, neutral shared fallback, and ignores spoofing', () => {
  const realSha = 'a'.repeat(64);
  const baseSubmission = {
    submission_id: 'sub-real-1',
    status: 'done',
    mime: 'image/png',
    size: 2048,
    sha256: realSha,
    expires_at: new Date(Date.now() + 90 * 60000).toISOString(),
    results: [
      {
        tool: 'exif_strings',
        status: 'ok',
        summary: 'Comment',
        output: {
          analyzer_status: 'nothing',
          meta: {
            filename: 'spoofed.jpg',
            mime: 'image/jpeg',
            size_bytes: 999999,
            sha256: 'f'.repeat(64),
          },
        },
      },
    ],
  };

  // Uploader sees their own session filename cleanly
  const uploaderMeta = extractSubmissionSummaryMeta(baseSubmission, 'sub-real-1', {
    localFilename: 'evidence.png',
  });
  assert.equal(uploaderMeta.filename, 'evidence.png');
  assert.equal(uploaderMeta.fileTypeLabel, 'image/png');
  assert.equal(uploaderMeta.sizeLabel, '2.0 KB');
  assert.equal(uploaderMeta.sha256, realSha);
  assert.equal(uploaderMeta.shortSha256, 'aaaaaaaa…aaaaaa');

  // Shared report viewer without local session filename gets neutral fallback
  const sharedMeta = extractSubmissionSummaryMeta(
    { ...baseSubmission, filename: 'should-not-leak.png' },
    'sub-real-1',
  );
  assert.equal(sharedMeta.filename, 'Shared submission');
  assert.equal(sharedMeta.sha256, realSha);

  // Demo mode explicitly allows fixture filename
  const demoMeta = extractSubmissionSummaryMeta(
    { ...baseSubmission, filename: 'challenge.png' },
    'sub-demo',
    { allowSubmissionFilename: true },
  );
  assert.equal(demoMeta.filename, 'challenge.png');

  const expiredMeta = extractSubmissionSummaryMeta(
    {
      submission_id: 'sub-expired-1',
      status: 'expired',
      mime: 'image/png',
      size: 2048,
      sha256: realSha,
      created_at: new Date().toISOString(),
      expires_at: new Date().toISOString(),
      results: [],
    },
    'sub-expired-1',
    { localFilename: 'secret.png' },
  );
  assert.equal(expiredMeta.filename, 'Expired submission');
  assert.equal(expiredMeta.fileTypeLabel, null);
  assert.equal(expiredMeta.sizeLabel, null);
  assert.equal(expiredMeta.sha256, null);
  assert.equal(expiredMeta.expiresLabel, 'Expired');
});

test('duplicate uploads in separate browser sessions keep filenames local and isolated', () => {
  const createMemoryStorage = () => {
    const store = new Map();
    return {
      getItem: (key) => (store.has(key) ? store.get(key) : null),
      setItem: (key, val) => store.set(key, String(val)),
    };
  };

  const uploaderAStorage = createMemoryStorage();
  const uploaderBStorage = createMemoryStorage();
  const sharedViewerStorage = createMemoryStorage();

  saveLocalSubmissionFilename('sub-dup-1', 'alice-secret.png', uploaderAStorage);
  saveLocalSubmissionFilename('sub-dup-1', 'bob-other.png', uploaderBStorage);

  const apiPayload = {
    submission_id: 'sub-dup-1',
    status: 'done',
    mime: 'image/png',
    size: 4096,
    sha256: 'b'.repeat(64),
    results: [],
  };

  const metaA = extractSubmissionSummaryMeta(apiPayload, 'sub-dup-1', {
    localFilename: getLocalSubmissionFilename('sub-dup-1', uploaderAStorage),
  });
  const metaB = extractSubmissionSummaryMeta(apiPayload, 'sub-dup-1', {
    localFilename: getLocalSubmissionFilename('sub-dup-1', uploaderBStorage),
  });
  const metaShared = extractSubmissionSummaryMeta(apiPayload, 'sub-dup-1', {
    localFilename: getLocalSubmissionFilename('sub-dup-1', sharedViewerStorage),
  });

  assert.equal(metaA.filename, 'alice-secret.png');
  assert.equal(metaB.filename, 'bob-other.png');
  assert.equal(metaShared.filename, 'Shared submission');
});

test('extractFlagsFromText and splitLineFlagSegments highlight flags without matching plain JSON', () => {
  const sample = '{"key": "val"} 0x6F835 TARTARUS{z1p_4ft3r_13nd} suffix';
  assert.deepEqual(extractFlagsFromText(sample), ['TARTARUS{z1p_4ft3r_13nd}']);

  const segments = splitLineFlagSegments(sample);
  const flagSegs = segments.filter((seg) => seg.isFlag);
  assert.equal(flagSegs.length, 1);
  assert.equal(flagSegs[0].text, 'TARTARUS{z1p_4ft3r_13nd}');
});

test('formatToolOutput extracts numbered lines and flagged line indices', () => {
  const formatted = formatToolOutput({
    summary: 'Scan finished',
    output: {
      analyzer_status: 'found',
      text: 'line one\n0x6F835 TARTARUS{flag_here}\nline three',
    },
  });
  assert.equal(formatted.lineCount, 3);
  assert.ok(formatted.flaggedLineNumbers.has(2));
  assert.ok(!formatted.flaggedLineNumbers.has(1));
  assert.deepEqual(formatted.detectedFlags, ['TARTARUS{flag_here}']);
});

test('computeOverallVerdict handles failed submissions with partial results explicitly', () => {
  const failedWithNothing = {
    submission_id: 'sub-fail-partial',
    status: 'failed',
    results: [
      {
        tool: 'file_size',
        status: 'ok',
        summary: 'Valid PNG',
        output: { analyzer_status: 'nothing', text: '' },
        files: [],
        duration_ms: 12,
      },
    ],
  };

  const verdictNothing = computeOverallVerdict(
    failedWithNothing,
    normalizeToolResults(failedWithNothing.results),
  );
  assert.equal(verdictNothing.kind, 'error');
  assert.equal(verdictNothing.sealWord, 'Failed');
  assert.equal(verdictNothing.label, 'Analysis failed (partial results)');
  assert.match(verdictNothing.description, /1 clean/);

  const failedWithFlag = {
    submission_id: 'sub-fail-flag',
    status: 'failed',
    results: [
      {
        tool: 'strings',
        status: 'ok',
        summary: 'Found TARTARUS{early_hit}',
        output: { analyzer_status: 'found', text: 'TARTARUS{early_hit}' },
        files: [],
        duration_ms: 20,
      },
    ],
  };
  const verdictFlag = computeOverallVerdict(
    failedWithFlag,
    normalizeToolResults(failedWithFlag.results),
  );
  assert.equal(verdictFlag.kind, 'captured');
  assert.equal(verdictFlag.label, 'Flag found (partial failure)');
  assert.match(verdictFlag.description, /failed before completing/i);
});

test('computeOverallVerdict handles all-skipped submissions explicitly', () => {
  const allSkipped = {
    submission_id: 'sub-all-skipped',
    status: 'done',
    results: [
      {
        tool: 'steghide',
        status: 'skipped',
        summary: 'Unsupported MIME',
        output: { analyzer_status: 'skipped', text: '' },
        files: [],
        duration_ms: 0,
      },
      {
        tool: 'outguess',
        status: 'skipped',
        summary: 'Unsupported MIME',
        output: { analyzer_status: 'skipped', text: '' },
        files: [],
        duration_ms: 0,
      },
    ],
  };

  const verdict = computeOverallVerdict(
    allSkipped,
    normalizeToolResults(allSkipped.results),
  );
  assert.equal(verdict.kind, 'skipped');
  assert.equal(verdict.sealWord, 'Skipped');
  assert.equal(verdict.label, 'All tools skipped');
  assert.match(verdict.description, /All 2 analyzers were skipped/i);
});

test('demo submissions support standard (all 5 states), 20 tools, and 0 tools', () => {
  const standard = buildDemoSubmission('demo-1', 'standard');
  const standardTools = normalizeToolResults(standard.results);
  const verdict = computeOverallVerdict(standard, standardTools);
  assert.equal(standardTools.length, 9);
  assert.ok(verdict.counts.found >= 1);
  assert.ok(verdict.counts.nothing >= 1);
  assert.ok(verdict.counts.error >= 1);
  assert.ok(verdict.counts.timeout >= 1);
  assert.ok(verdict.counts.skipped >= 1);
  assert.equal(verdict.kind, 'captured');

  const twenty = buildDemoSubmission('demo-20', 'twenty');
  assert.equal(twenty.results.length, 20);

  const empty = buildDemoSubmission('demo-0', 'empty');
  const emptyVerdict = computeOverallVerdict(empty, normalizeToolResults(empty.results));
  assert.equal(empty.results.length, 0);
  assert.equal(emptyVerdict.kind, 'empty');
});

test('buildArtifactDownloadUrl encodes submission ID and path segments safely', () => {
  assert.equal(
    buildArtifactDownloadUrl('sub 1', 'carved/flag file.txt'),
    '/api/submissions/sub%201/files/carved/flag%20file.txt',
  );
});
