"""The export and app-level reads and ops of the fake panel (plugin/lib/ops_export.js).

Nothing is rendered: an encode is a record in a queue, an area render an export job that is done at once
(export_status shows it); each writes a silent WAV as long as asked to its outputPath (as export_sequence does), unless
PPRO_FAKE_EXPORT_NOFILES is set (the parity tests: the mocks write nothing). Files are real (os.path): a test points
paths at a temporary folder.
State of its own in fp.STATE, made lazily (fake_panel.reset() drops it):
  export_encodes     [{"call", "outputPath", "presetPath", "area", ...}]: the encodes queued
  export_batches     how often export.batch_start ran; export_launches: export.launch_encoder
  export_xmp         {"embedded", "sidecar"}: the last values set (no getter reads them)
  export_prefs       {constant value: "true" / "false"} over PREF_DEFAULTS
  export_workspace   the workspace last loaded (no getter reads it)
  export_purges      how often the media cache was purged
  export_source      {"clip": name or None, "position": seconds}: the Source Monitor
Knobs (tests): export_fileCheck (default True; False: UNSUPPORTED, a panel without uxp in its ops deps),
export_ame (default True: Media Encoder installed), export_workspaces (default WORKSPACES).
"""

import os
import re

fp = None  # the fake panel module, set by fake_panel.merge_parts

TPS = 254016000000
EARLY_S = 3  # the panel's EARLY_MS in seconds (notes only)
SOURCE_TOL = 0.05
WORKSPACES = ["Editing", "Color", "Audio"]  # the harness mock's getWorkspaceIDs
SETTABLE = ("SHOW_QUICKSTART_DIALOG", "AUTO_PEAK_GENERATION")
PREF_KEYS = {"AUTO_PEAK_GENERATION": "BE.Prefs.Audio.AutoPeakGeneration", "IMPORT_WORKSPACE": "FE.Prefs.ImportWorkspace",
             "SHOW_QUICKSTART_DIALOG": "MZ.Prefs.ShowQuickstartDialog"}  # every other key's value is its name
PREF_DEFAULTS = {"MZ.Prefs.ShowQuickstartDialog": "true", "BE.Prefs.Audio.AutoPeakGeneration": "true",
                 "FE.Prefs.ImportWorkspace": "false", "UNDO_MAX_LEVELS": "32"}  # the mock's; others ""
ENCODE_AREAS = {"full": 0, "in_out": 1, "work_area": 2}  # the panel's (ExtendScript's encoder numbers)
SAMPLE_GUID = "6a9c2f4e-1b3d-4e5f-8a7b-9c0d1e2f3a4b"
NOTE_ENCODE = (f"Adobe Media Encoder renders the file: watch outputPath (a pending call has not answered within "
               f"{EARLY_S} s)")


# ---------------------------------------------------------------- helpers

def _norm(p):
    return re.sub(r"/+$", "", str(p or "").replace("\\", "/")).lower()


def _same(a, b):
    return _norm(a) != "" and _norm(a) == _norm(b)


def _parent(p):
    return re.sub(r"[\\/][^\\/]*$", "", re.sub(r"[\\/]+$", "", str(p)))


def _kind(p):
    return "file" if os.path.isfile(p) else "folder" if os.path.isdir(p) else None


def _need_files(what):
    if fp.STATE.get("export_fileCheck", True) is False:
        raise fp.Coded("UNSUPPORTED", f"This panel cannot check files (no file access in the ops modules), so {what}. "
                                      "Nothing was changed.")


def _need_file(p, param):
    if _kind(p) != "file":
        raise fp.Coded("NOT_FOUND", f'{param}: the file "{p}" does not exist. Nothing was changed.')


def _check_output(op):
    out = fp._ops_name(op.get("outputPath"), "outputPath")
    kind = _kind(out)
    if kind == "folder":
        raise fp.Coded("PRECONDITION_FAILED", f'outputPath "{out}" is a folder: give a file name. Nothing was exported.')
    if kind == "file" and op.get("overwrite") is not True:
        raise fp.Coded("PRECONDITION_FAILED", f'"{out}" exists already: pass overwrite: true to replace it. Nothing was '
                                              "exported.")
    if _kind(_parent(out)) != "folder":
        raise fp.Coded("NOT_FOUND", f'outputPath: the folder of "{out}" does not exist. Nothing was exported.')
    return out, kind == "file"


