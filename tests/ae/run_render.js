/* How a render job of plugin_ae/lib/ops_render.js ends, on a mock render queue: one JSON object of states for
 * tests/test_ae_plugin.py. Each case: the item's status after the queue stopped, and whether ae.render_stop asked. */
const spec = require("../../plugin_ae/lib/spec.js");
const core = require("../../plugin_ae/lib/core.js")({ ppro: null, spec, log: () => {} });

async function ending(status, stop) {
  const item = { status: "QUEUED", numOutputModules: 1, outputModule: () => ({ file: "/out/a.mp4" }) };
  const rq = { rendering: false, numItems: 1, lastError: "", item: () => item, renderAsync() { this.rendering = true; return {}; },
    // After Effects stops a little after the call: ae.render_stop waits for it
    stopRendering() { setTimeout(() => { this.rendering = false; item.status = status; }, 120); } };
  const shared = { project: () => ({ renderQueue: rq }), tryRead: (f) => { try { return f(); } catch (e) { return undefined; } },
    enumName: (_e, v) => v, entryKind: async () => null };
  const m = require("../../plugin_ae/lib/ops_render.js")({ ae: {}, core }, shared);
  await m.actions["ae.render"]({ items: [1] });
  if (stop) {
    const r = await m.actions["ae.render_stop"]();
    if (!r.stopped || r.rendering) throw new Error(`ae.render_stop answered before the queue stopped: ${JSON.stringify(r)}`);
  } else {
    rq.stopRendering();  // the queue ended by itself, or the user pressed Stop in After Effects
    await core.sleep(200);
  }
  return m.queries.render_status().jobs[0].state;
}

(async () => {
  console.log(JSON.stringify({ done: await ending("DONE", false), stopped: await ending("USER_STOPPED", true),
    stoppedBackToQueued: await ending("QUEUED", true), stoppedByTheUser: await ending("USER_STOPPED", false),
    error: await ending("ERR_STOPPED", false), errorWhileStopping: await ending("ERR_STOPPED", true), neverRendered: await ending("QUEUED", false) }));
})();
