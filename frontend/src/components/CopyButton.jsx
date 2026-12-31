import { useEffect, useRef, useState } from 'react';
import { Check, Copy } from 'lucide-react';

export default function CopyButton({ value, label, children, className }) {
  const [message, setMessage] = useState('');
  const timer = useRef();
  useEffect(() => () => clearTimeout(timer.current), []);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setMessage('Copied');
    } catch {
      setMessage('Copy blocked');
    }
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setMessage(''), 2200);
  }

  const Icon = message === 'Copied' ? Check : Copy;
  return (
    <button type="button" className={className} aria-label={label} onClick={copy} title={label}>
      <Icon size={15} aria-hidden />
      <span aria-live="polite">{message || children || label}</span>
    </button>
  );
}
