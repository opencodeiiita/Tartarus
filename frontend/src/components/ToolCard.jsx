import { useId, useMemo, useState } from 'react';
import { Binary, ChevronDown, FileDown, Layers } from 'lucide-react';
import { motion } from 'motion/react';
import CopyButton from './CopyButton';
import FlaggedText from './FlaggedText';
import ResultStamp from './ResultStamp';
import ToolOutput from './ToolOutput';
import {
  COLLAPSED_LINES,
  extractFlags,
  formatDuration,
  getAnalyzerState,
  getDisplayLines,
  getOutputText,
  getToolTitle,
  plural,
} from '../lib/analysisResult';

const MotionCard = motion.article;

export default function ToolCard({
  result,
  expanded,
  entering,
  onToggle,
  onOpenView,
  onEntered,
  delay = 0,
}) {
  const id = useId();
  const state = getAnalyzerState(result);
  const title = getToolTitle(result.tool);
  const text = getOutputText(result);
  const lines = useMemo(() => getDisplayLines(text), [text]);
  const flags = useMemo(() => extractFlags(result), [result]);
  const [openLines, setOpenLines] = useState([]);
  const found = state === 'found';
  const canExpand = lines.length > (found ? COLLAPSED_LINES : 0);
  const showOutput = lines.length > 0 && (found || expanded);
  const fileCount = Array.isArray(result.files) ? result.files.length : 0;
  const isBitPlanes = result.tool === 'bitplanes';

  const toggleLine = (number) =>
    setOpenLines((current) =>
      current.includes(number) ? current.filter((item) => item !== number) : [...current, number],
    );

  return (
    <MotionCard
      aria-labelledby={`${id}-title`}
      className={`result-card ${found ? 'is-found' : ''}`}
      initial={entering && { opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay, duration: 0.46, ease: [0.16, 1, 0.3, 1] }}
      onAnimationComplete={entering ? onEntered : undefined}
    >
      <div className="result-card-head">
        <div className="min-w-0">
          <h3 id={`${id}-title`}>{title}</h3>
          <code>{result.tool}</code>
        </div>
        <ResultStamp state={state} entering={entering} delay={delay + 0.12} />
      </div>

      <p className={`result-summary ${found ? 'is-strong' : ''}`}>
        <FlaggedText text={result.summary ?? ''} flags={flags} />
      </p>

      <div id={`${id}-output`} hidden={!showOutput} className="min-w-0">
        {showOutput && (
          <ToolOutput
            key={expanded ? 'full' : 'preview'}
            lines={lines}
            flags={flags}
            expanded={expanded}
            openLines={openLines}
            onToggleLine={toggleLine}
            label={`${title} output`}
          />
        )}
      </div>

      <div className="result-card-foot">
        {canExpand && (
          <button
            type="button"
            aria-expanded={expanded}
            aria-controls={`${id}-output`}
            onClick={onToggle}
            className="btn btn-ghost btn-sm"
          >
            <ChevronDown
              className={`h-3.5 w-3.5 transition-transform ${expanded ? 'rotate-180' : ''}`}
              aria-hidden="true"
            />
            <span>
              {expanded ? 'Collapse' : `Show ${plural(lines.length, 'line')}`}
              <span className="sr-only"> of {title}</span>
            </span>
          </button>
        )}
        {text && (
          <CopyButton value={text} context={`of ${title}`}>
            Copy output
          </CopyButton>
        )}
        {flags.length === 1 && (
          <CopyButton value={flags[0]} context={`from ${title}`}>
            Copy flag
          </CopyButton>
        )}
        {result.tool === 'png_chunks' && found && (
          <button type="button" onClick={() => onOpenView('hex')} className="btn btn-ghost btn-sm">
            <Binary className="h-3.5 w-3.5" aria-hidden="true" />
            Show offsets
          </button>
        )}
        {isBitPlanes && fileCount > 0 && (
          <button
            type="button"
            onClick={() => onOpenView('bit-planes')}
            className="btn btn-ghost btn-sm"
          >
            <Layers className="h-3.5 w-3.5" aria-hidden="true" />
            Open all planes
          </button>
        )}
        {!isBitPlanes && fileCount > 0 && (
          <button
            type="button"
            onClick={() => onOpenView('files')}
            className="btn btn-ghost btn-sm"
          >
            <FileDown className="h-3.5 w-3.5" aria-hidden="true" />
            {plural(fileCount, 'file')}
          </button>
        )}
        <span className="result-time">{formatDuration(result.duration_ms)}</span>
      </div>
    </MotionCard>
  );
}
