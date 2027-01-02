import { useId, useLayoutEffect, useRef } from 'react';
import { Download, Loader2 } from 'lucide-react';

function failureMessage(error) {
  if (error.status === 404) return 'File not found. It may have been removed.';
  if (error.status === 410) return 'This submission has expired.';
  if (error.rateLimit) return 'Download paused. Try this file again.';
  return 'Could not download this file. Try again.';
}

export default function DownloadButton({ file, downloads, className, label, children }) {
  const button = useRef(null);
  const errorId = useId();
  const { busy = false, error, retry } = downloads.jobs[file.href] ?? {};

  useLayoutEffect(() => {
    if (retry) button.current.focus();
  }, [retry]);

  return (
    <>
      <button
        ref={button}
        type="button"
        className={className}
        onClick={() => downloads.start(file.href, file)}
        aria-label={label}
        aria-disabled={busy}
        aria-busy={busy}
        aria-describedby={error ? errorId : undefined}
      >
        {busy ? (
          <Loader2 className="motion-safe:animate-spin" size={15} aria-hidden="true" />
        ) : (
          <Download size={15} aria-hidden="true" />
        )}
        {children}
      </button>
      {error && (
        <span id={errorId} role="alert" className="basis-full text-sm text-maroon">
          {failureMessage(error)}
        </span>
      )}
    </>
  );
}
