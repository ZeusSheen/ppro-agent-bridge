"""The items reads and ops of the fake panel (plugin/lib/ops_items.js).

The fake's project tree: the clips of fp.STATE["items"] (path = bin path + name; no sequence items) and the bins
fp.all_bins() gives. State of its own in fp.STATE, made lazily (fake_panel.reset() drops it):
  items_media        {"clip:<path>" | "bin:<path>": {"colorLabel", "interp": {...}, "offline", "proxy"}}: an item
                     not listed has the defaults below (as the panel's mocks start; the interpretation defaults are
                     what Premiere 27.1 b72 read on a 59.94 clip). The frame rate and the input LUT live where
                     set_fps / set_input_lut keep them (the item's "fps" / "inputLutId").
  items_smartBins    [{"parent", "name", "query"}]: smart bins bin.create_smart made (they list nothing).
Knobs (tests): items_fileCheck (default True): attach_proxy checks that the file exists (os.path.isfile), as the
panel does since main.js passes uxp to the ops modules; False: UNSUPPORTED, as a panel without uxp in its ops deps.
items_interpretationIgnores [keys]: set_interpretation commits and leaves those keys as they were.
"""

import copy
import json
import os

fp = None  # the fake panel module, set by fake_panel.merge_parts

# key -> kind, as the panel's INTERP table (same order: item.info rows, readBack)
INTERP = [("alphaUsage", "enum"), ("fieldType", "enum"), ("ignoreAlpha", "boolean"), ("invertAlpha", "boolean"),
          ("pixelAspectRatio", "number"), ("removePullDown", "boolean"), ("frameRate", "number"),
          ("inputLutId", "lut"), ("vrConform", "conform"), ("vrLayout", "number"), ("vrHorzView", "number"),
          ("vrVertView", "number")]
GETTER = {"alphaUsage": "getAlphaUsage", "fieldType": "getFieldType", "ignoreAlpha": "getIgnoreAlpha",
          "invertAlpha": "getInvertAlpha", "pixelAspectRatio": "getPixelAspectRatio", "removePullDown": "getRemovePullDown",
          "frameRate": "getFrameRate", "inputLutId": "getInputLUTID", "vrConform": "getVrConform",
          "vrLayout": "getVrLayout", "vrHorzView": "getVrHorzView", "vrVertView": "getVrVertView"}
ENUMS = {"alphaUsage": {"none": 0, "straight": 1, "premultiplied": 2, "ignore": 3},
         "fieldType": {"default": -1, "progressive": 0, "upperFirst": 1, "lowerFirst": 2}}
DEFAULT_INTERP = {"alphaUsage": 0, "fieldType": -1, "ignoreAlpha": True, "invertAlpha": False, "pixelAspectRatio": 1,
                  "removePullDown": False, "vrConform": 0, "vrLayout": 0, "vrHorzView": 0, "vrVertView": 0}
NUMBER_TOL = 1e-3
SCRATCH = [("capture", "FOLDERTYPE_CAPTURE"), ("videoPreview", "FOLDERTYPE_VIDEO_PREVIEW"),
           ("audioPreview", "FOLDERTYPE_AUDIO_PREVIEW"), ("autoSave", "FOLDERTYPE_AUTO_SAVE"),
           ("cclLibraries", "FOLDERTYPE_CCL_LIBRARIES"), ("capsuleMedia", "FOLDERTYPE_CAPSULE_MEDIA")]
NO_LUT = ("", "00000000-0000-0000-0000-000000000000")


# ---------------------------------------------------------------- the tree

def _tree():
    """[{kind, path, name, bin, item}] as the panel's walkTree gives it (bins and clips)."""
    rows = [{"kind": "bin", "path": b, "name": b.rpartition("/")[2], "bin": b.rpartition("/")[0], "item": None}
            for b in sorted(fp.all_bins())]
    rows += [{"kind": "clip", "path": fp._join_bin(i["bin"], i["name"]), "name": i["name"], "bin": i["bin"], "item": i}
             for i in fp.STATE["items"]]
    return rows


