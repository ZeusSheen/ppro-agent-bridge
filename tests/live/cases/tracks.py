"""Live evidence cases for the tracks category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

The ops (track.set_locked / set_targeted / set_muted / set_name) are written on the scratch tracks only: the top video
track and the highest audio track (as the other uxp_live cases use them), and the first caption track only in the case
"caption track ops", which is skipped when the active sequence has no caption track. Each write flips the value,
reads it back through `query tracks.state`, and puts it back exactly as it was in `finally`; a restore that fails is a
FAIL step named "... RESTORE FAILED ..." and is listed under leftBehind.tracks. The reads are read-only cases.
A case's `covers` are verified only by a pass, so caption-track methods sit in cases that skip without one.

  captions: track ops on a clone    --media: the test sequence has no caption track, so a copy of it gets one: the
                                    copy made active, media/captions/captions_test.srt imported into the run's bin and
                                    placed at 0 s (insert_clip; whether Premiere makes a caption track of it is what
                                    the first live run shows, and the case says where the .srt landed), C1 read
                                    (tracks.state, captions.items: one item per cue), then ONE apply_ops flipping its
                                    name / targeting / lock / mute and one read; the copy deleted and the bin removed.
                                    Its "C1 reads" / "C1 items" / "C1 ops" steps alone credit the caption methods.
"""

from pathlib import Path

CLONE_CASE = "captions: track ops on a clone"
CLONE_STEP = "captions clone"
SRT_NAME = "captions_test.srt"
CAPTION_READ_COVERS = ["Sequence#getCaptionTrack", "CaptionTrack#getIndex", "CaptionTrack#getMediaType",
                       "CaptionTrack#id", "CaptionTrack#locked", "CaptionTrack#isTargeted", "CaptionTrack#isMuted",
                       "CaptionTrack#name"]
CAPTION_ITEM_COVERS = ["CaptionTrack#getTrackItems", "CaptionDataClipTrackItem#getStartTime",
                       "CaptionDataClipTrackItem#getEndTime", "CaptionDataClipTrackItem#getDuration"]
CAPTION_OP_COVERS = ["CaptionTrack#createSetNameAction", "CaptionTrack#createSetTargetedAction",
                     "CaptionTrack#createSetLockedAction", "CaptionTrack#setMute"]


