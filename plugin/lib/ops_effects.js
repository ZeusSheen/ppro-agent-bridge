/* ops_effects.js: the effects reads and ops of the whitelisted generic layer (see handlers_ops.js and ../../DEV_NOTES_0.8.md).
 *
 * Ops (in the request's one transaction): effect.set_instance_name (Component#createSetInstanceNameAction),
 * mogrt.set_text (MogrtText setters, then ComponentParam#createSetValueAction), effect.insert
 * (Video / AudioComponentChain#createInsertComponentAction), keyframes.set_interpolation
 * (ComponentParam#createSetInterpolationAtKeyframeAction on each key: live b72, 10 Dec, Keyframe#setTemporalInterpolationMode
 * on the Keyframe findNearestKeyframe gives returned true and changed nothing in Premiere). Direct (after it, not an undo step):
 * mogrt.insert (SequenceEditor#insertMogrtFromPath inside lockedAccess, past the end of the sequence only),
 * preset.save (EffectPresets.createFile, writes a .prfpset). Reads: effect.components, keyframes.interpolation,
 * mogrt.text, mogrt.installed_path (SequenceEditor.getInstalledMogrtPath). Evidence: pending live
 * (tests/live/cases/effects.py). Not here: SequenceEditor#insertMogrtFromLibrary (it names a Creative Cloud Libraries
 * item: an account and the network, nothing a local test project can name).
 *
 * What is known, and what is not (Premiere 27.1 build 72, 9 Dec 2026):
 *  - probe_api lists Component#getInstanceName / #createSetInstanceNameAction, Keyframe#getTemporalInterpolationMode,
 *    ComponentParam#findNearestKeyframe / #getInterpolationAtKeyframe, MogrtText (get / set Text, FontName, FontSize,
 *    AllCaps, SmallCaps, FauxBold, FauxItalic; is*Editable, isUniformStyling), MogrtComment#getText and
 *    ObjectMaskUtils.hasObjectMask, every one with arity 0. Adobe's typings: getInstanceName(): Promise<string>,
 *    createSetInstanceNameAction(name). None of them has run live through the bridge yet.
 *  - Many build 72 getters and setters return Promises: every getter here is awaited, and every MogrtText setter is
 *    awaited in plan(), before the Action is built (a setter not awaited before the Action was lost, live b72 on
 *    SequenceSettings).
 *  - Objects fetched before a transaction may be invalid after it: every read-back fetches the clip, its chain and the
 *    component or param again.
 *  - MogrtText: the inventory (uxp-port) and forum reports say the getters throw on mixed styling, the setters throw
 *    when the property is not editable, getValueAtTime is not supported for MogrtText / MogrtComment params, and that
 *    reading or writing MOGRT Source Text has failed on earlier builds. So the text is read with getStartValue (a
 *    param named like text that holds nothing known there: getValueAtTime at time 0 too), each getter on its own (null
 *    when it throws), and a key Premiere ignores is a read-back failure that names it. Live b72 (9 Dec) found no
 *    MogrtText by instanceof on Basic Title.mogrt, so an object with MogrtText's methods and a JSON string (the
 *    Essential Graphics text ExtendScript gave) count too; mogrt.text's `source` says which (api_smoke
 *    b72_mogrt_dump records what the params hold).
 *  - Keyframe modes: the panel never fetches a Keyframe by pointer (test_panel bans that call). A mode is read through
 *    the Keyframe ComponentParam#findNearestKeyframe(t, t) gives (its argument list is a guess; its position must be t),
 *    else ComponentParam#getInterpolationAtKeyframe(t). The reply names the source of each mode. Live b72: the first
 *    way threw "Requires locked access" outside a lock, so its calls run inside project.lockedAccess (a read; no
 *    Action, no transaction).
 *  - ObjectMaskUtils.hasObjectMask's argument is not measured: it is called with the component (a mask belongs to an
 *    effect); a throw or a non-boolean gives null and clip.objectMaskError says why.
 *  - EffectPresets.createFile: live b72 (9 Dec) arity 3; with null as the 3rd argument "createFile requires a nonempty
 *    options.name.", with [] as the 2nd "createFile requires at least one component.", a string first "Illegal
 *    Parameter type". preset.save calls it in ONE guessed form (PRESET_FORM, below); api_smoke b72_preset_file tries the
 *    others. PointF#distanceTo: a pure value helper, and no read here holds a
 *    PointF (point params read back as [x, y] live).
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const timeline = deps.timeline;
  const effects = deps.effects;
  const BridgeError = core.BridgeError;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;
  const TPS = core.TICKS_PER_SECOND;

  /* ---------- clips and components ---------- */

  /* The clip a {track, atSeconds} reference means (reads: video or audio): {tr, it, d}. */
  async function clipRef(seq, ref) {
    const tr = shared.parseTrack(ref.track);
    const it = await timeline.itemAt(seq, tr.kind, tr.index, ref.atSeconds);
    const d = timeline.requireSpan(await timeline.describeItem(it), tr.label);
    return { tr, it, d };
  }

  const briefClip = (c) => ({ track: c.tr.label, name: c.d.name, start: c.d.start, end: c.d.end });

  /* A getter's value, awaited (null when the method is missing, throws or gives undefined). */
  async function read(obj, fn) {
    if (!core.isFn(obj, fn)) return null;
    try {
      const v = await obj[fn]();
      return v === undefined ? null : v;
    } catch (e) {
      return null;
    }
  }

  const instanceNameOf = async (comp) => {
    const v = await read(comp, "getInstanceName");
    return v === null ? null : String(v);
  };

  /* The occurrence-th component of op.matchName on c's clip (param.set's rule): {comp, index, occurrence}. */
  async function componentRef(c, op, here) {
    const chain = await tryGet(() => c.it.getComponentChain());
    if (!chain) throw new BridgeError("NOT_FOUND", `${c.tr.label} @${op.atSeconds}s has no component chain.`);
    const names = await effects.chainMatchNames(chain);
    const occ = op.occurrence || 1;
    const idxs = effects.indexesOf(names, op.matchName);
    if (occ > idxs.length) {
      throw new BridgeError("NOT_FOUND", `${here}: the clip has ${idxs.length} ${op.matchName} component(s) ` +
        `(chain: ${names.join(", ")}).`, { data: { chain: names } });
    }
    const comp = tryGetSync(() => chain.getComponentAtIndex(idxs[occ - 1]));
    if (!comp) throw new BridgeError("NOT_FOUND", `${here}: the component could not be read.`);
    return { comp, index: idxs[occ - 1], occurrence: occ };
  }

  /* Where effect.insert's component went: an index i at which `now` is `before` with one entry more (every other entry
     in its order), or null. Of several such i (the new one next to a twin): the asked one whose entry is `name`, else
     any whose entry is `name` (name null: any), else the asked one, else the first. */
  function insertedAt(before, now, asked, name) {
    if (!Array.isArray(now) || now.length !== before.length + 1) return null;
    const fits = [];
    for (let i = 0; i < now.length; i++) {
      if (now.slice(0, i).concat(now.slice(i + 1)).every((m, j) => m === before[j])) fits.push(i);
    }
    const named = fits.filter((i) => name === null || now[i] === name);
    const pick = (list) => (list.indexOf(asked) >= 0 ? asked : list.length ? list[0] : null);
    const hit = pick(named);
    return hit !== null ? hit : pick(fits);
  }

  /* ---------- MOGRT text ---------- */

  const isText = (v) => typeof ppro.MogrtText === "function" && v instanceof ppro.MogrtText;
  const isComment = (v) => typeof ppro.MogrtComment === "function" && v instanceof ppro.MogrtComment;
  // Live b72 (9 Dec, uxp_live events): Premiere's Basic Title.mogrt placed by mogrt.insert, and no param of its chain
  // held a MogrtText by instanceof. Two more ways are tried, from Adobe's typings and from what ExtendScript gave
  // (api_smoke b72_mogrt_dump records what the params really hold): an object with MogrtText's methods under another
  // class, and the text as a JSON string (Essential Graphics source text; After Effects templates write textEditValue,
  // fontEditValue [...], fontSizeEditValue [...], fontFS*Value [...], fontTextRunLength [...], capProp*Edit).
  const TEXT_METHODS = ["getText", "setText", "getFontSize"];
  const isTextLike = (v) => !!v && typeof v === "object" && !isText(v) && TEXT_METHODS.every((m) => typeof v[m] === "function");
  const AE_KEYS = { fontName: "fontEditValue", fontSize: "fontSizeEditValue", allCaps: "fontFSAllCapsValue",
    smallCaps: "fontFSSmallCapsValue", fauxBold: "fontFSBoldValue", fauxItalic: "fontFSItalicValue" };
  const AE_EDITABLE = { fontName: "capPropFontEdit", fontSize: "capPropFontSizeEdit", fauxStyles: "capPropFontFauxStyleEdit" };
  const PLAIN_KEYS = { text: ["text"], fontName: ["fontName", "font"], fontSize: ["fontSize", "size"], allCaps: ["allCaps"],
    smallCaps: ["smallCaps"], fauxBold: ["fauxBold"], fauxItalic: ["fauxItalic"] };
  const TEXT_PARAM = /text|文本|テキスト/i;  // a param whose start value says nothing is also read with getValueAtTime

  /* A JSON string holding a text layer: {style: "ae" | "plain", obj}, or null. */
  function jsonText(v) {
    if (typeof v !== "string" || !/^\s*\{/.test(v)) return null;
    let o;
    try { o = JSON.parse(v); } catch (e) { return null; }
    if (!o || typeof o !== "object" || Array.isArray(o)) return null;
    if (typeof o.textEditValue === "string") return { style: "ae", obj: o };
    if (typeof o.text === "string" && ["fontName", "font", "fontSize", "size"].some((k) => o[k] !== undefined)) return { style: "plain", obj: o };
    return null;
  }

  /* What a value holds: {kind: "text" | "comment", source, value, json?}, or null. source: "MogrtText", "MogrtComment",
     "MogrtText-like" (another class with MogrtText's methods) or "json" (json: jsonText's answer). */
  function textOf(v) {
    if (isText(v)) return { kind: "text", source: "MogrtText", value: v };
    if (isComment(v)) return { kind: "comment", source: "MogrtComment", value: v };
    if (isTextLike(v)) return { kind: "text", source: "MogrtText-like", value: v };
    const j = jsonText(v);
    return j ? { kind: "text", source: "json", value: v, json: j } : null;
  }

  const unwrapValue = (v) => {
    for (let i = 0; i < 4 && v && typeof v === "object" && !textOf(v) && v.value !== undefined; i++) v = v.value;
    return v;
  };

  function needMogrt() {
    if (typeof ppro.MogrtText !== "function") {
      throw new BridgeError("UNSUPPORTED", "MogrtText is not available on this Premiere build (27.0 or later).");
    }
  }

  /* A param's start value, its {value} wrappers taken off (a Keyframe holding a MogrtText, or the MogrtText). */
  async function startValueOf(param) {
    return unwrapValue(await param.getStartValue());
  }

  /* The text or comment a param holds (textOf), from its start value, else (a param named like text only) from
     getValueAtTime at the clip's time 0; null when neither holds one. */
  async function paramText(param) {
    const hit = textOf(await tryGet(() => startValueOf(param)));
    if (hit) return hit;
    if (!TEXT_PARAM.test(String(tryGetSync(() => param.displayName) || "")) || !core.isFn(param, "getValueAtTime")) return null;
    const again = textOf(unwrapValue(await tryGet(() => param.getValueAtTime(core.tickTimeFromTicks(0)))));
    return again ? Object.assign(again, { via: "getValueAtTime" }) : null;
  }

  // op key, getter, setter, the editable flag that governs it (null: none), the value's type
  const TEXT_KEYS = [
    { key: "text", get: "getText", set: "setText", editable: null, type: "string" },
    { key: "fontName", get: "getFontName", set: "setFontName", editable: "fontName", type: "string" },
    { key: "fontSize", get: "getFontSize", set: "setFontSize", editable: "fontSize", type: "number" },
    { key: "allCaps", get: "getAllCaps", set: "setAllCaps", editable: null, type: "boolean" },
    { key: "smallCaps", get: "getSmallCaps", set: "setSmallCaps", editable: null, type: "boolean" },
    { key: "fauxBold", get: "getFauxBold", set: "setFauxBold", editable: "fauxStyles", type: "boolean" },
    { key: "fauxItalic", get: "getFauxItalic", set: "setFauxItalic", editable: "fauxStyles", type: "boolean" },
  ];
  const EDITABLE = { fontName: "isFontNameEditable", fontSize: "isFontSizeEditable", fauxStyles: "isFauxStylesEditable" };

  function typed(v, type) {
    if (type === "number") return typeof v === "number" && Number.isFinite(v) ? v : null;
    if (type === "boolean") return typeof v === "boolean" ? v : null;
    return v === null ? null : String(v);
  }

  /* One MogrtText as JSON: every getter on its own (each may throw on mixed styling). */
  async function textView(mt) {
    const out = {};
    for (const k of TEXT_KEYS) out[k.key] = typed(await read(mt, k.get), k.type);
    const uniform = await read(mt, "isUniformStyling");
    out.uniformStyling = typeof uniform === "boolean" ? uniform : null;
    out.editable = {};
    for (const e of Object.keys(EDITABLE)) {
      const v = await read(mt, EDITABLE[e]);
      out.editable[e] = typeof v === "boolean" ? v : null;
    }
    return out;
  }

  const plainKey = (o, key) => PLAIN_KEYS[key].find((k) => o[k] !== undefined) || PLAIN_KEYS[key][0];
  const firstOf = (x) => (Array.isArray(x) ? (x.length ? x[0] : null) : (x === undefined ? null : x));

  /* A JSON text layer as textView's JSON: a per-run value is the first run's; editable from capProp*Edit (AE). */
  function jsonView(j) {
    const o = j.obj;
    const out = {};
    for (const k of TEXT_KEYS) {
      let raw;
      if (k.key === "text") raw = j.style === "ae" ? o.textEditValue : o[plainKey(o, "text")];
      else raw = firstOf(j.style === "ae" ? o[AE_KEYS[k.key]] : o[plainKey(o, k.key)]);
      out[k.key] = raw === null || raw === undefined ? null : typed(raw, k.type);
    }
    out.uniformStyling = j.style === "ae" ? !(Array.isArray(o.fontTextRunLength) && o.fontTextRunLength.length > 1) : null;
    out.editable = {};
    for (const e of Object.keys(EDITABLE)) {
      const v = j.style === "ae" ? o[AE_EDITABLE[e]] : undefined;
      out.editable[e] = typeof v === "boolean" ? v : null;
    }
    return out;
  }

  /* The JSON string with op's values (given: textKeysOf's keys): every style run takes a value; a new text is one run,
     styled as the first run was. */
  function jsonWith(j, op, given) {
    const o = JSON.parse(JSON.stringify(j.obj));
    if (j.style !== "ae") {
      for (const k of given) o[plainKey(o, k.key)] = op[k.key];
      return JSON.stringify(o);
    }
    for (const k of given) {
      if (k.key === "text") { o.textEditValue = op.text; continue; }
      const cur = o[AE_KEYS[k.key]];
      o[AE_KEYS[k.key]] = Array.isArray(cur) && cur.length ? cur.map(() => op[k.key]) : [op[k.key]];
    }
    if (given.some((k) => k.key === "text")) {
      for (const key of Object.values(AE_KEYS)) if (Array.isArray(o[key]) && o[key].length > 1) o[key] = o[key].slice(0, 1);
      if (o.fontTextRunLength !== undefined) o.fontTextRunLength = [op.text.length];
    }
    return JSON.stringify(o);
  }

  /* Every text / comment param of the clip (paramText), in chain order:
     [{kind, layer, compIndex, paramIndex, param, value, json, source, view}] (view: the JSON entry mogrt.text lists). */
  async function scanLayers(it) {
    const chain = await tryGet(() => it.getComponentChain());
    if (!chain) return [];
    const out = [];
    let layer = 0;
    const n = tryGetSync(() => chain.getComponentCount(), 0) || 0;
    for (let i = 0; i < n; i++) {
      const comp = tryGetSync(() => chain.getComponentAtIndex(i));
      if (!comp) continue;
      let info = null;
      const pc = tryGetSync(() => comp.getParamCount(), 0) || 0;
      for (let k = 0; k < pc; k++) {
        const param = tryGetSync(() => comp.getParam(k));
        if (!param) continue;
        const hit = await paramText(param);
        if (!hit) continue;
        const text = hit.kind === "text";
        if (!info) {
          info = { index: i, matchName: await tryGet(() => comp.getMatchName()), displayName: await tryGet(() => comp.getDisplayName()) };
        }
        const view = {
          kind: hit.kind, layer: text ? layer : null,
          component: info, param: { index: k, name: tryGetSync(() => param.displayName) },
          keyframed: !!tryGetSync(() => param.isTimeVarying(), false), source: hit.source,
        };
        if (hit.via) view.via = hit.via;
        if (hit.json) Object.assign(view, jsonView(hit.json));
        else if (text) Object.assign(view, await textView(hit.value));
        else view.text = typed(await read(hit.value, "getText"), "string");
        out.push({ kind: view.kind, layer: view.layer, compIndex: i, paramIndex: k, param, value: hit.value,
          json: hit.json || null, source: hit.source, view });
        if (text) layer += 1;
      }
    }
    return out;
  }

  /* The text layer op.layer names: a number (mogrt.text's layer) or the layer's current text. */
  function pickLayer(layers, want, here) {
    if (!layers.length) throw new BridgeError("NOT_FOUND", `${here} has no MOGRT text layer (query mogrt.text lists them).`);
    const list = () => layers.map((l) => `${l.layer}: ${JSON.stringify(l.view.text)}`).join(", ");
    if (typeof want === "number") {
      const hit = layers.find((l) => l.layer === want);
      if (!hit) throw new BridgeError("NOT_FOUND", `${here} has no text layer ${want} (layers ${list()}).`);
      return hit;
    }
    const hits = layers.filter((l) => l.view.text === want);
    if (!hits.length) throw new BridgeError("NOT_FOUND", `${here} has no text layer reading ${JSON.stringify(want)} (layers ${list()}).`);
    if (hits.length > 1) {
      throw new BridgeError("AMBIGUOUS", `${hits.length} text layers of ${here} read ${JSON.stringify(want)} ` +
        `(layers ${hits.map((h) => h.layer).join(", ")}); give the layer number.`);
    }
    return hits[0];
  }

  /* mogrt.set_text's values, checked before anything is read: the keys given, in TEXT_KEYS order. */
  function textKeysOf(op) {
    const okLayer = (Number.isInteger(op.layer) && op.layer >= 0) || (typeof op.layer === "string" && op.layer !== "");
    if (!okLayer) throw shared.bad(`layer ${JSON.stringify(op.layer)} is not a layer number (0, 1, ...) or a layer's text`);
    const given = TEXT_KEYS.filter((k) => op[k.key] !== undefined && op[k.key] !== null);
    if (!given.length) throw shared.bad(`give at least one of ${TEXT_KEYS.map((k) => k.key).join(", ")}`);
    if (op.fontName !== undefined && op.fontName !== null) shared.requireName(op.fontName, "fontName");
    if (typeof op.fontSize === "number" && !(op.fontSize > 0)) throw shared.bad(`fontSize ${op.fontSize} must be more than 0`);
    return given;
  }

  function sameText(k, got, want) {
    if (k.type === "number") return typeof got === "number" && Math.abs(got - want) <= shared.VALUE_TOL * Math.max(1, Math.abs(want));
    return got === want;
  }

  /* ---------- keyframe modes ---------- */

  const isThenable = (v) => !!v && (typeof v === "object" || typeof v === "function") && typeof v.then === "function";

  /* fn() inside project.lockedAccess (synchronous callback): {value} or {threw}. A Promise it returns is awaited AFTER
     the lock (a lockedAccess callback must not return one); without lockedAccess (an old build) fn() runs as is. */
  async function underLock(project, fn) {
    let out = null;
    const run = () => {
      try { out = { value: fn() }; } catch (e) { out = { threw: e }; }
    };
    if (project && core.isFn(project, "lockedAccess")) project.lockedAccess(run);
    else run();
    if (!out) throw new Error("lockedAccess did not run its callback");
    if (out.threw) throw out.threw;
    return isThenable(out.value) ? await out.value : out.value;
  }

  // The ways a key's temporal interpolation is read, in order. Live 27.1 b72 (9 Dec): outside lockedAccess the first
  // way threw "Requires locked access", so findNearestKeyframe and getTemporalInterpolationMode each run inside one;
  // an error names the call that threw.
  const MODE_SOURCES = [
    {
      name: "Keyframe#getTemporalInterpolationMode (ComponentParam#findNearestKeyframe)",
      async read(param, t, ticks, tol, project) {
        if (!core.isFn(param, "findNearestKeyframe")) return { absent: true };
        let kf;
        try { kf = await underLock(project, () => param.findNearestKeyframe(t, t)); } catch (e) {
          throw new Error(`ComponentParam#findNearestKeyframe: ${core.errorMessage(e)}`);
        }
        if (!kf || !core.isFn(kf, "getTemporalInterpolationMode")) throw new Error("it gave no Keyframe");
        const at = core.ticksOf(await tryGet(() => underLock(project, () => kf.position)));
        if (at !== null && Math.abs(at - ticks) > tol) throw new Error(`it gave the keyframe at ${at / TPS}s`);
        try { return { mode: await underLock(project, () => kf.getTemporalInterpolationMode()) }; } catch (e) {
          throw new Error(`Keyframe#getTemporalInterpolationMode: ${core.errorMessage(e)}`);
        }
      },
    },
    {
      name: "ComponentParam#getInterpolationAtKeyframe",
      async read(param, t) {
        if (!core.isFn(param, "getInterpolationAtKeyframe")) return { absent: true };
        return { mode: await param.getInterpolationAtKeyframe(t) };
      },
    },
  ];

  /* A key's mode: {mode, source} from the first way that gives an integer; errors[way] keeps each way's first problem. */
  async function modeAt(param, t, ticks, tol, errors, project) {
    for (const s of MODE_SOURCES) {
      let r;
      try {
        r = await s.read(param, t, ticks, tol, project);
      } catch (e) {
        if (!errors[s.name]) errors[s.name] = core.errorMessage(e);
        continue;
      }
      if (r.absent) {
        if (!errors[s.name]) errors[s.name] = "not available on this Premiere build";
        continue;
      }
      if (Number.isInteger(r.mode)) return { mode: r.mode, source: s.name };
      if (!errors[s.name]) errors[s.name] = `it gave ${JSON.stringify(r.mode)}, not a mode number`;
    }
    return { mode: null, source: null };
  }

  /* ---------- preset.save (EffectPresets.createFile) ---------- */

  // Live b72 (9 Dec, api_smoke b72_preset_file2): createFile(<object>, components[], options{name, ...}) - null as the
  // 3rd argument: "createFile requires a nonempty options.name.", [] as the 2nd: "createFile requires at least one
  // component.", a string first: "Illegal Parameter type". NOT measured yet: what the first object is and where the path
  // goes. PRESET_FORM, measured live on 27.1 b72 (api_smoke b72_preset_file, 9 Dec 2026): the track item, its
  // components, {name, outputPath (.prfpset), timingMode}; with `path` Premiere says "createFile requires
  // options.outputPath to be a .prfpset path."
  const PRESET_FORM = (clip, comps, o) => [clip, comps, { name: o.name, outputPath: o.path, timingMode: o.timingMode,
    description: o.description }];
  const TIMING = { scale: ["TIMING_MODE_SCALE", 0], in: ["TIMING_MODE_ANCHOR_TO_IN_POINT", 1],
    out: ["TIMING_MODE_ANCHOR_TO_OUT_POINT", 2] };
  const uxp = deps.uxp || null;

  function fileUrls(p) {
    const fwd = String(p).replace(/\\/g, "/");
    const url = "file:" + (fwd.charAt(0) === "/" ? fwd : "/" + fwd);
    const encoded = encodeURI(url);
    return encoded === url ? [url] : [url, encoded];
  }
  const fileSystem = () => (uxp && uxp.storage ? uxp.storage.localFileSystem : null);

  /* "file" / "folder" / null (nothing there); undefined: this panel cannot tell. */
  async function entryKind(p) {
    const lfs = fileSystem();
    if (!core.isFn(lfs, "getEntryWithUrl")) return undefined;
    for (const url of fileUrls(p)) {
      try {
        const entry = await lfs.getEntryWithUrl(url);
        if (entry) return entry.isFile === true ? "file" : "folder";
      } catch (e) { /* the next spelling; none found: nothing there */ }
    }
    return null;
  }

  /* preset.save's components: match names (the first of that name in chain order) or chain indexes -> [{index,
     matchName}], each once. */
  async function presetComponents(c, list, here) {
    if (!Array.isArray(list) || !list.length) throw shared.bad("components: give at least one match name or chain index");
    const chain = await tryGet(() => c.it.getComponentChain());
    if (!chain) throw new BridgeError("NOT_FOUND", `${here} has no component chain.`);
    const names = await effects.chainMatchNames(chain);
    const out = [];
    for (let i = 0; i < list.length; i++) {
      const v = list[i];
      let index;
      if (typeof v === "string" && v !== "") {
        index = names.indexOf(v);
        if (index < 0) {
          throw new BridgeError("NOT_FOUND", `${here}: no ${v} component (chain: ${names.join(", ")}).`, { data: { chain: names } });
        }
      } else if (Number.isInteger(v) && v >= 0) {
        if (v >= names.length) {
          throw new BridgeError("NOT_FOUND", `${here}: no component ${v} (the chain has ${names.length}: ${names.join(", ")}).`,
            { data: { chain: names } });
        }
        index = v;
      } else {
        throw shared.bad(`components[${i}] ${JSON.stringify(v)} is not a match name or a chain index (0, 1, ...)`);
      }
      if (out.some((x) => x.index === index)) throw shared.bad(`components[${i}]: component ${index} (${names[index]}) is listed twice`);
      out.push({ index, matchName: names[index] });
    }
    return out;
  }

  /* ---------- mogrt.insert (SequenceEditor#insertMogrtFromPath) ---------- */

  // Adobe's typings (27.1.0-beta.23): insertMogrtFromPath(inMGTPath: string, inTime: TickTime, inVideoTrackIndex:
  // number, inAudioTrackIndex: number): Array<VideoClipTrackItem | AudioClipTrackItem>, a direct edit (no Action);
  // api_smoke's mogrt case calls it inside project.lockedAccess. NOT measured live: whether it ripples clips after
  // inTime (an "insert" edit) on any track, whether it is an undo step, and where the project item it makes lands. So
  // the op places a MOGRT only at or after the end of the sequence, where nothing can move.
  const MOGRT_ARGS = (path, time, v, a) => [path, time, v, a];
  const MOGRT_LAYER_WAIT_MS = 500;

  /* The sequence's end in seconds (Sequence#getEndTime), or null when it cannot be read. */
  async function sequenceEnd(seq) {
    const ticks = core.ticksOf(await tryGet(() => seq.getEndTime()));
    return ticks === null ? null : ticks / TPS;
  }

  /* Every project item's path, for a before / after comparison (the insert may add the template as an item). */
  async function itemPaths(project) {
    const all = await tryGet(() => deps.projectLib.walkTree(project), []);
    return (all || []).filter((e) => e.kind === "clip").map((e) => e.path);
  }

  /* ---------- ops ---------- */

  const OPS = {
    "mogrt.insert": {
      needs: "sequence",
      direct: true,
      async plan(env, op) {
        const path = shared.requireName(op.path, "path");
        if (!/\.mogrt$/i.test(path)) throw shared.bad(`path "${path}" must end in .mogrt`);
        const tr = shared.parseTrack(op.track);
        if (tr.kind !== "video") throw shared.bad(`track ${tr.label}: a MOGRT goes on a video track (V1, V2, ...)`);
        const atr = shared.parseTrack(op.audioTrack === undefined || op.audioTrack === null ? "A1" : op.audioTrack);
        if (atr.kind !== "audio") throw shared.bad(`audioTrack ${atr.label} is not an audio track (A1, A2, ...)`);
        const SE = ppro.SequenceEditor;
        const editor = SE && core.isFn(SE, "getEditor") ? await tryGet(() => SE.getEditor(env.sequence)) : null;
        if (!editor || !core.isFn(editor, "insertMogrtFromPath")) {
          throw new BridgeError("UNSUPPORTED", "SequenceEditor#insertMogrtFromPath is not available on this Premiere build.");
        }
        await timeline.getTrack(env.sequence, "video", tr.index);
        await timeline.getTrack(env.sequence, "audio", atr.index);
        const end = await sequenceEnd(env.sequence);
        if (end === null) throw new BridgeError("INTERNAL", "[read] the sequence's end (Sequence#getEndTime) could not be read.");
        const ticks = Math.round((op.atSeconds * TPS) / env.frameTicks) * env.frameTicks;
        const at = ticks / TPS;
        if (at < end - env.half) {
          throw new BridgeError("PRECONDITION_FAILED", `atSeconds ${op.atSeconds} lies before the end of the sequence ` +
            `(${shared.round3(end)}s): until a live run shows whether insertMogrtFromPath ripples later clips, mogrt.insert ` +
            "places a MOGRT only at or after the end. Nothing was changed.", { data: { sequenceEnd: shared.round3(end) } });
        }
        const kind = await entryKind(path);
        if (kind === undefined) {
          throw new BridgeError("UNSUPPORTED", "This panel cannot check files (no file access in the ops modules), so it " +
            "inserts no MOGRT. Nothing was changed.");
        }
        if (kind === null) throw new BridgeError("NOT_FOUND", `path: no file "${path}". Nothing was changed.`);
        if (kind !== "file") throw shared.bad(`path "${path}" is a folder, not a .mogrt file`);
        const itemsBefore = await itemPaths(env.project);
        let returned = null;
        return {
          target: { path, track: tr.label, audioTrack: atr.label, atSeconds: at },
          keys: [[`mogrt:${tr.label}@${ticks}`, "insert"]],
          before: { sequenceEnd: shared.round3(end) }, after: { path, track: tr.label, atSeconds: at },
          async run() {
            const seq = (await tryGet(() => env.project.getActiveSequence())) || env.sequence;
            const ed = ppro.SequenceEditor.getEditor(seq);
            const r = await underLock(env.project,
              () => ed.insertMogrtFromPath(...MOGRT_ARGS(path, core.tickTimeFromTicks(ticks), tr.index, atr.index)));
            returned = r && typeof r.length === "number" ? r.length : null;
          },
          async readBack() {
            const seq = (await tryGet(() => env.project.getActiveSequence())) || env.sequence;
            let clip = null;
            let textLayers = null;
            try {
              let it = await timeline.itemAt(seq, "video", tr.index, at + env.half);
              const d = timeline.requireSpan(await timeline.describeItem(it), tr.label);
              clip = { track: tr.label, name: d.name, start: d.start, end: d.end };
              // Premiere adds a graphic's layer components about a second after placing it (effects.js, 27.1): the
              // text layers are counted again, the clip fetched again, for up to two seconds
              for (let i = 0; typeof ppro.MogrtText === "function" && i < 5; i++) {
                textLayers = (await scanLayers(it)).filter((l) => l.kind === "text").length;
                if (textLayers || i === 4) break;
                await core.sleep(MOGRT_LAYER_WAIT_MS);
                it = await timeline.itemAt(seq, "video", tr.index, at + env.half);
              }
            } catch (e) {
              clip = null;
            }
            const now = await itemPaths(env.project);
            const newItems = now.filter((x) => itemsBefore.indexOf(x) < 0);
            return { readBack: { clip, returned, textLayers, newItems }, verified: !!clip && shared.near(clip.start, at, env.half) };
          },
        };
      },
    },


    "preset.save": {
      needs: "sequence",
      direct: true,
      async plan(env, op) {
        const c = await shared.clipTarget(env, op, true, "preset.save");
        shared.requireName(op.name, "name");
        const path = shared.requireName(op.path, "path");
        if (!/\.prfpset$/i.test(path)) throw shared.bad(`path "${path}" must end in .prfpset`);
        const here = `${c.tr.label} @${op.atSeconds}s`;
        const comps = await presetComponents(c, op.components, here);
        const mode = op.timingMode === undefined || op.timingMode === null ? "scale" : op.timingMode;
        if (!TIMING[mode]) throw shared.bad(`timingMode "${mode}" is not scale, in or out`);
        const EP = ppro.EffectPresets;
        if (!EP || !core.isFn(EP, "createFile")) {
          throw new BridgeError("UNSUPPORTED", "EffectPresets.createFile is not available on this Premiere build.");
        }
        const kind = await entryKind(path);
        if (kind === undefined) {
          throw new BridgeError("UNSUPPORTED", "This panel cannot check files (no file access in the ops modules), so it " +
            "writes no preset. Nothing was changed.");
        }
        const folder = String(path).replace(/[\\/][^\\/]*$/, "");
        if ((await entryKind(folder)) !== "folder") throw new BridgeError("NOT_FOUND", `path: the folder "${folder}" does not exist. Nothing was changed.`);
        if (kind !== null) throw new BridgeError("PRECONDITION_FAILED", `path: "${path}" exists already; preset.save never overwrites. Nothing was changed.`);
        const timing = tryGetSync(() => EP[TIMING[mode][0]]);
        const opts = { name: op.name, path, timingMode: typeof timing === "number" ? timing : TIMING[mode][1],
          description: typeof op.description === "string" ? op.description : "" };
        let returned;
        return {
          target: Object.assign({}, c.target, { components: comps }), keys: [[`file:${path.toLowerCase()}`, "preset"]],
          before: { exists: false }, after: { path, name: op.name, timingMode: mode, components: comps.map((x) => x.matchName) },
          async run() {
            const it = await shared.clipNow(env, c, op);
            const chain = it ? await tryGet(() => it.getComponentChain()) : null;
            const list = comps.map((x) => (chain ? tryGetSync(() => chain.getComponentAtIndex(x.index)) : null));
            if (!it || list.some((x) => !x)) throw new BridgeError("NOT_FOUND", `${here}: the clip or a component is gone; no preset written.`);
            let r = ppro.EffectPresets.createFile(...PRESET_FORM(it, list, opts));
            if (r && typeof r.then === "function") r = await r;
            returned = r;
            if (r === false) throw new BridgeError("TRANSACTION_FAILED", "EffectPresets.createFile returned false; no preset written.");
          },
          async readBack() {
            const now = await entryKind(path);
            return { readBack: { path, exists: now === "file", returned: ["number", "string", "boolean"].indexOf(typeof returned) >= 0 ? returned : null },
              verified: now === "file" };
          },
        };
      },
    },

    "effect.set_instance_name": {
      needs: "sequence",
      async plan(env, op) {
        const c = await shared.clipTarget(env, op, true, "effect.set_instance_name");
        shared.requireName(op.name, "name");
        const occ = op.occurrence || 1;
        const here = `${c.tr.label} @${op.atSeconds}s ${op.matchName}[${occ}]`;
        const r = await componentRef(c, op, here);
        if (!core.isFn(r.comp, "createSetInstanceNameAction")) {
          throw new BridgeError("UNSUPPORTED", "Component#createSetInstanceNameAction is not available on this Premiere build.");
        }
        return {
          target: Object.assign({}, c.target, { matchName: op.matchName, occurrence: occ, index: r.index }),
          keys: [[`${c.key}:${op.matchName}[${occ}]`, "instanceName"]],
          before: { instanceName: await instanceNameOf(r.comp) }, after: { instanceName: op.name },
          build: () => r.comp.createSetInstanceNameAction(op.name),
          async readBack() {
            const it = await shared.clipNow(env, c, op);
            const again = await componentRef({ tr: c.tr, it }, op, here);
            const got = await instanceNameOf(again.comp);
            return { readBack: { instanceName: got }, verified: got === op.name };
          },
        };
      },
    },

    "mogrt.set_text": {
      needs: "sequence",
      async plan(env, op) {
        const given = textKeysOf(op);
        const c = await shared.clipTarget(env, op, true, "mogrt.set_text");
        needMogrt();
        const here = `${c.tr.label} @${op.atSeconds}s`;
        const layers = (await scanLayers(c.it)).filter((l) => l.kind === "text");
        const L = pickLayer(layers, op.layer, here);
        const where = `${here} text layer ${L.layer}`;
        if (L.view.keyframed) {
          throw new BridgeError("KEYFRAMED", `${where} is keyframed; a static value would be hidden by its keyframes.`);
        }
        const missing = L.json ? [] : given.filter((k) => !core.isFn(L.value, k.set)).map((k) => `MogrtText#${k.set}`);
        if (missing.length) throw new BridgeError("UNSUPPORTED", `${missing.join(", ")} not available on this Premiere build; nothing was changed.`);
        const locked = given.filter((k) => k.editable && L.view.editable[k.editable] === false).map((k) => k.key);
        if (locked.length) {
          throw new BridgeError("PRECONDITION_FAILED", `${where}: the template does not let ${locked.join(", ")} change ` +
            `(editable ${JSON.stringify(L.view.editable)}); nothing was changed.`, { data: { editable: L.view.editable } });
        }
        // the new value: a JSON text layer's string with op's values, or a fresh MogrtText of the layer set (and
        // awaited) here: the setters may return Promises, and one not awaited before the Action is built may be lost
        // (live b72, SequenceSettings)
        let value;
        if (L.json) {
          value = jsonWith(L.json, op, given);
        } else {
          const fresh = await paramText(L.param);
          if (!fresh || fresh.kind !== "text" || fresh.json) {
            throw new BridgeError("INTERNAL", `[read] ${where}: its value is no longer a MogrtText.`);
          }
          value = fresh.value;
          for (const k of given) await value[k.set](op[k.key]);
        }
        const before = {};
        const after = {};
        for (const k of given) { before[k.key] = L.view[k.key]; after[k.key] = op[k.key]; }
        const param = L.param;
        return {
          target: Object.assign({}, c.target, { layer: L.layer, component: L.view.component, param: L.view.param }),
          keys: [[`${c.key}:${L.compIndex}#${L.paramIndex}`, "mogrtText"]],
          before, after,
          build: () => param.createSetValueAction(param.createKeyframe(value), true),
          async readBack() {
            const it = await shared.clipNow(env, c, op);
            const again = (await scanLayers(it)).find((l) => l.kind === "text" && l.compIndex === L.compIndex && l.paramIndex === L.paramIndex);
            if (!again) return { readBack: { found: false }, verified: false };
            const values = {};
            const ignored = [];
            for (const k of given) {
              values[k.key] = again.view[k.key];
              if (!sameText(k, values[k.key], op[k.key])) ignored.push(k.key);
            }
            const rb = { values, ignored };
            if (ignored.length) {
              rb.problems = ignored.map((key) => `${key} reads ${JSON.stringify(values[key])}, asked ${JSON.stringify(op[key])}: ` +
                "Premiere did not take it");
            }
            return { readBack: rb, verified: !ignored.length };
          },
        };
      },
    },

    /* fix-live-5: effect.insert (Video / AudioComponentChain#createInsertComponentAction at an index) and
       keyframes.set_interpolation (fix-live-6: ComponentParam#createSetInterpolationAtKeyframeAction on each key).
       Pending live (tests/live/cases/coverage.py).
       effect.insert, live b72 (10 Dec, uxp_live_20261210_full): Gaussian Blur at 2 on [Opacity, Motion] and 降噪 at 1 on
       [Internal Volume Mono] both landed at the index asked (the chain's end). What failed was the expectation: a
       component fresh from VideoFilterFactory.createComponent / AudioFilterFactory.createComponentByDisplayName gives
       no match name (getMatchName null) until it is in a chain, and an audio effect's match name is a GUID
       (降噪 = c6762838-...), not its display name. So the read-back finds the new component by comparing the chain
       with the one before (one more entry, every other one in its order), reads its match name and display name there,
       and reports where it landed (landedAt). Verified: it landed at index (Premiere's index is where the new
       component ends up, i.e. it goes before the one that was at index: measured only at the chain's end so far) and,
       on video, its match name is the one asked; an audio effect's display name is reported, not compared (unmeasured). */
    "effect.insert": {
      needs: "sequence",
      async plan(env, op) {
        const c = await shared.clipTarget(env, op, false, "effect.insert");
        const video = c.tr.kind === "video";
        const here = `${c.tr.label} @${op.atSeconds}s`;
        if (video && typeof op.matchName !== "string") throw shared.bad("a video clip takes matchName (list_effects kind video)");
        if (!video && typeof op.displayName !== "string") throw shared.bad("an audio clip takes displayName (list_effects kind audio)");
        const chain = await tryGet(() => c.it.getComponentChain());
        if (!chain) throw new BridgeError("NOT_FOUND", `${here} has no component chain.`);
        if (!core.isFn(chain, "createInsertComponentAction")) {
          throw new BridgeError("UNSUPPORTED", `${video ? "Video" : "Audio"}ComponentChain#createInsertComponentAction is not available on this Premiere build.`);
        }
        const before = await effects.chainMatchNames(chain);
        if (op.index > before.length) throw shared.bad(`index ${op.index}: the chain has ${before.length} component(s) (0-${before.length})`);
        const F = video ? ppro.VideoFilterFactory : ppro.AudioFilterFactory;
        const make = video ? "createComponent" : "createComponentByDisplayName";
        if (!F || !core.isFn(F, make)) throw new BridgeError("UNSUPPORTED", `${video ? "VideoFilterFactory" : "AudioFilterFactory"}.${make} is not available on this Premiere build.`);
        let comp = null;
        try {
          comp = video ? await F.createComponent(op.matchName) : await F.createComponentByDisplayName(op.displayName, c.it);
        } catch (e) {
          throw new BridgeError("NOT_FOUND", `${here}: Premiere could not make the effect ${JSON.stringify(video ? op.matchName : op.displayName)}: ${core.errorMessage(e)}`);
        }
        if (!comp) throw new BridgeError("NOT_FOUND", `${here}: Premiere has no effect ${JSON.stringify(video ? op.matchName : op.displayName)}.`);
        // live b72: null until the component is in a chain (the read-back reads it there); a video effect's is op's
        const fresh = await tryGet(() => comp.getMatchName());
        const added = video ? op.matchName : (typeof fresh === "string" && fresh ? fresh : null);
        const want = before.slice(0, op.index).concat([added], before.slice(op.index));
        return {
          target: Object.assign({}, c.target, { index: op.index, effect: video ? op.matchName : op.displayName }),
          keys: [[c.key, "chain"]], before: { chain: before }, after: { chain: want, matchName: added },
          build: () => chain.createInsertComponentAction(comp, op.index),
          async readBack() {
            const it = await shared.clipNow(env, c, op);
            const ch = await it.getComponentChain();
            const now = await effects.chainMatchNames(ch);
            const landed = insertedAt(before, now, op.index, video ? op.matchName : null);
            const got = landed === null ? null : now[landed];
            const comp2 = landed === null ? null : tryGetSync(() => ch.getComponentAtIndex(landed));
            const shown = comp2 ? await tryGet(() => comp2.getDisplayName()) : null;
            const rb = { chain: now, index: op.index, landedAt: landed, matchName: got, displayName: shown };
            const named = video ? got === op.matchName : typeof got === "string" && got !== "";
            if (landed === null) {
              rb.problem = `the chain is not the one before with one component more (${before.length} -> ${now.length})`;
            } else if (landed !== op.index) {
              rb.problem = `Premiere put the effect at ${landed}, not at ${op.index}`;
            } else if (!named) {
              rb.problem = `the component at ${landed} reads match name ${JSON.stringify(got)}`;
            }
            return { readBack: rb, verified: landed === op.index && named };
          },
        };
      },
    },

    "keyframes.set_interpolation": {
      needs: "sequence",
      async plan(env, op) {
        const c = await shared.clipTarget(env, op, false, "keyframes.set_interpolation");
        const occ = op.occurrence || 1;
        const here = `${c.tr.label} @${op.atSeconds}s ${op.matchName}[${occ}]#${op.index}`;
        const mode = effects.interpolationMode(op.mode, here);
        const { param } = await shared.findParam(c, op, here);
        const times = tryGetSync(() => param.isTimeVarying(), false) ? tryGetSync(() => param.getKeyframeListAsTickTimes(), null) : [];
        if (!Array.isArray(times)) throw new BridgeError("INTERNAL", `[read] ${here}: the keyframe list could not be read.`);
        if (!times.length) throw new BridgeError("PRECONDITION_FAILED", `${here} has no keyframes. Nothing was changed.`);
        if (!core.isFn(param, "createSetInterpolationAtKeyframeAction")) {
          throw new BridgeError("UNSUPPORTED", "ComponentParam#createSetInterpolationAtKeyframeAction is not available on this Premiere build.");
        }
        const frameTicks = await tryGet(() => core.frameTicksOf(env.sequence), null);
        const tol = frameTicks ? frameTicks / 2 : TPS / 240;
        const errors = {};
        const was = [];
        for (const t of times) was.push((await modeAt(param, t, core.ticksOf(t), tol, errors, env.project)).mode);
        const method = "ComponentParam#createSetInterpolationAtKeyframeAction";
        return {
          target: Object.assign({}, c.target, { matchName: op.matchName, occurrence: occ, index: op.index, keys: times.length }),
          keys: [[`${c.key}:${op.matchName}[${occ}]#${op.index}`, "interpolation"]],
          before: { modes: was }, after: { mode: mode.mode, modeName: mode.name, method },
          // one Action per key, at the key's own TickTime (set_params' interpolation route, live b72 HOLD / LINEAR);
          // UpdateUI false as set_params passes it
          build: () => times.map((t) => param.createSetInterpolationAtKeyframeAction(t, mode.mode, false)),
          async readBack() {
            const it = await shared.clipNow(env, c, op);
            const again = (await shared.findParam({ tr: c.tr, it, d: c.d }, op, here)).param;
            const now = tryGetSync(() => again.getKeyframeListAsTickTimes(), []) || [];
            const errs = {};
            const modes = [];
            const sources = [];
            for (const t of now) {
              const m = await modeAt(again, t, core.ticksOf(t), tol, errs, env.project);
              modes.push(m.mode);
              sources.push(m.source);
            }
            return { readBack: { modes, sources, method, sourceErrors: errs },
              verified: modes.length === times.length && modes.every((m) => m === mode.mode) };
          },
        };
      },
    },
  };

  /* ---------- reads ---------- */

  const QUERIES = {
    "effect.components": async (p, ctx) => {
      const { sequence } = await core.requireSequence(ctx);
      const c = await clipRef(sequence, p);
      const chain = await tryGet(() => c.it.getComponentChain());
      if (!chain) throw new BridgeError("NOT_FOUND", `${c.tr.label} @${p.atSeconds}s has no component chain.`);
      const OMU = ppro.ObjectMaskUtils;
      const masks = c.tr.kind === "video" && core.isFn(OMU, "hasObjectMask");
      let maskError = null;
      const seen = {};
      const entries = [];
      const n = tryGetSync(() => chain.getComponentCount(), 0) || 0;
      for (let i = 0; i < n; i++) {
        const comp = tryGetSync(() => chain.getComponentAtIndex(i));
        if (!comp) continue;
        const matchName = await tryGet(() => comp.getMatchName());
        const key = String(matchName);
        seen[key] = (seen[key] || 0) + 1;
        let hasObjectMask = null;
        if (masks) {
          try {
            const v = await OMU.hasObjectMask(comp);
            if (typeof v === "boolean") hasObjectMask = v;
            else if (!maskError) maskError = `hasObjectMask(component) gave ${JSON.stringify(v)}, not a boolean`;
          } catch (e) {
            if (!maskError) maskError = `hasObjectMask(component): ${core.errorMessage(e)}`;
          }
        }
        entries.push({
          index: i, matchName, displayName: await tryGet(() => comp.getDisplayName()),
          instanceName: await instanceNameOf(comp), occurrence: seen[key],
          paramCount: tryGetSync(() => comp.getParamCount(), 0) || 0, hasObjectMask,
        });
      }
      const clip = briefClip(c);
      if (maskError) clip.objectMaskError = maskError;
      return { what: "effect.components", sequence: sequence.name, track: c.tr.label, clip, count: entries.length, entries };
    },

    "keyframes.interpolation": async (p, ctx) => {
      const { project, sequence } = await core.requireSequence(ctx);
      const c = await clipRef(sequence, p);
      const occ = p.occurrence || 1;
      const here = `${c.tr.label} @${p.atSeconds}s ${p.matchName}[${occ}]#${p.index}`;
      const { param } = await shared.findParam(c, p, here);
      const varying = !!tryGetSync(() => param.isTimeVarying(), false);
      const times = varying ? tryGetSync(() => param.getKeyframeListAsTickTimes(), null) : [];
      if (!Array.isArray(times)) throw new BridgeError("INTERNAL", `[read] ${here}: the keyframe list could not be read.`);
      const frameTicks = await tryGet(() => core.frameTicksOf(sequence), null);
      const tol = frameTicks ? frameTicks / 2 : TPS / 240;
      const atOne = effects.speedIsOne(c.d.speed) && typeof c.d.start === "number" && typeof c.d.inPoint === "number";
      const errors = {};
      const entries = [];
      for (let i = 0; i < times.length; i++) {
        const t = times[i];
        const ticks = core.ticksOf(t);
        const s = ticks === null ? null : ticks / TPS;
        const raw = effects.plainValue(await tryGet(() => param.getValueAtTime(t)));
        const m = await modeAt(param, t, ticks, tol, errors, project);
        entries.push({
          index: i, t: s, sequenceSeconds: atOne && s !== null ? c.d.start + s - c.d.inPoint : null,
          value: shared.asPoint(raw) || raw, mode: m.mode, modeName: m.mode === null ? null : effects.interpolationName(m.mode),
          source: m.source,
        });
      }
      const clip = Object.assign(briefClip(c), {
        inPoint: c.d.inPoint, speed: c.d.speed, matchName: p.matchName, occurrence: occ, index: p.index,
        param: tryGetSync(() => param.displayName), timeVarying: varying, sourceErrors: errors,
      });
      return { what: "keyframes.interpolation", sequence: sequence.name, track: c.tr.label, clip, count: entries.length, entries };
    },

    "mogrt.text": async (p, ctx) => {
      const { sequence } = await core.requireSequence(ctx);
      const c = await clipRef(sequence, p);
      needMogrt();
      const entries = (await scanLayers(c.it)).map((l) => l.view);
      return { what: "mogrt.text", sequence: sequence.name, track: c.tr.label, clip: briefClip(c), count: entries.length, entries };
    },

    "mogrt.installed_path": async (p, ctx) => {
      await core.checkGuard(ctx);
      const SE = ppro.SequenceEditor;
      if (!SE || !core.isFn(SE, "getInstalledMogrtPath")) {
        throw new BridgeError("UNSUPPORTED", "SequenceEditor.getInstalledMogrtPath is not available on this Premiere build.");
      }
      const got = await SE.getInstalledMogrtPath();
      const path = got === null || got === undefined || got === "" ? null : String(got);
      const kind = path ? await entryKind(path.replace(/[\\/]+$/, "")) : null;
      return { what: "mogrt.installed_path", count: 1, entries: [{ path, folder: kind === undefined ? null : kind === "folder" }] };
    },
  };

  return { ops: OPS, queries: QUERIES };
};
