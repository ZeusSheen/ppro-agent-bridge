/*
 * handlers_ae: the After Effects panel's actions (ppro_bridge/actions_ae.json). After Effects' API
 * (require("aftereffects")) is synchronous and ExtendScript-shaped: items are 1-based (project.item(i)), layers too
 * (comp.layer(i)). Every write runs inside ONE undo group (app.beginUndoGroup / endUndoGroup: one Edit > Undo step,
 * measured on 27.1 build 71) and is read back. Targets are data (a comp by item id or unique name, a layer by index
 * or unique name); nothing here evaluates code.
 * Factory module.   deps: { ae, core, fs?, version, pluginId, build? }
 */
module.exports = function (deps) {
  const ae = deps.ae;
  const core = deps.core;
  const BridgeError = core.BridgeError;
  const fs = deps.fs || null;

  const MAX_OPS = 200;
  const COLOR_TOL = 1 / 512;  // a solid's colour read back (8-bit storage)

  const prim = (v) => (v === null || v === undefined ? null
    : ["number", "string", "boolean"].indexOf(typeof v) >= 0 ? v : null);
  const tryRead = (fn) => { try { return prim(fn()); } catch (e) { return null; } };
  const r6 = (x) => (typeof x === "number" ? Math.round(x * 1e6) / 1e6 : x);

  function app() {
    const a = ae && ae.app;
    if (!a) throw new BridgeError("UNSUPPORTED", "After Effects' API (require(\"aftereffects\").app) is not available.");
    return a;
  }

  function project() {
    const p = app().project;
    if (!p) throw new BridgeError("NO_PROJECT", "After Effects has no open project.");
    return p;
  }

  const isComp = (item) => !!item && typeof item.layer === "function" && typeof item.numLayers === "number";
  const isFolder = (item) => !!item && typeof item.item === "function" && typeof item.numItems === "number" && !isComp(item);

  function kindOf(item) {
    if (isComp(item)) return "comp";
    if (isFolder(item)) return "folder";
    return "footage";
  }

  /* Every project item, 1..numItems (After Effects lists every item flat, folders included). */
  function items(p) {
    const out = [];
    const n = p.numItems;
    for (let i = 1; i <= n; i++) out.push(p.item(i));
    return out;
  }

  function itemView(item) {
    const v = { id: tryRead(() => item.id), name: tryRead(() => item.name), type: kindOf(item),
      folder: tryRead(() => item.parentFolder && item.parentFolder.name) };
    if (v.type === "comp") {
      Object.assign(v, { width: tryRead(() => item.width), height: tryRead(() => item.height),
        durationSeconds: r6(tryRead(() => item.duration)), frameRate: r6(tryRead(() => item.frameRate)),
        numLayers: tryRead(() => item.numLayers) });
    }
    return v;
  }

  /* A comp by id (compId) or by a name only one item has (comp); `planned` = names created earlier in the request. */
  function findComp(p, ref, planned) {
    if (Number.isInteger(ref.compId)) {
      const hit = items(p).filter((it) => it.id === ref.compId);
      if (!hit.length) throw new BridgeError("NOT_FOUND", `No item with id ${ref.compId} (ae inspect lists them).`);
      if (!isComp(hit[0])) throw new BridgeError("BAD_PARAMS", `Item ${ref.compId} ("${hit[0].name}") is not a composition.`);
      return { comp: hit[0], name: hit[0].name, id: hit[0].id };
    }
    const name = ref.comp;
    core.requireText({ comp: name }, ["comp"]);
    const hit = items(p).filter((it) => it.name === name);
    const plannedHere = planned && planned.indexOf(name) >= 0;
    if (hit.length + (plannedHere ? 1 : 0) > 1) {
      throw new BridgeError("AMBIGUOUS", `${hit.length + (plannedHere ? 1 : 0)} items are named "${name}": use compId (ae inspect).`);
    }
    if (plannedHere) return { comp: null, name, id: null, planned: true };
    if (!hit.length) throw new BridgeError("NOT_FOUND", `No item named "${name}" (ae inspect lists them).`);
    if (!isComp(hit[0])) throw new BridgeError("BAD_PARAMS", `"${name}" is not a composition.`);
    return { comp: hit[0], name, id: hit[0].id };
  }

  function layerView(layer) {
    return { id: tryRead(() => layer.id), index: tryRead(() => layer.index), name: tryRead(() => layer.name),
      type: tryRead(() => layer.constructor && String(layer.constructor.name).replace(/^bound /, "")),  // "bound TextLayer" on 27.1 b71
      inPoint: r6(tryRead(() => layer.inPoint)), outPoint: r6(tryRead(() => layer.outPoint)),
      enabled: tryRead(() => layer.enabled), solo: tryRead(() => layer.solo), locked: tryRead(() => layer.locked),
      parent: tryRead(() => layer.parent && layer.parent.index),
      sourceId: tryRead(() => layer.source && layer.source.id) };
  }

  /* A layer: by its id (layerId, stable: project.layerByID), or in a comp (compId / comp) by 1-based index (layer) or
     by a name only one of its layers has (layerName). -> {layer, id, name, comp} */
  function findLayer(p, ref, label) {
    const where = label ? `${label}: ` : "";
    if (Number.isInteger(ref.layerId)) {
      let layer = null;
      try { layer = typeof p.layerByID === "function" ? p.layerByID(ref.layerId) : null; } catch (e) { layer = null; }
      if (!layer) throw new BridgeError("NOT_FOUND", `${where}no layer with id ${ref.layerId} (ae inspect --comp lists them).`);
      return { layer, id: ref.layerId, name: tryRead(() => layer.name), comp: (() => { try { return layer.containingComp; } catch (e) { return null; } })() };
    }
    if (ref.comp === undefined && ref.compId === undefined) throw new BridgeError("BAD_PARAMS", `${where}name the layer: layerId, or comp / compId with layer or layerName.`);
    const t = findComp(p, ref, null);
    let layer = null;
    if (Number.isInteger(ref.layer)) {
      if (ref.layer < 1 || ref.layer > t.comp.numLayers) throw new BridgeError("NOT_FOUND", `${where}"${t.name}" has ${t.comp.numLayers} layer(s), no layer ${ref.layer}.`);
      layer = t.comp.layer(ref.layer);
    } else if (typeof ref.layerName === "string") {
      const hits = [];
      for (let i = 1; i <= t.comp.numLayers; i++) { const l = t.comp.layer(i); if (l.name === ref.layerName) hits.push(l); }
      if (!hits.length) throw new BridgeError("NOT_FOUND", `${where}no layer named "${ref.layerName}" in "${t.name}".`);
      if (hits.length > 1) throw new BridgeError("AMBIGUOUS", `${where}${hits.length} layers in "${t.name}" are named "${ref.layerName}": use layerId.`);
      layer = hits[0];
    } else {
      throw new BridgeError("BAD_PARAMS", `${where}name the layer in "${t.name}": layer (1-based index), layerName or layerId.`);
    }
    return { layer, id: tryRead(() => layer.id), name: tryRead(() => layer.name), comp: t.comp };
  }

  /* ---------- file checks (frame export) ---------- */

  const parentOf = (p) => String(p).replace(/[\\/]+$/, "").replace(/[\\/][^\\/]*$/, "");

  async function entryKind(path) {
    if (!fs || typeof fs.lstat !== "function") return undefined;
    try {
      const st = await fs.lstat(path);
      return st && typeof st.isDirectory === "function" && st.isDirectory() ? "folder" : "file";
    } catch (e) {
      return null;
    }
  }

  /* ---------- actions ---------- */

  function ping() {
    const a = app();
    let file = null;
    try { file = a.project && a.project.file ? String(a.project.file) : null; } catch (e) { file = null; }
    return {
      pong: true,
      host: `aftereffects ${tryRead(() => a.version)}`,
      hostInfo: { name: "aftereffects", appName: tryRead(() => a.appName), version: tryRead(() => a.version),
        buildNumber: tryRead(() => a.buildNumber) },
      plugin: `${deps.pluginId} ${deps.version}`, version: deps.version, protocol: 2,
      actions: deps.actions || [], project: { file: file || null },
      build: { dev: !!(deps.build && deps.build.dev) },
      codeHash: typeof deps.codeHash === "function" ? deps.codeHash() : null,
    };
  }

  function inspect(params) {
    const p = project();
    const max = Number.isInteger(params.maxItems) ? params.maxItems : 500;
    const all = items(p);
    let file = null;
    try { file = p.file ? String(p.file) : null; } catch (e) { file = null; }
    const out = {
      project: { file, numItems: all.length, activeItem: tryRead(() => p.activeItem && p.activeItem.name) },
      items: all.slice(0, max).map(itemView), truncated: all.length > max,
    };
    if (params.comp !== undefined || params.compId !== undefined) {
      const t = findComp(p, params, null);
      out.comp = itemView(t.comp);
      out.layers = [];
      for (let i = 1; i <= t.comp.numLayers; i++) out.layers.push(layerView(t.comp.layer(i)));
    }
    return out;
  }

  async function frame(params) {
    const p = project();
    const t = findComp(p, params, null);
    core.requireText(params, ["outputPath"]);
    const out = params.outputPath;
    const kind = await entryKind(out);
    if (kind === "folder") throw new BridgeError("PRECONDITION_FAILED", `outputPath "${out}" is a folder: give a file name.`);
    if (kind === "file" && params.overwrite !== true) {
      throw new BridgeError("PRECONDITION_FAILED", `"${out}" exists already: pass overwrite: true to replace it.`);
    }
    if ((await entryKind(parentOf(out))) === null) {
      throw new BridgeError("NOT_FOUND", `outputPath: the folder of "${out}" does not exist.`);
    }
    const at = typeof params.atSeconds === "number" ? params.atSeconds : 0;
    const dur = t.comp.duration;
    if (typeof dur === "number" && at > dur) {
      throw new BridgeError("BAD_PARAMS", `atSeconds ${at} is past the end of "${t.name}" (${r6(dur)} s).`);
    }
    if (typeof t.comp.saveFrameToPng !== "function") {
      throw new BridgeError("UNSUPPORTED", "CompItem#saveFrameToPng is not available on this After Effects build.");
    }
    const started = Date.now();
    let call;
    try {
      call = t.comp.saveFrameToPng(at, core.nativePath ? core.nativePath(out) : out);
      if (call && typeof call.wait === "function") call.wait();
    } catch (e) {
      throw new BridgeError("EXPORT_FAILED", `saveFrameToPng failed: ${core.errorMessage(e)}`);
    }
    if ((await entryKind(out)) === null) {
      throw new BridgeError("EXPORT_FAILED", `saveFrameToPng returned but "${out}" was not written.`);
    }
    return { outputPath: out, comp: { id: t.id, name: t.name }, atSeconds: at, ms: Date.now() - started };
  }

  /* ---------- saving ---------- */

  const projectFile = (p) => { try { return p.file ? String(p.file) : null; } catch (e) { return null; } };
  const samePath = (a, b) => !!a && !!b && String(a).replace(/\\/g, "/").toLowerCase() === String(b).replace(/\\/g, "/").toLowerCase();

  /* Run fn with After Effects' dialogs suppressed (app.beginSuppressDialogs / endSuppressDialogs, measured on 27.1
     b71), so a save never stops on a modal dialog the bridge cannot answer. */
  function withoutDialogs(fn) {
    const a = app();
    const can = typeof a.beginSuppressDialogs === "function" && typeof a.endSuppressDialogs === "function";
    if (can) a.beginSuppressDialogs();
    try { return fn(); } finally { if (can) a.endSuppressDialogs(false); }
  }

  async function saveProject(params) {
    const p = project();
    const before = projectFile(p);
    if (params.path === undefined) {
      if (!before) throw new BridgeError("PRECONDITION_FAILED", "The project has never been saved: give path (Save As).");
      withoutDialogs(() => p.save());
      return { saved: true, file: projectFile(p), before };
    }
    core.requireText(params, ["path"]);
    const out = params.path;
    const kind = await entryKind(out);
    if (kind === "folder") throw new BridgeError("PRECONDITION_FAILED", `path "${out}" is a folder: give a file name.`);
    if (kind === "file" && params.overwrite !== true) {
      throw new BridgeError("PRECONDITION_FAILED", `"${out}" exists already: pass overwrite: true to replace it.`);
    }
    if ((await entryKind(parentOf(out))) === null) throw new BridgeError("NOT_FOUND", `path: the folder of "${out}" does not exist.`);
    const target = core.nativePath ? core.nativePath(out) : out;
    try {
      withoutDialogs(() => p.save(target));
    } catch (e) {
      throw new BridgeError("TRANSACTION_FAILED", `Project#save failed: ${core.errorMessage(e)}`);
    }
    const now = projectFile(p);
    if (!samePath(now, target)) {
      throw new BridgeError("VERIFY_FAILED", `Saved, but the project's file reads ${now === null ? "unset" : `"${now}"`}, not "${target}".`,
        { data: { file: now, before } });
    }
    return { saved: true, file: now, before };
  }

  /* ---------- apply_ops ---------- */

  /* op name -> plan(p, op, planned) -> {target, after, run(ctx) -> created, readBack(created) -> {readBack, verified}} */
  const OPS = {
    "comp.create": (p, op, planned) => {
      core.requireText(op, ["name"]);
      if (items(p).some((it) => it.name === op.name) || planned.indexOf(op.name) >= 0) {
        throw new BridgeError("PRECONDITION_FAILED", `An item named "${op.name}" exists already: pick another name, so ` +
          "later ops and requests can find this comp by name.");
      }
      planned.push(op.name);
      const after = { name: op.name, width: op.width, height: op.height, pixelAspect: op.pixelAspect || 1,
        durationSeconds: op.durationSeconds, frameRate: op.frameRate };
      return {
        target: { comp: op.name }, after,
        run: () => p.items.addComp(op.name, op.width, op.height, after.pixelAspect, op.durationSeconds, op.frameRate),
        readBack: (comp) => {
          const v = itemView(comp);
          const ok = v.name === op.name && v.width === op.width && v.height === op.height
            && Math.abs((v.durationSeconds || 0) - op.durationSeconds) < 1e-3 && Math.abs((v.frameRate || 0) - op.frameRate) < 1e-3;
          return { readBack: v, verified: ok };
        },
      };
    },
    "layer.add_solid": (p, op, planned) => {
      core.requireText(op, ["name"]);
      const t = findComp(p, op, planned);
      return {
        target: { comp: t.name, compId: t.id }, after: { name: op.name, color: op.color },
        run: (created) => {
          const comp = t.planned ? created.byName[t.name] : t.comp;
          const w = Number.isInteger(op.width) ? op.width : comp.width;
          const h = Number.isInteger(op.height) ? op.height : comp.height;
          return comp.layers.addSolid(op.color, op.name, w, h, comp.pixelAspect || 1);
        },
        readBack: (layer) => {  // the layer addSolid returned (a later op may have put another one on top)
          let color = null;
          try { color = Array.from(layer.source.mainSource.color); } catch (e) { color = null; }
          const ok = layer.name === op.name && Array.isArray(color)
            && color.every((c, i) => Math.abs(c - op.color[i]) <= COLOR_TOL);
          return { readBack: { layer: layerView(layer), color }, verified: ok };
        },
      };
    },
    "layer.add_text": (p, op, planned) => {
      const t = findComp(p, op, planned);
      return {
        target: { comp: t.name, compId: t.id }, after: { text: op.text },
        run: (created) => {
          const comp = t.planned ? created.byName[t.name] : t.comp;
          return comp.layers.addText(op.text);
        },
        readBack: (layer) => {  // the layer addText returned
          let text = null;
          try { text = layer.property("ADBE Text Properties").property("ADBE Text Document").value.text; } catch (e) { text = null; }
          return { readBack: { layer: layerView(layer), text }, verified: text === op.text };
        },
      };
    },
  };

  /* An enum's name for a value (the reads report names), and a name's value (the writes take names). */
  function enumName(enumKey, value) {
    const E = ae[enumKey];
    if (!E) return null;
    for (const k of Object.keys(E)) if (E[k] === value) return k;
    return null;
  }
  function enumValue(enumKey, name, label) {
    const E = ae[enumKey];
    const v = E ? E[name] : undefined;
    if (typeof v !== "number") throw new BridgeError("BAD_PARAMS", `${label}: ${name} is not one of ${E ? Object.keys(E).join(", ") : enumKey + " (missing on this build)"}.`);
    return v;
  }

  /* Read obj's properties `names` as plain data: enums by name (table[name].enum), arrays as arrays, numbers rounded. */
  function readProp(obj, n, t) {
    let v;
    try { v = obj[n]; } catch (e) { return null; }
    if (t && t.enum) return enumName(t.enum, v);
    if (v !== null && typeof v === "object" && typeof v.length === "number") return Array.from(v).map((x) => (typeof x === "number" ? r6(x) : x));
    return typeof v === "number" ? r6(v) : (["string", "boolean"].indexOf(typeof v) >= 0 ? v : null);
  }
  function readProps(obj, table, names) {
    const out = {};
    (names || Object.keys(table)).forEach((n) => { out[n] = readProp(obj, n, table[n]); });
    return out;
  }

  /* Plan the whitelisted property writes {name: value} on obj. table: {name: {enum?: "BlendingMode"}} (the spec has
     already typed every value); -> {before, after, apply(), readBack()} with enums by name both ways. */
  function planSetter(obj, props, table, label) {
    const names = Object.keys(props || {});
    if (!names.length) throw new BridgeError("BAD_PARAMS", `${label}: props is empty.`);
    const raw = {};
    for (const n of names) {
      const t = table[n];
      if (!t) throw new BridgeError("BAD_PARAMS", `${label}: ${n} cannot be set here.`);
      raw[n] = t.enum ? enumValue(t.enum, props[n], `${label} props.${n}`) : props[n];
      if (t.check) t.check(props[n], obj, label);
    }
    const read = (n) => readProp(obj, n, table[n]);
    const before = {};
    names.forEach((n) => { before[n] = read(n); });
    // a table entry may give tol(obj): how far the read-back may be (After Effects snaps times to frames, stores
    // colours in 8 bits)
    const tolOf = (n) => (typeof table[n].tol === "function" ? table[n].tol(obj) : 1e-3);
    const sameT = (a, b, tol) => (Array.isArray(b) ? Array.isArray(a) && a.length === b.length && b.every((x, i) => sameT(a[i], x, tol))
      : typeof b === "number" ? typeof a === "number" && Math.abs(a - b) <= tol : a === b);
    const same = (a, b, n) => sameT(a, b, tolOf(n));
    return {
      before, after: props,
      apply: () => { names.forEach((n) => { obj[n] = raw[n]; }); },
      readBack: () => {
        const rb = {};
        names.forEach((n) => { rb[n] = read(n); });
        return { readBack: rb, verified: names.every((n) => same(rb[n], props[n], n)) };
      },
    };
  }

  const shared = { app, project, items, tryRead, r6, findComp, findLayer, itemView, layerView, enumName, enumValue, planSetter, readProps, entryKind };
  const QUERIES = {};
  const ACTIONS = {};  // whole actions a category module adds (ae.render): not ops, never inside the undo group
  for (const mod of deps.opsModules || []) {
    const made = mod(deps, shared);
    for (const [name, fn] of Object.entries(made.actions || {})) {
      if (ACTIONS[name]) throw new Error(`action ${name} is defined twice`);
      ACTIONS[name] = fn;
    }
    for (const [name, fn] of Object.entries(made.ops || {})) {
      if (OPS[name]) throw new Error(`op ${name} is defined twice`);
      OPS[name] = fn;
    }
    for (const [name, fn] of Object.entries(made.queries || {})) {
      if (QUERIES[name]) throw new Error(`query ${name} is defined twice`);
      QUERIES[name] = fn;
    }
  }

  function query(params) {
    const fn = QUERIES[params.what];
    if (!fn) throw new BridgeError("BAD_PARAMS", `Unknown query "${params.what}".`);
    return Object.assign({ what: params.what }, fn(params));
  }

  function applyOps(params, ctx) {
    const ops = params.ops;
    if (ops.length > MAX_OPS) throw new BridgeError("BAD_PARAMS", `At most ${MAX_OPS} ops in one request (got ${ops.length}).`);
    const p = project();
    const planned = [];
    // An op whose target an earlier op of the request creates (property.add then property.set_value on it) cannot be
    // found before the request runs: its check waits until it runs (it is planned again then, see below).
    const CREATES = /^(comp\.(create|duplicate)|property\.(add|duplicate)|mask\.add|layer\.(add_[a-z_]+|precompose|duplicate|copy_to_comp|split)|item\.(create_folder|import_file|import_placeholder)|marker\.add|guide\.add|rq\.(add|duplicate)|om\.add)$/;
    // ... or names one (a rename: layer.set {name}, then the layer by its new name) or keys one (property.add_key,
    // then property.set_key at that time)
    const KEYS = /^property\.(add_key|set_value_at_time|set_values_at_times)$/;
    const makesTarget = (o) => CREATES.test(o.op) || KEYS.test(o.op) || typeof o.name === "string"
      || (o.props !== null && typeof o.props === "object" && typeof o.props.name === "string");
    // In-request handles: "as": "name" on an op that makes a comp, layer or item records its id when it runs; a later
    // op names it with a ...Ref param (layerRef, compRef, itemRef, parentRef, matteRef, toCompRef, folderRef,
    // parentFolderRef) in place of the id, resolved when that op runs.
    // layer.copy_to_comp has no handle: copyToComp returns nothing, so its run() gives back the comp it copied into.
    const AS_OK = /^(comp\.(create|duplicate)|layer\.(add_[a-z_]+|duplicate|split|precompose)|item\.(create_folder|import_file|import_placeholder))$/;
    const REF_FIELDS = { layerRef: "layerId", compRef: "compId", itemRef: "itemId", parentRef: "parentId", matteRef: "matteId",
      toCompRef: "toCompId", folderRef: "folderId", parentFolderRef: "parentFolderId" };
    const LIST_REFS = { layerRefs: "layerIds" };  // a list of handles, added to the list of ids
    const declared = {};
    ops.forEach((op, i) => {
      const label = `ops[${i}] ${op.op}`;
      for (const k of Object.keys(op)) {
        for (const name of REF_FIELDS[k] ? [op[k]] : LIST_REFS[k] ? op[k] : []) {
          if (!Object.prototype.hasOwnProperty.call(declared, name)) throw new BridgeError("BAD_PARAMS", `${label}: ${k} "${name}" names no earlier op's "as" in this request.`);
        }
      }
      if (op.as !== undefined) {
        if (!AS_OK.test(op.op)) throw new BridgeError("BAD_PARAMS", `${label}: "as" names the comp, layer or item an op makes; ${op.op} gives none.`);
        if (Object.prototype.hasOwnProperty.call(declared, op.as)) throw new BridgeError("BAD_PARAMS", `${label}: the handle "${op.as}" is taken by ops[${declared[op.as]}].`);
        declared[op.as] = i;
      }
    });
    const handles = {};
    const hasRefs = (op) => Object.keys(op).some((k) => REF_FIELDS[k] || LIST_REFS[k]);
    // the op as its handler sees it: no "as", every ref replaced by the id it names (null while it has none yet)
    const resolved = (op) => {
      const out = {};
      for (const [k, v] of Object.entries(op)) {
        if (k === "as") continue;
        if (REF_FIELDS[k]) out[REF_FIELDS[k]] = Object.prototype.hasOwnProperty.call(handles, v) ? handles[v] : null;
        else if (!LIST_REFS[k]) out[k] = v;
      }
      for (const [k, ids] of Object.entries(LIST_REFS)) {
        if (op[k]) out[ids] = (op[ids] || []).concat(op[k].map((name) => (Object.prototype.hasOwnProperty.call(handles, name) ? handles[name] : null)));
      }
      return out;
    };
    const plans = ops.map((op, i) => {
      const label = `ops[${i}] ${op.op}`;
      if (hasRefs(op)) return { deferred: true, note: "checked when it runs (it names a handle an earlier op makes)" };
      try {
        return OPS[op.op](p, resolved(op), planned, label);
      } catch (e) {
        if (e && e.code && String(e.message).indexOf(label) !== 0) e.message = `${label}: ${e.message}`;
        if (e && e.code === "NOT_FOUND" && ops.slice(0, i).some(makesTarget)) {
          return { deferred: true, note: `checked when it runs (an earlier op creates its target): ${e.message}` };
        }
        throw e;
      }
    });
    const label = typeof params.undoLabel === "string" && params.undoLabel.trim()
      ? params.undoLabel.trim() : `Agent: ${ops.length} op${ops.length === 1 ? "" : "s"} (${[...new Set(ops.map((o) => o.op))].join(", ")})`;
    if (params.dryRun === true) {
      return { dryRun: true, count: ops.length, undoLabel: label,
        results: plans.map((pl, i) => (pl.deferred ? { index: i, op: ops[i].op, ok: true, deferred: true, note: pl.note }
          : { index: i, op: ops[i].op, ok: true, target: pl.target, after: pl.after })) };
    }
    const a = app();
    const created = { byName: {} };
    const results = [];
    let ran = 0;
    // Ops run in order. From the second op on, each is planned again right before it runs, against the project as
    // the ops before it left it: an earlier op can invalidate the objects a plan holds (After Effects: "Connection to
    // object lost" after an add / remove / move in the same group), and an index means what it means at that moment.
    // Each op is read back right after it runs, before a later op can change what it made.
    a.beginUndoGroup(label);
    try {
      plans.forEach((pl0, i) => {
        const opLabel = `ops[${i}] ${ops[i].op}`;
        // a failure after earlier ops committed is never reported with a "nothing happened" code: TRANSACTION_FAILED,
        // outcome partially_committed, the read-backs of the ops that ran and the undo label as data
        const fail = (e) => {
          const msg = core.errorMessage(e);
          const text = msg.indexOf(opLabel) === 0 ? msg : `${opLabel}: ${msg}`;
          if (!ran) {
            return i > 0 && e && e.code ? new BridgeError(e.code, `${text} (nothing ran)`) : new BridgeError("TRANSACTION_FAILED", `${text} (nothing ran)`);
          }
          return new BridgeError("TRANSACTION_FAILED", `${text} (${ran} op(s) before it ran: Edit > Undo "${label}" takes them back)`,
            { outcome: "partial", data: { failedAt: i, cause: (e && e.code) || "INTERNAL", results: results.slice(), undoLabel: label, handles: Object.assign({}, handles) } });
        };
        let pl = pl0;
        if (i > 0) {
          try { pl = OPS[ops[i].op](p, resolved(ops[i]), [], opLabel); } catch (e) { throw fail(e); }  // comps the ops before it made exist by now
        }
        let made;
        try { made = pl.run(created); } catch (e) { throw fail(e); }
        let handle = null;
        if (ops[i].as !== undefined) {
          const id = tryRead(() => made && made.id);
          if (typeof id !== "number") throw fail(new BridgeError("INTERNAL", `"as": After Effects returned nothing with an id`));
          handles[ops[i].as] = id;
          handle = { name: ops[i].as, id };
        }
        if (ops[i].op === "comp.create") created.byName[ops[i].name] = made;
        ran += 1;
        ctx.sideEffect();
        let rb;
        try { rb = pl.readBack(made); } catch (e) { rb = { readBack: { error: core.errorMessage(e) }, verified: false }; }
        results.push(Object.assign({ index: i, op: ops[i].op, ok: true, target: pl.target, after: pl.after, readBack: rb.readBack, verified: rb.verified },
          handle ? { handle } : {}));
      });
    } finally {
      a.endUndoGroup();
    }
    const verified = results.every((r) => r.verified);
    if (!verified) {
      const bad = results.filter((r) => !r.verified).map((r) => `ops[${r.index}] ${r.op}`);
      throw new BridgeError("VERIFY_FAILED", `Committed, but the read-back does not match for ${bad.join(", ")} (Edit > Undo "${label}" takes it all back).`,
        { data: { results, undoLabel: label, handles } });
    }
    return { dryRun: false, count: ops.length, undoLabel: label, results, verified, handles };
  }

  return {
    "ae.ping": ping,
    "ae.inspect": inspect,
    "ae.frame": frame,
    "ae.save_project": saveProject,
    "ae.apply_ops": applyOps,
    "ae.query": query,
    ...ACTIONS,
  };
};
