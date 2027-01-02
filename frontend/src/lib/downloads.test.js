import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { fetchArtifact, fetchArtifactPart } from './downloads.js';

const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

function respondWith(body, init) {
  globalThis.fetch = async () => new Response(body, init);
}

test('returns the bytes of an artifact', async () => {
  respondWith('payload', { status: 200 });
  assert.equal(await (await fetchArtifact('/file')).text(), 'payload');
});

test('explains missing, expired and failed downloads', async () => {
  respondWith('', { status: 404 });
  await assert.rejects(fetchArtifact('/file'), /no longer available/);
  respondWith('', { status: 410 });
  await assert.rejects(fetchArtifact('/file'), /expired/);
  respondWith('', { status: 500 });
  await assert.rejects(fetchArtifact('/file'), /HTTP 500/);
});

test('passes a rate limit on to the page', async () => {
  respondWith('not json', { status: 429, headers: { 'Retry-After': '30' } });
  await assert.rejects(fetchArtifact('/file'), (error) => {
    assert.equal(error.rateLimit.scope, 'reads');
    assert.ok(error.rateLimit.until > Date.now());
    return true;
  });
});

test('reads one part of an artifact', async () => {
  let sent;
  globalThis.fetch = async (_url, init) => {
    sent = init.headers.Range;
    return new Response('cde', { status: 206, headers: { 'Content-Range': 'bytes 2-4/9' } });
  };
  const part = await fetchArtifactPart('/file', 2, 5);
  assert.equal(sent, 'bytes=2-4');
  assert.equal(new TextDecoder().decode(part.bytes), 'cde');
  assert.equal(part.total, 9);
});

test('reads a part when the server ignores ranges or the file is empty', async () => {
  respondWith('abcdefghi', { status: 200, headers: { 'Content-Length': '9' } });
  const part = await fetchArtifactPart('/file', 2, 5);
  assert.equal(new TextDecoder().decode(part.bytes), 'cde');
  assert.equal(part.total, 9);

  respondWith('', { status: 416 });
  assert.deepEqual(await fetchArtifactPart('/file', 0, 5), { bytes: new Uint8Array(), total: 0 });
});

function respondInChunks(size, chunkSize, init) {
  const sent = { bytes: 0, cancelled: false };
  const body = new ReadableStream(
    {
      pull(controller) {
        const length = Math.min(chunkSize, size - sent.bytes);
        if (length === 0) {
          controller.close();
          return;
        }
        const start = sent.bytes;
        controller.enqueue(Uint8Array.from({ length }, (_, index) => (start + index) % 251));
        sent.bytes += length;
      },
      cancel() {
        sent.cancelled = true;
      },
    },
    { highWaterMark: 0 },
  );
  respondWith(body, init);
  return sent;
}

function patternBytes(from, to) {
  return Uint8Array.from({ length: to - from }, (_, index) => (from + index) % 251);
}

test('stops reading a large file once it has the requested bytes', async () => {
  const size = 8 * 1024 * 1024;
  for (const status of [200, 206]) {
    const headers =
      status === 206
        ? { 'Content-Range': `bytes 0-${size - 1}/${size}` }
        : { 'Content-Length': String(size) };
    const sent = respondInChunks(size, 1024, { status, headers });
    const part = await fetchArtifactPart('/file', 0, 4352);
    assert.deepEqual(part.bytes, patternBytes(0, 4352));
    assert.equal(part.bytes.buffer.byteLength, 4352);
    assert.equal(part.total, size);
    assert.equal(sent.bytes, 5 * 1024);
    assert.equal(sent.cancelled, true);
  }
});

test('reads a later part across chunks without keeping the bytes before it', async () => {
  const sent = respondInChunks(100_000, 1000, { status: 200 });
  const part = await fetchArtifactPart('/file', 3840, 8448);
  assert.deepEqual(part.bytes, patternBytes(3840, 8448));
  assert.equal(part.bytes.buffer.byteLength, 4608);
  assert.equal(sent.bytes, 9000);
  assert.equal(sent.cancelled, true);
});

test('reports the size only when it is known', async () => {
  respondInChunks(5000, 1000, { status: 200 });
  assert.equal((await fetchArtifactPart('/file', 0, 4352)).total, null);

  respondInChunks(5000, 1000, {
    status: 200,
    headers: { 'Content-Length': '90', 'Content-Encoding': 'gzip' },
  });
  assert.equal((await fetchArtifactPart('/file', 0, 4352)).total, null);

  respondInChunks(3000, 1000, { status: 200 });
  const whole = await fetchArtifactPart('/file', 0, 4352);
  assert.deepEqual(whole.bytes, patternBytes(0, 3000));
  assert.equal(whole.total, 3000);

  respondInChunks(3000, 1000, { status: 200 });
  const past = await fetchArtifactPart('/file', 3840, 8448);
  assert.equal(past.bytes.length, 0);
  assert.equal(past.total, 3000);

  respondInChunks(4608, 1000, { status: 206, headers: { 'Content-Range': 'bytes 3840-8447/*' } });
  assert.equal((await fetchArtifactPart('/file', 3840, 8448)).total, null);
});

test('passes on a download that breaks halfway', async () => {
  let pulls = 0;
  const body = new ReadableStream({
    pull(controller) {
      pulls += 1;
      if (pulls === 1) controller.enqueue(new Uint8Array(10));
      else controller.error(new Error('connection lost'));
    },
  });
  respondWith(body, { status: 200 });
  await assert.rejects(fetchArtifactPart('/file', 0, 4352), /connection lost/);
});
