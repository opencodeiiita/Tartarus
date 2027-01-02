import { useMemo, useState } from 'react';
import { ChevronsDownUp, ChevronsUpDown, Loader2, SearchX } from 'lucide-react';
import ToolCard from '../ToolCard';

const FILTER_ITEMS = [
  { id: 'all', label: 'All' },
  { id: 'found', label: 'Found' },
  { id: 'nothing', label: 'Nothing' },
  { id: 'timeout', label: 'Timeout' },
  { id: 'error', label: 'Error' },
  { id: 'skipped', label: 'Skipped' },
];

/**
 * Modular Tools panel displaying status filter chips, expand/collapse controls,
 * responsive tool cards grid (0 to 20+ tools), and empty/pending states.
 */
export default function ToolsPanel({
  submissionId,
  normalizedTools,
  counts,
  isPending,
  submissionStatus,
  fetchState,
  errorDetail,
  demoMode,
  onNavigateTab,
}) {
  const [statusFilter, setStatusFilter] = useState('all');
  const [expandAllOverride, setExpandAllOverride] = useState(null);

  const visibleTools = useMemo(() => {
    if (statusFilter === 'all') return normalizedTools;
    return normalizedTools.filter((item) => item.stampStatus === statusFilter);
  }, [normalizedTools, statusFilter]);

  const anyHasOutput = useMemo(
    () => normalizedTools.some((t) => t.outputInfo.lineCount > 0),
    [normalizedTools],
  );

  if (normalizedTools.length === 0) {
    return (
      <div className="rounded-2xl border border-line bg-paper-raised p-8 text-center">
        <div className="mx-auto flex max-w-md flex-col items-center gap-3">
          {isPending ? (
            <Loader2 className="h-6 w-6 animate-spin text-crimson" aria-hidden="true" />
          ) : (
            <SearchX className="h-6 w-6 text-ink-muted" aria-hidden="true" />
          )}
          <h2 className="font-sans text-lg font-semibold text-ink">
            {isPending ? 'Analyzers are running' : 'No tool results available'}
          </h2>
          <p className="text-sm text-ink-muted">
            {isPending
              ? `Analysis for ${submissionId} is currently ${submissionStatus}. Cards appear automatically as each analyzer finishes.`
              : fetchState === 'error' || fetchState === 'not_found'
                ? errorDetail || `Could not load tool results for ${submissionId}.`
                : `No tool outputs were recorded for submission ${submissionId}.`}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Status filter & bulk expand/collapse toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter tools by status">
          {FILTER_ITEMS.map((filter) => {
            const count =
              filter.id === 'all' ? normalizedTools.length : counts[filter.id] || 0;
            if (filter.id !== 'all' && count === 0) return null;
            const active = statusFilter === filter.id;
            return (
              <button
                key={filter.id}
                type="button"
                aria-pressed={active}
                onClick={() => setStatusFilter(filter.id)}
                className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'border-crimson bg-crimson text-paper'
                    : 'border-line bg-paper-raised text-ink-muted hover:border-ink-muted hover:text-ink'
                }`}
              >
                <span>{filter.label}</span>
                <span
                  className={`font-mono text-[11px] ${
                    active ? 'text-paper/85' : 'text-ink-muted'
                  }`}
                >
                  {count}
                </span>
              </button>
            );
          })}
        </div>

        {anyHasOutput && (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setExpandAllOverride((prev) => (prev === true ? false : true))}
              className="btn btn-ghost btn-sm"
            >
              {expandAllOverride === true ? (
                <>
                  <ChevronsDownUp className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Collapse all</span>
                </>
              ) : (
                <>
                  <ChevronsUpDown className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Expand all</span>
                </>
              )}
            </button>
          </div>
        )}
      </div>

      {/* Tool Cards Responsive 2-Column Grid */}
      {visibleTools.length === 0 ? (
        <div className="rounded-xl border border-line bg-paper-raised p-6 text-center text-sm text-ink-muted">
          No tools matched the <strong className="text-ink">{statusFilter}</strong> filter.{' '}
          <button
            type="button"
            onClick={() => setStatusFilter('all')}
            className="cursor-pointer font-semibold text-crimson underline underline-offset-2"
          >
            Show all tools
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-2">
          {visibleTools.map((toolResult, idx) => (
            <ToolCard
              key={toolResult.id}
              result={toolResult}
              submissionId={submissionId}
              demoMode={demoMode}
              index={idx}
              forceExpanded={expandAllOverride}
              onNavigateTab={onNavigateTab}
            />
          ))}
        </div>
      )}
    </div>
  );
}