def _find(ref, param="item"):
    fp._ops_name(ref, param)
    path = fp._bin_path(ref)
    if not path:
        raise fp.Coded("BAD_PARAMS", f"{param}: the root bin is not an item")
    rows = _tree()
    hits = [r for r in rows if r["path"] == path]
    if not hits and "/" not in path:
        hits = [r for r in rows if r["name"] == path]
    if not hits:
        raise fp.Coded("NOT_FOUND", f'No project item or bin "{path}" in the project (query bins lists them).')
    if len(hits) > 1:
        raise fp.Coded("AMBIGUOUS", f'{len(hits)} project items are "{path}" ('
                       + ", ".join(f"{h['kind']} {h['path']}" for h in hits)
                       + "): name one by its full path (rename one first if they share it).")
    return hits[0]


def _footage(ref, op_name):
    t = _find(ref)
    if t["kind"] != "clip":
        raise fp.Coded("BAD_PARAMS", f'{op_name} acts on footage items; "{t["path"]}" is a bin')
    return t


def _key(t):
    return f"{t['kind']}:{t['path']}"


def _props(t):
    """An item's state as it is now (a read: the default is not stored)."""
    return (fp.STATE.get("items_media") or {}).get(_key(t)) or {}


def _own(t):
    """An item's state to change (stored on the first write)."""
    return fp.STATE.setdefault("items_media", {}).setdefault(_key(t), {})


def _label(t):
    return _props(t).get("colorLabel", 0)


def _interp(t):
    """The interpretation as the panel reads it: stored values over the defaults, the frame rate and LUT from the item."""
    v = dict(DEFAULT_INTERP, **(_props(t).get("interp") or {}))
    v["frameRate"] = t["item"].get("fps") or fp.FPS
    v["inputLutId"] = t["item"].get("inputLutId")
    return v


def _brief(t):
    return {"item": t["path"], "kind": t["kind"]}


def _target_key(t):
    return f"item:{t['kind']}:{t['path']}"


def _lut(v):
    return None if v is None or str(v).strip().lower() in NO_LUT else str(v).strip()


def _enum_label(key, v):
    return next((n for n, c in ENUMS.get(key, {}).items() if c == v), None)


def _conform_host(v):
    """vrConform's setter value (the panel's conformHost): a non-negative integer as given, a boolean as 1 / 0."""
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, int) and v >= 0:
        return v
    raise fp.Coded("BAD_PARAMS", f"vrConform {json.dumps(v)} is not a non-negative integer or a boolean (true = 1, "
                                 "false = 0)")


def _matches(kind, got, want, host):
    if kind == "conform":
        return got == host if isinstance(got, (int, float)) and not isinstance(got, bool) else got is (host != 0)
    if kind == "boolean":
        return got is want
    if kind == "number":
        return isinstance(got, (int, float)) and abs(got - want) <= NUMBER_TOL * max(1, abs(want))
    if kind == "lut":
        return (got or "").lower() == (_lut(want) or "").lower()
    return got == host


def _same_path(a, b):
    def norm(p):
        return str(p or "").replace("\\", "/").lower()
    return norm(a) != "" and norm(a) == norm(b)


# ---------------------------------------------------------------- ops

def _op_color_label(env, op):
    t = _find(op["item"])
    want = op["index"]
    method = ("ProjectItem" if op.get("via") == "projectItem" else "ClipProjectItem" if t["kind"] == "clip"
              else "FolderItem") + "#createSetColorLabelAction"

    def apply():
        _own(t)["colorLabel"] = want

    def read_back():
        now = _refind(t)
        if not now:
            return {"found": False, "colorLabel": None, "method": method}, False
        got = _label(now)
        return {"found": True, "colorLabel": got, "method": method}, got == want

    return {"target": _brief(t), "keys": [(_target_key(t), "colorLabel")], "before": {"colorLabel": _label(t)},
            "after": {"colorLabel": want, "method": method}, "apply": apply, "read_back": read_back}


