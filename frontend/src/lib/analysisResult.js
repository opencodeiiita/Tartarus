export const ANALYZER_STATES = ['found', 'nothing', 'error', 'timeout', 'skipped'];

export const COLLAPSED_LINES = 6;
export const LINES_PER_PAGE = 300;
export const MAX_FIRST_LINES = 6000;
export const MAX_LINE_CHARS = 2000;

const MAX_FLAG_SCAN_CHARS = 2_000_000;
const MAX_FLAGS = 50;

const FLAG_SOURCE = String.raw`[A-Za-z0-9_]{2,32}\{[^{}\r\n]{3,100}\}`;
const CLIPPED_PREFIX_CHARS = 10;
const FLAG_WORD_RE = /(ctf|flag|tartarus)$/i;
const FLAG_CONTEXT_CHARS = 200;

const TOOL_TITLES = {
  bitplanes: 'Bit planes',
  carving: 'Embedded files',
  exiftool: 'Metadata',
  file: 'File type',
  file_size: 'File size',
  outguess: 'JPEG payload',
  png_chunks: 'Chunks and CRCs',
  steghide: 'Passphrase extract',
  strings: 'Readable text',
  zsteg: 'LSB patterns',
};

const STATE_ORDER = { found: 0, timeout: 1, error: 2, nothing: 3, skipped: 4 };

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function getToolTitle(tool) {
  if (Object.hasOwn(TOOL_TITLES, tool)) return TOOL_TITLES[tool];
  const words = String(tool ?? '').replace(/[_.-]+/g, ' ').trim();
  return words ? words[0].toUpperCase() + words.slice(1) : 'Unknown tool';
}

export function getAnalyzerState(result) {
  const detailed = result?.output?.analyzer_status;
  if (ANALYZER_STATES.includes(detailed)) return detailed;
  if (result?.status === 'skipped') return 'skipped';
  if (result?.status === 'ok') return 'nothing';
  return 'error';
}

export function getOutputText(result) {
  const text = result?.output?.text;
  return typeof text === 'string' ? text : '';
}

export function getMeta(result) {
  return isObject(result?.output?.meta) ? result.output.meta : {};
}

export function listResults(results) {
  if (!Array.isArray(results)) return [];
  return results.filter((result) => isObject(result) && typeof result.tool === 'string');
}

export function sortResults(results) {
  return listResults(results).sort(
    (a, b) =>
      STATE_ORDER[getAnalyzerState(a)] - STATE_ORDER[getAnalyzerState(b)] ||
      getToolTitle(a.tool).localeCompare(getToolTitle(b.tool)),
  );
}

function looksDeliberate(flag) {
  const brace = flag.indexOf('{');
  if (brace < 0 || FLAG_WORD_RE.test(flag.slice(0, brace))) return true;
  const inside = flag.slice(brace + 1).replace(/\}$/, '');
  const symbols = Array.from(inside).filter((char) => !/[\p{L}\p{N}_\- ]/u.test(char)).length;
  return brace >= 3 && symbols * 4 <= inside.length;
}

function dropClippedFlags(flags) {
  return flags.filter(
    (flag) =>
      flag.indexOf('{') !== CLIPPED_PREFIX_CHARS ||
      !flags.some((other) => other.length > flag.length && other.endsWith(flag)),
  );
}

export function extractFlags(result) {
  if (getAnalyzerState(result) === 'nothing') return [];
  const flags = new Set();
  const { highlights } = getMeta(result);
  if (Array.isArray(highlights)) {
    for (const item of highlights) {
      if (item?.kind === 'flag' && item.confidence === 'high' && typeof item.value === 'string') {
        flags.add(item.value);
      }
    }
  }

  const text = `${result?.summary ?? ''}\n${getOutputText(result)}`.slice(0, MAX_FLAG_SCAN_CHARS);
  for (const [flag] of text.matchAll(new RegExp(FLAG_SOURCE, 'g'))) {
    if (flags.size >= MAX_FLAGS) break;
    if (looksDeliberate(flag)) flags.add(flag);
  }
  return dropClippedFlags(Array.from(flags)).slice(0, MAX_FLAGS);
}

