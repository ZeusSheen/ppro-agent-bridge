"""Live evidence cases for the last unclassified UXP methods (fix-live-5) whose category files another branch edits at
the same time (effects, export) or that act on the built-in ops (markers). See tests/live/uxp_live.py's docstring.

The write cases work on what they make themselves: a marker past the end of the sequence, the runner's scratch region
(u._razor_setup: --media's B-roll imported into the run's own bin and placed after the end of every clip; removed by
u._razor_teardown, which compares the timeline and the project items with what they were before), the Source Monitor
(the clip it showed is opened again).

  markers: comment, duration, type  marker.add past the end, then marker.set_comment + set_duration + set_type in one
                                    request (dry run first), read back with query markers; marker.remove
  effect.insert (video and audio)   on both legs of a scratch clip: effect A inserted at the chain's end, then effect B
                                    at that same index (so B lies before A: an order append cannot give), read back
                                    with effect.components; the clip removed with them
  keyframes.set_interpolation       three Opacity keys on a scratch clip (set_params, no interpolation given), then
                                    keyframes.set_interpolation hold (one createSetInterpolationAtKeyframeAction per
                                    key, in the request's transaction), read back HOLD on every key with
                                    keyframes.interpolation, then linear, read back LINEAR
  add_transition alignment          two source ranges side by side (handles on both sides) in the scratch region; a
                                    double-sided dissolve at their cut with alignment 0, 0.5 and 1 in turn (removed
                                    between), each read from an OTIO export: alignment x the length before the cut,
                                    the rest after it (live b72, 10 Dec: alignment is that fraction; 1 and 2 gave 1x and
                                    2x the length before the cut)
  source monitor: file, close all   source.open of --media's file by path (SourceMonitor.openFilePath), read back,
                                    source.close all (closeAllClips); the clip shown before opened again
  app: an Events panel message      app.event_message, an information message (setSDKEventMessage): its Promise true
"""

import math
from pathlib import Path

MARKER_COVERS = ["Marker#createSetCommentsAction", "Marker#createSetDurationAction", "Marker#createSetTypeAction"]
INSERT_COVERS = ["VideoComponentChain#createInsertComponentAction", "AudioComponentChain#createInsertComponentAction"]
# video effects for effect.insert: Gaussian Blur first, then the first of these Premiere lists (match names)
VIDEO_EFFECTS = ("AE.ADBE Gaussian Blur 2", "AE.ADBE Crop", "AE.ADBE Mirror", "AE.ADBE Invert", "AE.ADBE Tint")
# audio effects by display name in Premiere's UI language (as legacy.py's AUDIO_EFFECTS): the first two it lists
AUDIO_EFFECTS = ("DeNoise", "降噪", "Amplify", "增幅")
PREFERRED_TRANSITIONS = ("AE.ADBE Cross Dissolve New", "AE.ADBE Cross Dissolve")


