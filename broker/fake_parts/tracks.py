"""The tracks reads and ops of the fake panel (plugin/lib/ops_tracks.js).

State of its own in fp.STATE, made lazily (fake_panel.reset() drops it):
  tracks_flags     {label: {"locked", "targeted", "muted"}}: a track not listed is unlocked, unmuted and targeted only
                   when it is the first of its kind (V1, A1, C1), as the panel's mocks start.
  tracks_captions  the sequence's caption tracks, [{"name", "items": [[start, end], ...]}]; by default one, "Subtitle 1",
                   with two items (the fake's get_sequence reports captionTrackCount 1).
Audio track names go where track.rename keeps video ones (STATE["trackNames"], label -> name), so get_sequence and the
clips read show them; caption track names live in tracks_captions.
"""

import copy
import re

fp = None  # the fake panel module, set by fake_panel.merge_parts

TRACK_LABEL = re.compile(r"([VvAaCc])([1-9][0-9]*)")
KIND_OF = {"V": "video", "A": "audio", "C": "caption"}
PREFIX = {"video": "V", "audio": "A", "caption": "C"}
MEDIA = {"video": "VIDEO", "audio": "AUDIO", "caption": "DATA"}  # the mocks' Constants.MediaType values
DEFAULT_CAPTIONS = [{"name": "Subtitle 1", "items": [[1.0, 3.0], [3.5, 6.0]]}]


def _label(kind, idx):
    return f"{PREFIX[kind]}{idx + 1}"


def _parse(text):
    """"C1" -> ("caption", 0, "C1"); V / A as fp.parse_track_label; anything else is BAD_PARAMS."""
    m = TRACK_LABEL.fullmatch(str(text))
    if not m:
        raise fp.Coded("BAD_PARAMS", f'track "{text}" is not a track label (V1, V2, ..., A1, A2, ... or C1, C2, ...)')
    kind = KIND_OF[m.group(1).upper()]
    idx = int(m.group(2)) - 1
    return kind, idx, _label(kind, idx)


def captions():
    """The caption tracks as they are now (a read: the default is not stored)."""
    caps = fp.STATE.get("tracks_captions")
    return DEFAULT_CAPTIONS if caps is None else caps


def _own_captions():
    """The caption tracks to change (stored on the first write)."""
    return fp.STATE.setdefault("tracks_captions", copy.deepcopy(DEFAULT_CAPTIONS))


def _flags(label):
    return (fp.STATE.get("tracks_flags") or {}).get(label) or {}


def _set_flag(label, field, value):
    fp.STATE.setdefault("tracks_flags", {}).setdefault(label, {})[field] = value


def _count(kind):
    return len(captions()) if kind == "caption" else len(fp.STATE[kind])


def _require(kind, idx):
    """The track must exist (NOT_FOUND past the last one, as the panel's getTrack says it)."""
    if kind != "caption":
        fp.track(kind, idx)
        return
    n = len(captions())
    if idx < 0 or idx >= n:
        raise fp.Coded("NOT_FOUND", f"{_label(kind, idx)} does not exist (sequence has {n} caption tracks).")


def _locked(kind, idx):
    return bool(_flags(_label(kind, idx)).get("locked", False))


def _targeted(kind, idx):
    return bool(_flags(_label(kind, idx)).get("targeted", idx == 0))


def _muted(kind, idx):
    return bool(_flags(_label(kind, idx)).get("muted", False))


def _name(kind, idx):
    return captions()[idx]["name"] if kind == "caption" else fp.track_name(kind, idx)


READERS = {"locked": _locked, "targeted": _targeted, "muted": _muted}


def _flag_op(field):
    def plan(env, op):
        kind, idx, label = _parse(op["track"])
        _require(kind, idx)
        want = op[field]

        def apply():
            _set_flag(label, field, want)

        def read_back():
            got = READERS[field](kind, idx)
            return {field: got}, got == want

        return {"target": {"track": label}, "keys": [(f"track:{label}", field)],
                "before": {field: READERS[field](kind, idx)}, "after": {field: want},
                "apply": apply, "read_back": read_back}
    return plan


