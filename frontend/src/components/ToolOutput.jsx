import { useLayoutEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import FlaggedText from './FlaggedText';
import {
  LINES_PER_PAGE,
  getFirstLimit,
  getLineWindow,
  hasInvisible,
  isLongLine,
} from '../lib/analysisResult';

const MotionBlock = motion.div;
const SPACE_ABOVE_FLAG = 64;

function OutputLine({ number, line, flags, open, onToggle }) {
  return (
    <span className={`result-line ${open ? 'is-open' : ''}`} data-line={number}>
      <FlaggedText text={line} flags={flags} full={open} />
      {isLongLine(line) && (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => onToggle(number)}
          className="result-line-toggle"
        >
          {open ? 'Show less' : `Show full line, ${line.length.toLocaleString('en')} characters`}
          <span className="sr-only"> of line {number}</span>
        </button>
      )}
    </span>
  );
}

export default function ToolOutput({ lines, flags, expanded, openLines, onToggleLine, label }) {
  const [limit, setLimit] = useState(() => getFirstLimit(lines, flags));
  const scrollRef = useRef(null);
  const { start, end } = getLineWindow(lines, flags, expanded, limit);
  const shown = lines.slice(start, end);
  const remaining = lines.length - end;
  const scrolls = expanded || openLines.length > 0;

  useLayoutEffect(() => {
    const box = scrollRef.current;
    const mark = expanded && box?.querySelector('mark');
    if (!mark) return;
    const offset =
      box.scrollTop + mark.getBoundingClientRect().top - box.getBoundingClientRect().top;
    box.scrollTop = Math.max(0, offset - SPACE_ABOVE_FLAG);
  }, [expanded]);

  return (
    <MotionBlock
      initial={expanded && { opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.26, ease: [0.16, 1, 0.3, 1] }}
      className="min-w-0"
    >
      <div
        ref={scrollRef}
        role="group"
        aria-label={label}
        tabIndex={0}
        className={`result-output ${scrolls ? 'is-expanded' : ''}`}
        style={{ '--digits': String(end).length }}
      >
        <code className="result-lines">
          {shown.map((line, index) => (
            <OutputLine
              key={start + index}
              number={start + index + 1}
              line={line}
              flags={flags}
              open={openLines.includes(start + index + 1)}
              onToggle={onToggleLine}
            />
          ))}
        </code>
      </div>
      {expanded && remaining > 0 && (
        <button
          type="button"
          onClick={() => setLimit((current) => current + LINES_PER_PAGE)}
          className="btn btn-outline btn-sm mt-2"
        >
          Show {Math.min(remaining, LINES_PER_PAGE)} more of {remaining} lines
        </button>
      )}
      {shown.some(hasInvisible) && (
        <p className="result-note mt-2">
          Hidden characters are shown as codes, such as <code>\u202e</code>. Copying keeps the
          originals.
        </p>
      )}
    </MotionBlock>
  );
}
