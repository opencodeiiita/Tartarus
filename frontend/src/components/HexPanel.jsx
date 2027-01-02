import { useState } from 'react';
import { Binary } from 'lucide-react';
import CopyButton from './CopyButton';
import HexViewer from './HexViewer';
import ResultNotice from './ResultNotice';
import { formatBytes } from './uploadHelpers';
import {
  collectFiles,
  collectFlags,
  formatOffset,
  getAnalyzerState,
  getStructure,
  groupPixelChunks,
  plural,
  revealInvisible,
} from '../lib/analysisResult';

const ROWS_SHOWN = 50;

export default function HexPanel({ results, submissionId, isPending, onRateLimit }) {
  const chunkReader = results.find((result) => result.tool === 'png_chunks');
  const readerState = chunkReader ? getAnalyzerState(chunkReader) : '';
  const readerFailed = readerState === 'error' || readerState === 'timeout';
  const [showAll, setShowAll] = useState(false);
  const { chunks, chunkCount, trailing } = getStructure(results);
  const groups = collectFiles(results, submissionId).filter(({ tool }) => tool !== 'bitplanes');
  const viewer = groups.length > 0 && (
    <HexViewer
      groups={groups}
      flags={collectFlags(results).map(({ value }) => value)}
      onRateLimit={onRateLimit}
    />
  );

  if (viewer && chunks.length === 0) return viewer;
  if (chunks.length === 0) {
    return (
      <ResultNotice
        icon={Binary}
        iconClassName="text-ink-muted"
        title={
          isPending && !chunkReader
            ? 'Waiting for the chunk reader…'
            : 'No byte offsets for this file'
        }
      >
        {readerFailed
          ? 'The PNG chunk reader did not finish, so there are no offsets to show.'
          : 'Offsets come from the PNG chunk reader, so other formats have none to show.'}
      </ResultNotice>
    );
  }

  const grouped = groupPixelChunks(chunks);
  const rows = showAll ? grouped : grouped.slice(0, ROWS_SHOWN);
  const unstored = chunkCount - chunks.length;

  return (
    <div className="space-y-4">
      {viewer}
      {trailing && (
        <div className="result-card is-found">
          <div className="result-card-head">
            <div className="min-w-0">
              <h3>Data after the image ends</h3>
              <code>
                {formatOffset(trailing.offset)}, {formatBytes(trailing.bytes)}
              </code>
            </div>
          </div>
          {trailing.preview && (
            <div role="group" aria-label="First bytes after IEND" tabIndex={0} className="result-output">
              <code>{revealInvisible(trailing.preview)}</code>
            </div>
          )}
          <div className="result-card-foot">
            <CopyButton value={formatOffset(trailing.offset)}>Copy offset</CopyButton>
          </div>
        </div>
      )}

      <div role="group" aria-label="PNG chunks" tabIndex={0} className="result-list overflow-x-auto">
        <table className="result-table">
          <caption className="sr-only">PNG chunks with their offsets in the file</caption>
          <thead>
            <tr>
              <th scope="col">Offset</th>
              <th scope="col">Chunk</th>
              <th scope="col">Length</th>
              <th scope="col">CRC</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((chunk) => (
              <tr key={chunk.offset}>
                <td>
                  <code>{formatOffset(chunk.offset)}</code>
                </td>
                <td>
                  <code className={chunk.standard ? '' : 'text-gold'}>
                    {revealInvisible(chunk.type)}
                  </code>
                  {chunk.count > 1 && <span className="result-note"> × {chunk.count}</span>}
                  {!chunk.standard && <span className="result-note"> non-standard</span>}
                </td>
                <td>{formatBytes(chunk.length)}</td>
                <td className={chunk.crc_valid ? 'text-green' : 'text-crimson'}>
                  {chunk.crc_valid ? 'Valid' : 'Mismatch'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {grouped.length > ROWS_SHOWN && (
        <button
          type="button"
          aria-expanded={showAll}
          onClick={() => setShowAll((current) => !current)}
          className="btn btn-outline btn-sm"
        >
          {showAll ? 'Show fewer rows' : `Show all ${plural(grouped.length, 'row')}`}
        </button>
      )}
      {unstored > 0 && (
        <p className="result-note">{plural(unstored, 'more chunk')} not stored with this result.</p>
      )}
    </div>
  );
}
