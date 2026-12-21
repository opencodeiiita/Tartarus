import { useEffect, useMemo, useRef } from 'react';
import './uploadDesign.css';

const BR_WOOD = [
  ['M745 342L712 350', 10],
  ['M712 350L684 347', 8.5],
  ['M684 347L652 359', 7],
  ['M652 359L622 365', 6],
  ['M622 365L592 378', 5],
  ['M592 378L560 384', 4],
  ['M560 384L530 395', 3],
  ['M530 395L500 399', 2.2],
  ['M500 399L478 404', 1.5],
  ['M712 350L716 326', 3.5],
  ['M716 326L728 306', 2.2],
  ['M684 347L670 322', 4],
  ['M670 322L654 302', 2.6],
  ['M654 302L644 290', 1.5],
  ['M622 365L606 340', 3.2],
  ['M606 340L590 322', 2],
  ['M590 322L578 306', 1.3],
  ['M652 359L640 376', 2],
  ['M592 378L580 395', 1.6],
  ['M560 384L548 372', 1.4],
];

const BR_BLOOM = [
  [728, 304, 5, 12, 8],
  [716, 330, 4, 10, 7],
  [700, 352, 4, 12, 7.5],
  [652, 296, 5, 12, 8],
  [670, 324, 3, 9, 6.5],
  [684, 350, 3, 10, 7],
  [578, 304, 4, 10, 6.5],
  [600, 336, 3, 9, 6],
  [622, 368, 4, 11, 7],
  [640, 378, 3, 9, 6.5],
  [580, 396, 3, 9, 6],
  [548, 370, 2, 7, 5.5],
  [560, 388, 3, 9, 6],
  [530, 396, 3, 8, 5.5],
  [480, 404, 2, 5, 4],
  [736, 362, 4, 12, 8],
  [700, 382, 3, 10, 7],
  [738, 344, 5, 12, 8],
  [712, 352, 5, 12, 7.5],
  [668, 354, 5, 12, 7.5],
  [637, 362, 5, 12, 7],
  [607, 372, 5, 12, 7],
  [576, 381, 4, 11, 6.5],
  [545, 390, 4, 10, 6],
  [515, 397, 4, 9, 5.5],
  [492, 401, 3, 7, 5],
  [662, 312, 3, 9, 6],
  [596, 330, 3, 8, 5.5],
];

const PETAL_PATH = 'M0-3C-6-9-8-19-3-24L0-21.5 3-24C8-19 6-9 0-3Z';
const TORII_PATH =
  'M-25-41Q0-37 25-41L24-37Q0-34-24-37ZM-19-31H19V-28.5H-19ZM-15-36H-11.5V2H-15ZM11.5-36H15V2H11.5ZM-1.2-36H1.2V-31H-1.2Z';

function buildPagodaPath() {
  const box = (x0, y0, x1, y1) => `M${x0} ${y0}H${x1}V${y1}H${x0}Z`;
  const roof = (y, w, h) =>
    `M${-w} ${y - 8}C${-w * 0.82} ${y - 1} ${-w * 0.56} ${y + 1} ${-w * 0.3} ${y - h * 0.42}L${-w * 0.15} ${y - h}H${w * 0.15}L${w * 0.3} ${y - h * 0.42}C${w * 0.56} ${y + 1} ${w * 0.82} ${y - 1} ${w} ${y - 8}L${w * 0.93} ${y - 3}Q0 ${y + 6} ${-w * 0.93} ${y - 3}Z`;
  const slats = (x0, x1, y0, y1, step) => {
    let out = '';
    for (let x = x0; x <= x1; x += step) out += box(x - 0.6, y0, x + 0.6, y1);
    return out;
  };
  const tier = (yb, yt, hw, rail) => ({
    wall: box(-hw, yt, hw, yb),
    trim:
      slats(-hw + 2, hw - 2, yt, yb, 5) +
      box(-hw - 5, rail, hw + 5, rail + 2) +
      slats(-hw - 4, hw + 4, rail - 4, rail, 3) +
      box(-hw - 5, rail - 5, hw + 5, rail - 4) +
      box(-hw - 1, yt, hw + 1, yt + 3),
  });

  const base = box(-42, -6, 42, 0) + box(-36, -10, 36, -6);
  const t1 = tier(-10, -48, 24, -22);
  const t2 = tier(-63, -86, 19, -72);
  const t3 = tier(-99, -120, 14, -108);
  const spire =
    box(-1.3, -176, 1.3, -132) +
    [-168, -163, -158, -153, -148, -143, -138].map((y) => box(-4.5, y, 4.5, y + 1.4)).join('');

  return {
    walls: [t1.wall, t2.wall, t3.wall],
    solid:
      base +
      t1.trim +
      roof(-48, 54, 17) +
      t2.trim +
      roof(-86, 45, 15) +
      t3.trim +
      roof(-120, 37, 13) +
      spire,
  };
}

