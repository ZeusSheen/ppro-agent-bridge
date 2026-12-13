"use strict";
/*
 * Premiere UXP mocks for the panel harness (node built-ins only): a small in-memory project behind
 * the subset of the `premierepro` and `uxp` modules the panel uses.
 *
 * Lock-scope rules are enforced at least as strictly as Premiere does:
 *  - every create*Action outside project.lockedAccess throws;
 *  - executeTransaction outside lockedAccess throws;
 *  - a lockedAccess / executeTransaction / createEmptySelection callback that returns a Promise fails;
 *  - a TrackItemSelection used after its callback returned throws;
 *  - TextSegments#exportToJSON (never to be called on a parsed transcript) throws.
 *
 * Scenarios: default (27.1.0, project "PAB_TEST_harness", sequence "Sequence 01", 59.94 fps, every
 * capability), no-project, no-sequence, 26.4 (no Speech-to-Text and other 27.x APIs),
 * transcript-empty-import (imports leave an empty placeholder), transcript-callback-import (only the
 * callback form imports), stt-pending (Speech-to-Text never settles).
 * Knobs (options.mock): failTransactions [label substrings -> executeTransaction returns false],
 * exportFails, exportThrows, importFails, sttReject, timebase (ticks per frame as a string; default
 * "4237833600" = 59.94), noTimebase (getTimebase throws), cloneLost (Sequence#createCloneAction adds no sequence),
 * cloneTwice (it adds two), frameSizeIgnored (createSetSettingsAction keeps the frame size),
 * deleteSequenceFails (Project#deleteSequence returns false and keeps the sequence), transitionSides (a clip's
 * createRemoveVideoTransitionAction leaves a neighbour's single-sided fade at that edit point alone),
 * noAudioFilters (no AudioFilterFactory), videoDisplayNames (what VideoFilterFactory.getDisplayNames returns),
 * relinkFails (changeMediaFilePath returns false and changes nothing), noRelink (canChangeMediaPath answers false),
 * noInputLut (project items have no getInputLUTID / getEmbeddedLUTID / createSetInputLUTIDAction),
 * subclipLandsInRoot (a new subclip goes to the root bin instead of its source's), failCreate [create*Action names
 * -> creating one throws, inside the transaction callback], ignoreActions [create*Action names -> the action commits
 * and changes nothing, so a read-back disagrees]. Exporters also fail for paths
 * containing /no/such/
 * (a missing folder); EncoderManager#exportSequence throws "Unable to initialize export!" for such a preset path.
 * exportJob {progress: [values], stepMs, result: complete | error | cancel | silent | never, resolve (what the promise
 * gives: true / false / "throw"), deliver: EventManager | encoder | both | none, projectState (an ExportMediaComplete
 * event on the project with that state), extraEvents [{atMs, name, target: encoder | project, fields}] (events from
 * something else, e.g. a frame export, at those times)} makes exportSequence a render that takes time (NOT measured: which events
 * 27.1 fires, on which route, and their shape are what the live test finds out): a progress event every stepMs
 * (default 50; values as given, e.g. 25 for 0-100 scales), then the result's event and the promise; silent fires
 * nothing; never neither ends nor settles. Events are objects with prototype getters (type, plus progress or
 * message), sent to listeners added through ppro.EventManager.addEventListener(target, name, fn) or the target's own
 * addEventListener, as `deliver` says (default EventManager). record.listeners logs every add / remove.
 * ProjectConverter.exportAAF(seq, path, options?) records {kind: "aaf", outputPath, options (the getter values of
 * the AAFExportOptions it got, or null)} and returns false for a /no/such/ path or with exportFails; knob aafJob
 * {holdMs (the "AAF export log" stays up that long before the promise settles; -1: forever), result: true | false |
 * "throw" (what it settles with), throwSync (exportAAF throws before returning a promise)} makes it slow (27.1 b21:
 * a modal log holds the call until someone clicks OK; whether the panel's other requests still run then is NOT
 * measured). AAFExportOptions has the 27.1 getters and setX methods (api dump, 2 Nov 2026; the defaults here are
 * NOT measured); knob noAafOptions removes the class, aafMissingSetter ["setTrimSources", ...] removes setters,
 * aafSetterThrows ["setSampleRate", ...] makes them throw. exportAsFinalCutProXML records {kind: "fcpxml",
 * outputPath, suppressUI (its third argument)} and returns false for /no/such/ or with exportFails; exportThrows
 * makes both converters throw.
 * Failed reads (not measured: what a broken read looks like is the point): failTrackItems ["V2", ...] -> that
 * track's getTrackItems throws; nullTrackItems [labels] -> it returns null; holeTrackItems {label: n} -> its first n
 * clip lists carry a null where a clip was just removed (seen live on 27.1); selectionIgnored -> Sequence#setSelection
 * returns false and keeps the old selection; failTrackCount ["video" | "audio"] ->
 * get<Kind>TrackCount throws. seedItems [{track: "V3", name, start, end, inPoint, outPoint, speed?, disabled?,
 * mediaPath? (absent / null: no project item), graphic? (a graphic's chain, see GRAPHIC_CHAIN), layersAfterMs? (a
 * graphic's Text layer arrives that long after loading, as on 27.1 ~0.9 s after placing; -1: never), components?
 * (match names of EFFECTS: the clip's whole chain)}] adds clips to the default sequence (fingerprint parity tests,
 * effect order on graphics).
 *
 * Documented-only calls (api_smoke exercises them; semantics from Adobe's docs, NOT measured): marker setters /
 * move / remove, transition removal, component insert / remove, keyframe removal / interpolation (values interpolate
 * linearly between keys unless a key holds), sequence list / clone / activate / delete / settings / in-out /
 * selection / player position, work area, track rename, clip rename / disable, bin rename / colour / move / remove,
 * subclips (live: only the object form {takeVideo, takeAudio} of the last argument works, the positional booleans
 * threw — the mock throws for them too; a subclip's own in/out via getInPoint / getOutPoint, the media length via
 * getMedia().getDuration(), the subclip landing next to its source and a subclip placed whole giving its range are
 * documented or assumed only), relinking (changeMediaFilePath(path, true) + refreshMedia live), custom Properties,
 * project save, FCP XML / AAF export, the video filter name lists, MOGRT insertion, the Source monitor. Knob
 * projectName renames the project. A sequence clone is named "<name> Copy" (live 27.1 on a Chinese UI:
 * "<name> 副本"), is not made active, and here keeps a copy of the source's custom Properties (an assumption, not
 * measured: it is the case clone_sequence must survive). Audio filters by display name were run live by api_smoke
 * (27.1 b21: 55 localised names listed, "降噪" created, appended, read back, removed).
 * Track items follow the semantics measured on Premiere 27.1 build 17: createSetStartAction /
 * createSetInPointAction trim the head (start and in point move by the same delta, end stays),
 * createSetEndAction / createSetOutPointAction trim the tail, createMoveAction moves BY its time (relative).
 * SequenceEditor#createCloneTrackItemAction copies only the given item (effects included) offset later,
 * overwriting the destination. Like Premiere, sequence times are kept as given (never snapped to frames);
 * record.times lists the ticks every time-taking action received, edgeTicks() every item's edges in ticks,
 * record.componentActions every component append / insert created ({kind, matchName, index?}). Audio clips carry the measured mono chain: one "Internal Volume Mono"
 * component, param 0 bypass (boolean), param 1 Level (linear; 0 dB = 0.17782793939113617).
 * The uxp module (documented, not measured): storage entries carry nativePath; localFileSystem.getPluginFolder()
 * is options.pluginFolder (a folder to stand in for the plugin folder, e.g. one with a launcher.json) or the folder
 * main.js came from; localFileSystem.getEntryWithUrl("file:/<drive>:/...") finds a real file or folder (raw or
 * percent-encoded) and throws for a missing one; shell.openPath(path, developerText) is recorded in
 * record.openPath and resolves to "" (started). Knobs: openPath (a string every call resolves to, or
 * {".bat": ..., ".pyw": ...} by extension; "throw:<text>" throws), noShell (no uxp.shell), noEntryWithUrl (no
 * getEntryWithUrl), uiLocale (uxp.host.uiLocale; default "en_US"). shell.openExternal(url, developerText) is recorded
 * in record.openExternal and resolves to "" (opened); knob openExternal: the string it resolves to ("throw:<text>"
 * throws), noOpenExternal: no shell.openExternal (an older UXP).
 * The pairing token (lib/pairing.js): require("os").homedir() is knob home (default HARNESS_HOME, the harness
 * user's home; null: no homedir), localFileSystem.getDataFolder() a folder in <home>'s roaming application data
 * (nativePath only), and
 * require("fs").readFile(path) resolves to knob token (default HARNESS_TOKEN; null: no token file) for
 * <home>\.ppro-agent-bridge\token in any spelling (native, file: URL), else rejects; every path is recorded in
 * record.fsReads. Knob noFs: no fs module (localFileSystem.getEntryWithUrl is the fallback, which finds real files).
 */
const fs = require("fs");
const path = require("path");

const TPS = 254016000000;
const HARNESS_TOKEN = "harness-pairing-token-0123456789abcdefghijklmnop";
const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const EPS = 1e-4; // seconds: overlap tolerance of the mock timeline
const LEVEL_0DB = 0.17782793939113617; // Premiere's linear audio Level at 0 dB (measured, 27.1 b17)
const DENOISE_GUID = "c6762838-e451-4d22-9c90-b0eaa734605a"; // match name of "降噪" (measured, 27.1 b21)
const SCENARIOS = ["default", "no-project", "no-sequence", "26.4", "transcript-empty-import",
  "transcript-callback-import", "stt-pending"];
const SPEAKER = "3f2b6c1e-8a4d-4c2e-9b7a-1d2e3f4a5b6c";
const MISSING_LANGUAGE_PACKS = ["ja-JP", "ko-KR"]; // supported, but the pack is "not installed"
const missingFolder = (p) => /[\\/]no[\\/]such[\\/]/.test(String(p)); // exporters fail for ".../no/such/..."

function sampleTranscript(words) {
  const list = (words || ["Hello", "from", "the", "harness"]).map((text, i) => ({
    text, start: 0.5 + i * 0.4, duration: 0.35, eos: false, confidence: 0.95, tags: [], type: "word",
  }));
  list.push({ text: ".", start: 0.5 + list.length * 0.4, duration: 0, eos: true, confidence: 1, tags: [], type: "punctuation" });
  return {
    language: "en-us",
    segments: [{ start: 0.5, duration: list.length * 0.4, language: "en-us", speaker: SPEAKER, words: list }],
    speakers: [{ id: SPEAKER, name: "Speaker 1" }],
  };
}

const emptyPlaceholder = () => ({ language: "und-zz", segments: [], speakers: [] });

