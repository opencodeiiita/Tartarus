import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  Binary,
  Clock,
  FlaskConical,
  FolderArchive,
  Layers,
  Loader2,
  RefreshCw,
  Wrench,
} from 'lucide-react';
import {
  AnimatePresence,
  MotionConfig,
  motion as Motion,
  useReducedMotion,
} from 'motion/react';
import BitPlaneViewer from '../components/BitPlaneViewer';
import BrushProgressLoader from '../components/BrushProgressLoader';
import samplePlanesImg from '../assets/planes.png';
import ExtractedFilesPanel from '../components/results/ExtractedFilesPanel';
import HexViewerPanel from '../components/results/HexViewerPanel';
import ResultSummaryHeader from '../components/results/ResultSummaryHeader';
import ToolsPanel from '../components/results/ToolsPanel';
import {
  buildDemoSubmission,
  computeOverallVerdict,
  extractSubmissionSummaryMeta,
  getLocalSubmissionFilename,
  normalizeToolResults,
} from '../components/results/resultHelpers';
import '../components/results/resultsDesign.css';
import RateLimitedPage from './RateLimitedPage';
import { usePageTitle } from '../hooks/usePageTitle';
import { POLL_INTERVAL_MS, useSubmission } from '../hooks/useSubmission';
import { ROUTES } from '../lib/routes';

const RESULT_TABS = [
  { id: 'tools', label: 'Tools', icon: Wrench },
  { id: 'bit-planes', label: 'Bit planes', icon: Layers },
  { id: 'hex', label: 'Hex', icon: Binary },
  { id: 'files', label: 'Files', icon: FolderArchive },
];

const LEGACY_TAB_MAP = {
  overview: 'tools',
  findings: 'tools',
  planes: 'bit-planes',
  downloads: 'files',
};

const CONNECTION_LABELS = {
  sse: 'Live SSE',
  reconnecting: 'Reconnecting…',
  polling: `Polling (${POLL_INTERVAL_MS / 1000}s)`,
};

function normalizeTabParam(rawTab) {
  if (!rawTab) return 'tools';
  const mapped = LEGACY_TAB_MAP[rawTab] || rawTab;
  return RESULT_TABS.some((tab) => tab.id === mapped) ? mapped : 'tools';
}

