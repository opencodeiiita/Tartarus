import { useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, Download, Image, Upload } from 'lucide-react';
import { motion as Motion, useReducedMotion } from 'motion/react';
import ToolCard from '../components/ToolCard';
import CopyButton from '../components/CopyButton';
import ResultFiles, { HexPanel } from '../components/ResultFiles';
import { artifactUrl, fileSize, r0Preview, readResult } from '../lib/results';
import { ROUTES } from '../lib/routes';
import './result.css';

const tabs = [
  ['tools', 'Tools'], ['bit-planes', 'Bit planes'], ['hex', 'Hex'], ['files', 'Files'],
];

function ReportButton({ submission }) {
  function download() {
    const blob = new Blob([JSON.stringify(submission, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'tartarus-' + submission.submission_id + '.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  return <button className="report-btn" onClick={download}><Download size={15} />Report (JSON)</button>;
}

function Summary({ submission, meta }) {
  const { filename, mime, size, sha256 } = submission;
  return (
    <header className="report-head">
      <div className="report-icon" aria-hidden><Image size={34} strokeWidth={1.4} /></div>
      <div>
        <h1>{filename || 'Analysis results'}</h1>
        <div className="report-meta">
          {mime && <span>{mime.replace(/^image\//, '').toUpperCase()}{meta?.source_mode && ', ' + meta.source_mode}</span>}
          {meta?.width && meta?.height && <span>{meta.width} × {meta.height}</span>}
          {Number.isFinite(size) && <span>{fileSize(size)}</span>}
          {sha256 && <CopyButton label="Copy SHA-256" value={sha256}>
            SHA-256 <code title={sha256}>{sha256.slice(0, 8)}…{sha256.slice(-6)}</code>
          </CopyButton>}
        </div>
      </div>
      <div className="report-actions">
        <Link to={ROUTES.UPLOAD}><Upload size={15} />New image</Link>
        <ReportButton submission={submission} />
        <CopyButton label="Copy share link" value={window.location.href}>
          Copy share link
        </CopyButton>
      </div>
    </header>
  );
}

function Verdict({ tools, submission, onPlanes, preview }) {
  const flags = [...new Set(tools.flatMap(tool => tool.flags))];
  const found = tools.filter(tool => tool.state === 'found');
  const incomplete = tools.some(tool => ['timeout', 'error'].includes(tool.state));
  const skipped = tools.length > 0 && tools.every(tool => tool.state === 'skipped');
  const pending = ['queued', 'running'].includes(submission.status);
  const failed = submission.status === 'failed';
  const count = found.length + ' of ' + tools.length + (tools.length === 1 ? ' tool' : ' tools');
  let title = incomplete ? 'Analysis incomplete' : 'No findings';
  if (!tools.length) title = 'No results';
  if (skipped) title = 'All tools skipped';
  if (found.length) title = 'Findings detected';
  if (flags.length) title = flags.length === 1 ? 'Flag found' : 'Flags found';
  if (failed) title = 'Analysis failed';
  if (pending) title = submission.status === 'queued' ? 'Queued' : 'Analyzing…';
  const seal = pending ? 'Running' : failed ? 'Failed' : flags.length ? 'Captured' :
    found.length ? 'Found' : incomplete || skipped || !tools.length ? 'Review' : 'Nothing';
  return (
    <section className="verdict" aria-label="Overall verdict">
      <div className="seal" aria-hidden>{seal}<small>{count}</small></div>
      <div>
        <h2 role="status">{title} <span className="result-stamp">{seal}</span></h2>
        {!!flags.length && <div className="flag-bar">
          <code>{flags[0]}</code>
          <CopyButton value={flags.join('\n')} label={flags.length > 1 ? 'Copy all flags' : 'Copy flag'}>
            {flags.length > 1 ? 'Copy all (' + flags.length + ')' : 'Copy'}
          </CopyButton>
        </div>}
        {pending ? <p>{submission.completed_tools} of {submission.total_tools} tools finished · {submission.progress}%</p>
          : <p>{found.length ? count + ' reported findings. ' + found.map(t => t.tool).join(', ') + '.' :
            tools.length ? 'No tool reported a finding.' : 'No analyzer output is available.'}
            {incomplete && ' Check the errors or timeouts below.'}</p>}
      </div>
      {onPlanes && <aside>
        {preview.src && <img key={preview.src} src={preview.src} alt="Bit-plane preview"
          onError={({ currentTarget }) => {
            if (preview.fallback && currentTarget.getAttribute('src') !== preview.fallback) {
              currentTarget.src = preview.fallback;
            } else {
              currentTarget.hidden = true;
            }
          }} />}
        <strong>Bit planes</strong>
        <p>Check the low bits for shapes or text that tools may miss.</p>
        <button onClick={onPlanes}>Open bit planes <ArrowRight size={15} /></button>
      </aside>}
    </section>
  );
}

export default function Result({ id, submission, planes }) {
  const [params, setParams] = useSearchParams();
  const refs = useRef([]);
  const [direction, setDirection] = useState(1);
  const reduce = useReducedMotion();
  const index = Math.max(0, tabs.findIndex(([key]) => key === params.get('tab')));
  const tools = (submission.results || []).map(readResult);
  const bitplanes = tools.find(t => t.tool === 'bitplanes');
  const meta = bitplanes?.output?.meta;
  const files = [...new Set(tools.flatMap(t => t.files ?? []))]
    .map(name => ({ name, url: artifactUrl(id, name) })).filter(file => file.url);
  const preview = r0Preview(id, bitplanes);
  const counts = [tools.length, meta?.full_res_files?.length, null, files.length];

  function select(next) {
    setDirection(next > index ? 1 : -1);
    const search = new URLSearchParams(params);
    search.set('tab', tabs[next][0]);
    setParams(search, { replace: true });
    refs.current[next]?.focus();
  }

  function onKey(event) {
    const keys = { ArrowRight: (index + 1) % 4, ArrowLeft: (index + 3) % 4, Home: 0, End: 3 };
    if (!Object.hasOwn(keys, event.key)) return;
    event.preventDefault();
    select(keys[event.key]);
  }

  const panels = [
    tools.length ? <div className="tool-grid">{tools.map(tool =>
      <ToolCard key={tool.tool} result={tool} />)}</div> : <p>No tools have reported yet.</p>,
    planes, <HexPanel files={files} />, <ResultFiles files={files} />,
  ];

  return (
    <section className="result">
      <Summary submission={submission} meta={meta} />
      <Verdict tools={tools} submission={submission} preview={preview}
        onPlanes={bitplanes?.status === 'ok' ? () => select(1) : null} />
      <div className="report-tabs" role="tablist" aria-label="Result views" onKeyDown={onKey}>
        {tabs.map(([key, name], i) => (
          <button key={key} role="tab" id={'tab-' + key} aria-controls={'panel-' + key}
            aria-selected={index === i} tabIndex={index === i ? 0 : -1}
            ref={node => { refs.current[i] = node; }} onClick={() => select(i)}>
            {index === i && <Motion.span aria-hidden className="tab-slide" layoutId="active-result"
              transition={{ duration: reduce ? 0 : 0.18 }} />}
            {name}{counts[i] != null && <code>{counts[i]}</code>}
          </button>
        ))}
      </div>
      <div className="report-panels">
        {tabs.map(([key], i) => (
          <div key={key} role="tabpanel" id={'panel-' + key} aria-labelledby={'tab-' + key}
            tabIndex={0} hidden={index !== i}>
            {index === i && <Motion.div initial={reduce ? false : { x: direction * 24, opacity: 0 }}
              animate={{ x: 0, opacity: 1 }} transition={{ duration: reduce ? 0 : 0.2 }}>
              {panels[i]}
            </Motion.div>}
          </div>
        ))}
      </div>
    </section>
  );
}
