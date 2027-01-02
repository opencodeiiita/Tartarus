import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { getOutputText } from './analysisResult.js';
import { copyText } from './clipboard.js';

const realNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
const realDocument = Object.getOwnPropertyDescriptor(globalThis, 'document');

function replaceGlobal(name, value) {
  Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
}

function restoreGlobal(name, descriptor) {
  if (descriptor) Object.defineProperty(globalThis, name, descriptor);
  else delete globalThis[name];
}

afterEach(() => {
  restoreGlobal('navigator', realNavigator);
  restoreGlobal('document', realDocument);
});

const OUTPUTS = ['hidden \t \t\n\n', ' \t  \t\n', 'a\r\nb \r\n\t', '\u00a0x\u3000\u2003', 'plain'];

function useClipboard({ selection, api }) {
  const clipboard = { text: null };
  const handlers = {};
  const field = {
    style: {},
    select() {},
    remove() {},
    addEventListener: (type, run) => (handlers[type] = run),
  };
  replaceGlobal('document', {
    activeElement: null,
    body: { appendChild() {} },
    createElement: () => field,
    execCommand(type) {
      if (!selection) return false;
      clipboard.text = field.value.replace(/\r\n?/g, '\n');
      const clipboardData = { setData: (_, text) => (clipboard.text = text) };
      handlers[type]?.({ preventDefault() {}, clipboardData });
      return true;
    },
  });
  const writeText = async (text) => (clipboard.text = text);
  replaceGlobal('navigator', api ? { clipboard: { writeText } } : {});
  return clipboard;
}

test('copies tool output exactly, with its line endings and trailing whitespace', async () => {
  const clipboard = useClipboard({ selection: true, api: false });
  for (const text of OUTPUTS) {
    assert.equal(await copyText(getOutputText({ output: { text } })), true);
    assert.equal(clipboard.text, text);
  }
});

test('falls back to the clipboard API, and reports when neither way works', async () => {
  const clipboard = useClipboard({ selection: false, api: true });
  for (const text of OUTPUTS) {
    assert.equal(await copyText(getOutputText({ output: { text } })), true);
    assert.equal(clipboard.text, text);
  }
  useClipboard({ selection: false, api: false });
  assert.equal(await copyText('x'), false);
});
