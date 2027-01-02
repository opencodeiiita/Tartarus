import { useEffect, useState } from 'react';
import { Check, Copy, X } from 'lucide-react';
import { copyText } from '../lib/clipboard';

const ICONS = { idle: Copy, copied: Check, failed: X };
const MESSAGES = { idle: '', copied: 'Copied', failed: 'Copy failed' };

export default function CopyButton({
  value,
  label,
  children,
  context,
  icon,
  title,
  className = 'btn btn-ghost btn-sm',
}) {
  const [status, setStatus] = useState('idle');
  const Icon = status === 'idle' && icon ? icon : ICONS[status];

  useEffect(() => {
    if (status === 'idle') return undefined;
    const timer = window.setTimeout(() => setStatus('idle'), 1800);
    return () => window.clearTimeout(timer);
  }, [status]);

  const handleCopy = async () => {
    setStatus((await copyText(value)) ? 'copied' : 'failed');
  };

  return (
    <>
      <button
        type="button"
        onClick={handleCopy}
        aria-label={label}
        title={title}
        className={className}
      >
        <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        {children && (
          <span>
            {MESSAGES[status] || children}
            {context && <span className="sr-only"> {context}</span>}
          </span>
        )}
      </button>
      <span role="status" className="sr-only">
        {MESSAGES[status]}
      </span>
    </>
  );
}
