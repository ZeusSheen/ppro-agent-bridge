/* ops_items.js: the items reads and ops of the whitelisted generic layer (see handlers_ops.js and ../../DEV_NOTES_0.8.md).
 *
 * Reads: item.info (every getter of one project item or bin, row by row, its FootageInterpretation included),
 * items.matching_path (ClipProjectItem#findItemsMatchingMediaPath), project.storage (scratch disks, ingest; read only).
 * Ops in the request's one transaction: item.set_color_label, item.set_interpretation, item.set_pixel_aspect_override,
 * item.set_offline, item.detach_proxy, bin.create_smart. Direct (after the transaction, not an undo step):
 * item.attach_proxy. Evidence: pending live (tests/live/cases/items.py).
 *
 * An item is named by its path as query bins and walkTree give it ("bin/sub/name"); a bare name is looked for
 * anywhere and must be unique. Every read-back and the direct call find the item again by that path: live on 27.1
 * build 72 a ClipProjectItem fetched before a transaction once threw "The script object is no longer valid." after it
 * (api_smoke b72_signatures, createDetachProxyAction); bins fetched before a transaction stayed usable (project_items).
 *
 * Measured live (27.1): FolderItem#createSetColorLabelAction(5) read back 5 (b72); createDetachProxyAction() builds an
 * Action (b72_signatures); FootageInterpretation getters return primitives (getFrameRate 59.94, getPixelAspectRatio 1,
 * getFieldType -1, getAlphaUsage 0, getIgnoreAlpha true, getRemovePullDown false: b72 relink case); isOffline (b72).
 * Documented only (Adobe's reference, our uxp_api_inventory), each argument list written once below so the live run
 * checks it in one place: createSetColorLabelAction(index) on clips, createSetFootageInterpretationAction(fi),
 * createSetOverridePixelAspectRatioAction(num, den), createSetOfflineAction(), attachProxy(path, isHiRes),
 * FolderItem#createSmartBinAction(name, query), findItemsMatchingMediaPath(match, ignoreSubclips),
 * ProjectSettings.getScratchDiskSettings(project) / getIngestSettings(project), getScratchDiskPath(FOLDERTYPE_*), the
 * interpretation setters (they return booleans) and the enum constants (FootageInterpretation instance getters
 * ALPHACHANNEL_* / FIELD_TYPE_*: read from the object, never guessed).
 * item.set_scale_to_frame (ClipProjectItem#createSetScaleToFrameSizeAction): no getter reads "scale to frame size" back,
 * so its verified says only that the item is still there; the live case judges it by the Motion scale of an instance
 * placed before and after. Left out: MediaManager.purgeMediaCache, setScratchDiskPath, setIngestEnabled.
 * fix-live-5 ops (pending live): item.rename (ClipProjectItem / FolderItem #createSetNameAction), item.move
 * (FolderItem#createMoveItemAction on the bin holding the item), item.set_in_out (ClipProjectItem#createSetInPointAction /
 * createSetOutPointAction, read back with getInPoint / getOutPoint(MediaType)), item.refresh_media (direct:
 * ClipProjectItem#refreshMedia), item.set_color_label via "projectItem" (ProjectItem#createSetColorLabelAction).
 * attachProxy refuses a file it cannot see: it checks the file through uxp.storage.localFileSystem when the ops deps
 * carry `uxp` (main.js handlerDeps); without it every attach is UNSUPPORTED (nothing changed).
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const projectLib = deps.projectLib;
  const uxp = deps.uxp || null;
  const BridgeError = core.BridgeError;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;
  const bad = shared.bad;
  const TPS = core.TICKS_PER_SECOND;

  const UNREADABLE = "unreadable";
  const NUMBER_TOL = 1e-3;  // a number read back: within 0.1 % (at least 0.001) of the one asked

  /* The FootageInterpretation keys (item.info rows, item.set_interpretation keys), getter and setter of each.
     enum: the value names and the instance constants they stand for (prefix + name). A fixed table: no method name
     ever comes from the request. */
  const INTERP = [
    { key: "alphaUsage", get: "getAlphaUsage", set: "setAlphaUsage", kind: "enum", prefix: "ALPHACHANNEL_",
      names: { none: "NONE", straight: "STRAIGHT", premultiplied: "PREMULTIPLIED", ignore: "IGNORE" } },
    { key: "fieldType", get: "getFieldType", set: "setFieldType", kind: "enum", prefix: "FIELD_TYPE_",
      names: { default: "DEFAULT", progressive: "PROGRESSIVE", upperFirst: "UPPERFIRST", lowerFirst: "LOWERFIRST" } },
    { key: "ignoreAlpha", get: "getIgnoreAlpha", set: "setIgnoreAlpha", kind: "boolean" },
    { key: "invertAlpha", get: "getInvertAlpha", set: "setInvertAlpha", kind: "boolean" },
    { key: "pixelAspectRatio", get: "getPixelAspectRatio", set: "setPixelAspectRatio", kind: "number" },
    { key: "removePullDown", get: "getRemovePullDown", set: "setRemovePullDown", kind: "boolean" },
    { key: "frameRate", get: "getFrameRate", set: "setFrameRate", kind: "number" },
    { key: "inputLutId", get: "getInputLUTID", set: "setInputLUTID", kind: "lut" },
    { key: "vrConform", get: "getVrConform", set: "setVrConform", kind: "conform" },
    { key: "vrLayout", get: "getVrLayout", set: "setVrLayout", kind: "number" },
    { key: "vrHorzView", get: "getVrHorzView", set: "setVrHorzView", kind: "number" },
    { key: "vrVertView", get: "getVrVertView", set: "setVrVertView", kind: "number" },
  ];

  /* Scratch disk folder types: row name -> ScratchDiskSettings constant (probe_api 27.1 b72: static getters). */
  const SCRATCH = [["capture", "FOLDERTYPE_CAPTURE"], ["videoPreview", "FOLDERTYPE_VIDEO_PREVIEW"],
    ["audioPreview", "FOLDERTYPE_AUDIO_PREVIEW"], ["autoSave", "FOLDERTYPE_AUTO_SAVE"],
    ["cclLibraries", "FOLDERTYPE_CCL_LIBRARIES"], ["capsuleMedia", "FOLDERTYPE_CAPSULE_MEDIA"]];
  // the two folder values (the constant's own spelling, "DOCUMNETS", is Adobe's)
  const SCRATCH_FOLDERS = [["sameAsProject", "FOLDER_SAME_AS_PROJECT"], ["myDocuments", "FOLDER_MY_DOCUMNETS"]];

  /* ---------- values ---------- */

  const isPrimitive = (x) => x !== null && ["number", "string", "boolean"].indexOf(typeof x) >= 0;

  /* A getter's value as plain data: a primitive as is; a host object's value / ticksPerFrame; else its String() when
     it says something; else UNREADABLE. */
  function plain(v) {
    if (v === null || v === undefined) return null;
    if (isPrimitive(v)) return v;
    if (typeof v !== "object") return UNREADABLE;
    const value = tryGetSync(() => v.value);
    if (isPrimitive(value)) return value;
    const tpf = Number(tryGetSync(() => v.ticksPerFrame));
    if (tpf > 0) return TPS / tpf;
    const s = tryGetSync(() => String(v));
    return typeof s === "string" && s !== "" && s.indexOf("[object") !== 0 ? s : UNREADABLE;
  }

  /* Only the named fields of a host object that hold primitives (host objects JSON-print as {}); null for none. */
  function fieldsOf(names) {
    return (v) => {
      if (v === null || v === undefined) return null;
      const out = {};
      for (const k of names) {
        const x = tryGetSync(() => v[k]);
        if (isPrimitive(x)) out[k] = x;
      }
      return Object.keys(out).length ? out : UNREADABLE;
    };
  }

  const nameOf = (v) => (v === null || v === undefined ? null : (isPrimitive(tryGetSync(() => v.name)) ? v.name : UNREADABLE));
  const projectView = fieldsOf(["name", "path", "guid"]);
  const sequenceView = (v) => {
    if (v === null || v === undefined) return null;
    const out = { name: tryGetSync(() => v.name), guid: core.readGuid(v) };
    return out.name === null && out.guid === null ? UNREADABLE : out;
  };
  const rectView = fieldsOf(["x", "y", "left", "top", "width", "height"]);
  const lutView = (v) => projectLib.lutIdOf(v);

  /* The name of the constant in `table` (an object of name -> value) that equals v, or undefined. */
  function constantName(table, v) {
    if (!table || v === null || v === undefined) return undefined;
    for (const k of tryGetSync(() => Object.keys(table), []) || []) {
      const c = tryGetSync(() => table[k]);
      if (c !== null && String(c) === String(v)) return k;
    }
    return undefined;
  }

  /* One getter of `obj` as a reply row: {name, api, status, value, label?, error?}. method is from a fixed table. */
  async function readRow(name, api, obj, method, convert, labels) {
    if (!obj || !core.isFn(obj, method)) return { name, api, status: "absent", value: null };
    try {
      const raw = await obj[method]();
      const value = await (convert || plain)(raw);  // a convert may read further (chainView)
      if (value === UNREADABLE) return { name, api, status: UNREADABLE, value: null };
      const row = { name, api, status: "ok", value };
      const label = labels ? labels(value) : undefined;
      if (label !== undefined) row.label = label;
      return row;
    } catch (e) {
      return { name, api, status: "threw", value: null, error: core.errorMessage(e) };
    }
  }

  /* ---------- the interpretation ---------- */

  /* The instance constant an enum value name stands for (FootageInterpretation.ALPHACHANNEL_NONE ...), or null. */
  const interpConstant = (fi, s, valueName) => tryGetSync(() => fi[s.prefix + s.names[valueName]]);

  /* The value name (none / straight / ...) whose instance constant equals v, or undefined. */
  function interpLabel(fi, s, v) {
    if (s.kind !== "enum" || v === null) return undefined;
    return Object.keys(s.names).find((n) => {
      const c = interpConstant(fi, s, n);
      return c !== null && String(c) === String(v);
    });
  }

  async function interpRow(fi, s) {
    return readRow(`interpretation.${s.key}`, `FootageInterpretation#${s.get}`, fi, s.get,
      s.kind === "lut" ? lutView : plain, (v) => interpLabel(fi, s, v));
  }

  /* vrConform's setter value: setVrConform takes a number (Adobe's typings; live b72 a boolean was "Illegal Parameter
     type"; the values are undocumented): a non-negative integer as given, a boolean as 1 / 0. */
  function conformHost(v) {
    if (typeof v === "boolean") return v ? 1 : 0;
    if (Number.isInteger(v) && v >= 0) return v;
    throw bad(`vrConform ${JSON.stringify(v)} is not a non-negative integer or a boolean (true = 1, false = 0)`);
  }

  /* Does a value read back match the one asked (`host`: what the setter got)? */
  function interpMatches(s, got, want, host) {
    if (s.kind === "conform") return typeof got === "number" ? got === host : typeof got === "boolean" && got === (host !== 0);
    if (s.kind === "boolean") return got === want || (typeof got === "number" && got === (want ? 1 : 0));
    if (s.kind === "number") return typeof got === "number" && Math.abs(got - want) <= NUMBER_TOL * Math.max(1, Math.abs(want));
    if (s.kind === "lut") return String(got || "").toLowerCase() === String(projectLib.lutIdOf(want) || "").toLowerCase();
    return got !== null && String(got) === String(host);
  }

  async function interpretationOf(clip) {
    if (!core.isFn(clip, "getFootageInterpretation")) {
      throw new BridgeError("UNSUPPORTED", "ClipProjectItem#getFootageInterpretation is not available on this Premiere build.");
    }
    let fi;
    try {
      fi = await clip.getFootageInterpretation();
    } catch (e) {
      throw new BridgeError("INTERNAL", `[read] the footage interpretation could not be read: ${core.errorMessage(e)}`);
    }
    if (!fi) throw new BridgeError("INTERNAL", "[read] ClipProjectItem#getFootageInterpretation returned nothing");
    return fi;
  }

  /* ---------- items ---------- */

  const itemKey = (t) => `item:${t.kind}:${t.path}`;
  const brief = (t) => ({ item: t.path, kind: t.kind });

  /* The project item or bin a request names (path, else a unique bare name): a walkTree entry
     {item (raw ProjectItem), clip (ClipProjectItem cast, or null for a bin), kind, name, path, binPath}. */
  async function findItem(project, ref, param) {
    shared.requireName(ref, param);
    const path = shared.trimPath(ref);
    if (!path) throw bad(`${param}: the root bin is not an item`);
    const all = await projectLib.walkTree(project);
    let hits = all.filter((e) => e.path === path);
    if (!hits.length && path.indexOf("/") < 0) hits = all.filter((e) => e.name === path);
    if (!hits.length) throw new BridgeError("NOT_FOUND", `No project item or bin "${path}" in the project (query bins lists them).`);
    if (hits.length > 1) {
      throw new BridgeError("AMBIGUOUS", `${hits.length} project items are "${path}" (` +
        hits.map((h) => `${h.kind} ${h.path}`).join(", ") + "): name one by its full path (rename one first if they share it).");
    }
    return hits[0];
  }

  /* The same item again, found by its path and kind now (objects from before a transaction may be stale), or null. */
  async function refind(project, t) {
    const hits = (await projectLib.walkTree(project)).filter((e) => e.path === t.path && e.kind === t.kind);
    return hits.length === 1 ? hits[0] : null;
  }

  async function refindOrThrow(project, t) {
    const e = await refind(project, t);
    if (!e) throw new BridgeError("NOT_FOUND", `${t.kind} "${t.path}" is no longer in the project.`);
    return e;
  }

  const isSeq = async (t) => t.clip !== null && (await tryGet(() => t.clip.isSequence(), false)) === true;

  /* A footage item an op acts on: a clip, not a bin, not a sequence (BAD_PARAMS / UNSUPPORTED). */
  async function footage(project, ref, opName) {
    const t = await findItem(project, ref, "item");
    if (t.kind !== "clip") throw bad(`${opName} acts on footage items; "${t.path}" is a bin`);
    if (await isSeq(t)) {
      throw new BridgeError("UNSUPPORTED", `"${t.path}" is a sequence: ${opName} acts on footage items. Nothing was changed.`);
    }
    return t;
  }

  function need(obj, method, cls) {
    if (!core.isFn(obj, method)) throw new BridgeError("UNSUPPORTED", `${cls}#${method} is not available on this Premiere build.`);
  }

  /* A boolean getter read strictly: true / false, else INTERNAL (a failed read never passes for "no"). */
  async function readFlag(obj, method, what) {
    let v;
    try {
      v = await obj[method]();
    } catch (e) {
      throw new BridgeError("INTERNAL", `[read] ${what} could not be read: ${core.errorMessage(e)}`);
    }
    if (typeof v !== "boolean") throw new BridgeError("INTERNAL", `[read] ${what} came back as ${v}`);
    return v;
  }

  /* The object whose colour label an entry has: the clip, the bin (FolderItem), else the raw ProjectItem. */
  function labelObject(e) {
    const own = e.kind === "clip" ? e.clip : tryGetSync(() => ppro.FolderItem.cast(e.item));
    if (own && core.isFn(own, "getColorLabelIndex")) return own;
    return e.item;
  }

  async function readLabel(e) {
    const v = plain(await labelObject(e).getColorLabelIndex());
    return typeof v === "number" ? v : v === null ? null : Number(v);
  }

  /* Windows paths compare without case, with either slash (handlers_items' rule). */
  const normPath = (p) => String(p || "").replace(/^\\\\\?\\/, "").replace(/\\/g, "/").toLowerCase();
  const samePath = (a, b) => normPath(a) !== "" && normPath(a) === normPath(b);

  async function proxyState(clip) {
    return {
      hasProxy: await tryGet(() => clip.hasProxy()),
      proxyPath: core.isFn(clip, "getProxyPath") ? await tryGet(() => clip.getProxyPath()) : null,
    };
  }

  /* ---------- files (attach_proxy) ---------- */

  /* file: URLs for getEntryWithUrl, as written and percent-encoded (launcher.js' rule). */
  function fileUrls(p) {
    const fwd = String(p).replace(/\\/g, "/");
    const url = "file:" + (fwd.charAt(0) === "/" ? fwd : "/" + fwd);
    const encoded = encodeURI(url);
    return encoded === url ? [url] : [url, encoded];
  }

  const fileSystem = () => (uxp && uxp.storage ? uxp.storage.localFileSystem : null);
  /* Can this panel look a file up at all (uxp in the ops deps, localFileSystem.getEntryWithUrl)? */
  const canCheckFiles = () => core.isFn(fileSystem(), "getEntryWithUrl");

  /* true: the file is there; false: it is not (or it is a folder); null: this panel cannot tell. */
  async function fileExists(p) {
    const lfs = fileSystem();
    if (!canCheckFiles()) return null;
    for (const url of fileUrls(p)) {
      try {
        const entry = await lfs.getEntryWithUrl(url);
        if (entry) return entry.isFile === true;
      } catch (e) { /* the next spelling; none found: missing */ }
    }
    return false;
  }

  /* ---------- the bin of a smart bin ---------- */

  async function rawItemsIn(folder) {
    return Array.from((await folder.getItems()) || []);
  }

  function rawKind(it) {
    if (tryGetSync(() => ppro.ClipProjectItem.cast(it))) return "clip";
    if (tryGetSync(() => ppro.FolderItem.cast(it))) return "bin";
    return "other";
  }

  /* ---------- the ops ---------- */

  const OPS = {
    "item.set_color_label": {
      needs: "project",
      async plan(env, op) {
        const t = await findItem(env.project, op.item, "item");
        const ownClass = t.kind === "clip" ? "ClipProjectItem" : "FolderItem";
        const own = t.kind === "clip" ? t.clip : tryGetSync(() => ppro.FolderItem.cast(t.item));
        // via "projectItem": the raw ProjectItem's own createSetColorLabelAction (ProjectItem.cast where the build has it)
        const raw = op.via === "projectItem"
          ? ((ppro.ProjectItem && core.isFn(ppro.ProjectItem, "cast") ? tryGetSync(() => ppro.ProjectItem.cast(t.item)) : null) || t.item)
          : null;
        let setter = null;
        let method = null;
        if (op.via === "projectItem") {
          if (core.isFn(raw, "createSetColorLabelAction")) { setter = raw; method = "ProjectItem#createSetColorLabelAction"; }
        } else if (core.isFn(own, "createSetColorLabelAction")) {
          setter = own; method = `${ownClass}#createSetColorLabelAction`;
        } else if (core.isFn(t.item, "createSetColorLabelAction")) {
          setter = t.item; method = "ProjectItem#createSetColorLabelAction";
        }
        if (!setter) {
          throw new BridgeError("UNSUPPORTED", `${op.via === "projectItem" ? "ProjectItem" : ownClass}#createSetColorLabelAction ` +
            "is not available on this Premiere build.");
        }
        return {
          target: brief(t), keys: [[itemKey(t), "colorLabel"]],
          before: { colorLabel: await tryGet(() => readLabel(t)) }, after: { colorLabel: op.index, method },
          build: () => setter.createSetColorLabelAction(op.index),
          async readBack() {
            const now = await refind(env.project, t);
            if (!now) return { readBack: { found: false, colorLabel: null, method }, verified: false };
            const got = await tryGet(() => readLabel(now));
            return { readBack: { found: true, colorLabel: got, method }, verified: got === op.index };
          },
        };
      },
    },

    "item.set_interpretation": {
      needs: "project",
      async plan(env, op) {
        const given = INTERP.filter((s) => op[s.key] !== undefined && op[s.key] !== null);
        if (!given.length) throw bad(`give at least one of ${INTERP.map((s) => s.key).join(", ")}`);
        for (const s of given) if (s.kind === "conform") conformHost(op[s.key]);
        const t = await footage(env.project, op.item, "item.set_interpretation");
        need(t.clip, "createSetFootageInterpretationAction", "ClipProjectItem");
        const fi = await interpretationOf(t.clip);
        const missing = given.filter((s) => !core.isFn(fi, s.set) || !core.isFn(fi, s.get)).map((s) => `FootageInterpretation#${s.set}`);
        for (const s of given.filter((x) => x.kind === "enum")) {
          if (interpConstant(fi, s, op[s.key]) === null) missing.push(`FootageInterpretation.${s.prefix}${s.names[op[s.key]]}`);
        }
        if (missing.length) {
          throw new BridgeError("UNSUPPORTED", `${missing.join(", ")} ${missing.length === 1 ? "is" : "are"} not available on this Premiere build; nothing was changed.`);
        }
        // what each setter gets: an enum's instance constant, vrConform a number, a LUT id as given ("" = none), the rest
        // as given
        const host = {};
        for (const s of given) {
          host[s.key] = s.kind === "enum" ? interpConstant(fi, s, op[s.key]) : s.kind === "conform" ? conformHost(op[s.key]) : op[s.key];
        }
        const before = {};
        for (const s of given) before[s.key] = (await interpRow(fi, s)).value;
        const after = {};
        for (const s of given) after[s.key] = op[s.key];
        return {
          target: brief(t), keys: [[itemKey(t), "interpretation"]], before, after,
          build: () => {
            // FootageInterpretation#setX(value) (documented: returns a boolean), then the one Action
            for (const s of given) fi[s.set](host[s.key]);
            return t.clip.createSetFootageInterpretationAction(fi);
          },
          async readBack() {
            const now = await refind(env.project, t);
            if (!now) return { readBack: { values: {}, ignored: [], unreadable: given.map((s) => s.key) }, verified: false };
            const fresh = await tryGet(() => now.clip.getFootageInterpretation());
            const values = {};
            const ignored = [];
            const unreadable = [];
            for (const s of given) {
              const row = await interpRow(fresh, s);
              values[s.key] = row.label !== undefined ? row.label : row.value;
              if (row.status !== "ok") unreadable.push(s.key);
              else if (!interpMatches(s, row.value, op[s.key], host[s.key])) ignored.push(s.key);
            }
            return { readBack: { values, ignored, unreadable }, verified: !ignored.length && !unreadable.length };
          },
        };
      },
    },

    "item.set_pixel_aspect_override": {
      needs: "project",
      async plan(env, op) {
        const t = await footage(env.project, op.item, "item.set_pixel_aspect_override");
        need(t.clip, "createSetOverridePixelAspectRatioAction", "ClipProjectItem");
        const want = op.numerator / op.denominator;
        const par = INTERP.find((s) => s.key === "pixelAspectRatio");
        const fi = core.isFn(t.clip, "getFootageInterpretation") ? await tryGet(() => t.clip.getFootageInterpretation()) : null;
        return {
          target: brief(t), keys: [[itemKey(t), "interpretation"]],
          before: { pixelAspectRatio: (await interpRow(fi, par)).value },
          after: { pixelAspectRatio: want, numerator: op.numerator, denominator: op.denominator },
          build: () => t.clip.createSetOverridePixelAspectRatioAction(op.numerator, op.denominator),
          async readBack() {
            const now = await refind(env.project, t);
            const fresh = now ? await tryGet(() => now.clip.getFootageInterpretation()) : null;
            const got = (await interpRow(fresh, par)).value;
            return { readBack: { pixelAspectRatio: got },
              verified: typeof got === "number" && Math.abs(got - want) <= NUMBER_TOL * Math.max(1, want) };
          },
        };
      },
    },

    "item.set_offline": {
      needs: "project",
      async plan(env, op) {
        const t = await footage(env.project, op.item, "item.set_offline");
        need(t.clip, "createSetOfflineAction", "ClipProjectItem");
        need(t.clip, "isOffline", "ClipProjectItem");
        if (await readFlag(t.clip, "isOffline", `whether "${t.path}" is offline`)) {
          throw new BridgeError("PRECONDITION_FAILED", `"${t.path}" is already offline. Nothing was changed.`);
        }
        return {
          target: brief(t), keys: [[itemKey(t), "offline"]],
          before: { offline: false, mediaPath: await tryGet(() => t.clip.getMediaFilePath()) }, after: { offline: true },
          build: () => t.clip.createSetOfflineAction(),
          async readBack() {
            const now = await refind(env.project, t);
            const got = now ? await tryGet(() => now.clip.isOffline()) : null;
            return { readBack: { offline: got }, verified: got === true };
          },
        };
      },
    },

    "item.attach_proxy": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        // first, whatever the item: a panel that cannot see files attaches nothing (the live case asks this way)
        if (!canCheckFiles()) {
          throw new BridgeError("UNSUPPORTED", "This panel cannot check that the proxy file exists (no file access in the ops " +
            "modules), so it attaches nothing. Nothing was changed.");
        }
        const t = await footage(env.project, op.item, "item.attach_proxy");
        need(t.clip, "attachProxy", "ClipProjectItem");
        need(t.clip, "hasProxy", "ClipProjectItem");
        need(t.clip, "getProxyPath", "ClipProjectItem");
        if (core.isFn(t.clip, "canProxy") && (await readFlag(t.clip, "canProxy", `whether "${t.path}" can take a proxy`)) === false) {
          throw new BridgeError("PRECONDITION_FAILED", `Premiere says "${t.path}" cannot take a proxy (canProxy). Nothing was changed.`);
        }
        const before = await proxyState(t.clip);
        if (await readFlag(t.clip, "hasProxy", `whether "${t.path}" has a proxy`)) {
          throw new BridgeError("PRECONDITION_FAILED", `"${t.path}" already has a proxy (${before.proxyPath}): item.detach_proxy ` +
            "first. Nothing was changed.");
        }
        if (!(await fileExists(op.proxyPath))) throw new BridgeError("NOT_FOUND", `The proxy file "${op.proxyPath}" does not exist. Nothing was changed.`);
        return {
          target: brief(t), keys: [[itemKey(t), "proxy"]],
          before, after: { hasProxy: true, proxyPath: op.proxyPath },
          async run() {
            const now = await refindOrThrow(env.project, t);
            // attachProxy(mediaPath, isHiRes): false = the path is a proxy, never the full-resolution media
            if ((await now.clip.attachProxy(op.proxyPath, false)) === false) {
              throw new BridgeError("TRANSACTION_FAILED", "ClipProjectItem#attachProxy returned false.");
            }
          },
          async readBack() {
            const now = await refind(env.project, t);
            const got = now ? await proxyState(now.clip) : { hasProxy: null, proxyPath: null };
            return { readBack: got, verified: got.hasProxy === true && samePath(got.proxyPath, op.proxyPath) };
          },
        };
      },
    },

    "item.detach_proxy": {
      needs: "project",
      async plan(env, op) {
        const t = await footage(env.project, op.item, "item.detach_proxy");
        need(t.clip, "createDetachProxyAction", "ClipProjectItem");
        need(t.clip, "hasProxy", "ClipProjectItem");
        if (!(await readFlag(t.clip, "hasProxy", `whether "${t.path}" has a proxy`))) {
          throw new BridgeError("PRECONDITION_FAILED", `"${t.path}" has no proxy to detach. Nothing was changed.`);
        }
        return {
          target: brief(t), keys: [[itemKey(t), "proxy"]],
          before: await proxyState(t.clip), after: { hasProxy: false },
          build: () => t.clip.createDetachProxyAction(),
          async readBack() {
            const now = await refind(env.project, t);
            const got = now ? await proxyState(now.clip) : { hasProxy: null, proxyPath: null };
            return { readBack: got, verified: got.hasProxy === false };
          },
        };
      },
    },

    "bin.create_smart": {
      needs: "project",
      async plan(env, op) {
        shared.noSlash(op.name, "name");
        shared.requireName(op.query, "query");
        const parent = shared.trimPath(op.parent);
        const folder = await shared.binAt(env.project, parent);
        const same = async (f) => (await rawItemsIn(f)).filter((it) => tryGetSync(() => it.name) === op.name);
        if ((await same(folder)).length) {
          throw new BridgeError("PRECONDITION_FAILED", `${shared.where(parent)} already holds an item named "${op.name}".`);
        }
        need(folder, "createSmartBinAction", "FolderItem");
        const path = shared.joinPath(parent, op.name);
        return {
          target: { parent }, keys: [[`bin:${path}`, "create"]], after: { path, query: op.query },
          build: () => folder.createSmartBinAction(op.name, op.query),
          async readBack() {
            const hits = await tryGet(async () => same(await shared.binAt(env.project, parent)), []);
            const found = hits.length === 1;
            return { readBack: { path, found, kind: found ? rawKind(hits[0]) : null }, verified: found };
          },
        };
      },
    },

    /* fix-live-5: rename / move an item or bin, a project item's own in / out point, refresh its media, scale to frame
       size. Documented only (Adobe's typings), pending live (tests/live/cases/items.py). */
    "item.rename": {
      needs: "project",
      async plan(env, op) {
        shared.noSlash(op.name, "name");
        const t = await findItem(env.project, op.item, "item");
        const obj = t.kind === "clip" ? t.clip : tryGetSync(() => ppro.FolderItem.cast(t.item));
        const method = `${t.kind === "clip" ? "ClipProjectItem" : "FolderItem"}#createSetNameAction`;
        need(obj, "createSetNameAction", method.split("#")[0]);
        const to = shared.joinPath(t.binPath, op.name);
        if (op.name !== t.name && (await projectLib.walkTree(env.project)).some((e) => e.path === to)) {
          throw new BridgeError("PRECONDITION_FAILED", `${shared.where(t.binPath)} already holds an item named "${op.name}". ` +
            "Nothing was changed.");
        }
        return {
          target: brief(t), keys: [[itemKey(t), "name"]], before: { name: t.name, path: t.path },
          after: { name: op.name, path: to, method },
          build: () => obj.createSetNameAction(op.name),
          async readBack() {
            const hits = (await projectLib.walkTree(env.project)).filter((e) => e.path === to && e.kind === t.kind);
            const old = op.name === t.name ? [] : (await projectLib.walkTree(env.project)).filter((e) => e.path === t.path);
            return { readBack: { path: to, found: hits.length === 1, oldPathGone: old.length === 0, method },
              verified: hits.length === 1 && old.length === 0 };
          },
        };
      },
    },

    "item.move": {
      needs: "project",
      async plan(env, op) {
        const t = await findItem(env.project, op.item, "item");
        const dest = shared.trimPath(op.bin);
        const folder = await shared.binAt(env.project, dest);
        if (t.binPath === dest) throw new BridgeError("PRECONDITION_FAILED", `"${t.path}" is in ${shared.where(dest)} already.`);
        if (t.kind === "bin" && (dest === t.path || dest.indexOf(`${t.path}/`) === 0)) {
          throw bad(`bin "${t.path}" cannot move into itself or a bin inside it`);
        }
        const to = shared.joinPath(dest, t.name);
        if ((await projectLib.walkTree(env.project)).some((e) => e.path === to)) {
          throw new BridgeError("PRECONDITION_FAILED", `${shared.where(dest)} already holds an item named "${t.name}". ` +
            "Nothing was changed.");
        }
        // FolderItem#createMoveItemAction(item, newParent) on the bin that holds the item (subclip's move, handlers_items)
        need(t.folder, "createMoveItemAction", "FolderItem");
        return {
          target: brief(t), keys: [[itemKey(t), "bin"]], before: { bin: t.binPath }, after: { bin: dest, path: to },
          build: () => t.folder.createMoveItemAction(t.item, folder),
          async readBack() {
            const all = await projectLib.walkTree(env.project);
            const found = all.filter((e) => e.path === to && e.kind === t.kind).length === 1;
            const gone = !all.some((e) => e.path === t.path && e.kind === t.kind);
            return { readBack: { path: to, found, oldPathGone: gone }, verified: found && gone };
          },
        };
      },
    },

    "item.set_in_out": {
      needs: "project",
      async plan(env, op) {
        const t = await footage(env.project, op.item, "item.set_in_out");
        const hasIn = typeof op.inSeconds === "number";
        const hasOut = typeof op.outSeconds === "number";
        if (hasIn) need(t.clip, "createSetInPointAction", "ClipProjectItem");
        if (hasOut) need(t.clip, "createSetOutPointAction", "ClipProjectItem");
        need(t.clip, "getInPoint", "ClipProjectItem");
        const MT = ppro.Constants && ppro.Constants.MediaType;
        const type = MT ? (op.mediaType === "audio" ? MT.AUDIO : MT.VIDEO) : undefined;
        const range = async (clip) => ({ inPoint: core.secs(await tryGet(() => clip.getInPoint(type))),
          outPoint: core.secs(await tryGet(() => clip.getOutPoint(type))) });
        if (hasIn && hasOut && op.outSeconds <= op.inSeconds) throw bad("outSeconds must be after inSeconds");
        // one frame of the footage (its interpretation's frame rate; 24 fps when unreadable) is the read-back tolerance
        let fps = null;
        try { fps = plain(await (await t.clip.getFootageInterpretation()).getFrameRate()); } catch (e) { fps = null; }
        const tol = 1 / (typeof fps === "number" && fps > 0 ? fps : 24);
        const before = await range(t.clip);
        const want = { inPoint: hasIn ? op.inSeconds : before.inPoint, outPoint: hasOut ? op.outSeconds : before.outPoint };
        return {
          target: brief(t), keys: [[itemKey(t), "inOut"]], before, after: want,
          build: () => {
            const out = [];
            if (hasIn) out.push(t.clip.createSetInPointAction(ppro.TickTime.createWithSeconds(op.inSeconds)));
            if (hasOut) out.push(t.clip.createSetOutPointAction(ppro.TickTime.createWithSeconds(op.outSeconds)));
            return out;
          },
          async readBack() {
            const now = await refind(env.project, t);
            if (!now) return { readBack: { found: false }, verified: false };
            const got = await range(now.clip);
            const ok = (!hasIn || (typeof got.inPoint === "number" && Math.abs(got.inPoint - op.inSeconds) <= tol)) &&
              (!hasOut || (typeof got.outPoint === "number" && Math.abs(got.outPoint - op.outSeconds) <= tol));
            return { readBack: Object.assign(got, { mediaType: op.mediaType === "audio" ? "audio" : "video" }), verified: ok };
          },
        };
      },
    },

    "item.refresh_media": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const t = await footage(env.project, op.item, "item.refresh_media");
        need(t.clip, "refreshMedia", "ClipProjectItem");
        const mediaPath = await tryGet(() => t.clip.getMediaFilePath());
        let returned;
        return {
          target: brief(t), keys: [[itemKey(t), "media"]], before: { mediaPath }, after: { refreshed: true },
          async run() {
            const now = await refindOrThrow(env.project, t);
            // refreshMedia(): Promise<boolean>
            returned = await now.clip.refreshMedia();
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", `ClipProjectItem#refreshMedia returned false for "${t.path}".`);
          },
          async readBack() {
            const now = await refind(env.project, t);
            const path = now ? await tryGet(() => now.clip.getMediaFilePath()) : null;
            const offline = now ? await tryGet(() => now.clip.isOffline()) : null;
            return { readBack: { returned: typeof returned === "boolean" ? returned : null, mediaPath: path, offline },
              verified: !!now && returned !== false && path === mediaPath };
          },
        };
      },
    },

    "item.set_scale_to_frame": {
      needs: "project",
      async plan(env, op) {
        const t = await footage(env.project, op.item, "item.set_scale_to_frame");
        need(t.clip, "createSetScaleToFrameSizeAction", "ClipProjectItem");
        return {
          target: brief(t), keys: [[itemKey(t), "scaleToFrame"]], after: { scaleToFrame: true },
          build: () => t.clip.createSetScaleToFrameSizeAction(),
          async readBack() {
            // no getter reads "scale to frame size" back: verified says only that the item is still there; the Motion
            // scale of an instance placed afterwards shows it (the live case places one before and after)
            const now = await refind(env.project, t);
            return { readBack: { found: !!now, scaleToFrame: null,
              note: "no getter reads it back: place the item (insert_clip) and read its Motion scale (query clip)" },
            verified: !!now };
          },
        };
      },
    },
  };

  /* ---------- the reads ---------- */

  /* item.info's rows for one walkTree entry. */
  async function describe(t) {
    const raw = t.item;
    const rows = [
      { name: "path", api: "walkTree", status: "ok", value: t.path },
      { name: "kind", api: "walkTree", status: "ok", value: t.kind },
      await readRow("id", "ProjectItem#getId", raw, "getId"),
      await readRow("type", "ProjectItem#type", { get: () => raw.type }, "get"),
      await readRow("parent", "ProjectItem#getParent", raw, "getParent", nameOf),
      await readRow("parentBin", "ProjectItem#getParentBin", raw, "getParentBin", nameOf),
      await readRow("projectItem.project", "ProjectItem#getProject", raw, "getProject", projectView),
      await readRow("projectItem.colorLabel", "ProjectItem#getColorLabelIndex", raw, "getColorLabelIndex"),
    ];
    if (t.kind === "bin") {
      const folder = tryGetSync(() => ppro.FolderItem.cast(raw));
      rows.push(await readRow("colorLabel", "FolderItem#getColorLabelIndex", folder, "getColorLabelIndex"));
      rows.push(await readRow("project", "FolderItem#getProject", folder, "getProject", projectView));
      rows.push(await readRow("itemCount", "FolderItem#getItems", folder, "getItems", (v) => (v ? Array.from(v).length : 0)));
      return rows;
    }
    const c = t.clip;
    const CT = ppro.Constants && ppro.Constants.ContentType;
    const ACT = ppro.Constants && ppro.Constants.AudioChannelType;
    const row = (name, method, convert, labels) => readRow(name, `ClipProjectItem#${method}`, c, method, convert, labels);
    rows.push(await row("colorLabel", "getColorLabelIndex"));
    rows.push(await row("project", "getProject", projectView));
    rows.push(await row("contentType", "getContentType", plain, (v) => constantName(CT, v)));
    const seqRow = await row("isSequence", "isSequence");
    rows.push(seqRow);
    rows.push(await row("isStill", "isStill"));
    rows.push(await row("isMulticam", "isMulticamClip"));
    rows.push(await row("isMerged", "isMergedClip"));
    rows.push(await row("offline", "isOffline"));
    rows.push(await row("mediaPath", "getMediaFilePath"));
    rows.push(await row("videoFrameRect", "getVideoFrameRect", rectView));
    rows.push(await row("audioChannelCount", "getAudioChannelCount"));
    rows.push(await row("audioChannelType", "getAudioChannelType", plain, (v) => constantName(ACT, v)));
    rows.push(await row("canProxy", "canProxy"));
    rows.push(await row("hasProxy", "hasProxy"));
    rows.push(await row("proxyPath", "getProxyPath"));
    rows.push(await row("embeddedLutId", "getEmbeddedLUTID", lutView));
    rows.push(await row("inputLutId", "getInputLUTID", lutView));
    rows.push(await row("originatingProjectPath", "getOriginatingProjectPath"));
    // the project item's own effects (master clip effects): getComponentChain(Constants.MediaType.VIDEO)
    const MT = ppro.Constants && ppro.Constants.MediaType;
    rows.push(await readRow("componentChain.video", "ClipProjectItem#getComponentChain(VIDEO)",
      { get: () => c.getComponentChain(MT.VIDEO) }, MT && core.isFn(c, "getComponentChain") ? "get" : "none", chainView));
    if (seqRow.value === true) rows.push(await row("sequence", "getSequence", sequenceView));
    let fi = null;
    let fiError = null;
    if (core.isFn(c, "getFootageInterpretation")) {
      try {
        fi = await c.getFootageInterpretation();
      } catch (e) {
        fiError = core.errorMessage(e);
      }
    }
    for (const s of INTERP) {
      const r = await interpRow(fi, s);
      if (fiError !== null) Object.assign(r, { status: "threw", error: `ClipProjectItem#getFootageInterpretation: ${fiError}` });
      rows.push(r);
    }
    return rows;
  }

  /* A component chain as {count, matchNames}; null stays null (no chain for that media type). */
  async function chainView(chain) {
    if (!chain) return null;
    const n = await chain.getComponentCount();
    const matchNames = [];
    for (let i = 0; i < n; i++) {
      const comp = await tryGet(() => chain.getComponentAtIndex(i));
      matchNames.push(comp ? await tryGet(() => comp.getMatchName()) : null);
    }
    return { count: n, matchNames };
  }

  /* The first footage clip of the tree (not a sequence), or null. */
  async function firstFootage(tree) {
    for (const e of tree) {
      if (e.kind === "clip" && !(await tryGet(() => e.clip.isSequence(), false))) return e;
    }
    return null;
  }

  const QUERIES = {
    "item.info": async (p, ctx) => {
      const project = await core.requireProject(ctx);
      const t = await findItem(project, p.item, "item");
      const entries = await describe(t);
      return { what: "item.info", bin: t.binPath, count: entries.length, entries };
    },

    "items.matching_path": async (p, ctx) => {
      shared.requireName(p.path, "path");
      const project = await core.requireProject(ctx);
      const tree = await projectLib.walkTree(project);
      let caller;
      if (typeof p.item === "string") {
        caller = await findItem(project, p.item, "item");
        if (caller.kind !== "clip") throw bad(`item: "${caller.path}" is a bin; findItemsMatchingMediaPath is a clip's method`);
      } else {
        caller = await firstFootage(tree);
        if (!caller) throw new BridgeError("NOT_FOUND", "The project has no footage item to call findItemsMatchingMediaPath on.");
      }
      need(caller.clip, "findItemsMatchingMediaPath", "ClipProjectItem");
      let list;
      try {
        list = await caller.clip.findItemsMatchingMediaPath(p.path, p.ignoreSubclips === true);
      } catch (e) {
        throw new BridgeError("INTERNAL", `[read] findItemsMatchingMediaPath failed: ${core.errorMessage(e)}`);
      }
      const ids = new Map();
      for (const e of tree) {
        const id = core.isFn(e.item, "getId") ? await tryGet(() => e.item.getId()) : null;
        if (id !== null && id !== "") ids.set(String(id), e);
      }
      const entries = [];
      for (const it of Array.from(list || [])) {
        const id = core.isFn(it, "getId") ? await tryGet(() => it.getId()) : null;
        const clip = tryGetSync(() => ppro.ClipProjectItem.cast(it));
        const mediaPath = clip ? await tryGet(() => clip.getMediaFilePath()) : null;
        let e = id !== null && id !== "" ? ids.get(String(id)) || null : null;
        if (!e) {
          const name = tryGetSync(() => it.name);
          const same = [];
          for (const x of tree) {
            if (x.kind === "clip" && x.name === name && samePath(await tryGet(() => x.clip.getMediaFilePath()), mediaPath)) same.push(x);
          }
          e = same.length === 1 ? same[0] : null;
        }
        entries.push(e ? { path: e.path, kind: e.kind, name: e.name, bin: e.binPath, mediaPath }
          : { path: null, kind: rawKind(it), name: tryGetSync(() => it.name), bin: null, mediaPath });
      }
      entries.sort((a, b) => String(a.path).localeCompare(String(b.path)));
      return { what: "items.matching_path", count: entries.length, entries };
    },

    "project.storage": async (p, ctx) => {
      const project = await core.requireProject(ctx);
      const PS = ppro.ProjectSettings;
      const SD = ppro.ScratchDiskSettings;
      const entries = [];
      let scratch = null;
      let scratchError = null;
      if (core.isFn(PS, "getScratchDiskSettings")) {
        try { scratch = await PS.getScratchDiskSettings(project); } catch (e) { scratchError = core.errorMessage(e); }
      }
      const folderLabel = (v) => {
        const hit = SCRATCH_FOLDERS.find(([, c]) => { const x = tryGetSync(() => SD[c]); return x !== null && String(x) === String(v); });
        return hit ? hit[0] : undefined;
      };
      for (const [name, constant] of SCRATCH) {
        const api = `ScratchDiskSettings#getScratchDiskPath(${constant})`;
        const type = tryGetSync(() => SD[constant]);
        if (type === null) { entries.push({ name, api, status: "absent", value: null }); continue; }
        if (scratchError !== null) { entries.push({ name, api, status: "threw", value: null, error: `ProjectSettings.getScratchDiskSettings: ${scratchError}` }); continue; }
        entries.push(await readRow(name, api, { get: () => scratch.getScratchDiskPath(type) }, scratch && core.isFn(scratch, "getScratchDiskPath") ? "get" : "none", plain, folderLabel));
      }
      let ingest = null;
      let ingestError = null;
      if (core.isFn(PS, "getIngestSettings")) {
        try { ingest = await PS.getIngestSettings(project); } catch (e) { ingestError = core.errorMessage(e); }
      }
      const row = await readRow("ingestEnabled", "IngestSettings#getIsIngestEnabled", ingest, "getIsIngestEnabled");
      if (ingestError !== null) Object.assign(row, { status: "threw", error: `ProjectSettings.getIngestSettings: ${ingestError}` });
      entries.push(row);
      return { what: "project.storage", count: entries.length, entries };
    },
  };

  return { ops: OPS, queries: QUERIES };
};
