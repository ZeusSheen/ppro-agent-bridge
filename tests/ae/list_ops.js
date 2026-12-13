/* Print the op, query and action names each category module (plugin_ae/lib/ops_*.js) defines, as JSON, for
 * tests/test_ae_plugin.py. The factories only build closures, so stubs stand in for After Effects and the shared
 * helpers. Usage: node list_ops.js */
const fs = require("fs");
const path = require("path");
const lib = path.join(__dirname, "..", "..", "plugin_ae", "lib");
const spec = require(path.join(lib, "spec.js"));
const core = require(path.join(lib, "core.js"))({ ppro: null, spec, log: () => {} });
const stub = new Proxy({}, { get: () => () => null });
const out = {};
for (const f of fs.readdirSync(lib).filter((n) => /^ops_.*\.js$/.test(n)).sort()) {
  const made = require(path.join(lib, f))({ ae: {}, core }, stub);
  out[f] = { ops: Object.keys(made.ops || {}), queries: Object.keys(made.queries || {}), actions: Object.keys(made.actions || {}) };
}
console.log(JSON.stringify(out));
