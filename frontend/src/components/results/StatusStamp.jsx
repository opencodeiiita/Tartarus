import { Check, Clock, Loader2, Minus, X } from 'lucide-react';
import { motion as Motion, useReducedMotion } from 'motion/react';

const STAMP_META = {
  found: {
    label: 'Found',
    Icon: Check,
    className: 'is-found',
  },
  nothing: {
    label: 'Nothing',
    Icon: Check,
    className: 'is-nothing',
  },
  error: {
    label: 'Error',
    Icon: X,
    className: 'is-error',
  },
  timeout: {
    label: 'Timeout',
    Icon: Clock,
    className: 'is-timeout',
  },
  skipped: {
    label: 'Skipped',
    Icon: Minus,
    className: 'is-skipped',
  },
  running: {
    label: 'Running',
    Icon: Loader2,
    className: 'is-running',
  },
  queued: {
    label: 'Queued',
    Icon: Clock,
    className: 'is-running',
  },
};

/**
 * Ink-stamp style status badge covering all 5 tool result states
 * ('found', 'nothing', 'error', 'timeout', 'skipped') plus 'running'/'queued'.
 */
export default function StatusStamp({ status = 'nothing', labelOverride = null, flat = false }) {
  const shouldReduceMotion = useReducedMotion();
  const normalized = typeof status === 'string' ? status.toLowerCase() : 'error';
  const meta = STAMP_META[normalized] || STAMP_META.error;
  const Icon = meta.Icon;
  const isSpinning = normalized === 'running';

  return (
    <Motion.span
      className={`tartarus-stamp ${meta.className}${flat ? ' is-flat' : ''}`}
      initial={shouldReduceMotion || isSpinning ? false : { opacity: 0.7, scale: 1.08 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: shouldReduceMotion ? 0 : 0.2, ease: [0.16, 1, 0.3, 1] }}
      aria-label={`Status: ${labelOverride || meta.label}`}
    >
      <Icon
        className={`tartarus-stamp-icon${isSpinning ? ' animate-spin' : ''}`}
        aria-hidden="true"
      />
      <span>{labelOverride || meta.label}</span>
    </Motion.span>
  );
}
