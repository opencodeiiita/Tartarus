import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';

export default function ResultFiles({ files }) {
  if (!files.length) return <p>No extracted files available.</p>;
  return files.map(({ name, url }) => (
    <a className="artifact" key={name} href={url} download={name.split('/').pop()}>
      <Download size={16} aria-hidden />{name}
    </a>
  ));
}

function hexDump(bytes) {
  const rows = [];
  for (let i = 0; i < bytes.length; i += 16) {
    const chunk = [...bytes.slice(i, i + 16)];
    const hex = chunk.map(b => b.toString(16).padStart(2, '0')).join(' ');
    const ascii = chunk.map(b => b >= 32 && b < 127 ? String.fromCharCode(b) : '.').join('');
    rows.push(i.toString(16).padStart(8, '0') + '   ' + hex.padEnd(47) + '   ' + ascii);
  }
  return rows.join('\n');
}

function Preview({ url }) {
  const [dump, setDump] = useState('Loading bytes…');
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      const response = await fetch(url, {
        headers: { Range: 'bytes=0-4095' }, signal: controller.signal,
      });
      if (!response.ok) throw new Error();
      const bytes = new Uint8Array(4096);
      let length = 0;
      const reader = response.body.getReader();
      while (length < bytes.length) {
        const { done, value } = await reader.read();
        if (done) break;
        const part = value.subarray(0, bytes.length - length);
        bytes.set(part, length);
        length += part.length;
      }
      await reader.cancel();
      if (!controller.signal.aborted) setDump(hexDump(bytes.subarray(0, length)) || 'Empty file.');
    }
    load().catch(() => {
      if (!controller.signal.aborted) setDump('Unable to read this file.');
    });
    return () => controller.abort();
  }, [url]);

  return <pre tabIndex={0} className="tool-log">{dump}</pre>;
}

export function HexPanel({ files }) {
  const [selected, setSelected] = useState('');
  const url = files.find(file => file.url === selected)?.url ?? files[0]?.url;
  if (!url) return <p>No extracted files available for hex preview.</p>;
  return <>
    <label>Extracted file · first 4 KB
      <select className="artifact" value={url} onChange={event => setSelected(event.target.value)}>
        {files.map(file => <option key={file.name} value={file.url}>{file.name}</option>)}
      </select>
    </label>
    <Preview key={url} url={url} />
  </>;
}
