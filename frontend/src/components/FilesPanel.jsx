import { useState } from 'react';
import { Download, FileDown, FileJson, Loader2, ShieldAlert } from 'lucide-react';
import { formatBytes } from './uploadHelpers';
import {
  buildReportName,
  collectFiles,
  getToolTitle,
  plural,
  revealInvisible,
} from '../lib/analysisResult';
import { fetchArtifact, saveBlob, saveReport } from '../lib/downloads';

const FILES_SHOWN = 5;

function FileRow({ icon, name, detail, busy, error, onDownload }) {
  const Icon = icon;

  return (
    <li className="result-file">
      <span className="result-file-icon">
        <Icon className="h-4 w-4" aria-hidden="true" />
      </span>
      <div className="min-w-0 flex-1">
        <b>{name}</b>
        <span>{detail}</span>
        {error && (
          <span role="alert" className="text-crimson">
            {error}
          </span>
        )}
      </div>
      <button
        type="button"
        onClick={onDownload}
        disabled={busy}
        aria-label={`Download ${name}`}
        className="btn btn-outline btn-sm"
      >
        {busy ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        ) : (
          <Download className="h-3.5 w-3.5" aria-hidden="true" />
        )}
        <span className="result-file-label">Download</span>
      </button>
    </li>
  );
}

function ArtifactRow({ file, onRateLimit }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function download() {
    setBusy(true);
    setError('');
    try {
      saveBlob(await fetchArtifact(file.url), file.name);
    } catch (failure) {
      if (!failure.rateLimit || !onRateLimit?.(failure.rateLimit, download)) {
        setError(failure.message);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <FileRow
      icon={FileDown}
      name={file.name}
      detail={
        file.size === undefined
          ? revealInvisible(file.path)
          : `${formatBytes(file.size)}, ${revealInvisible(file.path)}`
      }
      busy={busy}
      error={error}
      onDownload={download}
    />
  );
}

function FileGroup({ tool, files, onRateLimit }) {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? files : files.slice(0, FILES_SHOWN);

  return (
    <section className="result-list">
      <h3>
        {getToolTitle(tool)} <code>{tool}</code>
      </h3>
      <ul>
        {shown.map((file) => (
          <ArtifactRow key={file.path} file={file} onRateLimit={onRateLimit} />
        ))}
      </ul>
      {files.length > FILES_SHOWN && (
        <button
          type="button"
          aria-expanded={showAll}
          onClick={() => setShowAll((current) => !current)}
          className="btn btn-ghost btn-sm my-2"
        >
          {showAll ? 'Show fewer files' : `Show all ${plural(files.length, 'file')}`}
        </button>
      )}
    </section>
  );
}

export default function FilesPanel({ submission, submissionId, onRateLimit }) {
  const groups = collectFiles(submission.results, submissionId);

  return (
    <div className="space-y-4">
      {groups.map((group) => (
        <FileGroup key={group.tool} {...group} onRateLimit={onRateLimit} />
      ))}
      <section className="result-list">
        <h3>Report</h3>
        <ul>
          <FileRow
            icon={FileJson}
            name={buildReportName(submission)}
            detail="Every tool's raw output"
            onDownload={() => saveReport(submission, buildReportName(submission))}
          />
        </ul>
      </section>
      <p className="result-note flex items-center gap-2.5">
        <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
        These files came out of an untrusted image. Check them in a sandbox before you open them.
      </p>
    </div>
  );
}
