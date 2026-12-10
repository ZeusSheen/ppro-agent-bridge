"""Live evidence for the UXP methods the bridge's older commands already call (tests/live/uxp_live.py; see its
docstring). tests/live/legacy_map.json lists, per command, the Class#method calls a normal successful run makes (read
from plugin/lib); each case here runs commands for real and claims (covers) only the calls of those commands that its
checks show working: LEGACY below names each case's commands and covers, and tests/test_legacy_cases.py checks that
every cover is in the map entry of one of its commands.

Where the cases write (never anything of the user's):
  - media cases (--media): u._razor_setup imports the B-roll into the run's own bin PAB_SMOKE_<run id> and places it in
    live_smoke's scratch region (after the end of every clip, on the top video track and the highest audio track);
    u._razor_teardown removes what the run placed there (remove_items, dry run first) and the bin, and compares the
    whole timeline and the project items with what they were before. Project-item cases import into that bin only and
    place nothing.
  - markers go after the end of the sequence and are removed again (remove_marker); bins are the run's own; the
    player position is put back; sequence in / out and set_active_sequence act on a plain copy of the active sequence
    (clone_sequence asName), deleted at the end, with the original made active again; a restore point (clone_sequence
    with keep 1000, a dry run first that must prune nothing) is deleted at the end too.
  - exports go into the run's output folder and are deleted after the check.
A case passes only when every step that shows its covers passed (prove()); a case that cannot run says so (SKIP)
before its first PASS. Getters the panel reads leniently (core.tryGet: a throw reads as null) are claimed only where
the reply shows their value; calls whose failure the panel hides without a trace are never claimed:
TickTime#createWithTicks (core.tickTimeFromTicks falls back to createWithSeconds), Keyframe#setTemporalInterpolationMode
(behind an isFn guard; the interpolation read back comes from a later call), ClipProjectItem#refreshMedia and
#isSequence where a throw only skips a refusal, VideoFilterFactory#getMatchNames inside set_params.

Not run here: open_project and save_project (they switch or save the user's project), transcribe_clip and the
transcript commands (the Transcript class has no row in the coverage table; Speech-to-Text needs a language pack),
export_video (the same EncoderManager calls as export_sequence, with long renders). Risky (only with --case and
--risky): select_items (Sequence#setSelection, the call family that took Premiere 27.1 b72 down). Only when named with
--case: export_aaf (Premiere may hold a modal "AAF export log" until someone clicks OK).
"""

import json
import math
import shutil
from pathlib import Path

MAP_PATH = Path(__file__).resolve().parents[1] / "legacy_map.json"

OPACITY = "AE.ADBE Opacity"
BLUR = "AE.ADBE Gaussian Blur 2"
PREFERRED_TRANSITIONS = ("AE.ADBE Cross Dissolve New", "AE.ADBE Cross Dissolve")
# add_audio_effect takes a display name in Premiere's UI language: the first of these that Premiere lists (DeNoise in
# English and in Chinese, as added live on 27.1 with a Chinese UI; Amplify in both). Escaped: --list prints case docs
# in the console's own encoding, and this file stays ASCII.
AUDIO_EFFECTS = ("DeNoise", "\u964d\u566a", "Amplify", "\u589e\u5e45")

GUARD = ["Project#getActiveProject", "Project#getActiveSequence"]
TX = ["Project#lockedAccess", "Project#executeTransaction", "CompoundAction#addAction"]
WALK = ["Project#getRootItem", "FolderItem#getItems"]


def _desc(cls):
    return [f"{cls}#{m}" for m in ("getProjectItem", "getName", "getStartTime", "getEndTime", "getInPoint",
                                   "getOutPoint", "isDisabled")]


def _chain(kind):
    c = "Video" if kind == "video" else "Audio"
    return [f"{c}ClipTrackItem#getComponentChain", f"{c}ComponentChain#getComponentCount",
            f"{c}ComponentChain#getComponentAtIndex", "Component#getMatchName"]


PARAMS = ["Component#getParamCount", "Component#getParam"]

# sequence.settings entry -> the getter a status "ok" read shows (frameRate is the sequences category's own case)
SETTINGS_READS = {
    "frameSize": "SequenceSettings#getVideoFrameRect", "previewFrameSize": "SequenceSettings#getPreviewFrameRect",
    "pixelAspect": "SequenceSettings#getVideoPixelAspectRatio", "fieldType": "SequenceSettings#getVideoFieldType",
    "videoDisplayFormat": "SequenceSettings#getVideoDisplayFormat",
    "audioSampleRate": "SequenceSettings#getAudioSampleRate",
    "audioDisplayFormat": "SequenceSettings#getAudioDisplayFormat",
    "audioChannelType": "SequenceSettings#getAudioChannelType",
    "audioChannelCount": "SequenceSettings#getAudioChannelCount", "editingMode": "SequenceSettings#getEditingMode",
    "maxRenderQuality": "SequenceSettings#getMaxRenderQuality",
    "maximumBitDepth": "SequenceSettings#getMaximumBitDepth",
    "compositeInLinearColor": "SequenceSettings#getCompositeInLinearColor",
    "previewCodec": "SequenceSettings#getPreviewCodec", "previewFileFormat": "SequenceSettings#getPreviewFileFormat",
    "zeroPoint": "Sequence#getZeroPoint", "videoTimeDisplayFormat": "Sequence#getSequenceVideoTimeDisplayFormat",
    "audioTimeDisplayFormat": "Sequence#getSequenceAudioTimeDisplayFormat",
    "doneAnalyzingForVideoEffects": "Sequence#isDoneAnalyzingForVideoEffects",
}