def _require_ame():
    if fp.STATE.get("export_ame", True) is False:
        raise fp.Coded("PRECONDITION_FAILED", "Adobe Media Encoder is not installed (EncoderManager#isAMEInstalled is "
                                              "false): encodes, the batch and the encoder launch go through it. Nothing "
                                              "was queued.")


def _bad(message):
    return fp.Coded("BAD_PARAMS", message)


def _find_item(ref):
    fp._ops_name(ref, "item")
    path = fp._bin_path(ref)
    if not path:
        raise _bad("item: the root bin is not an item")
    rows = [{"kind": "bin", "path": b, "name": b.rpartition("/")[2]} for b in sorted(fp.all_bins())]
    rows += [{"kind": "clip", "path": fp._join_bin(i["bin"], i["name"]), "name": i["name"], "duration": i.get("duration")}
             for i in fp.STATE["items"]]
    hits = [r for r in rows if r["path"] == path]
    if not hits and "/" not in path:
        hits = [r for r in rows if r["name"] == path]
    if not hits:
        raise fp.Coded("NOT_FOUND", f'No project item or bin "{path}" in the project (query bins lists them).')
    if len(hits) > 1:
        raise fp.Coded("AMBIGUOUS", f'{len(hits)} project items are "{path}" ('
                       + ", ".join(f"{h['kind']} {h['path']}" for h in hits)
                       + "): name one by its full path (rename one first if they share it).")
    if hits[0]["kind"] != "clip":
        raise _bad(f'item: "{hits[0]["path"]}" is a bin')
    return hits[0]


def _source():
    return fp.STATE.setdefault("export_source", {"clip": None, "position": 0.0})


def _source_now():
    return fp.STATE.get("export_source") or {"clip": None, "position": 0.0}


def _pref_key(name):
    return PREF_KEYS.get(name, name)


