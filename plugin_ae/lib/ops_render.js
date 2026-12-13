/*
 * ops_render: markers (comp and layer), guides and the render queue (ae.apply_ops marker.* / guide.* / rq.* / om.*;
 * ae.query markers / guides / render_queue / render_status). Markers are keys of a MARKER property (a comp's
 * markerProperty, a layer's "ADBE Marker"), addressed by time; a MarkerValue is built with new MarkerValue(comment)
 * (1-6 args, measured). Guides take a GuideOptions. Rendering never blocks After Effects: rq.render starts
 * RenderQueue#renderAsync (a DeferredCall) as a job that render_status reports; the blocking RenderQueue#render is
 * not offered.
 * Factory module: module.exports = function (deps, shared) -> { ops, queries }
 */
module.exports = function (deps, shared) {
  const ae = deps.ae;
  const core = deps.core;
  const BridgeError = core.BridgeError;
  const { project, tryRead, r6, findComp, findLayer, enumName, enumValue, planSetter, readProps, entryKind } = shared;
  const np = (path) => (core.nativePath ? core.nativePath(path) : path);

  const MARKER_SET = { comment: {}, duration: {}, label: {}, chapter: {}, url: {}, frameTarget: {}, cuePointName: {},
    eventCuePoint: {}, protectedRegion: {} };
  const RQ_SET = { comment: {}, render: {}, skipFrames: {}, timeSpanStart: {}, timeSpanDuration: {}, queueItemNotify: {}, logType: { enum: "LogType" } };
  const OM_SET = { includeSourceXMP: {}, postRenderAction: { enum: "PostRenderAction" } };
  const STOP_WAIT_MS = 15000;
  const jobs = [];  // render jobs: {jobId, state, started, ended, error}

  /* ---------- markers ---------- */

  function markerHost(p, op, label) {
    if (Number.isInteger(op.layerId)) {
      const l = findLayer(p, { layerId: op.layerId }, label);
      return { prop: l.layer.property("ADBE Marker"), comp: l.comp, target: { layerId: l.id, layer: l.name } };
    }
    const t = findComp(p, op, null);
    return { prop: t.comp.markerProperty, comp: t.comp, target: { compId: t.id, comp: t.name } };
  }
  const frameOf = (comp) => { const d = tryRead(() => comp.frameDuration); return typeof d === "number" && d > 0 ? d : 1 / 30; };
  function keyAt(prop, t, comp) {
    const n = tryRead(() => prop.numKeys) || 0;
    for (let k = 1; k <= n; k++) { const kt = tryRead(() => prop.keyTime(k)); if (typeof kt === "number" && Math.abs(kt - t) <= frameOf(comp) / 2) return k; }
    return 0;
  }
  const markerProps = (op) => {
    const out = {};
    for (const k of Object.keys(MARKER_SET)) if (op[k] !== undefined) out[k] = op[k];
    return out;
  };
  function markerView(prop, k) {
    const mv = (() => { try { return prop.keyValue(k); } catch (e) { return null; } })();
    if (!mv) return null;
    const v = Object.assign({ time: r6(tryRead(() => prop.keyTime(k))) }, readProps(mv, MARKER_SET));
    try { v.params = Object.assign({}, mv.getParameters()); } catch (e) { v.params = null; }
    return v;
  }
  const sameMarker = (v, want) => !!v && Object.keys(want).every((k) => (typeof want[k] === "number" ? Math.abs((v[k] || 0) - want[k]) < 1e-3 : v[k] === want[k]));

  /* ---------- render queue ---------- */

  function rqItem(p, idx, label) {
    const rq = p.renderQueue;
    const n = tryRead(() => rq.numItems) || 0;
    if (!(idx >= 1 && idx <= n)) throw new BridgeError("NOT_FOUND", `${label}: the render queue has ${n} item(s), no item ${idx}.`);
    return rq.item(idx);
  }
  /* After Effects does not change an item that rendered or is rendering: refuse before anything runs. */
  function editable(item, idx, label) {
    const status = enumName("RQItemStatus", tryRead(() => item.status));
    if (["RENDERING", "DONE", "USER_STOPPED", "ERR_STOPPED", "WILL_CONTINUE"].indexOf(status) >= 0) {
      throw new BridgeError("PRECONDITION_FAILED", `${label}: item ${idx} is ${status}: After Effects does not change a rendered item (rq.duplicate makes a new one).`);
    }
    return item;
  }
  function outModule(item, idx, label) {
    const n = tryRead(() => item.numOutputModules) || 0;
    if (!(idx >= 1 && idx <= n)) throw new BridgeError("NOT_FOUND", `${label}: the item has ${n} output module(s), no module ${idx}.`);
    return item.outputModule(idx);
  }
  const listOf = (x) => { try { return Array.from(x || []); } catch (e) { return []; } };
  function omView(om) {
    return Object.assign({ name: tryRead(() => om.name), file: tryRead(() => (om.file ? String(om.file) : null)), templates: listOf(om.templates) },
      readProps(om, OM_SET));
  }
  function rqView(item, i) {
    const n = tryRead(() => item.numOutputModules) || 0;
    const oms = [];
    for (let k = 1; k <= n; k++) oms.push(Object.assign({ index: k }, omView(item.outputModule(k))));
    return Object.assign({ index: i, comp: tryRead(() => item.comp && item.comp.name), compId: tryRead(() => item.comp && item.comp.id),
      status: enumName("RQItemStatus", tryRead(() => item.status)), elapsedSeconds: tryRead(() => item.elapsedSeconds),
      templates: listOf(item.templates), outputModules: oms }, readProps(item, RQ_SET));
  }

  /* Render settings and output module settings (getSettings / setSettings): plain objects of name -> value. */
  function readSettings(obj, format) {
    let v = null;
    try { v = obj.getSettings(enumValue("GetSettingsFormat", format, "settings")); } catch (e) { v = null; }
    try { return v ? JSON.parse(JSON.stringify(v)) : null; } catch (e) { return null; }
  }
  // a value given matches what After Effects reports in STRING form (numbers and booleans compared as text)
  const settingMatches = (got, want) => (want !== null && typeof want === "object" && !Array.isArray(want)
    ? !!got && typeof got === "object" && Object.keys(want).every((k) => settingMatches(got[k], want[k]))
    : String(got) === String(want));
  function settingsOp(target, obj, settings, label) {
    const known = readSettings(obj, "STRING_SETTABLE");
    if (known) {
      const unknown = Object.keys(settings).filter((k) => !Object.prototype.hasOwnProperty.call(known, k));
      if (unknown.length) throw new BridgeError("BAD_PARAMS", `${label}: not settable here: ${unknown.join(", ")} (ae query rq_settings lists the settable ones).`);
    }
    const before = {};
    const cur = readSettings(obj, "STRING") || {};
    Object.keys(settings).forEach((k) => { before[k] = cur[k] === undefined ? null : cur[k]; });
    return {
      target, before, after: settings,
      run: () => { obj.setSettings(settings); return obj; },
      readBack: (o) => {
        const got = readSettings(o, "STRING") || {};
        const rb = {};
        Object.keys(settings).forEach((k) => { rb[k] = got[k] === undefined ? null : got[k]; });
        return { readBack: rb, verified: Object.keys(settings).every((k) => settingMatches(got[k], settings[k])) };
      },
    };
  }

  const OPS = {
    "rq.set_settings": (p, op, planned, label) => {
      const it = rqItem(p, op.rqIndex, label);
      editable(it, op.rqIndex, label);
      return settingsOp({ rqIndex: op.rqIndex }, it, op.settings, label);
    },
    "om.set_settings": (p, op, planned, label) => {
      const it = editable(rqItem(p, op.rqIndex, label), op.rqIndex, label);
      return settingsOp({ rqIndex: op.rqIndex, omIndex: op.omIndex }, outModule(it, op.omIndex, label), op.settings, label);
    },
    "marker.add": (p, op, planned, label) => {
      const h = markerHost(p, op, label);
      if (keyAt(h.prop, op.atSeconds, h.comp)) throw new BridgeError("PRECONDITION_FAILED", `${label}: there is a marker at ${op.atSeconds} s already: use marker.set.`);
      const want = markerProps(op);
      return {
        target: h.target, after: Object.assign({ atSeconds: op.atSeconds }, want),
        run: () => {
          const mv = new ae.MarkerValue(op.comment || "");
          planSetter(mv, Object.assign({}, want), MARKER_SET, label).apply();
          if (op.params) mv.setParameters(op.params);
          h.prop.setValueAtTime(op.atSeconds, mv);
          return h.prop;
        },
        readBack: (prop) => { const k = keyAt(prop, op.atSeconds, h.comp); const v = k ? markerView(prop, k) : null; return { readBack: { marker: v }, verified: sameMarker(v, want) }; },
      };
    },
    "marker.set": (p, op, planned, label) => {
      const h = markerHost(p, op, label);
      const k0 = keyAt(h.prop, op.atSeconds, h.comp);
      if (!k0) throw new BridgeError("NOT_FOUND", `${label}: no marker at ${op.atSeconds} s.`);
      return {
        target: h.target, before: markerView(h.prop, k0), after: op.props,
        run: () => {
          const k = keyAt(h.prop, op.atSeconds, h.comp);
          const mv = h.prop.keyValue(k);
          planSetter(mv, op.props, MARKER_SET, label).apply();
          if (op.params) mv.setParameters(op.params);
          h.prop.setValueAtKey(k, mv);
          return h.prop;
        },
        readBack: (prop) => { const k = keyAt(prop, op.atSeconds, h.comp); const v = k ? markerView(prop, k) : null; return { readBack: { marker: v }, verified: sameMarker(v, op.props) }; },
      };
    },
    "marker.remove": (p, op, planned, label) => {
      const h = markerHost(p, op, label);
      const k0 = keyAt(h.prop, op.atSeconds, h.comp);
      if (!k0) throw new BridgeError("NOT_FOUND", `${label}: no marker at ${op.atSeconds} s.`);
      return {
        target: h.target, before: markerView(h.prop, k0), after: { removed: op.atSeconds },
        run: () => { h.prop.removeKey(keyAt(h.prop, op.atSeconds, h.comp)); return h.prop; },
        readBack: (prop) => ({ readBack: {}, verified: keyAt(prop, op.atSeconds, h.comp) === 0 }),
      };
    },
    "guide.add": (p, op, planned, label) => {
      const t = findComp(p, op, planned);
      return {
        target: { compId: t.id, comp: t.name }, after: { orientation: op.orientation, position: op.position },
        run: (created) => {
          const comp = t.planned ? created.byName[t.name] : t.comp;
          const g = new ae.GuideOptions();
          g.orientationType = enumValue("GuideOrientationType", op.orientation, label);
          g.position = op.position;
          if (op.positionType) g.positionType = enumValue("GuidePositionType", op.positionType, label);
          if (op.color) g.color = op.color;
          if (op.pinned !== undefined) g.pinned = op.pinned;
          return { index: comp.addGuide(g), comp };
        },
        // read the guide at the index addGuide returned (a later guide.add in the request changes the count)
        readBack: (r) => {
          let g = null;
          try { g = r.comp.getGuideAsObject(r.index); } catch (e) { g = null; }
          const v = g ? { index: r.index, orientation: enumName("GuideOrientationType", tryRead(() => g.orientationType)), position: r6(tryRead(() => g.position)) } : null;
          return { readBack: v, verified: !!v && v.orientation === op.orientation && Math.abs(v.position - op.position) < 1e-3 };
        },
      };
    },
    "guide.set": (p, op, planned, label) => {
      const t = findComp(p, op, null);
      return {
        target: { compId: t.id, comp: t.name, index: op.index }, after: { position: op.position },
        run: () => { t.comp.setGuide(op.position, op.index); return t.comp; },
        readBack: (c) => { let g = null; try { g = c.getGuideAsObject(op.index); } catch (e) { g = null; } const pos = g ? tryRead(() => g.position) : null; return { readBack: { position: pos }, verified: pos !== null && Math.abs(pos - op.position) < 1e-3 }; },
      };
    },
    "guide.remove": (p, op, planned, label) => {
      const t = findComp(p, op, null);
      const n0 = (() => { try { return Array.from(t.comp.guides || []).length; } catch (e) { return 0; } })();
      if (!(op.index >= 0 && op.index < n0)) throw new BridgeError("NOT_FOUND", `${label}: the comp has ${n0} guide(s) (0-based), no guide ${op.index}.`);
      return {
        target: { compId: t.id, comp: t.name, index: op.index }, after: { removed: true },
        // ops run in order: the index is the guide's index when this op runs; counted right around it
        run: () => { const count = (c) => { try { return Array.from(c.guides || []).length; } catch (e) { return null; } }; const a = count(t.comp); t.comp.removeGuide(op.index); return { a, b: count(t.comp) }; },
        readBack: (c) => ({ readBack: { guides: c.b }, verified: c.b === c.a - 1 }),
      };
    },
    "rq.add": (p, op, planned, label) => {
      const t = findComp(p, op, planned);
      return {
        target: { compId: t.id, comp: t.name }, after: { queued: true },
        // the new item is taken right after the add (a later rq.add in the request becomes the last one)
        run: (created) => {
          const comp = t.planned ? created.byName[t.name] : t.comp;
          p.renderQueue.items.add(comp);
          const n = tryRead(() => p.renderQueue.numItems);
          return { item: p.renderQueue.item(n), index: n };
        },
        readBack: (r) => { const comp = tryRead(() => r.item.comp.name); return { readBack: { rqIndex: r.index, comp }, verified: comp === t.name }; },
      };
    },
    "rq.set": (p, op, planned, label) => {
      const it = rqItem(p, op.rqIndex, label);
      editable(it, op.rqIndex, label);
      const s = planSetter(it, op.props, RQ_SET, label);
      return { target: { rqIndex: op.rqIndex }, before: s.before, after: s.after, run: () => { s.apply(); return it; }, readBack: () => s.readBack() };
    },
    "rq.apply_template": (p, op, planned, label) => {
      const it = editable(rqItem(p, op.rqIndex, label), op.rqIndex, label);
      const list = listOf(it.templates);
      if (list.length && list.indexOf(op.template) < 0) throw new BridgeError("BAD_PARAMS", `${label}: render settings templates are ${list.join(", ")}.`);
      return { target: { rqIndex: op.rqIndex }, after: { template: op.template },
        run: () => { it.applyTemplate(op.template); return it; },
        readBack: () => ({ readBack: { note: "After Effects reports no applied render settings template: applied without error" }, verified: true }) };
    },
    "rq.duplicate": (p, op, planned, label) => {
      const it = rqItem(p, op.rqIndex, label);
      return { target: { rqIndex: op.rqIndex }, after: { duplicated: true },
        run: () => {
          const a = tryRead(() => p.renderQueue.numItems);
          it.duplicate();
          const b = tryRead(() => p.renderQueue.numItems);
          return { a, b, comp: tryRead(() => p.renderQueue.item(b).comp.name) };
        },
        readBack: (r) => ({ readBack: { numItems: r.b, rqIndex: r.b, comp: r.comp }, verified: r.b === r.a + 1 && r.comp === tryRead(() => it.comp.name) }) };
    },
    "rq.remove": (p, op, planned, label) => {
      const it = rqItem(p, op.rqIndex, label);
      return { target: { rqIndex: op.rqIndex }, before: rqView(it, op.rqIndex), after: { removed: true },
        run: () => { const a = tryRead(() => p.renderQueue.numItems); it.remove(); return { a, b: tryRead(() => p.renderQueue.numItems) }; },
        readBack: (r) => ({ readBack: { numItems: r.b }, verified: r.b === r.a - 1 }) };
    },
    "om.add": (p, op, planned, label) => {
      const it = editable(rqItem(p, op.rqIndex, label), op.rqIndex, label);
      return { target: { rqIndex: op.rqIndex }, after: { added: true },
        run: () => { const a = tryRead(() => it.numOutputModules); it.outputModules.add(); return { a, b: tryRead(() => it.numOutputModules) }; },
        readBack: (r) => ({ readBack: { numOutputModules: r.b, omIndex: r.b }, verified: r.b === r.a + 1 }) };
    },
    "om.remove": (p, op, planned, label) => {
      const it = editable(rqItem(p, op.rqIndex, label), op.rqIndex, label);
      const om = outModule(it, op.omIndex, label);
      const n0 = tryRead(() => it.numOutputModules);
      if (n0 === 1) throw new BridgeError("PRECONDITION_FAILED", `${label}: an item keeps at least one output module (remove the item instead).`);
      return { target: { rqIndex: op.rqIndex, omIndex: op.omIndex }, after: { removed: true },
        run: () => { const a = tryRead(() => it.numOutputModules); om.remove(); return { a, b: tryRead(() => it.numOutputModules) }; },
        readBack: (r) => ({ readBack: { numOutputModules: r.b }, verified: r.b === r.a - 1 }) };
    },
    "om.apply_template": (p, op, planned, label) => {
      const it = editable(rqItem(p, op.rqIndex, label), op.rqIndex, label);
      const om = outModule(it, op.omIndex, label);
      const list = listOf(om.templates);
      if (list.length && list.indexOf(op.template) < 0) throw new BridgeError("BAD_PARAMS", `${label}: output module templates are ${list.join(", ")}.`);
      return { target: { rqIndex: op.rqIndex, omIndex: op.omIndex }, after: { template: op.template },
        run: () => { om.applyTemplate(op.template); return om; },
        readBack: (x) => { const name = tryRead(() => x.name); return { readBack: { name }, verified: name === op.template }; } };
    },
    "om.set_file": (p, op, planned, label) => {
      const it = editable(rqItem(p, op.rqIndex, label), op.rqIndex, label);
      const om = outModule(it, op.omIndex, label);
      core.requireText(op, ["path"]);
      return { target: { rqIndex: op.rqIndex, omIndex: op.omIndex }, before: { file: tryRead(() => (om.file ? String(om.file) : null)) }, after: { file: op.path },
        run: () => { om.file = np(op.path); return om; },
        readBack: (x) => {
          const f = tryRead(() => (x.file ? String(x.file) : null));
          const base = (s) => String(s || "").replace(/\\/g, "/").replace(/\.[^./]*$/, "").toLowerCase();
          return { readBack: { file: f }, verified: !!f && base(f) === base(np(op.path)) };
        } };
    },
    "om.set": (p, op, planned, label) => {
      const it = editable(rqItem(p, op.rqIndex, label), op.rqIndex, label);
      const om = outModule(it, op.omIndex, label);
      const s = planSetter(om, op.props, OM_SET, label);
      return { target: { rqIndex: op.rqIndex, omIndex: op.omIndex }, before: s.before, after: s.after, run: () => { s.apply(); return om; }, readBack: () => s.readBack() };
    },
  };

  /* rq.render: not an undo step and never inside the undo group: a direct action of its own (ae.render). */
  async function render(params) {
    const p = project();
    const rq = p.renderQueue;
    if (tryRead(() => rq.rendering)) throw new BridgeError("EXPORT_RUNNING", "After Effects is rendering already (render_status).");
    const queued = [];
    for (let i = 1; i <= (tryRead(() => rq.numItems) || 0); i++) {
      if (enumName("RQItemStatus", tryRead(() => rq.item(i).status)) === "QUEUED") queued.push(i);
    }
    if (!queued.length) throw new BridgeError("PRECONDITION_FAILED", "No render queue item is QUEUED (rq.add, then rq.set render: true).");
    // renderAsync renders every QUEUED item, the user's too: the caller names the items it expects, exactly
    const want = params.items.slice().sort((a, b) => a - b);
    if (want.length !== queued.length || want.some((x, i) => x !== queued[i])) {
      throw new BridgeError("PRECONDITION_FAILED", `The QUEUED items are ${queued.join(", ")}, not ${want.join(", ")}: ae.render renders every QUEUED item, so name exactly those (rq.set render: false takes one out).`);
    }
    // an existing output file would raise After Effects' overwrite dialog mid-render: refuse instead
    const files = [];
    for (const i of queued) {
      const it = rq.item(i);
      for (let k = 1; k <= (tryRead(() => it.numOutputModules) || 0); k++) {
        const f = tryRead(() => (it.outputModule(k).file ? String(it.outputModule(k).file) : null));
        if (!f) throw new BridgeError("PRECONDITION_FAILED", `Item ${i} output module ${k} has no file (om.set_file).`);
        if (await entryKind(f)) throw new BridgeError("PRECONDITION_FAILED", `Item ${i} would overwrite ${f}: set another file (om.set_file) or remove that one first.`);
        files.push(f);
      }
    }
    if (typeof rq.renderAsync !== "function") throw new BridgeError("UNSUPPORTED", "RenderQueue#renderAsync is not available on this build.");
    const job = { jobId: `ae-render-${Date.now().toString(36)}`, state: "running", started: Date.now(), ended: null, error: null, items: queued, files };
    jobs.push(job);
    let call;
    try { call = rq.renderAsync(); } catch (e) { job.state = "failed"; job.error = core.errorMessage(e); throw new BridgeError("EXPORT_FAILED", `renderAsync failed: ${job.error}`); }
    job.call = call;  // 27.1 b71: the DeferredCall has no completion callback: render_status reads the queue instead
    return { jobId: job.jobId, started: true, items: queued, files, state: job.state };
  }

  /* ae.render_stop: stop the render under way (RenderQueue#stopRendering). An item it stops ends USER_STOPPED, or goes
   * back to QUEUED when its first frames were still being made: the job is "stopped" either way. */
  async function renderStop() {
    const rq = project().renderQueue;
    if (!tryRead(() => rq.rendering)) throw new BridgeError("PRECONDITION_FAILED", "After Effects is not rendering.");
    for (const job of jobs) if (job.state === "running") job.stopRequested = true;
    rq.stopRendering();
    // stopRendering returns at once; the queue stops after the frame in progress (measured 0.2 - 1.9 s)
    const until = Date.now() + STOP_WAIT_MS;
    while (tryRead(() => rq.rendering) && Date.now() < until) await core.sleep(50);
    settle(rq);
    const rendering = tryRead(() => rq.rendering);
    return { stopped: !rendering, rendering, jobs: jobs.slice(-5).map(jobView) };
  }

  /* ae.render_pause: pause or resume the render under way (RenderQueue#pauseRendering). */
  function renderPause(params) {
    const rq = project().renderQueue;
    if (!tryRead(() => rq.rendering)) throw new BridgeError("PRECONDITION_FAILED", "After Effects is not rendering.");
    rq.pauseRendering(params.pause);
    return { paused: params.pause, rendering: tryRead(() => rq.rendering) };
  }

  /* A running job ends when the queue stops rendering: done if its items are DONE, stopped if ae.render_stop
   * or the user stopped it, else failed. An item left QUEUED renders with the next ae.render (or rq.set render: false). */
  function settle(rq) {
    if (tryRead(() => rq.rendering)) return;
    for (const job of jobs) {
      if (job.state !== "running") continue;
      const st = job.items.map((i) => { try { return enumName("RQItemStatus", rq.item(i).status); } catch (e) { return null; } });
      job.statuses = st;
      job.state = st.every((x) => x === "DONE") ? "done" : st.some((x) => x === "ERR_STOPPED") ? "failed"
        : job.stopRequested || st.some((x) => x === "USER_STOPPED") ? "stopped" : "failed";
      job.ended = Date.now();
      const err = tryRead(() => rq.lastError);
      if (job.state !== "done" && err) job.error = err;
    }
  }
  const jobView = (j) => ({ jobId: j.jobId, state: j.state, items: j.items, files: j.files || null, statuses: j.statuses || null, started: j.started, ended: j.ended,
    seconds: j.ended ? Math.round((j.ended - j.started) / 100) / 10 : null, error: j.error });

  const QUERIES = {
    rq_settings: (params) => {
      const p = project();
      const it = rqItem(p, params.rqIndex, "rq_settings");
      const obj = Number.isInteger(params.omIndex) ? outModule(it, params.omIndex, "rq_settings") : it;
      const format = params.format || "STRING_SETTABLE";
      return { rqIndex: params.rqIndex, omIndex: Number.isInteger(params.omIndex) ? params.omIndex : null, format, settings: readSettings(obj, format) };
    },
    markers: (params) => {
      const p = project();
      const h = markerHost(p, params, "markers");
      const n = tryRead(() => h.prop.numKeys) || 0;
      const out = [];
      for (let k = 1; k <= n; k++) out.push(markerView(h.prop, k));
      return Object.assign({}, h.target, { count: n, entries: out });
    },
    guides: (params) => {
      const p = project();
      const t = findComp(p, params, null);
      const n = (() => { try { return Array.from(t.comp.guides || []).length; } catch (e) { return 0; } })();
      const out = [];
      for (let i = 0; i < n; i++) {
        let g = null;
        try { g = t.comp.getGuideAsObject(i); } catch (e) { g = null; }
        out.push(g ? { index: i, orientation: enumName("GuideOrientationType", tryRead(() => g.orientationType)), position: r6(tryRead(() => g.position)),
          positionType: enumName("GuidePositionType", tryRead(() => g.positionType)), pinned: tryRead(() => g.pinned) } : { index: i });
      }
      return { compId: t.id, count: n, entries: out };
    },
    render_queue: () => {
      const p = project();
      const rq = p.renderQueue;
      const n = tryRead(() => rq.numItems) || 0;
      const out = [];
      for (let i = 1; i <= n; i++) out.push(rqView(rq.item(i), i));
      return { rendering: tryRead(() => rq.rendering), canQueueInAME: tryRead(() => rq.canQueueInAME), queueNotify: tryRead(() => rq.queueNotify),
        firstError: tryRead(() => rq.firstError), lastError: tryRead(() => rq.lastError), count: n, entries: out };
    },
    render_status: () => {
      const rq = project().renderQueue;
      settle(rq);
      return { rendering: tryRead(() => rq.rendering), jobs: jobs.slice(-20).map(jobView), lastError: tryRead(() => rq.lastError) };
    },
  };

  return { ops: OPS, queries: QUERIES, actions: { "ae.render": render, "ae.render_stop": renderStop, "ae.render_pause": renderPause } };
};