function buildBlossomScene() {
  let seed = 7;
  const rnd = () => {
    seed = (seed * 16807) % 2147483647;
    return (seed - 1) / 2147483646;
  };
  const r = (a, b) => a + rnd() * (b - a);

  const mapBlooms = (list) => {
    const items = [];
    for (const [x, y, n, sp, rad] of list) {
      for (let k = 0; k < n; k += 1) {
        const a = r(0, 6.28);
        const d = Math.sqrt(rnd()) * sp;
        const fx = Number((x + Math.cos(a) * d).toFixed(1));
        const fy = Number((y + Math.sin(a) * d * 0.75).toFixed(1));
        if (rnd() < 0.16) {
          items.push({
            type: 'bud',
            cls: `bud c${k % 3}`,
            fx,
            fy,
            r: Number((rad * 0.3).toFixed(1)),
          });
        } else {
          items.push({
            type: 'flower',
            cls: `c${Math.floor(r(0, 3))}`,
            fx,
            fy,
            rot: Math.round(r(0, 72)),
            scale: Number(((r(0.6, 1) * rad) / 24).toFixed(3)),
          });
        }
      }
    }
    return items;
  };

  const tlPt = (x, y) => [735 - x, (y - 342) * 0.5 + 44];
  const tlWood = BR_WOOD.map(([d, w]) => [
    d.replace(/(-?[\d.]+) (-?[\d.]+)/g, (_m, x, y) =>
      tlPt(+x, +y)
        .map((v) => v.toFixed(1))
        .join(' '),
    ),
    w,
  ]);
  const tlBloomRaw = BR_BLOOM.map(([x, y, n, sp, rad]) => [...tlPt(x, y), n, sp, rad]);

  // Seeded petal trajectories so render is pure
  const petals = Array.from({ length: 16 }, () => {
    const z = rnd();
    return {
      z,
      layerClass: z > 0.82 ? 'near' : z < 0.35 ? 'far' : '',
      x: rnd(),
      y: rnd(),
      ph: rnd() * 6.3,
      sp: 0.6 + z * 0.9,
      spin: (rnd() - 0.5) * 2,
      size: 7 + z * 9,
    };
  });

  return {
    brWood: BR_WOOD,
    brBlooms: mapBlooms(BR_BLOOM),
    tlWood,
    tlBlooms: mapBlooms(tlBloomRaw),
    pagoda: buildPagodaPath(),
    petals,
  };
}