export function collectFlags(results) {
  const byFlag = new Map();
  for (const result of sortResults(results)) {
    for (const flag of extractFlags(result)) {
      const tools = byFlag.get(flag) ?? [];
      tools.push(result.tool);
      byFlag.set(flag, tools);
    }
  }
  return Array.from(byFlag, ([value, tools]) => ({ value, tools })).sort(
    (a, b) => b.tools.length - a.tools.length,
  );
}

export function countStates(results) {
  const counts = { found: 0, nothing: 0, error: 0, timeout: 0, skipped: 0 };
  for (const result of sortResults(results)) counts[getAnalyzerState(result)] += 1;
  return counts;
}

export function getVerdict(submission) {
  const results = sortResults(submission?.results);
  const counts = countStates(results);
  const flags = collectFlags(results);
  const pending = submission?.status === 'queued' || submission?.status === 'running';
  const total = results.length;
  const missing = pending ? 0 : Math.max(0, (submission?.total_tools ?? 0) - total);
  const unfinished = counts.error + counts.timeout + missing;
  const warning =
    submission?.status === 'failed'
      ? 'The analysis stopped early, so some tools never ran.'
      : unfinished > 0
        ? `${plural(unfinished, 'tool')} did not finish, so there may be more to find.`
        : '';
  const base = { counts, flags, total, warning };

  if (flags.length > 0) {
    return { ...base, kind: 'flag', title: flags.length === 1 ? 'Flag found' : 'Flags found' };
  }
  if (counts.found > 0) {
    return {
      ...base,
      kind: 'leads',
      title: 'Worth a closer look',
      detail: `${plural(counts.found, 'tool')} found something. No clear flag in it, so read the output yourself.`,
    };
  }
  if (pending) {
    return {
      ...base,
      kind: 'pending',
      title: 'Nothing found yet',
      detail: 'The remaining tools are still running.',
    };
  }
  if (submission?.status === 'failed') {
    return {
      ...base,
      kind: 'incomplete',
      warning: '',
      title: 'Analysis stopped early',
      detail: 'Some tools never ran, so this result is incomplete.',
    };
  }
  if (unfinished > 0) {
    return {
      ...base,
      kind: 'incomplete',
      warning: '',
      title: 'No clear answer',
      detail: `${plural(unfinished, 'tool')} did not finish, so something could still be hidden.`,
    };
  }
  if (counts.nothing === 0) {
    return {
      ...base,
      kind: 'incomplete',
      title: 'Nothing was checked',
      detail: 'No tool could read this file.',
    };
  }
  return {
    ...base,
    kind: 'clean',
    title: 'Nothing found',
    detail: `${plural(counts.nothing, 'tool')} came back clean. Look through the bit planes too, because a tool cannot read pictures of text.`,
  };
}

export function plural(count, word) {
  return `${count} ${word}${count === 1 ? '' : 's'}`;
}

const INVISIBLE_RE = /(?![\t\n])[\p{Cc}\p{Cf}\u2028\u2029]/gu;

export function revealInvisible(text) {
  return String(text ?? '').replace(INVISIBLE_RE, (char) => {
    const code = char.codePointAt(0).toString(16);
    return code.length > 4 ? `\\u{${code}}` : `\\u${code.padStart(4, '0')}`;
  });
}

export function splitLines(text) {
  return text ? text.split(/\r\n|\n|\r/) : [];
}

export function getDisplayLines(text) {
  return splitLines(text.trimEnd());
}

export function isLongLine(line) {
  return line.length > MAX_LINE_CHARS;
}