# case name -> (the commands it runs, as legacy_map.json names them; what a pass of it shows)
LEGACY = {
    # the core reads, split so that one surprise costs a few methods, not forty
    "legacy: read project and sequence": (
        ["get_project", "get_sequence", "list_sequences"],
        GUARD + ["Project#getSequences", "Sequence#getVideoTrackCount", "Sequence#getAudioTrackCount",
                 "Sequence#getVideoTrack", "Sequence#getAudioTrack", "Sequence#getEndTime", "Sequence#getPlayerPosition",
                 "VideoTrack#getTrackItems", "AudioTrack#getTrackItems"]),
    "legacy: read video clips": (["list_items"], _desc("VideoClipTrackItem") + ["ClipProjectItem#getMediaFilePath"]),
    "legacy: read audio clips": (["list_items"], _desc("AudioClipTrackItem")),
    "legacy: read a video effect chain": (["inspect_items"], _chain("video") + PARAMS + ["Component#getDisplayName"]),
    "legacy: read an audio effect chain": (["inspect_items"], _chain("audio")[:3]),
    "legacy: read project items": (["list_project_items", "query bins"],
                                   WALK + ["ClipProjectItem#getMediaFilePath", "ClipProjectItem#getInputLUTID"]),
    "legacy: read work area": (["query workarea"], ["WorkAreaUtils#getWorkAreaInPoint", "WorkAreaUtils#getWorkAreaOutPoint"]),
    "legacy: effect and transition lists": (
        ["list_transition_names", "list_effects"],
        ["TransitionFactory#getVideoTransitionMatchNames", "VideoFilterFactory#getMatchNames",
         "VideoFilterFactory#getDisplayNames", "AudioFilterFactory#getDisplayNames"]),
    "legacy: export_frame": (["export_frame"], GUARD + ["Exporter#exportSequenceFrame", "TickTime#createWithSeconds"]),
    "legacy: export_otio": (["export_otio"], GUARD + ["ProjectConverter#exportAsOpenTimelineIO"]),
    "legacy: export_xml": (["export_xml"], GUARD + ["ProjectConverter#exportAsFinalCutProXML"]),
    "legacy: export_sequence (WAV)": (["export_sequence"], GUARD + ["EncoderManager#getManager",
                                                                     "EncoderManager#exportSequence"]),
    "legacy: export_aaf": (["export_aaf"], GUARD + ["ProjectConverter#exportAAF"]),
    "legacy: markers": (
        ["add_marker", "list_markers", "remove_marker", "apply_ops marker.set_name", "apply_ops marker.move",
         "apply_ops marker.add", "apply_ops marker.remove"],
        GUARD + TX + ["Sequence#getTimebase", "Markers#getMarkers", "Markers#createAddMarkerAction",
                      "Markers#createMoveMarkerAction", "Markers#createRemoveMarkerAction", "Marker#getStart",
                      "Marker#getDuration", "Marker#getType", "Marker#getColorIndex", "Marker#getName",
                      "Marker#getComments", "Marker#createSetColorByIndexAction", "Marker#createSetNameAction",
                      "TickTime#createWithSeconds"]),
    "legacy: player position": (["apply_ops sequence.set_player_position", "query sequence"],
                                ["Sequence#setPlayerPosition", "Sequence#getPlayerPosition"]),
    "legacy: bins": (["apply_ops bin.create", "apply_ops bin.rename", "query bins", "remove_project_items"],
                     GUARD + TX + WALK + ["FolderItem#createBinAction", "FolderItem#createRenameBinAction",
                                          "FolderItem#createRemoveItemAction"]),
    "legacy: import, insert, remove": (
        ["import_media", "insert_clip", "remove_items", "remove_project_items"],
        GUARD + TX + WALK + ["Project#importFiles", "FolderItem#createBinAction", "SequenceEditor#getEditor",
                             "SequenceEditor#createOverwriteItemAction", "SequenceEditor#createInsertProjectItemAction",
                             "ClipProjectItem#createSetInOutPointsAction", "ClipProjectItem#createClearInOutPointsAction",
                             "SequenceEditor#createRemoveItemsAction", "TrackItemSelection#createEmptySelection",
                             "TrackItemSelection#addItem", "ClipProjectItem#isSequence",
                             "FolderItem#createRemoveItemAction", "TickTime#createWithSeconds"]),
    "legacy: trim_clip (video and audio)": (
        ["trim_clip"],
        TX + ["Sequence#getTimebase", "TickTime#createWithSeconds"]
        + [f"{c}#{m}" for c in ("VideoClipTrackItem", "AudioClipTrackItem")
           for m in ("createSetStartAction", "createSetInPointAction", "createSetOutPointAction", "createMoveAction")]),
    "legacy: clone_clip and shift_items": (
        ["clone_clip", "shift_items"],
        TX + ["Sequence#getTimebase", "SequenceEditor#getEditor",
              "SequenceEditor#createCloneTrackItemAction", "VideoClipTrackItem#createMoveAction",
              "AudioClipTrackItem#createMoveAction"]),
    "legacy: set_scale": (["set_scale"], TX + _chain("video") + PARAMS + ["TickTime#createWithSeconds"]),
    "legacy: set_params, remove_keyframes, remove_effect": (
        ["set_params", "remove_keyframes", "remove_effect", "inspect_items"],
        TX + _chain("video") + PARAMS + ["Component#getDisplayName", "Sequence#getTimebase",
                                         "VideoFilterFactory#createComponent",
                                         "VideoComponentChain#createAppendComponentAction",
                                         "VideoComponentChain#createRemoveComponentAction"]),
    "legacy: audio effect and volume": (
        ["list_effects", "add_audio_effect", "set_volume", "remove_effect", "inspect_items"],
        TX + _chain("audio") + PARAMS + ["AudioFilterFactory#getDisplayNames",
                                         "AudioFilterFactory#createComponentByDisplayName",
                                         "AudioComponentChain#createAppendComponentAction",
                                         "AudioComponentChain#createRemoveComponentAction"]),
    "legacy: add and remove a transition": (
        ["list_transition_names", "add_transition", "remove_transition", "export_otio"],
        TX + ["TransitionFactory#createVideoTransition", "AddTransitionOptions#setApplyToStart",
              "AddTransitionOptions#setDuration", "AddTransitionOptions#setForceSingleSided", "TickTime#createWithSeconds",
              "VideoClipTrackItem#createAddVideoTransitionAction", "VideoClipTrackItem#createRemoveVideoTransitionAction",
              "ProjectConverter#exportAsOpenTimelineIO"]),
    "legacy: clip ops (name, disabled, param)": (
        ["apply_ops clip.set_name", "apply_ops clip.set_disabled", "apply_ops param.set", "query clips"],
        TX + _chain("video") + PARAMS + ["VideoClipTrackItem#createSetNameAction", "VideoClipTrackItem#getName",
                                         "VideoClipTrackItem#createSetDisabledAction", "VideoClipTrackItem#isDisabled"]),
    "legacy: subclip": (
        ["subclip"],
        TX + WALK + ["ClipProjectItem#createSubClipAction", "ClipProjectItem#getMedia",
                     "Media#getDuration", "ClipProjectItem#getInPoint", "ClipProjectItem#getOutPoint",
                     "TickTime#createWithSeconds"]),
    "legacy: set_fps (own item)": (["set_fps"], TX + ["ClipProjectItem#createSetOverrideFrameRateAction"]),
    "legacy: relink (own item)": (
        ["relink"],
        ["ClipProjectItem#canChangeMediaPath", "ClipProjectItem#changeMediaFilePath", "ClipProjectItem#getMediaFilePath",
         "Project#getSequences"]),
    "legacy: set_input_lut (own item)": (
        ["set_input_lut", "list_project_items"],
        TX + ["ClipProjectItem#createSetInputLUTIDAction", "ClipProjectItem#getInputLUTID"]),
    "legacy: clone, switch, in/out on a copy": (
        ["clone_sequence", "set_active_sequence", "apply_ops sequence.set_in_out", "list_sequences"],
        TX + ["Project#getSequences", "Project#setActiveSequence", "Sequence#createCloneAction",
              "Sequence#getProjectItem", "ProjectItem#createSetNameAction", "Sequence#createSetInPointAction",
              "Sequence#createSetOutPointAction", "Sequence#getInPoint", "Sequence#getOutPoint"]),
    "legacy: restore point": (
        ["clone_sequence", "list_sequences"],
        TX + ["Project#getSequences", "Sequence#createCloneAction", "Sequence#getProjectItem",
              "ProjectItem#createSetNameAction", "Properties#getProperties", "Properties#createSetValueAction",
              "Properties#hasValue", "Properties#getValue"]),
    "legacy: select_items": (
        ["select_items"],
        ["Sequence#setSelection", "Sequence#clearSelection", "TrackItemSelection#createEmptySelection",
         "TrackItemSelection#addItem", "Sequence#getSelection", "TrackItemSelection#getTrackItems"]),
}
for _key, _api in SETTINGS_READS.items():
    LEGACY[f"legacy: read {_api}"] = (["query sequence.settings"], [_api])
LEGACY = {k: (cmds, list(dict.fromkeys(covers))) for k, (cmds, covers) in LEGACY.items()}


def legacy_map():
    return json.loads(MAP_PATH.read_bytes().decode("utf-8"))


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def prove(run, name, start, needed):
    """A case that showed something (a PASS) must have shown all of it: every step in `needed` passed. Otherwise one
    FAIL, so its covers are never verified on a partial run."""
    steps = run.results[start:]
    if not any(s["status"] == "PASS" for s in steps):
        return
    passed = {s["name"] for s in steps if s["status"] == "PASS"}
    missing = [n for n in needed if n not in passed]
    if missing:
        run.record("FAIL", f"{name}: not shown", "no PASS for: " + "; ".join(missing))


