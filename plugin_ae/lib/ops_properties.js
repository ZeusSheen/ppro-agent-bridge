/*
 * ops_properties: properties and keyframes of a layer (ae.apply_ops ops, ae.query reads). Measured on After Effects
 * (Beta) 27.1 build 71 (ae.smoke property_roundtrip, reports/AE_SMOKE_WRITES_27.1x71.json):
 *   - a property is reached from its layer by a path of matchNames, display names or 1-based indexes;
 *   - Position is ThreeD_SPATIAL even on a 2D layer ([x, y, 0]); a spatial tangent has as many numbers as the value;
 *   - a temporal ease takes ONE KeyframeEase per side on a spatial property, one per dimension otherwise;
 *   - KeyframeInterpolationType: LINEAR / BEZIER / HOLD (names sent, numbers looked up at run time);
 *   - setValue outside hasMin/minValue..hasMax/maxValue throws: checked in the plan instead;
 *   - a bad expression throws an internal error (no expressionError): reported as such;
 *   - dimensionsSeparated keeps key times and values (12 Dec, ae.smoke dimensions_separated: keys at 1 s / 3 s on
 *     Position, then on X / Y, then back); the 11 Dec "key moved to 3.26e-05 s" came after a key was made roving,
 *     and After Effects retimes roving keys: property.separate_dimensions refuses roving keys and checks the times;
 *   - new KeyframeEase(speed, influence) stores influence x 100 (33.33 -> 3333, then clamped to 100): makeEase
 *     checks what it built and sets influence again (or scales it) until it reads back as given;
 *   - a property's name can be set only inside an INDEXED_GROUP (effects, masks; "parent is not INDEXED_GROUP").
 * Keys are addressed by TIME (half a frame of the comp), never by index (indexes shift as keys are added).
 * Factory module: module.exports = function (deps, shared) -> { ops, queries }
 */
