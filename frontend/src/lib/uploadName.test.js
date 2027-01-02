import assert from 'node:assert/strict';
import test from 'node:test';
import { rememberUploadName, uploadDisplayName, sharedReport } from './uploadName.js';

function session() {
  const values = new Map();
  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  };
}

test('deduplicated upload names remain local to each uploader and reload', () => {
  const first = session();
  const second = session();
  const recipient = session();
  const id = 'shared-id';
  rememberUploadName(id, 'first-private.png', first);
  rememberUploadName(id, 'second-private.png', second);
  assert.equal(uploadDisplayName(id, first), 'first-private.png');
  assert.equal(uploadDisplayName(id, second), 'second-private.png');
  assert.equal(uploadDisplayName(id, recipient), 'Analysis results');
  assert.equal(uploadDisplayName('another-id', first), 'Analysis results');
  rememberUploadName(id, 'own-renamed.png', first);
  assert.equal(uploadDisplayName(id, first), 'own-renamed.png');
  assert.equal(uploadDisplayName(id, second), 'second-private.png');
});

test('expired, malformed and blocked session storage fall back neutrally', () => {
  const storage = session();
  const key = 'tartarus:upload-name:shared-id';
  storage.setItem(key, JSON.stringify({ name: 'private.png', expiresAt: 0 }));
  assert.equal(uploadDisplayName('shared-id', storage), 'Analysis results');
  assert.equal(storage.getItem(key), null);
  storage.setItem(key, 'bad JSON');
  assert.equal(uploadDisplayName('shared-id', storage), 'Analysis results');
  const blocked = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); } };
  assert.doesNotThrow(() => rememberUploadName('shared-id', 'private.png', blocked));
  assert.equal(uploadDisplayName('shared-id', blocked), 'Analysis results');
});

test('shared JSON report cannot leak a filename returned by an old API', () => {
  const response = { submission_id: 'shared-id', filename: 'private.png', size: 32, results: [] };
  const report = sharedReport(response);
  assert.equal(report.filename, 'Analysis results');
  assert.equal(report.size, 32);
  assert.deepEqual(report.results, []);
  assert.equal(response.filename, 'private.png');
  assert.ok(!JSON.stringify(report).includes('private.png'));
});
