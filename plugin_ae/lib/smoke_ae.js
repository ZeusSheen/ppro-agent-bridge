/*
 * smoke_ae: measurements on a live After Effects (development builds only; ae.smoke is devOnly). Every case is code
 * in this file and takes data only: nothing a request sends is evaluated. Read cases change nothing; the write
 * cases (text_roundtrip, property_roundtrip, dimensions_separated) run inside an undo group and only in a project whose file name starts with PAB_TEST
 * (main.js checks the guard; the case checks the file name again).
 * Factory module.   deps: { ae, core }
 */
module.exports = function (deps) {
  const ae = deps.ae;
  const core = deps.core;
  const BridgeError = core.BridgeError;

  /* Public members of a host object: own and prototype chain, [name, kind], private and wrapper names left out. */
  function members(obj) {
    const out = {};
    let p = obj;
    for (let d = 0; p && d < 8; d++) {
      if (p === Object.prototype || p === Function.prototype) break;
      let names = [];
      try { names = Object.getOwnPropertyNames(p); } catch (e) { names = []; }
      for (const n of names) {
        if (n === "constructor" || n[0] === "_" || Object.prototype.hasOwnProperty.call(out, n)) continue;
        let kind = "?";
        try {
          const desc = Object.getOwnPropertyDescriptor(p, n);
          kind = desc.get ? (desc.set ? "settable" : "readonly") : (typeof desc.value === "function" ? "method" : "value:" + typeof desc.value);
        } catch (e) { kind = "threw"; }
        out[n] = kind;
      }
      try { p = Object.getPrototypeOf(p); } catch (e) { break; }
    }
    return out;
  }

  const attempt = (fn) => { try { return { ok: true, value: fn() }; } catch (e) { return { ok: false, error: core.errorMessage(e) }; } };
  const typeName = (v) => { try { return v === null ? "null" : String((v.constructor && v.constructor.name) || typeof v).replace(/^bound /, ""); } catch (e) { return "?"; } };

  function plain(v, depth) {
    depth = depth || 0;
    if (v === null || v === undefined) return v === undefined ? "__undefined__" : null;
    if (["number", "string", "boolean"].indexOf(typeof v) >= 0) return v;
    if (Array.isArray(v)) return depth > 2 ? "__array__" : v.slice(0, 40).map((x) => plain(x, depth + 1));
    return { __type: typeName(v) };
  }

  const CASES = {
    /* Public members of the instances the class walk missed: app, its fonts / preferences / settings, the project,
       the render queue, the active viewer. */
    instances() {
      const a = ae.app;
      const out = {};
      const take = (label, get) => {
        const r = attempt(get);
        out[label] = r.ok ? (r.value ? { type: typeName(r.value), members: members(r.value) } : { type: null }) : { error: r.error };
      };
      take("app", () => a);
      take("app.fonts", () => a.fonts);
      take("app.preferences", () => a.preferences);
      take("app.settings", () => a.settings);
      take("app.project", () => a.project);
      take("project.renderQueue", () => a.project.renderQueue);
      take("app.activeViewer", () => a.activeViewer);
      take("app.effects", () => a.effects);
      return out;
    },

    /* Can the value types be made, and with what arguments? */
    constructors() {
      const out = {};
      const tries = {
        MarkerValue: [[], ["PAB marker"], ["PAB marker", "chapter", "url", "frame target", "cue point", "params"]],
        KeyframeEase: [[], [0, 33.33], [10, 50]],
        Shape: [[]],
        ImportOptions: [[], ["nonexistent.png"]],
        GuideOptions: [[]],
      };
      for (const [cls, argLists] of Object.entries(tries)) {
        const C = ae[cls];
        out[cls] = argLists.map((args) => {
          const r = attempt(() => (typeof C === "function" ? new C(...args) : null));
          if (!r.ok) return { args, ok: false, error: r.error };
          return { args, ok: r.value !== null, type: typeName(r.value), members: r.value ? members(r.value) : null,
            sample: r.value ? Object.fromEntries(Object.keys(members(r.value)).filter((k) => members(r.value)[k] !== "method")
              .slice(0, 20).map((k) => [k, attempt(() => plain(r.value[k])).value])) : null };
        });
      }
      return out;
    },

    /* Every enum object: its names and values (round trip of the names a client will send). */
    enums() {
      const out = {};
      for (const k of Object.keys(ae)) {
        const v = ae[k];
        if (!v || typeof v !== "object" || k === "app") continue;
        const names = attempt(() => Object.keys(v)).value || [];
        const entries = {};
        for (const n of names) {
          const x = attempt(() => v[n]);
          entries[n] = x.ok ? plain(x.value) : "threw";
        }
        out[k] = entries;
      }
      return out;
    },

    /* Is there a dialog switch (ExtendScript had app.beginSuppressDialogs)? Names on app matching dialog / suppress /
       warn / alert, and whether the open project is saved (save() on an untitled one may open a dialog). */
    dialogs() {
      const m = members(ae.app);
      const hits = Object.keys(m).filter((n) => /dialog|suppress|warn|alert|modal|silent/i.test(n));
      const file = attempt(() => (ae.app.project && ae.app.project.file ? String(ae.app.project.file) : null));
      return { appMembers: hits.map((n) => [n, m[n]]), projectFile: file.ok ? file.value : file.error };
    },

    /* Read a text layer's Source Text, change its text and size, write it back with setValue, read it again. One
       undo group; PAB_TEST projects only. params: { compId, layerId } */
    text_roundtrip(params) {
      const p = ae.app.project;
      const file = p && p.file ? String(p.file) : "";
      if (!/(^|[\\/])PAB_TEST[^\\/]*$/i.test(file)) {
        throw new BridgeError("PRECONDITION_FAILED", "text_roundtrip writes: only in a project whose file name starts with PAB_TEST.");
      }
      const comp = p.itemByID(params.compId);
      if (!comp || typeof comp.layer !== "function") throw new BridgeError("NOT_FOUND", `No comp with id ${params.compId}.`);
      const layer = p.layerByID ? p.layerByID(params.layerId) : null;
      if (!layer) throw new BridgeError("NOT_FOUND", `No layer with id ${params.layerId} (project.layerByID).`);
      const prop = layer.property("ADBE Text Properties").property("ADBE Text Document");
      const before = prop.value;
      const view = (d) => ({ type: typeName(d), text: attempt(() => d.text).value, fontSize: attempt(() => d.fontSize).value,
        font: attempt(() => d.font).value, fillColor: attempt(() => plain(d.fillColor)).value });
      const out = { before: view(before), docMembers: members(before) };
      ae.app.beginUndoGroup("Agent: smoke text_roundtrip");
      try {
        const doc = prop.value;
        out.setText = attempt(() => { doc.text = "PAB smoke text"; return doc.text; });
        out.setSize = attempt(() => { doc.fontSize = 77; return doc.fontSize; });
        out.setValue = attempt(() => { prop.setValue(doc); return true; });
      } finally {
        ae.app.endUndoGroup();
      }
      out.after = view(prop.value);
      out.sameObject = attempt(() => prop.value === before).value;
      return out;
    },

    /* Properties and keyframes on one layer (PAB_TEST only, one undo group): how matchName paths resolve, the
       value types, keys at times, interpolation types, temporal eases (how many KeyframeEase a property takes),
       spatial tangents, expressions and their errors, valueAtTime with and without the expression, removing a key.
       params: { layerId } */
    property_roundtrip(params) {
      const p = ae.app.project;
      const file = p && p.file ? String(p.file) : "";
      if (!/(^|[\\/])PAB_TEST[^\\/]*$/i.test(file)) {
        throw new BridgeError("PRECONDITION_FAILED", "property_roundtrip writes: only in a project whose file name starts with PAB_TEST.");
      }
      const layer = p.layerByID(params.layerId);
      if (!layer) throw new BridgeError("NOT_FOUND", `No layer with id ${params.layerId}.`);
      const tr = layer.property("ADBE Transform Group");
      const pos = tr.property("ADBE Position");
      const op = tr.property("ADBE Opacity");
      const sc = tr.property("ADBE Scale");
      const info = (pr) => ({ name: attempt(() => pr.name).value, matchName: attempt(() => pr.matchName).value,
        valueType: attempt(() => pr.propertyValueType).value, value: attempt(() => plain(pr.value)).value,
        numKeys: attempt(() => pr.numKeys).value, isSpatial: attempt(() => pr.isSpatial).value,
        canVaryOverTime: attempt(() => pr.canVaryOverTime).value, canSetExpression: attempt(() => pr.canSetExpression).value,
        hasMin: attempt(() => pr.hasMin).value, minValue: attempt(() => plain(pr.minValue)).value,
        hasMax: attempt(() => pr.hasMax).value, maxValue: attempt(() => plain(pr.maxValue)).value,
        dimensionsSeparated: attempt(() => pr.dimensionsSeparated).value, unitsText: attempt(() => pr.unitsText).value });
      const keyInfo = (pr, k) => ({ time: attempt(() => pr.keyTime(k)).value, value: attempt(() => plain(pr.keyValue(k))).value,
        inType: attempt(() => pr.keyInInterpolationType(k)).value, outType: attempt(() => pr.keyOutInterpolationType(k)).value,
        inEase: attempt(() => (pr.keyInTemporalEase(k) || []).map((e) => [e.speed, e.influence])).value,
        outEase: attempt(() => (pr.keyOutTemporalEase(k) || []).map((e) => [e.speed, e.influence])).value,
        inTangent: attempt(() => plain(pr.keyInSpatialTangent(k))).value, outTangent: attempt(() => plain(pr.keyOutSpatialTangent(k))).value,
        roving: attempt(() => pr.keyRoving(k)).value, label: attempt(() => pr.keyLabel(k)).value });
      const out = { before: { position: info(pos), opacity: info(op), scale: info(sc) },
        byName: attempt(() => !!layer.property("Transform") && layer.property("Transform").property("Position").matchName).value,
        byIndex: attempt(() => tr.property(2).matchName).value,
        enums: { KeyframeInterpolationType: attempt(() => Object.assign({}, ae.KeyframeInterpolationType)).value,
          PropertyValueType: attempt(() => Object.assign({}, ae.PropertyValueType)).value } };
      const KIT = ae.KeyframeInterpolationType || {};
      ae.app.beginUndoGroup("Agent: smoke property_roundtrip");
      try {
        out.setValueOpacity = attempt(() => { op.setValue(50); return op.value; });
        out.posKey0 = attempt(() => { pos.setValueAtTime(0, [100, 200]); return pos.numKeys; });
        out.posKey1 = attempt(() => { pos.setValueAtTime(1, [500, 800]); return pos.numKeys; });
        out.addKey = attempt(() => pos.addKey(2));
        out.setValueAtKey = attempt(() => { pos.setValueAtKey(3, [900, 900]); return plain(pos.keyValue(3)); });
        out.interp = attempt(() => { pos.setInterpolationTypeAtKey(1, KIT.LINEAR, KIT.HOLD); return [pos.keyInInterpolationType(1), pos.keyOutInterpolationType(1)]; });
        out.easeSpatial1 = attempt(() => { pos.setTemporalEaseAtKey(2, [new ae.KeyframeEase(0, 75)], [new ae.KeyframeEase(0, 75)]); return true; });
        out.easeSpatial2 = attempt(() => { pos.setTemporalEaseAtKey(2, [new ae.KeyframeEase(0, 75), new ae.KeyframeEase(0, 75)]); return true; });
        out.scaleKeys = attempt(() => { sc.setValuesAtTimes([0, 1], [[100, 100, 100], [150, 150, 100]]); return sc.numKeys; });
        out.easeScale1 = attempt(() => { sc.setTemporalEaseAtKey(1, [new ae.KeyframeEase(0, 50)]); return true; });
        out.easeScale3 = attempt(() => { sc.setTemporalEaseAtKey(1, [new ae.KeyframeEase(0, 50), new ae.KeyframeEase(0, 50), new ae.KeyframeEase(0, 50)]); return true; });
        out.tangents = attempt(() => { pos.setSpatialTangentsAtKey(2, [-50, 0], [50, 0]); return [plain(pos.keyInSpatialTangent(2)), plain(pos.keyOutSpatialTangent(2))]; });
        out.roving = attempt(() => { pos.setRovingAtKey(2, true); return pos.keyRoving(2); });
        out.label = attempt(() => { pos.setLabelAtKey(2, 3); return pos.keyLabel(2); });
        out.expression = attempt(() => { op.expression = "time * 10"; return [op.expressionEnabled, op.expressionError]; });
        out.valueAtTime = attempt(() => [op.valueAtTime(2, false), op.valueAtTime(2, true)]);
        out.badExpression = attempt(() => { op.expression = "this is not js("; return [op.expressionEnabled, op.expressionError]; });
        out.clearExpression = attempt(() => { op.expression = ""; return [op.expressionEnabled, op.expressionError]; });
        out.removeKey = attempt(() => { pos.removeKey(3); return pos.numKeys; });
        out.nearestKey = attempt(() => pos.nearestKeyIndex(0.9));
        out.separate = attempt(() => { pos.dimensionsSeparated = true; return [pos.dimensionsSeparated, tr.property("ADBE Position_0") ? "has X" : "no X"]; });
        out.unseparate = attempt(() => { pos.dimensionsSeparated = false; return pos.dimensionsSeparated; });
        out.minRefused = attempt(() => { op.setValue(-10); return op.value; });
      } finally {
        ae.app.endUndoGroup();
      }
      out.after = { position: info(pos), keys: [1, 2].map((k) => keyInfo(pos, k)), scaleKey1: keyInfo(sc, 1), opacity: info(op) };
      return out;
    },

    /* Position's separate dimensions, measured on a layer with no Position keys: unkeyed, then with keys at 1 s and
     * 3 s (key times and values read on Position, X and Y after each toggle). The layer's Position is keyed
     * afterwards: use a throwaway layer. */
    dimensions_separated(params) {
      const p = ae.app.project;
      const file = p && p.file ? String(p.file) : "";
      if (!/(^|[\\/])PAB_TEST[^\\/]*$/i.test(file)) {
        throw new BridgeError("PRECONDITION_FAILED", "dimensions_separated writes: only in a project whose file name starts with PAB_TEST.");
      }
      const layer = p.layerByID(params.layerId);
      if (!layer) throw new BridgeError("NOT_FOUND", `No layer with id ${params.layerId}.`);
      const tr = layer.property("ADBE Transform Group");
      const pos = tr.property("ADBE Position");
      if (attempt(() => pos.numKeys).value) throw new BridgeError("PRECONDITION_FAILED", "The layer's Position has keys already: use a fresh layer.");
      const keys = (pr) => attempt(() => { const n = pr.numKeys; const o = []; for (let k = 1; k <= n; k++) o.push([pr.keyTime(k), plain(pr.keyValue(k))]); return o; }).value;
      const xy = () => ({ position: keys(pos), x: keys(tr.property("ADBE Position_0")), y: keys(tr.property("ADBE Position_1")),
        separated: attempt(() => pos.dimensionsSeparated).value });
      const out = {};
      ae.app.beginUndoGroup("Agent: smoke dimensions_separated");
      try {
        out.unkeyedSeparate = attempt(() => { pos.dimensionsSeparated = true; tr.property("ADBE Position_0").setValue(321); return plain(pos.value); });
        out.unkeyedJoin = attempt(() => { pos.dimensionsSeparated = false; return plain(pos.value); });
        out.keyed = attempt(() => { pos.setValueAtTime(1, [100, 200]); pos.setValueAtTime(3, [500, 600]); return keys(pos); });
        out.separate = attempt(() => { pos.dimensionsSeparated = true; return xy(); });
        out.join = attempt(() => { pos.dimensionsSeparated = false; return xy(); });
      } finally {
        ae.app.endUndoGroup();
      }
      return out;
    },
  };

  return {
    "ae.smoke": (params) => {
      const fn = CASES[params.case];
      if (!fn) throw new BridgeError("BAD_PARAMS", `Unknown smoke case "${params.case}".`);
      return { case: params.case, result: fn(params) };
    },
    cases: Object.keys(CASES),
  };
};
