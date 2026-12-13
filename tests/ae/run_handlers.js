/* Run the After Effects plugin's handlers (plugin_ae/lib/handlers_ae.js) against tests/ae/mock_ae.js, the way the
 * plugin's dispatch does (spec check, then the handler), and print one JSON object of results for
 * tests/test_ae_plugin.py. Usage: node run_handlers.js <scratch folder> [knobs JSON] */
const path = require("path");
const fs = require("fs");
const dir = process.argv[2];
const knobs = process.argv[3] ? JSON.parse(process.argv[3]) : {};
const spec = require("../../plugin_ae/lib/spec.js");
const core = require("../../plugin_ae/lib/core.js")({ ppro: null, spec, log: () => {} });
const mock = require("./mock_ae.js")(knobs, (p) => fs.writeFileSync(p, "png"));
const fsp = { lstat: async (p) => fs.lstatSync(p) };
const h = require("../../plugin_ae/lib/handlers_ae.js")({ ae: mock.ae, core, fs: fsp, version: spec.version,
  pluginId: "org.pproagentbridge.ae", actions: Object.keys(spec.actions) });

async function call(action, params) {
  const problems = core.checkParams(action, params);
  if (problems.length) return { ok: false, code: "BAD_PARAMS", problems };
  const ctx = { sideEffects: 0, sideEffect() { this.sideEffects += 1; } };
  try {
    return { ok: true, data: await h[action](params, ctx) };
  } catch (e) {
    return { ok: false, code: core.codeOf(e), error: core.errorMessage(e), outcome: core.outcomeFor(e, ctx, spec.actions[action].kind), sideEffects: ctx.sideEffects,
      data: e && e.data !== undefined ? e.data : null };
  }
}

(async () => {
  const out = {};
  const ops = [{ op: "comp.create", name: "PAB A", width: 1080, height: 1920, durationSeconds: 5, frameRate: 30 },
    { op: "layer.add_solid", comp: "PAB A", name: "red", color: [1, 0, 0] },
    { op: "layer.add_text", comp: "PAB A", text: "hi" }];
  out.ping = await call("ae.ping", {});
  out.dry = await call("ae.apply_ops", { ops, dryRun: true });
  out.itemsAfterDry = mock.items.length;
  out.apply = await call("ae.apply_ops", { ops, undoLabel: "Agent: test" });
  out.undo = mock.record.undo.slice();
  out.openGroups = mock.record.open;
  out.inspect = await call("ae.inspect", { comp: "PAB A" });
  const png = path.join(dir, "frame.png");
  out.frame = await call("ae.frame", { comp: "PAB A", atSeconds: 1, outputPath: png });
  out.frameAgain = await call("ae.frame", { comp: "PAB A", atSeconds: 1, outputPath: png });
  out.framePast = await call("ae.frame", { comp: "PAB A", atSeconds: 9, outputPath: path.join(dir, "f2.png") });
  out.frameNoFolder = await call("ae.frame", { compId: 1, outputPath: path.join(dir, "nope", "f.png") });
  out.duplicate = await call("ae.apply_ops", { ops: [ops[0]] });
  out.missingComp = await call("ae.apply_ops", { ops: [{ op: "layer.add_text", comp: "Nope", text: "x" }] });
  out.notAComp = await call("ae.apply_ops", { ops: [{ op: "layer.add_text", compId: 2, text: "x" }] });
  out.badOp = await call("ae.apply_ops", { ops: [{ op: "app.quit" }] });
  out.noTarget = await call("ae.frame", { outputPath: png });
  // the engine: an op whose target is missing before the request waits until it runs when an earlier op creates
  // something; failing then reports a partial commit, with the read-backs of the ops that ran
  const deferOps = [{ op: "comp.create", name: "PAB B", width: 100, height: 100, durationSeconds: 1, frameRate: 25 },
    { op: "layer.add_text", compId: 999, text: "x" }];
  out.deferDry = await call("ae.apply_ops", { ops: deferOps, dryRun: true });
  out.deferTypo = await call("ae.apply_ops", { ops: deferOps });
  out.groupsAfterTypo = mock.record.open;
  // a creating op after the missing target does not help: refused before anything runs
  out.noCreateBefore = await call("ae.apply_ops", { ops: [{ op: "layer.add_text", compId: 999, text: "x" },
    { op: "comp.create", name: "PAB D", width: 100, height: 100, durationSeconds: 1, frameRate: 25 }] });
  // ops in order: a comp made earlier in the request is found by name when a later op runs
  out.inOrder = await call("ae.apply_ops", { ops: [{ op: "comp.create", name: "PAB C", width: 100, height: 100, durationSeconds: 1, frameRate: 25 },
    { op: "layer.add_text", comp: "PAB C", text: "one" }, { op: "layer.add_text", comp: "PAB C", text: "two" }] });
  // in-request handles: a comp made in the request, named by its handle in the ops after it
  out.handles = await call("ae.apply_ops", { ops: [{ op: "comp.create", name: "PAB H", width: 100, height: 100, durationSeconds: 1, frameRate: 25, as: "h" },
    { op: "layer.add_text", compRef: "h", text: "via handle" }, { op: "layer.add_solid", compRef: "h", name: "s", color: [0, 0, 1] }] });
  out.handlesDry = await call("ae.apply_ops", { ops: [{ op: "comp.create", name: "PAB H2", width: 100, height: 100, durationSeconds: 1, frameRate: 25, as: "h" },
    { op: "layer.add_text", compRef: "h", text: "x" }], dryRun: true });
  out.handleUnknown = await call("ae.apply_ops", { ops: [{ op: "layer.add_text", compRef: "nope", text: "x" }] });
  out.handleTwice = await call("ae.apply_ops", { ops: [{ op: "comp.create", name: "PAB H3", width: 10, height: 10, durationSeconds: 1, frameRate: 25, as: "h" },
    { op: "comp.create", name: "PAB H4", width: 10, height: 10, durationSeconds: 1, frameRate: 25, as: "h" }] });
  // a list of handles: checked against the earlier ops' names, then left until the op runs
  const listOps = (refs) => [{ op: "comp.create", name: "PAB H5", width: 100, height: 100, durationSeconds: 1, frameRate: 25, as: "h" },
    { op: "layer.add_text", compRef: "h", text: "x", as: "t" }, { op: "layer.precompose", layerRefs: refs, name: "PAB pre" }];
  out.listDry = await call("ae.apply_ops", { ops: listOps(["t"]), dryRun: true });
  out.listUnknown = await call("ae.apply_ops", { ops: listOps(["t", "nope"]) });
  mock.ae.app.project.items.addComp; // keep reference
  console.log(JSON.stringify(out));
})();
