/*
 * Video Agent Bridge for After Effects (0.9): the After Effects side of the bridge. It runs at load with no panel
 * (main.js entry, measured on After Effects (Beta) 27.1 build 71), dials the local broker (ws://localhost:8017), pairs exactly
 * as the Premiere panel does (lib/pairing.js, a byte copy of the Premiere panel's: HMAC proofs both ways, the token
 * never sent) and then answers the broker's requests one at a time with the whitelisted actions of
 * ppro_bridge/actions_ae.json (lib/handlers_ae.js). Nothing it receives before the broker proves the token is run,
 * and nothing it receives is ever evaluated as code.
 */
const ae = require("aftereffects");
const uxp = require("uxp");
const spec = require("./lib/spec.js");
const build = require("./lib/build.js");

const PLUGIN_ID = "org.pproagentbridge.ae";
const VERSION = spec.version;
// 8017, the broker's port. A development checkout may hold lib/devport.js (not committed: .gitignore) exporting
// another port, to run a development broker beside the daily one; a release build never reads it.
function devPort() {
  if (build.dev !== true) return null;
  try { const p = require("./lib/devport.js"); return Number.isInteger(p) ? p : null; } catch (e) { return null; }
}
const BROKER_URL = `ws://localhost:${devPort() || 8017}`;
const RECONNECT_MS = 2000;
const REFUSED_RECONNECT_MAX_MS = 60000;

const GLOBAL = typeof globalThis !== "undefined" ? globalThis : this;
const recent = [];
function log(msg) {
  const line = `${new Date().toISOString().slice(11, 19)} ${msg}`;
  recent.push(line);
  if (recent.length > 50) recent.shift();
  try { console.log(`[Video Agent Bridge] ${msg}`); } catch (e) { /* noop */ }
}

function hostModule(name) {
  try { return require(name); } catch (e) { return null; }
}

const core = require("./lib/core.js")({ ppro: null, spec, log });
const pairing = require("./lib/pairing.js")({ uxp, core, os: hostModule("os"), fs: hostModule("fs"), crypto: GLOBAL.crypto });
const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const codeHash = require("./lib/codehash.js")({ uxp });
codeHash.start();
const handlers = require("./lib/handlers_ae.js")({
  codeHash: () => codeHash.value(),
  ae, core, fs: hostModule("fs"), version: VERSION, pluginId: PLUGIN_ID, build,
  // the category modules of ae.apply_ops / ae.query (lib/ops_<category>.js), in file-name order
  opsModules: [require("./lib/ops_effects.js"), require("./lib/ops_layers.js"), require("./lib/ops_project.js"), require("./lib/ops_properties.js"), require("./lib/ops_render.js"), require("./lib/ops_text.js"), require("./lib/ops_viewer.js")],
  actions: Object.keys(spec.actions).filter((n) => build.dev === true || !spec.actions[n].devOnly),
});
if (build.dev === true) handlers["ae.smoke"] = require("./lib/smoke_ae.js")({ ae, core })["ae.smoke"];

/* The request guard (actions.json "guard"): projectPrefix / project pin the open After Effects project by its file
   name; a request that names a Premiere sequence key is refused (After Effects has none). */
function guardProblem(guard) {
  if (guard === undefined || guard === null) return null;
  for (const k of ["sequence", "sequenceGuid", "projectGuid", "fingerprint"]) {
    if (guard[k] !== undefined && guard[k] !== null) return `guard.${k} is a Premiere key: After Effects requests take project or projectPrefix.`;
  }
  let file = "";
  try { file = ae.app.project && ae.app.project.file ? String(ae.app.project.file) : ""; } catch (e) { file = ""; }
  const name = file.replace(/^.*[\\/]/, "");
  if (typeof guard.projectPrefix === "string" && !name.startsWith(guard.projectPrefix)) {
    return `The open project is ${name ? `"${name}"` : "without a file path (never saved, or After Effects lost it: save it under a name)"}, not one starting with "${guard.projectPrefix}". Nothing was changed.`;
  }
  if (typeof guard.project === "string" && name !== guard.project) {
    return `The open project is ${name ? `"${name}"` : "without a file path (never saved, or After Effects lost it: save it under a name)"}, not "${guard.project}". Nothing was changed.`;
  }
  return null;
}

const state = { status: "starting", broker: null, refused: null, stuck: null };
let ws = null;
let pairedSock = null;
let refusals = 0;
let reconnectTimer = null;
let queue = Promise.resolve();

/* ---------- requests ---------- */

async function dispatch(msg) {
  const action = msg.action;
  const reply = { id: msg.id };
  const fail = (code, error, outcome, data) => {
    Object.assign(reply, { ok: false, error, code, outcome });
    if (data !== undefined) reply.data = data;
    return reply;
  };
  const aspec = typeof action === "string" && hasOwn(spec.actions, action) ? spec.actions[action] : null;
  if (!aspec || !hasOwn(handlers, action)) {
    return fail("UNKNOWN_ACTION", `Unknown action "${action}". Whitelist: ${Object.keys(handlers).join(", ")}`, "not_committed");
  }
  if (aspec.devOnly && build.dev !== true) {
    return fail("UNKNOWN_ACTION", `"${action}" only runs in a development build of the plugin.`, "not_committed");
  }
  const params = msg.params === undefined || msg.params === null ? {} : msg.params;
  const problems = core.checkParams(action, params);
  if (action !== "ae.ping") for (const p of core.checkGuardShape(msg.guard)) problems.push(p);
  if (problems.length) {
    return fail("BAD_PARAMS", `Bad params for ${action}: ${problems.join("; ")}`, "not_committed", { problems });
  }
  const guardWhy = action === "ae.ping" ? null : guardProblem(msg.guard);
  if (guardWhy) return fail(/Premiere key/.test(guardWhy) ? "BAD_PARAMS" : "PROJECT_MISMATCH", guardWhy, "not_committed");
  const ctx = { action, id: msg.id, sideEffects: 0, sideEffect() { this.sideEffects += 1; } };
  try {
    reply.ok = true;
    reply.data = await handlers[action](params, ctx);
    return reply;
  } catch (e) {
    delete reply.ok;
    return fail(core.codeOf(e), core.errorMessage(e), core.outcomeFor(e, ctx, aspec.kind),
      e && e.data !== undefined ? e.data : undefined);
  }
}

