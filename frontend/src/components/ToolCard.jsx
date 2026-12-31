import { useId, useState } from 'react';
import { Check, ChevronDown, Clock, Minus, X } from 'lucide-react';
import { motion as Motion, useReducedMotion } from 'motion/react';
import { flagPattern } from '../lib/results';
import CopyButton from './CopyButton';

const icons = { found: Check, nothing: Check, skipped: Minus, timeout: Clock, error: X };

function highlight(line) {
  return line.split(flagPattern).map((part, i) => i % 2 ? <mark key={i}>{part}</mark> : part);
}

function Output({ text, expanded }) {
  // Keep even very large logs bounded. Copy always uses the complete original.
  const lines = text.slice(0, expanded ? 100000 : 400).split(/\r?\n/).slice(0, expanded ? 1000 : 3);
  const clipped = expanded && (text.length > 100000 || text.split('\n', 1001).length > 1000);
  return (
    <div className="tool-log" tabIndex={0} role="region" aria-label="Analyzer output">
      <pre>{lines.map((line, i) => (
        <span className="tool-line" key={i}><span aria-hidden>{i + 1}</span>{highlight(line)}{'\n'}</span>
      ))}</pre>
      {clipped && <p>Preview limited. Copy output for the complete log.</p>}
    </div>
  );
}

export default function ToolCard({ result }) {
  const { state, tool, label, summary, text, duration_ms } = result;
  const short = text.length <= 400 && text.split('\n', 4).length <= 3;
  const [open, setOpen] = useState(short);
  const id = useId();
  const reduce = useReducedMotion();
  const Icon = icons[state] ?? Minus;

  return (
    <article className="tool-card" data-state={state} aria-labelledby={id}>
      <header>
        <div><h3 id={id}>{label}</h3>{label !== tool && <code>{tool}</code>}</div>
        <span className="result-stamp"><Icon size={13} aria-hidden />{state}</span>
      </header>
      <p>{highlight(summary || '')}</p>
      {text && (
        <Motion.div id={id + '-log'} layout="size" transition={{ duration: reduce ? 0 : 0.18 }}>
          {(!short || open) && <Output text={text} expanded={open} />}
        </Motion.div>
      )}
      <footer>
        {text && <>
          <button type="button" aria-controls={id + '-log'} aria-expanded={open}
            onClick={() => setOpen(!open)}>
            <ChevronDown size={15} className={open ? 'rotate-180' : ''} aria-hidden />
            {open ? 'Collapse' : 'Expand output'}
          </button>
          <CopyButton value={text} label={'Copy output for ' + tool}>Copy</CopyButton>
        </>}
        {Number.isFinite(duration_ms) && <code>{(duration_ms / 1000).toFixed(1)} s</code>}
      </footer>
    </article>
  );
}
