"""The metadata reads and ops of the fake panel (plugin/lib/ops_metadata.js).

The XML tokenizer and the field rules are the panel module's, line for line (tests/test_ops_metadata.py runs both on
the same requests and compares the replies): fields are the attributes and the child elements of each top-level
rdf:Description; text / attribute / single-item rdf:Alt / Seq / Bag fields are written, a structured one is not.

State of its own, made lazily (fake_panel.reset() drops it; a read never stores a default):
  item["metadataXml"]   {"project": xml, "xmp": xml} on an item dict of STATE["items"], once an op wrote it; until
                        then the default XML (project_xml / xmp_xml below, the same text as tests/panel/mocks.js)
  metadata_schema       fields metadata.add_field added: [{"name", "label", "type"}]
  c2pa_manifests        item name -> manifest string (default none: getManifest answers "")
  c2pa_absent           True: a build without C2PAService
The active sequence's custom properties live in STATE["sequence"]["props"], where the fake's restore points keep theirs.
"""

import json
import re

fp = None  # the fake panel module, set by fake_panel.merge_parts

CAP = 200000
MAX_FIELDS = 500
MAX_COLUMNS = 500
PROJECT_PREFIX = "premierePrivateProjectMetaData"
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
QNAME_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_.-]*):([A-Za-z_][A-Za-z0-9_.-]*)")
KEY_RE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
RESERVED_KEY = "AgentBridge."

TOKEN_RE = re.compile(
    r"<!--[\s\S]*?-->|<\?[\s\S]*?\?>|<!\[CDATA\[[\s\S]*?\]\]>|<![^>]*>|"
    r"<(/?)([A-Za-z_][A-Za-z0-9_.:-]*)((?:[ \t\r\n]+[^ \t\r\n=/>]+[ \t\r\n]*=[ \t\r\n]*(?:\"[^\"]*\"|'[^']*'))*)"
    r"[ \t\r\n]*(/?)>")
ATTR_RE = re.compile(r"([^ \t\r\n=/>]+)[ \t\r\n]*=[ \t\r\n]*(?:\"([^\"]*)\"|'([^']*)')")
ENTITY_RE = re.compile(r"&(lt|gt|amp|quot|apos|#[0-9]+|#x[0-9a-fA-F]+);")
ENTITIES = {"lt": "<", "gt": ">", "amp": "&", "quot": "\"", "apos": "'"}
ARRAYS = {"rdf:Alt": "alt", "rdf:Seq": "seq", "rdf:Bag": "bag"}
WS_ONLY = re.compile(r"[ \t\r\n]*")

# The default XML of an item: the same text as tests/panel/mocks.js (metadata block).
PROJECT_XML = (
    '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
    ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
    '  <rdf:Description rdf:about="" '
    'xmlns:premierePrivateProjectMetaData="http://ns.adobe.com/premierePrivateProjectMetaData/1.0/">\n'
    '   <premierePrivateProjectMetaData:Column.Intrinsic.Name>{name}</premierePrivateProjectMetaData:Column.Intrinsic.Name>\n'
    '   <premierePrivateProjectMetaData:Column.PropertyText.Comment></premierePrivateProjectMetaData:Column.PropertyText.Comment>\n'
    '  </rdf:Description>\n'
    ' </rdf:RDF>\n'
    '</x:xmpmeta>\n'
    '<?xpacket end="w"?>')
XMP_XML = (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
    ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
    '  <rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
    'xmlns:xmpDM="http://ns.adobe.com/xmp/1.0/DynamicMedia/" xmp:CreatorTool="Video Agent Bridge harness">\n'
    '   <dc:title>\n'
    '    <rdf:Alt>\n'
    '     <rdf:li xml:lang="x-default">{name}</rdf:li>\n'
    '    </rdf:Alt>\n'
    '   </dc:title>\n'
    '   <dc:format>video/mp4</dc:format>\n'
    '   <xmpDM:logComment/>\n'
    '   <xmpDM:Tracks>\n'
    '    <rdf:Bag>\n'
    '     <rdf:li rdf:parseType="Resource"><xmpDM:trackName>Markers</xmpDM:trackName></rdf:li>\n'
    '    </rdf:Bag>\n'
    '   </xmpDM:Tracks>\n'
    '  </rdf:Description>\n'
    ' </rdf:RDF>\n'
    '</x:xmpmeta>')
