import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { CornerDownLeft } from 'lucide-react';
import { usePageTitle } from '../hooks/usePageTitle';
import BitPlaneShowcase from '../components/BitPlaneShowcase';
import DeepAnalysisToggle from '../components/DeepAnalysisToggle';
import DropZone from '../components/DropZone';
import PassphraseInput from '../components/PassphraseInput';
import {
  ANALYZER_TOOLS,
  startUpload,
  validateImageFile,
} from '../components/uploadHelpers';

export default function UploadPage() {
  usePageTitle('Upload');
  const navigate = useNavigate();

  const [file, setFile] = useState(null);
  const [fileFormat, setFileFormat] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [passphrase, setPassphrase] = useState('');
  const [deepAnalysis, setDeepAnalysis] = useState(false);

  // status: 'idle' | 'validating' | 'ready' | 'uploading' | 'success' | 'error'
  const [status, setStatus] = useState('idle');
  const [progress, setProgress] = useState({ loaded: 0, total: 0, percent: 0 });
  const [error, setError] = useState(null);

  const activeUploadRef = useRef(null);
  const redirectTimerRef = useRef(null);
  const previewUrlRef = useRef(null);
  const validationSeqRef = useRef(0);

  const replacePreviewUrl = useCallback((nextFile) => {
    if (previewUrlRef.current) {
      URL.revokeObjectURL(previewUrlRef.current);
      previewUrlRef.current = null;
    }
    const nextUrl = nextFile ? URL.createObjectURL(nextFile) : null;
    previewUrlRef.current = nextUrl;
    setPreviewUrl(nextUrl);
  }, []);

  const handleFileSelect = useCallback(async (incomingFile) => {
    const requestSeq = ++validationSeqRef.current;
    setStatus('validating');
    setError(null);
    const result = await validateImageFile(incomingFile);

    // Ignore stale async validation if another file was dropped, pasted, or cleared meanwhile.
    if (requestSeq !== validationSeqRef.current) {
      return;
    }

    if (!result.ok) {
      replacePreviewUrl(null);
      setFile(null);
      setFileFormat(null);
      setStatus('error');
      setError({ title: result.title, detail: result.detail });
      return;
    }

    replacePreviewUrl(incomingFile);
    setFile(incomingFile);
    setFileFormat(result.format);
    setProgress({ loaded: 0, total: incomingFile.size, percent: 0 });
    setStatus('ready');
  }, [replacePreviewUrl]);

  // Support pasting an image directly anywhere on the upload screen
  useEffect(() => {
    const onPaste = (event) => {
      if (status === 'uploading' || status === 'success') return;
      const items = event.clipboardData?.items;
      if (!items) return;

      for (const item of items) {
        if (item.kind === 'file') {
          const pastedFile = item.getAsFile();
          if (pastedFile) {
            event.preventDefault();
            handleFileSelect(pastedFile);
            return;
          }
        }
      }
    };

    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [handleFileSelect, status]);

  // Clean up pending mock timers, XHR requests, or object URLs on unmount
  useEffect(() => {
    return () => {
      activeUploadRef.current?.abort();
      if (redirectTimerRef.current !== null) {
        window.clearTimeout(redirectTimerRef.current);
      }
      if (previewUrlRef.current) {
        URL.revokeObjectURL(previewUrlRef.current);
        previewUrlRef.current = null;
      }
    };
  }, []);

  const handleClear = () => {
    validationSeqRef.current += 1;
    replacePreviewUrl(null);
    setFile(null);
    setFileFormat(null);
    setStatus('idle');
    setError(null);
    setProgress({ loaded: 0, total: 0, percent: 0 });
  };

  const handleCancelUpload = () => {
    activeUploadRef.current?.abort();
    activeUploadRef.current = null;
    if (file) {
      setStatus('ready');
      setProgress({ loaded: 0, total: file.size, percent: 0 });
    } else {
      handleClear();
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!file || status === 'uploading' || status === 'success' || status === 'validating') {
      return;
    }

    setError(null);
    setStatus('uploading');
    setProgress({ loaded: 0, total: file.size, percent: 0 });

    const req = startUpload({
      file,
      format: fileFormat,
      passphrase,
      deepAnalysis,
      onProgress: (nextProgress) => setProgress(nextProgress),
    });
    activeUploadRef.current = req;

    try {
      const response = await req.promise;
      activeUploadRef.current = null;
      setStatus('success');

      redirectTimerRef.current = window.setTimeout(() => {
        navigate(`/result/${response.submission_id}`, {
          state: { uploadResult: response },
        });
      }, 450);
    } catch (err) {
      activeUploadRef.current = null;
      if (err?.name === 'AbortError') return;

      setStatus('error');
      setError({
        title: 'Upload failed',
        detail: err?.message || 'Unable to upload image right now. Please try again.',
      });
    }
  };

  const isLocked = status === 'uploading' || status === 'success' || status === 'validating';
  const canSubmit = Boolean(file) && !isLocked;

  return (
    <section className="grid items-center gap-7 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)] lg:gap-10">
      <div className="min-w-0 space-y-4">
        <div className="space-y-2.5">
          <span className="inline-block rounded-full bg-blossom px-3 py-0.5 text-xs font-semibold uppercase tracking-wide text-ink">
            Analyze
          </span>
          <h1 className="text-4xl leading-[1.06] tracking-tight sm:text-[2.75rem]">
            Drop an image.
            <br />
            Get the flag.
          </h1>
          <p className="max-w-xl text-base leading-relaxed text-ink-muted">
            Tartarus runs <strong className="font-semibold text-ink">eight steganalysis tools</strong>{' '}
            on your CTF image at once and shows each finding the moment its tool finishes.
          </p>
        </div>

        <form onSubmit={handleSubmit} noValidate className="max-w-xl space-y-3">
          <DropZone
            file={file}
            fileFormat={fileFormat}
            previewUrl={previewUrl}
            status={status}
            progress={progress}
            error={error}
            onFileSelect={handleFileSelect}
            onClear={handleClear}
            onCancelUpload={handleCancelUpload}
          />

          <PassphraseInput
            value={passphrase}
            onChange={setPassphrase}
            disabled={isLocked}
          />

          <DeepAnalysisToggle
            checked={deepAnalysis}
            onChange={setDeepAnalysis}
            disabled={isLocked}
          />

          <div className="flex flex-col gap-2.5 pt-0.5 sm:flex-row sm:items-center sm:justify-between">
            <button
              type="submit"
              disabled={!canSubmit}
              className="btn btn-primary w-full justify-center py-2.5 sm:w-auto sm:min-w-44"
            >
              <span>{status === 'uploading' ? 'Uploading...' : 'Analyze'}</span>
              <kbd
                aria-hidden="true"
                className="inline-flex items-center gap-0.5 rounded border border-paper/40 px-1.5 py-0.5 font-mono text-[11px]"
              >
                <CornerDownLeft className="size-3" />
                Enter
              </kbd>
            </button>

            <div className="flex items-center gap-2 text-xs text-ink-muted">
              <span className="size-2 shrink-0 rounded-full bg-green" aria-hidden="true" />
              <span>
                <strong className="font-semibold text-ink">8 analyzers ready</strong>
              </span>
            </div>
          </div>

          <p className="font-mono text-xs leading-relaxed text-ink-muted">
            {ANALYZER_TOOLS.join(', ')}
          </p>
        </form>
      </div>

      <BitPlaneShowcase
        fileName={file?.name ?? null}
        fileFormat={fileFormat}
        status={status}
      />
    </section>
  );
}
