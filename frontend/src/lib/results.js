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
