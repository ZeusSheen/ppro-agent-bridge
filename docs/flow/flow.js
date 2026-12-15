/* The flow (home page, under the first screen; 15 Dec 2026). One cloud of points walks the whole pipeline the bridge
   automates, Premiere to After Effects and back, one shape per stage:
     0 cut in Premiere      - a timeline: kept clips on V1, their sound on A1, B-roll on V2, music on A2
     1 animate in AE        - a comp's layers, staggered, each a different kind of layer
     2 keyframes            - two value graphs with eased keyframes
     3 effects and colour   - effect controls with sliders, and a colour wheel
     4 back to Premiere     - the timeline again, with the After Effects render landed on V3
     5 export               - the frames going out, a progress bar
     6 the icon             - Video Agent Bridge's L-cut and playhead, the only place with the icon's colours
   In every shape a few points are orange: what the AI is touching right now (the playhead, the keyframes, the slider
   knobs, the clip that came back, the progress).
   Plain WebGL (gl.POINTS), no library. Principles borrowed, no code copied:
   - point i has a place in every shape (each shape sorted the same way: its orange points, then the rest by x), so
     every change is a sweep, never mush;
   - each point leaves after a delay set by where it lands (left to right, like playback), plus a little randomness;
   - the scroll sets a target, the picture follows with damping, and it holds still on each shape;
   - crisp round dots, normal blending: no glow, no bloom;
   - only the two shapes of the current change are bound (six attributes), so there can be any number of shapes;
   - device pixel ratio capped at 2, fewer points on small screens, the loop stops off screen and in a hidden tab;
   - reduced motion, or no WebGL: the icon and the steps as a plain list. */
