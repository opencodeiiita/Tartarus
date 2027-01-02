import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { AlertTriangle, Clock, FlaskConical, Loader2, RefreshCw, Upload } from 'lucide-react';
import { MotionConfig } from 'motion/react';
import BitPlaneViewer from '../components/BitPlaneViewer';
import ResultNotice from '../components/ResultNotice';
import ResultView from '../components/ResultView';
import RateLimitedPage from './RateLimitedPage';
import { usePageTitle } from '../hooks/usePageTitle';
import { useSubmission } from '../hooks/useSubmission';
import { getResultTitle, getUploadName } from '../lib/analysisResult';
import { ROUTES } from '../lib/routes';
import '../components/resultDesign.css';

export default function ResultPage() {
  const { id } = useParams();
  const { state } = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const demoMode = searchParams.get('demo') === '1';
  const {
    submission,
    fetchState,
    connectionMode,
    errorDetail,
    transientNotice,
    rateLimit,
    reportReadLimit,
    retry,
  } = useSubmission(id, { enabled: !demoMode });

  const namedSubmission = submission && { ...submission, filename: getUploadName(state) };
  usePageTitle(namedSubmission ? getResultTitle(namedSubmission) : `Result ${id}`);

  const setDemoMode = (enabled) => {
    const next = new URLSearchParams(searchParams);
    if (enabled) next.set('demo', '1');
    else next.delete('demo');
    setSearchParams(next, { replace: true, state });
  };

  if (rateLimit && !rateLimit.retryArtifact) {
    return <RateLimitedPage limit={rateLimit} onRetry={retry} />;
  }

  const uploadLink = (
    <Link to={ROUTES.UPLOAD} className="btn btn-outline btn-sm">
      <Upload className="h-3.5 w-3.5" aria-hidden="true" />
      Upload an image
    </Link>
  );
  const retryButton = (
    <button type="button" onClick={retry} className="btn btn-primary btn-sm">
      <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
      Retry
    </button>
  );
  const demoButton = (
    <button type="button" onClick={() => setDemoMode(true)} className="btn btn-outline btn-sm">
      <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
      Open demo mode
    </button>
  );

  const renderContent = () => {
    if (demoMode) {
      return (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h1 className="text-3xl">Bit-plane demo</h1>
            {uploadLink}
          </div>
          <BitPlaneViewer submissionId={id} demoMode onExitDemo={() => setDemoMode(false)} />
        </>
      );
    }
    if (fetchState === 'not_found' || fetchState === 'error') {
      return (
        <>
          <h1 className="text-3xl">Result unavailable</h1>
          <ResultNotice
            icon={AlertTriangle}
            role="alert"
            title={fetchState === 'not_found' ? 'Submission not found' : 'Could not load the result'}
            actions={
              <>
                {retryButton}
                {demoButton}
              </>
            }
          >
            {errorDetail || 'The server did not return this result.'}
          </ResultNotice>
        </>
      );
    }
    if (!submission) {
      return (
        <>
          <h1 className="text-3xl">Loading result</h1>
          <ResultNotice
            icon={Loader2}
            iconClassName="animate-spin text-crimson"
            role="status"
            title="Fetching the analysis…"
            actions={
              transientNotice && (
                <>
                  {retryButton}
                  {uploadLink}
                  {demoButton}
                </>
              )
            }
          >
            {transientNotice || 'This usually takes a moment.'}
          </ResultNotice>
        </>
      );
    }
    if (submission.status === 'expired') {
      return (
        <>
          <h1 className="text-3xl">Result expired</h1>
          <ResultNotice
            icon={Clock}
            iconClassName="text-gold"
            title="This result has been deleted"
            actions={
              <>
                {uploadLink}
                {demoButton}
              </>
            }
          >
            Images and results are removed after a set time. Upload the image again to see its
            analysis.
          </ResultNotice>
        </>
      );
    }
    return (
      <ResultView
        key={id}
        submission={namedSubmission}
        submissionId={id}
        connectionMode={connectionMode}
        notice={transientNotice}
        suspended={Boolean(rateLimit)}
        onRateLimit={reportReadLimit}
        onRetry={retry}
      />
    );
  };

  return (
    <MotionConfig reducedMotion="user">
      {rateLimit?.retryArtifact && <RateLimitedPage limit={rateLimit} onRetry={retry} />}
      <section className="result-page space-y-8" hidden={Boolean(rateLimit)}>
        {renderContent()}
      </section>
    </MotionConfig>
  );
}
