/**
 * Regex matching common CTF flag formats while avoiding generic JSON/object braces.
 */
export const FLAG_PATTERN = /\b(TARTARUS|flag|FLAG|ctf|CTF|picoCTF|HTB|DUCTF|DEFCON|[A-Z][A-Z0-9_]{1,15})\{[^}\r\n]{1,160}\}/g;

export const VALID_STAMP_STATUSES = ['found', 'nothing', 'error', 'timeout', 'skipped'];

const TOOL_CATALOG = {
  file_size: { title: 'File metadata', command: 'file' },
  file: { title: 'File type', command: 'file' },
  exif_strings: { title: 'Metadata & strings', command: 'exiftool + strings' },
  exiftool: { title: 'Metadata', command: 'exiftool' },
  strings: { title: 'Readable text', command: 'strings -n 6' },
  pngcheck: { title: 'Chunks & CRCs', command: 'pngcheck' },
  zsteg: { title: 'LSB patterns', command: 'zsteg' },
  bitplanes: { title: 'Bit planes', command: '32 planes' },
  binwalk: { title: 'Embedded files', command: 'binwalk' },
  carving: { title: 'File carving', command: 'binwalk + foremost' },
  steghide: { title: 'Passphrase extract', command: 'steghide' },
  outguess: { title: 'DCT extract', command: 'outguess' },
  jsteg: { title: 'JPEG LSB extract', command: 'jsteg' },
};

/**
 * Format duration in milliseconds cleanly (e.g. 42 ms, 0.4 s, 60.0 s).
 */
export function formatDurationMs(durationMs) {
  if (!Number.isFinite(durationMs) || durationMs < 0) return null;
  if (durationMs === 0) return '0 ms';
  if (durationMs < 100) return `${Math.round(durationMs)} ms`;
  return `${(durationMs / 1000).toFixed(1)} s`;
}

/**
 * Format byte sizes consistently with the Upload screen.
 */
