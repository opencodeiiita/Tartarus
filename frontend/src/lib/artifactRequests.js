import { parseRateLimit } from './rateLimit.js';

async function fetchArtifact(url, options) {
  const response = await fetch(url, options);
  if (response.status === 429) {
    const body = await response.json().catch(() => null);
    const error = new Error('Too many artifact requests.');
    error.rateLimit = parseRateLimit(response.headers.get('Retry-After'), body, 'reads');
    throw error;
  }
  if (response.status === 404 || response.status === 410) {
    throw new Error('This artifact is no longer available.');
  }
  if (!response.ok) throw new Error(`Artifact request failed (HTTP ${response.status}).`);
  return response;
}

export async function downloadArtifact(file, signal) {
  const response = await fetchArtifact(file.url, { signal });
  const blob = await response.blob();
  if (signal?.aborted) return;
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = file.name.split('/').pop();
  link.rel = 'noopener';
  try {
    document.body.appendChild(link);
    link.click();
  } finally {
    link.remove();
    // Let the browser start the download before releasing the URL.
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  }
}

export async function readArtifactPreview(url, signal) {
  const response = await fetchArtifact(url, {
    headers: { Range: 'bytes=0-4095' }, signal,
  });
  if (!response.body) return new Uint8Array();
  const bytes = new Uint8Array(4096);
  let length = 0;
  const reader = response.body.getReader();
  try {
    while (length < bytes.length) {
      const { done, value } = await reader.read();
      if (done) break;
      const part = value.subarray(0, bytes.length - length);
      bytes.set(part, length);
      length += part.length;
    }
  } finally {
    // Bound the preview even when the backend ignores Range.
    await reader.cancel();
  }
  return bytes.subarray(0, length);
}
