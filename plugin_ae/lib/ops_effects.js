/*
 * ops_effects: adding to and removing from property groups (effects, masks, shape groups, text animators), masks and
 * shape paths (ae.apply_ops property.add / remove / duplicate / move_to, mask.add / mask.set, shape.set_path;
 * ae.query effects / masks). A group child is added by matchName (PropertyGroup#addProperty, checked first with
 * canAddProperty); a mask or shape path takes a Shape (new Shape(): vertices, inTangents, outTangents, closed,
 * measured constructible on 27.1 build 71).
 * Factory module: module.exports = function (deps, shared) -> { ops, queries }
 */
module.exports = function (deps, shared) {
  const ae = deps.ae;
  const core = deps.core;
  const BridgeError = core.BridgeError;
  const { app, project, tryRead, r6, findLayer, enumName, planSetter, readProps } = shared;

  const BYTE = () => 1 / 255 + 1e-6;
  const MASK_SET = { name: {}, color: { tol: BYTE }, inverted: {}, locked: {}, rotoBezier: {}, selected: {},
    maskMode: { enum: "MaskMode" }, maskMotionBlur: { enum: "MaskMotionBlur" }, maskFeatherFalloff: { enum: "MaskFeatherFalloff" } };

  function walkTo(layer, path, label) {
    let cur = layer;
    const walked = [];
    for (const step of path || []) {
      let next = null;
      try { next = cur.property(step); } catch (e) { next = null; }
      if (!next) throw new BridgeError("NOT_FOUND", `${label}: no property ${JSON.stringify(step)} under ${walked.length ? walked.join(" > ") : "the layer"}.`);
      walked.push(tryRead(() => next.matchName) || String(step));
      cur = next;
    }
    return { prop: cur, path: walked };
  }
  const isGroup = (p) => !!p && typeof p.addProperty === "function";
  const childView = (c) => ({ name: tryRead(() => c.name), matchName: tryRead(() => c.matchName), index: tryRead(() => c.propertyIndex) });

  function shapeOf(op, label) {
    const n = op.vertices.length;
    const pair = (a) => Array.isArray(a) && a.length === 2 && a.every((x) => typeof x === "number" && isFinite(x));
    if (!op.vertices.every(pair)) throw new BridgeError("BAD_PARAMS", `${label}: every vertex is [x, y].`);
    for (const k of ["inTangents", "outTangents"]) {
      if (op[k] !== undefined && (op[k].length !== n || !op[k].every(pair))) throw new BridgeError("BAD_PARAMS", `${label}: ${k} needs ${n} [x, y] pairs (one per vertex).`);
    }
    return () => {
      const s = new ae.Shape();
      s.vertices = op.vertices;
      if (op.inTangents) s.inTangents = op.inTangents;
      if (op.outTangents) s.outTangents = op.outTangents;
      s.closed = op.closed !== false;
      return s;
    };
  }
  const shapeView = (s) => {
    const arr = (a) => { try { return Array.from(a || []).map((v) => Array.from(v).map(r6)); } catch (e) { return null; } };
    return s ? { vertices: arr(s.vertices), inTangents: arr(s.inTangents), outTangents: arr(s.outTangents), closed: tryRead(() => s.closed) } : null;
  };
  const sameShape = (got, op) => !!got && Array.isArray(got.vertices) && got.vertices.length === op.vertices.length
    && got.vertices.every((v, i) => Math.abs(v[0] - op.vertices[i][0]) < 1e-2 && Math.abs(v[1] - op.vertices[i][1]) < 1e-2)
    && got.closed === (op.closed !== false);

  function maskByRef(layer, ref, label) {
    const parade = layer.property("ADBE Mask Parade");
    if (!parade) throw new BridgeError("BAD_PARAMS", `${label}: this layer has no masks.`);
    let m = null;
    try { m = parade.property(ref); } catch (e) { m = null; }
    if (!m) throw new BridgeError("NOT_FOUND", `${label}: no mask ${JSON.stringify(ref)} (ae query masks lists them).`);
    return m;
  }

  const OPS = {
    "property.add": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const g = walkTo(l.layer, op.group, label);
      if (!isGroup(g.prop)) throw new BridgeError("BAD_PARAMS", `${label}: ${g.path.join(" > ") || "the layer"} takes no children.`);
      if (tryRead(() => g.prop.canAddProperty(op.matchName)) === false) {
        throw new BridgeError("BAD_PARAMS", `${label}: ${op.matchName} cannot be added to ${g.path.join(" > ") || "the layer"} (canAddProperty false; ae query effects lists effects).`);
      }
      return {
        target: { layerId: l.id, layer: l.name, group: g.path }, after: { matchName: op.matchName, name: op.name || null },
        run: () => { const c = g.prop.addProperty(op.matchName); if (op.name) c.name = op.name; return c; },
        // a Dropdown Menu Control becomes a pseudo effect with a generated matchName ("Pseudo/@@..."; measured 27.1 b71)
        readBack: (c) => {
          const v = childView(c);
          const same = v.matchName === op.matchName || (op.matchName === "ADBE Dropdown Control" && /^Pseudo\//.test(String(v.matchName)));
          return { readBack: v, verified: same && (!op.name || v.name === op.name) };
        },
      };
    },
    "property.remove": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const t = walkTo(l.layer, op.property, label);
      let parent = null;
      try { parent = t.prop.parentProperty; } catch (e) { parent = null; }
      const before = parent ? tryRead(() => parent.numProperties) : null;
      return {
        target: { layerId: l.id, layer: l.name, property: t.path }, before: Object.assign(childView(t.prop), { siblings: before }), after: { removed: true },
        // counted right before and after this op, so later ops in the request do not change the check
        run: () => { const n0 = parent ? tryRead(() => parent.numProperties) : null; t.prop.remove(); return { n0, n1: parent ? tryRead(() => parent.numProperties) : null }; },
        readBack: (c) => ({ readBack: { siblings: c.n1 }, verified: typeof c.n1 === "number" && c.n1 === c.n0 - 1 }),
      };
    },
    "property.duplicate": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const t = walkTo(l.layer, op.property, label);
      const matchName = tryRead(() => t.prop.matchName);  // 27.1 b71: the original's object is invalid after duplicate
      return {
        target: { layerId: l.id, layer: l.name, property: t.path }, after: { duplicated: true },
        run: () => t.prop.duplicate(),
        readBack: (c) => { const v = childView(c); return { readBack: v, verified: !!c && v.matchName === matchName }; },
      };
    },
    "property.move_to": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const t = walkTo(l.layer, op.property, label);
      const n = tryRead(() => t.prop.parentProperty.numProperties);
      if (typeof n === "number" && (op.index < 1 || op.index > n)) throw new BridgeError("BAD_PARAMS", `${label}: index ${op.index} is outside 1-${n}.`);
      // 27.1 b71: the moved property's object is invalid afterwards: read the parent's child at the new index instead
      let parent = null;
      try { parent = t.prop.parentProperty; } catch (e) { parent = null; }
      const was = childView(t.prop);
      return {
        target: { layerId: l.id, layer: l.name, property: t.path }, before: { index: was.index }, after: { index: op.index },
        run: () => { t.prop.moveTo(op.index); return parent; },
        readBack: (par) => {
          let at = null;
          try { at = par ? par.property(op.index) : null; } catch (e) { at = null; }
          const v = at ? childView(at) : null;
          return { readBack: { atIndex: v }, verified: !!v && v.name === was.name && v.matchName === was.matchName };
        },
      };
    },
    "mask.add": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const make = shapeOf(op, label);
      const parade = l.layer.property("ADBE Mask Parade");
      if (!parade) throw new BridgeError("BAD_PARAMS", `${label}: this layer takes no masks.`);
      const props = {};
      if (op.mode) props.maskMode = op.mode;
      if (op.name) props.name = op.name;
      if (op.inverted !== undefined) props.inverted = op.inverted;
      return {
        target: { layerId: l.id, layer: l.name }, after: Object.assign({ vertices: op.vertices.length, closed: op.closed !== false }, props),
        run: () => {
          const m = parade.addProperty("ADBE Mask Atom");
          m.property("ADBE Mask Shape").setValue(make());
          if (Object.keys(props).length) planSetter(m, props, MASK_SET, label).apply();
          return m;
        },
        readBack: (m) => {
          let raw = null;
          try { raw = m.property("ADBE Mask Shape").value; } catch (e) { raw = null; }
          const shape = shapeView(raw);
          const rb = Object.assign({ index: tryRead(() => m.propertyIndex), shape }, readProps(m, MASK_SET, Object.keys(props)));
          return { readBack: rb, verified: sameShape(shape, op) && Object.keys(props).every((k) => rb[k] === props[k]) };
        },
      };
    },
    "mask.set": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const m = maskByRef(l.layer, op.mask, label);
      const s = planSetter(m, op.props, MASK_SET, label);
      return { target: { layerId: l.id, layer: l.name, mask: op.mask }, before: s.before, after: s.after,
        run: () => { s.apply(); return m; }, readBack: () => s.readBack() };
    },
    "shape.set_path": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const t = walkTo(l.layer, op.property, label);
      const vt = enumName("PropertyValueType", tryRead(() => t.prop.propertyValueType));
      if (vt !== "SHAPE") throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} is not a path (its value type is ${vt}).`);
      if ((tryRead(() => t.prop.numKeys) || 0) > 0 && typeof op.atSeconds !== "number") {
        throw new BridgeError("KEYFRAMED", `${label}: the path has keys: give atSeconds.`);
      }
      const make = shapeOf(op, label);
      return {
        target: { layerId: l.id, layer: l.name, property: t.path }, after: { vertices: op.vertices.length, closed: op.closed !== false, atSeconds: typeof op.atSeconds === "number" ? op.atSeconds : null },
        run: () => { if (typeof op.atSeconds === "number") t.prop.setValueAtTime(op.atSeconds, make()); else t.prop.setValue(make()); return t.prop; },
        readBack: (prop) => {
          const s = shapeView((() => { try { return typeof op.atSeconds === "number" ? prop.valueAtTime(op.atSeconds, true) : prop.value; } catch (e) { return null; } })());
          return { readBack: { shape: s }, verified: sameShape(s, op) };
        },
      };
    },
  };

  const QUERIES = {
    effects: (params) => {
      let list = [];
      try { list = Array.from(app().effects || []); } catch (e) { list = []; }
      const want = typeof params.contains === "string" ? params.contains.toLowerCase() : null;
      const rows = list.map((e) => ({ displayName: tryRead(() => e.displayName), matchName: tryRead(() => e.matchName),
        category: tryRead(() => e.category), version: tryRead(() => e.version) }))
        .filter((e) => !want || String(e.displayName).toLowerCase().indexOf(want) >= 0 || String(e.matchName).toLowerCase().indexOf(want) >= 0
          || String(e.category).toLowerCase().indexOf(want) >= 0);
      const max = Number.isInteger(params.max) ? params.max : 500;
      return { count: rows.length, truncated: rows.length > max, entries: rows.slice(0, max) };
    },
    masks: (params) => {
      const p = project();
      const l = findLayer(p, params, "masks");
      const parade = l.layer.property("ADBE Mask Parade");
      const n = parade ? tryRead(() => parade.numProperties) || 0 : 0;
      const out = [];
      for (let i = 1; i <= n; i++) {
        const m = parade.property(i);
        out.push(Object.assign({ index: i }, readProps(m, MASK_SET),
          { shape: shapeView((() => { try { return m.property("ADBE Mask Shape").value; } catch (e) { return null; } })()) }));
      }
      return { layerId: l.id, count: out.length, entries: out };
    },
  };

  return { ops: OPS, queries: QUERIES };
};
