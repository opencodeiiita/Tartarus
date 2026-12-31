import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { AnimatePresence, MotionConfig, motion as Motion } from 'motion/react';
import {
  AlertTriangle,
  ArrowRight,
  Binary,
  Check,
  Clock,
  Copy,
  Download,
  FileImage,
  FileText,
  FlaskConical,
  FolderArchive,
  Layers,
  LayoutGrid,
  Loader2,
  RefreshCw,
  Search,
  Share2,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import BitPlaneViewer from '../components/BitPlaneViewer';
import ToolCard from '../components/ToolCard';
import { HEX_FIXTURE, buildDemoSubmission } from '../components/resultFixture';
import {
  TOOL_STATE_META,
  detectFlagsInResult,
  downloadJsonReport,
  formatBytes,
  formatExpiry,
  normalizeToolState,
  truncateHash,
} from '../components/resultHelpers';
import '../components/resultDesign.css';
import { usePageTitle } from '../hooks/usePageTitle';
import { ROUTES } from '../lib/routes';

const RESULT_TABS = [
  { id: 'tools', label: 'Tools', icon: LayoutGrid },
  { id: 'bit-planes', label: 'Bit planes', icon: Layers },
  { id: 'hex', label: 'Hex', icon: Binary },
  { id: 'files', label: 'Files', icon: FolderArchive },
];

const STATE_ORDER = ['found', 'timeout', 'error', 'nothing', 'skipped'];
const TERMINAL_STATUSES = new Set(['done', 'completed', 'failed', 'expired']);
const TRANSIENT_HTTP_STATUSES = new Set([408, 429]);
const POLL_INTERVAL_MS = 2000;
const MAX_BACKOFF_MS = 16000;
const MAX_TRANSIENT_RETRIES = 5;

function isTransientHttpStatus(status) {
  return status >= 500 || TRANSIENT_HTTP_STATUSES.has(status);
}

/**
 * Modular Hex viewer built off HEX_FIXTURE while the live hex API is pending.
 * Uses only theme tokens from styles/tokens.css so both day and night match.
 */
function HexPanel({ demoMode }) {
  const [query, setQuery] = useState('TARTARUS{');
  const [base, setBase] = useState('hex');
  const [activeOffset, setActiveOffset] = useState(HEX_FIXTURE.zipOffset);

  const formatOffset = (off) =>
    base === 'hex'
      ? `0x${off.toString(16).toUpperCase()}`
      : off.toString(10);

  const formatRowOffset = (off) =>
    base === 'hex'
      ? off.toString(16).toUpperCase().padStart(8, '0')
      : off.toString(10).padStart(8, '0');

  const byteClass = (off) => {
    if (off >= HEX_FIXTURE.flagStart && off < HEX_FIXTURE.flagEnd) {
      return 'rounded-[3px] bg-blossom text-crimson font-semibold';
    }
    if (off >= HEX_FIXTURE.zipOffset) return 'text-crimson';
    if (off < 8) return 'text-gold';
    if (
      (off >= HEX_FIXTURE.iendOffset + 4 && off < HEX_FIXTURE.iendOffset + 8) ||
      (off >= 0x0c && off < 0x10) ||
      (off >= 0x25 && off < 0x29)
    ) {
      return 'text-ink shadow-[inset_0_-1.5px_0_var(--gold)]';
    }
    if (off < 0x60) return 'text-ink';
    return 'text-ink-muted';
  };

  const trimmedQuery = query.trim().toLowerCase();
  const matchCount = useMemo(() => {
    if (!trimmedQuery) return 0;
    const allRows = [...HEX_FIXTURE.head, ...HEX_FIXTURE.tail];
    return allRows.filter(
      ([, hx, asc]) =>
        hx.toLowerCase().includes(trimmedQuery) || asc.toLowerCase().includes(trimmedQuery),
    ).length;
  }, [trimmedQuery]);

  const renderRow = ([off, hx, asc]) => {
    const bytes = hx.split(' ');
    const isJumped = activeOffset >= off && activeOffset < off + 16;
    return (
      <div
        key={off}
        id={`hex-row-${off}`}
        className={`grid min-w-max grid-cols-[84px_auto_1fr] gap-4 px-4 py-1 font-mono text-[13px] leading-[1.2] whitespace-pre sm:gap-5 ${
          isJumped ? 'bg-paper-high' : 'hover:bg-paper-high/60'
        }`}
      >
        <span className="tabular-nums text-ink-muted">{formatRowOffset(off)}</span>
        <span>
          {bytes.map((b, k) => (
            <span
              key={k}
              className={`${byteClass(off + k)} px-[1px] ${k === 8 ? 'ml-2' : ''}`}
            >
              {b.toUpperCase()}
              {k < bytes.length - 1 ? ' ' : ''}
            </span>
          ))}
        </span>
        <span>
          {[...asc].map((ch, k) => (
            <span key={k} className={byteClass(off + k)}>
              {ch}
            </span>
          ))}
        </span>
      </div>
    );
  };

  const structureJumps = HEX_FIXTURE.jumps.filter((j) => j.group === 'Structure');
  const findingJumps = HEX_FIXTURE.jumps.filter((j) => j.group === 'Findings');

  return (
    <div className="space-y-3">
      {!demoMode && (
        <p className="rounded-[8px] bg-paper-high px-3.5 py-2 text-xs text-ink-muted">
          Showing fixture preview — live hex endpoint is not yet connected to the backend API.
        </p>
      )}
      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[248px_minmax(0,1fr)]">
        {/* Jump list */}
        <nav
          aria-label="Hex offsets"
          className="res-surface flex gap-1 overflow-x-auto rounded-[10px] bg-paper-raised p-1.5 lg:sticky lg:top-20 lg:grid lg:gap-0.5"
        >
          <span className="hidden px-2.5 pt-2 pb-1 text-xs font-medium text-ink-muted lg:block">
            Structure
          </span>
          {structureJumps.map((j) => (
            <button
              key={j.label}
              type="button"
              onClick={() => setActiveOffset(j.offset)}
              className={`flex shrink-0 cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-2 text-left text-[13.5px] transition-colors ${
                activeOffset === j.offset
                  ? 'bg-paper-high text-ink'
                  : 'text-ink hover:bg-paper-high/60'
              }`}
            >
              {j.colorVar && (
                <span
                  className="h-2.5 w-2.5 shrink-0 rounded-[2px]"
                  style={{ backgroundColor: j.colorVar }}
                  aria-hidden="true"
                />
              )}
              <span className="whitespace-nowrap">{j.label}</span>
              <code
                className={`ml-auto font-mono text-[11.5px] tabular-nums ${
                  activeOffset === j.offset ? 'text-crimson' : 'text-ink-muted'
                }`}
              >
                {formatOffset(j.offset)}
              </code>
            </button>
          ))}
          <span className="hidden px-2.5 pt-3 pb-1 text-xs font-medium text-ink-muted lg:block">
            Findings
          </span>
          {findingJumps.map((j) => (
            <button
              key={j.label}
              type="button"
              onClick={() => setActiveOffset(j.offset)}
              className={`flex shrink-0 cursor-pointer items-center gap-2 rounded-[8px] px-2.5 py-2 text-left text-[13.5px] transition-colors ${
                activeOffset === j.offset
                  ? 'bg-paper-high text-ink'
                  : 'text-ink hover:bg-paper-high/60'
              }`}
            >
              {j.colorVar && (
                <span
                  className="h-2.5 w-2.5 shrink-0 rounded-[2px]"
                  style={{ backgroundColor: j.colorVar }}
                  aria-hidden="true"
                />
              )}
              <span className="whitespace-nowrap">{j.label}</span>
              <code
                className={`ml-auto font-mono text-[11.5px] tabular-nums ${
                  activeOffset === j.offset ? 'text-crimson' : 'text-ink-muted'
                }`}
              >
                {formatOffset(j.offset)}
              </code>
            </button>
          ))}
        </nav>

        {/* Search + Hex dump */}
        <div className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex h-10 min-w-[200px] flex-1 items-center gap-2 rounded-[10px] border border-line bg-paper-high px-3 focus-within:border-crimson">
              <Search className="h-4 w-4 shrink-0 text-ink-muted" aria-hidden="true" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Find bytes or text…"
                aria-label="Find bytes or text in hex view"
                className="w-full min-w-0 bg-transparent font-mono text-[13.5px] text-ink outline-none placeholder:font-sans placeholder:text-ink-muted"
              />
            </div>
            <span className="text-[13px] text-ink-muted">
              {trimmedQuery
                ? `${matchCount} ${matchCount === 1 ? 'match' : 'matches'}${
                    trimmedQuery === 'tartarus{' ? ` at ${formatOffset(HEX_FIXTURE.flagStart)}` : ''
                  }`
                : 'Type to search'}
            </span>
            <div
              className="inline-flex rounded-[10px] bg-paper-high p-0.5"
              role="group"
              aria-label="Offset number base"
            >
              {['hex', 'dec'].map((mode) => (
                <button
                  key={mode}
                  type="button"
                  aria-pressed={base === mode}
                  onClick={() => setBase(mode)}
                  className={`h-[30px] cursor-pointer rounded-[7px] px-2.5 font-mono text-xs font-semibold capitalize transition-colors ${
                    base === mode
                      ? 'res-surface bg-paper-raised text-ink'
                      : 'text-ink-muted hover:text-ink'
                  }`}
                >
                  {mode}
                </button>
              ))}
            </div>
          </div>

          <div className="res-surface tool-output-scroll overflow-x-auto rounded-[10px] bg-paper-raised py-2.5">
            {HEX_FIXTURE.head.map(renderRow)}
            <div className="flex items-center gap-3 px-4 py-2.5 text-xs text-ink-muted">
              <span className="h-px flex-1 bg-line" aria-hidden="true" />
              <span>{HEX_FIXTURE.gapLabel}</span>
              <span className="h-px flex-1 bg-line" aria-hidden="true" />
            </div>
            {HEX_FIXTURE.tail.map(renderRow)}
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * Modular panel for extracted artifacts and downloadable JSON report.
 */
function FilesPanel({ submission, submissionId, demoMode, onDownloadReport }) {
  const artifacts = useMemo(() => {
    const list = [];
    const results = Array.isArray(submission?.results) ? submission.results : [];
    for (const res of results) {
      if (!Array.isArray(res?.files)) continue;
      for (const rawPath of res.files) {
        if (typeof rawPath !== 'string' || !rawPath.trim()) continue;
        const clean = rawPath.trim();
        const name = clean.split('/').pop() || clean;
        list.push({
          key: `${res.tool}-${clean}`,
          path: clean,
          name,
          tool: res.tool,
          href: `/api/submissions/${encodeURIComponent(submissionId)}/files/${clean
            .split('/')
            .map(encodeURIComponent)
            .join('/')}`,
        });
      }
    }
    return list;
  }, [submission, submissionId]);

  return (
    <div className="space-y-4">
      <div className="res-surface overflow-hidden rounded-[10px] bg-paper-raised px-3 py-2 sm:px-4">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="text-left text-[13px] font-medium text-ink-muted">
                <th className="px-3 py-2.5">File</th>
                <th className="hidden px-3 py-2.5 sm:table-cell">From</th>
                <th className="px-3 py-2.5 text-right">Action</th>
              </tr>
            </thead>
            <tbody>
              {artifacts.map((file) => (
                <tr key={file.key} className="border-t border-line">
                  <td className="px-3 py-3">
                    <div className="flex items-center gap-3">
                      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[8px] bg-paper-high text-ink-muted">
                        <FileText className="h-4 w-4" aria-hidden="true" />
                      </span>
                      <div className="min-w-0">
                        <p className="truncate font-semibold text-ink">{file.name}</p>
                        <p className="truncate font-mono text-xs text-ink-muted">{file.path}</p>
                      </div>
                    </div>
                  </td>
                  <td className="hidden px-3 py-3 sm:table-cell">
                    <code className="font-mono text-xs text-ink-muted">{file.tool}</code>
                  </td>
                  <td className="px-3 py-3 text-right">
                    {demoMode ? (
                      <button
                        type="button"
                        disabled
                        className="btn btn-outline btn-sm"
                        title="Artifacts are unavailable in demo mode"
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        Demo only
                      </button>
                    ) : (
                      <a
                        href={file.href}
                        download={file.name}
                        className="btn btn-outline btn-sm"
                      >
                        <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        Download
                      </a>
                    )}
                  </td>
                </tr>
              ))}
              <tr className="border-t border-line">
                <td className="px-3 py-3">
                  <div className="flex items-center gap-3">
                    <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[8px] bg-paper-high text-ink-muted">
                      <FileText className="h-4 w-4" aria-hidden="true" />
                    </span>
                    <div className="min-w-0">
                      <p className="truncate font-semibold text-ink">report.json</p>
                      <p className="text-xs text-ink-muted">Every tool&apos;s raw output</p>
                    </div>
                  </div>
                </td>
                <td className="hidden px-3 py-3 sm:table-cell">
                  <code className="font-mono text-xs text-ink-muted">tartarus</code>
                </td>
                <td className="px-3 py-3 text-right">
                  <button
                    type="button"
                    onClick={onDownloadReport}
                    className="btn btn-outline btn-sm"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    Download
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <p className="flex items-start gap-2 text-[13.5px] text-ink-muted">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-green" aria-hidden="true" />
        <span>
          Extracted files are never opened or run on the server. Inspect them in a sandbox before
          opening them yourself.
        </span>
      </p>
    </div>
  );
}

export default function Result() {
  const { id } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  usePageTitle(`Result ${id}`);

  const tabParam = searchParams.get('tab');
  const activeTab = RESULT_TABS.some((t) => t.id === tabParam) ? tabParam : 'tools';
  const demoMode = searchParams.get('demo') === '1';

  const [fetchedSubmission, setFetchedSubmission] = useState(null);
  const [fetchState, setFetchState] = useState('loading');
  const [errorDetail, setErrorDetail] = useState('');
  const [transientNotice, setTransientNotice] = useState('');
  const [reloadNonce, setReloadNonce] = useState(0);
  const [stateFilter, setStateFilter] = useState('all');

  const [copiedSha, setCopiedSha] = useState(false);
  const [copiedShare, setCopiedShare] = useState(false);
  const [copiedPrimaryFlag, setCopiedPrimaryFlag] = useState(false);

  const tabRefs = useRef([]);

  const demoSubmission = useMemo(
    () => (demoMode ? buildDemoSubmission(id || 'demo-challenge') : null),
    [demoMode, id],
  );
  const submission = demoMode ? demoSubmission : fetchedSubmission;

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

          setFetchedSubmission(null);
          setTransientNotice('');
          setErrorDetail(detail);
          setFetchState(res.status === 404 ? 'not_found' : 'error');
          return;
        }

        const data = await res.json();
        if (cancelled) return;

        transientFailures = 0;
        setFetchedSubmission(data);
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

  const handleSelectTab = (tabId) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', tabId);
    setSearchParams(next, { replace: true });
  };

  const handleSetDemoMode = (enabled) => {
    if (enabled) {
      setFetchedSubmission(null);
      setErrorDetail('');
      setTransientNotice('');
      setStateFilter('all');
    }
    const next = new URLSearchParams(searchParams);
    if (enabled) {
      next.set('demo', '1');
    } else {
      next.delete('demo');
    }
    setSearchParams(next, { replace: true });
  };

  // Keyboard shortcuts 1-4 to switch tabs when not typing in a field.
  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target;
      if (
        target instanceof HTMLElement &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      const idx = Number(e.key) - 1;
      if (idx >= 0 && idx < RESULT_TABS.length) {
        handleSelectTab(RESULT_TABS[idx].id);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  const handleTabKeyDown = (e, index) => {
    let nextIndex = null;
    if (e.key === 'ArrowRight') nextIndex = (index + 1) % RESULT_TABS.length;
    if (e.key === 'ArrowLeft') nextIndex = (index - 1 + RESULT_TABS.length) % RESULT_TABS.length;
    if (e.key === 'Home') nextIndex = 0;
    if (e.key === 'End') nextIndex = RESULT_TABS.length - 1;
    if (nextIndex === null) return;
    e.preventDefault();
    handleSelectTab(RESULT_TABS[nextIndex].id);
    tabRefs.current[nextIndex]?.focus();
  };

  const toolItems = useMemo(() => {
    const list = Array.isArray(submission?.results) ? submission.results : [];
    return list
      .map((result, index) => ({
        result,
        index,
        state: normalizeToolState(result),
        flags: detectFlagsInResult(result),
      }))
      .sort((a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state) || a.index - b.index);
  }, [submission]);

  const stateCounts = useMemo(() => {
    const counts = { found: 0, nothing: 0, error: 0, timeout: 0, skipped: 0 };
    for (const item of toolItems) {
      counts[item.state] += 1;
    }
    return counts;
  }, [toolItems]);

  const filteredTools = useMemo(
    () => (stateFilter === 'all' ? toolItems : toolItems.filter((item) => item.state === stateFilter)),
    [toolItems, stateFilter],
  );

  const detectedFlags = useMemo(() => {
    const set = new Set();
    for (const item of toolItems) {
      item.flags.forEach((f) => set.add(f));
    }
    return Array.from(set);
  }, [toolItems]);

  const bitPlanesResult = useMemo(
    () => submission?.results?.find((r) => r.tool === 'bitplanes') || null,
    [submission],
  );

  const filesCount = useMemo(() => {
    let count = 1; // report.json
    const results = Array.isArray(submission?.results) ? submission.results : [];
    for (const r of results) {
      if (Array.isArray(r?.files)) count += r.files.length;
    }
    return count;
  }, [submission]);

  const isPending =
    !demoMode &&
    fetchState === 'loaded' &&
    (submission?.status === 'queued' || submission?.status === 'running');

  const overallVerdict = useMemo(() => {
    if (isPending) return { id: 'running', label: 'Running', stamp: 'ink-stamp ink-stamp--skipped' };
    if (stateCounts.found > 0 || detectedFlags.length > 0) {
      return { id: 'found', label: 'Flag found', stamp: 'ink-stamp ink-stamp--found' };
    }
    if (submission?.status === 'expired') {
      return { id: 'expired', label: 'Expired', stamp: 'ink-stamp ink-stamp--skipped' };
    }
    if (submission?.status === 'failed' || (toolItems.length > 0 && stateCounts.error === toolItems.length)) {
      return { id: 'error', label: 'Error', stamp: 'ink-stamp ink-stamp--error' };
    }
    if (toolItems.length > 0 && stateCounts.timeout > 0 && stateCounts.nothing === 0) {
      return { id: 'timeout', label: 'Timeout', stamp: 'ink-stamp ink-stamp--timeout' };
    }
    if (toolItems.length > 0 && stateCounts.skipped === toolItems.length) {
      return { id: 'skipped', label: 'Skipped', stamp: 'ink-stamp ink-stamp--skipped' };
    }
    return { id: 'nothing', label: 'Nothing found', stamp: 'ink-stamp ink-stamp--nothing' };
  }, [isPending, stateCounts, detectedFlags.length, submission?.status, toolItems.length]);

  const copyText = async (text, setter) => {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setter(true);
      window.setTimeout(() => setter(false), 1800);
    } catch {
      // Clipboard API may be unavailable in restricted contexts.
    }
  };

  const handleCopyShareLink = () => {
    const url = window.location.href;
    copyText(url, setCopiedShare);
  };

  const handleDownloadReport = () => {
    downloadJsonReport(submission, id);
  };

  const displayName = submission?.filename || id || 'submission';
  const formatLabel = submission?.format_label || (submission?.mime ? submission.mime.replace('image/', '').toUpperCase() : '');
  const dimsLabel =
    submission?.width && submission?.height ? `${submission.width} × ${submission.height}` : '';
  const sizeLabel = submission?.size ? formatBytes(submission.size) : '';
  const expiryLabel = formatExpiry(submission?.expires_at);
  const sha256 = submission?.sha256 || '';
  const primaryFlag = detectedFlags[0] || '';

  // Distribute filtered tools into 2 balanced columns on desktop.
  const leftColTools = filteredTools.filter((_, i) => i % 2 === 0);
  const rightColTools = filteredTools.filter((_, i) => i % 2 === 1);

  const renderToolsContent = () => {
    if (!demoMode && fetchState === 'loading') {
      return (
        <div className="res-surface flex flex-col items-center justify-center gap-3 rounded-[12px] bg-paper-raised p-10 text-center">
          <Loader2 className="h-6 w-6 animate-spin text-crimson" aria-hidden="true" />
          <p className="text-sm font-semibold text-ink">Loading analyzer results…</p>
          <p className="text-xs text-ink-muted">
            Fetching <span className="font-mono">{id}</span> from the API.
          </p>
        </div>
      );
    }

    if (!demoMode && (fetchState === 'not_found' || fetchState === 'error')) {
      return (
        <div
          role="alert"
          className="res-surface space-y-4 rounded-[12px] border border-crimson/35 bg-paper-raised p-6"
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
            <button
              type="button"
              onClick={() => setReloadNonce((n) => n + 1)}
              className="btn btn-primary btn-sm"
            >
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
        <div className="res-surface space-y-3 rounded-[12px] bg-paper-raised p-6">
          <div className="flex items-center gap-2 text-ink">
            <Clock className="h-5 w-5 text-gold" aria-hidden="true" />
            <h2 className="font-sans text-base font-semibold">Submission expired</h2>
          </div>
          <p className="text-sm text-ink-muted">
            Results for <code className="font-mono text-ink">{id}</code> have been deleted after the
            24-hour retention window. Upload the file again to re-run analysis.
          </p>
          <div className="flex flex-wrap gap-2">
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

    if (toolItems.length === 0) {
      return (
        <div className="res-surface space-y-2 rounded-[12px] bg-paper-raised p-8 text-center">
          <h2 className="font-sans text-base font-semibold text-ink">
            {isPending ? 'Waiting for analyzers to finish…' : 'No analyzer results yet'}
          </h2>
          <p className="mx-auto max-w-md text-sm text-ink-muted">
            {isPending
              ? `Polling every ${POLL_INTERVAL_MS / 1000}s. Tool cards will appear here as each analyzer completes.`
              : `No tool results were returned for submission ${id}.`}
          </p>
        </div>
      );
    }

    return (
      <div className="space-y-4">
        {/* State filter bar when multiple tools are present */}
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter tools by status">
          <button
            type="button"
            onClick={() => setStateFilter('all')}
            aria-pressed={stateFilter === 'all'}
            className={`inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors ${
              stateFilter === 'all'
                ? 'bg-ink text-paper'
                : 'bg-paper-raised text-ink-muted hover:bg-paper-high hover:text-ink'
            }`}
          >
            All
            <span className="font-mono tabular-nums opacity-80">{toolItems.length}</span>
          </button>
          {['found', 'nothing', 'timeout', 'error', 'skipped'].map((st) => {
            const count = stateCounts[st];
            if (count === 0) return null;
            const active = stateFilter === st;
            return (
              <button
                key={st}
                type="button"
                onClick={() => setStateFilter(active ? 'all' : st)}
                aria-pressed={active}
                className={`inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-crimson text-paper'
                    : 'bg-paper-raised text-ink-muted hover:bg-paper-high hover:text-ink'
                }`}
              >
                {TOOL_STATE_META[st].label}
                <span className="font-mono tabular-nums opacity-80">{count}</span>
              </button>
            );
          })}
        </div>

        {/* Single column on mobile (390px), balanced 2-column grid on desktop (1440px) */}
        <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-2">
          <div className="grid min-w-0 gap-4">
            {leftColTools.map(({ result, state }) => (
              <ToolCard
                key={result.tool}
                result={result}
                state={state}
                onOpenBitPlanes={() => handleSelectTab('bit-planes')}
                onOpenHex={() => handleSelectTab('hex')}
                onOpenFiles={() => handleSelectTab('files')}
              />
            ))}
          </div>
          {rightColTools.length > 0 && (
            <div className="grid min-w-0 gap-4">
              {rightColTools.map(({ result, state }) => (
                <ToolCard
                  key={result.tool}
                  result={result}
                  state={state}
                  onOpenBitPlanes={() => handleSelectTab('bit-planes')}
                  onOpenHex={() => handleSelectTab('hex')}
                  onOpenFiles={() => handleSelectTab('files')}
                />
              ))}
            </div>
          )}
        </div>
      </div>
    );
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

    if (fetchState === 'loading') {
      return (
        <div className="res-surface flex flex-col items-center justify-center gap-3 rounded-[12px] bg-paper-raised p-10 text-center">
          <Loader2 className="h-6 w-6 animate-spin text-crimson" aria-hidden="true" />
          <p className="text-sm font-semibold text-ink">Loading bit planes…</p>
        </div>
      );
    }

    if (!bitPlanesResult) {
      return (
        <div className="res-surface space-y-2 rounded-[12px] bg-paper-raised p-6">
          <h2 className="font-sans text-base font-semibold text-ink">No bit-plane output</h2>
          <p className="text-sm text-ink-muted">
            This submission does not include a <code className="font-mono text-ink">bitplanes</code>{' '}
            result yet.
          </p>
          <button
            type="button"
            onClick={() => handleSetDemoMode(true)}
            className="btn btn-outline btn-sm mt-2"
          >
            <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
            Preview in Demo Mode
          </button>
        </div>
      );
    }

    if (bitPlanesResult.status !== 'ok') {
      return (
        <div
          role="alert"
          className="res-surface space-y-2 rounded-[12px] border border-crimson/35 bg-paper-raised p-6"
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

  return (
    <MotionConfig reducedMotion="user">
      <section className="space-y-6 pb-8">
        {/* Summary Header */}
        <header className="grid grid-cols-1 items-start gap-4 md:grid-cols-[auto_minmax(0,1fr)_auto] md:items-center md:gap-5">
          {/* File thumbnail / placeholder */}
          <div
            className="res-surface grid h-16 w-16 shrink-0 place-items-center overflow-hidden rounded-[12px] border border-line bg-paper-raised text-crimson md:h-[96px] md:w-[96px]"
            aria-hidden="true"
          >
            <FileImage className="h-7 w-7 md:h-9 md:w-9" />
          </div>

          {/* File identity & metadata pills */}
          <div className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="truncate font-sans text-[28px] font-[650] leading-[1.1] tracking-[-0.03em] text-ink sm:text-[38px]">
                {displayName}
              </h1>
              {demoMode && (
                <span className="inline-flex items-center gap-1 rounded-full bg-blossom px-2.5 py-0.5 text-xs font-semibold text-crimson">
                  Demo
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {formatLabel && (
                <span className="res-surface inline-flex h-[30px] items-center rounded-full bg-paper-raised px-3 text-[13px] text-ink">
                  {formatLabel}
                </span>
              )}
              {dimsLabel && (
                <span className="res-surface inline-flex h-[30px] items-center rounded-full bg-paper-raised px-3 text-[13px] tabular-nums text-ink">
                  {dimsLabel}
                </span>
              )}
              {sizeLabel && (
                <span className="res-surface inline-flex h-[30px] items-center rounded-full bg-paper-raised px-3 text-[13px] tabular-nums text-ink">
                  {sizeLabel}
                </span>
              )}
              {sha256 && (
                <span className="res-surface inline-flex h-[30px] items-center gap-2 rounded-full bg-paper-raised px-3 text-[13px]">
                  <span className="text-ink-muted">SHA-256</span>
                  <code className="font-mono text-[12px] text-ink">{truncateHash(sha256)}</code>
                  <button
                    type="button"
                    onClick={() => copyText(sha256, setCopiedSha)}
                    aria-label="Copy SHA-256 hash"
                    title={copiedSha ? 'Copied SHA-256' : 'Copy full SHA-256'}
                    className="grid cursor-pointer place-items-center rounded text-ink-muted transition-colors hover:text-crimson"
                  >
                    {copiedSha ? (
                      <Check className="h-3.5 w-3.5 text-green" aria-hidden="true" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                  </button>
                </span>
              )}
              {expiryLabel && (
                <span className="res-surface inline-flex h-[30px] items-center gap-1.5 rounded-full bg-paper-raised px-3 text-[13px] tabular-nums text-ink">
                  <Clock className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
                  {expiryLabel}
                </span>
              )}
              {!sha256 && !formatLabel && (
                <span className="res-surface inline-flex h-[30px] items-center gap-2 rounded-full bg-paper-raised px-3 text-[13px]">
                  <span className="text-ink-muted">ID</span>
                  <code className="font-mono text-[12px] text-ink">{id}</code>
                </span>
              )}
            </div>
          </div>

          {/* Header actions */}
          <div className="flex flex-wrap items-center gap-2 self-start">
            <button
              type="button"
              onClick={handleCopyShareLink}
              className="btn btn-outline btn-sm"
              aria-label="Copy share link to this result"
            >
              {copiedShare ? (
                <>
                  <Check className="h-3.5 w-3.5 text-green" aria-hidden="true" />
                  <span>Link copied</span>
                </>
              ) : (
                <>
                  <Share2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Copy share link</span>
                </>
              )}
            </button>
            <Link to={ROUTES.UPLOAD} className="btn btn-outline btn-sm">
              <Upload className="h-3.5 w-3.5" aria-hidden="true" />
              <span>New image</span>
            </Link>
            <button
              type="button"
              onClick={handleDownloadReport}
              disabled={!submission}
              className="btn btn-secondary btn-sm"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Report (JSON)</span>
            </button>
          </div>
        </header>

        {/* Transient retry banner */}
        {!demoMode && transientNotice && (
          <div
            role="status"
            aria-live="polite"
            className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-gold/50 bg-paper-raised px-4 py-3 text-xs text-ink"
          >
            <div className="flex items-center gap-2">
              <Loader2 className="h-4 w-4 shrink-0 animate-spin text-gold" aria-hidden="true" />
              <span>{transientNotice}</span>
            </div>
            <button
              type="button"
              onClick={() => setReloadNonce((n) => n + 1)}
              className="btn btn-outline btn-sm h-7 px-2.5"
            >
              <RefreshCw className="h-3 w-3" aria-hidden="true" />
              Retry now
            </button>
          </div>
        )}

        {/* Live progress banner while queued / running */}
        {isPending && (
          <div
            role="status"
            aria-live="polite"
            className="res-surface space-y-2 rounded-[12px] bg-paper-raised p-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-ink">
                {submission?.status === 'queued'
                  ? 'Queued — waiting for worker…'
                  : 'Analysis in progress — updating automatically'}
              </span>
              <span className="font-mono tabular-nums text-ink-muted">
                {submission?.completed_tools ?? 0}/{submission?.total_tools ?? 0} tools ·{' '}
                {submission?.progress ?? 0}%
              </span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-paper-high">
              <div
                className="h-full rounded-full bg-crimson transition-all duration-300"
                style={{ width: `${Math.max(4, submission?.progress ?? 0)}%` }}
              />
            </div>
          </div>
        )}

        {/* Overall Verdict / Captured Banner */}
        {(submission || demoMode) && (
          <div className="res-surface grid grid-cols-1 items-center gap-5 rounded-[16px] bg-paper-raised p-5 sm:p-6 md:grid-cols-[auto_minmax(0,1fr)_minmax(0,0.75fr)] md:gap-6">
            {/* Ceremonial circular seal on desktop */}
            <div className="hidden md:grid">
              <div className="captured-seal" aria-hidden="true">
                <div>
                  {primaryFlag
                    ? 'Captured'
                    : overallVerdict.id === 'nothing'
                      ? 'Clean'
                      : overallVerdict.label}
                  <small className="mt-1 block font-mono text-[10.5px] font-semibold normal-case tracking-[0.02em]">
                    {stateCounts.found} of {toolItems.length} tools
                  </small>
                </div>
              </div>
            </div>

            <div className="min-w-0 space-y-2.5">
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className="font-sans text-[22px] font-[650] tracking-[-0.02em] text-ink">
                  {overallVerdict.label}
                </h2>
                <span className={`${overallVerdict.stamp} md:hidden`}>
                  {primaryFlag ? 'Captured' : overallVerdict.label}
                </span>
              </div>

              {primaryFlag ? (
                <div className="flex min-w-0 items-center gap-3 rounded-[10px] bg-paper-high py-2.5 pr-2.5 pl-4">
                  <span className="truncate font-mono text-[clamp(14px,1.5vw,20px)] font-semibold text-crimson">
                    {primaryFlag}
                  </span>
                  <button
                    type="button"
                    onClick={() => copyText(primaryFlag, setCopiedPrimaryFlag)}
                    aria-label={`Copy flag ${primaryFlag}`}
                    className="btn btn-primary btn-sm ml-auto shrink-0"
                  >
                    {copiedPrimaryFlag ? (
                      <>
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        Copy
                      </>
                    )}
                  </button>
                </div>
              ) : (
                <p className="text-sm text-ink-muted">
                  {stateCounts.found > 0
                    ? `${stateCounts.found} of ${toolItems.length} tools reported findings. Review the cards below for details.`
                    : toolItems.length === 0
                      ? 'No analyzer results have been recorded yet.'
                      : `Finished ${toolItems.length} ${toolItems.length === 1 ? 'tool' : 'tools'}: ${stateCounts.nothing} clean, ${stateCounts.timeout} timed out, ${stateCounts.error} errors, ${stateCounts.skipped} skipped.`}
                </p>
              )}

              {primaryFlag && (
                <p className="text-[13.5px] text-ink-muted">
                  Found across <strong className="font-semibold text-ink">{stateCounts.found}</strong>{' '}
                  of {toolItems.length} analyzers.
                  {detectedFlags.length > 1 ? ` ${detectedFlags.length} unique flags detected.` : ''}
                </p>
              )}
            </div>

            {/* Secondary quick lead panel */}
            <div className="flex flex-col gap-2.5 rounded-[10px] bg-paper-high p-4">
              <p className="text-[14px] font-semibold text-ink">
                {bitPlanesResult ? 'Inspect bit planes visually' : 'Share or export results'}
              </p>
              <p className="text-[13px] leading-[1.45] text-ink-muted">
                {bitPlanesResult
                  ? 'Automated tools can miss text rendered into pixels. Check every RGB/A plane directly.'
                  : 'Copy the share link for teammates or export the raw JSON report for offline analysis.'}
              </p>
              <div className="flex flex-wrap items-center gap-3 pt-0.5">
                {bitPlanesResult ? (
                  <button
                    type="button"
                    onClick={() => handleSelectTab('bit-planes')}
                    className="inline-flex cursor-pointer items-center gap-1 text-[13.5px] font-semibold text-crimson hover:text-maroon"
                  >
                    Open bit planes
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={handleCopyShareLink}
                    className="inline-flex cursor-pointer items-center gap-1 text-[13.5px] font-semibold text-crimson hover:text-maroon"
                  >
                    {copiedShare ? 'Link copied' : 'Copy share link'}
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        {/* Sliding-panel Tabs */}
        <div className="flex flex-wrap items-center gap-3 pt-1">
          <div
            role="tablist"
            aria-label="Analysis result views"
            className="res-surface res-tabs-strip relative inline-flex max-w-full gap-0.5 overflow-x-auto rounded-[12px] bg-paper-raised p-1"
          >
            {RESULT_TABS.map((tab, index) => {
              const Icon = tab.icon;
              const isSelected = activeTab === tab.id;
              const count =
                tab.id === 'tools'
                  ? toolItems.length || null
                  : tab.id === 'bit-planes'
                    ? bitPlanesResult || demoMode
                      ? 32
                      : null
                    : tab.id === 'files'
                      ? submission
                        ? filesCount
                        : null
                      : null;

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
                  className={`relative z-10 inline-flex h-[38px] cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-[9px] px-3.5 text-[14px] font-[550] transition-colors focus-visible:outline-2 focus-visible:outline-crimson sm:px-4 ${
                    isSelected ? 'text-ink' : 'text-ink-muted hover:text-ink'
                  }`}
                >
                  {isSelected && (
                    <Motion.span
                      layoutId="result-tab-indicator"
                      transition={{ duration: 0.32, ease: [0.16, 1, 0.3, 1] }}
                      className="res-surface absolute inset-0 -z-10 rounded-[9px] bg-paper-high shadow-[inset_0_-2px_0_var(--crimson)]"
                      aria-hidden="true"
                    />
                  )}
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{tab.label}</span>
                  {count !== null && (
                    <span
                      className={`font-mono text-[12px] font-semibold tabular-nums ${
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

          <div className="ml-auto hidden items-center gap-1.5 text-[13px] text-ink-muted md:flex">
            <span>Switch views</span>
            {[1, 2, 3, 4].map((num) => (
              <kbd
                key={num}
                className="inline-grid h-[22px] min-w-[22px] place-items-center rounded-[6px] bg-paper-high px-1.5 font-mono text-[11.5px] font-medium text-ink-muted"
              >
                {num}
              </kbd>
            ))}
          </div>
        </div>

        {/* Active Tab Panel with Motion transition */}
        <AnimatePresence mode="wait" initial={false}>
          <Motion.div
            key={activeTab}
            id={`result-panel-${activeTab}`}
            role="tabpanel"
            aria-labelledby={`result-tab-${activeTab}`}
            initial={{ opacity: 0, x: 14 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: -10 }}
            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
          >
            {activeTab === 'tools' && renderToolsContent()}
            {activeTab === 'bit-planes' && renderBitPlanesContent()}
            {activeTab === 'hex' && <HexPanel demoMode={demoMode} />}
            {activeTab === 'files' && (
              <FilesPanel
                submission={submission}
                submissionId={id}
                demoMode={demoMode}
                onDownloadReport={handleDownloadReport}
              />
            )}
          </Motion.div>
        </AnimatePresence>
      </section>
    </MotionConfig>
  );
}
