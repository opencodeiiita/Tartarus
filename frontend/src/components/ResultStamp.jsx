import { Check, Clock, X } from 'lucide-react';
import { motion } from 'motion/react';

const MotionStamp = motion.span;

const STAMPS = {
  found: { label: 'Found', icon: Check },
  nothing: { label: 'Nothing', icon: Check },
  error: { label: 'Error', icon: X },
  timeout: { label: 'Timeout', icon: Clock },
  skipped: { label: 'Skipped', icon: null },
};

export default function ResultStamp({ state, entering, delay = 0 }) {
  const { label, icon: Icon } = STAMPS[state] ?? STAMPS.error;

  return (
    <MotionStamp
      className={`result-stamp is-${state}`}
      initial={entering && { opacity: 0, scale: 1.5 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ delay, duration: 0.26, ease: [0.16, 1, 0.3, 1] }}
    >
      {Icon && <Icon aria-hidden="true" />}
      {label}
    </MotionStamp>
  );
}
