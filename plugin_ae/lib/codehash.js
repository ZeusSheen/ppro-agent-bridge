/*
 * codehash: the plugin's own code fingerprint, as ppro_bridge/panelhash.py computes it (AE_FIXED_FILES): FNV-1a 32,
 * lowercase 8-hex, over main.js, manifest.json and every lib/*.js, sorted by relative POSIX path, each file as
 * `relpath + NUL + bytes + NUL`. ping reports it, so the broker's devloader can tell this panel already runs a
 * folder's code and need not be loaded again.
 * Factory module.   deps: { uxp, log? }  ->  { start(), value() }
 */
module.exports = function (deps) {
  const FIXED = ["main.js", "manifest.json"];
  const ZERO = [0];

  function utf8Bytes(s) {
    const out = [];
    for (const ch of String(s)) {
      const c = ch.codePointAt(0);
      if (c < 0x80) out.push(c);
      else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 63));
      else if (c < 0x10000) out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
      else out.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    }
    return out;
  }
  function fnv(h, bytes) {
    for (let i = 0; i < bytes.length; i++) {
      h ^= bytes[i];
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h >>> 0;
  }

  async function compute() {
    const storage = deps.uxp && deps.uxp.storage;
    const lfs = storage && storage.localFileSystem;
    if (!lfs || typeof lfs.getPluginFolder !== "function") return null;
    const binary = storage.formats && storage.formats.binary;
    const folder = await lfs.getPluginFolder();
    const top = Array.from((await folder.getEntries()) || []);
    const files = [];
    for (const name of FIXED) {
      const e = top.find((x) => x && x.name === name && x.isFile);
      if (!e) return null;
      files.push({ rel: name, entry: e });
    }
    const lib = top.find((x) => x && x.name === "lib" && x.isFolder);
    if (lib) {
      for (const e of Array.from((await lib.getEntries()) || [])) {
        if (e && e.isFile && /\.js$/.test(e.name)) files.push({ rel: `lib/${e.name}`, entry: e });
      }
    }
    files.sort((a, b) => (a.rel < b.rel ? -1 : a.rel > b.rel ? 1 : 0));
    let h = 0x811c9dc5;
    for (const f of files) {
      const data = await f.entry.read({ format: binary });
      if (data === null || data === undefined || typeof data === "string") return null;
      h = fnv(h, utf8Bytes(f.rel));
      h = fnv(h, ZERO);
      h = fnv(h, new Uint8Array(data));
      h = fnv(h, ZERO);
    }
    return ("00000000" + h.toString(16)).slice(-8);
  }

  let promise = null;
  let current;  // undefined until computed; null when it could not be
  return {
    start() {
      if (!promise) {
        promise = Promise.resolve().then(compute).then((v) => { current = v || null; return current; },
          (e) => { current = null; if (deps.log) deps.log(`codeHash unavailable: ${e && e.message ? e.message : e}`); return null; });
      }
      return promise;
    },
    value() { return current === undefined ? null : current; },
  };
};
