import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  Check,
  Clock,
  Copy,
  FlaskConical,
  Layers,
  Loader2,
  Radio,
  Share2,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import { ROUTES } from '../../lib/routes';
import BrandMark from '../BrandMark';
import StatusStamp from './StatusStamp';

async function copyToClipboard(text) {
  if (!text) return false;
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * Renders the top file metadata bar, SHA-256 copy pill, Copy share link action,
 * and the Abyss captured-seal overall verdict banner.
 */
export default function ResultSummaryHeader({
  submissionId,
  summaryMeta,
  verdict,
  demoMode,
  demoScenario,
  onChangeDemoScenario,
  onExitDemo,
  onOpenBitPlanes,
  isPending,
  connectionMode,
  connectionLabel,
}) {
  const [copiedSha, setCopiedSha] = useState(false);
  const [copiedShare, setCopiedShare] = useState(false);
  const [copiedFlag, setCopiedFlag] = useState(false);

  const handleCopySha = async () => {
    if (!summaryMeta.sha256) return;
    if (await copyToClipboard(summaryMeta.sha256)) {
      setCopiedSha(true);
      window.setTimeout(() => setCopiedSha(false), 1800);
    }
  };

  const handleCopyShareLink = async () => {
    if (await copyToClipboard(window.location.href)) {
      setCopiedShare(true);
      window.setTimeout(() => setCopiedShare(false), 2000);
    }
  };

  const handleCopyPrimaryFlag = async () => {
    if (!verdict.primaryFlag?.flag) return;
    if (await copyToClipboard(verdict.primaryFlag.flag)) {
      setCopiedFlag(true);
      window.setTimeout(() => setCopiedFlag(false), 1800);
    }
  };

  const sealToneClass =
    verdict.kind === 'captured' || verdict.kind === 'findings' || verdict.kind === 'error'
      ? ''
      : verdict.kind === 'clean'
        ? ' is-clean'
        : verdict.kind === 'warning'
          ? ' is-warning'
          : ' is-muted';

  const hasBitPlanesLead =
    Boolean(verdict.bitplanesTool) &&
    (verdict.bitplanesTool.stampStatus === 'found' ||
      verdict.bitplanesTool.stampStatus === 'nothing');

  return (
    <div className="space-y-5">
      {/* Demo Mode Banner (when ?demo=1 is active) */}
      {demoMode && (
        <div
          role="region"
          aria-label="Demo controls"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-gold/40 bg-paper-raised px-4 py-3 text-xs"
        >
          <div className="flex flex-wrap items-center gap-2 text-ink">
            <FlaskConical className="h-4 w-4 text-gold" aria-hidden="true" />
            <span className="font-semibold">Demo Mode</span>
            <span className="text-ink-muted">
              Sample data showcasing all 5 tool stamps, flags, and tabs.
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {[
              { id: 'standard', label: 'All 5 states (9)' },
              { id: 'twenty', label: '20 tools' },
              { id: 'empty', label: '0 tools' },
            ].map((item) => (
              <button
                key={item.id}
                type="button"
                aria-pressed={demoScenario === item.id}
                onClick={() => onChangeDemoScenario?.(item.id)}
                className={`cursor-pointer rounded-md px-2.5 py-1 font-medium transition-colors ${
                  demoScenario === item.id
                    ? 'bg-crimson text-paper'
                    : 'bg-paper-high text-ink-muted hover:text-ink'
                }`}
              >
                {item.label}
              </button>
            ))}
            <button
              type="button"
              onClick={onExitDemo}
              className="btn btn-ghost btn-sm ml-1"
            >
              Exit demo
            </button>
          </div>
        </div>
      )}

      {/* Primary Summary Header */}
      <div className="tartarus-res-head">
        <div className="tartarus-res-thumb">
          {summaryMeta.previewUrl ? (
            <img
              src={summaryMeta.previewUrl}
              alt={summaryMeta.filename}
              className="h-full w-full object-cover"
            />
          ) : (
            <BrandMark className="h-10 w-10 text-crimson opacity-85" />
          )}
        </div>

        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="truncate font-sans text-2xl font-bold tracking-[-0.03em] text-ink sm:text-4xl">
              {summaryMeta.filename}
            </h1>
            {isPending && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-paper-high px-2.5 py-0.5 font-mono text-xs text-ink">
                <Loader2 className="h-3 w-3 animate-spin text-crimson" aria-hidden="true" />
                {verdict.sealWord}
              </span>
            )}
            {connectionLabel && (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-paper-raised px-2.5 py-0.5 font-mono text-xs text-ink-muted">
                <Radio
                  className={`h-3 w-3 ${
                    connectionMode === 'sse' ? 'text-green' : 'text-gold'
                  }`}
                  aria-hidden="true"
                />
                {connectionLabel}
              </span>
            )}
          </div>

          <div className="mt-2.5 flex flex-wrap gap-2">
            {summaryMeta.fileTypeLabel && (
              <span className="inline-flex h-[30px] items-center rounded-full border border-line bg-paper-raised px-3 text-xs font-medium text-ink">
                {summaryMeta.fileTypeLabel}
              </span>
            )}

            {summaryMeta.dimensions && (
              <span className="inline-flex h-[30px] items-center rounded-full border border-line bg-paper-raised px-3 font-mono text-xs tabular-nums text-ink">
                {summaryMeta.dimensions}
              </span>
            )}

            {summaryMeta.sizeLabel && (
              <span className="inline-flex h-[30px] items-center rounded-full border border-line bg-paper-raised px-3 font-mono text-xs tabular-nums text-ink">
                {summaryMeta.sizeLabel}
              </span>
            )}

            {summaryMeta.sha256 ? (
              <span className="inline-flex h-[30px] items-center gap-2 rounded-full border border-line bg-paper-raised px-3 text-xs text-ink">
                <span className="text-ink-muted">SHA-256</span>
                <code className="font-mono text-xs">{summaryMeta.shortSha256}</code>
                <button
                  type="button"
                  onClick={handleCopySha}
                  aria-label="Copy SHA-256"
                  title={summaryMeta.sha256}
                  className="inline-flex cursor-pointer items-center text-ink-muted transition-colors hover:text-crimson"
                >
                  {copiedSha ? (
                    <Check className="h-3.5 w-3.5 text-green" aria-hidden="true" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                </button>
              </span>
            ) : (
              <span className="inline-flex h-[30px] items-center gap-1.5 rounded-full border border-line bg-paper-raised px-3 text-xs text-ink">
                <span className="text-ink-muted">ID</span>
                <code className="font-mono text-xs">{submissionId}</code>
              </span>
            )}

            {summaryMeta.expiresLabel && (
              <span className="inline-flex h-[30px] items-center gap-1.5 rounded-full border border-line bg-paper-raised px-3 text-xs text-ink-muted">
                <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="tabular-nums">{summaryMeta.expiresLabel}</span>
              </span>
            )}
          </div>
        </div>

        <div className="tartarus-res-actions">
          <button
            type="button"
            onClick={handleCopyShareLink}
            className="btn btn-outline btn-sm"
            aria-live="polite"
          >
            {copiedShare ? (
              <>
                <Check className="h-3.5 w-3.5 text-green" aria-hidden="true" />
                <span>Link copied</span>
              </>
            ) : (
              <>
                <Share2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy share link</span>
              </>
            )}
          </button>
          <Link to={ROUTES.UPLOAD} className="btn btn-secondary btn-sm">
            <Upload className="h-3.5 w-3.5" aria-hidden="true" />
            <span>New image</span>
          </Link>
        </div>
      </div>

      {/* Verdict & Captured Seal Hero Card */}
      <div className={`tartarus-capture${hasBitPlanesLead ? '' : ' is-no-lead'}`}>
        <div className={`tartarus-seal${sealToneClass}`} aria-hidden="true">
          <div>
            <div>{verdict.sealWord}</div>
            <small className="tartarus-seal-sub">{verdict.sealSub}</small>
          </div>
        </div>

        <div className="min-w-0 space-y-2.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="font-sans text-xl font-[650] tracking-[-0.02em] text-ink sm:text-[22px]">
              {verdict.label}
            </h2>
            <span className="md:hidden">
              <StatusStamp
                status={
                  verdict.kind === 'captured' || verdict.kind === 'findings'
                    ? 'found'
                    : verdict.kind === 'clean'
                      ? 'nothing'
                      : verdict.kind === 'warning'
                        ? 'timeout'
                        : verdict.kind === 'skipped'
                          ? 'skipped'
                          : verdict.kind === 'running'
                            ? 'running'
                            : 'error'
                }
                labelOverride={verdict.sealWord}
                flat
              />
            </span>
          </div>

          {verdict.primaryFlag && (
            <div className="tartarus-flagline">
              <span className="min-w-0 flex-1 break-all">{verdict.primaryFlag.flag}</span>
              <button
                type="button"
                onClick={handleCopyPrimaryFlag}
                className="btn btn-primary btn-sm ml-auto shrink-0"
              >
                {copiedFlag ? (
                  <>
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Copied</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Copy</span>
                  </>
                )}
              </button>
            </div>
          )}

          <p className="text-sm text-ink-muted">{verdict.description}</p>
        </div>

        {hasBitPlanesLead && (
          <div className="flex flex-col justify-between gap-2.5 rounded-xl border border-line bg-paper-high p-3.5">
            <div className="flex items-start gap-2.5">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blossom text-crimson">
                {verdict.bitplanesTool?.stampStatus === 'found' ? (
                  <Layers className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                )}
              </div>
              <div className="min-w-0">
                <b className="block text-sm font-semibold text-ink">
                  {verdict.bitplanesTool?.output?.meta?.highlight_plane
                    ? `Plane ${verdict.bitplanesTool.output.meta.highlight_plane} holds signal`
                    : 'Inspect RGB & Alpha planes'}
                </b>
                <span className="block text-xs text-ink-muted">
                  Visual inspection catches text or patterns hidden in LSB layers.
                </span>
              </div>
            </div>
            <button
              type="button"
              onClick={onOpenBitPlanes}
              className="inline-flex cursor-pointer items-center gap-1 self-start text-xs font-semibold text-crimson hover:text-maroon"
            >
              <span>Open bit planes</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
