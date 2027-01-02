import { useCallback, useLayoutEffect, useRef, useState } from 'react';

// Own requests at the panel level. A responsive layout can move a tool to a
// different column, replacing its button while a download or retry is pending.
export function useDownloads(save, onRateLimit) {
  const session = useRef(null);
  const [jobs, setJobs] = useState({});

  useLayoutEffect(() => {
    const controller = new AbortController();
    session.current = { signal: controller.signal, active: new Set() };
    return () => controller.abort();
  }, []);

  const start = useCallback(
    async function start(key, item, trigger, retry = false) {
      const { signal, active } = session.current;
      if (signal.aborted || active.has(key)) return;
      active.add(key);
      setJobs((prev) => ({ ...prev, [key]: { busy: true, retry, trigger } }));
      let failure;
      try {
        await save(item, signal);
      } catch (error) {
        if (signal.aborted) return;
        if (error.rateLimit && onRateLimit?.(error.rateLimit, () => start(key, item, trigger, true))) return;
        failure = { key, item, error };
      } finally {
        active.delete(key);
        if (!signal.aborted) setJobs((prev) => ({ ...prev, [key]: failure }));
      }
    },
    [save, onRateLimit],
  );

  function dismiss(key) {
    setJobs((prev) => ({ ...prev, [key]: undefined }));
  }

  return { jobs, start, dismiss };
}
