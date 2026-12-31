import { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  Clock,
  FlaskConical,
  Loader2,
  RefreshCw,
} from 'lucide-react';
import BitPlaneViewer from '../components/BitPlaneViewer';
import { usePageTitle } from '../hooks/usePageTitle';
import { ROUTES } from '../lib/routes';

import Result from './Result';

const TERMINAL_STATUSES = new Set(['done', 'completed', 'failed', 'expired']);
const TRANSIENT_HTTP_STATUSES = new Set([408, 429]);
const POLL_INTERVAL_MS = 2000;
const MAX_BACKOFF_MS = 16000;
const MAX_TRANSIENT_RETRIES = 5;

function isTransientHttpStatus(status) {
  return status >= 500 || TRANSIENT_HTTP_STATUSES.has(status);
}

export default function ResultPage() {
  const { id } = useParams();
  return <SubmissionPage key={id} />;
}

function SubmissionPage() {
  const { id } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  usePageTitle(`Result ${id}`);

  const demoMode = searchParams.get('demo') === '1';

  const [submission, setSubmission] = useState(null);
  const [fetchState, setFetchState] = useState('loading');
  const [errorDetail, setErrorDetail] = useState('');
  const [transientNotice, setTransientNotice] = useState('');
  const [reloadNonce, setReloadNonce] = useState(0);

  useEffect(() => {
    if (!id || demoMode) return undefined;

    let cancelled = false;
    let pollTimer = null;
    let activeController = null;
    let transientFailures = 0;

    const schedulePoll = (delayMs = POLL_INTERVAL_MS) => {
      if (cancelled) return;
      pollTimer = window.setTimeout(() => {
        if (!cancelled) {
          fetchSubmission(true);
        }
      }, delayMs);
    };

    const handleTransientFailure = (reason) => {
      transientFailures += 1;
      if (transientFailures <= MAX_TRANSIENT_RETRIES) {
        const backoffMs = Math.min(
          POLL_INTERVAL_MS * 2 ** (transientFailures - 1),
          MAX_BACKOFF_MS,
        );
        const seconds = Math.round(backoffMs / 1000);
        setTransientNotice(
          `${reason} Retrying automatically in ${seconds}s (attempt ${transientFailures}/${MAX_TRANSIENT_RETRIES})…`,
        );
        schedulePoll(backoffMs);
        return;
      }
      setTransientNotice('');
      setErrorDetail(`${reason} Automatic retries exhausted.`);
      setFetchState('error');
    };

    async function fetchSubmission(isPoll = false) {
      if (!isPoll) {
        setFetchState('loading');
        setErrorDetail('');
        setTransientNotice('');
      }

      activeController?.abort();
      const controller = new AbortController();
      activeController = controller;

      try {
        const res = await fetch(`/api/submissions/${encodeURIComponent(id)}`, {
          signal: controller.signal,
        });
        if (cancelled) return;

        if (!res.ok) {
          let detail = `Server returned HTTP ${res.status}.`;
          try {
            const payload = await res.json();
            if (payload?.detail && typeof payload.detail === 'string') {
              detail = payload.detail;
            }
          } catch {
            // Keep default HTTP error message when response is not JSON.
          }

          if (isTransientHttpStatus(res.status)) {
            handleTransientFailure(detail);
            return;
          }

          setSubmission(null);
          setTransientNotice('');
          setErrorDetail(detail);
          setFetchState(res.status === 404 ? 'not_found' : 'error');
          return;
        }

        const data = await res.json();
        if (cancelled) return;

        transientFailures = 0;
        setSubmission(data);
        setErrorDetail('');
        setTransientNotice('');
        setFetchState('loaded');

        if (!TERMINAL_STATUSES.has(data?.status)) {
          schedulePoll(POLL_INTERVAL_MS);
        }
      } catch (err) {
        if (cancelled || err?.name === 'AbortError') return;
        handleTransientFailure(err?.message || 'Temporary network error.');
      }
    }

    fetchSubmission(false);

    return () => {
      cancelled = true;
      if (pollTimer !== null) {
        window.clearTimeout(pollTimer);
      }
      activeController?.abort();
    };
  }, [id, demoMode, reloadNonce]);

  const bitPlanesResult = useMemo(() => {
    const results = submission?.results;
    if (!Array.isArray(results)) return null;
    return results.find((r) => r.tool === 'bitplanes') || null;
  }, [submission]);

  const handleSetDemoMode = (enabled) => {
    if (enabled) {
      setSubmission(null);
      setErrorDetail('');
      setTransientNotice('');
    }
    const next = new URLSearchParams(searchParams);
    if (enabled) {
      next.set('demo', '1');
    } else {
      next.delete('demo');
    }
    setSearchParams(next, { replace: true });
  };

  const handleRetryFetch = () => {
    setReloadNonce((n) => n + 1);
  };

  const isPending =
    !demoMode &&
    fetchState === 'loaded' &&
    (submission?.status === 'queued' || submission?.status === 'running');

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
            <button type="button" onClick={handleRetryFetch} className="btn btn-primary btn-sm">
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
              Polling automatically every {POLL_INTERVAL_MS / 1000}s ({submission?.completed_tools ?? 0}/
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

    return <BitPlaneViewer toolResult={bitPlanesResult} submissionId={id} />;
  };

  if (demoMode || !submission || submission.status === 'expired' || fetchState === 'error') {
    return <>
      {transientNotice && <p role="status">{transientNotice}</p>}
      {renderBitPlanesContent()}
    </>;
  }

  return <>
    {transientNotice && <p role="status">{transientNotice}</p>}
    <Result id={id} submission={submission} planes={renderBitPlanesContent()} />
  </>;
}
