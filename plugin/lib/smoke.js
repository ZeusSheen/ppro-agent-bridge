/*
 * smoke: api_smoke, fixed test cases for UXP calls that Adobe documents but the bridge has never run on a
 * real Premiere (removing markers / transitions / effects / keyframes, cloning and activating sequences,
 * audio effects by display name, bins, relinking, custom properties, MOGRT insertion, ...). The answers
 * decide which ported tools are real (see the uxp-port plan). Not an editing command.
 *
 * Safety: main.js registers it only in a dev build (lib/build.js; api_smoke is devOnly in actions.json), and it
 * runs only when the active project's name starts with PAB_TEST, whatever the guard says. A case
 * works on the scratch clip the runner placed (videoTrack / audioTrack at atSeconds), on project items the
 * runner names, or on objects it creates itself; it reads every change back and puts back what it changed
 * (cleanup steps). Whatever it could not put back is listed in `leftovers`. Opt-ins: allowTrackAdd, allowB72Writes
 * and allowExport (the Premiere 27.1 build 72 experiments, see "Premiere 27.1 build 72 experiments" below).
 *
 * A step is one API under test: pass (it did what the docs say, read back), fail (it ran, the read-back
 * disagrees), absent (no such method on this build), error (it threw), skipped (an input or opt-in is
 * missing). A case never throws for a step: only the PAB_TEST gate and missing inputs refuse the request.
 * Factory module.   deps: { ppro, core, timeline, projectLib, effects }
 */
