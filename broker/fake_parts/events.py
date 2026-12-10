"""The events and transcript reads and ops of the fake panel (plugin/lib/ops_events.js).

events.watch does not wait: it plans the listeners the panel would add (the event names the harness mocks' Constants
give, one set per target: project, sequence, every video and audio track, encoder, workspace, snap) and, when it runs
(a direct op, after the request's transaction), makes up the events the harness mocks fire for what that transaction
did: "ProjectEvent.Dirty" on the project for each transaction committed since the plan, "TrackLockChangedEvent" on a
track whose lock changed; triggerTest flips the top video track's mute and back ("TrackInfoChangedEvent" twice).
transcript.languages lists fake_panel's STT_LANGUAGES (PPRO_FAKE_MISSING_LANGS: packs not installed, default ko-KR);
transcript.status reads an item's transcript (fake_panel.transcript_of). Nothing here changes STATE but the mute flip,
which is put back at once.
"""

import json
import os

fp = None  # the fake panel module, set by fake_panel.merge_parts

TARGETS = ("project", "sequence", "tracks", "encoder", "workspace", "snap")
DEFAULT_TARGETS = ("project", "sequence", "tracks", "encoder", "workspace")
MAX_TRACKS = 32
# The event names per kind, as the harness mocks' Constants give them (the strings probe_api read on 27.1 b72).
NAMES = {
    "project": [("ProjectEvent.OPENED", "ProjectEvent.Opened"), ("ProjectEvent.CLOSED", "ProjectEvent.Closed"),
                ("ProjectEvent.DIRTY", "ProjectEvent.Dirty"), ("ProjectEvent.ACTIVATED", "ProjectEvent.Activated"),
                ("OperationCompleteEvent.IMPORT_MEDIA_COMPLETE", "OperationCompleteEvent.ImportMediaComplete"),
                ("OperationCompleteEvent.EXPORT_MEDIA_COMPLETE", "OperationCompleteEvent.ExportMediaComplete"),
                ("OperationCompleteEvent.EFFECT_DROP_COMPLETE", "OperationCompleteEvent.EffectDropComplete"),
                ("OperationCompleteEvent.CLIP_EXTEND_REACHED", "OperationCompleteEvent.ClipExtendReached"),
                ("OperationCompleteEvent.GENERATIVE_EXTEND_COMPLETE", "OperationCompleteEvent.GenExtendComplete")],
    "sequence": [("SequenceEvent.ACTIVATED", "SequenceEvent.Activated"), ("SequenceEvent.CLOSED", "SequenceEvent.Closed"),
                 ("SequenceEvent.SELECTION_CHANGED", "SequenceEvent.ClipSelectionChanged")],
    "video": [("VideoTrackEvent.TRACK_CHANGED", "TrackChangedEvent"), ("VideoTrackEvent.INFO_CHANGED", "TrackInfoChangedEvent"),
              ("VideoTrackEvent.LOCK_CHANGED", "TrackLockChangedEvent")],
    "audio": [("AudioTrackEvent.TRACK_CHANGED", "TrackChangedEvent"), ("AudioTrackEvent.INFO_CHANGED", "TrackInfoChangedEvent"),
              ("AudioTrackEvent.LOCK_CHANGED", "TrackLockChangedEvent")],
    "encoder": [("EncoderEvent.RENDER_COMPLETE", "RenderCompleteEvent"), ("EncoderEvent.RENDER_ERROR", "RenderErrorEvent"),
                ("EncoderEvent.RENDER_CANCEL", "RenderCancelEvent"), ("EncoderEvent.RENDER_QUEUE", "RenderQueueEvent"),
                ("EncoderEvent.RENDER_PROGRESS", "RenderProgressEvent")],
    "workspace": [("WorkspaceEvent.CHANGED", "WorkspaceEvent.WorkspaceChanged")],
    "snap": [("SnapEvent.KEYFRAME", "SnapEvent.SnapToKeyframe"), ("SnapEvent.RAZOR_PLAYHEAD", "SnapEvent.SnapRazorToPlayhead"),
             ("SnapEvent.RAZOR_MARKER", "SnapEvent.SnapRazorToMarker"), ("SnapEvent.TRACKITEM", "SnapEvent.SnapToTrackItem"),
             ("SnapEvent.GUIDES", "SnapEvent.SnapToGuidelines"),
             ("SnapEvent.PLAYHEAD_TRACKITEM", "SnapEvent.SnapPlayheadToTrackItemEdge"),
             ("SnapEvent.PLAYHEAD_MARKER", "SnapEvent.SnapPlayheadToMarker")],
}


def _bad(message):
    return fp.Coded("BAD_PARAMS", message)


def _flags():
    return fp.STATE.get("tracks_flags") or {}


def _locks():
    return {label: bool(f.get("locked")) for label, f in _flags().items()}


def _plan_targets(op):
    want = op.get("targets") or list(DEFAULT_TARGETS)
    for t in want:
        if t not in TARGETS:
            raise _bad(f'targets: "{t}" is not one of {", ".join(TARGETS)}')
    out = []
    for t in (x for x in TARGETS if x in want):
        if t == "tracks":
            for kind in ("video", "audio"):
                for i in range(len(fp.STATE[kind])):
                    if len([x for x in out if x["kind"] in ("video", "audio")]) >= MAX_TRACKS:
                        break
                    out.append({"target": fp.label_of(kind, i), "kind": kind, "index": i})
        else:
            out.append({"target": t, "kind": t})
    for x in out:
        x["names"] = NAMES[x["kind"]]
    return out