export function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return null;
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb >= 100 ? Math.round(kb) : kb.toFixed(1)} KB`;
  const mb = kb / 1024;
  return `${mb.toFixed(1)} MB`;
}

/**
 * Extract unique CTF flag strings from arbitrary nested strings/objects.
 */
export function extractFlagsFromText(text) {
  if (typeof text !== 'string' || !text) return [];
  const matches = text.match(new RegExp(FLAG_PATTERN.source, 'g')) || [];
  return [...new Set(matches)];
}

/**
 * Split a single line into highlighted flag and normal segments for safe JSX rendering.
 */
export function splitLineFlagSegments(line) {
  if (typeof line !== 'string' || !line) {
    return [{ text: '', isFlag: false }];
  }
  const regex = new RegExp(FLAG_PATTERN.source, 'g');
  const segments = [];
  let lastIndex = 0;
  let match;

  while ((match = regex.exec(line)) !== null) {
    if (match.index > lastIndex) {
      segments.push({ text: line.slice(lastIndex, match.index), isFlag: false });
    }
    segments.push({ text: match[0], isFlag: true });
    lastIndex = regex.lastIndex;
    if (match[0].length === 0) {
      regex.lastIndex += 1;
    }
  }

  if (lastIndex < line.length) {
    segments.push({ text: line.slice(lastIndex), isFlag: false });
  }

  return segments.length > 0 ? segments : [{ text: line, isFlag: false }];
}

/**
 * Build structured monospace output lines, flags, and preview slices from a ToolResult.
 */
export function formatToolOutput(result) {
  const outputObj = result?.output;
  let rawText = '';

  if (typeof outputObj === 'string') {
    rawText = outputObj;
  } else if (outputObj && typeof outputObj === 'object') {
    if (typeof outputObj.text === 'string' && outputObj.text.trim()) {
      rawText = outputObj.text;
    } else {
      const filtered = { ...outputObj };
      delete filtered.analyzer_status;
      if (Object.keys(filtered.meta || {}).length === 0) {
        delete filtered.meta;
      }
      if (filtered.text === '') {
        delete filtered.text;
      }
      if (Object.keys(filtered).length > 0) {
        try {
          rawText = JSON.stringify(filtered, null, 2);
        } catch {
          rawText = '';
        }
      }
    }
  }

  const normalizedText = rawText.replace(/\r\n/g, '\n').replace(/\n+$/, '');
  const lines = normalizedText ? normalizedText.split('\n') : [];
  const metaFlags = Array.isArray(outputObj?.meta?.flags)
    ? outputObj.meta.flags.filter((item) => typeof item === 'string' && item.trim())
    : [];

  const lineFlags = lines.flatMap((line) => extractFlagsFromText(line));
  const summaryFlags = extractFlagsFromText(result?.summary || '');
  const detectedFlags = [...new Set([...metaFlags, ...summaryFlags, ...lineFlags])];

  const flaggedLineNumbers = new Set();
  lines.forEach((line, index) => {
    const hasRegexFlag = extractFlagsFromText(line).length > 0;
    const hasMetaFlag = metaFlags.some((flag) => line.includes(flag));
    if (hasRegexFlag || hasMetaFlag) {
      flaggedLineNumbers.add(index + 1);
    }
  });

  return {
    text: normalizedText,
    lines,
    lineCount: lines.length,
    isLong: lines.length > 10 || normalizedText.length > 600,
    detectedFlags,
    flaggedLineNumbers,
  };
}

/**
 * Resolve the 5 domain status stamps ('found', 'nothing', 'error', 'timeout', 'skipped')
 * or 'running' from the backend ToolResult contract (`status` + `output.analyzer_status`).
 */
export function resolveAnalyzerStatus(result, parsedOutput) {
  const explicit =
    (typeof result?.output?.analyzer_status === 'string' && result.output.analyzer_status.toLowerCase()) ||
    (typeof result?.analyzer_status === 'string' && result.analyzer_status.toLowerCase()) ||
    null;

  if (explicit && (VALID_STAMP_STATUSES.includes(explicit) || explicit === 'running' || explicit === 'queued')) {
    return explicit;
  }

  const rawStatus = typeof result?.status === 'string' ? result.status.toLowerCase() : 'error';
  if (rawStatus === 'skipped') return 'skipped';

  if (rawStatus === 'error') {
    const combined = `${result?.summary || ''} ${parsedOutput?.text || ''}`.toLowerCase();
    if (/\btimed?\s*out\b|\btimeout\b|\bdeadline\b/.test(combined)) {
      return 'timeout';
    }
    return 'error';
  }

  if (VALID_STAMP_STATUSES.includes(rawStatus) || rawStatus === 'running' || rawStatus === 'queued') {
    return rawStatus;
  }

  if (rawStatus === 'ok' || rawStatus === 'completed' || rawStatus === 'done') {
    if (
      parsedOutput?.detectedFlags?.length > 0 ||
      (Array.isArray(result?.files) && result.files.length > 0) ||
      Boolean(result?.output?.meta?.anomaly) ||
      Boolean(result?.output?.meta?.findings_count > 0)
    ) {
      return 'found';
    }
    return 'nothing';
  }

  return 'error';
}

/**
 * Return human-readable display metadata for an analyzer tool name.
 */
export function getToolDisplayMeta(toolName) {
  const raw = typeof toolName === 'string' ? toolName : 'analyzer';
  const catalogHit = TOOL_CATALOG[raw];
  if (catalogHit) {
    return {
      title: catalogHit.title,
      command: catalogHit.command,
      rawTool: raw,
    };
  }

  const title = raw
    .replace(/[_.-]+/g, ' ')
    .replace(/\b\w/g, (ch) => ch.toUpperCase());

  return {
    title,
    command: raw,
    rawTool: raw,
  };
}

/**
 * Normalize raw ToolResult array into enriched view models for ResultSummaryHeader, ToolsPanel, and ToolCard.
 */
export function normalizeToolResults(results) {
  if (!Array.isArray(results)) return [];
  return results.map((result, index) => {
    const output = formatToolOutput(result);
    const stampStatus = resolveAnalyzerStatus(result, output);
    const display = getToolDisplayMeta(result?.tool);
    return {
      ...result,
      id: result?.tool || `tool-${index}`,
      stampStatus,
      display,
      outputInfo: output,
      files: Array.isArray(result?.files) ? result.files : [],
      durationLabel: formatDurationMs(result?.duration_ms),
    };
  });
}

/**
 * Build a safe artifact download URL matching GET /api/submissions/{id}/files/{file_path:path}.
 */
export function buildArtifactDownloadUrl(submissionId, relativePath) {
  if (!submissionId || !relativePath) return '#';
  const encodedPath = String(relativePath)
    .split('/')
    .filter(Boolean)
    .map((segment) => encodeURIComponent(segment))
    .join('/');
  return `/api/submissions/${encodeURIComponent(submissionId)}/files/${encodedPath}`;
}

export const SUBMISSION_FILENAMES_STORAGE_KEY = 'tartarus:submission-filenames';
const MAX_LOCAL_FILENAMES = 50;

function getDefaultSessionStorage() {
  if (typeof window === 'undefined') return null;
  try {
    return window.sessionStorage || null;
  } catch {
    return null;
  }
}

/**
 * Persist an uploaded filename in sessionStorage scoped strictly to this browser session.
 */
export function saveLocalSubmissionFilename(
  submissionId,
  filename,
  storage = getDefaultSessionStorage(),
) {
  if (!storage || typeof submissionId !== 'string' || !submissionId.trim()) return;
  if (typeof filename !== 'string' || !filename.trim()) return;

  try {
    const raw = storage.getItem(SUBMISSION_FILENAMES_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    const map = parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? { ...parsed } : {};
    delete map[submissionId];
    map[submissionId] = filename.trim();

    const entries = Object.entries(map);
    const trimmed =
      entries.length > MAX_LOCAL_FILENAMES
        ? Object.fromEntries(entries.slice(entries.length - MAX_LOCAL_FILENAMES))
        : map;

    storage.setItem(SUBMISSION_FILENAMES_STORAGE_KEY, JSON.stringify(trimmed));
  } catch {
    // Ignore storage quota / privacy mode errors gracefully.
  }
}

/**
 * Retrieve the uploader's local filename from sessionStorage (returns null for shared links).
 */
export function getLocalSubmissionFilename(
  submissionId,
  storage = getDefaultSessionStorage(),
) {
  if (!storage || typeof submissionId !== 'string' || !submissionId.trim()) return null;
  try {
    const raw = storage.getItem(SUBMISSION_FILENAMES_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    const value = parsed?.[submissionId];
    return typeof value === 'string' && value.trim() ? value.trim() : null;
  } catch {
    return null;
  }
}

/**
 * Extract summary metadata (filename, mime, dimensions, size, sha256, expiry)
 * strictly from uploader session state + top-level submission API fields.
 * Shared reports never expose another uploader's filename and use a neutral fallback.
 */
export function extractSubmissionSummaryMeta(submission, submissionId, options = {}) {
  const { localFilename = null, allowSubmissionFilename = false } = options;

  if (submission?.status === 'expired') {
    return {
      filename: 'Expired submission',
      fileTypeLabel: null,
      sizeLabel: null,
      dimensions: null,
      sha256: null,
      shortSha256: null,
      expiresLabel: 'Expired',
      previewUrl: null,
    };
  }

  const sessionName =
    typeof localFilename === 'string' && localFilename.trim() ? localFilename.trim() : null;
  const demoName =
    allowSubmissionFilename &&
    typeof submission?.filename === 'string' &&
    submission.filename.trim()
      ? submission.filename.trim()
      : null;

  const filename = sessionName || demoName || 'Shared submission';

  const mime =
    (typeof submission?.mime === 'string' && submission.mime.trim()) ||
    (typeof submission?.file_type === 'string' && submission.file_type.trim()) ||
    null;

  const sizeBytes =
    Number.isFinite(submission?.size) && submission.size >= 0
      ? submission.size
      : Number.isFinite(submission?.file_size) && submission.file_size >= 0
        ? submission.file_size
        : null;

  const width = submission?.width;
  const height = submission?.height;
  const dimensions =
    (typeof submission?.dimensions === 'string' && submission.dimensions.trim()) ||
    (Number.isFinite(width) && Number.isFinite(height) ? `${width} × ${height}` : null);

  const sha256 =
    (typeof submission?.sha256 === 'string' && submission.sha256.trim()) || null;

  let expiresLabel = null;
  if (submission?.status === 'expired') {
    expiresLabel = 'Expired';
  } else if (typeof submission?.expires_in === 'string' && submission.expires_in) {
    expiresLabel = submission.expires_in;
  } else if (submission?.expires_at) {
    const diffMs = new Date(submission.expires_at).getTime() - Date.now();
    if (Number.isFinite(diffMs)) {
      if (diffMs <= 0) {
        expiresLabel = 'Expired';
      } else {
        const totalMins = Math.floor(diffMs / 60000);
        const hours = Math.floor(totalMins / 60);
        const mins = totalMins % 60;
        expiresLabel = hours > 0 ? `Deleted in ${hours} h ${mins} min` : `Deleted in ${mins} min`;
      }
    }
  }

  return {
    filename,
    fileTypeLabel: mime,
    sizeLabel: sizeBytes !== null ? formatBytes(sizeBytes) : null,
    dimensions,
    sha256,
    shortSha256: sha256 && sha256.length > 16 ? `${sha256.slice(0, 8)}…${sha256.slice(-6)}` : sha256,
    expiresLabel,
    previewUrl: submission?.previewUrl || null,
  };
}

function formatToolList(items) {
  if (!Array.isArray(items) || items.length === 0) return 'analyzers';
  if (items.length === 1) return items[0];
  if (items.length === 2) return `${items[0]} and ${items[1]}`;
  return `${items.slice(0, -1).join(', ')}, and ${items[items.length - 1]}`;
}

function formatPartialBreakdown(counts) {
  const parts = [];
  if (counts.nothing > 0) parts.push(`${counts.nothing} clean`);
  if (counts.skipped > 0) parts.push(`${counts.skipped} skipped`);
  if (counts.timeout > 0) parts.push(`${counts.timeout} timeout`);
  if (counts.error > 0) parts.push(`${counts.error} error`);
  return parts.join(', ');
}

/**
 * Compute overall submission verdict, status counts, detected flags, and BitPlane spotlight info.
 */
export function computeOverallVerdict(submission, normalizedTools) {
  const counts = {
    found: 0,
    nothing: 0,
    error: 0,
    timeout: 0,
    skipped: 0,
    running: 0,
  };

  const flagSources = new Map();

  for (const tool of normalizedTools) {
    if (tool.stampStatus in counts) {
      counts[tool.stampStatus] += 1;
    }
    for (const flag of tool.outputInfo.detectedFlags) {
      if (!flagSources.has(flag)) {
        flagSources.set(flag, new Set());
      }
      flagSources.get(flag).add(tool.tool);
    }
  }

  const detectedFlags = Array.from(flagSources.entries()).map(([flag, toolsSet]) => ({
    flag,
    tools: Array.from(toolsSet),
  }));

  const isPending = submission?.status === 'queued' || submission?.status === 'running';
  const isFailed = submission?.status === 'failed';
  const isExpired = submission?.status === 'expired';
  const bitplanesTool = normalizedTools.find((t) => t.tool === 'bitplanes') || null;
  const totalTools = Math.max(submission?.total_tools || 0, normalizedTools.length);

  let kind = 'clean';
  let label = 'Nothing found';
  let sealWord = 'Clean';
  let description =
    counts.skipped > 0
      ? `All ${counts.nothing} active analyzers reported no hidden payloads (${counts.skipped} skipped).`
      : `All ${counts.nothing} completed analyzers reported no hidden payloads.`;

  if (isPending) {
    kind = 'running';
    label = submission.status === 'queued' ? 'Queued for analysis' : 'Analysis in progress';
    sealWord = `${submission.progress ?? 0}%`;
    description = `${submission.completed_tools ?? normalizedTools.length} of ${totalTools || '…'} tools finished. Results stream in automatically.`;
  } else if (isFailed) {
    if (detectedFlags.length > 0) {
      kind = 'captured';
      label =
        detectedFlags.length === 1
          ? 'Flag found (partial failure)'
          : `${detectedFlags.length} flags found (partial failure)`;
      sealWord = 'Captured';
      const toolsList = formatToolList(detectedFlags[0].tools);
      description = `Flag pattern detected by ${toolsList}, though the submission failed before completing all analyzers.`;
    } else if (counts.found > 0) {
      kind = 'findings';
      label = 'Findings detected (partial failure)';
      sealWord = 'Findings';
      description = `${counts.found} of ${normalizedTools.length} completed analyzers surfaced anomalies before the submission failed.`;
    } else if (normalizedTools.length === 0) {
      kind = 'error';
      label = 'Analysis failed';
      sealWord = 'Failed';
      description = 'The analysis pipeline stopped before tools could complete.';
    } else {
      const breakdown = formatPartialBreakdown(counts);
      kind = 'error';
      label = 'Analysis failed (partial results)';
      sealWord = 'Failed';
      description = `The submission failed before completing all analyzers (${breakdown || `${normalizedTools.length} recorded`}).`;
    }
  } else if (isExpired) {
    kind = 'expired';
    label = 'Submission expired';
    sealWord = 'Expired';
    description = 'Files and results for this submission were deleted after retention expiry.';
  } else if (normalizedTools.length === 0) {
    kind = 'empty';
    label = 'No tool results';
    sealWord = 'Empty';
    description = 'This submission has no recorded tool outputs.';
  } else if (detectedFlags.length > 0) {
    kind = 'captured';
    label = detectedFlags.length === 1 ? 'Flag found' : `${detectedFlags.length} flags found`;
    sealWord = 'Captured';
    const toolsList = formatToolList(detectedFlags[0].tools);
    description = `Flag pattern detected by ${toolsList}. Verify extracted evidence and artifacts below.`;
  } else if (counts.found > 0) {
    kind = 'findings';
    label = 'Findings detected';
    sealWord = 'Findings';
    description = `${counts.found} of ${normalizedTools.length} analyzers surfaced anomalies worth inspecting.`;
  } else if (counts.skipped === normalizedTools.length) {
    kind = 'skipped';
    label = 'All tools skipped';
    sealWord = 'Skipped';
    description = `All ${normalizedTools.length} analyzers were skipped for this submission.`;
  } else if (counts.error > 0 || counts.timeout > 0) {
    kind = 'warning';
    label = 'Completed with warnings';
    sealWord = 'Review';
    description = `${counts.nothing} clean, ${counts.timeout} timeout, ${counts.error} error, ${counts.skipped} skipped.`;
  }

  if (submission?.verdict && typeof submission.verdict === 'string') {
    label = submission.verdict;
  }

  return {
    kind,
    label,
    sealWord,
    sealSub: isPending
      ? `${submission?.completed_tools ?? normalizedTools.length}/${totalTools || '?'} tools`
      : `${counts.found} of ${normalizedTools.length || 0} tools`,
    description,
    counts,
    detectedFlags,
    primaryFlag: detectedFlags[0] || null,
    bitplanesTool,
    totalFiles: normalizedTools.reduce((sum, t) => sum + t.files.length, 0),
  };
}

/**
 * Extract offset / finding rows from tool outputs for the modular Hex tab.
 */
export function extractHexHighlights(normalizedTools) {
  const highlights = [];
  const offsetRegex = /\b0x[0-9a-fA-F]{1,8}\b/g;

  for (const tool of normalizedTools) {
    for (const line of tool.outputInfo.lines) {
      const matches = line.match(offsetRegex);
      if (matches && matches.length > 0) {
        highlights.push({
          tool: tool.tool,
          offset: matches[0],
          line: line.trim(),
          hasFlag: extractFlagsFromText(line).length > 0,
        });
      }
    }
  }
  return highlights.slice(0, 24);
}

/**
 * Build realistic deterministic demo submissions covering all 5 tool statuses
 * (found, nothing, error, timeout, skipped) as well as 0 and 20 tool stress scenarios.
 */
export function buildDemoSubmission(submissionId, scenario = 'standard', previewUrl = null) {
  const baseHeader = {
    submission_id: submissionId || 'tar_demo_215',
    status: 'done',
    progress: 100,
    filename: 'challenge.png',
    mime: 'image/png',
    size: 456719,
    width: 512,
    height: 512,
    sha256: '565a7b56c8e4d12f907c391ba2d640d84e9a4f70f03e2f5b1c2d3e4f5a5ba0cc',
    expires_in: 'Deleted in 23 h 41 min',
    previewUrl,
  };

  if (scenario === 'empty') {
    return {
      ...baseHeader,
      filename: 'blank-scan.png',
      completed_tools: 0,
      total_tools: 0,
      results: [],
    };
  }

  const standardResults = [
    {
      submission_id: baseHeader.submission_id,
      tool: 'binwalk',
      status: 'ok',
      summary:
        'A ZIP archive sits after the image ends. It holds flag.txt (25 bytes), stored without compression at offset 0x6F80F.',
      output: {
        analyzer_status: 'found',
        text: [
          'Scan Time:     2026-12-31 04:10:12',
          'Target File:   /uploads/565a7b56.bin',
          'MD5 Checksum:  9f4b211a819e57d2cf019aa8e94b1e02',
          '',
          'DECIMAL       HEXADECIMAL     DESCRIPTION',
          '--------------------------------------------------------------------------------',
          '0             0x0             PNG image, 512 x 512, 8-bit/color RGBA, non-interlaced',
          '41            0x29            Zlib compressed data, default compression',
          '456719        0x6F80F         Zip archive data, at least v2.0 to extract, name: flag.txt',
          '456760        0x6F835         Extracted flag marker: TARTARUS{z1p_4ft3r_13nd}',
          '456835        0x6F883         End of Zip archive, footer length: 22',
          '456857        0x6F899         Trailing EOF check complete (138 bytes appended)',
        ].join('\n'),
        meta: {
          flags: ['TARTARUS{z1p_4ft3r_13nd}'],
          offset_hex: '0x6F80F',
          format: 'PNG',
          color_type: 'RGBA',
          width: 512,
          height: 512,
        },
      },
      files: ['carved/flag.txt', 'carved/after-iend.zip'],
      duration_ms: 1900,
    },
    {
      submission_id: baseHeader.submission_id,
      tool: 'strings',
      status: 'ok',
      summary:
        'Readable ASCII sequence found near trailing ZIP payload containing candidate flag TARTARUS{z1p_4ft3r_13nd}.',
      output: {
        analyzer_status: 'found',
        text: [
          '0x000021  tEXtComment',
          '0x00002D  look deeper than the pixels',
          '0x000050  tEXtSoftware',
          '0x00005D  tartarus-sample-gen',
          '0x06F80F  PK\\x03\\x04',
          '0x06F82D  flag.txt',
          '0x06F835  TARTARUS{z1p_4ft3r_13nd}',
          '0x06F87C  flag.txt',
          '0x06F88A  PK\\x05\\x06',
        ].join('\n'),
        meta: { flags: ['TARTARUS{z1p_4ft3r_13nd}'] },
      },
      files: [],
      duration_ms: 320,
    },
    {
      submission_id: baseHeader.submission_id,
      tool: 'bitplanes',
      status: 'ok',
      summary:
        'Plane R0 exhibits structured low-entropy scanlines rather than white noise; visual inspection reveals embedded text.',
      output: {
        analyzer_status: 'found',
        text: [
          'Channel R bit 0: entropy 0.142 bits/px (non-random pixel alignment detected)',
          'OCR candidate: TARTARUS{b1t_p14n3s_t3ll_4ll}',
          'Remaining 31 planes: uniform random noise distribution (entropy 0.994 - 1.000)',
        ].join('\n'),
        meta: {
          highlight_plane: 'R0',
          planes_generated: 32,
          flags: ['TARTARUS{b1t_p14n3s_t3ll_4ll}'],
        },
      },
      files: ['bitplanes/bit-planes.zip'],
      duration_ms: 4600,
    },
    {
      submission_id: baseHeader.submission_id,
      tool: 'exif_strings',
      status: 'ok',
      summary:
        'A tEXt Comment chunk reads like a hint ("look deeper than the pixels"). No camera EXIF or GPS tags.',
      output: {
        analyzer_status: 'found',
        text: [
          'File Name                       : challenge.png',
          'MIME Type                       : image/png',
          'Image Width                     : 512',
          'Image Height                    : 512',
          'Bit Depth                       : 8',
          'Color Type                      : RGB with Alpha',
          'Comment                         : look deeper than the pixels',
          'Software                        : tartarus-sample-gen',
        ].join('\n'),
        meta: { hint: 'look deeper than the pixels' },
      },
      files: [],
      duration_ms: 410,
    },
    {
      submission_id: baseHeader.submission_id,
      tool: 'pngcheck',
      status: 'ok',
      summary:
        'All PNG chunk CRCs passed, followed by 139 trailing bytes appended after the IEND terminator chunk.',
      output: {
        analyzer_status: 'found',
        text: [
          'OK: challenge.png (512x512, 32-bit RGB+alpha, non-interlaced, 92.4%).',
          'Chunk summary: IHDR @ 0x000008, tEXt @ 0x000021, 7x IDAT @ 0x000078, IEND @ 0x06F803',
          'Warning: 139 bytes of additional data found after IEND chunk (offset 0x06F80F).',
        ].join('\n'),
        meta: { trailing_bytes: 139 },
      },
      files: [],
      duration_ms: 210,
    },
    {
      submission_id: baseHeader.submission_id,
      tool: 'zsteg',
      status: 'error',
      summary:
        'Stopped after 60 s while scanning b1,rgba,lsb,xy on dense RGBA buffers. Other analyzers remain unaffected.',
      output: {
        analyzer_status: 'timeout',
        text: [
          '[zsteg] starting exhaustive channel scan: b1, b2, b4 across lsb/msb',
          '[zsteg] tested imagedata, extdata, b1,r,lsb,xy (0 hits)',
          '[zsteg] scanning b1,rgba,lsb,xy ...',
          'ERROR: Subprocess exceeded per-tool budget of 60.0s (SIGTERM sent).',
        ].join('\n'),
        meta: { timeout_seconds: 60 },
      },
      files: [],
      duration_ms: 60000,
    },
    {
      submission_id: baseHeader.submission_id,
      tool: 'steghide',
      status: 'error',
      summary:
        'Encrypted payload header check returned non-zero exit code: wrong passphrase or corrupted embed table.',
      output: {
        analyzer_status: 'error',
        text: [
          'steghide extract -sf /uploads/565a7b56.bin -p [redacted]',
          'steghide: could not extract any data with that passphrase!',
          'exit status 1',
        ].join('\n'),
        meta: { exit_code: 1 },
      },
      files: [],
      duration_ms: 140,
    },
    {
      submission_id: baseHeader.submission_id,
      tool: 'file_size',
      status: 'ok',
      summary: 'Header bytes match PNG signature 89 50 4E 47 0D 0A 1A 0A. File integrity intact.',
      output: {
        analyzer_status: 'nothing',
        text: 'PNG image data, 512 x 512, 8-bit/color RGBA, non-interlaced (456,719 bytes)',
        meta: {},
      },
      files: [],
      duration_ms: 95,
    },
    {
      submission_id: baseHeader.submission_id,
      tool: 'outguess',
      status: 'skipped',
      summary: 'outguess operates on JPEG DCT coefficients and PPM streams only, so it did not run on this PNG.',
      output: {
        analyzer_status: 'skipped',
        text: '',
        meta: { reason: 'Unsupported MIME type: image/png' },
      },
      files: [],
      duration_ms: 0,
    },
  ];

  if (scenario !== 'twenty') {
    return {
      ...baseHeader,
      completed_tools: standardResults.length,
      total_tools: standardResults.length,
      results: standardResults,
    };
  }

  // Generate 20 deterministic tool entries spanning all 5 statuses + long multi-line output
  const extraTools = [
    ['carving', 'ok', 'found', 'Recovered 2 embedded streams via Foremost fallback carving.', 2450],
    ['palette_audit', 'ok', 'nothing', 'No indexed PLTE palette chunk present in 32-bit RGBA PNG.', 120],
    ['entropy_scan', 'ok', 'found', 'Sharp Shannon entropy spike (7.99 b/B) detected at byte 0x6F80F.', 840],
    ['icc_profile', 'skipped', 'skipped', 'No embedded iCCP colour profile chunk detected.', 0],
    ['alpha_histogram', 'ok', 'nothing', 'Alpha channel values are uniformly 0xFF across 99.8% of pixels.', 310],
    ['zlib_inflate', 'ok', 'found', 'Verified 7 IDAT deflate streams; 139 trailing non-IDAT bytes mapped.', 530],
    ['jsteg', 'skipped', 'skipped', 'JSteg supports JPEG files only.', 0],
    ['f5_probe', 'skipped', 'skipped', 'F5 DCT analysis requires JPEG quantisation tables.', 0],
    ['chi_square', 'ok', 'nothing', 'Chi-square LSB statistical test p-value = 0.04 (within natural noise).', 690],
    ['deep_carve', 'error', 'timeout', 'Timed out after 60 s scanning nested archive signatures across trailing buffer.', 60000],
    ['stegsolve_xor', 'error', 'error', 'Worker subprocess exited unexpectedly (exit code 2): unsupported channel mask.', 480],
  ].map(([tool, status, analyzerStatus, summary, durationMs], idx) => {
    const longLines =
      idx === 2
        ? Array.from({ length: 28 }, (_, i) =>
            i === 18
              ? `0x06F835  WINDOW_${String(i + 1).padStart(2, '0')}  entropy=7.991  marker=TARTARUS{z1p_4ft3r_13nd}`
              : `0x${(i * 16384).toString(16).padStart(6, '0').toUpperCase()}  WINDOW_${String(i + 1).padStart(2, '0')}  entropy=${(7.1 + ((i * 7) % 8) * 0.09).toFixed(3)}  nominal`,
          ).join('\n')
        : `${summary}\nStatus: ${analyzerStatus.toUpperCase()} (${durationMs} ms)`;

    return {
      submission_id: baseHeader.submission_id,
      tool,
      status,
      summary,
      output: {
        analyzer_status: analyzerStatus,
        text: longLines,
        meta: {},
      },
      files: [],
      duration_ms: durationMs,
    };
  });

  const allTwenty = [...standardResults, ...extraTools];
  return {
    ...baseHeader,
    completed_tools: allTwenty.length,
    total_tools: allTwenty.length,
    results: allTwenty,
  };
}