BASE_COLUMNS = [{"ColumnName": "Name", "ColumnID": "Column.Intrinsic.Name", "ColumnType": "string"},
                {"ColumnName": "Comment", "ColumnID": "Column.PropertyText.Comment", "ColumnType": "string"}]
PANEL_XML = ('<?xml version="1.0" encoding="UTF-8"?>\n<PremiereData Version="1"><ProjectPanel>'
             '<Column Name="Name" Width="200"/><Column Name="Comment" Width="120"/></ProjectPanel></PremiereData>')
# Marker#getColor by colour index: index 0 as measured (api_smoke, 27.1 b72); the others NOT measured (mocks.js has the same)
COLORS = [{"red": 0.4431372582912445, "green": 0.5254902243614197, "blue": 0.21568627655506134, "alpha": 1},
          {"red": 0.8, "green": 0.2, "blue": 0.2, "alpha": 1}, {"red": 0.6, "green": 0.3, "blue": 0.8, "alpha": 1},
          {"red": 0.9, "green": 0.5, "blue": 0.1, "alpha": 1}, {"red": 0.9, "green": 0.8, "blue": 0.2, "alpha": 1},
          {"red": 1, "green": 1, "blue": 1, "alpha": 1}, {"red": 0.2, "green": 0.4, "blue": 0.9, "alpha": 1},
          {"red": 0.2, "green": 0.8, "blue": 0.8, "alpha": 1}]


def _bad(message):
    return fp.Coded("BAD_PARAMS", message)


def _require_name(value, param):
    if not isinstance(value, str) or value == "":
        raise _bad(f"{param} must not be empty")
    return value


# ---------------------------------------------------------------- the XML tokenizer (ops_metadata.js's rules)

def unescape_xml(s):
    def one(m):
        e = m.group(1)
        if e in ENTITIES:
            return ENTITIES[e]
        n = int(e[2:], 16) if e[1] == "x" else int(e[1:], 10)
        return chr(n) if 0 < n <= 0x10FFFF else m.group(0)
    return ENTITY_RE.sub(one, s)


