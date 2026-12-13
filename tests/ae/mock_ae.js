/* A small stand-in for require("aftereffects") (27.1 build 71 shapes, measured with the AE probe): a project whose
 * items are 1-based, comps with 1-based layers, addComp / addSolid / addText, one undo group at a time that
 * records its label, and saveFrameToPng writing a stub file (through `writeFile`) and returning a DeferredCall-like
 * object. Knobs: { failAddText, noSaveFrame }. */
module.exports = function makeAE(knobs, writeFile) {
  knobs = knobs || {};
  let nextId = 1;
  const record = { undo: [], open: 0, frames: [] };
  const items = [];
  function makeLayer(comp, kind, name, extra) {
    const layer = Object.assign({ name, enabled: true, solo: false, locked: false, inPoint: 0, outPoint: comp.duration, parent: null }, extra);
    Object.defineProperty(layer, "index", { get: () => comp._layers.indexOf(layer) + 1 });
    layer.constructor = { name: kind };
    layer.property = (n) => {
      if (kind !== "TextLayer") throw new Error("no such property " + n);
      return { property: (m) => ({ value: { text: layer._text } }) };
    };
    return layer;
  }
  function makeComp(name, w, h, pa, dur, fps) {
    const comp = { id: nextId++, name, width: w, height: h, pixelAspect: pa, duration: dur, frameRate: fps, _layers: [] };
    Object.defineProperty(comp, "numLayers", { get: () => comp._layers.length });
    comp.layer = (i) => comp._layers[i - 1];
    comp.layers = {
      addSolid(color, n, ww, hh, p) {
        if (!record.open) throw new Error("outside an undo group");
        const src = { id: nextId++, name: n, mainSource: { color: color.slice() } };
        items.push(src);
        const l = makeLayer(comp, "AVLayer", n, { source: src });
        comp._layers.unshift(l);
        return l;
      },
      addText(text) {
        if (knobs.failAddText) throw new Error("addText failed (knob)");
        const l = makeLayer(comp, "TextLayer", text, { _text: text });
        comp._layers.unshift(l);
        return l;
      },
    };
    comp.saveFrameToPng = knobs.noSaveFrame ? undefined : function (t, path) {
      record.frames.push({ comp: comp.name, t, path });
      if (writeFile) writeFile(path);
      return { wait() { return ""; }, duration: 0.1 };
    };
    return comp;
  }
  const project = {
    file: null,
    activeItem: null,
    get numItems() { return items.length; },
    item(i) { return items[i - 1]; },
    items: {
      addComp(name, w, h, pa, dur, fps) {
        if (!record.open) throw new Error("outside an undo group");
        const c = makeComp(name, w, h, pa, dur, fps);
        items.push(c);
        return c;
      },
    },
  };
  const app = {
    appName: "After Effects (Beta)", version: "27.1x71", buildNumber: 71, project,
    beginUndoGroup(label) { record.open += 1; record.undo.push(label); },
    endUndoGroup() { record.open -= 1; },
  };
  return { ae: { app }, record, items, makeComp };
};
