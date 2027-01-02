import assert from 'node:assert/strict';
import test from 'node:test';
import { downloadFile } from './artifacts.js';

const file = { href: '/api/submissions/s/files/logs/full%20text.txt', path: 'logs/full text.txt' };
const report = { href: '/api/submissions/s', path: 'report.json', reportId: 's' };

function browser(t, ...responses) {
  const fetch = t.mock.method(globalThis, 'fetch', async () => responses.shift());
  const create = t.mock.method(URL, 'createObjectURL', () => 'blob:test');
  const revoke = t.mock.method(URL, 'revokeObjectURL', () => {});
  const link = { click: t.mock.fn(), remove: t.mock.fn() };
  const timer = t.mock.fn();
  globalThis.document = { createElement: () => link, body: { appendChild() {} } };
  globalThis.window = { setTimeout: timer };
  t.after(() => {
    delete globalThis.document;
    delete globalThis.window;
  });
  return { fetch, create, link, timer, revoke };
}

test('one full GET preserves binary bytes and the basename, then releases the URL', async (t) => {
  const bytes = Uint8Array.of(0, 255, 32, 13, 10);
  const { fetch, create, link, timer, revoke } = browser(t, new Response(bytes));
  const signal = new AbortController().signal;
  await downloadFile(file, signal);
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(fetch.mock.calls[0].arguments[0], file.href);
  assert.equal(fetch.mock.calls[0].arguments[1].signal, signal);
  assert.deepEqual(new Uint8Array(await create.mock.calls[0].arguments[0].arrayBuffer()), bytes);
  assert.equal(link.download, 'full text.txt');
  assert.equal(link.href, 'blob:test');
  assert.equal(link.click.mock.callCount(), 1);
  assert.equal(link.remove.mock.callCount(), 1);
  assert.equal(revoke.mock.callCount(), 0);
  timer.mock.calls[0].arguments[0]();
  assert.equal(revoke.mock.calls[0].arguments[0], 'blob:test');
});

test('repeated 429s expose the read cooldown and only a successful retry saves a file', async (t) => {
  t.mock.method(Date, 'now', () => 1000);
  const { fetch, create, link } = browser(
    t,
    Response.json({ retry_after: 9 }, { status: 429, headers: { 'Retry-After': '2' } }),
    new Response('busy', { status: 429, headers: { 'Retry-After': '3' } }),
    Response.json({ retry_after: 4 }, { status: 429 }),
    new Response('success'),
  );
  const retry = () => downloadFile(file, new AbortController().signal);
  for (const until of [3000, 4000, 5000]) {
    await assert.rejects(retry(), { rateLimit: { scope: 'reads', rule: undefined, until } });
    assert.equal(create.mock.callCount(), 0);
  }
  await retry();
  assert.deepEqual(
    fetch.mock.calls.map((call) => call.arguments[0]),
    Array(4).fill(file.href),
  );
  assert.equal(link.click.mock.callCount(), 1);
});

test('missing, expired, incomplete and failed responses never start a download', async (t) => {
  const statuses = [404, 410, 204, 206, 500];
  const { create } = browser(t, ...statuses.map((status) => new Response(null, { status })));
  for (const status of statuses) {
    await assert.rejects(downloadFile(file, new AbortController().signal), { status });
  }
  assert.equal(create.mock.callCount(), 0);
});

test('a late response, limit body or file cannot save or open a stale cooldown', async (t) => {
  const { fetch, create } = browser(t);
  for (const stage of ['fetch', 'json', 'blob']) {
    const controller = new AbortController();
    fetch.mock.mockImplementation(async () => {
      if (stage === 'fetch') controller.abort();
      return { status: stage === 'json' ? 429 : 200, [stage]: async () => controller.abort() };
    });
    await assert.rejects(downloadFile(file, controller.signal), { name: 'AbortError' });
  }
  assert.equal(create.mock.callCount(), 0);
});

test('empty files are valid, broken streams fail and control characters stay out of names', async (t) => {
  const broken = new ReadableStream({
    start(controller) {
      controller.error(new Error('interrupted'));
    },
  });
  const { create, link } = browser(t, new Response(broken), new Response(''));
  const signal = new AbortController().signal;
  await assert.rejects(downloadFile(file, signal), /interrupted/);
  assert.equal(create.mock.callCount(), 0);
  await downloadFile({ ...file, path: 'logs/日本語 \u202e1\n.txt' }, signal);
  assert.equal(link.download, '日本語 1.txt');
  assert.equal(create.mock.calls[0].arguments[0].size, 0);
});

test('only the report endpoint interprets JSON expiry and checks submission identity', async (t) => {
  const expired = { status: 'expired', submission_id: 's', results: [] };
  const valid = { ...expired, status: 'done' };
  const { link } = browser(
    t,
    Response.json(expired),
    Response.json({ ...valid, submission_id: 'other' }),
    Response.json({ ...valid, filename: 'private.png' }),
    new Response('bad JSON'),
    Response.json(expired),
    Response.json(valid),
  );
  const signal = new AbortController().signal;
  await assert.rejects(downloadFile(report, signal), { status: 410 });
  await assert.rejects(downloadFile(report, signal), /Invalid report/);
  await assert.rejects(downloadFile(report, signal), /Invalid report/);
  await assert.rejects(downloadFile(report, signal), SyntaxError);
  assert.equal(link.click.mock.callCount(), 0);
  await downloadFile(file, signal);
  await downloadFile(report, signal);
  assert.equal(link.click.mock.callCount(), 2);
  assert.equal(link.download, 'report.json');
});

test('the temporary link and URL are cleaned up even if the browser blocks saving', async (t) => {
  const { link, timer, revoke } = browser(t, new Response('bytes'));
  link.click.mock.mockImplementation(() => {
    throw new Error('blocked');
  });
  await assert.rejects(downloadFile(file, new AbortController().signal), /blocked/);
  assert.equal(link.remove.mock.callCount(), 1);
  timer.mock.calls[0].arguments[0]();
  assert.equal(revoke.mock.callCount(), 1);
});
