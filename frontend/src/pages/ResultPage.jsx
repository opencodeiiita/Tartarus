import { useMemo } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  Clock,
  FlaskConical,
  Loader2,
  Radio,
  RefreshCw,
} from 'lucide-react';
import BitPlaneViewer from '../components/BitPlaneViewer';
import BrushProgressLoader from '../components/BrushProgressLoader';
import RateLimitedPage from './RateLimitedPage';
import { usePageTitle } from '../hooks/usePageTitle';
import { POLL_INTERVAL_MS, useSubmission } from '../hooks/useSubmission';
import { ROUTES } from '../lib/routes';

import Result from './Result';

const CONNECTION_LABELS = {
  sse: 'Live SSE',
  reconnecting: 'Reconnecting…',
  polling: `Polling (${POLL_INTERVAL_MS / 1000}s)`,
};

export default function ResultPage() {
  const { id } = useParams();
  return <SubmissionPage key={id} />;
}

function SubmissionPage() {
  const { id } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  usePageTitle(`Result ${id}`);

  const demoMode = searchParams.get('demo') === '1';

  const {
    submission, fetchState, connectionMode, errorDetail, transientNotice, rateLimit, reportReadLimit, retry,
  } = useSubmission(id, { enabled: !demoMode });

  const bitPlanesResult = useMemo(() => {
    const results = submission?.results;
    if (!Array.isArray(results)) return null;
    return results.find((r) => r.tool === 'bitplanes') || null;
  }, [submission]);

  const handleSetDemoMode = (enabled) => {
    const next = new URLSearchParams(searchParams);
    if (enabled) {
      next.set('demo', '1');
      next.set('tab', 'bit-planes');
    } else {
      next.delete('demo');
    }
    setSearchParams(next, { replace: true });
  };

  if (rateLimit && !rateLimit.retryArtifact) {
    return <RateLimitedPage limit={rateLimit} onRetry={retry} />;
  }
  const isPending =
    !demoMode &&
    fetchState === 'loaded' &&
    (submission?.status === 'queued' || submission?.status === 'running');

  const connectionLabel = isPending ? CONNECTION_LABELS[connectionMode] || null : null;

  const renderBitPlanesContent = () => {
    if (demoMode) {
      return (
        <BitPlaneViewer
          submissionId={id}
          demoMode
          onExitDemo={() => handleSetDemoMode(false)}
        />
      );
    }

    if (fetchState === 'loading') {
      return (
        <div className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-line bg-paper-raised p-10 text-center">
          <Loader2 className="h-6 w-6 animate-spin text-crimson" aria-hidden="true" />
          <div className="space-y-1">
            <p className="text-sm font-semibold text-ink">Loading submission results…</p>
            <p className="text-xs text-ink-muted">
              Fetching bit-plane analyzer outputs for <span className="font-mono">{id}</span>.
            </p>
          </div>
        </div>
      );
    }

    if (fetchState === 'not_found' || fetchState === 'error') {
      return (
        <div
          role="alert"
          className="space-y-4 rounded-2xl border border-crimson/40 bg-paper-raised p-6"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-crimson" aria-hidden="true" />
            <div className="space-y-1">
              <h2 className="font-sans text-base font-semibold text-ink">
                {fetchState === 'not_found'
                  ? 'Submission not found'
                  : 'Could not load submission results'}
              </h2>
              <p className="text-sm text-ink-muted">
                {errorDetail || 'The backend API could not return results for this submission.'}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={retry} className="btn btn-primary btn-sm">
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Retry
            </button>
            <button
              type="button"
              onClick={() => handleSetDemoMode(true)}
              className="btn btn-outline btn-sm"
            >
              <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
              Open Demo Mode
            </button>
          </div>
        </div>
      );
    }

    if (submission?.status === 'expired') {
      return (
        <div className="space-y-3 rounded-2xl border border-line bg-paper-raised p-6">
          <div className="flex items-center gap-2 text-ink">
            <Clock className="h-5 w-5 text-gold" aria-hidden="true" />
            <h2 className="font-sans text-base font-semibold">Submission expired</h2>
          </div>
          <p className="text-sm text-ink-muted">
            Artifacts for <span className="font-mono text-ink">{id}</span> are no longer available
            because this submission has expired. Upload the image again to re-run bit-plane
            decomposition.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Link to={ROUTES.UPLOAD} className="btn btn-primary btn-sm">
              Upload new image
            </Link>
            <button
              type="button"
              onClick={() => handleSetDemoMode(true)}
              className="btn btn-outline btn-sm"
            >
              <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
              Open Demo Mode
            </button>
          </div>
        </div>
      );
    }

    if (submission?.status === 'failed' && !bitPlanesResult) {
      return (
        <div
          role="alert"
          className="space-y-3 rounded-2xl border border-crimson/40 bg-paper-raised p-6"
        >
          <div className="flex items-center gap-2 text-ink">
            <AlertTriangle className="h-5 w-5 text-crimson" aria-hidden="true" />
            <h2 className="font-sans text-base font-semibold">Analysis failed</h2>
          </div>
          <p className="text-sm text-ink-muted">
            This submission failed before bit-plane outputs were generated. Try uploading the file
            again.
          </p>
          <Link to={ROUTES.UPLOAD} className="btn btn-primary btn-sm">
            Upload again
          </Link>
        </div>
      );
    }

    if (isPending && !bitPlanesResult) {
      return (
        <div className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-line bg-paper-raised p-10 text-center">
          <Loader2 className="h-6 w-6 animate-spin text-crimson" aria-hidden="true" />
          <div className="space-y-1">
            <p className="text-sm font-semibold text-ink">
              {submission?.status === 'queued'
                ? 'Submission queued for analysis…'
                : 'Generating bit planes and colour remaps…'}
            </p>
            <p className="text-xs text-ink-muted">
              Updating automatically ({submission?.completed_tools ?? 0}/
              {submission?.total_tools ?? 0} tools finished · {submission?.progress ?? 0}%).
            </p>
          </div>
        </div>
      );
    }

    if (!bitPlanesResult) {
      return (
        <div className="space-y-3 rounded-2xl border border-line bg-paper-raised p-6">
          <h2 className="font-sans text-base font-semibold text-ink">No bit-plane output</h2>
          <p className="text-sm text-ink-muted">
            Analysis completed without a <code className="font-mono text-ink">bitplanes</code>{' '}
            result for this submission.
          </p>
        </div>
      );
    }

    if (bitPlanesResult.status !== 'ok') {
      return (
        <div
          role="alert"
          className="space-y-2 rounded-2xl border border-crimson/40 bg-paper-raised p-6"
        >
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-5 w-5 text-crimson" aria-hidden="true" />
            <h2 className="font-sans text-base font-semibold text-ink">
              Bit-plane analyzer {bitPlanesResult.status}
            </h2>
          </div>
          <p className="text-sm text-ink-muted">{bitPlanesResult.summary}</p>
        </div>
      );
    }

    return (
      <BitPlaneViewer
        key={id}
        toolResult={bitPlanesResult}
        submissionId={id}
        onRateLimit={reportReadLimit}
        suspended={Boolean(rateLimit)}
      />
    );
  };

  const showResults = !demoMode && fetchState === 'loaded' &&
    submission && submission.status !== 'expired';

  const result = (
    <div className="space-y-4" hidden={Boolean(rateLimit)}>
      {/* Transient Network / Reconnect / Fallback Banner */}
      {!demoMode && transientNotice && (
        <div
          role="status"
          aria-live="polite"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gold/50 bg-paper-raised px-4 py-3 text-xs text-ink"
        >
          <div className="flex items-center gap-2">
            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-gold" aria-hidden="true" />
            <span>{transientNotice}</span>
          </div>
          <button type="button" onClick={retry} className="btn btn-outline btn-sm h-7 px-2.5">
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            Retry now
          </button>
        </div>
      )}

      {/* Live Enso Brush-Circle Progress Card while Queued or Running */}
      {isPending && (
        <div
          role="status"
          aria-live="polite"
          className="flex flex-col items-center gap-6 rounded-2xl border border-line bg-paper-raised p-6 sm:flex-row sm:items-center"
        >
          <BrushProgressLoader
            completedTools={submission?.completed_tools ?? 0}
            totalTools={submission?.total_tools ?? 0}
            progress={submission?.progress ?? 0}
            size={156}
          />
          <div className="flex-1 space-y-2 text-center sm:text-left">
            {connectionLabel && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-paper-raised px-2.5 py-0.5 font-mono text-xs text-ink-muted">
                <Radio className={`h-3 w-3 ${connectionMode === 'sse' ? 'text-green' : 'text-gold'}`} aria-hidden="true" />
                {connectionLabel}
              </span>
            )}
            <p className="text-base font-semibold text-ink">
              {submission?.status === 'queued'
                ? 'Queued — waiting for analysis worker…'
                : 'Analysis running — tool cards fill in live'}
            </p>
            <p className="text-sm text-ink-muted">
              {submission?.completed_tools ?? 0} of {submission?.total_tools ?? 0} analyzers
              finished ({submission?.progress ?? 0}%). Results stream in automatically without
              refreshing the page.
            </p>
            <div className="h-2 w-full overflow-hidden rounded-full bg-paper-high">
              <div
                className="h-full rounded-full bg-crimson transition-all duration-300"
                style={{ width: `${Math.max(4, submission?.progress ?? 0)}%` }}
              />
            </div>
          </div>
        </div>
      )}

      {showResults
        ? <Result id={id} submission={submission} planes={renderBitPlanesContent()} onRateLimit={reportReadLimit} />
        : renderBitPlanesContent()}
    </div>
  );

  return (
    <>
      {rateLimit?.retryArtifact && <RateLimitedPage limit={rateLimit} onRetry={retry} />}
      {result}
    </>
  );
}
