/* particles.js (15 Dec 2026): the 1776 story drawn with one cloud of points instead of ink and paper
   clouds. story.js still runs the story (beats, captions, snapping, the highlighter, the engine's state); this file
   only draws, following story.js's timeline:
     start   soot: points scattered over the sheet
     year    they gather into "1776" (the year's own text is hidden; its place and font are measured)
     engine  they become the Newcomen engine, sampled from engine.js's own drawing, so its labels still fit; the
             beam rocks, the piston and the pump rod rise and fall, the lever opens and shuts, all read each frame
             from the engine (the same formulas as engine.js render), and the boy's hand rides the lever tip
     string  the string is the orange points, drawn on with the engine's state.string
     quote   the points lie down as one long string under the quote, the orange part in the middle
     end     (after the highlighter) the string becomes the playhead of Video Agent Bridge's icon: "So I built my own piece of string."
   Plain WebGL (gl.POINTS); crisp dots, no glow. Point i has a place in every shape (orange first, the rest by x), and
   leaves after a delay set by where it lands, so each change sweeps left to right.
   Not with reduced motion (the story is a plain article then), and not without WebGL: the ink drawing stays. */
(function () {
  'use strict';
  var story = document.querySelector('.story');
  var overlay = document.getElementById('story-overlay');
  if (!story || !window.matchMedia || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var sheet = story.querySelector('.sheet');
  var canvas = document.createElement('canvas');
  canvas.className = 'pcanvas';
  canvas.setAttribute('aria-hidden', 'true');
  var gl = canvas.getContext('webgl', { antialias: false, alpha: true, premultipliedAlpha: false });
  if (!gl || !sheet) return;
  sheet.insertBefore(canvas, sheet.firstChild);
  story.classList.add('particles');

  // ---- engine.js's geometry and motion (kept in step with engine.js by hand)
  var P = { x: 415, y: 84 }, R = 150, AMP = 0.125, OMEGA = 2 * Math.PI / 2.4, V = { x: 265, y: 233 };
  var LEVER_LEN = 124, SHUT = -4, OPEN = 18, SWITCH_K = 0.25, FACE = R - 3, ARCH_IN = R - 10;
  var TIE = (function () { var r = (FACE + ARCH_IN) / 2, a = 20 * Math.PI / 180; return { x: P.x - r * Math.cos(a), y: P.y - r * Math.sin(a) }; })();
  var GROUPS = { 'arch-braces': 1, beam: 1, 'beam-straps': 1, 'arch-left': 1, 'arch-right': 1,
    piston: 2, 'piston-rod': 2, 'piston-chain': 2, 'pump-chain': 3, pump: 3, lever: 4, 'valve-plate': 5 };
  function smooth(a, b, x) { var t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); }
  function rot(pt, th, c) { var s = Math.sin(th), k = Math.cos(th), x = pt.x - c.x, y = pt.y - c.y; return { x: c.x + x * k - y * s, y: c.y + x * s + y * k }; }
  function leverTip(v) { var a = (SHUT + (OPEN - SHUT) * v) * Math.PI / 180; return { x: V.x - LEVER_LEN * Math.cos(a), y: V.y - LEVER_LEN * Math.sin(a) }; }
  function valveAt(psi, run) { return smooth(-SWITCH_K, SWITCH_K, Math.cos(psi)) * smooth(0.04, 0.3, run); }
  var dMax = 0, dMin = 1e9;
  for (var i = 0; i < 720; i++) {
    var psi0 = i / 720 * 2 * Math.PI, b0 = rot(TIE, AMP * Math.sin(psi0), P), t0 = leverTip(valveAt(psi0, 1));
    var dd = Math.hypot(b0.x - t0.x, b0.y - t0.y); dMax = Math.max(dMax, dd); dMin = Math.min(dMin, dd);
  }

  // ---- colours from the sheet's own tokens (dark or light paper)
  function rgb(str) {
    var m = String(str).match(/#([0-9a-f]{6})/i);
    if (m) return [0, 2, 4].map(function (k) { return parseInt(m[1].slice(k, k + 2), 16) / 255; });
    m = String(str).match(/(\d+)\D+(\d+)\D+(\d+)/);
    return m ? [m[1] / 255, m[2] / 255, m[3] / 255] : [0.92, 0.92, 0.93];
  }
  function token(name, fallback) { var v = getComputedStyle(story).getPropertyValue(name).trim(); return rgb(v || fallback); }
  var ORANGE = [1, 0.478, 0.102], LAV = rgb('#9999ff'), LAV2 = rgb('#c2c2ff');

  function rng(seed) { return function () { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; }; }
  function shuffleTake(pts, n, seed) {
    var r = rng(seed);
    for (var i = pts.length - 1; i > 0; i--) { var j = Math.floor(r() * (i + 1)), t = pts[i]; pts[i] = pts[j]; pts[j] = t; }
    while (pts.length < n && pts.length) pts.push(pts[pts.length % Math.max(1, pts.length - 1)]);  // never short
    return pts.slice(0, n);
  }
  function inPoly(x, y, pts) {
    var inside = false;
    for (var i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      if ((pts[i][1] > y) !== (pts[j][1] > y) && x < (pts[j][0] - pts[i][0]) * (y - pts[i][1]) / (pts[j][1] - pts[i][1]) + pts[i][0]) inside = !inside;
    }
    return inside;
  }
  function fillPoly(poly, s, out, c, a) {
    var xs = poly.map(function (p) { return p[0]; }), ys = poly.map(function (p) { return p[1]; });
    for (var y = Math.min.apply(0, ys) + s / 2; y < Math.max.apply(0, ys); y += s) {
      for (var x = Math.min.apply(0, xs) + s / 2; x < Math.max.apply(0, xs); x += s) if (inPoly(x, y, poly)) out.push({ x: x, y: y, c: c, a: a, k: -1 });
    }
  }
  function grid(make, n, s0, seed) {   // shrink the spacing until there are n points, then trim
    var s = s0, pts = make(s);
    for (var k = 0; pts.length < n && k < 80; k++) { s *= 0.94; pts = make(s); }
    return shuffleTake(pts, n, seed);
  }

  // ---- the shapes, in sheet pixels (k = -1) or, for the engine, in its viewBox units (k = 0 static, 1..7 moving)
  var N = 0, NH = 0, shapes = [], built = false, ink, soft;
  function rel(el) {
    var a = el.getBoundingClientRect(), b = sheet.getBoundingClientRect();
    return { x: a.left - b.left, y: a.top - b.top, w: a.width, h: a.height };
  }

  function soot(W, H) {
    var r = rng(1776), head = [], rest = [];
    for (var i = 0; i < N; i++) {
      var p = { x: r() * W, y: H * (0.15 + 0.85 * Math.pow(r(), 0.7)), c: ink, a: 0.25 + r() * 0.5, k: -1 };
      (i < NH ? head : rest).push(p);
    }
    return [head, rest];
  }

  function year() {
    var el = story.querySelector('.stamp .year');
    var box = rel(el), cs = getComputedStyle(el), text = (el.textContent || '1776').trim();
    var c = document.createElement('canvas'), x = c.getContext('2d');
    var fs = parseFloat(cs.fontSize) || 120;
    c.width = Math.ceil(box.w + fs); c.height = Math.ceil(fs * 1.4);
    x.font = cs.fontStyle + ' ' + cs.fontWeight + ' ' + fs + 'px ' + cs.fontFamily;
    x.textAlign = 'center'; x.textBaseline = 'middle'; x.fillStyle = '#fff';
    x.fillText(text, c.width / 2, c.height / 2);
    var data = x.getImageData(0, 0, c.width, c.height).data;
    var ox = box.x + box.w / 2 - c.width / 2, oy = box.y + box.h / 2 - c.height / 2;
    var all = grid(function (s) {
      var out = [];
      for (var y = s / 2; y < c.height; y += s) for (var xx = s / 2; xx < c.width; xx += s) {
        if (data[(Math.floor(y) * c.width + Math.floor(xx)) * 4 + 3] > 140) out.push({ x: ox + xx, y: oy + y, c: ink, a: 1, k: -1 });
      }
      return out;
    }, N, Math.max(2, fs / 26), 3);
    return [all.slice(0, NH), all.slice(NH)];
  }

  function engine() {
    var eng = (story.querySelector('.engine-figure') || {}).__engine;
    if (!eng || !eng.svg) return null;
    var paths = [].slice.call(eng.svg.querySelectorAll('path[data-part]')).filter(function (p) {
      var part = p.getAttribute('data-part');
      return part !== 'string' && !p.classList.contains('engine-leader');
    });
    var total = 0, lens = paths.map(function (p) { var l = p.getTotalLength(); total += l; return l; });
    var handN = Math.round(N * 0.012), restN = N - NH - handN, step = total / restN;
    var rest = [];
    paths.forEach(function (p, i) {
      var part = p.getAttribute('data-part'), k = GROUPS[part] || 0;
      var col = p.classList.contains('ink-soft') ? soft : ink, a = p.classList.contains('ink-soft') ? 0.8 : 1;
      for (var d = (i * 0.37 % 1) * step; d < lens[i]; d += step) {
        var q = p.getPointAtLength(d);
        if (k === 4 || k === 5) { q = rot(q, -(k === 4 ? SHUT : 0) * Math.PI / 180, V); }  // levers: unrotated
        rest.push({ x: q.x, y: q.y, c: col, a: a, k: k });
      }
    });
    rest = shuffleTake(rest, restN, 5);
    var r = rng(9);
    for (var h = 0; h < handN; h++) {                       // the boy's hand: a dot riding the lever tip
      var an = r() * Math.PI * 2, rad = Math.sqrt(r()) * 5.5;
      rest.push({ x: Math.cos(an) * rad, y: Math.sin(an) * rad, c: ink, a: 1, k: 6 });
    }
    var head = [];
    for (var s = 0; s < NH; s++) head.push({ x: s / (NH - 1), y: 0, c: ORANGE, a: 1, k: 7 });   // the string, by t
    return [head, rest];
  }

  function line(W) {
    var q = rel(story.querySelector('.quote')), base = Math.min(sheet.clientHeight - 40, q.y + q.h + 46);
    var x0 = W * 0.08, x1 = W * 0.92, head = [], rest = [];
    for (var i = 0; i < N; i++) {
      var t = i / (N - 1), y = base + Math.sin(t * Math.PI) * 14, row = (i % 3) - 1;
      var p = { x: x0 + (x1 - x0) * t, y: y + row * 1.6, c: ink, a: 0.55, k: -1 };
      rest.push(p);
    }
    rest.sort(function (a, b) { return Math.abs(a.x - W / 2) - Math.abs(b.x - W / 2); });   // the middle is the string
    head = rest.slice(0, NH).map(function (p) { return { x: p.x, y: p.y, c: ORANGE, a: 1, k: -1 }; });
    return [head, rest.slice(NH)];
  }

  function icon(W) {
    var e = rel(story.querySelector('.end')), size = Math.min(150, Math.max(70, e.y - 40));
    var cx = e.x + e.w / 2, top = Math.max(24, e.y - size - 22), k = size / 256;
    var P2 = function (pts) { return pts.map(function (p) { return [cx + (p[0] - 128) * k, top + (p[1] - 32) * k]; }); };
    var head = grid(function (s) { var o = []; fillPoly(P2([[96, 32], [160, 32], [160, 64], [136, 88], [136, 224], [120, 224], [120, 88], [96, 64]]), s, o, ORANGE, 1); return o; }, NH, 3, 13);
    var rest = grid(function (s) {
      var o = [];
      fillPoly(P2([[0, 96], [64, 96], [64, 160], [176, 160], [176, 208], [0, 208]]), s, o, LAV, 1);
      fillPoly(P2([[80, 96], [256, 96], [256, 208], [192, 208], [192, 144], [80, 144]]), s, o, LAV2, 1);
      return o.filter(function (p) { return Math.abs(p.x - cx) > 10 * k; });
    }, N - NH, 3, 17);
    return [head, rest];
  }

  // ---- WebGL
  var VS = [
    'attribute vec2 aP0, aP1; attribute vec4 aC0, aC1; attribute vec2 aK0, aK1; attribute float aSeed;',
    'uniform float uT, uTime, uSize, uBeam, uLift, uLever, uPlate, uHand, uStr, uLoose;',
    'uniform vec2 uRes, uEngO, uP, uV, uTip, uSa, uSc, uSb; uniform float uEngS;',
    'varying vec4 vC;',
    'float ease(float t) { return t < .5 ? 4. * t * t * t : 1. - pow(-2. * t + 2., 3.) / 2.; }',
    'vec2 rotAbout(vec2 p, float a, vec2 c) { float s = sin(a), k = cos(a); p -= c; return c + vec2(p.x * k - p.y * s, p.x * s + p.y * k); }',
    // a point of a shape, in sheet pixels, and how visible it is
    'vec3 place(vec2 p, float k, out float vis) {',
    '  vis = 1.;',
    '  if (k < -.5) return vec3(p, 0.);',
    '  if (k > .5 && k < 1.5) p = rotAbout(p, uBeam, uP);',
    '  else if (k > 1.5 && k < 2.5) { p.y -= uLift; vis = step(uP.y, p.y); }',
    '  else if (k > 2.5 && k < 3.5) { p.y += uLift; vis = step(uP.y, p.y) * step(p.y, 420.); }',
    '  else if (k > 3.5 && k < 4.5) p = rotAbout(p, uLever, uV);',
    '  else if (k > 4.5 && k < 5.5) p = rotAbout(p, uPlate, uV);',
    '  else if (k > 5.5 && k < 6.5) { p = uTip + p; vis = uHand; }',
    '  else if (k > 6.5) { float t = p.x; p = mix(mix(uSa, uSc, t), mix(uSc, uSb, t), t); vis = step(t, uStr); }',
    '  return vec3(uEngO + p * uEngS, 0.);',
    '}',
    'void main() {',
    '  float e = ease(clamp(uT * 2.6 - aK1.x * 1.6, 0., 1.));',
    '  float v0, v1; vec2 a = place(aP0, aK0.y, v0).xy, b = place(aP1, aK1.y, v1).xy;',
    '  vec2 p = mix(a, b, e);',
    '  p.y += (aSeed - .5) * 26. * sin(e * 3.1416);',
    '  p += vec2(sin(uTime * .4 + aSeed * 40.), cos(uTime * .33 + aSeed * 31.)) * (1.2 + uLoose * 6.);',
    '  gl_Position = vec4(p / uRes * 2. - 1., 0., 1.) * vec4(1., -1., 1., 1.);',
    '  gl_PointSize = uSize;',
    '  vC = mix(aC0, aC1, e); vC.a *= mix(v0, v1, e);',
    '}'].join('\n');
  var FS = [
    'precision highp float; varying vec4 vC; uniform float uSize;',
    'void main() {',
    '  float r = length(gl_PointCoord - .5) * uSize;',
    '  float a = (1. - smoothstep(uSize * .5 - .75, uSize * .5 + .25, r)) * vC.a;',
    '  if (a <= .01) discard;',
    '  gl_FragColor = vec4(vC.rgb, a);',
    '}'].join('\n');
  function shader(type, src) {
    var s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  var prog = gl.createProgram();
  try {
    gl.attachShader(prog, shader(gl.VERTEX_SHADER, VS)); gl.attachShader(prog, shader(gl.FRAGMENT_SHADER, FS));
  } catch (err) { console.error(err); return; }
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { console.error(gl.getProgramInfoLog(prog)); return; }
  gl.useProgram(prog);
  var U = {}, A = {};
  ['uT', 'uTime', 'uSize', 'uBeam', 'uLift', 'uLever', 'uPlate', 'uHand', 'uStr', 'uLoose', 'uRes', 'uEngO', 'uEngS', 'uP', 'uV', 'uTip', 'uSa', 'uSc', 'uSb']
    .forEach(function (u) { U[u] = gl.getUniformLocation(prog, u); });
  ['aP0', 'aP1', 'aC0', 'aC1', 'aK0', 'aK1', 'aSeed'].forEach(function (a) { A[a] = gl.getAttribLocation(prog, a); gl.enableVertexAttribArray(A[a]); });
  gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  gl.uniform2f(U.uP, P.x, P.y); gl.uniform2f(U.uV, V.x, V.y);

  var buffers = [], seedBuf = null, bound = -1, dpr = 1, W = 0, H = 0;
  function build() {
    var b = sheet.getBoundingClientRect();
    if (b.width < 50 || !story.__storyTimeline) return false;
    W = b.width; H = b.height; dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    gl.viewport(0, 0, canvas.width, canvas.height);
    N = W < 700 ? 2600 : 4600; NH = Math.round(N * 0.08);
    ink = token('--ink', '#ebecee'); soft = token('--ink-soft', '#8a8c91');
    var eng = engine();
    if (!eng) return false;
    shapes = [soot(W, H), year(), eng, line(W), icon(W)];
    buffers.forEach(function (x) { gl.deleteBuffer(x); });
    var byX = function (p, q) { return p.x - q.x || p.y - q.y; };
    var r = rng(42);
    buffers = shapes.map(function (sh, si) {
      var head = sh[0].slice(), rest = sh[1].slice();
      if (si !== 2) { head.sort(byX); rest.sort(byX); } else { rest.sort(byX); }   // the string keeps its order (t)
      var pts = head.concat(rest), buf = new Float32Array(N * 8);
      pts.forEach(function (p, i) {
        var px = p.k >= 0 ? (p.k === 7 ? 0.5 : p.x / 600) : p.x / W;   // where it lands, 0..1, for the delay
        buf.set([p.x, p.y, p.c[0], p.c[1], p.c[2], p.a, Math.min(1, Math.max(0, px)) * 0.85 + r() * 0.15, p.k], i * 8);
      });
      var gb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, gb); gl.bufferData(gl.ARRAY_BUFFER, buf, gl.STATIC_DRAW);
      return gb;
    });
    var seeds = new Float32Array(N), sr = rng(7);
    for (var i = 0; i < N; i++) seeds[i] = sr();
    if (seedBuf) gl.deleteBuffer(seedBuf);
    seedBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, seedBuf); gl.bufferData(gl.ARRAY_BUFFER, seeds, gl.STATIC_DRAW);
    gl.vertexAttribPointer(A.aSeed, 1, gl.FLOAT, false, 0, 0);
    gl.uniform2f(U.uRes, canvas.width, canvas.height);
    gl.uniform1f(U.uSize, (W < 700 ? 2.3 : 2.6) * dpr);
    bound = -1;
    built = true;
    return true;
  }
  function bind(k) {
    if (k === bound) return;
    var F = 4, S = 8 * F;
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers[k]);
    gl.vertexAttribPointer(A.aP0, 2, gl.FLOAT, false, S, 0); gl.vertexAttribPointer(A.aC0, 4, gl.FLOAT, false, S, 2 * F);
    gl.vertexAttribPointer(A.aK0, 2, gl.FLOAT, false, S, 6 * F);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers[k + 1]);
    gl.vertexAttribPointer(A.aP1, 2, gl.FLOAT, false, S, 0); gl.vertexAttribPointer(A.aC1, 4, gl.FLOAT, false, S, 2 * F);
    gl.vertexAttribPointer(A.aK1, 2, gl.FLOAT, false, S, 6 * F);
    bound = k;
  }

  /* the story's time as a place among the shapes: soot at the start, the year, the engine from its drawing beat
     until the quote, the string under the quote, the icon at the end */
  function place(tl) {
    var L = tl.labels || {}, t = tl.time();
    var stops = [[0, 0], [L.year, 1], [L.engine, 2], [L.liberty, 2], [L.quote, 3], [L.marked, 3], [L.end, 4]].filter(function (s) { return s[0] != null; });
    for (var i = 1; i < stops.length; i++) {
      if (t <= stops[i][0]) {
        var a = stops[i - 1], b = stops[i], f = b[0] > a[0] ? (t - a[0]) / (b[0] - a[0]) : 1;
        return a[1] + (b[1] - a[1]) * Math.min(1, Math.max(0, f));
      }
    }
    return stops[stops.length - 1][1];
  }

  var held = null, raf = 0;
  function frame(now) {
    raf = 0;
    if (overlay && overlay.hidden) return;
    var tl = story.__storyTimeline;
    if (!built && !build()) { raf = requestAnimationFrame(frame); return; }
    var p = held !== null ? held : place(tl), k = Math.min(shapes.length - 2, Math.floor(p));
    bind(k);
    var eng = story.querySelector('.engine-figure').__engine, st = eng.state, run = Math.min(1, Math.max(0, st.run));
    var psi = OMEGA * eng.time, th = AMP * run * Math.sin(psi), v = valveAt(psi, run), tip = leverTip(v);
    var bt = rot(TIE, th, P), dx = bt.x - tip.x, dy = bt.y - tip.y, d = Math.hypot(dx, dy) || 1;
    var h = 0.6 + 8.4 * Math.min(1, Math.max(0, (dMax - d) / Math.max(1, dMax - dMin))), nx = -dy / d, ny = dx / d;
    if (ny < 0) { nx = -nx; ny = -ny; }
    var fig = rel(story.querySelector('.engine-figure')), s = fig.w / 600;
    gl.uniform1f(U.uT, p - k); gl.uniform1f(U.uTime, now / 1000);
    gl.uniform1f(U.uLoose, Math.max(0, 1 - p));
    gl.uniform1f(U.uBeam, th); gl.uniform1f(U.uLift, R * th);
    gl.uniform1f(U.uLever, (SHUT + (OPEN - SHUT) * v) * Math.PI / 180); gl.uniform1f(U.uPlate, v * Math.PI / 2);
    gl.uniform2f(U.uTip, tip.x, tip.y);
    gl.uniform1f(U.uHand, parseFloat(getComputedStyle(eng.hand).opacity) || 0);
    gl.uniform1f(U.uStr, Math.min(1, Math.max(0, st.string)));
    gl.uniform2f(U.uSa, tip.x, tip.y); gl.uniform2f(U.uSc, (tip.x + bt.x) / 2 + nx * 2 * h, (tip.y + bt.y) / 2 + ny * 2 * h);
    gl.uniform2f(U.uSb, bt.x, bt.y);
    gl.uniform2f(U.uEngO, fig.x * dpr, fig.y * dpr); gl.uniform1f(U.uEngS, s * dpr);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    // positions are in CSS px; the shader works in device px for sheet shapes too
    gl.uniform2f(U.uRes, canvas.width / dpr, canvas.height / dpr);
    gl.uniform2f(U.uEngO, fig.x, fig.y); gl.uniform1f(U.uEngS, s);
    gl.drawArrays(gl.POINTS, 0, N);
    raf = requestAnimationFrame(frame);
  }
  function go() { if (!raf) raf = requestAnimationFrame(frame); }
  if (overlay) overlay.addEventListener('storyoverlay:open', function () { built = false; go(); });
  window.addEventListener('resize', function () { built = false; go(); });
  go();
  // review hook: hold a place among the shapes (0 soot .. 4 icon), or release()
  window.__storyParticles = { show: function (p) { held = p; go(); }, release: function () { held = null; go(); } };
})();