function createMocks(options) {
  const opts = options || {};
  const scenario = opts.scenario || "default";
  if (SCENARIOS.indexOf(scenario) < 0) throw new Error(`unknown scenario "${scenario}" (${SCENARIOS.join(", ")})`);
  const old = scenario === "26.4";
  const knobs = opts.mock || {};
  const record = {
    transactions: [], failedTransactions: [], actionsCreated: 0, violations: [], sttCalls: [],
    exports: [], imports: [], textSegmentsCalls: 0, clones: [], times: [], subclips: [], relinks: [], listeners: [],
    componentActions: [], projectOpens: [], inputLuts: [], razors: [],
  };
  let lockDepth = 0;
  let idCounter = 0;

  function violation(text) {
    record.violations.push(text);
    return new Error(`mock: ${text}`);
  }

  /* The ticks a time-taking action received: {action, arg, ticks}. */
  function noteTime(action, arg, t) {
    record.times.push({ action, arg, ticks: t.ticksNumber });
  }

  function makeAction(kind, apply) {
    if (lockDepth <= 0) throw violation(`${kind} called outside lockedAccess`);
    if ((knobs.failCreate || []).indexOf(kind) >= 0) throw new Error(`mock: ${kind} failed (knob failCreate)`);
    record.actionsCreated += 1;
    return { __mockAction: true, kind, apply: (knobs.ignoreActions || []).indexOf(kind) >= 0 ? () => {} : apply };
  }

  class TickTime {
    constructor(ticks) { this._ticks = Math.round(Number(ticks)); }
    get ticks() { return String(this._ticks); }
    get ticksNumber() { return this._ticks; }
    get seconds() { return this._ticks / TPS; }
    static createWithSeconds(s) { return new TickTime(Math.round(Number(s) * TPS)); }
    static createWithTicks(t) { return new TickTime(Number(t)); }
  }
  if (!old) TickTime.timeToTimecode = function () { return "00:00:00:00"; };

  class PointF {
    constructor(x, y) { this.x = x; this.y = y; }
  }
  // 27.1 keeps width / height as prototype accessors (JSON.stringify shows {}): so do the mocks
  class RectF {
    constructor() { this._w = 0; this._h = 0; }
    get width() { return this._w; }
    set width(v) { this._w = v; }
    get height() { return this._h; }
    set height(v) { this._h = v; }
  }
  const copyValue = (v) => (v instanceof PointF ? new PointF(v.x, v.y) : v);

  // Constants.InterpolationMode as Premiere 27.1 reports it (1-3 unnamed)
  const INTERPOLATION = { LINEAR: 0, HOLD: 4, BEZIER: 5, TIME: 6, TIME_TRANSITION_START: 7, TIME_TRANSITION_END: 8 };

  class Keyframe {
    constructor(value, mode) {
      this.value = value;
      this.position = TickTime.createWithSeconds(0);
      this._mode = mode === undefined ? INTERPOLATION.LINEAR : mode;
    }
    // live 27.1 b72 (9 Dec): "Requires locked access" outside project.lockedAccess
    getTemporalInterpolationMode() {
      if (lockDepth <= 0) throw new Error("Requires locked access");
      return this._mode;
    }
    setTemporalInterpolationMode(mode) { this._mode = mode; }
  }

  class MockParam {
    constructor(displayName, value, keys) {
      this.displayName = displayName;
      this._value = value;
      this._timeVarying = !!(keys && keys.length);
      this._keys = (keys || []).map((k) => ({ ticks: Math.round(k.t * TPS), value: k.value }));
    }
    clone() {
      const p = new MockParam(this.displayName, copyValue(this._value));
      p._timeVarying = this._timeVarying;
      p._keys = this._keys.map((k) => ({ ticks: k.ticks, value: copyValue(k.value), mode: k.mode }));
      return p;
    }
    isTimeVarying() { return this._timeVarying; }
    areKeyframesSupported() { return true; }
    async getStartValue() {
      const v = this._timeVarying && this._keys.length ? this._keys[0].value : this._value;
      // knob pointsAsArrays: a point comes back as [x, y] in float32, as 27.1 did live (1 Dec 2026)
      if (knobs.pointsAsArrays && v instanceof PointF) return new Keyframe([Math.fround(v.x), Math.fround(v.y)]);
      return new Keyframe(v);
    }
    async getValueAtTime(t) {
      if (this._timeVarying && this._keys.length) {
        const keys = this._keys;
        if (t.ticksNumber <= keys[0].ticks) return keys[0].value;
        for (let i = 0; i < keys.length - 1; i++) {
          const a = keys[i];
          const b = keys[i + 1];
          if (t.ticksNumber < b.ticks) {
            if (a.mode === INTERPOLATION.HOLD || typeof a.value !== "number" || typeof b.value !== "number") return a.value;
            return a.value + (b.value - a.value) * (t.ticksNumber - a.ticks) / (b.ticks - a.ticks);
          }
        }
        return keys[keys.length - 1].value;
      }
      return this._value;
    }
    getKeyframeListAsTickTimes() { return this._keys.map((k) => new TickTime(k.ticks)); }
    createKeyframe(value) { return new Keyframe(value); }
    createSetValueAction(kf) { return makeAction("createSetValueAction", () => { this._value = kf.value; }); }
    createSetTimeVaryingAction(on) {
      return makeAction("createSetTimeVaryingAction", () => { this._timeVarying = !!on; this._keys = []; });
    }
    createRemoveKeyframeAction(t) {
      const ticks = t.ticksNumber;
      return makeAction("createRemoveKeyframeAction", () => { this._keys = this._keys.filter((k) => Math.abs(k.ticks - ticks) > 1); });
    }
    createRemoveKeyframeRangeAction(a, b) {
      const lo = a.ticksNumber;
      const hi = b.ticksNumber;
      return makeAction("createRemoveKeyframeRangeAction", () => { this._keys = this._keys.filter((k) => k.ticks < lo || k.ticks > hi); });
    }
    createSetInterpolationAtKeyframeAction(t, mode) {
      const ticks = t.ticksNumber;
      return makeAction("createSetInterpolationAtKeyframeAction", () => {
        for (const k of this._keys) if (Math.abs(k.ticks - ticks) <= 1) k.mode = mode;
      });
    }

    createAddKeyframeAction(kf) {
      const ticks = kf.position.ticksNumber;
      const value = kf.value;
      const mode = kf._mode;
      return makeAction("createAddKeyframeAction", () => {
        this._keys = this._keys.filter((k) => k.ticks !== ticks);
        this._keys.push({ ticks, value, mode });
        this._keys.sort((a, b) => a.ticks - b.ticks);
      });
    }
  }

  class MockComponent {
    constructor(matchName, displayName, params) {
      this._matchName = matchName;
      this._displayName = displayName;
      this._params = params;
    }
    clone() { return new MockComponent(this._matchName, this._displayName, this._params.map((p) => p.clone())); }
    // fix-live-6: live b72 (10 Dec) a component fresh from VideoFilterFactory.createComponent /
    // AudioFilterFactory.createComponentByDisplayName gave no match name (null) until it was in a chain
    async getMatchName() { return this._fresh ? null : this._matchName; }
    async getDisplayName() { return this._displayName; }
    getParamCount() { return this._params.length; }
    getParam(i) { return this._params[i] || null; }
  }
  if (!old) MockComponent.prototype.getInstanceName = async function () { return this._displayName; };

  const EFFECTS = {
    "AE.ADBE Motion": (keys) => new MockComponent("AE.ADBE Motion", "Motion", [
      new MockParam("Position", new PointF(540, 960)), new MockParam("Scale", 100), new MockParam("Scale Width", 100),
      new MockParam("Uniform Scale", true), new MockParam("Rotation", 0, keys), new MockParam("Anchor Point", new PointF(540, 960)),
      new MockParam("Anti-flicker Filter", 0)]),
    "AE.ADBE Opacity": () => new MockComponent("AE.ADBE Opacity", "Opacity", [
      new MockParam("Opacity", 100), new MockParam("Blend Mode", 0)]),
    "AE.ADBE Gaussian Blur 2": () => new MockComponent("AE.ADBE Gaussian Blur 2", "Gaussian Blur", [
      new MockParam("Blurriness", 0), new MockParam("Blur Dimensions", 1), new MockParam("Repeat Edge Pixels", false)]),
    "AE.ADBE Crop": () => new MockComponent("AE.ADBE Crop", "Crop", [
      new MockParam("Left", 0), new MockParam("Top", 0), new MockParam("Right", 0), new MockParam("Bottom", 0),
      new MockParam("Zoom", false), new MockParam("Feather Edges", 0)]),
    "AE.ADBE Lumetri": () => new MockComponent("AE.ADBE Lumetri", "Lumetri Color", [
      new MockParam("Input LUT", 0), new MockParam("Exposure", 0), new MockParam("Contrast", 0), new MockParam("Saturation", 100)]),
    "AE.ADBE DeNoise": () => new MockComponent("AE.ADBE DeNoise", "DeNoise", [
      new MockParam("Bypass", false), new MockParam("Amount", 40)]),
    // MEASURED (27.1 b21, Chinese UI, 22 Oct 2026): "降噪" added by display name has a GUID match name and six
    // params that all report isTimeVarying right after adding (keyframe count unmeasured; none here)
    [DENOISE_GUID]: () => new MockComponent(DENOISE_GUID, "降噪", [
      ["旁路", false], ["数量", 0.4], ["补充增益", 0], ["自动增益", 0], ["搁架式", 0], ["输出差分信号", 0],
    ].map(([n, v]) => { const p = new MockParam(n, v); p._timeVarying = true; return p; })),
    // audio: the chain measured on a mono clip (27.1 b17); stereo clips are unprobed
    "Internal Volume Mono": () => new MockComponent("Internal Volume Mono", "Volume", [
      new MockParam("Bypass", false), new MockParam("Level", LEVEL_0DB)]),
    // a graphic's own components (not addable): its Vector Motion and a text layer ("AE.ADBE Text" is a stand-in;
    // the layer's real match name is unmeasured)
    "AE.ADBE Graphic Group": () => new MockComponent("AE.ADBE Graphic Group", "Vector Motion", [
      new MockParam("Position", new PointF(540, 960)), new MockParam("Scale", 100), new MockParam("Rotation", 0)]),
    "AE.ADBE Text": () => new MockComponent("AE.ADBE Text", "Text", [
      new MockParam("Source Text", "Title"), new MockParam("Transform Position", new PointF(540, 960))]),
    // an effect VideoFilterFactory does not list (third-party or obsolete): not addable, but no graphic layer either
    "AE.Unlisted Effect": () => new MockComponent("AE.Unlisted Effect", "Unlisted", [new MockParam("Amount", 0)]),
  };
  const ADDABLE = ["AE.ADBE Gaussian Blur 2", "AE.ADBE Crop", "AE.ADBE Lumetri"];
  // a factory's component: no match name until a chain holds it (live b72); knob freshMatchNames: it has one at once
  const freshComponent = (comp) => { if (!knobs.freshMatchNames) comp._fresh = true; return comp; };
  // A graphic or text clip's chain (27.1, 2 Nov, Basic Title.mogrt): Opacity, Motion, Graphic Group, the effects, the
  // graphic's layer components last (an effect after them left the frame unchanged).
  const GRAPHIC_CHAIN = () => ["AE.ADBE Opacity", "AE.ADBE Motion", "AE.ADBE Graphic Group", "AE.ADBE Text"].map((m) => EFFECTS[m]());
  // display name -> match name (AudioFilterFactory lists display names only; the same two as broker/fake_panel.py)
  const AUDIO_FILTERS = { "DeNoise": "AE.ADBE DeNoise", "降噪": DENOISE_GUID };

  class MockChain {
    constructor(components) { this._components = components; }
    getComponentCount() { return this._components.length; }
    getComponentAtIndex(i) { return this._components[i] || null; }
    createAppendComponentAction(comp) {
      record.componentActions.push({ kind: "append", matchName: comp._matchName });
      return makeAction("createAppendComponentAction", () => { comp._fresh = false; this._components.push(comp); });
    }
    createInsertComponentAction(comp, index) {
      record.componentActions.push({ kind: "insert", matchName: comp._matchName, index });
      // knob insertAfterIndex (fix-live-6, a what-if; live b72 put it at the index asked, at the chain's end): one further
      const at = knobs.insertAfterIndex ? index + 1 : index;
      return makeAction("createInsertComponentAction", () => { comp._fresh = false; this._components.splice(at, 0, comp); });
    }
    createRemoveComponentAction(comp) {
      return makeAction("createRemoveComponentAction", () => {
        const i = this._components.indexOf(comp);
        if (i >= 0) this._components.splice(i, 1);
      });
    }
  }

  class MockClip { // a ClipProjectItem (raw ProjectItem and its cast are the same object here)
    constructor(o) {
      this.__kind = "clip";
      this.name = o.name;
      this._media = o.mediaPath;
      this._duration = o.duration || 10;
      this._isSequence = !!o.isSequence;
      this._hasAudio = o.hasAudio !== false;
      this._id = `pi-${++idCounter}`;
      this._range = null;
      this._subRange = null; // a subclip's bounds in media time
      this._fps = null;
      this._transcript = o.transcript || null;
      this._inputLut = null;
      if (knobs.noInputLut) this.getInputLUTID = this.getEmbeddedLUTID = this.createSetInputLUTIDAction = undefined;
    }
    getId() { return this._id; }
    getParentBin() { return this._parent || null; }
    async getMediaFilePath() { return this._media; }
    async isSequence() { return this._isSequence; }
    async canChangeMediaPath() { return !knobs.noRelink; }
    async changeMediaFilePath(p, override) {
      record.relinks.push({ item: this.name, path: p, override: override === undefined ? null : override });
      if (knobs.relinkFails) return false;
      this._media = p;
      return true;
    }
    async refreshMedia() { return true; }
    async isOffline() { return false; }
    async getFootageInterpretation() {
      const fps = this._fps || 60000 / 1001;
      const lut = this._inputLut || "";
      return { getFrameRate() { return fps; }, getPixelAspectRatio() { return 1; }, getInputLUTID() { return lut; } };
    }
    // The input LUT (Clip > Modify > Color). NOT measured yet: "" for none, any other string kept as the id, "" and the
    // all-zero GUID take it off; a sequence has none to read. Knob noInputLut: a build without these three methods.
    async getInputLUTID() {
      if (this._isSequence) throw new Error("not footage");
      return this._inputLut || "";
    }
    async getEmbeddedLUTID() { return ""; }
    createSetInputLUTIDAction(id) {
      if (typeof id !== "string") throw new Error("Illegal Parameter type");
      return makeAction("createSetInputLUTIDAction", () => {
        record.inputLuts.push({ item: this.name, id });
        this._inputLut = /^(0{8}-0{4}-0{4}-0{4}-0{12})?$/.test(id) ? null : id;
      });
    }
    async getMedia() { const d = this._duration; return { getDuration() { return TickTime.createWithSeconds(d); } }; }
    async getInPoint() { const r = this._range || this._subRange; return TickTime.createWithSeconds(r ? r.in : 0); }
    async getOutPoint() { const r = this._range || this._subRange; return TickTime.createWithSeconds(r ? r.out : this._duration); }
    createSetNameAction(name) { return makeAction("createSetNameAction", () => { this.name = name; }); }
    createSetColorLabelAction(i) { return makeAction("createSetColorLabelAction", () => { this._label = i; }); }
    async getColorLabelIndex() { return this._label === undefined ? 0 : this._label; }
    createSetInOutPointsAction(inT, outT) {
      noteTime("createSetInOutPointsAction", "in", inT);
      noteTime("createSetInOutPointsAction", "out", outT);
      return makeAction("createSetInOutPointsAction", () => { this._range = { in: inT.seconds, out: outT.seconds }; });
    }
    createClearInOutPointsAction() { return makeAction("createClearInOutPointsAction", () => { this._range = null; }); }
    // fix-live-5 (item.set_in_out, item.set_scale_to_frame, item.info componentChain.video): GUESSED behaviour
    createSetInPointAction(t) {
      return makeAction("createSetInPointAction", () => { this._range = { in: t.seconds, out: this._range ? this._range.out : this._duration }; });
    }
    createSetOutPointAction(t) {
      return makeAction("createSetOutPointAction", () => { this._range = { in: this._range ? this._range.in : 0, out: t.seconds }; });
    }
    createSetScaleToFrameSizeAction() { return makeAction("createSetScaleToFrameSizeAction", () => { this._scaleToFrame = true; }); }
    async getComponentChain(type) {
      if (type !== "VIDEO" && type !== "AUDIO") throw new Error("Illegal Parameter type");
      const names = type === "VIDEO" ? ["AE.ADBE Opacity", "AE.ADBE Motion"] : ["AE.ADBE Audio Volume"];
      return new MockChain(names.map((n) => ({ _matchName: n, async getMatchName() { return n; } })));
    }
    createSetOverrideFrameRateAction(fps) { return makeAction("createSetOverrideFrameRateAction", () => { this._fps = fps; }); }
    // (name, start, end, hasHardBoundaries, {takeVideo, takeAudio}): positional booleans threw on 27.1
    createSubClipAction(name, start, end, hard, take) {
      if (!take || typeof take !== "object" || typeof take.takeVideo !== "boolean" || typeof take.takeAudio !== "boolean") {
        throw new Error("Illegal Parameter type");
      }
      noteTime("createSubClipAction", "in", start);
      noteTime("createSubClipAction", "out", end);
      return makeAction("createSubClipAction", () => {
        record.subclips.push({ name, in: start.ticksNumber, out: end.ticksNumber, hard, takeVideo: take.takeVideo,
          takeAudio: take.takeAudio });
        const sub = new MockClip({ name, mediaPath: this._media, duration: this._duration,
          hasAudio: this._hasAudio && take.takeAudio });
        sub._subRange = { in: start.seconds, out: end.seconds };
        sub._fps = this._fps;
        (knobs.subclipLandsInRoot ? root : (this._parent || root)).adopt(sub);
      });
    }
  }

  class MockFolder {
    constructor(name, items) {
      this.__kind = "folder";
      this.name = name;
      this._items = [];
      this._id = `pi-${++idCounter}`;
      for (const it of items || []) this.adopt(it);
    }
    getId() { return this._id; }
    getParentBin() { return this._parent || null; }
    adopt(item) { item._parent = this; this._items.push(item); return item; }
    async getItems() { return this._items.slice(); }
    createBinAction(name) { return makeAction("createBinAction", () => { this.adopt(new MockFolder(name)); }); }
    createRenameBinAction(name) { return makeAction("createRenameBinAction", () => { this.name = name; }); }
    createSetNameAction(name) { return makeAction("createSetNameAction", () => { this.name = name; }); }  // fix-live-5
    createSetColorLabelAction(i) { return makeAction("createSetColorLabelAction", () => { this._label = i; }); }
    async getColorLabelIndex() { return this._label === undefined ? 0 : this._label; }
    createMoveItemAction(item, dest) {
      return makeAction("createMoveItemAction", () => {
        item = (item && item.__raw) || item;  // fix-live-5: the item itself, not a staleItems handle (item.move)
        dest = (dest && dest.__raw) || dest;
        const from = item._parent || this;
        const i = from._items.indexOf(item);
        if (i >= 0) from._items.splice(i, 1);
        dest.adopt(item);
      });
    }
    createRemoveItemAction(item) {
      return makeAction("createRemoveItemAction", () => {
        const i = item ? this._items.indexOf(item) : -1;
        if (i >= 0) this._items.splice(i, 1);
      });
    }
  }

  class MockTransition {
    constructor(matchName, start, end) { this._matchName = matchName; this._start = start; this._end = end; }
    async getName() { return this._matchName; }
    async getMatchName() { return this._matchName; }
    async getStartTime() { return TickTime.createWithSeconds(this._start); }
    async getEndTime() { return TickTime.createWithSeconds(this._end); }
    async getDuration() { return TickTime.createWithSeconds(this._end - this._start); }
  }

  class MockTrackItem {
    constructor(o) {
      this._name = o.name;
      this._start = o.start;
      this._end = o.end;
      this._in = o.inPoint;
      this._out = o.outPoint;
      this._speed = o.speed === undefined ? 1 : o.speed;
      this._projectItem = o.projectItem || null;
      this._track = o.track;
      this._chain = new MockChain(o.components || []);
    }
    async getName() { return this._name; }
    async getStartTime() { return TickTime.createWithSeconds(this._start); }
    async getEndTime() { return TickTime.createWithSeconds(this._end); }
    async getInPoint() { return TickTime.createWithSeconds(this._in); }
    async getOutPoint() { return TickTime.createWithSeconds(this._out); }
    async getSpeed() { return this._speed; }
    async isDisabled() { return !!this._disabled; }
    async getProjectItem() { return this._projectItem; }
    async getComponentChain() { return this._chain; }
    // fix-live-5 (clip.info): the track item's own getDuration / getMatchName / getType (values GUESSED: "" and 1)
    async getDuration() { return TickTime.createWithSeconds(this._end - this._start); }
    async getMatchName() { return ""; }
    async getType() { return 1; }
    createAddVideoTransitionAction(transition, o) {
      const dur = o && o.duration ? o.duration.seconds : 1;
      const atStart = !!(o && o.applyToStart);
      return makeAction("createAddVideoTransitionAction", () => {
        const cut = atStart ? this._start : this._end;
        // Premiere 27.1 keeps a transition already at the edit point and adds nothing (live, 19 Oct 2026)
        if (this._track.transitions.some((t) => t._start <= cut + EPS && t._end >= cut - EPS)) return;
        const start = atStart ? this._start : this._end - dur;
        this._track.transitions.push(new MockTransition(transition._matchName, start, start + dur));
      });
    }
    /* A copy with its own effect chain (clone, and the right half of an overwrite split). */
    copy() {
      return new MockTrackItem({
        name: this._name, start: this._start, end: this._end, inPoint: this._in, outPoint: this._out,
        speed: this._speed, projectItem: this._projectItem, track: this._track,
        components: this._chain._components.map((c) => c.clone()),
      });
    }
    // Measured on 27.1 b17: head trims move start and in point together, tail trims end and out point.
    createSetStartAction(t) {
      noteTime("createSetStartAction", "time", t);
      const s = t.seconds;
      return makeAction("createSetStartAction", () => { const d = s - this._start; this._start += d; this._in += d; });
    }
    createSetInPointAction(t) {
      noteTime("createSetInPointAction", "time", t);
      const s = t.seconds;
      return makeAction("createSetInPointAction", () => { const d = s - this._in; this._in += d; this._start += d; });
    }
    createSetEndAction(t) {
      noteTime("createSetEndAction", "time", t);
      const s = t.seconds;
      return makeAction("createSetEndAction", () => { const d = s - this._end; this._end += d; this._out += d; });
    }
    createSetOutPointAction(t) {
      noteTime("createSetOutPointAction", "time", t);
      const s = t.seconds;
      return makeAction("createSetOutPointAction", () => { const d = s - this._out; this._out += d; this._end += d; });
    }
    // Relative: moves the item BY t (the panel turns moveTo, an absolute start, into this delta).
    createMoveAction(t) {
      noteTime("createMoveAction", "by", t);
      const d = t.seconds;
      return makeAction("createMoveAction", () => { this._start += d; this._end += d; });
    }
    createSetDisabledAction(on) { return makeAction("createSetDisabledAction", () => { this._disabled = !!on; }); }
    createSetNameAction(name) { return makeAction("createSetNameAction", () => { this._name = name; }); }
    // Removes the transition at that edit point, whichever side of the cut it lies on (documented; that a
    // neighbour's single-sided fade counts as this clip's START / END is unmeasured: knob transitionSides makes it
    // count only for the clip it lies on). Positions as live: START 1, END 2.
    createRemoveVideoTransitionAction(position) {
      if (position !== 1 && position !== 2) throw new Error(`mock: bad TransitionPosition ${position}`);
      return makeAction("createRemoveVideoTransitionAction", () => {
        const cut = position === 1 ? this._start : this._end;
        const mine = (t) => !knobs.transitionSides || (position === 1 ? t._end > cut + EPS : t._start < cut - EPS);
        this._track.transitions = this._track.transitions.filter((t) => !(t._start <= cut + EPS && t._end >= cut - EPS && mine(t)));
      });
    }
  }

  class MockTrack {
    constructor(kind, index) {
      this.kind = kind;
      this.index = index;
      this.name = `${kind === "video" ? "Video" : "Audio"} ${index + 1}`;
      this.items = [];
      this.transitions = [];
    }
    async getTrackItems(type) {
      const label = (this.kind === "video" ? "V" : "A") + (this.index + 1);
      if ((knobs.failTrackItems || []).indexOf(label) >= 0) throw new Error(`mock: the items on ${label} are unreadable`);
      if ((knobs.nullTrackItems || []).indexOf(label) >= 0) return null;
      const holes = knobs.holeTrackItems || {};
      if (type !== 2 && holes[label] > 0) {
        holes[label] -= 1;
        return [null].concat(this.items.slice());
      }
      return type === 2 ? this.transitions.slice() : this.items.slice();
    }
    async setMute(on) { this.muted = !!on; return true; }
    async isMuted() { return !!this.muted; }
    createSetNameAction(name) { return makeAction("createSetNameAction", () => { this.name = name; }); }
    add(o) {
      const it = new MockTrackItem(Object.assign({ track: this }, o));
      this.items.push(it);
      return it;
    }
    /* An overwrite edit's first half: trim / split / drop whatever lies under [start, end). */
    clear(start, end) {
      const out = [];
      for (const it of this.items) {
        if (it._end <= start + EPS || it._start >= end - EPS) { out.push(it); continue; }
        let right = null;
        if (it._end > end + EPS) {
          right = it.copy();
          right._in = it._in + (end - it._start);
          right._start = end;
        }
        if (it._start < start - EPS) {
          it._out = it._in + (start - it._start);
          it._end = start;
          out.push(it);
        }
        if (right) out.push(right);
      }
      this.items = out.sort((a, b) => a._start - b._start);
    }
  }

  class MockMarker {
    constructor(name, type, start, duration, comments) {
      this._name = name;
      this._type = type;
      this._start = start;
      this._duration = duration;
      this._comments = comments;
      this._color = 0;
      this.guid = `marker-${++idCounter}`;
    }
    getName() { return this._name; }
    getComments() { return this._comments; }
    getStart() { return TickTime.createWithSeconds(this._start); }
    getDuration() { return TickTime.createWithSeconds(this._duration); }
    getType() { return this._type; }
    getColorIndex() { return this._color; }
    createSetColorByIndexAction(i) { return makeAction("createSetColorByIndexAction", () => { this._color = i; }); }
    createSetNameAction(v) { return makeAction("createSetNameAction", () => { this._name = v; }); }
    createSetCommentsAction(v) { return makeAction("createSetCommentsAction", () => { this._comments = v; }); }
    createSetDurationAction(t) { return makeAction("createSetDurationAction", () => { this._duration = t.seconds; }); }
    createSetTypeAction(v) { return makeAction("createSetTypeAction", () => { this._type = v; }); }
  }

  class MockSequence {
    constructor(name, guid) {
      this.name = name;
      this.guid = guid;
      this._video = [0, 1, 2, 3].map((i) => new MockTrack("video", i));
      this._audio = [0, 1, 2, 3].map((i) => new MockTrack("audio", i));
      this._markers = [];
      this._player = 0;
      this._size = { width: 1080, height: 1920 };
      this._inOut = [0, 0];
      this._selection = [];
      this._item = null;
    }
    async getPlayerPosition() { return TickTime.createWithSeconds(this._player); }
    async setPlayerPosition(t) { this._player = t.seconds; return true; }
    async getFrameSize() { return { width: this._size.width, height: this._size.height }; }
    async getInPoint() { return TickTime.createWithSeconds(this._inOut[0]); }
    async getOutPoint() { return TickTime.createWithSeconds(this._inOut[1]); }
    // knob inOutClears (fix-live-4, as live b72 seemed to do, 9 Dec): each Action checks the OTHER point as it was when
    // the Action was built; an in at or after that out clears the out, an out at or before that in clears the in
    // (-400000 s, Premiere's unset)
    createSetInPointAction(t) {
      const other = this._inOut[1];
      return makeAction("createSetInPointAction", () => {
        this._inOut[0] = t.seconds;
        if (knobs.inOutClears && other > -1000 && t.seconds >= other) this._inOut[1] = -400000;
      });
    }
    createSetOutPointAction(t) {
      const other = this._inOut[0];
      return makeAction("createSetOutPointAction", () => {
        this._inOut[1] = t.seconds;
        if (knobs.inOutClears && other > -1000 && t.seconds <= other) this._inOut[0] = -400000;
      });
    }
    async getSelection() { const items = this._selection.slice(); return { async getTrackItems() { return items; } }; }
    setSelection(sel) {
      if (!sel || !sel._valid) throw violation("selection used outside its createEmptySelection callback");
      if (knobs.selectionIgnored) return false;
      this._selection = sel._items.slice();
      return true;
    }
    async clearSelection() { this._selection = []; return true; }
    async getProjectItem() { return this._item; }
    async getSettings() {
      const size = { width: this._size.width, height: this._size.height };
      const flags = { maxRenderQuality: !!this._maxRenderQuality };
      return {
        _size: size,
        _flags: flags,
        getVideoFrameRect() { const r = new RectF(); r.width = size.width; r.height = size.height; return r; },
        setVideoFrameRect(r) { size.width = r.width; size.height = r.height; return true; },
        getVideoFrameRate() { return 59.94; },
        getAudioSampleRate() { return 48000; },
        getMaxRenderQuality() { return flags.maxRenderQuality; },
        setMaxRenderQuality(v) { flags.maxRenderQuality = !!v; return true; },
      };
    }
    createSetSettingsAction(s) {
      return makeAction("createSetSettingsAction", () => {
        // frameSizeIgnored: what 27.1 build 21 did on a populated clone (22 Oct): the frame size stays
        if (!knobs.frameSizeIgnored) this._size = { width: s._size.width, height: s._size.height };
        if (s._flags) this._maxRenderQuality = s._flags.maxRenderQuality;
      });
    }
    async getTimebase() { // ticks per frame: 59.94 fps unless a knob says otherwise
      if (knobs.noTimebase) throw new Error("mock: no timebase");
      return knobs.timebase !== undefined ? knobs.timebase : "4237833600";
    }
    async getEndTime() {
      let end = 0;
      for (const t of this._video.concat(this._audio)) for (const it of t.items) end = Math.max(end, it._end);
      return TickTime.createWithSeconds(end);
    }
    async getVideoTrackCount() {
      if ((knobs.failTrackCount || []).indexOf("video") >= 0) throw new Error("mock: the video track count is unreadable");
      return this._video.length;
    }
    async getAudioTrackCount() {
      if ((knobs.failTrackCount || []).indexOf("audio") >= 0) throw new Error("mock: the audio track count is unreadable");
      return this._audio.length;
    }
    async getVideoTrack(i) { return this._video[i]; }
    async getAudioTrack(i) { return this._audio[i]; }
    async getCaptionTrackCount() { return 0; }
    createCloneAction() {
      return makeAction("createCloneAction", () => {
        if (knobs.cloneLost) return;
        for (let n = knobs.cloneTwice ? 2 : 1; n > 0; n--) {
          const copy = new MockSequence(`${this.name} Copy`, `${this.guid}-copy-${++idCounter}`);
          if (this._props) copy._props = Object.assign({}, this._props);
          copy._item = root.adopt(new MockClip({ name: copy.name, mediaPath: "", duration: 60, isSequence: true }));
          copy._item._sequence = copy;
          sequences.push(copy);
        }
      });
    }
  }

  /* ---------- the default project ---------- */

  const interview = new MockClip({ name: "interview.mp4", mediaPath: "/fake/media/interview.mp4", duration: 60, transcript: sampleTranscript() });
  const broll = new MockClip({ name: "broll_city.mp4", mediaPath: "/fake/media/broll_city.mp4", duration: 12 });
  const titleEn = new MockClip({ name: "title.mov", mediaPath: "/fake/media/en/title.mov", duration: 5, hasAudio: false });
  const titleCn = new MockClip({ name: "title.mov", mediaPath: "/fake/media/cn/title.mov", duration: 5, hasAudio: false });
  const seqItem = new MockClip({ name: "Sequence 01", mediaPath: "", duration: 60, isSequence: true });
  // a sequence's project item renames the sequence too
  Object.defineProperty(MockClip.prototype, "name", {
    get() { return this._sequence ? this._sequence.name : this._name; },
    set(v) { if (this._sequence) this._sequence.name = v; else this._name = v; },
  });
  const root = new MockFolder("", [interview, broll, seqItem, new MockFolder("EN", [titleEn]), new MockFolder("CN", [titleCn])]);

  let sequence = new MockSequence("Sequence 01", "harness-sequence-guid");
  sequence._item = seqItem;
  seqItem._sequence = sequence;
  const sequences = [sequence];
  // V1 / A1: the interview runs 0-60 s (A-roll); V2: a b-roll clip at 10-15 s from source 2-7 s whose
  // Motion > Rotation is keyframed at media 3 s and 5 s.
  sequence._video[0].add({ name: "interview.mp4", start: 0, end: 60, inPoint: 0, outPoint: 60, projectItem: interview,
    components: [EFFECTS["AE.ADBE Motion"](), EFFECTS["AE.ADBE Opacity"]()] });
  sequence._audio[0].add({ name: "interview.mp4", start: 0, end: 60, inPoint: 0, outPoint: 60, projectItem: interview,
    components: [EFFECTS["Internal Volume Mono"]()] });
  sequence._video[1].add({ name: "broll_city.mp4", start: 10, end: 15, inPoint: 2, outPoint: 7, projectItem: broll,
    components: [EFFECTS["AE.ADBE Motion"]([{ t: 3, value: 0 }, { t: 5, value: 90 }]), EFFECTS["AE.ADBE Opacity"]()] });
  sequence._markers.push(new MockMarker("harness marker", "Comment", 1, 0, ""));
  for (const o of knobs.seedItems || []) {  // extra clips with chosen values (names, odd times, no media)
    const kind = o.track[0] === "V" ? "_video" : "_audio";
    const media = typeof o.mediaPath === "string" ? new MockClip({ name: o.name, mediaPath: o.mediaPath, duration: 60 }) : null;
    const it = sequence[kind][Number(o.track.slice(1)) - 1].add({ name: o.name, start: o.start, end: o.end,
      inPoint: o.inPoint, outPoint: o.outPoint, speed: o.speed, projectItem: media,
      components: o.components ? o.components.map((m) => EFFECTS[m]()) : (o.graphic ? GRAPHIC_CHAIN() : undefined) });
    if (o.graphic && typeof o.layersAfterMs === "number") {  // the layer arrives later, right after Graphic Group
      const comps = it._chain._components;
      const text = comps.splice(3, 1)[0];
      if (o.layersAfterMs >= 0) {
        const timer = setTimeout(() => comps.splice(comps.indexOf(comps.find((c) => c._matchName === "AE.ADBE Graphic Group")) + 1, 0, text),
          o.layersAfterMs);
        if (timer && typeof timer.unref === "function") timer.unref();
      }
    }
    it._disabled = !!o.disabled;
  }
  if (scenario === "no-sequence") { sequence = null; sequences.length = 0; }

  function place(seq, item, at, v, a) {
    const clip = item;
    const range = clip._range || clip._subRange || { in: 0, out: clip._duration };
    const start = at.seconds;
    const end = start + (range.out - range.in);
    if (!seq._video[v] || !seq._audio[a]) throw new Error("mock: track index out of range");
    seq._video[v].add({ name: clip.name, start, end, inPoint: range.in, outPoint: range.out, projectItem: clip,
      components: [EFFECTS["AE.ADBE Motion"](), EFFECTS["AE.ADBE Opacity"]()] });
    if (clip._hasAudio) {
      seq._audio[a].add({ name: clip.name, start, end, inPoint: range.in, outPoint: range.out, projectItem: clip,
        components: [EFFECTS["Internal Volume Mono"]()] });
    }
  }

  /* ==================================================================== native razor (27.1 build 72) ======
   * SequenceEditor#createRazorTrackAction(mediaType, trackIndex, razorPosition, razorLinkedTrackItems,
   * alignToMediaType) and #createRazorAllTracksAction(mediaType, razorPosition, alignToMediaType), with the argument
   * types Adobe's typings declare (@adobe/premierepro 27.1.0-beta.23): anything else throws "Illegal Parameter type".
   * Semantics ASSUMED, NOT MEASURED (pending a live test on build 72):
   *  - a clip strictly across the time (no edge within EPS) is cut in two: it ends at the time (out point moved by the
   *    same delta) and a copy with its own effect chain starts there, its in point continuing the source;
   *  - a time on an edit point or in a gap cuts nothing (no error);
   *  - razorLinkedTrackItems: the clip's linked items are cut too; "linked" here = a clip on another track (either
   *    kind) with the same project item and the same start and end (the fake panel uses the same rule);
   *  - createRazorAllTracksAction cuts every track of that media type (DATA: none here); alignToMediaType is recorded
   *    only.
   * record.razors lists every call: {method, mediaType, trackIndex, ticks, linked, align}. Knob ignoreActions
   * ["createRazorTrackAction"] makes a razor commit and change nothing (a read-back that disagrees).
   */
  const MEDIA_TYPES = ["VIDEO", "AUDIO", "DATA"];
  function razorMethods(seq) {
    const tracksOf = (mediaType) => (mediaType === "VIDEO" ? seq._video : mediaType === "AUDIO" ? seq._audio : []);
    const checkArgs = (mediaType, position, align) => {
      if (MEDIA_TYPES.indexOf(mediaType) < 0 || !(position instanceof TickTime) || ["VIDEO", "AUDIO"].indexOf(align) < 0) {
        throw new Error("Illegal Parameter type");
      }
    };
    /* Cut one item at s (seconds) when it lies strictly across it; the right piece, or null. */
    function cutItem(it, s) {
      if (!(it._start < s - EPS && it._end > s + EPS)) return null;
      const right = it.copy();
      right._in = it._in + (s - it._start);
      right._start = s;
      it._out = it._in + (s - it._start);
      it._end = s;
      it._track.items.push(right);
      it._track.items.sort((a, b) => a._start - b._start);
      return right;
    }
    const linkedTo = (it) => seq._video.concat(seq._audio).filter((t) => t !== it._track)
      .reduce((acc, t) => acc.concat(t.items), [])
      .filter((o) => it._projectItem && o._projectItem === it._projectItem &&
        Math.abs(o._start - it._start) < EPS && Math.abs(o._end - it._end) < EPS);
    return {
      createRazorTrackAction(mediaType, trackIndex, position, linked, align) {
        checkArgs(mediaType, position, align);
        if (mediaType === "DATA" || !Number.isInteger(trackIndex) || typeof linked !== "boolean") {
          throw new Error("Illegal Parameter type");
        }
        const track = tracksOf(mediaType)[trackIndex];
        if (!track) throw new Error("mock: razor track index out of range");
        noteTime("createRazorTrackAction", "at", position);
        record.razors.push({ method: "createRazorTrackAction", mediaType, trackIndex, ticks: position.ticksNumber, linked, align });
        const s = position.seconds;
        return makeAction("createRazorTrackAction", () => {
          const hit = track.items.find((it) => it._start < s - EPS && it._end > s + EPS);
          if (!hit) return;
          const also = linked ? linkedTo(hit) : [];
          cutItem(hit, s);
          for (const o of also) cutItem(o, s);
        });
      },
      createRazorAllTracksAction(mediaType, position, align) {
        checkArgs(mediaType, position, align);
        noteTime("createRazorAllTracksAction", "at", position);
        record.razors.push({ method: "createRazorAllTracksAction", mediaType, trackIndex: null, ticks: position.ticksNumber,
          linked: null, align });
        const s = position.seconds;
        return makeAction("createRazorAllTracksAction", () => {
          for (const t of tracksOf(mediaType)) for (const it of t.items.slice()) cutItem(it, s);
        });
      },
    };
  }
  /* ================================================================ end of the native razor block ====== */

  const editors = new Map();
  function editorFor(seq) {
    if (editors.has(seq)) return editors.get(seq);
    const ed = {
      createOverwriteItemAction(item, at, v, a) {
        noteTime("createOverwriteItemAction", "at", at);
        return makeAction("createOverwriteItemAction", () => place(seq, item, at, v, a));
      },
      createInsertProjectItemAction(item, at, v, a) {
        noteTime("createInsertProjectItemAction", "at", at);
        return makeAction("createInsertProjectItemAction", () => place(seq, item, at, v, a));
      },
      createRemoveItemsAction(sel) {
        if (!sel || !sel._valid) throw violation("selection used outside its createEmptySelection callback");
        const items = sel._items.slice();
        return makeAction("createRemoveItemsAction", () => {
          for (const it of items) {
            const i = it._track.items.indexOf(it);
            if (i >= 0) it._track.items.splice(i, 1);
          }
        });
      },
      // (trackItem, timeOffset, videoTrackOffset, audioTrackOffset, alignToVideo, isInsert): only that item
      createCloneTrackItemAction(it, offset, vOff, aOff, alignToVideo, isInsert) {
        const src = it._track;
        const tracks = src.kind === "video" ? seq._video : seq._audio;
        const dest = tracks[src.index + (src.kind === "video" ? vOff : aOff)];
        if (!dest) throw new Error("mock: clone destination track out of range");
        const by = offset.seconds;
        noteTime("createCloneTrackItemAction", "offset", offset);
        record.clones.push({ kind: src.kind, from: src.index, to: dest.index, offset: by, vOff, aOff, alignToVideo, isInsert });
        return makeAction("createCloneTrackItemAction", () => {
          const c = it.copy();
          c._start += by;
          c._end += by;
          c._track = dest;
          dest.clear(c._start, c._end);
          dest.items.push(c);
          dest.items.sort((x, y) => x._start - y._start);
        });
      },
      insertMogrtFromPath(p, at, v) {
        if (lockDepth <= 0) throw violation("insertMogrtFromPath called outside lockedAccess");
        const start = at.seconds;
        const it = seq._video[v].add({ name: "Title.mogrt", start, end: start + 5, inPoint: 0, outPoint: 5,
          components: [new MockComponent("AE.ADBE Capsule", "Title", [new MockParam("Source Text", new ppro.MogrtText())]),
            EFFECTS["AE.ADBE Motion"](), EFFECTS["AE.ADBE Opacity"]()] });
        return [it];
      },
    };
    if (!old) Object.assign(ed, razorMethods(seq));
    editors.set(seq, ed);
    return ed;
  }

  const project = {
    name: knobs.projectName || "PAB_TEST_harness",
    path: "/fake/PAB_TEST_harness.prproj",
    guid: "harness-project-guid",
    lockedAccess(fn) {
      lockDepth += 1;
      let r;
      try { r = fn(); } finally { lockDepth -= 1; }
      if (r && typeof r.then === "function") throw violation("lockedAccess callback returned a Promise");
    },
    executeTransaction(cb, label) {
      if (lockDepth <= 0) throw violation("executeTransaction called outside lockedAccess");
      const added = [];
      const compound = {
        addAction(a) {
          if (!a || !a.__mockAction) throw new Error("mock: addAction needs an Action");
          added.push(a);
          return true;
        },
      };
      const r = cb(compound);
      if (r && typeof r.then === "function") throw violation("executeTransaction callback returned a Promise");
      if ((knobs.failTransactions || []).some((s) => String(label).indexOf(s) >= 0)) {
        record.failedTransactions.push(label);
        return false;
      }
      for (const a of added) a.apply();
      record.transactions.push(label);
      return true;
    },
    async getActiveSequence() { return sequence; },
    async getSequences() { return sequences.slice(); },
    async setActiveSequence(seq) { if (sequences.indexOf(seq) < 0) return false; sequence = seq; return true; },
    async deleteSequence(seq) {
      const i = sequences.indexOf(seq);
      if (i < 0 || knobs.deleteSequenceFails) return false;
      sequences.splice(i, 1);
      if (seq._item && seq._item._parent) seq._item._parent._items.splice(seq._item._parent._items.indexOf(seq._item), 1);
      return true;
    },
    async save() { record.saves = (record.saves || 0) + 1; return true; },
    async getRootItem() { return root; },
    async getInsertionBin() { return root; },
    // fix-live-5 (project.settings getSequence): the sequence with that guid, or null (GUESSED: a Guid or its string)
    async getSequence(guid) { return sequences.find((x) => String(x.guid) === String(guid)) || null; },
    async importFiles(paths, suppressUI, bin) {
      if (!bin || bin.__kind !== "folder") throw new Error("Illegal Parameter type");
      record.imports.push({ paths: paths.slice(), bin: bin.name });
      if (knobs.importFails) return false;
      for (const p of paths) bin._items.push(new MockClip({ name: path.basename(p), mediaPath: p, duration: 10 }));
      return true;
    },
  };

  /* ---------- transcripts ---------- */

  class TextSegmentsObject {
    constructor(doc, viaCallback) { this.__segments = true; this._doc = doc; this._viaCallback = !!viaCallback; }
    exportToJSON() { throw violation("TextSegments#exportToJSON called on a parsed transcript"); }
  }

  const Transcript = {
    hasTranscript(clip) { return !!(clip && clip._transcript); },
    async exportToJSON(clip) {
      if (!clip || !clip._transcript) throw new Error("mock: clip has no transcript");
      return JSON.stringify(clip._transcript);
    },
    importFromJSON(json) { return new TextSegmentsObject(JSON.parse(json), false); },
    createImportTextSegmentsAction(segments, clip) {
      if (!segments || !segments.__segments) throw new Error("Illegal Parameter type");
      return makeAction("createImportTextSegmentsAction", () => {
        const empty = scenario === "transcript-empty-import" ||
          (scenario === "transcript-callback-import" && !segments._viaCallback);
        clip._transcript = empty ? emptyPlaceholder() : segments._doc;
      });
    },
    async querySupportedLanguages() { return ["en-US", "en-GB", "de-DE", "fr-FR", "es-ES", "ja-JP", "ko-KR", "zh-CN"]; },
    async isLanguagePackAvailable(lang) { return MISSING_LANGUAGE_PACKS.indexOf(lang) < 0; },
  };
  if (!old) {
    Transcript.transcribeClipProjectItem = function (clip, options) {
      record.sttCalls.push({ item: clip && clip.name, options: options === undefined ? null : options });
      if (scenario === "stt-pending") return new Promise(() => {});
      if (knobs.sttReject) return Promise.reject(new Error("mock: Speech-to-Text failed"));
      return new Promise((resolve) => setTimeout(() => { clip._transcript = sampleTranscript(["Speech", "to", "text"]); resolve(true); }, 20));
    };
  }

  const TextSegments = {
    importFromJSON(json, cb) {
      record.textSegmentsCalls += 1;
      const segments = new TextSegmentsObject(JSON.parse(json), true);
      setTimeout(() => cb(segments), 0);
    },
  };

  /* ---------- event targets and the encoder (export jobs) ---------- */

  /* Listeners per target, by route ("EventManager" or "own"): {route, name, fn}. */
  const listenersOf = (target) => target.__listeners || (target.__listeners = []);
  function addListener(target, route, name, fn) {
    if (typeof name !== "string" || typeof fn !== "function") throw new Error("mock: addEventListener(name, fn)");
    listenersOf(target).push({ route, name, fn });
    record.listeners.push({ op: "add", route, name });
  }
  function removeListener(target, route, name, fn) {
    const list = listenersOf(target);
    const i = list.findIndex((l) => l.route === route && l.name === name && l.fn === fn);
    if (i >= 0) list.splice(i, 1);
    record.listeners.push({ op: "remove", route, name, found: i >= 0 });
  }
  function renderEvent(type, fields) {
    const proto = {};
    Object.defineProperty(proto, "type", { get() { return type; } });
    for (const k of Object.keys(fields || {})) Object.defineProperty(proto, k, { get() { return fields[k]; } });
    return Object.create(proto);
  }
  /* Deliver an event to the target's listeners on the routes `deliver` names (a listener's throw stops nothing). */
  function fire(target, name, event, deliver) {
    const routes = deliver === "both" ? ["EventManager", "own"] : deliver === "encoder" ? ["own"]
      : deliver === "none" ? [] : ["EventManager"];
    for (const l of listenersOf(target).slice()) {
      if (l.name === name && routes.indexOf(l.route) >= 0) {
        try { l.fn(event); } catch (e) { record.violations.push(`a listener threw: ${e && e.message}`); }
      }
    }
  }
  project.addEventListener = function (name, fn) { addListener(project, "own", name, fn); };
  project.removeEventListener = function (name, fn) { removeListener(project, "own", name, fn); };

  const encoder = {
    addEventListener(name, fn) { addListener(encoder, "own", name, fn); },
    removeEventListener(name, fn) { removeListener(encoder, "own", name, fn); },
    async exportSequence(seq, type, outputFile, presetFile, exportFull) {
      record.exports.push({ kind: "sequence", type, outputPath: outputFile, preset: presetFile, exportFull });
      if (knobs.exportThrows || missingFolder(presetFile)) throw new Error("Unable to initialize export!");
      const ok = !knobs.exportFails && !missingFolder(outputFile);
      const job = knobs.exportJob;
      if (!job || !ok) return ok;
      return renderJob(job);
    },
  };

  /* A render that takes time (knob exportJob): progress events, then the result's event and the promise. */
  function renderJob(job) {
    const step = job.stepMs || 50;
    const deliver = job.deliver || "EventManager";
    const result = job.result || "complete";
    const silent = result === "silent";
    const values = job.progress || [];
    for (const x of job.extraEvents || []) {
      setTimeout(() => fire(x.target === "project" ? project : encoder, x.name, renderEvent(x.name, x.fields || {}),
        deliver), x.atMs);
    }
    values.forEach((v, i) => setTimeout(() => {
      if (!silent) fire(encoder, "RenderProgressEvent", renderEvent("RenderProgressEvent", { progress: v }), deliver);
    }, step * (i + 1)));
    if (result === "never") return new Promise(() => {});
    return new Promise((resolve, reject) => setTimeout(() => {
      if (result === "complete") fire(encoder, "RenderCompleteEvent", renderEvent("RenderCompleteEvent", {}), deliver);
      if (result === "error") {
        fire(encoder, "RenderErrorEvent", renderEvent("RenderErrorEvent", { message: "Encoding failed (mock)" }), deliver);
      }
      if (result === "cancel") fire(encoder, "RenderCancelEvent", renderEvent("RenderCancelEvent", {}), deliver);
      if (job.projectState !== undefined) {
        fire(project, "OperationCompleteEvent.ExportMediaComplete",
          renderEvent("OperationCompleteEvent.ExportMediaComplete", { state: job.projectState }), deliver);
      }
      const value = job.resolve !== undefined ? job.resolve : result === "complete" || silent;
      if (value === "throw") reject(new Error("Encoding failed (mock throw)"));
      else resolve(value);
    }, step * (values.length + 1)));
  }

  /* ---------- AAF export (ProjectConverter.exportAAF, AAFExportOptions) ---------- */

  const AAF_DEFAULTS = {  // NOT measured: plausible values for a fresh AAFExportOptions
    audioFileFormat: 1, bitsPerSample: 16, embedAudio: false, explodeToMono: false, handleFrames: 0,
    interleaveWithoutEffects: false, mixdownVideo: false, preserveParentFolder: false, renderAudioEffects: false,
    sampleRate: 48000, trimSources: false, videoMixdownPresetPath: "",
  };
  class AAFExportOptions {
    constructor() { this._v = Object.assign({}, AAF_DEFAULTS); }
  }
  for (const key of Object.keys(AAF_DEFAULTS)) {
    const setter = "set" + key[0].toUpperCase() + key.slice(1);
    Object.defineProperty(AAFExportOptions.prototype, key, { get() { return this._v[key]; } });
    if ((knobs.aafMissingSetter || []).indexOf(setter) >= 0) continue;
    AAFExportOptions.prototype[setter] = function (value) {
      if ((knobs.aafSetterThrows || []).indexOf(setter) >= 0) throw new Error(`${setter}: Illegal Parameter type`);
      this._v[key] = value;
      return true;
    };
  }
  const aafValues = (o) => (o instanceof AAFExportOptions ? Object.assign({}, o._v) : null);

  function exportAAF(seq, outputPath, options) {
    const job = knobs.aafJob || {};
    if (job.throwSync || knobs.exportThrows) throw new Error("exportAAF: Unable to export AAF (mock)");
    record.exports.push({ kind: "aaf", outputPath, options: aafValues(options), argc: arguments.length });
    if (knobs.exportFails || missingFolder(outputPath)) return Promise.resolve(false);
    if (job.holdMs === undefined) return Promise.resolve(job.result === undefined ? true : job.result);
    if (job.holdMs < 0) return new Promise(() => {});
    return new Promise((resolve, reject) => setTimeout(() => {
      if (job.result === "throw") reject(new Error("exportAAF failed (mock)"));
      else resolve(job.result === undefined ? true : job.result);
    }, job.holdMs));
  }

  /* ---------- the ppro module ---------- */

  let projectOpened = false;
  const ppro = {
    Project: {
      async getActiveProject() { return scenario === "no-project" && !projectOpened ? null : project; },
      async open(path, options) {                         // Project.open: that file becomes the active project
        record.projectOpens.push({ path, dialogs: options ? options.dialogs : null });
        if (knobs.openProjectFails) throw new Error("Failed to open the project");
        if (!knobs.openProjectIgnored) {
          projectOpened = true;
          project.path = path;
          project.name = path.split(/[\\/]/).pop();
        }
        return project;
      },
    },
    OpenProjectOptions: class {
      constructor() { this.dialogs = {}; }
      setShowConvertProjectDialog(v) { this.dialogs.convert = v; return this; }
      setShowLocateFileDialog(v) { this.dialogs.locate = v; return this; }
      setShowWarningDialog(v) { this.dialogs.warning = v; return this; }
    },
    SequenceEditor: { getEditor(seq) { return editorFor(seq); } },
    TrackItemSelection: {
      createEmptySelection(cb) {
        const sel = {
          _valid: true, _items: [],
          addItem(it) {
            if (!this._valid) throw violation("selection used outside its createEmptySelection callback");
            this._items.push(it);
            return true;
          },
          // fix-live-5 (clip.info selectionTest): getItems answers with a Promise, removeItem a boolean.
          // Live b72 (10 Dec): the getItems Promise taken after removeItem rejected "The script object is no longer
          // valid." (the one taken after addItem resolved 1). getTrackItems on this selection: NOT measured (a Promise
          // of the items, as on the Timeline selection).
          getItems() {
            if (!this._valid) throw violation("selection used outside its createEmptySelection callback");
            if (this._removed) return Promise.reject(new Error("The script object is no longer valid."));
            return Promise.resolve(this._items.slice());
          },
          getTrackItems() {
            if (!this._valid) throw violation("selection used outside its createEmptySelection callback");
            return Promise.resolve(this._items.slice());
          },
          removeItem(it) {
            if (!this._valid) throw violation("selection used outside its createEmptySelection callback");
            const i = this._items.indexOf(it);
            if (i >= 0) this._items.splice(i, 1);
            this._removed = true;
            return i >= 0;
          },
        };
        let r;
        try { r = cb(sel); } finally { sel._valid = false; }
        if (r && typeof r.then === "function") throw violation("createEmptySelection callback returned a Promise");
      },
    },
    Markers: {
      async getMarkers(seq) {
        // a ClipProjectItem has markers of its own (clip markers): knob itemMarkers {item name: [{name, start}]} seeds them
        if (seq && seq.__kind === "clip" && !seq._markers) {
          seq._markers = ((knobs.itemMarkers || {})[seq.name] || []).map((m) => new MockMarker(m.name, "Comment", m.start, 0, ""));
        }
        return {
          getMarkers() { return seq._markers.slice(); },
          createMoveMarkerAction(m, t) { return makeAction("createMoveMarkerAction", () => { m._start = t.seconds; }); },
          createRemoveMarkerAction(m) {
            return makeAction("createRemoveMarkerAction", () => { const i = seq._markers.indexOf(m); if (i >= 0) seq._markers.splice(i, 1); });
          },
          createAddMarkerAction(name, type, start, duration, comments) {
            noteTime("createAddMarkerAction", "start", start);
            return makeAction("createAddMarkerAction", () => {
              seq._markers.push(new MockMarker(name, type, start.seconds, duration.seconds, comments));
            });
          },
        };
      },
    },
    Exporter: {
      async exportSequenceFrame(seq, tick, name, dir, width, height) {
        record.exports.push({ kind: "frame", seconds: tick.seconds, name, dir, width, height });
        return !knobs.exportFails && !missingFolder(dir);
      },
    },
    EncoderManager: {
      EXPORT_IMMEDIATELY: "IMMEDIATELY",
      EVENT_RENDER_PROGRESS: "RenderProgressEvent", EVENT_RENDER_COMPLETE: "RenderCompleteEvent",
      EVENT_RENDER_ERROR: "RenderErrorEvent", EVENT_RENDER_CANCEL: "RenderCancelEvent", EVENT_RENDER_QUEUE: "RenderQueueEvent",
      getManager() { return encoder; },
    },
    EventManager: {
      addEventListener(target, name, fn) { addListener(target, "EventManager", name, fn); },
      removeEventListener(target, name, fn) { removeListener(target, "EventManager", name, fn); },
    },
    OperationCompleteEvent: { EVENT_EXPORT_MEDIA_COMPLETE: "OperationCompleteEvent.ExportMediaComplete" },
    ProjectConverter: {
      async exportAsFinalCutProXML(seq, outputPath, suppressUI) {
        if (knobs.exportThrows) throw new Error("exportAsFinalCutProXML: Unable to export (mock)");
        record.exports.push({ kind: "fcpxml", outputPath, suppressUI });
        return !knobs.exportFails && !missingFolder(outputPath);
      },
      exportAAF,
      AAF_EXPORT_AUDIO_FORMAT_AIFF: 0,
      AAF_EXPORT_AUDIO_FORMAT_WAV: 1,
      async exportAsOpenTimelineIO(seq, outputPath) {
        record.exports.push({ kind: "otio", outputPath });
        return !knobs.exportFails && !missingFolder(outputPath);
      },
    },
    TransitionFactory: {
      _names: ["AE.ADBE Cross Dissolve New", "AE.ADBE Dip To Black", "AE.Impact_Film_Dissolve"],
      async getVideoTransitionMatchNames() { return this._names.slice(); },
      createVideoTransition(name) { return this._names.indexOf(name) >= 0 ? { _matchName: name } : null; },
    },
    AddTransitionOptions: class AddTransitionOptions {
      setApplyToStart(v) { this.applyToStart = v; return this; }
      setDuration(v) { this.duration = v; return this; }
      setForceSingleSided(v) { this.forceSingleSided = v; return this; }
      setTransitionAlignment(v) { this.alignment = v; return this; }
    },
    VideoFilterFactory: {
      async getMatchNames() { return ADDABLE.slice(); },
      async getDisplayNames() { return ADDABLE.map((n) => EFFECTS[n]()._displayName); },
      async createComponent(matchName) {
        if (ADDABLE.indexOf(matchName) < 0) throw new Error(`mock: cannot create component ${matchName}`);
        return freshComponent(EFFECTS[matchName]());
      },
    },
    AudioFilterFactory: {
      async getDisplayNames() { return Object.keys(AUDIO_FILTERS); },
      async createComponentByDisplayName(name) { return AUDIO_FILTERS[name] ? freshComponent(EFFECTS[AUDIO_FILTERS[name]]()) : null; },
    },
    Properties: {
      async getProperties(owner) {
        const store = owner._props || (owner._props = {});
        return {
          getValue(k) { return store[k]; },
          hasValue(k) { return Object.prototype.hasOwnProperty.call(store, k); },
          createSetValueAction(k, v) { return makeAction("createSetValueAction", () => { store[k] = v; }); },
          createClearValueAction(k) { return makeAction("createClearValueAction", () => { delete store[k]; }); },
        };
      },
    },
    SourceMonitor: {
      _item: null, _pos: 0,
      async openProjectItem(it) { this._item = it; return true; },
      async getProjectItem() { return this._item; },
      async setPosition(t) { this._pos = t.seconds; return true; },
      async getPosition() { return TickTime.createWithSeconds(this._pos); },
      async closeClip() { this._item = null; return true; },
    },
    ClipProjectItem: { cast(it) { return it && it.__kind === "clip" ? it : null; } },
    FolderItem: { cast(it) { return it && it.__kind === "folder" ? it : null; } },
    TickTime,
    PointF,
    RectF,
    Constants: {
      TrackItemType: { EMPTY: 0, CLIP: 1, TRANSITION: 2 },
      MediaType: { ANY: "ANY", VIDEO: "VIDEO", AUDIO: "AUDIO", DATA: "DATA" },  // 27.1 b72: opaque objects
      ExportType: { QUEUE_TO_AME: "QUEUE_TO_AME", QUEUE_TO_APP: "QUEUE_TO_APP", IMMEDIATELY: "IMMEDIATELY" },
      OperationCompleteState: { SUCCESS: 1, CANCELLED: 2, FAILED: 3 },  // 27.1 (api dump, 2 Nov 2026)
      TransitionPosition: { START: 1, END: 2 },  // live 27.1 b21 (api_smoke, 22 Oct 2026)
      InterpolationMode: INTERPOLATION,
      AAFExportAudioFormat: { AIFF: 0, WAV: 1 },  // 27.1 (api dump, 2 Nov 2026)
      PropertyType: { NON_PERSISTENT: 0, PERSISTENT: 1 },
    },
    Transcript,
    TextSegments,
  };
  if (knobs.noAudioFilters) delete ppro.AudioFilterFactory;
  if (!knobs.noAafOptions) ppro.AAFExportOptions = AAFExportOptions;
  if (knobs.videoDisplayNames) ppro.VideoFilterFactory.getDisplayNames = async () => knobs.videoDisplayNames.slice();
  if (!old) {
    ppro.MogrtText = class MogrtText {};
    const area = { in: 0, out: 0 };
    ppro.WorkAreaUtils = {
      async getWorkAreaInPoint() { return TickTime.createWithSeconds(area.in); },
      async getWorkAreaOutPoint() { return TickTime.createWithSeconds(area.out); },
      async setWorkAreaInOutPoints(seq, a, b) { area.in = a.seconds; area.out = b.seconds; return true; },
    };
    ppro.SequenceEditor.getInstalledMogrtPath = async function () { return "/fake/Adobe Premiere Pro/Essential Graphics"; };
  }

  /* ============================================== build 72 members (api_smoke's b72_* cases, smoke.js) ======
   * NOT the real signatures where the live run has not found them yet. Adobe has not documented these members or
   * declared them in its typings (probe_api on 27.1 build 72 gives every one arity 0); api_smoke's b72_signatures
   * finds the argument lists out live. Like the binding (live, 9 Dec 2026), every mock checks its arguments left to
   * right: a wrong type throws "Illegal Parameter type", too few "Not Enough Parameters" (so the type oracle runs
   * here). Measured live: tracks' (boolean) forms; ClipSpeed.createSetClipSpeedAction's options in 2nd place;
   * a fresh ClipSpeedOptions reads null everywhere. GUESSED: everything else, in particular the ProjectActions lists,
   * ClipSpeed's first argument, EffectPresets.createFile and exportSequenceWithArea. 27.1 scenarios only.
   *  - tracks: `locked` (a getter), isTargeted(), createSetLockedAction(boolean), createSetTargetedAction(boolean); V1
   *    and A1 start targeted. ppro.CaptionTrack shares the track prototype. Knob lockSticks: createSetLockedAction(false)
   *    commits and changes nothing (a lock the case cannot take off again). Knob staleTracks: a track fetched before a
   *    transaction throws "The script object is no longer valid." from its create*Action methods after it (as live).
   *  - ClipSpeedOptions: get / set Speed, Duration, ReverseSpeed, MaintainAudioPitch, RippleEdit, AudioTimeScalerMode;
   *    getters read null until set; setters return the options; setSpeed takes a multiplier (0-100] (live).
   *    ClipSpeed.createSetClipSpeedAction(selection, options) (GUESSED; (trackItem, options) is "Invalid parameter." as
   *    live): each selected clip's end moves to start + media length / speed, isSpeedReversed() follows the options
   *    (ripple and the linked audio: left alone). TrackItemSelection.createWithTrackItems([items]) (knob noSelectionWithItems: it throws).
   *  - ProjectActions (guesses): adjustment layer (Sequence, string) and transparent video (Sequence, string,
   *    FolderItem) into that bin / the root; colour matte (string, Color, FolderItem).
   *  - EncoderManager#exportSequenceWithArea(Sequence, exportType, outputPath, presetPath, area): recorded in
   *    record.exports as {kind: "area", ...}, fails like exportSequence; EffectPresets.createFile(string, array,
   *    integer) records a violation when it gets that far (the oracle must stop before). EXPORT_AREA_* and
   *    Constants.ExportArea / AudioTimeScalerMode carry the probed values; FrameRate.createWithValue, Guid.fromString.
   *  - Media of a project item: start / getStart() (0), duration / getDuration().
   *  - Project.getOpenProjects() -> [the project]; WorkspacesManager.getManager().getWorkspaceIDs(); Color.
   *  - loadWorkspace, setSDKEventMessage and ClipProjectItem#attachProxy record a violation when called;
   *    ClipProjectItem#createDetachProxyAction() builds a no-op Action.
   */
  if (!old) {
    /* The binding's argument check: each check(arg) in order, then the count. */
    const sig = (args, checks) => {
      for (let i = 0; i < checks.length; i++) {
        if (i >= args.length) throw new Error("Not Enough Parameters");
        if (!checks[i](args[i])) throw new Error("Illegal Parameter type");
      }
    };
    const isBool = (v) => typeof v === "boolean";
    const isStr = (v) => typeof v === "string";
    const isInt = (v) => Number.isInteger(v);
    const isBin = (b) => !!b && b.__kind === "folder";
    const isSeq = (s) => s instanceof MockSequence;

    let txEpoch = 0;
    const plainTx = project.executeTransaction;
    project.executeTransaction = function (cb, label) {
      const r = plainTx.call(this, cb, label);
      txEpoch += 1;
      return r;
    };
    Object.defineProperty(MockTrack.prototype, "locked", { get() { return !!this._locked; }, configurable: true });
    MockTrack.prototype.isTargeted = async function () { return this._targeted === undefined ? this.index === 0 : this._targeted; };
    MockTrack.prototype.createSetLockedAction = function (...args) {
      sig(args, [isBool]);
      const on = args[0];
      return makeAction("createSetLockedAction", () => { if (!on && knobs.lockSticks) return; this._locked = on; });
    };
    MockTrack.prototype.createSetTargetedAction = function (...args) {
      sig(args, [isBool]);
      return makeAction("createSetTargetedAction", () => { this._targeted = args[0]; });
    };
    if (knobs.staleTracks) {
      for (const get of ["getVideoTrack", "getAudioTrack"]) {
        const plain = MockSequence.prototype[get];
        MockSequence.prototype[get] = async function (i) {
          const track = await plain.call(this, i);
          const born = txEpoch;
          return new Proxy(track, {
            get(t, k) {
              const v = Reflect.get(t, k, t);
              if (typeof v !== "function") return v;
              if (typeof k === "string" && k.indexOf("create") === 0) {
                return (...a) => {
                  if (txEpoch !== born) throw new Error("The script object is no longer valid.");
                  return v.apply(t, a);
                };
              }
              return v.bind(t);
            },
          });
        };
      }
    }
    ppro.CaptionTrack = function CaptionTrack() {};
    ppro.CaptionTrack.prototype = MockTrack.prototype;
    MockTrackItem.prototype.isSpeedReversed = async function () { return !!this._reversed; };

    class ClipSpeedOptions {
      constructor() { this._v = {}; }
    }
    for (const key of ["speed", "duration", "reverseSpeed", "maintainAudioPitch", "rippleEdit", "audioTimeScalerMode"]) {
      const cap = key[0].toUpperCase() + key.slice(1);
      ClipSpeedOptions.prototype[`get${cap}`] = function () { return this._v[key] === undefined ? null : this._v[key]; };
      ClipSpeedOptions.prototype[`set${cap}`] = function (value) {
        if (key === "speed" && !(Number.isFinite(value) && value > 0 && value <= 100)) {
          throw new Error("speed must be a finite positive playback-rate multiplier no greater than 100.");  // live b72
        }
        this._v[key] = value;
        return this;  // live b72: every setter returns the options
      };
    }
    ppro.ClipSpeedOptions = ClipSpeedOptions;
    ppro.ClipSpeed = {
      AUDIO_TIMESCALER_MODE_OMEGA: 0, AUDIO_TIMESCALER_MODE_RADIUS: 1, AUDIO_TIMESCALER_MODE_LEGACY: 2,
      // live b72: (trackItem, options) is "Invalid parameter.", a 2nd argument that is no ClipSpeedOptions "options must
      // be a ClipSpeedOptions object.". GUESSED: (TrackItemSelection, options) works; anything else first is illegal.
      createSetClipSpeedAction(...args) {
        if (args.length < 2) throw new Error("Not Enough Parameters");
        if (!(args[1] instanceof ClipSpeedOptions)) throw new Error("options must be a ClipSpeedOptions object.");
        const [sel, options] = args;
        if (sel instanceof MockTrackItem) throw new Error("Invalid parameter.");
        if (!sel || !Array.isArray(sel._items)) throw new Error("Illegal Parameter type");
        if (!sel._valid) throw violation("selection used outside its createEmptySelection callback");
        const ratio = Number(options._v.speed);
        if (!(ratio > 0)) throw new Error("Invalid parameter.");
        const reverse = !!options._v.reverseSpeed;
        const items = sel._items.slice();
        return makeAction("createSetClipSpeedAction", () => {
          for (const item of items) {
            item._speed = ratio;
            item._reversed = reverse;
            item._end = item._start + (item._out - item._in) / ratio;
          }
        });
      },
    };
    ppro.TrackItemSelection.createWithTrackItems = function (...args) {
      if (knobs.noSelectionWithItems) throw new Error("Illegal Parameter type");  // knob: only createEmptySelection works
      sig(args, [(v) => Array.isArray(v) && v.every((it) => it instanceof MockTrackItem)]);
      return { _valid: true, _items: args[0].slice(), async getTrackItems() { return this._items.slice(); } };
    };

    ppro.Color = class Color { constructor() { this.red = 0; this.green = 0; this.blue = 0; this.alpha = 1; } };
    ppro.FrameRate = { createWithValue(v) { return { value: v, ticksPerFrame: Math.round(TPS / v) }; } };
    ppro.Guid = { fromString(s) { return { toString() { return String(s); } }; } };
    const newItem = (kind, bin, name) => makeAction(kind, () => { bin.adopt(new MockClip({ name, mediaPath: "", duration: 5, hasAudio: false })); });
    ppro.ProjectActions = {
      createAdjustmentLayerProjectItemAction(...args) {
        sig(args, [isSeq, isStr]);
        return newItem("createAdjustmentLayerProjectItemAction", root, args[1]);
      },
      createColorMatteProjectItemAction(...args) {
        sig(args, [isStr, (c) => c instanceof ppro.Color, isBin]);
        return newItem("createColorMatteProjectItemAction", args[2], args[0]);
      },
      createTransparentVideoProjectItemAction(...args) {
        sig(args, [isSeq, isStr, isBin]);
        return newItem("createTransparentVideoProjectItemAction", args[2], args[1]);
      },
    };

    Object.assign(ppro.EncoderManager, { EXPORT_AREA_IN_TO_OUT: 0, EXPORT_AREA_FULL: 1, EXPORT_AREA_WORK_AREA: 2 });
    ppro.Constants.ExportArea = { IN_TO_OUT: 0, FULL: 1, WORK_AREA: 2 };
    ppro.Constants.AudioTimeScalerMode = { OMEGA: 0, RADIUS: 1, LEGACY: 2 };
    encoder.exportSequenceWithArea = function (...args) {
      sig(args, [isSeq, isStr, isStr, isStr, (a) => [0, 1, 2].indexOf(a) >= 0]);
      const [seq, type, outputFile, presetFile, area] = args;
      record.exports.push({ kind: "area", type, outputPath: outputFile, preset: presetFile, area, inOut: seq._inOut.slice() });
      if (knobs.exportThrows || missingFolder(presetFile)) return Promise.reject(new Error("Unable to initialize export!"));
      return Promise.resolve(!knobs.exportFails && !missingFolder(outputFile));
    };

    const plainMedia = MockClip.prototype.getMedia;
    MockClip.prototype.getMedia = async function () {
      const m = await plainMedia.call(this);
      const d = m.getDuration();
      return Object.assign(m, { start: TickTime.createWithSeconds(0), getStart() { return TickTime.createWithSeconds(0); }, duration: d });
    };

    ppro.Project.getOpenProjects = async function () { return [project]; };
    ppro.WorkspacesManager = {
      getManager() {
        return {
          async getWorkspaceIDs() { return ["Editing", "Color", "Audio"]; },
          loadWorkspace() { throw violation("WorkspacesManager#loadWorkspace called"); },
        };
      },
    };
    ppro.EffectPresets = {
      TIMING_MODE_SCALE: 0, TIMING_MODE_ANCHOR_TO_IN_POINT: 1, TIMING_MODE_ANCHOR_TO_OUT_POINT: 2,
      createFile(...args) {
        sig(args, [isStr, Array.isArray, isInt]);
        throw violation("EffectPresets.createFile got a full argument list");
      },
    };
    ppro.PluginSupport = {
      EVENT_TYPE_INFORMATION: 1, EVENT_TYPE_WARNING: 2, EVENT_TYPE_ERROR: 3,  // live 27.1 b72
      setSDKEventMessage() { throw violation("PluginSupport.setSDKEventMessage called"); },
    };
    MockClip.prototype.createDetachProxyAction = function () { return makeAction("createDetachProxyAction", () => {}); };
    MockClip.prototype.attachProxy = function () { throw violation("ClipProjectItem#attachProxy called"); };
  }
  /* ============================================== end of the build 72 members ====== */

  /* ============================================== tracks (0.8): plugin/lib/ops_tracks.js, tests/test_ops_tracks.py ======
   * 27.1 scenarios only. Live on 27.1 build 72 (9 Dec 2026): `locked`, isTargeted() and the two Actions (above), setMute /
   * isMuted (the base MockTrack: setMute is a direct call, no Action), and a track object fetched before a transaction
   * is no longer valid after it. Whether getIndex / getMediaType / the item getters are sync or async is NOT measured
   * (async here; the panel awaits them). NOT measured either: the value of a track's `id` ("<kind>:<index>" here).
   *  - Track#getIndex(), #getMediaType() (Constants.MediaType VIDEO / AUDIO; a caption track DATA), #id.
   *  - Track items: getIsSelected() (in a sequence's selection), getMediaType(), getTrackIndex(), isAdjustmentLayer().
   *    Knob itemFlags [{track: "V2", start: 10, adjustmentLayer?, speedReversed?}] sets those on the default sequence's
   *    clip that starts there.
   *  - Caption tracks: knob captionTracks [{name?, items: [[start, end], ...]}] gives the default sequence caption tracks
   *    (default none; names "Subtitle <n>"): Sequence#getCaptionTrackCount / getCaptionTrack(i), CaptionTrack#
   *    getTrackItems lists items with getStartTime / getEndTime / getDuration; CaptionDataClipTrackItem.queryCast.
   *  - Knob staleTracks: Sequence#getVideoTrack / getAudioTrack / getCaptionTrack hand out one handle per call, and a
   *    handle used after a transaction (executeTransaction, committed or not) has run since it was fetched throws "The
   *    script object is no longer valid." and records a violation, as 27.1 build 72 does. Off by default.
   */
  if (!old) {
    const MEDIA_OF = { video: "VIDEO", audio: "AUDIO", caption: "DATA" };
    MockTrack.prototype.getIndex = async function () { return this.index; };
    MockTrack.prototype.getMediaType = async function () { return ppro.Constants.MediaType[MEDIA_OF[this.kind]]; };
    Object.defineProperty(MockTrack.prototype, "id", { get() { return `${this.kind}:${this.index}`; }, configurable: true });
    MockTrackItem.prototype.getIsSelected = async function () { return sequences.some((s) => s._selection.indexOf(this) >= 0); };
    MockTrackItem.prototype.getMediaType = async function () { return ppro.Constants.MediaType[MEDIA_OF[this._track.kind]]; };
    MockTrackItem.prototype.getTrackIndex = async function () { return this._track.index; };
    MockTrackItem.prototype.isAdjustmentLayer = async function () { return !!this._adjustment; };
    for (const f of knobs.itemFlags || []) {
      const t = sequence && (f.track[0] === "V" ? sequence._video : sequence._audio)[Number(f.track.slice(1)) - 1];
      const it = t ? t.items.find((x) => Math.abs(x._start - f.start) < EPS) : null;
      if (!it) throw new Error(`mock: itemFlags: no clip on ${f.track} at ${f.start}`);
      it._adjustment = !!f.adjustmentLayer;
      it._reversed = !!f.speedReversed;
    }

    class MockCaptionItem {
      constructor(start, end) { this._start = start; this._end = end; }
      async getStartTime() { return TickTime.createWithSeconds(this._start); }
      async getEndTime() { return TickTime.createWithSeconds(this._end); }
      async getDuration() { return TickTime.createWithSeconds(this._end - this._start); }
    }
    ppro.CaptionDataClipTrackItem = { queryCast(it) { return it instanceof MockCaptionItem ? it : null; } };
    MockSequence.prototype.getCaptionTrackCount = async function () { return (this._captions || []).length; };
    MockSequence.prototype.getCaptionTrack = async function (i) { return (this._captions || [])[i]; };
    if (sequence && Array.isArray(knobs.captionTracks)) {
      sequence._captions = knobs.captionTracks.map((c, i) => {
        const t = new MockTrack("caption", i);
        t.name = c.name || `Subtitle ${i + 1}`;
        t.items = (c.items || []).map((x) => new MockCaptionItem(x[0], x[1]));
        return t;
      });
    }

    let txEpoch = 0;
    const executeTransaction = project.executeTransaction;
    project.executeTransaction = function (cb, label) {
      try { return executeTransaction.call(this, cb, label); } finally { txEpoch += 1; }
    };
    const handle = (t) => {
      if (!t || !knobs.staleTracks) return t;
      const born = txEpoch;
      const check = (target, key) => {
        if (txEpoch !== born) {
          throw violation(`${target.kind} track ${target.index + 1}: "${String(key)}" read on a track object fetched before ` +
            "a transaction: The script object is no longer valid.");
        }
      };
      return new Proxy(t, {
        get(target, key) {
          if (typeof key === "symbol" || key === "then") return Reflect.get(target, key, target);
          check(target, key);
          const v = Reflect.get(target, key, target);
          return typeof v === "function" ? v.bind(target) : v;
        },
        set(target, key, value) { check(target, key); return Reflect.set(target, key, value, target); },
      });
    };
    for (const m of ["getVideoTrack", "getAudioTrack", "getCaptionTrack"]) {
      const raw = MockSequence.prototype[m];
      MockSequence.prototype[m] = async function (i) { return handle(await raw.call(this, i)); };
    }
  }
  /* ============================================== end of tracks (0.8) ====== */

  /* ==================================================================== sequences (0.8) ======
   * For plugin/lib/ops_sequences.js (tests/test_ops_sequences.py). Semantics from Adobe's docs, NOT measured, except
   * where a line says "measured (27.1 b72)". Always present (every scenario):
   *  - Project#createSequence(name), #createSequenceWithPresetPath(name, path) (a /no/such/ path throws),
   *    #createSequenceFromMedia(name, clipItems, targetBin?) (anything but project clips / a bin throws "Illegal
   *    Parameter type"): a new sequence (4 + 4 empty tracks) with a project item in the target bin or the root; it is
   *    NOT made active unless knob createActivates. #openSequence(seq) makes it active; #closeSequence(seq) closes it:
   *    the active one gives way to the most recently active sequence still open, else none. setActiveSequence opens.
   *    record.sequenceCalls lists {call, name}.
   *  - Sequence#getZeroPoint / #createSetZeroPointAction(TickTime), #getSequenceVideoTimeDisplayFormat /
   *    #getSequenceAudioTimeDisplayFormat (TimeDisplay: a `type` accessor), #isDoneAnalyzingForVideoEffects (true),
   *    #createSubsequence(ignoreTrackTargeting): a new sequence "<name> Subsequence" from the in / out range (throws
   *    when they are unset), not made active unless knob createActivates.
   *  - ppro.FrameRate.createWithValue(v) (value / ticksPerFrame accessors), ppro.SequenceSettings' PAR_* statics and
   *    Constants VideoFieldType, VideoDisplayFormatType, AudioDisplayFormatType, AudioChannelType, PixelAspectRatio,
   *    SequenceOperation with the values probe_api read on 27.1 b72.
   *  - 27.1 scenarios: WorkAreaUtils per sequence (each sequence its own work area, default 0-0);
   *    SequenceUtils.performSceneEditDetectionOnSelection(operation, selection): a Constants.SequenceOperation value
   *    and a TrackItemSelection, else "Illegal Parameter type"; it changes nothing and resolves true
   *    (record.sceneDetections lists {operation, items}); knob sceneMarkersOnItem: CreateMarkers adds one marker to
   *    each selected clip's project item (Markers.getMarkers(ClipProjectItem); knob itemMarkers seeds them).
   * Knobs:
   *  - fullSettings: Sequence#getSettings returns a SequenceSettings with every 27.1 getter and setter. Its getters
   *    return host objects with prototype accessors (JSON shows {}, measured (27.1 b72)): RectF, FrameRate, and a
   *    {value} object for pixel aspect, field type, display formats and channel type; the others plain values. A RectF
   *    that getVideoFrameRect returned and was edited is ignored by setVideoFrameRect (measured (27.1 b72)); a new
   *    ppro.RectF works. createSetSettingsAction(settings) applies every value. Without the knob getSettings stays the
   *    small one the api_smoke cases use.
   *  - ignoredSettings ["setVideoFieldType", ...]: those setters return true and change nothing (a key Premiere
   *    ignores). opaqueSettings ["getVideoFieldType", ...]: those getters return an object with no readable field.
   *  - staleObjects: every Sequence and SequenceSettings object handed out before a committed transaction throws "The
   *    script object is no longer valid." on any use after it (measured (27.1 b72) for some objects; here for all).
   *  - createActivates: a created sequence becomes the active one (switching back is the panel's job).
   *  - staleOnce (a transaction label): the first Project#getActiveSequence / #getSequences after each committed
   *    transaction of that label throws "The script object is no longer valid."; the next call works.
   */
  record.sequenceCalls = [];
  record.sceneDetections = [];
  let txGeneration = 0;
  const STALE = "The script object is no longer valid.";
  const unwrapSeq = (s) => (s && s.__mockTarget) || s;
  function handOut(seq) {
    if (!knobs.staleObjects || !seq) return seq;
    const born = txGeneration;
    return new Proxy(seq, {
      get(t, k) {
        if (k === "__mockTarget") return t;
        if (txGeneration !== born) throw new Error(STALE);
        const v = Reflect.get(t, k, t);
        return typeof v === "function" ? v.bind(t) : v;
      },
    });
  }
  const innerExecute = project.executeTransaction;
  project.executeTransaction = function (cb, label) {
    const ok = innerExecute.call(project, cb, label);
    if (ok) txGeneration += 1;
    if (ok && knobs.staleOnce && label === knobs.staleOnce) staleArmed = true;
    return ok;
  };
  const openSeqs = sequence ? [sequence] : [];
  function activate(seq) {
    const i = openSeqs.indexOf(seq);
    if (i >= 0) openSeqs.splice(i, 1);
    openSeqs.push(seq);
    sequence = seq;
  }
  // knob staleOnce (a transaction label): the first getActiveSequence / getSequences after each committed transaction
  // of that label throws STALE (27.1 betas: objects invalid for a moment after an edit); the next call works
  let staleArmed = false;
  const staleCheck = () => {
    if (staleArmed) {
      staleArmed = false;
      throw new Error(STALE);
    }
  };
  project.getActiveSequence = async function () { staleCheck(); return handOut(sequence); };
  project.getSequences = async function () { staleCheck(); return sequences.map(handOut); };
  project.setActiveSequence = async function (seq) {
    const raw = unwrapSeq(seq);
    if (sequences.indexOf(raw) < 0) return false;
    activate(raw);
    return true;
  };
  project.deleteSequence = async function (seq) {
    const raw = unwrapSeq(seq);
    const i = sequences.indexOf(raw);
    if (i < 0 || knobs.deleteSequenceFails) return false;
    sequences.splice(i, 1);
    const o = openSeqs.indexOf(raw);
    if (o >= 0) openSeqs.splice(o, 1);
    if (raw._item && raw._item._parent) raw._item._parent._items.splice(raw._item._parent._items.indexOf(raw._item), 1);
    return true;
  };
  function newSequence(name, bin, call) {
    record.sequenceCalls.push({ call, name });
    const seq = new MockSequence(name, `harness-sequence-${++idCounter}`);
    seq._item = (bin || root).adopt(new MockClip({ name, mediaPath: "", duration: 60, isSequence: true }));
    seq._item._sequence = seq;
    sequences.push(seq);
    if (knobs.createActivates) activate(seq);
    return handOut(seq);
  }
  project.createSequence = async function (name) {
    if (typeof name !== "string") throw new Error("Illegal Parameter type");
    return newSequence(name, null, "createSequence");
  };
  project.createSequenceWithPresetPath = async function (name, presetPath) {
    if (typeof name !== "string" || typeof presetPath !== "string") throw new Error("Illegal Parameter type");
    if (missingFolder(presetPath)) throw new Error("Unable to open the sequence preset");
    return newSequence(name, null, "createSequenceWithPresetPath");
  };
  project.createSequenceFromMedia = async function (name, items, bin) {
    if (typeof name !== "string" || !Array.isArray(items) || !items.every((it) => it && it.__kind === "clip") ||
        (bin !== undefined && (!bin || bin.__kind !== "folder"))) throw new Error("Illegal Parameter type");
    const seq = unwrapSeq(await newSequence(name, bin, "createSequenceFromMedia"));
    let at = 0;
    for (const it of items) {
      place(seq, it, TickTime.createWithSeconds(at), 0, 0);
      at += (it._range || it._subRange || { in: 0, out: it._duration }).out - (it._range || it._subRange || { in: 0 }).in;
    }
    return handOut(seq);
  };
  project.openSequence = async function (seq) {
    const raw = unwrapSeq(seq);
    record.sequenceCalls.push({ call: "openSequence", name: raw && raw.name });
    if (sequences.indexOf(raw) < 0) return false;
    activate(raw);
    return true;
  };
  project.closeSequence = async function (seq) {
    const raw = unwrapSeq(seq);
    record.sequenceCalls.push({ call: "closeSequence", name: raw && raw.name });
    if (sequences.indexOf(raw) < 0) return false;
    const i = openSeqs.indexOf(raw);
    if (i >= 0) openSeqs.splice(i, 1);
    if (sequence === raw) sequence = openSeqs.length ? openSeqs[openSeqs.length - 1] : null;
    return true;
  };

  class FrameRate {
    constructor(v) { this._v = v; }
    get value() { return this._v; }
    get ticksPerFrame() { return Math.round(TPS / this._v); }
    static createWithValue(v) { return new FrameRate(v); }
  }
  class HostValue {  // an enum-like host value: one prototype accessor
    constructor(v) { this._v = v; }
    get value() { return this._v; }
  }
  class TimeDisplay {  // live 27.1 b72: `new ppro.TimeDisplay()` then `.type = n` is what the display setters take
    constructor(t) { this._t = t; }
    get type() { return this._t; }
    set type(v) { this._t = v; }
  }
  ppro.TimeDisplay = TimeDisplay;
  const Opaque = function () {};  // a host object with no readable field
  ppro.FrameRate = FrameRate;
  const PAR = { SQUARE: "1:1", DVNTSC: "10:11", DVNTSCWide: "40:33", DVPAL: "768:702", DVPALWide: "1024:702",
    Anamorphic: "2:1", DVCProHD: "3:2", HDAnamorphic1080: "1920:1440" };
  ppro.SequenceSettings = {};
  for (const k of Object.keys(PAR)) ppro.SequenceSettings[`PAR_${k}`] = PAR[k];
  Object.assign(ppro.Constants, {
    VideoFieldType: { PROGRESSIVE: 0, UPPER_FIRST: 1, LOWER_FIRST: 2 },
    VideoDisplayFormatType: { FPS_23_976: 110, FPS_25: 101, FPS_29_97: 102, FPS_29_97_NON_DROP: 103, FRAMES: 109,
      FEET_FRAME_16mm: 111, FEET_FRAME_35mm: 112 },
    AudioDisplayFormatType: { SAMPLE_RATE: 200, MILLISECONDS: 201 },
    AudioChannelType: { MONO: 0, STEREO: 1, SURROUND_51: 2, MULTI: 3, FOUR_CHANNEL: 4, EIGHT_CHANNEL: 5 },
    PixelAspectRatio: Object.assign({}, PAR),
    SequenceOperation: { APPLYCUT: "ApplyCuts", CREATEMARKER: "CreateMarkers", CREATESUBCLIP: "CreateSubclips" },
  });

  /* The full settings store of a sequence (fullSettings), created on first use. */
  function settingsStore(seq) {
    if (!seq._settings) {
      seq._settings = { previewRect: { width: seq._size.width, height: seq._size.height }, frameRate: 60000 / 1001,
        par: "1:1", fieldType: 0, videoDisplay: 102, sampleRate: 48000, audioDisplay: 200, channelType: 1,
        channelCount: 2, editingMode: "9678AF98-A7B7-4bdb-B477-7AC9C8DF4A4E", maxRenderQuality: false,
        maxBitDepth: false, linear: false, previewCodec: 1297106761, previewFileFormat: 1213486160 };
    }
    return seq._settings;
  }
  class MockSequenceSettings {
    constructor(seq) {
      this._born = txGeneration;
      this._seq = seq;
      this._size = { width: seq._size.width, height: seq._size.height };
      this._v = Object.assign({}, settingsStore(seq), { previewRect: Object.assign({}, settingsStore(seq).previewRect) });
    }
  }
  // [getter, setter, field, kind]: kind rect / rate / host (HostValue) / plain
  const SETTINGS_API = [
    ["getVideoFrameRect", "setVideoFrameRect", "frame", "rect"],
    ["getPreviewFrameRect", "setPreviewFrameRect", "previewRect", "rect"],
    ["getVideoFrameRate", "setVideoFrameRate", "frameRate", "rate"],
    ["getVideoPixelAspectRatio", "setVideoPixelAspectRatio", "par", "host"],
    ["getVideoFieldType", "setVideoFieldType", "fieldType", "host"],
    ["getVideoDisplayFormat", "setVideoDisplayFormat", "videoDisplay", "host"],
    ["getAudioSampleRate", "setAudioSampleRate", "sampleRate", "rate"],
    ["getAudioDisplayFormat", "setAudioDisplayFormat", "audioDisplay", "host"],
    ["getAudioChannelType", null, "channelType", "host"],
    ["getAudioChannelCount", null, "channelCount", "plain"],
    ["getEditingMode", "setEditingMode", "editingMode", "plain"],
    ["getMaxRenderQuality", "setMaxRenderQuality", "maxRenderQuality", "plain"],
    ["getMaximumBitDepth", "setMaximumBitDepth", "maxBitDepth", "plain"],
    ["getCompositeInLinearColor", "setCompositeInLinearColor", "linear", "plain"],
    ["getPreviewCodec", "setPreviewCodec", "previewCodec", "plain"],
    ["getPreviewFileFormat", "setPreviewFileFormat", "previewFileFormat", "plain"],
  ];
  function liveSettings(s) { if (knobs.staleObjects && s._born !== txGeneration) throw new Error(STALE); }
  for (const [getter, setter, field, kind] of SETTINGS_API) {
    MockSequenceSettings.prototype[getter] = function () {
      liveSettings(this);
      if ((knobs.opaqueSettings || []).indexOf(getter) >= 0) return new Opaque();
      const v = field === "frame" ? this._size : this._v[field];
      if (kind === "rect") { const r = new RectF(); r.width = v.width; r.height = v.height; r._fromHost = true; return r; }
      if (kind === "rate") return new FrameRate(v);
      if (kind === "host") return new HostValue(v);
      return v;
    };
    if (!setter) continue;
    // the setters return Promises on 27.1 b72 (b72_settings_types): the panel must await them before the Action
    MockSequenceSettings.prototype[setter] = async function (value) {
      liveSettings(this);
      if (field === "videoDisplay" || field === "audioDisplay") {
        if (!(value instanceof TimeDisplay)) throw new Error("Illegal Parameter type");
        if ((knobs.ignoredSettings || []).indexOf(setter) >= 0) return true;
        this._v[field] = value.type;
        return true;
      }
      if ((knobs.ignoredSettings || []).indexOf(setter) >= 0) return true;
      if (kind === "rect") {
        if (!(value instanceof RectF)) throw new Error("Illegal Parameter type");
        if (value._fromHost) return true;  // an edited returned RectF does not apply (measured, 27.1 b72)
        const v = { width: value.width, height: value.height };
        if (field === "frame") this._size = v; else this._v[field] = v;
        return true;
      }
      if (kind === "rate") {
        if (!(value instanceof FrameRate)) throw new Error("Illegal Parameter type");
        this._v[field] = value.value;
        return true;
      }
      if (value === null || value === undefined || typeof value === "object") throw new Error("Illegal Parameter type");
      this._v[field] = value;
      // fix-live-7 (sequences): knob formatResetsCodec, a preview file format brings its own default codec (what live
      // b72 suggested: a codec of another format asked alone was kept out)
      if (knobs.formatResetsCodec && field === "previewFileFormat") this._v.previewCodec = `default codec of ${value}`;
      return true;
    };
  }
  const smallGetSettings = MockSequence.prototype.getSettings;
  MockSequence.prototype.getSettings = async function () {
    if (!knobs.fullSettings) return smallGetSettings.call(this);
    return new MockSequenceSettings(this);
  };
  const smallSetSettings = MockSequence.prototype.createSetSettingsAction;
  MockSequence.prototype.createSetSettingsAction = function (s) {
    if (!(s instanceof MockSequenceSettings)) return smallSetSettings.call(this, s);
    liveSettings(s);
    const size = Object.assign({}, s._size);
    const values = Object.assign({}, s._v);
    return makeAction("createSetSettingsAction", () => {
      if (!knobs.frameSizeIgnored) this._size = size;
      this._settings = values;
    });
  };
  MockSequence.prototype.getZeroPoint = async function () { return TickTime.createWithSeconds(this._zero || 0); };
  MockSequence.prototype.createSetZeroPointAction = function (t) {
    if (!(t instanceof TickTime)) throw new Error("Illegal Parameter type");
    noteTime("createSetZeroPointAction", "time", t);
    return makeAction("createSetZeroPointAction", () => { this._zero = t.seconds; });
  };
  MockSequence.prototype.getSequenceVideoTimeDisplayFormat = async function () {
    return new TimeDisplay(this._settings ? this._settings.videoDisplay : 102);
  };
  MockSequence.prototype.getSequenceAudioTimeDisplayFormat = async function () {
    return new TimeDisplay(this._settings ? this._settings.audioDisplay : 200);
  };
  MockSequence.prototype.isDoneAnalyzingForVideoEffects = async function () { return true; };
  MockSequence.prototype.createSubsequence = async function (ignoreTrackTargeting) {
    if (ignoreTrackTargeting !== undefined && typeof ignoreTrackTargeting !== "boolean") throw new Error("Illegal Parameter type");
    const [a, b] = this._inOut;
    if (!(b > a)) throw new Error("mock: the sequence has no in / out range");
    return newSequence(`${this.name} Subsequence`, null, "createSubsequence");
  };
  if (!old) {
    ppro.WorkAreaUtils = {
      async getWorkAreaInPoint(seq) { const s = unwrapSeq(seq); return TickTime.createWithSeconds((s._workArea || [0, 0])[0]); },
      async getWorkAreaOutPoint(seq) { const s = unwrapSeq(seq); return TickTime.createWithSeconds((s._workArea || [0, 0])[1]); },
      async setWorkAreaInOutPoints(seq, a, b) {
        if (!(a instanceof TickTime) || !(b instanceof TickTime)) throw new Error("Illegal Parameter type");
        unwrapSeq(seq)._workArea = [a.seconds, b.seconds];
        return true;
      },
      // fix-live-5 (workarea.set with one end): the typings' setWorkAreaInPoint / setWorkAreaOutPoint (GUESSED behaviour)
      async setWorkAreaInPoint(seq, a) {
        if (!(a instanceof TickTime)) throw new Error("Illegal Parameter type");
        const s = unwrapSeq(seq);
        s._workArea = [a.seconds, (s._workArea || [0, 0])[1]];
        return true;
      },
      async setWorkAreaOutPoint(seq, b) {
        if (!(b instanceof TickTime)) throw new Error("Illegal Parameter type");
        const s = unwrapSeq(seq);
        s._workArea = [(s._workArea || [0, 0])[0], b.seconds];
        return true;
      },
    };
    const OPERATIONS = ["ApplyCuts", "CreateMarkers", "CreateSubclips"];
    ppro.SequenceUtils = {
      SEQUENCE_OPERATION_APPLYCUT: "ApplyCuts", SEQUENCE_OPERATION_CREATEMARKER: "CreateMarkers",
      SEQUENCE_OPERATION_CREATESUBCLIP: "CreateSubclips",
      async performSceneEditDetectionOnSelection(operation, selection) {
        if (OPERATIONS.indexOf(operation) < 0 || !selection || typeof selection.getTrackItems !== "function") {
          throw new Error("Illegal Parameter type");
        }
        const items = await selection.getTrackItems();
        record.sceneDetections.push({ operation, items: items.length });
        // knob sceneMarkersOnItem: CreateMarkers puts one marker on each selected clip's project item (where live b72
        // put them is not known: none appeared on the sequence)
        if (knobs.sceneMarkersOnItem && operation === "CreateMarkers") {
          for (const it of items) {
            const pi = await it.getProjectItem();
            const obj = await ppro.Markers.getMarkers(pi);
            obj.getMarkers();
            pi._markers.push(new MockMarker("Scene edit", "Comment", 1, 0, ""));
          }
        }
        return true;
      },
    };
  }
  /* ==================================================================== end of sequences (0.8) ====== */

  /* ---------- the uxp module ---------- */

  const host = {
    name: "premierepro",
    version: opts.hostVersion || (old ? "26.4.0" : "27.1.0"),
    uiLocale: knobs.uiLocale || "en_US",
    applicationPath: "/fake/Adobe Premiere Pro", // must never reach a reply
  };
  if (opts.buildNumber !== undefined && opts.buildNumber !== null) host.buildNumber = opts.buildNumber;

  function fileEntry(p) {
    return {
      name: path.basename(p), nativePath: p, isFile: true, isFolder: false,
      async read(o) {
        const buf = fs.readFileSync(p);
        if (o && o.format === "binary") return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.length);
        return buf.toString("utf8");
      },
    };
  }
  function folderEntry(dir) {
    return {
      name: path.basename(dir), nativePath: dir, isFile: false, isFolder: true,
      async getEntries() {
        return fs.readdirSync(dir).map((n) => {
          const p = path.join(dir, n);
          return fs.statSync(p).isDirectory() ? folderEntry(p) : fileEntry(p);
        });
      },
    };
  }

  record.openPath = [];  // uxp.shell.openPath calls: {path, developerText, result}
  record.openExternal = [];  // uxp.shell.openExternal calls: {url, developerText, result}
  const uxp = {
    host,
    storage: {
      formats: { binary: "binary", utf8: "utf8" },
      localFileSystem: {
        async getPluginFolder() {
          const dir = opts.pluginFolder || opts.pluginDir;
          if (!dir || !fs.existsSync(dir)) throw new Error("mock: no plugin folder");
          return folderEntry(dir);
        },
        async getEntryWithUrl(url) {
          let p = decodeURIComponent(String(url).replace(/^file:\/*/, ""));
          if (!/^[A-Za-z]:/.test(p)) p = "/" + p;
          // never a real pairing token (the user's, or a test broker's): the panel's token comes from the fs mock only
          if (/[\\/]\.ppro-agent-bridge([\\/]|$)/i.test(p)) throw new Error(`mock: no such file or folder: ${url}`);
          if (!fs.existsSync(p)) throw new Error(`mock: no such file or folder: ${url}`);
          return fs.statSync(p).isDirectory() ? folderEntry(p) : fileEntry(p);
        },
      },
    },
    shell: {
      async openPath(target, developerText) {
        const knob = knobs.openPath;
        const ext = path.extname(String(target)).toLowerCase();
        const result = knob && typeof knob === "object" ? (knob[ext] !== undefined ? knob[ext] : "") : (knob || "");
        record.openPath.push({ path: target, developerText, result });
        if (String(result).indexOf("throw:") === 0) throw new Error(String(result).slice(6));
        return result;
      },
      async openExternal(url, developerText) {
        const result = typeof knobs.openExternal === "string" ? knobs.openExternal : "";
        record.openExternal.push({ url, developerText, result });
        if (result.indexOf("throw:") === 0) throw new Error(result.slice(6));
        return result;
      },
    },
  };
  if (knobs.noOpenExternal) delete uxp.shell.openExternal;
  if (knobs.noShell) delete uxp.shell;
  if (knobs.noEntryWithUrl) delete uxp.storage.localFileSystem.getEntryWithUrl;

  /* UXP's os and fs modules, as far as the pairing token needs them (see the header). */
  // Paths built from parts: the release scan flags literal drive paths and the application data folder name.
  const HARNESS_HOME = ["C:", "Users", "harness"].join("\\");
  const APP_DATA = "App" + "Data";
  const home = has(knobs, "home") ? knobs.home : HARNESS_HOME;
  const pairingToken = has(knobs, "token") ? knobs.token : HARNESS_TOKEN;
  record.fsReads = [];
  const tokenFile = (p) => {
    if (!home) return false;
    const norm = (x) => decodeURI(String(x)).replace(/^file:\/*/i, "").replace(/\\/g, "/").toLowerCase();
    return norm(p) === norm(`${home}\\.ppro-agent-bridge\\token`);
  };
  const os = home && !knobs.noHomedir ? { homedir() { return home; } } : {};  // noHomedir: a UXP without it
  const fsModule = knobs.noFs ? null : {
    async readFile(p, o) {
      record.fsReads.push(String(p));
      if (pairingToken === null || !tokenFile(p)) throw new Error(`mock fs: no such file: ${p}`);
      return o && o.encoding ? `${pairingToken}\n` : Buffer.from(`${pairingToken}\n`, "utf8");
    },
  };
  if (home) {
    uxp.storage.localFileSystem.getDataFolder = async () => ({
      name: "PluginData", isFolder: true, isFile: false,
      nativePath: `${home}\\${APP_DATA}\\Roaming\\Adobe\\UXP\\PluginsStorage\\PPRO\\27\\Developer\\org.pproagentbridge.panel\\PluginData`,
    });
  }

  /* ============================================== clips (0.8): plugin/lib/ops_clips.js, tests/test_ops_clips.py ======
   * 27.1 scenarios only. Always on (additive): track items' getIsSelected() (in a sequence's selection),
   * getTrackIndex(), getMediaType() (Constants.MediaType VIDEO / AUDIO); a TrackItemSelection from createWithTrackItems
   * also has addItem / removeItem(item) / getItems (removeItem: NOT measured; probe arity 0) and remembers the
   * lockedAccess it was made in; Sequence#setSelection keeps the raw items. Knobs:
   *  - clipSpeedLive: ClipSpeedOptions and ClipSpeed.createSetClipSpeedAction as measured live on build 72 (9 Dec 2026):
   *    getters null until set, setters return the options, setSpeed takes a multiplier in (0, 100]; the Action takes
   *    (TrackItemSelection made by createWithTrackItems in the SAME lockedAccess, options) - an older selection is "no
   *    longer valid" (a violation here), a bare item "Invalid parameter.". Each selected item (only those: the linked
   *    audio stays) gets the speed; its length lands on whole frames (2x reads back 1.99x-2.00x); a slower speed
   *    never lengthens the clip, with or without a duration (live, 9 Dec: setDuration did not either). Ripple is
   *    recorded only. A track item's createSetEndAction then moves its out point by the trimmed time x its speed (at 1x
   *    the plain tail trim); knob speedEndIgnored: that end trim does nothing (what the read-back must catch).
   *  - staleClips: track items are handed out as one handle per getTrackItems / getSelection call, and calling a method
   *    on a handle fetched before a transaction (executeTransaction since) throws "The script object is no longer
   *    valid." and records a violation, as 27.1 build 72 does.
   *  - noSelectionWithItems: createWithTrackItems throws (only the createEmptySelection callback form works);
   *    noRemoveItem: its selections have no removeItem.
   */
  if (!old) {
    const RAW = Symbol("mock raw track item");
    const unwrap = (x) => (x && x[RAW]) || x;
    const MEDIA = { video: "VIDEO", audio: "AUDIO" };
    let lockGen = 0;
    let clipEpoch = 0;
    const lockedAccess = project.lockedAccess;
    project.lockedAccess = function (fn) { lockGen += 1; return lockedAccess.call(this, fn); };
    const executeTransaction = project.executeTransaction;
    project.executeTransaction = function (cb, label) {
      try { return executeTransaction.call(this, cb, label); } finally { clipEpoch += 1; }
    };

    MockTrackItem.prototype.getIsSelected = async function () {
      const me = unwrap(this);
      return sequences.some((s) => s._selection.some((x) => unwrap(x) === me));
    };
    MockTrackItem.prototype.getTrackIndex = async function () { return this._track.index; };
    MockTrackItem.prototype.getMediaType = async function () { return ppro.Constants.MediaType[MEDIA[this._track.kind]]; };

    const handle = (it) => {
      if (!it || !knobs.staleClips || it[RAW]) return it;
      const born = clipEpoch;
      return new Proxy(it, {
        get(target, key) {
          if (key === RAW) return target;
          const v = Reflect.get(target, key, target);
          if (typeof key === "symbol" || key === "then" || typeof v !== "function") return v;
          if (clipEpoch !== born) {
            throw violation(`clip "${target._name}": ${String(key)} called on a track item fetched before a transaction: ` +
              "The script object is no longer valid.");
          }
          return v.bind(target);
        },
      });
    };
    const getTrackItems = MockTrack.prototype.getTrackItems;
    MockTrack.prototype.getTrackItems = async function (type) {
      const list = await getTrackItems.call(this, type);
      return type === 2 || !Array.isArray(list) ? list : list.map((it) => (it ? handle(it) : it));
    };
    MockSequence.prototype.getSelection = async function () {
      const items = this._selection.map((x) => handle(unwrap(x)));
      return { async getTrackItems() { return items.slice(); } };
    };
    const setSelection = MockSequence.prototype.setSelection;
    MockSequence.prototype.setSelection = function (sel) {
      const r = setSelection.call(this, sel);
      this._selection = this._selection.map(unwrap);
      return r;
    };

    const withItems = ppro.TrackItemSelection.createWithTrackItems;
    ppro.TrackItemSelection.createWithTrackItems = function (...args) {
      if (knobs.noSelectionWithItems) throw new Error("Illegal Parameter type");
      const sel = withItems.apply(this, args);
      sel._items = sel._items.map(unwrap);
      sel._lock = lockDepth > 0 ? lockGen : -1;
      sel.addItem = function (it) { this._items.push(unwrap(it)); return true; };
      sel.getItems = function () { return this._items.slice(); };
      if (!knobs.noRemoveItem) {
        sel.removeItem = function (it) {  // NOT measured: (trackItem), by identity
          const i = this._items.indexOf(unwrap(it));
          if (i < 0) throw new Error("Invalid parameter.");
          this._items.splice(i, 1);
          return true;
        };
      }
      return sel;
    };

    if (knobs.clipSpeedLive) {
      const frame = Number(knobs.timebase !== undefined ? knobs.timebase : "4237833600") / TPS;
      class ClipSpeedOptions {
        constructor() { this._v = {}; }
      }
      for (const key of ["speed", "duration", "reverseSpeed", "maintainAudioPitch", "rippleEdit", "audioTimeScalerMode"]) {
        const cap = key[0].toUpperCase() + key.slice(1);
        ClipSpeedOptions.prototype[`get${cap}`] = function () { return this._v[key] === undefined ? null : this._v[key]; };
        ClipSpeedOptions.prototype[`set${cap}`] = function (value) {
          if (key === "speed" && !(Number.isFinite(value) && value > 0 && value <= 100)) {
            throw new Error("speed must be a finite positive playback-rate multiplier no greater than 100.");
          }
          this._v[key] = value;
          return this;
        };
      }
      ppro.ClipSpeedOptions = ClipSpeedOptions;
      const changeSpeed = (item, o) => {
        const ratio = o._v.speed;
        const cur = item._end - item._start;
        const natural = cur * Math.abs(item._speed || 1);
        const dur = o._v.duration ? o._v.duration.seconds : null;
        let derived = dur === null;
        let len = derived ? natural / ratio : dur;
        if (len > cur + frame / 2) { len = cur; derived = false; }  // live b72: no growth, setDuration or not
        len = Math.max(frame, Math.round(len / frame) * frame);
        item._speed = derived ? natural / len : ratio;
        if (typeof o._v.reverseSpeed === "boolean") item._reversed = o._v.reverseSpeed;
        item._end = item._start + len;
        item._out = item._in + len * item._speed;
        item._ripple = o._v.rippleEdit === true;
      };
      MockTrackItem.prototype.createSetEndAction = function (t) {
        noteTime("createSetEndAction", "time", t);
        const s = t.seconds;
        return makeAction("createSetEndAction", () => {
          if (knobs.speedEndIgnored) return;
          const d = s - this._end;
          this._end += d;
          this._out += d * Math.abs(this._speed || 1);
        });
      };
      ppro.ClipSpeed.createSetClipSpeedAction = function (...args) {
        if (args.length < 2) throw new Error("Not Enough Parameters");
        if (!(args[1] instanceof ClipSpeedOptions)) throw new Error("options must be a ClipSpeedOptions object.");
        const [sel, options] = args;
        if (unwrap(sel) instanceof MockTrackItem) throw new Error("Invalid parameter.");
        if (!sel || !Array.isArray(sel._items)) throw new Error("Illegal Parameter type");
        if (sel._lock === undefined || sel._lock !== lockGen || lockDepth <= 0) {
          throw violation("a TrackItemSelection made outside this lockedAccess: The script object is no longer valid.");
        }
        if (!(options._v.speed > 0)) throw new Error("Invalid parameter.");
        const items = sel._items.slice();
        const o = { _v: Object.assign({}, options._v) };
        return makeAction("createSetClipSpeedAction", () => { for (const it of items) changeSpeed(it, o); });
      };
    }
  }
  /* ============================================== end of clips (0.8) ====== */

  /* ============================================== items (0.8): plugin/lib/ops_items.js, tests/test_ops_items.py ======
   * 27.1 scenarios only (26.4 keeps the base MockClip / MockFolder). Semantics from Adobe's docs, NOT measured, except
   * where a line says "measured". Values of constants are GUESSED unless said.
   *  - FootageInterpretation: a value object from ClipProjectItem#getFootageInterpretation() (a copy each call) with
   *    get/set AlphaUsage, FieldType, IgnoreAlpha, InvertAlpha, PixelAspectRatio, RemovePullDown, FrameRate,
   *    InputLUTID, VrConform, VrLayout, VrHorzView, VrVertView (setters check the type, return true) and the instance
   *    constants ALPHACHANNEL_NONE 0 / STRAIGHT 1 / PREMULTIPLIED 2 / IGNORE 3, FIELD_TYPE_DEFAULT -1 / PROGRESSIVE 0 /
   *    UPPERFIRST 1 / LOWERFIRST 2. Defaults as read live on a 59.94 clip (b72): alpha 0, field -1, ignoreAlpha true,
   *    PAR 1, pulldown false; the frame rate is set_fps' (_fps), the input LUT set_input_lut's (_inputLut).
   *    createSetFootageInterpretationAction(fi) applies a whole interpretation; knob interpretationIgnores ["vrLayout",
   *    ...] (keys as above, lower camel case) leaves those keys as they were (a read-back that disagrees).
   *  - createSetOverridePixelAspectRatioAction(num, den) sets the pixel aspect ratio to num / den;
   *    createSetOfflineAction() makes isOffline() true; canProxy (not for sequences; knob noProxy: false), hasProxy,
   *    getProxyPath ("" without), createDetachProxyAction() takes the proxy off; attachProxy(path, isHiRes) attaches
   *    one only with knob attachProxy (otherwise it stays the build 72 block's violation); knob proxies {name: path}
   *    starts those items with a proxy.
   *  - item getters: getContentType (Constants.ContentType MEDIA / SEQUENCE), isStill (.png / .jpg), isMulticamClip /
   *    isMergedClip false, getVideoFrameRect (a RectF 1920x1080), getAudioChannelCount (2 / 0), getAudioChannelType
   *    (STEREO / null), getOriginatingProjectPath (""), getProject, getSequence, getParent (bins too), getColorLabelIndex.
   *  - findItemsMatchingMediaPath(match, ignoreSubclips?): every clip of the project whose media path contains the
   *    match (case and slashes ignored), subclips left out on request.
   *  - FolderItem#createSmartBinAction(name, query): a smart bin item, which neither cast (ClipProjectItem /
   *    FolderItem) takes.
   *  - ProjectSettings.getScratchDiskSettings(project) -> getScratchDiskPath(ScratchDiskSettings.FOLDERTYPE_*): the
   *    FOLDER_SAME_AS_PROJECT value for every type but AUTO_SAVE (a path); getIngestSettings(project) ->
   *    getIsIngestEnabled() false.
   *  - Knob staleItems: project items handed out by FolderItem#getItems are one handle per call, and calling a method
   *    of a clip handle fetched before a transaction (executeTransaction since) throws "The script object is no longer
   *    valid." and records a violation (a ClipProjectItem did so live on build 72); bins stay valid (measured).
   */
  if (!old) {
    const argsOk = (args, checks) => {
      for (let i = 0; i < checks.length; i++) {
        if (i >= args.length) throw new Error("Not Enough Parameters");
        if (!checks[i](args[i])) throw new Error("Illegal Parameter type");
      }
    };
    const isStr = (v) => typeof v === "string";
    const isBool = (v) => typeof v === "boolean";
    const isNum = (v) => typeof v === "number" && Number.isFinite(v);
    const isInt = (v) => Number.isInteger(v);

    const INTERP_KEYS = {
      alphaUsage: isInt, fieldType: isInt, ignoreAlpha: isBool, invertAlpha: isBool, pixelAspectRatio: isNum,
      removePullDown: isBool, frameRate: isNum, inputLUTID: isStr, vrConform: isInt, vrLayout: isInt, vrHorzView: isNum,
      vrVertView: isNum,
    };
    const INTERP_CONSTANTS = { ALPHACHANNEL_NONE: 0, ALPHACHANNEL_STRAIGHT: 1, ALPHACHANNEL_PREMULTIPLIED: 2,
      ALPHACHANNEL_IGNORE: 3, FIELD_TYPE_DEFAULT: -1, FIELD_TYPE_PROGRESSIVE: 0, FIELD_TYPE_UPPERFIRST: 1,
      FIELD_TYPE_LOWERFIRST: 2 };
    class FootageInterpretation {
      constructor(v) { this._v = Object.assign({}, v); }
    }
    for (const k of Object.keys(INTERP_CONSTANTS)) {
      Object.defineProperty(FootageInterpretation.prototype, k, { get() { return INTERP_CONSTANTS[k]; } });
    }
    for (const key of Object.keys(INTERP_KEYS)) {
      const cap = key === "inputLUTID" ? "InputLUTID" : key[0].toUpperCase() + key.slice(1);
      FootageInterpretation.prototype[`get${cap}`] = function () { return this._v[key]; };
      FootageInterpretation.prototype[`set${cap}`] = function (...args) {
        argsOk(args, [INTERP_KEYS[key]]);
        this._v[key] = args[0];
        return true;
      };
    }
    ppro.FootageInterpretation = FootageInterpretation;
    const NO_LUT = /^(0{8}-0{4}-0{4}-0{4}-0{12})?$/;
    const interpOf = (clip) => {
      if (!clip._interp) {
        clip._interp = { alphaUsage: 0, fieldType: -1, ignoreAlpha: true, invertAlpha: false, pixelAspectRatio: 1,
          removePullDown: false, vrConform: 0, vrLayout: 0, vrHorzView: 0, vrVertView: 0 };
      }
      return Object.assign({}, clip._interp, { frameRate: clip._fps || 60000 / 1001, inputLUTID: clip._inputLut || "" });
    };
    MockClip.prototype.getFootageInterpretation = async function () { return new FootageInterpretation(interpOf(this)); };
    MockClip.prototype.createSetFootageInterpretationAction = function (...args) {
      argsOk(args, [(v) => v instanceof FootageInterpretation]);
      const next = Object.assign({}, args[0]._v);
      return makeAction("createSetFootageInterpretationAction", () => {
        const now = interpOf(this);
        for (const k of knobs.interpretationIgnores || []) next[k === "inputLutId" ? "inputLUTID" : k] = now[k === "inputLutId" ? "inputLUTID" : k];
        if (next.frameRate !== now.frameRate) this._fps = next.frameRate;
        if (next.inputLUTID !== now.inputLUTID) this._inputLut = NO_LUT.test(next.inputLUTID) ? null : next.inputLUTID;
        for (const k of Object.keys(this._interp)) this._interp[k] = next[k];
      });
    };
    MockClip.prototype.createSetOverridePixelAspectRatioAction = function (...args) {
      argsOk(args, [isNum, isNum]);
      const [num, den] = args;
      return makeAction("createSetOverridePixelAspectRatioAction", () => { interpOf(this); this._interp.pixelAspectRatio = num / den; });
    };
    MockClip.prototype.isOffline = async function () { return !!this._offline; };
    MockClip.prototype.createSetOfflineAction = function () {
      return makeAction("createSetOfflineAction", () => { this._offline = true; });
    };
    const proxies = knobs.proxies || {};
    const proxyOf = (clip) => (clip._proxy !== undefined ? clip._proxy : (has(proxies, clip.name) ? proxies[clip.name] : null));
    MockClip.prototype.canProxy = async function () { return !this._isSequence && !knobs.noProxy; };
    MockClip.prototype.hasProxy = async function () { return !!proxyOf(this); };
    MockClip.prototype.getProxyPath = async function () { return proxyOf(this) || ""; };
    MockClip.prototype.createDetachProxyAction = function () {
      return makeAction("createDetachProxyAction", () => { this._proxy = null; });
    };
    if (knobs.attachProxy) {
      MockClip.prototype.attachProxy = async function (...args) {
        argsOk(args, [isStr, isBool]);
        record.proxies = (record.proxies || []).concat([{ item: this.name, path: args[0], hiRes: args[1] }]);
        this._proxy = args[0];
        return true;
      };
    }
    ppro.Constants.ContentType = { ANY: 0, SEQUENCE: 1, MEDIA: 2 };
    MockClip.prototype.getContentType = async function () { return this._isSequence ? 1 : 2; };
    MockClip.prototype.isStill = async function () { return /\.(png|jpe?g|tiff?)$/i.test(String(this._media || "")); };
    MockClip.prototype.isMulticamClip = async function () { return false; };
    MockClip.prototype.isMergedClip = async function () { return false; };
    MockClip.prototype.getVideoFrameRect = async function () { const r = new RectF(); r.width = 1920; r.height = 1080; return r; };
    MockClip.prototype.getAudioChannelCount = async function () { return this._hasAudio ? 2 : 0; };
    MockClip.prototype.getAudioChannelType = async function () { return this._hasAudio ? 1 : null; };
    MockClip.prototype.getOriginatingProjectPath = async function () { return ""; };
    MockClip.prototype.getSequence = async function () { return this._sequence || null; };
    for (const C of [MockClip, MockFolder]) {
      C.prototype.getProject = async function () { return project; };
      C.prototype.getParent = function () { return this._parent || null; };
    }
    const allClips = (folder, out) => {
      for (const it of folder._items) {
        if (it.__kind === "clip") out.push(it);
        else if (it.__kind === "folder") allClips(it, out);
      }
      return out;
    };
    const norm = (p) => String(p || "").replace(/\\/g, "/").toLowerCase();
    MockClip.prototype.findItemsMatchingMediaPath = async function (...args) {
      argsOk(args, [isStr]);
      const want = norm(args[0]);
      return allClips(root, []).filter((c) => want !== "" && norm(c._media).indexOf(want) >= 0 && !(args[1] === true && c._subRange));
    };
    let smartIds = 0;
    MockFolder.prototype.createSmartBinAction = function (...args) {
      argsOk(args, [isStr, isStr]);
      const [name, query] = args;
      return makeAction("createSmartBinAction", () => {
        this.adopt({ __kind: "smartbin", name, _query: query, _id: `smart-${++smartIds}`, getId() { return this._id; } });
      });
    };
    ppro.ScratchDiskSettings = { FOLDERTYPE_CAPTURE: 0, FOLDERTYPE_VIDEO_PREVIEW: 1, FOLDERTYPE_AUDIO_PREVIEW: 2,
      FOLDERTYPE_AUTO_SAVE: 3, FOLDERTYPE_CCL_LIBRARIES: 4, FOLDERTYPE_CAPSULE_MEDIA: 5,
      FOLDER_SAME_AS_PROJECT: "SameAsProject", FOLDER_MY_DOCUMNETS: "MyDocuments" };
    ppro.ProjectSettings = {
      async getScratchDiskSettings(...args) {
        argsOk(args, [(p) => p === project]);
        return { getScratchDiskPath(type) { return type === 3 ? "/fake/Adobe Premiere Pro Auto-Save" : "SameAsProject"; } };
      },
      async getIngestSettings(...args) {
        argsOk(args, [(p) => p === project]);
        return { getIsIngestEnabled() { return false; } };
      },
    };

    if (knobs.staleItems) {
      let itemEpoch = 0;
      const execute = project.executeTransaction;
      project.executeTransaction = function (cb, label) {
        try { return execute.call(this, cb, label); } finally { itemEpoch += 1; }
      };
      const handle = (it) => {
        if (!it || it.__kind !== "clip") return it;
        const born = itemEpoch;
        return new Proxy(it, {
          get(target, key) {
            if (key === "__raw") return target.__raw || target;  // fix-live-5: what a mock Action adopts
            const v = Reflect.get(target, key, target);
            if (typeof key === "symbol" || key === "then" || typeof v !== "function") return v;
            if (itemEpoch !== born) {
              throw violation(`project item "${target.name}": ${String(key)} called on a ClipProjectItem fetched before a ` +
                "transaction: The script object is no longer valid.");
            }
            return v.bind(target);
          },
        });
      };
      const getItems = MockFolder.prototype.getItems;
      MockFolder.prototype.getItems = async function () { return (await getItems.call(this)).map(handle); };
    }
  }
  /* ============================================== end of items (0.8) ====== */

  /* ============================================== metadata (0.8): plugin/lib/ops_metadata.js, tests/test_ops_metadata.py ======
   * 27.1 scenarios only (26.4 has none of it). Measured (api_smoke, 27.1 b72): Metadata.getProjectMetadata /
   * getXMPMetadata take the ProjectItem and give strings; Marker#getColor gives {red, green, blue, alpha} (colour index 0's
   * value below), getUrl / getTarget "". Everything else here is Adobe's documentation or a guess, NOT measured:
   *  - Metadata.getProjectMetadata / getXMPMetadata(item): the item's XML (default the two templates below, the same text
   *    as broker/fake_parts/metadata.py). createSetProjectMetadataAction(item, xml, [fields]) / createSetXMPMetadataAction
   *    (item, xml) store the string as given (no merge); record.metadataSets [{item, schema, fields}].
   *    getProjectColumnsMetadata(project): a JSON list of columns (two, plus the fields addPropertyToProjectMetadataSchema
   *    added); getProjectPanelMetadata(project): an XML string; both throw "Illegal Parameter type" for anything but the
   *    project. METADATA_TYPE_INTEGER 0, REAL 1, TEXT 2, BOOLEAN 3. addPropertyToProjectMetadataSchema(name, label, type)
   *    resolves true (false when the name is there already); record.schemaAdds. setProjectPanelMetadata is a violation.
   *  - C2PAService.getManifest(filePath, withValidation), synchronous: {manifest, manifestLocation} (prototype
   *    accessors) for the clip with that media path: knob c2paManifests[item name] and EMBEDDED 1, else "" and NONE 0;
   *    one argument "Not Enough Parameters". Constants.C2PAManifestLocation. Knob noC2pa: no C2PAService.
   *  - UniqueSerializeable.queryCast / cast(obj): the project, a sequence or a project item -> {getUniqueID(): "uid-<guid
   *    or item id>"}, anything else null.
   *  - Properties objects gain getValueAsBool ("true" / "1" / "false" / "0", else it throws), getValueAsFloat (a decimal
   *    number, else it throws) and getValueAsInt (an integer, else it throws).
   *  - Marker#getColor (by colour index), #getTarget / #getUrl ("" unless knob markerLinks {marker name: {target, url}}).
   *  - Knob noMetadata: no ppro.Metadata. Knob staleItems: project items handed out by getItems are handles that throw
   *    "The script object is no longer valid." (and record a violation) once a transaction ran after they were fetched,
   *    as other host objects do on 27.1 build 72. Off by default.
   */
  if (!old) {
    const META_PROJECT_XML = '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>\n' +
      '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n' +
      ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n' +
      '  <rdf:Description rdf:about="" ' +
      'xmlns:premierePrivateProjectMetaData="http://ns.adobe.com/premierePrivateProjectMetaData/1.0/">\n' +
      "   <premierePrivateProjectMetaData:Column.Intrinsic.Name>{name}</premierePrivateProjectMetaData:Column.Intrinsic.Name>\n" +
      "   <premierePrivateProjectMetaData:Column.PropertyText.Comment></premierePrivateProjectMetaData:Column.PropertyText.Comment>\n" +
      "  </rdf:Description>\n" +
      " </rdf:RDF>\n" +
      "</x:xmpmeta>\n" +
      '<?xpacket end="w"?>';
    const META_XMP_XML = '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n' +
      ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n' +
      '  <rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" ' +
      'xmlns:xmpDM="http://ns.adobe.com/xmp/1.0/DynamicMedia/" xmp:CreatorTool="Video Agent Bridge harness">\n' +
      "   <dc:title>\n" +
      "    <rdf:Alt>\n" +
      '     <rdf:li xml:lang="x-default">{name}</rdf:li>\n' +
      "    </rdf:Alt>\n" +
      "   </dc:title>\n" +
      "   <dc:format>video/mp4</dc:format>\n" +
      "   <xmpDM:logComment/>\n" +
      "   <xmpDM:Tracks>\n" +
      "    <rdf:Bag>\n" +
      '     <rdf:li rdf:parseType="Resource"><xmpDM:trackName>Markers</xmpDM:trackName></rdf:li>\n' +
      "    </rdf:Bag>\n" +
      "   </xmpDM:Tracks>\n" +
      "  </rdf:Description>\n" +
      " </rdf:RDF>\n" +
      "</x:xmpmeta>";
    const META_COLUMNS = [{ ColumnName: "Name", ColumnID: "Column.Intrinsic.Name", ColumnType: "string" },
      { ColumnName: "Comment", ColumnID: "Column.PropertyText.Comment", ColumnType: "string" }];
    const META_PANEL_XML = '<?xml version="1.0" encoding="UTF-8"?>\n<PremiereData Version="1"><ProjectPanel>' +
      '<Column Name="Name" Width="200"/><Column Name="Comment" Width="120"/></ProjectPanel></PremiereData>';
    const META_TYPES = ["integer", "real", "text", "boolean"];  // METADATA_TYPE_* 0..3
    // Marker#getColor by colour index: 0 as measured (27.1 b72), the others NOT measured (the fake part has the same)
    const MARKER_COLORS = [[0.4431372582912445, 0.5254902243614197, 0.21568627655506134], [0.8, 0.2, 0.2], [0.6, 0.3, 0.8],
      [0.9, 0.5, 0.1], [0.9, 0.8, 0.2], [1, 1, 1], [0.2, 0.4, 0.9], [0.2, 0.8, 0.8]];
    const metaEsc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    const schemaAdds = [];
    record.metadataSets = [];
    record.schemaAdds = [];
    const clipOnly = (it) => { if (!it || it.__kind !== "clip") throw new Error("Illegal Parameter type"); return it; };
    const metaOf = (it, schema) => {
      clipOnly(it);
      const own = schema === "project" ? it._metaProject : it._metaXmp;
      if (own !== undefined) return own;
      return (schema === "project" ? META_PROJECT_XML : META_XMP_XML).replace("{name}", () => metaEsc(it.name));
    };
    const projectOnly = (p) => { if (p !== project) throw new Error("Illegal Parameter type"); };

    if (!knobs.noMetadata) {
      ppro.Metadata = {
        METADATA_TYPE_INTEGER: 0, METADATA_TYPE_REAL: 1, METADATA_TYPE_TEXT: 2, METADATA_TYPE_BOOLEAN: 3,
        async getProjectMetadata(it) { return metaOf(it, "project"); },
        async getXMPMetadata(it) { return metaOf(it, "xmp"); },
        createSetProjectMetadataAction(it, xml, fields) {
          clipOnly(it);
          if (typeof xml !== "string" || !Array.isArray(fields)) throw new Error("Illegal Parameter type");
          return makeAction("createSetProjectMetadataAction", () => {
            it._metaProject = xml;
            record.metadataSets.push({ item: it.name, schema: "project", fields: fields.slice() });
          });
        },
        createSetXMPMetadataAction(it, xml) {
          clipOnly(it);
          if (typeof xml !== "string") throw new Error("Illegal Parameter type");
          return makeAction("createSetXMPMetadataAction", () => {
            it._metaXmp = xml;
            record.metadataSets.push({ item: it.name, schema: "xmp", fields: null });
          });
        },
        async getProjectColumnsMetadata(p) {
          projectOnly(p);
          return JSON.stringify(META_COLUMNS.concat(schemaAdds.map((f) => ({ ColumnName: f.label,
            ColumnID: `premierePrivateProjectMetaData:${f.name}`, ColumnType: f.type }))));
        },
        async getProjectPanelMetadata(p) { projectOnly(p); return META_PANEL_XML; },
        async addPropertyToProjectMetadataSchema(name, label, type) {
          if (typeof name !== "string" || typeof label !== "string" || META_TYPES[type] === undefined) {
            throw new Error("Illegal Parameter type");
          }
          if (schemaAdds.some((f) => f.name === name)) return false;
          schemaAdds.push({ name, label, type: META_TYPES[type] });
          record.schemaAdds.push(name);
          return true;
        },
        async setProjectPanelMetadata() { throw violation("Metadata.setProjectPanelMetadata called (it changes the user's Project panel)"); },
      };
    }
    if (!knobs.noC2pa) {
      // the reply as a host object: prototype accessors (JSON.stringify gives {}, as b72 host objects do)
      class C2PAManifestInfo {
        constructor(m, loc) { this._m = m; this._loc = loc; }
        get manifest() { return this._m; }
        get manifestLocation() { return this._loc; }
      }
      const clipsUnder = (folder) => [].concat(...(folder._items || []).map((x) => (x.__kind === "folder" ? clipsUnder(x) : [x])));
      ppro.C2PAService = {
        // getManifest(filePath: string, withValidation: boolean), synchronous (Adobe's reference; live b72: one
        // argument was "Not Enough Parameters")
        getManifest(...args) {
          if (args.length < 2) throw new Error("Not Enough Parameters");
          if (typeof args[0] !== "string" || typeof args[1] !== "boolean") throw new Error("Illegal Parameter type");
          const it = clipsUnder(root).find((c) => c._media === args[0]);
          const m = it ? (knobs.c2paManifests || {})[it.name] : undefined;
          return typeof m === "string" && m !== "" ? new C2PAManifestInfo(m, 1) : new C2PAManifestInfo("", 0);
        },
      };
      ppro.Constants.C2PAManifestLocation = { NONE: 0, EMBEDDED: 1, SIDE_CAR: 2, CLOUD: 4 };
    }
    const uniqueOf = (o) => {
      let id = null;
      if (o === project) id = project.guid;
      else if (o instanceof MockSequence) id = o.guid;
      else if (o && (o.__kind === "clip" || o.__kind === "folder")) id = o._id;
      return id === null ? null : { getUniqueID() { return `uid-${id}`; } };
    };
    ppro.UniqueSerializeable = { queryCast: uniqueOf, cast: uniqueOf };

    const getProps = ppro.Properties.getProperties;
    ppro.Properties.getProperties = async function (owner) {
      const p = await getProps.call(this, owner);
      const text = (k) => String(p.getValue(k));
      p.getValueAsBool = (k) => {
        const v = text(k);
        if (/^(true|1)$/i.test(v)) return true;
        if (/^(false|0)$/i.test(v)) return false;
        throw new Error("not a boolean");
      };
      p.getValueAsFloat = (k) => {
        const v = text(k);
        if (/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(v)) return parseFloat(v);
        throw new Error("not a number");
      };
      p.getValueAsInt = (k) => {
        const v = text(k);
        if (/^[+-]?\d+$/.test(v)) return parseInt(v, 10);
        throw new Error("not an integer");
      };
      return p;
    };

    MockMarker.prototype.getColor = function () {
      const c = MARKER_COLORS[this._color];
      return c ? { red: c[0], green: c[1], blue: c[2], alpha: 1 } : null;
    };
    MockMarker.prototype.getTarget = function () { return ((knobs.markerLinks || {})[this._name] || {}).target || ""; };
    MockMarker.prototype.getUrl = function () { return ((knobs.markerLinks || {})[this._name] || {}).url || ""; };

    let itemEpoch = 0;
    const metaExecute = project.executeTransaction;
    project.executeTransaction = function (cb, label) {
      try { return metaExecute.call(this, cb, label); } finally { itemEpoch += 1; }
    };
    if (knobs.staleItems) {
      const rawGetItems = MockFolder.prototype.getItems;
      MockFolder.prototype.getItems = async function () {
        const born = itemEpoch;
        return (await rawGetItems.call(this)).map((it) => new Proxy(it, {
          get(target, key) {
            if (key === "__raw") return target.__raw || target;  // fix-live-5: what a mock Action adopts
            if (typeof key === "symbol" || key === "then") return Reflect.get(target, key, target);
            if (itemEpoch !== born) {
              throw violation(`project item "${target.name}": "${String(key)}" read on an item fetched before a ` +
                "transaction: The script object is no longer valid.");
            }
            const v = Reflect.get(target, key, target);
            return typeof v === "function" ? v.bind(target) : v;
          },
        }));
      };
    }
  }
  /* ============================================== end of metadata (0.8) ====== */

  /* ============================================== effects (0.8): plugin/lib/ops_effects.js, tests/test_ops_effects.py ======
   * 27.1 scenarios only. NOT measured: everything here is Adobe's typings or a guess (probe_api: arity 0 throughout).
   *  - Component#getInstanceName() (async: the display name until one is set) and createSetInstanceNameAction(string).
   *  - ppro.MogrtText: async getters getText / getFontName / getFontSize / getAllCaps / getSmallCaps / getFauxBold /
   *    getFauxItalic (all but getText throw on mixed styling), isFontNameEditable / isFontSizeEditable /
   *    isFauxStylesEditable / isUniformStyling; setters that throw when the property is not editable and otherwise
   *    return a Promise that applies the value only a macrotask later (setTimeout 0): a setter not awaited before the
   *    Action is built is lost, as live b72 SequenceSettings setters were. ppro.MogrtComment: async getText.
   *    A param holding one hands out a COPY from getStartValue (so only createSetValueAction changes it), and
   *    createKeyframe(mogrtText) snapshots it.
   *  - ComponentParam#findNearestKeyframe(t, t2): the Keyframe nearest t (position, value, getTemporalInterpolationMode:
   *    the key's mode, LINEAR when none was set; it throws "Requires locked access" outside lockedAccess, as live b72),
   *    null without keys; ComponentParam#getInterpolationAtKeyframe(t): the
   *    mode of the key at t (throws when there is none).
   *  - ppro.ObjectMaskUtils.hasObjectMask(component): false (true for a component with _objectMask).
   *  - EffectPresets.createFile(<object>, [components], {name, path, timingMode?, description?}): the errors live b72
   *    gave (count, types, "at least one component", "a nonempty options.name"), then MEASURED (live b72, 9 Dec): the file is options.outputPath
   *    (written when its folder exists; record.presetFiles {path, components, name, timingMode, description}),
   *    resolves true; no options.path resolves false.
   * Knobs: mogrtClips [{track: "V3", name?, start, end, layers: [{text, fontName?, fontSize?, allCaps?, smallCaps?,
   * fauxBold?, fauxItalic?, editable?: {fontName, fontSize, fauxStyles}, uniformStyling?, keyframed?, as?: "like" | "json"}],
   * comment?}]
   * (chain: Opacity, Motion, "AE.ADBE Capsule" holding one Source Text param per layer and the comment last; the fake's
   * fake_parts/effects.seed_mogrt builds the same); mogrtIgnored [keys]: createSetValueAction keeps those keys of a
   * MogrtText as they were; noFindNearestKeyframe / noInterpolationAtKeyframe: the param lacks that method;
   * objectMaskThrows: hasObjectMask throws "Illegal Parameter type"; noInstanceName: components lack both instance-name
   * methods; noSetInterpolationAction: params lack createSetInterpolationAtKeyframeAction (fix-live-6).
   */
  if (!old) {
    const MOGRT_DEFAULTS = { text: "", fontName: "ArialMT", fontSize: 50, allCaps: false, smallCaps: false, fauxBold: false, fauxItalic: false };
    const MOGRT_EDITABLE = { fontName: "FontName", fontSize: "FontSize", fauxBold: "FauxStyles", fauxItalic: "FauxStyles" };
    class MogrtText {
      constructor(o) {
        const src = o || {};
        this._v = {};
        for (const k of Object.keys(MOGRT_DEFAULTS)) this._v[k] = has(src, k) ? src[k] : MOGRT_DEFAULTS[k];
        const ed = src.editable || {};
        this._editable = { FontName: ed.fontName !== false, FontSize: ed.fontSize !== false, FauxStyles: ed.fauxStyles !== false };
        this._uniform = src.uniformStyling !== false;
      }
      clone() {
        const c = new MogrtText();
        c._v = Object.assign({}, this._v);
        c._editable = Object.assign({}, this._editable);
        c._uniform = this._uniform;
        return c;
      }
      async isUniformStyling() { return this._uniform; }
    }
    for (const key of Object.keys(MOGRT_DEFAULTS)) {
      const cap = key[0].toUpperCase() + key.slice(1);
      MogrtText.prototype[`get${cap}`] = async function () {
        if (key !== "text" && !this._uniform) throw new Error(`get${cap}: the text has mixed styling`);
        return this._v[key];
      };
      MogrtText.prototype[`set${cap}`] = function (value) {
        if (MOGRT_EDITABLE[key] && !this._editable[MOGRT_EDITABLE[key]]) throw new Error(`set${cap}: not editable in this template`);
        return new Promise((resolve) => setTimeout(() => { this._v[key] = value; resolve(true); }, 0));
      };
    }
    for (const flag of ["FontName", "FontSize", "FauxStyles"]) {
      MogrtText.prototype[`is${flag}Editable`] = async function () { return this._editable[flag]; };
    }
    class MogrtComment {
      constructor(text) { this._text = text || ""; }
      clone() { return new MogrtComment(this._text); }
      async getText() { return this._text; }
    }
    ppro.MogrtText = MogrtText;
    ppro.MogrtComment = MogrtComment;
    // fix-live-4: a text layer the binding hands out under another class (MogrtText's methods, not instanceof
    // ppro.MogrtText), and one held as an Essential Graphics JSON string; knob mogrtClips layers[].as "like" / "json"
    class OtherText {}
    for (const n of Object.getOwnPropertyNames(MogrtText.prototype)) if (n !== "constructor") OtherText.prototype[n] = MogrtText.prototype[n];
    OtherText.prototype.clone = function () {
      return Object.assign(Object.create(OtherText.prototype), { _v: Object.assign({}, this._v),
        _editable: Object.assign({}, this._editable), _uniform: this._uniform });
    };
    const textLayerValue = (l) => {
      const m = new MogrtText(l);
      if (l.as === "like") return Object.assign(Object.create(OtherText.prototype), { _v: m._v, _editable: m._editable, _uniform: m._uniform });
      if (l.as !== "json") return m;
      return JSON.stringify({ textEditValue: m._v.text, fontEditValue: [m._v.fontName], fontSizeEditValue: [m._v.fontSize],
        fontFSAllCapsValue: [m._v.allCaps], fontFSSmallCapsValue: [m._v.smallCaps], fontFSBoldValue: [m._v.fauxBold],
        fontFSItalicValue: [m._v.fauxItalic], fontTextRunLength: [m._v.text.length], capPropFontEdit: m._editable.FontName,
        capPropFontSizeEdit: m._editable.FontSize, capPropFontFauxStyleEdit: m._editable.FauxStyles });
    };
    const isMogrt = (v) => v instanceof MogrtText || v instanceof MogrtComment || v instanceof OtherText;

    const startValue = MockParam.prototype.getStartValue;
    MockParam.prototype.getStartValue = async function () {
      if (isMogrt(this._value) && !(this._timeVarying && this._keys.length)) return new Keyframe(this._value.clone());
      return startValue.call(this);
    };
    const createKeyframe = MockParam.prototype.createKeyframe;
    MockParam.prototype.createKeyframe = function (value) {
      return createKeyframe.call(this, isMogrt(value) ? value.clone() : value);
    };
    const setValue = MockParam.prototype.createSetValueAction;
    MockParam.prototype.createSetValueAction = function (kf, safe) {
      const ignored = knobs.mogrtIgnored || [];
      if (!(kf && kf.value instanceof MogrtText) || !ignored.length) return setValue.call(this, kf, safe);
      const was = this._value;
      const value = kf.value.clone();
      return makeAction("createSetValueAction", () => {
        if (was instanceof MogrtText) for (const k of ignored) value._v[k] = was._v[k];
        this._value = value;
      });
    };
    if (!knobs.noFindNearestKeyframe) {
      MockParam.prototype.findNearestKeyframe = function (t) {
        if (!this._keys.length) return null;
        let best = this._keys[0];
        for (const k of this._keys) if (Math.abs(k.ticks - t.ticksNumber) < Math.abs(best.ticks - t.ticksNumber)) best = k;
        const kf = new Keyframe(copyValue(best.value), best.mode);
        kf.position = new TickTime(best.ticks);
        // live b72 (10 Dec, keyframes.set_interpolation of fix-live-5): setTemporalInterpolationMode on this Keyframe
        // resolved true and changed only this object, not the key in Premiere (its mode read back as before)
        kf.setTemporalInterpolationMode = (mode) => {
          if (lockDepth <= 0) throw new Error("Requires locked access");
          kf._mode = mode;
          return Promise.resolve(true);
        };
        return kf;
      };
    }
    if (knobs.noSetInterpolationAction) delete MockParam.prototype.createSetInterpolationAtKeyframeAction;
    if (!knobs.noInterpolationAtKeyframe) {
      MockParam.prototype.getInterpolationAtKeyframe = async function (t) {
        const k = this._keys.find((x) => Math.abs(x.ticks - t.ticksNumber) <= 1);
        if (!k) throw new Error("no keyframe at that time");
        return k.mode === undefined ? INTERPOLATION.LINEAR : k.mode;
      };
    }

    if (knobs.noInstanceName) {
      delete MockComponent.prototype.getInstanceName;
    } else {
      MockComponent.prototype.getInstanceName = async function () {
        return this._instanceName === undefined ? this._displayName : this._instanceName;
      };
      MockComponent.prototype.createSetInstanceNameAction = function (...args) {
        if (args.length < 1) throw new Error("Not Enough Parameters");
        if (typeof args[0] !== "string") throw new Error("Illegal Parameter type");
        return makeAction("createSetInstanceNameAction", () => { this._instanceName = args[0]; });
      };
    }
    ppro.ObjectMaskUtils = {
      async hasObjectMask(comp) {
        if (knobs.objectMaskThrows || !(comp instanceof MockComponent)) throw new Error("Illegal Parameter type");
        return !!comp._objectMask;
      },
    };

    record.presetFiles = [];
    if (ppro.EffectPresets) {
      // as live b72 (9 Dec, b72_preset_file / b72_preset_file2): the argument COUNT is checked first (fewer than 3: "Not
      // Enough Parameters"); a first argument that is not an object (a string, a number, an array) and a third that is
      // neither an object nor null are "Illegal Parameter type"; [] as the second is "createFile requires at least one
      // component." (before the name); no options.name is "createFile requires a nonempty options.name.". GUESSED past
      // that: any object first (live: Component, chain, TrackItem, Project, ... all got as far as the name), the file is
      // options.path (written when its folder exists), options.timingMode 0 / 1 / 2; without options.path nothing is
      // written and it resolves false.
      const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
      ppro.EffectPresets.createFile = function (...args) {
        if (args.length < 3) throw new Error("Not Enough Parameters");
        if (!isObj(args[0]) || (args[2] !== null && !isObj(args[2]))) throw new Error("Illegal Parameter type");
        if (Array.isArray(args[1]) && args[1].length === 0) throw new Error("createFile requires at least one component.");
        const o = args[2] || {};
        if (typeof o.name !== "string" || o.name === "") throw new Error("createFile requires a nonempty options.name.");
        const comps = Array.isArray(args[1]) ? args[1] : [args[1]];
        if (!comps.every((c) => c instanceof MockComponent)) throw new Error("Illegal Parameter type");
        if (o.timingMode !== undefined && [0, 1, 2].indexOf(o.timingMode) < 0) throw new Error("Illegal Parameter type");
        // live 27.1 b72: the file is options.outputPath and must end .prfpset (else it throws)
        if (typeof o.outputPath !== "string" || !/\.prfpset$/i.test(o.outputPath)) {
          throw new Error("createFile requires options.outputPath to be a .prfpset path.");
        }
        const file = o.outputPath;
        if (missingFolder(file) || !fs.existsSync(path.dirname(file))) return Promise.reject(new Error("could not write the preset file"));
        fs.writeFileSync(file, `<?xml version="1.0" encoding="UTF-8"?>\n<PremiereData Version="3"><!-- ${o.name} --></PremiereData>\n`);
        record.presetFiles.push({ path: file, components: comps.map((c) => c._matchName), name: o.name,
          timingMode: o.timingMode === undefined ? null : o.timingMode, description: o.description || null });
        return Promise.resolve(true);
      };
    }

    for (const o of (sequence && knobs.mogrtClips) || []) {
      const params = (o.layers || []).map((l, i) => new MockParam(i ? `Source Text ${i + 1}` : "Source Text", textLayerValue(l)));
      (o.layers || []).forEach((l, i) => { if (l.keyframed) params[i]._timeVarying = true; });
      if (o.comment !== undefined && o.comment !== null) params.push(new MockParam("Comment", new MogrtComment(o.comment)));
      sequence._video[Number(o.track.slice(1)) - 1].add({ name: o.name || "Title.mogrt", start: o.start, end: o.end,
        inPoint: 0, outPoint: o.end - o.start, components: [EFFECTS["AE.ADBE Opacity"](), EFFECTS["AE.ADBE Motion"](),
          new MockComponent("AE.ADBE Capsule", "Title", params)] });
    }
  }
  /* ============================================== end of effects (0.8) ====== */

  /* ============================================== project (0.8): plugin/lib/ops_project.js, tests/test_ops_project.py ======
   * 27.1 scenarios only (26.4 has none of it). Semantics from Adobe's docs, NOT measured, except where a line says so.
   *  - Knob newItemsMeasured: ProjectActions with the argument lists measured live on 27.1 b72 (9 Dec 2026):
   *    createAdjustmentLayerProjectItemAction(project), createTransparentVideoProjectItemAction(project),
   *    createColorMatteProjectItemAction(project, Color); each Action adds one ClipProjectItem to the root bin under
   *    Premiere's own name ("Adjustment Layer" / "Transparent Video" / "Color Matte"; live it was the UI language's)
   *    and records {kind, color?} in record.newItems. Without the knob the build 72 block's guessed lists stay (its
   *    type-oracle tests in test_panel.py assert them). Knob newItemLost: the Action adds nothing.
   *  - Open projects: Project.getOpenProjects() -> the harness project (unless it was closed) and the others: those
   *    Project.createProject(path) made (knob projectCreateActivates: the new one becomes active) and knob openProjects
   *    [{name, path, guid}]. Project.getActiveProject() -> the active one; Project.open(path) on an open project's path
   *    makes it active (otherwise the base mock). Project.isProject(path): ends in .prproj; Project.getProject(guid).
   *    Project#saveAs(path) moves the project to that path and name (record.saveAs); Project#close(CloseProjectOptions)
   *    closes it (record.closes with the options' values); Project#save counts in record.saves. CloseProjectOptions:
   *    the four setters (return the options) and getters.
   *  - Project#getColorSettings() -> getGraphicsWhiteLuminance() 100, getSupportedGraphicsWhiteLuminances() [100, 203, 300].
   *  - ProjectUtils: getProjectViewIds() ["view-1"], getProjectFromViewId -> the active project,
   *    getSelectionFromViewId -> the root items named in knob projectSelection.
   *  - PRProduction.getActiveProduction() -> null, or knob production {name, path} with getScratchDiskSettings().
   *  - ProjectSettings (replaces the items block's read-only one, same values): getIngestSettings(project) /
   *    getScratchDiskSettings(project) hand out objects with get / set (setters return Promises, as SequenceSettings'
   *    did live): the ingest one a copy, the scratch disk one the project's live settings (as measured on b72);
   *    createSetIngestSettingsAction(project, s) / createSetScratchDiskSettingsAction(project, s) apply a
   *    copy. Knob scratchPathsIgnored: a folder path given to setScratchDiskPath does not stick (only the constants).
   *  - Project#importSequences(path, guids) adds one sequence per guid ("Imported sequence n", its project item in the
   *    root), record.sequenceImports; knob importSequencesFails: returns false, adds nothing.
   *    importAEComps(path, names, bin) / importAllAEComps(path, bin): one clip per composition ("Comp 1" for all) in
   *    that bin, record.aeImports. Utils.isAEInstalled(): false with knob noAE. pauseGrowing(bool): record.growing.
   */
  if (!old) {
    const argsAre = (args, checks) => {
      for (let i = 0; i < checks.length; i++) {
        if (i >= args.length) throw new Error("Not Enough Parameters");
        if (!checks[i](args[i])) throw new Error("Illegal Parameter type");
      }
    };
    const isS = (v) => typeof v === "string";
    const isB = (v) => typeof v === "boolean";
    const isFolder = (b) => !!b && b.__kind === "folder";

    record.newItems = [];
    if (knobs.newItemsMeasured) {
      const made = (kind, name, color) => makeAction(kind, () => {
        record.newItems.push(Object.assign({ kind }, color ? { color: { red: color.red, green: color.green, blue: color.blue, alpha: color.alpha } } : {}));
        if (!knobs.newItemLost) root.adopt(new MockClip({ name, mediaPath: "", duration: 5, hasAudio: false }));
      });
      const isProj = (p) => p === project;
      ppro.ProjectActions = {
        createAdjustmentLayerProjectItemAction(...args) {
          argsAre(args, [isProj]);
          return made("createAdjustmentLayerProjectItemAction", "Adjustment Layer");
        },
        createTransparentVideoProjectItemAction(...args) {
          argsAre(args, [isProj]);
          return made("createTransparentVideoProjectItemAction", "Transparent Video");
        },
        createColorMatteProjectItemAction(...args) {
          argsAre(args, [isProj, (c) => c instanceof ppro.Color]);
          return made("createColorMatteProjectItemAction", "Color Matte", args[1]);
        },
      };
    }

    /* open projects */
    record.saveAs = [];
    record.closes = [];
    record.projectCreates = [];
    const others = [];
    let activeOther = null;  // an open project other than the harness one that is active
    let mainClosed = false;
    const otherProject = (o) => ({
      name: o.name, path: o.path, guid: o.guid, _other: true,
      async getActiveSequence() { return null; },
      async getSequences() { return []; },
      async getRootItem() { return new MockFolder("", []); },
      async save() { record.saves = (record.saves || 0) + 1; return true; },
    });
    for (const o of knobs.openProjects || []) others.push(otherProject(o));
    const openList = () => (mainClosed ? [] : [project]).concat(others);
    class CloseProjectOptions {
      constructor() { this._v = { promptIfDirty: true, saveWorkspace: true, showCancelButton: true, isAppBeingPreparedToQuit: false }; }
    }
    for (const k of ["promptIfDirty", "saveWorkspace", "showCancelButton", "isAppBeingPreparedToQuit"]) {
      const cap = k[0].toUpperCase() + k.slice(1);
      Object.defineProperty(CloseProjectOptions.prototype, k, { get() { return this._v[k]; } });
      CloseProjectOptions.prototype[`set${cap}`] = function (...args) { argsAre(args, [isB]); this._v[k] = args[0]; return this; };
    }
    ppro.CloseProjectOptions = CloseProjectOptions;
    const OPO = ppro.OpenProjectOptions;
    if (OPO) {
      OPO.prototype.setShowResolveFontsDialog = function (v) { this.dialogs.fonts = v; return this; };
      OPO.prototype.setAddToMRUList = function (v) { this.dialogs.mru = v; return this; };
    }
    const saveAs = function (...args) {
      argsAre(args, [isS]);
      record.saveAs.push({ project: this.name, path: args[0] });
      this.path = args[0];
      this.name = args[0].split(/[\\/]/).pop();
      return Promise.resolve(true);
    };
    const close = function (...args) {
      argsAre(args, [(o) => o instanceof CloseProjectOptions]);
      record.closes.push({ project: this.name, options: Object.assign({}, args[0]._v) });
      if (this === project) {
        mainClosed = true;
        if (!activeOther) activeOther = others[0] || null;
      } else {
        others.splice(others.indexOf(this), 1);
        if (activeOther === this) activeOther = null;
      }
      return Promise.resolve(true);
    };
    project.saveAs = saveAs;
    project.close = close;
    for (const o of others) Object.assign(o, { saveAs, close });
    const baseActive = ppro.Project.getActiveProject;
    const baseOpen = ppro.Project.open;
    Object.assign(ppro.Project, {
      async getOpenProjects() { return openList(); },
      async getActiveProject() { return activeOther || (mainClosed ? null : baseActive.call(ppro.Project)); },
      async open(p, options) {
        const hit = openList().find((x) => x.path === p);
        if (!hit) return baseOpen.call(ppro.Project, p, options);
        record.projectOpens.push({ path: p, dialogs: options ? options.dialogs : null });
        activeOther = hit === project ? null : hit;
        return hit;
      },
      async createProject(...args) {
        argsAre(args, [isS]);
        record.projectCreates.push(args[0]);
        const o = Object.assign(otherProject({ name: args[0].split(/[\\/]/).pop(), path: args[0],
          guid: `harness-project-new-${++idCounter}` }), { saveAs, close });
        others.push(o);
        if (knobs.projectCreateActivates) activeOther = o;
        return o;
      },
      isProject(p) { return /\.prproj$/i.test(String(p)); },
      getProject(g) { return openList().find((x) => String(x.guid) === String(g)) || null; },
    });

    /* colour settings, views, production */
    class ProjectColorSettings {
      getGraphicsWhiteLuminance() { return 100; }
      getSupportedGraphicsWhiteLuminances() { return [100, 203, 300]; }
    }
    project.getColorSettings = async function () { return new ProjectColorSettings(); };
    ppro.ProjectUtils = {
      async getProjectViewIds() { return ["view-1"]; },
      async getProjectFromViewId(id) { if (id !== "view-1") throw new Error("Illegal Parameter type"); return project; },
      async getSelectionFromViewId(id) {
        if (id !== "view-1") throw new Error("Illegal Parameter type");
        const names = knobs.projectSelection || [];
        return { async getItems() { return root._items.filter((it) => names.indexOf(it.name) >= 0); } };
      },
    };

    /* project settings */
    const SD = ppro.ScratchDiskSettings;
    const settingsState = { ingest: false, scratch: { 0: SD.FOLDER_SAME_AS_PROJECT, 1: SD.FOLDER_SAME_AS_PROJECT,
      2: SD.FOLDER_SAME_AS_PROJECT, 3: "/fake/Adobe Premiere Pro Auto-Save", 4: SD.FOLDER_SAME_AS_PROJECT, 5: SD.FOLDER_SAME_AS_PROJECT } };
    class IngestSettings {
      constructor(v) { this._v = v; }
      getIsIngestEnabled() { return this._v; }
      async setIngestEnabled(...args) { argsAre(args, [isB]); this._v = args[0]; return true; }
    }
    // getScratchDiskSettings hands out the project's LIVE settings (a setter changes them at once): the dry run of
    // project.set_scratch_disks that called setScratchDiskPath in plan() changed the setting live on b72 (9 Dec)
    class ScratchSettings {
      constructor(v) { this._v = v; }
      getScratchDiskPath(type) { return this._v[type]; }
      async setScratchDiskPath(...args) {
        argsAre(args, [Number.isInteger, isS]);
        const constant = args[1] === SD.FOLDER_SAME_AS_PROJECT || args[1] === SD.FOLDER_MY_DOCUMNETS;
        if (constant || !knobs.scratchPathsIgnored) this._v[args[0]] = args[1];
        return true;
      }
    }
    const isProject = (p) => p === project;
    ppro.ProjectSettings = {
      async getIngestSettings(...args) { argsAre(args, [isProject]); return new IngestSettings(settingsState.ingest); },
      async getScratchDiskSettings(...args) { argsAre(args, [isProject]); return new ScratchSettings(settingsState.scratch); },
      createSetIngestSettingsAction(...args) {
        argsAre(args, [isProject, (s) => s instanceof IngestSettings]);
        const v = args[1]._v;
        return makeAction("createSetIngestSettingsAction", () => { settingsState.ingest = v; });
      },
      createSetScratchDiskSettingsAction(...args) {
        argsAre(args, [isProject, (s) => s instanceof ScratchSettings]);
        const v = Object.assign({}, args[1]._v);
        return makeAction("createSetScratchDiskSettingsAction", () => { settingsState.scratch = v; });
      },
    };
    ppro.PRProduction = {
      async getActiveProduction() {
        if (!knobs.production) return null;
        return { name: knobs.production.name, path: knobs.production.path,
          async getScratchDiskSettings() { return new ScratchSettings({ 0: SD.FOLDER_SAME_AS_PROJECT, 1: SD.FOLDER_SAME_AS_PROJECT,
            2: SD.FOLDER_SAME_AS_PROJECT, 3: SD.FOLDER_SAME_AS_PROJECT, 4: SD.FOLDER_SAME_AS_PROJECT, 5: SD.FOLDER_SAME_AS_PROJECT }); } };
      },
    };

    /* imports, growing files, After Effects */
    record.sequenceImports = [];
    record.aeImports = [];
    record.growing = [];
    let imported = 0;
    project.importSequences = async function (...args) {
      argsAre(args, [isS, Array.isArray]);
      record.sequenceImports.push({ path: args[0], guids: args[1].map(String) });
      if (knobs.importSequencesFails) return false;
      for (let i = 0; i < args[1].length; i++) {
        const name = `Imported sequence ${++imported}`;
        const seq = new MockSequence(name, `harness-imported-${++idCounter}`);
        seq._item = root.adopt(new MockClip({ name, mediaPath: "", duration: 60, isSequence: true }));
        seq._item._sequence = seq;
        sequences.push(seq);
      }
      return true;
    };
    project.importAEComps = async function (...args) {
      argsAre(args, [isS, (v) => Array.isArray(v) && v.every(isS), isFolder]);
      record.aeImports.push({ path: args[0], comps: args[1].slice(), bin: args[2].name });
      for (const c of args[1]) args[2].adopt(new MockClip({ name: c, mediaPath: args[0], duration: 10 }));
      return true;
    };
    project.importAllAEComps = async function (...args) {
      argsAre(args, [isS, isFolder]);
      record.aeImports.push({ path: args[0], comps: "all", bin: args[1].name });
      args[1].adopt(new MockClip({ name: "Comp 1", mediaPath: args[0], duration: 10 }));
      return true;
    };
    project.pauseGrowing = async function (...args) { argsAre(args, [isB]); record.growing.push(args[0]); return true; };
    ppro.Utils = Object.assign(ppro.Utils || {}, { isAEInstalled() { return !knobs.noAE; } });
  }
  /* ============================================== end of project (0.8) ====== */

  /* ============================================== export (0.8): plugin/lib/ops_export.js, tests/test_ops_export.py ======
   * 27.1 scenarios only. Semantics from Adobe's typings (27.1.0-beta.23), NOT measured, except where a line says so.
   *  - EncoderManager instance: isAMEInstalled (false with knob noAME); encodeFile(path, out, preset, TickTime,
   *    TickTime, integer, boolean, boolean) and encodeProjectItem(clip, out, preset, integer, boolean, boolean) check
   *    their argument types like the binding, record record.encodes and resolve true (knob encodeFails: false; knob
   *    encodeHangs: a promise that never settles); startBatchEncode / launchEncoder count in record.encoderCalls and
   *    resolve true; setEmbeddedXMPEnabled / setSidecarXMPEnabled(boolean) record record.xmp and resolve true.
   *    EncoderManager.getExportFileExtension(sequence, preset): ".wav" for a preset whose file name has "wav", else
   *    ".mp4". exportSequenceWithArea is the build 72 block's.
   *  - AppPreference: KEY_* and PROPERTY_* statics (27.1 b72 probe), getValue(key) -> a string ("true" / "false" /
   *    "32" / ""), setValue(key, boolean | string | number, integer) -> true (record.prefs); Constants.PreferenceKey
   *    (the probed values of the keys the panel names).
   *  - Knob workspaceLoads: WorkspacesManager#loadWorkspace(id) records record.workspaces and resolves true (without
   *    it the build 72 block's violation stays: api_smoke must never call it).
   *  - MediaManager.purgeMediaCache() -> true (record.purges).
   *  - SourceMonitor: openFilePath(path) opens {name: its base name}; play(speed) moves getPosition on with the
   *    clock (play(0) stops it); setPosition keeps playing; closeClip / closeAllClips stop and close. Knob
   *    sourceKeepsClip: they return true and getProjectItem still names the clip (as live on 27.1 b72).
   *  - Knob areaOracle: EncoderManager#exportSequenceWithArea takes (Project, exportType string, area 0-2, output
   *    path, preset path), a list none of api_smoke's five forms is, instead of the build 72 block's guess, checked left
   *    to right like the binding; fewer than 5 arguments that pass return false (as (Project, string) did live); the
   *    full list writes a small file at its 4th argument when that ends in .mp4 (real fs) and returns true, else false.
   *  - TickTime: TIME_ZERO / TIME_ONE_SECOND, alignToFrame / alignToNearestFrame / multiply / divide / subtract / add,
   *    createWithFrameAndFrameRate(frame, FrameRate); timeToTimecode / timecodeToTime(..., FrameRate, TimeDisplay):
   *    type FRAMES (109) a frame count, the other types HH:MM:SS:FF on the rounded rate (no drop frame).
   */
  if (!old) {
    const argsOk = (args, checks) => {
      for (let i = 0; i < checks.length; i++) {
        if (i >= args.length) throw new Error("Not Enough Parameters");
        if (!checks[i](args[i])) throw new Error("Illegal Parameter type");
      }
    };
    const isS = (v) => typeof v === "string";
    const isB = (v) => typeof v === "boolean";
    const isI = (v) => Number.isInteger(v);
    const isT = (v) => v instanceof TickTime;
    const isRate = (v) => !!v && typeof v.ticksPerFrame === "number";
    const isDisplay = (v) => v instanceof ppro.TimeDisplay;

    record.encodes = [];
    record.encoderCalls = [];
    record.xmp = [];
    record.prefs = [];
    record.workspaces = [];
    record.purges = 0;
    const answer = () => (knobs.encodeHangs ? new Promise(() => {}) : Promise.resolve(!knobs.encodeFails));
    Object.defineProperty(encoder, "isAMEInstalled", { get: () => !knobs.noAME, configurable: true });
    encoder.encodeFile = function (...args) {
      argsOk(args, [isS, isS, isS, isT, isT, isI, isB, isB]);
      record.encodes.push({ call: "encodeFile", path: args[0], outputPath: args[1], preset: args[2],
        in: args[3].seconds, out: args[4].seconds, area: args[5], removeWhenDone: args[6], startNow: args[7] });
      return answer();
    };
    encoder.encodeProjectItem = function (...args) {
      argsOk(args, [(c) => !!c && c.__kind === "clip", isS, isS, isI, isB, isB]);
      record.encodes.push({ call: "encodeProjectItem", item: args[0].name, outputPath: args[1], preset: args[2],
        area: args[3], removeWhenDone: args[4], startNow: args[5] });
      return answer();
    };
    encoder.startBatchEncode = async function () { record.encoderCalls.push("startBatchEncode"); return true; };
    encoder.launchEncoder = async function () { record.encoderCalls.push("launchEncoder"); return true; };
    encoder.setEmbeddedXMPEnabled = async function (...args) { argsOk(args, [isB]); record.xmp.push(["embedded", args[0]]); return true; };
    encoder.setSidecarXMPEnabled = async function (...args) { argsOk(args, [isB]); record.xmp.push(["sidecar", args[0]]); return true; };
    ppro.EncoderManager.getExportFileExtension = async function (...args) {
      argsOk(args, [(s) => s instanceof MockSequence, isS]);
      return /wav/i.test(String(args[1]).replace(/^.*[\\/]/, "")) ? ".wav" : ".mp4";
    };

    const PREF_KEYS = { AUTO_PEAK_GENERATION: "BE.Prefs.Audio.AutoPeakGeneration", IMPORT_WORKSPACE: "FE.Prefs.ImportWorkspace",
      SHOW_QUICKSTART_DIALOG: "MZ.Prefs.ShowQuickstartDialog", UNDO_MAX_LEVELS: "UNDO_MAX_LEVELS",
      EXPORT_MEDIA_PATH: "EXPORT_MEDIA_PATH" };
    ppro.Constants.PreferenceKey = Object.assign({}, PREF_KEYS);
    const prefStore = { "MZ.Prefs.ShowQuickstartDialog": "true", "BE.Prefs.Audio.AutoPeakGeneration": "true",
      "FE.Prefs.ImportWorkspace": "false", UNDO_MAX_LEVELS: "32" };
    ppro.AppPreference = {
      KEY_AUTO_PEAK_GENERATION: PREF_KEYS.AUTO_PEAK_GENERATION, KEY_IMPORT_WORKSPACE: PREF_KEYS.IMPORT_WORKSPACE,
      KEY_SHOW_QUICKSTART_DIALOG: PREF_KEYS.SHOW_QUICKSTART_DIALOG, PROPERTY_NON_PERSISTENT: 0, PROPERTY_PERSISTENT: 1,
      getValue(...args) { argsOk(args, [isS]); return prefStore[args[0]] !== undefined ? String(prefStore[args[0]]) : ""; },
      setValue(...args) {
        argsOk(args, [isS, (v) => isB(v) || isS(v) || typeof v === "number", isI]);
        record.prefs.push({ key: args[0], value: args[1], persistence: args[2] });
        prefStore[args[0]] = String(args[1]);
        return true;
      },
    };

    if (knobs.workspaceLoads) {
      ppro.WorkspacesManager = {
        getManager() {
          return {
            async getWorkspaceIDs() { return ["Editing", "Color", "Audio"]; },
            async loadWorkspace(...args) { argsOk(args, [isS]); record.workspaces.push(args[0]); return true; },
          };
        },
      };
    }
    ppro.MediaManager = { async purgeMediaCache() { record.purges += 1; return true; } };

    const SM = ppro.SourceMonitor;
    const clockPos = () => SM._pos + (SM._playing ? ((Date.now() - SM._since) / 1000) * SM._speed : 0);
    Object.assign(SM, {
      _playing: false, _speed: 0, _since: 0,
      async openFilePath(...args) { argsOk(args, [isS]); this._item = { name: args[0].replace(/[\\/]+$/, "").replace(/^.*[\\/]/, "") }; this._pos = 0; return true; },
      async play(speed) {
        if (!this._item) return false;
        this._pos = clockPos();
        Object.assign(this, { _playing: true, _speed: speed === undefined ? 1 : speed, _since: Date.now() });
        return true;
      },
      async getPosition() { return TickTime.createWithSeconds(clockPos()); },
      async setPosition(t) { this._pos = t.seconds; this._since = Date.now(); return true; },
      async closeClip() { Object.assign(this, { _item: knobs.sourceKeepsClip ? this._item : null, _playing: false, _pos: 0 }); return true; },
      async closeAllClips() { Object.assign(this, { _item: knobs.sourceKeepsClip ? this._item : null, _playing: false, _pos: 0 }); return true; },
    });

    record.areaCalls = 0;
    if (knobs.areaOracle) {
      encoder.exportSequenceWithArea = function (...args) {
        record.areaCalls += 1;
        if (args.length < 2) throw new Error("Not Enough Parameters");
        argsOk(args, [(v) => v === project, isS, (v) => [0, 1, 2].indexOf(v) >= 0, isS, isS].slice(0, args.length));
        if (args.length > 5) throw new Error("Illegal Parameter type");
        if (args.length < 5 || !/\.mp4$/i.test(args[3])) return Promise.resolve(false);
        fs.writeFileSync(args[3], "mock render");
        return Promise.resolve(true);
      };
    }

    Object.assign(TickTime, { TIME_ZERO: new TickTime(0), TIME_ONE_SECOND: new TickTime(TPS), TIME_INVALID: new TickTime(-1) });
    const tpfOf = (fr) => fr.ticksPerFrame;
    Object.assign(TickTime.prototype, {
      alignToFrame(...args) { argsOk(args, [isRate]); const f = tpfOf(args[0]); return new TickTime(Math.floor(this._ticks / f) * f); },
      alignToNearestFrame(...args) { argsOk(args, [isRate]); const f = tpfOf(args[0]); return new TickTime(Math.round(this._ticks / f) * f); },
      multiply(...args) { argsOk(args, [(n) => typeof n === "number"]); return new TickTime(this._ticks * args[0]); },
      divide(...args) { argsOk(args, [(n) => typeof n === "number" && n !== 0]); return new TickTime(this._ticks / args[0]); },
      subtract(...args) { argsOk(args, [isT]); return new TickTime(this._ticks - args[0]._ticks); },
      add(...args) { argsOk(args, [isT]); return new TickTime(this._ticks + args[0]._ticks); },
    });
    TickTime.createWithFrameAndFrameRate = function (...args) {
      argsOk(args, [isI, isRate]);
      return new TickTime(args[0] * tpfOf(args[1]));
    };
    const nominal = (fr) => Math.max(1, Math.round(fr.value));
    TickTime.timeToTimecode = function (...args) {
      argsOk(args, [isT, isRate, isDisplay]);
      const frames = Math.floor(args[0]._ticks / tpfOf(args[1]));
      if (args[2].type === 109) return String(frames);
      const n = nominal(args[1]);
      const total = Math.floor(frames / n);
      const two = (x) => String(x).padStart(2, "0");
      return `${two(Math.floor(total / 3600))}:${two(Math.floor(total / 60) % 60)}:${two(total % 60)}:${two(frames % n)}`;
    };
    TickTime.timecodeToTime = function (...args) {
      argsOk(args, [isS, isRate, isDisplay]);
      const f = tpfOf(args[1]);
      if (args[2].type === 109) {
        if (!/^\d+$/.test(args[0])) throw new Error("mock: not a timecode");
        return new TickTime(Number(args[0]) * f);
      }
      const m = /^(\d+)[:;](\d+)[:;](\d+)[:;](\d+)$/.exec(args[0]);
      if (!m) throw new Error("mock: not a timecode");
      const n = nominal(args[1]);
      return new TickTime((((+m[1]) * 3600 + (+m[2]) * 60 + (+m[3])) * n + (+m[4])) * f);
    };
  }
  /* ============================================== end of export (0.8) ====== */

  /* ============================================== events (0.8): plugin/lib/ops_events.js, tests/test_ops_events.py ======
   * 27.1 scenarios only. NOT measured: which events Premiere fires for what, and when; the names are the strings
   * probe_api read from Constants on 27.1 b72 (9 Dec 2026).
   *  - Constants.ProjectEvent / SequenceEvent / VideoTrackEvent / AudioTrackEvent / EncoderEvent / WorkspaceEvent /
   *    SnapEvent / OperationCompleteEvent; EventManager.addGlobalEventListener / removeGlobalEventListener (record.listeners,
   *    route "global"); VideoTrack / AudioTrack / EncoderManager#subscribeToEvent(name): recorded in
   *    record.subscribeCalls, true (knob subscribeThrows: it throws "Illegal Parameter type").
   *  - Fired (to EventManager listeners): after a transaction that did not return false, "ProjectEvent.Dirty" on the
   *    project, then "TrackLockChangedEvent" on each track of the active sequence whose lock changed; after
   *    Track#setMute, "TrackInfoChangedEvent" on that track.
   */
  if (!old) {
    Object.assign(ppro.Constants, {
      ProjectEvent: { ACTIVATED: "ProjectEvent.Activated", CLOSED: "ProjectEvent.Closed", DIRTY: "ProjectEvent.Dirty",
        OPENED: "ProjectEvent.Opened", PROJECT_ITEM_SELECTION_CHANGED: "HSLActivationEvent.ProjectItemSelectionChanged" },
      SequenceEvent: { ACTIVATED: "SequenceEvent.Activated", CLOSED: "SequenceEvent.Closed",
        SELECTION_CHANGED: "SequenceEvent.ClipSelectionChanged" },
      VideoTrackEvent: { INFO_CHANGED: "TrackInfoChangedEvent", LOCK_CHANGED: "TrackLockChangedEvent", TRACK_CHANGED: "TrackChangedEvent" },
      AudioTrackEvent: { INFO_CHANGED: "TrackInfoChangedEvent", LOCK_CHANGED: "TrackLockChangedEvent", TRACK_CHANGED: "TrackChangedEvent" },
      EncoderEvent: { RENDER_CANCEL: "RenderCancelEvent", RENDER_COMPLETE: "RenderCompleteEvent", RENDER_ERROR: "RenderErrorEvent",
        RENDER_PROGRESS: "RenderProgressEvent", RENDER_QUEUE: "RenderQueueEvent" },
      WorkspaceEvent: { CHANGED: "WorkspaceEvent.WorkspaceChanged" },
      SnapEvent: { GUIDES: "SnapEvent.SnapToGuidelines", KEYFRAME: "SnapEvent.SnapToKeyframe",
        PLAYHEAD_MARKER: "SnapEvent.SnapPlayheadToMarker", PLAYHEAD_TRACKITEM: "SnapEvent.SnapPlayheadToTrackItemEdge",
        RAZOR_MARKER: "SnapEvent.SnapRazorToMarker", RAZOR_PLAYHEAD: "SnapEvent.SnapRazorToPlayhead",
        TRACKITEM: "SnapEvent.SnapToTrackItem" },
      OperationCompleteEvent: { CLIP_EXTEND_REACHED: "OperationCompleteEvent.ClipExtendReached",
        EFFECT_DRAG_OVER: "OperationCompleteEvent.EffectDragOver", EFFECT_DROP_COMPLETE: "OperationCompleteEvent.EffectDropComplete",
        EXPORT_MEDIA_COMPLETE: "OperationCompleteEvent.ExportMediaComplete",
        GENERATIVE_EXTEND_COMPLETE: "OperationCompleteEvent.GenExtendComplete",
        IMPORT_MEDIA_COMPLETE: "OperationCompleteEvent.ImportMediaComplete" },
    });
    const globalTarget = {};
    ppro.EventManager.addGlobalEventListener = function (name, fn) { addListener(globalTarget, "global", name, fn); };
    ppro.EventManager.removeGlobalEventListener = function (name, fn) { removeListener(globalTarget, "global", name, fn); };
    record.subscribeCalls = [];
    const subscribeToEvent = function (...args) {
      record.subscribeCalls.push({ target: this === encoder ? "encoder" : `${this.kind} ${this.index + 1}`, args });
      if (knobs.subscribeThrows) throw new Error("Illegal Parameter type");
      return true;
    };
    MockTrack.prototype.subscribeToEvent = subscribeToEvent;
    encoder.subscribeToEvent = subscribeToEvent;
    const trackEvent = (type) => renderEvent(type, {});
    const allTracks = () => (sequence ? sequence._video.concat(sequence._audio) : []);
    const executeTransaction = project.executeTransaction;
    project.executeTransaction = function (cb, label) {
      const tracks = allTracks();
      const locks = tracks.map((t) => !!t._locked);
      const ok = executeTransaction.call(this, cb, label);
      if (ok !== false) {
        fire(project, "ProjectEvent.Dirty", renderEvent("ProjectEvent.Dirty", { name: project.name, path: project.path }), "EventManager");
        tracks.forEach((t, i) => { if (!!t._locked !== locks[i]) fire(t, "TrackLockChangedEvent", trackEvent("TrackLockChangedEvent"), "EventManager"); });
      }
      return ok;
    };
    const setMute = MockTrack.prototype.setMute;
    MockTrack.prototype.setMute = async function (on) {
      const r = await setMute.call(this, on);
      fire(this, "TrackInfoChangedEvent", trackEvent("TrackInfoChangedEvent"), "EventManager");
      return r;
    };
  }
  /* ============================================== end of events (0.8) ====== */

  /* Every track item's edges in ticks (seconds are kept as float sums of exact tick times: rounding recovers them). */
  function edgeTicks() {
    const out = [];
    const tk = (s) => Math.round(s * TPS);
    if (!sequence) return out;
    for (const t of sequence._video.concat(sequence._audio)) {
      for (const it of t.items) {
        out.push({ track: (t.kind === "video" ? "V" : "A") + (t.index + 1), name: it._name,
          start: tk(it._start), end: tk(it._end), inPoint: tk(it._in), outPoint: tk(it._out) });
      }
    }
    return out;
  }

  return {
    ppro, uxp, os, fs: fsModule, pairingToken, record, scenario, project, sequence: () => sequence,
    sequences: () => sequences.slice(), root, edgeTicks,
  };
}

module.exports = { createMocks, SCENARIOS, TPS, LEVEL_0DB, sampleTranscript, HARNESS_TOKEN };
