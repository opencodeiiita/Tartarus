import { useState } from 'react';
import { Clock, Download, Image as ImageIcon, Link2, Upload } from 'lucide-react';
import { Link } from 'react-router-dom';
import CopyButton from './CopyButton';
import { formatBytes } from './uploadHelpers';
import { useNow } from '../hooks/useNow';
import {
  buildReportName,
  formatMime,
  formatTimeLeft,
  getDimensions,
  getPlaneUrl,
  getResultTitle,
  shortHash,
} from '../lib/analysisResult';
import { saveReport } from '../lib/downloads';
import { ROUTES } from '../lib/routes';

function Thumbnail({ src }) {
  const [failedSrc, setFailedSrc] = useState(null);

  if (!src || failedSrc === src) {
    return (
      <div className="result-thumb">
        <ImageIcon className="h-7 w-7" aria-hidden="true" />
      </div>
    );
  }
  return (
    <img
      src={src}
      alt="Black and white preview of the image"
      className="result-thumb"
      onError={() => setFailedSrc(src)}
    />
  );
}

export default function ResultHeader({ submission, submissionId, shareUrl, children }) {
  const { mime, size, sha256, expires_at: expiresAt, results } = submission;
  const now = useNow(expiresAt ? 30_000 : null);
  const facts = [
    formatMime(mime),
    getDimensions(results),
    Number.isFinite(size) ? formatBytes(size) : '',
  ].filter(Boolean);
  const name = getResultTitle(submission);
  const timeLeft = formatTimeLeft(expiresAt, now);

  return (
    <header className="result-head">
      <Thumbnail src={getPlaneUrl(results, submissionId, 'r_bit_7')} />

      <div className="min-w-0">
        <h1 title={name}>{name}</h1>
        <div className="result-pills">
          {facts.map((fact) => (
            <span key={fact} className="result-pill">
              {fact}
            </span>
          ))}
          {sha256 && (
            <span className="result-pill">
              <span className="text-ink-muted">SHA-256</span>
              <code title={sha256}>{shortHash(sha256)}</code>
              <CopyButton value={sha256} label="Copy SHA-256" className="result-pill-button" />
            </span>
          )}
          {timeLeft && (
            <span className="result-pill">
              <Clock className="h-3.5 w-3.5" aria-hidden="true" />
              {timeLeft}
            </span>
          )}
          {children}
        </div>
      </div>

      <div className="result-actions">
        <CopyButton
          value={shareUrl}
          icon={Link2}
          title="Anyone with this link can open the result until it is deleted"
          className="btn btn-outline btn-sm"
        >
          Copy share link
        </CopyButton>
        <Link to={ROUTES.UPLOAD} className="btn btn-outline btn-sm">
          <Upload className="h-3.5 w-3.5" aria-hidden="true" />
          New image
        </Link>
        <button
          type="button"
          onClick={() => saveReport(submission, buildReportName(submission))}
          className="btn btn-secondary btn-sm"
        >
          <Download className="h-3.5 w-3.5" aria-hidden="true" />
          Report (JSON)
        </button>
      </div>
    </header>
  );
}
