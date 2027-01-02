import { parseRateLimit } from './rateLimit.js';

const FAILURE_REASONS = {
  404: 'This file is no longer available.',
  410: 'This submission has expired, so its files are deleted.',
};

export function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.rel = 'noopener';
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function requestArtifact(url, init) {
  const response = await fetch(url, init);
  if (response.status === 429) {
    const body = await response.json().catch(() => null);
    const error = new Error('Too many requests. Try again in a moment.');
    error.rateLimit = parseRateLimit(response.headers.get('Retry-After'), body, 'reads');
    throw error;
  }
  if (!response.ok && response.status !== 416) {
    throw new Error(
      FAILURE_REASONS[response.status] ?? `Download failed (HTTP ${response.status}).`,
    );
  }
  return response;
}

export async function fetchArtifact(url) {
  return (await requestArtifact(url)).blob();
}

export async function fetchArtifactPart(url, from, to, signal) {
  const response = await requestArtifact(url, {
    headers: { Range: `bytes=${from}-${to - 1}` },
    signal,
  });
  if (response.status === 416) return { bytes: new Uint8Array(), total: 0 };
  const bytes = new Uint8Array(await response.arrayBuffer());
  if (response.status !== 206) return { bytes: bytes.slice(from, to), total: bytes.length };
  const total = Number(response.headers.get('Content-Range')?.split('/')[1]);
  return { bytes, total: Number.isFinite(total) ? total : from + bytes.length };
}

export function saveReport(submission, name) {
  const report = JSON.stringify(submission, null, 2);
  saveBlob(new Blob([report], { type: 'application/json' }), name);
}
