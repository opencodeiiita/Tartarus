import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { downloadArtifact, readArtifactPreview } from '../lib/artifactRequests';
import { useArtifactRequest } from '../hooks/useArtifactRequest';

function RetryArtifact({ until, retry }) {
  const [now, setNow] = useState(Date.now);
  const seconds = Math.max(0, Math.ceil((until - now) / 1000));
  useEffect(() => {
    if (seconds === 0) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [seconds]);
  return (
    <button type="button" className="btn btn-outline btn-sm" disabled={seconds > 0} onClick={retry}>
      {seconds > 0 ? `Retry in ${seconds}s` : 'Retry artifact'}
    </button>
  );
}

function ArtifactFile({ file, onRateLimit }) {
  const [state, run] = useArtifactRequest(onRateLimit);
  return (
    <div>
      <button className="artifact" type="button"
        disabled={state.status === 'loading' || state.status === 'limited'}
        onClick={() => run(signal => downloadArtifact(file, signal))}>
        <Download size={16} aria-hidden />{file.name}
        {state.status === 'loading' && ' · Downloading…'}
      </button>
      {state.status === 'error' && <p role="alert">{state.message}</p>}
      {state.status === 'limited' && <div role="status">
        Artifact rate limited. <RetryArtifact key={state.until} {...state} />
      </div>}
    </div>
  );
}

export default function ResultFiles({ files, onRateLimit }) {
  if (!files.length) return <p>No extracted files available.</p>;
  return files.map(file => <ArtifactFile key={file.name} file={file} onRateLimit={onRateLimit} />);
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

function Preview({ url, onRateLimit }) {
  const [state, run] = useArtifactRequest(onRateLimit);
  useEffect(() => run(signal => readArtifactPreview(url, signal)), [url, run]);

  if (state.status === 'limited') {
    return <div role="status">
      Preview rate limited. <RetryArtifact key={state.until} {...state} />
    </div>;
  }
  return <pre tabIndex={0} className="tool-log">{
    state.status === 'loaded' ? hexDump(state.value) || 'Empty file.'
      : state.status === 'error' ? state.message : 'Loading bytes…'
  }</pre>;
}

export function HexPanel({ files, onRateLimit }) {
  const [selected, setSelected] = useState('');
  const url = files.find(file => file.url === selected)?.url ?? files[0]?.url;
  if (!url) return <p>No extracted files available for hex preview.</p>;
  return <>
    <label>Extracted file · first 4 KB
      <select className="artifact" value={url} onChange={event => setSelected(event.target.value)}>
        {files.map(file => <option key={file.name} value={file.url}>{file.name}</option>)}
      </select>
    </label>
    <Preview key={url} url={url} onRateLimit={onRateLimit} />
  </>;
}