def _refind(t):
    hits = [r for r in _tree() if r["path"] == t["path"] and r["kind"] == t["kind"]]
    return hits[0] if len(hits) == 1 else None


def _op_interpretation(env, op):
    given = [(k, kind) for k, kind in INTERP if op.get(k) is not None]
    if not given:
        raise fp.Coded("BAD_PARAMS", "give at least one of " + ", ".join(k for k, _ in INTERP))
    for k, kind in given:
        if kind == "conform":
            _conform_host(op[k])
    t = _footage(op["item"], "item.set_interpretation")
    host = {k: ENUMS[k][op[k]] if kind == "enum" else _conform_host(op[k]) if kind == "conform" else op[k]
            for k, kind in given}
    now = _interp(t)
    before = {k: _lut(now[k]) if kind == "lut" else now[k] for k, kind in given}
    after = {k: op[k] for k, _ in given}

    def apply():
        ignore = set(fp.STATE.get("items_interpretationIgnores") or [])
        stored = _own(t).setdefault("interp", {})
        for k, _ in given:
            if k in ignore:
                continue
            if k == "frameRate":
                t["item"]["fps"] = host[k]
            elif k == "inputLutId":
                t["item"]["inputLutId"] = _lut(host[k])
            else:
                stored[k] = host[k]

    def read_back():
        again = _refind(t)
        if not again:
            return {"values": {}, "ignored": [], "unreadable": [k for k, _ in given]}, False
        fresh = _interp(again)
        values, ignored = {}, []
        for k, kind in given:
            got = _lut(fresh[k]) if kind == "lut" else fresh[k]
            values[k] = _enum_label(k, got) if kind == "enum" and _enum_label(k, got) is not None else got
            if not _matches(kind, got, op[k], host[k]):
                ignored.append(k)
        return {"values": values, "ignored": ignored, "unreadable": []}, not ignored

    return {"target": _brief(t), "keys": [(_target_key(t), "interpretation")], "before": before, "after": after,
            "apply": apply, "read_back": read_back}


def _op_pixel_aspect(env, op):
    t = _footage(op["item"], "item.set_pixel_aspect_override")
    want = op["numerator"] / op["denominator"]

    def apply():
        _own(t).setdefault("interp", {})["pixelAspectRatio"] = want

    def read_back():
        again = _refind(t)
        got = _interp(again)["pixelAspectRatio"] if again else None
        return {"pixelAspectRatio": got}, isinstance(got, (int, float)) and abs(got - want) <= NUMBER_TOL * max(1, want)

    return {"target": _brief(t), "keys": [(_target_key(t), "interpretation")],
            "before": {"pixelAspectRatio": _interp(t)["pixelAspectRatio"]},
            "after": {"pixelAspectRatio": want, "numerator": op["numerator"], "denominator": op["denominator"]},
            "apply": apply, "read_back": read_back}


def _op_offline(env, op):
    t = _footage(op["item"], "item.set_offline")
    if _props(t).get("offline"):
        raise fp.Coded("PRECONDITION_FAILED", f'"{t["path"]}" is already offline. Nothing was changed.')

    def apply():
        _own(t)["offline"] = True

    def read_back():
        again = _refind(t)
        got = bool(_props(again).get("offline")) if again else None
        return {"offline": got}, got is True

    return {"target": _brief(t), "keys": [(_target_key(t), "offline")],
            "before": {"offline": False, "mediaPath": t["item"]["mediaPath"]}, "after": {"offline": True},
            "apply": apply, "read_back": read_back}


def _proxy_state(t):
    path = _props(t).get("proxy") if t else None
    return {"hasProxy": bool(path) if t else None, "proxyPath": (path or "") if t else None}


