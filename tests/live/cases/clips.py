"""Live evidence cases for the clips category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

The write cases work in the runner's scratch region only: u._razor_setup imports --media's B-roll into the run's own
bin and places it whole after the end of every clip, on the top video track with its audio leg on the highest audio
track; u._razor_teardown removes what the run placed (remove_items, dry run first), removes the bin and compares the
whole timeline and the project items with what they were before. Without --media they are skipped.

  clip.set_speed                    2x (video and its linked audio both 2x, the length halved), 2x reversed, back to
                                    1x forward WITH the original duration: the length back, through the end trim the
                                    op adds after the speed change (live b72: a slower speed, setDuration included,
                                    left the clip at the 2x length); clip.speed records the in / out points at every
                                    step (what they read on a clip that is not at 1x is open)
  selection set / remove / clear    RISKY (selection.set crashed Premiere 27.1 b72 on 9 Dec): only with --case and
                                    --risky, the panel's dev flag on around it; the previous selection is read first
                                    and put back at the end (loud on failure)
  clip reads (speed, selection)     read only: clip.speed of a clip on the timeline, the selection with its
                                    getIsSelected cross-check
  clip ops on audio and video       clip.set_name and clip.set_disabled (built-in ops) on both legs of a scratch clip
                                    in one request (dry run first), read back with clip.info (the track items' own
                                    getDuration / getMatchName / getType checked first)
  clip.info selection test          a detached TrackItemSelection inside its createEmptySelection callback (addItem,
                                    read, removeItem, read; each read by getTrackItems and getItems, taken inside the
                                    callback), never set on the sequence. Live b72 (10 Dec): getItems' answer after
                                    removeItem rejected "no longer valid"; the counts now come from getTrackItems
"""

SPEED_COVERS = ["ClipSpeed#createSetClipSpeedAction", "ClipSpeedOptions#setSpeed", "ClipSpeedOptions#setDuration",
                "ClipSpeedOptions#setReverseSpeed", "ClipSpeedOptions#setMaintainAudioPitch",
                "ClipSpeedOptions#setRippleEdit", "ClipSpeedOptions#setAudioTimeScalerMode",
                "TrackItemSelection#createWithTrackItems", "VideoClipTrackItem#getSpeed",
                "VideoClipTrackItem#isSpeedReversed", "AudioClipTrackItem#getSpeed", "AudioClipTrackItem#isSpeedReversed",
                "VideoClipTrackItem#createSetEndAction", "AudioClipTrackItem#createSetEndAction",
                # the options' getters, read right after the setters (readBack.options): getDuration only from the step
                # that passes a duration (back to 1x)
                "ClipSpeedOptions#getSpeed", "ClipSpeedOptions#getReverseSpeed", "ClipSpeedOptions#getMaintainAudioPitch",
                "ClipSpeedOptions#getRippleEdit", "ClipSpeedOptions#getAudioTimeScalerMode",
                "ClipSpeedOptions#getDuration"]
# clip.set_name / clip.set_disabled (built-in ops, now on audio clips too) and clip.info's getters, on both legs
CLIP_OPS_COVERS = [f"{k}ClipTrackItem#{m}" for k in ("Video", "Audio")
                   for m in ("createSetNameAction", "createSetDisabledAction", "getDuration", "getMatchName", "getType")]
DETACHED_COVERS = ["TrackItemSelection#getItems", "TrackItemSelection#removeItem"]
SELECTION_COVERS = ["Sequence#setSelection", "Sequence#getSelection", "Sequence#clearSelection",
                    "TrackItemSelection#createEmptySelection", "TrackItemSelection#addItem",
                    "TrackItemSelection#getTrackItems", "VideoClipTrackItem#getIsSelected",
                    "AudioClipTrackItem#getIsSelected"]
# getTrackIndex / getMediaType are not claimed: the panel falls back to other ways of naming a selected item's track
READ_COVERS = ["Sequence#getSelection", "TrackItemSelection#getTrackItems", "VideoClipTrackItem#getSpeed",
               "VideoClipTrackItem#isSpeedReversed"]