function clipLine(line, flags) {
  if (!isLongLine(line)) return line;
  const hits = flags.map((flag) => (flag ? line.indexOf(flag) : -1)).filter((hit) => hit >= 0);
  const firstHit = hits.length > 0 ? Math.min(...hits) : 0;
  const start =
    firstHit > MAX_LINE_CHARS - FLAG_CONTEXT_CHARS ? firstHit - FLAG_CONTEXT_CHARS : 0;
  const end = start + MAX_LINE_CHARS;
  return `${start > 0 ? '…' : ''}${line.slice(start, end)}${end < line.length ? '…' : ''}`;
}

function findFlags(text, flags) {
  const sources = flags
    .filter(Boolean)
    .sort((a, b) => b.length - a.length)
    .map((flag) => flag.replace(/[\\^$.*+?()[\]{}|]/g, '\\$&'));
  return sources.length > 0 ? text.matchAll(new RegExp(sources.join('|'), 'g')) : [];
}

export function toSegments(line, flags = [], full = false) {
  const text = full ? line : clipLine(line, flags);
  const segments = [];
  let position = 0;
  for (const { 0: match, index } of findFlags(text, flags)) {
    if (index > position) {
      segments.push({ text: revealInvisible(text.slice(position, index)), flag: false });
    }
    segments.push({ text: revealInvisible(match), flag: true });
    position = index + match.length;
  }
  if (position < text.length || segments.length === 0) {
    segments.push({ text: revealInvisible(text.slice(position)), flag: false });
  }
  return segments;
}

export function buildArtifactUrl(submissionId, path) {
  if (!submissionId || typeof path !== 'string') return null;
  const clean = path.trim();
  if (!clean || /[\\\p{Cc}]/u.test(clean) || /^(\/|[a-z][a-z0-9+.-]*:)/i.test(clean)) {
    return null;
  }
  const parts = clean.split('/');
  if (parts.some((part) => part === '' || part === '.' || part === '..')) return null;
  return `/api/submissions/${encodeURIComponent(submissionId)}/files/${parts
    .map(encodeURIComponent)
    .join('/')}`;
}