def _op_set_name(env, op):
    kind, idx, label = _parse(op["track"])
    if kind == "video":
        raise fp.Coded("BAD_PARAMS", f"track.set_name renames audio and caption tracks; {label} is a video track "
                                     "(track.rename renames it)")
    if not isinstance(op["name"], str) or op["name"] == "":
        raise fp.Coded("BAD_PARAMS", "name must not be empty")
    _require(kind, idx)
    before = _name(kind, idx)

    def apply():
        if kind == "caption":
            _own_captions()[idx]["name"] = op["name"]
        else:
            fp.STATE.setdefault("trackNames", {})[label] = op["name"]

    def read_back():
        got = _name(kind, idx)
        return {"name": got}, got == op["name"]

    return {"target": {"track": label}, "keys": [(f"track:{label}", "name")], "before": {"name": before},
            "after": {"name": op["name"]}, "apply": apply, "read_back": read_back}


def _describe_track(kind, idx):
    label = _label(kind, idx)
    clips = len(captions()[idx]["items"]) if kind == "caption" else len(fp.STATE[kind][idx])
    return {"label": label, "kind": kind, "index": idx, "trackIndex": idx, "name": _name(kind, idx),
            "locked": _locked(kind, idx), "targeted": _targeted(kind, idx), "muted": _muted(kind, idx),
            "id": f"{kind}:{idx}", "mediaType": MEDIA[kind], "mediaTypeName": MEDIA[kind], "clipCount": clips}


def _q_state(p):
    _, seq = fp.require_sequence()
    tracks = [_describe_track(kind, i) for kind in ("video", "audio", "caption") for i in range(_count(kind))]
    return {"what": "tracks.state", "sequence": seq["name"], "count": len(tracks), "tracks": tracks}


def _q_captions(p):
    kind, idx, label = _parse(p["track"])
    if kind != "caption":
        raise fp.Coded("BAD_PARAMS", f"captions.items reads caption tracks (C1, C2, ...); {label} is a {kind} track")
    _, seq = fp.require_sequence()
    _require(kind, idx)
    rows = sorted(({"start": s, "end": e, "duration": e - s} for s, e in captions()[idx]["items"]),
                  key=lambda r: r["start"])
    entries = [dict({"index": i}, **r) for i, r in enumerate(rows)]
    return {"what": "captions.items", "sequence": seq["name"], "track": label, "count": len(entries),
            "entries": entries}


def _q_flags(p):
    has_at, has_range = fp.is_num(p.get("atSeconds")), fp.is_num(p.get("fromSeconds"))
    if has_at and has_range:
        raise fp.Coded("BAD_PARAMS", "Give atSeconds or fromSeconds + toSeconds, not both.")
    if has_range and p["toSeconds"] < p["fromSeconds"]:
        raise fp.Coded("BAD_PARAMS", "toSeconds must not be before fromSeconds.")
    wanted = None
    if isinstance(p.get("track"), str):
        kind, idx, label = _parse(p["track"])
        if kind == "caption":
            raise fp.Coded("BAD_PARAMS", f"clips.flags reads video and audio clips; {label} is a caption track "
                                         "(captions.items reads it)")
        wanted = [(kind, idx, label)]
    _, seq = fp.require_sequence()
    if wanted is None:
        wanted = [(kind, i, _label(kind, i)) for kind in ("video", "audio") for i in range(len(fp.STATE[kind]))]
    selection = fp.STATE.get("selection") or []
    tracks = []
    for kind, idx, label in wanted:
        clips = []
        for it in sorted(fp.track(kind, idx), key=lambda x: x["start"]):
            if has_at and not fp.overlaps(it, p["atSeconds"], p["atSeconds"]):
                continue
            if has_range and not fp.overlaps(it, p["fromSeconds"], p["toSeconds"]):
                continue
            d = fp.describe(it)
            clips.append({"name": d["name"], "start": d["start"], "end": d["end"],
                          "selected": any(s is it for s in selection), "trackIndex": idx,
                          "mediaType": MEDIA[kind], "mediaTypeName": MEDIA[kind],
                          "adjustmentLayer": bool(it.get("adjustmentLayer", False)),
                          "speedReversed": bool(it.get("reversed", False))})
        tracks.append({"label": label, "kind": kind, "index": idx, "clips": clips})
    return {"what": "clips.flags", "sequence": seq["name"], "tracks": tracks}


OPS = {
    "track.set_locked": ("sequence", _flag_op("locked"), False),
    "track.set_targeted": ("sequence", _flag_op("targeted"), False),
    "track.set_muted": ("sequence", _flag_op("muted"), True),
    "track.set_name": ("sequence", _op_set_name, False),
}
QUERIES = {"tracks.state": _q_state, "captions.items": _q_captions, "clips.flags": _q_flags}
