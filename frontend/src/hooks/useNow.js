import { useEffect, useState } from 'react';

export function useNow(intervalMs) {
  const [now, setNow] = useState(Date.now);

  useEffect(() => {
    if (!intervalMs) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);

  return now;
}