module.exports = function (deps, shared) {
  const ae = deps.ae;
  const core = deps.core;
  const BridgeError = core.BridgeError;
  const { project, tryRead, r6, findLayer, layerView } = shared;

  const VALUE_TYPES = ["NO_VALUE", "ThreeD_SPATIAL", "ThreeD", "TwoD_SPATIAL", "TwoD", "OneD", "COLOR", "CUSTOM_VALUE",
    "MARKER", "LAYER_INDEX", "MASK_INDEX", "SHAPE", "TEXT_DOCUMENT"];
  const DIMS = { OneD: 1, TwoD: 2, TwoD_SPATIAL: 2, ThreeD: 3, ThreeD_SPATIAL: 3, COLOR: 4 };
  const INTERP = ["LINEAR", "BEZIER", "HOLD"];

  function enumName(enumObj, value) {
    if (!enumObj) return null;
    for (const k of Object.keys(enumObj)) if (enumObj[k] === value) return k;
    return null;
  }
  const valueTypeOf = (prop) => enumName(ae.PropertyValueType, tryRead(() => prop.propertyValueType)) || "UNKNOWN";
  const interpValue = (name) => {
    const v = ae.KeyframeInterpolationType && ae.KeyframeInterpolationType[name];
    if (typeof v !== "number") throw new BridgeError("UNSUPPORTED", `KeyframeInterpolationType.${name} is not available on this build.`);
    return v;
  };
  const isProperty = (p) => !!p && typeof p.setValue === "function";

  /* The property at `path` under the layer: each step a matchName, a display name or a 1-based index. */
  function findProperty(layer, path, label) {
    if (!Array.isArray(path) || !path.length) throw new BridgeError("BAD_PARAMS", `${label}: property needs a path of at least one step.`);
    let cur = layer;
    const walked = [];
    for (const step of path) {
      let next = null;
      try { next = cur.property(step); } catch (e) { next = null; }
      if (!next) {
        throw new BridgeError("NOT_FOUND", `${label}: no property ${JSON.stringify(step)} under ${walked.length ? walked.join(" > ") : "the layer"} ` +
          "(ae query properties lists them).");
      }
      walked.push(tryRead(() => next.matchName) || String(step));
      cur = next;
    }
    return { prop: cur, path: walked };
  }

  function propertyTarget(p, op, label, needLeaf) {
    const l = findLayer(p, op, label);
    const t = findProperty(l.layer, op.property, label);
    if (needLeaf && !isProperty(t.prop)) throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} is a group, not a property.`);
    return Object.assign(t, { layer: l.layer, layerId: l.id, layerName: l.name, comp: l.comp });
  }

  /* A value for this property, checked: dimensions by its value type, then its min / max. */
  function checkValue(t, value, label) {
    const type = valueTypeOf(t.prop);
    const dims = DIMS[type];
    if (!dims) throw new BridgeError("UNSUPPORTED", `${label}: ${t.path.join(" > ")} holds a ${type} value; set it with the op made for it.`);
    const arr = dims === 1 ? null : value;
    if (dims === 1 && (typeof value !== "number" || !isFinite(value))) throw new BridgeError("BAD_PARAMS", `${label}: a ${type} property takes one number.`);
    if (dims > 1) {
      const ok = Array.isArray(arr) && arr.every((x) => typeof x === "number" && isFinite(x))
        && (arr.length === dims || (type === "ThreeD_SPATIAL" && arr.length === 2) || (type === "COLOR" && arr.length === 3));
      if (!ok) throw new BridgeError("BAD_PARAMS", `${label}: a ${type} property takes ${dims} numbers${type === "ThreeD_SPATIAL" ? " (or 2: x, y)" : ""}.`);
    }
    const hasMin = tryRead(() => t.prop.hasMin), hasMax = tryRead(() => t.prop.hasMax);
    const min = tryRead(() => t.prop.minValue), max = tryRead(() => t.prop.maxValue);
    const nums = dims === 1 ? [value] : value;
    if (hasMin && typeof min === "number" && nums.some((x) => x < min)) throw new BridgeError("BAD_PARAMS", `${label}: below ${min}, the property's minimum.`);
    if (hasMax && typeof max === "number" && nums.some((x) => x > max)) throw new BridgeError("BAD_PARAMS", `${label}: above ${max}, the property's maximum.`);
    return { type, dims };
  }

  const frameOf = (comp) => (comp && typeof comp.frameDuration === "number" && comp.frameDuration > 0 ? comp.frameDuration : 1 / 30);
  const near = (a, b, tol) => typeof a === "number" && typeof b === "number" && Math.abs(a - b) <= tol;
  const sameValue = (a, b) => (Array.isArray(b) ? Array.isArray(a) && b.every((x, i) => near(a[i], x, 1e-3)) : near(a, b, 1e-3));

  /* The 1-based index of the key at `seconds` (half a frame either way), or 0. */
  function keyAt(prop, seconds, comp) {
    const n = tryRead(() => prop.numKeys) || 0;
    const tol = frameOf(comp) / 2;
    for (let k = 1; k <= n; k++) if (near(tryRead(() => prop.keyTime(k)), seconds, tol)) return k;
    return 0;
  }

  const plainValue = (v) => (Array.isArray(v) || (v && typeof v.length === "number" && typeof v !== "string")
    ? Array.from(v).map((x) => r6(x)) : (typeof v === "number" ? r6(v) : (["string", "boolean"].indexOf(typeof v) >= 0 ? v : null)));

  function keyView(prop, k) {
    const ease = (get) => { try { return (get() || []).map((e) => ({ speed: r6(e.speed), influence: r6(e.influence) })); } catch (e) { return null; } };
    return {
      time: r6(tryRead(() => prop.keyTime(k))), value: (() => { try { return plainValue(prop.keyValue(k)); } catch (e) { return null; } })(),
      inType: enumName(ae.KeyframeInterpolationType, tryRead(() => prop.keyInInterpolationType(k))),
      outType: enumName(ae.KeyframeInterpolationType, tryRead(() => prop.keyOutInterpolationType(k))),
      inEase: ease(() => prop.keyInTemporalEase(k)), outEase: ease(() => prop.keyOutTemporalEase(k)),
      inTangent: (() => { try { return plainValue(prop.keyInSpatialTangent(k)); } catch (e) { return null; } })(),
      outTangent: (() => { try { return plainValue(prop.keyOutSpatialTangent(k)); } catch (e) { return null; } })(),
      roving: tryRead(() => prop.keyRoving(k)), label: tryRead(() => prop.keyLabel(k)), selected: tryRead(() => prop.keySelected(k)),
      temporalContinuous: tryRead(() => prop.keyTemporalContinuous(k)), temporalAutoBezier: tryRead(() => prop.keyTemporalAutoBezier(k)),
      spatialContinuous: tryRead(() => prop.keySpatialContinuous(k)), spatialAutoBezier: tryRead(() => prop.keySpatialAutoBezier(k)),
    };
  }

  function propertyView(prop) {
    const leaf = isProperty(prop);
    const v = { name: tryRead(() => prop.name), matchName: tryRead(() => prop.matchName), index: tryRead(() => prop.propertyIndex),
      depth: tryRead(() => prop.propertyDepth), group: !leaf, enabled: tryRead(() => prop.enabled),
      isEffect: tryRead(() => prop.isEffect), isMask: tryRead(() => prop.isMask), isModified: tryRead(() => prop.isModified),
      elided: tryRead(() => prop.elided), isMissing: tryRead(() => prop.isMissing), isPseudoEffect: tryRead(() => prop.isPseudoEffect),
      gpu: tryRead(() => prop.pluginGPUCompatibility) };
    if (leaf) {
      Object.assign(v, { valueType: valueTypeOf(prop), value: (() => { try { return DIMS[valueTypeOf(prop)] ? plainValue(prop.value) : null; } catch (e) { return null; } })(),
        numKeys: tryRead(() => prop.numKeys), expression: tryRead(() => prop.expression), expressionEnabled: tryRead(() => prop.expressionEnabled),
        canVaryOverTime: tryRead(() => prop.canVaryOverTime), isSpatial: tryRead(() => prop.isSpatial),
        hasMin: tryRead(() => prop.hasMin), minValue: tryRead(() => prop.minValue), hasMax: tryRead(() => prop.hasMax),
        maxValue: tryRead(() => prop.maxValue), unitsText: tryRead(() => prop.unitsText), valueText: tryRead(() => prop.valueText),
        isTimeVarying: tryRead(() => prop.isTimeVarying), isDropdownEffect: tryRead(() => prop.isDropdownEffect),
        menuItems: (() => { try { const a = prop.propertyParameters; return a ? Array.from(a).map(String) : null; } catch (e) { return null; } })(),
        separationLeader: tryRead(() => prop.isSeparationLeader), separationFollower: tryRead(() => prop.isSeparationFollower),
        separationDimension: tryRead(() => prop.separationDimension),
        selectedKeys: (() => { try { return Array.from(prop.selectedKeys || []); } catch (e) { return null; } })() });
    } else {
      v.numProperties = tryRead(() => prop.numProperties);
    }
    return v;
  }

  const ref = (t) => ({ layerId: t.layerId, layer: t.layerName, property: t.path });

  /* A KeyframeEase that reads back as asked (see the header: the constructor stores influence x 100 on 27.1 b71). */
  function makeEase(e) {
    let k = new ae.KeyframeEase(e.speed, e.influence);
    if (near(k.influence, e.influence, 1e-6)) return k;
    try { k.influence = e.influence; } catch (x) { /* fall through */ }
    if (near(k.influence, e.influence, 1e-6)) return k;
    k = new ae.KeyframeEase(e.speed, e.influence / 100);
    return k;
  }

  /* The eases a key takes: one per side on a spatial property, one per dimension otherwise. */
  function easeList(t, list, label) {
    const want = tryRead(() => t.prop.isSpatial) ? 1 : (DIMS[valueTypeOf(t.prop)] || 1);
    if (!Array.isArray(list) || list.length !== want) {
      throw new BridgeError("BAD_PARAMS", `${label}: this property takes ${want} ease${want === 1 ? "" : "s"} per side (${tryRead(() => t.prop.isSpatial) ? "spatial: one" : "one per dimension"}).`);
    }
    return () => list.map(makeEase);
  }

  const OPS = {
    "property.set_value": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      if ((tryRead(() => t.prop.numKeys) || 0) > 0) {
        throw new BridgeError("KEYFRAMED", `${label}: ${t.path.join(" > ")} has keyframes: use property.set_value_at_time or property.set_key.`);
      }
      checkValue(t, op.value, label);
      return {
        target: ref(t), after: { value: op.value },
        run: () => { t.prop.setValue(op.value); return t.prop; },
        readBack: (prop) => { const v = plainValue(prop.value); return { readBack: { value: v }, verified: sameValue(v, op.value) }; },
      };
    },
    "property.set_value_at_time": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      if (tryRead(() => t.prop.canVaryOverTime) === false) throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} cannot vary over time.`);
      checkValue(t, op.value, label);
      return {
        target: ref(t), after: { atSeconds: op.atSeconds, value: op.value },
        run: () => { t.prop.setValueAtTime(op.atSeconds, op.value); return t.prop; },
        readBack: (prop) => {
          const k = keyAt(prop, op.atSeconds, t.comp);
          const kv = k ? keyView(prop, k) : null;
          return { readBack: { key: kv }, verified: !!kv && sameValue(kv.value, op.value) };
        },
      };
    },
    "property.set_values_at_times": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      if (op.times.length !== op.values.length) throw new BridgeError("BAD_PARAMS", `${label}: times and values must have the same length.`);
      op.values.forEach((v, i) => checkValue(t, v, `${label} values[${i}]`));
      return {
        target: ref(t), after: { times: op.times, values: op.values },
        run: () => { t.prop.setValuesAtTimes(op.times, op.values); return t.prop; },
        readBack: (prop) => {
          const keys = op.times.map((s) => { const k = keyAt(prop, s, t.comp); return k ? keyView(prop, k) : null; });
          return { readBack: { keys }, verified: keys.every((kv, i) => !!kv && sameValue(kv.value, op.values[i])) };
        },
      };
    },
    "property.add_key": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      if (tryRead(() => t.prop.canVaryOverTime) === false) throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} cannot vary over time.`);
      return {
        target: ref(t), after: { atSeconds: op.atSeconds },
        run: () => { t.prop.addKey(op.atSeconds); return t.prop; },
        readBack: (prop) => { const k = keyAt(prop, op.atSeconds, t.comp); return { readBack: { key: k ? keyView(prop, k) : null }, verified: k > 0 }; },
      };
    },
    "property.remove_key": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      const k = keyAt(t.prop, op.atSeconds, t.comp);
      if (!k) throw new BridgeError("NOT_FOUND", `${label}: no key at ${op.atSeconds} s (half a frame) on ${t.path.join(" > ")}.`);
      const before = tryRead(() => t.prop.numKeys);
      return {
        target: ref(t), before: { numKeys: before, key: keyView(t.prop, k) }, after: { removed: op.atSeconds },
        run: () => { t.prop.removeKey(keyAt(t.prop, op.atSeconds, t.comp)); return t.prop; },
        readBack: (prop) => ({ readBack: { numKeys: tryRead(() => prop.numKeys) }, verified: keyAt(prop, op.atSeconds, t.comp) === 0 }),
      };
    },
    "property.set_key": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      const k0 = keyAt(t.prop, op.atSeconds, t.comp);
      if (!k0) throw new BridgeError("NOT_FOUND", `${label}: no key at ${op.atSeconds} s (half a frame) on ${t.path.join(" > ")}: add it first.`);
      if (op.value !== undefined) checkValue(t, op.value, label);
      const steps = [];
      const want = {};
      if (op.value !== undefined) { steps.push((k) => t.prop.setValueAtKey(k, op.value)); want.value = op.value; }
      if (op.inType !== undefined || op.outType !== undefined) {
        const cur = keyView(t.prop, k0);
        const inT = op.inType || cur.inType, outT = op.outType || cur.outType;
        if (!t.prop.isInterpolationTypeValid || !INTERP.includes(inT) || !INTERP.includes(outT)) {
          throw new BridgeError("BAD_PARAMS", `${label}: interpolation types are ${INTERP.join(", ")}.`);
        }
        for (const ty of [inT, outT]) {
          if (tryRead(() => t.prop.isInterpolationTypeValid(interpValue(ty))) === false) {
            throw new BridgeError("BAD_PARAMS", `${label}: ${ty} is not valid on ${t.path.join(" > ")}.`);
          }
        }
        steps.push((k) => t.prop.setInterpolationTypeAtKey(k, interpValue(inT), interpValue(outT)));
        want.inType = inT; want.outType = outT;
      }
      if (op.inEase !== undefined || op.outEase !== undefined) {
        const inE = easeList(t, op.inEase || op.outEase, label), outE = easeList(t, op.outEase || op.inEase, label);
        steps.push((k) => t.prop.setTemporalEaseAtKey(k, inE(), outE()));
        want.inEase = op.inEase || op.outEase; want.outEase = op.outEase || op.inEase;
      }
      if (op.inTangent !== undefined || op.outTangent !== undefined) {
        if (!tryRead(() => t.prop.isSpatial)) throw new BridgeError("BAD_PARAMS", `${label}: spatial tangents need a spatial property (Position, Anchor Point, ...).`);
        const dims = DIMS[valueTypeOf(t.prop)] || 3;
        for (const tg of [op.inTangent, op.outTangent].filter((x) => x !== undefined)) {
          if (!Array.isArray(tg) || tg.length !== dims) throw new BridgeError("BAD_PARAMS", `${label}: a tangent here has ${dims} numbers.`);
        }
        const cur = keyView(t.prop, k0);
        const inTg = op.inTangent || cur.inTangent, outTg = op.outTangent || cur.outTangent;
        steps.push((k) => t.prop.setSpatialTangentsAtKey(k, inTg, outTg));
        want.inTangent = inTg; want.outTangent = outTg;
      }
      const flags = [["roving", "setRovingAtKey"], ["label", "setLabelAtKey"], ["selected", "setSelectedAtKey"],
        ["temporalContinuous", "setTemporalContinuousAtKey"], ["temporalAutoBezier", "setTemporalAutoBezierAtKey"],
        ["spatialContinuous", "setSpatialContinuousAtKey"], ["spatialAutoBezier", "setSpatialAutoBezierAtKey"]];
      for (const [name, method] of flags) {
        if (op[name] === undefined) continue;
        steps.push((k) => t.prop[method](k, op[name]));
        want[name] = op[name];
      }
      if (!steps.length) throw new BridgeError("BAD_PARAMS", `${label}: nothing to set on the key.`);
      return {
        target: Object.assign(ref(t), { atSeconds: op.atSeconds }), before: keyView(t.prop, k0), after: want,
        // read back by the key's index, taken when the op ran (and read back right after it): a key made roving
        // gets a new time at once, so it is no longer at atSeconds
        run: () => { const k = keyAt(t.prop, op.atSeconds, t.comp); steps.forEach((s) => s(k)); return { prop: t.prop, k }; },
        readBack: (r) => {
          const prop = r.prop;
          const k = r.k;
          const kv = k ? keyView(prop, k) : null;
          const ok = !!kv && Object.keys(want).every((n) => {
            if (n === "value" || n === "inTangent" || n === "outTangent") return sameValue(kv[n], want[n]);
            if (n === "inEase" || n === "outEase") {
              // the first key has no incoming segment and the last no outgoing one: After Effects keeps that speed 0
              const numKeys = tryRead(() => prop.numKeys) || 0;
              const freeSpeed = (n === "inEase" && k === 1) || (n === "outEase" && k === numKeys);
              return Array.isArray(kv[n]) && want[n].every((e, i) => kv[n][i] && (freeSpeed || near(kv[n][i].speed, e.speed, 1e-3))
                && near(kv[n][i].influence, e.influence, 1e-2));
            }
            return kv[n] === want[n];
          });
          return { readBack: { key: kv }, verified: ok };
        },
      };
    },
    "property.set_expression": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      if (tryRead(() => t.prop.canSetExpression) === false) throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} takes no expression.`);
      return {
        target: ref(t), before: { expression: tryRead(() => t.prop.expression), expressionEnabled: tryRead(() => t.prop.expressionEnabled) },
        after: { expression: op.expression, expressionEnabled: op.expression === "" ? false : op.enabled !== false },
        run: () => {
          try {
            t.prop.expression = op.expression;
          } catch (e) {  // 27.1 b71: a bad expression throws an internal error rather than setting expressionError
            throw new BridgeError("BAD_PARAMS", `the expression was refused (${core.errorMessage(e)}).`);
          }
          if (op.expression !== "" && op.enabled === false) t.prop.expressionEnabled = false;
          return t.prop;
        },
        readBack: (prop) => {
          const rb = { expression: tryRead(() => prop.expression), expressionEnabled: tryRead(() => prop.expressionEnabled), expressionError: tryRead(() => prop.expressionError) };
          return { readBack: rb, verified: rb.expression === op.expression && !rb.expressionError };
        },
      };
    },
    "property.separate_dimensions": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      if (tryRead(() => t.prop.isSeparationLeader) !== true) {
        throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} has no separate dimensions (only Position-like properties do).`);
      }
      const now = tryRead(() => t.prop.dimensionsSeparated) === true;
      const keysOf = (pr) => { const n = tryRead(() => pr.numKeys) || 0; const o = []; for (let k = 1; k <= n; k++) o.push(tryRead(() => pr.keyTime(k))); return o; };
      const followers = () => [0, 1, 2].map((d) => { try { return t.prop.getSeparationFollower(d); } catch (e) { return null; } }).filter(Boolean);
      const source = now ? followers() : [t.prop];
      for (const pr of source) {
        const n = tryRead(() => pr.numKeys) || 0;
        for (let k = 1; k <= n; k++) {
          if (tryRead(() => pr.keyRoving(k)) === true) throw new BridgeError("BAD_PARAMS", `${label}: a roving key (After Effects retimes roving keys when dimensions split or join): property.set_key roving false first.`);
        }
      }
      const before = source.map(keysOf);
      const want = [...new Set([].concat(...before).map((x) => Math.round(x * 1e6) / 1e6))].sort((x, y) => x - y);
      return {
        target: { layerId: t.layerId, layer: t.layerName, property: t.path }, before: { separated: now, keyTimes: want }, after: { separated: op.separated },
        run: () => { t.prop.dimensionsSeparated = op.separated; return t.prop; },
        readBack: (pr) => {
          const sep = tryRead(() => pr.dimensionsSeparated);
          const lists = (sep ? followers() : [pr]).map(keysOf);
          const got = [...new Set([].concat(...lists).map((x) => Math.round(x * 1e6) / 1e6))].sort((x, y) => x - y);
          // every key time survives (a 2D layer's Z follower has the same keys as X and Y)
          return { readBack: { separated: sep, keyTimes: got }, verified: sep === op.separated && got.length === want.length && got.every((x, i) => Math.abs(x - want[i]) < 1e-4) };
        },
      };
    },
    "property.set_dropdown_items": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      if (tryRead(() => t.prop.isDropdownEffect) !== true) {
        throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} is not a Dropdown Menu Control's menu (add "ADBE Dropdown Control", then its property 1).`);
      }
      if (!op.items.every((x) => typeof x === "string" && x.length)) throw new BridgeError("BAD_PARAMS", `${label}: items are non-empty strings.`);
      return {
        target: ref(t), before: { items: (() => { try { return Array.from(t.prop.propertyParameters || []).map(String); } catch (e) { return null; } })() }, after: { items: op.items },
        // setPropertyParameters returns the property anew (the old object may not be valid afterwards)
        run: () => t.prop.setPropertyParameters(op.items) || t.prop,
        readBack: (pr) => {
          let got = null;
          try { got = Array.from(pr.propertyParameters || []).map(String); } catch (e) { got = null; }
          return { readBack: { items: got }, verified: !!got && got.length === op.items.length && got.every((x, i) => x === op.items[i]) };
        },
      };
    },
    "comp.set_mogrt_control_name": (p, op, ctx, label) => {
      const t = shared.findComp(p, op, null);
      const n = tryRead(() => t.comp.motionGraphicsTemplateControllerCount) || 0;
      if (!(op.index >= 1 && op.index <= n)) throw new BridgeError("NOT_FOUND", `${label}: the comp's Essential Graphics has ${n} control(s), no control ${op.index}.`);
      const read = (c) => tryRead(() => c.getMotionGraphicsTemplateControllerName(op.index));
      return {
        target: { compId: t.id, comp: t.name, index: op.index }, before: { name: read(t.comp) }, after: { name: op.name },
        run: () => { t.comp.setMotionGraphicsControllerName(op.index, op.name); return t.comp; },
        readBack: (c) => { const got = read(c); return { readBack: { name: got }, verified: got === op.name }; },
      };
    },
    "property.add_to_mogrt": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, true);
      if (tryRead(() => t.prop.canAddToMotionGraphicsTemplate(t.comp)) === false) {
        throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} cannot go into the comp's Essential Graphics (canAddToMotionGraphicsTemplate false).`);
      }
      return {
        target: { layerId: t.layerId, layer: t.layerName, property: t.path }, after: { essentialGraphics: true, name: op.name || null },
        run: () => (typeof op.name === "string" ? t.prop.addToMotionGraphicsTemplateAs(t.comp, op.name) : t.prop.addToMotionGraphicsTemplate(t.comp)),
        readBack: (ok) => ({ readBack: { added: ok }, verified: ok === true }),
      };
    },
    "property.set_attr": (p, op, ctx, label) => {
      const t = propertyTarget(p, op, label, false);
      const props = op.props;
      const names = Object.keys(props);
      if (!names.length) throw new BridgeError("BAD_PARAMS", `${label}: props is empty.`);
      if (props.enabled !== undefined && tryRead(() => t.prop.canSetEnabled) === false) {
        throw new BridgeError("BAD_PARAMS", `${label}: ${t.path.join(" > ")} cannot be switched on or off.`);
      }
      if (props.expressionEnabled !== undefined && !isProperty(t.prop)) throw new BridgeError("BAD_PARAMS", `${label}: a group has no expression.`);
      if (props.name !== undefined) {
        const parentType = tryRead(() => t.prop.parentProperty && t.prop.parentProperty.propertyType);
        const indexed = ae.PropertyType && ae.PropertyType.INDEXED_GROUP;
        if (typeof indexed === "number" && parentType !== indexed) {
          throw new BridgeError("BAD_PARAMS", `${label}: only a property inside an indexed group (an effect, a mask, a shape group) can be renamed.`);
        }
      }
      const before = {};
      names.forEach((n) => { before[n] = tryRead(() => t.prop[n]); });
      return {
        target: ref(t), before, after: props,
        run: () => { names.forEach((n) => { t.prop[n] = props[n]; }); return t.prop; },
        readBack: (prop) => {
          const rb = {};
          names.forEach((n) => { rb[n] = tryRead(() => prop[n]); });
          return { readBack: rb, verified: names.every((n) => rb[n] === props[n]) };
        },
      };
    },
  };

  /* ---------- reads ---------- */

  function walk(prop, depth, maxDepth, out, path) {
    const n = tryRead(() => prop.numProperties) || 0;
    for (let i = 1; i <= n; i++) {
      let child = null;
      try { child = prop.property(i); } catch (e) { child = null; }
      if (!child) continue;
      const v = propertyView(child);
      v.path = path.concat([v.matchName || i]);
      out.push(v);
      if (v.group && depth < maxDepth) walk(child, depth + 1, maxDepth, out, v.path);
    }
  }

  const QUERIES = {
    // the comp's Essential Graphics: template name and its controls, 1-based
    mogrt_controls: (params) => {
      const t = shared.findComp(project(), params, null);
      const n = tryRead(() => t.comp.motionGraphicsTemplateControllerCount) || 0;
      const out = [];
      for (let i = 1; i <= n; i++) out.push({ index: i, name: tryRead(() => t.comp.getMotionGraphicsTemplateControllerName(i)) });
      return { compId: t.id, templateName: tryRead(() => t.comp.motionGraphicsTemplateName), count: n, controls: out };
    },
    properties: (params) => {
      const p = project();
      const l = findLayer(p, params, "properties");
      const root = params.property ? findProperty(l.layer, params.property, "properties") : { prop: l.layer, path: [] };
      const out = [];
      walk(root.prop, 1, Number.isInteger(params.maxDepth) ? params.maxDepth : 3, out, root.path);
      return { layer: layerView(l.layer), under: root.path, count: out.length, entries: out };
    },
    property: (params) => {
      const p = project();
      const l = findLayer(p, params, "property");
      const t = findProperty(l.layer, params.property, "property");
      const v = propertyView(t.prop);
      v.path = t.path;
      if (isProperty(t.prop)) {
        const n = tryRead(() => t.prop.numKeys) || 0;
        v.keys = [];
        for (let k = 1; k <= n; k++) v.keys.push(keyView(t.prop, k));
        if (typeof params.atSeconds === "number") {
          v.at = { seconds: params.atSeconds,
            value: (() => { try { return plainValue(t.prop.valueAtTime(params.atSeconds, false)); } catch (e) { return null; } })(),
            preExpression: (() => { try { return plainValue(t.prop.valueAtTime(params.atSeconds, true)); } catch (e) { return null; } })() };
        }
      }
      return v;
    },
  };

  return { ops: OPS, queries: QUERIES };
};
