export const PAGE_BYTES = 4096;

const EDGE_BYTES = 256;

export function getPageWindow(page) {
  const start = page * PAGE_BYTES;
  const end = start + PAGE_BYTES;
  return { start, end, from: Math.max(0, start - EDGE_BYTES), to: end + EDGE_BYTES };
}

function toByteString(bytes) {
  let text = '';
  for (const byte of bytes) text += String.fromCharCode(byte);
  return text;
}

function markFlags(bytes, flags) {
  const marked = new Uint8Array(bytes.length);
  const text = toByteString(bytes);
  for (const flag of flags) {
    const needle = toByteString(new TextEncoder().encode(flag));
    if (!needle) continue;
    let index = text.indexOf(needle);
    while (index >= 0) {
      marked.fill(1, index, index + needle.length);
      index = text.indexOf(needle, index + needle.length);
    }
  }
  return marked;
}

function toPrintable(byte) {
  return byte >= 0x20 && byte < 0x7f ? String.fromCharCode(byte) : '.';
}

export function toHexRows(
  bytes,
  { base = 0, start = base, end = base + bytes.length, flags = [], perRow = 16 } = {},
) {
  const marked = markFlags(bytes, flags);
  const last = Math.min(end, base + bytes.length);
  const rows = [];
  for (let offset = start; offset < last; offset += perRow) {
    const segments = [];
    for (let at = offset; at < Math.min(offset + perRow, last); at += 1) {
      const byte = bytes[at - base];
      const flag = marked[at - base] === 1;
      const hex = byte.toString(16).padStart(2, '0').toUpperCase();
      const current = segments.at(-1);
      if (current?.flag === flag) {
        current.hex += ` ${hex}`;
        current.text += toPrintable(byte);
      } else {
        segments.push({ hex, text: toPrintable(byte), flag });
      }
    }
    rows.push({ offset: offset.toString(16).padStart(8, '0').toUpperCase(), segments });
  }
  return rows;
}
