import { useId, useMemo, useState } from 'react';
import { AnimatePresence, motion as Motion } from 'motion/react';
import {
  AlertTriangle,
  Binary,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  Copy,
  Download,
  Flag,
  Layers,
  Minus,
} from 'lucide-react';
import {
  TOOL_STATE_META,
  detectFlagsInResult,
  formatDuration,
  formatToolOutputText,
  getToolDisplayInfo,
  splitLineByFlags,
} from './resultHelpers';
import './resultDesign.css';

const DEFAULT_VISIBLE_LINES = 40;
const LINE_BATCH_SIZE = 200;

function StampIcon({ state }) {
  const cls = 'h-3 w-3 shrink-0';
  if (state === 'found' || state === 'nothing') {
    return <Check className={cls} strokeWidth={2.6} aria-hidden="true" />;
  }
  if (state === 'timeout') {
    return <Clock className={cls} strokeWidth={2.4} aria-hidden="true" />;
  }
  if (state === 'error') {
    return <AlertTriangle className={cls} strokeWidth={2.4} aria-hidden="true" />;
  }
  return <Minus className={cls} strokeWidth={2.6} aria-hidden="true" />;
}

export default function ToolCard({
  result,
  state,
  onOpenBitPlanes,
  onOpenHex,
  onOpenFiles,
  defaultExpanded = false,
}) {
  const outputPanelId = useId();
  const [expanded, setExpanded] = useState(defaultExpanded);
  const [visibleLimit, setVisibleLimit] = useState(DEFAULT_VISIBLE_LINES);
  const [copiedOutput, setCopiedOutput] = useState(false);
  const [copiedFlag, setCopiedFlag] = useState(false);

  const meta = TOOL_STATE_META[state] || TOOL_STATE_META.nothing;
  const { title, command } = getToolDisplayInfo(result?.tool);
  const durationLabel = formatDuration(result?.duration_ms);

  const outputText = useMemo(() => formatToolOutputText(result), [result]);
  const lines = useMemo(() => (outputText ? outputText.split('\n') : []), [outputText]);
  const flags = useMemo(() => detectFlagsInResult(result), [result]);

  const extraHighlights = useMemo(() => {
    const out = result?.output;
    if (!out || typeof out !== 'object') return [];
    return Array.isArray(out.highlights)
      ? out.highlights.filter((item) => typeof item === 'string' && item.trim())
      : [];
  }, [result]);

  const hasOutput = lines.length > 0;
  const hasMoreLines = lines.length > visibleLimit;
  const remainingLines = Math.max(0, lines.length - visibleLimit);
  const visibleLines = useMemo(
    () => (hasMoreLines ? lines.slice(0, visibleLimit) : lines),
    [hasMoreLines, visibleLimit, lines],
  );

  // Preview snippet shown inside collapsed "found" cards, matching the design.
  const previewLines = useMemo(() => {
    if (!hasOutput || expanded || state !== 'found') return [];
    return lines.slice(0, 4);
  }, [hasOutput, expanded, state, lines]);

  const handleCopyOutput = async () => {
    if (!outputText) return;
    try {
      await navigator.clipboard.writeText(outputText);
      setCopiedOutput(true);
      window.setTimeout(() => setCopiedOutput(false), 1800);
    } catch {
      // Clipboard API may be blocked in non-secure contexts.
    }
  };

  const handleCopyFlag = async () => {
    if (flags.length === 0) return;
    try {
      await navigator.clipboard.writeText(flags[0]);
      setCopiedFlag(true);
      window.setTimeout(() => setCopiedFlag(false), 1800);
    } catch {
      // Clipboard API may be blocked in non-secure contexts.
    }
  };

  const fileCount = Array.isArray(result?.files) ? result.files.length : 0;
  const firstFileName = fileCount > 0 ? String(result.files[0]).split('/').pop() : '';

  const renderMonospaceLines = (lineList, keyPrefix) => {
    const digits = Math.max(2, String(lines.length).length);
    return (
      <div className="tool-output-scroll overflow-x-auto rounded-[6px] bg-paper-high py-2.5 font-mono text-[12.5px] leading-[1.6] text-ink">
        <table className="w-full border-collapse">
          <tbody>
            {lineList.map((line, idx) => {
              const parts = splitLineByFlags(line, extraHighlights);
              const lineHasFlag = parts.some((p) => p.isFlag);
              return (
                <tr
                  key={`${keyPrefix}-${idx}`}
                  className={lineHasFlag ? 'bg-blossom/25' : undefined}
                >
                  <td
                    aria-hidden="true"
                    className="w-px select-none pr-3 pl-3 text-right align-top font-mono text-[11px] tabular-nums text-ink-muted/80"
                    style={{ minWidth: `${digits + 2}ch` }}
                  >
                    {idx + 1}
                  </td>
                  <td className="pr-3 align-top whitespace-pre">
                    {parts.map((part, pIdx) =>
                      part.isFlag ? (
                        <mark key={pIdx} className="flag-mark">
                          {part.text}
                        </mark>
                      ) : (
                        <span key={pIdx}>{part.text}</span>
                      ),
                    )}
                    {line === '' ? ' ' : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    );
  };

  return (
    <Motion.article
      layout="position"
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.28, ease: [0.16, 1, 0.3, 1] }}
      className={`res-surface relative flex min-w-0 flex-col gap-3 overflow-hidden rounded-[10px] p-4 sm:p-5 ${
        state === 'found' ? 'tool-card-found' : 'bg-paper-raised'
      }`}
    >
      {/* Header: tool name + command + ink-stamp status badge */}
      <div className="flex items-start gap-3">
        <div className="grid min-w-0 flex-1 gap-0.5">
          <h3 className="truncate font-sans text-[16px] font-[620] leading-[1.3] tracking-[-0.01em] text-ink">
            {title}
          </h3>
          <code className="truncate font-mono text-[12.5px] text-ink-muted">{command}</code>
        </div>
        <span
          className={meta.stampClass}
          aria-label={`Status: ${meta.label}`}
          title={meta.description}
        >
          <StampIcon state={state} />
          {meta.label}
        </span>
      </div>

      {/* Summary */}
      {result?.summary && (
        <p className="text-[14.5px] leading-[1.55] text-ink-muted">{result.summary}</p>
      )}

      {/* Detected flag chips */}
      {flags.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          {flags.slice(0, 3).map((flag) => (
            <span
              key={flag}
              className="inline-flex max-w-full items-center gap-1.5 rounded-[6px] bg-blossom px-2.5 py-1 font-mono text-[12.5px] font-semibold text-crimson"
            >
              <Flag className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span className="truncate">{flag}</span>
            </span>
          ))}
        </div>
      )}

      {/* Compact preview for collapsed "found" cards */}
      {previewLines.length > 0 && (
        <div className="min-w-0">{renderMonospaceLines(previewLines, 'preview')}</div>
      )}

      {/* Expandable full monospace output with line numbers */}
      <AnimatePresence initial={false}>
        {hasOutput && expanded && (
          <Motion.div
            id={outputPanelId}
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
            className="overflow-hidden"
          >
            <div className="space-y-2 pt-0.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-muted">
                <span className="font-mono tabular-nums">
                  {lines.length} {lines.length === 1 ? 'line' : 'lines'}
                  {flags.length > 0
                    ? ` · ${flags.length} ${flags.length === 1 ? 'flag' : 'flags'} highlighted`
                    : ''}
                </span>
                <button
                  type="button"
                  onClick={handleCopyOutput}
                  className="btn btn-ghost btn-sm h-7 gap-1.5 px-2.5 text-xs"
                  aria-label={`Copy full output from ${title}`}
                >
                  {copiedOutput ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-green" aria-hidden="true" />
                      <span className="text-green">Copied</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Copy output</span>
                    </>
                  )}
                </button>
              </div>

              <div className="max-h-[420px] overflow-y-auto rounded-[6px]">
                {renderMonospaceLines(visibleLines, 'full')}
              </div>

              {(hasMoreLines || visibleLimit > DEFAULT_VISIBLE_LINES) && (
                <div className="flex flex-wrap items-center gap-2">
                  {hasMoreLines && (
                    <button
                      type="button"
                      onClick={() => setVisibleLimit((prev) => prev + LINE_BATCH_SIZE)}
                      className="btn btn-ghost btn-sm h-7 px-2.5 text-xs text-crimson hover:bg-blossom"
                    >
                      Show {Math.min(LINE_BATCH_SIZE, remainingLines)} more lines ({remainingLines}{' '}
                      left)
                    </button>
                  )}
                  {visibleLimit > DEFAULT_VISIBLE_LINES && (
                    <button
                      type="button"
                      onClick={() => setVisibleLimit(DEFAULT_VISIBLE_LINES)}
                      className="btn btn-ghost btn-sm h-7 px-2.5 text-xs text-ink-muted hover:text-ink"
                    >
                      Collapse to first {DEFAULT_VISIBLE_LINES}
                    </button>
                  )}
                </div>
              )}
            </div>
          </Motion.div>
        )}
      </AnimatePresence>

      {/* Footer actions + duration */}
      <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-1">
        {hasOutput && (
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            aria-expanded={expanded}
            aria-controls={outputPanelId}
            className="btn btn-ghost btn-sm h-8 gap-1.5 px-2.5 text-xs text-ink-muted hover:text-ink"
          >
            {expanded ? (
              <>
                <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Hide output</span>
              </>
            ) : (
              <>
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{state === 'found' && lines.length > 4 ? `Show all (${lines.length} lines)` : 'Output'}</span>
              </>
            )}
          </button>
        )}

        {flags.length > 0 && (
          <button
            type="button"
            onClick={handleCopyFlag}
            className="btn btn-ghost btn-sm h-8 gap-1.5 px-2.5 text-xs text-ink-muted hover:text-ink"
            aria-label={`Copy detected flag ${flags[0]}`}
          >
            {copiedFlag ? (
              <>
                <Check className="h-3.5 w-3.5 text-green" aria-hidden="true" />
                <span className="text-green">Copied</span>
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy flag</span>
              </>
            )}
          </button>
        )}

        {result?.tool === 'bitplanes' && onOpenBitPlanes && (
          <button
            type="button"
            onClick={onOpenBitPlanes}
            className="btn btn-ghost btn-sm h-8 gap-1.5 px-2.5 text-xs text-ink-muted hover:text-ink"
          >
            <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Open all planes</span>
          </button>
        )}

        {result?.tool === 'binwalk' && onOpenHex && (
          <button
            type="button"
            onClick={onOpenHex}
            className="btn btn-ghost btn-sm h-8 gap-1.5 px-2.5 text-xs text-ink-muted hover:text-ink"
          >
            <Binary className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Show in hex</span>
          </button>
        )}

        {fileCount > 0 && onOpenFiles && (
          <button
            type="button"
            onClick={onOpenFiles}
            className="btn btn-ghost btn-sm h-8 gap-1.5 px-2.5 text-xs text-ink-muted hover:text-ink"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="max-w-[120px] truncate">{firstFileName || `${fileCount} files`}</span>
          </button>
        )}

        {durationLabel && (
          <span className="ml-auto font-mono text-[12.5px] tabular-nums text-ink-muted">
            {durationLabel}
          </span>
        )}
      </div>
    </Motion.article>
  );
}