module.exports = function (deps) {
  const ppro = deps.ppro;
  const core = deps.core;
  const timeline = deps.timeline;
  const projectLib = deps.projectLib;
  const effects = deps.effects;
  const BridgeError = core.BridgeError;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;
  const secs = core.secs;

  const PREFIX = "PAB_TEST";
  const LABEL = "PAB_API";
  const OPACITY = "AE.ADBE Opacity";
  const BLUR = "AE.ADBE Gaussian Blur 2";
  const LUMETRI = "AE.ADBE Lumetri";
  const DISSOLVE = "AE.ADBE Cross Dissolve New";

  class Absent extends Error {}

  /* obj[name] must be a method on this build; otherwise the step is "absent". */
  function need(obj, name, what) {
    if (!core.isFn(obj, name)) throw new Absent(`${what || "object"}.${name} is not a function on this build`);
    return obj;
  }

  const constant = (group, key, fallback) => {
    const g = ppro.Constants && ppro.Constants[group];
    return g && g[key] !== undefined ? g[key] : fallback;
  };
  const tt = (s) => ppro.TickTime.createWithSeconds(s);
  const unwrap = (v) => effects.plainValue(v);
  const near = (a, b, tol) => typeof a === "number" && typeof b === "number" && Math.abs(a - b) <= (tol || 1e-3);
  const samePath = (a, b) => String(a || "").replace(/\\/g, "/").toLowerCase() === String(b || "").replace(/\\/g, "/").toLowerCase();

  /* ---------- the per-request recorder ---------- */

  function recorder() {
    const steps = [];
    const cleanups = [];
    const leftovers = [];
    async function step(api, fn) {
      const t0 = Date.now();
      const entry = { api, status: "pass" };
      try {
        const r = await fn();
        if (r && r.skip) { entry.status = "skipped"; entry.detail = r.skip; }
        else if (r === false || (r && r.pass === false)) entry.status = "fail";
        if (r && r.detail !== undefined) entry.detail = r.detail;
      } catch (e) {
        entry.status = e instanceof Absent ? "absent" : "error";
        entry.detail = core.errorMessage(e);
      }
      entry.ms = Date.now() - t0;
      steps.push(entry);
      return entry.status === "pass";
    }
    /* Undo work for the end of the case; `what` goes to leftovers when it fails. */
    function undo(what, fn) { cleanups.push({ what, fn }); }
    async function runCleanups() {
      while (cleanups.length) {
        const c = cleanups.pop();
        const ok = await step(`cleanup: ${c.what}`, c.fn);
        if (!ok) leftovers.push(c.what);
      }
    }
    return { steps, leftovers, step, undo, runCleanups };
  }

  /* ---------- shared lookups ---------- */

  function tx(env, label, build) {
    return core.runTransaction(env.project, `${LABEL} ${env.name}: ${label}`, build, env.ctx);
  }

  function requireInputs(params, names, caseName) {
    const missing = names.filter((n) => params[n] === undefined || params[n] === null || params[n] === "");
    if (missing.length) throw new BridgeError("BAD_PARAMS", `Case ${caseName} needs ${missing.join(", ")}.`);
  }

  async function scratchClip(env, kind) {
    const idx = kind === "video" ? env.params.videoTrack : env.params.audioTrack;
    return timeline.itemAt(env.sequence, kind, idx, env.params.atSeconds);
  }

  async function componentsOf(chain) {
    const out = [];
    const n = tryGetSync(() => chain.getComponentCount(), 0) || 0;
    for (let i = 0; i < n; i++) {
      const c = tryGetSync(() => chain.getComponentAtIndex(i));
      out.push({ index: i, component: c, matchName: c ? await tryGet(() => c.getMatchName()) : null });
    }
    return out;
  }

  async function paramList(comp, max) {
    const out = [];
    const n = tryGetSync(() => comp.getParamCount(), 0) || 0;
    for (let i = 0; i < n && i < (max || 80); i++) {
      const p = tryGetSync(() => comp.getParam(i));
      if (!p) { out.push({ index: i, error: "no param" }); continue; }
      const start = await tryGet(() => p.getStartValue());
      let raw = start && start.value !== undefined ? start.value : start;
      while (raw && typeof raw === "object" && Object.keys(raw).length === 1 && raw.value !== undefined) raw = raw.value;
      let type = raw === null || raw === undefined ? "none" : typeof raw;
      if (raw && typeof raw === "object") type = ppro.MogrtText && raw instanceof ppro.MogrtText ? "MogrtText" : "object";
      out.push({ index: i, displayName: tryGetSync(() => p.displayName), type, value: type === "object" || type === "MogrtText" ? null : unwrap(raw),
                 keyframed: !!tryGetSync(() => p.isTimeVarying(), false) });
    }
    return out;
  }

  const findComponent = async (chain, matchName) => (await componentsOf(chain)).filter((c) => c.matchName === matchName);

  function markerList(markers) { return (tryGetSync(() => markers.getMarkers(), []) || []); }

  function findMarker(markers, guid, name) {
    for (const m of markerList(markers)) {
      if (guid && tryGetSync(() => String(m.guid)) === guid) return m;
      if (!guid && tryGetSync(() => m.getName()) === name) return m;
    }
    return null;
  }

  async function sequencesOf(project) {
    const list = (await project.getSequences()) || [];
    return list.map((s) => ({ seq: s, name: tryGetSync(() => s.name), guid: core.readGuid(s) }));
  }

  /* A host object's readable primitives, own and inherited (a RectF keeps width / height as prototype getters, so
   * JSON.stringify shows {} — the 22 Oct report did). */
  function hostView(v) {
    if (v === null || v === undefined) return null;
    if (typeof v !== "object") return v;
    const out = {};
    let o = v;
    for (let depth = 0; o && o !== Object.prototype && depth < 3; depth++) {
      for (const k of tryGetSync(() => Object.getOwnPropertyNames(o), []) || []) {
        if (k === "constructor" || k === "__proto__" || Object.prototype.hasOwnProperty.call(out, k)) continue;
        const x = tryGetSync(() => v[k]);
        if (x === null || typeof x === "number" || typeof x === "string" || typeof x === "boolean") out[k] = x;
      }
      o = tryGetSync(() => Object.getPrototypeOf(o));
    }
    return out;
  }

  const SETTINGS_GETTERS = ["getVideoFrameRect", "getPreviewFrameRect", "getVideoFrameRate", "getVideoPixelAspectRatio",
    "getVideoFieldType", "getVideoDisplayFormat", "getMaxRenderQuality", "getMaximumBitDepth",
    "getCompositeInLinearColor", "getEditingMode", "getPreviewCodec", "getPreviewFileFormat", "getAudioSampleRate",
    "getAudioChannelCount", "getAudioChannelType", "getAudioDisplayFormat"];

  /* A sequence's frame size (getFrameSize) and every SequenceSettings getter from a fresh getSettings, as plain data
   * ("absent": no such getter on this build; null: it threw or returned nothing). */
  async function settingsView(seq) {
    const size = await tryGet(() => seq.getFrameSize());
    const out = { frameSize: size ? { width: tryGetSync(() => size.width), height: tryGetSync(() => size.height) } : null };
    const s = await tryGet(() => seq.getSettings());
    if (!s) return Object.assign(out, { settings: null });
    for (const g of SETTINGS_GETTERS) out[g.slice(3)] = core.isFn(s, g) ? hostView(tryGetSync(() => s[g]())) : "absent";
    return out;
  }

  async function entryFor(env) {
    requireInputs(env.params, ["itemName"], env.name);
    return projectLib.resolveClip(env.project, env.params.itemName, env.params.binPath);
  }

  async function findInProject(project, name) {
    return (await projectLib.walkProject(project)).filter((e) => e.clip.name === name);
  }

  async function findBin(folder, name) {
    for (const it of (await tryGet(() => folder.getItems(), [])) || []) {
      const f = tryGetSync(() => ppro.FolderItem.cast(it));
      if (f && f.name === name) return f;
    }
    return null;
  }

  function removeTrackItems(env, items, label) {
    const editor = ppro.SequenceEditor.getEditor(env.sequence);
    const mediaAny = constant("MediaType", "ANY", undefined);
    let err = null;
    ppro.TrackItemSelection.createEmptySelection((sel) => {
      try {
        for (const it of items) sel.addItem(it, true);
        tx(env, label, () => editor.createRemoveItemsAction(sel, false, mediaAny, false));
      } catch (e) { err = e; }
    });
    if (err) throw err;
    return true;
  }

  /* ==================================================================== Premiere 27.1 build 72 experiments ======
   * Build 72 added UXP members that Adobe has neither documented nor declared in its typings yet; probe_api gives
   * every one arity 0, so their argument lists are unknown. b72_signatures only looks: typeof / length / source text,
   * candidate argument lists for each create*Action, a positional type oracle, and reads. b72_subclip_time reads the
   * time base of a subclip it makes and places (and removes again). b72_track_state / b72_clip_speed / b72_new_items
   * (allowB72Writes) and b72_export_area (allowExport) execute what was found, on the scratch region and the runner's
   * bin, and put everything back.
   *
   * A candidate is BUILT inside project.lockedAccess and never added to a transaction. An Action only describes an
   * edit: Premiere applies it when compoundAction.addAction puts it into executeTransaction. core.runTransaction
   * relies on that already: it builds every Action of a request before the first addAction, and when a later one fails
   * to build, the ones already built are dropped and nothing changes (outcome not_committed). b72_signatures also
   * reads the scratch tracks' lock / target state, the scratch clip's speed and end, the timeline selection and the
   * project items before and after its builds, and fails a step if any of them moved. A control step builds a
   * documented Action (a track rename) the same way: live on build 72 it builds ("Action"), so a candidate that does
   * not build is refused by its argument list, not by the way it is built.
   *
   * Stale objects (live, build 72, 9 Dec 2026): a track, track item or selection fetched before a transaction and used
   * after it throws "The script object is no longer valid." (seen once without a transaction in between too). So
   * these cases fetch the sequence (the active one, same guid), its tracks and clips again before every build, read-back
   * and restore, and a build that still meets a stale object is fetched and tried again (twice, 150 ms apart).
   */
  const B72_OPT_IN = "opt-in: allowB72Writes (undocumented Premiere 27.1 build 72 actions, executed for real)";
  const B72_RISKY = "opt-in: allowB72Risky (a call that crashed Premiere 27.1 build 72 once)";
  /* A line in the panel log (and the console) BEFORE a call that may take Premiere down: the last one says where. */
  const trace = (text) => {
    try { if (typeof deps.log === "function") deps.log(`api_smoke ${text}`); } catch (e) { /* the log is best effort */ }
    try { console.log(`api_smoke ${text}`); } catch (e) { /* idem */ }
  };
  const srcHead = (fn) => tryGetSync(() => String(fn).slice(0, 200), "(String() threw)");
  const isPlainValue = (v) => v === null || ["number", "string", "boolean"].indexOf(typeof v) >= 0;
  const errText = (e) => core.errorMessage(e);
  const STALE = /no longer valid/i;
  const NOT_ENOUGH = /not enough parameters/i;
  const ILLEGAL = /illegal parameter type/i;
  const isThenable = (v) => !!v && (typeof v === "object" || typeof v === "function") && typeof v.then === "function";

  /* What owner[name] is, without calling it: a function's typeof / length / source head, a getter's (found on the
   * prototype chain, its value not read), or a constant's value. */
  function shapeOf(owner, name) {
    if (owner === null || owner === undefined) return { typeof: "no owner" };
    let desc = null;
    for (let o = owner, d = 0; o && !desc && d < 6; d++) {
      desc = tryGetSync(() => Object.getOwnPropertyDescriptor(o, name));
      o = tryGetSync(() => Object.getPrototypeOf(o));
    }
    if (desc && typeof desc.get === "function") {
      return { typeof: "getter", length: desc.get.length, source: srcHead(desc.get), setter: typeof desc.set === "function" };
    }
    let v;
    try { v = owner[name]; } catch (e) { return { typeof: "read threw", error: errText(e) }; }
    if (typeof v === "function") return { typeof: "function", length: v.length, source: srcHead(v) };
    return isPlainValue(v) ? { typeof: v === null ? "null" : typeof v, value: v } : { typeof: typeof v };
  }

  /* What a call returned: type, constructor name and member names (own and inherited, a few levels). */
  function returnedView(v) {
    if (v === null || v === undefined) return { type: String(v) };
    if (typeof v !== "object" && typeof v !== "function") return { type: typeof v, value: v };
    if (Array.isArray(v)) return { type: "array", length: v.length, first: v.length ? returnedView(v[0]) : null };
    const keys = [];
    let o = v;
    // up to (not into) any realm's Object.prototype: the one whose own prototype is null
    for (let d = 0; o && tryGetSync(() => Object.getPrototypeOf(o)) !== null && d < 3; d++) {
      for (const k of tryGetSync(() => Object.getOwnPropertyNames(o), []) || []) {
        if (k !== "constructor" && keys.indexOf(k) < 0) keys.push(k);
      }
      o = tryGetSync(() => Object.getPrototypeOf(o));
    }
    return { type: typeof v, ctor: tryGetSync(() => v.constructor && v.constructor.name) || null, keys: keys.slice(0, 30) };
  }

  /* ---------- fresh objects ---------- */

  /* The active sequence fetched again (only when it is still the sequence the request started on). */
  async function freshSequence(env) {
    const s = await tryGet(() => env.project.getActiveSequence());
    if (s && env.sequenceGuid && core.readGuid(s) === env.sequenceGuid) env.sequence = s;
    return env.sequence;
  }
  async function freshTrack(env, kind, idx) {
    await freshSequence(env);
    return timeline.getTrack(env.sequence, kind, idx);
  }
  /* The clip on a track that covers `at`, fetched again; null when there is none. */
  async function freshItem(env, kind, idx, at) {
    await freshSequence(env);
    return tryGet(() => timeline.itemAt(env.sequence, kind, idx, at));
  }
  /* An owner to fetch again before each build (an object fetched earlier may be stale). */
  const refetch = (fn) => ({ __refetch: fn });
  const ownerOf = async (o) => (o && o.__refetch ? o.__refetch() : o);
  const argsOf = async (a) => (typeof a === "function" ? a() : a);

  /* One build of owner[method](...args) inside lockedAccess, never added to a transaction. owner may be a refetch()
   * wrapper and args a factory: then a stale object is fetched again and the build tried again (twice at most).
   * -> {built: true, value, argv, owner, staleRetries} | {threw, staleRetries} */
  async function buildOnce(env, owner, method, args) {
    let staleRetries = 0;
    for (;;) {
      let threw = null;
      let r;
      let o;
      let a = [];
      try {
        o = await ownerOf(owner);
        a = await argsOf(args);
      } catch (e) { threw = `(fetching the objects) ${errText(e)}`; }
      if (threw === null) {
        env.project.lockedAccess(() => {
          try { r = o[method](...a); } catch (e) { threw = errText(e); }
        });
        if (threw === null && isThenable(r)) {
          try { r = await r; } catch (e) { threw = `(promise rejected) ${errText(e)}`; }
        }
      }
      const canRefetch = (owner && owner.__refetch) || typeof args === "function";
      if (threw !== null && STALE.test(threw) && canRefetch && staleRetries < 2) {
        staleRetries += 1;
        await core.sleep(150);
        await freshSequence(env);
        continue;
      }
      return threw === null ? { built: true, value: r, argv: a, owner: o, staleRetries } : { threw, staleRetries };
    }
  }

  /* Each candidate [label, args] (args: a list or a factory) built in turn, until one builds when `first` is set.
   * -> [{args, built: true, returned, value, argv, owner} | {args, threw}] (staleRetries when there were any) */
  async function buildForms(env, owner, method, forms, first) {
    const out = [];
    for (const [label, args] of forms) {
      const r = await buildOnce(env, owner, method, args);
      const extra = r.staleRetries ? { staleRetries: r.staleRetries } : {};
      if (!r.built) { out.push(Object.assign({ args: label, threw: r.threw }, extra)); continue; }
      out.push(Object.assign({ args: label, built: true, returned: returnedView(r.value), value: r.value, argv: r.argv, owner: r.owner }, extra));
      if (first) break;
    }
    return out;
  }
  const plainTries = (tries) => tries.map((t) => {
    if (!t.built) return t;
    return Object.assign({ args: t.args, built: true, returned: t.returned }, t.staleRetries ? { staleRetries: t.staleRetries } : {});
  });
  /* The first form that builds, for a case that executes it: {hit: {label, args, owner} | null, tried}. */
  async function pickForm(env, owner, method, forms) {
    const tried = await buildForms(env, owner, method, forms, true);
    const hit = tried.find((t) => t.built);
    return { hit: hit ? { label: hit.args, args: hit.argv, owner: hit.owner } : null, tried: plainTries(tried) };
  }

  /* One transaction whose Action is built from objects fetched just before it (argsOf(fresh)); a build that meets a
   * stale object adds nothing (runTransaction builds before the first addAction), so it is fetched and run again
   * (three tries). -> the fetched args */
  async function txFresh(env, label, fresh, build) {
    for (let attempt = 1; ; attempt++) {
      const a = await argsOf(fresh);
      try {
        tx(env, label, () => build(a));
        return a;
      } catch (e) {
        if (!STALE.test(errText(e)) || attempt >= 3 || env.ctx.sideEffects) throw e;
        await core.sleep(150);
        await freshSequence(env);
      }
    }
  }

  /* One step per create*Action: pass when a candidate built, fail when none did, absent when it is no function. */
  async function signatureStep(env, api, owner, method, forms) {
    return env.rec.step(api, async () => {
      const shape = shapeOf(await ownerOf(owner), method);
      if (shape.typeof !== "function") throw new Absent(`${api} is not a function on this build (${shape.typeof})`);
      const tried = plainTries(await buildForms(env, owner, method, forms, false));
      const built = tried.filter((t) => t.built).map((t) => t.args);
      return { pass: built.length > 0, detail: { shape, built, candidates: tried } };
    });
  }

  /* Constants a class carries (EXPORT_AREA_*, AUDIO_TIMESCALER_MODE_*, ...): name -> value. */
  function constantsOf(owner, prefix) {
    const out = {};
    for (let o = owner, d = 0; o && o !== Object.prototype && d < 3; d++) {
      for (const k of tryGetSync(() => Object.getOwnPropertyNames(o), []) || []) {
        if (k.indexOf(prefix) === 0 && !(k in out)) out[k] = tryGetSync(() => { const v = owner[k]; return isPlainValue(v) ? v : typeof v; });
      }
      o = tryGetSync(() => Object.getPrototypeOf(o));
    }
    return out;
  }

  /* Every item of the project tree, bins included, with the bin holding it: {item, parent, binPath, name, key}. */
  async function rawItems(project) {
    const root = await project.getRootItem();
    const out = [];
    const queue = [{ folder: root, binPath: "" }];
    for (let i = 0; i < queue.length; i++) {
      const { folder, binPath } = queue[i];
      for (const it of (await tryGet(() => folder.getItems(), [])) || []) {
        const name = tryGetSync(() => it.name);
        const id = core.isFn(it, "getId") ? tryGetSync(() => String(it.getId())) : null;
        out.push({ item: it, parent: folder, binPath, name, key: id || `${binPath}/${name}` });
        const sub = tryGetSync(() => ppro.FolderItem.cast(it));
        if (sub) queue.push({ folder: sub, binPath: binPath ? `${binPath}/${name}` : name });
      }
    }
    return out;
  }

  /* The scratch tracks (videoTrack / audioTrack; else the top ones) as [label, class, kind, index]. */
  async function scratchTracks(env) {
    const out = [];
    for (const kind of ["video", "audio"]) {
      const given = kind === "video" ? env.params.videoTrack : env.params.audioTrack;
      const idx = typeof given === "number" ? given : (await timeline.trackCount(env.sequence, kind)) - 1;
      if (idx < 0) continue;
      await timeline.getTrack(env.sequence, kind, idx);  // NOT_FOUND before anything is built
      out.push([`${kind === "video" ? "V" : "A"}${idx + 1}`, kind === "video" ? "VideoTrack" : "AudioTrack", kind, idx]);
    }
    return out;
  }

  const lockedOf = async (track) => tryGet(() => track.locked, "unreadable");
  const targetedOf = async (track) => (core.isFn(track, "isTargeted") ? tryGet(() => track.isTargeted(), "unreadable") : "absent");

  async function speedView(it) {
    if (!it) return null;
    return {
      speed: unwrap(await tryGet(() => it.getSpeed())),
      reversed: core.isFn(it, "isSpeedReversed") ? await tryGet(() => it.isSpeedReversed(), "unreadable") : "absent",
      start: secs(await tryGet(() => it.getStartTime())),
      end: secs(await tryGet(() => it.getEndTime())),
    };
  }

  /* What the build-only probes must not move, all read from fresh objects: track lock / target, the scratch clip's
   * speed and span, the timeline selection and the project items. */
  async function b72Snapshot(env, tracks, clipAt) {
    const out = { tracks: {} };
    for (const [label, , kind, idx] of tracks) {
      const t = await freshTrack(env, kind, idx);
      out.tracks[label] = { locked: await lockedOf(t), targeted: await targetedOf(t) };
    }
    out.clip = typeof clipAt === "number" ? await speedView(await freshItem(env, "video", env.params.videoTrack, clipAt)) : null;
    const sel = await tryGet(() => env.sequence.getSelection());
    out.selected = sel ? ((await tryGet(() => sel.getTrackItems(), [])) || []).length : "unreadable";
    out.projectItems = (await rawItems(env.project)).map((e) => e.key).sort();
    return out;
  }

  /* ---------- clip speed ---------- */

  /* A ClipSpeedOptions with each [setter, value] called in turn: a setter that throws or is missing is recorded and the
   * rest still run; one that returns an object hands that on (builder style). -> {options, setters, after} */
  function speedOptions(sets) {
    let o = new ppro.ClipSpeedOptions();
    const setters = {};
    for (const [setter, value] of sets) {
      if (!core.isFn(o, setter)) { setters[setter] = "absent"; continue; }
      try {
        const r = o[setter](value);
        setters[setter] = { value: secs(value) !== null ? { seconds: secs(value) } : value, returned: returnedView(r) };
        if (r && typeof r === "object" && !isThenable(r)) o = r;
      } catch (e) { setters[setter] = { value: secs(value) !== null ? { seconds: secs(value) } : value, threw: errText(e) }; }
    }
    return { options: o, setters, after: speedOptionsView(o) };
  }
  const SPEED_GETTERS = ["getSpeed", "getDuration", "getReverseSpeed", "getMaintainAudioPitch", "getRippleEdit", "getAudioTimeScalerMode"];
  function speedOptionsView(o) {
    const out = {};
    for (const g of SPEED_GETTERS) {
      if (!core.isFn(o, g)) { out[g] = "absent"; continue; }
      try { const v = o[g](); out[g] = secs(v) !== null ? secs(v) : unwrap(v); } catch (e) { out[g] = `error: ${errText(e)}`; }
    }
    return out;
  }
  /* The setters for one speed: speed (in whatever unit), optionally a duration, forward or reversed, pitch kept,
   * ripple off, audio time scaler 0 (OMEGA). */
  function speedSets(speed, reverse, duration) {
    const sets = [["setSpeed", speed]];
    if (duration !== undefined) sets.push(["setDuration", duration]);
    return sets.concat([["setReverseSpeed", reverse], ["setMaintainAudioPitch", true], ["setRippleEdit", false],
      ["setAudioTimeScalerMode", 0]]);
  }
  /* The scratch clip's index in its track's clip list (to fetch it inside lockedAccess), or -1. */
  async function clipIndexOf(env, idx, start) {
    const list = await tryGet(async () => timeline.clipItems(await freshTrack(env, "video", idx)), []);
    for (let i = 0; i < (list || []).length; i++) {
      if (near(secs(await tryGet(() => list[i].getStartTime())), start, 1e-4)) return i;
    }
    return -1;
  }
  /* createSetClipSpeedAction(trackItem, options) with the track and the clip fetched INSIDE lockedAccess (synchronous
   * reads only: a read that returns a promise cannot be used there, and that is reported). Built, never executed. */
  function buildSpeedInsideLock(env, idx, clipIndex, options) {
    let out = null;
    env.project.lockedAccess(() => {
      try {
        const track = env.sequence.getVideoTrack(idx);
        if (isThenable(track)) { out = { threw: "getVideoTrack returns a promise: nothing to fetch inside lockedAccess" }; return; }
        const items = track.getTrackItems(constant("TrackItemType", "CLIP", 1), false);
        if (isThenable(items)) { out = { threw: "getTrackItems returns a promise: nothing to fetch inside lockedAccess" }; return; }
        const r = ppro.ClipSpeed.createSetClipSpeedAction(items[clipIndex], options);
        out = { built: true, returned: returnedView(r) };
      } catch (e) { out = { threw: errText(e) }; }
    });
    return out;
  }

  /*
   * ClipSpeed.createSetClipSpeedAction's first argument (round 3). Live on build 72: (trackItem, options) is "Invalid
   * parameter." with every filled options variant, (options, trackItem) "the 2nd must be ClipSpeedOptions", setSpeed
   * takes a multiplier (2 = 200 %; 200 threw "... no greater than 100."), and every setter returns the options. So the
   * forms below try other first arguments, each made from objects fetched just before and, for the selections, made in
   * the same lockedAccess (or createEmptySelection callback) the Action is built in. A form is
   * {label, prepare(env, item) -> {wrap?, build(options), finish?}}: build runs inside wrap (default: run it), inside
   * lockedAccess for a build-only try or inside the transaction for a write; finish puts back what prepare changed
   * (the timeline selection) and says what it found.
   */
  const TIS = () => ppro.TrackItemSelection;
  const speedAction = (...a) => ppro.ClipSpeed.createSetClipSpeedAction(...a);
  /* A TrackItemSelection of the item made right now (inside the caller's lock); a promise cannot be used there. */
  function selectionNow(item) {
    const sel = TIS().createWithTrackItems([item]);
    if (isThenable(sel)) throw new Error("createWithTrackItems returns a promise: it cannot be made inside lockedAccess");
    return sel;
  }
  /* The timeline selection's track items, as a list (null when unreadable). */
  async function selectedItems(seq) {
    const sel = await tryGet(() => seq.getSelection());
    return sel ? (await tryGet(() => sel.getTrackItems(), [])) || [] : null;
  }
  /* The timeline selection set to `items` (cleared for none); -> the number selected after. */
  async function selectItems(env, items) {
    const seq = await freshSequence(env);
    if (!items.length) await seq.clearSelection();
    else {
      let r;
      TIS().createEmptySelection((sel) => { for (const it of items) sel.addItem(it, true); r = seq.setSelection(sel); });
      if (isThenable(r)) await r;
    }
    const now = await selectedItems(await freshSequence(env));
    return now ? now.length : null;
  }
  const SPEED_FORMS = [
    { label: "(trackItem, options)", prepare: async (env, item) => ({ build: (o) => speedAction(item, o) }) },
    { label: "(createWithTrackItems([trackItem]) in the same lock, options)",
      prepare: async (env, item) => ({ build: (o) => speedAction(selectionNow(item), o) }) },
    { label: "(createEmptySelection + addItem, built in its callback, options)", prepare: async (env, item) => {
      let sel = null;
      return {
        wrap: (fn) => TIS().createEmptySelection((s) => { s.addItem(item, true); sel = s; fn(); }),
        build: (o) => speedAction(sel, o),
      };
    } },
    { label: "(sequence.getSelection() after setSelection(the clip), options)", prepare: async (env, item) => {
      const before = (await selectedItems(await freshSequence(env))) || [];
      const set = await selectItems(env, [item]);
      const current = await (await freshSequence(env)).getSelection();
      return {
        build: (o) => speedAction(current, o),
        finish: async () => ({ selectedBefore: before.length, selectedWhileSet: set, selectedAfterRestore: await selectItems(env, before) }),
      };
    } },
    { label: "(the clip's ClipProjectItem, options)", prepare: async (env, item) => {
      const pi = await item.getProjectItem();
      const clip = pi ? ppro.ClipProjectItem.cast(pi) : null;
      return { build: (o) => speedAction(clip, o) };
    } },
    { label: "(sequence, options)", prepare: async (env) => {
      const seq = await freshSequence(env);
      return { build: (o) => speedAction(seq, o) };
    } },
    { label: "(sequence, createWithTrackItems([trackItem]), options)", prepare: async (env, item) => {
      const seq = await freshSequence(env);
      return { build: (o) => speedAction(seq, selectionNow(item), o) };
    } },
    { label: "(createWithTrackItems([trackItem]), options, true)", prepare: async (env, item) => ({ build: (o) => speedAction(selectionNow(item), o, true) }) },
    { label: "(createWithTrackItems([trackItem]), options, false)", prepare: async (env, item) => ({ build: (o) => speedAction(selectionNow(item), o, false) }) },
  ];
  /* The options for one speed (a multiplier) and direction: "every setter" or "setSpeed only" (plus setReverseSpeed for
   * a reversed or restoring change). */
  const SPEED_OPTION_SETS = {
    "every setter": (speed, reverse) => speedSets(speed, reverse),
    "setSpeed only": (speed, reverse) => (reverse === undefined ? [["setSpeed", speed]] : [["setSpeed", speed], ["setReverseSpeed", reverse]]),
  };
  /* One form, build-only: prepared from the fresh item, built inside lockedAccess (inside its wrap), never executed;
   * then its finish. -> {built: true, returned} | {threw}, plus what finish found */
  async function trySpeedForm(env, form, itemNow, sets) {
    let out;
    let prep = null;
    try {
      prep = await form.prepare(env, await itemNow());
      env.project.lockedAccess(() => {
        const run = () => {
          try { out = { built: true, returned: returnedView(prep.build(speedOptions(sets).options)) }; } catch (e) { out = { threw: errText(e) }; }
        };
        try { (prep.wrap || ((f) => f()))(run); } catch (e) { out = out || { threw: `(wrap) ${errText(e)}` }; }
      });
    } catch (e) { out = { threw: `(prepare) ${errText(e)}` }; }
    if (!out) out = { threw: "the build did not run (the wrap never called back)" };
    if (prep && prep.finish) {
      try { out.finish = await prep.finish(); } catch (e) { out.finish = { threw: errText(e) }; }
    }
    return out;
  }
  /* One form, executed: prepared from the fresh item, one transaction (inside its wrap), then its finish. */
  async function runSpeedForm(env, form, itemNow, sets, label) {
    const prep = await form.prepare(env, await itemNow());
    try {
      let err = null;
      (prep.wrap || ((f) => f()))(() => {
        try { tx(env, label, () => prep.build(speedOptions(sets).options)); } catch (e) { err = e; }
      });
      if (err) throw err;
    } finally {
      if (prep.finish) await tryGet(() => prep.finish());
    }
  }

  /* ---------- the positional type oracle ---------- */

  /* The candidate values of the type oracle, fetched fresh for each position: [[type, value]]; a type this build cannot
   * make is left out and listed in `unavailable`. `string` is the oracle's string (a path into a missing folder for
   * calls that would write or export). */
  async function oracleValues(env, string) {
    const { project } = env;
    const seq = await freshSequence(env);
    const root = await tryGet(() => project.getRootItem());
    const bin = root && env.params.binName ? await findBin(root, env.params.binName) : null;
    const entry = env.params.itemName ? await tryGet(() => entryFor(env)) : null;
    const size = await tryGet(() => seq.getFrameSize());
    const w = (size && size.width) || 1920;
    const h = (size && size.height) || 1080;
    const make = (fn) => { const v = tryGetSync(fn); return isThenable(v) ? null : v; };
    const list = [
      ["string", string], ["integer", 1080], ["float", 0.5], ["boolean", true], ["Project", project], ["Sequence", seq],
      ["root FolderItem", root], ["bin FolderItem", bin], ["ClipProjectItem", entry ? entry.clip : null],
      ["TickTime", make(() => tt(1))],
      ["FrameRate", core.isFn(ppro.FrameRate, "createWithValue") ? make(() => ppro.FrameRate.createWithValue(59.94)) : null],
      ["RectF", typeof ppro.RectF === "function" ? make(() => { const r = new ppro.RectF(); r.width = w; r.height = h; return r; }) : null],
      ["Color", greyColor()],
      ["Guid", core.isFn(ppro.Guid, "fromString") ? make(() => ppro.Guid.fromString("6a9c2f4e-1b3d-4e5f-8a7b-9c0d1e2f3a4b")) : null],
      ["array", []], ["null", null]];
    const missing = ([t, v]) => t !== "null" && (v === null || v === undefined);
    return { values: list.filter((x) => !missing(x)), unavailable: list.filter(missing).map(([t]) => t) };
  }

  /*
   * Positional type oracle for owner[method]: for k = 1..maxPos, keep an accepted prefix and try each candidate type
   * at position k. "Not Enough Parameters" or a build: the type is accepted at k (more may follow); "Illegal Parameter
   * type": rejected at k; anything else: recorded as is. Depth first over the accepted types (`budget` calls at most),
   * stopping at the first full list that builds. Build-only inside lockedAccess, refetching on a stale object.
   * dangerous (a call that would write a file or export): a plain call, never inside the lock; its strings point into
   * a folder that does not exist, and no position past maxPos (below the call's least possible arity) is tried, so
   * every call errors; one that returns all the same is recorded as calledThrough and stops the oracle.
   * o.values(k) (optional, async): the candidates for position k ({values: [[type, value]], unavailable}) instead of
   * oracleValues' 16; o.deadline (optional, a Date.now() value): no call after it (timeHit); o.through(labels, value)
   * (optional, async, dangerous only): whether a call that returned is the answer (false: recorded under other, the
   * oracle goes on); o.extendOnReturn (dangerous only): such a return counts as accepted at k too (the list was long
   * enough to be called, so more positions are tried after it; exportSequenceWithArea returned false for 2 arguments).
   * -> {accepted: {k: [types]}, rejected, other, built: {args, returned} | null, calledThrough, calls, rows, unavailable,
   *     timeHit}
   */
  async function typeOracle(env, owner, method, o) {
    const maxPos = o.maxPos || 7;
    const budget = o.budget || 240;
    const late = () => o.deadline !== undefined && Date.now() > o.deadline;
    let timeHit = false;
    const rows = [];
    let calls = 0;
    let built = null;
    let calledThrough = null;
    let unavailable = [];
    const pick = (vals, labels) => labels.map((l) => vals.find((x) => x[0] === l)[1]);
    const attempt = async (labels, first) => {
      calls += 1;
      if (o.dangerous) {
        try {
          const target = await ownerOf(owner);
          let r = target[method](...pick(first.values, labels));
          if (isThenable(r)) r = await r;
          // o.through(labels, value): false = a return that is not the answer (e.g. false and no file): go on
          if (o.through && !(await o.through(labels, r))) return { threw: `returned ${JSON.stringify(returnedView(r))}, no result`, noResult: true };
          calledThrough = { args: labels, returned: returnedView(r) };
          return { built: true, value: r };
        } catch (e) { return { threw: errText(e) }; }
      }
      let vals = first;
      let n = 0;
      return buildOnce(env, owner, method, async () => {
        if (n++ > 0) vals = await oracleValues(env, o.string);
        return pick(vals.values, labels);
      });
    };
    const explore = async (prefix, k) => {
      if (built || calledThrough || k > maxPos || calls >= budget || timeHit) return;
      const vals = o.values ? await o.values(k) : await oracleValues(env, o.string);
      unavailable = vals.unavailable;
      const row = { position: k, prefix: prefix.slice(), accepted: [], rejected: [], other: [] };
      rows.push(row);
      for (const [type] of vals.values) {
        if (calls >= budget) { row.budgetHit = true; break; }
        if (late()) { timeHit = true; row.timeHit = true; break; }
        const r = await attempt(prefix.concat([type]), vals);
        if (r.built) {
          row.accepted.push(type);
          if (!o.dangerous) built = { args: prefix.concat([type]), returned: returnedView(r.value) };
          return;
        }
        if (NOT_ENOUGH.test(r.threw) || (r.noResult && o.extendOnReturn)) row.accepted.push(type);
        else if (ILLEGAL.test(r.threw)) row.rejected.push(type);
        else row.other.push({ type, error: r.threw });
      }
      for (const type of row.accepted) {
        await explore(prefix.concat([type]), k + 1);
        if (built || calledThrough) return;
      }
    };
    await explore([], 1);
    const byPos = (key) => {
      const out = {};
      for (const r of rows) {
        const list = out[r.position] || (out[r.position] = []);
        for (const x of r[key]) { const t = typeof x === "string" ? x : `${x.type}: ${x.error}`; if (list.indexOf(t) < 0) list.push(t); }
      }
      return out;
    };
    return { accepted: byPos("accepted"), rejected: byPos("rejected"), other: byPos("other"), built, calledThrough,
             calls, maxPos, rows, unavailable, timeHit };
  }
  /* The values of an oracle's full list, fetched now (for executing it). */
  async function oracleArgs(env, labels, string) {
    const vals = (await oracleValues(env, string)).values;
    return labels.map((l) => vals.find((x) => x[0] === l)[1]);
  }

  const PROJECT_ACTIONS = [["createAdjustmentLayerProjectItemAction", "adjustment layer", "adj"],
    ["createColorMatteProjectItemAction", "colour matte", "matte"],
    ["createTransparentVideoProjectItemAction", "transparent video", "transparent"]];

  /* A mid-grey Color, or null where the class is missing; the channel scale (0-1 or 0-255) is not known yet. */
  function greyColor() {
    if (typeof ppro.Color !== "function") return null;
    const c = tryGetSync(() => new ppro.Color());
    if (!c) return null;
    for (const [k, v] of [["red", 0.5], ["green", 0.5], ["blue", 0.5], ["alpha", 1]]) tryGetSync(() => { c[k] = v; });
    return c;
  }

  /* EffectPresets' timing-mode constants: EffectPresets.TIMING_MODE_* and Constants.EffectPresetTimingMode.* (b72 has
     both; the coordinator's index). -> [[label, value]] of the readable ones */
  function timingModes() {
    const out = [];
    for (const n of ["SCALE", "ANCHOR_TO_IN_POINT", "ANCHOR_TO_OUT_POINT"]) {
      const a = tryGetSync(() => ppro.EffectPresets[`TIMING_MODE_${n}`]);
      if (a !== null && a !== undefined) out.push([`EffectPresets.TIMING_MODE_${n}`, a]);
      const b = tryGetSync(() => ppro.Constants.EffectPresetTimingMode[n]);
      if (b !== null && b !== undefined && b !== a) out.push([`Constants.EffectPresetTimingMode.${n}`, b]);
    }
    return out.map(([l, v]) => [l, isPlainValue(v) ? v : returnedView(v)]);
  }

  /* b72_preset_file's oracle candidates for position k, fetched fresh: the timing modes first at position 3, the path
     and the components first elsewhere. `path` is a new file in outputDir. */
  async function presetCandidates(env, vIdx, at, path, k) {
    const seq = await freshSequence(env);
    const it = await freshItem(env, "video", vIdx, at);
    const chain = it ? await tryGet(() => it.getComponentChain()) : null;
    let comp = null;
    const n = chain ? tryGetSync(() => chain.getComponentCount(), 0) || 0 : 0;
    for (let i = 0; i < n && !comp; i++) {
      const c = tryGetSync(() => chain.getComponentAtIndex(i));
      if (c && (await tryGet(() => c.getMatchName())) === "AE.ADBE Motion") comp = c;
    }
    if (!comp && n) comp = tryGetSync(() => chain.getComponentAtIndex(0));
    const pi = it ? await tryGet(() => it.getProjectItem()) : null;
    const clipItem = pi ? (tryGetSync(() => ppro.ClipProjectItem.cast(pi)) || pi) : null;
    const timing = [];
    for (const n2 of ["SCALE", "ANCHOR_TO_IN_POINT", "ANCHOR_TO_OUT_POINT"]) {
      const a = tryGetSync(() => ppro.EffectPresets[`TIMING_MODE_${n2}`]);
      const b = tryGetSync(() => ppro.Constants.EffectPresetTimingMode[n2]);
      timing.push([`timing ${n2}`, a !== null && a !== undefined ? a : b]);
    }
    const rest = [["float", 0.5], ["boolean", true], ["Project", env.project], ["Sequence", seq],
      ["ClipProjectItem", clipItem], ["array", []], ["null", null]];
    const objs = [["[Component]", comp ? [comp] : null], ["Component", comp], ["VideoComponentChain", chain],
      ["TrackItem", it], ["[TrackItem]", it ? [it] : null]];
    const list = k === 3 ? timing.concat([["string", path]], objs, rest) : [["string", path]].concat(objs, timing, rest);
    const missing = ([t, v]) => t !== "null" && (v === null || v === undefined);
    return { values: list.filter((x) => !missing(x)), unavailable: list.filter(missing).map(([t]) => t) };
  }

  /* A path in a folder that does not exist, for the oracles of calls that would write a file. */
  function missingFolderPath(env, file) {
    const dir = String(env.params.outputDir || env.params.outputPath || "").replace(/[\\/][^\\/]*\.[^\\/]*$/, "").replace(/[\\/]+$/, "");
    return `${dir}/pab_no_such_dir_${env.stamp}/${file}`;
  }

  /* b72_preset_file: the first characters of a file (uxp localFileSystem), or null when it cannot be read. */
  async function presetFileHead(p, n) {
    const lfs = deps.uxp && deps.uxp.storage ? deps.uxp.storage.localFileSystem : null;
    if (!core.isFn(lfs, "getEntryWithUrl")) return null;
    const fwd = String(p).replace(/\\/g, "/");
    const url = "file:" + (fwd.charAt(0) === "/" ? fwd : "/" + fwd);
    for (const u of encodeURI(url) === url ? [url] : [url, encodeURI(url)]) {
      try {
        const entry = await lfs.getEntryWithUrl(u);
        if (!entry || !core.isFn(entry, "read")) continue;
        const text = await entry.read();
        return typeof text === "string" ? text.slice(0, n) : null;
      } catch (e) { /* the next spelling */ }
    }
    return null;
  }

  /* b72_preset_file: is a file there? true / false, null when this panel cannot look (no uxp localFileSystem).
     Through file: URLs as written and percent-encoded (launcher.js' rule). */
  async function presetFileThere(p) {
    const lfs = deps.uxp && deps.uxp.storage ? deps.uxp.storage.localFileSystem : null;
    if (!core.isFn(lfs, "getEntryWithUrl")) return null;
    const fwd = String(p).replace(/\\/g, "/");
    const url = "file:" + (fwd.charAt(0) === "/" ? fwd : "/" + fwd);
    for (const u of encodeURI(url) === url ? [url] : [url, encodeURI(url)]) {
      try {
        const entry = await lfs.getEntryWithUrl(u);
        if (entry) return entry.isFile === true;
      } catch (e) { /* the next spelling; none found: not there */ }
    }
    return false;
  }

  /* A time read: {seconds, ticks} for a TickTime, {value} for a plain value, {returned} otherwise, {error} when it threw. */
  async function timeRead(fn) {
    try {
      const v = await fn();
      const s = secs(v);
      if (s !== null) return { seconds: s, ticks: tryGetSync(() => String(v.ticks)) };
      return isPlainValue(v) || v === undefined ? { value: v === undefined ? "undefined" : v } : { returned: returnedView(v) };
    } catch (e) { return { error: errText(e) }; }
  }

  /* b72_export_area's oracle candidates (the same at every position): the sequence, the project, the row's output path
     (a new file in the run's folder), the preset path, EncoderManager's three export types, the three area numbers,
     both booleans, null. */
  async function areaCandidates(env, outPath) {
    const seq = await freshSequence(env);
    const E = ppro.EncoderManager;
    const list = [["Sequence", seq], ["Project", env.project], ["outputPath", outPath], ["presetPath", env.params.presetPath]];
    for (const t of ["EXPORT_IMMEDIATELY", "EXPORT_QUEUE_TO_AME", "EXPORT_QUEUE_TO_APP"]) list.push([t, tryGetSync(() => E[t])]);
    list.push(["area 0", 0], ["area 1", 1], ["area 2", 2], ["true", true], ["false", false], ["null", null]);
    const missing = ([t, v]) => t !== "null" && (v === null || v === undefined);
    return { values: list.filter((x) => !missing(x)), unavailable: list.filter(missing).map(([t]) => t) };
  }

  /* <stem>_form<n><ext>: one file per exportSequenceWithArea form tried (tests/live/api_smoke.py checks these). */
  function formPath(p, n) {
    const s = String(p);
    const dot = s.lastIndexOf(".");
    const slash = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
    return dot > slash ? `${s.slice(0, dot)}_form${n}${s.slice(dot)}` : `${s}_form${n}`;
  }
  /* exportSequenceWithArea's candidate argument lists, tried in order on the active sequence; a throw or false is
   * recorded and the next one tried; the first that returns anything else wins: {found: {form, path, returned} | null,
   * tried}. 1-2 threw "Illegal Parameter type" live (b72, 9 Dec 2026); b72_signatures' oracle saw (Project, string)
   * return false, so 3-4 start from the project; 5 passes exportSequence's exportFull before the area. Files:
   * <stem>_form<tag><n><ext>, never over one another. */
  async function tryAreaForms(env, type, area, tag) {
    const preset = env.params.presetPath;
    const pp = env.project;
    const forms = [["(sequence, exportType, outputPath, presetPath, area)", (s, p) => [s, type, p, preset, area]],
      ["(sequence, area, exportType, outputPath, presetPath)", (s, p) => [s, area, type, p, preset]],
      ["(project, exportType, outputPath, presetPath, area)", (s, p) => [pp, type, p, preset, area]],
      ["(project, outputPath, presetPath, area)", (s, p) => [pp, p, preset, area]],
      ["(sequence, exportType, outputPath, presetPath, exportFull false, area)", (s, p) => [s, type, p, preset, false, area]]];
    const tried = [];
    for (let i = 0; i < forms.length; i++) {
      const path = formPath(env.params.outputPath, `${tag}${i + 1}`);
      let returned;
      try {
        const s = await freshSequence(env);
        returned = await ppro.EncoderManager.getManager().exportSequenceWithArea(...forms[i][1](s, path));
      } catch (e) {
        tried.push({ args: forms[i][0], path, threw: errText(e) });
        continue;
      }
      if (returned === false) {
        tried.push({ args: forms[i][0], path, returned: false });
        continue;
      }
      return { found: { form: forms[i][0], path, returned: hostView(returned) }, tried };
    }
    return { found: null, tried };
  }

  /* b72_mogrt_dump (fix-live-4): one value described, read only (never set, never kept): typeof, constructor name, own
     keys, the prototype chain's member names, String() and JSON.stringify() cut to 300 characters, a JSON string's
     keys, getText() when it has one, instanceof MogrtText / MogrtComment, each of their cast helpers that exists
     called on it, and the same for its .value (two levels). */
  const MOGRT_DUMP_WAIT_MS = 2500;
  const MOGRT_CLASSES = ["MogrtText", "MogrtComment"];
  const MOGRT_CASTS = ["castOrThrow", "queryCast", "cast"];
  const MOGRT_STATICS = ["createFromParam", "fromJSON", "fromString", "create", "castOrThrow", "queryCast", "cast"];
  const cut300 = (s) => (typeof s === "string" && s.length > 300 ? `${s.slice(0, 300)}...(${s.length})` : s);
  async function describeValue(v, depth) {
    const out = { typeof: typeof v };
    if (v === null || v === undefined) return out;
    out.ctor = tryGetSync(() => (v.constructor && v.constructor.name) || null);
    if (typeof v === "object" || typeof v === "function") {
      out.keys = tryGetSync(() => Object.keys(v).slice(0, 40), null);
      const names = [];
      let p = tryGetSync(() => Object.getPrototypeOf(v));
      for (let i = 0; p && p !== Object.prototype && i < 4; i++) {
        for (const n of tryGetSync(() => Object.getOwnPropertyNames(p), []) || []) if (n !== "constructor" && names.indexOf(n) < 0) names.push(n);
        p = tryGetSync(() => Object.getPrototypeOf(p));
      }
      out.protoMembers = names.slice(0, 80);
    }
    out.string = cut300(tryGetSync(() => String(v), "(String() threw)"));
    out.json = cut300(tryGetSync(() => JSON.stringify(v), "(JSON.stringify threw)"));
    if (typeof v === "string" && /^\s*[[{]/.test(v)) {
      const parsed = tryGetSync(() => JSON.parse(v));
      if (parsed && typeof parsed === "object") out.jsonKeys = Object.keys(parsed).slice(0, 40);
    }
    if (core.isFn(v, "getText")) {
      try { out.getText = cut300(String(await v.getText())); } catch (e) { out.getText = { threw: errText(e) }; }
    }
    for (const cls of MOGRT_CLASSES) {
      const C = ppro[cls];
      if (typeof C === "function") out[`instanceof ${cls}`] = tryGetSync(() => v instanceof C, null);
      for (const fn of MOGRT_CASTS) {
        if (!core.isFn(C, fn)) continue;
        try {
          let r = C[fn](v);
          if (isThenable(r)) r = await r;
          out[`${cls}.${fn}`] = r ? { ok: true, ctor: tryGetSync(() => r.constructor.name, null),
            getText: core.isFn(r, "getText") ? cut300(String(await tryGet(() => r.getText()))) : null } : { ok: false, returned: r === null ? null : typeof r };
        } catch (e) {
          out[`${cls}.${fn}`] = { threw: errText(e) };
        }
      }
    }
    const inner = tryGetSync(() => (v && typeof v === "object" ? v.value : undefined));
    if (depth < 2 && inner !== undefined) out.value = await describeValue(inner, depth + 1);
    return out;
  }

  /* b72_mogrt_dump: every component of a clip (match / display / instance name) and every param (display name, time
     varying, getStartValue() and getValueAtTime(the clip's in point) described); reads only. */
  async function mogrtChainDump(it) {
    const chain = await tryGet(() => it.getComponentChain());
    if (!chain) return { components: [], error: "no component chain" };
    const t = await tryGet(() => it.getInPoint());
    const components = [];
    const n = tryGetSync(() => chain.getComponentCount(), 0) || 0;
    for (let i = 0; i < n; i++) {
      const comp = tryGetSync(() => chain.getComponentAtIndex(i));
      if (!comp) { components.push({ index: i, error: "no component" }); continue; }
      const pc = tryGetSync(() => comp.getParamCount(), 0) || 0;
      const entry = { index: i, matchName: await tryGet(() => comp.getMatchName()), displayName: await tryGet(() => comp.getDisplayName()),
        instanceName: await tryGet(() => comp.getInstanceName()), paramCount: pc, params: [] };
      for (let k = 0; k < pc && k < 80; k++) {
        const p = tryGetSync(() => comp.getParam(k));
        if (!p) { entry.params.push({ index: k, error: "no param" }); continue; }
        const row = { index: k, displayName: tryGetSync(() => p.displayName), timeVarying: tryGetSync(() => p.isTimeVarying(), null) };
        try { row.startValue = await describeValue(await p.getStartValue(), 0); } catch (e) { row.startValue = { threw: errText(e) }; }
        if (t && core.isFn(p, "getValueAtTime")) {
          try { row.valueAtTime = await describeValue(await p.getValueAtTime(t), 0); } catch (e) { row.valueAtTime = { threw: errText(e) }; }
        }
        entry.params.push(row);
      }
      components.push(entry);
    }
    return { inPointSeconds: secs(t), components };
  }
  /* ================================================================ end of the build 72 helpers ====== */

  /* ---------- the cases ---------- */

  const CASES = {
    /* Sequence markers: add, every setter, move, remove. */
    async markers(env) {
      const { rec, sequence } = env;
      const at = env.params.atSeconds || 0;
      const name = `${LABEL} marker ${env.stamp}`;
      let markers = null;
      await rec.step("Markers.getMarkers(sequence)", async () => {
        markers = await need(ppro.Markers, "getMarkers", "Markers").getMarkers(sequence);
        return { pass: !!markers, detail: { count: markers ? markerList(markers).length : null } };
      });
      if (!markers) return;
      let guid = null;
      let marker = null;
      const refind = async () => { markers = await ppro.Markers.getMarkers(sequence); marker = findMarker(markers, guid, name); return marker; };
      await rec.step("Markers#createAddMarkerAction", async () => {
        need(markers, "createAddMarkerAction", "Markers");
        tx(env, "add marker", () => markers.createAddMarkerAction(name, "Comment", tt(at), tt(0), "pab api"));
        await refind();
        if (marker) guid = tryGetSync(() => String(marker.guid)) || null;
        return { pass: !!marker, detail: { guid } };
      });
      if (!marker) return;
      let removed = false;
      rec.undo(`marker "${name}"`, async () => {
        if (removed) return true;
        await refind();
        if (!marker) return true;
        tx(env, "remove marker (cleanup)", () => need(markers, "createRemoveMarkerAction", "Markers").createRemoveMarkerAction(marker));
        return !(await refind());
      });
      await rec.step("Marker getters", async () => {
        const read = {};
        for (const g of ["getName", "getComments", "getStart", "getDuration", "getType", "getColor", "getColorIndex", "getUrl", "getTarget"]) {
          try { const v = core.isFn(marker, g) ? marker[g]() : undefined; read[g] = v === undefined ? "absent" : (secs(v) !== null ? secs(v) : unwrap(v)); }
          catch (e) { read[g] = `error: ${core.errorMessage(e)}`; }
        }
        read.guid = guid;
        return { detail: read };
      });
      const setters = [
        ["createSetNameAction", `${name} renamed`, (m) => m.getName(), (a, b) => a === b],
        ["createSetCommentsAction", "pab api comments", (m) => m.getComments(), (a, b) => a === b],
        ["createSetDurationAction", 0.5, (m) => secs(m.getDuration()), (a, b) => near(a, b, 0.02)],
        ["createSetTypeAction", "Chapter", (m) => m.getType(), (a, b) => String(a) === b],
        ["createSetColorByIndexAction", 3, (m) => m.getColorIndex(), (a, b) => a === b],
      ];
      for (const [method, value, read, same] of setters) {
        await rec.step(`Marker#${method}`, async () => {
          need(marker, method, "Marker");
          const arg = method === "createSetDurationAction" ? tt(value) : value;
          tx(env, method, () => marker[method](arg));
          if (!(await refind())) return { pass: false, detail: "marker gone after the write" };
          const got = tryGetSync(() => read(marker));
          return { pass: same(got, value), detail: { want: value, got } };
        });
      }
      await rec.step("Markers#createMoveMarkerAction", async () => {
        need(markers, "createMoveMarkerAction", "Markers");
        tx(env, "move marker", () => markers.createMoveMarkerAction(marker, tt(at + 1)));
        await refind();
        const got = marker ? secs(tryGetSync(() => marker.getStart())) : null;
        return { pass: near(got, at + 1, 0.02), detail: { want: at + 1, got } };
      });
      await rec.step("Markers#createRemoveMarkerAction", async () => {
        need(markers, "createRemoveMarkerAction", "Markers");
        await refind();
        tx(env, "remove marker", () => markers.createRemoveMarkerAction(marker));
        removed = !(await refind());
        return { pass: removed, detail: { remaining: markerList(markers).length } };
      });
    },

    /* Video transitions at the end and the start of the scratch clip: add (verified), then remove. */
    async transitions(env) {
      requireInputs(env.params, ["videoTrack", "atSeconds"], env.name);
      const { rec } = env;
      const clip = await scratchClip(env, "video");
      const track = await timeline.getTrack(env.sequence, "video", env.params.videoTrack);
      const frameTicks = await core.frameTicksOf(env.sequence);
      const names = (await tryGet(() => ppro.TransitionFactory.getVideoTransitionMatchNames(), [])) || [];
      const matchName = names.indexOf(DISSOLVE) >= 0 ? DISSOLVE : names[0];
      const count = async () => (await timeline.transitionItems(track)).length;
      for (const edge of ["END", "START"]) {
        const before = await count();
        let added = false;
        await rec.step(`VideoClipTrackItem#createAddVideoTransitionAction (${edge.toLowerCase()}, baseline)`, async () => {
          const transition = ppro.TransitionFactory.createVideoTransition(matchName);
          let opts = new ppro.AddTransitionOptions();
          opts = opts.setApplyToStart(edge === "START") || opts;
          opts = opts.setDuration(core.tickTimeFromTicks(Math.round(15.1 * frameTicks))) || opts;
          opts = opts.setForceSingleSided(true) || opts;
          tx(env, `add ${edge.toLowerCase()} transition`, () => clip.createAddVideoTransitionAction(transition, opts));
          added = (await count()) > before;
          return { pass: added, detail: { matchName, before, after: await count() } };
        });
        if (!added) continue;
        let removed = false;
        rec.undo(`${edge.toLowerCase()} transition on V${env.params.videoTrack + 1}`, async () => removed || (await count()) <= before);
        await rec.step(`VideoClipTrackItem#createRemoveVideoTransitionAction(${edge})`, async () => {
          need(clip, "createRemoveVideoTransitionAction", "VideoClipTrackItem");
          const pos = constant("TransitionPosition", edge, tryGetSync(() => ppro.VideoTransition[`TRANSITIONPOSITION_${edge}`]));
          tx(env, `remove ${edge.toLowerCase()} transition`, () => clip.createRemoveVideoTransitionAction(pos));
          removed = (await count()) <= before;
          return { pass: removed, detail: { position: pos === undefined ? "undefined" : pos, after: await count() } };
        });
      }
    },

    /* Effect lists, insert at an index, remove (Gaussian Blur on the scratch clip). */
    async components(env) {
      requireInputs(env.params, ["videoTrack", "atSeconds"], env.name);
      const { rec } = env;
      for (const fn of ["getMatchNames", "getDisplayNames"]) {
        await rec.step(`VideoFilterFactory.${fn}`, async () => {
          const list = (await need(ppro.VideoFilterFactory, fn, "VideoFilterFactory")[fn]()) || [];
          return { pass: list.length > 0, detail: { count: list.length, names: list.slice(0, 400) } };
        });
      }
      const clip = await scratchClip(env, "video");
      const chainOf = async () => clip.getComponentChain();
      const n0 = (await componentsOf(await chainOf())).length;
      let inserted = false;
      await rec.step("VideoComponentChain#createInsertComponentAction(blur, 2)", async () => {
        const chain = await chainOf();
        need(chain, "createInsertComponentAction", "VideoComponentChain");
        const comp = await ppro.VideoFilterFactory.createComponent(BLUR);
        tx(env, "insert blur at 2", () => chain.createInsertComponentAction(comp, 2));
        const after = await componentsOf(await chainOf());
        inserted = after.length === n0 + 1;
        return { pass: inserted && after[2] && after[2].matchName === BLUR, detail: after.map((c) => c.matchName) };
      });
      if (!inserted) return;
      let removed = false;
      rec.undo("blur on the scratch clip", async () => removed || (await componentsOf(await chainOf())).length === n0);
      await rec.step("VideoComponentChain#createRemoveComponentAction", async () => {
        const chain = await chainOf();
        need(chain, "createRemoveComponentAction", "VideoComponentChain");
        const blur = (await findComponent(chain, BLUR)).pop();
        tx(env, "remove blur", () => chain.createRemoveComponentAction(blur.component));
        const after = await componentsOf(await chainOf());
        removed = after.length === n0;
        return { pass: removed, detail: after.map((c) => c.matchName) };
      });
    },

    /* Opacity keyframes: interpolation, remove one, remove a range, switch animation off. */
    async keyframes(env) {
      requireInputs(env.params, ["videoTrack", "atSeconds"], env.name);
      const { rec } = env;
      const clip = await scratchClip(env, "video");
      const opacity = (await findComponent(await clip.getComponentChain(), OPACITY))[0];
      if (!opacity) return rec.step("Opacity component", async () => ({ pass: false, detail: "no Opacity on the scratch clip" }));
      const param = opacity.component.getParam(0);
      if (tryGetSync(() => param.isTimeVarying(), false)) {
        return rec.step("Opacity keyframes", async () => ({ skip: "Opacity is already keyframed on the scratch clip" }));
      }
      const inPoint = secs(await clip.getInPoint());
      const times = [inPoint + 0.2, inPoint + 0.6, inPoint + 1.0];
      const keys = () => (tryGetSync(() => param.getKeyframeListAsTickTimes(), []) || []).map(secs);
      const add = async () => {
        tx(env, "add 3 keyframes", () => {
          const actions = [param.createSetTimeVaryingAction(true)];
          times.forEach((t, i) => {
            const kf = param.createKeyframe(i * 50);
            kf.position = tt(t);
            actions.push(param.createAddKeyframeAction(kf));
          });
          return actions;
        });
        return keys();
      };
      rec.undo("Opacity keyframes on the scratch clip", async () => {
        if (tryGetSync(() => param.isTimeVarying(), false)) tx(env, "animation off (cleanup)", () => param.createSetTimeVaryingAction(false));
        tx(env, "opacity 100 (cleanup)", () => param.createSetValueAction(param.createKeyframe(100), true));
        return !tryGetSync(() => param.isTimeVarying(), false);
      });
      let ok = false;
      await rec.step("ComponentParam#createAddKeyframeAction (baseline)", async () => {
        const got = await add();
        ok = got.length === 3;
        return { pass: ok, detail: { keys: got } };
      });
      if (!ok) return;
      await rec.step("ComponentParam#createSetInterpolationAtKeyframeAction(HOLD)", async () => {
        need(param, "createSetInterpolationAtKeyframeAction", "ComponentParam");
        const hold = constant("InterpolationMode", "HOLD", undefined);
        tx(env, "hold at key 2", () => param.createSetInterpolationAtKeyframeAction(tt(times[1]), hold, false));
        // a held key keeps its value up to the next key (linear would be half way to 100 here)
        const mid = unwrap(await tryGet(() => param.getValueAtTime(tt(times[1] + 0.2))));
        return { pass: near(mid, 50, 0.5), detail: { hold: hold === undefined ? "undefined" : hold, valueAfterKey2: mid, linearWouldBe: 75 } };
      });
      await rec.step("ComponentParam#createRemoveKeyframeAction", async () => {
        need(param, "createRemoveKeyframeAction", "ComponentParam");
        tx(env, "remove key 2", () => param.createRemoveKeyframeAction(tt(times[1]), false));
        const got = keys();
        return { pass: got.length === 2, detail: { keys: got } };
      });
      await rec.step("ComponentParam#createRemoveKeyframeRangeAction", async () => {
        need(param, "createRemoveKeyframeRangeAction", "ComponentParam");
        tx(env, "remove key 1 by range", () => param.createRemoveKeyframeRangeAction(tt(times[0] - 0.05), tt(times[0] + 0.05), false));
        const got = keys();
        return { pass: got.length === 1, detail: { keys: got } };
      });
      await rec.step("ComponentParam#createSetTimeVaryingAction(false)", async () => {
        tx(env, "animation off", () => param.createSetTimeVaryingAction(false));
        const got = keys();
        const varying = tryGetSync(() => param.isTimeVarying(), null);
        return { pass: varying === false && got.length === 0, detail: { timeVarying: varying, keys: got } };
      });
    },

    /* Audio effects by (localised) display name: list; with displayName also add to the scratch audio clip, read, remove. */
    async audio_filter(env) {
      const { rec } = env;
      await rec.step("AudioFilterFactory.getDisplayNames", async () => {
        const list = (await need(ppro.AudioFilterFactory, "getDisplayNames", "AudioFilterFactory").getDisplayNames()) || [];
        return { pass: list.length > 0, detail: { count: list.length, names: list.slice(0, 400) } };
      });
      if (!env.params.displayName) {
        return rec.step("AudioFilterFactory.createComponentByDisplayName", async () => ({ skip: "pass displayName (one of the names above)" }));
      }
      requireInputs(env.params, ["audioTrack", "atSeconds"], env.name);
      const clip = await scratchClip(env, "audio");
      const chainOf = async () => clip.getComponentChain();
      const n0 = (await componentsOf(await chainOf())).length;
      let added = null;
      await rec.step(`AudioFilterFactory.createComponentByDisplayName + append ("${env.params.displayName}")`, async () => {
        const comp = await need(ppro.AudioFilterFactory, "createComponentByDisplayName", "AudioFilterFactory")
          .createComponentByDisplayName(env.params.displayName, clip);
        if (!comp) return { pass: false, detail: "no component for that name" };
        const chain = await chainOf();
        need(chain, "createAppendComponentAction", "AudioComponentChain");
        tx(env, "append audio effect", () => chain.createAppendComponentAction(comp));
        const after = await componentsOf(await chainOf());
        if (after.length !== n0 + 1) return { pass: false, detail: after.map((c) => c.matchName) };
        added = after[after.length - 1];
        return { detail: { matchName: added.matchName, displayName: await tryGet(() => added.component.getDisplayName()),
                           params: await paramList(added.component) } };
      });
      if (!added) return;
      let removed = false;
      rec.undo(`audio effect "${env.params.displayName}" on the scratch clip`, async () => removed || (await componentsOf(await chainOf())).length === n0);
      await rec.step("AudioComponentChain#createRemoveComponentAction", async () => {
        const chain = await chainOf();
        need(chain, "createRemoveComponentAction", "AudioComponentChain");
        const last = (await componentsOf(chain)).pop();
        tx(env, "remove audio effect", () => chain.createRemoveComponentAction(last.component));
        removed = (await componentsOf(await chainOf())).length === n0;
        return { pass: removed };
      });
    },

    /* Lumetri Color: add, list every param (index, localised name, type, value), set one slider, remove. */
    async lumetri(env) {
      requireInputs(env.params, ["videoTrack", "atSeconds"], env.name);
      const { rec } = env;
      const clip = await scratchClip(env, "video");
      const chainOf = async () => clip.getComponentChain();
      const n0 = (await componentsOf(await chainOf())).length;
      let lum = null;
      await rec.step("VideoFilterFactory.createComponent(AE.ADBE Lumetri) + append", async () => {
        const comp = await ppro.VideoFilterFactory.createComponent(LUMETRI);
        if (!comp) return { pass: false, detail: "createComponent returned nothing" };
        const chain = await chainOf();
        tx(env, "append Lumetri", () => chain.createAppendComponentAction(comp));
        lum = (await findComponent(await chainOf(), LUMETRI)).pop() || null;
        return { pass: !!lum, detail: lum ? { params: await paramList(lum.component, 200) } : null };
      });
      if (!lum) return;
      let removed = false;
      rec.undo("Lumetri on the scratch clip", async () => {
        if (removed) return true;
        const chain = await chainOf();
        const l = (await findComponent(chain, LUMETRI)).pop();
        if (l) tx(env, "remove Lumetri (cleanup)", () => need(chain, "createRemoveComponentAction", "VideoComponentChain").createRemoveComponentAction(l.component));
        return (await componentsOf(await chainOf())).length === n0;
      });
      await rec.step("Lumetri slider write", async () => {
        const list = await paramList(lum.component, 200);
        const pick = typeof env.params.paramIndex === "number"
          ? list.find((p) => p.index === env.params.paramIndex)
          : list.find((p) => p.type === "number" && /exposure|曝光/i.test(String(p.displayName)));
        if (!pick) return { skip: "no numeric Exposure param found; pass paramIndex" };
        const value = typeof env.params.value === "number" ? env.params.value : 1;
        const param = lum.component.getParam(pick.index);
        tx(env, `Lumetri #${pick.index} = ${value}`, () => param.createSetValueAction(param.createKeyframe(value), true));
        const got = unwrap(await tryGet(() => param.getStartValue()));
        return { pass: near(got, value, 1e-3), detail: { index: pick.index, displayName: pick.displayName, before: pick.value, want: value, got } };
      });
      await rec.step("VideoComponentChain#createRemoveComponentAction(Lumetri)", async () => {
        const chain = await chainOf();
        need(chain, "createRemoveComponentAction", "VideoComponentChain");
        const l = (await findComponent(chain, LUMETRI)).pop();
        tx(env, "remove Lumetri", () => chain.createRemoveComponentAction(l.component));
        removed = (await componentsOf(await chainOf())).length === n0;
        return { pass: removed };
      });
    },

    /* Opacity > Blend Mode as a popup index. */
    async blend_mode(env) {
      requireInputs(env.params, ["videoTrack", "atSeconds"], env.name);
      const { rec } = env;
      const clip = await scratchClip(env, "video");
      const opacity = (await findComponent(await clip.getComponentChain(), OPACITY))[0];
      if (!opacity) return rec.step("Opacity component", async () => ({ pass: false, detail: "no Opacity on the scratch clip" }));
      const param = opacity.component.getParam(1);
      const before = unwrap(await tryGet(() => param.getStartValue()));
      rec.undo("blend mode of the scratch clip", async () => {
        tx(env, "blend mode back (cleanup)", () => param.createSetValueAction(param.createKeyframe(before), true));
        return unwrap(await tryGet(() => param.getStartValue())) === before;
      });
      await rec.step("ComponentParam#createSetValueAction(Blend Mode = 2)", async () => {
        tx(env, "blend mode 2", () => param.createSetValueAction(param.createKeyframe(2), true));
        const got = unwrap(await tryGet(() => param.getStartValue()));
        return { pass: got === 2, detail: { displayName: tryGetSync(() => param.displayName), before, got } };
      });
    },

    /* Sequences: list, clone, rename the clone, its settings (frame size), activate it and back, delete it. */
    async sequences(env) {
      const { rec, project, sequence } = env;
      const origGuid = core.readGuid(sequence);
      let before = [];
      const listed = await rec.step("Project#getSequences", async () => {
        before = await sequencesOf(need(project, "getSequences", "Project"));
        return { pass: before.length > 0, detail: before.map((s) => ({ name: s.name, guid: s.guid })) };
      });
      if (!listed) return;  // a clone could not be found again, so none is made
      let clone = null;
      await rec.step("Sequence#createCloneAction", async () => {
        need(sequence, "createCloneAction", "Sequence");
        tx(env, "clone sequence", () => sequence.createCloneAction());
        const after = await sequencesOf(project);
        const fresh = after.filter((s) => !before.some((b) => b.guid === s.guid));
        clone = fresh.length === 1 ? fresh[0] : null;
        return { pass: !!clone, detail: { new: fresh.map((s) => ({ name: s.name, guid: s.guid })) } };
      });
      if (!clone) return;
      let deleted = false;
      rec.undo(`cloned sequence "${clone.name}"`, async () => {
        if (deleted) return true;
        await need(project, "deleteSequence", "Project").deleteSequence(clone.seq);
        return !(await sequencesOf(project)).some((s) => s.guid === clone.guid);
      });
      const newName = `${LABEL} clone ${env.stamp}`;
      await rec.step("Sequence#getProjectItem + ProjectItem#createSetNameAction", async () => {
        const item = await need(clone.seq, "getProjectItem", "Sequence").getProjectItem();
        need(item, "createSetNameAction", "ProjectItem");
        tx(env, "rename clone", () => item.createSetNameAction(newName));
        const got = (await sequencesOf(project)).find((s) => s.guid === clone.guid);
        return { pass: !!got && got.name === newName, detail: { got: got ? got.name : null } };
      });
      await rec.step("Sequence#getSettings + createSetSettingsAction (frame 1080x1350 on a populated clone)", async () => {
        const s = await need(clone.seq, "getSettings", "Sequence").getSettings();
        need(clone.seq, "createSetSettingsAction", "Sequence");
        const read = {};
        for (const g of ["getVideoFrameRect", "getVideoFrameRate", "getVideoPixelAspectRatio", "getAudioSampleRate", "getVideoFieldType"]) {
          read[g] = core.isFn(s, g) ? unwrap(tryGetSync(() => s[g]())) : "absent";
        }
        if (!core.isFn(s, "getVideoFrameRect") || !core.isFn(s, "setVideoFrameRect")) return { pass: false, detail: { read, why: "no frame rect get/set" } };
        const rect = s.getVideoFrameRect();
        rect.width = 1080;
        rect.height = 1350;
        s.setVideoFrameRect(rect);
        tx(env, "clone frame 1080x1350", () => clone.seq.createSetSettingsAction(s));
        const size = await tryGet(() => clone.seq.getFrameSize());
        return { pass: !!size && size.width === 1080 && size.height === 1350, detail: { read, after: size ? { width: size.width, height: size.height } : null } };
      });
      await rec.step("Project#setActiveSequence (clone, then back)", async () => {
        need(project, "setActiveSequence", "Project");
        let onClone = null;
        try {
          await project.setActiveSequence(clone.seq);
          onClone = core.readGuid(await project.getActiveSequence());
        } finally {
          await tryGet(() => project.setActiveSequence(sequence));
        }
        const back = core.readGuid(await project.getActiveSequence());
        return { pass: onClone === clone.guid && back === origGuid, detail: { activeWhileSwitched: onClone, activeAfter: back } };
      });
      await rec.step("Project#deleteSequence", async () => {
        await need(project, "deleteSequence", "Project").deleteSequence(clone.seq);
        deleted = !(await sequencesOf(project)).some((s) => s.guid === clone.guid);
        return { pass: deleted };
      });
    },

    /*
     * Sequence settings (frame size) on a clone that is never made active. On 22 Oct (27.1 build 21) a populated clone
     * kept 1080x1920 after its RectF was edited to 1080x1350 and createSetSettingsAction ran. Here: clone the active
     * sequence, name the clone, read its settings, then set the frame size two ways — the RectF getVideoFrameRect
     * returned, edited (the 22 Oct way), and a new ppro.RectF — each to its own size, read back through getFrameSize
     * and a fresh getSettings at once and after SETTLE_MS; then a control (one boolean setting flipped) that says
     * whether createSetSettingsAction applies anything at all. Last, Project#deleteSequence on the clone (the call
     * clone_sequence's pruning makes), never while it is active; the active sequence's own settings are read before
     * and after and must be the same. Nothing switches the active sequence.
     */
    async sequence_settings(env) {
      const { rec, project, sequence } = env;
      const SETTLE_MS = 1000;
      const origGuid = core.readGuid(sequence);
      const activeBefore = await settingsView(sequence);
      const activeGuid = async () => core.readGuid(await tryGet(() => project.getActiveSequence()));
      let before = [];
      const listed = await rec.step("Project#getSequences + the active sequence's settings", async () => {
        before = await sequencesOf(need(project, "getSequences", "Project"));
        return { pass: before.length > 0 && !!origGuid,
                 detail: { sequences: before.length, active: { guid: origGuid, settings: activeBefore } } };
      });
      if (!listed) return;
      let clone = null;
      const cloned = await rec.step("Sequence#createCloneAction (stays inactive)", async () => {
        need(sequence, "createCloneAction", "Sequence");
        tx(env, "clone sequence", () => sequence.createCloneAction());
        const fresh = (await sequencesOf(project)).filter((s) => !before.some((b) => b.guid === s.guid));
        clone = fresh.length === 1 ? fresh[0] : null;
        // 0 or 2+ new sequences: none is known to be the clone, so none is deleted; each one goes to leftovers
        if (!clone) for (const s of fresh) rec.undo(`new sequence "${s.name}" (${s.guid}): not deleted, ${fresh.length} appeared`, async () => false);
        const active = await activeGuid();
        return { pass: !!clone && active === origGuid,
                 detail: { new: fresh.map((s) => ({ name: s.name, guid: s.guid })), activeAfter: active } };
      });
      if (!clone) return;
      let deleted = false;
      let deleteTried = false;
      // Only the clone this case made, never while it is the active sequence, and once: a clone that survives one
      // deleteSequence stays (in leftovers) for a person to look at.
      const deleteClone = async () => {
        if (await activeGuid() === clone.guid) return { pass: false, detail: "the clone is the active sequence: not deleted" };
        deleteTried = true;
        const returned = await need(project, "deleteSequence", "Project").deleteSequence(clone.seq);
        const after = await sequencesOf(project);
        deleted = !after.some((s) => s.guid === clone.guid);
        return { pass: deleted, detail: { returned: hostView(returned), sequences: { before: before.length, after: after.length } } };
      };
      rec.undo(`cloned sequence "${clone.name}" (${clone.guid})`, async () => {
        if (deleted || deleteTried) return deleted;
        return (await deleteClone()).pass;
      });
      if (!cloned) return;  // the clone is not the only new sequence, or the active one changed: no settings on it
      const newName = `${LABEL} settings ${env.stamp}`;
      await rec.step("ProjectItem#createSetNameAction (the clone)", async () => {
        const item = await need(clone.seq, "getProjectItem", "Sequence").getProjectItem();
        need(item, "createSetNameAction", "ProjectItem");
        tx(env, "rename clone", () => item.createSetNameAction(newName));
        const got = (await sequencesOf(project)).find((s) => s.guid === clone.guid);
        return { pass: !!got && got.name === newName, detail: { got: got ? got.name : null } };
      });
      let cloneBefore = null;
      await rec.step("Sequence#getSettings (the clone)", async () => {
        need(clone.seq, "getSettings", "Sequence");
        need(clone.seq, "createSetSettingsAction", "Sequence");
        cloneBefore = await settingsView(clone.seq);
        return { pass: !!cloneBefore.frameSize && cloneBefore.VideoFrameRect !== "absent", detail: cloneBefore };
      });
      if (!cloneBefore) return;

      /* One frame-size attempt on the clone: `edit` puts {width, height} into the settings object it is given and
       * says what it saw; then one transaction and the read-backs. */
      const frameAttempt = async (label, want, edit) => {
        const s = await clone.seq.getSettings();
        const how = edit(s, want);
        tx(env, label, () => clone.seq.createSetSettingsAction(s));
        const now = await settingsView(clone.seq);
        await new Promise((resolve) => setTimeout(resolve, SETTLE_MS));
        const later = await settingsView(clone.seq);
        const is = (v) => !!v && v.width === want.width && v.height === want.height;
        const brief = (v) => ({ frameSize: v.frameSize, VideoFrameRect: v.VideoFrameRect, PreviewFrameRect: v.PreviewFrameRect });
        return { pass: is(later.frameSize) && is(later.VideoFrameRect),
                 detail: Object.assign({ want }, how, { now: brief(now), [`after${SETTLE_MS}ms`]: brief(later) }) };
      };
      await rec.step("createSetSettingsAction: frame 1080x1350 via the RectF getVideoFrameRect returned", async () =>
        frameAttempt("frame 1080x1350 (returned RectF)", { width: 1080, height: 1350 }, (s, want) => {
          const r = s.getVideoFrameRect();
          const was = hostView(r);
          r.width = want.width;
          r.height = want.height;
          const edited = hostView(r);
          const returned = s.setVideoFrameRect(r);
          return { rectWas: was, rectEdited: edited, setReturned: hostView(returned), settingsRead: hostView(s.getVideoFrameRect()) };
        }));
      await rec.step("createSetSettingsAction: frame 1080x1080 via a new ppro.RectF", async () => {
        if (typeof ppro.RectF !== "function") throw new Absent("ppro.RectF is not a constructor on this build");
        return frameAttempt("frame 1080x1080 (new RectF)", { width: 1080, height: 1080 }, (s, want) => {
          const r = new ppro.RectF();
          const fresh = hostView(r);
          r.width = want.width;
          r.height = want.height;
          const returned = s.setVideoFrameRect(r);
          return { rectNew: fresh, rectEdited: hostView(r), setReturned: hostView(returned), settingsRead: hostView(s.getVideoFrameRect()) };
        });
      });
      await rec.step("createSetSettingsAction: control (one boolean setting flipped)", async () => {
        const s = await clone.seq.getSettings();
        const pick = ["MaxRenderQuality", "CompositeInLinearColor"].find((k) =>
          core.isFn(s, `get${k}`) && core.isFn(s, `set${k}`) && typeof tryGetSync(() => s[`get${k}`]()) === "boolean");
        if (!pick) return { skip: "no boolean setting with a getter and a setter on this build" };
        const was = s[`get${pick}`]();
        const returned = s[`set${pick}`](!was);
        tx(env, `control: ${pick} ${!was}`, () => clone.seq.createSetSettingsAction(s));
        const fresh = await clone.seq.getSettings();
        const got = tryGetSync(() => fresh[`get${pick}`]());
        return { pass: got === !was, detail: { setting: pick, was, want: !was, setReturned: hostView(returned), got } };
      });
      await rec.step("Project#deleteSequence (the clone, inactive) + the active sequence unchanged", async () => {
        const r = await deleteClone();
        const active = await activeGuid();
        const activeAfter = await settingsView(sequence);
        const unchanged = JSON.stringify(activeAfter) === JSON.stringify(activeBefore);
        return { pass: r.pass && active === origGuid && unchanged,
                 detail: Object.assign({}, r.detail, { activeAfter: active, activeSettingsUnchanged: unchanged },
                   unchanged ? {} : { activeSettingsAfter: activeAfter }) };
      });
    },

    /* Player position, sequence in/out, work area: set, read back, put back. */
    async sequence_points(env) {
      const { rec, sequence } = env;
      const at = env.params.atSeconds || 1;
      await rec.step("Sequence#setPlayerPosition", async () => {
        need(sequence, "setPlayerPosition", "Sequence");
        const old = await sequence.getPlayerPosition();
        try {
          await sequence.setPlayerPosition(tt(at));
          const got = secs(await sequence.getPlayerPosition());
          return { pass: near(got, at, 0.02), detail: { want: at, got } };
        } finally { await tryGet(() => sequence.setPlayerPosition(old)); }
      });
      await rec.step("Sequence#createSetInPointAction / createSetOutPointAction", async () => {
        need(sequence, "createSetInPointAction", "Sequence");
        need(sequence, "createSetOutPointAction", "Sequence");
        const oldIn = await tryGet(() => sequence.getInPoint());
        const oldOut = await tryGet(() => sequence.getOutPoint());
        rec.undo("sequence in/out points", async () => {
          if (!oldIn || !oldOut) return false;
          tx(env, "in/out back (cleanup)", () => [sequence.createSetInPointAction(oldIn), sequence.createSetOutPointAction(oldOut)]);
          return near(secs(await sequence.getInPoint()), secs(oldIn), 0.02);
        });
        tx(env, "set in/out", () => [sequence.createSetInPointAction(tt(at)), sequence.createSetOutPointAction(tt(at + 1))]);
        const gotIn = secs(await tryGet(() => sequence.getInPoint()));
        const gotOut = secs(await tryGet(() => sequence.getOutPoint()));
        return { pass: near(gotIn, at, 0.02) && near(gotOut, at + 1, 0.02), detail: { before: [secs(oldIn), secs(oldOut)], got: [gotIn, gotOut] } };
      });
      await rec.step("WorkAreaUtils.setWorkAreaInOutPoints", async () => {
        const W = ppro.WorkAreaUtils;
        need(W, "setWorkAreaInOutPoints", "WorkAreaUtils");
        const oldIn = await tryGet(() => W.getWorkAreaInPoint(sequence));
        const oldOut = await tryGet(() => W.getWorkAreaOutPoint(sequence));
        try {
          await W.setWorkAreaInOutPoints(sequence, tt(at), tt(at + 2));
          const got = [secs(await tryGet(() => W.getWorkAreaInPoint(sequence))), secs(await tryGet(() => W.getWorkAreaOutPoint(sequence)))];
          return { pass: near(got[0], at, 0.02) && near(got[1], at + 2, 0.02), detail: { before: [secs(oldIn), secs(oldOut)], got } };
        } finally { if (oldIn && oldOut) await tryGet(() => W.setWorkAreaInOutPoints(sequence, oldIn, oldOut)); }
      });
    },

    /* Timeline selection: read, set to the scratch clip, clear. */
    async selection(env) {
      requireInputs(env.params, ["videoTrack", "atSeconds"], env.name);
      const { rec, sequence } = env;
      const clip = await scratchClip(env, "video");
      const count = async () => {
        const sel = await sequence.getSelection();
        return ((await tryGet(() => sel.getTrackItems(), [])) || []).length;
      };
      await rec.step("Sequence#getSelection", async () => ({ detail: { selected: await count() } }));
      await rec.step("Sequence#setSelection", async () => {
        need(sequence, "setSelection", "Sequence");
        let ok = null;
        ppro.TrackItemSelection.createEmptySelection((sel) => { sel.addItem(clip, true); ok = sequence.setSelection(sel); });
        const n = await count();
        return { pass: n === 1, detail: { returned: ok && typeof ok.then === "function" ? "promise" : ok, selected: n } };
      });
      await rec.step("Sequence#clearSelection", async () => {
        await need(sequence, "clearSelection", "Sequence").clearSelection();
        const n = await count();
        return { pass: n === 0, detail: { selected: n } };
      });
    },

    /* Track rename (26.3) and mute (direct, not undoable): change, read back, put back. */
    async track(env) {
      requireInputs(env.params, ["videoTrack"], env.name);
      const { rec, sequence } = env;
      const idx = env.params.videoTrack;
      const trackOf = () => timeline.getTrack(sequence, "video", idx);
      const old = (await trackOf()).name;
      await rec.step("VideoTrack#createSetNameAction", async () => {
        const track = await trackOf();
        need(track, "createSetNameAction", "VideoTrack");
        rec.undo(`name of V${idx + 1}`, async () => {
          const t = await trackOf();
          if (t.name !== old) tx(env, "track name back (cleanup)", () => t.createSetNameAction(old));
          return (await trackOf()).name === old;
        });
        tx(env, "rename track", () => track.createSetNameAction(`${LABEL} track`));
        const got = (await trackOf()).name;
        return { pass: got === `${LABEL} track`, detail: { before: old, got } };
      });
      await rec.step("VideoTrack#setMute / isMuted", async () => {
        const track = await trackOf();
        need(track, "setMute", "VideoTrack");
        const was = await tryGet(() => track.isMuted(), null);
        try {
          await track.setMute(!was);
          const got = await tryGet(() => (async () => (await trackOf()).isMuted())(), null);
          return { pass: got === !was, detail: { before: was, got } };
        } finally { await tryGet(() => track.setMute(!!was)); }
      });
    },

    /* Clip instance: disable and rename (put back), plus the documented reads. */
    async clip_props(env) {
      requireInputs(env.params, ["videoTrack", "atSeconds"], env.name);
      const { rec } = env;
      const clip = await scratchClip(env, "video");
      await rec.step("VideoClipTrackItem#createSetDisabledAction", async () => {
        need(clip, "createSetDisabledAction", "VideoClipTrackItem");
        const was = !!(await tryGet(() => clip.isDisabled(), false));
        rec.undo("enabled state of the scratch clip", async () => {
          if (!!(await tryGet(() => clip.isDisabled(), false)) !== was) tx(env, "enable back (cleanup)", () => clip.createSetDisabledAction(was));
          return !!(await tryGet(() => clip.isDisabled(), false)) === was;
        });
        tx(env, "toggle disabled", () => clip.createSetDisabledAction(!was));
        const got = await tryGet(() => clip.isDisabled());
        return { pass: got === !was, detail: { before: was, got } };
      });
      await rec.step("VideoClipTrackItem#createSetNameAction", async () => {
        need(clip, "createSetNameAction", "VideoClipTrackItem");
        const was = await tryGet(() => clip.getName());
        rec.undo("name of the scratch clip", async () => {
          if ((await tryGet(() => clip.getName())) !== was) tx(env, "clip name back (cleanup)", () => clip.createSetNameAction(was));
          return (await tryGet(() => clip.getName())) === was;
        });
        tx(env, "rename clip", () => clip.createSetNameAction(`${LABEL} renamed`));
        const got = await tryGet(() => clip.getName());
        return { pass: got === `${LABEL} renamed`, detail: { before: was, got } };
      });
      await rec.step("VideoClipTrackItem documented reads", async () => {
        const read = {};
        for (const g of ["getTrackIndex", "getType", "getMatchName", "getMediaType", "getIsSelected", "isAdjustmentLayer", "isSpeedReversed", "getDuration"]) {
          if (!core.isFn(clip, g)) { read[g] = "absent"; continue; }
          try { const v = await clip[g](); read[g] = secs(v) !== null ? secs(v) : unwrap(v); } catch (e) { read[g] = `error: ${core.errorMessage(e)}`; }
        }
        return { detail: read };
      });
    },

    /* Bins and project items: create, rename, colour label, subclip, move, remove. */
    async project_items(env) {
      const { rec, project } = env;
      const entry = await entryFor(env);
      const root = await project.getRootItem();
      const nameA = `${LABEL} bin ${env.stamp}`;
      const nameB = `${nameA} renamed`;
      let bin = null;
      await rec.step("FolderItem#createBinAction (baseline)", async () => {
        tx(env, "create bin", () => root.createBinAction(nameA, true));
        bin = await findBin(root, nameA);
        return { pass: !!bin };
      });
      if (!bin) return;
      rec.undo("test bin", async () => {
        const b = (await findBin(root, nameB)) || (await findBin(root, nameA));
        if (b) tx(env, "remove test bin (cleanup)", () => need(root, "createRemoveItemAction", "FolderItem").createRemoveItemAction(b));
        return !(await findBin(root, nameB)) && !(await findBin(root, nameA));
      });
      await rec.step("FolderItem#createRenameBinAction", async () => {
        need(bin, "createRenameBinAction", "FolderItem");
        tx(env, "rename bin", () => bin.createRenameBinAction(nameB));
        const got = await findBin(root, nameB);
        if (got) bin = got;
        return { pass: !!got };
      });
      await rec.step("ProjectItem#createSetColorLabelAction", async () => {
        need(bin, "createSetColorLabelAction", "FolderItem");
        tx(env, "bin colour label 5", () => bin.createSetColorLabelAction(5));
        const got = core.isFn(bin, "getColorLabelIndex") ? await tryGet(() => bin.getColorLabelIndex()) : "absent";
        return { pass: got === 5, detail: { got } };
      });
      const subName = `${LABEL} subclip ${env.stamp}`;
      let sub = null;
      await rec.step("ClipProjectItem#createSubClipAction", async () => {
        need(entry.clip, "createSubClipAction", "ClipProjectItem");
        let form = "positional";
        try {
          tx(env, "subclip", () => entry.clip.createSubClipAction(subName, tt(0.5), tt(1.5), true, true, true));
        } catch (e) {
          form = `object (positional threw: ${core.errorMessage(e)})`;
          tx(env, "subclip", () => entry.clip.createSubClipAction(subName, tt(0.5), tt(1.5), true, { takeVideo: true, takeAudio: true }));
        }
        const found = await findInProject(project, subName);
        sub = found.length ? found[0] : null;
        return { pass: !!sub, detail: { form, binPath: sub ? sub.binPath : null } };
      });
      if (sub) {
        rec.undo(`subclip "${subName}"`, async () => {
          const left = await findInProject(project, subName);
          for (const s of left) {
            const parent = core.isFn(s.item, "getParentBin") ? tryGetSync(() => s.item.getParentBin()) : root;
            tx(env, "remove subclip (cleanup)", () => (parent || root).createRemoveItemAction(s.item));
          }
          return !(await findInProject(project, subName)).length;
        });
        await rec.step("FolderItem#createMoveItemAction (subclip into the test bin)", async () => {
          const parent = core.isFn(sub.item, "getParentBin") ? tryGetSync(() => sub.item.getParentBin()) : root;
          need(parent || root, "createMoveItemAction", "FolderItem");
          tx(env, "move subclip", () => (parent || root).createMoveItemAction(sub.item, bin));
          const found = (await findInProject(project, subName))[0];
          return { pass: !!found && found.binPath === nameB, detail: { binPath: found ? found.binPath : null } };
        });
        await rec.step("FolderItem#createRemoveItemAction (subclip)", async () => {
          const found = (await findInProject(project, subName))[0];
          const parent = found && core.isFn(found.item, "getParentBin") ? tryGetSync(() => found.item.getParentBin()) : bin;
          need(parent || bin, "createRemoveItemAction", "FolderItem");
          tx(env, "remove subclip", () => (parent || bin).createRemoveItemAction(found.item));
          const gone = !(await findInProject(project, subName)).length;
          const source = await tryGet(() => entry.clip.getMediaFilePath());
          return { pass: gone, detail: { sourceStillLinked: source } };
        });
      }
      await rec.step("FolderItem#createRemoveItemAction (bin)", async () => {
        need(root, "createRemoveItemAction", "FolderItem");
        tx(env, "remove bin", () => root.createRemoveItemAction(bin));
        return { pass: !(await findBin(root, nameB)) };
      });
    },

    /* Relink a project item to a copy of its file and back; interpretation and metadata reads. */
    async relink(env) {
      requireInputs(env.params, ["itemName", "copyPath"], env.name);
      const { rec } = env;
      const clip = (await entryFor(env)).clip;
      const old = await clip.getMediaFilePath();
      await rec.step("ClipProjectItem#canChangeMediaPath", async () => ({ detail: { value: await need(clip, "canChangeMediaPath", "ClipProjectItem").canChangeMediaPath() } }));
      let moved = false;
      rec.undo(`media path of "${clip.name}"`, async () => {
        if (samePath(await clip.getMediaFilePath(), old)) return true;
        await clip.changeMediaFilePath(old, true);
        return samePath(await clip.getMediaFilePath(), old);
      });
      await rec.step("ClipProjectItem#changeMediaFilePath (to a copy)", async () => {
        const ok = await need(clip, "changeMediaFilePath", "ClipProjectItem").changeMediaFilePath(env.params.copyPath, true);
        const got = await clip.getMediaFilePath();
        moved = samePath(got, env.params.copyPath);
        return { pass: moved, detail: { returned: ok, got } };
      });
      await rec.step("ClipProjectItem#refreshMedia", async () => ({ detail: { returned: await need(clip, "refreshMedia", "ClipProjectItem").refreshMedia() } }));
      if (moved) {
        await rec.step("ClipProjectItem#changeMediaFilePath (back)", async () => {
          await clip.changeMediaFilePath(old, true);
          return { pass: samePath(await clip.getMediaFilePath(), old) };
        });
      }
      await rec.step("ClipProjectItem#isOffline", async () => ({ detail: { value: await need(clip, "isOffline", "ClipProjectItem").isOffline() } }));
      await rec.step("ClipProjectItem#getFootageInterpretation", async () => {
        const fi = await need(clip, "getFootageInterpretation", "ClipProjectItem").getFootageInterpretation();
        const read = {};
        for (const g of ["getFrameRate", "getPixelAspectRatio", "getFieldType", "getAlphaUsage", "getIgnoreAlpha", "getRemovePullDown"]) {
          read[g] = fi && core.isFn(fi, g) ? unwrap(tryGetSync(() => fi[g]())) : "absent";
        }
        return { detail: read };
      });
      const item = (await entryFor(env)).item;
      for (const fn of ["getXMPMetadata", "getProjectMetadata"]) {
        await rec.step(`Metadata.${fn}`, async () => {
          need(ppro.Metadata, fn, "Metadata");
          let form = "ProjectItem";
          let s;
          try { s = await ppro.Metadata[fn](item); } catch (e) {
            form = `ClipProjectItem (ProjectItem threw: ${core.errorMessage(e)})`;
            s = await ppro.Metadata[fn](clip);
          }
          return { pass: typeof s === "string", detail: { form, length: typeof s === "string" ? s.length : null } };
        });
      }
    },

    /* A project item's input LUT (Clip > Modify > Color): what the getters return, whether the action takes the id
     * of a LUT this machine has (lutId: also one the project never used), which value takes the LUT off again, and
     * whether a file name (lutName) or a path (lutPath) is taken for an id. The item ends as it started. */
    async input_lut(env) {
      requireInputs(env.params, ["itemName"], env.name);
      const { rec } = env;
      const clip = (await entryFor(env)).clip;
      const ZERO = "00000000-0000-0000-0000-000000000000";
      const same = (a, b) => String(a || "").toLowerCase() === String(b || "").toLowerCase();
      const view = (v) => ({ type: v === null ? "null" : typeof v,
        raw: v === null || v === undefined || typeof v === "string" ? v : tryGetSync(() => String(v)), id: projectLib.lutIdOf(v) });
      const read = async () => projectLib.lutIdOf(await clip.getInputLUTID());
      const put = (id, label) => tx(env, label, () => need(clip, "createSetInputLUTIDAction", "ClipProjectItem").createSetInputLUTIDAction(id));
      let original;
      let readable = false;
      await rec.step("ClipProjectItem#getInputLUTID", async () => {
        const r = need(clip, "getInputLUTID", "ClipProjectItem").getInputLUTID();
        const v = await r;
        original = projectLib.lutIdOf(v);
        readable = true;
        return { detail: Object.assign(view(v), { promise: !!(r && typeof r.then === "function") }) };
      });
      await rec.step("ClipProjectItem#getEmbeddedLUTID", async () => ({ detail: view(await need(clip, "getEmbeddedLUTID", "ClipProjectItem").getEmbeddedLUTID()) }));
      const viaInterpretation = async () => {
        const fi = await need(clip, "getFootageInterpretation", "ClipProjectItem").getFootageInterpretation();
        return view(await need(fi, "getInputLUTID", "FootageInterpretation").getInputLUTID());
      };
      await rec.step("FootageInterpretation#getInputLUTID", async () => ({ detail: await viaInterpretation() }));
      if (!readable) return;
      let clearWith = null;  // the value that took the LUT off
      rec.undo(`input LUT of "${clip.name}"`, async () => {
        if (same(await read(), original)) return true;
        for (const v of original === null ? [clearWith === null ? "" : clearWith, ZERO] : [original]) {
          try { put(v, "input LUT back (cleanup)"); } catch (e) { /* the next value */ }
          if (same(await read(), original)) return true;
        }
        return false;
      });
      if (!env.params.lutId) {
        await rec.step("ClipProjectItem#createSetInputLUTIDAction", async () => ({ skip: "no lutId given" }));
        return;
      }
      const want = env.params.lutId;
      const set = await rec.step("ClipProjectItem#createSetInputLUTIDAction (a LUT id)", async () => {
        put(want, "set input LUT");
        const got = await read();
        return { pass: same(got, want), detail: { asked: want, got, before: original } };
      });
      if (set) await rec.step("FootageInterpretation#getInputLUTID (after the set)", async () => {
        const got = await viaInterpretation();
        return { pass: same(got.id, want), detail: got };
      });
      for (const value of ["", ZERO]) {
        await rec.step(`ClipProjectItem#createSetInputLUTIDAction (${JSON.stringify(value)} clears)`, async () => {
          if ((await read()) === null) {
            if (!set) return { skip: "the item has no input LUT to take off (the set step did not pass)" };
            put(want, "set input LUT again");
          }
          put(value, `clear input LUT with ${JSON.stringify(value)}`);
          const v = await clip.getInputLUTID();
          const got = projectLib.lutIdOf(v);
          if (got === null && clearWith === null) clearWith = value;
          return { pass: got === null, detail: view(v) };
        });
      }
      for (const [param, what] of [["lutName", "a file name"], ["lutPath", "a path"]]) {
        await rec.step(`ClipProjectItem#createSetInputLUTIDAction (${what})`, async () => {
          const value = env.params[param];
          if (!value) return { skip: `no ${param} given` };
          if (clearWith === null) return { skip: "no value clears the input LUT, so a set could not be told from the last one" };
          if ((await read()) !== null) put(clearWith, "clear input LUT");
          put(value, `set input LUT by ${what}`);
          const got = await read();
          return { pass: got !== null, detail: { asked: value, got } };
        });
      }
    },

    /* Custom properties on the sequence: set, read, clear. */
    async properties(env) {
      const { rec, sequence } = env;
      const key = `${LABEL}.smoke`;
      let props = null;
      await rec.step("Properties.getProperties(sequence)", async () => {
        props = await need(ppro.Properties, "getProperties", "Properties").getProperties(sequence);
        return { pass: !!props };
      });
      if (!props) return;
      const persistent = constant("PropertyType", "PERSISTENT", 1);
      rec.undo(`sequence property ${key}`, async () => {
        const p = await ppro.Properties.getProperties(sequence);
        if (tryGetSync(() => p.hasValue(key), false)) tx(env, "clear property (cleanup)", () => p.createClearValueAction(key));
        const after = await ppro.Properties.getProperties(sequence);
        return tryGetSync(() => after.hasValue(key), null) === false;
      });
      await rec.step("Properties#createSetValueAction", async () => {
        need(props, "createSetValueAction", "Properties");
        tx(env, "set property", () => props.createSetValueAction(key, "v1", persistent));
        const p = await ppro.Properties.getProperties(sequence);
        const got = tryGetSync(() => p.getValue(key));
        return { pass: got === "v1", detail: { got } };
      });
      await rec.step("Properties#createClearValueAction", async () => {
        const p = await ppro.Properties.getProperties(sequence);
        need(p, "createClearValueAction", "Properties");
        tx(env, "clear property", () => p.createClearValueAction(key));
        const after = await ppro.Properties.getProperties(sequence);
        const has = tryGetSync(() => after.hasValue(key), null);
        return { pass: has === false, detail: { hasValue: has } };
      });
    },

    /* Project#save on the PAB_TEST project (the runner compares the file's time stamp). */
    async save(env) {
      await env.rec.step("Project#save", async () => {
        const ok = await need(env.project, "save", "Project").save();
        return { pass: ok !== false, detail: { returned: ok, path: tryGetSync(() => env.project.path) } };
      });
    },

    /* FCP XML and AAF exports into outputDir (the runner checks the files). */
    async converter_exports(env) {
      requireInputs(env.params, ["outputDir"], env.name);
      const { rec, sequence } = env;
      const dir = String(env.params.outputDir).replace(/[\\/]+$/, "");
      const sep = dir.indexOf("\\") >= 0 ? "\\" : "/";
      await rec.step("ProjectConverter.exportAsFinalCutProXML", async () => {
        const path = `${dir}${sep}pab_api_${env.stamp}.xml`;
        const ok = await need(ppro.ProjectConverter, "exportAsFinalCutProXML", "ProjectConverter").exportAsFinalCutProXML(sequence, path, true);
        return { pass: ok !== false, detail: { returned: ok, path } };
      });
      await rec.step("ProjectConverter.exportAAF", async () => {
        if (!env.params.allowAaf) {
          return { skip: "opt-in: allowAaf (27.1 b21: a modal 'AAF export log' blocks the call when an effect or " +
                         "transition cannot go into the AAF, until someone clicks OK)" };
        }
        const path = `${dir}${sep}pab_api_${env.stamp}.aaf`;
        const opts = typeof ppro.AAFExportOptions === "function" ? tryGetSync(() => new ppro.AAFExportOptions()) : undefined;
        const ok = await need(ppro.ProjectConverter, "exportAAF", "ProjectConverter").exportAAF(sequence, path, opts);
        return { pass: ok !== false, detail: { returned: ok, path, options: opts ? "AAFExportOptions" : "none" } };
      });
    },

    /* MOGRT: the installed templates folder; with mogrtPath also insert one, list its params (text untouched), remove it
     * (keepMogrt: leave it in place, its clips listed in the skipped removal step, for a live test on a graphic). */
    async mogrt(env) {
      const { rec, sequence } = env;
      await rec.step("SequenceEditor.getInstalledMogrtPath", async () => {
        const p = await need(ppro.SequenceEditor, "getInstalledMogrtPath", "SequenceEditor").getInstalledMogrtPath();
        return { pass: typeof p === "string" && p !== "", detail: { path: p } };
      });
      if (!env.params.mogrtPath) {
        return rec.step("SequenceEditor#insertMogrtFromPath", async () => ({ skip: "pass mogrtPath (a .mogrt file)" }));
      }
      requireInputs(env.params, ["videoTrack", "audioTrack", "atSeconds"], env.name);
      const editor = ppro.SequenceEditor.getEditor(sequence);
      let items = [];
      await rec.step("SequenceEditor#insertMogrtFromPath", async () => {
        need(editor, "insertMogrtFromPath", "SequenceEditor");
        let r = null;
        env.project.lockedAccess(() => {
          r = editor.insertMogrtFromPath(env.params.mogrtPath, tt(env.params.atSeconds), env.params.videoTrack, env.params.audioTrack);
        });
        env.ctx.sideEffect();
        if (r && typeof r.then === "function") r = await r;
        items = Array.isArray(r) ? r : [];
        const described = [];
        for (const it of items) {
          const d = await timeline.describeItem(it);
          const chain = await tryGet(() => it.getComponentChain());
          const comps = chain ? await componentsOf(chain) : [];
          const graphic = comps.find((c) => c.matchName && !/Motion|Opacity|Volume/.test(c.matchName));
          described.push({ name: d.name, start: d.start, end: d.end, components: comps.map((c) => c.matchName),
                           params: graphic ? await paramList(graphic.component, 60) : [] });
        }
        return { pass: items.length > 0, detail: { returned: items.length, items: described } };
      });
      if (items.length && env.params.keepMogrt) {
        const kept = [];
        for (const it of items) {
          const d = await timeline.describeItem(it);
          kept.push({ name: d.name, start: d.start, end: d.end });
        }
        await rec.step("remove the inserted MOGRT clips", async () => ({ skip: "keepMogrt", detail: { keptInPlace: kept } }));
      } else if (items.length) {
        let gone = false;
        rec.undo("inserted MOGRT clips", async () => gone);
        await rec.step("remove the inserted MOGRT clips", async () => { gone = removeTrackItems(env, items, "remove MOGRT"); return { pass: gone }; });
      }
    },

    /* Source monitor: open a project item, move its position, close it. */
    async source_monitor(env) {
      const { rec } = env;
      const entry = await entryFor(env);
      const SM = ppro.SourceMonitor;
      await rec.step("SourceMonitor.openProjectItem + getProjectItem", async () => {
        need(SM, "openProjectItem", "SourceMonitor");
        const tried = [];
        let pi = null;
        for (const [form, arg] of [["ClipProjectItem", entry.clip], ["ProjectItem", entry.item]]) {
          const r = await tryGet(() => SM.openProjectItem(arg), "threw");
          for (let i = 0; i < 10 && !pi; i++) {
            await core.sleep(100);
            pi = await tryGet(() => SM.getProjectItem());
          }
          tried.push({ form, returned: r, opened: pi ? pi.name : null });
          if (pi) break;
        }
        return { pass: !!pi && pi.name === entry.clip.name, detail: { tried } };
      });
      await rec.step("SourceMonitor.setPosition / getPosition", async () => {
        await need(SM, "setPosition", "SourceMonitor").setPosition(tt(1));
        const got = secs(await tryGet(() => SM.getPosition()));
        return { pass: near(got, 1, 0.05), detail: { got } };
      });
      await rec.step("SourceMonitor.closeClip", async () => ({ detail: { returned: await need(SM, "closeClip", "SourceMonitor").closeClip() } }));
    },

    /* Opt-in (allowTrackAdd): an insert past the last track index; the docs say Premiere adds the tracks. No API removes them. */
    async implicit_track(env) {
      const { rec, sequence } = env;
      if (!env.params.allowTrackAdd) {
        return rec.step("SequenceEditor#createInsertProjectItemAction past the last track", async () => ({ skip: "opt-in: allowTrackAdd (adds tracks that no API can remove)" }));
      }
      requireInputs(env.params, ["atSeconds"], env.name);
      const entry = await entryFor(env);
      const counts = async () => ({ video: await timeline.trackCount(sequence, "video"), audio: await timeline.trackCount(sequence, "audio") });
      const before = await counts();
      await rec.step("SequenceEditor#createInsertProjectItemAction past the last track", async () => {
        const editor = ppro.SequenceEditor.getEditor(sequence);
        tx(env, "insert past the last track", () => editor.createInsertProjectItemAction(entry.item, tt(env.params.atSeconds), before.video, before.audio, true));
        const after = await counts();
        return { pass: after.video > before.video, detail: { before, after } };
      });
      const after = await counts();
      if (after.video > before.video || after.audio > before.audio) {
        rec.undo(`tracks added: ${after.video - before.video} video, ${after.audio - before.audio} audio (no API removes tracks)`, async () => false);
      }
    },

    /* Premiere 27.1 build 72, read only: what each new member is, which argument lists its create*Actions take
     * (built, never executed: see the build 72 helpers), a positional type oracle for the calls whose lists are still
     * unknown, and reads (track lock / target / mute, open projects, workspace ids). exportSequenceWithArea and
     * EffectPresets.createFile only get an oracle that stops while every call still errors; loadWorkspace,
     * setSDKEventMessage and attachProxy only their shapes. */
    async b72_signatures(env) {
      const { rec, project } = env;
      const tracks = await scratchTracks(env);
      const vIdx = env.params.videoTrack;
      const clipAt = typeof vIdx === "number" && typeof env.params.atSeconds === "number" ? env.params.atSeconds : null;
      const clipNow = async () => (clipAt === null ? null : freshItem(env, "video", vIdx, clipAt));
      const before = await b72Snapshot(env, tracks, clipAt);
      const trackOwner = (kind, idx) => refetch(() => freshTrack(env, kind, idx));
      if (tracks.length) {
        const [label, cls, kind, idx] = tracks[0];
        await rec.step(`control: ${cls}#createSetNameAction (${label}, its own name) built outside a transaction`, async () => {
          need(await freshTrack(env, kind, idx), "createSetNameAction", cls);
          const tried = plainTries(await buildForms(env, trackOwner(kind, idx), "createSetNameAction",
            [["(its name)", async () => [(await freshTrack(env, kind, idx)).name]]], false));
          return { pass: !!tried[0].built, detail: { candidates: tried } };
        });
      }
      const TRACK_FORMS = [["(true)", [true]], ["(false)", [false]], ["()", []]];
      for (const [label, cls, kind, idx] of tracks) {
        for (const method of ["createSetLockedAction", "createSetTargetedAction"]) {
          await signatureStep(env, `${cls}#${method} (${label})`, trackOwner(kind, idx), method, TRACK_FORMS);
        }
        await rec.step(`${cls}#locked / isTargeted (${label})`, async () => {
          const track = await freshTrack(env, kind, idx);
          return { detail: { shapes: { locked: shapeOf(track, "locked"), isTargeted: shapeOf(track, "isTargeted") },
                             locked: await lockedOf(track), targeted: await targetedOf(track) } };
        });
      }
      await rec.step("CaptionTrack (shapes)", async () => {
        const seq = await freshSequence(env);
        const n = Number(await tryGet(() => seq.getCaptionTrackCount(), 0)) || 0;
        const owner = n > 0 ? await tryGet(() => seq.getCaptionTrack(0)) : (ppro.CaptionTrack && ppro.CaptionTrack.prototype);
        if (!owner) throw new Absent("no caption track in the sequence and no ppro.CaptionTrack on this build");
        const shapes = {};
        for (const m of ["createSetLockedAction", "createSetTargetedAction", "isTargeted", "locked"]) shapes[m] = shapeOf(owner, m);
        return { detail: { from: n > 0 ? "caption track 1" : "ppro.CaptionTrack.prototype", shapes } };
      });
      await rec.step("Track state reads (locked / isTargeted / isMuted, every track)", async () => {
        const seq = await freshSequence(env);
        const read = {};
        for (const [kind, letter, count, get] of [["video", "V", () => seq.getVideoTrackCount(), (i) => seq.getVideoTrack(i)],
          ["audio", "A", () => seq.getAudioTrackCount(), (i) => seq.getAudioTrack(i)],
          ["caption", "C", () => seq.getCaptionTrackCount(), (i) => seq.getCaptionTrack(i)]]) {
          const n = Number(await tryGet(count, 0)) || 0;
          for (let i = 0; i < n; i++) {
            const t = await tryGet(() => get(i));
            read[`${letter}${i + 1}`] = t ? { kind, locked: await lockedOf(t), targeted: await targetedOf(t),
              muted: core.isFn(t, "isMuted") ? await tryGet(() => t.isMuted(), "unreadable") : "absent" } : "unreadable";
          }
        }
        return { pass: Object.keys(read).length > 0, detail: read };
      });

      /* Clip speed: options objects with every setter called (the speed unit is unknown: 2 and 200, with and without a
       * duration), then (trackItem, options) built with a clip fetched just before and one fetched inside the lock. */
      const speedVariants = [];
      const clip0 = await clipNow();
      const view0 = await speedView(clip0);
      const clipIndex = view0 ? await clipIndexOf(env, vIdx, view0.start) : -1;
      const half = view0 && typeof view0.start === "number" && typeof view0.end === "number" ? (view0.end - view0.start) / 2 : 1;
      for (const [label, speed, withDuration] of [["speed 2", 2, false], ["speed 200", 200, false],
        ["speed 2 + duration", 2, true], ["speed 200 + duration", 200, true]]) {
        await rec.step(`ClipSpeedOptions (${label}: every setter) + ClipSpeed.createSetClipSpeedAction(trackItem, options)`, async () => {
          if (typeof ppro.ClipSpeedOptions !== "function") throw new Absent("ppro.ClipSpeedOptions is not a constructor on this build");
          const sets = speedSets(speed, false, withDuration ? tt(half) : undefined);
          const fresh = speedOptions(sets);
          const detail = { fresh: speedOptionsView(new ppro.ClipSpeedOptions()), setters: fresh.setters, after: fresh.after };
          if (!clip0) return { skip: "no scratch clip (videoTrack, atSeconds)", detail };
          need(ppro.ClipSpeed, "createSetClipSpeedAction", "ClipSpeed");
          const tried = plainTries(await buildForms(env, ppro.ClipSpeed, "createSetClipSpeedAction",
            [["(trackItem fetched just before, options)", async () => [await clipNow(), speedOptions(sets).options]]], false));
          detail.build = tried[0];
          detail.buildInsideLock = clipIndex >= 0 ? buildSpeedInsideLock(env, vIdx, clipIndex, speedOptions(sets).options)
            : { threw: "the scratch clip is not in its track's clip list" };
          if (detail.build.built || detail.buildInsideLock.built) speedVariants.push(label);
          return { detail };
        });
      }
      await rec.step("TrackItemSelection.createWithTrackItems (shape + a detached selection of the scratch clip)", async () => {
        const shape = shapeOf(ppro.TrackItemSelection, "createWithTrackItems");
        if (shape.typeof !== "function") throw new Absent("TrackItemSelection.createWithTrackItems is not a function on this build");
        if (!clip0) return { skip: "no scratch clip (videoTrack, atSeconds)", detail: { shape } };
        const tried = await buildForms(env, ppro.TrackItemSelection, "createWithTrackItems",
          [["([trackItem])", async () => [[await clipNow()]]], ["(trackItem)", async () => [await clipNow()]]], true);
        return { pass: tried.some((t) => t.built && t.value), detail: { shape, candidates: plainTries(tried) } };
      });
      await rec.step("ClipSpeed constants", async () => {
        if (!ppro.ClipSpeed) throw new Absent("no ppro.ClipSpeed on this build");
        return { detail: { ClipSpeed: constantsOf(ppro.ClipSpeed, "AUDIO_TIMESCALER_MODE_"),
                           AudioTimeScalerMode: ppro.Constants ? hostView(ppro.Constants.AudioTimeScalerMode) : null } };
      });
      const opts = () => speedOptions(speedSets(2, false)).options;
      const speedForms = [["()", []]];
      if (clip0) {
        speedForms.push(["(trackItem)", async () => [await clipNow()]],
          ["(trackItem, options)", async () => [await clipNow(), opts()]], ["(options, trackItem)", async () => [opts(), await clipNow()]]);
        if (core.isFn(ppro.TrackItemSelection, "createWithTrackItems")) {
          speedForms.push(["(selection, options)", async () => {
            let sel = ppro.TrackItemSelection.createWithTrackItems([await clipNow()]);
            if (isThenable(sel)) sel = await sel;
            return [sel, opts()];
          }]);
        }
      }
      // round 3: other first arguments (selections made in the lock, the timeline selection, the project item, ...)
      const firstArgBuilt = [];
      await rec.step("ClipSpeed.createSetClipSpeedAction (first argument forms, options speed 2)", async () => {
        need(ppro.ClipSpeed, "createSetClipSpeedAction", "ClipSpeed");
        if (typeof ppro.ClipSpeedOptions !== "function") throw new Absent("ppro.ClipSpeedOptions is not a constructor on this build");
        if (!clip0) return { skip: "no scratch clip (videoTrack, atSeconds)" };
        const forms = {};
        for (const [variant, setsOf] of Object.entries(SPEED_OPTION_SETS)) {
          for (const form of SPEED_FORMS) {
            const r = await trySpeedForm(env, form, clipNow, setsOf(2));
            forms[`${form.label} [${variant}]`] = r;
            if (r.built) firstArgBuilt.push(`${form.label} [${variant}]`);
          }
        }
        return { pass: firstArgBuilt.length > 0, detail: { built: firstArgBuilt, forms } };
      });
      await rec.step("ClipSpeed.createSetClipSpeedAction", async () => {
        const shape = shapeOf(ppro.ClipSpeed, "createSetClipSpeedAction");
        if (shape.typeof !== "function") throw new Absent(`ClipSpeed.createSetClipSpeedAction is not a function on this build (${shape.typeof})`);
        const tried = plainTries(await buildForms(env, ppro.ClipSpeed, "createSetClipSpeedAction", speedForms, false));
        const built = tried.filter((t) => t.built).map((t) => t.args);
        return { pass: built.length > 0 || speedVariants.length > 0 || firstArgBuilt.length > 0,
                 detail: { shape, built, optionVariantsThatBuild: speedVariants, firstArgumentFormsThatBuild: firstArgBuilt, candidates: tried } };
      });

      /* New project items: a positional type oracle, built only. */
      for (const [method] of PROJECT_ACTIONS) {
        await rec.step(`ProjectActions.${method} (type oracle)`, async () => {
          const shape = shapeOf(ppro.ProjectActions, method);
          if (shape.typeof !== "function") throw new Absent(`ProjectActions.${method} is not a function on this build (${shape.typeof})`);
          const r = await typeOracle(env, ppro.ProjectActions, method, { string: `${LABEL} b72 probe` });
          return { pass: !!r.built, detail: Object.assign({ shape }, r) };
        });
      }
      if (env.params.itemName) {
        const entry = await tryGet(() => entryFor(env));
        if (entry) {
          await signatureStep(env, "ClipProjectItem#createDetachProxyAction", refetch(async () => (await entryFor(env)).clip), "createDetachProxyAction", [["()", []]]);
          await rec.step("ClipProjectItem#attachProxy / hasProxy (shapes; attachProxy never called)", async () => ({
            detail: { attachProxy: shapeOf(entry.clip, "attachProxy"), hasProxy: shapeOf(entry.clip, "hasProxy"),
                      canProxy: shapeOf(entry.clip, "canProxy") } }));
        }
      }

      /* Calls that would export or write a file: shapes, and an oracle that stops while every call still errors. */
      await rec.step("EncoderManager#exportSequenceWithArea (shape)", async () => {
        const em = await tryGet(() => ppro.EncoderManager.getManager());
        const shape = shapeOf(em, "exportSequenceWithArea");
        if (shape.typeof !== "function") throw new Absent(`exportSequenceWithArea is not a function on this build (${shape.typeof})`);
        return { detail: { shape, exportSequence: shapeOf(em, "exportSequence"), EncoderManager: constantsOf(ppro.EncoderManager, "EXPORT_"),
                           ExportArea: ppro.Constants ? hostView(ppro.Constants.ExportArea) : null } };
      });
      // exportSequence takes (sequence, exportType, outputFile, presetFile, exportFull): "with area" takes 5 or more, so
      // positions 1-4 are never a complete list; its strings point into a missing folder all the same.
      await rec.step("EncoderManager#exportSequenceWithArea (type oracle, positions 1-4, every call errors)", async () => {
        const em = await tryGet(() => ppro.EncoderManager.getManager());
        need(em, "exportSequenceWithArea", "EncoderManager");
        const r = await typeOracle(env, refetch(async () => ppro.EncoderManager.getManager()), "exportSequenceWithArea",
          { dangerous: true, maxPos: 4, string: missingFolderPath(env, "b72_probe.mp4") });
        return { pass: !r.calledThrough, detail: r };
      });
      await rec.step("EffectPresets.createFile (shape)", async () => {
        const shape = shapeOf(ppro.EffectPresets, "createFile");
        if (shape.typeof !== "function") throw new Absent("EffectPresets.createFile is not a function on this build");
        return { detail: { shape, constants: constantsOf(ppro.EffectPresets, "TIMING_MODE_") } };
      });
      // its arity is unknown beyond "() -> Not Enough Parameters": only position 1 is tried (a list of one never
      // completes it), with a string into a missing folder
      await rec.step("EffectPresets.createFile (type oracle, position 1 only, every call errors)", async () => {
        need(ppro.EffectPresets, "createFile", "EffectPresets");
        const r = await typeOracle(env, ppro.EffectPresets, "createFile",
          { dangerous: true, maxPos: 1, string: missingFolderPath(env, "b72_probe.prfpset") });
        return { pass: !r.calledThrough, detail: r };
      });
      await rec.step("PluginSupport.setSDKEventMessage (shape; never called)", async () => {
        const shape = shapeOf(ppro.PluginSupport, "setSDKEventMessage");
        if (shape.typeof !== "function") throw new Absent("PluginSupport.setSDKEventMessage is not a function on this build");
        return { detail: { shape, constants: constantsOf(ppro.PluginSupport, "EVENT_TYPE_") } };
      });

      /* Reads. */
      await rec.step("Project.getOpenProjects", async () => {
        const shape = shapeOf(ppro.Project, "getOpenProjects");
        const list = await need(ppro.Project, "getOpenProjects", "Project").getOpenProjects();
        const arr = Array.isArray(list) ? list : [];
        return { pass: arr.length > 0, detail: { shape, returned: returnedView(list), count: arr.length,
                 names: arr.map((p) => tryGetSync(() => p.name)), includesActive: arr.some((p) => tryGetSync(() => p.guid) === tryGetSync(() => project.guid)) } };
      });
      await rec.step("WorkspacesManager.getManager + getWorkspaceIDs (loadWorkspace: shape only)", async () => {
        const W = need(ppro.WorkspacesManager, "getManager", "WorkspacesManager");
        let m = W.getManager();
        if (isThenable(m)) m = await m;
        need(m, "getWorkspaceIDs", "WorkspacesManager instance");
        const ids = await m.getWorkspaceIDs();
        return { pass: Array.isArray(ids), detail: { shapes: { getManager: shapeOf(W, "getManager"), getWorkspaceIDs: shapeOf(m, "getWorkspaceIDs"),
                 loadWorkspace: shapeOf(m, "loadWorkspace") }, returned: returnedView(ids), ids: Array.isArray(ids) ? ids.slice(0, 60).map(String) : null } };
      });

      await rec.step("nothing moved (builds only: track lock / target, scratch clip, selection, project items)", async () => {
        const after = await b72Snapshot(env, tracks, clipAt);
        const same = JSON.stringify(after) === JSON.stringify(before);
        return { pass: same, detail: same ? { tracks: after.tracks, clip: after.clip, selected: after.selected, projectItems: after.projectItems.length }
          : { before: Object.assign({}, before, { projectItems: before.projectItems.length }),
              after: Object.assign({}, after, { projectItems: after.projectItems.length }) } };
      });
    },

    /* On by default (it removes what it makes, like project_items): a subclip of itemName (in 1.001 s, out 3.003 s, the
     * subclip path the bridge uses: the object form of the last argument), in the bin of its source, placed whole
     * (overwrite) a second after everything on the scratch tracks; then every reader that gives a time, on the subclip
     * (no argument and each Constants.MediaType), its Media, its source and the placed track items, looking for one
     * that gives the subclip's start in the SOURCE file (1.001 s). Then the placed clips and the subclip are removed. */
    async b72_subclip_time(env) {
      const { rec, project } = env;
      requireInputs(env.params, ["itemName", "videoTrack", "audioTrack"], env.name);
      const vIdx = env.params.videoTrack;
      const aIdx = env.params.audioTrack;
      const IN = 1.001;
      const OUT = 3.003;
      const name = `${LABEL} subclip time ${env.stamp}`;
      const frameTicks = await core.frameTicksOf(env.sequence);
      const frame = frameTicks / core.TICKS_PER_SECOND;
      let made = [];
      const subNow = async () => (await rawItems(project)).filter((e) => made.indexOf(e.key) >= 0);
      rec.undo(`subclip "${name}"`, async () => {
        for (let i = 0; i < 3; i++) {
          const left = await subNow();
          if (!left.length) return true;
          tx(env, "remove subclip (cleanup)", () => left[0].parent.createRemoveItemAction(left[0].item));
        }
        return !(await subNow()).length;
      });
      const ok = await rec.step("ClipProjectItem#createSubClipAction (in 1.001 s, out 3.003 s)", async () => {
        need((await entryFor(env)).clip, "createSubClipAction", "ClipProjectItem");
        const before = (await rawItems(project)).map((e) => e.key);
        await txFresh(env, "subclip 1.001-3.003", async () => [(await entryFor(env)).clip],
          ([clip]) => clip.createSubClipAction(name, core.atTime(IN), core.atTime(OUT), true, { takeVideo: true, takeAudio: true }));
        const fresh = (await rawItems(project)).filter((e) => before.indexOf(e.key) < 0);
        made = fresh.map((e) => e.key);
        return { pass: fresh.length === 1 && fresh[0].name === name, detail: { new: fresh.map((e) => ({ name: e.name, binPath: e.binPath })) } };
      });
      if (!ok) return;
      const subClip = async () => { const e = (await subNow())[0]; return e ? { entry: e, clip: tryGetSync(() => ppro.ClipProjectItem.cast(e.item)) } : null; };

      // where to place it: a second after the last clip on either scratch track, on the frame grid
      let lastEnd = 0;
      for (const [kind, idx] of [["video", vIdx], ["audio", aIdx]]) {
        for (const it of await timeline.clipItems(await freshTrack(env, kind, idx))) {
          lastEnd = Math.max(lastEnd, secs(await tryGet(() => it.getEndTime())) || 0);
        }
      }
      const at = core.seqTicks(lastEnd + 1, frameTicks) / core.TICKS_PER_SECOND;
      const placedNow = async () => {
        const out = [];
        for (const [kind, idx] of [["video", vIdx], ["audio", aIdx]]) {
          const it = await freshItem(env, kind, idx, at + frame / 4);
          if (it && near(secs(await tryGet(() => it.getStartTime())), at, frame / 2)) out.push([kind, it]);
        }
        return out;
      };
      rec.undo(`the subclip placed at ${at.toFixed(3)} s on V${vIdx + 1} / A${aIdx + 1}`, async () => {
        const left = await placedNow();
        if (left.length) removeTrackItems(env, left.map((x) => x[1]), "remove placed subclip (cleanup)");
        return !(await placedNow()).length;
      });
      const placed = await rec.step("SequenceEditor#createOverwriteItemAction (the subclip, whole)", async () => {
        await txFresh(env, "place subclip", async () => [(await subClip()).entry.item, ppro.SequenceEditor.getEditor(await freshSequence(env))],
          ([item, editor]) => editor.createOverwriteItemAction(item, core.seqTime(at, frameTicks), vIdx, aIdx));
        const got = await placedNow();
        return { pass: got.some((x) => x[0] === "video"), detail: { at, placed: got.map((x) => x[0]) } };
      });

      const reads = {};
      await rec.step("subclip time reads (project item, its Media, its source)", async () => {
        const sub = await subClip();
        const g = ppro.Constants && ppro.Constants.MediaType;
        const media = ["VIDEO", "AUDIO", "ANY", "DATA"].filter((k) => g && g[k] !== undefined).map((k) => [k, g[k]]);
        const read = async (prefix, clip) => {
          if (!clip) { reads[`${prefix}`] = { error: "no ClipProjectItem" }; return; }
          reads[`${prefix}.getInPoint()`] = await timeRead(() => clip.getInPoint());
          reads[`${prefix}.getOutPoint()`] = await timeRead(() => clip.getOutPoint());
          for (const [key, mt] of media) {
            reads[`${prefix}.getInPoint(${key})`] = await timeRead(() => clip.getInPoint(mt));
            reads[`${prefix}.getOutPoint(${key})`] = await timeRead(() => clip.getOutPoint(mt));
          }
          let m = null;
          try { m = await clip.getMedia(); } catch (e) { reads[`${prefix}.getMedia()`] = { error: errText(e) }; }
          if (m) {
            reads[`${prefix}.getMedia().start`] = await timeRead(() => m.start);
            reads[`${prefix}.getMedia().getStart()`] = await timeRead(() => m.getStart());
            reads[`${prefix}.getMedia().duration`] = await timeRead(() => m.duration);
            reads[`${prefix}.getMedia().getDuration()`] = await timeRead(() => m.getDuration());
          }
        };
        await read("subclip", sub && sub.clip);
        await read("source", (await entryFor(env)).clip);
        return { detail: reads };
      });
      if (placed) {
        await rec.step("subclip time reads (the placed track items)", async () => {
          for (const [kind, it] of await placedNow()) {
            const p = kind === "video" ? "videoItem" : "audioItem";
            for (const g of ["getInPoint", "getOutPoint", "getStartTime", "getEndTime", "getDuration", "getSpeed"]) {
              reads[`${p}.${g}()`] = core.isFn(it, g) ? await timeRead(() => it[g]()) : { value: "absent" };
            }
            const pi = await tryGet(() => it.getProjectItem());
            const pc = pi ? tryGetSync(() => ppro.ClipProjectItem.cast(pi)) : null;
            reads[`${p}.getProjectItem().name`] = { value: pi ? tryGetSync(() => pi.name) : null };
            if (pc) {
              reads[`${p}.getProjectItem().getInPoint()`] = await timeRead(() => pc.getInPoint());
              reads[`${p}.getProjectItem().getOutPoint()`] = await timeRead(() => pc.getOutPoint());
            }
          }
          return { detail: Object.keys(reads).filter((k) => /^(video|audio)Item/.test(k)).reduce((o, k) => Object.assign(o, { [k]: reads[k] }), {}) };
        });
      }
      await rec.step("which read gives the subclip's source start (1.001 s) / end (3.003 s)", async () => {
        const hits = (want) => Object.keys(reads).filter((k) => !/^source\./.test(k) && reads[k] && near(reads[k].seconds, want, frame / 2));
        const start = hits(IN);
        return { pass: start.length > 0, detail: { start, end: hits(OUT), frame } };
      });
      if (placed) {
        await rec.step("remove the placed subclip (video + audio)", async () => {
          const left = await placedNow();
          if (left.length) removeTrackItems(env, left.map((x) => x[1]), "remove placed subclip");
          return { pass: !(await placedNow()).length, detail: { removed: left.map((x) => x[0]) } };
        });
      }
      await rec.step("FolderItem#createRemoveItemAction (the subclip)", async () => {
        const e = (await subNow())[0];
        if (!e) return { pass: false, detail: "the subclip is gone already" };
        await txFresh(env, "remove subclip", async () => [(await subNow())[0]], ([x]) => x.parent.createRemoveItemAction(x.item));
        return { pass: !(await subNow()).length };
      });
    },

    /* Opt-in (allowB72Writes): lock, then target, the scratch video and audio tracks with the build 72 actions, one
     * transaction each, read back, and put each back at once (in finally; the cleanup checks again). Only the form that
     * carries the value, (true) / (false), is executed (live: they build; () is "Not Enough Parameters"). The track is
     * fetched again before every build, read-back and restore (a track fetched before a transaction is stale after
     * it). A track left locked blocks every edit there (the runner's cleanup too): it goes to leftovers as LOCKED. */
    async b72_track_state(env) {
      const { rec } = env;
      if (!env.params.allowB72Writes) return rec.step("VideoTrack / AudioTrack#createSetLockedAction + createSetTargetedAction", async () => ({ skip: B72_OPT_IN }));
      requireInputs(env.params, ["videoTrack", "audioTrack"], env.name);
      for (const [kind, idx, cls] of [["video", env.params.videoTrack, "VideoTrack"], ["audio", env.params.audioTrack, "AudioTrack"]]) {
        const label = `${kind === "video" ? "V" : "A"}${idx + 1}`;
        for (const [what, method, read] of [["locked", "createSetLockedAction", lockedOf], ["targeted", "createSetTargetedAction", targetedOf]]) {
          const now = async () => read(await freshTrack(env, kind, idx));
          const was = await now();
          const api = `${cls}#${method} (${label})`;
          if (typeof was !== "boolean") {
            await rec.step(api, async () => {
              need(await freshTrack(env, kind, idx), method, cls);
              return { skip: `${what} reads ${JSON.stringify(was)}, not a boolean: nothing written` };
            });
            continue;
          }
          const put = async (value, note) => {
            need(await freshTrack(env, kind, idx), method, cls);
            try {
              await txFresh(env, `${label} ${what} ${value}${note}`, async () => [await freshTrack(env, kind, idx)], ([t]) => t[method](value));
            } catch (e) { return { built: false, error: errText(e), got: await now() }; }
            return { form: `(${value})`, got: await now() };
          };
          const loud = what === "locked" ? `; ${label} may be LOCKED: unlock it in its track header` : "";
          rec.undo(`${label} ${what} back to ${was}${loud}`, async () => {
            if ((await now()) === was) return true;
            await put(was, " (cleanup)");
            return (await now()) === was;
          });
          let changed = false;
          try {
            await rec.step(`${api}: ${what} ${!was}`, async () => {
              const r = await put(!was, "");
              changed = r.got !== was;
              if (r.built === false) return { pass: false, detail: { why: r.error, got: r.got } };
              return { pass: r.got === !was, detail: { form: r.form, before: was, want: !was, got: r.got } };
            });
          } finally {
            if (changed) {
              await rec.step(`${api}: ${what} back to ${was}`, async () => {
                const r = await put(was, " (back)");
                const got = r.got;
                return { pass: got === was, detail: Object.assign({ want: was, got }, r.built === false ? { why: r.error } : { form: r.form },
                  got === was || what !== "locked" ? {} : { LOCKED: `${label} is still locked: unlock it in its track header` }) };
              });
            }
          }
        }
      }
    },

    /* Opt-in (allowB72Writes): the scratch clip's speed with ClipSpeed.createSetClipSpeedAction, in the first form (of
     * SPEED_FORMS x SPEED_OPTION_SETS, tried build-only with fresh objects) that builds. setSpeed takes a multiplier
     * (live, build 72: 2 = 200 %, more than 100 throws). Each change is one transaction with ripple off (where the
     * options carry it) and the clip fetched again before every build and read: 200 %, 200 % reversed, back to 100 %
     * forward, each read back (getSpeed, isSpeedReversed, the end; the linked audio too). A form that sets the timeline
     * selection puts the previous one back after each use. */
    async b72_clip_speed(env) {
      const { rec } = env;
      if (!env.params.allowB72Writes) return rec.step("ClipSpeed.createSetClipSpeedAction", async () => ({ skip: B72_OPT_IN }));
      requireInputs(env.params, ["videoTrack", "audioTrack", "atSeconds"], env.name);
      const vIdx = env.params.videoTrack;
      const aIdx = env.params.audioTrack;
      const frame = (await core.frameTicksOf(env.sequence)) / core.TICKS_PER_SECOND;
      const before = await speedView(await scratchClip(env, "video"));
      // fetched again by its start each time (the start stays: ripple off, the end moves)
      const clipNow = async () => freshItem(env, "video", vIdx, before.start + frame / 4);
      const audioNow = async () => freshItem(env, "audio", aIdx, before.start + frame / 4);
      const audioBefore = await speedView(await audioNow());
      let use = null;  // {form, variant}
      const ready = await rec.step("ClipSpeed.createSetClipSpeedAction: the first form that builds", async () => {
        if (typeof ppro.ClipSpeedOptions !== "function") throw new Absent("ppro.ClipSpeedOptions is not a constructor on this build");
        need(ppro.ClipSpeed, "createSetClipSpeedAction", "ClipSpeed");
        if (!near(before.speed, 1, 1e-6) || before.reversed === true) {
          return { skip: "the scratch clip is not at 100 % forward: nothing written", detail: { before } };
        }
        const tried = {};
        for (const [variant, setsOf] of Object.entries(SPEED_OPTION_SETS)) {
          for (const form of SPEED_FORMS) {
            const r = await trySpeedForm(env, form, clipNow, setsOf(2, false));
            tried[`${form.label} [${variant}]`] = r;
            if (r.built) { use = { form, variant, setsOf }; break; }
          }
          if (use) break;
        }
        if (!use) return { pass: false, detail: { why: "no form builds", tried, before, audioBefore } };
        return { detail: { form: use.form.label, variant: use.variant, tried, before, audioBefore } };
      });
      if (!ready || !use) return;
      const apply = async (speed, reverse, label) => {
        await runSpeedForm(env, use.form, clipNow, use.setsOf(speed, reverse), label);
        return { after: await speedView(await clipNow()), audioAfter: await speedView(await audioNow()) };
      };
      const isBack = (v) => !!v && near(v.speed, before.speed, 1e-3) && v.reversed === before.reversed &&
        near(v.start, before.start, frame / 2) && near(v.end, before.end, frame / 2);
      rec.undo("speed of the scratch clip back to 100 % forward", async () => {
        if (isBack(await speedView(await clipNow()))) return true;
        return isBack((await apply(1, before.reversed === true, "speed 100 % (cleanup)")).after);
      });
      const half = before.start + (before.end - before.start) / 2;
      const form = `${use.form.label} [${use.variant}]`;
      await rec.step("ClipSpeed.createSetClipSpeedAction (200 %, ripple off)", async () => {
        const r = await apply(2, false, "speed 200 %");
        const a = r.after;
        return { pass: !!a && near(Math.abs(a.speed), 2, 1e-3) && a.reversed !== true && near(a.end, half, frame),
                 detail: { form, before, after: a, wantEnd: half, audioBefore, audioAfter: r.audioAfter } };
      });
      await rec.step("ClipSpeed.createSetClipSpeedAction (200 % reversed)", async () => {
        const r = await apply(2, true, "speed 200 % reversed");
        const a = r.after;
        return { pass: !!a && a.reversed === true && near(Math.abs(a.speed), 2, 1e-3), detail: { form, after: a, audioAfter: r.audioAfter } };
      });
      await rec.step("ClipSpeed.createSetClipSpeedAction (back to 100 % forward)", async () => {
        const r = await apply(1, before.reversed === true, "speed 100 %");
        const audioBack = !audioBefore || (r.audioAfter && near(r.audioAfter.end, audioBefore.end, frame / 2) && near(r.audioAfter.speed, audioBefore.speed, 1e-3));
        return { pass: isBack(r.after) && !!audioBack, detail: { form, want: before, after: r.after, audioBefore, audioAfter: r.audioAfter } };
      });
    },

    /* Opt-in (allowB72Risky). Sequence#setSelection made Premiere 27.1 b72 quit on 9 Dec (apply_ops selection.set:
     * a createWithTrackItems selection of a video clip and its audio, set outside any callback). Round 3
     * (b72_signatures, selectItems) had set the selection without trouble in another form, the one Adobe's reference
     * documents (and since 9 Dec evening the only one ops_clips uses); this case tries ONLY that form: TrackItemSelection.createEmptySelection(callback), inside it sel.addItem(the scratch video clip, true) and
     * sequence.setSelection(sel); no lockedAccess, no transaction, one item. Steps (selectionStep picks one per request,
     * as the runner sends them, so a crash leaves every earlier step's reply; without it all run in order):
     *   before   the selection must be empty (else nothing is written); reads the scratch clip
     *   set      the round 3 call; the selection's item count after it
     *   reads    on the selected item: getTrackIndex, getMediaType, getIsSelected (what ops_clips' read-back calls)
     *   restore  Sequence#clearSelection (round 3's restore: nothing was selected before); the count after it
     * Every call is announced in the panel log first (trace). Only getSelection().getTrackItems().length is read
     * around the calls. */
    async b72_selection(env) {
      const { rec } = env;
      if (!env.params.allowB72Risky) return rec.step("Sequence#setSelection (round 3 form)", async () => ({ skip: B72_RISKY }));
      requireInputs(env.params, ["videoTrack", "atSeconds"], env.name);
      const vIdx = env.params.videoTrack;
      const at = env.params.atSeconds;
      const steps = env.params.selectionStep ? [env.params.selectionStep] : ["before", "set", "reads", "restore"];
      const count = async () => {
        const seq = await freshSequence(env);
        trace("b72_selection: Sequence#getSelection().getTrackItems()");
        const sel = await seq.getSelection();
        const list = sel ? await sel.getTrackItems() : [];
        return list ? list.length : 0;
      };
      const clipView = async (it) => (it ? { name: await tryGet(() => it.getName()), start: secs(await tryGet(() => it.getStartTime())),
        end: secs(await tryGet(() => it.getEndTime())) } : null);
      for (const name of steps) {
        if (name === "before") {
          await rec.step("before: the selection is empty, the scratch clip", async () => {
            const n = await count();
            const clip = await clipView(await freshItem(env, "video", vIdx, at));
            if (!clip) return { pass: false, detail: { selected: n, why: `no clip on V${vIdx + 1} at ${at}s` } };
            if (n !== 0) return { skip: `${n} item(s) selected: nothing is written while something is selected`, detail: { selected: n, clip } };
            return { detail: { selected: n, clip } };
          });
        } else if (name === "set") {
          await rec.step("Sequence#setSelection (createEmptySelection callback + addItem, one video clip)", async () => {
            need(await freshSequence(env), "setSelection", "Sequence");
            need(ppro.TrackItemSelection, "createEmptySelection", "TrackItemSelection");
            const was = await count();
            if (was !== 0) return { skip: `${was} item(s) selected: nothing written` };
            const clip = await clipView(await freshItem(env, "video", vIdx, at));
            if (!clip) return { pass: false, detail: `no clip on V${vIdx + 1} at ${at}s` };
            // Adobe's documented form (as round 3, trySpeedForm -> selectItems, and as ops_clips' setSelectionTo now):
            // the clip and the sequence fetched just before, nothing awaited between them and the callback; inside
            // it addItem, then setSelection (a boolean, synchronously, since 26.3)
            const item = await freshItem(env, "video", vIdx, at);
            const seq = await freshSequence(env);
            if (!item) return { pass: false, detail: `no clip on V${vIdx + 1} at ${at}s` };
            let returned;
            let added;
            let err = null;
            trace(`b72_selection: createEmptySelection + addItem + setSelection (V${vIdx + 1} "${clip.name}" at ${clip.start}s)`);
            TIS().createEmptySelection((sel) => {
              try { added = sel.addItem(item, true); returned = seq.setSelection(sel); } catch (e) { err = e; }
            });
            if (isThenable(returned)) returned = await returned;
            trace("b72_selection: setSelection returned");
            if (err) return { pass: false, detail: { threw: errText(err), clip } };
            const n = await count();
            return { pass: n === 1, detail: { clip, addItemReturned: hostView(added), returned: hostView(returned), selected: n } };
          });
        } else if (name === "reads") {
          await rec.step("selected item: getTrackIndex / getMediaType / getIsSelected", async () => {
            const seq = await freshSequence(env);
            const sel = await seq.getSelection();
            const list = (sel ? await sel.getTrackItems() : []) || [];
            if (!list.length) return { skip: "nothing selected (run the set step first)" };
            const it = list[0];
            const out = { selected: list.length };
            for (const m of ["getTrackIndex", "getMediaType", "getIsSelected"]) {
              if (!core.isFn(it, m)) { out[m] = "absent"; continue; }
              trace(`b72_selection: selected item ${m}()`);
              try { out[m] = hostView(await it[m]()); } catch (e) { out[m] = `threw: ${errText(e)}`; }
            }
            const MT = ppro.Constants && ppro.Constants.MediaType;
            out.MediaType = MT ? hostView(MT) : null;
            return { detail: out };
          });
        } else if (name === "restore") {
          await rec.step("Sequence#clearSelection (restore)", async () => {
            const seq = need(await freshSequence(env), "clearSelection", "Sequence");
            trace("b72_selection: clearSelection");
            const returned = await seq.clearSelection();
            const n = await count();
            return { pass: n === 0, detail: { returned: hostView(returned), selected: n } };
          });
        }
      }
    },

    /* Opt-in (allowB72Writes). On 27.1 b72 setVideoPixelAspectRatio, setVideoDisplayFormat, setAudioSampleRate and
     * setAudioDisplayFormat committed (createSetSettingsAction) and read back unchanged with the values set_settings
     * passed (a PixelAspectRatio constant, a display-format number, FrameRate.createWithValue). The getters return
     * '1:1', a TimeDisplay {type}, a FrameRate {value, ticksPerFrame} and a TimeDisplay {type}. Here, on a clone of the
     * active sequence that stays inactive and is deleted at the end: for each setter, every plausible value form, one
     * createSetSettingsAction per try, each from a fresh clone and a fresh getSettings, aiming at a value that differs
     * from the current read (FRAMES / MILLISECONDS / 48 kHz / DVPAL, or back); what the settings object reads right
     * after the setter, and what a fresh read gives after the commit. */
    async b72_settings_types(env) {
      const { rec, project, sequence } = env;
      if (!env.params.allowB72Writes) return rec.step("SequenceSettings setters (value types)", async () => ({ skip: B72_OPT_IN }));
      const origGuid = core.readGuid(sequence);
      const activeGuid = async () => core.readGuid(await tryGet(() => project.getActiveSequence()));
      const before = await sequencesOf(need(project, "getSequences", "Project"));
      let clone = null;
      const cloned = await rec.step("Sequence#createCloneAction (stays inactive)", async () => {
        need(sequence, "createCloneAction", "Sequence");
        tx(env, "clone sequence (settings types)", () => sequence.createCloneAction());
        const fresh = (await sequencesOf(project)).filter((s) => !before.some((b) => b.guid === s.guid));
        clone = fresh.length === 1 ? fresh[0] : null;
        if (!clone) for (const s of fresh) rec.undo(`new sequence "${s.name}" (${s.guid}): not deleted, ${fresh.length} appeared`, async () => false);
        return { pass: !!clone && (await activeGuid()) === origGuid, detail: { new: fresh.map((s) => ({ name: s.name, guid: s.guid })) } };
      });
      if (!clone) return;
      let deleted = false;
      const cloneNow = async () => (await sequencesOf(project)).find((s) => s.guid === clone.guid) || null;
      const deleteClone = async () => {
        if ((await activeGuid()) === clone.guid) return false;
        const c = await cloneNow();
        if (!c) { deleted = true; return true; }
        await need(project, "deleteSequence", "Project").deleteSequence(c.seq);
        deleted = !(await cloneNow());
        return deleted;
      };
      rec.undo(`cloned sequence "${clone.name}" (${clone.guid})`, async () => deleted || deleteClone());
      if (!cloned) return;

      const TPS = core.TICKS_PER_SECOND;
      const C = (group, key) => tryGetSync(() => ppro.Constants[group][key]);
      const S = (key) => tryGetSync(() => ppro.SequenceSettings[key]);
      const view = (v) => {
        if (v === null || v === undefined || typeof v !== "object") return v === undefined ? null : v;
        const out = Object.assign({ ctor: tryGetSync(() => v.constructor && v.constructor.name) }, hostView(v));
        for (const k of ["type", "value", "ticksPerFrame"]) {
          const x = tryGetSync(() => v[k]);
          if (x !== null && typeof x !== "object" && !(k in out)) out[k] = x;
        }
        return out;
      };
      const scalar = (v) => {
        if (v === null || typeof v !== "object") return v;
        for (const k of ["type", "value"]) if (typeof v[k] === "number" || typeof v[k] === "string") return v[k];
        if (typeof v.ticksPerFrame === "number" && v.ticksPerFrame > 0) return TPS / v.ticksPerFrame;
        return null;
      };
      const td = (base, type) => { const o = base; o.type = type; return o; };
      const newOf = (cls) => (typeof ppro[cls] === "function" ? new ppro[cls]() : null);
      const parOf = (name, fallback) => {
        const c = C("PixelAspectRatio", name);
        return c !== null ? c : fallback;
      };
      /* setter: {set, get, pick(current scalar) -> {target, label}, matches(scalar, target), forms: [[label, (settings, target) -> value]]} */
      const SETTERS = [
        { set: "setVideoPixelAspectRatio", get: "getVideoPixelAspectRatio",
          pick: (cur) => (String(cur) === String(parOf("DVPAL", "768:702"))
            ? { name: "SQUARE", target: parOf("SQUARE", "1:1"), number: 1 } : { name: "DVPAL", target: parOf("DVPAL", "768:702"), number: 768 / 702 }),
          matches: (got, want) => String(got) === String(want.target),
          forms: [
            ["Constants.PixelAspectRatio.<name>", (s, w) => C("PixelAspectRatio", w.name)],
            ["SequenceSettings.PAR_<name>", (s, w) => S(`PAR_${w.name}`)],
            ["the 'n:d' string", (s, w) => String(w.target)],
            ["the name string", (s, w) => w.name],
            ["a number (n / d)", (s, w) => w.number],
            ["a decimal string", (s, w) => w.number.toFixed(4)],
          ] },
        { set: "setVideoDisplayFormat", get: "getVideoDisplayFormat",
          pick: (cur) => (Number(cur) === 109 ? { name: "FPS_25", target: 101, own: "VIDEO_DISPLAY_FORMAT_25" }
            : { name: "FRAMES", target: 109, own: "VIDEO_DISPLAY_FORMAT_FRAMES" }),
          matches: (got, want) => Number(got) === want.target,
          forms: [
            ["the getter's own TimeDisplay, type set", async (s, w) => td(await s.getVideoDisplayFormat(), w.target)],
            ["a new ppro.TimeDisplay, type set", (s, w) => { const o = newOf("TimeDisplay"); return o ? td(o, w.target) : undefined; }],
            ["a number", (s, w) => w.target],
            ["Constants.VideoDisplayFormatType.<name>", (s, w) => C("VideoDisplayFormatType", w.name)],
            ["SequenceSettings.VIDEO_DISPLAY_FORMAT_*", (s, w) => S(w.own)],
            ["the name string", (s, w) => w.name],
          ] },
        { set: "setAudioSampleRate", get: "getAudioSampleRate",
          pick: (cur) => (Math.abs(Number(cur) - 48000) < 1 ? { target: 44100 } : { target: 48000 }),
          matches: (got, want) => typeof got === "number" && Math.abs(got - want.target) < 1,
          forms: [
            ["FrameRate.createWithValue(rate)", (s, w) => ppro.FrameRate.createWithValue(w.target)],
            ["the getter's own FrameRate, ticksPerFrame set", async (s, w) => { const o = await s.getAudioSampleRate(); o.ticksPerFrame = Math.round(TPS / w.target); return o; }],
            ["a new ppro.FrameRate, ticksPerFrame set", (s, w) => { const o = newOf("FrameRate"); if (o) o.ticksPerFrame = Math.round(TPS / w.target); return o || undefined; }],
            ["a number", (s, w) => w.target],
            ["TickTime.createWithTicks(ticks per sample)", (s, w) => ppro.TickTime.createWithTicks(String(Math.round(TPS / w.target)))],
          ] },
        { set: "setAudioDisplayFormat", get: "getAudioDisplayFormat",
          pick: (cur) => (Number(cur) === 201 ? { name: "SAMPLE_RATE", target: 200, own: "AUDIO_DISPLAY_FORMAT_SAMPLE_RATE" }
            : { name: "MILLISECONDS", target: 201, own: "AUDIO_DISPLAY_FORMAT_MILISECONDS" }),
          matches: (got, want) => Number(got) === want.target,
          forms: [
            ["the getter's own TimeDisplay, type set", async (s, w) => td(await s.getAudioDisplayFormat(), w.target)],
            ["a new ppro.TimeDisplay, type set", (s, w) => { const o = newOf("TimeDisplay"); return o ? td(o, w.target) : undefined; }],
            ["a number", (s, w) => w.target],
            ["Constants.AudioDisplayFormatType.<name>", (s, w) => C("AudioDisplayFormatType", w.name)],
            ["SequenceSettings.AUDIO_DISPLAY_FORMAT_* (sic: MILISECONDS)", (s, w) => S(w.own)],
            ["the name string", (s, w) => w.name],
          ] },
      ];
      await rec.step("constants and classes (what the forms use)", async () => ({ detail: {
        PixelAspectRatio: ppro.Constants ? hostView(ppro.Constants.PixelAspectRatio) : null,
        VideoDisplayFormatType: ppro.Constants ? hostView(ppro.Constants.VideoDisplayFormatType) : null,
        AudioDisplayFormatType: ppro.Constants ? hostView(ppro.Constants.AudioDisplayFormatType) : null,
        SequenceSettings: constantsOf(ppro.SequenceSettings, "PAR_"),
        SequenceSettingsDisplay: Object.assign(constantsOf(ppro.SequenceSettings, "VIDEO_DISPLAY_FORMAT_"),
          constantsOf(ppro.SequenceSettings, "AUDIO_DISPLAY_FORMAT_")),
        TimeDisplay: typeof ppro.TimeDisplay, FrameRate: typeof ppro.FrameRate } }));
      for (const st of SETTERS) {
        const took = [];
        const tries = [];
        for (const [label, make] of st.forms) {
          const c = await cloneNow();
          if (!c) { tries.push({ form: label, why: "the clone is gone" }); break; }
          const s = await tryGet(() => c.seq.getSettings());
          if (!s || !core.isFn(s, st.set) || !core.isFn(s, st.get)) { tries.push({ form: label, why: `no ${st.set} / ${st.get}` }); break; }
          const curRaw = await tryGet(() => s[st.get]());  // these getters return Promises (live b72)
          const cur = scalar(view(curRaw));
          const want = st.pick(cur);
          const row = { form: label, current: view(curRaw), target: want.name ? `${want.name} (${want.target})` : want.target };
          let value;
          try { value = await make(s, want); } catch (e) { row.made = `threw: ${errText(e)}`; tries.push(row); continue; }
          if (value === undefined || value === null) { row.made = "not available on this build"; tries.push(row); continue; }
          row.value = view(value);
          // the setters return Promises too
          try { row.setReturned = view(await s[st.set](value)); } catch (e) { row.setThrew = errText(e); tries.push(row); continue; }
          row.settingsReadsAfterSet = view(await tryGet(() => s[st.get]()));
          try { tx(env, `${st.set} (${label})`, () => c.seq.createSetSettingsAction(s)); } catch (e) { row.commitThrew = errText(e); tries.push(row); continue; }
          const fresh = await cloneNow();
          const fs = fresh ? await tryGet(() => fresh.seq.getSettings()) : null;
          const after = fs ? view(await tryGet(() => fs[st.get]())) : null;
          row.readAfterCommit = after;
          if (st.set === "setVideoDisplayFormat" && fresh) row.sequenceVideoTimeDisplay = view(await tryGet(() => fresh.seq.getSequenceVideoTimeDisplayFormat()));
          if (st.set === "setAudioDisplayFormat" && fresh) row.sequenceAudioTimeDisplay = view(await tryGet(() => fresh.seq.getSequenceAudioTimeDisplayFormat()));
          row.took = st.matches(scalar(after), want);
          if (row.took) took.push(label);
          tries.push(row);
        }
        await rec.step(`SequenceSettings#${st.set}: value forms`, async () => ({ pass: took.length > 0, detail: { took, tries } }));
      }
      await rec.step("Project#deleteSequence (the clone) + the active sequence unchanged", async () => {
        const ok = await deleteClone();
        return { pass: ok && (await activeGuid()) === origGuid, detail: { deleted: ok } };
      });
    },

    /* Opt-in (allowB72Writes): an adjustment layer, a colour matte and a transparent video, each made by its build 72
     * ProjectActions action with the first full argument list the type oracle builds (its strings: the item's name),
     * in one transaction, found by comparing the whole project tree before and after, moved into the runner's bin
     * (binName) when it landed elsewhere, read, then removed the way project_items removes its bin items (the holding
     * bin's createRemoveItemAction). Every object is fetched again before it is used. */
    async b72_new_items(env) {
      const { rec, project } = env;
      if (!env.params.allowB72Writes) return rec.step("ProjectActions.create*ProjectItemAction", async () => ({ skip: B72_OPT_IN }));
      requireInputs(env.params, ["binName"], env.name);
      if (String(env.params.binName).indexOf(`${LABEL}_`) !== 0) {
        throw new BridgeError("BAD_PARAMS", `b72_new_items works only in a bin named ${LABEL}_*, not "${env.params.binName}".`);
      }
      const binNow = async () => findBin(await project.getRootItem(), env.params.binName);
      if (!(await binNow())) throw new BridgeError("NOT_FOUND", `No top-level bin "${env.params.binName}".`);
      for (const [method, kind, short] of PROJECT_ACTIONS) {
        const name = `${LABEL} ${short} ${env.stamp}`;
        let made = [];  // keys of what this action added
        const current = async () => (await rawItems(project)).filter((e) => made.indexOf(e.key) >= 0);
        rec.undo(`${kind} "${name}" (new project item)`, async () => {
          for (const e of await current()) tx(env, `remove ${kind} (cleanup)`, () => e.parent.createRemoveItemAction(e.item));
          return !(await current()).length;
        });
        const ok = await rec.step(`ProjectActions.${method}`, async () => {
          need(ppro.ProjectActions, method, "ProjectActions");
          const oracle = await typeOracle(env, ppro.ProjectActions, method, { string: name });
          if (!oracle.built) return { pass: false, detail: { why: "the type oracle found no full argument list", accepted: oracle.accepted, other: oracle.other } };
          const before = (await rawItems(project)).map((e) => e.key);
          await txFresh(env, `new ${kind}`, async () => oracleArgs(env, oracle.built.args, name), (a) => ppro.ProjectActions[method](...a));
          const fresh = (await rawItems(project)).filter((e) => before.indexOf(e.key) < 0);
          made = fresh.map((e) => e.key);
          return { pass: fresh.length === 1, detail: { args: oracle.built.args, asked: name, new: fresh.map((e) => ({
            name: e.name, binPath: e.binPath, type: tryGetSync(() => e.item.type), clip: !!tryGetSync(() => ppro.ClipProjectItem.cast(e.item)) })) } };
        });
        if (!ok) continue;
        const entry = (await current())[0];
        if (entry.binPath !== env.params.binName) {
          await rec.step(`FolderItem#createMoveItemAction (${kind} into the runner's bin)`, async () => {
            const from = entry.binPath;
            await txFresh(env, `move ${kind}`, async () => [(await current())[0], await binNow()], ([e, bin]) => e.parent.createMoveItemAction(e.item, bin));
            const now = (await current())[0];
            return { pass: !!now && now.binPath === env.params.binName, detail: { from, to: now ? now.binPath : null } };
          });
        }
        await rec.step(`FolderItem#createRemoveItemAction (${kind})`, async () => {
          if (!(await current()).length) return { pass: false, detail: "the new item is gone already" };
          await txFresh(env, `remove ${kind}`, async () => [(await current())[0]], ([e]) => e.parent.createRemoveItemAction(e.item));
          return { pass: !(await current()).length };
        });
      }
    },

    /* Opt-in (allowExport): set the sequence in/out to two seconds of the scratch clip, render that range with
     * EncoderManager#exportSequenceWithArea(EXPORT_AREA_IN_TO_OUT) and the given preset, then put the in/out back;
     * then the same two seconds as the work area with EXPORT_AREA_WORK_AREA, and the work area put back.
     * The argument list is unknown: each form tried writes its own file (<stem>_form<n><ext>), so a retry never
     * overwrites; the first form that neither throws nor returns false is the answer. The runner checks the file's length (ffprobe):
     * the whole sequence's length means the area was ignored. The sequence is fetched again after every transaction. */
    async b72_export_area(env) {
      const { rec } = env;
      if (!env.params.allowExport) {
        return rec.step("EncoderManager#exportSequenceWithArea", async () => ({ skip: "opt-in: allowExport (renders a file)" }));
      }
      requireInputs(env.params, ["outputPath", "presetPath", "atSeconds"], env.name);
      const at = env.params.atSeconds;
      const range = [Math.max(0, at - 1), at + 1];
      let areaFound = false;
      const inOut = async () => {
        const s = await freshSequence(env);
        return [secs(await tryGet(() => s.getInPoint())), secs(await tryGet(() => s.getOutPoint()))];
      };
      await rec.step("EncoderManager#exportSequenceWithArea (in to out)", async () => {
        need(ppro.EncoderManager.getManager(), "exportSequenceWithArea", "EncoderManager");
        const area = constant("ExportArea", "IN_TO_OUT", tryGetSync(() => ppro.EncoderManager.EXPORT_AREA_IN_TO_OUT));
        if (area === undefined || area === null) return { skip: "no EXPORT_AREA_IN_TO_OUT on this build" };
        const types = ppro.Constants && ppro.Constants.ExportType;
        const type = types && types.IMMEDIATELY !== undefined ? types.IMMEDIATELY : ppro.EncoderManager.EXPORT_IMMEDIATELY;
        const seq0 = await freshSequence(env);
        const oldIn = await tryGet(() => seq0.getInPoint());
        const oldOut = await tryGet(() => seq0.getOutPoint());
        const oldSecs = [secs(oldIn), secs(oldOut)];
        rec.undo("sequence in/out points", async () => {
          if (oldSecs[0] === null || oldSecs[1] === null) return false;
          await txFresh(env, "in/out back (cleanup)", async () => [await freshSequence(env)],
            ([s]) => [s.createSetInPointAction(tt(oldSecs[0])), s.createSetOutPointAction(tt(oldSecs[1]))]);
          const [i, o] = await inOut();
          return near(i, oldSecs[0], 0.02) && near(o, oldSecs[1], 0.02);
        });
        await txFresh(env, "in/out for the export", async () => [await freshSequence(env)],
          ([s]) => [s.createSetInPointAction(tt(range[0])), s.createSetOutPointAction(tt(range[1]))]);
        const set = await inOut();
        if (!near(set[0], range[0], 0.02) || !near(set[1], range[1], 0.02)) return { pass: false, detail: { why: "in/out did not take", want: range, got: set } };
        const tried = await tryAreaForms(env, type, area, "");
        if (tried.found) areaFound = true;
        if (tried.found) return { pass: true, detail: Object.assign({ area, inOut: set, tried: tried.tried }, tried.found) };
        return { pass: false, detail: { why: "every form threw or returned false", tried: tried.tried, inOut: set } };
      });
      // the same two seconds as the work area (WorkAreaUtils, a direct call), rendered with EXPORT_AREA_WORK_AREA: the
      // form that worked above first, else every form; files <stem>_formwa<n><ext>. The work area is put back.
      await rec.step("EncoderManager#exportSequenceWithArea (work area)", async () => {
        const W = ppro.WorkAreaUtils;
        if (!W || !core.isFn(W, "setWorkAreaInOutPoints")) return { skip: "no WorkAreaUtils.setWorkAreaInOutPoints on this build" };
        const area = constant("ExportArea", "WORK_AREA", tryGetSync(() => ppro.EncoderManager.EXPORT_AREA_WORK_AREA));
        if (area === undefined || area === null) return { skip: "no EXPORT_AREA_WORK_AREA on this build" };
        const types = ppro.Constants && ppro.Constants.ExportType;
        const type = types && types.IMMEDIATELY !== undefined ? types.IMMEDIATELY : ppro.EncoderManager.EXPORT_IMMEDIATELY;
        const workArea = async () => {
          const s = await freshSequence(env);
          return [secs(await tryGet(() => W.getWorkAreaInPoint(s))), secs(await tryGet(() => W.getWorkAreaOutPoint(s)))];
        };
        const old = await workArea();
        rec.undo("sequence work area", async () => {
          if (old[0] === null || old[1] === null) return false;
          await W.setWorkAreaInOutPoints(await freshSequence(env), tt(old[0]), tt(old[1]));
          const back = await workArea();
          return near(back[0], old[0], 0.02) && near(back[1], old[1], 0.02);
        });
        await W.setWorkAreaInOutPoints(await freshSequence(env), tt(range[0]), tt(range[1]));
        const set = await workArea();
        if (!near(set[0], range[0], 0.02) || !near(set[1], range[1], 0.02)) return { pass: false, detail: { why: "the work area did not take", want: range, got: set } };
        const tried = await tryAreaForms(env, type, area, "wa");
        if (tried.found) areaFound = true;
        if (tried.found) return { pass: true, detail: Object.assign({ area, inOut: set, workArea: true, tried: tried.tried }, tried.found) };
        return { pass: false, detail: { why: "every form threw or returned false", tried: tried.tried, inOut: set, workArea: true } };
      });
      // no form above rendered (live b72, 9 Dec 2026: every one "Illegal Parameter type"): a positional type oracle over
      // 6 positions with areaCandidates, plain calls (never inside the lock), each row's output path a new file in the
      // run's folder; a call that returns counts as long enough and the oracle goes deeper; it stops when a file
      // appears at the row's path. The in/out and the work area are still the two seconds above. Budget 3000 calls,
      // 120 s. A QUEUE_TO_AME list may make Media Encoder render later: into the run's folder all the same.
      if (areaFound) return;  // a form above rendered: no oracle (and no step)
      await rec.step("EncoderManager#exportSequenceWithArea (type oracle over 6 positions, files only in the run folder)", async () => {
        const enc = ppro.EncoderManager.getManager();
        need(enc, "exportSequenceWithArea", "EncoderManager");
        const out = String(env.params.outputPath);
        let rowN = 0;
        let current = null;
        const returns = [];
        const values = async () => {
          rowN += 1;
          let path = null;
          for (let j = 0; j < 20 && path === null; j++) {
            const p = formPath(out, `o${rowN}${j ? `_${j}` : ""}`);
            if ((await presetFileThere(p)) !== true) path = p;
          }
          current = path || formPath(out, `o${rowN}_x`);
          return areaCandidates(env, current);
        };
        const through = async (labels, r) => {
          const there = await presetFileThere(current);
          if (there === true || (there === null && r !== false)) return true;
          if (returns.length < 40) returns.push({ args: labels, returned: returnedView(r), fileThere: there });
          return false;
        };
        env.ctx.sideEffect();  // a list that gets through renders a file (in the run's folder)
        const o = await typeOracle(env, ppro.EncoderManager.getManager(), "exportSequenceWithArea", { dangerous: true, maxPos: 6,
          budget: 3000, deadline: Date.now() + 120000, values, through, extendOnReturn: true });
        const detail = { calls: o.calls, timeHit: o.timeHit, budgetHit: o.rows.some((r) => r.budgetHit), accepted: o.accepted,
          other: o.other, calledThrough: o.calledThrough, unavailable: o.unavailable, returnedWithoutFile: returns,
          interesting: o.rows.filter((r) => r.accepted.length || r.other.length).slice(0, 40) };
        if (!o.calledThrough) return { pass: false, detail: Object.assign({ why: "no argument list rendered a file" }, detail) };
        detail.path = current;
        detail.fileThere = await presetFileThere(current);
        return { pass: detail.fileThere !== false, detail };
      });
    },

    /* Opt-in (allowB72Writes): EffectPresets.createFile, the call behind a preset.save the bridge does not have yet.
     * Its argument list is unknown: b72_signatures' position-1 oracle got "Not Enough Parameters" for every type, so
     * the binding counts the arguments before it checks their types and the oracle learnt nothing. Here:
     * (1) the count: lists of 1-7 strings, each a path into a folder that does not exist (nothing can be written); the
     *     first length whose answer is not "Not Enough Parameters" is where the list is long enough;
     * (2) the plausible forms below (the Save Preset dialog has a name, a type - TIMING_MODE_SCALE / ANCHOR_TO_IN_POINT /
     *     ANCHOR_TO_OUT_POINT - and a description; the file is a .prfpset), those of that length first, with the
     *     scratch clip's Motion component (or its chain) and a new file in the run's own output folder (outputDir,
     *     pab_b72_preset_<stamp>_<n>.prfpset, never over an existing file); the first form that returns without
     *     throwing is the answer, and whether its file is there (uxp localFileSystem; the runner checks on disk too);
     * (3) when no form returned (live b72, 9 Dec: arity 3, every form "Illegal Parameter type"): the positional type
     *     oracle over the 3 positions with candidates of its own (presetCandidates: the timing-mode constants first at
     *     position 3, a path, numbers, a boolean, Component / [Component] / VideoComponentChain / TrackItem /
     *     [TrackItem], Project, Sequence, ClipProjectItem, [], null). The binding counts the arguments before it checks
     *     a type, so positions 1-2 accept everything and the oracle walks full 3-lists; each list is a plain call
     *     (never inside lockedAccess), its path a new file in outputDir (one per row, never over an existing file),
     *     and the first call that returns stops it (whether its file is there is reported; returned but no file is a
     *     fail). Budget 4400 calls, 60 s.
     * (4) the scratch clip's chain is the same afterwards. A file it writes stays in the output folder. */
    async b72_preset_file(env) {
      const { rec } = env;
      if (!env.params.allowB72Writes) return rec.step("EffectPresets.createFile (argument forms)", async () => ({ skip: B72_OPT_IN }));
      requireInputs(env.params, ["videoTrack", "atSeconds", "outputDir"], env.name);
      const EP = ppro.EffectPresets;
      const vIdx = env.params.videoTrack;
      const at = env.params.atSeconds;
      const chainNames = async () => {
        const it = await freshItem(env, "video", vIdx, at);
        const chain = it ? await tryGet(() => it.getComponentChain()) : null;
        return chain ? effects.chainMatchNames(chain) : null;
      };
      const namesBefore = await chainNames();
      let arity = null;
      let formReturned = false;
      await rec.step("EffectPresets.createFile (argument count: strings into a missing folder, every call errors)", async () => {
        need(EP, "createFile", "EffectPresets");
        const rows = [];
        let calledThrough = null;
        for (let n = 1; n <= 7 && arity === null && !calledThrough; n++) {
          const args = [];
          for (let k = 0; k < n; k++) args.push(missingFolderPath(env, `b72_count_${n}_${k}.prfpset`));
          try {
            let r = EP.createFile(...args);
            if (isThenable(r)) r = await r;
            calledThrough = { length: n, returned: returnedView(r) };
          } catch (e) {
            rows.push({ length: n, threw: errText(e) });
            if (!NOT_ENOUGH.test(errText(e))) arity = n;
          }
        }
        if (calledThrough) arity = calledThrough.length;
        return { pass: !calledThrough, detail: { arity, calledThrough, rows } };
      });
      // live b72 (9 Dec, b72_preset_file2): with null as the 3rd argument "createFile requires a nonempty
      // options.name.", with [] as the 2nd "createFile requires at least one component."; a string first was "Illegal
      // Parameter type". So createFile(<object>, components[], options{name, ...}): where the path goes is the question.
      await rec.step("EffectPresets.createFile (options object forms, a file in outputDir)", async () => {
        need(EP, "createFile", "EffectPresets");
        const it = await freshItem(env, "video", vIdx, at);
        const chain = it ? await tryGet(() => it.getComponentChain()) : null;
        if (!chain) return { pass: false, detail: { why: "the scratch clip or its chain could not be read" } };
        const n = tryGetSync(() => chain.getComponentCount(), 0) || 0;
        let motion = null;
        for (let i = 0; i < n && !motion; i++) {
          const c = tryGetSync(() => chain.getComponentAtIndex(i));
          if (c && (await tryGet(() => c.getMatchName())) === "AE.ADBE Motion") motion = c;
        }
        if (!motion && n) motion = tryGetSync(() => chain.getComponentAtIndex(0));
        if (!motion) return { pass: false, detail: { why: "the scratch clip has no component" } };
        const seq = await freshSequence(env);
        const pi = await tryGet(() => it.getProjectItem());
        const timing = tryGetSync(() => EP.TIMING_MODE_SCALE, 0);
        const name = `${LABEL} b72 preset ${env.stamp}`;
        const firsts = [["TrackItem", it], ["VideoComponentChain", chain], ["Project", env.project], ["Sequence", seq],
          ["ClipProjectItem", pi ? (tryGetSync(() => ppro.ClipProjectItem.cast(pi)) || pi) : null], ["Component", motion]];
        const opts = [
          ["{name, path, timingMode, description}", (p) => ({ name, path: p, timingMode: timing, description: "" })],
          ["{name, filePath, timingMode}", (p) => ({ name, filePath: p, timingMode: timing })],
          ["{name, presetPath, timingMode}", (p) => ({ name, presetPath: p, timingMode: timing })],
          ["{name, outputPath, timingMode}", (p) => ({ name, outputPath: p, timingMode: timing })],
          ["{name, file, timingMode}", (p) => ({ name, file: p, timingMode: timing })],
          ["{name, path, type}", (p) => ({ name, path: p, type: timing })],
          ["{name, path, kind}", (p) => ({ name, path: p, kind: timing })],
        ];
        // the coordinator's first guess (path first) and options first; then every first object x every options form
        const forms = [["(path, [Component], {name, timingMode, description})", (p) => [p, [motion], { name, timingMode: timing, description: "" }]],
          ["({name, path, timingMode}, [Component], TrackItem)", (p) => [{ name, path: p, timingMode: timing }, [motion], it]]];
        for (const [o, mk] of opts) {
          for (const [f, v] of firsts) if (v) forms.push([`(${f}, [Component], ${o})`, (p) => [v, [motion], mk(p)]]);
        }
        const dir = String(env.params.outputDir).replace(/[\\/]+$/, "");
        const sep = dir.indexOf("\\") >= 0 ? "\\" : "/";
        const tried = [];
        const errors = {};
        for (let i = 0; i < forms.length; i++) {
          let path = null;
          for (let k = 0; k < 20 && path === null; k++) {
            const p = `${dir}${sep}pab_b72_preset_${env.stamp}_f${i + 1}${k ? `_${k}` : ""}.prfpset`;
            if ((await presetFileThere(p)) !== true) path = p;
          }
          if (path === null) { tried.push({ form: forms[i][0], skipped: "no free file name" }); continue; }
          let returned;
          const t0 = Date.now();
          try {
            env.ctx.sideEffect();  // a form that gets through writes a file
            returned = EP.createFile(...forms[i][1](path));
            if (isThenable(returned)) returned = await returned;
          } catch (e) {
            const msg = errText(e);
            errors[msg] = (errors[msg] || 0) + 1;
            if (errors[msg] <= 3) tried.push({ form: forms[i][0], threw: msg });
            continue;
          }
          const there = await presetFileThere(path);
          const row = { form: forms[i][0], path, returned: returnedView(returned), ms: Date.now() - t0, fileThere: there };
          if (returned === false && there !== true) { tried.push(row); continue; }
          // stop at the first call that returned something else: it may have written a file (elsewhere if not here)
          formReturned = true;  // no more calls after one that returned (a file elsewhere must not get company)
          if (there === true) row.head = await presetFileHead(path, 160);
          return { pass: there === true, detail: Object.assign(row, { why: there === true ? undefined :
            "it returned but no file is at the path: it may have written elsewhere (look in the user's Effect Presets)",
            tried, errors, formsTotal: forms.length }) };
        }
        return { pass: false, detail: { why: "no form wrote a file", tried, errors, formsTotal: forms.length } };
      });
      await rec.step("EffectPresets.createFile (argument forms, a file in outputDir)", async () => {
        if (formReturned) return { skip: "an options-object form returned: no more calls" };
        need(EP, "createFile", "EffectPresets");
        const it = await freshItem(env, "video", vIdx, at);
        const chain = it ? await tryGet(() => it.getComponentChain()) : null;
        if (!chain) return { pass: false, detail: { why: "the scratch clip or its chain could not be read" } };
        const comps = [];
        const n = tryGetSync(() => chain.getComponentCount(), 0) || 0;
        for (let i = 0; i < n; i++) comps.push({ comp: chain.getComponentAtIndex(i), matchName: await tryGet(() => chain.getComponentAtIndex(i).getMatchName()) });
        const motion = (comps.find((c) => c.matchName === "AE.ADBE Motion") || comps[0] || {}).comp;
        if (!motion) return { pass: false, detail: { why: "the scratch clip has no component" } };
        const timing = tryGetSync(() => EP.TIMING_MODE_SCALE, 0);
        const name = `${LABEL} b72 preset`;
        const forms = [
          ["(path, [Component], timingMode)", (p) => [p, [motion], timing]],
          ["(path, [Component], name, timingMode, description)", (p) => [p, [motion], name, timing, ""]],
          ["(path, [Component], timingMode, name, description)", (p) => [p, [motion], timing, name, ""]],
          ["(path, name, [Component], timingMode)", (p) => [p, name, [motion], timing]],
          ["([Component], path, timingMode)", (p) => [[motion], p, timing]],
          ["(path, Component, timingMode)", (p) => [p, motion, timing]],
          ["(path, VideoComponentChain, timingMode)", (p) => [p, chain, timing]],
          ["(TrackItem, [Component], path, timingMode)", (p) => [it, [motion], p, timing]],
        ];
        const ordered = forms.filter((f) => arity !== null && f[1]("x").length === arity)
          .concat(forms.filter((f) => arity === null || f[1]("x").length !== arity));
        const dir = String(env.params.outputDir).replace(/[\\/]+$/, "");
        const sep = dir.indexOf("\\") >= 0 ? "\\" : "/";
        const tried = [];
        for (let i = 0; i < ordered.length; i++) {
          let path = null;
          for (let k = 0; k < 20 && path === null; k++) {
            const p = `${dir}${sep}pab_b72_preset_${env.stamp}_${i + 1}${k ? `_${k}` : ""}.prfpset`;
            if ((await presetFileThere(p)) !== true) path = p;
          }
          if (path === null) { tried.push({ form: ordered[i][0], skipped: "no free file name" }); continue; }
          let returned;
          try {
            env.ctx.sideEffect();  // a form that gets through writes a file
            returned = EP.createFile(...ordered[i][1](path));
            if (isThenable(returned)) returned = await returned;
          } catch (e) {
            tried.push({ form: ordered[i][0], threw: errText(e) });
            continue;
          }
          const there = await presetFileThere(path);
          formReturned = true;
          return { pass: returned !== false, detail: { form: ordered[i][0], path, returned: returnedView(returned),
                                                       fileThere: there, arity, timingMode: timing, tried } };
        }
        return { pass: false, detail: { why: "every form threw", arity, tried } };
      });
      await rec.step("EffectPresets.createFile (type oracle over 3 positions, files only in outputDir)", async () => {
        need(EP, "createFile", "EffectPresets");
        if (formReturned) return { skip: "a form above returned: no oracle needed" };
        const dir = String(env.params.outputDir).replace(/[\\/]+$/, "");
        const sep = dir.indexOf("\\") >= 0 ? "\\" : "/";
        let rowN = 0;
        let current = null;  // the path the row being tried carries
        const returns = [];  // calls that returned without writing the file
        const values = async (k) => {
          rowN += 1;
          let path = null;
          for (let j = 0; j < 20 && path === null; j++) {
            const p = `${dir}${sep}pab_b72_preset_${env.stamp}_o${rowN}${j ? `_${j}` : ""}.prfpset`;
            if ((await presetFileThere(p)) !== true) path = p;
          }
          const c = await presetCandidates(env, vIdx, at, path || `${dir}${sep}pab_b72_preset_${env.stamp}_o${rowN}_x.prfpset`, k);
          current = path;
          return c;
        };
        // a full list that returns is the answer only when its file is there (a plain false, as exportSequenceWithArea
        // gave for a wrong list, is not); where the panel cannot look (null), the first return is taken
        const through = async (labels, r) => {
          const there = current ? await presetFileThere(current) : null;
          if (there === true || (there === null && r !== false)) return true;
          if (returns.length < 20) returns.push({ args: labels, returned: returnedView(r), fileThere: there });
          return false;
        };
        env.ctx.sideEffect();  // a full list that gets through writes a file (in outputDir)
        const o = await typeOracle(env, EP, "createFile", { dangerous: true, maxPos: 3, budget: 4400,
          deadline: Date.now() + 60000, values, through });
        const full = o.rows.filter((r) => r.position === 3);
        const detail = { calls: o.calls, timeHit: o.timeHit, budgetHit: o.rows.some((r) => r.budgetHit),
          accepted: o.accepted, other: o.other, calledThrough: o.calledThrough, unavailable: o.unavailable,
          lists3: full.length, rejectedAll3: full.filter((r) => !r.accepted.length && !r.other.length).length,
          interesting: full.filter((r) => r.accepted.length || r.other.length).slice(0, 40),
          timingModes: timingModes(), returnedWithoutFile: returns };
        if (!o.calledThrough) return { pass: false, detail: Object.assign({ why: "no argument list returned" }, detail) };
        // the path the returning list carried: the row's being tried when the oracle stopped
        const path = current;
        const there = path ? await presetFileThere(path) : null;
        detail.path = path;
        detail.fileThere = there;
        if (there === false) detail.why = "it returned but no file is at the path: it may have written elsewhere";
        return { pass: there !== false, detail };
      });
      await rec.step("the scratch clip's chain is unchanged", async () => {
        const after = await chainNames();
        return { pass: JSON.stringify(after) === JSON.stringify(namesBefore), detail: { before: namesBefore, after } };
      });
    },

    /* Opt-in (allowB72Writes; fix-live-4): what a MOGRT's params really hold. Live b72 (9 Dec, uxp_live events):
     * mogrt.insert placed Premiere's Basic Title.mogrt and mogrt.text found no MogrtText (instanceof) among its params.
     * This lists ppro.MogrtText's / MogrtComment's static members, inserts mogrtPath at atSeconds on videoTrack (the
     * runner puts it past the scratch clip, where nothing moves) inside lockedAccess as the mogrt case does, dumps
     * every component and param (mogrtChainDump) right after the insert and again after MOGRT_DUMP_WAIT_MS (Premiere
     * adds a graphic's layers about a second after placing it), then removes the clip and any project item the
     * insert made (cleanups). Nothing is set on any param. */
    async b72_mogrt_dump(env) {
      const { rec, project } = env;
      if (!env.params.allowB72Writes) return rec.step("SequenceEditor#insertMogrtFromPath (b72_mogrt_dump)", async () => ({ skip: B72_OPT_IN }));
      requireInputs(env.params, ["mogrtPath", "videoTrack", "audioTrack", "atSeconds"], env.name);
      const vIdx = env.params.videoTrack;
      const aIdx = env.params.audioTrack;
      const at = env.params.atSeconds;
      const probeAt = at + 0.05;
      await rec.step("MogrtText / MogrtComment static members", async () => {
        const detail = {};
        for (const cls of MOGRT_CLASSES) {
          const C = ppro[cls];
          detail[cls] = { typeof: typeof C, statics: tryGetSync(() => Object.getOwnPropertyNames(C), null),
            proto: tryGetSync(() => Object.getOwnPropertyNames(C.prototype), null),
            helpers: MOGRT_STATICS.filter((n) => core.isFn(C, n)) };
        }
        return { pass: true, detail };
      });
      const before = (await rawItems(project)).map((e) => e.key);
      const added = async () => (await rawItems(project)).filter((e) => before.indexOf(e.key) < 0);
      rec.undo("project items the MOGRT insert made (b72_mogrt_dump)", async () => {
        for (const e of await added()) tx(env, "remove a MOGRT item (cleanup)", () => e.parent.createRemoveItemAction(e.item));
        return !(await added()).length;
      });
      let placedAt = 0;
      let returned = [];
      const ok = await rec.step("SequenceEditor#insertMogrtFromPath (b72_mogrt_dump)", async () => {
        await freshSequence(env);
        const editor = need(ppro.SequenceEditor.getEditor(env.sequence), "insertMogrtFromPath", "SequenceEditor");
        let r = null;
        rec.undo("the inserted MOGRT clip (b72_mogrt_dump)", async () => {
          const left = [];
          const v = await freshItem(env, "video", vIdx, probeAt);
          if (v) left.push(v);
          const a = returned.length > 1 ? await freshItem(env, "audio", aIdx, probeAt) : null;
          if (a) left.push(a);
          if (left.length) removeTrackItems(env, left, "remove MOGRT (b72_mogrt_dump)");
          return !(await freshItem(env, "video", vIdx, probeAt));
        });
        env.project.lockedAccess(() => {
          r = editor.insertMogrtFromPath(env.params.mogrtPath, tt(at), vIdx, aIdx);
        });
        env.ctx.sideEffect();
        if (isThenable(r)) r = await r;
        placedAt = Date.now();
        returned = Array.isArray(r) ? r : [];
        const it = await freshItem(env, "video", vIdx, probeAt);
        const d = it ? await timeline.describeItem(it) : null;
        return { pass: !!it, detail: { returned: returned.length, clip: d && { name: d.name, start: d.start, end: d.end } } };
      });
      if (!ok) return;
      const dump = async (label) => rec.step(label, async () => {
        const it = await freshItem(env, "video", vIdx, probeAt);
        if (!it) return { pass: false, detail: "the clip is gone" };
        const d = await mogrtChainDump(it);
        return { pass: d.components.length > 0, detail: Object.assign({ msAfterInsert: Date.now() - placedAt }, d) };
      });
      await dump("dump right after the insert");
      await core.sleep(MOGRT_DUMP_WAIT_MS);
      await dump(`dump after ${MOGRT_DUMP_WAIT_MS} ms`);
    },

    /* Dev-only switches for this panel session (main.js state.devFlags; gone when the panel reloads). riskySelection
     * turns on apply_ops' selection.set / selection.remove / selection.clear (ops_clips.js: off since they crashed
     * Premiere 27.1 b72); tests/live/uxp_live.py --risky sets it around its selection case and clears it after. */
    async dev_flags(env) {
      await env.rec.step("state.devFlags", async () => {
        const state = deps.state;
        if (!state || typeof state !== "object") return { pass: false, detail: "no panel state" };
        const was = Object.assign({}, state.devFlags || {});
        state.devFlags = Object.assign({}, state.devFlags || {}, { riskySelection: env.params.riskySelection === true });
        return { detail: { was, now: Object.assign({}, state.devFlags) } };
      });
    },

    /* The runner's own test bin (binName starting with PAB_API_, top level) and the media it imported: removed. */
    async cleanup_bin(env) {
      requireInputs(env.params, ["binName"], env.name);
      if (String(env.params.binName).indexOf(`${LABEL}_`) !== 0) {
        throw new BridgeError("BAD_PARAMS", `cleanup_bin only removes bins named ${LABEL}_*, not "${env.params.binName}".`);
      }
      const root = await env.project.getRootItem();
      const bin = await findBin(root, env.params.binName);
      if (!bin) throw new BridgeError("NOT_FOUND", `No top-level bin "${env.params.binName}".`);
      await env.rec.step("FolderItem#createRemoveItemAction (the runner's bin)", async () => {
        need(root, "createRemoveItemAction", "FolderItem");
        const inside = ((await tryGet(() => bin.getItems(), [])) || []).map((it) => it.name);
        tx(env, `remove bin ${env.params.binName}`, () => root.createRemoveItemAction(bin));
        return { pass: !(await findBin(root, env.params.binName)), detail: { items: inside } };
      });
    },
  };

  const handlers = {
    /* params: { case, videoTrack?, audioTrack?, atSeconds?, itemName?, binPath?, copyPath?, outputDir?,
     *           displayName?, paramIndex?, value?, mogrtPath?, keepMogrt?, allowTrackAdd?, binName?, allowProject?,
     *           lutId?, lutName?, lutPath?, allowB72Writes?, allowB72Risky?, selectionStep?, riskySelection?,
     *           allowExport?, outputPath?, presetPath? }
     * allowProject: the exact name of one non-PAB_TEST project the user agreed to test in. */
    async api_smoke(params, ctx) {
      const { project, sequence } = await core.requireSequence(ctx);
      const projectName = String(tryGetSync(() => project.name, ""));
      if (projectName.indexOf(PREFIX) !== 0 && !(params.allowProject && params.allowProject === projectName)) {
        throw new BridgeError("PRECONDITION_FAILED", `api_smoke runs only in a ${PREFIX}* project (or the one named by ` +
          `allowProject); the open project is "${projectName}".`);
      }
      const rec = recorder();
      const d = new Date();
      const pad = (n) => (n < 10 ? "0" : "") + n;
      const stamp = `${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
      const env = { name: params.case, params, ctx, project, sequence, rec, stamp, sequenceGuid: core.readGuid(sequence) };
      try {
        await CASES[params.case](env);
      } catch (e) {
        if (e instanceof BridgeError && e.code === "BAD_PARAMS" && !ctx.sideEffects) throw e;
        if (e instanceof BridgeError && (e.code === "NOT_FOUND" || e.code === "AMBIGUOUS") && !ctx.sideEffects) throw e;
        rec.steps.push({ api: "case", status: "error", detail: core.errorMessage(e), ms: 0 });
      } finally {
        await rec.runCleanups();
      }
      const summary = { pass: 0, fail: 0, absent: 0, error: 0, skipped: 0 };
      for (const s of rec.steps) summary[s.status] = (summary[s.status] || 0) + 1;
      return { case: params.case, project: projectName, steps: rec.steps, summary, leftovers: rec.leftovers };
    },
  };
  // The case names for tests; not enumerable, so main.js does not take it for a handler.
  Object.defineProperty(handlers, "CASES", { value: Object.keys(CASES), enumerable: false });
  return handlers;
};
