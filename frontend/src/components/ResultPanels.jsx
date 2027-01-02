import { lazy, Suspense, useState, useSyncExternalStore } from 'react';
import { FileText } from 'lucide-react';
import { useDownloads } from '../hooks/useDownloads';
import { downloadFile } from '../lib/artifacts';
import DownloadButton from './DownloadButton';
import ToolCard from './ToolCard';

const BitPlaneViewer = lazy(() => import('./BitPlaneViewer'));

function Empty({ title, children }) {
  return (
    <div className="rounded-2xl bg-paper-raised p-6 sm:p-10">
      <h2 className="font-display text-2xl">{title}</h2>
      <p className="mt-2 text-sm text-ink-muted">{children}</p>
    </div>
  );
}

// Independent columns on desktop, findings first in both reading and focus order on mobile.
const narrow = globalThis.matchMedia?.('(max-width: 860px)');
function watchWidth(update) {
  narrow?.addEventListener('change', update);
  return () => narrow?.removeEventListener('change', update);
}

export function ToolsPanel({ result, openPlanes, demo, onRateLimit }) {
  const { tools, files, pending, planes } = result;
  const downloads = useDownloads(downloadFile, onRateLimit);
  const mobile = useSyncExternalStore(
    watchWidth,
    () => narrow?.matches,
    () => false,
  );
  // In a live run, moving a card to the other column would reset its log page and focus.
  const [startedPending] = useState(pending);
  const [filter, setFilter] = useState('');
  const [expanded, setExpanded] = useState({});
  if (demo)
    return (
      <Empty title="Bit-plane demo">
        <button type="button" className="btn btn-outline btn-sm" onClick={openPlanes}>
          Open bit planes
        </button>
      </Empty>
    );
  if (!tools.length)
    return (
      <Empty title={pending ? 'Waiting for tools' : 'No tool results'}>
        {pending
          ? 'New reports will appear here automatically.'
          : 'No analyzer returned a report for this image.'}
      </Empty>
    );

  const visible = tools.filter((tool) => !filter || tool.status === filter);
  if (!startedPending) {
    visible.sort((a, b) => Number(b.status === 'found') - Number(a.status === 'found'));
  }
  const isOpen = (tool) => expanded[tool.key] ?? (tool.status === 'found' && tool.output.length <= 2000);
  const allOpen = visible.every((tool) => !tool.output || isOpen(tool));

  return (
    <>
      {tools.length > 8 && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2 text-sm">
          <label>
            Show
            <select
              className="ml-2 rounded-lg border border-line bg-paper-raised p-2"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">All tools ({tools.length})</option>
              {['found', 'nothing', 'error', 'timeout', 'skipped'].map((status) => (
                <option key={status} value={status}>
                  {status} ({tools.filter((t) => t.status === status).length})
                </option>
              ))}
            </select>
          </label>
          {visible.some((tool) => tool.output) && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() =>
                setExpanded({ ...expanded, ...Object.fromEntries(visible.map((t) => [t.key, !allOpen])) })
              }
            >
              {allOpen ? 'Collapse all' : 'Expand all'}
            </button>
          )}
        </div>
      )}
      {!visible.length && <p role="status">No tools match this status.</p>}
      <div className="result-cards">
        {(mobile ? [0] : [0, 1]).map((column) => (
          <div className="grid min-w-0 gap-4 empty:hidden" key={column}>
            {visible
              .filter((_, i) => mobile || i % 2 === column)
              .map((tool) => (
                <ToolCard
                  key={tool.key}
                  tool={tool}
                  expanded={isOpen(tool)}
                  onToggle={() => setExpanded({ ...expanded, [tool.key]: !isOpen(tool) })}
                  openPlanes={tool === planes && result.planeCount ? openPlanes : null}
                  downloads={downloads}
                  file={
                    tool.raw.files?.length === 1 && files.find((file) => file.path === tool.raw.files[0])
                  }
                />
              ))}
          </div>
        ))}
      </div>
    </>
  );
}

export function PlanesPanel({ result, id, demo, onExitDemo, onRateLimit, suspended }) {
  const { planes, pending } = result;
  if (!demo && !planes)
    return (
      <Empty title="No bit-plane output">
        {pending ? 'Waiting for the bit-plane analyzer.' : 'No bit planes were generated for this image.'}
      </Empty>
    );
  if (!demo && !['found', 'nothing'].includes(planes.status))
    return <Empty title={'Bit-plane analyzer · ' + planes.status}>{planes.summary}</Empty>;
  return (
    <Suspense fallback={<p role="status">Loading bit planes…</p>}>
      <BitPlaneViewer
        key={id}
        toolResult={planes?.raw}
        submissionId={id}
        demoMode={demo}
        onExitDemo={onExitDemo}
        onRateLimit={onRateLimit}
        suspended={suspended}
      />
    </Suspense>
  );
}

export function FilesPanel({ result, id, demo, onRateLimit }) {
  const { files, pending } = result;
  const downloads = useDownloads(downloadFile, onRateLimit);
  return (
    <>
      {!files.length ? (
        <Empty title="No files">
          {pending
            ? 'Files will appear as tools finish.'
            : 'There are no downloadable artifacts for this result.'}
        </Empty>
      ) : (
        <ul className="divide-y divide-line rounded-xl bg-paper-raised px-4">
          {files.map((file) => (
            <li key={file.href} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-3 text-sm">
              <FileText size={18} className="shrink-0 text-ink-muted" aria-hidden="true" />
              <div className="min-w-0 flex-1">
                <b className="font-semibold">{file.path}</b>
                <code className="block text-xs text-ink-muted">{file.tool}</code>
              </div>
              <DownloadButton
                className="btn btn-outline btn-sm"
                file={file}
                downloads={downloads}
                label={'Download ' + file.path}
              >
                Download
              </DownloadButton>
            </li>
          ))}
        </ul>
      )}
      {!demo && (
        <div className="mt-4 flex flex-wrap gap-2">
          <DownloadButton
            className="btn btn-secondary btn-sm"
            file={{ href: '/api/submissions/' + encodeURIComponent(id), path: 'report.json', reportId: id }}
            downloads={downloads}
          >
            Report (JSON)
          </DownloadButton>
        </div>
      )}
    </>
  );
}