export default function BlossomBackdrop() {
  const scene = useMemo(() => buildBlossomScene(), []);
  const petalRefs = useRef([]);
  const petalsHostRef = useRef(null);

  useEffect(() => {
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const host = petalsHostRef.current;
    if (!host) return undefined;

    const fliers = scene.petals.map((cfg, idx) => ({
      ...cfg,
      el: petalRefs.current[idx],
    }));

    const applyPositions = (t) => {
      const w = host.clientWidth || 1200;
      const h = host.clientHeight || 760;
      for (const f of fliers) {
        if (!f.el) continue;
        const sway = Math.sin(t / 700 + f.ph) * 14 * f.sp;
        const a = (t / 1000) * f.sp;
        f.el.style.width = `${f.size}px`;
        f.el.style.height = `${f.size * 0.72}px`;
        f.el.style.transform = `translate3d(${(f.x * w + sway).toFixed(1)}px, ${(f.y * h).toFixed(1)}px, 0) rotate(${(a * 60 * f.spin + f.ph * 57).toFixed(0)}deg) rotate3d(1, .3, 0, ${(Math.sin(a * 1.7 + f.ph) * 70).toFixed(0)}deg)`;
      }
    };

    if (still) {
      applyPositions(0);
      return undefined;
    }

    let rafId = 0;
    let last = performance.now();
    const step = (t) => {
      const dt = Math.min(0.05, (t - last) / 1000);
      last = t;
      const gust = 0.55 + 0.45 * Math.sin(t / 3100) + 0.25 * Math.sin(t / 1270);
      for (const f of fliers) {
        f.x -= dt * f.sp * (0.035 + 0.05 * gust);
        f.y += dt * f.sp * (0.022 + 0.012 * Math.sin(t / 900 + f.ph));
        if (f.x < -0.05 || f.y > 1.05) {
          const fromRight = Math.random() < 0.65;
          f.x = fromRight ? 1.05 : Math.random();
          f.y = fromRight ? Math.random() * 0.9 : -0.05;
        }
      }
      applyPositions(t);
      rafId = requestAnimationFrame(step);
    };

    rafId = requestAnimationFrame(step);
    return () => cancelAnimationFrame(rafId);
  }, [scene]);

  const W = 362;

  return (
    <>
      <div className="upload-sunlight" aria-hidden="true" />
      <div className="upload-canopy" aria-hidden="true">
        <svg viewBox="0 0 735 414" preserveAspectRatio="xMidYMid slice" focusable="false">
          <defs>
            <g id="tartarus-sakura">
              {[0, 72, 144, 216, 288].map((deg) => (
                <path key={deg} d={PETAL_PATH} transform={`rotate(${deg})`} />
              ))}
              <circle r="3.4" className="core" />
            </g>
            <radialGradient id="tartarus-moonG" cx="0.42" cy="0.38" r="0.62">
              <stop offset="0" stopColor="var(--crimson)" />
              <stop offset="0.7" stopColor="var(--blossom)" />
              <stop offset="0.93" stopColor="var(--blossom)" stopOpacity="0.85" />
              <stop offset="1" stopColor="var(--blossom)" stopOpacity="0" />
            </radialGradient>
            <radialGradient id="tartarus-halo">
              <stop offset="0.6" stopColor="var(--crimson)" stopOpacity="0.35" />
              <stop offset="1" stopColor="var(--crimson)" stopOpacity="0" />
            </radialGradient>
            <filter id="tartarus-soft" x="-20%" y="-50%" width="140%" height="200%">
              <feGaussianBlur stdDeviation="2.4" />
            </filter>
          </defs>

          <g transform="translate(0 -46)">
            <circle className="moon-halo" cx="680" cy="195" r="128" fill="url(#tartarus-halo)" />
            <circle className="moon" cx="680" cy="195" r="92" fill="url(#tartarus-moonG)" />
            <g className="moon-mark" filter="url(#tartarus-soft)">
              <ellipse cx="650" cy="170" rx="26" ry="9" />
              <ellipse cx="700" cy="215" rx="32" ry="7" />
              <ellipse cx="668" cy="238" rx="18" ry="5" />
            </g>

            <g className="h1">
              <path
                id="tartarus-m1"
                d="M0 262L20 252Q45 240 62 240L75 234 88 241Q110 250 130 262 150 270 168 272L190 268 205 274Q240 290 275 312 300 326 330 340 345 350 360 362L0 362Z"
              />
              <path
                id="tartarus-m3"
                d="M370 362Q410 346 450 340 490 332 530 337 570 328 605 318 640 322 680 314 710 316 735 310L735 362Z"
              />
            </g>
            <g className="h2">
              <path
                id="tartarus-m2"
                d="M0 300Q25 288 45 290 70 282 95 296 120 306 150 304 175 300 200 312 235 326 265 342 285 352 300 362L0 362Z"
              />
            </g>
            <g className="h3">
              <path d="M0 330Q20 322 40 330 62 340 80 352 90 358 96 362L0 362ZM150 362Q160 354 172 353 186 354 196 362ZM600 362Q630 350 660 345 700 338 735 340L735 362Z" />
            </g>
            <rect className="water" x="0" y={W} width="735" height="100" />
            <g className="refl" transform={`translate(0 ${W}) scale(1 -.5) translate(0 ${-W})`}>
              <use href="#tartarus-m1" />
              <use href="#tartarus-m2" />
              <use href="#tartarus-m3" />
            </g>
            <path
              className="ripples"
              d="M20 372H120M160 380H300M60 392H200M400 376H560M480 398H700M250 404H420M330 386H380M520 388H640M90 414H260M600 412H720M300 424H460M40 432H150"
            />
            <g className="mark torii">
              <path d={TORII_PATH} transform={`translate(105 ${W}) scale(1.45)`} />
            </g>
            <g className="mark pagoda" transform="translate(700 342) scale(1.02)">
              {scene.pagoda.walls.map((d, idx) => (
                <path key={idx} className="pg-wall" d={d} />
              ))}
              <path d={scene.pagoda.solid} />
              <ellipse cx="0" cy="-179" rx="2.4" ry="3.4" />
            </g>
          </g>

          <g className="bough tl">
            {scene.tlWood.map(([d, w], idx) => (
              <path key={`tlw-${idx}`} className="wood" d={d} strokeWidth={w} />
            ))}
            {scene.tlBlooms.map((b, idx) =>
              b.type === 'bud' ? (
                <circle key={`tlb-${idx}`} className={b.cls} cx={b.fx} cy={b.fy} r={b.r} />
              ) : (
                <use
                  key={`tlf-${idx}`}
                  href="#tartarus-sakura"
                  className={b.cls}
                  transform={`translate(${b.fx} ${b.fy}) rotate(${b.rot}) scale(${b.scale})`}
                />
              ),
            )}
          </g>

          <g className="bough br">
            {scene.brWood.map(([d, w], idx) => (
              <path key={`brw-${idx}`} className="wood" d={d} strokeWidth={w} />
            ))}
            {scene.brBlooms.map((b, idx) =>
              b.type === 'bud' ? (
                <circle key={`brb-${idx}`} className={b.cls} cx={b.fx} cy={b.fy} r={b.r} />
              ) : (
                <use
                  key={`brf-${idx}`}
                  href="#tartarus-sakura"
                  className={b.cls}
                  transform={`translate(${b.fx} ${b.fy}) rotate(${b.rot}) scale(${b.scale})`}
                />
              ),
            )}
          </g>
        </svg>
      </div>

      <div ref={petalsHostRef} className="upload-petals" aria-hidden="true">
        {scene.petals.map((p, idx) => (
          <i
            key={idx}
            ref={(el) => {
              petalRefs.current[idx] = el;
            }}
            className={`upload-petal ${p.layerClass}`}
          />
        ))}
      </div>
    </>
  );
}
