"""The effects reads and ops of the fake panel (plugin/lib/ops_effects.js).

effect.set_instance_name sets a component's "instanceName" (default: its display name, as the harness mocks answer
getInstanceName). mogrt.set_text changes one text layer of a MOGRT clip: a param whose value is a dict with
"__mogrt": "text" (seed_mogrt builds such a clip, the same shape as the harness mocks' knob mogrtClips); STATE
"mogrtIgnored" lists keys the write leaves as they were (what the read-back must catch), and STATE "instanceNameIgnored" makes effect.set_instance_name commit and change nothing. The reads effect.components,
keyframes.interpolation (a key's "mode", default LINEAR 0) and mogrt.text change nothing. preset.save writes a small
placeholder XML file (the harness mocks' createFile writes the same; not a preset list_effect_presets can read) and
records it in STATE "presetFiles". mogrt.insert adds the clip the harness mocks' insertMogrtFromPath adds ("Title.mogrt",
5 s, an "AE.ADBE Capsule" with one empty Source Text first) and no project item; mogrt.installed_path reads the mocks'
folder.
"""

import copy
import json
import os
import re

fp = None  # the fake panel module, set by fake_panel.merge_parts

MODE_SOURCE = "Keyframe#getTemporalInterpolationMode (ComponentParam#findNearestKeyframe)"
TEXT_KEYS = (  # op key, the editable flag that governs it, its type
    ("text", None, "string"), ("fontName", "fontName", "string"), ("fontSize", "fontSize", "number"),
    ("allCaps", None, "boolean"), ("smallCaps", None, "boolean"), ("fauxBold", "fauxStyles", "boolean"),
    ("fauxItalic", "fauxStyles", "boolean"))
DEFAULT_TEXT = {"text": "", "fontName": "ArialMT", "fontSize": 50.0, "allCaps": False, "smallCaps": False,
                "fauxBold": False, "fauxItalic": False}


def seed_mogrt(o):
    """Add a MOGRT clip to STATE, as the harness mocks' knob mogrtClips does: o = {track: "V3", name?, start, end,
    layers: [{text, fontName?, fontSize?, allCaps?, smallCaps?, fauxBold?, fauxItalic?, editable?: {fontName,
    fontSize, fauxStyles}, uniformStyling?, keyframed?}], comment?}. Chain: Opacity, Motion, then "AE.ADBE Capsule"
    (Title) holding one param per layer (and the comment last)."""
    kind, idx, _ = fp.parse_track_label(o["track"])
    params = []
    for i, layer in enumerate(o.get("layers") or []):
        v = dict(DEFAULT_TEXT, **{k: layer[k] for k in DEFAULT_TEXT if k in layer})
        v.update({"__mogrt": "text", "uniformStyling": layer.get("uniformStyling", True),
                  "editable": dict({"fontName": True, "fontSize": True, "fauxStyles": True},
                                   **(layer.get("editable") or {}))})
        params.append({"name": f"Source Text {i + 1}" if i else "Source Text", "value": v,
                       "keyframed": bool(layer.get("keyframed")), "keyframes": []})
    if o.get("comment") is not None:
        params.append({"name": "Comment", "value": {"__mogrt": "comment", "text": o["comment"]}, "keyframed": False,
                       "keyframes": []})
    comps = [fp.make_component("AE.ADBE Opacity"), fp.make_component("AE.ADBE Motion"),
             {"matchName": "AE.ADBE Capsule", "displayName": "Title", "params": params}]
    clip = {"name": o.get("name") or "Title.mogrt", "start": float(o["start"]), "end": float(o["end"]), "inPoint": 0.0,
            "outPoint": float(o["end"]) - float(o["start"]), "scale": 100.0, "components": comps}
    fp.STATE[kind][idx].append(clip)
    return clip


# ---------------------------------------------------------------- helpers

def _ref(p):
    """The clip a {track, atSeconds} reference means (reads: video or audio)."""
    kind, idx, label = fp.parse_track_label(p["track"])
    clip = fp.item_at(kind, idx, p["atSeconds"])
    return {"kind": kind, "idx": idx, "label": label, "clip": clip, "d": fp.describe(clip)}


def _brief(c):
    d = c["d"]
    return {"track": c["label"], "name": d["name"], "start": d["start"], "end": d["end"]}


def _instance_name(comp):
    return comp.get("instanceName", comp["displayName"])


