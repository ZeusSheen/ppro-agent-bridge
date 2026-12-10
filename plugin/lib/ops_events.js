/* ops_events.js: the events and transcript reads and ops of the whitelisted generic layer (see handlers_ops.js and
 * ../../DEV_NOTES_0.8.md).
 *
 * Op (direct: after the request's transaction, not an undo step): events.watch - the bridge is request / response, so
 * events are pulled: listeners go on before the request's transaction (prepare()), run() waits until `seconds` have
 * passed since then and takes every listener off again (finally), and the read-back lists what arrived. Other ops of
 * the same request (marker.add, track.set_locked, ...) commit in between, so their events are seen: requests run one at
 * a time (plugin/main.js queue), and a change sent in a second request would wait behind the watch. triggerTest flips
 * the mute of the top video track and back during the watch (Track#setMute: a direct call, no transaction).
 * Reads: transcript.languages (Transcript.querySupportedLanguages, isLanguagePackAvailable), transcript.status
 * (Transcript.hasTranscript, exportToJSON, and with parse importFromJSON: no Action, nothing attached).
 * Evidence: pending live (tests/live/cases/events.py).
 *
 * What is known (Premiere 27.1 build 72, probe_api 9 Dec 2026; Adobe's typings 27.1.0-beta.23; forum notes in
 * ../../RESEARCH_forum_docs_20261209.md):
 *  - EventManager.addEventListener(target, eventName, handler) / removeEventListener (Project, Sequence, VideoTrack,
 *    AudioTrack, EncoderManager), addGlobalEventListener(eventName, handler) / removeGlobalEventListener; the event
 *    names are the strings of Constants.ProjectEvent ("ProjectEvent.Dirty", ...), SequenceEvent, VideoTrackEvent /
 *    AudioTrackEvent ("TrackLockChangedEvent", ...), EncoderEvent ("RenderCompleteEvent", ...), WorkspaceEvent,
 *    SnapEvent, OperationCompleteEvent, read at run time (class statics such as ProjectEvent.EVENT_DIRTY where a build
 *    lacks Constants).
 *  - Forum: a global SequenceEvent.CLOSED listener does not fire (attach to the sequence object, done here);
 *    ProjectEvent.PROJECT_ITEM_SELECTION_CHANGED crashed Premiere on a Shift+click (thread 11510): never listened to.
 *  - VideoTrack / AudioTrack / EncoderManager#subscribeToEvent: in b72, not in the typings, arity 0; what it takes is
 *    NOT measured. With subscribe: true it is called as subscribeToEvent(eventName) before the listener goes on, and
 *    each call's result or error is reported; it is never called otherwise.
 *  - An event object's fields are not documented beyond a few (ProjectEvent id / name / path, WorkspaceEvent
 *    workspaceName, OperationCompleteEvent state): the read-back copies the primitive values of a fixed list of
 *    fields and of the object's own keys at once, so nothing holds a Premiere object after the request.
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const timeline = deps.timeline;
  const projectLib = deps.projectLib;
  const BridgeError = core.BridgeError;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;
  const bad = shared.bad;

  const TARGETS = ["project", "sequence", "tracks", "encoder", "workspace", "snap"];
  const DEFAULT_TARGETS = ["project", "sequence", "tracks", "encoder", "workspace"];
  const MAX_EVENTS = 200;      // events kept per watch (render progress can flood); the rest are counted as dropped
  const MAX_TRACKS = 32;       // tracks listened to (video first)
  const MAX_ERRORS = 10;       // errors listed per kind
  const SAFETY_MS = 15000;     // listeners still on this long after the watch should have ended come off anyway
  const TRIGGER_MS = 500;      // triggerTest flips the mute this long after the watch started (at most a quarter of it)
  const TRIGGER_HOLD_MS = 200; // and puts it back after this long
  const FIELDS = ["type", "name", "id", "path", "workspaceName", "state", "progress", "error", "message", "jobID",
    "outputPath", "trackIndex", "isDirty", "dirty", "eventName"];
  const MAX_TEXT = 200;

  // target -> [{group (Constants.<group>), keys: {KEY: [class, static] (the fallback where a build lacks Constants)}}]
  const NAMES = {
    project: [
      { group: "ProjectEvent", keys: { OPENED: ["ProjectEvent", "EVENT_OPENED"], CLOSED: ["ProjectClosedEvent", "EVENT_CLOSED"],
        DIRTY: ["ProjectEvent", "EVENT_DIRTY"], ACTIVATED: ["ProjectEvent", "EVENT_ACTIVATED"] } },
      { group: "OperationCompleteEvent", keys: {
        IMPORT_MEDIA_COMPLETE: ["OperationCompleteEvent", "EVENT_IMPORT_MEDIA_COMPLETE"],
        EXPORT_MEDIA_COMPLETE: ["OperationCompleteEvent", "EVENT_EXPORT_MEDIA_COMPLETE"],
        EFFECT_DROP_COMPLETE: ["OperationCompleteEvent", "EVENT_EFFECT_DROP_COMPLETE"],
        CLIP_EXTEND_REACHED: ["OperationCompleteEvent", "EVENT_CLIP_EXTEND_REACHED"],
        GENERATIVE_EXTEND_COMPLETE: ["OperationCompleteEvent", "EVENT_GENERATIVE_EXTEND_COMPLETE"] } },
    ],
    sequence: [
      { group: "SequenceEvent", keys: { ACTIVATED: ["SequenceEvent", "SEQUENCE_ACTIVATED"], CLOSED: ["SequenceEvent", "SEQUENCE_CLOSED"],
        SELECTION_CHANGED: ["SequenceEvent", "SEQUENCE_CLIP_SELECTION_CHANGED"] } },
    ],
    video: [
      { group: "VideoTrackEvent", keys: { TRACK_CHANGED: ["VideoTrack", "EVENT_TRACK_CHANGED"],
        INFO_CHANGED: ["VideoTrack", "EVENT_TRACK_INFO_CHANGED"], LOCK_CHANGED: ["VideoTrack", "EVENT_TRACK_LOCK_CHANGED"] } },
    ],
    audio: [
      { group: "AudioTrackEvent", keys: { TRACK_CHANGED: ["AudioTrack", "EVENT_TRACK_CHANGED"],
        INFO_CHANGED: ["AudioTrack", "EVENT_TRACK_INFO_CHANGED"], LOCK_CHANGED: ["AudioTrack", "EVENT_TRACK_LOCK_CHANGED"] } },
    ],
    encoder: [
      { group: "EncoderEvent", keys: { RENDER_COMPLETE: ["EncoderManager", "EVENT_RENDER_COMPLETE"],
        RENDER_ERROR: ["EncoderManager", "EVENT_RENDER_ERROR"], RENDER_CANCEL: ["EncoderManager", "EVENT_RENDER_CANCEL"],
        RENDER_QUEUE: ["EncoderManager", "EVENT_RENDER_QUEUE"], RENDER_PROGRESS: ["EncoderManager", "EVENT_RENDER_PROGRESS"] } },
    ],
    workspace: [
      { group: "WorkspaceEvent", keys: { CHANGED: ["WorkspaceEvent", "EVENT_WORKSPACE_CHANGED"] } },
    ],
    snap: [
      { group: "SnapEvent", keys: { KEYFRAME: ["SnapEvent", "EVENT_SNAP_TO_KEYFRAME"],
        RAZOR_PLAYHEAD: ["SnapEvent", "EVENT_SNAP_RAZOR_TO_PLAYHEAD"], RAZOR_MARKER: ["SnapEvent", "EVENT_SNAP_RAZOR_TO_MARKER"],
        TRACKITEM: ["SnapEvent", "EVENT_SNAP_TO_TRACKITEM"], GUIDES: ["SnapEvent", "EVENT_SNAP_TO_GUIDES"],
        PLAYHEAD_TRACKITEM: ["SnapEvent", "EVENT_SNAP_PLAYHEAD_TO_TRACKITEM_EDGE"],
        PLAYHEAD_MARKER: ["SnapEvent", "EVENT_SNAP_PLAYHEAD_TO_MARKER"] } },
    ],
  };

  const isText = (v) => typeof v === "string" && v !== "";

  /* The event names of one kind: [{key ("ProjectEvent.DIRTY"), name (the string Premiere fires)}], each name once. */
  function namesOf(kind) {
    const out = [];
    for (const g of NAMES[kind]) {
      for (const key of Object.keys(g.keys)) {
        const [cls, stat] = g.keys[key];
        let name = tryGetSync(() => ppro.Constants[g.group][key]);
        if (!isText(name)) name = tryGetSync(() => ppro[cls][stat]);
        if (isText(name) && !out.some((x) => x.name === name)) out.push({ key: `${g.group}.${key}`, name });
      }
    }
    return out;
  }

  /* A primitive copy of an event: the fixed FIELDS, then the object's own keys (at most 12 values in all). */
  function eventFields(evt) {
    const out = {};
    if (!evt || (typeof evt !== "object" && typeof evt !== "function")) {
      if (evt !== undefined && evt !== null) out.value = typeof evt === "string" ? evt.slice(0, MAX_TEXT) : evt;
      return out;
    }
    const keep = (k) => {
      if (Object.keys(out).length >= 12 || Object.prototype.hasOwnProperty.call(out, k)) return;
      const v = tryGetSync(() => evt[k]);
      if (typeof v === "string") out[k] = v.slice(0, MAX_TEXT);
      else if (typeof v === "number" || typeof v === "boolean") out[k] = v;
    };
    for (const k of FIELDS) keep(k);
    for (const k of tryGetSync(() => Object.keys(evt), []) || []) keep(k);
    return out;
  }

  /* The project item a ref names (a clip; "Bin/Sub/name" or a unique name): ops_export.js's findItem. */
  async function findItem(project, ref) {
    shared.requireName(ref, "item");
    const path = shared.trimPath(ref);
    if (!path) throw bad("item: the root bin is not an item");
    const all = await projectLib.walkTree(project);
    let hits = all.filter((e) => e.path === path);
    if (!hits.length && path.indexOf("/") < 0) hits = all.filter((e) => e.name === path);
    if (!hits.length) throw new BridgeError("NOT_FOUND", `No project item or bin "${path}" in the project (query bins lists them).`);
    if (hits.length > 1) {
      throw new BridgeError("AMBIGUOUS", `${hits.length} project items are "${path}" (` +
        hits.map((h) => `${h.kind} ${h.path}`).join(", ") + "): name one by its full path (rename one first if they share it).");
    }
    if (hits[0].kind !== "clip") throw bad(`item: "${hits[0].path}" is a bin`);
    return hits[0];
  }

  /* ---------- events.watch ---------- */

  /* What the watch listens to, resolved in plan(): [{target (label), kind, object (null: global), names}]. */
  async function watchPlan(env, op, seq) {
    const out = [];
    const want = op.targets && op.targets.length ? op.targets : DEFAULT_TARGETS;
    for (const t of want) {
      if (TARGETS.indexOf(t) < 0) throw bad(`targets: "${t}" is not one of ${TARGETS.join(", ")}`);
    }
    const EM = ppro.EventManager;
    if (!EM || !core.isFn(EM, "addEventListener") || !core.isFn(EM, "removeEventListener")) {
      throw new BridgeError("UNSUPPORTED", "EventManager.addEventListener is not available on this Premiere build.");
    }
    for (const t of TARGETS.filter((x) => want.indexOf(x) >= 0)) {
      if (t === "project") out.push({ target: "project", kind: "project", object: env.project, names: namesOf("project") });
      if (t === "sequence") out.push({ target: "sequence", kind: "sequence", object: seq, names: namesOf("sequence") });
      if (t === "tracks") {
        for (const kind of ["video", "audio"]) {
          const n = await timeline.trackCount(seq, kind);
          for (let i = 0; i < n; i++) {
            if (out.filter((x) => x.kind === "video" || x.kind === "audio").length >= MAX_TRACKS) break;
            out.push({ target: timeline.trackLabel(kind, i), kind, index: i, object: null, names: namesOf(kind) });
          }
        }
      }
      if (t === "encoder") {
        const E = ppro.EncoderManager;
        const enc = E && core.isFn(E, "getManager") ? await tryGet(() => E.getManager()) : null;
        if (!enc) throw new BridgeError("UNSUPPORTED", "EncoderManager.getManager is not available on this Premiere build.");
        out.push({ target: "encoder", kind: "encoder", object: enc, names: namesOf("encoder") });
      }
      if (t === "workspace" || t === "snap") {
        if (!core.isFn(EM, "addGlobalEventListener") || !core.isFn(EM, "removeGlobalEventListener")) {
          throw new BridgeError("UNSUPPORTED", `EventManager.addGlobalEventListener is not available on this Premiere build (${t}).`);
        }
        out.push({ target: t, kind: t, object: null, global: true, names: namesOf(t) });
      }
    }
    const empty = out.filter((x) => !x.names.length).map((x) => x.target);
    if (empty.length) {
      throw new BridgeError("UNSUPPORTED", `This Premiere build names no events for ${empty.join(", ")} (Constants and the ` +
        "event classes give none). Nothing was changed.");
    }
    return out;
  }

  /* One watch: listeners on, events collected, listeners off (idempotent; a safety timer also takes them off). */
  function makeWatch(plan, op, project) {
    const w = {
      started: null, ended: null, listeners: [], events: [], dropped: 0, counts: {},
      addFailed: [], removeFailed: [], removed: 0, refetched: 0, late: 0, subscribe: { calls: 0, ok: 0, errors: [] },
      off: false, timer: null,
    };
    const EM = ppro.EventManager;
    w.on = async () => {
      w.started = Date.now();
      for (const t of plan) {
        let object = t.object;
        if (t.kind === "video" || t.kind === "audio") {
          const seq = await tryGet(() => project.getActiveSequence());
          object = seq ? await tryGet(() => timeline.getTrack(seq, t.kind, t.index)) : null;
          if (!object) {
            if (w.addFailed.length < MAX_ERRORS) w.addFailed.push({ target: t.target, error: "the track could not be read" });
            continue;
          }
        }
        for (const n of t.names) {
          if (op.subscribe === true && object && core.isFn(object, "subscribeToEvent")) {
            w.subscribe.calls += 1;
            try {
              const r = await object.subscribeToEvent(n.name);
              w.subscribe.ok += 1;
              if (w.subscribe.returned === undefined) w.subscribe.returned = ["boolean", "number", "string"].indexOf(typeof r) >= 0 ? r : (r === undefined ? null : typeof r);
            } catch (e) {
              if (w.subscribe.errors.length < MAX_ERRORS) w.subscribe.errors.push({ target: t.target, event: n.name, error: core.errorMessage(e) });
            }
          }
          const fn = (evt) => {
            if (w.off) { w.late += 1; return; }
            const at = Date.now();
            w.counts[n.name] = (w.counts[n.name] || 0) + 1;
            if (w.events.length >= MAX_EVENTS) { w.dropped += 1; return; }
            w.events.push({ t: (at - w.started) / 1000, target: t.target, event: n.name, key: n.key,
              fields: eventFields(evt) });
          };
          try {
            if (t.global) EM.addGlobalEventListener(n.name, fn);
            else EM.addEventListener(object, n.name, fn);
            w.listeners.push({ target: t.target, kind: t.kind, index: t.index, global: !!t.global, object, name: n.name, fn });
          } catch (e) {
            if (w.addFailed.length < MAX_ERRORS) w.addFailed.push({ target: t.target, event: n.name, error: core.errorMessage(e) });
          }
        }
      }
      w.timer = setTimeout(() => w.offNow(), op.seconds * 1000 + SAFETY_MS);
    };
    const remove = (l, obj) => {
      if (l.global) EM.removeGlobalEventListener(l.name, l.fn);
      else EM.removeEventListener(obj, l.name, l.fn);
    };
    /* The listener's target fetched again: a track or sequence object from before the request's transaction is no
       longer valid after it (live 27.1 betas), so those are removed through a fresh one first. */
    const STALE_KINDS = ["video", "audio", "sequence"];
    async function refetch(l) {
      if (l.kind === "video" || l.kind === "audio") return timeline.getTrack(await project.getActiveSequence(), l.kind, l.index);
      if (l.kind === "sequence") return project.getActiveSequence();
      if (l.kind === "encoder") return ppro.EncoderManager.getManager();
      if (l.kind === "project") return ppro.Project.getActiveProject();
      return null;
    }
    /* run()'s finally: every listener off, through a fresh target where the old one may be stale, the stored one
       otherwise (each falls back to the other once). */
    w.offAll = async () => {
      if (w.off) return;
      w.off = true;
      w.ended = Date.now();
      if (w.timer) clearTimeout(w.timer);
      for (const l of w.listeners) {
        let done = false;
        let error = null;
        if (l.global) {
          try { remove(l, null); done = true; } catch (e) { error = core.errorMessage(e); }
        } else {
          const fresh = await tryGet(() => refetch(l));
          const order = STALE_KINDS.indexOf(l.kind) >= 0 ? [fresh, l.object] : [l.object, fresh];
          for (const obj of order.filter((o, i, a) => o && a.indexOf(o) === i)) {
            try {
              remove(l, obj);
              done = true;
              if (obj !== l.object) w.refetched += 1;
              break;
            } catch (e) {
              error = core.errorMessage(e);
            }
          }
          if (!done && !error) error = "the target could not be read again";
        }
        if (done) w.removed += 1;
        else w.removeFailed.push({ target: l.target, event: l.name, error });
        l.object = null;
      }
    };
    /* The safety timer: the request failed before run(), so this is the stored objects or nothing. */
    w.offNow = () => {
      if (w.off) return;
      w.off = true;
      w.ended = Date.now();
      for (const l of w.listeners) {
        try {
          remove(l, l.object);
          w.removed += 1;
        } catch (e) {
          w.removeFailed.push({ target: l.target, event: l.name, error: core.errorMessage(e) });
        }
        l.object = null;
      }
    };
    return w;
  }

  /* triggerTest: the top video track's mute flipped and put back (Track#setMute, isMuted; refetched each time). */
  async function trigger(project) {
    const seq = await tryGet(() => project.getActiveSequence());
    const n = seq ? await timeline.trackCount(seq, "video") : 0;
    if (!n) return { track: null, error: "no video track" };
    const label = timeline.trackLabel("video", n - 1);
    const track = async () => timeline.getTrack(await project.getActiveSequence(), "video", n - 1);
    const out = { track: label, muted: null, flipped: null, restored: false };
    try {
      out.muted = !!(await (await track()).isMuted());
      await (await track()).setMute(!out.muted);
      await core.sleep(TRIGGER_HOLD_MS);
      out.flipped = !!(await (await track()).isMuted()) === !out.muted;
    } catch (e) {
      out.error = core.errorMessage(e);
    } finally {
      try {
        if (out.muted !== null) await (await track()).setMute(out.muted);
        out.restored = out.muted !== null && !!(await (await track()).isMuted()) === out.muted;
      } catch (e) {
        out.restoreError = core.errorMessage(e);
      }
    }
    return out;
  }

  const OPS = {
    "events.watch": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        if (!(op.seconds >= 1 && op.seconds <= 30)) throw bad(`seconds ${op.seconds} must be from 1 to 30`);
        const want = op.targets && op.targets.length ? op.targets : DEFAULT_TARGETS;
        let seq = env.sequence;
        if (want.indexOf("sequence") >= 0 || want.indexOf("tracks") >= 0 || op.triggerTest === true) {
          if (!seq) seq = await tryGet(() => env.project.getActiveSequence());
          if (!seq) throw new BridgeError("NO_SEQUENCE", "events.watch: targets sequence / tracks and triggerTest need an active sequence.");
        }
        const plan = await watchPlan(env, op, seq);
        let w = null;
        let trig = null;
        const view = () => plan.map((t) => ({ target: t.target, events: t.names.map((n) => n.name) }));
        return {
          target: { targets: plan.map((t) => t.target), seconds: op.seconds },
          keys: [["events", "watch"]],
          before: {}, after: { seconds: op.seconds, triggerTest: op.triggerTest === true, subscribe: op.subscribe === true, listening: view() },
          async prepare() {
            w = makeWatch(plan, op, env.project);
            try { await w.on(); } catch (e) { await w.offAll(); throw e; }
          },
          async run() {
            try {
              if (op.triggerTest === true) {
                await core.sleep(Math.min(TRIGGER_MS, (op.seconds * 1000) / 4));
                trig = await trigger(env.project);
              }
              const left = w.started + op.seconds * 1000 - Date.now();
              if (left > 0) await core.sleep(left);
            } finally {
              await w.offAll();
            }
          },
          async readBack() {
            if (!w) return { readBack: { error: "the watch did not start" }, verified: false };
            const added = w.listeners.length;
            const rb = {
              seconds: w.ended && w.started ? (w.ended - w.started) / 1000 : null,
              listeners: { added, failed: w.addFailed.length, removed: w.removed, removeFailed: w.removeFailed.length,
                refetched: w.refetched },
              count: w.events.length + w.dropped, dropped: w.dropped, eventNames: Object.assign({}, w.counts),
              events: w.events.slice(),
            };
            if (w.addFailed.length) rb.addErrors = w.addFailed.slice(0, MAX_ERRORS);
            if (w.removeFailed.length) rb.removeErrors = w.removeFailed.slice(0, MAX_ERRORS);
            if (op.subscribe === true) rb.subscribe = Object.assign({}, w.subscribe);
            if (op.triggerTest === true) rb.trigger = trig;
            const ok = w.off && added > 0 && w.removed === added && !w.removeFailed.length &&
              (op.triggerTest !== true || (!!trig && trig.restored === true));
            return { readBack: rb, verified: ok };
          },
        };
      },
    },
  };

  /* ---------- reads ---------- */

  function transcriptApi(fn) {
    const T = ppro.Transcript;
    if (!T || !core.isFn(T, fn)) throw new BridgeError("UNSUPPORTED", `Transcript.${fn} is not available on this Premiere build.`);
    return T;
  }

  const textOrNull = (v) => (typeof v === "string" ? v : null);
  const SEGMENTS_WAIT_MS = 2000;  // TextSegments.importFromJSON(json, cb): how long to wait for cb (handlers_transcript's)

  /* fix-live-5: the TextSegments class's own forms on the exported JSON (no Action, nothing attached):
     TextSegments.importFromJSON(json, callback) (Adobe's typings: the callback gets the TextSegments) and
     TextSegments.exportToJSON(textSegments) (in b72, NOT in the typings: the argument is a guess) on what the callback
     gave (else Transcript.importFromJSON's). -> {callback {status, isObject}, export {status, form, words, jsonBytes}} */
  async function textSegmentsForms(json, fallback) {
    const TS = ppro.TextSegments;
    const out = { callback: { status: "absent" }, export: { status: "absent" } };
    let segs = null;
    if (TS && core.isFn(TS, "importFromJSON")) {
      try {
        segs = await new Promise((resolve, reject) => {
          let done = false;
          const timer = setTimeout(() => { if (!done) { done = true; resolve(undefined); } }, SEGMENTS_WAIT_MS);
          try {
            const ret = TS.importFromJSON(json, (result) => { if (!done) { done = true; clearTimeout(timer); resolve(result); } });
            out.callback.returned = typeof ret === "boolean" ? ret : ret === undefined ? null : typeof ret;
          } catch (e) { done = true; clearTimeout(timer); reject(e); }
        });
        out.callback = Object.assign(out.callback, segs === undefined
          ? { status: "no callback", isObject: null } : { status: "ok", isObject: !!segs && typeof segs === "object" });
      } catch (e) {
        out.callback = { status: "threw", error: core.errorMessage(e) };
      }
    }
    const source = segs && typeof segs === "object" ? segs : fallback;
    if (TS && core.isFn(TS, "exportToJSON") && source) {
      try {
        const back = await TS.exportToJSON(source);
        const text = typeof back === "string" ? back : null;
        let words = null;
        if (text) { try { words = core.countWords(JSON.parse(text)); } catch (e) { words = null; } }
        out.export = { status: text ? "ok" : "no text", form: "TextSegments.exportToJSON(textSegments)", words,
          jsonBytes: text ? text.length : null, from: source === segs ? "callback" : "Transcript.importFromJSON" };
      } catch (e) {
        out.export = { status: "threw", form: "TextSegments.exportToJSON(textSegments)", error: core.errorMessage(e) };
      }
    }
    return out;
  }

  const QUERIES = {
    "transcript.languages": async (p, ctx) => {
      await core.checkGuard(ctx);
      const T = transcriptApi("querySupportedLanguages");
      const list = await T.querySupportedLanguages();
      const packs = core.isFn(T, "isLanguagePackAvailable");
      const entries = [];
      for (const e of Array.from(list || [])) {
        const obj = e && typeof e === "object";
        const code = obj ? textOrNull(tryGetSync(() => e.languageCode)) : textOrNull(e);
        let pack = null;
        if (packs && code) {
          const v = await tryGet(() => T.isLanguagePackAvailable(code));
          pack = typeof v === "boolean" ? v : null;
        }
        entries.push({ languageCode: code, locale: obj ? textOrNull(tryGetSync(() => e.locale)) : null,
          displayString: obj ? textOrNull(tryGetSync(() => e.displayString)) : null, packAvailable: pack });
      }
      return { what: "transcript.languages", count: entries.length, entries };
    },

    "transcript.status": async (p, ctx) => {
      const project = await core.requireProject(ctx);
      const T = transcriptApi("hasTranscript");
      const hit = await findItem(project, p.item);
      const has = await T.hasTranscript(hit.clip);
      const entry = { item: hit.path, hasTranscript: typeof has === "boolean" ? has : null, words: null, segments: null,
        language: null, jsonBytes: null, speechToTextRunning: false };
      const job = projectLib.jobs && core.isFn(projectLib.jobs, "runningFor")
        ? projectLib.jobs.runningFor(await projectLib.clipKey(hit)) : null;
      entry.speechToTextRunning = !!job;
      let json = null;
      if (has === true && core.isFn(T, "exportToJSON")) {
        try { json = await T.exportToJSON(hit.clip); } catch (e) { entry.exportError = core.errorMessage(e); }
        if (json !== null && json !== undefined && json !== "") {
          json = String(json);
          entry.jsonBytes = json.length;
          let doc = null;
          try { doc = JSON.parse(json); } catch (e) { entry.exportError = `exportToJSON gave text that is not JSON: ${core.errorMessage(e)}`; }
          if (doc) {
            entry.words = core.countWords(doc);
            entry.segments = Array.isArray(doc.segments) ? doc.segments.length : 0;
            entry.language = textOrNull(doc.language);
          }
        }
      }
      if (p.parse === true) {
        entry.parsed = null;
        let segs = null;
        if (json && core.isFn(T, "importFromJSON")) {
          try {
            segs = T.importFromJSON(json);
            entry.parsed = !!segs && typeof segs === "object";
          } catch (e) {
            entry.parsed = false;
            entry.parseError = core.errorMessage(e);
          }
        }
        // TextSegments.importFromJSON(json, callback) crashed Premiere 27.1 b72 twice (10 Dec 2026, the second time in
        // this read on a release panel): only a dev build tries the TextSegments forms
        if (json && deps.build && deps.build.dev === true) entry.textSegments = await textSegmentsForms(json, segs);
        else if (json) {
          entry.textSegments = { status: "off in a release panel: TextSegments.importFromJSON(json, callback) crashed " +
            "Premiere 27.1 b72" };
        }
      }
      return { what: "transcript.status", count: 1, entries: [entry] };
    },
  };

  return { ops: OPS, queries: QUERIES };
};
