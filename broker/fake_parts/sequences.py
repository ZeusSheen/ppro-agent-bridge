"""The sequences reads and ops of the fake panel (plugin/lib/ops_sequences.js).

Per-sequence state lives on the sequence dicts (STATE["sequence"] and STATE["otherSequences"]), so it survives a
sequence switch: "settings" (the SequenceSettings values, as the panel reads them field by field), "zeroPoint",
"workArea" {in, out}; created sequences carry "bin" (their bin path). STATE["openSequences"]: guids of the sequences
open in the Timeline, the most recently activated last (sequence.open / sequence.close). A new sequence is never made
active here (the panel's mocks can do that with the knob createActivates, to test switching back).
"""

import copy
import re

fp = None  # the fake panel module, set by fake_panel.merge_parts

PIXEL_ASPECT = {"SQUARE": "1:1", "DVNTSC": "10:11", "DVNTSCWide": "40:33", "DVPAL": "768:702", "DVPALWide": "1024:702",
                "Anamorphic": "2:1", "DVCProHD": "3:2", "HDAnamorphic1080": "1920:1440"}
FIELD_TYPES = {"PROGRESSIVE": 0, "UPPER_FIRST": 1, "LOWER_FIRST": 2}
VIDEO_DISPLAY = {"FPS_23_976": 110, "FPS_25": 101, "FPS_29_97": 102, "FPS_29_97_NON_DROP": 103, "FRAMES": 109,
                 "FEET_FRAME_16mm": 111, "FEET_FRAME_35mm": 112}
AUDIO_DISPLAY = {"SAMPLE_RATE": 200, "MILLISECONDS": 201}
AUDIO_CHANNELS = {"MONO": 0, "STEREO": 1, "SURROUND_51": 2, "MULTI": 3, "FOUR_CHANNEL": 4, "EIGHT_CHANNEL": 5}
EDITING_MODE = "9678AF98-A7B7-4bdb-B477-7AC9C8DF4A4E"
PRESET_EDITING_MODE = "cc7991f5-c236-4db1-957e-2c71f924e81c"  # what a sequence made from a preset reads (fake)

# (key, getter, setter or None, kind, enum table): the panel's SETTINGS, in its order
SETTINGS = (
    ("frameSize", "getVideoFrameRect", None, "rect", None),
    ("previewFrameSize", "getPreviewFrameRect", "setPreviewFrameRect", "rect", None),
    ("frameRate", "getVideoFrameRate", "setVideoFrameRate", "rate", None),
    ("pixelAspect", "getVideoPixelAspectRatio", "setVideoPixelAspectRatio", "par", PIXEL_ASPECT),
    ("fieldType", "getVideoFieldType", "setVideoFieldType", "enum", FIELD_TYPES),
    ("videoDisplayFormat", "getVideoDisplayFormat", "setVideoDisplayFormat", "enum", VIDEO_DISPLAY),
    ("audioSampleRate", "getAudioSampleRate", "setAudioSampleRate", "rate", None),
    ("audioDisplayFormat", "getAudioDisplayFormat", "setAudioDisplayFormat", "enum", AUDIO_DISPLAY),
    ("audioChannelType", "getAudioChannelType", None, "enum", AUDIO_CHANNELS),
    ("audioChannelCount", "getAudioChannelCount", None, "plain", None),
    ("editingMode", "getEditingMode", "setEditingMode", "plain", None),
    ("maxRenderQuality", "getMaxRenderQuality", "setMaxRenderQuality", "boolean", None),
    ("maximumBitDepth", "getMaximumBitDepth", "setMaximumBitDepth", "boolean", None),
    ("compositeInLinearColor", "getCompositeInLinearColor", "setCompositeInLinearColor", "boolean", None),
    ("previewCodec", "getPreviewCodec", "setPreviewCodec", "plain", None),
    ("previewFileFormat", "getPreviewFileFormat", "setPreviewFileFormat", "plain", None),
)
SETTABLE = tuple(s for s in SETTINGS if s[2])
SCENE_OPERATIONS = ("markers", "cuts", "subclips")
TPS = 254016000000