def _component(c, op, here):
    comps = fp.chain(c["clip"], c["kind"])
    names = [x["matchName"] for x in comps]
    occ = op.get("occurrence") or 1
    idxs = [i for i, x in enumerate(comps) if x["matchName"] == op["matchName"]]
    if occ > len(idxs):
        raise fp.Coded("NOT_FOUND", f"{here}: the clip has {len(idxs)} {op['matchName']} component(s) "
                                    f"(chain: {', '.join(names)}).", data={"chain": names})
    return comps[idxs[occ - 1]], idxs[occ - 1]


def _text_view(v):
    out = {}
    for key, _, _ in TEXT_KEYS:  # the getters throw on mixed styling (null), the text reads all the same
        out[key] = v.get(key) if key == "text" or v.get("uniformStyling", True) else None
    out["uniformStyling"] = v.get("uniformStyling", True)
    out["editable"] = dict(v.get("editable") or {})
    return out


def _layers(clip, kind):
    """Every MogrtText / MogrtComment param in chain order: [{kind, layer, comp, param, prm, view}]."""
    out, layer = [], 0
    for i, comp in enumerate(fp.chain(clip, kind)):
        for k, prm in enumerate(comp["params"]):
            v = fp.start_value(prm)
            if not isinstance(v, dict) or v.get("__mogrt") not in ("text", "comment"):
                continue
            text = v["__mogrt"] == "text"
            view = {"kind": "text" if text else "comment", "layer": layer if text else None,
                    "component": {"index": i, "matchName": comp["matchName"], "displayName": comp["displayName"]},
                    "param": {"index": k, "name": prm["name"]}, "keyframed": bool(prm.get("keyframed")),
                    "source": "MogrtText" if text else "MogrtComment"}  # the panel's: how the value was recognised
            if text:
                view.update(_text_view(v))
            else:
                view["text"] = v.get("text")
            out.append({"kind": view["kind"], "layer": view["layer"], "comp": i, "param": k, "prm": prm, "view": view})
            if text:
                layer += 1
    return out


def _pick_layer(layers, want, here):
    if not layers:
        raise fp.Coded("NOT_FOUND", f"{here} has no MOGRT text layer (query mogrt.text lists them).")
    listing = ", ".join(f"{x['layer']}: {json.dumps(x['view']['text'])}" for x in layers)
    if isinstance(want, int) and not isinstance(want, bool):
        hit = next((x for x in layers if x["layer"] == want), None)
        if not hit:
            raise fp.Coded("NOT_FOUND", f"{here} has no text layer {want} (layers {listing}).")
        return hit
    hits = [x for x in layers if x["view"]["text"] == want]
    if not hits:
        raise fp.Coded("NOT_FOUND", f"{here} has no text layer reading {json.dumps(want)} (layers {listing}).")
    if len(hits) > 1:
        raise fp.Coded("AMBIGUOUS", f"{len(hits)} text layers of {here} read {json.dumps(want)} (layers "
                                    f"{', '.join(str(h['layer']) for h in hits)}); give the layer number.")
    return hits[0]


def _text_keys(op):
    layer = op.get("layer")
    ok = (isinstance(layer, int) and not isinstance(layer, bool) and layer >= 0) or (isinstance(layer, str) and layer)
    if not ok:
        raise fp.Coded("BAD_PARAMS", f"layer {json.dumps(layer)} is not a layer number (0, 1, ...) or a layer's text")
    given = [k for k in TEXT_KEYS if op.get(k[0]) is not None]
    if not given:
        raise fp.Coded("BAD_PARAMS", f"give at least one of {', '.join(k[0] for k in TEXT_KEYS)}")
    if op.get("fontName") is not None:
        fp._ops_name(op["fontName"], "fontName")
    if fp.is_num(op.get("fontSize")) and not op["fontSize"] > 0:
        raise fp.Coded("BAD_PARAMS", f"fontSize {fp.js_num(op['fontSize'])} must be more than 0")
    return given


def _same(key_type, got, want):
    if key_type == "number":
        return fp.is_num(got) and abs(got - want) <= fp.OPS_VALUE_TOL * max(1, abs(want))
    return got == want and type(got) is type(want)


# ---------------------------------------------------------------- ops

