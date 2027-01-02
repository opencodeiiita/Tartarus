import { useState } from 'react';
import { Loader2, Radio, RefreshCw } from 'lucide-react';
import { useLocation, useSearchParams } from 'react-router-dom';
import BitPlanesPanel from './BitPlanesPanel';
import BrushProgressLoader from './BrushProgressLoader';
import FilesPanel from './FilesPanel';
import HexPanel from './HexPanel';
import ResultHeader from './ResultHeader';
import ResultNotice from './ResultNotice';
import ResultTabs from './ResultTabs';
import ResultVerdict from './ResultVerdict';
import ToolsPanel from './ToolsPanel';
import { POLL_INTERVAL_MS } from '../hooks/useSubmission';
import {
  buildShareUrl,
  collectFiles,
  getPlaneViews,
  getVerdict,
  listResults,
} from '../lib/analysisResult';

const DEFAULT_VIEW = 'tools';

const CONNECTION_LABELS = {
  sse: 'Live',
  reconnecting: 'Reconnecting…',
  polling: `Checking every ${POLL_INTERVAL_MS / 1000} s`,
};

function AnalysisProgress({ submission }) {
  const { status, completed_tools: completed = 0, total_tools: total = 0, progress = 0 } = submission;
  const queued = status === 'queued';

  return (
    <div role="status" className="result-verdict result-progress">
      <div className="justify-self-center">
        <BrushProgressLoader
          completedTools={completed}
          totalTools={total}
          progress={progress}
          size={148}
        />
      </div>
      <div className="text-center sm:text-left">
        <h2>{queued ? 'Waiting for a free worker…' : 'Analysis running'}</h2>
        <p className="text-[15px] text-ink-muted">
          {total > 0 && `${completed} of ${total} tools finished. `}
          Results show up on their own, so you can leave this page open.
        </p>
      </div>
    </div>
  );
}

export default function ResultView({
  submission,
  submissionId,
  connectionMode,
  notice,
  suspended,
  onRateLimit,
  onRetry,
}) {
  const { state } = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const [focusRequest, setFocusRequest] = useState(null);
  const [expandedTools, setExpandedTools] = useState(() => new Set());
  const [enteredTools, setEnteredTools] = useState(() => new Set());

  const results = listResults(submission.results);
  const isPending = submission.status === 'queued' || submission.status === 'running';
  const { kind } = getVerdict(submission);
  const showVerdict = !isPending || kind === 'flag' || kind === 'leads';

  const showView = (viewId) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', viewId);
    setSearchParams(next, { replace: true, preventScrollReset: true, state });
  };
  const selectTab = (viewId) => {
    setFocusRequest(null);
    showView(viewId);
  };
  const jumpToView = (viewId) => {
    setFocusRequest({ viewId });
    showView(viewId);
  };
  const toggleTool = (tool) => {
    setExpandedTools((current) => {
      const next = new Set(current);
      if (!next.delete(tool)) next.add(tool);
      return next;
    });
  };
  const markEntered = (tool) => {
    setEnteredTools((current) => new Set(current).add(tool));
  };

  const views = [
    {
      id: 'tools',
      label: 'Tools',
      count: results.length,
      panel: (
        <ToolsPanel
          results={results}
          isPending={isPending}
          emptyText={
            isPending
              ? 'Tool cards appear here as each tool finishes.'
              : 'No tool left a result for this image.'
          }
          expandedTools={expandedTools}
          enteredTools={enteredTools}
          onToggle={toggleTool}
          onEntered={markEntered}
          onOpenView={jumpToView}
        />
      ),
    },
    {
      id: 'bit-planes',
      label: 'Bit planes',
      count: Object.keys(getPlaneViews(results)).length,
      panel: (
        <BitPlanesPanel
          result={results.find((result) => result.tool === 'bitplanes')}
          submissionId={submissionId}
          isPending={isPending}
          onRateLimit={onRateLimit}
          suspended={suspended}
        />
      ),
    },
    {
      id: 'hex',
      label: 'Hex',
      panel: (
        <HexPanel
          results={results}
          submissionId={submissionId}
          isPending={isPending}
          onRateLimit={onRateLimit}
        />
      ),
    },
    {
      id: 'files',
      label: 'Files',
      count: collectFiles(results, submissionId).reduce((sum, { files }) => sum + files.length, 0),
      panel: (
        <FilesPanel submission={submission} submissionId={submissionId} onRateLimit={onRateLimit} />
      ),
    },
  ];
  const requestedView = searchParams.get('tab');
  const activeView = views.some((view) => view.id === requestedView) ? requestedView : DEFAULT_VIEW;
  const sharedView = activeView === DEFAULT_VIEW ? undefined : activeView;

  return (
    <>
      <ResultHeader
        submission={submission}
        submissionId={submissionId}
        shareUrl={buildShareUrl(window.location.origin, submissionId, sharedView)}
      >
        {isPending && CONNECTION_LABELS[connectionMode] && (
          <span className="result-pill">
            <Radio
              className={`h-3.5 w-3.5 ${connectionMode === 'sse' ? 'text-green' : 'text-gold'}`}
              aria-hidden="true"
            />
            {CONNECTION_LABELS[connectionMode]}
          </span>
        )}
      </ResultHeader>

      {notice && (
        <ResultNotice
          icon={Loader2}
          iconClassName="animate-spin text-gold"
          role="status"
          title="Connection problem"
          actions={
            <button type="button" onClick={onRetry} className="btn btn-outline btn-sm">
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Retry now
            </button>
          }
        >
          {notice}
        </ResultNotice>
      )}

      {isPending && <AnalysisProgress submission={submission} />}
      {showVerdict && (
        <ResultVerdict
          submission={submission}
          submissionId={submissionId}
          onOpenView={jumpToView}
        />
      )}
      <ResultTabs
        views={views}
        activeId={activeView}
        focusRequest={focusRequest}
        suspended={suspended}
        onSelect={selectTab}
      />
    </>
  );
}
