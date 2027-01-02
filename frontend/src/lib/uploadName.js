const KEY_PREFIX = 'tartarus:upload-name:';
const DEFAULT_NAME = 'Analysis results';
const RETENTION_MS = 24 * 60 * 60 * 1000;

// sessionStorage is tab-scoped: separate uploaders of the same bytes
// can safely see their own names without putting either in the shared URL.
export function rememberUploadName(id, filename, storage) {
  if (typeof id !== 'string' || !id || typeof filename !== 'string' || !filename.trim()) return;
  try {
    const session = storage ?? globalThis.sessionStorage;
    session.setItem(KEY_PREFIX + id, JSON.stringify({
      name: filename,
      expiresAt: Date.now() + RETENTION_MS,
    }));
  } catch {
    // Storage may be unavailable in private or restricted browser contexts.
  }
}

export function uploadDisplayName(id, storage) {
  if (!id) return DEFAULT_NAME;
  try {
    const session = storage ?? globalThis.sessionStorage;
    const key = KEY_PREFIX + id;
    const entry = JSON.parse(session.getItem(key));
    if (entry && typeof entry.name === 'string' && entry.name.trim() &&
        Number.isFinite(entry.expiresAt) && entry.expiresAt > Date.now()) {
      return entry.name;
    }
    session.removeItem(key);
  } catch {
    // Missing, corrupt or blocked storage is not an analysis error.
  }
  return DEFAULT_NAME;
}

export function sharedReport(submission) {
  // Export no private local name and discard names returned by older API versions.
  return { ...submission, filename: DEFAULT_NAME };
}