def register(case, u):
    """case: uxp_live.case; u: the uxp_live module (u._razor_setup / u._razor_teardown: the scratch-region setup)."""

    def legacy_case(name, write=False, risky=False, doc=""):
        cmds, covers = LEGACY[name]
        return case(name, covers=covers, write=write, risky=risky,
                    doc=(doc + f" Commands: {', '.join(cmds)}.").strip())

    def mid(c):
        return (c["start"] + c["end"]) / 2

    def leg(run, label, start):
        return run.clip_at(label, start, run.placements)

    def apply(run, rpc, name, ops, *, dry_run=False):
        return run.ops.apply_ops(rpc, ops=ops, label=f"{run.label} {name}", dry_run=dry_run)

    def remove_file(run, path):
        try:
            Path(path).unlink(missing_ok=True)
        except OSError as e:
            run.left.setdefault("files", []).append(f"{path} ({e})")

    def media_fps(run):
        return run.media.probe_media(str(run.files["broll"])).get("fps") or run.fps

    def import_only(run, name):
        """Import --media's B-roll into this run's bin, nothing placed (tests/live/cases/items.py's setup). Its item
        path, or None (recorded why)."""
        run.items_setup = False
        media = getattr(run.args, "media", None)
        if not media:
            run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA} (tests/live/make_media.py)")
            return None
        path = (Path(media).expanduser() / u.RAZOR_MEDIA).resolve()
        if not path.is_file():
            run.record("FAIL", f"{name}: media", f"{path} not found")
            return None
        run.files, run.items, run.placements = {"broll": path}, {}, []
        run.before_timeline = run.timeline()
        run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
        run.items_setup = True
        if not run.import_media():
            return None
        return run.ref("broll")

    def import_teardown(run):
        if not getattr(run, "items_setup", False):
            return
        run.items_setup = False
        run.remove_bins([run.bin])
        run.compare_after()

    # ================================================================== reads

    def pick_clip(run, name, kind):
        """(track, clip): the first clip of `kind` with media on the active sequence, or None (SKIP recorded)."""
        listing = run.rpc("list_items", {"kinds": [kind]})
        for t in listing.get(kind) or []:
            for c in t.get("items") or []:
                if c.get("mediaPath") and is_num(c.get("start")) and is_num(c.get("end")):
                    return t, c
        run.record("SKIP", name, f"the active sequence has no {kind} clip with media")
        return None

    @legacy_case("legacy: read project and sequence",
                 doc="Read only: get_project, get_sequence (player position, duration, every track with its clip "
                     "count) and list_sequences (exactly one active).")
    def read_project_sequence(run):
        name = "legacy: read project and sequence"
        start = len(run.results)
        try:
            proj = run.ops.get_project(run.rpc)
            run.check(f"{name}: get_project", isinstance(proj.get("name"), str)
                      and isinstance(proj.get("activeSequence"), str), f"{proj.get('name')!r} / {proj.get('activeSequence')!r}")
            seq = run.ops.get_sequence(run.rpc)
            tracks = (seq.get("videoTracks") or []) + (seq.get("audioTracks") or [])
            run.check(f"{name}: get_sequence", is_num(seq.get("playerPositionSeconds")) and is_num(seq.get("durationSeconds"))
                      and bool(seq.get("videoTracks")) and bool(seq.get("audioTracks"))
                      and all(isinstance(t.get("clipCount"), int) for t in tracks),
                      f"player {seq.get('playerPositionSeconds')}, duration {seq.get('durationSeconds')}, "
                      f"{len(seq.get('videoTracks') or [])} video / {len(seq.get('audioTracks') or [])} audio tracks")
            seqs = run.ops.list_sequences(run.rpc)
            run.check(f"{name}: list_sequences", seqs.get("count", 0) >= 1
                      and sum(1 for s in seqs.get("sequences") or [] if s.get("active")) == 1,
                      f"{seqs.get('count')} sequence(s), active {seqs.get('activeSequence')!r}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
        prove(run, name, start, [f"{name}: get_project", f"{name}: get_sequence", f"{name}: list_sequences"])

    def clip_reads_case(kind):
        title = f"legacy: read {kind} clips"

        @legacy_case(title, doc=f"Read only: list_items gives the first {kind} clip with media every field "
                                "(name, start, end, in, out, disabled, project item" + (", media path" if kind == "video"
                                                                                        else "") + "); skipped without one.")
        def read_clips(run):
            try:
                hit = pick_clip(run, title, kind)
                if not hit:
                    return
                c = hit[1]
                ok = (isinstance(c.get("name"), str) and all(is_num(c.get(k)) for k in ("start", "end", "inPoint", "outPoint"))
                      and isinstance(c.get("disabled"), bool) and isinstance(c.get("projectItem"), str)
                      and isinstance(c.get("mediaPath"), str))
                run.check(title, ok, json.dumps(c, ensure_ascii=False)[:300])
            except Exception as e:  # noqa: BLE001
                run.error(title, e)

    def chain_reads_case(kind):
        title = f"legacy: read {'a video' if kind == 'video' else 'an audio'} effect chain"

        @legacy_case(title, doc=f"Read only: inspect_items of the first {kind} clip with media: its components with "
                                "match names" + (", display names and params" if kind == "video" else "") +
                                "; skipped without one.")
        def read_chain(run):
            try:
                hit = pick_clip(run, title, kind)
                if not hit:
                    return
                t, c = hit
                params = {"videoTracks": [t["index"]]} if kind == "video" else {"audioTracks": [t["index"]]}
                params.update(fromSeconds=mid(c), toSeconds=mid(c), maxKeyframes=5)
                doc = run.rpc("inspect_items", params)
                clips = [x for tr in doc.get("tracks") or [] for x in tr.get("clips") or []
                         if tr.get("kind") == kind and abs(x.get("start", -1) - c["start"]) < 1e-6]
                comps = clips[0].get("components") if len(clips) == 1 else None
                ok = bool(comps) and all(isinstance(x.get("matchName"), str) for x in comps)
                if kind == "video":  # display names and params: the audio ones are not measured yet
                    ok = ok and all(isinstance(x.get("displayName"), str) for x in comps) and any(
                        isinstance(p.get("index"), int) for x in comps for p in x.get("params") or [])
                run.check(title, ok, ", ".join(f"{x.get('matchName')} / {x.get('displayName')!r} "
                                               f"({len(x.get('params') or [])} params)" for x in comps or []))
            except Exception as e:  # noqa: BLE001
                run.error(title, e)

    for _kind in ("video", "audio"):
        clip_reads_case(_kind)
        chain_reads_case(_kind)

    @legacy_case("legacy: read project items",
                 doc="Read only: list_project_items (media paths; the input LUT read on the items with media: the key "
                     "is left out only where the getter could not say) and query bins (the same clips).")
    def read_project_items(run):
        name = "legacy: read project items"
        start = len(run.results)
        try:
            rows = run.ops.list_project_items(run.rpc).get("items") or []
            media = [r for r in rows if isinstance(r.get("mediaPath"), str) and r.get("mediaPath")]
            if not media:
                return run.record("SKIP", name, "no project item with media")
            run.check(f"{name}: list_project_items", any("inputLutId" in r for r in media),
                      f"{len(rows)} item(s), {len(media)} with media, inputLutId read on "
                      f"{sum('inputLutId' in r for r in media)} of them")
            bins = run.query("bins")
            clips_listed = [e for e in bins.get("entries") or [] if e.get("kind") == "clip"]
            run.check(f"{name}: query bins", len(clips_listed) == len(rows), f"{len(clips_listed)} clip entries")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
        prove(run, name, start, [f"{name}: list_project_items", f"{name}: query bins"])

    def settings_case(key, api):
        @legacy_case(f"legacy: read {api}",
                     doc=f"Read only: query sequence.settings, entry {key}: PASS when it reads (status ok), FAIL when "
                         "the getter threw, KNOWN_ISSUE (no claim) when it is absent or gives no readable value.")
        def read_setting(run):
            name = f"legacy: read {api}"
            try:
                reply = run.query("sequence.settings")
            except Exception as e:  # noqa: BLE001
                return run.error(name, e)
            e = next((x for x in reply.get("entries") or [] if x.get("name") == key), {})
            status = e.get("status")
            detail = f"{key}: status {status}, value {json.dumps(e.get('value'), ensure_ascii=False)[:120]}"
            if status == "ok" and e.get("value") is not None:
                run.record("PASS", name, detail)
            elif status == "threw":
                run.record("FAIL", name, detail + f" ({e.get('error')})")
            else:
                run.record("KNOWN_ISSUE", name, detail + ": nothing to claim on this build")

    for _k, _a in SETTINGS_READS.items():
        settings_case(_k, _a)

    @legacy_case("legacy: read work area", doc="Read only: query workarea gives the active sequence's work area in "
                                                "and out point as numbers.")
    def read_work_area(run):
        name = "legacy: read work area"
        try:
            got = run.query("workarea")
        except Exception as e:  # noqa: BLE001
            return run.error(name, e)
        run.check(name, is_num(got.get("inPoint")) and is_num(got.get("outPoint")),
                  f"{got.get('inPoint')} - {got.get('outPoint')}")

    @legacy_case("legacy: effect and transition lists",
                 doc="Read only: list_transition_names and list_effects give non-empty name lists, video display names "
                     "included.")
    def effect_lists(run):
        name = "legacy: effect and transition lists"
        start = len(run.results)
        try:
            names = run.ops.list_transition_names(run.rpc).get("names") or []
            run.check(f"{name}: transitions", bool(names) and all(isinstance(n, str) for n in names), f"{len(names)} names")
            got = run.ops.list_effects(run.rpc)
            fx = got.get("effects") or []
            video = [e for e in fx if e.get("kind") == "video"]
            shown = [e["displayName"] for e in video if e.get("displayName")] or got.get("videoDisplayNames") or []
            audio = [e for e in fx if e.get("kind") == "audio" and isinstance(e.get("displayName"), str)]
            run.check(f"{name}: effects", bool(video) and all(isinstance(e.get("matchName"), str) for e in video)
                      and bool(shown) and bool(audio), f"{len(video)} video ({len(shown)} display names), "
                                                       f"{len(audio)} audio")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
        prove(run, name, start, [f"{name}: transitions", f"{name}: effects"])

    # ================================================================== exports (reads: files in the run's folder)

    def sequence_time(run):
        seq = run.ops.get_sequence(run.rpc)
        dur = seq.get("durationSeconds") or 0.0
        return run.snap(min(1.0, dur / 2)) if dur > 2 * run.frame else None

    @legacy_case("legacy: export_frame", doc="export_frame at a time inside the sequence into the run's folder; the "
                                              "PNG is there and not empty; deleted.")
    def export_frame(run):
        name = "legacy: export_frame"
        at = sequence_time(run)
        if at is None:
            return run.record("SKIP", name, "the active sequence is empty")
        folder = run.out / "legacy_frame"
        folder.mkdir(exist_ok=True)
        try:
            got = run.ops.export_frame(run.rpc, dir=str(folder), name="legacy_frame.png", at=at)
            files = [p for p in folder.iterdir() if p.is_file() and p.stat().st_size > 0]
            run.check(name, bool(got.get("exported")) and bool(files), f"at {at:.3f}s: {[p.name for p in files]}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    @legacy_case("legacy: export_otio", doc="export_otio into the run's folder; the file is OTIO JSON with tracks; "
                                             "deleted.")
    def export_otio(run):
        name = "legacy: export_otio"
        path = run.out / "legacy.otio"
        try:
            run.ops.export_otio(run.rpc, output=str(path))
            doc = json.loads(path.read_bytes().decode("utf-8-sig"))
            run.check(name, isinstance(doc.get("tracks"), dict), f"{path.stat().st_size} bytes, {doc.get('OTIO_SCHEMA')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
        finally:
            remove_file(run, path)

    @legacy_case("legacy: export_xml", doc="export_xml (FCP 7 XML, Premiere's UI suppressed) into the run's folder; "
                                            "export_xml's own file checks pass; deleted.")
    def export_xml(run):
        name = "legacy: export_xml"
        path = run.out / "legacy.xml"
        try:
            got = run.ops.export_xml(run.rpc, output=str(path))
            head = path.read_bytes()[:200].decode("utf-8-sig", "replace").lstrip()
            run.check(name, bool(got.get("exported")) and head.startswith("<?xml"), f"{got.get('bytes')} bytes")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
        finally:
            remove_file(run, path)

    @legacy_case("legacy: export_sequence (WAV)",
                 doc="export_sequence with Premiere's own WAV preset (found next to the running Premiere, or "
                     "PPRO_WAV_PRESET) into the run's folder; the file is a WAV; deleted. Skipped without the preset.")
    def export_wav(run):
        name = "legacy: export_sequence (WAV)"
        from ppro_bridge import review
        dummy = None
        try:
            preset = review.resolve_preset(None)
        except Exception as e:  # noqa: BLE001
            if run.ping.get("modules") != "fake":
                return run.record("SKIP", name, f"no WAV preset: {e}")
            dummy = run.out / "legacy_rehearsal.epr"  # the fake renders whatever the preset
            dummy.write_bytes(b"")
            preset = str(dummy)
        path = run.out / "legacy_export.wav"
        try:
            got = run.rpc("export_sequence", {"outputPath": str(path), "presetPath": preset})
            head = path.read_bytes()[:12] if path.is_file() else b""
            run.check(name, bool(got.get("exported")) and head[:4] == b"RIFF" and head[8:12] == b"WAVE",
                      f"{path.stat().st_size if path.is_file() else 0} bytes with {Path(preset).name}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
        finally:
            remove_file(run, path)
            if dummy:
                remove_file(run, dummy)

    @legacy_case("legacy: export_aaf",
                 doc="Only when named with --case (Premiere may hold a modal 'AAF export log' until someone clicks "
                     "OK, and later exports then wait): export_aaf of the active sequence into the run's folder, a "
                     "stall limit of 60 s; the file is there; deleted.")
    def export_aaf(run):
        name = "legacy: export_aaf"
        if name not in (getattr(run.args, "case", None) or []):
            return run.record("SKIP", name, "runs only when named: --case \"legacy: export_aaf\" (a modal AAF log "
                                             "may wait for a click)")
        path = run.out / "legacy.aaf"
        try:
            got = run.ops.export_aaf(run.rpc, output=str(path), stall_seconds=60.0)
            run.check(name, path.is_file() and path.stat().st_size > 0,
                      f"{path.stat().st_size if path.is_file() else 0} bytes, state {got.get('state')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
        finally:
            remove_file(run, path)

    # ================================================================== writes without media

    @legacy_case("legacy: markers", write=True,
                 doc="After the end of the sequence: add_marker with a colour; list_markers reads every field back; "
                     "apply_ops marker.set_name and marker.move; apply_ops marker.add and marker.remove of a second "
                     "one; remove_marker (dry run first) of the first; the markers are then as before.")
    def markers(run):
        name = "legacy: markers"
        start = len(run.results)
        title, second = f"{run.label} legacy marker", f"{run.label} legacy marker 2"
        renamed = f"{title} renamed"
        mine = None
        try:
            before = run.ops.list_markers(run.rpc).get("markers") or []
            seq = run.ops.get_sequence(run.rpc)
            end = max([seq.get("durationSeconds") or 0.0] + [m.get("end") or 0.0 for m in before])
            at = run.snap(math.ceil(end) + 10.0)
            got = run.ops.add_marker(run.rpc, at=at, name=title, comment="tests/live legacy", color=3,
                                     label=f"{run.label} {name}")
            now = run.ops.list_markers(run.rpc).get("markers") or []
            hits = [m for m in now if m.get("name") == title]
            mine = hits[0] if len(hits) == 1 else None
            run.check(f"{name}: add_marker reads back", bool(got.get("added")) and got.get("colorSet") is True
                      and bool(mine) and abs(mine["start"] - at) <= run.frame / 2 and mine.get("colorIndex") == 3
                      and mine.get("comments") == "tests/live legacy" and is_num(mine.get("duration"))
                      and isinstance(mine.get("type"), str) and bool(mine.get("type")),
                      json.dumps(mine, ensure_ascii=False))
            if not mine:
                return
            ref = {"guid": mine["guid"]} if mine.get("guid") else {"name": title, "atSeconds": at}
            res = apply(run, run.rpc, name, [dict(ref, op="marker.set_name", newName=renamed)])
            run.check(f"{name}: marker.set_name", res.get("verified") is True, f"{res['results'][0].get('readBack')}")
            ref = {"guid": mine["guid"]} if mine.get("guid") else {"name": renamed, "atSeconds": at}
            to = run.snap(at + 1.0)
            res = apply(run, run.rpc, name, [dict(ref, op="marker.move", toSeconds=to)])
            run.check(f"{name}: marker.move", res.get("verified") is True, f"{res['results'][0].get('readBack')}")
            res = apply(run, run.rpc, name, [{"op": "marker.add", "name": second, "atSeconds": run.snap(at + 3.0)}])
            run.check(f"{name}: marker.add", res.get("verified") is True, f"{res['results'][0].get('readBack')}")
            res = apply(run, run.rpc, name, [{"op": "marker.remove", "name": second}])
            run.check(f"{name}: marker.remove", res.get("verified") is True, f"{res['results'][0].get('readBack')}")
            target = dict(guid=mine["guid"]) if mine.get("guid") else dict(name=renamed, at=to)
            dry = run.ops.remove_marker(run.rpc, dry_run=True, **target)
            got = run.ops.remove_marker(run.rpc, label=f"{run.label} {name}", **target)
            run.check(f"{name}: remove_marker", [m.get("name") for m in dry.get("removed") or []] == [renamed]
                      and got.get("verified") is True, f"{got.get('markerCount')}")
            mine = None
            after = run.ops.list_markers(run.rpc).get("markers") or []
            key = lambda ms: sorted((m.get("guid"), m.get("name"), round(m.get("start") or 0, 6)) for m in ms)  # noqa: E731
            run.check(f"{name}: markers as before", key(after) == key(before), f"{len(after)} marker(s)")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            try:  # anything this case left: markers whose name carries the run's label
                for m in run.ops.list_markers(run.rpc).get("markers") or []:
                    if run.label in (m.get("name") or "") and "legacy marker" in (m.get("name") or ""):
                        target = dict(guid=m["guid"]) if m.get("guid") else dict(name=m["name"], at=m["start"])
                        run.ops.remove_marker(run.rpc, label=f"{run.label} {name} cleanup", **target)
                        run.record("SKIP", f"{name}: cleanup removed {m['name']!r}", "left by a failed step")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: cleanup", e, write=True)
                run.left["markers"].append(title)
        prove(run, name, start, [f"{name}: add_marker reads back", f"{name}: marker.set_name", f"{name}: marker.move",
                                 f"{name}: marker.add", f"{name}: marker.remove", f"{name}: remove_marker",
                                 f"{name}: markers as before"])

    @legacy_case("legacy: player position", write=True,
                 doc="apply_ops sequence.set_player_position (a direct call, not an undo step) one second away from "
                     "where it is, read back with query sequence, then put back where it was.")
    def player_position(run):
        name = "legacy: player position"
        start = len(run.results)
        was = None
        try:
            was = run.query("sequence").get("playerPositionSeconds")
            if not is_num(was):
                return run.record("FAIL", name, f"query sequence gives player position {was!r}")
            to = run.snap(was + 1.0 if was < 1.0 else was - 1.0)
            res = apply(run, run.rpc, name, [{"op": "sequence.set_player_position", "atSeconds": to}])
            now = run.query("sequence").get("playerPositionSeconds")
            run.check(f"{name}: moved", res.get("verified") is True and is_num(now) and abs(now - to) <= run.frame / 2,
                      f"{was} -> {now} (asked {to})")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if is_num(was):
                try:
                    apply(run, run.rpc, name, [{"op": "sequence.set_player_position", "atSeconds": run.snap(was)}])
                    now = run.query("sequence").get("playerPositionSeconds")
                    run.check(f"{name}: put back", is_num(now) and abs(now - was) <= run.frame / 2, f"{now}")
                except Exception as e:  # noqa: BLE001
                    run.error(f"{name}: put back", e, write=True)
        prove(run, name, start, [f"{name}: moved", f"{name}: put back"])

    @legacy_case("legacy: bins", write=True,
                 doc="apply_ops bin.create of this run's own bin and a bin inside it, bin.rename of the inner one, "
                     "read with query bins; remove_project_items (dry run first) takes the run's bin away.")
    def bins(run):
        name = "legacy: bins"
        start = len(run.results)
        top = f"{run.bin}_bins"
        made = False
        try:
            if any(e.get("path") == top for e in run.query("bins").get("entries") or []):
                return run.record("FAIL", name, f"bin {top} is already there: not touching it")
            res = apply(run, run.rpc, name, [{"op": "bin.create", "name": top}])
            made = True
            res2 = apply(run, run.rpc, name, [{"op": "bin.create", "name": "inner", "parent": top}])
            run.check(f"{name}: bin.create", res.get("verified") is True and res2.get("verified") is True,
                      f"{top}, {top}/inner")
            res = apply(run, run.rpc, name, [{"op": "bin.rename", "bin": f"{top}/inner", "newName": "renamed"}])
            paths = [e.get("path") for e in run.query("bins", bin=top).get("entries") or []]
            run.check(f"{name}: bin.rename", res.get("verified") is True and paths == [f"{top}/renamed"], f"{paths}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if made:
                try:
                    dry = run.ops.remove_project_items(run.rpc, bin=[top], dry_run=True)
                    refs = sorted(i.get("ref") for i in dry.get("items") or [])
                    if refs != sorted([top, f"{top}/renamed"]) and refs != [top]:
                        run.record("FAIL", f"{name}: remove", f"the dry run lists {refs}: not removing")
                        run.left["projectItems"].append(f"bin {top}")
                    else:
                        run.ops.remove_project_items(run.rpc, bin=[top], label=f"{run.label} {name}")
                        left = [e.get("path") for e in run.query("bins").get("entries") or []
                                if str(e.get("path")).startswith(top)]
                        run.check(f"{name}: remove_project_items", not left, f"left {left}")
                        if left:
                            run.left["projectItems"].append(f"bin {top}")
                except Exception as e:  # noqa: BLE001
                    run.error(f"{name}: remove", e, write=True)
                    run.left["projectItems"].append(f"bin {top}")
        prove(run, name, start, [f"{name}: bin.create", f"{name}: bin.rename", f"{name}: remove_project_items"])

    # ------------------------------------------------------------------ a plain copy of the active sequence

    def free_rpc(run):
        """A request pinned to the project only: the one way to work while another sequence is active."""
        return run.make_rpc({k: v for k, v in run.guard.items() if k not in ("sequence", "sequenceGuid")})

    def active_guid(run, rpc):
        return next((s["guid"] for s in run.ops.list_sequences(rpc)["sequences"] if s.get("active")), None)

    @legacy_case("legacy: clone, switch, in/out on a copy", write=True,
                 doc="clone_sequence asName (a plain copy, no restore-point pruning) of the active sequence; "
                     "set_active_sequence to the copy; apply_ops sequence.set_in_out on it, read back; switch back "
                     "(a failure stops the run's writes); delete the copy (apply_ops sequence.delete, dry run first).")
    def clone_switch(run):
        name = "legacy: clone, switch, in/out on a copy"
        start = len(run.results)
        title = f"{run.label} legacy copy"
        listing = run.ops.list_sequences(run.rpc)
        guid = next((s["guid"] for s in listing["sequences"] if s.get("active")), None)
        names = [s["name"] for s in listing["sequences"]]
        free = free_rpc(run)
        copy = None
        try:
            got = run.ops.clone_sequence(run.rpc, as_name=title, label=f"{run.label} {name}")
            copy = got.get("clone") or {}
            run.check(f"{name}: clone_sequence", bool(copy.get("guid")) and copy.get("name") == title
                      and got.get("verified") is True and not got.get("pruned"),
                      f"{copy.get('name')!r} ({copy.get('guid')}), Premiere named it {copy.get('premiereName')!r}")
            if not copy.get("guid"):
                copy = None
                return
            run.ops.set_active_sequence(free, guid=copy["guid"])
            run.check(f"{name}: set_active_sequence", active_guid(run, free) == copy["guid"], copy["guid"])
            frame = run.frame
            res = apply(run, free, name, [{"op": "sequence.set_in_out", "inSeconds": 0.0,
                                           "outSeconds": round(1.0 / frame) * frame}])
            rb = res["results"][0].get("readBack") or {}
            run.check(f"{name}: sequence.set_in_out", res.get("verified") is True and is_num(rb.get("inPoint"))
                      and is_num(rb.get("outPoint")), f"{rb}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            try:
                if active_guid(run, free) != guid:
                    run.ops.set_active_sequence(free, guid=guid)
                back = active_guid(run, free) == guid
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: switch back", e, write=True)
                back = False
            run.check(f"{name}: the original sequence is active again", back, guid)
            if not back and not run.writes_stopped:
                run.writes_stopped = f"{name}: the original sequence could not be made active again"
            if back:
                for s in run.ops.list_sequences(run.rpc)["sequences"]:
                    if s["name"] not in names and run.label in s["name"] and not s.get("active"):
                        ops = [{"op": "sequence.delete", "sequence": s["guid"]}]
                        try:
                            dry = apply(run, run.rpc, name, ops, dry_run=True)
                            target = (dry.get("results") or [{}])[0].get("target") or {}
                            if target.get("guid") != s["guid"]:
                                raise AssertionError(f"the dry run names {target}")
                            apply(run, run.rpc, name, ops)
                        except Exception as e:  # noqa: BLE001
                            run.error(f"{name}: delete {s['name']!r}", e, write=True)
                            run.left.setdefault("sequences", []).append({"name": s["name"], "guid": s["guid"]})
            now = run.ops.list_sequences(run.rpc)
            run.check(f"{name}: nothing left behind", [s["name"] for s in now["sequences"]] == names
                      and active_guid(run, run.rpc) == guid, f"{now.get('count')} sequence(s)")
        prove(run, name, start, [f"{name}: clone_sequence", f"{name}: set_active_sequence", f"{name}: sequence.set_in_out",
                                 f"{name}: the original sequence is active again", f"{name}: nothing left behind"])

    @legacy_case("legacy: restore point", write=True,
                 doc="clone_sequence as a restore point of the active sequence (tagged with a sequence custom "
                     "property) with keep 1000, after a dry run that must prune nothing; list_sequences reads the tag "
                     "back; the clone is deleted (apply_ops sequence.delete, dry run first; it is never made active).")
    def restore_point(run):
        name = "legacy: restore point"
        start = len(run.results)
        before = run.ops.list_sequences(run.rpc)
        guid = next((s["guid"] for s in before["sequences"] if s.get("active")), None)
        guids = {s["guid"] for s in before["sequences"]}
        try:
            dry = run.ops.clone_sequence(run.rpc, keep=1000, dry_run=True)
            if dry.get("prune"):
                return run.record("FAIL", name, f"the dry run would prune {dry['prune']}: not cloning")
            got = run.ops.clone_sequence(run.rpc, keep=1000, label=f"{run.label} {name}")
            clone = got.get("clone") or {}
            run.check(f"{name}: clone_sequence", got.get("verified") is True and bool(clone.get("guid"))
                      and not got.get("pruned"), f"{clone.get('name')!r} ({clone.get('guid')}), pruned {got.get('pruned')}")
            row = next((s for s in run.ops.list_sequences(run.rpc)["sequences"] if s.get("guid") == clone.get("guid")), {})
            tag = row.get("restorePoint") or {}
            run.check(f"{name}: list_sequences reads the tag", tag.get("sourceGuid") == guid and tag.get("renamed") is False
                      and not row.get("active"), f"{tag}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            for s in run.ops.list_sequences(run.rpc)["sequences"]:
                if s["guid"] in guids or s.get("active"):
                    continue
                ops = [{"op": "sequence.delete", "sequence": s["guid"]}]
                try:
                    dry = apply(run, run.rpc, name, ops, dry_run=True)
                    target = (dry.get("results") or [{}])[0].get("target") or {}
                    if target.get("guid") != s["guid"]:
                        raise AssertionError(f"the dry run names {target}")
                    apply(run, run.rpc, name, ops)
                except Exception as e:  # noqa: BLE001
                    run.error(f"{name}: delete {s['name']!r}", e, write=True)
                    run.left.setdefault("sequences", []).append({"name": s["name"], "guid": s["guid"]})
            now = run.ops.list_sequences(run.rpc)
            run.check(f"{name}: nothing left behind", {s["guid"] for s in now["sequences"]} == guids
                      and now.get("activeSequence") == before.get("activeSequence"), f"{now.get('count')} sequence(s)")
        prove(run, name, start, [f"{name}: clone_sequence", f"{name}: list_sequences reads the tag",
                                 f"{name}: nothing left behind"])

    # ================================================================== the scratch region (--media)

    def scratch(run, name):
        """u._razor_setup: the B-roll imported into the run's bin and placed whole at the start of the scratch region
        (video on the top video track, its audio on the highest audio track). (video clip, audio clip) or None."""
        clip = u._razor_setup(run, name)
        if not clip:
            return None
        audio = leg(run, run.alabel, clip["start"])
        if not audio:
            run.record("FAIL", f"{name}: linked audio", f"no clip on {run.alabel} (--media needs a clip with audio)")
            return None
        return clip, audio

    @legacy_case("legacy: import, insert, remove", write=True,
                 doc="import_media into the run's bin; insert_clip of the whole clip (overwrite), of a source range "
                     "(frame-exact in / out: set range, place, clear range) and in insert mode at the very end of the "
                     "scratch region; remove_items (dry run first) and remove_project_items of the bin; the timeline "
                     "and the project items as before.")
    def import_insert_remove(run):
        name = "legacy: import, insert, remove"
        start = len(run.results)
        try:
            got = scratch(run, name)
            if not got:
                return
            clip, audio = got
            run.check(f"{name}: whole clip with its audio leg", abs(audio["end"] - clip["end"]) <= run.frame,
                      f"{clip['start']:.3f}-{clip['end']:.3f} on {run.vlabel} and {run.alabel}")
            mfps = media_fps(run)
            in_s, out_s = round(1.0 * mfps) / mfps, round(3.0 * mfps) / mfps
            at = run.snap(clip["end"] + 2.0)
            piece = run.insert(f"{name}: source range", "broll", at, in_s, out_s)
            if piece:
                same = abs(mfps - run.fps) < 0.01
                tol = (run.frame / 2 if same else run.frame) + 1e-6
                ok = (abs(piece["start"] - at) <= run.frame / 2 + 1e-6 and is_num(piece.get("inPoint"))
                      and abs(piece["inPoint"] - in_s) <= 0.5 / mfps + 1e-6
                      and abs((piece["end"] - piece["start"]) - (out_s - in_s)) <= tol)
                run.check(f"{name}: source range placed frame-exact", ok,
                          f"{piece['start']:.4f}-{piece['end']:.4f}, source {piece.get('inPoint')}-{piece.get('outPoint')}")
            run.capture()
            at = run.snap(max(c["end"] for c in run.placements) + 2.0)
            ins = run.insert(f"{name}: insert mode", "broll", at, 0.0, 1.0, mode="insert")
            if ins:
                run.check(f"{name}: insert mode places at the end", abs(ins["start"] - at) <= run.frame / 2 + 1e-6,
                          f"{ins['start']:.4f}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            u._razor_teardown(run)
        prove(run, name, start, ["write: import_media", f"{name}: whole clip with its audio leg",
                                 f"{name}: source range placed frame-exact", f"{name}: insert mode places at the end",
                                 "cleanup: remove placed clips", "cleanup: remove test bins", "after: timeline restored",
                                 "after: project items"])

    def trim(run, name, kind, label, field, value):
        """trim_clip on the clip of `label` in the scratch region; the reply's `after`, or None (recorded)."""
        idx = run.vt if kind == "video" else run.at
        c = next((x for x in run.placements if x["track"] == label), None)
        try:
            got = run.rpc("trim_clip", {"kind": kind, "track": idx, "atSeconds": mid(c), field: value,
                                        "undoLabel": f"{run.label}: {name} {label} {field}"})
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: {label} {field}", e, write=True)
            return None
        finally:
            run.capture()
        return got.get("after") or {}

    @legacy_case("legacy: trim_clip (video and audio)", write=True,
                 doc="On the test clip's video and its audio leg in the scratch region, trim_clip start (head on the "
                     "frame grid), inPoint and outPoint (source seconds), then moveTo one second later (nothing "
                     "else on the track); each read back from the reply; clean up.")
    def trims(run):
        name = "legacy: trim_clip"
        start = len(run.results)
        steps = []
        try:
            got = scratch(run, name)
            if not got:
                return
            mfps = media_fps(run)
            for kind, label in (("video", run.vlabel), ("audio", run.alabel)):
                c = next(x for x in run.placements if x["track"] == label)
                want = run.snap(c["start"] + 0.5)
                after = trim(run, name, kind, label, "start", want)
                if after is None:
                    return
                steps.append(f"{name}: {label} start")
                run.check(steps[-1], abs(after.get("start", -1) - want) <= run.frame / 2 + 1e-6
                          and abs(after.get("end", -1) - c["end"]) <= run.frame / 2 + 1e-6, f"{after}")
                for field, delta in (("inPoint", 0.25), ("outPoint", -0.25)):
                    want = round((after[field] + delta) * mfps) / mfps
                    after = trim(run, name, kind, label, field, want)
                    if after is None:
                        return
                    steps.append(f"{name}: {label} {field}")
                    run.check(steps[-1], is_num(after.get(field)) and abs(after[field] - want) <= 1.0 / mfps + 1e-6,
                              f"{field} {after.get(field)} (asked {want:.4f})")
                want = run.snap(after["start"] + 1.0)
                after = trim(run, name, kind, label, "moveTo", want)
                if after is None:
                    return
                steps.append(f"{name}: {label} moveTo")
                run.check(steps[-1], abs(after.get("start", -1) - want) <= run.frame / 2 + 1e-6, f"{after}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            u._razor_teardown(run)
        prove(run, name, start, [f"{name}: {lab} {f}" for lab in (getattr(run, "vlabel", "V"), getattr(run, "alabel", "A"))
                                 for f in ("start", "inPoint", "outPoint", "moveTo")]
              + ["cleanup: remove placed clips", "after: timeline restored"])

    @legacy_case("legacy: clone_clip and shift_items", write=True,
                 doc="clone_clip of the test clip's video and of its audio leg to later in the scratch region (read "
                     "back: the copies there with the same source range); shift_items of the scratch tracks from the "
                     "start of the region by one second and back (every clip there moved, then where it was); clean up.")
    def clone_shift(run):
        name = "legacy: clone_clip and shift_items"
        start = len(run.results)
        try:
            got = scratch(run, name)
            if not got:
                return
            clip, audio = got
            off = run.snap(clip["end"] - clip["start"] + 2.0)
            for kind, idx, label, c in (("video", run.vt, run.vlabel, clip), ("audio", run.at, run.alabel, audio)):
                try:
                    run.rpc("clone_clip", {"kind": kind, "track": idx, "atSeconds": mid(c), "offsetSeconds": off,
                                           "trackOffset": 0, "undoLabel": f"{run.label}: {name} {label}"})
                finally:
                    run.capture()
                copy = leg(run, label, c["start"] + off)
                run.check(f"{name}: clone_clip {kind}", bool(copy) and abs(copy["end"] - (c["end"] + off)) <= run.frame / 2
                          + 1e-6 and abs((copy.get("inPoint") or 0) - (c.get("inPoint") or 0)) <= 1e-3,
                          f"{label} {c['start']:.3f} -> {copy and copy['start']:.3f}")
            before = sorted((c["track"], round(c["start"], 6)) for c in run.placements)
            delta = run.snap(1.0)
            for step, d in (("by one second", delta), ("back", -delta)):
                try:
                    got = run.rpc("shift_items", {"fromSeconds": run.region_start - run.frame / 2, "deltaSeconds": d,
                                                  "videoTracks": [run.vt], "audioTracks": [run.at],
                                                  "undoLabel": f"{run.label}: {name} {step}"})
                finally:
                    run.capture()
                now = sorted((c["track"], round(c["start"], 6)) for c in run.placements)
                want = before if step == "back" else [(t, s + delta) for t, s in before]
                ok = (len(got.get("shifted") or []) == len(before) and len(now) == len(want)
                      and all(a[0] == b[0] and abs(a[1] - b[1]) <= run.frame / 2 + 1e-6 for a, b in zip(now, want)))
                run.check(f"{name}: shift_items {step}", ok, f"{len(got.get('shifted') or [])} clip(s) moved")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            u._razor_teardown(run)
        prove(run, name, start, [f"{name}: clone_clip video", f"{name}: clone_clip audio",
                                 f"{name}: shift_items by one second", f"{name}: shift_items back",
                                 "cleanup: remove placed clips", "after: timeline restored"])

    @legacy_case("legacy: set_scale", write=True,
                 doc="set_scale 50 on the test clip (Motion > Scale found through its component chain), read back "
                     "with a dry run (scaleBefore 50); clean up.")
    def set_scale(run):
        name = "legacy: set_scale"
        start = len(run.results)
        try:
            got = scratch(run, name)
            if not got:
                return
            at = mid(got[0])
            run.ops.set_scale(run.rpc, track=run.vlabel, at=at, value=50.0, label=f"{run.label}: {name}",
                              expect_seq=run.seq.get("name"))
            back = run.ops.set_scale(run.rpc, track=run.vlabel, at=at, value=50.0, dry_run=True)
            rows = back.get("clips") or []
            vals = [r.get("scaleBefore") for r in rows]
            vals = [v.get("value") if isinstance(v, dict) else v for v in vals]
            run.check(f"{name}: reads back 50", len(vals) == 1 and is_num(vals[0]) and abs(vals[0] - 50.0) < 1e-3
                      and isinstance(rows[0].get("scaleParam"), str), f"{vals}, param {rows and rows[0].get('scaleParam')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            u._razor_teardown(run)
        prove(run, name, start, [f"{name}: reads back 50", "cleanup: remove placed clips"])

    @legacy_case("legacy: set_params, remove_keyframes, remove_effect", write=True,
                 doc="set_params on the test clip: a Gaussian Blur the clip lacks (VideoFilterFactory, appended) with "
                     "two keyframes in media time and linear interpolation; inspect_items reads them; remove_keyframes "
                     "--all takes them off (animation off); remove_effect takes the blur off (the chain as before); "
                     "clean up.")
    def params_effects(run):
        name = "legacy: set_params"
        start = len(run.results)
        try:
            got = scratch(run, name)
            if not got:
                return
            clip = got[0]
            at, ip = mid(clip), clip.get("inPoint") or 0.0
            chain0 = [c.get("matchName") for c in run.inspect_clip(at).get("components") or []]
            if BLUR in chain0:
                return run.record("FAIL", name, f"the test clip already has {BLUR}")
            times = [ip + 0.2, ip + 0.8]
            comp = [{"matchName": BLUR, "params": [{"index": 0, "timeBase": "media", "interpolation": "linear",
                                                     "keyframes": [{"t": times[0], "value": 0.0},
                                                                   {"t": times[1], "value": 20.0}]}]}]
            res = run.set_params("legacy blur", at, comp, "legacy blur keyframes")
            kf = [k for k in res.get("keyframes") or [] if k.get("matchName") == BLUR]
            secs = kf[0].get("mediaSeconds") if kf else None
            run.check(f"{name}: blur added with keyframes", res.get("createdEffects") == [BLUR] and bool(secs)
                      and all(abs(a - b) <= 1e-3 for a, b in zip(secs, times)) and bool(res.get("interpolation")),
                      f"created {res.get('createdEffects')}, mediaSeconds {secs}, interpolation {res.get('interpolation')}")
            back = run.inspect_clip(at)
            p = run.param(run.component(back, BLUR), 0)
            got_t = [k.get("t") for k in (p or {}).get("keyframes") or []]
            run.check(f"{name}: inspect_items reads the keyframes", bool(p) and p.get("keyframed") is True
                      and len(got_t) == 2 and all(abs(a - b) <= run.frame / 2 + 1e-6 for a, b in zip(got_t, times)),
                      f"{got_t}")
            res = run.ops.remove_keyframes(run.rpc, track=run.vlabel, at=at, match_name=BLUR, param=0, all_keys=True,
                                           label=f"{run.label}: {name} keys", expect_seq=run.seq.get("name"))
            run.check(f"{name}: remove_keyframes", res.get("verified") is True and res.get("animationOff") is True,
                      f"removed {res.get('removed')}, remaining {res.get('remaining')}")
            res = run.ops.remove_effect(run.rpc, track=run.vlabel, at=at, match_name=BLUR,
                                        label=f"{run.label}: {name} blur", expect_seq=run.seq.get("name"))
            chain1 = [c.get("matchName") for c in run.inspect_clip(at).get("components") or []]
            run.check(f"{name}: remove_effect", res.get("verified") is True and isinstance(res.get("displayName"), str)
                      and chain1 == chain0, f"{res.get('displayName')!r}; chain {chain1}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            remove_file(run, run.out / "legacy_blur.json")  # the components file Smoke.set_params writes
            u._razor_teardown(run)
        prove(run, name, start, [f"{name}: blur added with keyframes", f"{name}: inspect_items reads the keyframes",
                                 f"{name}: remove_keyframes", f"{name}: remove_effect", "cleanup: remove placed clips"])

    @legacy_case("legacy: audio effect and volume", write=True,
                 doc="On the test clip's audio leg: add_audio_effect by a display name Premiere lists (DeNoise or Amplify, "
                     "in English or Chinese; skipped when none is listed), verified from the chain; set_volume -6 dB, read "
                     "back with inspect_items; remove_effect of the added effect; clean up.")
    def audio_effects(run):
        name = "legacy: audio effect"
        start = len(run.results)
        try:
            listed = [e.get("displayName") for e in run.ops.list_effects(run.rpc, kind="audio").get("effects") or []]
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: list_effects", e)
        pick = next((n for n in AUDIO_EFFECTS if n in listed), None)
        if not pick:
            return run.record("SKIP", name, f"none of {AUDIO_EFFECTS} among {len(listed)} audio effects")
        if not getattr(run.args, "media", None):
            return run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA}")
        try:
            got = scratch(run, name)
            if not got:
                return
            at = mid(got[1])
            res = run.ops.add_audio_effect(run.rpc, track=run.alabel, name=pick, at=at, label=f"{run.label}: {name}",
                                           expect_seq=run.seq.get("name"))
            match = res.get("matchName")
            run.check(f"{name}: add_audio_effect", res.get("verified") is True and isinstance(match, str),
                      f"{pick} -> {match}, chain {res.get('after')}")
            run.ops.set_volume(run.rpc, track=run.alabel, db=-6.0, at=at, label=f"{run.label}: {name} volume",
                               expect_seq=run.seq.get("name"))
            doc = run.rpc("inspect_items", {"audioTracks": [run.at], "fromSeconds": at, "toSeconds": at})
            clips = [x for t in doc.get("tracks") or [] for x in t.get("clips") or []]
            level = run.ops.level_from_db(-6.0)
            _, param = run.ops._volume_param(clips[0]) if len(clips) == 1 else (None, None)
            v = (param or {}).get("value")
            v = v.get("value") if isinstance(v, dict) else v
            run.check(f"{name}: set_volume reads back", is_num(v) and abs(v - level) <= 1e-3,
                      f"Level {v}, wanted {level:.4f}")
            res = run.ops.remove_effect(run.rpc, track=run.alabel, at=at, match_name=match,
                                        label=f"{run.label}: {name} remove", expect_seq=run.seq.get("name"))
            run.check(f"{name}: remove_effect", res.get("verified") is True, f"chain {res.get('chain')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            u._razor_teardown(run)
        prove(run, name, start, [f"{name}: add_audio_effect", f"{name}: set_volume reads back", f"{name}: remove_effect",
                                 "cleanup: remove placed clips"])

    @legacy_case("legacy: add and remove a transition", write=True,
                 doc="A source range of the test clip (handles on both sides) in the scratch region: add_transition "
                     "at its start, found in an OTIO export; remove_transition takes it off (OTIO again); the OTIO "
                     "files are deleted; clean up.")
    def transitions(run):
        name = "legacy: transition"
        start = len(run.results)
        try:
            names = run.ops.list_transition_names(run.rpc).get("names") or []
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: list_transition_names", e)
        match = next((n for n in PREFERRED_TRANSITIONS if n in names),
                     next((n for n in names if "dissolve" in n.lower()), None))
        if not match:
            return run.record("SKIP", name, "no dissolve among list_transition_names")
        if not getattr(run.args, "media", None):
            return run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA}")
        files = []

        def otio(tag):
            files.append(run.out / f"{tag}.otio")
            return run.otio_transitions(tag)

        try:
            got = scratch(run, name)
            if not got:
                return
            mfps = media_fps(run)
            at = run.snap(got[0]["end"] + 2.0)
            piece = run.insert(f"{name}: source range", "broll", at, round(1.0 * mfps) / mfps, round(3.0 * mfps) / mfps)
            if not piece:
                return
            duration = (round(0.5 * run.fps) + 0.1) / run.fps
            run.ops.add_transition(run.rpc, track=run.vlabel, at=mid(piece), match_name=match, duration=duration,
                                   edge="start", label=f"{run.label}: {name}", expect_seq=run.seq.get("name"))
            run.capture()
            found = [t for t in otio("legacy_transition_added") if t.get("matchName") == match
                     and abs(t["at"] - piece["start"]) <= 1.5 * run.frame]
            run.check(f"{name}: add_transition (OTIO)", len(found) == 1, f"{match} at {piece['start']:.3f}s: {found}")
            res = run.ops.remove_transition(run.rpc, track=run.vlabel, at=mid(piece), edge="start",
                                            label=f"{run.label}: {name} remove", expect_seq=run.seq.get("name"))
            run.capture()
            left = [t for t in otio("legacy_transition_removed") if abs(t["at"] - piece["start"]) <= 1.5 * run.frame]
            run.check(f"{name}: remove_transition (OTIO)", res.get("verified") is True and not left,
                      f"via {res.get('via')}, left {left}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            for f in files:
                remove_file(run, f)
            u._razor_teardown(run)
        prove(run, name, start, [f"{name}: add_transition (OTIO)", f"{name}: remove_transition (OTIO)",
                                 "cleanup: remove placed clips"])

    @legacy_case("legacy: clip ops (name, disabled, param)", write=True,
                 doc="apply_ops on the test clip's video: clip.set_name, clip.set_disabled true and back to false, "
                     "param.set Opacity 50, each verified by the panel's read-back; clean up. Skipped when the "
                     "capability trackItemDisable is false.")
    def clip_ops(run):
        name = "legacy: clip ops"
        start = len(run.results)
        if ((run.ping or {}).get("capabilities") or {}).get("trackItemDisable") is False:
            return run.record("SKIP", name, "capability trackItemDisable is false on this build")
        try:
            got = scratch(run, name)
            if not got:
                return
            at = mid(got[0])
            where = {"track": run.vlabel, "atSeconds": at}
            for step, op in (("clip.set_name", dict(where, op="clip.set_name", name=f"{run.label} legacy clip")),
                             ("clip.set_disabled true", dict(where, op="clip.set_disabled", disabled=True)),
                             ("clip.set_disabled false", dict(where, op="clip.set_disabled", disabled=False)),
                             ("param.set", dict(where, op="param.set", matchName=OPACITY, index=0, value=50.0))):
                try:
                    res = apply(run, run.rpc, name, [op])
                finally:
                    run.capture()
                run.check(f"{name}: {step}", res.get("verified") is True, f"{res['results'][0].get('readBack')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            u._razor_teardown(run)
        prove(run, name, start, [f"{name}: clip.set_name", f"{name}: clip.set_disabled true",
                                 f"{name}: clip.set_disabled false", f"{name}: param.set", "cleanup: remove placed clips"])

    # ================================================================== project items of the run's own bin (--media)

    @legacy_case("legacy: subclip", write=True,
                 doc="subclip of the run's own B-roll item into the run's bin, read back by the command (the media "
                     "length, the subclip's own in / out point); the bin goes at the end.")
    def subclip(run):
        name = "legacy: subclip"
        start = len(run.results)
        try:
            ref = import_only(run, name)
            if not ref:
                return
            mfps = media_fps(run)
            in_s, out_s = round(1.0 * mfps) / mfps, round(3.0 * mfps) / mfps
            got = run.ops.subclip(run.rpc, item=ref, in_s=in_s, out_s=out_s, name=f"{run.label} legacy subclip",
                                  bin=run.bin, label=f"{run.label}: {name}")
            rb = got.get("readBack") or {}
            run.check(f"{name}: made and read back", got.get("verified") is True and is_num(got.get("mediaSeconds"))
                      and is_num(rb.get("inSeconds")) and is_num(rb.get("outSeconds")),
                      f"{got.get('item')}: readBack {rb}, media {got.get('mediaSeconds')}s")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            import_teardown(run)
        prove(run, name, start, [f"{name}: made and read back", "cleanup: remove test bins", "after: project items"])

    @legacy_case("legacy: set_fps (own item)", write=True,
                 doc="set_fps on the run's own B-roll item (placed nowhere; dry run first: used nowhere), at its own "
                     "rate (25 when ffprobe cannot tell); the transaction is the evidence (no getter reads an "
                     "interpretation back on 27.1); the bin goes at the end.")
    def set_fps(run):
        name = "legacy: set_fps"
        start = len(run.results)
        try:
            ref = import_only(run, name)
            if not ref:
                return
            fps = round(run.media.probe_media(str(run.files["broll"])).get("fps") or 25.0, 3)
            dry = run.ops.set_fps(run.rpc, item=[ref], fps=fps, dry_run=True)
            uses = dry.get("usesInActiveSequence") or []
            if uses:
                return run.record("FAIL", name, f"{ref} is used in the sequence: not interpreting", uses=uses)
            got = run.ops.set_fps(run.rpc, item=[ref], fps=fps, label=f"{run.label}: {name}")
            run.check(f"{name}: interpreted", got.get("items") == [ref], f"{ref} at {fps} fps")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            import_teardown(run)
        prove(run, name, start, [f"{name}: interpreted", "cleanup: remove test bins"])

    @legacy_case("legacy: relink (own item)", write=True,
                 doc="relink the run's own B-roll item to a copy of its file in the run's folder and back, each read "
                     "back (--force where ffprobe cannot compare the files); the copy and the bin go at the end.")
    def relink(run):
        name = "legacy: relink"
        start = len(run.results)
        copy = None
        try:
            ref = import_only(run, name)
            if not ref:
                return
            copy = run.out / f"legacy_relink_{run.run_id}{run.files['broll'].suffix}"
            shutil.copy2(run.files["broll"], copy)
            force = not run.media.probe_media(str(copy))
            there = run.ops.relink(run.rpc, item=ref, to=str(copy), force=force)
            back = run.ops.relink(run.rpc, item=ref, to=str(run.files["broll"]), force=force)
            run.check(f"{name}: to the copy and back", there.get("verified") is True and back.get("verified") is True
                      and isinstance(back.get("mediaPath"), str) and (there.get("uses") or {}).get("complete") is True,
                      f"{there.get('mediaPath')} and back to {back.get('mediaPath')}; uses {there.get('uses')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            import_teardown(run)
            if copy:
                remove_file(run, copy)
        prove(run, name, start, [f"{name}: to the copy and back", "cleanup: remove test bins"])

    @legacy_case("legacy: set_input_lut (own item)", write=True,
                 doc="set_input_lut on the run's own B-roll item to a LUT the bridge finds (uxp_live._live_lut: "
                     "PAB_LIVE_LUT, an item's input LUT, the saved project file, a footage item's embedded LUT; "
                     "skipped without one), read back by the panel and by list_project_items; clearing it again is reported "
                     "(KNOWN_ISSUE when it does not clear); the bin goes at the end.")
    def input_lut(run):
        name = "legacy: set_input_lut"
        start = len(run.results)
        try:
            lut, where = u._live_lut(run)
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: find a LUT", e)
        if not lut:
            return run.record("SKIP", name, u.LUT_SKIP)
        try:
            ref = import_only(run, name)
            if not ref:
                return
            got = run.ops.set_input_lut(run.rpc, item=[ref], lut=lut, label=f"{run.label}: {name}")
            rows = [r for r in run.ops.list_project_items(run.rpc).get("items") or []
                    if r.get("bin") == run.bin and r.get("name") == ref.split("/")[-1]]
            now = rows[0].get("inputLutId") if len(rows) == 1 else None
            run.check(f"{name}: set and read back", got.get("verified") is True
                      and str(now or "").strip("{}").lower() == str(lut).strip("{}").lower(), f"{where}: {lut} -> {now}")
            try:
                cleared = run.ops.set_input_lut(run.rpc, item=[ref], none=True, label=f"{run.label}: {name} clear")
                run.record("PASS" if cleared.get("verified") else "KNOWN_ISSUE", f"{name}: cleared again",
                           f"{cleared.get('items')}")
            except Exception as e:  # noqa: BLE001 - the item goes with the bin anyway
                run.record("KNOWN_ISSUE", f"{name}: cleared again", f"{type(e).__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            import_teardown(run)
        prove(run, name, start, [f"{name}: set and read back", "cleanup: remove test bins"])

    # ================================================================== risky

    @legacy_case("legacy: select_items", write=True, risky=True,
                 doc="RISKY (Sequence#setSelection, the call family that took Premiere 27.1 b72 down): with the "
                     "previous selection read first, select_items the test clip's video and audio, read back; "
                     "select_items clear; put the previous selection back (apply_ops selection.set / clear); clean up.")
    def select(run):
        name = "legacy: select_items"
        start = len(run.results)
        prev = None
        try:
            got = scratch(run, name)
            if not got:
                return
            prev = run.query("selection")
            at = got[0]["start"] + min(1.0, (got[0]["end"] - got[0]["start"]) / 4)
            res = run.ops.select_items(run.rpc, track=[run.vlabel, run.alabel], at=at, expect_seq=run.seq.get("name"))
            run.check(f"{name}: select", res.get("verified") is True and res.get("after") == 2, f"{res.get('selected')}")
            res = run.ops.select_items(run.rpc, clear=True)
            run.check(f"{name}: clear", res.get("verified") is True and res.get("after") == 0, f"{res}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if prev is not None:
                clips = [{"track": e["track"], "atSeconds": (e["start"] + e["end"]) / 2}
                         for e in prev.get("entries") or [] if e.get("inSelection") and e.get("track")]
                try:
                    apply(run, run.rpc, f"{name} restore",
                          [{"op": "selection.set", "clips": clips}] if clips else [{"op": "selection.clear"}])
                    run.record("PASS", f"{name}: previous selection restored", f"{len(clips)} clip(s)")
                except Exception as e:  # noqa: BLE001
                    run.error(f"{name}: SELECTION RESTORE FAILED (select {clips} by hand)", e, write=True)
                    run.left.setdefault("selection", clips)
            u._razor_teardown(run)
        prove(run, name, start, [f"{name}: select", f"{name}: clear", "cleanup: remove placed clips"])