def _rate(v):
    return {"value": v, "ticksPerFrame": round(TPS / v)}


def _default_settings():
    return {"frameSize": {"width": 1080, "height": 1920}, "previewFrameSize": {"width": 1080, "height": 1920},
            "frameRate": _rate(fp.FPS), "pixelAspect": {"value": "1:1"}, "fieldType": {"value": 0},
            "videoDisplayFormat": {"value": 102}, "audioSampleRate": _rate(48000), "audioDisplayFormat": {"value": 200},
            "audioChannelType": {"value": 1}, "audioChannelCount": 2, "editingMode": EDITING_MODE,
            "maxRenderQuality": False, "maximumBitDepth": False, "compositeInLinearColor": False,
            "previewCodec": 1297106761, "previewFileFormat": 1213486160}


def _settings(seq):
    """The sequence's settings to change (apply() only: created on first use)."""
    return seq.setdefault("settings", _default_settings())


def _view(seq):
    """The sequence's settings to read (changes nothing)."""
    return seq.get("settings") or _default_settings()


def _brief(seq):
    return {"sequence": seq["name"], "guid": seq.get("guid")}


def _key(seq):
    return f"sequence:{seq.get('guid')}"


def _name(value, param):
    if not isinstance(value, str) or value == "":
        raise fp.Coded("BAD_PARAMS", f"{param} must not be empty")
    return value


def _target(ref):
    """The panel's sequenceTarget: a guid, else an exact name; the active sequence when ref is absent."""
    active = fp.STATE.get("sequence")
    if ref is None:
        if active is None:
            raise fp.Coded("NO_SEQUENCE", "Project has no active sequence: name one with `sequence`.")
        return active
    _name(ref, "sequence")
    every = fp._sequences()
    hits = [s for s in every if s.get("guid") is not None and s.get("guid") == ref] or \
        [s for s in every if s["name"] == ref]
    if not hits:
        raise fp.Coded("NOT_FOUND", f'No sequence with guid or name "{ref}" in this project.',
                       data={"sequences": [_brief(s) for s in every]})
    if len(hits) > 1:
        raise fp.Coded("AMBIGUOUS", f'{len(hits)} sequences are named "{ref}": pass its guid (list_sequences).',
                       data={"sequences": [_brief(s) for s in hits]})
    return hits[0]


def _present(seq):
    return any(s is seq for s in fp._sequences())


def _open_list():
    active = fp.STATE.get("sequence")
    return fp.STATE.setdefault("openSequences", [active["guid"]] if active else [])


def _activate(seq):
    guids = _open_list()
    if fp.STATE.get("sequence") is not seq:
        fp._switch_to(seq)
    if seq["guid"] in guids:
        guids.remove(seq["guid"])
    guids.append(seq["guid"])


def _deactivate():
    """No sequence active (the last open one was closed)."""
    seq = fp.STATE.get("sequence")
    if seq is None:
        return
    seq["timeline"] = {k: fp.STATE[k] for k in fp.SEQUENCE_TIMELINE}
    fp.STATE.setdefault("otherSequences", []).append(seq)
    fp.STATE.update(video=[[] for _ in fp.STATE["video"]], audio=[[] for _ in fp.STATE["audio"]], transitions=[],
                    markers=[], sequence=None, selection=[])


def _refuse_taken(name):
    _name(name, "name")
    if any(s["name"] == name for s in fp._sequences()):
        raise fp.Coded("PRECONDITION_FAILED", f'A sequence named "{name}" already exists; nothing was created.')


def _new_sequence(name, **extra):
    seq = dict({"name": name, "guid": fp._next_guid("fake-sequence"), "props": {}}, **extra)
    fp.STATE.setdefault("otherSequences", []).append(seq)
    return seq