def escape_text(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def escape_attr(s):
    return (escape_text(s).replace('"', "&quot;").replace("'", "&apos;")
            .replace("\t", "&#9;").replace("\n", "&#10;").replace("\r", "&#13;"))


def parse_xml(xml):
    """Elements as a tree (dicts with the panel's keys), or None when the tags do not balance."""
    top = {"children": [], "other": False}
    stack = [top]
    for m in TOKEN_RE.finditer(xml):
        parent = stack[-1]
        if m.group(2) is None:
            parent["other"] = True
            continue
        if m.group(1) == "/":
            if m.group(3) or m.group(4) or len(stack) == 1 or parent.get("name") != m.group(2):
                return None
            stack.pop()
            parent["contentEnd"] = m.start()
            parent["end"] = m.end()
            continue
        el = {"name": m.group(2), "start": m.start(), "attrsAt": m.start() + 1 + len(m.group(2)),
              "attrs": m.group(3) or "", "openEnd": m.end(), "selfClosing": m.group(4) == "/", "other": False,
              "children": []}
        parent["children"].append(el)
        if el["selfClosing"]:
            el["contentStart"] = el["contentEnd"] = el["end"] = el["openEnd"]
        else:
            el["contentStart"] = el["openEnd"]
            stack.append(el)
    return top["children"] if len(stack) == 1 else None


def attrs_of(el):
    out, prev = [], 0
    for m in ATTR_RE.finditer(el["attrs"]):
        raw = m.group(2) if m.group(2) is not None else m.group(3)
        end = m.end()
        at = el["attrsAt"]
        out.append({"name": m.group(1), "value": unescape_xml(raw), "wsStart": at + prev, "start": at + m.start(),
                    "end": at + end, "valueStart": at + end - 1 - len(raw), "valueEnd": at + end - 1})
        prev = end
    return out


def descriptions(tree):
    out = []

    def walk(items):
        for el in items:
            if el["name"] == "rdf:Description":
                out.append(el)
            else:
                walk(el["children"])
    walk(tree)
    return out


def _is_qname(n):
    return QNAME_RE.fullmatch(n) is not None


def element_field(xml, el):
    if el["selfClosing"]:
        return {"kind": "struct", "value": None, "el": el} if attrs_of(el) else {"kind": "text", "value": "", "el": el}
    if not el["children"]:
        text = xml[el["contentStart"]:el["contentEnd"]]
        if el["other"] or "<" in text:
            return {"kind": "struct", "value": None, "el": el}
        return {"kind": "text", "value": unescape_xml(text), "el": el}
    only = el["children"][0] if len(el["children"]) == 1 else None
    outside = (xml[el["contentStart"]:only["start"]] + xml[only["end"]:el["contentEnd"]]) if only else "x"
    if (only and not el["other"] and only["name"] in ARRAYS and WS_ONLY.fullmatch(outside)
            and len(only["children"]) == 1):
        li = only["children"][0]
        if li["name"] == "rdf:li" and not li["selfClosing"] and not li["children"] and not li["other"]:
            text = xml[li["contentStart"]:li["contentEnd"]]
            if "<" not in text:
                return {"kind": ARRAYS[only["name"]], "value": unescape_xml(text), "el": el, "li": li}
    return {"kind": "struct", "value": None, "el": el}


def fields_of(xml, tree):
    out = []
    for d in descriptions(tree):
        for a in attrs_of(d):
            if not _is_qname(a["name"]) or re.match(r"(xmlns|rdf|xml):", a["name"]):
                continue
            out.append({"name": a["name"], "kind": "attribute", "value": a["value"], "attr": a, "desc": d})
        for c in d["children"]:
            if not _is_qname(c["name"]):
                continue
            out.append(dict({"name": c["name"], "desc": d}, **element_field(xml, c)))
    return out


def listing(fields):
    return [{"name": f["name"], "kind": f["kind"], "value": f["value"]} for f in fields[:MAX_FIELDS]]


def _splice(s, a, b, text):
    return s[:a] + text + s[b:]


def set_field(xml, f, value):
    if f["kind"] == "attribute":
        return _splice(xml, f["attr"]["valueStart"], f["attr"]["valueEnd"], escape_attr(value))
    if f.get("li"):
        return _splice(xml, f["li"]["contentStart"], f["li"]["contentEnd"], escape_text(value))
    el = f["el"]
    if el["selfClosing"]:
        return _splice(xml, el["start"], el["end"], f"<{el['name']}{el['attrs']}>{escape_text(value)}</{el['name']}>")
    return _splice(xml, el["contentStart"], el["contentEnd"], escape_text(value))


def remove_field(xml, f):
    if f["kind"] == "attribute":
        return _splice(xml, f["attr"]["wsStart"], f["attr"]["end"], "")
    return _splice(xml, f["el"]["start"], f["el"]["end"], "")


def _declares(el, decl):
    return any(a["name"] == decl for a in attrs_of(el))


def insert_field(xml, tree, q, value):
    decl = f"xmlns:{q['prefix']}"
    descs = descriptions(tree)
    target = next((d for d in descs if _declares(d, decl)), None)
    if target is None:
        found = []

        def walk(items):
            for el in items:
                if _declares(el, decl):
                    found.append(el)
                walk(el["children"])
        walk(tree)
        if not found:
            raise fp.Coded("NOT_FOUND", f'The XML declares no namespace prefix "{q["prefix"]}" (no {decl}=...), so '
                                        f"{q['qname']} cannot be added; use a prefix the item's XML declares.")
        target = descs[0] if descs else None
    if target is None:
        raise fp.Coded("UNSUPPORTED", "The XML has no rdf:Description to add the field to.")
    if target["selfClosing"]:
        raise fp.Coded("UNSUPPORTED", "The rdf:Description to add the field to is an empty element (<rdf:Description .../>).")
    at = target["contentEnd"]
    return _splice(xml, at, at, f"<{q['qname']}>{escape_text(value)}</{q['qname']}>")


def field_name(schema, field):
    _require_name(field, "field")
    qname = field
    if schema == "project" and ":" not in field:
        qname = f"{PROJECT_PREFIX}:{field}"
    m = QNAME_RE.fullmatch(qname)
    if not m:
        tail = f", or a bare name for {PROJECT_PREFIX}:<name>" if schema == "project" else ""
        raise _bad(f'field "{field}" is not a field name: give prefix:name as the XML writes it (item.metadata lists '
                   f"them){tail}")
    return {"qname": qname, "prefix": m.group(1), "local": m.group(2)}


# ---------------------------------------------------------------- state

def _xml_of(it, schema):
    """The item's XML as it is now (a read: the default is not stored)."""
    stored = (it.get("metadataXml") or {}).get(schema)
    if stored is not None:
        return stored
    return (PROJECT_XML if schema == "project" else XMP_XML).replace("{name}", escape_text(it["name"]))


def _store_xml(it, schema, xml):
    it.setdefault("metadataXml", {})[schema] = xml


def _columns_raw():
    cols = list(BASE_COLUMNS) + [{"ColumnName": f["label"], "ColumnID": f"{PROJECT_PREFIX}:{f['name']}",
                                  "ColumnType": f["type"]} for f in fp.STATE.get("metadata_schema") or []]
    return json.dumps(cols, separators=(",", ":"), ensure_ascii=False)


def _capped(s):
    return {"text": s[:CAP], "length": len(s), "truncated": len(s) > CAP}


def _parse_columns(s):
    t = s.strip()
    if t[:1] in ("{", "["):
        try:
            v = json.loads(t)
        except ValueError:
            return {"format": "text", "columns": None}
        lst = v if isinstance(v, list) else None
        if lst is None and isinstance(v, dict):
            lst = next((x for x in v.values() if isinstance(x, list)), None)
        return {"format": "json", "columns": lst[:MAX_COLUMNS] if lst is not None else None}
    return {"format": "xml" if t[:1] == "<" else "text", "columns": None}


def _xml_entry(schema, it):
    xml = _xml_of(it, schema)
    c = _capped(xml)
    out = {"source": schema, "available": True, "xml": c["text"], "length": c["length"], "truncated": c["truncated"],
           "parsed": False, "fieldCount": None, "fields": None, "error": None}
    tree = parse_xml(xml)
    if tree is not None:
        fields = fields_of(xml, tree)
        out.update(parsed=True, fieldCount=len(fields), fields=listing(fields))
    return out


def _string_entry(source, raw):
    c = _capped(raw)
    out = {"source": source, "available": True, "form": "project", "raw": c["text"], "length": c["length"],
           "truncated": c["truncated"], "format": None, "columns": None, "error": None}
    out.update(_parse_columns(raw))
    return out


def _item(ref, param="item"):
    _require_name(ref, param)
    parts = ref.split("/")
    name = parts.pop()
    if name == "":
        raise _bad(f'{param} "{ref}" ends in "/": name a project item, not a bin')
    return fp.resolve(name, "/".join(s for s in "/".join(parts).split("/") if s) if "/" in ref else None)


def _brief(it):
    return {"ref": fp.item_ref(it), "name": it["name"], "bin": it["bin"]}


def _in_schema(name):
    esc = re.escape(name)
    return re.search(rf"(^|[^A-Za-z0-9_.-]){esc}($|[^A-Za-z0-9_.-])", _columns_raw()) is not None


def _check_key(key):
    _require_name(key, "key")
    if not KEY_RE.fullmatch(key):
        raise _bad(f'key "{key}" must be 1-128 characters of A-Z a-z 0-9 _ . : -')
    if key.startswith(RESERVED_KEY):
        raise _bad(f'key "{key}": keys starting with {RESERVED_KEY} belong to the bridge (restore points)')
    return key


def _props_now(seq, key):
    props = seq.get("props") or {}
    if key not in props:
        return {"present": False, "value": None}
    return {"present": True, "value": str(props[key])}


# ---------------------------------------------------------------- ops

def _op_set_field(env, op):
    schema = op["schema"]
    remove = op.get("remove") is True
    if remove and isinstance(op.get("value"), str):
        raise _bad("Give value or remove: true, not both.")
    if not remove and not isinstance(op.get("value"), str):
        raise _bad("value is required (or remove: true to take the field out).")
    if remove and op.get("insert") is True:
        raise _bad("insert and remove: give one of them.")
    q = field_name(schema, op["field"])
    it = _item(op["item"])
    xml = _xml_of(it, schema)
    tree = parse_xml(xml)
    if tree is None:
        raise fp.Coded("PRECONDITION_FAILED", f"The item's {schema} metadata could not be parsed (its tags do not "
                                              "balance); nothing was changed.")
    fields = fields_of(xml, tree)
    hits = [f for f in fields if f["name"] == q["qname"]]
    if len(hits) > 1:
        raise fp.Coded("AMBIGUOUS", f"{len(hits)} fields are called {q['qname']} in the item's {schema} metadata "
                                    "(several rdf:Description elements); nothing was changed.")
    hit = hits[0] if hits else None
    if hit:
        if hit["kind"] == "struct":
            raise fp.Coded("UNSUPPORTED", f"{q['qname']} is a structured property (nested elements), not one value; "
                                          "only text, attribute and single-item rdf:Alt / Seq / Bag fields are written.")
        nxt = remove_field(xml, hit) if remove else set_field(xml, hit, op["value"])
    elif remove:
        raise fp.Coded("NOT_FOUND", f"No field {q['qname']} in the item's {schema} metadata: nothing to remove.")
    elif op.get("insert") is not True:
        names = ", ".join(f["name"] for f in fields[:40]) or "none"
        tail = ("; a field of your own must be in the project's metadata schema first (metadata.add_field)."
                if schema == "project" else ".")
        raise fp.Coded("NOT_FOUND", f"No field {q['qname']} in the item's {schema} metadata (fields: {names}). "
                                    f"insert: true adds it{tail}", data={"fields": listing(fields)[:100]})
    else:
        nxt = insert_field(xml, tree, q, op["value"])
    ref = fp.item_ref(it)
    keys = [(f"metadata:{ref}:{schema}", "*")]
    if schema == "project":
        keys.append((f"schema:{q['local']}", f"item:{ref}"))

    def apply():
        _store_xml(it, schema, nxt)

    def read_back():
        got = _xml_of(it, schema)
        t = parse_xml(got)
        if t is None:
            return {"parsed": False}, False
        found = [f for f in fields_of(got, t) if f["name"] == q["qname"]]
        one = found[0] if len(found) == 1 else None
        rb = {"present": bool(found), "value": one["value"] if one else None}
        if len(found) > 1:
            rb["count"] = len(found)
        return rb, (not found) if remove else (one is not None and one["value"] == op["value"])

    return {"target": {"item": ref, "schema": schema, "field": q["qname"]}, "keys": keys,
            "before": {"present": hit is not None, "value": hit["value"] if hit else None},
            "after": {"present": not remove, "value": None if remove else op["value"]},
            "apply": apply, "read_back": read_back}


def _op_add_field(env, op):
    name = op["name"]
    if not NAME_RE.fullmatch(str(name)):
        raise _bad(f'name "{name}" is not a field name (a letter or _, then letters, digits, _ . -)')
    label = op["label"] if isinstance(op.get("label"), str) and op["label"] != "" else name
    kind = op.get("type") or "text"
    before = _in_schema(name)
    holder = {"returned": None}

    def apply():
        if before:
            return
        fp.STATE.setdefault("metadata_schema", []).append({"name": name, "label": label, "type": kind})
        holder["returned"] = True

    def read_back():
        present = _in_schema(name)
        return {"present": present, "returned": holder["returned"]}, present is True

    return {"target": {"field": f"{PROJECT_PREFIX}:{name}", "label": label, "type": kind},
            "keys": [(f"schema:{name}", "*")], "before": {"present": before}, "after": {"present": True},
            "apply": apply, "read_back": read_back}


def _op_set_value(env, op):
    key = _check_key(op["key"])
    persistent = op.get("persistent") is not False
    _, seq = fp.require_sequence()

    def apply():
        seq.setdefault("props", {})[key] = op["value"]

    def read_back():
        now = _props_now(seq, key)
        return now, now["present"] is True and now["value"] == op["value"]

    return {"target": {"sequence": seq["name"], "key": key}, "keys": [(f"property:{key}", "value")],
            "before": _props_now(seq, key), "after": {"present": True, "value": op["value"], "persistent": persistent},
            "apply": apply, "read_back": read_back}


def _op_clear_value(env, op):
    key = _check_key(op["key"])
    _, seq = fp.require_sequence()
    before = _props_now(seq, key)
    if before["present"] is not True:
        raise fp.Coded("NOT_FOUND", f'The sequence has no custom property "{key}": nothing to clear.')

    def apply():
        (seq.get("props") or {}).pop(key, None)

    def read_back():
        now = _props_now(seq, key)
        return now, now["present"] is False

    return {"target": {"sequence": seq["name"], "key": key}, "keys": [(f"property:{key}", "*")], "before": before,
            "after": {"present": False, "value": None}, "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- reads

def _q_metadata(p):
    fp.require_project()
    it = _item(p["item"])
    entries = [_xml_entry("project", it), _xml_entry("xmp", it), _string_entry("columns", _columns_raw()),
               _string_entry("panel", PANEL_XML)]
    return {"what": "item.metadata", "clip": _brief(it), "count": len(entries), "entries": entries}


C2PA_LOCATIONS = {0: "NONE", 1: "EMBEDDED", 2: "SIDE_CAR", 4: "CLOUD"}


def _q_c2pa(p):
    fp.require_project()
    it = _item(p["item"])
    with_validation = p.get("withValidation") is True
    out = dict(_brief(it), available=False, withValidation=with_validation, present=False,
               manifestLocation=None, locationName=None, manifest=None, length=None, truncated=False, format=None,
               parsed=None, parseError=None, error=None)
    if fp.STATE.get("c2pa_absent"):
        return {"what": "item.c2pa", "clip": out}
    out["available"] = True
    path = it.get("mediaPath")
    if not isinstance(path, str) or path == "":
        out["error"] = "the item has no media file path: C2PAService.getManifest was not called"
        return {"what": "item.c2pa", "clip": out}
    v = (fp.STATE.get("c2pa_manifests") or {}).get(it["name"], "")
    loc = 1 if v else 0  # embedded when there is one
    out.update(manifestLocation=loc, locationName=C2PA_LOCATIONS.get(loc))
    if v:
        c = _capped(v)
        out.update(present=True, manifest=c["text"], length=c["length"], truncated=c["truncated"],
                   format=_parse_columns(v)["format"])
        if c["truncated"]:
            out["parseError"] = f"the manifest is {c['length']} characters, more than {CAP}: not parsed"
        elif out["format"] == "json":
            try:
                out["parsed"] = json.loads(v)
            except ValueError as e:
                out["parseError"] = f"not JSON: {e}"
        else:
            out["parseError"] = "not JSON"
    return {"what": "item.c2pa", "clip": out}


def _q_markers(p):
    if isinstance(p.get("item"), str) and isinstance(p.get("sequence"), str):
        raise _bad("give sequence or item, not both")
    if isinstance(p.get("item"), str):
        fp.require_project()
        it = _item(p["item"])
        source = (fp.STATE.get("itemMarkers") or {}).get(fp.item_ref(it)) or []
        rows = [dict(fp._marker_view(m), color=dict(COLORS[0]), target="", url="") for m in source]
        rows.sort(key=lambda d: d["start"])
        return {"what": "markers.details", "clip": _brief(it), "count": len(rows), "markers": rows}
    if isinstance(p.get("sequence"), str):
        _require_name(p["sequence"], "sequence")
        fp.require_project()
        active = fp.STATE.get("sequence")
        all_seqs = ([active] if active else []) + list(fp.STATE.get("otherSequences") or [])
        hits = [s for s in all_seqs if fp._guid(s.get("guid")) == p["sequence"]]
        if not hits:
            hits = [s for s in all_seqs if s.get("name") == p["sequence"]]
        if not hits:
            raise fp.Coded("NOT_FOUND", f'No sequence with guid or name "{p["sequence"]}" in this project.')
        if len(hits) > 1:
            raise fp.Coded("AMBIGUOUS", f'{len(hits)} sequences are named "{p["sequence"]}": pass its guid.')
        seq = hits[0]
        source = fp.STATE["markers"] if seq is active else []
    else:
        _, seq = fp.require_sequence()
        source = fp.STATE["markers"]
    rows = []
    for m in source:
        d = fp._marker_view(m)
        ci = d["colorIndex"]
        d.update(color=dict(COLORS[ci]) if isinstance(ci, int) and 0 <= ci < len(COLORS) else None,
                 target=m.get("target", ""), url=m.get("url", ""))
        rows.append(d)
    rows.sort(key=lambda d: d["start"])
    return {"what": "markers.details", "sequence": seq["name"], "count": len(rows), "markers": rows}


def _uid(value):
    return {"available": True, "uniqueId": f"uid-{value}", "form": "queryCast", "error": None}


def _q_unique_id(p):
    proj = fp.require_project()
    it = _item(p["item"]) if isinstance(p.get("item"), str) else None
    entries = [dict({"object": "project", "name": fp.project_name()}, **_uid(fp._guid(proj.get("guid"))))]
    seq = fp.STATE.get("sequence")
    if seq:
        entries.append(dict({"object": "sequence", "name": seq["name"]}, **_uid(fp._guid(seq.get("guid")))))
    if it is not None:
        entries.append(dict({"object": "item", "name": fp.item_ref(it)}, **_uid(fp.item_ref(it))))
    return {"what": "project.unique_id", "count": len(entries), "entries": entries}


FLOAT_RE = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")


def _q_property(p):
    key = _check_key(p["key"])
    _, seq = fp.require_sequence()
    now = _props_now(seq, key)
    row = {"key": key, "present": now["present"], "value": now["value"], "asBool": None, "asFloat": None,
           "asInt": None}
    if now["present"]:
        v = now["value"]
        if re.fullmatch(r"(?i)true|1", v):
            row["asBool"] = True
        elif re.fullmatch(r"(?i)false|0", v):
            row["asBool"] = False
        if FLOAT_RE.fullmatch(v):
            row["asFloat"] = float(v)
        if re.fullmatch(r"[+-]?\d+", v):
            row["asInt"] = int(v)
    return {"what": "properties.value", "sequence": seq["name"], "count": 1, "entries": [row]}


OPS = {
    "item.set_metadata_field": ("project", _op_set_field, False),
    "metadata.add_field": ("project", _op_add_field, True),
    "properties.set_value": ("sequence", _op_set_value, False),
    "properties.clear_value": ("sequence", _op_clear_value, False),
}
QUERIES = {"item.metadata": _q_metadata, "item.c2pa": _q_c2pa, "markers.details": _q_markers,
           "project.unique_id": _q_unique_id, "properties.value": _q_property}
