/*
 * ops_viewer: the viewer and the application (ae.apply_ops viewer.open / viewer.set / viewer.activate /
 * view.set_options; ae.query app / viewer / preference / setting; action ae.purge). Opening a comp, footage or layer in a
 * viewer (openInViewer), the active viewer's view index and maximised state, a view's options (zoom, channels, fast
 * previews, exposure, guides, rulers, checkerboards). Preferences and settings are read only: this
 * bridge never changes After Effects' own preferences. Excluded on purpose: quit, restart, open / new project (they
 * close the open project), playback (View#startPlayback / stopPlayback crash After Effects, 13 Dec 2026), scheduleTask / setTimeout (callbacks), watch folders, memory and multi-frame limits.
 * Factory module: module.exports = function (deps, shared) -> { ops, queries, actions }
 */
module.exports = function (deps, shared) {
  const ae = deps.ae;
  const core = deps.core;
  const BridgeError = core.BridgeError;
  const { app, project, tryRead, r6, findComp, findLayer, enumName, enumValue, planSetter, readProps } = shared;

  const VIEWER_SET = { activeViewIndex: {}, maximized: {} };
  const OPTIONS_SET = { channels: { enum: "ChannelType" }, checkerboards: {}, exposure: { tol: () => 1e-3 }, fastPreview: { enum: "FastPreviewType" },
    guidesLocked: {}, guidesSnap: {}, guidesVisibility: {}, rulers: {}, zoom: { tol: () => 1e-3 } };

  function activeViewer(label) {
    const v = app().activeViewer;
    if (!v) throw new BridgeError("PRECONDITION_FAILED", `${label}: After Effects has no active viewer (viewer.open opens one).`);
    return v;
  }
  function viewOf(viewer, index, label) {
    const n = tryRead(() => viewer.numViews) || 0;
    const i = Number.isInteger(index) ? index : tryRead(() => viewer.activeViewIndex) || 0;
    if (!(i >= 0 && i < n)) throw new BridgeError("NOT_FOUND", `${label}: the viewer has ${n} view(s) (0-based), no view ${i}.`);
    return { view: viewer.views[i], index: i };
  }
  function viewerView(viewer) {
    if (!viewer) return null;
    const n = tryRead(() => viewer.numViews) || 0;
    const views = [];
    for (let i = 0; i < n; i++) {
      let o = null;
      try { o = viewer.views[i].options; } catch (e) { o = null; }
      views.push(Object.assign({ index: i, active: tryRead(() => viewer.views[i].active) }, o ? readProps(o, OPTIONS_SET) : {}));
    }
    return Object.assign({ type: enumName("ViewerType", tryRead(() => viewer.type)), active: tryRead(() => viewer.active), numViews: n },
      readProps(viewer, VIEWER_SET), { views });
  }

  const OPS = {
    "viewer.open": (p, op, planned, label) => {
      let target, open, want;
      if (Number.isInteger(op.layerId)) {
        const l = findLayer(p, { layerId: op.layerId }, label);
        if (typeof l.layer.openInViewer !== "function") throw new BridgeError("BAD_PARAMS", `${label}: this layer has no Layer viewer (only AV layers do).`);
        target = { layerId: l.id, layer: l.name }; open = () => l.layer.openInViewer(); want = "VIEWER_LAYER";
      } else if (Number.isInteger(op.itemId)) {
        let it = null;
        try { it = p.itemByID(op.itemId); } catch (e) { it = null; }
        if (!it || typeof it.openInViewer !== "function") throw new BridgeError("NOT_FOUND", `${label}: no comp or footage item ${op.itemId}.`);
        const isComp = tryRead(() => it.typeName) === "Composition" || typeof it.layers === "object" && typeof it.addGuide === "function";
        target = { itemId: op.itemId, name: tryRead(() => it.name) }; open = () => it.openInViewer(); want = isComp ? "VIEWER_COMPOSITION" : "VIEWER_FOOTAGE";
      } else {
        const t = findComp(p, op, planned);
        target = { compId: t.id, comp: t.name };
        open = (created) => (t.planned ? created.byName[t.name] : t.comp).openInViewer(); want = "VIEWER_COMPOSITION";
      }
      return {
        target, after: { viewer: want },
        run: (created) => { open(created); return app().activeViewer; },
        readBack: (v) => { const type = enumName("ViewerType", tryRead(() => (v || app().activeViewer).type)); return { readBack: { viewer: type }, verified: type === want }; },
      };
    },
    "viewer.set": (p, op, planned, label) => {
      const v = activeViewer(label);
      if (op.props.activeViewIndex !== undefined) viewOf(v, op.props.activeViewIndex, label);
      const s = planSetter(v, op.props, VIEWER_SET, label);
      return { target: { viewer: enumName("ViewerType", tryRead(() => v.type)) }, before: s.before, after: s.after, run: () => { s.apply(); return v; }, readBack: () => s.readBack() };
    },
    "view.set_options": (p, op, planned, label) => {
      const v = activeViewer(label);
      const { view, index } = viewOf(v, op.view, label);
      // set the fields on the options object, then assign it back as well (harmless where it is live, needed where it is a copy)
      const opts = view.options;
      const s = planSetter(opts, op.props, OPTIONS_SET, label);
      return {
        target: { viewer: enumName("ViewerType", tryRead(() => v.type)), view: index }, before: s.before, after: s.after,
        run: () => { s.apply(); try { view.options = opts; } catch (e) { /* read-only on some builds: the fields were set in place */ } return view; },
        readBack: (vw) => {
          const rb = readProps(vw.options, OPTIONS_SET, Object.keys(op.props));
          const same = (a, b) => (typeof b === "number" ? typeof a === "number" && Math.abs(a - b) <= 1e-3 : a === b);
          return { readBack: rb, verified: Object.keys(op.props).every((k) => same(rb[k], op.props[k])) };
        },
      };
    },
    "viewer.activate": (p, op, planned, label) => {
      const v = activeViewer(label);
      const { view, index } = viewOf(v, op.view, label);
      return { target: { viewer: enumName("ViewerType", tryRead(() => v.type)), view: index }, after: { active: true },
        run: () => { v.setActive(); view.setActive(); return { v, view }; },
        readBack: (r) => { const a = tryRead(() => r.v.active); const b = tryRead(() => r.view.active); return { readBack: { viewerActive: a, viewActive: b }, verified: b !== false }; } };
    },
  };

  // sections are named as in the preferences file, e.g. "Main Pref Section v2" (27.1)
  const PREF_GET = { bool: "getPrefAsBool", float: "getPrefAsFloat", long: "getPrefAsLong", string: "getPrefAsString" };

  const QUERIES = {
    // what the user has selected: project items, and in the active comp its selected layers and properties
    selection: () => {
      const p = project();
      const list = (x) => { try { return Array.from(x || []); } catch (e) { return []; } };
      const items = list(p.selection).map((it) => ({ id: tryRead(() => it.id), name: tryRead(() => it.name), type: tryRead(() => it.typeName) }));
      const active = (() => { try { return p.activeItem; } catch (e) { return null; } })();
      const isComp = !!active && typeof active.layer === "function";
      const pathOf = (pr) => { const o = []; let c = pr; for (let i = 0; i < 12 && c; i++) { const d = tryRead(() => c.propertyDepth); if (!d) break; o.unshift(tryRead(() => c.matchName)); try { c = c.parentProperty; } catch (e) { c = null; } } return o; };
      return {
        items,
        activeComp: isComp ? { id: tryRead(() => active.id), name: tryRead(() => active.name), time: r6(tryRead(() => active.time)) } : null,
        layers: isComp ? list(active.selectedLayers).map((l) => ({ id: tryRead(() => l.id), index: tryRead(() => l.index), name: tryRead(() => l.name) })) : [],
        properties: isComp ? list(active.selectedProperties).map((pr) => ({ layerId: (() => { try { return pr.propertyGroup(pr.propertyDepth).id; } catch (e) { return null; } })(),
          name: tryRead(() => pr.name), path: pathOf(pr) })) : [],
        tool: enumName("ToolType", tryRead(() => p.toolType)),
        text: (() => { try { const t = p.textSelection; return t ? JSON.parse(JSON.stringify(t)) : null; } catch (e) { return null; } })(),
      };
    },
    app: () => {
      const a = app();
      let gpu = null;
      try { gpu = Array.from(a.availableGPUAccelTypes || []).map((x) => enumName("GpuAccelType", x) || x); } catch (e) { gpu = null; }
      const count = (x) => { try { return Array.from(x || []).length; } catch (e) { return null; } };
      return { appName: tryRead(() => a.appName), version: tryRead(() => a.version), buildName: tryRead(() => a.buildName), buildNumber: tryRead(() => a.buildNumber),
        isBeta: tryRead(() => a.isBeta), isProfessionalVersion: tryRead(() => a.isProfessionalVersion), language: tryRead(() => a.isoLanguage),
        isUISuppressed: tryRead(() => a.isUISuppressed), memoryInUse: tryRead(() => a.memoryInUse), gpuAccelTypes: gpu,
        effects: count(a.effects), fonts: (() => { try { return count(a.fonts.allFonts); } catch (e) { return null; } })(),
        project: tryRead(() => (project().file ? String(project().file) : null)) };
    },
    viewer: () => ({ active: viewerView(app().activeViewer) }),
    preference: (params) => {
      const prefs = app().preferences;
      const type = enumValue("PREFType", params.prefType || "PREF_Type_MACHINE_SPECIFIC", "preference");
      let have = null;
      try { have = prefs.havePref(params.section, params.key, type); } catch (e) { have = null; }
      let value = null;
      if (have !== false) {
        try { value = prefs[PREF_GET[params.as || "string"]](params.section, params.key, type); } catch (e) { value = null; }
      }
      return { section: params.section, key: params.key, prefType: params.prefType || "PREF_Type_MACHINE_SPECIFIC", exists: have, value: typeof value === "object" ? null : value };
    },
    setting: (params) => {
      const st = app().settings;
      let have = null;
      try { have = st.haveSetting(params.section, params.key); } catch (e) { have = null; }
      let value = null;
      if (have) { try { value = st.getSetting(params.section, params.key); } catch (e) { value = null; } }
      return { section: params.section, key: params.key, exists: have, value: typeof value === "object" ? null : value };
    },
  };

  /* ae.purge: frees memory caches (Application#purge); not an undo step, and with UNDO_CACHES it empties Edit > Undo. */
  function purge(params) {
    const a = app();
    const before = tryRead(() => a.memoryInUse);
    a.purge(enumValue("PurgeTarget", params.target, "purge"));
    return { purged: params.target, memoryBefore: before, memoryAfter: tryRead(() => a.memoryInUse) };
  }

  return { ops: OPS, queries: QUERIES, actions: { "ae.purge": purge } };
};
