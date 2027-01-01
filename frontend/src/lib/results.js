const labels = {
  binwalk: 'Embedded files', strings: 'Readable text', exiftool: 'Metadata',
  bitplanes: 'Bit planes', png_chunks: 'Chunks and CRCs', file: 'File type',
  file_size: 'File size', zsteg: 'LSB patterns', steghide: 'Passphrase extraction',
};

export const flagPattern = /(\b[A-Za-z][\w-]{1,48}\{[^{}\r\n]{1,512}\})/g;

export function readResult(result) {
  const { tool, output, status } = result;
  const text = typeof output === 'string' ? output : output?.text ?? '';
  const state = output?.analyzer_status ?? status;
  // The strings analyzer can find flags outside the returned text preview.
  const highlights = output?.meta?.highlights ?? [];
  const detected = highlights.filter(item => item.kind === 'flag' && item.value);
  const flags = [...new Set([
    ...detected.map(item => item.value),
    ...((result.summary + '\n' + text).match(flagPattern) ?? []),
  ])];
  return {
    ...result, text, flags,
    label: Object.hasOwn(labels, tool) ? labels[tool] : tool,
    state: state === 'ok' ? (flags.length ? 'found' : 'nothing') : state,
  };
}

// The progress counters describe planned work, but only persisted result rows
// can justify a verdict. A terminal status alone does not imply full coverage.
export function summarizeVerdict(tools, submission) {
  const flags = [...new Set(tools.flatMap(tool => tool.flags))];
  const found = tools.filter(tool => tool.state === 'found');
  const errors = tools.some(tool => ['timeout', 'error'].includes(tool.state));
  const total = Number.isSafeInteger(submission.total_tools) && submission.total_tools >= 0
    ? Math.max(submission.total_tools, tools.length) : tools.length;
  const missing = total - tools.length;
  const skipped = tools.length > 0 && missing === 0 &&
    tools.every(tool => tool.state === 'skipped');
  const pending = ['queued', 'running'].includes(submission.status);
  const failed = submission.status === 'failed';
  const incomplete = errors || missing > 0;

  let title = incomplete ? 'Analysis incomplete' : 'No findings';
  if (!tools.length && !missing) title = 'No results';
  if (skipped) title = 'All tools skipped';
  if (found.length) title = 'Findings detected';
  if (flags.length) title = flags.length === 1 ? 'Flag found' : 'Flags found';
  if (failed) title = 'Analysis failed';
  if (pending) title = submission.status === 'queued' ? 'Queued' : 'Analyzing…';
  const seal = pending ? 'Running' : failed ? 'Failed' : flags.length ? 'Captured' :
    found.length ? 'Found' : incomplete || skipped || !tools.length ? 'Review' : 'Nothing';
  const count = found.length + ' of ' + total + (total === 1 ? ' tool' : ' tools');

  return { flags, found, errors, total, missing, pending, count, title, seal };
}

export function artifactUrl(id, path) {
  const parts = path.split('/');
  if (parts.some(part => !part || part === '.' || part === '..' || part.includes('\\'))) return null;
  return '/api/submissions/' + encodeURIComponent(id) + '/files/' + parts.map(encodeURIComponent).join('/');
}

export function r0Preview(id, bitplanes) {
  const meta = bitplanes?.output?.meta;
  const view = meta?.views?.r_bit_0;
  const files = bitplanes?.files ?? [];
  const url = path => typeof path === 'string' ? artifactUrl(id, path) : null;
  const thumbnail = /^bitplanes\/previews?\/r(?:_bit_)?0\.png$/i;
  const original = /^bitplanes\/r(?:_bit_)?0\.png$/i;
  // Older submissions may only have file lists, with full-size planes first.
  const preview = url(view?.preview) ?? url(meta?.preview_files?.find(path => thumbnail.test(path)))
    ?? url(files.find(path => thumbnail.test(path)));
  const full = url(view?.full) ?? url(files.find(path => original.test(path)));
  return { src: preview ?? full, fallback: preview && preview !== full ? full : null };
}

export function fileSize(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 ** 2) return Math.round(bytes / 1024) + ' KB';
  return (bytes / 1024 ** 2).toFixed(1) + ' MB';
}
