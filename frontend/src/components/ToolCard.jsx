import { useId, useState } from 'react';
import {
  Binary,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  Flag,
  Layers,
} from 'lucide-react';
import { AnimatePresence, motion as Motion, useReducedMotion } from 'motion/react';
import StatusStamp from './results/StatusStamp';
import {
  buildArtifactDownloadUrl,
  formatToolOutput,
  getToolDisplayMeta,
  normalizeToolResults,
  splitLineFlagSegments,
} from './results/resultHelpers';

async function copyText(value) {
  if (!value) return false;
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    return false;
  }
}

/**
 * Displays a single analyzer tool card with an ink-stamp status badge,
 * concise summary, flag highlights, and expandable line-numbered monospace output.
 */
export default function ToolCard({
  result,
  submissionId,
  demoMode = false,
  index = 0,
  forceExpanded = null,
  onNavigateTab,
}) {
  const shouldReduceMotion = useReducedMotion();
  const outputRegionId = useId();

  const item = result?.stampStatus
    ? result
    : normalizeToolResults([result])[0] || {
        tool: 'unknown',
        summary: '',
        stampStatus: 'error',
        display: getToolDisplayMeta('unknown'),
        outputInfo: formatToolOutput(result),
        files: [],
        durationLabel: null,
      };

  const { stampStatus, display, outputInfo, files, durationLabel, summary } = item;
  const hasOutput = outputInfo.lineCount > 0;
  const hasFlags = outputInfo.detectedFlags.length > 0;
  const hasHexOffset = /\b0x[0-9a-fA-F]{1,8}\b/.test(outputInfo.text);
  const defaultOpen = stampStatus === 'found' && hasFlags && !outputInfo.isLong;

  const [localExpanded, setLocalExpanded] = useState(defaultOpen);
  const [prevForceExpanded, setPrevForceExpanded] = useState(forceExpanded);
  if (forceExpanded !== prevForceExpanded) {
    setPrevForceExpanded(forceExpanded);
    if (typeof forceExpanded === 'boolean') {
      setLocalExpanded(forceExpanded);
    }
  }
  const isExpanded = localExpanded;

  const [copiedKey, setCopiedKey] = useState(null);

  const handleCopy = async (key, text) => {
    const ok = await copyText(text);
    if (!ok) return;
    setCopiedKey(key);
    window.setTimeout(() => {
      setCopiedKey((current) => (current === key ? null : current));
    }, 1800);
  };

  return (
    <Motion.article
      layout={!shouldReduceMotion}
      initial={shouldReduceMotion ? false : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        duration: shouldReduceMotion ? 0 : 0.24,
        delay: shouldReduceMotion ? 0 : Math.min(index * 0.03, 0.25),
        ease: [0.16, 1, 0.3, 1],
      }}
      className={`tartarus-tool-card${stampStatus === 'found' ? ' is-found' : ''}${
        stampStatus === 'running' || stampStatus === 'queued' ? ' is-running' : ''
      }`}
    >
      {/* Header: Tool Display Name + Raw Identifier + Stamp Badge */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-sans text-[15.5px] font-[640] leading-snug tracking-[-0.01em] text-ink">
            {display.title}
          </h3>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
            <code className="font-mono text-xs text-ink-muted">{display.command}</code>
            {display.command !== display.rawTool && (
              <span className="font-mono text-[11px] text-ink-muted/75">({display.rawTool})</span>
            )}
          </div>
        </div>
        <StatusStamp status={stampStatus} />
      </div>

      {/* Concise Summary */}
      <p className="break-words text-sm leading-relaxed text-ink-muted">
        {summary || 'No summary reported by this analyzer.'}
      </p>

      {/* Flag Quick Copy Strip */}
      {hasFlags && (
        <div className="flex flex-wrap items-center gap-2">
          {outputInfo.detectedFlags.map((flagValue) => {
            const flagKey = `flag-${flagValue}`;
            const isCopied = copiedKey === flagKey;
            return (
              <button
                key={flagValue}
                type="button"
                onClick={() => handleCopy(flagKey, flagValue)}
                className="inline-flex max-w-full cursor-pointer items-center gap-1.5 rounded-md border border-crimson/35 bg-blossom px-2.5 py-1 font-mono text-xs font-semibold text-ink transition-colors hover:border-crimson"
                title={`Copy detected flag ${flagValue}`}
              >
                <Flag className="h-3 w-3 shrink-0 text-crimson" aria-hidden="true" />
                <span className="truncate">{flagValue}</span>
                {isCopied ? (
                  <Check className="h-3.5 w-3.5 shrink-0 text-green" aria-hidden="true" />
                ) : (
                  <Copy className="h-3 w-3 shrink-0 text-ink-muted" aria-hidden="true" />
                )}
                <span className="sr-only">{isCopied ? 'Copied' : 'Copy flag'}</span>
              </button>
            );
          })}
        </div>
      )}

      {/* Expandable Monospace Output Disclosure */}
      {hasOutput && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <button
              type="button"
              aria-expanded={isExpanded}
              aria-controls={outputRegionId}
              onClick={() => setLocalExpanded((prev) => !prev)}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-line bg-paper-high px-2.5 py-1 text-xs font-medium text-ink transition-colors hover:border-ink-muted focus-visible:outline-2 focus-visible:outline-crimson"
            >
              {isExpanded ? (
                <ChevronUp className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
              )}
              <span>{isExpanded ? 'Hide output' : 'Show output'}</span>
              <span className="font-mono text-[11px] text-ink-muted">
                ({outputInfo.lineCount} {outputInfo.lineCount === 1 ? 'line' : 'lines'})
              </span>
            </button>

            {isExpanded && (
              <button
                type="button"
                onClick={() => handleCopy('output', outputInfo.text)}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium text-ink-muted transition-colors hover:bg-paper-high hover:text-ink"
              >
                {copiedKey === 'output' ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-green" aria-hidden="true" />
                    <span className="text-green">Copied output</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Copy output</span>
                  </>
                )}
              </button>
            )}
          </div>

          <AnimatePresence initial={false}>
            {isExpanded && (
              <Motion.div
                id={outputRegionId}
                initial={shouldReduceMotion ? false : { opacity: 0, height: 0 }}
                animate={{ opacity: 1, height: 'auto' }}
                exit={shouldReduceMotion ? { opacity: 0 } : { opacity: 0, height: 0 }}
                transition={{ duration: shouldReduceMotion ? 0 : 0.2, ease: [0.16, 1, 0.3, 1] }}
                className="overflow-hidden"
              >
                <div className="tartarus-code-viewer">
                  <div
                    className="tartarus-code-scroll"
                    role="region"
                    aria-label={`${display.title} raw output`}
                    tabIndex={0}
                  >
                    {outputInfo.lines.map((line, lineIdx) => {
                      const lineNumber = lineIdx + 1;
                      const isFlagLine = outputInfo.flaggedLineNumbers.has(lineNumber);
                      const segments = splitLineFlagSegments(line);
                      return (
                        <div
                          key={lineNumber}
                          className={`tartarus-code-line${isFlagLine ? ' is-flagged' : ''}`}
                        >
                          <span className="tartarus-code-lineno" aria-hidden="true">
                            {lineNumber}
                          </span>
                          <code className="text-ink">
                            {segments.map((seg, segIdx) =>
                              seg.isFlag ? (
                                <mark key={segIdx} className="tartarus-flag-mark">
                                  {seg.text}
                                </mark>
                              ) : (
                                <span key={segIdx}>{seg.text || ' '}</span>
                              ),
                            )}
                          </code>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </Motion.div>
            )}
          </AnimatePresence>
        </div>
      )}

      {/* Footer Actions + Execution Duration */}
      {(files.length > 0 ||
        item.tool === 'bitplanes' ||
        hasHexOffset ||
        durationLabel !== null) && (
        <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-1">
          {item.tool === 'bitplanes' && onNavigateTab && (
            <button
              type="button"
              onClick={() => onNavigateTab('bit-planes')}
              className="btn btn-ghost btn-sm"
            >
              <Layers className="h-3.5 w-3.5" aria-hidden="true" />
              Open all planes
            </button>
          )}

          {hasHexOffset && onNavigateTab && (
            <button
              type="button"
              onClick={() => onNavigateTab('hex')}
              className="btn btn-ghost btn-sm"
            >
              <Binary className="h-3.5 w-3.5" aria-hidden="true" />
              Show in hex
            </button>
          )}

          {files.slice(0, 2).map((filePath) => {
            const fileName = String(filePath).split('/').pop() || filePath;
            if (demoMode) {
              return (
                <button
                  key={filePath}
                  type="button"
                  onClick={() => onNavigateTab?.('files')}
                  className="btn btn-ghost btn-sm"
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  {fileName}
                </button>
              );
            }
            return (
              <a
                key={filePath}
                href={buildArtifactDownloadUrl(submissionId, filePath)}
                download={fileName}
                className="btn btn-ghost btn-sm"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                {fileName}
              </a>
            );
          })}

          {files.length > 2 && onNavigateTab && (
            <button
              type="button"
              onClick={() => onNavigateTab('files')}
              className="btn btn-ghost btn-sm"
            >
              +{files.length - 2} more
            </button>
          )}

          {durationLabel !== null && (
            <span className="ml-auto font-mono text-xs tabular-nums text-ink-muted">
              {durationLabel}
            </span>
          )}
        </div>
      )}
    </Motion.article>
  );
}
