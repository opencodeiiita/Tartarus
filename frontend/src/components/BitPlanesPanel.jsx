import { AlertTriangle, Layers } from 'lucide-react';
import BitPlaneViewer from './BitPlaneViewer';
import ResultNotice from './ResultNotice';
import { getAnalyzerState, revealInvisible } from '../lib/analysisResult';

export default function BitPlanesPanel({
  result,
  submissionId,
  isPending,
  onRateLimit,
  suspended,
}) {
  if (!result) {
    return (
      <ResultNotice
        icon={Layers}
        iconClassName="text-ink-muted"
        title={isPending ? 'Generating bit planes…' : 'No bit-plane output'}
      >
        {isPending
          ? 'The planes appear here as soon as that tool finishes.'
          : 'This analysis ended without a bit-plane result.'}
      </ResultNotice>
    );
  }

  if (result.status !== 'ok') {
    const skipped = getAnalyzerState(result) === 'skipped';
    return (
      <ResultNotice
        icon={AlertTriangle}
        iconClassName={skipped ? 'text-ink-muted' : 'text-crimson'}
        title={skipped ? 'Bit planes were skipped' : 'Bit planes could not be made'}
      >
        {revealInvisible(result.summary)}
      </ResultNotice>
    );
  }

  return (
    <BitPlaneViewer
      key={submissionId}
      toolResult={result}
      submissionId={submissionId}
      onRateLimit={onRateLimit}
      suspended={suspended}
    />
  );
}