def register(case, u):
    """case: uxp_live.case (decorator); u: the uxp_live module (see tests/live/cases/effects.py)."""

    def near(a, b, tol):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= tol

    def apply(run, name, ops, *, direct=False):
        """apply_ops; the reply, or None (recorded). Checks the panel's own verified."""
        try:
            got = run.apply(ops, name)
        except Exception as e:  # noqa: BLE001 - VERIFY_FAILED and the rest are recorded; the teardown still runs
            run.error(name, e, write=True)
            return None
        rbs = [r.get("readBack") for r in got.get("results") or []]
        run.check(f"{name}: verified by the panel", got.get("verified") is True
                  and (not direct or got.get("notUndoable") == [o["op"] for o in ops]), f"readBack {rbs}")
        return got

    # ------------------------------------------------------------------ markers

    def markers(run):
        return run.query("markers").get("markers") or []

    @case("markers: comment, duration, type", write=True, covers=MARKER_COVERS,
          doc="marker.add 15 s past the end of every clip and marker; then marker.set_comment, marker.set_duration "
              "(2 s) and marker.set_type (Chapter) on it in one request (dry run first: the markers read the same), "
              "read back with query markers; marker.remove; the markers as before.")
    def case_markers(run):
        name = "markers: comment, duration, type"
        before = markers(run)
        seq = run.ops.get_sequence(run.rpc)
        end = max([seq.get("durationSeconds") or 0.0] + [c["end"] for c in run.timeline()]
                  + [(m.get("start") or 0.0) + (m.get("duration") or 0.0) for m in before])
        at = run.snap(math.ceil(end) + 15.0)
        title = f"{run.label} marker setters"
        guid = None
        try:
            if not apply(run, f"{name}: add", [{"op": "marker.add", "name": title, "atSeconds": at}]):
                return
            mine = [m for m in markers(run) if m.get("name") == title]
            if len(mine) != 1 or not mine[0].get("guid"):
                return run.record("FAIL", f"{name}: find the marker", f"{mine}")
            guid = mine[0]["guid"]
            text = f"{run.label} comment"
            ops = [{"op": "marker.set_comment", "guid": guid, "comments": text},
                   {"op": "marker.set_duration", "guid": guid, "durationSeconds": 2.0},
                   {"op": "marker.set_type", "guid": guid, "type": "Chapter"}]
            try:
                was = markers(run)
                dry = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and markers(run) == was,
                          f"{[r.get('after') for r in dry.get('results') or []]}")
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: dry run", e)
            if not apply(run, name, ops):
                return
            m = next((x for x in markers(run) if x.get("guid") == guid), {})
            run.check(f"{name}: query markers reads them", m.get("comments") == text
                      and near(m.get("duration"), 2.0, run.frame) and m.get("type") == "Chapter",
                      f"comments {m.get('comments')!r}, duration {m.get('duration')}, type {m.get('type')!r}")
        finally:
            gone = [m for m in markers(run) if m.get("name") == title]
            if gone:
                try:
                    run.apply([{"op": "marker.remove", "guid": x["guid"]} for x in gone], f"{name}: remove")
                except Exception as e:  # noqa: BLE001
                    run.error(f"{name}: REMOVE FAILED (remove the marker {title!r} by hand)", e, write=True)
                    run.left.setdefault("markers", []).append(title)
            run.check(f"{name}: the markers as before", sorted(x.get("guid") for x in markers(run))
                      == sorted(x.get("guid") for x in before), f"{len(before)} marker(s)")

    # ------------------------------------------------------------------ effect.insert

    def chain(run, label, at):
        return [e.get("matchName") for e in run.query("effect.components", track=label, atSeconds=at).get("entries") or []]

    def insert_twice(run, name, label, at, first, second, key):
        """first at the chain's end, then second at that same index: [..., second, first]. True when read so."""
        start = chain(run, label, at)
        n = len(start)
        op1 = {"op": "effect.insert", "track": label, "atSeconds": at, "index": n, key: first}
        try:
            dry = run.ops.apply_ops(run.rpc, ops=[op1], dry_run=True)
            run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and chain(run, label, at) == start,
                      f"{dry['results'][0].get('after')}")
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: dry run", e)
            return False
        a = apply(run, f"{name}: {first} at {n}", [op1])
        if not a:
            return False
        b = apply(run, f"{name}: {second} at {n}", [dict(op1, **{key: second})])
        if not b:
            return False
        m1 = a["results"][0]["readBack"].get("matchName")
        m2 = b["results"][0]["readBack"].get("matchName")
        now = chain(run, label, at)
        return run.check(f"{name}: the second lies before the first", now == start + [m2, m1],
                         f"{start} -> {now} ({second} = {m2}, {first} = {m1})")

    @case("effect.insert (video and audio)", write=True, covers=INSERT_COVERS,
          doc="Place a test clip after the sequence end (--media); on its video: Gaussian Blur inserted at the chain's "
              "end (dry run first), then another video effect Premiere lists at that same index; on its audio leg the "
              "same with two audio effects by display name; effect.components must read the second before the first "
              "(an order appending cannot give). The clip removed with them.")
    def case_insert(run):
        name = "effect.insert"
        try:
            fx = run.ops.list_effects(run.rpc).get("effects") or []
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: list_effects", e)
        video = [m for m in VIDEO_EFFECTS if any(e.get("kind") == "video" and e.get("matchName") == m for e in fx)]
        listed = [e.get("displayName") for e in fx if e.get("kind") == "audio"]
        audio = [n for n in AUDIO_EFFECTS if n in listed]
        if len(video) < 2 or len(audio) < 2:
            return run.record("SKIP", name, f"two video effects of {VIDEO_EFFECTS} and two audio effects of "
                                            f"{AUDIO_EFFECTS} are needed; listed {video} / {audio}")
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            at = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            if not run.clip_at(run.alabel, clip["start"], run.placements):
                return run.record("FAIL", f"{name}: audio leg", f"no linked clip on {run.alabel}")
            insert_twice(run, f"{name} video", run.vlabel, at, video[0], video[1], "matchName")
            insert_twice(run, f"{name} audio", run.alabel, at, audio[0], audio[1], "displayName")
        finally:
            u._razor_teardown(run)

    # ------------------------------------------------------------------ keyframes.set_interpolation

    @case("keyframes.set_interpolation", write=True, covers=["ComponentParam#createSetInterpolationAtKeyframeAction"],
          doc="Place a test clip after the sequence end (--media); set_params puts three Opacity keys on it (no "
              "interpolation given); keyframes.set_interpolation hold (ComponentParam#createSetInterpolationAtKeyframeAction "
              "per key, one undo step; live b72 10 Dec: Keyframe#setTemporalInterpolationMode returned true and changed "
              "nothing), keyframes.interpolation reads HOLD on every key; then linear, reads LINEAR. The clip removed.")
    def case_set_interpolation(run):
        name = "keyframes.set_interpolation"
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            at = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            vt = int(run.vlabel[1:]) - 1
            keys = [{"t": 0.5, "value": 100}, {"t": 1.0, "value": 50}, {"t": 1.5, "value": 100}]
            try:
                run.rpc("set_params", {"videoTrack": vt, "atSeconds": at, "undoLabel": f"{run.label}: keys",
                                       "components": [{"matchName": "AE.ADBE Opacity", "params": [
                                           {"index": 0, "timeBase": "clip", "keyframes": keys}]}]})
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: set_params keys", e, write=True)
            ref = {"track": run.vlabel, "atSeconds": at, "matchName": "AE.ADBE Opacity", "index": 0}
            for mode, want in (("hold", "HOLD"), ("linear", "LINEAR")):
                got = apply(run, f"{name} {mode}", [dict(ref, op="keyframes.set_interpolation", mode=mode)])
                if not got:
                    return
                rb = got["results"][0].get("readBack") or {}
                read = run.query("keyframes.interpolation", **ref).get("entries") or []
                run.check(f"{name} {mode}: every key reads {want}", len(read) == 3 and all(e.get("modeName") == want for e in read)
                          and rb.get("method") == "ComponentParam#createSetInterpolationAtKeyframeAction",
                          f"{[(e.get('t'), e.get('modeName'), e.get('source')) for e in read]}; readBack {rb.get('modes')}")
        finally:
            u._razor_teardown(run)

    # ------------------------------------------------------------------ add_transition alignment

    @case("add_transition alignment", write=True, covers=["AddTransitionOptions#setTransitionAlignment"],
          doc="Two source ranges of the test clip (1-3 s, handles on both sides) side by side in the scratch region "
              "(--media); add_transition (the panel action) double-sided at their cut with alignment 0, 0.5 and 1 in "
              "turn, each read from an OTIO export and removed (remove_transition): alignment x the length before the "
              "cut, the rest after it, within a frame (live b72 10 Dec: alignment is the share before the cut; the "
              "reply's own `added` count is not judged: it misses transitions added over UXP). The OTIO files and the "
              "clips removed.")
    def case_alignment(run):
        name = "add_transition alignment"
        try:
            names = run.ops.list_transition_names(run.rpc).get("names") or []
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: list_transition_names", e)
        match = next((n for n in PREFERRED_TRANSITIONS if n in names), None)
        if not match:
            return run.record("SKIP", name, "no cross dissolve among list_transition_names")
        files = []
        run.razor_region = False
        try:
            media = getattr(run.args, "media", None)
            if not media:
                return run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA}")
            path = (Path(media).expanduser() / u.RAZOR_MEDIA).resolve()
            if not path.is_file():
                return run.record("FAIL", f"{name}: media", f"{path} not found")
            run.files, run.items, run.placements = {"broll": path}, {}, []
            run.before_timeline = run.timeline()
            run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
            if not run.plan_region():
                return
            run.razor_region = True
            if not run.import_media():
                return
            mfps = run.media.probe_media(str(path)).get("fps") or run.fps
            in_s, out_s = round(1.0 * mfps) / mfps, round(3.0 * mfps) / mfps
            a = run.insert(f"{name}: first range", "broll", run.region_start, in_s, out_s)
            if not a:
                return
            b = run.insert(f"{name}: second range", "broll", a["end"], in_s, out_s)
            if not b:
                return
            cut = a["end"]
            n = round(0.5 * run.fps)
            duration = (n + 0.1) / run.fps
            length = n / run.fps
            for align in (0, 0.5, 1):
                try:
                    got = run.rpc("add_transition", {"videoTrack": run.vt, "atSeconds": (b["start"] + b["end"]) / 2,
                                                     "matchName": match, "durationSeconds": duration, "applyToStart": True,
                                                     "forceSingleSided": False, "alignment": align,
                                                     "undoLabel": f"{run.label}: {name} {align}"})
                except Exception as e:  # noqa: BLE001
                    return run.error(f"{name} {align}", e, write=True)
                finally:
                    run.capture()
                tag = f"alignment_{str(align).replace('.', '_')}"
                files.append(run.out / f"{tag}.otio")
                found = [t for t in run.otio_transitions(tag) if abs(t["at"] - cut) <= 1.5 * run.frame]
                want = (align * length, (1 - align) * length)
                ok = len(found) == 1 and near(found[0]["before"], want[0], 0.6 * run.frame) \
                    and near(found[0]["after"], want[1], 0.6 * run.frame)
                run.check(f"{name} {align}: before / after the cut", ok,
                          f"want {round(want[0], 4)} / {round(want[1], 4)}; OTIO {found}; added {got.get('added')}, "
                          f"count {got.get('transitionCount')}")
                if not found:
                    continue
                try:
                    run.ops.remove_transition(run.rpc, track=run.vlabel, at=(b["start"] + b["end"]) / 2, edge="start",
                                              label=f"{run.label}: {name} remove", expect_seq=run.seq.get("name"))
                except Exception as e:  # noqa: BLE001
                    return run.error(f"{name} {align}: remove_transition", e, write=True)
                finally:
                    run.capture()
        finally:
            for f in files:
                try:
                    Path(f).unlink(missing_ok=True)
                except OSError as e:
                    run.left.setdefault("files", []).append(f"{f} ({e})")
            u._razor_teardown(run)

    # ------------------------------------------------------------------ source monitor: a file path, close all

    @case("source monitor: file, close all", write=True,
          covers=["SourceMonitor#openFilePath", "SourceMonitor#closeAllClips"],
          doc="--media's broll_audio.mp4 opened in the Source Monitor by its path (source.open path: "
              "SourceMonitor.openFilePath; dry run first), read back; source.close all (closeAllClips), read back; the "
              "clip shown before opened again when its name is unique in the project. Nothing in the project changes "
              "(Premiere may list the opened file as an item: compared with the items before).")
    def case_source_path(run):
        name = "source monitor: file"
        media = getattr(run.args, "media", None)
        path = (Path(media).expanduser() / u.RAZOR_MEDIA).resolve() if media else None
        if not path or not path.is_file():
            return run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA}")
        items0 = sorted((i.get("bin") or "", i.get("name")) for i in run.ops.list_project_items(run.rpc).get("items") or [])
        try:
            preview = run.ops.apply_ops(run.rpc, ops=[{"op": "source.open", "path": str(path)}], dry_run=True)
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: dry run", e)
        before = (preview["results"][0].get("before") or {}).get("clip")
        try:
            got = apply(run, f"{name}: open {path.name}", [{"op": "source.open", "path": str(path)}], direct=True)
            if got:
                run.check(f"{name}: the monitor shows it", (got["results"][0].get("readBack") or {}).get("clip") == path.name,
                          f"{got['results'][0].get('readBack')}")
            apply(run, f"{name}: close all", [{"op": "source.close", "all": True}], direct=True)
        finally:
            if before:
                same = [i for i in run.ops.list_project_items(run.rpc).get("items") or [] if i.get("name") == before]
                if len(same) == 1:
                    back = (f"{same[0]['bin']}/" if same[0].get("bin") else "") + before
                    apply(run, f"{name}: reopen {before}", [{"op": "source.open", "item": back}], direct=True)
                else:
                    run.record("SKIP", f"{name}: reopen", f"{len(same)} items are named {before!r}: not reopened")
            items1 = sorted((i.get("bin") or "", i.get("name")) for i in run.ops.list_project_items(run.rpc).get("items") or [])
            if items1 != items0:
                run.left.setdefault("projectItems", []).extend(f"{b}/{n}" for b, n in sorted(set(items1) - set(items0)))
            run.check(f"{name}: the project items as before", items1 == items0,
                      f"new: {sorted(set(items1) - set(items0))}")

    # ------------------------------------------------------------------ app: an Events panel message

    @case("app: an Events panel message", write=True, covers=["PluginSupport#setSDKEventMessage"],
          doc="app.event_message: an information message naming this run (PluginSupport.setSDKEventMessage; a dry run "
              "first). Its Promise resolved true; the Events panel itself cannot be read over UXP (look there for it).")
    def case_event_message(run):
        name = "app.event_message"
        op = [{"op": "app.event_message", "message": f"{run.label}: Video Agent Bridge live test (information)"}]
        try:
            dry = run.ops.apply_ops(run.rpc, ops=op, dry_run=True)
            run.check(f"{name}: dry run", dry.get("dryRun") is True and dry.get("notUndoable") == ["app.event_message"],
                      f"{dry['results'][0].get('after')}")
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: dry run", e)
        got = apply(run, name, op, direct=True)
        if got:
            rb = got["results"][0].get("readBack") or {}
            run.check(f"{name}: setSDKEventMessage resolved true", rb.get("returned") is True, f"{rb}")