def _op_attach_proxy(env, op):
    if fp.STATE.get("items_fileCheck", True) is False:  # main.js passes uxp since 9 Dec; False = an older panel
        raise fp.Coded("UNSUPPORTED", "This panel cannot check that the proxy file exists (no file access in the ops "
                                      "modules), so it attaches nothing. Nothing was changed.")
    t = _footage(op["item"], "item.attach_proxy")
    before = _proxy_state(t)
    if before["hasProxy"]:
        raise fp.Coded("PRECONDITION_FAILED", f'"{t["path"]}" already has a proxy ({before["proxyPath"]}): '
                                              "item.detach_proxy first. Nothing was changed.")
    if not os.path.isfile(op["proxyPath"]):
        raise fp.Coded("NOT_FOUND", f'The proxy file "{op["proxyPath"]}" does not exist. Nothing was changed.')

    def apply():
        _own(t)["proxy"] = op["proxyPath"]

    def read_back():
        got = _proxy_state(_refind(t))
        return got, got["hasProxy"] is True and _same_path(got["proxyPath"], op["proxyPath"])

    return {"target": _brief(t), "keys": [(_target_key(t), "proxy")], "before": before,
            "after": {"hasProxy": True, "proxyPath": op["proxyPath"]}, "apply": apply, "read_back": read_back}


def _op_detach_proxy(env, op):
    t = _footage(op["item"], "item.detach_proxy")
    before = _proxy_state(t)
    if not before["hasProxy"]:
        raise fp.Coded("PRECONDITION_FAILED", f'"{t["path"]}" has no proxy to detach. Nothing was changed.')

    def apply():
        _own(t)["proxy"] = None

    def read_back():
        got = _proxy_state(_refind(t))
        return got, got["hasProxy"] is False

    return {"target": _brief(t), "keys": [(_target_key(t), "proxy")], "before": before, "after": {"hasProxy": False},
            "apply": apply, "read_back": read_back}


def _names_in(parent):
    """The names of every item directly in a bin (clips, bins, smart bins)."""
    names = [i["name"] for i in fp.STATE["items"] if i["bin"] == parent]
    names += [b.rpartition("/")[2] for b in fp.all_bins() if b.rpartition("/")[0] == parent]
    names += [s["name"] for s in fp.STATE.get("items_smartBins") or [] if s["parent"] == parent]
    return names


