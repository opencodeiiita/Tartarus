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

async function readBytes(body, skip, size) {
  const bytes = new Uint8Array(size);
  if (!body) return { bytes: bytes.subarray(0, 0), received: 0, ended: true };
  const reader = body.getReader();
  const limit = skip + size;
  let received = 0;
  let ended = false;
  try {
    while (received < limit) {
      const { done, value } = await reader.read();
      if (done) {
        ended = true;
        break;
      }
      const wanted = value.subarray(Math.max(0, skip - received), limit - received);
      bytes.set(wanted, Math.max(0, received - skip));
      received += value.length;
    }
  } finally {
    reader.cancel().catch(() => {});
  }
  const filled = Math.max(0, Math.min(received, limit) - skip);
  return { bytes: bytes.subarray(0, filled), received, ended };
}

function getDeclaredSize({ status, headers }) {
  let size = null;
  if (status === 206) size = headers.get('Content-Range')?.split('/')[1];
  else if (!headers.get('Content-Encoding')) size = headers.get('Content-Length');
  return /^\d+$/.test(size ?? '') ? Number(size) : null;
}

export async function fetchArtifactPart(url, from, to, signal) {
  const response = await requestArtifact(url, {
    headers: { Range: `bytes=${from}-${to - 1}` },
    signal,
  });
  if (response.status === 416) return { bytes: new Uint8Array(), total: 0 };
  const start = response.status === 206 ? from : 0;
  const { bytes, received, ended } = await readBytes(response.body, from - start, to - from);
  return { bytes, total: getDeclaredSize(response) ?? (ended ? start + received : null) };
}

export function saveReport(submission, name) {
  const report = JSON.stringify(submission, null, 2);
  saveBlob(new Blob([report], { type: 'application/json' }), name);
}
