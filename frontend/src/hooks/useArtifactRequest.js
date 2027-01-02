import { useCallback, useEffect, useRef, useState } from 'react';

// Each request owns its retry callback and abort signal. Report 429s to the
// submission-wide limiter, retaining the exact operation (not a page reload).
export function useArtifactRequest(onRateLimit) {
  const active = useRef(null);
  const [state, setState] = useState({ status: 'idle' });

  useEffect(() => () => active.current?.abort(), []);

  const run = useCallback((operation) => {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    const { signal } = controller;

    async function attempt() {
      if (signal.aborted) return;
      setState({ status: 'loading' });
      try {
        const value = await operation(signal);
        if (!signal.aborted) setState({ status: 'loaded', value });
      } catch (error) {
        if (signal.aborted) return;
        if (error.rateLimit) {
          const { until } = error.rateLimit;
          const retry = () => {
            if (!signal.aborted && Date.now() >= until) void attempt();
          };
          // Concurrent artifact requests can encounter a limit already
          // reported by another artifact. Keep a retry for this one too.
          setState({ status: 'limited', until, retry });
          onRateLimit?.(error.rateLimit, retry);
        } else {
          setState({ status: 'error', message: error.message || 'Unable to read this file.' });
        }
      }
    }

    // Also usable from a preview effect without a synchronous state update.
    void Promise.resolve().then(attempt);
    return () => controller.abort();
  }, [onRateLimit]);

  return [state, run];
}
