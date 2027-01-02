import { useState } from 'react';
import { ArrowRight, TriangleAlert } from 'lucide-react';
import { motion } from 'motion/react';
import CopyButton from './CopyButton';
import {
  ANALYZER_STATES,
  getPlaneUrl,
  getVerdict,
  plural,
  revealInvisible,
} from '../lib/analysisResult';

const MotionSeal = motion.div;
const MAX_FLAGS_SHOWN = 4;

function FlagLine({ value }) {
  return (
    <div className="result-flag">
      <span>{revealInvisible(value)}</span>
      <CopyButton value={value} context="flag" className="btn btn-primary btn-sm">
        Copy
      </CopyButton>
    </div>
  );
}

function FlagSource({ tools }) {
  return (
    <p className="result-note mt-2.5">
      Seen by{' '}
      {tools.map((tool, index) => (
        <span key={tool}>
          {index > 0 && ', '}
          <code>{tool}</code>
        </span>
      ))}
    </p>
  );
}

function PlaneLead({ src, onOpenView }) {
  const [failedSrc, setFailedSrc] = useState(null);

  return (
    <div className="result-lead">
      {src && failedSrc !== src && (
        <img src={src} alt="Red bit plane 0" onError={() => setFailedSrc(src)} />
      )}
      <div>
        <h3>Look at the bit planes</h3>
        <p>Tartarus can&apos;t read pictures of text, so check them with your own eyes.</p>
        <button type="button" onClick={() => onOpenView('bit-planes')}>
          Open bit planes
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

export default function ResultVerdict({ submission, submissionId, onOpenView }) {
  const { kind, title, detail, warning, flags, counts, total } = getVerdict(submission);
  const planeSrc = getPlaneUrl(submission.results, submissionId, 'r_bit_0');
  const captured = kind === 'flag';
  const hiddenFlags = flags.length - MAX_FLAGS_SHOWN;
  const tally = ANALYZER_STATES.filter((state) => counts[state] > 0)
    .map((state) => `${counts[state]} ${state}`)
    .join(' · ');

  return (
    <section
      aria-labelledby="result-verdict-title"
      className={`result-verdict ${captured ? 'has-seal' : ''} ${planeSrc ? 'has-lead' : ''}`}
    >
      {captured && (
        <MotionSeal
          aria-hidden="true"
          className="result-seal font-display"
          initial={{ opacity: 0, scale: 1.6 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
        >
          Captured
          <small>
            {flags[0].tools.length} of {plural(total, 'tool')}
          </small>
        </MotionSeal>
      )}

      <div className="min-w-0">
        <h2 id="result-verdict-title">
          {title}
          {captured && <span className="result-stamp is-found result-captured">Captured</span>}
        </h2>
        {detail && <p className="text-[15px] text-ink-muted">{detail}</p>}
        {flags.slice(0, MAX_FLAGS_SHOWN).map((flag) => (
          <div key={flag.value} className="mt-3 first-of-type:mt-0">
            <FlagLine value={flag.value} />
            <FlagSource tools={flag.tools} />
          </div>
        ))}
        {hiddenFlags > 0 && (
          <p className="result-note mt-2.5">
            {hiddenFlags} more {hiddenFlags === 1 ? 'flag' : 'flags'} highlighted in the tool output.
          </p>
        )}
        {warning && (
          <p className="result-warning">
            <TriangleAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
            {warning}
          </p>
        )}
        {tally && <p className="result-tally">{tally}</p>}
      </div>

      {planeSrc && <PlaneLead src={planeSrc} onOpenView={onOpenView} />}
    </section>
  );
}
