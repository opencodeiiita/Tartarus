import { useEffect, useMemo, useRef, useState } from 'react';
import planesSpriteUrl from '../../../design/VyomVyas4765/assets/planes.png';
import './uploadDesign.css';

const BASE_ROTATION = { rx: 58, rz: -42 };
const PLANE_INDICES = [7, 6, 5, 4, 3, 2, 1, 0];

function mixHex(hexA, hexB, t) {
  const parse = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  const [a0, a1, a2] = parse(hexA);
  const [b0, b1, b2] = parse(hexB);
  return `rgb(${Math.round(a0 + (b0 - a0) * t)} ${Math.round(a1 + (b1 - a1) * t)} ${Math.round(a2 + (b2 - a2) * t)})`;
}

function createMotes() {
  let seed = 42;
  const rnd = () => {
    seed = (seed * 16807) % 2147483647;
    return (seed - 1) / 2147483646;
  };
  return Array.from({ length: 28 }, () => ({
    left: `${(12 + rnd() * 76).toFixed(1)}%`,
    top: `${(24 + rnd() * 62).toFixed(1)}%`,
    dx: `${((rnd() - 0.5) * 56).toFixed(1)}px`,
    duration: `${(7 + rnd() * 8).toFixed(1)}s`,
    delay: `${(-rnd() * 11).toFixed(1)}s`,
    scale: (0.6 + rnd()).toFixed(2),
  }));
}

export default function BitPlaneShowcase({ fileName, status }) {
  const stageRef = useRef(null);
  const stackRef = useRef(null);
  const planeRefs = useRef([]);
  const [isDragging, setIsDragging] = useState(false);

  const dragRef = useRef(null);
  const hoverTargetRef = useRef(0);
  const rotRef = useRef({
    rx: BASE_ROTATION.rx,
    rz: BASE_ROTATION.rz,
    vx: 0,
    vy: 0,
    idleSince: -1e9,
    hover: 0,
  });

  const motes = useMemo(() => createMotes(), []);
  const isUploading = status === 'uploading';

  const planes = useMemo(
    () =>
      PLANE_INDICES.map((bitIndex) => {
        const t = bitIndex / 7;
        const isFlag = bitIndex === 0;
        return {
          bitIndex,
          isFlag,
          pc: 7 - bitIndex,
          n1: isFlag ? '#f5ecdd' : mixHex('#f5c6d1', '#f27083', t),
          n2: isFlag ? '#f27083' : mixHex('#d9909b', '#6b1226', t),
          d1: isFlag ? '#b3152f' : mixHex('#b3152f', '#1c1714', t),
          d2: isFlag ? '#6b1226' : mixHex('#6b1226', '#5c5249', t),
        };
      }),
    [],
  );

  useEffect(() => {
    hoverTargetRef.current = isUploading ? 1 : 0;
  }, [isUploading]);

  useEffect(() => {
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const clampRx = (v) => Math.max(12, Math.min(82, v));
    let rafId = 0;

    const frame = (t) => {
      const s = rotRef.current;
      s.hover += (hoverTargetRef.current - s.hover) * 0.08;

      if (!dragRef.current) {
        s.rx = clampRx(s.rx + s.vy);
        s.rz += s.vx;
        s.vx *= 0.94;
        s.vy *= 0.94;
        if (t - s.idleSince > 1600) {
          const sw = still ? 0 : Math.sin(t / 2600) * 8;
          const sw2 = still ? 0 : Math.sin(t / 3900) * 3;
          s.rx += (BASE_ROTATION.rx + sw2 - s.rx) * 0.025;
          s.rz += (BASE_ROTATION.rz + sw - s.rz) * 0.025;
        }
      }

      const gap = 28 + (still ? 0 : Math.sin(t / 1500) * 4) + s.hover * 16;
      if (stackRef.current) {
        stackRef.current.style.transform = `rotateX(${s.rx.toFixed(2)}deg) rotateZ(${s.rz.toFixed(2)}deg)`;
      }
      planes.forEach((p, idx) => {
        const el = planeRefs.current[idx];
        if (el) {
          el.style.transform = `translateZ(${((7 - p.bitIndex) * gap).toFixed(1)}px)`;
        }
      });

      rafId = requestAnimationFrame(frame);
    };

    rafId = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(rafId);
  }, [planes]);

  const handlePointerDown = (e) => {
    dragRef.current = { x: e.clientX, y: e.clientY };
    e.currentTarget.setPointerCapture(e.pointerId);
    hoverTargetRef.current = 1;
    setIsDragging(true);
  };

  const handlePointerMove = (e) => {
    if (!dragRef.current) return;
    const dx = e.clientX - dragRef.current.x;
    const dy = e.clientY - dragRef.current.y;
    dragRef.current = { x: e.clientX, y: e.clientY };
    const s = rotRef.current;
    s.vx = dx * 0.35;
    s.vy = -dy * 0.25;
    s.rx = Math.max(12, Math.min(82, s.rx + s.vy));
    s.rz += s.vx;
  };

  const handlePointerEnd = () => {
    if (!dragRef.current) return;
    dragRef.current = null;
    rotRef.current.idleSince = performance.now();
    setIsDragging(false);
  };

  return (
    <div
      ref={stageRef}
      aria-label="Interactive 3D red-channel bit-plane stack. Plane R0 reveals hidden text. Drag to turn."
      onPointerEnter={() => {
        hoverTargetRef.current = 1;
      }}
      onPointerLeave={() => {
        if (!dragRef.current && !isUploading) hoverTargetRef.current = 0;
      }}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerEnd}
      onPointerCancel={handlePointerEnd}
      className={`upload-stage flex flex-col justify-end ${isDragging ? 'dragging' : ''}`}
      style={{ '--planes-sprite': `url(${planesSpriteUrl})` }}
    >
      <div className="upload-stage-light" aria-hidden="true" />

      <div ref={stackRef} className="upload-stack" aria-hidden="true">
        {planes.map((p, idx) => (
          <div
            key={p.bitIndex}
            ref={(el) => {
              planeRefs.current[idx] = el;
            }}
            className={`upload-plane ${p.isFlag ? 'is-flag' : ''}`}
            style={{
              '--plane-i': p.bitIndex,
              '--pc': p.pc,
              '--pr': 0,
              '--bit-n1': p.n1,
              '--bit-n2': p.n2,
              '--bit-d1': p.d1,
              '--bit-d2': p.d2,
            }}
          >
            <div className="glass" />
            <div className="bits" />
            <div className="scan" />
            <span className="tag">R{p.bitIndex}</span>
          </div>
        ))}
      </div>

      {motes.map((m, idx) => (
        <i
          key={idx}
          aria-hidden="true"
          className="upload-mote"
          style={{
            left: m.left,
            top: m.top,
            '--dx': m.dx,
            animationDuration: m.duration,
            animationDelay: m.delay,
            scale: m.scale,
          }}
        />
      ))}

      <p className="upload-halo relative z-10 pb-1 text-center text-xs text-ink-muted sm:text-sm">
        Red channel of{' '}
        <code className="font-mono text-crimson">{fileName || 'challenge.png'}</code>, planes 7 to
        0. Drag to turn it.
      </p>
    </div>
  );
}
