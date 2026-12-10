"""The clips reads and ops of the fake panel (plugin/lib/ops_clips.js).

clip.set_speed changes a clip's speed in the transaction, with its linked clips (the other kind's tracks: the same
project item, start and end). The fake follows what Premiere 27.1 build 72 did live (9 Dec 2026): the length lands on
whole frames (2x of 60 s reads back 2.0002), and a slower speed never lengthens the clip by itself, duration or not;
the panel's end trim (createSetEndAction, after the speed change) does, when the room after each clip is free. Its
STATE flag "speedEndIgnored" makes that trim not take (the case the panel's read-back must catch).
selection.set / selection.clear / selection.remove are direct calls on STATE["selection"] (select_items' list of clip
dicts), refused UNSUPPORTED unless STATE["devFlags"]["riskySelection"] (api_smoke dev_flags) is on, as in the panel;
the reads clip.speed, clip.info and selection change nothing.
"""

fp = None  # the fake panel module, set by fake_panel.merge_parts

SPEED_TOL = 0.01
SAME_S = 1e-6


def _frame():
    return 1 / fp.FPS


def _speed_of(op):
    has_speed, has_percent = fp.is_num(op.get("speed")), fp.is_num(op.get("percent"))
    if has_speed and has_percent:
        raise fp.Coded("BAD_PARAMS", "give speed (a multiplier: 2 = 200 %) or percent, not both")
    s = op["speed"] if has_speed else op["percent"] / 100
    if not 0 < s <= 100:
        raise fp.Coded("BAD_PARAMS", f"speed {fp.js_num(op['speed'])} is out of range: more than 0 and at most 100 (a "
                                     "playback multiplier: 2 = 200 %)" if has_speed else
                       f"percent {fp.js_num(op['percent'])} is out of range: more than 0 and at most 10000")
    return s


def _ref(ref):
    kind, idx, label = fp.parse_track_label(ref["track"])
    clip = fp.item_at(kind, idx, ref["atSeconds"])
    return {"kind": kind, "idx": idx, "label": label, "clip": clip, "d": fp.describe(clip)}


def _again(env, c):
    d = c["d"]
    return fp.item_at(c["kind"], c["idx"], d["start"] + min(env["half"] / 2, (d["end"] - d["start"]) / 4))


def _brief(c):
    return {"track": c["label"], "name": c["d"]["name"], "start": c["d"]["start"], "end": c["d"]["end"]}


def _speed_view(label, clip):
    d = fp.describe(clip)
    return {"track": label, "name": d["name"], "start": d["start"], "end": d["end"], "duration": d["end"] - d["start"],
            "inPoint": d["inPoint"], "outPoint": d["outPoint"], "speed": d["speed"],
            "reversed": bool(clip.get("reversed", False))}


def _linked(c, half):
    d = c["d"]
    if not d["projectItem"]:
        return []
    kind = "audio" if c["kind"] == "video" else "video"
    out = []
    for i, clips in enumerate(fp.STATE[kind]):
        for it in sorted(clips, key=lambda x: x["start"]):
            x = fp.describe(it)
            if (x["projectItem"] == d["projectItem"] and x["mediaPath"] == d["mediaPath"]
                    and abs(x["start"] - d["start"]) <= half and abs(x["end"] - d["end"]) <= 2 * half):
                out.append({"kind": kind, "idx": i, "label": fp.label_of(kind, i), "clip": it, "d": x})
    return out


def _natural(v):
    return (v["end"] - v["start"]) * abs(v["speed"] or 1)


def _apply_speed(clip, ratio, duration, reverse, half):
    """One clip as Premiere changed it live: the length on whole frames, never longer (with or without a duration)."""
    frame = _frame()
    cur = clip["end"] - clip["start"]
    natural = cur * abs(clip.get("speed", 1) or 1)
    derived = duration is None
    length = natural / ratio if derived else duration
    if length > cur + half:  # live b72: a slower speed kept the length, setDuration too
        length, derived = cur, False
    length = max(frame, round(length / frame) * frame)
    clip["speed"] = natural / length if derived else ratio
    clip["reversed"] = reverse
    clip["end"] = clip["start"] + length
    clip["outPoint"] = clip["inPoint"] + length * clip["speed"]


def _set_end(clip, end):
    """createSetEndAction: a tail trim; the out point moves by the same time at the clip's speed."""
    if fp.STATE.get("speedEndIgnored"):
        return
    d = end - clip["end"]
    clip["end"] = end
    clip["outPoint"] += d * (clip.get("speed", 1) or 1)