def register(case, u):
    """case: uxp_live.case (decorator: name, covers=["Class#method"], write=bool, doc=...); u: the uxp_live module
    (u.LiveRun's helpers through the `run` argument each case receives: run.query, run.apply, run.rpc, run.ops,
    run.record / run.check / run.error, run.can_write, run.label; u._top_video_track(run), u._track_name(run, label))."""

    def near(a, b, tol):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= tol

    def speed_of(run, label, at):
        """query clip.speed: the clip (with `linked`), or None (recorded why)."""
        try:
            return run.query("clip.speed", track=label, atSeconds=at)["clip"]
        except Exception as e:  # noqa: BLE001 - recorded
            run.error(f"clip.speed {label} @{at:.3f}", e)
            return None

    def view(c):
        return (f"{c.get('track')} {c.get('start'):.6f}-{c.get('end'):.6f} speed {c.get('speed')} reversed "
                f"{c.get('reversed')} source {c.get('inPoint')}-{c.get('outPoint')}") if c else "none"

    def leg(c, label):
        return next((x for x in (c or {}).get("linked") or [] if x.get("track") == label), None)

    def speed_ok(got, want):
        return isinstance(got, (int, float)) and abs(abs(got) - want) <= 0.01 * want

    def set_speed(run, name, op):
        """apply_ops clip.set_speed; the reply, or None (recorded)."""
        try:
            got = run.apply([op], name)
        except Exception as e:  # noqa: BLE001 - VERIFY_FAILED and the rest are recorded; the teardown still runs
            run.error(name, e, write=True)
            return None
        finally:
            run.capture()
        res = (got.get("results") or [{}])[0]
        run.check(f"{name}: verified by the panel", got.get("verified") is True,
                  f"readBack {res.get('readBack')}")
        options_ok(run, name, res.get("readBack") or {})
        return got

    def options_ok(run, name, rb):
        """Every Action's ClipSpeedOptions read back (its getters) what the op asked; a duration only when one was
        asked (the getter of an unset value is not judged)."""
        asked, opts = rb.get("optionsAsked") or {}, rb.get("options") or []
        bad = []
        for i, o in enumerate(opts):
            for k in ("speed", "reverse", "maintainPitch", "ripple", "audioTimeScalerMode"):
                got, want = o.get(k), asked.get(k)
                same = near(got, want, 1e-6) if k == "speed" else got == want
                if not same:
                    bad.append(f"[{i}].{k} {got!r} != {want!r}")
            if asked.get("duration") is not None and not near(o.get("duration"), asked["duration"], 1e-3):
                bad.append(f"[{i}].duration {o.get('duration')!r} != {asked['duration']!r}")
        run.check(f"{name}: the options read back what was set", bool(opts) and not bad,
                  f"asked {asked}; {len(opts)} Action(s)" + (f"; {bad}" if bad else ""))

    # ------------------------------------------------------------------ clip.set_speed

    @case("clip.set_speed", write=True, covers=SPEED_COVERS,
          doc="Place a test clip after the sequence end (--media), set it to 2x through apply_ops clip.set_speed (a dry "
              "run first: nothing may change), check video and linked audio both read 2x and the length halved; 2x "
              "reversed; back to 1x forward with the original duration (the length back: the op trims the end out "
              "after the speed change, after.endTrims names both legs); remove the clip.")
    def case_set_speed(run):
        name = "clip.set_speed"
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            at = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            before = speed_of(run, run.vlabel, at)
            if not before:
                return
            audio = leg(before, run.alabel)
            run.check(f"{name}: before", near(before.get("speed"), 1, 1e-6) and before.get("reversed") is False,
                      f"{view(before)}; linked {[view(x) for x in before.get('linked') or []]}")
            if not audio:  # the case covers the audio methods: without the audio leg it proves nothing about them
                run.record("FAIL", f"{name}: linked audio", f"no linked clip on {run.alabel} (--media needs a clip with "
                                                            "audio): the audio checks cannot run")
            length = before["end"] - before["start"]
            op = {"op": "clip.set_speed", "track": run.vlabel, "atSeconds": at}

            try:
                dry = run.ops.apply_ops(run.rpc, ops=[dict(op, speed=2)], dry_run=True)
                res = (dry.get("results") or [{}])[0]
                same = speed_of(run, run.vlabel, at)
                linked = [x.get("track") for x in (res.get("target") or {}).get("linked") or []]
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and same == before
                          and (not audio or run.alabel in linked), f"target linked {linked}, after {res.get('after')}")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: dry run", e)
                return

            if not set_speed(run, f"{name} 2x", dict(op, speed=2)):
                return
            now = speed_of(run, run.vlabel, at)
            if not now:
                return
            run.check(f"{name} 2x: video reads 2x, the length halved",
                      speed_ok(now.get("speed"), 2) and now.get("reversed") is False
                      and near(now["end"] - now["start"], length / 2, run.frame) and near(now["start"], before["start"], 1e-6),
                      f"{view(before)} -> {view(now)}")
            if audio:
                a = leg(now, run.alabel)
                run.check(f"{name} 2x: linked audio reads 2x, the length halved",
                          bool(a) and speed_ok(a.get("speed"), 2) and near(a["end"] - a["start"], length / 2, run.frame),
                          f"{view(audio)} -> {view(a)}")

            if not set_speed(run, f"{name} 2x reversed", dict(op, speed=2, reverse=True)):
                return
            now = speed_of(run, run.vlabel, at)
            if not now:
                return
            a = leg(now, run.alabel)
            run.check(f"{name} 2x reversed: reads reversed at 2x", now.get("reversed") is True and speed_ok(now.get("speed"), 2)
                      and (not audio or (bool(a) and a.get("reversed") is True)), f"{view(now)}; audio {view(a)}")

            got = set_speed(run, f"{name} back to 1x", dict(op, speed=1, reverse=False, duration=length))
            if not got:
                return
            res = (got.get("results") or [{}])[0]
            trims = sorted(x.get("track") for x in (res.get("after") or {}).get("endTrims") or [])
            want_trims = sorted([run.vlabel] + ([run.alabel] if audio else []))
            run.check(f"{name} back to 1x: the end trimmed out after the speed change", trims == want_trims
                      and not (res.get("after") or {}).get("inTheWay"),
                      f"endTrims {(res.get('after') or {}).get('endTrims')}, inTheWay {(res.get('after') or {}).get('inTheWay')}")
            now = speed_of(run, run.vlabel, at)
            if not now:
                return
            run.check(f"{name} back to 1x: speed 1, forward, the original length",
                      speed_ok(now.get("speed"), 1) and now.get("reversed") is False and near(now["end"], before["end"], run.frame),
                      f"{view(before)} -> {view(now)}")
            if audio:
                a = leg(now, run.alabel)
                run.check(f"{name} back to 1x: linked audio too",
                          bool(a) and speed_ok(a.get("speed"), 1) and a.get("reversed") is False
                          and near(a["end"], audio["end"], run.frame), f"{view(audio)} -> {view(a)}")
        finally:
            u._razor_teardown(run)

    # ------------------------------------------------------------------ clip ops on both legs, clip.info

    def clip_info(run, label, at, **kw):
        got = run.query("clip.info", track=label, atSeconds=at, **kw)
        return {e["name"]: e for e in got.get("entries") or []}, got

    def ok_value(rows, key, kind):
        r = rows.get(key) or {}
        return r.get("status") == "ok" and isinstance(r.get("value"), kind) and not isinstance(r.get("value"), bool) \
            if kind is not bool else r.get("status") == "ok" and isinstance(r.get("value"), bool)

    @case("clip ops on audio and video (scratch clips)", write=True, covers=CLIP_OPS_COVERS,
          doc="Place a test clip after the sequence end (--media; its audio leg on the highest audio track); query "
              "clip.info on both legs (duration = the clip's length, type a number, matchName a string); a dry run of "
              "clip.set_name + clip.set_disabled on both legs (nothing may change), then the four ops in one request, "
              "read back through clip.info (the new names, disabled true on both); remove the clip.")
    def case_clip_ops(run):
        name = "clip ops"
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            at = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            if not run.clip_at(run.alabel, clip["start"], run.placements):
                run.record("FAIL", f"{name}: audio leg", f"no linked clip on {run.alabel} (--media needs a clip with audio)")
                return
            legs = (run.vlabel, run.alabel)
            before = {}
            for label in legs:
                rows, got = clip_info(run, label, at)
                before[label] = rows
                c = got.get("clip") or {}
                length = (c.get("end") or 0) - (c.get("start") or 0)
                dur = (rows.get("duration") or {}).get("value")
                run.check(f"{name}: clip.info {label}", near(dur, length, run.frame) and ok_value(rows, "type", (int, float))
                          and (rows.get("matchName") or {}).get("status") == "ok"
                          and isinstance((rows.get("matchName") or {}).get("value"), str),
                          "; ".join(f"{k} {v.get('status')} {v.get('value')!r}" for k, v in rows.items())
                          + f"; length {length:.6f}")
            ops = []
            for label in legs:
                ops.append({"op": "clip.set_name", "track": label, "atSeconds": at, "name": f"{run.label} {label}"})
                ops.append({"op": "clip.set_disabled", "track": label, "atSeconds": at, "disabled": True})
            try:
                dry = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
                same = all(clip_info(run, label, at)[0] == before[label] for label in legs)
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and same,
                          f"{[r.get('after') for r in dry.get('results') or []]}")
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: dry run", e)
            try:
                got = run.apply(ops, name)
            except Exception as e:  # noqa: BLE001
                return run.error(name, e, write=True)
            finally:
                run.capture()
            run.check(f"{name}: verified by the panel", got.get("verified") is True,
                      f"{[r.get('readBack') for r in got.get('results') or []]}")
            for label in legs:
                rows, _ = clip_info(run, label, at)
                run.check(f"{name}: {label} reads the new name and disabled",
                          (rows.get("name") or {}).get("value") == f"{run.label} {label}"
                          and (rows.get("disabled") or {}).get("value") is True,
                          f"name {(rows.get('name') or {}).get('value')!r}, disabled {(rows.get('disabled') or {}).get('value')!r}")
        finally:
            u._razor_teardown(run)

    @case("clip.info selection test (detached)", write=True, covers=DETACHED_COVERS,
          doc="Place a test clip after the sequence end (--media); query clip.info selectionTest on it: a "
              "TrackItemSelection made by createEmptySelection and used only inside its callback (addItem, read, "
              "removeItem, read; each read by getTrackItems and getItems; never setSelection): one item after addItem, "
              "none after removeItem (itemsVia names the reader the counts came from; reads has both); the Timeline "
              "selection (query selection) the same before and after; remove the clip.")
    def case_detached(run):
        name = "selection test"
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            at = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            was = selection(run)
            _, got = clip_info(run, run.vlabel, at, selectionTest=True)
            t = got.get("selectionTest") or {}
            run.check(f"{name}: addItem, read, removeItem, read",
                      t.get("status") == "ok" and t.get("added") is not False and t.get("itemsAfterAdd") == 1
                      and t.get("removed") is not False and t.get("itemsAfterRemove") == 0, f"{t}")
            run.check(f"{name}: the Timeline selection is untouched", selection(run) == was, f"{was.get('count')} selected")
        finally:
            u._razor_teardown(run)

    # ------------------------------------------------------------------ the selection

    def selection(run):
        return run.query("selection")

    def selected_keys(sel):
        return sorted((e.get("track"), round(e["start"], 6)) for e in sel.get("entries") or [] if e.get("inSelection"))

    def select_op(run, name, op, want_method=None):
        try:
            got = run.apply([op], name)
        except Exception as e:  # noqa: BLE001 - recorded
            run.error(name, e, write=True)
            return None
        res = (got.get("results") or [{}])[0]
        rb = res.get("readBack") or {}
        run.check(f"{name}: verified by the panel", got.get("verified") is True and got.get("notUndoable") == [op["op"]],
                  f"method {rb.get('method')}, {rb.get('count')} selected, problems {rb.get('problems')}")
        if want_method:  # covers TrackItemSelection#createEmptySelection / #addItem only when they were the way
            run.check(f"{name}: done with {want_method}", rb.get("method") == want_method, f"method {rb.get('method')}")
        return got

    def restore_selection(run, name, prev):
        """Put the selection back as it was before the case; loud when it fails."""
        keys = selected_keys(prev)
        clips = [{"track": e["track"], "atSeconds": (e["start"] + e["end"]) / 2}
                 for e in prev.get("entries") or [] if e.get("inSelection") and e.get("track")]
        try:
            if clips:
                run.apply([{"op": "selection.set", "clips": clips}], f"{name} restore")
            else:
                run.apply([{"op": "selection.clear"}], f"{name} restore")
            now = selected_keys(selection(run))
        except Exception as e:  # noqa: BLE001 - recorded
            run.error(f"{name}: SELECTION RESTORE FAILED (select {keys} by hand)", e, write=True)
            run.left.setdefault("selection", keys)
            return
        if now == keys:
            run.record("PASS", f"{name}: previous selection restored", f"{len(keys)} clip(s)")
        else:
            run.record("FAIL", f"{name}: SELECTION RESTORE FAILED (select {keys} by hand)", f"selection reads {now}")
            run.left.setdefault("selection", keys)

    @case("selection set / remove / clear", write=True, covers=SELECTION_COVERS, risky=True,
          doc="Place a test clip after the sequence end (--media); with the previous selection read first: select its "
              "video and audio legs (selection.set: createEmptySelection callback, addItem + setSelection inside it, "
              "Adobe's documented form), take the audio out (selection.remove: the same form with the video leg "
              "only), clear it, each read back through query selection; put the previous "
              "selection back; remove the clip.")
    def case_selection(run):
        name = "selection"
        prev = None
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            try:
                prev = selection(run)
            except Exception as e:  # noqa: BLE001 - without the previous selection nothing is changed
                run.error(f"{name}: read the previous selection", e)
                return
            at = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            video = {"track": run.vlabel, "atSeconds": at}
            audio = {"track": run.alabel, "atSeconds": at}
            has_audio = bool(run.clip_at(run.alabel, clip["start"], run.placements))
            both = [video, audio] if has_audio else [video]
            if not select_op(run, f"{name}.set", {"op": "selection.set", "clips": both}, "createEmptySelection"):
                return
            sel = selection(run)
            want = sorted((c["track"], round(clip["start"], 6)) for c in both)
            run.check(f"{name}.set: query selection lists the clips", selected_keys(sel) == want
                      and all(e.get("isSelected") is True for e in sel.get("entries") or []),
                      f"{sel.get('entries')}")
            if has_audio:
                if not select_op(run, f"{name}.remove", {"op": "selection.remove", "clips": [audio]},
                                 "createEmptySelection"):
                    return
                sel = selection(run)
                run.check(f"{name}.remove: only the video leg stays", selected_keys(sel) == [(run.vlabel, round(clip["start"], 6))],
                          f"{sel.get('entries')}")
            else:  # remove is part of the case: without a second clip to take out it is not shown
                run.record("FAIL", f"{name}.remove", f"no audio leg on {run.alabel} (--media needs a clip with audio)")
            if not select_op(run, f"{name}.clear", {"op": "selection.clear"}):
                return
            sel = selection(run)
            run.check(f"{name}.clear: nothing selected", sel.get("count") == 0 and not sel.get("entries"), f"{sel}")
        finally:
            if prev is not None:
                restore_selection(run, name, prev)
            u._razor_teardown(run)

    # ------------------------------------------------------------------ reads

    @case("clip reads (speed, selection)", covers=READ_COVERS,
          doc="Read only: query clip.speed of the first clip on the timeline (speed a number, reversed a boolean) and "
              "query selection (count matches its entries, every entry has a track).")
    def case_reads(run):
        name = "clip reads"
        clips = [c for c in run.timeline() if c["end"] > c["start"]]
        if not clips:
            run.record("SKIP", f"{name}: clip.speed", "the active sequence has no clips")
        else:
            c = clips[0]
            got = speed_of(run, c["track"], (c["start"] + c["end"]) / 2)
            if got:
                run.check(f"{name}: clip.speed", isinstance(got.get("speed"), (int, float))
                          and isinstance(got.get("reversed"), bool), f"{view(got)}; linked {len(got.get('linked') or [])}")
        try:
            sel = selection(run)
        except Exception as e:  # noqa: BLE001 - recorded
            run.error(f"{name}: selection", e)
            return
        listed = [e for e in sel.get("entries") or [] if e.get("inSelection")]
        run.check(f"{name}: selection", sel.get("count") == len(listed) and all(e.get("track") for e in listed),
                  f"{sel.get('count')} selected; entries {sel.get('entries')}")