def _pref_value(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("true", "false"):
        return v.strip().lower() == "true"
    return v


def _pref_get(name):
    key = _pref_key(name)
    return (fp.STATE.get("export_prefs") or {}).get(key, PREF_DEFAULTS.get(key, ""))


def _write(out, seconds):
    """The stand-in for a render: a silent WAV of `seconds` at `out` (none with PPRO_FAKE_EXPORT_NOFILES)."""
    if not os.environ.get("PPRO_FAKE_EXPORT_NOFILES"):
        fp.silent_wav(out, max(float(seconds or 0), 0.1))


def _encode_after(op, out, area):
    value = op["workAreaValue"] if isinstance(op.get("workAreaValue"), int) else ENCODE_AREAS[area]
    return {"outputPath": out, "presetPath": op["presetPath"], "area": area, "areaValue": value,
            "startNow": op.get("startNow") is not False, "removeWhenDone": op.get("removeWhenDone") is not False}


def _encode_read_back(call, out):
    def read_back():
        return {"call": call, "state": "returned", "returned": True, "outputExists": os.path.isfile(out),
                "note": NOTE_ENCODE}, True
    return read_back


def _encode_plan(op):
    _need_files("it queues nothing")
    _require_ame()
    _need_file(fp._ops_name(op.get("presetPath"), "presetPath"), "presetPath")
    return _check_output(op)


# ---------------------------------------------------------------- ops

def _op_encode_file(env, op):
    out, existed = _encode_plan(op)
    path = fp._ops_name(op.get("path"), "path")
    _need_file(path, "path")
    if _same(path, out):
        raise _bad("outputPath is the input file itself")
    has_range = isinstance(op.get("inSeconds"), (int, float))
    if has_range and not op["outSeconds"] > op["inSeconds"]:
        raise _bad("outSeconds must be after inSeconds")
    area = op.get("workArea") or ("in_out" if has_range else "full")
    after = dict(_encode_after(op, out, area), inSeconds=op["inSeconds"] if has_range else None,
                 outSeconds=op["outSeconds"] if has_range else None)

    def apply():
        fp.STATE.setdefault("export_encodes", []).append(dict(after, call="encodeFile", path=path))
        _write(out, op["outSeconds"] - op["inSeconds"] if has_range else os.environ.get("PPRO_FAKE_EXPORT_SECONDS", 1.0))

    return {"target": {"path": path, "outputPath": out}, "keys": [(f"file:{_norm(out)}", "encode")],
            "before": {"outputExists": existed}, "after": after, "apply": apply,
            "read_back": _encode_read_back("encodeFile", out)}


def _op_encode_item(env, op):
    out, existed = _encode_plan(op)
    t = _find_item(op.get("item"))
    after = _encode_after(op, out, op.get("workArea") or "full")

    def apply():
        fp.STATE.setdefault("export_encodes", []).append(dict(after, call="encodeProjectItem", item=t["path"]))
        _write(out, t["duration"])

    return {"target": {"item": t["path"], "outputPath": out}, "keys": [(f"file:{_norm(out)}", "encode")],
            "before": {"outputExists": existed}, "after": after, "apply": apply,
            "read_back": _encode_read_back("encodeProjectItem", out)}


def _simple_encoder_op(call, key, state_key, after):
    def plan(env, op):
        _require_ame()

        def apply():
            fp.STATE[state_key] = fp.STATE.get(state_key, 0) + 1

        def read_back():
            return {"call": call, "state": "returned", "returned": True}, True

        return {"target": {"encoder": "Adobe Media Encoder"}, "keys": [key], "after": dict(after), "apply": apply,
                "read_back": read_back}
    return plan


def _op_set_xmp(env, op):
    want = [k for k in ("embedded", "sidecar") if isinstance(op.get(k), bool)]
    if not want:
        raise _bad("give embedded or sidecar (true / false)")
    after = {k: op[k] for k in want}

    def apply():
        fp.STATE.setdefault("export_xmp", {}).update(after)

    def read_back():
        return {"returned": {k: True for k in want},
                "note": "no getter reads the XMP switches back: verified is the calls' own answer"}, True

    return {"target": {"encoder": "XMP metadata of exported files"}, "keys": [("encoder:xmp", k) for k in want],
            "after": after, "apply": apply, "read_back": read_back}


def _op_sequence_area(env, op):
    _need_files("it renders nothing")
    jobs = fp.STATE.setdefault("exports", [])
    busy = next((j for j in jobs if j["state"] == "running"), None)
    if busy:
        raise fp.Coded("PRECONDITION_FAILED", f"Export job {busy['jobId']} is still running ({busy['outputPath']}): wait "
                                              "for it (export_status). Nothing was rendered.", data={"jobId": busy["jobId"]})
    _need_file(fp._ops_name(op.get("presetPath"), "presetPath"), "presetPath")
    out, existed = _check_output(op)
    seq = fp.STATE["sequence"]
    rng = None
    if op["area"] == "in_out":
        rng = [seq.get("inPoint"), seq.get("outPoint")]
        if rng[0] is None or rng[1] is None or not rng[1] > rng[0]:
            raise fp.Coded("PRECONDITION_FAILED", f'The sequence "{seq["name"]}" has no in / out range '
                                                  "(sequence.set_in_out). Nothing was rendered.")
    elif op["area"] == "work_area":
        area = seq.get("workArea") or {"in": 0.0, "out": 0.0}
        rng = [area["in"], area["out"]]
        if not rng[1] > rng[0]:
            raise fp.Coded("PRECONDITION_FAILED", f'The sequence "{seq["name"]}" has an empty work area (workarea.set). '
                                                  "Nothing was rendered.")
    holder = {}

    def apply():
        job = {"jobId": f"export-{len(jobs) + 1}", "kind": "render", "state": "done", "progress": None,
               "progressRaw": None, "outputPath": out, "preset": op["presetPath"],
               "workAreaOnly": op["area"] == "work_area", "sequence": seq["name"], "startedAt": fp.now_ms(),
               "finishedAt": fp.now_ms(), "lastEventAt": None, "endEvent": None, "error": None, "settledBy": "promise",
               "returned": True, "pending": False, "events": {}, "routes": {}, "eventKeys": {}, "eventSample": {},
               "listeners": [], "listenerErrors": [], "options": {"area": op["area"]}, "_polls": 0, "_result": "done"}
        jobs.append(job)
        holder["job"] = job
        end = max([it["end"] for t in fp.STATE["video"] + fp.STATE["audio"] for it in t] or [1.0])
        _write(out, rng[1] - rng[0] if rng else end)

    def read_back():
        job = holder.get("job")
        return {"jobId": job["jobId"] if job else None, "state": job["state"] if job else None,
                "fileWritten": os.path.isfile(out),
                "note": "a running job ends in export_status (export_video --job waits for it)"}, \
            bool(job) and job["state"] in ("done", "running")

    return {"target": {"sequence": seq["name"], "outputPath": out}, "keys": [(f"file:{_norm(out)}", "encode")],
            "before": {"outputExists": existed, "range": [round(x, 6) if isinstance(x, (int, float)) else x for x in rng]
                                                        if rng else None},
            "after": {"outputPath": out, "presetPath": op["presetPath"], "area": op["area"]},
            "apply": apply, "read_back": read_back}


def _op_workspace_load(env, op):
    wid = fp._ops_name(op.get("id"), "id")
    ids = list(fp.STATE.get("export_workspaces") or WORKSPACES)
    if wid not in ids:
        raise fp.Coded("NOT_FOUND", f'No workspace "{wid}" (app.info lists them, in the UI language: {", ".join(ids)}).',
                       data={"workspaces": ids})

    def apply():
        fp.STATE["export_workspace"] = wid

    def read_back():
        return {"returned": True, "current": None,
                "note": "no getter reads the current workspace back on this build: verified is the call's own "
                        "answer"}, True

    return {"target": {"workspace": wid}, "keys": [("app:workspace", "load")], "before": {"current": None},
            "after": {"workspace": wid}, "apply": apply, "read_back": read_back}


def _op_set_preference(env, op):
    if op["key"] not in SETTABLE:
        raise _bad(f"key: only {', '.join(SETTABLE)} can be set")
    persistent = op.get("persistent") is True
    before = _pref_value(_pref_get(op["key"]))

    def apply():
        fp.STATE.setdefault("export_prefs", {})[_pref_key(op["key"])] = "true" if op["value"] else "false"

    def read_back():
        got = _pref_value(_pref_get(op["key"]))
        return {"value": got, "returned": True}, got is op["value"]

    return {"target": {"key": op["key"]}, "keys": [(f"app:preference:{op['key']}", "value")], "before": {"value": before},
            "after": {"value": op["value"], "persistent": persistent}, "apply": apply, "read_back": read_back}


def _op_purge(env, op):
    def apply():
        fp.STATE["export_purges"] = fp.STATE.get("export_purges", 0) + 1

    def read_back():
        return {"call": "purgeMediaCache", "state": "returned", "returned": True}, True

    return {"target": {"cache": "Premiere's media cache"}, "keys": [("app:mediacache", "*")], "after": {"purged": True},
            "apply": apply, "read_back": read_back}


def _require_clip(op_name):
    now = _source_now()
    if not now["clip"]:
        raise fp.Coded("PRECONDITION_FAILED", f"No clip is open in the Source Monitor (source.open first): {op_name} did "
                                              "nothing.")
    return now


def _op_source_open(env, op):
    has_item = isinstance(op.get("item"), str)
    if has_item == isinstance(op.get("path"), str):
        raise _bad("give item or path, not both")
    if has_item:
        t = _find_item(op["item"])
        want, target = t["name"], {"item": t["path"]}
    else:
        _need_files("it opens nothing")
        path = fp._ops_name(op["path"], "path")
        _need_file(path, "path")
        want, target = re.sub(r"^.*[\\/]", "", re.sub(r"[\\/]+$", "", path)), {"path": path}
    before = _source_now()["clip"]

    def apply():
        _source().update(clip=want, position=0.0)

    def read_back():
        got = _source_now()["clip"]
        return {"clip": got, "returned": True}, got == want

    return {"target": target, "keys": [("source:monitor", "clip")], "before": {"clip": before}, "after": {"clip": want},
            "apply": apply, "read_back": read_back}


def _op_source_play(env, op):
    now = _require_clip("source.play")
    speed = op["speed"] if isinstance(op.get("speed"), (int, float)) else 1
    before = now["position"]

    def apply():
        _source()["position"] = round(before + 0.8 * speed, 6)

    def read_back():
        got = _source_now()["position"]
        moved = False if speed == 0 else abs(got - before) > SOURCE_TOL / 5  # speed 0 stops: the position stays
        return {"positionSeconds": got, "moved": moved, "returned": True}, (not moved) if speed == 0 else moved

    return {"target": {"clip": now["clip"]}, "keys": [("source:monitor", "playing")], "before": {"positionSeconds": before},
            "after": {"speed": speed}, "apply": apply, "read_back": read_back}


def _op_source_position(env, op):
    now = _require_clip("source.set_position")

    def apply():
        _source()["position"] = float(op["seconds"])

    def read_back():
        got = _source_now()["position"]
        return {"positionSeconds": got, "returned": True}, abs(got - op["seconds"]) <= SOURCE_TOL

    return {"target": {"clip": now["clip"]}, "keys": [("source:monitor", "position")],
            "before": {"positionSeconds": now["position"]}, "after": {"positionSeconds": op["seconds"]},
            "apply": apply, "read_back": read_back}


def _op_source_close(env, op):
    every = op.get("all") is True
    before = _source_now()["clip"]

    def apply():
        _source().update(clip=None, position=0.0)

    def read_back():
        got = _source_now()["clip"]
        return {"clip": got, "returned": True, "note": None}, got is None if every else (got is None or not before or got != before)

    return {"target": {"clip": before}, "keys": [("source:monitor", "*")], "before": {"clip": before},
            "after": {"all": every}, "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- reads

def _row(name, api, value, status="ok"):
    return {"name": name, "api": api, "status": status, "value": value}


def _q_extension(p):
    _, seq = fp.require_sequence()
    preset = fp._ops_name(p.get("presetPath"), "presetPath")
    if fp.STATE.get("export_fileCheck", True) is not False and _kind(preset) is None:
        raise fp.Coded("NOT_FOUND", f'presetPath: the file "{preset}" does not exist.')
    ext = ".wav" if "wav" in os.path.basename(preset).lower() else ".mp4"  # the mock's
    return {"what": "export.extension", "sequence": seq["name"], "count": 1,
            "entries": [_row("extension", "EncoderManager.getExportFileExtension", ext)]}


def _q_info(p):
    fp.check_guard_only()
    entries = [_row("isAEInstalled", "Utils.isAEInstalled", fp.STATE.get("project_aeInstalled", True) is not False),
               _row("isAMEInstalled", "EncoderManager#isAMEInstalled", fp.STATE.get("export_ame", True) is not False),
               _row("workspaces", "WorkspacesManager#getWorkspaceIDs", list(fp.STATE.get("export_workspaces") or WORKSPACES)),
               _row("currentWorkspace", "WorkspacesManager (no getter for the current workspace on this build)", None,
                    "absent")]
    return {"what": "app.info", "count": len(entries), "entries": entries}


def _q_preference(p):
    fp.check_guard_only()
    key = _pref_key(p["key"])
    return {"what": "app.preference", "count": 1,
            "entries": [_row(p["key"], f"AppPreference.getValue({key})", _pref_value(_pref_get(p["key"])))]}


def _tv(ticks):
    return {"seconds": round(ticks / TPS, 6), "ticks": str(int(ticks))}


def _timecode(ticks, tpf, fps, display):
    """The mock's timeToTimecode: FRAMES a frame count, else HH:MM:SS:FF on the rounded rate (no drop frame)."""
    frames = int(ticks // tpf)
    if display == "FRAMES":
        return str(frames)
    nominal = max(1, round(fps))
    ff, total = frames % nominal, frames // nominal
    return f"{total // 3600:02d}:{total // 60 % 60:02d}:{total % 60:02d}:{ff:02d}"


def _from_timecode(tc, tpf, fps, display):
    if display == "FRAMES":
        return int(tc) * tpf
    h, m, s, f = (int(x) for x in re.split(r"[:;]", tc))
    nominal = max(1, round(fps))
    return ((h * 3600 + m * 60 + s) * nominal + f) * tpf


def _q_time(p):
    fp.check_guard_only()
    has_tc = isinstance(p.get("timecode"), str)
    if has_tc == isinstance(p.get("seconds"), (int, float)):
        raise _bad("give timecode or seconds, not both")
    fps = p["frameRate"]
    display = p.get("display") or "FRAMES"
    tpf = round(TPS / fps)
    entries = [_row("frameRate", "FrameRate.createWithValue", {"value": fps, "ticksPerFrame": tpf})]
    if has_tc:
        try:
            t = _from_timecode(p["timecode"], tpf, fps, display)
        except ValueError:
            entries.append({"name": "time", "api": "TickTime.timecodeToTime", "status": "threw", "value": None,
                            "error": "mock: not a timecode"})
            return {"what": "time.convert", "count": len(entries), "entries": entries}
        entries.append(_row("time", "TickTime.timecodeToTime", _tv(t)))
    else:
        t = round(p["seconds"] * TPS)
        entries.append(_row("time", "TickTime.createWithSeconds", _tv(t)))
    aligned = (t // tpf) * tpf
    frame = int(aligned // tpf)
    guid = (fp.STATE.get("project") or {}).get("guid") or SAMPLE_GUID
    entries += [_row("timecode", "TickTime.timeToTimecode", _timecode(t, tpf, fps, display)),
                _row("alignToFrame", "TickTime#alignToFrame", _tv(aligned)),
                _row("alignToNearestFrame", "TickTime#alignToNearestFrame", _tv(round(t / tpf) * tpf)),
                _row("frame", "alignToFrame ticks / FrameRate#ticksPerFrame", frame),
                _row("createWithFrameAndFrameRate", "TickTime.createWithFrameAndFrameRate", _tv(frame * tpf)),
                _row("multiply", "TickTime#multiply (by 2)", _tv(t * 2)),
                _row("divide", "TickTime#divide (by 2)", _tv(round(t / 2))),
                _row("subtract", "TickTime#subtract (alignToFrame: the offset into the frame)", _tv(t - aligned)),
                _row("createWithTicks", "TickTime.createWithTicks (the time's own ticks)", _tv(t)),
                _row("add", "TickTime#add (alignToFrame: the time plus its frame's start)", _tv(t + aligned)),
                _row("guid", "Guid.fromString / Guid#toString (the active project's guid)",
                     {"in": guid, "out": guid, "same": True})]
    return {"what": "time.convert", "count": len(entries), "entries": entries}


def _op_event_message(env, op):
    message = fp._ops_name(op["message"], "message")
    level = op.get("level") or "information"
    event_type = {"information": 0, "warning": 1, "error": 2}[level]

    def apply():
        fp.STATE.setdefault("export_eventMessages", []).append({"message": message, "eventType": event_type})

    def read_back():
        return {"returned": True, "eventType": event_type,
                "note": "the Events panel cannot be read over UXP: verified is the call's own answer"}, True

    return {"target": {"message": message, "level": level}, "keys": [("app:events", f"message:{message}")],
            "after": {"posted": True, "eventType": event_type}, "apply": apply, "read_back": read_back}


OPS = {
    "export.encode_file": ("project", _op_encode_file, True),
    "export.encode_item": ("project", _op_encode_item, True),
    "export.batch_start": ("project", _simple_encoder_op("startBatchEncode", ("encoder:batch", "start"), "export_batches",
                                                         {"started": True}), True),
    "export.launch_encoder": ("project", _simple_encoder_op("launchEncoder", ("encoder:app", "launch"), "export_launches",
                                                            {"launched": True}), True),
    "export.set_xmp": ("project", _op_set_xmp, True),
    "export.sequence_area": ("sequence", _op_sequence_area, True),
    "workspace.load": ("project", _op_workspace_load, True),
    "app.set_preference": ("project", _op_set_preference, True),
    "mediacache.purge": ("project", _op_purge, True),
    "source.open": ("project", _op_source_open, True),
    "source.play": ("project", _op_source_play, True),
    "source.set_position": ("project", _op_source_position, True),
    "source.close": ("project", _op_source_close, True),
    "app.event_message": ("project", _op_event_message, True),
}
QUERIES = {
    "export.extension": _q_extension,
    "app.info": _q_info,
    "app.preference": _q_preference,
    "time.convert": _q_time,
}