export default function ResultPage() {
  const { id } = useParams();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const shouldReduceMotion = useReducedMotion();
  usePageTitle(`Result ${id}`);

  const activeTab = normalizeTabParam(searchParams.get('tab'));
  const demoMode = searchParams.get('demo') === '1';
  const rawScenario = searchParams.get('scenario');
  const demoScenario =
    rawScenario === 'twenty' || rawScenario === 'empty' ? rawScenario : 'standard';

  const {
    submission,
    fetchState,
    connectionMode,
    errorDetail,
    transientNotice,
    rateLimit,
    reportReadLimit,
    retry,
  } = useSubmission(id, { enabled: !demoMode });

  const tabRefs = useRef([]);
  const prevTabIndexRef = useRef(
    RESULT_TABS.findIndex((tab) => tab.id === activeTab),
  );
  const [slideDirection, setSlideDirection] = useState(1);

  const effectiveSubmission = useMemo(() => {
    if (demoMode) {
      return buildDemoSubmission(id, demoScenario, samplePlanesImg);
    }
    return submission;
  }, [demoMode, id, demoScenario, submission]);

  const normalizedTools = useMemo(
    () => normalizeToolResults(effectiveSubmission?.results),
    [effectiveSubmission],
  );

  const localFilename = useMemo(() => {
    if (demoMode) return null;
    const navState = location.state;
    const stateFilename =
      navState &&
      typeof navState.filename === 'string' &&
      (!navState.uploadResult?.submission_id || navState.uploadResult.submission_id === id)
        ? navState.filename
        : null;
    return stateFilename || getLocalSubmissionFilename(id);
  }, [demoMode, id, location.state]);

  const summaryMeta = useMemo(
    () =>
      extractSubmissionSummaryMeta(effectiveSubmission, id, {
        localFilename,
        allowSubmissionFilename: demoMode,
      }),
    [effectiveSubmission, id, localFilename, demoMode],
  );

  const verdict = useMemo(
    () => computeOverallVerdict(effectiveSubmission, normalizedTools),
    [effectiveSubmission, normalizedTools],
  );

  const bitPlanesResult = useMemo(() => {
    const results = effectiveSubmission?.results;
    if (!Array.isArray(results)) return null;
    return results.find((r) => r.tool === 'bitplanes') || null;
  }, [effectiveSubmission]);

  const handleSelectTab = useCallback(
    (tabId) => {
      const nextIndex = RESULT_TABS.findIndex((t) => t.id === tabId);
      if (nextIndex !== -1) {
        setSlideDirection(nextIndex >= prevTabIndexRef.current ? 1 : -1);
        prevTabIndexRef.current = nextIndex;
      }
      const next = new URLSearchParams(searchParams);
      next.set('tab', tabId);
      setSearchParams(next, { replace: true });
      if (nextIndex !== -1) {
        tabRefs.current[nextIndex]?.scrollIntoView?.({
          block: 'nearest',
          inline: 'nearest',
          behavior: shouldReduceMotion ? 'auto' : 'smooth',
        });
      }
    },
    [searchParams, setSearchParams, shouldReduceMotion],
  );

  const handleSetDemoMode = (enabled) => {
    const next = new URLSearchParams(searchParams);
    if (enabled) {
      next.set('demo', '1');
    } else {
      next.delete('demo');
      next.delete('scenario');
    }
    setSearchParams(next, { replace: true });
  };

  const handleChangeDemoScenario = (nextScenario) => {
    const next = new URLSearchParams(searchParams);
    next.set('demo', '1');
    if (nextScenario === 'standard') {
      next.delete('scenario');
    } else {
      next.set('scenario', nextScenario);
    }
    setSearchParams(next, { replace: true });
  };

  const handleTabKeyDown = (e, index) => {
    let nextIndex = null;
    if (e.key === 'ArrowRight') {
      nextIndex = (index + 1) % RESULT_TABS.length;
    } else if (e.key === 'ArrowLeft') {
      nextIndex = (index - 1 + RESULT_TABS.length) % RESULT_TABS.length;
    } else if (e.key === 'Home') {
      nextIndex = 0;
    } else if (e.key === 'End') {
      nextIndex = RESULT_TABS.length - 1;
    }
    if (nextIndex === null) return;
    e.preventDefault();
    handleSelectTab(RESULT_TABS[nextIndex].id);
    tabRefs.current[nextIndex]?.focus();
  };

  // Global number shortcuts 1-4 to switch tabs (disabled inside text inputs)
  useEffect(() => {
    const onKeyDown = (event) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target;
      const tag = target?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) {
        return;
      }
      const keyNumber = Number(event.key);
      if (keyNumber >= 1 && keyNumber <= RESULT_TABS.length) {
        const chosen = RESULT_TABS[keyNumber - 1];
        if (chosen) {
          handleSelectTab(chosen.id);
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleSelectTab]);

  if (rateLimit && !rateLimit.retryArtifact) {
    return <RateLimitedPage limit={rateLimit} onRetry={retry} />;
  }

  const isPending =
    !demoMode &&
    fetchState === 'loaded' &&
    (effectiveSubmission?.status === 'queued' || effectiveSubmission?.status === 'running');

  const connectionLabel = isPending ? CONNECTION_LABELS[connectionMode] || null : null;

  const tabCounts = {
    tools: normalizedTools.length,
    'bit-planes':
      bitPlanesResult?.output?.meta?.planes_generated ||
      (bitPlanesResult?.status === 'ok' || demoMode ? 32 : null),
    hex: null,
    files: verdict.totalFiles,
  };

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

    if (effectiveSubmission?.status === 'expired') {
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

    if (effectiveSubmission?.status === 'failed' && !bitPlanesResult) {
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
        <div className="flex flex-col items-center justify-center gap-4 rounded-2xl border border-line bg-paper-raised p-10 text-center">
          <BrushProgressLoader
            completedTools={effectiveSubmission?.completed_tools ?? 0}
            totalTools={effectiveSubmission?.total_tools ?? 0}
            progress={effectiveSubmission?.progress ?? 0}
            size={180}
          />
          <div className="space-y-1">
            <p className="text-sm font-semibold text-ink">
              {effectiveSubmission?.status === 'queued'
                ? 'Submission queued for analysis…'
                : 'Generating bit planes and colour remaps…'}
            </p>
            <p className="text-xs text-ink-muted">
              Updating live as analyzers finish ({effectiveSubmission?.completed_tools ?? 0}/
              {effectiveSubmission?.total_tools ?? 0} tools finished ·{' '}
              {effectiveSubmission?.progress ?? 0}%).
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

  // Loading state before first payload
  if (!demoMode && fetchState === 'loading') {
    return (
      <section className="space-y-6" hidden={Boolean(rateLimit)}>
        <div className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-line bg-paper-raised p-12 text-center">
          <Loader2 className="h-7 w-7 animate-spin text-crimson" aria-hidden="true" />
          <div className="space-y-1">
            <h1 className="font-sans text-xl font-semibold text-ink">
              Connecting to live analysis stream…
            </h1>
            <p className="text-sm text-ink-muted">
              Fetching submission <span className="font-mono text-ink">{id}</span> from Tartarus.
            </p>
          </div>
        </div>
      </section>
    );
  }

  // Error or 404 state (when not in demoMode)
  if (!demoMode && (fetchState === 'not_found' || fetchState === 'error')) {
    return (
      <section className="space-y-6" hidden={Boolean(rateLimit)}>
        <div
          role="alert"
          className="space-y-4 rounded-2xl border border-crimson/40 bg-paper-raised p-6 sm:p-8"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle className="mt-0.5 h-6 w-6 shrink-0 text-crimson" aria-hidden="true" />
            <div className="space-y-1.5">
              <h1 className="font-sans text-xl font-semibold text-ink sm:text-2xl">
                {fetchState === 'not_found'
                  ? 'Submission not found'
                  : 'Could not load submission results'}
              </h1>
              <p className="max-w-xl text-sm text-ink-muted">
                {errorDetail ||
                  `The backend API could not return results for submission ${id}. You can retry or preview the interface in Demo Mode.`}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 pt-1">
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
            <Link to={ROUTES.UPLOAD} className="btn btn-ghost btn-sm">
              New image
            </Link>
          </div>
        </div>
      </section>
    );
  }

  const resultView = (
    <MotionConfig reducedMotion="user">
      <section className="space-y-6" hidden={Boolean(rateLimit)}>
        {/* Summary Header & Captured Seal Verdict Banner */}
        <ResultSummaryHeader
          submissionId={id}
          summaryMeta={summaryMeta}
          verdict={verdict}
          demoMode={demoMode}
          demoScenario={demoScenario}
          onChangeDemoScenario={handleChangeDemoScenario}
          onExitDemo={() => handleSetDemoMode(false)}
          onOpenBitPlanes={() => handleSelectTab('bit-planes')}
          isPending={isPending}
          connectionMode={connectionMode}
          connectionLabel={connectionLabel}
        />

        {/* Transient Network / Reconnect / Polling Fallback Notice */}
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
              completedTools={effectiveSubmission?.completed_tools ?? 0}
              totalTools={effectiveSubmission?.total_tools ?? 0}
              progress={effectiveSubmission?.progress ?? 0}
              size={156}
            />
            <div className="w-full flex-1 space-y-2 text-center sm:text-left">
              <p className="text-base font-semibold text-ink">
                {effectiveSubmission?.status === 'queued'
                  ? 'Queued — waiting for analysis worker…'
                  : 'Analysis running — tool cards fill in live'}
              </p>
              <p className="text-sm text-ink-muted">
                {effectiveSubmission?.completed_tools ?? 0} of{' '}
                {effectiveSubmission?.total_tools ?? 0} analyzers finished (
                {effectiveSubmission?.progress ?? 0}%). Results stream in automatically without
                refreshing the page.
              </p>
              <div className="h-2 w-full overflow-hidden rounded-full bg-paper-high">
                <div
                  className="h-full rounded-full bg-crimson transition-all duration-300"
                  style={{ width: `${Math.max(4, effectiveSubmission?.progress ?? 0)}%` }}
                />
              </div>
            </div>
          </div>
        )}

        {/* Sliding-Panel Tabs (Tools | Bit planes | Hex | Files) */}
        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <div
            role="tablist"
            aria-label="Analysis result views"
            className="tartarus-tabs-shell"
          >
            {RESULT_TABS.map((tab, index) => {
              const Icon = tab.icon;
              const isSelected = activeTab === tab.id;
              const count = tabCounts[tab.id];
              return (
                <button
                  key={tab.id}
                  ref={(el) => {
                    tabRefs.current[index] = el;
                  }}
                  id={`result-tab-${tab.id}`}
                  role="tab"
                  type="button"
                  aria-selected={isSelected}
                  aria-controls={`result-panel-${tab.id}`}
                  tabIndex={isSelected ? 0 : -1}
                  onClick={() => handleSelectTab(tab.id)}
                  onKeyDown={(e) => handleTabKeyDown(e, index)}
                  className="tartarus-tab-btn"
                >
                  {isSelected && (
                    <Motion.span
                      layoutId="result-tab-indicator"
                      transition={
                        shouldReduceMotion
                          ? { duration: 0 }
                          : { type: 'spring', stiffness: 420, damping: 34 }
                      }
                      className="tartarus-tab-indicator"
                      aria-hidden="true"
                    />
                  )}
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{tab.label}</span>
                  {count !== null && count !== undefined && (
                    <span
                      className={`font-mono text-xs tabular-nums ${
                        isSelected ? 'text-crimson' : 'text-ink-muted'
                      }`}
                    >
                      {count}
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          <span className="hidden items-center gap-1.5 text-xs text-ink-muted md:inline-flex">
            <span>Switch views</span>
            {[1, 2, 3, 4].map((num) => (
              <kbd
                key={num}
                className="rounded border border-line bg-paper-high px-1.5 py-0.5 font-mono text-[11px] text-ink"
              >
                {num}
              </kbd>
            ))}
          </span>
        </div>

        {/* Active Sliding Panel Content */}
        <AnimatePresence mode="wait" initial={false}>
          <Motion.div
            key={activeTab}
            id={`result-panel-${activeTab}`}
            role="tabpanel"
            aria-labelledby={`result-tab-${activeTab}`}
            initial={
              shouldReduceMotion ? false : { opacity: 0, x: slideDirection * 18 }
            }
            animate={{ opacity: 1, x: 0 }}
            exit={shouldReduceMotion ? { opacity: 0 } : { opacity: 0, x: -slideDirection * 18 }}
            transition={{ duration: shouldReduceMotion ? 0 : 0.22, ease: [0.16, 1, 0.3, 1] }}
          >
            {activeTab === 'tools' && (
              <ToolsPanel
                key={`${id}-${demoScenario}`}
                submissionId={id}
                normalizedTools={normalizedTools}
                counts={verdict.counts}
                isPending={isPending}
                submissionStatus={effectiveSubmission?.status}
                fetchState={fetchState}
                errorDetail={errorDetail}
                demoMode={demoMode}
                onNavigateTab={handleSelectTab}
              />
            )}

            {activeTab === 'bit-planes' && renderBitPlanesContent()}

            {activeTab === 'hex' && (
              <HexViewerPanel
                normalizedTools={normalizedTools}
                onNavigateTab={handleSelectTab}
              />
            )}

            {activeTab === 'files' && (
              <ExtractedFilesPanel
                submissionId={id}
                normalizedTools={normalizedTools}
                demoMode={demoMode}
              />
            )}
          </Motion.div>
        </AnimatePresence>
      </section>
    </MotionConfig>
  );

  return (
    <>
      {rateLimit?.retryArtifact && <RateLimitedPage limit={rateLimit} onRetry={retry} />}
      {resultView}
    </>
  );
}