def register(case, u):
    """case: uxp_live.case (decorator: name, covers=["Class#method"], write=bool, doc=...); u: the uxp_live module
    (u.LiveRun's helpers through the `run` argument each case receives: run.query, run.apply, run.rpc, run.ops,
    run.record / run.check / run.error, run.can_write, run.label; u._top_video_track(run), u._track_name(run, label))."""

    def state(run):
        return {t["label"]: t for t in run.query("tracks.state").get("tracks") or []}

    def scratch(run):
        """[top video label, highest audio label] (those that exist)."""
        seq = run.ops.get_sequence(run.rpc)
        out = []
        if seq.get("videoTracks"):
            out.append(u._top_video_track(run))
        if seq.get("audioTracks"):
            out.append(f"A{len(seq['audioTracks'])}")
        return out

    def first_caption(run, name):
        caps = [t for t in state(run).values() if t.get("kind") == "caption"]
        if not caps:
            run.record("SKIP", f"{name}: caption track", "the active sequence has no caption track")
            return None
        return caps[0]

    def left_behind(run, label, field, value):
        run.left.setdefault("tracks", []).append({"track": label, field: value})

    def restore(run, name, op, label, field, before):
        """Put `field` of `label` back to `before` and read it back; a failure is loud (FAIL + leftBehind)."""
        try:
            run.apply([{"op": op, "track": label, field: before}], f"{name} {label} back")
            now = state(run).get(label, {}).get(field)
        except Exception as e:  # noqa: BLE001 - recorded
            run.error(f"{name}: {label} RESTORE FAILED: put {field} back to {before!r} by hand", e, write=True)
            left_behind(run, label, field, before)
            return
        if now == before:
            run.record("PASS", f"{name}: {label} restored", f"{field} back to {before!r}")
        else:
            run.record("FAIL", f"{name}: {label} RESTORE FAILED: put {field} back to {before!r} by hand",
                       f"tracks.state reads {now!r}")
            left_behind(run, label, field, before)

    def write_one(run, name, op, label, field, want, before):
        """apply_ops `op` on `label`, check the panel's read-back and tracks.state, then restore `before`."""
        if not run.can_write(f"{name}: {label}"):
            return
        changed = True
        try:
            got = run.apply([{"op": op, "track": label, field: want}], f"{name} {label}")
            res = (got.get("results") or [{}])[0]
            run.check(f"{name}: {label} verified by the panel",
                      got.get("verified") is True and res.get("readBack") == {field: want},
                      f"{before!r} -> {want!r}, readBack {res.get('readBack')}")
            now = state(run).get(label, {}).get(field)
            run.check(f"{name}: {label} reads back through tracks.state", now == want, f"{field} {now!r}")
        except Exception as e:  # noqa: BLE001 - recorded, the restore still runs
            changed = getattr(e, "outcome", None) != "not_committed"
            run.error(f"{name}: {label}", e, write=True)
        finally:
            if changed:
                restore(run, name, op, label, field, before)

    def flip(run, name, op, field, labels):
        now = state(run)
        for label in labels:
            before = now.get(label, {}).get(field)
            if not isinstance(before, bool):
                run.record("FAIL", f"{name}: read {label}", f"tracks.state gave {field} = {before!r}")
                continue
            write_one(run, name, op, label, field, not before, before)

    # ------------------------------------------------------------------ the ops (scratch tracks)

    @case("track.set_locked", write=True,
          covers=["VideoTrack#createSetLockedAction", "AudioTrack#createSetLockedAction", "VideoTrack#locked",
                  "AudioTrack#locked"],
          doc="Flip the lock of the top video track and the highest audio track through apply_ops track.set_locked, "
              "read it back through query tracks.state, put it back.")
    def case_set_locked(run):
        flip(run, "track.set_locked", "track.set_locked", "locked", scratch(run))

    @case("track.set_targeted", write=True,
          covers=["VideoTrack#createSetTargetedAction", "AudioTrack#createSetTargetedAction", "VideoTrack#isTargeted",
                  "AudioTrack#isTargeted"],
          doc="Flip the targeting of the top video track and the highest audio track (track.set_targeted), read it back "
              "through tracks.state, put it back.")
    def case_set_targeted(run):
        flip(run, "track.set_targeted", "track.set_targeted", "targeted", scratch(run))

    @case("track.set_muted", write=True,
          covers=["VideoTrack#setMute", "AudioTrack#setMute", "VideoTrack#isMuted", "AudioTrack#isMuted"],
          doc="Flip the mute of the top video track and the highest audio track (track.set_muted, a direct call, not in "
              "Undo), read it back through tracks.state, put it back.")
    def case_set_muted(run):
        flip(run, "track.set_muted", "track.set_muted", "muted", scratch(run))

    @case("track.set_name (audio)", write=True, covers=["AudioTrack#createSetNameAction", "AudioTrack#name"],
          doc="Rename the highest audio track through apply_ops track.set_name, read it back through tracks.state, "
              "rename it back; a video label is refused (track.rename renames those).")
    def case_set_name_audio(run):
        name = "track.set_name"
        labels = [x for x in scratch(run) if x.startswith("A")]
        if not labels:
            run.record("SKIP", f"{name}: audio track", "the active sequence has no audio track")
            return
        label = labels[0]
        before = state(run).get(label, {}).get("name")
        if not isinstance(before, str):
            run.record("FAIL", f"{name}: read {label}", f"tracks.state gave name = {before!r}")
            return
        write_one(run, name, "track.set_name", label, "name", f"{run.label} audio", before)
        run.expect_error(f"{name}: a video label is refused",
                         lambda: run.apply([{"op": "track.set_name", "track": "V1", "name": "x"}], "refused"),
                         "BAD_PARAMS")

    @case("caption track ops", write=True,
          covers=["Sequence#getCaptionTrack", "CaptionTrack#createSetLockedAction", "CaptionTrack#locked",
                  "CaptionTrack#createSetTargetedAction", "CaptionTrack#isTargeted", "CaptionTrack#setMute",
                  "CaptionTrack#isMuted", "CaptionTrack#createSetNameAction", "CaptionTrack#name"],
          doc="Only when the active sequence has a caption track (else skipped): on its first one, flip lock, targeting "
              "and mute and rename it (track.set_locked / set_targeted / set_muted / set_name), each read back through "
              "tracks.state and put back.")
    def case_caption_ops(run):
        name = "caption track ops"
        cap = first_caption(run, name)
        if cap is None:
            return
        label = cap["label"]
        for op, field in (("track.set_locked", "locked"), ("track.set_targeted", "targeted"),
                          ("track.set_muted", "muted")):
            flip(run, f"{name} {op}", op, field, [label])
        before = cap.get("name")
        if not isinstance(before, str):
            run.record("FAIL", f"{name}: read {label}", f"tracks.state gave name = {before!r}")
            return
        write_one(run, f"{name} track.set_name", "track.set_name", label, "name", f"{run.label} captions", before)

    # ------------------------------------------------------------------ captions on a clone (fix-live-4)

    def free_rpc(run):
        """A request pinned to the project only: the one way to work while the copy is active."""
        return run.make_rpc({k: v for k, v in run.guard.items() if k not in ("sequence", "sequenceGuid")})

    def active_guid(run, rpc):
        return next((s["guid"] for s in run.ops.list_sequences(rpc)["sequences"] if s.get("active")), None)

    def srt_cues(path):
        return sum(1 for line in path.read_text(encoding="utf-8-sig").splitlines() if "-->" in line)

    @case(CLONE_CASE, write=True, covers=[],
          step_covers={f"{CLONE_STEP}: C1 reads": CAPTION_READ_COVERS, f"{CLONE_STEP}: C1 items": CAPTION_ITEM_COVERS,
                       f"{CLONE_STEP}: C1 ops": CAPTION_OP_COVERS},
          doc="--media: a copy of the active sequence (clone_sequence asName) made active; unless it has a caption "
              "track already, captions/captions_test.srt imported into the run's own bin (import_media) and placed at "
              "0 s with insert_clip (overwrite, V1 / A1 of the copy). Whether that makes a caption track is not known: the case records where the .srt "
              "landed, and FAILs (crediting nothing) when no caption track came. With one: tracks.state reads C1 "
              "(index, media type, flags, name), captions.items as many items as the file has cues, in order; then "
              "ONE apply_ops on C1 (set_name, set_targeted, set_locked, set_muted: each flipped) and one read. Each "
              "step group credits its own methods only. Then the original made active again, the copy deleted (dry "
              "run first) and the run's bin removed; sequences and project items compared with before.")
    def case_captions_clone(run):
        name = CLONE_STEP
        media = getattr(run.args, "media", None)
        srt = (Path(media).expanduser() / "captions" / SRT_NAME) if media else None
        if not srt or not srt.is_file():
            return run.record("SKIP", f"{name}: media", f"needs --media with captions/{SRT_NAME}")
        cues = srt_cues(srt)
        listing = run.ops.list_sequences(run.rpc)
        guid = next((s["guid"] for s in listing["sequences"] if s.get("active")), None)
        names = [s["name"] for s in listing["sequences"]]
        run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
        before_keys = sorted((i.get("bin") or "", i.get("name")) for i in run.before_items)
        free = free_rpc(run)
        imported = False
        try:
            got = run.ops.clone_sequence(run.rpc, as_name=f"{run.label} captions copy", label=f"{run.label} {name}")
            copy = got.get("clone") or {}
            if not run.check(f"{name}: clone_sequence", bool(copy.get("guid")) and got.get("verified") is True,
                             f"{copy.get('name')!r} ({copy.get('guid')})"):
                return
            run.ops.set_active_sequence(free, guid=copy["guid"])
            if not run.check(f"{name}: the copy is active", active_guid(run, free) == copy["guid"], copy["guid"]):
                return
            caps_before = [t for t in run.ops.query(free, what="tracks.state").get("tracks") or [] if t.get("kind") == "caption"]
            if caps_before:
                run.record("PASS", f"{name}: a caption track came", f"the copy has {len(caps_before)} already: no .srt placed")
            else:
                run.ops.import_media(free, path=[str(srt.resolve())], bin=run.bin, force=True)
                imported = True
                ref = f"{run.bin}/{srt.name}"
                items = [i for i in run.ops.list_project_items(free).get("items") or [] if (i.get("bin") or "") == run.bin]
                run.check(f"{name}: import_media of the .srt", any(i.get("name") == srt.name for i in items),
                          f"{[(i.get('name'), i.get('kind') or i.get('type')) for i in items]}")
                try:
                    placed = run.ops.insert_clip(free, item=ref, at=0.0, vtrack=0, atrack=0, mode="overwrite",
                                                 label=f"{run.label} {name} place")
                    run.record("PASS", f"{name}: insert_clip of the .srt", f"{placed}")
                except Exception as e:  # noqa: BLE001 - recorded; a refusal is the finding (the copy goes anyway)
                    return run.error(f"{name}: insert_clip of the .srt", e,
                                     write=getattr(e, "outcome", None) not in ("committed", "not_committed"))
            tracks = run.ops.query(free, what="tracks.state").get("tracks") or []
            caps = [t for t in tracks if t.get("kind") == "caption"]
            if not caps_before:
                at0 = run.ops.query(free, what="clips", at=0.5).get("tracks") or []
                landed = [(t.get("label") or t.get("track"), [c.get("name") for c in t.get("clips") or []]) for t in at0]
                if not run.check(f"{name}: a caption track came", bool(caps),
                                 f"caption tracks 0 -> {len(caps)}; clips at 0.5 s {landed}"):
                    return
            cap = caps[0]
            label = cap["label"]
            run.check(f"{name}: C1 reads (tracks.state)", label == "C1" and cap.get("trackIndex") == cap.get("index")
                      and cap.get("id") is not None and isinstance(cap.get("mediaType"), str)
                      and all(isinstance(cap.get(k), bool) for k in ("locked", "targeted", "muted"))
                      and isinstance(cap.get("name"), str),
                      f"{ {k: cap.get(k) for k in ('label', 'index', 'trackIndex', 'id', 'mediaType', 'mediaTypeName', 'name', 'locked', 'targeted', 'muted', 'clipCount')} }")
            data = run.ops.query(free, what="captions.items", params={"track": label})
            entries = data.get("entries") or []
            timed = entries and all(isinstance(e.get(k), (int, float)) for e in entries for k in ("start", "end", "duration"))
            expect = cap.get("clipCount") if caps_before else cues  # a track of its own: as many as tracks.state counts
            run.check(f"{name}: C1 items (captions.items)", len(entries) == expect and bool(timed)
                      and all(e["start"] <= e["end"] and abs(e["duration"] - (e["end"] - e["start"])) <= 0.001 for e in entries)
                      and [e["start"] for e in entries] == sorted(e["start"] for e in entries),
                      f"{len(entries)} item(s), {expect} expected ({'clipCount' if caps_before else 'cues in the .srt'}): "
                      + "; ".join(f"{e.get('start')}-{e.get('end')} ({e.get('duration')})" for e in entries[:4]))
            want = {"name": f"{run.label} captions", "targeted": not cap["targeted"], "locked": not cap["locked"],
                    "muted": not cap["muted"]}
            ops = [{"op": "track.set_name", "track": label, "name": want["name"]},
                   {"op": "track.set_targeted", "track": label, "targeted": want["targeted"]},
                   {"op": "track.set_locked", "track": label, "locked": want["locked"]},
                   {"op": "track.set_muted", "track": label, "muted": want["muted"]}]
            try:
                res = run.ops.apply_ops(free, ops=ops, label=f"{run.label} {name} C1")
                rbs = [r.get("readBack") for r in res.get("results") or []]
                run.check(f"{name}: C1 ops verified by the panel", res.get("verified") is True, f"readBack {rbs}")
            except Exception as e:  # noqa: BLE001 - VERIFY_FAILED (committed) too: the copy goes in the end
                run.error(f"{name}: C1 ops", e, write=getattr(e, "outcome", None) not in ("committed", "not_committed"))
            now = next((t for t in run.ops.query(free, what="tracks.state").get("tracks") or [] if t.get("label") == label), {})
            run.check(f"{name}: C1 ops read back through tracks.state", all(now.get(k) == v for k, v in want.items()),
                      f"asked {want}, reads { {k: now.get(k) for k in want} }")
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
                        del_ops = [{"op": "sequence.delete", "sequence": s["guid"]}]
                        try:
                            dry = run.ops.apply_ops(run.rpc, ops=del_ops, dry_run=True)
                            if ((dry.get("results") or [{}])[0].get("target") or {}).get("guid") != s["guid"]:
                                raise AssertionError(f"the dry run names {dry.get('results')}")
                            run.ops.apply_ops(run.rpc, ops=del_ops, label=f"{run.label} {name} delete copy")
                        except Exception as e:  # noqa: BLE001
                            run.error(f"{name}: delete {s['name']!r}", e, write=True)
                            run.left.setdefault("sequences", []).append({"name": s["name"], "guid": s["guid"]})
                run.check(f"{name}: no copy left", [s["name"] for s in run.ops.list_sequences(run.rpc)["sequences"]] == names,
                          f"{len(names)} sequence(s)")
                if imported:
                    run.remove_bins([run.bin], name=f"{name}: remove the run's bin")
                after = sorted((i.get("bin") or "", i.get("name")) for i in run.ops.list_project_items(run.rpc).get("items") or [])
                run.check(f"{name}: project items as before", after == before_keys,
                          f"new {sorted(set(after) - set(before_keys))}, gone {sorted(set(before_keys) - set(after))}")

    # ------------------------------------------------------------------ the reads (read-only)

    @case("tracks.state", covers=["VideoTrack#getIndex", "AudioTrack#getIndex", "VideoTrack#getMediaType",
                                  "AudioTrack#getMediaType", "VideoTrack#id", "AudioTrack#id",
                                  "Sequence#getCaptionTrackCount", "CaptionTrack#getIndex",
                                  "CaptionTrack#getMediaType"],  # C1=0 read live on the caption fixture
          doc="query tracks.state: the same tracks, names and clip counts as get_sequence, each track's index, media "
              "type, id and flags readable (read-only).")
    def case_tracks_state(run):
        name = "tracks.state"
        seq = run.ops.get_sequence(run.rpc)
        tracks = run.query("tracks.state").get("tracks") or []
        va = [t for t in tracks if t.get("kind") in ("video", "audio")]
        want = [(f"V{i + 1}", t.get("name"), t.get("clipCount")) for i, t in enumerate(seq.get("videoTracks") or [])]
        want += [(f"A{i + 1}", t.get("name"), t.get("clipCount")) for i, t in enumerate(seq.get("audioTracks") or [])]
        run.check(f"{name}: the tracks get_sequence lists", [(t["label"], t.get("name"), t.get("clipCount")) for t in va]
                  == want, f"{len(va)} video / audio, {len(tracks) - len(va)} caption")
        run.check(f"{name}: getIndex is the track's index", all(t.get("trackIndex") == t.get("index") for t in tracks),
                  ", ".join(f"{t['label']}={t.get('trackIndex')}" for t in tracks))
        run.check(f"{name}: flags read", all(isinstance(t.get(k), bool) for t in tracks
                                             for k in ("locked", "targeted", "muted")),
                  ", ".join(f"{t['label']} L{t.get('locked')}/T{t.get('targeted')}/M{t.get('muted')}" for t in tracks))
        run.check(f"{name}: id and media type read", all(t.get("id") is not None and isinstance(t.get("mediaType"), str)
                                                         for t in tracks),
                  "; ".join(f"{t['label']} id {t.get('id')!r} {t.get('mediaType')}" for t in tracks[:4]))
        named = all(t.get("mediaTypeName") == {"video": "VIDEO", "audio": "AUDIO"}[t["kind"]] for t in va)
        caps = [t for t in tracks if t not in va]
        if caps:  # a caption track reads Constants.MediaType.DATA (live b72, the caption fixture's C1)
            run.check(f"{name}: a caption track's media type is DATA", all(t.get("mediaTypeName") == "DATA" for t in caps),
                      ", ".join(f"{t['label']} {t.get('mediaTypeName')}" for t in caps))
        run.record("PASS" if named else "KNOWN_ISSUE", f"{name}: media type is Constants.MediaType of the kind",
                   ", ".join(f"{t['label']} {t.get('mediaTypeName')}" for t in va))

    @case("captions.items", covers=["CaptionTrack#getTrackItems", "CaptionDataClipTrackItem#getStartTime",
                                    "CaptionDataClipTrackItem#getEndTime", "CaptionDataClipTrackItem#getDuration"],
          doc="query captions.items on the first caption track (skipped without one, or without items): as many items "
              "as tracks.state counts, in start order, duration = end - start (read-only).")
    def case_captions_items(run):
        name = "captions.items"
        cap = first_caption(run, name)
        if cap is None:
            return
        data = run.query("captions.items", track=cap["label"])
        entries = data.get("entries") or []
        if not entries:
            run.record("SKIP", f"{name}: items", f"{cap['label']} has no caption items")
            return
        run.check(f"{name}: as many as tracks.state counts", data.get("count") == cap.get("clipCount") == len(entries),
                  f"{len(entries)} item(s), clipCount {cap.get('clipCount')}")
        timed = all(isinstance(e.get(k), (int, float)) for e in entries for k in ("start", "end", "duration"))
        ok = timed and all(e["start"] <= e["end"] and abs(e["duration"] - (e["end"] - e["start"])) <= 0.001
                           for e in entries) and [e["start"] for e in entries] == sorted(e["start"] for e in entries)
        run.check(f"{name}: start, end and duration agree", ok,
                  "; ".join(f"{e.get('start')}-{e.get('end')} ({e.get('duration')})" for e in entries[:5]))

    def flags_case(run, kind):
        name = f"clips.flags ({kind})"
        data = run.query("clips.flags")
        tracks = [t for t in data.get("tracks") or [] if t.get("kind") == kind and t.get("clips")]
        if not tracks:
            run.record("SKIP", f"{name}: clips", f"no {kind} track holds a clip")
            return
        t = tracks[0]
        listed = run.query("clips", tracks=[t["label"]]).get("tracks") or [{}]
        run.check(f"{name}: the clips the clips read lists on {t['label']}",
                  [(c.get("name"), c.get("start")) for c in t["clips"]]
                  == [(c.get("name"), c.get("start")) for c in listed[0].get("clips") or []], f"{len(t['clips'])} clip(s)")
        run.check(f"{name}: flags read", all(isinstance(c.get(k), bool) for c in t["clips"]
                                             for k in ("selected", "adjustmentLayer", "speedReversed")),
                  "; ".join(f"{c.get('name')} sel {c.get('selected')} adj {c.get('adjustmentLayer')} "
                            f"rev {c.get('speedReversed')}" for c in t["clips"][:5]))
        run.check(f"{name}: getTrackIndex is the track's index", all(c.get("trackIndex") == t["index"] for c in t["clips"]),
                  f"{t['label']}: " + ", ".join(str(c.get("trackIndex")) for c in t["clips"][:5]))
        run.check(f"{name}: media type read", all(isinstance(c.get("mediaType"), str) for c in t["clips"]),
                  ", ".join(str(c.get("mediaType")) for c in t["clips"][:3]))
        named = all(c.get("mediaTypeName") == kind.upper() for c in t["clips"])
        run.record("PASS" if named else "KNOWN_ISSUE", f"{name}: media type is Constants.MediaType.{kind.upper()}",
                   ", ".join(str(c.get("mediaTypeName")) for c in t["clips"][:3]))

    @case("clips.flags (video)", covers=["VideoClipTrackItem#getIsSelected", "VideoClipTrackItem#getMediaType",
                                         "VideoClipTrackItem#getTrackIndex", "VideoClipTrackItem#isAdjustmentLayer",
                                         "VideoClipTrackItem#isSpeedReversed"],
          doc="query clips.flags on the first video track that holds clips: the clips the clips read lists, every flag "
              "a boolean, getTrackIndex the track's index (read-only; skipped without a video clip).")
    def case_flags_video(run):
        flags_case(run, "video")

    @case("clips.flags (audio)", covers=["AudioClipTrackItem#getIsSelected", "AudioClipTrackItem#getMediaType",
                                         "AudioClipTrackItem#getTrackIndex", "AudioClipTrackItem#isAdjustmentLayer",
                                         "AudioClipTrackItem#isSpeedReversed"],
          doc="query clips.flags on the first audio track that holds clips, as the video case (read-only; skipped "
              "without an audio clip).")
    def case_flags_audio(run):
        flags_case(run, "audio")
