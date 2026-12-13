/*
 * ops_layers: layers of a composition (ae.apply_ops layer.* ops beyond add_solid / add_text, which handlers_ae.js
 * holds; ae.query layer). LayerCollection: addNull, addShape, addCamera, addLight, addBoxText, addVerticalText,
 * addVerticalBoxText, add (a project item), precompose; Layer: duplicate, remove, moveToBeginning / moveToEnd /
 * moveBefore / moveAfter, copyToComp, splitLayer, parent / setParentWithJump, applyPreset; AVLayer: setTrackMatte,
 * removeTrackMatte, replaceSource; and layer.set over the settable properties (enums by name).
 * A new layer is read back on the object the call returned (indexes shift as layers are added).
 * Factory module: module.exports = function (deps, shared) -> { ops, queries }
 */
module.exports = function (deps, shared) {
  const core = deps.core;
  const BridgeError = core.BridgeError;
  const { project, tryRead, r6, findComp, findLayer, layerView, enumName, planSetter, items } = shared;

  /* layer.set: the settable Layer / AVLayer properties (measured surface) with the enum each takes. */
  const SETTABLE = {
    name: {}, comment: {}, enabled: {}, solo: {}, locked: {}, shy: {}, selected: {}, label: {},
    inPoint: {}, outPoint: {}, startTime: {}, stretch: {},
    adjustmentLayer: {}, environmentLayer: {}, guideLayer: {}, threeDLayer: {}, threeDPerChar: {}, collapseTransformation: {},
    motionBlur: {}, effectsActive: {}, preserveTransparency: {}, timeRemapEnabled: {}, audioEnabled: {},
    autoOrient: { enum: "AutoOrientType" }, blendingMode: { enum: "BlendingMode" }, frameBlendingType: { enum: "FrameBlendingType" },
    quality: { enum: "LayerQuality" }, samplingQuality: { enum: "LayerSamplingQuality" }, lightType: { enum: "LightType" },
    parametricMeshType: { enum: "ParametricMeshType" },
  };

  const compOf = (p, op, planned) => {
    const t = findComp(p, op, planned);
    return { t, get: (created) => (t.planned ? created.byName[t.name] : t.comp) };
  };
  const newLayerReadBack = (want) => (layer) => {
    const v = layerView(layer);
    const ok = !!layer && Object.keys(want).every((k) => v[k] === want[k]);
    return { readBack: { layer: v }, verified: ok };
  };
  const withName = (layer, name) => { if (typeof name === "string" && name) layer.name = name; return layer; };

  function adder(method, argsOf, wantOf) {
    return (p, op, planned) => {
      const c = compOf(p, op, planned);
      return {
        target: { comp: c.t.name, compId: c.t.id }, after: Object.assign({ added: method }, op.name ? { name: op.name } : {}),
        run: (created) => withName(c.get(created).layers[method](...argsOf(op, c.get(created))), op.name),
        readBack: newLayerReadBack(wantOf ? wantOf(op) : (op.name ? { name: op.name } : {})),
      };
    };
  }

  const OPS = {
    "layer.add_null": adder("addNull", (op) => (typeof op.durationSeconds === "number" ? [op.durationSeconds] : [])),
    "layer.add_shape": adder("addShape", () => []),
    "layer.add_camera": adder("addCamera", (op) => [op.name, op.centerPoint]),
    "layer.add_light": adder("addLight", (op) => [op.name, op.centerPoint]),
    "layer.add_box_text": adder("addBoxText", (op) => [op.size, op.text]),
    "layer.add_vertical_text": adder("addVerticalText", (op) => [op.text]),
    "layer.add_vertical_box_text": adder("addVerticalBoxText", (op) => [op.size, op.text]),
    "layer.add_item": (p, op, planned) => {
      const c = compOf(p, op, planned);
      const item = items(p).find((it) => it.id === op.itemId);
      if (!item) throw new BridgeError("NOT_FOUND", `no item with id ${op.itemId} (ae inspect lists them).`);
      if (typeof item.width !== "number" && typeof item.duration !== "number") throw new BridgeError("BAD_PARAMS", `item ${op.itemId} is a folder: it cannot be a layer.`);
      if (!c.t.planned && item.id === c.t.id) throw new BridgeError("BAD_PARAMS", "a comp cannot be a layer of itself.");
      return {
        target: { comp: c.t.name, compId: c.t.id, itemId: op.itemId }, after: { source: tryRead(() => item.name) },
        run: (created) => {
          const comp = c.get(created);
          return withName(typeof op.durationSeconds === "number" ? comp.layers.add(item, op.durationSeconds) : comp.layers.add(item), op.name);
        },
        readBack: (layer) => { const v = layerView(layer); return { readBack: { layer: v }, verified: v.sourceId === op.itemId }; },
      };
    },
    "layer.precompose": (p, op) => {
      const ls = op.layerIds.map((id) => findLayer(p, { layerId: id }, "layer.precompose"));
      const comp = ls[0].comp;
      if (ls.some((l) => l.comp !== comp && tryRead(() => l.comp.id) !== tryRead(() => comp.id))) {
        throw new BridgeError("BAD_PARAMS", "every layer to precompose must be in the same comp.");
      }
      if (items(p).some((it) => it.name === op.name)) throw new BridgeError("PRECONDITION_FAILED", `an item named "${op.name}" exists already.`);
      return {
        target: { compId: tryRead(() => comp.id), layerIds: op.layerIds }, after: { name: op.name, moveAllAttributes: op.moveAllAttributes !== false },
        run: () => comp.layers.precompose(ls.map((l) => l.layer.index), op.name, op.moveAllAttributes !== false),
        readBack: (newComp) => {
          const v = { id: tryRead(() => newComp.id), name: tryRead(() => newComp.name), numLayers: tryRead(() => newComp.numLayers) };
          return { readBack: { comp: v }, verified: v.name === op.name && v.numLayers === op.layerIds.length };
        },
      };
    },
    "layer.duplicate": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      return {
        target: { layerId: l.id, layer: l.name }, after: op.name ? { duplicated: true, name: op.name } : { duplicated: true },
        run: () => withName(l.layer.duplicate(), op.name),
        readBack: (dup) => { const v = layerView(dup); return { readBack: { layer: v }, verified: !!dup && v.id !== l.id && (!op.name || v.name === op.name) }; },
      };
    },
    "layer.remove": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      return {
        target: { layerId: l.id, layer: l.name }, before: layerView(l.layer), after: { removed: true },
        run: () => { l.layer.remove(); return null; },
        readBack: () => {
          let still = null;
          try { still = p.layerByID(l.id); } catch (e) { still = null; }
          return { readBack: { gone: !still }, verified: !still };
        },
      };
    },
    "layer.move": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const other = op.before !== undefined || op.after !== undefined ? findLayer(p, { layerId: op.before !== undefined ? op.before : op.after }, label) : null;
      if (other && tryRead(() => other.comp.id) !== tryRead(() => l.comp.id)) throw new BridgeError("BAD_PARAMS", `${label}: the other layer is in another comp.`);
      if (other && other.id === l.id) throw new BridgeError("BAD_PARAMS", `${label}: a layer cannot move next to itself.`);
      const where = op.to || (op.before !== undefined ? "before" : op.after !== undefined ? "after" : null);
      if (!where) throw new BridgeError("BAD_PARAMS", `${label}: give to (top / bottom), before or after.`);
      return {
        target: { layerId: l.id, layer: l.name }, before: { index: tryRead(() => l.layer.index) }, after: { to: where, other: other ? other.id : null },
        run: () => {
          if (where === "top") l.layer.moveToBeginning();
          else if (where === "bottom") l.layer.moveToEnd();
          else if (where === "before") l.layer.moveBefore(other.layer);
          else l.layer.moveAfter(other.layer);
          return l.layer;
        },
        readBack: (layer) => {
          const idx = tryRead(() => layer.index), n = tryRead(() => l.comp.numLayers), oi = other ? tryRead(() => other.layer.index) : null;
          const ok = where === "top" ? idx === 1 : where === "bottom" ? idx === n : where === "before" ? idx === oi - 1 : idx === oi + 1;
          return { readBack: { index: idx, otherIndex: oi }, verified: ok };
        },
      };
    },
    "layer.copy_to_comp": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const t = findComp(p, { compId: op.toCompId }, null);
      const before = tryRead(() => t.comp.numLayers);
      return {
        target: { layerId: l.id, toCompId: t.id }, after: { copiedInto: t.name },
        run: () => { l.layer.copyToComp(t.comp); return t.comp; },
        readBack: (comp) => {
          const n = tryRead(() => comp.numLayers), top = n ? layerView(comp.layer(1)) : null;
          return { readBack: { numLayers: n, top }, verified: n === before + 1 && !!top && top.name === l.name };
        },
      };
    },
    "layer.split": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const inP = tryRead(() => l.layer.inPoint), outP = tryRead(() => l.layer.outPoint);
      if (!(op.atSeconds > inP && op.atSeconds < outP)) throw new BridgeError("BAD_PARAMS", `${label}: ${op.atSeconds} s is not inside the layer (${r6(inP)}-${r6(outP)} s).`);
      return {
        target: { layerId: l.id, layer: l.name }, before: { inPoint: r6(inP), outPoint: r6(outP) }, after: { splitAt: op.atSeconds },
        run: () => l.layer.splitLayer(op.atSeconds),
        readBack: (second) => {
          const a = layerView(l.layer), b = layerView(second);
          const ok = !!second && Math.abs((a.outPoint || 0) - op.atSeconds) < 1e-3 && Math.abs((b.inPoint || 0) - op.atSeconds) < 1e-3;
          return { readBack: { first: a, second: b }, verified: ok };
        },
      };
    },
    "layer.set_parent": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const par = op.parentId === 0 ? null : findLayer(p, { layerId: op.parentId }, label);
      if (par && tryRead(() => par.comp.id) !== tryRead(() => l.comp.id)) throw new BridgeError("BAD_PARAMS", `${label}: the parent is in another comp.`);
      if (par && par.id === l.id) throw new BridgeError("BAD_PARAMS", `${label}: a layer cannot be its own parent.`);
      return {
        target: { layerId: l.id, layer: l.name }, before: { parent: tryRead(() => l.layer.parent && l.layer.parent.id) },
        after: { parentId: op.parentId, jump: op.jump === true },
        run: () => {
          if (op.jump === true) l.layer.setParentWithJump(par ? par.layer : null);
          else l.layer.parent = par ? par.layer : null;
          return l.layer;
        },
        readBack: (layer) => {
          const pid = tryRead(() => (layer.parent ? layer.parent.id : null));
          return { readBack: { parentId: pid }, verified: op.parentId === 0 ? pid === null : pid === op.parentId };
        },
      };
    },
    "layer.set_track_matte": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      if (typeof l.layer.setTrackMatte !== "function") throw new BridgeError("BAD_PARAMS", `${label}: this layer kind has no track matte.`);
      const m = op.matteId === 0 ? null : findLayer(p, { layerId: op.matteId }, label);
      if (m && m.id === l.id) throw new BridgeError("BAD_PARAMS", `${label}: a layer cannot be its own matte.`);
      const type = op.matteId === 0 ? null : shared.enumValue("TrackMatteType", op.type || "ALPHA", label);
      return {
        target: { layerId: l.id, layer: l.name }, before: { trackMatteType: enumName("TrackMatteType", tryRead(() => l.layer.trackMatteType)) },
        after: op.matteId === 0 ? { matte: null } : { matteId: op.matteId, type: op.type || "ALPHA" },
        run: () => { if (m) l.layer.setTrackMatte(m.layer, type); else l.layer.removeTrackMatte(); return l.layer; },
        readBack: (layer) => {
          // 27.1 b71: removeTrackMatte clears hasTrackMatte and the matte layer but trackMatteType keeps the last mode;
          // the matte layer stays switched off (After Effects hides a matte, as in its UI)
          const t = enumName("TrackMatteType", tryRead(() => layer.trackMatteType));
          const has = tryRead(() => layer.hasTrackMatte);
          const mid = tryRead(() => (layer.trackMatteLayer ? layer.trackMatteLayer.id : null));
          const ok = op.matteId === 0 ? has === false && mid === null : has !== false && t === (op.type || "ALPHA") && (mid === null || mid === op.matteId);
          return { readBack: { hasTrackMatte: has, trackMatteType: t, matteId: mid }, verified: ok };
        },
      };
    },
    "layer.replace_source": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      if (typeof l.layer.replaceSource !== "function") throw new BridgeError("BAD_PARAMS", `${label}: this layer kind has no source.`);
      const item = items(p).find((it) => it.id === op.itemId);
      if (!item) throw new BridgeError("NOT_FOUND", `${label}: no item with id ${op.itemId}.`);
      return {
        target: { layerId: l.id, layer: l.name }, before: { sourceId: tryRead(() => l.layer.source && l.layer.source.id) },
        after: { sourceId: op.itemId, fixExpressions: op.fixExpressions !== false },
        run: () => { l.layer.replaceSource(item, op.fixExpressions !== false); return l.layer; },
        readBack: (layer) => { const sid = tryRead(() => layer.source && layer.source.id); return { readBack: { sourceId: sid }, verified: sid === op.itemId }; },
      };
    },
    "layer.apply_preset": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      core.requireText(op, ["path"]);
      return {
        target: { layerId: l.id, layer: l.name }, after: { preset: op.path },
        run: () => { l.layer.applyPreset(core.nativePath ? core.nativePath(op.path) : op.path); return l.layer; },
        readBack: (layer) => ({ readBack: { layer: layerView(layer) }, verified: true }),
      };
    },
    "layer.set": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const s = planSetter(l.layer, op.props, SETTABLE, label);
      return {
        target: { layerId: l.id, layer: l.name }, before: s.before, after: s.after,
        run: () => { s.apply(); return l.layer; },
        readBack: () => s.readBack(),
      };
    },
  };

  const QUERIES = {
    // where a layer is at a time: its source rectangle (sourceRectAtTime, with or without extents such as strokes),
    // whether it is active then, and the switches After Effects allows on it
    layer_geometry: (params) => {
      const p = project();
      const l = findLayer(p, params, "layer_geometry");
      const t = typeof params.atSeconds === "number" ? params.atSeconds : tryRead(() => l.comp.time) || 0;
      const rect = (ext) => { try { const r = l.layer.sourceRectAtTime(t, ext); return { left: r6(r.left), top: r6(r.top), width: r6(r.width), height: r6(r.height) }; } catch (e) { return null; } };
      return { layerId: l.id, atSeconds: r6(t), activeAtTime: tryRead(() => l.layer.activeAtTime(t)), sourceRect: rect(false), sourceRectWithExtents: rect(true),
        audioActive: tryRead(() => l.layer.audioActive), isNameFromSource: tryRead(() => l.layer.isNameFromSource),
        canSetTimeRemapEnabled: tryRead(() => l.layer.canSetTimeRemapEnabled), canSetCollapseTransformation: tryRead(() => l.layer.canSetCollapseTransformation),
        audioActiveAtTime: tryRead(() => l.layer.audioActiveAtTime(t)),
        // a point given in comp coordinates, in the layer's source coordinates, and back
        point: Array.isArray(params.point) ? (() => {
          const s = (() => { try { return Array.from(l.layer.compPointToSource(params.point)).map(r6); } catch (e) { return null; } })();
          const back = s ? (() => { try { return Array.from(l.layer.sourcePointToComp(s)).map(r6); } catch (e) { return null; } })() : null;
          return { comp: params.point, source: s, backToComp: back };
        })() : null };
    },
    layer: (params) => {
      const p = project();
      const l = findLayer(p, params, "layer");
      const v = layerView(l.layer);
      for (const [n, t] of Object.entries(SETTABLE)) {
        const x = tryRead(() => l.layer[n]);
        v[n] = t.enum ? enumName(t.enum, x) : (typeof x === "number" ? r6(x) : x);
      }
      Object.assign(v, { hasVideo: tryRead(() => l.layer.hasVideo), hasAudio: tryRead(() => l.layer.hasAudio), nullLayer: tryRead(() => l.layer.nullLayer),
        isNameSet: tryRead(() => l.layer.isNameSet), time: r6(tryRead(() => l.layer.time)), width: tryRead(() => l.layer.width), height: tryRead(() => l.layer.height),
        trackMatteType: enumName("TrackMatteType", tryRead(() => l.layer.trackMatteType)), isTrackMatte: tryRead(() => l.layer.isTrackMatte),
        hasTrackMatte: tryRead(() => l.layer.hasTrackMatte) });
      return v;
    },
  };

  return { ops: OPS, queries: QUERIES };
};