def _in_the_way(x, frm, to, half):
    """The clips on x's track, x left out, in the room (frm, to) after it."""
    out = []
    for it in sorted(fp.STATE[x["kind"]][x["idx"]], key=lambda c: c["start"]):
        if it is x["clip"]:
            continue
        d = fp.describe(it)
        if d["start"] < to - half and d["end"] > frm + half:
            out.append({"track": x["label"], "name": d["name"], "start": d["start"], "end": d["end"]})
    return out


def _with_problems(read_back, problems):
    if problems:
        read_back["problems"] = problems
    return read_back, not problems


def _op_set_speed(env, op):
    s = _speed_of(op)
    c = _ref(op)
    half, frame = env["half"], _frame()
    dur = None
    if fp.is_num(op.get("duration")):
        dur = fp.snap(op["duration"])
        if not op["duration"] > 0 or dur < frame - SAME_S:
            raise fp.Coded("BAD_PARAMS", f"duration {fp.js_num(op['duration'])} must be at least one frame ({frame:.6f} s)")
    items = [c] + ([] if op.get("linked") is False else _linked(c, half))
    before = [_speed_view(x["label"], x["clip"]) for x in items]
    head = before[0]
    reverse = op["reverse"] if isinstance(op.get("reverse"), bool) else head["reversed"] is True
    pitch = op["maintainPitch"] if isinstance(op.get("maintainPitch"), bool) else True
    ripple = op.get("ripple") is True
    grows = dur is None and _natural(head) / s > head["end"] - head["start"] + half
    if grows:
        dur = max(frame, fp.snap(_natural(head) / s))

    def length(v):
        return dur if dur is not None else _natural(v) / s

    want = [{"track": v["track"], "start": v["start"], "end": v["start"] + length(v)} for v in before]
    longer = [w["end"] > before[i]["end"] + half for i, w in enumerate(want)]
    blockers = [b for i, x in enumerate(items) if longer[i] for b in _in_the_way(x, before[i]["end"], want[i]["end"], half)]
    ends = [None] * len(items) if blockers else [fp.snap(w["end"]) if longer[i] else None for i, w in enumerate(want)]
    after = {"speed": s, "reversed": reverse, "maintainPitch": pitch, "ripple": ripple, "items": want}
    if dur is not None:
        after["duration"] = dur
    if grows:
        after["durationFromSpeed"] = True
    trims = [{"track": x["label"], "end": ends[i]} for i, x in enumerate(items) if ends[i] is not None]
    if trims:
        after["endTrims"] = trims
    if blockers:
        after["inTheWay"] = blockers
    block_text = ", ".join(f'{b["track"]} "{b["name"]}" ({fp.js_num(round(b["start"], 3))}-{fp.js_num(round(b["end"], 3))}s)'
                           for b in blockers)

    def apply():
        for x in items:
            _apply_speed(x["clip"], s, dur, reverse, half)
        for i, x in enumerate(items):
            if ends[i] is not None:
                _set_end(x["clip"], ends[i])

    def read_back():
        got, problems = [], []
        for i, x in enumerate(items):
            v = _speed_view(x["label"], _again(env, x))
            got.append({k: v[k] for k in ("track", "name", "start", "end", "speed", "reversed", "inPoint", "outPoint")})
            b, where = before[i], f'{v["track"]} "{v["name"]}"'
            speed_ok = fp.is_num(v["speed"]) and v["speed"] != 0 and (
                abs(abs(v["speed"]) - s) <= SPEED_TOL * s
                or abs(_natural(b) / abs(v["speed"]) - _natural(b) / s) <= frame)
            if not speed_ok:
                problems.append(f"{where}: speed reads {v['speed']}, asked {s}")
            if v["reversed"] != reverse:
                problems.append(f"{where}: reversed reads {v['reversed']}, asked {reverse}")
            if abs(v["start"] - b["start"]) > half:
                problems.append(f"{where}: the start moved from {b['start']}s to {v['start']}s")
            if abs(v["end"] - want[i]["end"]) > frame:
                grew = v["end"] - v["start"] > b["end"] - b["start"] + half
                why = ""
                if longer[i] and not grew:
                    why = (f" (the length did not grow: {block_text} {'is' if len(blockers) == 1 else 'are'} in the way, "
                           "so no clip of this op was lengthened; make room or give a shorter duration)" if blockers
                           else " (the length did not grow: the end trim after the speed change did not take)")
                problems.append(f"{where}: ends at {round(v['end'], 3)}s, wanted {round(want[i]['end'], 3)}s{why}")
        read_back = {"items": got}
        if blockers:
            read_back["inTheWay"] = blockers
        # the options each Action was built with, as their getters read them (reported; the case judges them)
        asked = {"speed": s, "duration": dur, "reverse": reverse, "maintainPitch": pitch, "ripple": ripple,
                 "audioTimeScalerMode": 0}
        read_back["options"] = [dict(asked) for _ in items]
        read_back["optionsAsked"] = asked
        return _with_problems(read_back, problems)

    target = dict(_brief(c), linked=[_brief(x) for x in items[1:]])
    return {"target": target, "keys": [(f"clip:{x['label']}@{x['d']['start']}", "speed") for x in items],
            "before": {"items": before}, "after": after, "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- the selection

def _label_of_clip(clip):
    for kind in ("video", "audio"):
        for i, clips in enumerate(fp.STATE[kind]):
            if any(x is clip for x in clips):
                return fp.label_of(kind, i)
    return None


def _order(e):
    t = e["track"]
    return ((0 if t[0] == "V" else 1e6) + int(t[1:]) * 1e3 if t else 2e6, e["start"] or 0)


def _read_selection():
    entries = []
    for clip in fp.STATE.setdefault("selection", []):
        d = fp.describe(clip)
        entries.append({"track": _label_of_clip(clip), "name": d["name"], "start": d["start"], "end": d["end"],
                        "inSelection": True, "isSelected": True})
    entries.sort(key=_order)
    return {"count": len(fp.STATE["selection"]), "entries": entries}


def _entry_key(e):
    return f"{e['track']}@{e['start']:.6f}"


def _span_key(e):
    return f"{e['name']}|{e['start']:.6f}|{e['end']:.6f}"


def _selection_problems(now, want, gone):
    problems = []
    in_sel = [e for e in now["entries"] if e["inSelection"]]
    keys = {_entry_key(e) for e in in_sel}
    for w in want:
        if _entry_key(w) not in keys:
            problems.append(f'{w["track"]} "{w["name"]}" at {fp.js_num(w["start"])}s is not in the selection')
    want_keys, gone_keys = {_entry_key(w) for w in want}, {_entry_key(g) for g in gone}
    partners = {_span_key(w) for w in want}
    for e in in_sel:
        if _entry_key(e) in want_keys:
            if e["isSelected"] is False:
                problems.append(f'{e["track"]} "{e["name"]}" at {fp.js_num(e["start"])}s: getIsSelected() is false')
            continue
        if _entry_key(e) in gone_keys or _span_key(e) not in partners:
            problems.append(f'{e["track"] or "?"} "{e["name"]}" at {fp.js_num(e["start"])}s is in the selection')
    for e in now["entries"]:
        if not e["inSelection"] and _span_key(e) not in partners:
            problems.append(f'{e["track"]} "{e["name"]}" at {fp.js_num(e["start"])}s reads getIsSelected() true outside '
                            "the selection")
    return problems


def _targets(clips):
    out, seen = [], set()
    for i, ref in enumerate(clips):
        try:
            c = _ref(ref)
        except fp.Coded as e:
            raise fp.Coded(e.code, f"clips[{i}]: {e}", e.outcome, e.data) from e
        k = _entry_key(_brief(c))
        if k in seen:
            raise fp.Coded("BAD_PARAMS", f'clips[{i}]: {c["label"]} "{c["d"]["name"]}" at {fp.js_num(c["d"]["start"])}s '
                                         "is listed twice")
        seen.add(k)
        out.append(c)
    return out


SELECTION_OFF = ("selection.set / selection.remove / selection.clear crashed Premiere 27.1 b72 on 9 Dec; disabled until "
                 "a live experiment clears it (api_smoke b72_selection, --b72-risky). select_items still selects clips "
                 "(the form measured live).")


def _selection_ops_on():
    if (fp.STATE.get("devFlags") or {}).get("riskySelection") is not True:
        raise fp.Coded("UNSUPPORTED", SELECTION_OFF)


def _op_selection_set(env, op):
    _selection_ops_on()
    targets = _targets(op["clips"])
    was = _read_selection()
    want = [_brief(c) for c in targets]

    def apply():
        fp.STATE["selection"] = [_again(env, c) for c in targets]

    def read_back():
        now = _read_selection()
        return _with_problems({"method": "createEmptySelection", "count": now["count"], "entries": now["entries"]},
                              _selection_problems(now, want, []))

    return {"target": {"clips": want}, "keys": [("selection", "items")], "before": was, "after": {"clips": want},
            "apply": apply, "read_back": read_back}


def _op_selection_clear(env, op):
    _selection_ops_on()
    was = _read_selection()

    def apply():
        fp.STATE["selection"] = []

    def read_back():
        now = _read_selection()
        problems = _selection_problems(now, [], now["entries"])
        if now["count"] and not problems:
            problems.append(f"{now['count']} item(s) are still selected")
        return _with_problems({"count": now["count"], "entries": now["entries"]}, problems)

    return {"target": {"selection": "timeline"}, "keys": [("selection", "items")], "before": was, "after": {"count": 0},
            "apply": apply, "read_back": read_back}


def _op_selection_remove(env, op):
    _selection_ops_on()
    targets = _targets(op["clips"])
    was = _read_selection()
    gone = [_brief(c) for c in targets]
    in_sel = [e for e in was["entries"] if e["inSelection"]]
    for g in gone:
        if not any(_entry_key(e) == _entry_key(g) for e in in_sel):
            raise fp.Coded("PRECONDITION_FAILED", f'{g["track"]} "{g["name"]}" at {fp.js_num(g["start"])}s is not in the '
                                                  f"selection ({len(in_sel)} clip(s) selected); nothing was changed.",
                           data={"selection": was["entries"]})
    gone_keys = {_entry_key(g) for g in gone}
    keep = [{k: e[k] for k in ("track", "name", "start", "end")} for e in in_sel if _entry_key(e) not in gone_keys]

    def apply():
        fp.STATE["selection"] = [x for x in fp.STATE.setdefault("selection", [])
                                 if _entry_key(dict(fp.describe(x), track=_label_of_clip(x))) not in gone_keys]

    def read_back():
        now = _read_selection()
        return _with_problems({"method": "createEmptySelection" if keep else "clearSelection", "count": now["count"],
                               "entries": now["entries"]},
                              _selection_problems(now, keep, gone))

    return {"target": {"clips": gone}, "keys": [("selection", "items")], "before": was, "after": {"clips": keep},
            "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- reads

def _q_clip_speed(p):
    _, seq = fp.require_sequence()
    c = _ref(p)
    clip = _speed_view(c["label"], c["clip"])
    clip["linked"] = [_speed_view(x["label"], x["clip"]) for x in _linked(c, 0.5 / fp.FPS)]
    return {"what": "clip.speed", "sequence": seq["name"], "track": c["label"], "clip": clip}


def _q_clip_info(p):
    _, seq = fp.require_sequence()
    c = _ref(p)
    kind = "VideoClipTrackItem" if c["kind"] == "video" else "AudioClipTrackItem"
    d, clip = c["d"], c["clip"]
    rows = [("name", "getName", d["name"]), ("duration", "getDuration", d["end"] - d["start"]),
            ("matchName", "getMatchName", clip.get("matchName", "")), ("type", "getType", clip.get("type", 1)),
            ("disabled", "isDisabled", d["disabled"]), ("mediaType", "getMediaType", 1 if c["kind"] == "video" else 2)]
    entries = [{"name": n, "api": f"{kind}#{m}", "status": "ok", "value": v} for n, m, v in rows]
    out = {"what": "clip.info", "sequence": seq["name"], "track": c["label"], "clip": _brief(c), "count": len(entries),
           "entries": entries}
    if p.get("selectionTest") is True:  # a detached selection: the Timeline selection is not touched
        # each read by both readers; getItems after removeItem as live b72 answered it (10 Dec): rejected
        stale = {"error": "The script object is no longer valid."}
        out["selectionTest"] = {"status": "ok", "api": "TrackItemSelection#addItem / #getTrackItems / #getItems / #removeItem",
                                "returned": True, "added": True, "itemsAfterAdd": 1, "removed": True,
                                "itemsAfterRemove": 0, "itemsVia": "getTrackItems",
                                "reads": {"afterAdd": {"getTrackItems": 1, "getItems": 1},
                                          "afterRemove": {"getTrackItems": 0, "getItems": stale}}}
    return out


def _q_selection(p):
    _, seq = fp.require_sequence()
    now = _read_selection()
    return {"what": "selection", "sequence": seq["name"], "count": now["count"], "entries": now["entries"]}


OPS = {
    "clip.set_speed": ("sequence", _op_set_speed, False),
    "selection.set": ("sequence", _op_selection_set, True),
    "selection.clear": ("sequence", _op_selection_clear, True),
    "selection.remove": ("sequence", _op_selection_remove, True),
}
QUERIES = {"clip.speed": _q_clip_speed, "clip.info": _q_clip_info, "selection": _q_selection}