def _op_set_instance_name(env, op):
    c = fp._ops_clip(op, True, "effect.set_instance_name")
    fp._ops_name(op["name"], "name")
    occ = op.get("occurrence") or 1
    here = f"{c['label']} @{fp.js_num(op['atSeconds'])}s {op['matchName']}[{occ}]"
    comp, index = _component(c, op, here)
    before = _instance_name(comp)

    def apply():
        if not fp.STATE.get("instanceNameIgnored"):
            comp["instanceName"] = op["name"]

    def read_back():
        again = {"clip": fp.item_at(c["kind"], c["idx"], op["atSeconds"]), "kind": c["kind"], "label": c["label"]}
        got = _instance_name(_component(again, op, here)[0])
        return {"instanceName": got}, got == op["name"]

    return {"target": dict(c["target"], matchName=op["matchName"], occurrence=occ, index=index),
            "keys": [(f"{c['key']}:{op['matchName']}[{occ}]", "instanceName")],
            "before": {"instanceName": before}, "after": {"instanceName": op["name"]},
            "apply": apply, "read_back": read_back}


def _op_set_text(env, op):
    given = _text_keys(op)
    c = fp._ops_clip(op, True, "mogrt.set_text")
    here = f"{c['label']} @{fp.js_num(op['atSeconds'])}s"
    layers = [x for x in _layers(c["clip"], c["kind"]) if x["kind"] == "text"]
    lay = _pick_layer(layers, op["layer"], here)
    where = f"{here} text layer {lay['layer']}"
    view = lay["view"]
    if view["keyframed"]:
        raise fp.Coded("KEYFRAMED", f"{where} is keyframed; a static value would be hidden by its keyframes.")
    locked = [k for k, flag, _ in given if flag and view["editable"].get(flag) is False]
    if locked:
        raise fp.Coded("PRECONDITION_FAILED", f"{where}: the template does not let {', '.join(locked)} change "
                                              f"(editable {json.dumps(view['editable'])}); nothing was changed.",
                       data={"editable": view["editable"]})
    before = {k: view[k] for k, _, _ in given}
    after = {k: op[k] for k, _, _ in given}

    def apply():
        v = lay["prm"]["value"]
        for k, _, _ in given:
            if k not in (fp.STATE.get("mogrtIgnored") or []):
                v[k] = copy.deepcopy(op[k])

    def read_back():
        clip = fp.item_at(c["kind"], c["idx"], op["atSeconds"])
        again = next((x for x in _layers(clip, c["kind"]) if x["kind"] == "text" and x["comp"] == lay["comp"]
                      and x["param"] == lay["param"]), None)
        if not again:
            return {"found": False}, False
        values, ignored = {}, []
        for k, _, typ in given:
            values[k] = again["view"][k]
            if not _same(typ, values[k], op[k]):
                ignored.append(k)
        rb = {"values": values, "ignored": ignored}
        if ignored:
            rb["problems"] = [f"{k} reads {json.dumps(values[k])}, asked {json.dumps(op[k])}: Premiere did not take it"
                              for k in ignored]
        return rb, not ignored

    return {"target": dict(c["target"], layer=lay["layer"], component=view["component"], param=view["param"]),
            "keys": [(f"{c['key']}:{lay['comp']}#{lay['param']}", "mogrtText")],
            "before": before, "after": after, "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- preset.save

TIMING = ("scale", "in", "out")
PRESET_XML = '<?xml version="1.0" encoding="UTF-8"?>\n<PremiereData Version="3"><!-- {name} --></PremiereData>\n'


def _preset_components(c, wanted, here):
    if not isinstance(wanted, list) or not wanted:
        raise fp.Coded("BAD_PARAMS", "components: give at least one match name or chain index")
    names = [x["matchName"] for x in fp.chain(c["clip"], c["kind"])]
    out = []
    for i, v in enumerate(wanted):
        if isinstance(v, str) and v:
            if v not in names:
                raise fp.Coded("NOT_FOUND", f"{here}: no {v} component (chain: {', '.join(names)}).", data={"chain": names})
            index = names.index(v)
        elif isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            if v >= len(names):
                raise fp.Coded("NOT_FOUND", f"{here}: no component {v} (the chain has {len(names)}: {', '.join(names)}).",
                               data={"chain": names})
            index = v
        else:
            raise fp.Coded("BAD_PARAMS", f"components[{i}] {json.dumps(v)} is not a match name or a chain index (0, 1, ...)")
        if any(x["index"] == index for x in out):
            raise fp.Coded("BAD_PARAMS", f"components[{i}]: component {index} ({names[index]}) is listed twice")
        out.append({"index": index, "matchName": names[index]})
    return out


def _op_preset_save(env, op):
    c = fp._ops_clip(op, True, "preset.save")
    fp._ops_name(op["name"], "name")
    path = fp._ops_name(op["path"], "path")
    if not path.lower().endswith(".prfpset"):
        raise fp.Coded("BAD_PARAMS", f'path "{path}" must end in .prfpset')
    here = f"{c['label']} @{fp.js_num(op['atSeconds'])}s"
    comps = _preset_components(c, op["components"], here)
    mode = op.get("timingMode") or "scale"
    if mode not in TIMING:
        raise fp.Coded("BAD_PARAMS", f'timingMode "{mode}" is not scale, in or out')
    folder = re.sub(r"[\\/][^\\/]*$", "", path)
    if not os.path.isdir(folder):
        raise fp.Coded("NOT_FOUND", f'path: the folder "{folder}" does not exist. Nothing was changed.')
    if os.path.exists(path):
        raise fp.Coded("PRECONDITION_FAILED", f'path: "{path}" exists already; preset.save never overwrites. Nothing was '
                                              "changed.")

    def apply():
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(PRESET_XML.format(name=op["name"]))
        fp.STATE.setdefault("presetFiles", []).append({"path": path, "components": [x["matchName"] for x in comps],
                                                       "name": op["name"], "timingMode": mode})

    def read_back():
        exists = os.path.isfile(path)
        return {"path": path, "exists": exists, "returned": True}, exists

    return {"target": dict(c["target"], components=comps), "keys": [(f"file:{path.lower()}", "preset")],
            "before": {"exists": False},
            "after": {"path": path, "name": op["name"], "timingMode": mode, "components": [x["matchName"] for x in comps]},
            "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- mogrt.insert

MOGRT_SECONDS = 5.0  # the clip the harness mocks' insertMogrtFromPath makes: "Title.mogrt", 5 s, Capsule first


def _sequence_end():
    return max([it["end"] for t in fp.STATE["video"] + fp.STATE["audio"] for it in t] or [0.0])


def _op_mogrt_insert(env, op):
    path = fp._ops_name(op["path"], "path")
    if not path.lower().endswith(".mogrt"):
        raise fp.Coded("BAD_PARAMS", f'path "{path}" must end in .mogrt')
    kind, idx, label = fp.parse_track_label(op["track"])
    if kind != "video":
        raise fp.Coded("BAD_PARAMS", f"track {label}: a MOGRT goes on a video track (V1, V2, ...)")
    akind, aidx, alabel = fp.parse_track_label(op.get("audioTrack") or "A1")
    if akind != "audio":
        raise fp.Coded("BAD_PARAMS", f"audioTrack {alabel} is not an audio track (A1, A2, ...)")
    fp.track(kind, idx)
    fp.track(akind, aidx)
    end = _sequence_end()
    at = fp.snap(op["atSeconds"])
    if at < end - env["half"]:
        raise fp.Coded("PRECONDITION_FAILED", f"atSeconds {fp.js_num(op['atSeconds'])} lies before the end of the "
                                              f"sequence ({fp.js_num(round(end, 3))}s): until a live run shows whether "
                                              "insertMogrtFromPath ripples later clips, mogrt.insert places a MOGRT only "
                                              "at or after the end. Nothing was changed.",
                       data={"sequenceEnd": round(end, 3)})
    if not os.path.exists(path):
        raise fp.Coded("NOT_FOUND", f'path: no file "{path}". Nothing was changed.')
    if not os.path.isfile(path):
        raise fp.Coded("BAD_PARAMS", f'path "{path}" is a folder, not a .mogrt file')

    def apply():
        text = {"matchName": "AE.ADBE Capsule", "displayName": "Title",
                "params": [{"name": "Source Text", "value": dict(DEFAULT_TEXT, __mogrt="text", text="", uniformStyling=True,
                                                                 editable={"fontName": True, "fontSize": True,
                                                                           "fauxStyles": True}),
                            "keyframed": False, "keyframes": []}]}
        clip = {"name": "Title.mogrt", "start": at, "end": at + MOGRT_SECONDS, "inPoint": 0.0, "outPoint": MOGRT_SECONDS,
                "scale": 100.0, "components": [text, fp.make_component("AE.ADBE Motion"),
                                               fp.make_component("AE.ADBE Opacity")]}
        fp.STATE[kind][idx].append(clip)
        fp.STATE[kind][idx].sort(key=lambda c: c["start"])

    def read_back():
        try:
            clip = fp.item_at(kind, idx, at + env["half"])
        except fp.Coded:
            return {"clip": None, "returned": 1, "textLayers": None, "newItems": []}, False
        d = fp.describe(clip)
        layers = len([x for x in _layers(clip, kind) if x["kind"] == "text"])
        got = {"track": label, "name": d["name"], "start": d["start"], "end": d["end"]}
        return {"clip": got, "returned": 1, "textLayers": layers, "newItems": []}, abs(d["start"] - at) <= env["half"]

    return {"target": {"path": path, "track": label, "audioTrack": alabel, "atSeconds": at},
            "keys": [(f"mogrt:{label}@{fp.ticks(at)}", "insert")],
            "before": {"sequenceEnd": round(end, 3)}, "after": {"path": path, "track": label, "atSeconds": at},
            "apply": apply, "read_back": read_back}


INSTALLED_MOGRT = "/fake/Adobe Premiere Pro/Essential Graphics"  # the harness mocks' getInstalledMogrtPath


def _q_installed_path(p):
    fp.check_guard_only()
    return {"what": "mogrt.installed_path", "count": 1,
            "entries": [{"path": INSTALLED_MOGRT, "folder": os.path.isdir(INSTALLED_MOGRT)}]}


# ---------------------------------------------------------------- reads

def _q_components(p):
    _, seq = fp.require_sequence()
    c = _ref(p)
    seen, entries = {}, []
    for i, comp in enumerate(fp.chain(c["clip"], c["kind"])):
        seen[comp["matchName"]] = seen.get(comp["matchName"], 0) + 1
        entries.append({"index": i, "matchName": comp["matchName"], "displayName": comp["displayName"],
                        "instanceName": _instance_name(comp), "occurrence": seen[comp["matchName"]],
                        "paramCount": len(comp["params"]),
                        "hasObjectMask": bool(comp.get("objectMask")) if c["kind"] == "video" else None})
    return {"what": "effect.components", "sequence": seq["name"], "track": c["label"], "clip": _brief(c),
            "count": len(entries), "entries": entries}


def _q_interpolation(p):
    _, seq = fp.require_sequence()
    c = _ref(p)
    occ = p.get("occurrence") or 1
    here = f"{c['label']} @{fp.js_num(p['atSeconds'])}s {p['matchName']}[{occ}]#{p['index']}"
    prm = fp._ops_param(c, p, here)
    varying = bool(prm.get("keyframed"))
    d = c["d"]
    at_one = fp.is_num(d["speed"]) and abs(d["speed"] - 1) < 1e-9
    entries = []
    for i, kf in enumerate((prm.get("keyframes") or []) if varying else []):
        mode = kf.get("mode")
        mode = 0 if mode is None else mode
        entries.append({"index": i, "t": kf["t"],
                        "sequenceSeconds": d["start"] + kf["t"] - d["inPoint"] if at_one else None,
                        "value": copy.deepcopy(fp.value_at(prm, kf["t"])), "mode": mode,
                        "modeName": next((k for k, n in fp.INTERPOLATION.items() if n == mode), str(mode)),
                        "source": MODE_SOURCE})
    clip = dict(_brief(c), inPoint=d["inPoint"], speed=d["speed"], matchName=p["matchName"], occurrence=occ,
                index=p["index"], param=prm["name"], timeVarying=varying, sourceErrors={})
    return {"what": "keyframes.interpolation", "sequence": seq["name"], "track": c["label"], "clip": clip,
            "count": len(entries), "entries": entries}


def _q_mogrt_text(p):
    _, seq = fp.require_sequence()
    c = _ref(p)
    entries = [copy.deepcopy(x["view"]) for x in _layers(c["clip"], c["kind"])]
    return {"what": "mogrt.text", "sequence": seq["name"], "track": c["label"], "clip": _brief(c),
            "count": len(entries), "entries": entries}


# ---------------------------------------------------------------- fix-live-5/6: effect.insert, keyframes.set_interpolation

def _op_effect_insert(env, op):
    c = fp._ops_clip(op, False, "effect.insert")
    video = c["kind"] == "video"
    here = f"{c['label']} @{fp.js_num(op['atSeconds'])}s"
    if video and not isinstance(op.get("matchName"), str):
        raise fp.Coded("BAD_PARAMS", "a video clip takes matchName (list_effects kind video)")
    if not video and not isinstance(op.get("displayName"), str):
        raise fp.Coded("BAD_PARAMS", "an audio clip takes displayName (list_effects kind audio)")
    comps = fp.chain(c["clip"], c["kind"])
    before = [x["matchName"] for x in comps]
    if op["index"] > len(before):
        raise fp.Coded("BAD_PARAMS", f"index {op['index']}: the chain has {len(before)} component(s) (0-{len(before)})")
    name = op["matchName"] if video else op["displayName"]
    if (video and name not in fp.FILTERS) or (not video and name not in fp.AUDIO_FILTERS):
        raise fp.Coded("NOT_FOUND", f"{here}: Premiere has no effect {json.dumps(name)}.")
    comp = fp.make_component(name) if video else fp._audio_filter(name)
    # live b72: a fresh component gives no match name until it is in a chain (an audio one's is a GUID): the plan
    # knows a video effect's (op's) only
    added = name if video else None
    want = before[:op["index"]] + [added] + before[op["index"]:]

    def apply():
        comps.insert(op["index"], comp)

    def read_back():
        now_comps = fp.chain(fp.item_at(c["kind"], c["idx"], op["atSeconds"]), c["kind"])
        now = [x["matchName"] for x in now_comps]
        landed = _inserted_at(before, now, op["index"], name if video else None)
        got = None if landed is None else now[landed]
        rb = {"chain": now, "index": op["index"], "landedAt": landed, "matchName": got,
              "displayName": None if landed is None else now_comps[landed]["displayName"]}
        named = got == op["matchName"] if video else isinstance(got, str) and got != ""
        if landed is None:
            rb["problem"] = f"the chain is not the one before with one component more ({len(before)} -> {len(now)})"
        elif landed != op["index"]:
            rb["problem"] = f"Premiere put the effect at {landed}, not at {op['index']}"
        elif not named:
            rb["problem"] = f"the component at {landed} reads match name {json.dumps(got)}"
        return rb, landed == op["index"] and named

    return {"target": dict(c["target"], index=op["index"], effect=name), "keys": [(c["key"], "chain")],
            "before": {"chain": before}, "after": {"chain": want, "matchName": added},
            "apply": apply, "read_back": read_back}


def _inserted_at(before, now, asked, name):
    """The panel's insertedAt: an index i at which `now` is `before` with one entry more, or None; of several, the
    asked one whose entry is `name`, else any whose entry is `name` (name None: any), else the asked one, else the
    first."""
    if len(now) != len(before) + 1:
        return None
    fits = [i for i in range(len(now)) if now[:i] + now[i + 1:] == before]
    named = [i for i in fits if name is None or now[i] == name]

    def pick(lst):
        return asked if asked in lst else (lst[0] if lst else None)

    hit = pick(named)
    return hit if hit is not None else pick(fits)


def _op_set_interpolation(env, op):
    c = fp._ops_clip(op, False, "keyframes.set_interpolation")
    occ = op.get("occurrence") or 1
    here = f"{c['label']} @{fp.js_num(op['atSeconds'])}s {op['matchName']}[{occ}]#{op['index']}"
    mode, name = fp.interpolation_mode(op["mode"], here)
    prm = fp._ops_param(c, op, here)
    keys = (prm.get("keyframes") or []) if prm.get("keyframed") else []
    if not keys:
        raise fp.Coded("PRECONDITION_FAILED", f"{here} has no keyframes. Nothing was changed.")
    was = [0 if k.get("mode") is None else k["mode"] for k in keys]
    method = "ComponentParam#createSetInterpolationAtKeyframeAction"

    def apply():
        for k in keys:
            k["mode"] = mode

    def read_back():
        modes = [0 if k.get("mode") is None else k["mode"] for k in keys]
        return ({"modes": modes, "sources": [MODE_SOURCE] * len(modes), "method": method, "sourceErrors": {}},
                all(m == mode for m in modes))

    return {"target": dict(c["target"], matchName=op["matchName"], occurrence=occ, index=op["index"], keys=len(keys)),
            "keys": [(f"{c['key']}:{op['matchName']}[{occ}]#{op['index']}", "interpolation")],
            "before": {"modes": was}, "after": {"mode": mode, "modeName": name, "method": method},
            "apply": apply, "read_back": read_back}


OPS = {
    "mogrt.insert": ("sequence", _op_mogrt_insert, True),
    "preset.save": ("sequence", _op_preset_save, True),
    "effect.set_instance_name": ("sequence", _op_set_instance_name, False),
    "mogrt.set_text": ("sequence", _op_set_text, False),
    "effect.insert": ("sequence", _op_effect_insert, False),
    "keyframes.set_interpolation": ("sequence", _op_set_interpolation, False),
}
QUERIES = {
    "effect.components": _q_components,
    "keyframes.interpolation": _q_interpolation,
    "mogrt.text": _q_mogrt_text,
    "mogrt.installed_path": _q_installed_path,
}
