/* ops_metadata.js: the metadata reads and ops of the whitelisted generic layer (see handlers_ops.js and ../../DEV_NOTES_0.8.md).
 * Reads: item.metadata (a project item's project metadata and XMP as XML strings, plus the project's columns and panel
 * metadata), item.c2pa (C2PAService.getManifest), markers.details (every marker's colour, target and url next to the
 * built-in fields), project.unique_id (UniqueSerializeable#getUniqueID of the project, the active sequence, an item),
 * properties.value (one custom property of the active sequence, read every way Properties offers).
 * Ops: item.set_metadata_field (one field of an item's project metadata or XMP, through Metadata.createSetProjectMetadataAction
 * / createSetXMPMetadataAction in the request's one transaction), metadata.add_field (Metadata.addPropertyToProjectMetadataSchema:
 * a direct call, not an undo step), properties.set_value / properties.clear_value (Properties#createSetValueAction /
 * createClearValueAction on the active sequence).
 * Why metadata.add_field is its own op: a direct op runs after the transaction, so a schema field added in the same
 * request would land after the Action that writes it. Add the field in one request, write it in the next; the two
 * ops share the conflict key schema:<name>, so one request holding both is refused.
 * Measured live (api_smoke, 27.1 b72, 9 Dec 2026): Metadata.getXMPMetadata / getProjectMetadata take the ProjectItem and
 * return strings (3922 / 9516 characters); Marker#getColor gives {red, green, blue, alpha} (0..1), getUrl / getTarget
 * strings; Properties.getProperties(sequence) with createSetValueAction(key, string, PERSISTENT) / createClearValueAction(key).
 * NOT measured: the argument forms of getProjectColumnsMetadata (tried with the item, the project, then none) and
 * getProjectPanelMetadata (the project, then none), createSetProjectMetadataAction's
 * third argument (the changed field's local name, as its ExtendScript ancestor setProjectMetadata took it),
 * addPropertyToProjectMetadataSchema(name, label, Metadata.METADATA_TYPE_*), and how UniqueSerializeable casts. A read
 * never fails because one of these is missing or refuses: its entry says available: false (or error) instead.
 * C2PAService.getManifest(filePath: string, withValidation: boolean) (Adobe's reference; live b72 a single argument was
 * "Not Enough Parameters"): synchronous, returns {manifest (a JSON string), manifestLocation} with
 * Constants.C2PAManifestLocation NONE 0 / EMBEDDED 1 / SIDE_CAR 2 / CLOUD 4. Called with the clip's media path; each
 * field read on its own (host objects JSON-print as {}); the JSON parsed only up to CAP characters.
 * Left out on purpose: Metadata.setProjectPanelMetadata (it replaces the Project panel's whole layout for the user; no
 * Action, so no undo, and nothing shows that writing the string getProjectPanelMetadata gave back restores the panel
 * exactly, so the bridge reads it only).
 * The XML is edited as text (no DOMParser here, and a lib module loads nothing): a small tokenizer finds the fields,
 * which are the direct children and the attributes of each top-level rdf:Description; broker/fake_parts/metadata.py
 * holds the same tokenizer, and the parity tests keep the two in step.
 * Live lesson (27.1 b72): objects fetched before a transaction are no longer valid after it, so every read-back walks
 * the project again and fetches the item (or the Properties object) anew.
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const projectLib = deps.projectLib;
  const BridgeError = core.BridgeError;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;

  const CAP = 200000;          // characters of an XML string / manifest a read returns (the rest: truncated: true)
  const MAX_FIELDS = 500;      // fields a read lists per XML (fieldCount has them all)
  const MAX_COLUMNS = 500;
  const PROJECT_PREFIX = "premierePrivateProjectMetaData";
  const NAME_RE = /^[A-Za-z_][A-Za-z0-9_.-]*$/;
  const QNAME_RE = /^([A-Za-z_][A-Za-z0-9_.-]*):([A-Za-z_][A-Za-z0-9_.-]*)$/;
  const KEY_RE = /^[A-Za-z0-9_.:-]{1,128}$/;
  const RESERVED_KEY = "AgentBridge.";  // the bridge's own sequence properties (restore points: handlers_markers.js)
  // a fixed map from the op's type to the Metadata constant: the name never comes from the request
  const SCHEMA_TYPES = { text: "METADATA_TYPE_TEXT", integer: "METADATA_TYPE_INTEGER", real: "METADATA_TYPE_REAL",
    boolean: "METADATA_TYPE_BOOLEAN" };
  const READERS = { project: "getProjectMetadata", xmp: "getXMPMetadata" };
  const SETTERS = { project: "createSetProjectMetadataAction", xmp: "createSetXMPMetadataAction" };

  const errText = (e) => core.errorMessage(e);

  /* ---------- the XML tokenizer (the same rules as broker/fake_parts/metadata.py) ---------- */

  const TOKEN_SRC = "<!--[\\s\\S]*?-->|<\\?[\\s\\S]*?\\?>|<!\\[CDATA\\[[\\s\\S]*?\\]\\]>|<![^>]*>|" +
    "<(/?)([A-Za-z_][A-Za-z0-9_.:-]*)((?:[ \\t\\r\\n]+[^ \\t\\r\\n=/>]+[ \\t\\r\\n]*=[ \\t\\r\\n]*(?:\"[^\"]*\"|'[^']*'))*)[ \\t\\r\\n]*(/?)>";
  const ATTR_SRC = "([^ \\t\\r\\n=/>]+)[ \\t\\r\\n]*=[ \\t\\r\\n]*(?:\"([^\"]*)\"|'([^']*)')";
  const ENTITY_RE = /&(lt|gt|amp|quot|apos|#[0-9]+|#x[0-9a-fA-F]+);/g;
  const ENTITIES = { lt: "<", gt: ">", amp: "&", quot: "\"", apos: "'" };

  function unescapeXml(s) {
    return s.replace(ENTITY_RE, (all, e) => {
      if (ENTITIES[e] !== undefined) return ENTITIES[e];
      const n = e[1] === "x" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      return n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : all;
    });
  }
  const escapeText = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const escapeAttr = (s) => escapeText(s).replace(/"/g, "&quot;").replace(/'/g, "&apos;")
    .replace(/\t/g, "&#9;").replace(/\n/g, "&#10;").replace(/\r/g, "&#13;");

  /* Elements as a tree: {name, start, attrsAt, attrs, openEnd, contentStart, contentEnd, end, selfClosing, other,
     children}; null when the tags do not balance. Comments, processing instructions, CDATA and doctypes are skipped
     (one inside an element marks it `other`: not a plain text value). */
  function parseXml(xml) {
    const re = new RegExp(TOKEN_SRC, "g");
    const top = { children: [] };
    const stack = [top];
    let m;
    while ((m = re.exec(xml)) !== null) {
      const parent = stack[stack.length - 1];
      if (m[2] === undefined) {
        parent.other = true;
        continue;
      }
      if (m[1] === "/") {
        if (m[3] || m[4] || stack.length === 1 || parent.name !== m[2]) return null;
        stack.pop();
        parent.contentEnd = m.index;
        parent.end = m.index + m[0].length;
        continue;
      }
      const el = { name: m[2], start: m.index, attrsAt: m.index + 1 + m[2].length, attrs: m[3] || "",
        openEnd: m.index + m[0].length, selfClosing: m[4] === "/", other: false, children: [] };
      parent.children.push(el);
      if (el.selfClosing) {
        el.contentStart = el.contentEnd = el.end = el.openEnd;
      } else {
        el.contentStart = el.openEnd;
        stack.push(el);
      }
    }
    return stack.length === 1 ? top.children : null;
  }

  /* An element's attributes: {name, value (unescaped), wsStart (where its leading white space starts), start, end,
     valueStart, valueEnd}, positions in the whole string. */
  function attrsOf(el) {
    const re = new RegExp(ATTR_SRC, "g");
    const out = [];
    let prev = 0;
    let m;
    while ((m = re.exec(el.attrs)) !== null) {
      const raw = m[2] !== undefined ? m[2] : m[3];
      const end = m.index + m[0].length;
      out.push({ name: m[1], value: unescapeXml(raw), wsStart: el.attrsAt + prev, start: el.attrsAt + m.index,
        end: el.attrsAt + end, valueStart: el.attrsAt + end - 1 - raw.length, valueEnd: el.attrsAt + end - 1 });
      prev = end;
    }
    return out;
  }

  /* The top-level rdf:Description elements (one inside a field's value is part of that value). */
  function descriptions(tree) {
    const out = [];
    const walk = (list) => {
      for (const el of list) {
        if (el.name === "rdf:Description") out.push(el);
        else walk(el.children);
      }
    };
    walk(tree);
    return out;
  }

  const isQName = (n) => QNAME_RE.test(n);
  const ARRAYS = { "rdf:Alt": "alt", "rdf:Seq": "seq", "rdf:Bag": "bag" };

  /* One field element: {kind: text | alt | seq | bag | struct, value (null for struct), el, li}. */
  function elementField(xml, el) {
    if (el.selfClosing) {
      return attrsOf(el).length ? { kind: "struct", value: null, el } : { kind: "text", value: "", el };
    }
    if (!el.children.length) {
      const text = xml.slice(el.contentStart, el.contentEnd);
      if (el.other || text.indexOf("<") >= 0) return { kind: "struct", value: null, el };
      return { kind: "text", value: unescapeXml(text), el };
    }
    const only = el.children.length === 1 ? el.children[0] : null;
    const outside = only ? xml.slice(el.contentStart, only.start) + xml.slice(only.end, el.contentEnd) : "x";
    if (only && !el.other && ARRAYS[only.name] && /^[ \t\r\n]*$/.test(outside) && only.children.length === 1) {
      const li = only.children[0];
      if (li.name === "rdf:li" && !li.selfClosing && !li.children.length && !li.other) {
        const text = xml.slice(li.contentStart, li.contentEnd);
        if (text.indexOf("<") < 0) return { kind: ARRAYS[only.name], value: unescapeXml(text), el, li };
      }
    }
    return { kind: "struct", value: null, el };
  }

  /* Every field of the XML: the attributes (not xmlns / rdf: / xml:) and the child elements of each top-level
     rdf:Description, in document order: {name, kind, value, ...where it is}. */
  function fieldsOf(xml, tree) {
    const out = [];
    for (const d of descriptions(tree)) {
      for (const a of attrsOf(d)) {
        if (!isQName(a.name) || /^(xmlns|rdf|xml):/.test(a.name)) continue;
        out.push({ name: a.name, kind: "attribute", value: a.value, attr: a, desc: d });
      }
      for (const c of d.children) {
        if (!isQName(c.name)) continue;
        out.push(Object.assign({ name: c.name, desc: d }, elementField(xml, c)));
      }
    }
    return out;
  }

  const listing = (fields) => fields.slice(0, MAX_FIELDS).map((f) => ({ name: f.name, kind: f.kind, value: f.value }));

  const splice = (s, from, to, text) => s.slice(0, from) + text + s.slice(to);

  function setField(xml, f, value) {
    if (f.kind === "attribute") return splice(xml, f.attr.valueStart, f.attr.valueEnd, escapeAttr(value));
    if (f.li) return splice(xml, f.li.contentStart, f.li.contentEnd, escapeText(value));
    if (f.el.selfClosing) {
      return splice(xml, f.el.start, f.el.end, `<${f.el.name}${f.el.attrs}>${escapeText(value)}</${f.el.name}>`);
    }
    return splice(xml, f.el.contentStart, f.el.contentEnd, escapeText(value));
  }

  function removeField(xml, f) {
    return f.kind === "attribute" ? splice(xml, f.attr.wsStart, f.attr.end, "") : splice(xml, f.el.start, f.el.end, "");
  }

  function declares(el, decl) {
    return attrsOf(el).some((a) => a.name === decl);
  }

  /* A new simple element just before the closing tag of the rdf:Description that declares the field's prefix (or the
     first one, when an outer element declares it); NOT_FOUND when nothing declares the prefix. */
  function insertField(xml, tree, q, value) {
    const decl = `xmlns:${q.prefix}`;
    const descs = descriptions(tree);
    let target = descs.find((d) => declares(d, decl)) || null;
    if (!target) {
      let declared = false;
      const walk = (list) => { for (const el of list) { if (declares(el, decl)) declared = true; walk(el.children); } };
      walk(tree);
      if (!declared) {
        throw new BridgeError("NOT_FOUND", `The XML declares no namespace prefix "${q.prefix}" (no ${decl}=...), so ` +
          `${q.qname} cannot be added; use a prefix the item's XML declares.`);
      }
      target = descs[0] || null;
    }
    if (!target) throw new BridgeError("UNSUPPORTED", "The XML has no rdf:Description to add the field to.");
    if (target.selfClosing) {
      throw new BridgeError("UNSUPPORTED", "The rdf:Description to add the field to is an empty element (<rdf:Description .../>).");
    }
    return splice(xml, target.contentEnd, target.contentEnd, `<${q.qname}>${escapeText(value)}</${q.qname}>`);
  }

  /* "prefix:name" as given; for the project schema a bare name means premierePrivateProjectMetaData:<name>. */
  function fieldName(schema, field) {
    shared.requireName(field, "field");
    let qname = field;
    if (schema === "project" && field.indexOf(":") < 0) qname = `${PROJECT_PREFIX}:${field}`;
    const m = QNAME_RE.exec(qname);
    if (!m) {
      throw shared.bad(`field "${field}" is not a field name: give prefix:name as the XML writes it (item.metadata lists ` +
        `them)${schema === "project" ? `, or a bare name for ${PROJECT_PREFIX}:<name>` : ""}`);
    }
    return { qname, prefix: m[1], local: m[2] };
  }

  /* ---------- reads of host strings ---------- */

  function capped(s) {
    return { text: s.length > CAP ? s.slice(0, CAP) : s, length: s.length, truncated: s.length > CAP };
  }

  // Constants.C2PAManifestLocation (Adobe's reference: NONE 0, EMBEDDED 1, SIDE_CAR 2, CLOUD 4), the build's own first
  const C2PA_LOCATIONS = { NONE: 0, EMBEDDED: 1, SIDE_CAR: 2, CLOUD: 4 };
  function c2paLocationName(v) {
    const table = tryGetSync(() => ppro.Constants.C2PAManifestLocation);
    for (const k of Object.keys(C2PA_LOCATIONS)) {
      const c = table ? tryGetSync(() => table[k]) : null;
      if ((c !== null && c !== undefined ? c : C2PA_LOCATIONS[k]) === v) return k;
    }
    return null;
  }

  const hasMetadata = (fn) => !!ppro.Metadata && core.isFn(ppro.Metadata, fn);

  /* An item's metadata XML as a read entry: {source, available, xml, length, truncated, parsed, fieldCount, fields, error}. */
  async function xmlEntry(schema, item) {
    const fn = READERS[schema];
    const out = { source: schema, available: false, xml: null, length: null, truncated: false, parsed: false,
      fieldCount: null, fields: null, error: null };
    if (!hasMetadata(fn)) {
      out.error = `Metadata.${fn} is not available on this Premiere build.`;
      return out;
    }
    out.available = true;
    let v;
    try { v = await ppro.Metadata[fn](item); } catch (e) { out.error = `Metadata.${fn}: ${errText(e)}`; return out; }
    if (typeof v !== "string") { out.error = `Metadata.${fn} returned ${v === null ? "null" : typeof v}, not a string`; return out; }
    const c = capped(v);
    Object.assign(out, { xml: c.text, length: c.length, truncated: c.truncated });
    const tree = parseXml(v);
    if (tree) {
      const fields = fieldsOf(v, tree);
      Object.assign(out, { parsed: true, fieldCount: fields.length, fields: listing(fields) });
    }
    return out;
  }

  /* A project-level metadata string (columns / panel), tried with the project item (when one is given: the
     ExtendScript ancestor of getProjectColumnsMetadata lived on ProjectItem), then the project, then no argument. A form
     that throws or answers something other than a string (27.1 b72 answers some wrong arguments with false) falls
     through to the next. */
  async function projectStringEntry(source, fn, project, item) {
    const out = { source, available: false, form: null, raw: null, length: null, truncated: false, format: null,
      columns: null, error: null };
    if (!hasMetadata(fn)) {
      out.error = `Metadata.${fn} is not available on this Premiere build.`;
      return out;
    }
    out.available = true;
    const forms = [["project", () => ppro.Metadata[fn](project)], ["none", () => ppro.Metadata[fn]()]];
    if (item) forms.unshift(["projectItem", () => ppro.Metadata[fn](item)]);
    let v;
    let got = false;
    for (const [form, call] of forms) {
      let r;
      try { r = await call(); } catch (e) { out.error = `Metadata.${fn}(${form}): ${errText(e)}`; continue; }
      if (typeof r !== "string") {
        out.error = `Metadata.${fn}(${form}) returned ${r === null ? "null" : typeof r}, not a string`;
        continue;
      }
      v = r;
      out.form = form;
      got = true;
      break;
    }
    if (!got) return out;
    out.error = null;
    const c = capped(v);
    Object.assign(out, { raw: c.text, length: c.length, truncated: c.truncated }, parseColumns(v));
    return out;
  }

  /* JSON: a list (or an object's first list) is the columns; XML and anything else: format only, the raw string stays. */
  function parseColumns(s) {
    const t = s.trim();
    if (t[0] === "{" || t[0] === "[") {
      let v;
      try { v = JSON.parse(t); } catch (e) { return { format: "text", columns: null }; }
      let list = Array.isArray(v) ? v : null;
      if (!list && v && typeof v === "object") list = Object.keys(v).map((k) => v[k]).find((x) => Array.isArray(x)) || null;
      return { format: "json", columns: list ? list.slice(0, MAX_COLUMNS) : null };
    }
    return { format: t[0] === "<" ? "xml" : "text", columns: null };
  }

  /* The XML an op edits, read strictly: UNSUPPORTED without the getter, INTERNAL when it fails. */
  async function readStrict(schema, item) {
    const fn = READERS[schema];
    if (!hasMetadata(fn)) throw new BridgeError("UNSUPPORTED", `Metadata.${fn} is not available on this Premiere build.`);
    let v;
    try { v = await ppro.Metadata[fn](item); } catch (e) {
      throw new BridgeError("INTERNAL", `[read] Metadata.${fn} failed: ${errText(e)}`);
    }
    if (typeof v !== "string") throw new BridgeError("INTERNAL", `[read] Metadata.${fn} returned ${typeof v}, not a string`);
    return v;
  }

  /* ---------- items ---------- */

  /* "bin/sub/name" -> the one project item (resolveClip's rules; a plain name is looked for anywhere). */
  async function itemEntry(project, ref, param) {
    shared.requireName(ref, param);
    const parts = ref.split("/");
    const name = parts.pop();
    if (name === "") throw shared.bad(`${param} "${ref}" ends in "/": name a project item, not a bin`);
    return projectLib.resolveClip(project, name, ref.indexOf("/") >= 0 ? shared.trimPath(parts.join("/")) : undefined);
  }

  const briefItem = (e) => ({ ref: projectLib.itemRef(e), name: e.clip.name, bin: e.binPath });

  /* The item again after a transaction: a fresh walk of the project, matched by projectLib.clipKey. */
  async function itemAgain(project, key) {
    for (const e of await projectLib.walkProject(project)) {
      if ((await projectLib.clipKey(e)) === key) return e;
    }
    return null;
  }

  /* ---------- markers ---------- */

  function colorOf(c) {
    if (c === null || c === undefined) return null;
    if (typeof c === "number" || typeof c === "string") return c;
    const v = {};
    for (const k of ["red", "green", "blue", "alpha"]) {
      const x = tryGetSync(() => c[k]);
      if (typeof x !== "number") return null;
      v[k] = x;
    }
    return v;
  }

  const textOrNull = (v) => (typeof v === "string" ? v : null);

  /* The sequence a read names (guid or exact name), or the active one. */
  async function sequenceFor(p, ctx) {
    if (typeof p.sequence !== "string") return (await core.requireSequence(ctx)).sequence;
    shared.requireName(p.sequence, "sequence");
    const project = await core.requireProject(ctx);
    const all = (await project.getSequences()) || [];
    let hits = all.filter((s) => core.readGuid(s) === p.sequence);
    if (!hits.length) hits = all.filter((s) => tryGetSync(() => s.name) === p.sequence);
    if (!hits.length) throw new BridgeError("NOT_FOUND", `No sequence with guid or name "${p.sequence}" in this project.`);
    if (hits.length > 1) throw new BridgeError("AMBIGUOUS", `${hits.length} sequences are named "${p.sequence}": pass its guid.`);
    return hits[0];
  }

  /* ---------- unique ids ---------- */

  async function uniqueIdOf(obj) {
    const U = ppro.UniqueSerializeable;
    const out = { available: false, uniqueId: null, form: null, error: null };
    if (!U) {
      out.error = "UniqueSerializeable is not available on this Premiere build.";
      return out;
    }
    for (const form of ["queryCast", "cast"]) {  // a fixed list of the class's own casts
      if (!core.isFn(U, form)) continue;
      let u;
      try { u = await U[form](obj); } catch (e) { out.error = `UniqueSerializeable.${form}: ${errText(e)}`; continue; }
      if (!u || !core.isFn(u, "getUniqueID")) continue;
      try {
        const id = await u.getUniqueID();
        return { available: true, uniqueId: id === null || id === undefined ? null : String(id), form, error: null };
      } catch (e) {
        out.error = `UniqueSerializeable#getUniqueID: ${errText(e)}`;
      }
    }
    if (!out.error) out.error = "not a UniqueSerializeable (no cast gave one)";
    return out;
  }

  /* ---------- properties ---------- */

  function checkKey(key) {
    shared.requireName(key, "key");
    if (!KEY_RE.test(key)) throw shared.bad(`key "${key}" must be 1-128 characters of A-Z a-z 0-9 _ . : -`);
    if (key.indexOf(RESERVED_KEY) === 0) {
      throw shared.bad(`key "${key}": keys starting with ${RESERVED_KEY} belong to the bridge (restore points)`);
    }
    return key;
  }

  /* The sequence's Properties object, fetched now (never one from before a transaction). */
  async function propertiesOf(sequence) {
    if (!ppro.Properties || !core.isFn(ppro.Properties, "getProperties")) {
      throw new BridgeError("UNSUPPORTED", "Properties.getProperties is not available on this Premiere build.");
    }
    let p;
    try { p = await ppro.Properties.getProperties(sequence); } catch (e) {
      throw new BridgeError("INTERNAL", `[read] the sequence's Properties could not be read: ${errText(e)}`);
    }
    if (!p) throw new BridgeError("INTERNAL", "[read] Properties.getProperties returned nothing");
    return p;
  }

  async function propertyNow(props, key) {
    const has = await tryGet(() => props.hasValue(key));
    if (has !== true) return { present: has === false ? false : null, value: null };
    const v = await tryGet(() => props.getValue(key));
    return { present: true, value: v === null ? null : String(v) };
  }

  function persistenceOf(persistent) {
    const t = ppro.Constants && ppro.Constants.PropertyType;
    let v = t ? tryGetSync(() => (persistent ? t.PERSISTENT : t.NON_PERSISTENT)) : null;
    if (v === null && ppro.Properties) {
      v = tryGetSync(() => (persistent ? ppro.Properties.PROPERTY_PERSISTENT : ppro.Properties.PROPERTY_NON_PERSISTENT));
    }
    if (v === null) {
      throw new BridgeError("UNSUPPORTED", "Constants.PropertyType (or Properties.PROPERTY_*) is not available on this Premiere build.");
    }
    return v;
  }

  /* ---------- the schema ---------- */

  /* Whether getProjectColumnsMetadata lists `name` (as a whole word); null when it cannot be read. */
  async function inSchema(project, name) {
    const e = await projectStringEntry("columns", "getProjectColumnsMetadata", project);
    if (e.raw === null) return null;
    const esc = name.replace(/[.*+?^${}()|[\]\\-]/g, "\\$&");
    return new RegExp(`(^|[^A-Za-z0-9_.-])${esc}($|[^A-Za-z0-9_.-])`).test(e.raw);
  }

  /* ---------- the table ---------- */

  return {
    ops: {
      "item.set_metadata_field": {
        needs: "project",
        async plan(env, op) {
          const schema = op.schema;
          const remove = op.remove === true;
          if (remove && typeof op.value === "string") throw shared.bad("Give value or remove: true, not both.");
          if (!remove && typeof op.value !== "string") throw shared.bad("value is required (or remove: true to take the field out).");
          if (remove && op.insert === true) throw shared.bad("insert and remove: give one of them.");
          const q = fieldName(schema, op.field);
          if (!hasMetadata(SETTERS[schema])) {
            throw new BridgeError("UNSUPPORTED", `Metadata.${SETTERS[schema]} is not available on this Premiere build.`);
          }
          const project = env.project;
          const entry = await itemEntry(project, op.item, "item");
          const key = await projectLib.clipKey(entry);
          const xml = await readStrict(schema, entry.item);
          const tree = parseXml(xml);
          if (!tree) {
            throw new BridgeError("PRECONDITION_FAILED", `The item's ${schema} metadata could not be parsed (its tags do not ` +
              "balance); nothing was changed.");
          }
          const fields = fieldsOf(xml, tree);
          const hits = fields.filter((f) => f.name === q.qname);
          if (hits.length > 1) {
            throw new BridgeError("AMBIGUOUS", `${hits.length} fields are called ${q.qname} in the item's ${schema} metadata ` +
              "(several rdf:Description elements); nothing was changed.");
          }
          const hit = hits[0] || null;
          let next;
          if (hit) {
            if (hit.kind === "struct") {
              throw new BridgeError("UNSUPPORTED", `${q.qname} is a structured property (nested elements), not one value; ` +
                "only text, attribute and single-item rdf:Alt / Seq / Bag fields are written.");
            }
            next = remove ? removeField(xml, hit) : setField(xml, hit, op.value);
          } else if (remove) {
            throw new BridgeError("NOT_FOUND", `No field ${q.qname} in the item's ${schema} metadata: nothing to remove.`);
          } else if (op.insert !== true) {
            throw new BridgeError("NOT_FOUND", `No field ${q.qname} in the item's ${schema} metadata (fields: ` +
              `${fields.slice(0, 40).map((f) => f.name).join(", ") || "none"}). insert: true adds it` +
              (schema === "project" ? "; a field of your own must be in the project's metadata schema first (metadata.add_field)." : "."),
            { data: { fields: listing(fields).slice(0, 100) } });
          } else {
            next = insertField(xml, tree, q, op.value);
          }
          const keys = [[`metadata:${key}:${schema}`, "*"]];
          if (schema === "project") keys.push([`schema:${q.local}`, `item:${key}`]);
          const item = entry.item;
          return {
            target: { item: projectLib.itemRef(entry), schema, field: q.qname }, keys,
            before: { present: !!hit, value: hit ? hit.value : null }, after: { present: !remove, value: remove ? null : op.value },
            // createSetProjectMetadataAction(item, xml, [the changed field's local name]); createSetXMPMetadataAction(item, xml)
            build: () => (schema === "project" ? ppro.Metadata.createSetProjectMetadataAction(item, next, [q.local])
              : ppro.Metadata.createSetXMPMetadataAction(item, next)),
            async readBack() {
              const now = await itemAgain(project, key);
              if (!now) return { readBack: { found: false }, verified: false };
              const got = await readStrict(schema, now.item);
              const t = parseXml(got);
              if (!t) return { readBack: { parsed: false }, verified: false };
              const found = fieldsOf(got, t).filter((f) => f.name === q.qname);
              const one = found.length === 1 ? found[0] : null;
              const readBack = { present: found.length > 0, value: one ? one.value : null };
              if (found.length > 1) readBack.count = found.length;
              return { readBack, verified: remove ? found.length === 0 : !!one && one.value === op.value };
            },
          };
        },
      },

      "metadata.add_field": {
        needs: "project",
        direct: true,
        async plan(env, op) {
          if (!NAME_RE.test(String(op.name))) {
            throw shared.bad(`name "${op.name}" is not a field name (a letter or _, then letters, digits, _ . -)`);
          }
          const label = typeof op.label === "string" && op.label !== "" ? op.label : op.name;
          const type = op.type || "text";
          if (!hasMetadata("addPropertyToProjectMetadataSchema")) {
            throw new BridgeError("UNSUPPORTED", "Metadata.addPropertyToProjectMetadataSchema is not available on this Premiere build.");
          }
          const constant = tryGetSync(() => ppro.Metadata[SCHEMA_TYPES[type]]);
          if (constant === null) {
            throw new BridgeError("UNSUPPORTED", `Metadata.${SCHEMA_TYPES[type]} is not available on this Premiere build.`);
          }
          const project = env.project;
          const before = await inSchema(project, op.name);
          let returned = null;
          return {
            target: { field: `${PROJECT_PREFIX}:${op.name}`, label, type }, keys: [[`schema:${op.name}`, "*"]],
            before: { present: before }, after: { present: true },
            async run() {
              if (before === true) return;  // already in the schema: nothing to add
              returned = await ppro.Metadata.addPropertyToProjectMetadataSchema(op.name, label, constant);
              if (returned === false) {
                // nothing was added: live b72 (10 Dec 2026) returned false for a name an earlier run had added
                throw new BridgeError("TRANSACTION_FAILED", "Metadata.addPropertyToProjectMetadataSchema returned false: " +
                  "nothing was added (Premiere 27.1 answers false for a name the schema already holds).",
                  { outcome: "not_committed" });
              }
            },
            async readBack() {
              const present = await inSchema(project, op.name);
              return { readBack: { present, returned }, verified: present === true || (present === null && returned === true) };
            },
          };
        },
      },

      "properties.set_value": {
        needs: "sequence",
        async plan(env, op) {
          const key = checkKey(op.key);
          const persistent = op.persistent !== false;
          const props = await propertiesOf(env.sequence);
          if (!core.isFn(props, "createSetValueAction")) {
            throw new BridgeError("UNSUPPORTED", "Properties#createSetValueAction is not available on this Premiere build.");
          }
          const type = persistenceOf(persistent);
          return {
            target: { sequence: env.sequence.name, key }, keys: [[`property:${key}`, "value"]],
            before: await propertyNow(props, key), after: { present: true, value: op.value, persistent },
            build: () => props.createSetValueAction(key, op.value, type),
            async readBack() {
              const now = await propertyNow(await propertiesOf(env.sequence), key);
              return { readBack: now, verified: now.present === true && now.value === op.value };
            },
          };
        },
      },

      "properties.clear_value": {
        needs: "sequence",
        removes: true,
        async plan(env, op) {
          const key = checkKey(op.key);
          const props = await propertiesOf(env.sequence);
          if (!core.isFn(props, "createClearValueAction")) {
            throw new BridgeError("UNSUPPORTED", "Properties#createClearValueAction is not available on this Premiere build.");
          }
          const before = await propertyNow(props, key);
          if (before.present !== true) {
            throw new BridgeError("NOT_FOUND", `The sequence has no custom property "${key}": nothing to clear.`);
          }
          return {
            target: { sequence: env.sequence.name, key }, keys: [[`property:${key}`, "*"]],
            before, after: { present: false, value: null },
            build: () => props.createClearValueAction(key),
            async readBack() {
              const now = await propertyNow(await propertiesOf(env.sequence), key);
              return { readBack: now, verified: now.present === false };
            },
          };
        },
      },
    },

    queries: {
      "item.metadata": async (p, ctx) => {
        const project = await core.requireProject(ctx);
        const entry = await itemEntry(project, p.item, "item");
        const entries = [
          await xmlEntry("project", entry.item),
          await xmlEntry("xmp", entry.item),
          await projectStringEntry("columns", "getProjectColumnsMetadata", project, entry.item),
          await projectStringEntry("panel", "getProjectPanelMetadata", project),
        ];
        return { what: "item.metadata", clip: briefItem(entry), count: entries.length, entries };
      },

      "item.c2pa": async (p, ctx) => {
        const project = await core.requireProject(ctx);
        const entry = await itemEntry(project, p.item, "item");
        const withValidation = p.withValidation === true;
        const out = Object.assign(briefItem(entry), { available: false, withValidation, present: false,
          manifestLocation: null, locationName: null, manifest: null, length: null, truncated: false, format: null,
          parsed: null, parseError: null, error: null });
        const svc = ppro.C2PAService;
        if (!svc || !core.isFn(svc, "getManifest")) return { what: "item.c2pa", clip: out };
        out.available = true;
        const path = entry.clip ? await tryGet(() => entry.clip.getMediaFilePath()) : null;
        if (typeof path !== "string" || path === "") {
          out.error = "the item has no media file path: C2PAService.getManifest was not called";
          return { what: "item.c2pa", clip: out };
        }
        let r;
        try {
          // getManifest(filePath, withValidation): synchronous per Adobe's reference; a Promise is awaited all the same
          r = svc.getManifest(path, withValidation);
          if (r && typeof r.then === "function") r = await r;
        } catch (e) {
          out.error = `C2PAService.getManifest: ${errText(e)}`;
          return { what: "item.c2pa", clip: out };
        }
        const text = typeof r === "string" ? r : tryGetSync(() => r.manifest);
        const loc = typeof r === "string" ? null : tryGetSync(() => r.manifestLocation);
        if (typeof loc === "number") {
          out.manifestLocation = loc;
          out.locationName = c2paLocationName(loc);
        }
        if (typeof text === "string" && text !== "") {
          const c = capped(text);
          Object.assign(out, { present: true, manifest: c.text, length: c.length, truncated: c.truncated,
            format: parseColumns(text).format });
          if (c.truncated) {
            out.parseError = `the manifest is ${c.length} characters, more than ${CAP}: not parsed`;
          } else if (out.format === "json") {
            try { out.parsed = JSON.parse(text); } catch (e) { out.parseError = `not JSON: ${errText(e)}`; }
          } else {
            out.parseError = "not JSON";
          }
        }
        return { what: "item.c2pa", clip: out };
      },

      "markers.details": async (p, ctx) => {
        if (typeof p.item === "string" && typeof p.sequence === "string") throw shared.bad("give sequence or item, not both");
        let list;
        let owner;
        if (typeof p.item === "string") {
          // a project item's own markers (clip markers): Markers.getMarkers(ClipProjectItem)
          const project = await core.requireProject(ctx);
          const entry = await itemEntry(project, p.item, "item");
          let obj;
          try { obj = await ppro.Markers.getMarkers(entry.clip || entry.item); } catch (e) {
            throw new BridgeError("INTERNAL", `[read] could not read the markers of "${projectLib.itemRef(entry)}": ${errText(e)}`);
          }
          list = ((obj && obj.getMarkers()) || []).map((m) => ({ m, d: shared.describeMarker(m) }));
          list.sort((a, b) => (a.d.start || 0) - (b.d.start || 0));
          owner = { clip: briefItem(entry) };
        } else {
          const sequence = await sequenceFor(p, ctx);
          list = (await shared.readMarkers(sequence)).list;
          owner = { sequence: sequence.name };
        }
        const markers = [];
        for (const h of list) {
          markers.push(Object.assign({}, h.d, {
            color: colorOf(await tryGet(() => h.m.getColor())),
            target: textOrNull(await tryGet(() => h.m.getTarget())),
            url: textOrNull(await tryGet(() => h.m.getUrl())),
          }));
        }
        return Object.assign({ what: "markers.details" }, owner, { count: markers.length, markers });
      },

      "project.unique_id": async (p, ctx) => {
        const project = await core.requireProject(ctx);
        const entry = typeof p.item === "string" ? await itemEntry(project, p.item, "item") : null;
        const entries = [Object.assign({ object: "project", name: project.name }, await uniqueIdOf(project))];
        const seq = await tryGet(() => project.getActiveSequence());
        if (seq) entries.push(Object.assign({ object: "sequence", name: seq.name }, await uniqueIdOf(seq)));
        if (entry) entries.push(Object.assign({ object: "item", name: projectLib.itemRef(entry) }, await uniqueIdOf(entry.item)));
        return { what: "project.unique_id", count: entries.length, entries };
      },

      "properties.value": async (p, ctx) => {
        const key = checkKey(p.key);
        const { sequence } = await core.requireSequence(ctx);
        const props = await propertiesOf(sequence);
        const now = await propertyNow(props, key);
        const row = { key, present: now.present, value: now.value, asBool: null, asFloat: null, asInt: null };
        if (now.present === true) {
          const b = await tryGet(() => props.getValueAsBool(key));
          const f = await tryGet(() => props.getValueAsFloat(key));
          const i = await tryGet(() => props.getValueAsInt(key));
          row.asBool = typeof b === "boolean" ? b : null;
          row.asFloat = typeof f === "number" && isFinite(f) ? f : null;
          row.asInt = typeof i === "number" && isFinite(i) ? i : null;
        }
        return { what: "properties.value", sequence: sequence.name, count: 1, entries: [row] };
      },
    },
  };
};
