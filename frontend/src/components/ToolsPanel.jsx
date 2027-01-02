import ToolCard from './ToolCard';
import { COMPACT_QUERY, useMediaQuery } from '../hooks/useMediaQuery';
import { listResults, sortResults } from '../lib/analysisResult';

const MAX_STAGGER_SECONDS = 0.3;

export default function ToolsPanel({
  results,
  isPending,
  emptyText,
  expandedTools,
  enteredTools,
  onToggle,
  onEntered,
  onOpenView,
}) {
  const compact = useMediaQuery(COMPACT_QUERY);
  const ordered = isPending ? listResults(results) : sortResults(results);

  if (ordered.length === 0) return <p className="result-empty">{emptyText}</p>;

  const columnCount = compact ? 1 : 2;
  const columns = Array.from({ length: columnCount }, (_, column) =>
    ordered
      .map((result, index) => ({ result, index }))
      .filter(({ index }) => index % columnCount === column),
  );

  return (
    <div className="result-cards">
      {columns.map((column, columnIndex) => (
        <div key={columnIndex} className="result-cards-column">
          {column.map(({ result, index }) => (
            <ToolCard
              key={result.tool}
              result={result}
              expanded={expandedTools.has(result.tool)}
              onToggle={() => onToggle(result.tool)}
              entering={!enteredTools.has(result.tool)}
              onEntered={() => onEntered(result.tool)}
              onOpenView={onOpenView}
              delay={Math.min(index * 0.04, MAX_STAGGER_SECONDS)}
            />
          ))}
        </div>
      ))}
    </div>
  );
}
