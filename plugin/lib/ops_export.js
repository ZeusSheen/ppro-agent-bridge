/* ops_export.js: the export and app-level reads and ops of the whitelisted generic layer (see handlers_ops.js and
 * ../../DEV_NOTES_0.8.md).
 *
 * Reads (read only): export.extension (EncoderManager.getExportFileExtension), app.info (Utils.isAEInstalled,
 * EncoderManager#isAMEInstalled, WorkspacesManager getWorkspaceIDs; the current workspace has no getter on 27.1 b72),
 * app.preference (AppPreference.getValue), time.convert (FrameRate.createWithValue, TickTime.timecodeToTime /
 * timeToTimecode / alignToFrame / alignToNearestFrame / createWithFrameAndFrameRate / multiply / divide / subtract /
 * createWithTicks / add, Guid.fromString + Guid#toString: one row each, so a live run gives each its own evidence).
 * Direct ops (Premiere has no Action for any of them: they run after the transaction, are not undo steps and the
 * reply lists them under notUndoable): export.encode_file, export.encode_item, export.batch_start,
 * export.launch_encoder (Adobe Media Encoder), export.set_xmp, export.sequence_area (an in-app render as an export
 * job, like export_sequence {wait: false}), workspace.load, app.set_preference, mediacache.purge (removes),
 * source.open, source.play, source.set_position, source.close (the Source Monitor).
 * Evidence: pending live (tests/live/cases/export.py).
 *
 * Measured live on 27.1 b72 (api_smoke, 9 Dec 2026): SourceMonitor.openProjectItem threw for the ClipProjectItem cast
 * and opened the raw ProjectItem (getProjectItem showed it after about 1 s), setPosition(TickTime) / getPosition read 1
 * back, closeClip true; WorkspacesManager.getManager().getWorkspaceIDs() lists the UI language's names ("编辑", ...);
 * FrameRate.createWithValue and `new ppro.TimeDisplay()` + `.type` (sequence settings). exportSequenceWithArea:
 * (sequence, exportType, outputPath, presetPath, area) and (sequence, area, exportType, outputPath, presetPath) both
 * threw "Illegal Parameter type" (b72_export_area); the type oracle saw (Project, string) return false. Its argument
 * list below (SEQUENCE_AREA_ARGS) is the documented exportSequence list with the area last: NOT measured, and
 * api_smoke b72_export_area tries more forms.
 * Documented only (premierepro.d.ts 27.1.0-beta.23, ../../UXP_TYPES_INDEX.md), each argument list written once below:
 * encodeFile(filePath, outputFile, presetFile, inPoint, outPoint, workArea, removeUponCompletion,
 * startQueueImmediately), encodeProjectItem(clipProjectItem, outputFile, presetFile, workArea, removeUponCompletion,
 * startQueueImmediately), startBatchEncode(), launchEncoder(), setEmbeddedXMPEnabled(bool), setSidecarXMPEnabled(bool)
 * (all Promise<boolean>), getExportFileExtension(sequence, presetFilePath), AppPreference.getValue(key) /
 * setValue(key, value, persistenceFlag), MediaManager.purgeMediaCache(), SourceMonitor.openFilePath(path) /
 * play(speed?) / closeAllClips(), TickTime.timeToTimecode(t, FrameRate, TimeDisplay) / timecodeToTime(tc, FrameRate,
 * TimeDisplay). NOT measured: the workArea value an encode takes (Constants.ExportArea assumed) and the in / out
 * points encodeFile gets for a whole file (TIME_ZERO twice with the FULL area).
 *
 * Adobe Media Encoder renders the encodes: the call only queues (or starts) the job, so the reply never waits for the
 * file. Every call that may wait (an encode, a launch, a purge, an area render) is raced against EARLY_MS: the reply
 * says "pending" when it has not answered by then, and a late answer is caught here and only logged.
 * Not here: EncoderManager#subscribeToEvent (the panel has no channel that pushes events to a client; export jobs
 * already record the encoder's render events for export_status), PluginSupport.setSDKEventMessage.
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const projectLib = deps.projectLib;
  const exportJobs = deps.exportJobs || null;
  const uxp = deps.uxp || null;
  const BridgeError = core.BridgeError;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;
  const bad = shared.bad;

  const UNREADABLE = "unreadable";
  const EARLY_MS = 3000;  // a call that may wait for a render or an app: its answer, or "pending", after this long
  const SOURCE_READS_MS = [100, 200, 300, 400, 500, 500];  // getProjectItem polls after an open (live b72: ~1 s)
  const PLAY_WAIT_MS = 800;  // source.play's read-back looks at the position this long after the call (live b72:
                             // read at once, getPosition had not moved yet)
  const STOP_WAIT_MS = 300;  // play(0): two position reads this far apart must agree (stopped)
  const CLOSE_WAIT_MS = 500; // source.close: getProjectItem is read again this long after the call
  const SOURCE_TOL = 0.05;   // seconds: a Source Monitor position read back (its clip's frame rate is not known)
  const SAMPLE_GUID = "6a9c2f4e-1b3d-4e5f-8a7b-9c0d1e2f3a4b";
  // Constants.PreferenceKey as probe_api read it on 27.1 b72 (name -> value): the fallback where a build lacks it
  const PREF_KEYS = {
    ALLOW_DUPLICATE_MEDIA_DURING_PROJECT_IMPORT: "ALLOW_DUPLICATE_MEDIA_DURING_PROJECT_IMPORT",
    AUTO_PEAK_GENERATION: "BE.Prefs.Audio.AutoPeakGeneration",
    DEFAULT_AUDIO_TRANSITION: "DEFAULT_AUDIO_TRANSITION",
    DEFAULT_AUDIO_TRANSITION_DURATION_IN_FRAMES: "DEFAULT_AUDIO_TRANSITION_DURATION_IN_FRAMES",
    DEFAULT_AUDIO_TRANSITION_DURATION_IN_SECONDS: "DEFAULT_AUDIO_TRANSITION_DURATION_IN_SECONDS",
    DEFAULT_AUDIO_TRANSITION_DURATION_UNIT: "DEFAULT_AUDIO_TRANSITION_DURATION_UNIT",
    DEFAULT_VIDEO_TRANSITION: "DEFAULT_VIDEO_TRANSITION",
    DEFAULT_VIDEO_TRANSITION_DURATION_IN_FRAMES: "DEFAULT_VIDEO_TRANSITION_DURATION_IN_FRAMES",
    DEFAULT_VIDEO_TRANSITION_DURATION_IN_SECONDS: "DEFAULT_VIDEO_TRANSITION_DURATION_IN_SECONDS",
    DEFAULT_VIDEO_TRANSITION_DURATION_UNIT: "DEFAULT_VIDEO_TRANSITION_DURATION_UNIT",
    EXPORT_FRAME_PATH: "EXPORT_FRAME_PATH",
    EXPORT_MEDIA_PATH: "EXPORT_MEDIA_PATH",
    IMPORT_EXPORTED_FRAMES_INTO_PROJECT: "IMPORT_EXPORTED_FRAMES_INTO_PROJECT",
    IMPORT_WORKSPACE: "FE.Prefs.ImportWorkspace",
    MULTITHREADED_PEAKFILE_GENERATION: "MULTITHREADED_PEAKFILE_GENERATION",
    SELECTION_FOLLOWS_PLAYHEAD: "SELECTION_FOLLOWS_PLAYHEAD",
    SHOW_LOAD_ERROR_DIALOG: "SHOW_LOAD_ERROR_DIALOG",
    SHOW_QUICKSTART_DIALOG: "MZ.Prefs.ShowQuickstartDialog",
    STILL_IMAGES_DEFAULT_FRAMERATE: "STILL_IMAGES_DEFAULT_FRAMERATE",
    STILL_IMAGES_DEFAULT_IS_DROP_FRAME: "STILL_IMAGES_DEFAULT_IS_DROP_FRAME",
    UNDO_MAX_LEVELS: "UNDO_MAX_LEVELS",
    WRITE_CLIP_MARKERS_TO_XMP: "WRITE_CLIP_MARKERS_TO_XMP",
  };
  // the keys app.set_preference may write: boolean switches with no effect on a project or on media (the start
  // screen; audio peak files made on import). The spec's enum says the same.
  const SETTABLE_PREFS = ["SHOW_QUICKSTART_DIALOG", "AUTO_PEAK_GENERATION"];
  // area name -> [Constants.ExportArea key, EncoderManager static, the value both had on 27.1 b72]: what
  // exportSequenceWithArea takes (export.sequence_area)
  const AREAS = { full: ["FULL", "EXPORT_AREA_FULL", 1], in_out: ["IN_TO_OUT", "EXPORT_AREA_IN_TO_OUT", 0],
    work_area: ["WORK_AREA", "EXPORT_AREA_WORK_AREA", 2] };
  // area name -> the workArea number encodeFile / encodeProjectItem take. NOT Constants.ExportArea: live on 27.1 b72
  // (9 Dec 2026) encodeFile with IN_TO_OUT = 0 encoded the whole 5.99 s file, not 1-3 s; the encoder keeps
  // ExtendScript's app.encoder values (ENCODE_ENTIRE 0, ENCODE_IN_TO_OUT 1, ENCODE_WORKAREA 2). The one table to change.
  const ENCODE_AREAS = { full: 0, in_out: 1, work_area: 2 };
  // Constants.VideoDisplayFormatType as probed on 27.1 b72 (the fallback where a build lacks it)
  const VIDEO_DISPLAY = { FPS_23_976: 110, FPS_25: 101, FPS_29_97: 102, FPS_29_97_NON_DROP: 103, FRAMES: 109,
    FEET_FRAME_16mm: 111, FEET_FRAME_35mm: 112 };
  // getters a WorkspacesManager might have for the current workspace (none on 27.1 b72): read when present
  const CURRENT_WORKSPACE = ["getCurrentWorkspaceID", "getCurrentWorkspace", "getActiveWorkspaceID", "getActiveWorkspace"];

  /* ---------- the argument lists (each written once: the live run checks them here) ---------- */

  // Every path goes to the encoder with backslashes (core.nativePath): live 27.1 b72, a preset path written with forward slashes
  // was not read and encodeProjectItem wrote only the audio (.aac + .xmp) while returning true.
  const np = core.nativePath;
  // encodeFile(filePath, outputFile, presetFile, inPoint, outPoint, workArea, removeUponCompletion, startQueueImmediately)
  const ENCODE_FILE_ARGS = (a) => [np(a.path), np(a.outputPath), np(a.presetPath), a.inPoint, a.outPoint, a.area, a.removeWhenDone, a.startNow];
  // encodeProjectItem(clipProjectItem, outputFile, presetFile, workArea, removeUponCompletion, startQueueImmediately)
  const ENCODE_ITEM_ARGS = (a) => [a.clip, np(a.outputPath), np(a.presetPath), a.area, a.removeWhenDone, a.startNow];
  // exportSequenceWithArea: exportSequence's documented list with the area last (NOT measured; see the header)
  const SEQUENCE_AREA_ARGS = (a) => [a.sequence, a.exportType, np(a.outputPath), np(a.presetPath), a.area];

  /* ---------- values ---------- */

  const isPrimitive = (x) => x !== null && ["number", "string", "boolean"].indexOf(typeof x) >= 0;
  const prim = (v) => (isPrimitive(v) ? v : v === null || v === undefined ? null : UNREADABLE);
  const r6 = (s) => (typeof s === "number" ? Math.round(s * 1e6) / 1e6 : s);

  /* A preference value as plain data: "true" / "false" (any case) and booleans as booleans, anything else as given. */
  function prefValue(v) {
    if (typeof v === "boolean") return v;
    if (typeof v === "string" && /^(true|false)$/i.test(v.trim())) return v.trim().toLowerCase() === "true";
    return prim(v);
  }

  /* A TickTime as {seconds, ticks} (ticks a string, as TickTime#ticks gives it). */
  function timeView(t) {
    if (!t || typeof t !== "object") return UNREADABLE;
    const ticks = tryGetSync(() => t.ticks);
    const s = tryGetSync(() => t.seconds);
    return { seconds: r6(typeof s === "number" ? s : null), ticks: ticks === null || ticks === undefined ? null : String(ticks) };
  }

  /* One getter as a reply row: {name, api, status (ok / absent / unreadable / threw), value, error?}. */
  async function readRow(name, api, get, convert) {
    if (typeof get !== "function") return { name, api, status: "absent", value: null };
    try {
      const value = (convert || prim)(await get());
      if (value === UNREADABLE) return { name, api, status: UNREADABLE, value: null };
      return { name, api, status: "ok", value };
    } catch (e) {
      return { name, api, status: "threw", value: null, error: core.errorMessage(e) };
    }
  }

  /* ---------- files (uxp.storage.localFileSystem, when the ops deps carry uxp) ---------- */

  const normPath = (p) => String(p || "").replace(/^\\\\\?\\/, "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  const samePath = (a, b) => normPath(a) !== "" && normPath(a) === normPath(b);
  const parentOf = (p) => String(p).replace(/[\\/]+$/, "").replace(/[\\/][^\\/]*$/, "");
  const baseName = (p) => String(p).replace(/[\\/]+$/, "").replace(/^.*[\\/]/, "");

  function fileUrls(p) {
    const fwd = String(p).replace(/\\/g, "/");
    const url = "file:" + (fwd.charAt(0) === "/" ? fwd : "/" + fwd);
    const encoded = encodeURI(url);
    return encoded === url ? [url] : [url, encoded];
  }

  const fileSystem = () => (uxp && uxp.storage ? uxp.storage.localFileSystem : null);
  const canCheckFiles = () => core.isFn(fileSystem(), "getEntryWithUrl");

  /* "file" / "folder" / null (nothing there); undefined: this panel cannot tell. */
  async function entryKind(p) {
    if (!canCheckFiles()) return undefined;
    const lfs = fileSystem();
    for (const url of fileUrls(p)) {
      try {
        const entry = await lfs.getEntryWithUrl(url);
        if (entry) return entry.isFile === true ? "file" : "folder";
      } catch (e) { /* the next spelling; none found: nothing there */ }
    }
    return null;
  }

  function needFiles(what) {
    if (!canCheckFiles()) {
      throw new BridgeError("UNSUPPORTED", `This panel cannot check files (no file access in the ops modules), so ${what}. ` +
        "Nothing was changed.");
    }
  }

  async function needFile(p, param) {
    if ((await entryKind(p)) !== "file") throw new BridgeError("NOT_FOUND", `${param}: the file "${p}" does not exist. Nothing was changed.`);
  }

  /* An output path as export_video takes one: not a folder, its folder there, an existing file only with overwrite. */
  async function checkOutput(op) {
    const out = shared.requireName(op.outputPath, "outputPath");
    const kind = await entryKind(out);
    if (kind === "folder") throw new BridgeError("PRECONDITION_FAILED", `outputPath "${out}" is a folder: give a file name. Nothing was exported.`);
    if (kind === "file" && op.overwrite !== true) {
      throw new BridgeError("PRECONDITION_FAILED", `"${out}" exists already: pass overwrite: true to replace it. Nothing was exported.`);
    }
    if ((await entryKind(parentOf(out))) !== "folder") {
      throw new BridgeError("NOT_FOUND", `outputPath: the folder of "${out}" does not exist. Nothing was exported.`);
    }
    return { outputPath: out, existed: kind === "file" };
  }

  /* ---------- Premiere objects ---------- */

  async function encoder() {
    const E = ppro.EncoderManager;
    if (!E || !core.isFn(E, "getManager")) throw new BridgeError("UNSUPPORTED", "EncoderManager.getManager is not available on this Premiere build.");
    return E.getManager();
  }

  function need(obj, method, cls) {
    if (!core.isFn(obj, method)) throw new BridgeError("UNSUPPORTED", `${cls}#${method} is not available on this Premiere build.`);
  }

  /* Encodes go through Adobe Media Encoder: refused when the encoder says it is not installed (unknown: tried). */
  function requireAME(em) {
    if (tryGetSync(() => em.isAMEInstalled) === false) {
      throw new BridgeError("PRECONDITION_FAILED", "Adobe Media Encoder is not installed (EncoderManager#isAMEInstalled is " +
        "false): encodes, the batch and the encoder launch go through it. Nothing was queued.");
    }
  }

  /* An area name's value: Constants.ExportArea, else EncoderManager's static, else the value both had on 27.1 b72. */
  function areaValue(name) {
    const [key, getter, fallback] = AREAS[name];
    for (const v of [tryGetSync(() => ppro.Constants.ExportArea[key]), tryGetSync(() => ppro.EncoderManager[getter])]) {
      if (typeof v === "number") return v;
    }
    return fallback;
  }

  function displayValue(name) {
    const v = tryGetSync(() => ppro.Constants.VideoDisplayFormatType[name]);
    return typeof v === "number" ? v : VIDEO_DISPLAY[name];
  }

  const seconds = (s) => ppro.TickTime.createWithSeconds(s);

  /* A call that may wait (a render, an app launch): its answer, or {state: "pending"} after EARLY_MS. A late answer
     or rejection is taken by the .then here, so nothing reaches Premiere unhandled. */
  async function early(call, what) {
    let timer = null;
    const settled = Promise.resolve(call).then((value) => ({ state: "returned", value }),
      (e) => ({ state: "threw", error: core.errorMessage(e) }));
    settled.then((r) => {
      try {
        if (r.state === "threw" && typeof deps.log === "function") deps.log(`${what}: ${r.error}`, "err");
      } catch (e) { /* noop */ }
    });
    const r = await Promise.race([settled, new Promise((resolve) => { timer = setTimeout(() => resolve({ state: "pending" }), EARLY_MS); })]);
    clearTimeout(timer);
    return r;
  }

  /* run()'s verdict on early()'s answer: a throw or false within EARLY_MS is TRANSACTION_FAILED. */
  function settleOrThrow(r, what) {
    if (r.state === "threw") throw new BridgeError("TRANSACTION_FAILED", `${what} failed (${r.error}).`);
    if (r.state === "returned" && r.value === false) throw new BridgeError("TRANSACTION_FAILED", `${what} returned false.`);
    return r;
  }

  const answerView = (r) => (r ? { state: r.state, returned: r.state === "returned" ? prim(r.value) : null } : { state: null, returned: null });
  const answered = (r) => !!r && (r.state === "pending" || (r.state === "returned" && r.value !== false));

  /* The project item an op names (path, else a unique bare name; a bin is refused): a walkTree entry. */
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

  /* The same item again by its path (objects from before may be stale), or NOT_FOUND. */
  async function refindItem(project, t) {
    const hits = (await projectLib.walkTree(project)).filter((e) => e.path === t.path && e.kind === "clip");
    if (hits.length !== 1) throw new BridgeError("NOT_FOUND", `"${t.path}" is no longer in the project.`);
    return hits[0];
  }

  async function workspaces() {
    const W = ppro.WorkspacesManager;
    if (!W || !core.isFn(W, "getManager")) throw new BridgeError("UNSUPPORTED", "WorkspacesManager.getManager is not available on this Premiere build.");
    const m = await W.getManager();
    need(m, "getWorkspaceIDs", "WorkspacesManager");
    return m;
  }

  /* The current workspace from the first getter the manager has (none on 27.1 b72): {api, value} or null. */
  async function currentWorkspace(m) {
    const getter = CURRENT_WORKSPACE.find((g) => core.isFn(m, g));
    if (!getter) return null;
    return { api: `WorkspacesManager#${getter}`, value: prim(await tryGet(() => m[getter]())) };
  }

  function prefs() {
    const AP = ppro.AppPreference;
    if (!AP || !core.isFn(AP, "getValue")) throw new BridgeError("UNSUPPORTED", "AppPreference.getValue is not available on this Premiere build.");
    return AP;
  }

  function prefKey(name) {
    const v = tryGetSync(() => ppro.Constants.PreferenceKey[name]);
    return typeof v === "string" && v ? v : PREF_KEYS[name];
  }

  function persistence(persistent) {
    const AP = ppro.AppPreference;
    const [own, key, fallback] = persistent ? ["PROPERTY_PERSISTENT", "PERSISTENT", 1] : ["PROPERTY_NON_PERSISTENT", "NON_PERSISTENT", 0];
    for (const v of [tryGetSync(() => AP[own]), tryGetSync(() => ppro.Constants.PropertyType[key])]) {
      if (typeof v === "number") return v;
    }
    return fallback;
  }

  function sourceMonitor(method) {
    const SM = ppro.SourceMonitor;
    if (!SM || !core.isFn(SM, method)) throw new BridgeError("UNSUPPORTED", `SourceMonitor.${method} is not available on this Premiere build.`);
    return SM;
  }

  /* The Source Monitor's clip now: {name} or null. */
  async function sourceClip() {
    const SM = ppro.SourceMonitor;
    if (!SM || !core.isFn(SM, "getProjectItem")) return null;
    const it = await tryGet(() => SM.getProjectItem());
    return it ? { name: tryGetSync(() => it.name) } : null;
  }

  async function sourcePosition() {
    const SM = ppro.SourceMonitor;
    const t = SM && core.isFn(SM, "getPosition") ? await tryGet(() => SM.getPosition()) : null;
    const v = t ? timeView(t) : null;
    return v && v !== UNREADABLE ? v.seconds : null;
  }

  async function requireSourceClip(opName) {
    const now = await sourceClip();
    if (!now) throw new BridgeError("PRECONDITION_FAILED", `No clip is open in the Source Monitor (source.open first): ${opName} did nothing.`);
    return now;
  }

  /* ---------- the encode ops ---------- */

  /* The checks every encode shares: the encoder and AME, the preset file, the output path. */
  async function encodePlan(op) {
    needFiles("it queues nothing");
    const em = await encoder();
    requireAME(em);
    await needFile(shared.requireName(op.presetPath, "presetPath"), "presetPath");
    const out = await checkOutput(op);
    return { em, out };
  }

  const encodeAfter = (op, out, area, areaValueSent) => ({ outputPath: out.outputPath, presetPath: op.presetPath, area,
    areaValue: areaValueSent, startNow: op.startNow !== false, removeWhenDone: op.removeWhenDone !== false });

  /* The workArea number an encode sends: workAreaValue as given (an experiment), else ENCODE_AREAS[area]. */
  const encodeAreaOf = (op, areaName) => (Number.isInteger(op.workAreaValue) ? op.workAreaValue : ENCODE_AREAS[areaName]);

  async function encodeReadBack(r, call, outputPath) {
    const kind = await entryKind(outputPath);
    return { readBack: Object.assign({ call }, answerView(r), { outputExists: kind === undefined ? null : kind === "file",
      note: "Adobe Media Encoder renders the file: watch outputPath (a pending call has not answered within " +
        `${EARLY_MS / 1000} s)` }), verified: answered(r) };
  }

  const OPS = {
    "export.encode_file": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const { em, out } = await encodePlan(op);
        need(em, "encodeFile", "EncoderManager");
        const path = shared.requireName(op.path, "path");
        await needFile(path, "path");
        if (samePath(path, out.outputPath)) throw bad("outputPath is the input file itself");
        const hasRange = typeof op.inSeconds === "number";
        if (hasRange && !(op.outSeconds > op.inSeconds)) throw bad("outSeconds must be after inSeconds");
        const areaName = op.workArea || (hasRange ? "in_out" : "full");
        const encodeArea = encodeAreaOf(op, areaName);
        let r = null;
        return {
          target: { path, outputPath: out.outputPath }, keys: [[`file:${normPath(out.outputPath)}`, "encode"]],
          before: { outputExists: out.existed },
          after: Object.assign(encodeAfter(op, out, areaName, encodeArea), { inSeconds: hasRange ? op.inSeconds : null, outSeconds: hasRange ? op.outSeconds : null }),
          async run() {
            const T = ppro.TickTime;
            const now = await encoder();
            const args = ENCODE_FILE_ARGS({ path, outputPath: out.outputPath, presetPath: op.presetPath,
              inPoint: hasRange ? seconds(op.inSeconds) : T.TIME_ZERO, outPoint: hasRange ? seconds(op.outSeconds) : T.TIME_ZERO,
              area: encodeArea, removeWhenDone: op.removeWhenDone !== false, startNow: op.startNow !== false });
            let call;
            try { call = now.encodeFile(...args); } catch (e) { call = Promise.reject(e); }
            r = settleOrThrow(await early(call, "encodeFile"), "EncoderManager#encodeFile");
          },
          readBack: () => encodeReadBack(r, "encodeFile", out.outputPath),
        };
      },
    },

    "export.encode_item": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const { em, out } = await encodePlan(op);
        need(em, "encodeProjectItem", "EncoderManager");
        const t = await findItem(env.project, op.item);
        const areaName = op.workArea || "full";
        const encodeArea = encodeAreaOf(op, areaName);
        let r = null;
        return {
          target: { item: t.path, outputPath: out.outputPath }, keys: [[`file:${normPath(out.outputPath)}`, "encode"]],
          before: { outputExists: out.existed }, after: encodeAfter(op, out, areaName, encodeArea),
          async run() {
            const again = await refindItem(env.project, t);
            const now = await encoder();
            const args = ENCODE_ITEM_ARGS({ clip: again.clip, outputPath: out.outputPath, presetPath: op.presetPath,
              area: encodeArea, removeWhenDone: op.removeWhenDone !== false, startNow: op.startNow !== false });
            let call;
            try { call = now.encodeProjectItem(...args); } catch (e) { call = Promise.reject(e); }
            r = settleOrThrow(await early(call, "encodeProjectItem"), "EncoderManager#encodeProjectItem");
          },
          readBack: () => encodeReadBack(r, "encodeProjectItem", out.outputPath),
        };
      },
    },

    "export.batch_start": {
      needs: "project",
      direct: true,
      async plan() {
        const em = await encoder();
        need(em, "startBatchEncode", "EncoderManager");
        requireAME(em);
        let r = null;
        return {
          target: { encoder: "Adobe Media Encoder" }, keys: [["encoder:batch", "start"]], after: { started: true },
          async run() {
            const now = await encoder();
            let call;
            try { call = now.startBatchEncode(); } catch (e) { call = Promise.reject(e); }
            r = settleOrThrow(await early(call, "startBatchEncode"), "EncoderManager#startBatchEncode");
          },
          async readBack() {
            return { readBack: Object.assign({ call: "startBatchEncode" }, answerView(r)), verified: answered(r) };
          },
        };
      },
    },

    "export.launch_encoder": {
      needs: "project",
      direct: true,
      async plan() {
        const em = await encoder();
        need(em, "launchEncoder", "EncoderManager");
        requireAME(em);
        let r = null;
        return {
          target: { encoder: "Adobe Media Encoder" }, keys: [["encoder:app", "launch"]], after: { launched: true },
          async run() {
            const now = await encoder();
            let call;
            try { call = now.launchEncoder(); } catch (e) { call = Promise.reject(e); }
            r = settleOrThrow(await early(call, "launchEncoder"), "EncoderManager#launchEncoder");
          },
          async readBack() {
            return { readBack: Object.assign({ call: "launchEncoder" }, answerView(r)), verified: answered(r) };
          },
        };
      },
    },

    "export.set_xmp": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const em = await encoder();
        const want = [["embedded", "setEmbeddedXMPEnabled"], ["sidecar", "setSidecarXMPEnabled"]].filter(([k]) => typeof op[k] === "boolean");
        if (!want.length) throw bad("give embedded or sidecar (true / false)");
        for (const [, setter] of want) need(em, setter, "EncoderManager");
        const after = {};
        for (const [k] of want) after[k] = op[k];
        const returned = {};
        return {
          target: { encoder: "XMP metadata of exported files" }, keys: want.map(([k]) => ["encoder:xmp", k]), after,
          async run() {
            const now = await encoder();
            for (const [k, setter] of want) {
              // setEmbeddedXMPEnabled(bool) / setSidecarXMPEnabled(bool)
              returned[k] = prim(await now[setter](op[k]));
              if (returned[k] === false) throw new BridgeError("TRANSACTION_FAILED", `EncoderManager#${setter} returned false.`);
            }
          },
          async readBack() {
            return { readBack: { returned, note: "no getter reads the XMP switches back: verified is the calls' own answer" },
              verified: want.every(([k]) => returned[k] === true) };
          },
        };
      },
    },

    "export.sequence_area": {
      needs: "sequence",
      direct: true,
      async plan(env, op) {
        needFiles("it renders nothing");
        if (!exportJobs) throw new BridgeError("UNSUPPORTED", "This panel has no export jobs (exportjobs.js). Nothing was rendered.");
        const em = await encoder();
        need(em, "exportSequenceWithArea", "EncoderManager");
        const busy = exportJobs.busy();
        if (busy) {
          throw new BridgeError("PRECONDITION_FAILED", `Export job ${busy.jobId} is still running (${busy.outputPath}): wait for ` +
            "it (export_status). Nothing was rendered.", { data: { jobId: busy.jobId } });
        }
        await needFile(shared.requireName(op.presetPath, "presetPath"), "presetPath");
        const out = await checkOutput(op);
        const sequence = env.sequence;
        const guid = core.readGuid(sequence);
        const name = tryGetSync(() => sequence.name);
        let range = null;
        if (op.area === "in_out") {
          range = [shared.unsetPoint(await tryGet(() => sequence.getInPoint())), shared.unsetPoint(await tryGet(() => sequence.getOutPoint()))];
          if (range[0] === null || range[1] === null || !(range[1] > range[0])) {
            throw new BridgeError("PRECONDITION_FAILED", `The sequence "${name}" has no in / out range (sequence.set_in_out). Nothing was rendered.`);
          }
        } else if (op.area === "work_area") {
          const W = ppro.WorkAreaUtils;
          if (W && core.isFn(W, "getWorkAreaInPoint")) {
            range = [core.secs(await tryGet(() => W.getWorkAreaInPoint(sequence))), core.secs(await tryGet(() => W.getWorkAreaOutPoint(sequence)))];
            if (typeof range[0] === "number" && typeof range[1] === "number" && !(range[1] > range[0])) {
              throw new BridgeError("PRECONDITION_FAILED", `The sequence "${name}" has an empty work area (workarea.set). Nothing was rendered.`);
            }
          }
        }
        let job = null;
        return {
          target: { sequence: name, outputPath: out.outputPath }, keys: [[`file:${normPath(out.outputPath)}`, "encode"]],
          before: { outputExists: out.existed, range: range ? range.map(r6) : null },
          after: { outputPath: out.outputPath, presetPath: op.presetPath, area: op.area },
          async run() {
            const now = await env.project.getActiveSequence();
            if (!now || core.readGuid(now) !== guid) {
              throw new BridgeError("PRECONDITION_FAILED", `The active sequence is no longer "${name}". Nothing was rendered.`);
            }
            const types = tryGetSync(() => ppro.Constants.ExportType);
            const exportType = types && types.IMMEDIATELY !== undefined ? types.IMMEDIATELY : ppro.EncoderManager.EXPORT_IMMEDIATELY;
            const args = SEQUENCE_AREA_ARGS({ sequence: now, exportType, outputPath: out.outputPath, presetPath: op.presetPath, area: areaValue(op.area) });
            job = exportJobs.create({ call: "exportSequenceWithArea", outputPath: out.outputPath, preset: op.presetPath,
              workAreaOnly: op.area === "work_area", sequence: name, options: { area: op.area } });
            const enc = await encoder();
            let call;
            try { call = enc.exportSequenceWithArea(...args); } catch (e) { call = Promise.reject(e); }
            const settled = exportJobs.track(job, Promise.resolve(call));
            let timer = null;
            await Promise.race([settled, new Promise((resolve) => { timer = setTimeout(resolve, EARLY_MS); })]);
            clearTimeout(timer);
            if (job.state === "failed" || job.state === "cancelled") {
              exportJobs.remove(job);
              const why = job.error;
              job = null;
              throw new BridgeError("TRANSACTION_FAILED", `${why} Nothing was rendered.`);
            }
          },
          async readBack() {
            const kind = await entryKind(out.outputPath);
            return { readBack: { jobId: job ? job.jobId : null, state: job ? job.state : null,
              fileWritten: kind === undefined ? null : kind === "file",
              note: "a running job ends in export_status (export_video --job waits for it)" },
            verified: !!job && (job.state === "done" || job.state === "running") };
          },
        };
      },
    },

    "workspace.load": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const m = await workspaces();
        need(m, "loadWorkspace", "WorkspacesManager");
        const id = shared.requireName(op.id, "id");
        const ids = Array.from((await m.getWorkspaceIDs()) || [], String);
        if (ids.indexOf(id) < 0) {
          throw new BridgeError("NOT_FOUND", `No workspace "${id}" (app.info lists them, in the UI language: ${ids.join(", ")}).`,
            { data: { workspaces: ids } });
        }
        const cur = await currentWorkspace(m);
        let returned;
        return {
          target: { workspace: id }, keys: [["app:workspace", "load"]], before: { current: cur ? cur.value : null },
          after: { workspace: id },
          async run() {
            const now = await workspaces();
            // loadWorkspace(id)
            returned = await now.loadWorkspace(id);
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", `WorkspacesManager#loadWorkspace returned false for "${id}".`);
          },
          async readBack() {
            const c = await currentWorkspace(await workspaces());
            if (c) return { readBack: { returned: prim(returned), current: c.value }, verified: c.value === id };
            return { readBack: { returned: prim(returned), current: null,
              note: "no getter reads the current workspace back on this build: verified is the call's own answer" },
            verified: returned !== false };
          },
        };
      },
    },

    "app.set_preference": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const AP = prefs();
        if (!core.isFn(AP, "setValue")) throw new BridgeError("UNSUPPORTED", "AppPreference.setValue is not available on this Premiere build.");
        if (SETTABLE_PREFS.indexOf(op.key) < 0) throw bad(`key: only ${SETTABLE_PREFS.join(", ")} can be set`);
        const key = prefKey(op.key);
        const persistent = op.persistent === true;
        let before;
        try { before = prefValue(await AP.getValue(key)); } catch (e) { before = null; }
        let returned;
        return {
          target: { key: op.key }, keys: [[`app:preference:${op.key}`, "value"]], before: { value: before },
          after: { value: op.value, persistent },
          async run() {
            // setValue(key, value, persistenceFlag): a real boolean (27.0 b57+)
            returned = await AP.setValue(key, op.value, persistence(persistent));
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", `AppPreference.setValue returned false for ${op.key}.`);
          },
          async readBack() {
            const got = prefValue(await AP.getValue(key));
            return { readBack: { value: got, returned: prim(returned) }, verified: got === op.value };
          },
        };
      },
    },

    "mediacache.purge": {
      needs: "project",
      removes: true,
      direct: true,
      async plan() {
        const M = ppro.MediaManager;
        if (!M || !core.isFn(M, "purgeMediaCache")) throw new BridgeError("UNSUPPORTED", "MediaManager.purgeMediaCache is not available on this Premiere build.");
        let r = null;
        return {
          target: { cache: "Premiere's media cache" }, keys: [["app:mediacache", "*"]], after: { purged: true },
          async run() {
            let call;
            try { call = M.purgeMediaCache(); } catch (e) { call = Promise.reject(e); }
            r = settleOrThrow(await early(call, "purgeMediaCache"), "MediaManager.purgeMediaCache");
          },
          async readBack() {
            return { readBack: Object.assign({ call: "purgeMediaCache" }, answerView(r)), verified: answered(r) };
          },
        };
      },
    },

    "source.open": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const hasItem = typeof op.item === "string";
        if (hasItem === (typeof op.path === "string")) throw bad("give item or path, not both");
        let t = null;
        let path = null;
        if (hasItem) {
          sourceMonitor("openProjectItem");
          t = await findItem(env.project, op.item);
        } else {
          sourceMonitor("openFilePath");
          needFiles("it opens nothing");
          path = shared.requireName(op.path, "path");
          await needFile(path, "path");
        }
        const want = t ? t.name : baseName(path);
        const before = await sourceClip();
        let returned;
        return {
          target: t ? { item: t.path } : { path }, keys: [["source:monitor", "clip"]], before: { clip: before ? before.name : null },
          after: { clip: want },
          async run() {
            const SM = ppro.SourceMonitor;
            // openProjectItem(ProjectItem): the raw item (live b72: the ClipProjectItem cast threw); openFilePath(path)
            returned = t ? await SM.openProjectItem((await refindItem(env.project, t)).item) : await SM.openFilePath(path);
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", `SourceMonitor.${t ? "openProjectItem" : "openFilePath"} returned false.`);
          },
          async readBack() {
            let now = await sourceClip();
            for (const ms of SOURCE_READS_MS) {
              if (now && now.name === want) break;
              await core.sleep(ms);
              now = await sourceClip();
            }
            return { readBack: { clip: now ? now.name : null, returned: prim(returned) }, verified: !!now && now.name === want };
          },
        };
      },
    },

    "source.play": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const SM = sourceMonitor("play");
        const clip = await requireSourceClip("source.play");
        const speed = typeof op.speed === "number" ? op.speed : 1;
        const before = await sourcePosition();
        let returned;
        return {
          target: { clip: clip.name }, keys: [["source:monitor", "playing"]], before: { positionSeconds: before }, after: { speed },
          async run() {
            // play(speed)
            returned = await SM.play(speed);
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", "SourceMonitor.play returned false.");
          },
          async readBack() {
            await core.sleep(PLAY_WAIT_MS);
            let now = await sourcePosition();
            let moved;
            if (speed === 0) {  // play(0): stopped when two reads STOP_WAIT_MS apart agree
              await core.sleep(STOP_WAIT_MS);
              const later = await sourcePosition();
              moved = typeof now === "number" && typeof later === "number" && Math.abs(later - now) > SOURCE_TOL / 5;
              now = later;
            } else {
              moved = typeof now === "number" && typeof before === "number" && Math.abs(now - before) > SOURCE_TOL / 5;
            }
            return { readBack: { positionSeconds: now, moved, returned: prim(returned) },
              verified: speed === 0 ? returned !== false && !moved : moved };
          },
        };
      },
    },

    "source.set_position": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const SM = sourceMonitor("setPosition");
        const clip = await requireSourceClip("source.set_position");
        let returned;
        return {
          target: { clip: clip.name }, keys: [["source:monitor", "position"]], before: { positionSeconds: await sourcePosition() },
          after: { positionSeconds: op.seconds },
          async run() {
            // setPosition(TickTime)
            returned = await SM.setPosition(seconds(op.seconds));
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", "SourceMonitor.setPosition returned false.");
          },
          async readBack() {
            const got = await sourcePosition();
            return { readBack: { positionSeconds: got, returned: prim(returned) }, verified: shared.near(got, op.seconds, SOURCE_TOL) };
          },
        };
      },
    },

    "source.close": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const all = op.all === true;
        const SM = sourceMonitor(all ? "closeAllClips" : "closeClip");
        const before = await sourceClip();
        let returned;
        return {
          target: { clip: before ? before.name : null }, keys: [["source:monitor", "*"]], before: { clip: before ? before.name : null },
          after: { all },
          async run() {
            returned = all ? await SM.closeAllClips() : await SM.closeClip();
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", `SourceMonitor.${all ? "closeAllClips" : "closeClip"} returned false.`);
          },
          async readBack() {
            const gone = (c) => (all ? c === null : c === null || !before || c.name !== before.name);
            let now = await sourceClip();
            if (!gone(now)) {
              await core.sleep(CLOSE_WAIT_MS);
              now = await sourceClip();
            }
            if (gone(now)) return { readBack: { clip: now ? now.name : null, returned: prim(returned), note: null }, verified: true };
            // live b72: closeClip returned true and getProjectItem still named the clip: the call's own answer decides
            return { readBack: { clip: now ? now.name : null, returned: prim(returned),
              note: "getProjectItem keeps the last clip after a close: verified is the call's own answer" }, verified: returned === true };
          },
        };
      },
    },

    /* fix-live-5: a message in Premiere's Events panel (PluginSupport.setSDKEventMessage(message, eventType):
       Promise<boolean>, 27.1 typings), information / warning / error. Nothing reads the Events panel back: verified is
       the call's own answer. Pending live (tests/live/cases/coverage.py). */
    "app.event_message": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const PS = ppro.PluginSupport;
        if (!PS || !core.isFn(PS, "setSDKEventMessage")) {
          throw new BridgeError("UNSUPPORTED", "PluginSupport.setSDKEventMessage is not available on this Premiere build.");
        }
        const message = shared.requireName(op.message, "message");
        const level = op.level || "information";
        const constant = { information: "EVENT_TYPE_INFORMATION", warning: "EVENT_TYPE_WARNING", error: "EVENT_TYPE_ERROR" }[level];
        const type = tryGetSync(() => PS[constant]);
        if (typeof type !== "number") throw new BridgeError("UNSUPPORTED", `PluginSupport.${constant} is not readable on this Premiere build.`);
        let returned;
        return {
          target: { message, level }, keys: [["app:events", `message:${message}`]], after: { posted: true, eventType: type },
          async run() {
            // setSDKEventMessage(message, eventType)
            returned = await PS.setSDKEventMessage(message, type);
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", "PluginSupport.setSDKEventMessage returned false.");
          },
          async readBack() {
            return { readBack: { returned: prim(returned), eventType: type,
              note: "the Events panel cannot be read over UXP: verified is the call's own answer" }, verified: returned === true };
          },
        };
      },
    },
  };

  /* ---------- the reads ---------- */

  const QUERIES = {
    "export.extension": async (p, ctx) => {
      const { sequence } = await core.requireSequence(ctx);
      const E = ppro.EncoderManager;
      const preset = shared.requireName(p.presetPath, "presetPath");
      if ((await entryKind(preset)) === null) throw new BridgeError("NOT_FOUND", `presetPath: the file "${preset}" does not exist.`);
      let call = null;
      let api = "EncoderManager.getExportFileExtension";
      if (E && core.isFn(E, "getExportFileExtension")) {
        call = () => E.getExportFileExtension(sequence, preset);
      } else {
        const em = E && core.isFn(E, "getManager") ? await E.getManager() : null;
        if (em && core.isFn(em, "getExportFileExtension")) { call = () => em.getExportFileExtension(sequence, preset); api = "EncoderManager#getExportFileExtension"; }
      }
      if (!call) throw new BridgeError("UNSUPPORTED", "EncoderManager.getExportFileExtension is not available on this Premiere build.");
      let value;
      try {
        // getExportFileExtension(sequence, presetFilePath)
        value = await call();
      } catch (e) {
        throw new BridgeError("INTERNAL", `[read] ${api} failed: ${core.errorMessage(e)}`);
      }
      const row = { name: "extension", api, status: "ok", value: prim(value) };
      return { what: "export.extension", sequence: tryGetSync(() => sequence.name), count: 1, entries: [row] };
    },

    "app.info": async (p, ctx) => {
      await core.checkGuard(ctx);
      const entries = [];
      const U = ppro.Utils;
      entries.push(await readRow("isAEInstalled", "Utils.isAEInstalled", U && core.isFn(U, "isAEInstalled") ? () => U.isAEInstalled() : null));
      const E = ppro.EncoderManager;
      const em = E && core.isFn(E, "getManager") ? await tryGet(() => E.getManager()) : null;
      entries.push(await readRow("isAMEInstalled", "EncoderManager#isAMEInstalled", em ? () => em.isAMEInstalled : null,
        (v) => (v === undefined ? UNREADABLE : prim(v))));
      const W = ppro.WorkspacesManager;
      const m = W && core.isFn(W, "getManager") ? await tryGet(() => W.getManager()) : null;
      entries.push(await readRow("workspaces", "WorkspacesManager#getWorkspaceIDs", m && core.isFn(m, "getWorkspaceIDs") ? () => m.getWorkspaceIDs() : null,
        (v) => (v ? Array.from(v, String) : [])));
      const getter = m ? CURRENT_WORKSPACE.find((g) => core.isFn(m, g)) : null;
      entries.push(getter ? await readRow("currentWorkspace", `WorkspacesManager#${getter}`, () => m[getter]())
        : { name: "currentWorkspace", api: "WorkspacesManager (no getter for the current workspace on this build)", status: "absent", value: null });
      return { what: "app.info", count: entries.length, entries };
    },

    "app.preference": async (p, ctx) => {
      await core.checkGuard(ctx);
      const AP = prefs();
      const key = prefKey(p.key);
      const row = await readRow(p.key, `AppPreference.getValue(${key})`, () => AP.getValue(key), prefValue);
      return { what: "app.preference", count: 1, entries: [row] };
    },

    "time.convert": async (p, ctx) => {
      await core.checkGuard(ctx);
      const hasTc = typeof p.timecode === "string";
      if (hasTc === (typeof p.seconds === "number")) throw bad("give timecode or seconds, not both");
      const T = ppro.TickTime;
      const FR = ppro.FrameRate;
      if (!FR || !core.isFn(FR, "createWithValue")) throw new BridgeError("UNSUPPORTED", "FrameRate.createWithValue is not available on this Premiere build.");
      const display = p.display || "FRAMES";
      const entries = [];
      const fn = (obj, m) => !!obj && core.isFn(obj, m);
      const row = async (name, api, get, convert) => {
        const r = await readRow(name, api, get, convert || timeView);
        entries.push(r);
        return r.status === "ok";
      };
      let fr = null;
      await row("frameRate", "FrameRate.createWithValue", () => { fr = FR.createWithValue(p.frameRate); return fr; },
        (v) => (v ? { value: prim(tryGetSync(() => v.value)), ticksPerFrame: prim(tryGetSync(() => v.ticksPerFrame)) } : UNREADABLE));
      if (!fr) throw new BridgeError("INTERNAL", `[read] FrameRate.createWithValue(${p.frameRate}) failed: ${entries[0].error || "no value"}`);
      let td = null;
      if (typeof ppro.TimeDisplay === "function") {
        td = new ppro.TimeDisplay();
        td.type = displayValue(display);
      }
      let t = null;
      if (hasTc) {
        // timecodeToTime(timecode, FrameRate, TimeDisplay)
        await row("time", "TickTime.timecodeToTime", fn(T, "timecodeToTime") && td ? () => { t = T.timecodeToTime(p.timecode, fr, td); return t; } : null);
      } else {
        await row("time", "TickTime.createWithSeconds", () => { t = seconds(p.seconds); return t; });
      }
      if (!t) return { what: "time.convert", count: entries.length, entries };
      // timeToTimecode(TickTime, FrameRate, TimeDisplay)
      await row("timecode", "TickTime.timeToTimecode", fn(T, "timeToTimecode") && td ? () => T.timeToTimecode(t, fr, td) : null, prim);
      let aligned = null;
      await row("alignToFrame", "TickTime#alignToFrame", fn(t, "alignToFrame") ? () => { aligned = t.alignToFrame(fr); return aligned; } : null);
      await row("alignToNearestFrame", "TickTime#alignToNearestFrame", fn(t, "alignToNearestFrame") ? () => t.alignToNearestFrame(fr) : null);
      const tpf = Number(tryGetSync(() => fr.ticksPerFrame));
      const frame = aligned && tpf > 0 ? Math.round(Number(tryGetSync(() => aligned.ticks)) / tpf) : null;
      const frameApi = "alignToFrame ticks / FrameRate#ticksPerFrame";
      entries.push(frame === null || !Number.isFinite(frame) ? { name: "frame", api: frameApi, status: "absent", value: null }
        : { name: "frame", api: frameApi, status: "ok", value: frame });
      await row("createWithFrameAndFrameRate", "TickTime.createWithFrameAndFrameRate",
        Number.isFinite(frame) && frame !== null && fn(T, "createWithFrameAndFrameRate") ? () => T.createWithFrameAndFrameRate(frame, fr) : null);
      await row("multiply", "TickTime#multiply (by 2)", fn(t, "multiply") ? () => t.multiply(2) : null);
      await row("divide", "TickTime#divide (by 2)", fn(t, "divide") ? () => t.divide(2) : null);
      await row("subtract", "TickTime#subtract (alignToFrame: the offset into the frame)", aligned && fn(t, "subtract") ? () => t.subtract(aligned) : null);
      const ownTicks = tryGetSync(() => t.ticks);
      await row("createWithTicks", "TickTime.createWithTicks (the time's own ticks)",
        typeof ownTicks === "string" && ownTicks !== "" && fn(T, "createWithTicks") ? () => T.createWithTicks(ownTicks) : null);
      await row("add", "TickTime#add (alignToFrame: the time plus its frame's start)", aligned && fn(t, "add") ? () => t.add(aligned) : null);
      const P = ppro.Project;
      const project = P && core.isFn(P, "getActiveProject") ? await tryGet(() => P.getActiveProject()) : null;
      const g = (project && core.readGuid(project)) || SAMPLE_GUID;
      const G = ppro.Guid;
      await row("guid", "Guid.fromString / Guid#toString (the active project's guid)", fn(G, "fromString") ? () => G.fromString(g) : null,
        (v) => { const s = tryGetSync(() => String(v.toString())); return { in: g, out: s, same: typeof s === "string" && s.toLowerCase() === g.toLowerCase() }; });
      return { what: "time.convert", count: entries.length, entries };
    },
  };

  return { ops: OPS, queries: QUERIES };
};
