import { fetchArtifact } from '../lib/artifacts.js';

const LIMIT = 4096;

export async function readHexPreview(href, signal) {
  const response = await fetchArtifact(href, signal, { Range: `bytes=0-${LIMIT - 1}` });
  if (!response.ok) throw new Error('Artifact unavailable');
  if (!response.body) return 'Empty file';

  // The server may ignore Range. Stop the stream once the preview is full.
  const reader = response.body.getReader();
  const bytes = [];
  try {
    while (bytes.length < LIMIT) {
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      if (done) break;
      bytes.push(...value.subarray(0, LIMIT - bytes.length));
    }
  } finally {
    reader.cancel().catch(() => {});
  }
  const rows = [];
  for (let i = 0; i < bytes.length; i += 16) {
    const row = bytes.slice(i, i + 16);
    const hex = row.map((b) => b.toString(16).padStart(2, '0')).join(' ');
    const ascii = row.map((b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : '.')).join('');
    rows.push(i.toString(16).padStart(8, '0') + '   ' + hex.padEnd(47) + '   ' + ascii);
  }
  return rows.join('\n') || 'Empty file';
}
