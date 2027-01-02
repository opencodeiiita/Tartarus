import { parseRateLimit } from './rateLimit.js';

// Previews, downloads and status reads all spend the same read quota.
export async function fetchArtifact(href, signal, headers) {
  const response = await fetch(href, { signal, headers });
  signal?.throwIfAborted();
  if (response.status === 429) {
    const body = await response.json().catch(() => null);
    signal?.throwIfAborted();
    const error = new Error('Too many artifact requests.');
    error.rateLimit = parseRateLimit(response.headers.get('Retry-After'), body, 'reads');
    throw error;
  }
  return response;
}

export function saveFile(source, filename) {
  const link = document.createElement('a');
  const url = source instanceof Blob ? URL.createObjectURL(source) : null;
  try {
    link.href = url ?? source;
    link.download = filename;
    link.rel = 'noopener';
    document.body.appendChild(link);
    link.click();
  } finally {
    link.remove();
    // Give the browser time to start the download before releasing its URL.
    if (url) window.setTimeout(() => URL.revokeObjectURL(url), 4000);
  }
}

export async function downloadFile({ href, path, reportId }, signal) {
  const response = await fetchArtifact(href, signal);
  if (response.status !== 200) {
    throw Object.assign(new Error('Download failed'), { status: response.status });
  }
  const blob = await response.blob();
  signal.throwIfAborted();

  // Only the status endpoint can return an expired submission with HTTP 200.
  // Analyzer artifacts may themselves be JSON or legitimately empty.
  if (reportId) {
    const report = JSON.parse(await blob.text());
    signal.throwIfAborted();
    if (report?.status === 'expired') throw Object.assign(new Error('Expired'), { status: 410 });
    if (report?.submission_id !== reportId || !Array.isArray(report.results) || report.filename != null) {
      throw new Error('Invalid report');
    }
  }

  const name = path
    .split('/')
    .at(-1)
    .replace(/[\p{Cc}\p{Bidi_Control}]/gu, '')
    .trim();
  saveFile(blob, !name || /^\.+$/.test(name) ? 'download' : name);
}