def _made(created, name=None):
    """The panel's madeBack: one new sequence, named `name` when given; the active one never switched here."""
    if created is None:
        return {"ran": False}, False
    active = fp.STATE.get("sequence")
    rb = {"created": {"name": created["name"], "guid": created["guid"]},
          "newSequences": [{"sequence": created["name"], "guid": created["guid"]}], "returned": "object",
          "active": active["name"] if active else None, "activeChangedByPremiere": False, "activeRestored": None}
    return rb, name is None or created["name"] == name


def _plain(kind, value, table):
    """A set_settings value as the panel reads it back."""
    if kind == "rate":
        return _rate(value)
    if kind == "rect":
        return {"width": value["width"], "height": value["height"]}
    if kind == "par":
        return {"value": table[value]}
    if kind == "enum":
        return {"value": table[value]}
    return value


def _label(kind, value, table):
    if not table or not isinstance(value, dict):
        return None
    return next((n for n, v in table.items() if v == value.get("value")), None)


def _check_setting(key, kind, v):
    if kind == "rate" and not (fp.is_num(v) and v > 0):
        raise fp.Coded("BAD_PARAMS", f"{key} must be a positive number")
    if kind == "boolean" and not isinstance(v, bool):
        raise fp.Coded("BAD_PARAMS", f"{key} must be true or false")
    if kind == "plain" and not (isinstance(v, str) or fp.is_num(v)):
        raise fp.Coded("BAD_PARAMS", f"{key} must be a string or a number (as sequence.settings reads it)")


# ---------------------------------------------------------------- ops in the transaction

def _op_set_frame_size(env, op):
    for k in ("width", "height"):
        if not op[k] > 0 or op[k] % 2:
            raise fp.Coded("BAD_PARAMS", f"{k} must be a positive even number of pixels ({op[k]} given)")
    seq = _target(op.get("sequence"))
    want = {"width": op["width"], "height": op["height"]}

    def apply():
        _settings(seq)["frameSize"] = dict(want)

    def read_back():
        if not _present(seq):
            return {"found": False}, False
        got = dict(_view(seq)["frameSize"])
        return {"frameSize": got}, got == want

    return {"target": _brief(seq), "keys": [(_key(seq), "settings")],
            "before": {"frameSize": dict(_view(seq)["frameSize"])}, "after": {"frameSize": want},
            "apply": apply, "read_back": read_back}


def _op_set_settings(env, op):
    given = [s for s in SETTABLE if op.get(s[0]) is not None]
    if not given:
        raise fp.Coded("BAD_PARAMS", "give at least one of " + ", ".join(s[0] for s in SETTABLE))
    for key, _, _, kind, _ in given:
        _check_setting(key, kind, op[key])
    seq = _target(op.get("sequence"))
    before = {s[0]: copy.deepcopy(_view(seq)[s[0]]) for s in given}
    after = {s[0]: op[s[0]] for s in given}

    def apply():
        for key, _, _, kind, table in given:
            _settings(seq)[key] = _plain(kind, op[key], table)

    def read_back():
        if not _present(seq):
            return {"found": False}, False
        values = {s[0]: copy.deepcopy(_view(seq)[s[0]]) for s in given}
        ignored = [key for key, _, _, kind, table in given if values[key] != _plain(kind, op[key], table)]
        return {"values": values, "ignored": ignored, "unreadable": []}, not ignored

    return {"target": _brief(seq), "keys": [(_key(seq), "settings")], "before": before, "after": after,
            "apply": apply, "read_back": read_back}