export function safeDownloadName(name, fallback = 'download') {
  const base = String(name ?? '').split(/[\\/]/).pop();
  const clean = base
    .replace(INVISIBLE_RE, '')
    .replace(/[<>:"|?*]/g, '_')
    .replace(/^\.+/, '')
    .slice(0, 120)
    .replace(/[. ]+$/, '');
  return clean || fallback;
}

export function collectFiles(results, submissionId) {
  const groups = [];
  for (const result of sortResults(results)) {
    const details = new Map();
    const known = getMeta(result).files;
    if (Array.isArray(known)) {
      for (const item of known) {
        if (typeof item?.path === 'string') details.set(item.path, item);
      }
    }
    const files = [];
    for (const path of new Set(Array.isArray(result.files) ? result.files : [])) {
      const url = buildArtifactUrl(submissionId, path);
      if (!url) continue;
      const { name, size } = details.get(path) ?? {};
      files.push({
        path,
        url,
        name: safeDownloadName(typeof name === 'string' ? name : path, safeDownloadName(path)),
        size: Number.isFinite(size) ? size : undefined,
      });
    }
    if (files.length > 0) groups.push({ tool: result.tool, files });
  }
  return groups;
}

export function getStructure(results) {
  const result = sortResults(results).find((item) => item.tool === 'png_chunks');
  const meta = getMeta(result);
  const chunks = Array.isArray(meta.chunks)
    ? meta.chunks.filter((chunk) => isObject(chunk) && Number.isFinite(chunk.offset))
    : [];
  const hasTrailing = meta.trailing_bytes > 0 && Number.isFinite(meta.trailing_offset);
  return {
    chunks,
    chunkCount: Number.isFinite(meta.chunk_count) ? meta.chunk_count : chunks.length,
    trailing: hasTrailing
      ? {
          bytes: meta.trailing_bytes,
          offset: meta.trailing_offset,
          preview: typeof meta.trailing_preview === 'string' ? meta.trailing_preview : '',
        }
      : null,
  };
}

export function groupPixelChunks(chunks) {
  const groups = [];
  for (const chunk of chunks) {
    const last = groups.at(-1);
    const pixels = chunk.type === 'IDAT' && last?.type === 'IDAT';
    if (pixels && last.crc_valid && chunk.crc_valid) {
      last.count += 1;
      last.length += chunk.length;
    } else {
      groups.push({ ...chunk, count: 1 });
    }
  }
  return groups;
}

export function getDimensions(results) {
  for (const result of sortResults(results)) {
    const { dimensions } = getMeta(result);
    if (dimensions?.width > 0 && dimensions?.height > 0) {
      return `${dimensions.width} × ${dimensions.height}`;
    }
  }
  return '';
}

export function getPlaneViews(results) {
  const { views } = getMeta(sortResults(results).find((item) => item.tool === 'bitplanes'));
  return isObject(views) ? views : {};
}

export function getPlaneUrl(results, submissionId, key) {
  const views = getPlaneViews(results);
  const view = Object.hasOwn(views, key) ? views[key] : null;
  return buildArtifactUrl(submissionId, view?.preview ?? view?.full ?? view);
}

export function findFlagLine(lines, flags) {
  return lines.findIndex((line) => flags.some((flag) => line.includes(flag)));
}

export function getFirstLimit(lines, flags) {
  return Math.min(MAX_FIRST_LINES, findFlagLine(lines, flags) + 1 + LINES_PER_PAGE);
}

export function getLineWindow(lines, flags, expanded, limit) {
  if (expanded) return { start: 0, end: Math.min(limit, lines.length) };
  const hit = findFlagLine(lines, flags);
  const last = Math.max(0, lines.length - COLLAPSED_LINES);
  const start = Math.min(last, Math.max(0, hit - 1));
  return { start, end: Math.min(lines.length, start + COLLAPSED_LINES) };
}

export function hasInvisible(text) {
  return String(text ?? '').search(INVISIBLE_RE) >= 0;
}

export function buildReportName(submission) {
  const base = safeDownloadName(submission?.filename, 'result').replace(/\.[^.]+$/, '');
  return `${base || 'result'}-tartarus-report.json`;
}

export function formatOffset(offset) {
  return `0x${Number(offset).toString(16).toUpperCase()}`;
}

export function formatDuration(ms) {
  if (!Number.isFinite(ms) || ms < 0) return '';
  if (ms < 100) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export function shortHash(hash) {
  return typeof hash === 'string' && hash.length > 16
    ? `${hash.slice(0, 8)}…${hash.slice(-6)}`
    : (hash ?? '');
}

export function formatMime(mime) {
  if (typeof mime !== 'string' || !mime.includes('/')) return '';
  return mime.split('/')[1].replace(/^(x|vnd)[-.]/, '').toUpperCase();
}

export function getUploadName(state) {
  return typeof state?.fileName === 'string' ? state.fileName : '';
}

export function getResultTitle(submission) {
  const format = formatMime(submission?.mime);
  return revealInvisible(
    submission?.filename || (format ? `${format} image` : 'Analysis result'),
  );
}

export function formatTimeLeft(expiresAt, now) {
  const left = Date.parse(expiresAt) - now;
  if (!Number.isFinite(left)) return '';
  if (left <= 0) return 'Being deleted now';
  const minutes = Math.ceil(left / 60_000);
  const hours = Math.floor(minutes / 60);
  return hours > 0 ? `Deleted in ${hours} h ${minutes % 60} min` : `Deleted in ${minutes} min`;
}

export function buildShareUrl(origin, submissionId, tab) {
  const url = new URL(`/result/${encodeURIComponent(submissionId)}`, origin);
  if (tab) url.searchParams.set('tab', tab);
  return url.href;
}
