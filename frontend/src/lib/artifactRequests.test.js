import { test } from 'node:test';
import assert from 'node:assert/strict';
import { downloadArtifact, readArtifactPreview } from './artifactRequests.js';

const file = { url: '/api/submissions/example/files/extracted/proof.txt', name: 'extracted/proof.txt' };

function fakeDownload(t) {
  const link = { click: t.mock.fn(), remove: t.mock.fn() };
  const append = t.mock.fn();
  const makeUrl = t.mock.method(URL, 'createObjectURL', () => 'blob:test');
  const revoke = t.mock.method(URL, 'revokeObjectURL', () => {});
  t.mock.method(globalThis, 'setTimeout', callback => callback());
  const old = globalThis.document;
  globalThis.document = { createElement: () => link, body: { appendChild: append } };
  t.after(() => {
    if (old === undefined) delete globalThis.document;
    else globalThis.document = old;
  });
  return { link, append, makeUrl, revoke };
}

test('successful artifact download uses the returned bytes and local basename', async t => {
  const browser = fakeDownload(t);
  const signal = new AbortController().signal;
  const fetch = t.mock.method(globalThis, 'fetch', async () => new Response('artifact body'));
  await downloadArtifact(file, signal);
  assert.deepEqual(fetch.mock.calls[0].arguments, [file.url, { signal }]);
  assert.equal(await browser.makeUrl.mock.calls[0].arguments[0].text(), 'artifact body');
  assert.equal(browser.link.href, 'blob:test');
  assert.equal(browser.link.download, 'proof.txt');
  assert.equal(browser.link.click.mock.callCount(), 1);
  assert.equal(browser.link.remove.mock.callCount(), 1);
  assert.equal(browser.revoke.mock.callCount(), 1);
});

test('429 download exposes Retry-After and succeeds only when called again', async t => {
  const browser = fakeDownload(t);
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async () => ++calls === 1
    ? new Response(JSON.stringify({ retry_after: 99, limit: '10/minute' }), {
      status: 429, headers: { 'Retry-After': '3' },
    })
    : new Response('retry success'));
  const start = Date.now();
  await assert.rejects(downloadArtifact(file), error => {
    assert.equal(error.rateLimit.scope, 'reads');
    assert.equal(error.rateLimit.rule, '10/minute');
    assert.ok(error.rateLimit.until >= start + 3000 && error.rateLimit.until <= Date.now() + 3000);
    return true;
  });
  assert.equal(browser.link.click.mock.callCount(), 0);
  assert.equal(calls, 1);
  // The shared submission limiter controls when this retry is allowed.
  await downloadArtifact(file);
  assert.equal(calls, 2);
  assert.equal(browser.link.click.mock.callCount(), 1);
});

test('missing artifact returns a specific error and never starts a download', async t => {
  const browser = fakeDownload(t);
  t.mock.method(globalThis, 'fetch', async () => new Response('', { status: 404 }));
  await assert.rejects(downloadArtifact(file), /no longer available/);
  assert.equal(browser.link.click.mock.callCount(), 0);
  assert.equal(browser.makeUrl.mock.callCount(), 0);
});

test('hex preview requests a range and bounds reads even when server sends more', async t => {
  const bytes = Uint8Array.from({ length: 6000 }, (_, i) => i % 256);
  const fetch = t.mock.method(globalThis, 'fetch', async () => new Response(bytes));
  const result = await readArtifactPreview(file.url);
  assert.equal(result.length, 4096);
  assert.deepEqual(result, bytes.subarray(0, 4096));
  assert.deepEqual(fetch.mock.calls[0].arguments[1].headers, { Range: 'bytes=0-4095' });
});

test('hex preview distinguishes rate limits and missing files from successful bytes', async t => {
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async () => ++calls === 1
    ? new Response('limited', { status: 429, headers: { 'Retry-After': '2' } })
    : calls === 2 ? new Response('OK') : new Response('', { status: 410 }));
  await assert.rejects(readArtifactPreview(file.url), error => {
    assert.equal(error.rateLimit.scope, 'reads');
    assert.ok(error.rateLimit.until > Date.now());
    return true;
  });
  assert.deepEqual(await readArtifactPreview(file.url), Uint8Array.from([79, 75]));
  await assert.rejects(readArtifactPreview(file.url), /no longer available/);
});