def _op_smart_bin(env, op):
    fp._ops_bin_name(op["name"], "name")
    fp._ops_name(op["query"], "query")
    parent = fp._bin_path(op.get("parent"))
    fp._ops_require_bin(parent)
    if op["name"] in _names_in(parent):
        raise fp.Coded("PRECONDITION_FAILED", f'{fp._bin_where(parent)} already holds an item named "{op["name"]}".')
    path = fp._join_bin(parent, op["name"])

    def apply():
        fp.STATE.setdefault("items_smartBins", []).append({"parent": parent, "name": op["name"], "query": op["query"]})

    def read_back():
        n = _names_in(parent).count(op["name"])
        smart = any(s["parent"] == parent and s["name"] == op["name"] for s in fp.STATE.get("items_smartBins") or [])
        return {"path": path, "found": n == 1, "kind": ("other" if smart else "bin") if n == 1 else None}, n == 1

    return {"target": {"parent": parent}, "keys": [(f"bin:{path}", "create")], "after": {"path": path, "query": op["query"]},
            "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- fix-live-5: rename, move, in / out, refresh, scale

def _moved(path, to):
    """A bin path under `path` as it reads after `path` became `to`."""
    return lambda b: to + b[len(path):] if b == path or b.startswith(path + "/") else b


def _move_tree(t, to):
    """Rename or move item / bin t to the path `to` (bins: everything inside moves with it)."""
    if t["kind"] == "clip":
        if t["item"]["bin"] and t["item"]["bin"] not in (fp.STATE.get("bins") or []):
            fp.STATE.setdefault("bins", []).append(t["item"]["bin"])  # the bin it leaves stays, empty or not
        t["item"]["bin"], t["item"]["name"] = to.rpartition("/")[0], to.rpartition("/")[2]
        return
    moved = _moved(t["path"], to)
    for it in fp.STATE["items"]:
        it["bin"] = moved(it["bin"])
    fp.STATE["bins"] = [moved(b) for b in fp.STATE.get("bins") or []] + [to]
    media = fp.STATE.get("items_media") or {}
    for k in list(media):
        kind, _, path = k.partition(":")
        if path == t["path"] or path.startswith(t["path"] + "/"):
            media[f"{kind}:{moved(path)}"] = media.pop(k)


def _path_read_back(t, to):
    def read_back():
        rows = _tree()
        found = sum(1 for r in rows if r["path"] == to and r["kind"] == t["kind"]) == 1
        gone = not any(r["path"] == t["path"] and r["kind"] == t["kind"] for r in rows)
        return {"path": to, "found": found, "oldPathGone": gone}, found and gone
    return read_back


def _op_rename(env, op):
    fp._ops_bin_name(op["name"], "name")
    t = _find(op["item"])
    method = f"{'ClipProjectItem' if t['kind'] == 'clip' else 'FolderItem'}#createSetNameAction"
    to = fp._join_bin(t["bin"], op["name"])
    if op["name"] != t["name"] and any(r["path"] == to for r in _tree()):
        raise fp.Coded("PRECONDITION_FAILED", f'{fp._bin_where(t["bin"])} already holds an item named "{op["name"]}". '
                                              "Nothing was changed.")
    back = _path_read_back(t, to)

    def read_back():
        rb, ok = back()
        rb["method"] = method
        return rb, ok

    return {"target": _brief(t), "keys": [(_target_key(t), "name")], "before": {"name": t["name"], "path": t["path"]},
            "after": {"name": op["name"], "path": to, "method": method}, "apply": lambda: _move_tree(t, to),
            "read_back": read_back}


def _op_move(env, op):
    t = _find(op["item"])
    dest = fp._bin_path(op["bin"])
    if dest:
        fp._ops_require_bin(dest)
    if t["bin"] == dest:
        raise fp.Coded("PRECONDITION_FAILED", f'"{t["path"]}" is in {fp._bin_where(dest)} already.')
    if t["kind"] == "bin" and (dest == t["path"] or dest.startswith(t["path"] + "/")):
        raise fp.Coded("BAD_PARAMS", f'bin "{t["path"]}" cannot move into itself or a bin inside it')
    to = fp._join_bin(dest, t["name"])
    if any(r["path"] == to for r in _tree()):
        raise fp.Coded("PRECONDITION_FAILED", f'{fp._bin_where(dest)} already holds an item named "{t["name"]}". '
                                              "Nothing was changed.")
    return {"target": _brief(t), "keys": [(_target_key(t), "bin")], "before": {"bin": t["bin"]},
            "after": {"bin": dest, "path": to}, "apply": lambda: _move_tree(t, to), "read_back": _path_read_back(t, to)}


def _range(t):
    item = t["item"]
    return {"inPoint": item.get("itemIn", 0.0), "outPoint": item.get("itemOut", item.get("duration", 10.0))}


def _op_set_in_out(env, op):
    t = _footage(op["item"], "item.set_in_out")
    has_in, has_out = fp.is_num(op.get("inSeconds")), fp.is_num(op.get("outSeconds"))
    if has_in and has_out and op["outSeconds"] <= op["inSeconds"]:
        raise fp.Coded("BAD_PARAMS", "outSeconds must be after inSeconds")
    before = _range(t)
    want = {"inPoint": op["inSeconds"] if has_in else before["inPoint"],
            "outPoint": op["outSeconds"] if has_out else before["outPoint"]}
    tol = 1 / (t["item"].get("fps") or fp.FPS)

    def apply():
        if has_in:
            t["item"]["itemIn"] = op["inSeconds"]
        if has_out:
            t["item"]["itemOut"] = op["outSeconds"]

    def read_back():
        now = _refind(t)
        if not now:
            return {"found": False}, False
        got = _range(now)
        ok = (not has_in or abs(got["inPoint"] - op["inSeconds"]) <= tol) and \
            (not has_out or abs(got["outPoint"] - op["outSeconds"]) <= tol)
        return dict(got, mediaType=op.get("mediaType") or "video"), ok

    return {"target": _brief(t), "keys": [(_target_key(t), "inOut")], "before": before, "after": want,
            "apply": apply, "read_back": read_back}


def _op_refresh_media(env, op):
    t = _footage(op["item"], "item.refresh_media")
    path = t["item"]["mediaPath"]

    def read_back():
        now = _refind(t)
        got = now["item"]["mediaPath"] if now else None
        return ({"returned": True, "mediaPath": got, "offline": bool(_props(now).get("offline")) if now else None},
                bool(now) and got == path)

    return {"target": _brief(t), "keys": [(_target_key(t), "media")], "before": {"mediaPath": path},
            "after": {"refreshed": True}, "apply": lambda: None, "read_back": read_back}


def _op_scale_to_frame(env, op):
    t = _footage(op["item"], "item.set_scale_to_frame")

    def apply():
        _own(t)["scaleToFrame"] = True
        t["item"]["scaleToFrame"] = True  # insert_clip places it scaled to the frame (fake_panel)

    def read_back():
        now = _refind(t)
        return ({"found": bool(now), "scaleToFrame": None,
                 "note": "no getter reads it back: place the item (insert_clip) and read its Motion scale (query clip)"},
                bool(now))

    return {"target": _brief(t), "keys": [(_target_key(t), "scaleToFrame")], "after": {"scaleToFrame": True},
            "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- reads

def _row(name, api, value, label=None):
    r = {"name": name, "api": api, "status": "ok", "value": value}
    if label is not None:
        r["label"] = label
    return r


def _project_view():
    proj = fp.STATE["project"]
    return {"name": fp.project_name(), "path": proj.get("path"), "guid": proj.get("guid")}


def _describe(t):
    parent = t["bin"].rpartition("/")[2]
    rows = [_row("path", "walkTree", t["path"]), _row("kind", "walkTree", t["kind"]),
            _row("id", "ProjectItem#getId", f"fake-{t['kind']}:{t['path']}"), _row("type", "ProjectItem#type", None),
            _row("parent", "ProjectItem#getParent", parent), _row("parentBin", "ProjectItem#getParentBin", parent),
            _row("projectItem.project", "ProjectItem#getProject", _project_view()),
            _row("projectItem.colorLabel", "ProjectItem#getColorLabelIndex", _label(t))]
    if t["kind"] == "bin":
        count = len(_names_in(t["path"]))
        return rows + [_row("colorLabel", "FolderItem#getColorLabelIndex", _label(t)),
                       _row("project", "FolderItem#getProject", _project_view()),
                       _row("itemCount", "FolderItem#getItems", count)]
    item, props = t["item"], _props(t)
    silent = item["name"].lower().endswith(fp.SILENT_SUFFIXES)
    still = item["name"].lower().endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff"))

    def clip(name, method, value, label=None):
        return _row(name, f"ClipProjectItem#{method}", value, label)

    rows += [clip("colorLabel", "getColorLabelIndex", _label(t)), clip("project", "getProject", _project_view()),
             clip("contentType", "getContentType", 2, "MEDIA"), clip("isSequence", "isSequence", False),
             clip("isStill", "isStill", still), clip("isMulticam", "isMulticamClip", False),
             clip("isMerged", "isMergedClip", False), clip("offline", "isOffline", bool(props.get("offline"))),
             clip("mediaPath", "getMediaFilePath", item["mediaPath"]),
             clip("videoFrameRect", "getVideoFrameRect", {"width": 1920, "height": 1080}),
             clip("audioChannelCount", "getAudioChannelCount", 0 if silent else 2),
             clip("audioChannelType", "getAudioChannelType", None if silent else 1, None if silent else "STEREO"),
             clip("canProxy", "canProxy", True), clip("hasProxy", "hasProxy", bool(props.get("proxy"))),
             clip("proxyPath", "getProxyPath", props.get("proxy") or ""), clip("embeddedLutId", "getEmbeddedLUTID", None),
             clip("inputLutId", "getInputLUTID", _lut(item.get("inputLutId"))),
             clip("originatingProjectPath", "getOriginatingProjectPath", ""),
             _row("componentChain.video", "ClipProjectItem#getComponentChain(VIDEO)",
                  {"count": 2, "matchNames": ["AE.ADBE Opacity", "AE.ADBE Motion"]})]
    interp = _interp(t)
    for k, kind in INTERP:
        v = _lut(interp[k]) if kind == "lut" else interp[k]
        rows.append(_row(f"interpretation.{k}", f"FootageInterpretation#{GETTER[k]}", v,
                         _enum_label(k, v) if kind == "enum" else None))
    return rows


def _q_info(p):
    fp.require_project()
    t = _find(p["item"])
    entries = _describe(t)
    return {"what": "item.info", "bin": t["bin"], "count": len(entries), "entries": entries}


def _q_matching(p):
    fp._ops_name(p["path"], "path")
    fp.require_project()
    if isinstance(p.get("item"), str):
        caller = _find(p["item"])
        if caller["kind"] != "clip":
            raise fp.Coded("BAD_PARAMS", f'item: "{caller["path"]}" is a bin; findItemsMatchingMediaPath is a clip\'s method')
    elif not fp.STATE["items"]:
        raise fp.Coded("NOT_FOUND", "The project has no footage item to call findItemsMatchingMediaPath on.")

    def norm(x):
        return str(x or "").replace("\\", "/").lower()

    want = norm(p["path"])
    entries = [{"path": r["path"], "kind": "clip", "name": r["name"], "bin": r["bin"], "mediaPath": r["item"]["mediaPath"]}
               for r in _tree() if r["kind"] == "clip" and want and want in norm(r["item"]["mediaPath"])]
    entries.sort(key=lambda e: e["path"])
    return {"what": "items.matching_path", "count": len(entries), "entries": entries}


def _q_storage(p):
    fp.require_project()
    entries = []
    for name, constant in SCRATCH:
        api = f"ScratchDiskSettings#getScratchDiskPath({constant})"
        if name == "autoSave":
            entries.append(_row(name, api, "/fake/Adobe Premiere Pro Auto-Save"))
        else:
            entries.append(_row(name, api, "SameAsProject", "sameAsProject"))
    entries.append(_row("ingestEnabled", "IngestSettings#getIsIngestEnabled", False))
    return {"what": "project.storage", "count": len(entries), "entries": copy.deepcopy(entries)}


OPS = {
    "item.set_color_label": ("project", _op_color_label, False),
    "item.set_interpretation": ("project", _op_interpretation, False),
    "item.set_pixel_aspect_override": ("project", _op_pixel_aspect, False),
    "item.set_offline": ("project", _op_offline, False),
    "item.attach_proxy": ("project", _op_attach_proxy, True),
    "item.detach_proxy": ("project", _op_detach_proxy, False),
    "bin.create_smart": ("project", _op_smart_bin, False),
    "item.rename": ("project", _op_rename, False),
    "item.move": ("project", _op_move, False),
    "item.set_in_out": ("project", _op_set_in_out, False),
    "item.refresh_media": ("project", _op_refresh_media, True),
    "item.set_scale_to_frame": ("project", _op_scale_to_frame, False),
}
QUERIES = {
    "item.info": _q_info,
    "items.matching_path": _q_matching,
    "project.storage": _q_storage,
}
