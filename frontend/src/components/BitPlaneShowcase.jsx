import { useState } from 'react';
import { Layers } from 'lucide-react';

const PLANES = [
  { index: 0, bit: 'R0', density: 'TARTARUS{b1t_pl4n3s_t3ll_4ll}', highlight: true },
  { index: 1, bit: 'R1', density: '1010 0101 · low bits', highlight: false },
  { index: 2, bit: 'R2', density: '0011 1010 · noise floor', highlight: false },
  { index: 3, bit: 'R3', density: '1100 0011 · texture', highlight: false },
  { index: 4, bit: 'R4', density: '0101 1100 · shading', highlight: false },
  { index: 5, bit: 'R5', density: '1001 0110 · mid tone', highlight: false },
  { index: 6, bit: 'R6', density: '0110 1001 · high bits', highlight: false },
  { index: 7, bit: 'R7', density: 'MSB · structural contour', highlight: false },
];

export default function BitPlaneShowcase({ fileName, fileFormat, status }) {
  const [tilt, setTilt] = useState({ rx: 42, rz: -28 });
  const [hovered, setHovered] = useState(false);

  const handlePointerMove = (e) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const nx = (e.clientX - rect.left) / rect.width - 0.5;
    const ny = (e.clientY - rect.top) / rect.height - 0.5;
    setTilt({
      rx: Math.max(24, Math.min(58, 42 - ny * 18)),
      rz: Math.max(-44, Math.min(-12, -28 + nx * 22)),
    });
  };

  const resetTilt = () => {
    setHovered(false);
    setTilt({ rx: 42, rz: -28 });
  };

  const isUploading = status === 'uploading';

  return (
    <aside
      aria-label="Visual overview of 8-bit plane decomposition"
      className="flex flex-col items-center rounded-2xl border border-line bg-paper-raised p-5 sm:p-6"
    >
      <div className="flex w-full items-center justify-between gap-2 text-xs text-ink-muted">
        <span className="inline-flex items-center gap-1.5 font-medium text-ink">
          <Layers className="size-3.5 text-crimson" aria-hidden="true" />
          Bit-Plane Stack
        </span>
        <span className="rounded bg-blossom px-2 py-0.5 font-mono text-[11px] font-semibold text-ink">
          {fileFormat ? `${fileFormat} · R7→R0` : 'Red Channel · R7→R0'}
        </span>
      </div>

      {/* Isometric layer visualization styled solely via tokens.css variables */}
      <div
        aria-hidden="true"
        onPointerEnter={() => setHovered(true)}
        onPointerMove={handlePointerMove}
        onPointerLeave={resetTilt}
        className="relative my-4 flex h-72 w-full items-center justify-center overflow-hidden rounded-xl bg-paper sm:h-80"
        style={{ perspective: '1100px' }}
      >
        <div
          className="relative size-44 transition-transform duration-300 ease-out sm:size-48"
          style={{
            transformStyle: 'preserve-3d',
            transform: `rotateX(${tilt.rx}deg) rotateZ(${tilt.rz}deg) translateY(-10px)`,
          }}
        >
          {PLANES.map((plane, idx) => {
            const spacing = hovered || isUploading ? 18 : 13;
            const zOffset = (3.5 - idx) * spacing;
            return (
              <div
                key={plane.bit}
                className={`absolute inset-0 flex items-end justify-between rounded-lg border p-2.5 transition-all duration-300 ${
                  plane.highlight
                    ? 'border-crimson bg-blossom shadow-md'
                    : 'border-line bg-paper-raised/90'
                }`}
                style={{
                  transform: `translateZ(${zOffset}px)`,
                }}
              >
                <span
                  className={`font-mono text-[10px] leading-none tracking-tight ${
                    plane.highlight ? 'font-bold text-crimson' : 'text-ink-muted'
                  }`}
                >
                  {plane.density}
                </span>
                <span
                  className={`font-mono text-[11px] font-bold ${
                    plane.highlight ? 'text-crimson' : 'text-ink-muted'
                  }`}
                >
                  {plane.bit}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      <p className="text-center text-xs text-ink-muted">
        {fileName ? (
          <>
            Inspecting <code className="font-mono font-medium text-crimson">{fileName}</code> across
            all 32 bit planes on submit.
          </>
        ) : (
          <>
            Move pointer over stack to inspect <code className="font-mono text-crimson">R7→R0</code>{' '}
            LSB layers.
          </>
        )}
      </p>
    </aside>
  );
}