def _op_watch(env, op):
    seconds = op["seconds"]
    if not (1 <= seconds <= 30):
        raise _bad(f"seconds {fp.js_num(seconds)} must be from 1 to 30")
    want = op.get("targets") or list(DEFAULT_TARGETS)
    if "sequence" in want or "tracks" in want or op.get("triggerTest") is True:
        fp.require_sequence()
    plan = _plan_targets(op)
    added = sum(len(x["names"]) for x in plan)
    listening = {x["target"]: {name for _, name in x["names"]} for x in plan}
    seen = {"tx": len(fp.TRANSACTIONS), "locks": _locks()}
    holder = {}

    def event(target, name, t):
        key = next((k for x in plan if x["target"] == target for k, n in x["names"] if n == name), None)
        return {"t": t, "target": target, "event": name, "key": key, "fields": {"type": name}}

    def apply():
        events = []
        if "project" in listening:
            events += [event("project", "ProjectEvent.Dirty", 0.0) for _ in range(len(fp.TRANSACTIONS) - seen["tx"])]
        now = _locks()
        for label in sorted(set(now) | set(seen["locks"]), key=lambda x: (x[0] != "V", int(x[1:]))):
            if now.get(label, False) != seen["locks"].get(label, False) and label in listening:
                events.append(event(label, "TrackLockChangedEvent", 0.0))
        trig = None
        if op.get("triggerTest") is True:
            label = fp.label_of("video", len(fp.STATE["video"]) - 1)
            flags = fp.STATE.setdefault("tracks_flags", {}).setdefault(label, {})
            muted = bool(flags.get("muted", False))
            flags["muted"] = not muted
            flags["muted"] = muted
            trig = {"track": label, "muted": muted, "flipped": True, "restored": True}
            if label in listening:
                events += [event(label, "TrackInfoChangedEvent", 0.5), event(label, "TrackInfoChangedEvent", 0.7)]
        holder.update(events=events, trigger=trig)

    def read_back():
        events = holder.get("events") or []
        counts = {}
        for e in events:
            counts[e["event"]] = counts.get(e["event"], 0) + 1
        rb = {"seconds": float(seconds), "listeners": {"added": added, "failed": 0, "removed": added, "removeFailed": 0,
                                                      "refetched": 0},
              "count": len(events), "dropped": 0, "eventNames": counts, "events": events}
        if op.get("subscribe") is True:  # the mocks' subscribeToEvent: true for every track and the encoder
            calls = sum(len(x["names"]) for x in plan if x["kind"] in ("video", "audio", "encoder"))
            rb["subscribe"] = {"calls": calls, "ok": calls, "errors": [], "returned": True} if calls else                 {"calls": 0, "ok": 0, "errors": []}
        if op.get("triggerTest") is True:
            rb["trigger"] = holder.get("trigger")
        ok = added > 0 and (op.get("triggerTest") is not True or bool((holder.get("trigger") or {}).get("restored")))
        return rb, ok

    return {"target": {"targets": [x["target"] for x in plan], "seconds": seconds},
            "keys": [("events", "watch")], "before": {},
            "after": {"seconds": seconds, "triggerTest": op.get("triggerTest") is True,
                      "subscribe": op.get("subscribe") is True,
                      "listening": [{"target": x["target"], "events": [n for _, n in x["names"]]} for x in plan]},
            "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- reads

def _find_item(ref):
    """The export part's _find_item: a clip by "Bin/name" or a unique name (its STATE["items"] entry)."""
    fp._ops_name(ref, "item")
    path = fp._bin_path(ref)
    if not path:
        raise _bad("item: the root bin is not an item")
    rows = [{"kind": "bin", "path": b, "name": b.rpartition("/")[2], "item": None} for b in sorted(fp.all_bins())]
    rows += [{"kind": "clip", "path": fp._join_bin(i["bin"], i["name"]), "name": i["name"], "item": i}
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


def _missing_langs():
    return [x.strip() for x in (os.environ.get("PPRO_FAKE_MISSING_LANGS") or "ko-KR").split(",") if x.strip()]


def _q_languages(p):
    fp.check_guard_only()
    missing = _missing_langs()
    entries = [{"languageCode": code, "locale": None, "displayString": None, "packAvailable": code not in missing}
               for code in fp.STT_LANGUAGES]
    return {"what": "transcript.languages", "count": len(entries), "entries": entries}


def _q_status(p):
    fp.require_project()
    hit = _find_item(p.get("item"))
    item = hit["item"]
    doc = fp.transcript_of(item)
    has = doc is not None
    entry = {"item": hit["path"], "hasTranscript": has, "words": None, "segments": None, "language": None,
             "jsonBytes": None, "speechToTextRunning": fp.running_job(item) is not None}
    text = None
    if has:
        text = json.dumps(doc, ensure_ascii=False)
        entry.update(words=fp.word_count(doc), segments=len(doc.get("segments") or []),
                     language=doc.get("language") if isinstance(doc.get("language"), str) else None,
                     jsonBytes=len(text))
    if p.get("parse") is True:
        entry["parsed"] = bool(text) or None
        if text:  # the TextSegments class's own forms, as the panel reports them (fix-live-5)
            entry["textSegments"] = {
                "callback": {"status": "ok", "returned": True, "isObject": True},
                "export": {"status": "ok", "form": "TextSegments.exportToJSON(textSegments)", "words": entry["words"],
                           "jsonBytes": len(text), "from": "callback"}}
    return {"what": "transcript.status", "count": 1, "entries": [entry]}


OPS = {"events.watch": ("project", _op_watch, True)}
QUERIES = {"transcript.languages": _q_languages, "transcript.status": _q_status}