(() => {
  const section = document.getElementById('flow');
  if (!section) return;
  const canvas = section.querySelector('canvas');
  const steps = [...section.querySelectorAll('.step')];
  const bars = [...section.querySelectorAll('.bar b')];
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const gl = canvas.getContext('webgl', { antialias: false, alpha: true, premultipliedAlpha: false });
  if (!gl) { section.classList.add('still', 'nogl'); return; }
  if (still) section.classList.add('still');

  /* ---------- geometry helpers (design units: a 1.6 x 1.0 box, y up) ---------- */
  function rng(seed) { return () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296); }
  const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  const ORANGE = hex('#ff7a1a'), WHITE = hex('#ffffff'), LIGHT = hex('#e6e6e6'), MID = hex('#a6a6a6'),
    DIM = hex('#6f6f6f'), FAINT = hex('#4a4a4a');
  function inPoly(x, y, pts) {
    let inside = false;
    for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      const [xi, yi] = pts[i], [xj, yj] = pts[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }
  function fillPoly(pts, s, out, c, skip) {
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    for (let y = Math.min(...ys) + s / 2; y < Math.max(...ys); y += s) {
      for (let x = Math.min(...xs) + s / 2; x < Math.max(...xs); x += s) {
        if (inPoly(x, y, pts) && !(skip && skip(x, y))) out.push({ x, y, c });
      }
    }
  }
  const rect = (x, y, w, h) => [[x, y], [x + w, y], [x + w, y + h], [x, y + h]];
  const fillRect = (x, y, w, h, s, out, c, skip) => fillPoly(rect(x, y, w, h), s, out, c, skip);
  function diamond(cx, cy, r) { return [[cx, cy + r], [cx + r, cy], [cx, cy - r], [cx - r, cy]]; }
  function disc(cx, cy, r, s, out, c) {
    for (let y = cy - r + s / 2; y < cy + r; y += s) for (let x = cx - r + s / 2; x < cx + r; x += s) {
      if ((x - cx) ** 2 + (y - cy) ** 2 <= r * r) out.push({ x, y, c });
    }
  }
  /* a line of dots, `rows` thick, along f(t) for t in 0..1 */
  function stroke(f, len, s, out, c, rows = 1) {
    for (let d = 0; d <= len; d += s) {
      const [x, y] = f(d / len);
      for (let r = 0; r < rows; r++) out.push({ x, y: y - r * s * 0.9, c });
    }
  }
  /* exactly n points: `make(s)` at grid spacing s, s shrinking until there are enough, a seeded shuffle trims */
  function exactly(make, n, area, seed) {
    let s = Math.sqrt(area / n), pts = make(s);
    for (let k = 0; pts.length < n && k < 80; k++) { s *= 0.96; pts = make(s); }
    const r = rng(seed);
    for (let i = pts.length - 1; i > 0; i--) { const j = Math.floor(r() * (i + 1)); [pts[i], pts[j]] = [pts[j], pts[i]]; }
    return pts.slice(0, n);
  }
  function ICON(pts) { const k = 1 / 256; return pts.map(([x, y]) => [(x - 128) * k, (128 - y) * k]); }

  /* ---------- the shapes: each {head(s), rest(s)} -> points, with rough areas to start the spacing ---------- */
  const TRACK = 0.12, LEFT = -0.78, TL = -0.56;   // TL: where the timeline starts, so it sits in the middle
  const KEPT = [0.11, 0.07, 0.15, 0.09, 0.13, 0.06, 0.12, 0.1, 0.14];
  const ROWS = { v3: 0.39, v2: 0.24, v1: 0.09, a1: -0.1, a2: -0.27 };
  function v1Clips() { const out = []; let x = TL; for (const w of KEPT) { out.push([x, w]); x += w + 0.018; } return out; }
  function timelineRest(s, skip) {
    const out = [], v1 = v1Clips(), end = v1[v1.length - 1][0] + v1[v1.length - 1][1];
    for (const [x, w] of v1) fillRect(x, ROWS.v1 - TRACK / 2, w, TRACK, s, out, LIGHT, skip);
    for (const [x, w] of [[-0.3, 0.27], [0.34, 0.31]]) fillRect(x, ROWS.v2 - TRACK / 2, w, TRACK, s, out, WHITE, skip);
    for (const [x, w] of v1) for (let cx = x + s / 2; cx < x + w; cx += s) {
      if (skip && skip(cx, ROWS.a1)) continue;
      const h = TRACK * (0.15 + 0.85 * Math.abs(Math.sin(cx * 47) * Math.sin(cx * 13 + 0.7)));
      for (let y = -h / 2 + s / 2; y < h / 2; y += s) out.push({ x: cx, y: ROWS.a1 + y, c: MID });
    }
    for (let cx = TL + s / 2; cx < end; cx += s) {
      if (skip && skip(cx, ROWS.a2)) continue;
      const h = TRACK * (0.25 + 0.15 * Math.sin(cx * 9));
      for (let y = -h / 2 + s / 2; y < h / 2; y += s) out.push({ x: cx, y: ROWS.a2 + y, c: DIM });
    }
    return out;
  }
  const playhead = (px, top, foot) => [[px - 0.035, top], [px + 0.035, top], [px + 0.035, top - 0.04], [px + 0.007, top - 0.065],
    [px + 0.007, foot], [px - 0.007, foot], [px - 0.007, top - 0.065], [px - 0.035, top - 0.04]];
  const KNOBS = [0.62, 0.25, 0.8, 0.45, 0.3, 0.7, 0.55, 0.18];

  const SHAPES = [
    { // 0 cut in Premiere
      head: (s) => { const o = []; fillPoly(playhead(0.4, 0.47, -0.4), s, o, ORANGE); return o; }, headArea: 0.0165,
      rest: (s) => timelineRest(s, (x) => Math.abs(x - 0.4) < 0.016), restArea: 0.62,
    },
    { // 1 animate in After Effects: layers of different kinds, staggered like a comp's timeline
      head: (s) => { const o = []; fillPoly(playhead(0.02, 0.5, -0.44), s, o, ORANGE); return o; }, headArea: 0.0165,
      rest: (s) => {
        const o = [], skip = (x) => Math.abs(x - 0.02) < 0.016;
        // text, shape, mask, footage, null rig, background solid: [start, length, colour]
        const layers = [[-0.4, 0.62, WHITE], [-0.55, 0.9, LIGHT], [-0.2, 0.55, LIGHT], [-0.6, 1.38, MID], [-0.05, 0.62, LIGHT], [-0.6, 1.38, DIM]];
        layers.forEach(([x, w, c], i) => {
          const y = 0.37 - i * 0.135;
          fillRect(LEFT, y - 0.03, 0.12, 0.06, s, o, FAINT);                       // its name, in the layer column
          fillRect(x, y - 0.045, w, 0.09, s, o, c, skip);
        });
        return o;
      }, restArea: 0.5,
    },
    { // 2 keyframes: two value graphs, eased
      head: (s) => {
        const o = [];
        for (const [x, y] of [[-0.7, -0.28], [-0.12, 0.3], [0.32, 0.3], [0.72, -0.05], [-0.45, -0.38], [0.45, -0.2]]) {
          fillPoly(diamond(x, y, 0.045), s, o, ORANGE);
        }
        return o;
      }, headArea: 6 * 2 * 0.045 * 0.045,
      rest: (s) => {
        const o = [];
        for (const gy of [-0.42, 0, 0.42]) stroke((t) => [-0.8 + 1.6 * t, gy], 1.6, s * 2.2, o, FAINT);   // the graph's grid
        const ease = (t) => t * t * (3 - 2 * t);
        const seg = (x0, y0, x1, y1) => (t) => [x0 + (x1 - x0) * t, y0 + (y1 - y0) * ease(t)];
        for (const [a, b] of [[[-0.7, -0.28], [-0.12, 0.3]], [[-0.12, 0.3], [0.32, 0.3]], [[0.32, 0.3], [0.72, -0.05]]]) {
          stroke(seg(...a, ...b), Math.hypot(b[0] - a[0], b[1] - a[1]) * 1.3, s * 0.7, o, WHITE, 2);
        }
        stroke(seg(-0.45, -0.38, 0.45, -0.2), 1.0, s * 0.7, o, MID, 2);
        return o;
      }, restArea: 0.09,
    },
    { // 3 effects and colour: effect controls on the left, a colour wheel on the right
      head: (s) => {
        const o = [];
        KNOBS.forEach((k, i) => disc(-0.4 + k * 0.62, 0.33 - Math.floor(i / 2) * 0.21 - (i % 2) * 0.075, 0.022, s, o, ORANGE));
        disc(0.6, 0.08, 0.03, s, o, ORANGE);                                     // the wheel's puck
        return o;
      }, headArea: 9 * Math.PI * 0.024 * 0.024,
      rest: (s) => {
        const o = [];
        for (let e = 0; e < 4; e++) {
          const y = 0.36 - e * 0.21;
          fillRect(LEFT, y - 0.018, 0.22, 0.036, s, o, LIGHT);                    // the effect's name
          for (let k = 0; k < 2; k++) {
            const sy = y - 0.03 - k * 0.075, v = KNOBS[e * 2 + k], x0 = -0.4;
            fillRect(x0, sy - 0.007, 0.62 * v, 0.014, s, o, WHITE);               // the slider's value
            stroke((t) => [x0 + 0.62 * v + (0.62 - 0.62 * v) * t, sy], 0.62 * (1 - v), s * 1.6, o, FAINT);
          }
        }
        for (let a = 0; a < Math.PI * 2; a += s / 0.27) {                       // the colour wheel: ring, cross
          for (const r of [0.27, 0.27 - s, 0.27 - 2 * s]) o.push({ x: 0.5 + Math.cos(a) * r, y: Math.sin(a) * r, c: LIGHT });
        }
        stroke((t) => [0.25 + 0.5 * t, 0], 0.5, s * 1.6, o, FAINT);
        stroke((t) => [0.5, -0.25 + 0.5 * t], 0.5, s * 1.6, o, FAINT);
        return o;
      }, restArea: 0.14,
    },
    { // 4 back to Premiere: the After Effects render lands on V3, above the cut
      head: (s) => { const o = []; fillRect(0.02, ROWS.v3 - TRACK / 2, 0.46, TRACK, s, o, ORANGE); return o; }, headArea: 0.46 * TRACK,
      rest: (s) => timelineRest(s), restArea: 0.62,
    },
    { // 5 export: the frames going out, and a progress bar
      head: (s) => { const o = []; fillRect(-0.7, -0.3, 0.86, 0.05, s, o, ORANGE); return o; }, headArea: 0.86 * 0.05,
      rest: (s) => {
        const o = [];
        for (let i = 0; i < 6; i++) {
          const x = -0.78 + i * 0.27, w = 0.23, h = 0.13, y = 0.05;
          fillRect(x, y, w, h, s * 1.5, o, i < 4 ? LIGHT : DIM);                  // a frame
          fillRect(x, y + h + 0.025, w, 0.025, s, o, FAINT);                       // film edge
          fillRect(x, y - 0.05, w, 0.025, s, o, FAINT);
        }
        fillRect(0.16, -0.3, 0.54, 0.05, s * 1.8, o, FAINT);                       // the rest of the bar
        return o;
      }, restArea: 0.16,
    },
    { // 6 the icon (scripts/make_icon.py's geometry, without the tile)
      head: (s) => { const o = []; fillPoly(ICON([[96, 32], [160, 32], [160, 64], [136, 88], [136, 224], [120, 224], [120, 88], [96, 64]]), s, o, ORANGE); return o; },
      headArea: 0.073,
      rest: (s) => {
        const o = [], skip = (x) => Math.abs(x) < 10 / 256;
        fillPoly(ICON([[0, 96], [64, 96], [64, 160], [176, 160], [176, 208], [0, 208]]), s, o, hex('#9999ff'), skip);
        fillPoly(ICON([[80, 96], [256, 96], [256, 208], [192, 208], [192, 144], [80, 144]]), s, o, hex('#c2c2ff'), skip);
        return o;
      }, restArea: 0.33,
    },
  ];

  /* every shape as [x, y, r, g, b, delay] per point, in the same order: orange points, then the rest by x */
  function build(n) {
    const nHead = Math.round(n * 0.07), r = rng(99);
    const byX = (a, b) => a.x - b.x || a.y - b.y;
    return SHAPES.map((sh, k) => {
      const pts = exactly(sh.head, nHead, sh.headArea, 11 + k).sort(byX)
        .concat(exactly(sh.rest, n - nHead, sh.restArea, 31 + k).sort(byX));
      const buf = new Float32Array(n * 6);
      pts.forEach((p, i) => {
        buf.set([p.x, p.y, p.c[0], p.c[1], p.c[2], Math.min(1, Math.max(0, (p.x + 0.8) / 1.6)) * 0.85 + r() * 0.15], i * 6);
      });
      return buf;
    });
  }

  /* ---------- WebGL ---------- */
  const VS = `
    attribute vec2 aP0, aP1; attribute vec3 aC0, aC1; attribute float aDelay, aSeed;
    uniform float uT, uTime, uScale, uSize, uSpread; uniform vec2 uCentre, uRes, uMouse;
    varying vec3 vC;
    float ease(float t) { return t < .5 ? 4. * t * t * t : 1. - pow(-2. * t + 2., 3.) / 2.; }
    void main() {
      float e = ease(clamp(uT * (1. + uSpread) - aDelay * uSpread, 0., 1.));
      vec2 p = mix(aP0, aP1, e);
      p.y += (aSeed - .5) * .045 * sin(e * 3.1416);                     // off the straight line while it travels
      p += vec2(sin(uTime * .35 + aSeed * 40.), cos(uTime * .29 + aSeed * 31.)) * .0012;
      vec2 px = uCentre + vec2(p.x, -p.y) * uScale;
      vec2 d = px - uMouse; float l = length(d);                         // make room under the pointer
      px += l < 90. ? normalize(d + 1e-4) * pow(1. - l / 90., 2.) * 12. : vec2(0.);
      gl_Position = vec4(px / uRes * 2. - 1., 0., 1.) * vec4(1., -1., 1., 1.);
      gl_PointSize = uSize;
      vC = mix(aC0, aC1, e);
    }`;
  const FS = `
    precision highp float; varying vec3 vC; uniform float uSize;
    void main() {
      float r = length(gl_PointCoord - .5) * uSize;
      float a = 1. - smoothstep(uSize * .5 - .75, uSize * .5 + .25, r);
      if (a <= 0.) discard;
      gl_FragColor = vec4(vC, a);
    }`;
  function shader(type, src) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  const prog = gl.createProgram();
  gl.attachShader(prog, shader(gl.VERTEX_SHADER, VS)); gl.attachShader(prog, shader(gl.FRAGMENT_SHADER, FS));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { section.classList.add('still', 'nogl'); console.error(gl.getProgramInfoLog(prog)); return; }
  gl.useProgram(prog);
  const U = {}; for (const u of ['uT', 'uTime', 'uScale', 'uSize', 'uSpread', 'uCentre', 'uRes', 'uMouse']) U[u] = gl.getUniformLocation(prog, u);
  const A = {}; for (const a of ['aP0', 'aP1', 'aC0', 'aC1', 'aDelay', 'aSeed']) { A[a] = gl.getAttribLocation(prog, a); gl.enableVertexAttribArray(A[a]); }
  gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

  let n = 0, buffers = [], seedBuf = null, bound = -1;
  function upload(count) {
    n = count;
    buffers.forEach((b) => gl.deleteBuffer(b));
    buffers = build(n).map((data) => { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW); return b; });
    const r = rng(5), seeds = new Float32Array(n).map(() => r());
    if (seedBuf) gl.deleteBuffer(seedBuf);
    seedBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, seedBuf); gl.bufferData(gl.ARRAY_BUFFER, seeds, gl.STATIC_DRAW);
    gl.vertexAttribPointer(A.aSeed, 1, gl.FLOAT, false, 0, 0);
    bound = -1;
  }
  /* the change from shape k to shape k + 1 */
  function bind(k) {
    if (k === bound) return;
    const F = 4;
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers[k]);
    gl.vertexAttribPointer(A.aP0, 2, gl.FLOAT, false, 6 * F, 0); gl.vertexAttribPointer(A.aC0, 3, gl.FLOAT, false, 6 * F, 2 * F);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers[k + 1]);
    gl.vertexAttribPointer(A.aP1, 2, gl.FLOAT, false, 6 * F, 0); gl.vertexAttribPointer(A.aC1, 3, gl.FLOAT, false, 6 * F, 2 * F);
    gl.vertexAttribPointer(A.aDelay, 1, gl.FLOAT, false, 6 * F, 5 * F);
    bound = k;
  }

  /* ---------- layout, scroll, loop ---------- */
  const LAST = SHAPES.length - 1;
  let W = 0, H = 0, dpr = 1, small = null;
  function resize() {
    const box = canvas.getBoundingClientRect();
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = box.width; H = box.height;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    gl.viewport(0, 0, canvas.width, canvas.height);
    const now = W < 760;
    if (now !== small) { small = now; upload(small ? 2000 : 3800); }
    const region = small ? { cx: W / 2, cy: H * 0.68, w: W * 0.92, h: H * 0.44 }
      : { cx: W * 0.67, cy: H * 0.5, w: Math.min(W * 0.5, W - 520), h: H * 0.62 };
    gl.uniform1f(U.uScale, Math.min(region.w / 1.6, region.h) * dpr);
    gl.uniform2f(U.uCentre, region.cx * dpr, region.cy * dpr);
    gl.uniform2f(U.uRes, canvas.width, canvas.height);
    gl.uniform1f(U.uSize, (small ? 2.8 : 3.4) * dpr);
    gl.uniform1f(U.uSpread, 1.8);   // each point travels in 1/2.8 of a change: a visible sweep, not all at once
  }

  /* the section's scroll (0..1) as a place on the pipeline (0..LAST): each shape holds, then the change runs */
  function target() {
    const top = section.getBoundingClientRect().top, run = section.offsetHeight - innerHeight;
    const f = Math.min(1, Math.max(0, -top / run)) * LAST, k = Math.floor(f), t = f - k, hold = 0.3;
    return Math.min(LAST, k + Math.min(1, Math.max(0, (t - hold / 2) / (1 - hold))));
  }

  function text(p) {
    steps.forEach((el, k) => {
      const away = Math.abs(p - k), o = 1 - Math.min(1, Math.max(0, (away - 0.18) / 0.22));
      el.style.opacity = o.toFixed(3);
      el.style.transform = `translateY(${((p - k) * -24).toFixed(1)}px)`;
      el.style.visibility = o < 0.01 ? 'hidden' : 'visible';
    });
    bars.forEach((b, k) => { b.style.width = `${Math.round(Math.min(1, Math.max(0, p + 1 - k)) * 100)}%`; });
  }

  let cur = 0, held = null, last = 0, running = false, onScreen = false, mouse = [-1e4, -1e4], frames = [];
  function draw(p, t) {
    const k = Math.min(LAST - 1, Math.floor(p));
    bind(k);
    gl.uniform1f(U.uT, p - k); gl.uniform1f(U.uTime, t);
    gl.uniform2f(U.uMouse, mouse[0], mouse[1]);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.POINTS, 0, n);
  }
  function frame(now) {
    if (!running) return;
    const dt = Math.min(0.05, (now - (last || now)) / 1000); last = now;
    frames.push(dt); if (frames.length > 120) frames.shift();
    cur += ((held === null ? target() : held) - cur) * (1 - Math.exp(-dt * 5));
    text(cur); draw(cur, now / 1000);
    requestAnimationFrame(frame);
  }
  function setRunning() {
    const want = onScreen && !document.hidden && !still;
    if (want && !running) { running = true; last = 0; requestAnimationFrame(frame); }
    running = want;
  }

  resize();
  if (still) { draw(LAST, 0); return; }
  addEventListener('resize', () => { resize(); if (!running) draw(cur, 0); });
  new IntersectionObserver((es) => { onScreen = es[0].isIntersecting; setRunning(); }).observe(section);
  document.addEventListener('visibilitychange', setRunning);
  if (matchMedia('(pointer: fine)').matches) {
    canvas.parentElement.addEventListener('pointermove', (e) => { const b = canvas.getBoundingClientRect(); mouse = [(e.clientX - b.left) * dpr, (e.clientY - b.top) * dpr]; });
    canvas.parentElement.addEventListener('pointerleave', () => { mouse = [-1e4, -1e4]; });
  }
  text(0); draw(0, 0);
  // review hook: draw one place on the pipeline at once and hold it there, e.g. __flow.show(2.5); release() lets go
  window.__flow = { show(p, time = 0) { held = p; cur = p; text(p); draw(p, time); }, release() { held = null; },
    shapes: SHAPES.length, get progress() { return cur; }, get running() { return running; }, get n() { return n; },
    get frameMs() { return frames.length ? (frames.reduce((a, b) => a + b, 0) / frames.length) * 1000 : null; } };
})();