async function handleMessage(raw, sock) {
  let msg;
  try { msg = JSON.parse(raw); } catch (e) { return; }
  if (!msg || typeof msg !== "object" || !msg.id || !msg.action) return;
  let reply;
  try {
    reply = await dispatch(msg);
  } catch (e) {
    reply = { id: msg.id, ok: false, error: core.errorMessage(e), code: "INTERNAL", outcome: "unknown" };
  }
  log(reply.ok ? `${msg.action} ok` : `${msg.action} FAILED: ${reply.error}`);
  if (sock.readyState === WebSocket.OPEN) {
    try { sock.send(JSON.stringify(reply)); } catch (e) { log(`reply not sent: ${core.errorMessage(e)}`); }
  }
}

/* ---------- connection (the Premiere panel's pairing, without its UI) ---------- */

function brokerNotice(raw) {
  if (typeof raw !== "string" || raw.length > 4096 || raw.indexOf('"event"') < 0) return null;
  try {
    const m = JSON.parse(raw);
    return m && typeof m === "object" && typeof m.event === "string" && !m.id ? m : null;
  } catch (e) {
    return null;
  }
}

function retryDelay() {
  return refusals ? Math.min(RECONNECT_MS * 2 ** refusals, REFUSED_RECONNECT_MAX_MS) : RECONNECT_MS;
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  reconnectTimer = setTimeout(() => { reconnectTimer = null; connect(); }, retryDelay());
}

function failPairing(sock, reason) {
  log(`Pairing failed: ${reason}`);
  state.status = "unpaired";
  refusals += 1;
  try { sock.close(4401, "pairing failed"); } catch (e) { /* noop */ }
}

function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  let sock;
  try {
    sock = new WebSocket(BROKER_URL);
  } catch (e) {
    log(`Cannot open ${BROKER_URL}: ${core.errorMessage(e)}`);
    scheduleReconnect();
    return;
  }
  ws = sock;
  let pair = null;
  let refusedHere = false;
  const unproven = (what) => `the program on ${BROKER_URL} ${what}; nothing it sent was run`;

  sock.onopen = async () => {
    try {
      const found = await pairing.readToken();
      if (ws !== sock || sock.readyState !== WebSocket.OPEN) return;
      if (!found.token) { failPairing(sock, found.error); return; }
      pair = { token: found.token, nonce: pairing.newNonce(), brokerNonce: null };
      sock.send(JSON.stringify({ role: "panel", plugin: PLUGIN_ID, version: VERSION, auth: pairing.SCHEME, nonce: pair.nonce }));
    } catch (e) {
      log(`hello failed: ${core.errorMessage(e)}`);
    }
  };

  sock.onmessage = (evt) => {
    const notice = brokerNotice(evt.data);
    if (notice) {
      if (notice.event === "refused") {
        refusedHere = true;
        refusals += 1;
        state.refused = notice.error || notice.reason || "refused";
        log(`Refused by the broker: ${state.refused}`);
      } else if (notice.event === "challenge" && ws === sock) {
        if (!pair || pair.brokerNonce || notice.auth !== pairing.SCHEME || !pairing.validNonce(notice.nonce)) {
          failPairing(sock, unproven("sent a pairing challenge out of turn or malformed"));
          return;
        }
        pair.brokerNonce = notice.nonce;
        sock.send(JSON.stringify({ proof: pairing.proof(pair.token, "client", pair.nonce, pair.brokerNonce) }));
      } else if (notice.event === "registered" && ws === sock) {
        if (!pair || !pair.brokerNonce || !pairing.proofMatches(notice.proof, pair.token, "broker", pair.nonce, pair.brokerNonce)) {
          failPairing(sock, unproven("did not prove the pairing token"));
          return;
        }
        pair.token = null;
        pairedSock = sock;
        refusals = 0;
        state.refused = null;
        state.status = "connected";
        state.broker = typeof notice.broker === "string" ? notice.broker : null;
        log(`Connected to the broker ${state.broker || "?"}.`);
      }
      return;
    }
    if (pairedSock !== sock) {
      failPairing(sock, unproven("sent a request before proving the pairing token"));
      return;
    }
    queue = queue.then(() => handleMessage(evt.data, sock)).catch((e) => log(`queue error: ${core.errorMessage(e)}`));
  };

  sock.onclose = (evt) => {
    if (ws !== sock) return;
    if (pairedSock === sock) pairedSock = null;
    const code = evt ? evt.code : undefined;
    if (!refusedHere && code !== 4409 && code !== 4403 && code !== 4401) { refusals = 0; state.refused = null; }
    state.status = "disconnected";
    scheduleReconnect();
  };
  sock.onerror = () => { /* onclose follows */ };
}

/* The command shows nothing of its own (no panel): it logs the state, which UXP Developer Tool's log shows. */
try {
  uxp.entrypoints.setup({
    commands: {
      agentBridgeStatus: () => log(`status: ${state.status}${state.refused ? ` (${state.refused})` : ""}; broker ${state.broker || "-"}`),
    },
  });
} catch (e) {
  log(`entrypoints.setup failed: ${core.errorMessage(e)}`);
}

connect();
