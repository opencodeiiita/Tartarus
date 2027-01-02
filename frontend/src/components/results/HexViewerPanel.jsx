import { Binary, ArrowRight } from 'lucide-react';
import { extractHexHighlights } from './resultHelpers';

/**
 * Modular Hex tab panel displaying structural byte offsets surfaced by analyzers
 * and providing a clean extension slot for the full interactive Hex viewer module.
 */
export default function HexViewerPanel({ normalizedTools, onNavigateTab }) {
  const offsets = extractHexHighlights(normalizedTools);

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-line bg-paper-raised p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-blossom text-crimson">
              <Binary className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="space-y-1">
              <h2 className="font-sans text-lg font-semibold text-ink">Hex & structural offsets</h2>
              <p className="max-w-2xl text-sm text-ink-muted">
                Byte offsets reported across analyzers are indexed here. The dedicated interactive
                byte inspector module plugs directly into this panel.
              </p>
            </div>
          </div>
          {onNavigateTab && (
            <button
              type="button"
              onClick={() => onNavigateTab('tools')}
              className="btn btn-outline btn-sm"
            >
              <span>Back to tools</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>

        {offsets.length > 0 ? (
          <div className="mt-5 overflow-hidden rounded-xl border border-line bg-paper-high">
            <div className="border-b border-line px-4 py-2 font-mono text-xs font-semibold text-ink-muted">
              DETECTED OFFSETS ({offsets.length})
            </div>
            <ul className="divide-y divide-line font-mono text-xs">
              {offsets.map((item, idx) => (
                <li
                  key={`${item.tool}-${item.offset}-${idx}`}
                  className={`flex flex-wrap items-baseline gap-3 px-4 py-2.5 ${
                    item.hasFlag ? 'bg-blossom/45' : ''
                  }`}
                >
                  <span className="shrink-0 font-semibold text-crimson">{item.offset}</span>
                  <span className="shrink-0 rounded bg-paper-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
                    {item.tool}
                  </span>
                  <span className="min-w-0 break-all text-ink">{item.line}</span>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="mt-4 rounded-xl border border-line bg-paper-high px-4 py-3 text-sm text-ink-muted">
            No hexadecimal offsets were surfaced by the completed analyzers for this submission.
          </p>
        )}
      </div>
    </div>
  );
}
