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
  respondWith('abcdefghi', { status: 200 });
  const part = await fetchArtifactPart('/file', 2, 5);
  assert.equal(new TextDecoder().decode(part.bytes), 'cde');
  assert.equal(part.total, 9);

  respondWith('', { status: 416 });
  assert.deepEqual(await fetchArtifactPart('/file', 0, 5), { bytes: new Uint8Array(), total: 0 });
});
