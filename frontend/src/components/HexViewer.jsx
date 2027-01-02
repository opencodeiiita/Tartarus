import { useEffect, useId, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { formatBytes } from './uploadHelpers';
import { COMPACT_QUERY, useMediaQuery } from '../hooks/useMediaQuery';
import { formatOffset, getToolTitle } from '../lib/analysisResult';
import { fetchArtifactPart } from '../lib/downloads';
import { getPageWindow, PAGE_BYTES, toHexRows } from '../lib/hexView';

function HexSegments({ segments, field }) {
  return segments.map((segment, index) => {
    const gap = field === 'hex' && index > 0 ? ' ' : '';
    return (
      <span key={index}>
        {gap}
        {segment.flag ? <mark className="result-mark px-0">{segment[field]}</mark> : segment[field]}
      </span>
    );
  });
}

export default function HexViewer({ groups, flags, onRateLimit }) {
  const id = useId();
  const boxRef = useRef(null);
  const [chosenPath, setChosenPath] = useState(groups[0].files[0].path);
  const [page, setPage] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState(null);
  const [failure, setFailure] = useState(null);
  const perRow = useMediaQuery(COMPACT_QUERY) ? 8 : 16;

  const files = groups.flatMap((group) => group.files);
  const { path, url } = files.find((file) => file.path === chosenPath) ?? files[0];
  const request = `${url} ${page} ${attempt}`;

  useEffect(() => {
    const controller = new AbortController();
    const { from, to } = getPageWindow(page);
    fetchArtifactPart(url, from, to, controller.signal)
      .then((part) => {
        if (controller.signal.aborted) return;
        setLoaded({ ...part, request, url, page });
        boxRef.current?.scrollTo({ top: 0 });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        const retry = () => setAttempt((current) => current + 1);
        const paused = error.rateLimit && onRateLimit?.(error.rateLimit, retry);
        setFailure({ request, message: paused ? '' : error.message });
      });
    return () => controller.abort();
  }, [request, url, page, onRateLimit]);

  const failed = failure?.request === request;
  const busy = !failed && loaded?.request !== request;
  const shown = !failed && loaded?.url === url ? loaded : null;
  const span = getPageWindow(shown?.page ?? page);
  const rows = shown
    ? toHexRows(shown.bytes, { base: span.from, start: span.start, end: span.end, flags, perRow })
    : [];
  const total = shown ? shown.total : 0;
  const sizeKnown = total !== null;
  const paged = !sizeKnown || total > PAGE_BYTES;

  const chooseFile = (event) => {
    setChosenPath(event.target.value);
    setPage(0);
  };

  return (
    <section aria-labelledby={`${id}-label`} className="space-y-3">
      <div className="result-hex-tools">
        <label id={`${id}-label`} htmlFor={`${id}-file`} className="result-note">
          Bytes of
        </label>
        <select id={`${id}-file`} value={path} onChange={chooseFile}>
          {groups.map((group) => (
            <optgroup key={group.tool} label={getToolTitle(group.tool)}>
              {group.files.map((file) => (
                <option key={file.path} value={file.path}>
                  {file.name}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
        <span role="status" className="result-note">
          {busy && 'Reading bytes…'}
          {!busy && shown && paged && (
            <>
              <code>{formatOffset(span.start)}</code> to{' '}
              <code>{formatOffset(Math.min(span.end, total ?? span.end) - 1)}</code>
              {sizeKnown && ` of ${formatBytes(total)}`}
            </>
          )}
          {!busy && shown && !paged && formatBytes(total)}
        </span>
        {paged && (
          <div className="result-hex-pages">
            <button
              type="button"
              disabled={busy || page === 0}
              onClick={() => setPage(page - 1)}
              className="btn btn-outline btn-sm"
            >
              <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Previous
            </button>
            <button
              type="button"
              disabled={busy || (sizeKnown && span.end >= total)}
              onClick={() => setPage(page + 1)}
              className="btn btn-outline btn-sm"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        )}
      </div>

      <div
        ref={boxRef}
        role="group"
        aria-label="Bytes in hex and text"
        aria-busy={busy}
        tabIndex={0}
        className="result-hex"
        style={{ '--per-row': perRow }}
      >
        {failed && (
          <p role="alert">
            <span className="text-crimson">{failure.message || 'Reading stopped.'}</span>{' '}
            <button
              type="button"
              onClick={() => setAttempt(attempt + 1)}
              className="btn btn-outline btn-sm"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Retry
            </button>
          </p>
        )}
        {shown && rows.length === 0 && <p className="text-ink-muted">This file is empty.</p>}
        {rows.map((row) => (
          <div key={row.offset} className="result-hex-row">
            <span>{row.offset}</span>
            <span>
              <HexSegments segments={row.segments} field="hex" />
            </span>
            <span>
              <HexSegments segments={row.segments} field="text" />
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}
