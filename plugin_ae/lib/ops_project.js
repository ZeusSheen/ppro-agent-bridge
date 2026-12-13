/*
 * ops_project: the project's items (comps, footage, folders), their sources and the project's own settings
 * (ae.apply_ops comp.* / item.* / footage.* / source.* / project.* ops; ae.query item / comp / footage / project).
 * Items are named by id (itemId; folderId 0 = the root folder). Ops that delete items (item.remove,
 * project.consolidate_footage, project.remove_unused_footage, project.reduce) are "removes" in the spec; project.set
 * is a caution op (it changes how the whole project renders).
 * Factory module: module.exports = function (deps, shared) -> { ops, queries }
 */
module.exports = function (deps, shared) {
  const ae = deps.ae;
  const core = deps.core;
  const BridgeError = core.BridgeError;
  const { project, items, tryRead, r6, itemView, enumName, enumValue, planSetter } = shared;
  const np = (path) => (core.nativePath ? core.nativePath(path) : path);

  // read-back tolerances: times snap to the comp's frames (25 fps: 1.5 s reads 1.52 s), colours are 8-bit (0.1 -> 26/255)
  const HALF_FRAME = (obj) => { const d = tryRead(() => obj.frameDuration); return typeof d === "number" && d > 0 ? d / 2 + 1e-6 : 1e-3; };
  const BYTE = () => 1 / 255 + 1e-6;
  const ITEM_SET = { name: {}, comment: {}, label: {}, selected: {} };
  const COMP_SET = Object.assign({}, ITEM_SET, {
    width: {}, height: {}, pixelAspect: {}, duration: { tol: HALF_FRAME }, frameRate: {}, bgColor: { tol: BYTE }, displayStartTime: { tol: HALF_FRAME }, displayStartFrame: {},
    dropFrame: {}, draft3d: {}, frameBlending: {}, hideShyLayers: {}, motionBlur: {}, motionBlurAdaptiveSampleLimit: {},
    motionBlurSamplesPerFrame: {}, motionGraphicsTemplateName: {}, preserveNestedFrameRate: {}, preserveNestedResolution: {},
    renderer: { check: (v, comp, label) => {
      let list = null;
      try { list = Array.from(comp.renderers); } catch (e) { list = null; }
      if (Array.isArray(list) && list.indexOf(v) < 0) throw new BridgeError("BAD_PARAMS", `${label}: renderer is one of ${list.join(", ")}.`);
    } },
    resolutionFactor: {}, shutterAngle: {}, shutterPhase: {}, time: { tol: HALF_FRAME }, workAreaStart: { tol: HALF_FRAME },
    workAreaDuration: { tol: HALF_FRAME }, useProxy: {},
  });
  const FOOTAGE_SET = Object.assign({}, ITEM_SET, { useProxy: {} });
  const SOURCE_SET = {
    // 27.1 b71: a source without an alpha channel keeps its alphaMode whatever is set: refused in the plan
    alphaMode: { enum: "AlphaMode", check: (v, src, label) => {
      if (tryRead(() => src.hasAlpha) === false) throw new BridgeError("BAD_PARAMS", `${label}: this footage has no alpha channel; After Effects keeps its alpha mode.`);
    } },
    conformFrameRate: {}, fieldSeparationType: { enum: "FieldSeparationType" },
    highQualityFieldSeparation: {}, invertAlpha: {}, loop: {}, premulColor: { tol: BYTE }, removePulldown: { enum: "PulldownPhase" },
    color: { tol: BYTE },
  };
  const PROJECT_SET = {
    bitsPerChannel: {}, expressionEngine: {}, linearBlending: {}, linearizeWorkingSpace: {}, workingGamma: {}, workingSpace: {},
    compensateForSceneReferredProfiles: {}, transparencyGridThumbnails: {}, displayStartFrame: {}, framesUseFeetFrames: {},
    timeDisplayType: { enum: "TimeDisplayType" }, framesCountType: { enum: "FramesCountType" },
    feetFramesFilmType: { enum: "FeetFramesFilmType" }, footageTimecodeDisplayStartType: { enum: "FootageTimecodeDisplayStartType" },
    gpuAccelType: { enum: "GpuAccelType" }, toolType: { enum: "ToolType" },
  };

  const isComp = (it) => !!it && typeof it.layer === "function";
  const isFolder = (it) => !!it && typeof it.item === "function" && !isComp(it);
  const isFootage = (it) => !!it && !isComp(it) && !isFolder(it) && it.mainSource !== undefined;

  function itemById(p, id, label, want) {
    let it = null;
    try { it = typeof p.itemByID === "function" ? p.itemByID(id) : items(p).find((x) => x.id === id); } catch (e) { it = null; }
    if (!it) throw new BridgeError("NOT_FOUND", `${label}: no item with id ${id} (ae inspect lists them).`);
    if (want === "comp" && !isComp(it)) throw new BridgeError("BAD_PARAMS", `${label}: item ${id} is not a composition.`);
    if (want === "folder" && !isFolder(it)) throw new BridgeError("BAD_PARAMS", `${label}: item ${id} is not a folder.`);
    if (want === "footage" && !isFootage(it)) throw new BridgeError("BAD_PARAMS", `${label}: item ${id} is not footage.`);
    return it;
  }
  const folderById = (p, id, label) => (id === 0 ? p.rootFolder : itemById(p, id, label, "folder"));
  const idOf = (x) => tryRead(() => x && x.id);
  const parentOf = (it) => { try { return it.parentFolder || null; } catch (e) { return null; } };

  function setterOp(want, table) {
    return (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label, want);
      const obj = want === "source" ? it.mainSource : it;
      if (!obj) throw new BridgeError("BAD_PARAMS", `${label}: item ${op.itemId} has no source.`);
      if (want === "source" && op.props.color !== undefined && typeof obj.color === "undefined") {
        throw new BridgeError("BAD_PARAMS", `${label}: color is a solid's; item ${op.itemId} is not a solid.`);
      }
      const s = planSetter(obj, op.props, table, label);
      return { target: { itemId: op.itemId, name: tryRead(() => it.name) }, before: s.before, after: s.after,
        run: () => { s.apply(); return obj; }, readBack: () => s.readBack() };
    };
  }

  function newItem(make, want) {
    return (made) => {
      const v = itemView(made);
      return { readBack: { item: v }, verified: !!made && Object.keys(want).every((k) => v[k] === want[k]) };
    };
  }

  const OPS = {
    "item.set": setterOp(null, ITEM_SET),
    "comp.set": setterOp("comp", COMP_SET),
    "footage.set": setterOp("footage", FOOTAGE_SET),
    "source.set": setterOp("source", SOURCE_SET),
    "project.set": (p, op, planned, label) => {
      const s = planSetter(p, op.props, PROJECT_SET, label);
      return { target: { project: tryRead(() => (p.file ? String(p.file) : null)) }, before: s.before, after: s.after,
        run: () => { s.apply(); return p; }, readBack: () => s.readBack() };
    },
    "item.create_folder": (p, op, planned, label) => {
      const parent = folderById(p, op.parentFolderId || 0, label);
      return {
        target: { parentFolderId: op.parentFolderId || 0 }, after: { name: op.name },
        run: () => { const f = p.items.addFolder(op.name); if (op.parentFolderId) f.parentFolder = parent; return f; },
        readBack: newItem(null, { name: op.name, type: "folder" }),
      };
    },
    "item.move_to_folder": (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label);
      const folder = folderById(p, op.folderId, label);
      if (op.folderId === op.itemId) throw new BridgeError("BAD_PARAMS", `${label}: a folder cannot hold itself.`);
      return {
        target: { itemId: op.itemId }, before: { folderId: idOf(parentOf(it)) }, after: { folderId: op.folderId },
        run: () => { it.parentFolder = folder; return it; },
        readBack: (x) => { const fid = idOf(x.parentFolder); const root = idOf(p.rootFolder); const ok = op.folderId === 0 ? fid === root : fid === op.folderId; return { readBack: { folderId: fid }, verified: ok }; },
      };
    },
    "item.remove": (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label);
      return {
        target: { itemId: op.itemId, name: tryRead(() => it.name) }, before: itemView(it), after: { removed: true },
        run: () => { it.remove(); return null; },
        readBack: () => { let still = null; try { still = p.itemByID(op.itemId); } catch (e) { still = null; } return { readBack: { gone: !still }, verified: !still }; },
      };
    },
    "item.import_file": (p, op, planned, label) => {
      core.requireText(op, ["path"]);
      const folder = op.folderId ? folderById(p, op.folderId, label) : null;
      return {
        target: { path: op.path }, after: { importAs: op.importAs || "FOOTAGE", sequence: op.sequence === true },
        run: () => {
          let opts;
          try { opts = new ae.ImportOptions(np(op.path)); } catch (e) { throw new BridgeError("NOT_FOUND", `${label}: ${core.errorMessage(e)}`); }
          if (op.importAs) opts.importAs = enumValue("ImportAsType", op.importAs, label);
          if (op.sequence === true) opts.sequence = true;
          if (op.forceAlphabetical === true) opts.forceAlphabetical = true;
          const it = p.importFile(opts);
          if (folder && it) it.parentFolder = folder;
          return it;
        },
        readBack: (it) => ({ readBack: { item: it ? itemView(it) : null }, verified: !!it }),
      };
    },
    "item.import_placeholder": (p, op, planned, label) => ({
      target: { project: true }, after: { name: op.name },
      run: () => p.importPlaceholder(op.name, op.width, op.height, op.frameRate, op.durationSeconds),
      readBack: newItem(null, { name: op.name }),
    }),
    "comp.duplicate": (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label, "comp");
      return {
        target: { itemId: op.itemId }, after: op.name ? { name: op.name } : { duplicated: true },
        run: () => { const c = it.duplicate(); if (op.name) c.name = op.name; return c; },
        readBack: (c) => { const v = itemView(c); return { readBack: { item: v }, verified: !!c && v.id !== op.itemId && (!op.name || v.name === op.name) }; },
      };
    },
    "footage.replace": (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label, "footage");
      core.requireText(op, ["path"]);
      return {
        target: { itemId: op.itemId }, before: { file: tryRead(() => (it.file ? String(it.file) : null)) }, after: { path: op.path, sequence: op.sequence === true },
        run: () => { if (op.sequence === true) it.replaceWithSequence(np(op.path), op.forceAlphabetical === true); else it.replace(np(op.path)); return it; },
        readBack: (x) => { const f = tryRead(() => (x.file ? String(x.file) : null)); return { readBack: { file: f }, verified: !!f }; },
      };
    },
    "footage.replace_with_solid": (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label, "footage");
      return {
        target: { itemId: op.itemId }, after: { solid: op.name, color: op.color },
        run: () => { it.replaceWithSolid(op.color, op.name, op.width, op.height, op.pixelAspect || 1); return it; },
        readBack: (x) => { const c = (() => { try { return Array.from(x.mainSource.color); } catch (e) { return null; } })(); return { readBack: { name: tryRead(() => x.name), color: c }, verified: Array.isArray(c) }; },
      };
    },
    "footage.replace_with_placeholder": (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label, "footage");
      return {
        target: { itemId: op.itemId }, after: { placeholder: op.name },
        run: () => { it.replaceWithPlaceholder(op.name, op.width, op.height, op.frameRate, op.durationSeconds); return it; },
        readBack: (x) => ({ readBack: { name: tryRead(() => x.name) }, verified: tryRead(() => x.name) === op.name }),
      };
    },
    "footage.set_proxy": (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label);
      if (!isFootage(it) && !isComp(it)) throw new BridgeError("BAD_PARAMS", `${label}: only footage and comps have proxies.`);
      const kinds = ["path", "none", "solid", "placeholder"].filter((k) => op[k] !== undefined && op[k] !== false);
      if (kinds.length !== 1) throw new BridgeError("BAD_PARAMS", `${label}: give one of path, none: true, solid or placeholder.`);
      const after = op.none === true ? { proxy: null } : op.solid ? { proxy: "solid", name: op.solid.name } : op.placeholder ? { proxy: "placeholder", name: op.placeholder.name } : { proxy: op.path };
      return {
        target: { itemId: op.itemId }, before: { useProxy: tryRead(() => it.useProxy) }, after,
        run: () => {
          if (op.none === true) it.setProxyToNone();
          else if (op.solid) it.setProxyWithSolid(op.solid.color, op.solid.name, op.solid.width, op.solid.height, op.solid.pixelAspect || 1);
          else if (op.placeholder) it.setProxyWithPlaceholder(op.placeholder.name, op.placeholder.width, op.placeholder.height, op.placeholder.frameRate, op.placeholder.durationSeconds);
          else if (op.sequence === true) it.setProxyWithSequence(np(op.path), op.forceAlphabetical === true);
          else it.setProxy(np(op.path));
          return it;
        },
        readBack: (x) => { const u = tryRead(() => x.useProxy); return { readBack: { useProxy: u }, verified: op.none === true ? u === false : u === true }; },
      };
    },
    "source.guess": (p, op, planned, label) => {
      const it = itemById(p, op.itemId, label, "footage");
      const src = it.mainSource;
      if (!src || typeof src.guessAlphaMode !== "function") throw new BridgeError("BAD_PARAMS", `${label}: item ${op.itemId} has no file source.`);
      return {
        target: { itemId: op.itemId }, after: { guess: op.what },
        run: () => {
          if (op.what === "alpha") src.guessAlphaMode();
          else if (op.what === "pulldown") src.guessPulldown(enumValue("PulldownMethod", op.method || "PULLDOWN_3_2", label));
          else src.reload();
          return src;
        },
        readBack: (s) => ({ readBack: { alphaMode: enumName("AlphaMode", tryRead(() => s.alphaMode)), removePulldown: enumName("PulldownPhase", tryRead(() => s.removePulldown)) }, verified: true }),
      };
    },
    "project.auto_fix_expressions": (p, op) => ({
      target: { project: true }, after: { from: op.oldText, to: op.newText },
      run: () => { p.autoFixExpressions(op.oldText, op.newText); return p; },
      readBack: () => ({ readBack: {}, verified: true }),
    }),
    "project.consolidate_footage": (p) => ({
      target: { project: true }, before: { numItems: tryRead(() => p.numItems) }, after: { consolidated: true },
      run: () => p.consolidateFootage(),
      readBack: (n) => ({ readBack: { removed: n, numItems: tryRead(() => p.numItems) }, verified: typeof n === "number" }),
    }),
    "project.remove_unused_footage": (p) => ({
      target: { project: true }, before: { numItems: tryRead(() => p.numItems) }, after: { removedUnused: true },
      run: () => p.removeUnusedFootage(),
      readBack: (n) => ({ readBack: { removed: n, numItems: tryRead(() => p.numItems) }, verified: typeof n === "number" }),
    }),
    "project.reduce": (p, op, planned, label) => {
      const keep = op.keepItemIds.map((id) => itemById(p, id, label));
      return {
        target: { keepItemIds: op.keepItemIds }, before: { numItems: tryRead(() => p.numItems) }, after: { reduced: true },
        run: () => p.reduceProject(keep),
        readBack: (n) => ({ readBack: { removed: n, numItems: tryRead(() => p.numItems) }, verified: op.keepItemIds.every((id) => { try { return !!p.itemByID(id); } catch (e) { return false; } }) }),
      };
    },
    "project.set_default_import_folder": (p, op, planned, label) => {
      core.requireText(op, ["path"]);
      return { target: { project: true }, after: { path: op.path },
        run: () => { const ok = p.setDefaultImportFolder(np(op.path)); if (ok === false) throw new BridgeError("NOT_FOUND", `${label}: setDefaultImportFolder returned false.`); return p; },
        readBack: () => ({ readBack: {}, verified: true }) };
    },
  };

  /* ---------- reads ---------- */

  function readAll(obj, table) {
    const out = {};
    for (const [n, t] of Object.entries(table)) {
      const v = tryRead(() => obj[n]);
      out[n] = t.enum ? enumName(t.enum, v) : (typeof v === "number" ? r6(v) : v);
      if (out[n] === null && (n === "bgColor" || n === "premulColor" || n === "color" || n === "resolutionFactor")) {
        try { out[n] = Array.from(obj[n]).map(r6); } catch (e) { out[n] = null; }
      }
    }
    return out;
  }

  const QUERIES = {
    // what a file can be imported as (ImportOptions#canImportAs for each ImportAsType) and whether its name is
    // numbered (the first of an image sequence); the file must exist
    can_import: (params) => {
      let io = null;
      try { io = new ae.ImportOptions(np(params.path)); } catch (e) { throw new BridgeError("NOT_FOUND", `can_import: After Effects cannot open ${params.path}: ${core.errorMessage(e)}`); }
      const as = {};
      for (const k of ["COMP", "COMP_CROPPED_LAYERS", "FOOTAGE", "PROJECT"]) {
        let v = null;
        try { v = io.canImportAs(enumValue("ImportAsType", k, "can_import")); } catch (e) { v = null; }
        as[k] = typeof v === "boolean" ? v : null;
      }
      return { path: params.path, importAs: as, numbered: tryRead(() => io.isFileNameNumbered(np(params.path))) };
    },
    item: (params) => {
      const p = project();
      const it = itemById(p, params.itemId, "item");
      return Object.assign(itemView(it), readAll(it, ITEM_SET), { folderId: idOf(parentOf(it)),
        usedIn: (() => { try { return Array.from(it.usedIn || []).map((c) => ({ id: c.id, name: c.name })); } catch (e) { return null; } })() });
    },
    comp: (params) => {
      const p = project();
      const it = itemById(p, params.itemId, "comp", "comp");
      return Object.assign(itemView(it), readAll(it, COMP_SET), {
        renderers: (() => { try { return Array.from(it.renderers); } catch (e) { return null; } })(),
        hasAudio: tryRead(() => it.hasAudio), hasVideo: tryRead(() => it.hasVideo), footageMissing: tryRead(() => it.footageMissing),
        activeCamera: (() => { try { const c = it.activeCamera; return c ? { id: tryRead(() => c.id), name: tryRead(() => c.name) } : null; } catch (e) { return null; } })(),
        frameDuration: r6(tryRead(() => it.frameDuration)), proxySource: (() => { try { const s = it.proxySource; return s ? { file: s.file ? String(s.file) : null, isStill: tryRead(() => s.isStill) } : null; } catch (e) { return null; } })(),
        mogrtControlCount: tryRead(() => it.motionGraphicsTemplateControllerCount) });
    },
    footage: (params) => {
      const p = project();
      const it = itemById(p, params.itemId, "footage", "footage");
      const src = it.mainSource;
      return Object.assign(itemView(it), readAll(it, FOOTAGE_SET), {
        file: tryRead(() => (it.file ? String(it.file) : null)), footageMissing: tryRead(() => it.footageMissing),
        missingFootagePath: tryRead(() => it.mainSource && it.mainSource.missingFootagePath), proxySource: (() => { try { const s = it.proxySource; return s ? { file: s.file ? String(s.file) : null, isStill: tryRead(() => s.isStill) } : null; } catch (e) { return null; } })(),
        width: tryRead(() => it.width), height: tryRead(() => it.height), durationSeconds: r6(tryRead(() => it.duration)),
        frameRate: r6(tryRead(() => it.frameRate)), hasAudio: tryRead(() => it.hasAudio), hasVideo: tryRead(() => it.hasVideo),
        source: src ? Object.assign(readAll(src, SOURCE_SET), { isStill: tryRead(() => src.isStill), hasAlpha: tryRead(() => src.hasAlpha),
          nativeFrameRate: r6(tryRead(() => src.nativeFrameRate)), displayFrameRate: r6(tryRead(() => src.displayFrameRate)) }) : null });
    },
    project: () => {
      const p = project();
      return Object.assign({ file: tryRead(() => (p.file ? String(p.file) : null)), numItems: tryRead(() => p.numItems), dirty: tryRead(() => p.dirty),
        revision: tryRead(() => p.revision), rootFolderId: idOf(p.rootFolder),
        colorProfiles: (() => { try { return Array.from(p.listColorProfiles() || []).slice(0, 200); } catch (e) { return null; } })() },
      readAll(p, PROJECT_SET),
      // read only: After Effects rewrites the packet on a write (dates, instance ids), so a write could not be checked
      { xmpPacket: tryRead(() => p.xmpPacket),
        // colour management, read only (the values have not been measured for writes)
        colorManagementSystem: tryRead(() => p.colorManagementSystem), lutInterpolationMethod: tryRead(() => p.lutInterpolationMethod),
        ocioConfigurationFile: tryRead(() => p.ocioConfigurationFile) });
    },
  };

  return { ops: OPS, queries: QUERIES };
};