def _op_set_zero_point(env, op):
    seq = _target(op.get("sequence"))
    want = fp.snap(op["seconds"])

    def apply():
        seq["zeroPoint"] = want

    def read_back():
        if not _present(seq):
            return {"found": False}, False
        got = seq.get("zeroPoint", 0.0)
        return {"zeroPointSeconds": got}, fp._near(got, want, env["half"])

    return {"target": _brief(seq), "keys": [(_key(seq), "zeroPoint")],
            "before": {"zeroPointSeconds": seq.get("zeroPoint", 0.0)}, "after": {"zeroPointSeconds": want},
            "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- direct ops

def _op_workarea_set(env, op):
    seq = _target(op.get("sequence"))
    has_in, has_out = fp.is_num(op.get("inSeconds")), fp.is_num(op.get("outSeconds"))
    method = ("setWorkAreaInOutPoints" if has_in and has_out else "setWorkAreaInPoint" if has_in
              else "setWorkAreaOutPoint")
    area = seq.get("workArea") or {"in": 0.0, "out": 0.0}
    in_s = fp.snap(op["inSeconds"]) if has_in else area["in"]
    out_s = fp.snap(op["outSeconds"]) if has_out else area["out"]
    if out_s <= in_s:
        raise fp.Coded("BAD_PARAMS", "outSeconds must be after inSeconds (on the frame grid)" if has_in and has_out else
                       f"the work area would end before it starts (in {fp.js_num(round(in_s, 3))} s, out "
                       f"{fp.js_num(round(out_s, 3))} s, on the frame grid)")

    def apply():
        if not _present(seq):
            raise fp.Coded("NOT_FOUND", f'Sequence "{seq["name"]}" ({seq.get("guid")}) is no longer in the project.')
        seq["workArea"] = {"in": in_s, "out": out_s}

    def read_back():
        if not _present(seq):
            return {"found": False}, False
        got = seq.get("workArea") or {"in": 0.0, "out": 0.0}
        return ({"method": method, "inPoint": got["in"], "outPoint": got["out"]},
                fp._near(got["in"], in_s, env["half"]) and fp._near(got["out"], out_s, env["half"]))

    return {"target": _brief(seq), "keys": [(_key(seq), "workArea")],
            "before": {"inPoint": area["in"], "outPoint": area["out"]},
            "after": {"method": method, "inPoint": in_s, "outPoint": out_s}, "apply": apply, "read_back": read_back}


def _op_create(env, op):
    _refuse_taken(op["name"])
    made = {}

    method = "createSequenceWithPresetPath" if op.get("presetPath") else "createSequence"

    def apply():
        made["seq"] = _new_sequence(op["name"], bin="")
        if op.get("presetPath"):  # a preset's own editing mode and preview format (the ARRI presets' values) and
            # the frame rate / height its file name gives ("ARRI 1080p 25fps.sqpreset"), 16:9
            settings = dict(_default_settings(), editingMode=PRESET_EDITING_MODE, previewCodec=1297107278,
                            previewFileFormat="I-Frame Only MPEG")
            base = re.split(r"[\\/]", op["presetPath"])[-1]
            fps, height = re.search(r"(\d+(?:\.\d+)?)\s*fps", base, re.I), re.search(r"(\d{3,4})p", base)
            if fps:
                settings["frameRate"] = _rate(float(fps.group(1)))
            if height:
                h = int(height.group(1))
                settings["frameSize"] = settings["previewFrameSize"] = {"width": h * 16 // 9, "height": h}
            made["seq"]["settings"] = settings

    def read_back():
        rb, ok = _made(made.get("seq"), op["name"])
        rb["method"] = method
        return rb, ok

    return {"target": {"sequence": op["name"], "presetPath": op.get("presetPath")},
            "keys": [(f"sequence:new:{op['name']}", "create")], "after": {"created": op["name"]},
            "apply": apply, "read_back": read_back}


def _op_create_from_media(env, op):
    _refuse_taken(op["name"])
    refs = []
    for ref in op["items"]:
        _name(ref, "items[]")
        bin_path, _, name = ref.rpartition("/")
        item = fp.resolve(name, fp._bin_path(bin_path) if "/" in ref else None)
        refs.append(fp.item_ref(item))
    bin_path = fp._bin_path(op["bin"]) if isinstance(op.get("bin"), str) else None
    if bin_path:
        fp._ops_require_bin(bin_path)
    made = {}

    def apply():
        made["seq"] = _new_sequence(op["name"], bin=bin_path or "", media=refs)

    def read_back():
        rb, ok = _made(made.get("seq"), op["name"])
        if made.get("seq"):
            rb["bin"] = made["seq"]["bin"]
            ok = ok and (bin_path is None or made["seq"]["bin"] == bin_path)
        return rb, ok

    return {"target": {"sequence": op["name"], "items": refs, "bin": bin_path},
            "keys": [(f"sequence:new:{op['name']}", "create")], "after": {"created": op["name"], "bin": bin_path},
            "apply": apply, "read_back": read_back}


def _op_open(env, op):
    seq = _target(op["sequence"])
    was_active = seq is fp.STATE.get("sequence")

    def apply():
        _activate(seq)

    def read_back():
        active = fp.STATE.get("sequence")
        rb = {"returned": True, "active": active["name"] if active else None,
              "activeGuid": active.get("guid") if active else None}
        return rb, active is seq

    return {"target": _brief(seq), "keys": [(_key(seq), "open")], "before": {"active": was_active},
            "after": {"active": True}, "apply": apply, "read_back": read_back}


def _op_close(env, op):
    seq = _target(op["sequence"])
    was_active = seq is fp.STATE.get("sequence")

    def apply():
        guids = _open_list()
        if seq["guid"] in guids:
            guids.remove(seq["guid"])
        if fp.STATE.get("sequence") is seq:
            nxt = next((s for g in reversed(guids) for s in fp._sequences() if s["guid"] == g and s is not seq), None)
            if nxt is not None:
                fp._switch_to(nxt)
            else:
                _deactivate()

    def read_back():
        active = fp.STATE.get("sequence")
        rb = {"returned": True, "inProject": _present(seq), "active": active["name"] if active else None,
              "activeGuid": active.get("guid") if active else None}
        return rb, _present(seq) and active is not seq

    return {"target": _brief(seq), "keys": [(_key(seq), "open")], "before": {"active": was_active},
            "after": {"open": False}, "apply": apply, "read_back": read_back}


def _op_delete(env, op):
    seq = _target(op["sequence"])
    if seq is fp.STATE.get("sequence"):
        raise fp.Coded("PRECONDITION_FAILED", f'"{seq["name"]}" is the active sequence; make another one active first '
                                              "(set_active_sequence). Nothing was deleted.")

    def apply():
        if not _present(seq):
            raise fp.Coded("NOT_FOUND", f'Sequence "{seq["name"]}" ({seq.get("guid")}) is no longer in the project.')
        fp.STATE["otherSequences"] = [s for s in fp.STATE["otherSequences"] if s is not seq]
        guids = _open_list()
        if seq["guid"] in guids:
            guids.remove(seq["guid"])

    def read_back():
        gone = not _present(seq)
        return {"deleted": gone, "sequenceCount": len(fp._sequences())}, gone

    return {"target": _brief(seq), "keys": [(_key(seq), "*")], "before": {"sequence": seq["name"], "guid": seq["guid"]},
            "after": {"deleted": True}, "apply": apply, "read_back": read_back}


def _op_subsequence(env, op):
    seq = _target(op.get("sequence"))
    expect = None
    if fp.is_num(op.get("fromSeconds")):
        expect = {"inPoint": fp.snap(op["fromSeconds"]), "outPoint": fp.snap(op["toSeconds"])}
        if expect["outPoint"] <= expect["inPoint"]:
            raise fp.Coded("BAD_PARAMS", "toSeconds must be after fromSeconds (on the frame grid)")
    points = lambda: {"inPoint": seq.get("inPoint", fp.OPS_UNSET), "outPoint": seq.get("outPoint", fp.OPS_UNSET)}  # noqa: E731
    made = {}

    def apply():
        rng = made["range"] = points()
        if rng["inPoint"] is None or rng["outPoint"] is None or rng["outPoint"] <= rng["inPoint"]:
            raise fp.Coded("PRECONDITION_FAILED", f'"{seq["name"]}" has no in and out point: set them first '
                                                  "(sequence.set_in_out before this op, in the same request). No "
                                                  "subsequence was made.", data=rng)
        if expect and not (fp._near(rng["inPoint"], expect["inPoint"], env["half"])
                           and fp._near(rng["outPoint"], expect["outPoint"], env["half"])):
            raise fp.Coded("PRECONDITION_FAILED", f'"{seq["name"]}" runs from {round(rng["inPoint"], 3)}s to '
                                                  f'{round(rng["outPoint"], 3)}s (in / out), not the range asked: set '
                                                  "them first (sequence.set_in_out before this op). No subsequence "
                                                  "was made.", data=rng)
        made["seq"] = _new_sequence(f'{seq["name"]} Subsequence', bin="")

    def read_back():
        rb, ok = _made(made.get("seq"))
        rb["range"] = made.get("range")
        return rb, ok

    after = {"subsequence": True}
    if expect:
        after["range"] = expect
    return {"target": _brief(seq), "keys": [(_key(seq), "subsequence")], "before": points(), "after": after,
            "apply": apply, "read_back": read_back}


def _scene_counts():
    return {"markers": len(fp.STATE["markers"]), "clips": sum(len(t) for t in fp.STATE["video"] + fp.STATE["audio"]),
            "projectItems": len(fp.STATE["items"])}


def _item_refs(clips):
    """The project items behind the selected clips, once each (the panel's itemRefsOf)."""
    refs = []
    for clip in clips:
        hits = fp.match_items(clip["name"])
        if hits and fp.item_ref(hits[0]) not in refs:
            refs.append(fp.item_ref(hits[0]))
    return refs


def _item_marker_counts(refs):
    """Markers on each project item (STATE["itemMarkers"] {ref: [marker]}; the panel: Markers.getMarkers(item))."""
    own = fp.STATE.get("itemMarkers") or {}
    return {ref: len(own.get(ref) or []) for ref in refs}


def _new_markers_where(before, after):
    where = ["sequence"] if after["markers"] > before["markers"] else []
    return where + [f"item {r}" for r, n in before["itemMarkers"].items() if (after["itemMarkers"].get(r) or 0) > n]


def _op_scene_detect(env, op):
    _, seq = fp.require_sequence()
    name = op.get("operation") or "markers"
    if not fp.STATE.get("selection"):
        raise fp.Coded("PRECONDITION_FAILED", f'Nothing is selected in the Timeline of "{seq["name"]}": select the '
                                              "clips first (select_items). Nothing was changed.")
    before = _scene_counts()
    refs = _item_refs(fp.STATE["selection"])
    before["itemMarkers"] = _item_marker_counts(refs)
    selected = len(fp.STATE["selection"])

    def apply():
        if fp.STATE.get("sequence") is not seq:
            raise fp.Coded("PRECONDITION_FAILED", f'"{seq["name"]}" is no longer the active sequence; scene edit '
                                                  "detection was not run.")
        fp.STATE.setdefault("sceneDetections", []).append({"operation": name, "selected": selected})
        if name == "markers":  # the fake "finds" one cut in the middle of each selected clip (Premiere: in the
            for clip in fp.STATE["selection"]:  # background, later; uxp_live polls the markers for it)
                fp.STATE["markers"].append({"name": "Scene edit", "atSeconds": (clip["start"] + clip["end"]) / 2,
                                            "durationSeconds": 0, "type": "Comment", "comments": "",
                                            "guid": f"fake-scene-{len(fp.STATE['markers'])}"})
        elif name == "cuts":  # one cut in the middle of each selected clip (Premiere: APPLYCUT razors the clip)
            for clip in list(fp.STATE["selection"]):
                for kind in ("video", "audio"):
                    for idx, tr in enumerate(fp.STATE[kind]):
                        if any(c is clip for c in tr):
                            fp._razor_cut(kind, idx, clip, fp.snap((clip["start"] + clip["end"]) / 2))

    def read_back():
        after = _scene_counts()
        after["itemMarkers"] = _item_marker_counts(refs)
        return {"returned": True, "operation": name, "before": before, "after": after,
                "newMarkersOn": _new_markers_where(before, after),
                "call": {"selection": "Sequence#getSelection (the Timeline selection, e.g. made by select_items)",
                         "passed": selected, "promise": True, "resolvedMs": 0, "resolved": True}}, True

    return {"target": {"sequence": seq["name"], "guid": seq.get("guid"), "selected": selected},
            "keys": [(_key(seq), "sceneDetection")], "before": before, "after": {"operation": name},
            "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- reads

def _q_settings(p):
    fp.require_project()
    seq = _target(p.get("sequence"))
    values = _view(seq)
    entries = []
    for key, getter, _, kind, table in SETTINGS:
        row = {"name": key, "api": f"SequenceSettings#{getter}", "status": "ok", "value": copy.deepcopy(values[key])}
        label = _label(kind, values[key], PIXEL_ASPECT if kind == "par" else table)
        if label is not None:
            row["label"] = label
        entries.append(row)
    entries += [
        {"name": "zeroPoint", "api": "Sequence#getZeroPoint", "status": "ok", "value": seq.get("zeroPoint", 0.0)},
        {"name": "videoTimeDisplayFormat", "api": "Sequence#getSequenceVideoTimeDisplayFormat", "status": "ok",
         "value": {"type": values["videoDisplayFormat"]["value"]}},
        {"name": "audioTimeDisplayFormat", "api": "Sequence#getSequenceAudioTimeDisplayFormat", "status": "ok",
         "value": {"type": values["audioDisplayFormat"]["value"]}},
        {"name": "doneAnalyzingForVideoEffects", "api": "Sequence#isDoneAnalyzingForVideoEffects", "status": "ok",
         "value": True},
    ]
    rate = values["frameRate"]["value"]
    return {"what": "sequence.settings", "sequence": seq["name"], "guid": seq.get("guid"),
            "frameSize": dict(values["frameSize"]), "timebase": str(round(TPS / rate)), "fps": round(rate, 3),
            "count": len(entries), "entries": entries}


def _q_workarea(p):
    fp.require_project()
    seq = _target(p.get("sequence"))
    area = seq.get("workArea") or {"in": 0.0, "out": 0.0}
    return {"what": "workarea", "sequence": seq["name"], "guid": seq.get("guid"), "inPoint": area["in"],
            "outPoint": area["out"]}


OPS = {  # (needs, plan, direct): the order of ppro_bridge/spec_parts/sequences.json
    "sequence.set_frame_size": ("project", _op_set_frame_size, False),
    "sequence.set_settings": ("project", _op_set_settings, False),
    "sequence.set_zero_point": ("project", _op_set_zero_point, False),
    "workarea.set": ("project", _op_workarea_set, True),
    "sequence.create": ("project", _op_create, True),
    "sequence.create_from_media": ("project", _op_create_from_media, True),
    "sequence.open": ("project", _op_open, True),
    "sequence.close": ("project", _op_close, True),
    "sequence.delete": ("project", _op_delete, True),
    "sequence.subsequence": ("project", _op_subsequence, True),
    "scene.detect_edits": ("sequence", _op_scene_detect, True),
}
QUERIES = {"sequence.settings": _q_settings, "workarea": _q_workarea}
