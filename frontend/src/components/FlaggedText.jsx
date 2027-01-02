import { toSegments } from '../lib/analysisResult';

export default function FlaggedText({ text, flags, full }) {
  return toSegments(text, flags, full).map((segment, index) =>
    segment.flag ? (
      <mark key={index} className="result-mark">
        {segment.text}
      </mark>
    ) : (
      <span key={index}>{segment.text}</span>
    ),
  );
}
