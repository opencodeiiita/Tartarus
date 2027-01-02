import { toSegments } from '../lib/analysisResult';

export default function FlaggedText({ text, flags }) {
  return toSegments(text, flags).map((segment, index) =>
    segment.flag ? (
      <mark key={index} className="result-mark">
        {segment.text}
      </mark>
    ) : (
      <span key={index}>{segment.text}</span>
    ),
  );
}
