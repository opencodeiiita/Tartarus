import { useEffect, useEffectEvent, useId, useRef, useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import { COMPACT_QUERY, useMediaQuery } from '../hooks/useMediaQuery';

const MotionIndicator = motion.span;
const MotionPanel = motion.div;
const EASE_OUT = [0.16, 1, 0.3, 1];
const TYPING_SELECTOR = 'input, textarea, select, [contenteditable="true"]';

function getArrowTarget(key, index, count) {
  if (key === 'ArrowRight') return (index + 1) % count;
  if (key === 'ArrowLeft') return (index - 1 + count) % count;
  if (key === 'Home') return 0;
  if (key === 'End') return count - 1;
  return -1;
}

export default function ResultTabs({ views, activeId, focusRequest, suspended, onSelect }) {
  const id = useId();
  const rootRef = useRef(null);
  const panelRef = useRef(null);
  const tabRefs = useRef([]);
  const [direction, setDirection] = useState(1);
  const [numberKeys, setNumberKeys] = useState(true);
  const reducedMotion = useReducedMotion();
  const compact = useMediaQuery(COMPACT_QUERY);
  const activeIndex = Math.max(0, views.findIndex((view) => view.id === activeId));
  const active = views[activeIndex];

  const select = (index) => {
    setDirection(Math.sign(index - activeIndex));
    onSelect(views[index].id);
  };

  const handleTabKeyDown = (event, index) => {
    const target = getArrowTarget(event.key, index, views.length);
    if (target < 0) return;
    event.preventDefault();
    select(target);
    tabRefs.current[target]?.focus();
  };

  const handleNumberKey = useEffectEvent((event) => {
    if (event.defaultPrevented || event.repeat) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target instanceof Element && event.target.closest(TYPING_SELECTOR)) return;
    if (document.querySelector('[role="dialog"]')) return;
    const index = Number(event.key) - 1;
    if (Number.isInteger(index) && views[index]) select(index);
  });

  useEffect(() => {
    if (focusRequest?.viewId !== active.id) return;
    panelRef.current.focus({ preventScroll: true });
    rootRef.current.scrollIntoView({ block: 'start' });
  }, [focusRequest, active.id]);

  const listening = numberKeys && !compact && !suspended;
  useEffect(() => {
    if (!listening) return undefined;
    const onKeyDown = (event) => handleNumberKey(event);
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [listening]);

  return (
    <div ref={rootRef} className="result-views">
      <div className="result-tabbar">
        <div role="tablist" aria-label="Result views" className="result-tabs">
          {views.map((view, index) => {
            const selected = index === activeIndex;
            return (
              <button
                key={view.id}
                ref={(element) => {
                  tabRefs.current[index] = element;
                }}
                id={`${id}-tab-${view.id}`}
                role="tab"
                type="button"
                aria-selected={selected}
                aria-controls={selected ? `${id}-panel` : undefined}
                tabIndex={selected ? 0 : -1}
                onClick={() => select(index)}
                onKeyDown={(event) => handleTabKeyDown(event, index)}
                className="result-tab"
              >
                {selected && (
                  <MotionIndicator
                    layoutId={`${id}-indicator`}
                    className="result-tab-indicator"
                    transition={{ duration: 0.42, ease: EASE_OUT }}
                  />
                )}
                <span>{view.label}</span>
                {view.count > 0 && <span className="result-tab-count">{view.count}</span>}
              </button>
            );
          })}
        </div>

        {!compact && (
          <button
            type="button"
            aria-pressed={numberKeys}
            title={numberKeys ? 'Turn number keys off' : 'Turn number keys on'}
            onClick={() => setNumberKeys((current) => !current)}
            className="result-hint"
          >
            <span>
              Switch views<span className="sr-only"> with number keys</span>
            </span>
            <span className="result-keys">
              {views.map((view, index) => (
                <kbd key={view.id}>{index + 1}</kbd>
              ))}
            </span>
          </button>
        )}
      </div>

      <div className="result-panel-clip">
        <MotionPanel
          key={active.id}
          ref={panelRef}
          id={`${id}-panel`}
          role="tabpanel"
          aria-labelledby={`${id}-tab-${active.id}`}
          tabIndex={0}
          initial={{ opacity: 0, x: reducedMotion ? 0 : direction * 18 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ duration: 0.46, ease: EASE_OUT }}
          className="result-panel"
        >
          {active.panel}
        </MotionPanel>
      </div>
    </div>
  );
}
