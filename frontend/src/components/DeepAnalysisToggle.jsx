import { useEffect, useId, useRef, useState } from 'react';
import { Info } from 'lucide-react';

export default function DeepAnalysisToggle({ checked, onChange, disabled }) {
  const [pinned, setPinned] = useState(false);
  const [hovered, setHovered] = useState(false);
  const [focusedVisible, setFocusedVisible] = useState(false);
  const containerRef = useRef(null);
  const labelId = useId();
  const tooltipId = useId();

  const tooltipOpen = pinned || hovered || focusedVisible;

  useEffect(() => {
    if (!pinned) return undefined;

    const handlePointerDownOutside = (event) => {
      if (containerRef.current && !containerRef.current.contains(event.target)) {
        setPinned(false);
      }
    };

    document.addEventListener('pointerdown', handlePointerDownOutside);
    return () => document.removeEventListener('pointerdown', handlePointerDownOutside);
  }, [pinned]);

  const handleTooltipKeyDown = (e) => {
    if (e.key === 'Escape') {
      setPinned(false);
      setFocusedVisible(false);
      setHovered(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-paper-raised px-3.5 py-2.5">
      <div className="flex min-w-0 items-center gap-2">
        <span id={labelId} className="text-sm font-medium text-ink">
          Deep analysis
        </span>

        <div
          ref={containerRef}
          className="relative inline-flex items-center"
          onMouseEnter={() => setHovered(true)}
          onMouseLeave={() => setHovered(false)}
          onKeyDown={handleTooltipKeyDown}
        >
          <button
            type="button"
            onClick={() => setPinned((prev) => !prev)}
            onFocus={(e) => {
              if (e.currentTarget.matches(':focus-visible')) {
                setFocusedVisible(true);
              }
            }}
            onBlur={() => {
              setFocusedVisible(false);
              setPinned(false);
            }}
            aria-label="What does deep analysis do?"
            aria-expanded={tooltipOpen}
            aria-describedby={tooltipOpen ? tooltipId : undefined}
            className="flex size-6 items-center justify-center rounded-full text-ink-muted transition-colors hover:bg-blossom hover:text-ink"
          >
            <Info className="size-3.5" aria-hidden="true" />
          </button>

          {tooltipOpen && (
            <div
              id={tooltipId}
              role="tooltip"
              className="absolute bottom-full -left-24 z-30 mb-2 w-60 rounded-lg border border-line bg-paper p-3 text-xs leading-relaxed text-ink shadow-lg sm:left-0 sm:w-64"
            >
              <p className="font-semibold text-crimson">Extended scan profile</p>
              <p className="mt-1 text-ink-muted">
                Runs extra zsteg bit-order permutations and increases binwalk/steghide timeouts
                from 60s to 180s for large or tricky images.
              </p>
            </div>
          )}
        </div>

        <span className="hidden text-xs text-ink-muted sm:inline">
          {checked ? 'Extended bit orders (180s max)' : 'Standard fast scan (60s)'}
        </span>
      </div>

      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={labelId}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
          checked ? 'border-crimson bg-crimson' : 'border-line bg-line'
        }`}
      >
        <span
          aria-hidden="true"
          className={`inline-block size-4 rounded-full bg-paper transition-transform ${
            checked ? 'translate-x-6' : 'translate-x-1'
          }`}
        />
      </button>
    </div>
  );
}
