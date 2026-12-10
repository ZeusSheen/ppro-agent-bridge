"""Live evidence cases for the export category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

Every file a case renders goes into the run's report folder (run.out) under a name with the run id, is checked with
ffprobe and deleted again; nothing is ever written over. Renders are short: two seconds of the test media or of the
test sequence, or the whole test media file (make_media.py's broll_audio.mp4, about six seconds). The preset is the
H.264 "Match Source" one export_video would pick (ppro_bridge.presets.discover("h264")). The encodes go through
Adobe Media Encoder (EncoderManager): those cases are skipped when app.info says it is not installed.

  export reads                      app.info (AE / AME / workspaces), app.preference, time.convert at 25 fps: every row
                                    ok and the arithmetic consistent (1.5 s = 00:00:01:12, frame 37 = 1.48 s, ...)
  export: extension of a preset     export.extension with the H.264 preset: an mp4 extension
  export: encode a 2-second range   --media: export.encode_file of broll_audio.mp4 1-3 s (dry run first); waits for
                                    Media Encoder's file, ffprobe ~2 s; if not, the other workArea numbers (0, 2) are
                                    tried and the one that gives 2 s recorded; every file deleted
  export: encode a project item     --media: the file imported into the run's own bin, export.encode_item of it whole,
                                    ffprobe ~ the file's length, file deleted, bin removed (remove_bins, dry run first)
  export: encode a sequence item    the active sequence's own project item, export.encode_item of it whole with the
                                    preset path written with FORWARD slashes (dry run first); Media Encoder's file
                                    awaited, ffprobe ~ the sequence's length WITH a picture, deleted
  export: launch the encoder        export.launch_encoder alone (Media Encoder may already run): its answer true; no
                                    queue, no batch
  export: queue, launch, batch      RISKY (--case + --risky only): export.launch_encoder, an encode queued with startNow false, export.batch_start;
                                    the file appears, ~2 s, deleted. CAUTION: the batch starts every job waiting in
                                    Media Encoder's queue, the user's own too
  export: XMP switches              embedded + sidecar on, then embedded on / sidecar off: Adobe documents no default
                                    and no getter reads them, so "put back" is an assumed default (embedded only)
  export: render a work area        the sequence's work area set to two seconds (workarea.set), export.sequence_area
                                    work_area, the export job awaited, ffprobe ~2 s (the whole sequence's length means
                                    the area was ignored), file deleted, the work area put back
  workspace                         only with PAB_LIVE_WORKSPACE naming the workspace Premiere shows now (no getter
                                    reads it): another one loaded, then that one again, each with an events.watch in
                                    the same request whose WorkspaceEvent is the read-back
  app: preference                   SHOW_QUICKSTART_DIALOG flipped for the session only (persistent false), read back,
                                    put back to the value read first
  export: AAF, every option        only when --case names it (Premiere may hold a modal "AAF export log" until someone
                                    clicks OK): a plain copy of the active sequence made active, its in / out set to
                                    1-3 s (the AAF only when that reads back; the in / out step credits the Sequence
                                    in / out methods, the AAF steps the AAF ones), export_aaf into a folder of its own
                                    in the report folder with every
                                    AAFExportOptions setter at a non-default value (video mixdown with the H.264
                                    preset); the .aaf there and not empty, every option read back as sent; the folder
                                    deleted, the original sequence active again, the copy deleted (dry run first)
  media cache: purge                only when --case names it: purgeMediaCache deletes Premiere's media cache files
  source monitor                    the first footage item opened, playhead to 1 s, play, play(0), closed; the clip the Source
                                    Monitor showed before is opened again when its name is unique in the project
"""

import os
import shutil
import time
from pathlib import Path

READ_COVERS = ["Utils#isAEInstalled", "EncoderManager#isAMEInstalled", "WorkspacesManager#getManager",
               "WorkspacesManager#getWorkspaceIDs",
               "AppPreference#getValue", "FrameRate#createWithValue", "TickTime#timecodeToTime",
               "TickTime#timeToTimecode", "TickTime#alignToFrame", "TickTime#alignToNearestFrame",
               "TickTime#createWithFrameAndFrameRate", "TickTime#multiply", "TickTime#divide", "TickTime#subtract",
               "TickTime#createWithTicks", "TickTime#add", "Guid#fromString", "Guid#toString"]
AAF_CASE = "export: AAF, every option"
AAF_OPTIONS = {  # export_aaf keyword -> (the panel's param, the value sent: none of them Premiere's default as mocked)
    "embed_audio": ("embedAudio", True), "audio_format": ("audioFormat", "aiff"), "sample_rate": ("sampleRate", 44100),
    "bits_per_sample": ("bitsPerSample", 24), "handle_frames": ("handleFrames", 12), "trim_sources": ("trimSources", True),
    "render_audio_effects": ("renderAudioEffects", True), "explode_to_mono": ("explodeToMono", True),
    "interleave_without_effects": ("interleaveWithoutEffects", True),
    "preserve_parent_folder": ("preserveParentFolder", True), "mixdown_video": ("mixdownVideo", True)}
AAF_COVERS = ["ProjectConverter#exportAAF"] + [f"AAFExportOptions#set{k[0].upper()}{k[1:]}" for k in (
    "embedAudio", "audioFileFormat", "sampleRate", "bitsPerSample", "handleFrames", "trimSources", "renderAudioEffects",
    "explodeToMono", "interleaveWithoutEffects", "preserveParentFolder", "mixdownVideo", "videoMixdownPresetPath")]
AAF_STEP = "export_aaf options"  # its steps: "<AAF_STEP>: in / out ..." and "<AAF_STEP>: AAF ..." credit their own covers
IN_OUT_COVERS = ["Sequence#createSetInPointAction", "Sequence#createSetOutPointAction", "Sequence#getInPoint",
                 "Sequence#getOutPoint"]
FILE_WAIT_S = 300   # Media Encoder may have to start first
JOB_WAIT_S = 180
TOL_S = 0.25        # a rendered length against the one asked
PURGE_CASE = "media cache: purge (explicit --case only)"
LAUNCH_CASE = "export: launch the encoder"
WORKSPACE_WATCH_S = 3  # the events.watch after a workspace.load in the same request
LAUNCH_RETRY_S = 10  # a launchEncoder answer still pending after the op's 3 s is asked again this much later


def register(case, u):
    """case: uxp_live.case (decorator: name, covers=["Class#method"], write=bool, doc=...); u: the uxp_live module
    (u.LiveRun's helpers through the `run` argument each case receives: run.query, run.apply, run.rpc, run.ops,
    run.record / run.check / run.error, run.can_write, run.label; u._top_video_track(run), u._track_name(run, label))."""

    # ------------------------------------------------------------------ helpers

    def apply(run, name, ops, refused_ok=False):
        """apply_ops; the reply, or None (recorded). Checks the panel's own verified and that every op was direct.
        refused_ok: a call whose argument list is not measured (encodes, the area render) may be refused by Premiere
        (TRANSACTION_FAILED: it threw or returned false, so nothing was queued or rendered); that is a FAIL of the
        case but not an uncertain write, so it does not stop the other write cases."""
        try:
            got = run.apply(ops, name)
        except Exception as e:  # noqa: BLE001 - VERIFY_FAILED and the rest are recorded
            refused = refused_ok and getattr(e, "code", None) == "TRANSACTION_FAILED"
            run.error(name, e, write=not refused)
            return None
        rbs = [r.get("readBack") for r in got.get("results") or []]
        run.check(f"{name}: verified by the panel", got.get("verified") is True
                  and got.get("notUndoable") == [o["op"] for o in ops], f"readBack {rbs}")
        return got

    def dry(run, name, ops, look=lambda: None):
        try:
            before = look()
            reply = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
            same = look() == before
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: dry run", e)
            return False
        return run.check(f"{name}: dry run changes nothing", reply.get("dryRun") is True and same,
                         f"after {[r.get('after') for r in reply.get('results') or []]}")

    def rows(run, what, **params):
        return {e["name"]: e for e in run.query(what, **params).get("entries") or []}

    def video_preset():
        """The H.264 Match Source preset export_video would pick (presets.discover), or None."""
        from ppro_bridge import presets
        found = presets.discover("h264")["presets"]
        for want in ("match source - high bitrate", "match source - adaptive high bitrate", "match source"):
            hits = [p for p in found if want in p["name"].lower()]
            if hits:
                return hits[0]["path"]
        return None

    def media_file(run, name):
        media = getattr(run.args, "media", None)
        if not media:
            run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA} (tests/live/make_media.py)")
            return None
        path = (Path(media).expanduser() / u.RAZOR_MEDIA).resolve()
        if not path.is_file():
            run.record("FAIL", f"{name}: media", f"{path} not found")
            return None
        return path

    def ame_ready(run, name):
        try:
            got = rows(run, "app.info").get("isAMEInstalled") or {}
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: app.info", e)
            return False
        if got.get("value") is False:
            run.record("SKIP", f"{name}: Media Encoder", "app.info: isAMEInstalled false")
            return False
        return True

    def preset_or_skip(run, name):
        preset = video_preset()
        if not preset:
            run.record("SKIP", f"{name}: preset", "no H.264 Match Source preset found (list_presets --format h264)")
        return preset

    def out_path(run, tag):
        return run.out / f"pab_live_{tag}_{run.run_id}.mp4"

    def wait_file(run, name, path, timeout=FILE_WAIT_S):
        """The file once it exists and stopped growing (two equal sizes 2 s apart), else None (recorded)."""
        deadline, last = time.monotonic() + timeout, None
        while time.monotonic() < deadline:
            size = path.stat().st_size if path.is_file() else None
            if size and size == last:
                return path
            last = size
            time.sleep(2)
        run.record("FAIL", f"{name}: file", f"no finished file at {path} after {timeout} s")
        return None

    def check_length(run, name, path, want):
        """ffprobe: the length asked (within TOL_S) AND a video stream: an audio-only file is a FAIL (10 Dec 2026: a
        preset path with forward slashes gave Premiere's encoder an .aac and nothing else)."""
        info = run.media.probe_media(str(path))
        got = info.get("duration")
        # the fake panel (ping modules "fake") renders a silent WAV whatever the preset: no picture to ask for there
        picture = (isinstance(info.get("width"), int) and info["width"] > 0) or run.ping.get("modules") == "fake"
        return run.check(f"{name}: ffprobe length and picture",
                         isinstance(got, (int, float)) and abs(got - want) <= TOL_S and picture,
                         f"{got} s, asked {want:.3f} s; {info.get('width')}x{info.get('height')}"
                         f"{'' if picture else ' (no video stream)'}", probe=info)

    def delete(run, name, *paths):
        gone = []
        for p in paths:
            for cand in (p, p.with_suffix(".xmp"), Path(str(p) + ".xmp")):
                try:
                    if cand.is_file():
                        cand.unlink()
                        gone.append(cand.name)
                except OSError as e:
                    run.left.setdefault("files", []).append(str(cand))
                    run.record("FAIL", f"{name}: delete", f"{cand}: {e}")
        run.check(f"{name}: output deleted", not any(p.exists() for p in paths), ", ".join(gone) or "nothing there")

    # ------------------------------------------------------------------ reads

    @case("export reads: extension, app info, preference, time helpers", covers=READ_COVERS,
          doc="app.info (AE / AME / workspaces; the current workspace absent), app.preference SHOW_QUICKSTART_DIALOG "
              "and UNDO_MAX_LEVELS, time.convert at 25 fps from 1.5 s and back from its timecode: every row ok, "
              "1.5 s = 00:00:01:12, alignToFrame 1.48, nearest 1.52, frame 37, its start 1.48, x2 3.0, /2 0.75, "
              "offset 0.02, the guid round trip the same. Reads only.")
    def case_reads(run):
        name = "export reads"
        info = rows(run, "app.info")
        run.check(f"{name}: app.info", all(info.get(k, {}).get("status") == "ok" for k in ("isAEInstalled", "isAMEInstalled", "workspaces"))
                  and isinstance(info["workspaces"]["value"], list) and len(info["workspaces"]["value"]) > 0,
                  f"{ {k: (v.get('status'), v.get('value')) for k, v in info.items()} }")
        for key in ("SHOW_QUICKSTART_DIALOG", "UNDO_MAX_LEVELS"):
            got = rows(run, "app.preference", key=key).get(key) or {}
            run.check(f"{name}: app.preference {key}", got.get("status") == "ok", f"{got}")
        t = rows(run, "time.convert", seconds=1.5, frameRate=25, display="FPS_25")
        sec = lambda k: ((t.get(k) or {}).get("value") or {}).get("seconds")  # noqa: E731
        near = lambda a, b: isinstance(a, (int, float)) and abs(a - b) <= 1e-4  # noqa: E731
        ok = (all(r.get("status") == "ok" for r in t.values()) and (t.get("timecode") or {}).get("value") == "00:00:01:12"
              and near(sec("alignToFrame"), 1.48) and near(sec("alignToNearestFrame"), 1.52)
              and (t.get("frame") or {}).get("value") == 37 and near(sec("createWithFrameAndFrameRate"), 1.48)
              and near(sec("multiply"), 3.0) and near(sec("divide"), 0.75) and near(sec("subtract"), 0.02)
              and ((t.get("guid") or {}).get("value") or {}).get("same") is True)
        ok = ok and near(sec("createWithTicks"), 1.5) and near(sec("add"), 2.98)
        run.check(f"{name}: time.convert from seconds", ok, f"{ {k: (v.get('status'), v.get('value')) for k, v in t.items()} }")
        back = rows(run, "time.convert", timecode="00:00:01:12", frameRate=25, display="FPS_25")
        run.check(f"{name}: time.convert from timecode", (back.get("time") or {}).get("status") == "ok"
                  and near(((back.get("time") or {}).get("value") or {}).get("seconds"), 1.48), f"{back.get('time')}")

    @case("export: extension of a preset", covers=["EncoderManager#getExportFileExtension"],
          doc="export.extension with the H.264 Match Source preset (the one export_video picks): status ok and an mp4 "
              "extension. Reads only.")
    def case_extension(run):
        name = "export.extension"
        preset = preset_or_skip(run, name)
        if not preset:
            return
        got = rows(run, "export.extension", presetPath=preset).get("extension") or {}
        run.check(name, got.get("status") == "ok" and "mp4" in str(got.get("value")).lower(), f"{got}; {Path(preset).name}")

    # ------------------------------------------------------------------ Media Encoder

    @case("export: encode a 2-second range of a test file (AME)", covers=["EncoderManager#encodeFile"], write=True,
          doc="--media: export.encode_file of broll_audio.mp4 from 1 s to 3 s with the H.264 preset into the report "
              "folder (dry run first: no file); Media Encoder's file awaited, ffprobe ~2 s; if not, workAreaValue 0 and 2 are "
              "tried and the number that gives 2 s recorded; every file deleted.")
    def case_encode_file(run):
        name = "export.encode_file"
        src = media_file(run, name)
        preset = src and preset_or_skip(run, name)
        if not preset or not ame_ready(run, name):
            return
        out = out_path(run, "encode_file")
        op = {"op": "export.encode_file", "path": str(src), "presetPath": preset, "outputPath": str(out),
              "inSeconds": 1.0, "outSeconds": 3.0}
        outs = [out]
        try:
            if not dry(run, name, [op], lambda: out.exists()):
                return
            if not (apply(run, name, [op], refused_ok=True) and wait_file(run, name, out)):
                return
            got = run.media.probe_media(str(out)).get("duration")
            if check_length(run, name, out, 2.0):
                return run.record("PASS", f"{name}: workArea value for in / out", "1 (the panel's default) gave 2 s")
            # live b72: Constants.ExportArea IN_TO_OUT (0) encoded the whole file; try the other numbers, record the one
            # that gives two seconds (the panel's ENCODE_AREAS is the table to change)
            lengths = {1: got}
            for value in (0, 2):
                extra = out_path(run, f"encode_file_wa{value}")
                outs.append(extra)
                trial = dict(op, outputPath=str(extra), workAreaValue=value)
                if apply(run, f"{name}: workAreaValue {value}", [trial], refused_ok=True) and wait_file(run, name, extra):
                    lengths[value] = run.media.probe_media(str(extra)).get("duration")
            good = [v for v, d in lengths.items() if isinstance(d, (int, float)) and abs(d - 2.0) <= TOL_S]
            run.check(f"{name}: workArea value for in / out", bool(good),
                      f"lengths by value {lengths}; 2 s with {good or 'none'}")
        finally:
            delete(run, name, *outs)

    @case("export: encode a project item (AME)", covers=["EncoderManager#encodeProjectItem"], write=True,
          doc="--media: broll_audio.mp4 imported into the run's own bin, export.encode_item of it whole (workArea full) "
              "into the report folder; the file awaited, ffprobe ~ the media's length, deleted; the bin removed "
              "(remove_bins: dry run first).")
    def case_encode_item(run):
        name = "export.encode_item"
        src = media_file(run, name)
        preset = src and preset_or_skip(run, name)
        if not preset or not ame_ready(run, name):
            return
        out = out_path(run, "encode_item")
        imported = False
        try:
            run.ops.import_media(run.rpc, path=[str(src)], bin=run.bin)
            imported = True
            item = f"{run.bin}/{src.name}"
            op = {"op": "export.encode_item", "item": item, "presetPath": preset, "outputPath": str(out)}
            if dry(run, name, [op], lambda: out.exists()) and apply(run, name, [op], refused_ok=True)                     and wait_file(run, name, out):
                check_length(run, name, out, run.media.probe_media(str(src)).get("duration") or 0.0)
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            delete(run, name, out)
            if imported:
                run.remove_bins([run.bin], name=f"{name}: remove the run's bin")

    @case("export: encode a sequence item (AME)", covers=["EncoderManager#encodeProjectItem"], write=True,
          doc="The active sequence's own project item (list_project_items, a unique name), export.encode_item of it "
              "whole (workArea full; in_out does not take the sequence's in / out: 27.1 b72 rendered the whole "
              "sequence) with the H.264 preset path written with forward slashes (the panel must send it with "
              "backslashes: on 10 Dec 2026 such a path gave an .aac only), dry run first; the file awaited, ffprobe "
              "~ the sequence's length WITH a video stream, deleted. The sequence is not changed.")
    def case_encode_sequence(run):
        name = "export.encode_item sequence"
        preset = preset_or_skip(run, name)
        if not preset or not ame_ready(run, name):
            return
        out = out_path(run, "encode_seq")
        seq = run.ops.get_sequence(run.rpc)
        hits = [e for e in run.rpc("list_project_items", {}).get("items") or [] if e.get("name") == seq.get("name")]
        if len(hits) != 1:
            run.record("SKIP", f"{name}: item", f"{len(hits)} project items named {seq.get('name')!r} (list_project_items)")
            return
        item = "/".join(x for x in (hits[0].get("bin"), hits[0]["name"]) if x)
        try:
            op = {"op": "export.encode_item", "item": item, "presetPath": preset.replace("\\", "/"), "outputPath": str(out)}
            if dry(run, name, [op], lambda: out.exists()) and apply(run, name, [op], refused_ok=True)                     and wait_file(run, name, out):
                check_length(run, name, out, seq.get("durationSeconds") or 0.0)
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            delete(run, name, out)

    # fix-live-7: launchEncoder on its own (the batch case below is risky-only): nothing queued, no batch started
    @case(LAUNCH_CASE, covers=["EncoderManager#launchEncoder"], write=True,
          doc="export.launch_encoder only (Media Encoder may already be running: that is fine); its answer must be "
              "true (readBack.returned). An answer still pending after the op's 3 s (a cold start) is asked once more "
              f"after {LAUNCH_RETRY_S:g} s. Nothing is queued and no batch is started.")
    def case_launch(run):
        name = "export.launch_encoder"
        if not ame_ready(run, name):
            return
        rb = {}
        for attempt in (1, 2):
            got = apply(run, f"{name}{'' if attempt == 1 else ' (again)'}", [{"op": "export.launch_encoder"}])
            if not got:
                return
            rb = (got.get("results") or [{}])[0].get("readBack") or {}
            if rb.get("state") != "pending":
                break
            time.sleep(LAUNCH_RETRY_S)
        run.check(f"{name}: returned true", rb.get("state") == "returned" and rb.get("returned") is True, f"{rb}")

    # risky (explicit --case + --risky only): on 10 Dec the batch also rendered a job an earlier experiment had queued,
    # into Media Encoder's last output folder (the user's job tree); it starts whatever is waiting in the user's queue
    @case("export: queue, launch the encoder, start the batch (AME)",
          covers=["EncoderManager#launchEncoder", "EncoderManager#startBatchEncode"], write=True, risky=True,
          doc="--media: export.launch_encoder, then export.encode_file 1-3 s with startNow false, then "
              "export.batch_start; the file appears, ffprobe ~2 s, deleted. CAUTION: the batch also starts any job the "
              "user left waiting in Media Encoder's queue.")
    def case_batch(run):
        name = "export batch"
        src = media_file(run, name)
        preset = src and preset_or_skip(run, name)
        if not preset or not ame_ready(run, name):
            return
        out = out_path(run, "batch")
        try:
            if not apply(run, f"{name}: launch_encoder", [{"op": "export.launch_encoder"}]):
                return
            op = {"op": "export.encode_file", "path": str(src), "presetPath": preset, "outputPath": str(out),
                  "inSeconds": 1.0, "outSeconds": 3.0, "startNow": False}
            if not apply(run, f"{name}: queue", [op], refused_ok=True):
                return
            if apply(run, f"{name}: batch_start", [{"op": "export.batch_start"}]) and wait_file(run, name, out):
                check_length(run, name, out, 2.0)
        finally:
            delete(run, name, out)

    @case("export: XMP switches (set back to the assumed defaults)",
          covers=["EncoderManager#setEmbeddedXMPEnabled", "EncoderManager#setSidecarXMPEnabled"], write=True,
          doc="export.set_xmp embedded true + sidecar true, then embedded true + sidecar false. No getter reads them "
              "and Adobe documents no default: the second call is the assumed default (embedded XMP, no sidecar).")
    def case_xmp(run):
        name = "export.set_xmp"
        apply(run, f"{name}: both on", [{"op": "export.set_xmp", "embedded": True, "sidecar": True}])
        apply(run, f"{name}: sidecar off (assumed default)", [{"op": "export.set_xmp", "embedded": True, "sidecar": False}])

    @case("export: render a 2-second work area of the sequence", covers=["EncoderManager#exportSequenceWithArea"],
          write=True,
          doc="The active sequence's work area set to 1-3 s (workarea.set), export.sequence_area work_area with the "
              "H.264 preset into the report folder (dry run first), the export job awaited (export_status), ffprobe "
              "~2 s (the whole sequence's length: the area was ignored), deleted; the work area put back. EXPERIMENTAL: "
              "the argument list is a guess (api_smoke b72_export_area).")
    def case_area(run):
        name = "export.sequence_area"
        preset = preset_or_skip(run, name)
        if not preset:
            return
        out = out_path(run, "area")
        try:
            area = run.query("workarea")
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: read the work area", e)
        old = (area.get("inPoint"), area.get("outPoint"))
        seq = run.ops.get_sequence(run.rpc)
        if not apply(run, f"{name}: work area 1-3 s", [{"op": "workarea.set", "inSeconds": 1.0, "outSeconds": 3.0}]):
            return
        try:
            op = {"op": "export.sequence_area", "presetPath": preset, "outputPath": str(out), "area": "work_area"}
            if not dry(run, name, [op], lambda: out.exists()):
                return
            got = apply(run, name, [op], refused_ok=True)
            if not got:
                run.check(f"{name}: refused, nothing rendered", not out.exists()
                          and not any(j.get("state") == "running" for j in run.rpc("export_status", {}).get("jobs") or []),
                          f"{out.name} absent, no export job running")
                return
            job_id = (got["results"][0].get("readBack") or {}).get("jobId")
            deadline, job = time.monotonic() + JOB_WAIT_S, {}
            while time.monotonic() < deadline:
                job = (run.rpc("export_status", {"jobId": job_id}).get("jobs") or [{}])[0]
                if job.get("state") in ("done", "failed", "cancelled"):
                    break
                time.sleep(2)
            if not run.check(f"{name}: export job done", job.get("state") == "done", f"{job.get('state')}: {job.get('error')}"):
                return
            if wait_file(run, name, out, 60):
                info = run.media.probe_media(str(out))
                whole = abs((info.get("duration") or 0) - (seq.get("durationSeconds") or -1)) <= TOL_S
                if whole:
                    run.record("FAIL", f"{name}: area", "the file holds the whole sequence: the area was ignored")
                else:
                    check_length(run, name, out, 2.0)
        finally:
            delete(run, name, out)
            if isinstance(old[0], (int, float)) and isinstance(old[1], (int, float)) and old[1] > old[0]:
                apply(run, f"{name}: work area back", [{"op": "workarea.set", "inSeconds": old[0], "outSeconds": old[1]}])
            else:
                run.left.setdefault("workArea", []).append({"was": old, "now": [1.0, 3.0]})
                run.record("SKIP", f"{name}: work area back", f"it was {old} (empty): workarea.set cannot set that; left at 1-3 s")

    # ------------------------------------------------------------------ app

    def workspace_from_event(run, ids):
        """The current workspace as a workspace event names it: a 5 s events.watch on the workspace (nothing is changed);
        the workspaceName of an event that arrived and is one of `ids`, else None. Premiere sends one only when the
        workspace changes, so this finds one only when the user switches workspace during those 5 s."""
        try:
            got = run.apply([{"op": "events.watch", "targets": ["workspace"], "seconds": 5}], "workspace: watch")
        except Exception as e:  # noqa: BLE001 - recorded; the case is then skipped
            run.error("workspace.load: watch for a workspace event", e)
            return None
        names = event_names((got.get("results") or [{}])[0].get("readBack") or {})
        return next((n for n in reversed(names) if n in ids), None)

    def event_names(rb):
        """The workspaceName of every workspace event an events.watch read-back lists, in arrival order."""
        return [str((e.get("fields") or e).get("workspaceName")) for e in rb.get("events") or []
                if (e.get("fields") or e).get("workspaceName")]

    def load_and_watch(run, name, wid):
        """ONE request: workspace.load `wid`, then events.watch on the workspace for WORKSPACE_WATCH_S (direct ops run
        in list order; the watch's listeners go on before either runs, so the load's WorkspaceEvent is seen). The
        event naming `wid` is the read-back no getter gives (PASS), none is a KNOWN_ISSUE (the load's own answer still
        counts). True when the load was verified by the panel."""
        ops = [{"op": "workspace.load", "id": wid},
               {"op": "events.watch", "targets": ["workspace"], "seconds": WORKSPACE_WATCH_S}]
        got = apply(run, f"{name}: {wid}", ops)
        if not got:
            return False
        results = got.get("results") or [{}, {}]
        names = event_names((results[-1] if len(results) > 1 else {}).get("readBack") or {})
        if wid in names:
            run.record("PASS", f"{name}: a WorkspaceEvent names {wid}", f"events {names}")
        else:
            run.record("KNOWN_ISSUE", f"{name}: a WorkspaceEvent names {wid}",
                       f"events {names or 'none'} within {WORKSPACE_WATCH_S} s of the load (the load's own answer counts)")
        return True

    @case("workspace: load another and back", risky=True,  # 10 Dec: loading the workspace back brought its SAVED layout; the user's unsaved arrangement was lost
          covers=["WorkspacesManager#loadWorkspace"], write=True,
          doc="Needs the workspace Premiere shows now (no getter reads it; app.info lists the ids, in the UI language): "
              "PAB_LIVE_WORKSPACE, else the workspaceName of a workspace event a 5 s events.watch sees (only when the "
              "workspace changes meanwhile), else skipped: nothing is loaded while the workspace to go back to is "
              "unknown (a WorkspaceEvent names the workspace loaded, not the one left). Another workspace loaded "
              "through workspace.load, then that one again, each in one request with an events.watch after it: the "
              "WorkspaceEvent naming the workspace loaded is its read-back (KNOWN_ISSUE when none arrives).")
    def case_workspace(run):
        name = "workspace.load"
        ids = (rows(run, "app.info").get("workspaces") or {}).get("value") or []
        current = os.environ.get("PAB_LIVE_WORKSPACE") or (workspace_from_event(run, ids) if ids else None)
        if not current:
            return run.record("SKIP", name, "the current workspace is unknown: set PAB_LIVE_WORKSPACE to the workspace "
                                            f"Premiere shows now, one of {ids} (no getter reads it, a WorkspaceEvent "
                                            "names only the workspace loaded, and none arrived during the 5 s watch)")
        if current not in ids:
            return run.record("FAIL", name, f"PAB_LIVE_WORKSPACE {current!r} is not among {ids}")
        other = next((w for w in ids if w != current), None)
        if other is None:
            return run.record("SKIP", name, "only one workspace")
        try:
            load_and_watch(run, name, other)
        finally:
            if not load_and_watch(run, f"{name} back", current):
                run.left.setdefault("workspace", []).append({"was": current, "loaded": other})

    @case("app: set a preference and put it back", covers=["AppPreference#setValue"], write=True,
          doc="SHOW_QUICKSTART_DIALOG read (app.preference), flipped through app.set_preference for this session only "
              "(persistent false), read back, then set back to the value read first and read again.")
    def case_preference(run):
        name = "app.set_preference"
        key = "SHOW_QUICKSTART_DIALOG"
        first = (rows(run, "app.preference", key=key).get(key) or {}).get("value")
        if not isinstance(first, bool):
            return run.record("SKIP", name, f"{key} reads {first!r}, not true / false")
        try:
            if apply(run, f"{name}: {key} {not first}", [{"op": "app.set_preference", "key": key, "value": not first}]):
                now = (rows(run, "app.preference", key=key).get(key) or {}).get("value")
                run.check(f"{name}: app.preference reads it", now is (not first), f"{now}")
        finally:
            apply(run, f"{name}: back to {first}", [{"op": "app.set_preference", "key": key, "value": first}])
            now = (rows(run, "app.preference", key=key).get(key) or {}).get("value")
            run.check(f"{name}: restored", now is first, f"{now}")


    # ------------------------------------------------------------------ AAF

    def free_rpc(run):
        """A request pinned to the project only: the one way to work while another sequence is active."""
        return run.make_rpc({k: v for k, v in run.guard.items() if k not in ("sequence", "sequenceGuid")})

    def active_guid(run, rpc):
        return next((s["guid"] for s in run.ops.list_sequences(rpc)["sequences"] if s.get("active")), None)

    @case(AAF_CASE, covers=[], write=True,
          step_covers={f"{AAF_STEP}: in / out": IN_OUT_COVERS, f"{AAF_STEP}: AAF": AAF_COVERS},
          doc="Only when --case names it (Premiere may hold a modal 'AAF export log' until someone clicks OK): a plain "
              "copy of the active sequence (clone_sequence asName) made active, in / out 1-3 s (sequence.set_in_out; "
              "the copy keeps the original's in / out, which may lie after 1-3 s); only when that reads back, "
              "export_aaf into a folder of its own in the report folder with every AAFExportOptions setter at a "
              "non-default value (mixdown with the H.264 Match Source preset); the .aaf there and not empty, every "
              "option read back as sent (optionValues); the folder deleted, the original active again, the copy deleted. "
              "The in / out step alone credits the Sequence in / out methods, the AAF steps alone the AAF ones.")
    def case_aaf(run):
        name = AAF_STEP
        if AAF_CASE not in (run.args.case or []):
            return run.record("SKIP", name, f"only with --case {AAF_CASE!r}: a modal AAF export log may wait for a click")
        preset = preset_or_skip(run, name)
        if not preset:
            return
        listing = run.ops.list_sequences(run.rpc)
        guid = next((s["guid"] for s in listing["sequences"] if s.get("active")), None)
        names = [s["name"] for s in listing["sequences"]]
        free = free_rpc(run)
        folder = run.out / f"aaf_{run.run_id}"
        title = f"{run.label} aaf copy"
        try:
            got = run.ops.clone_sequence(run.rpc, as_name=title, label=f"{run.label} {name}")
            copy = got.get("clone") or {}
            if not run.check(f"{name}: clone_sequence", bool(copy.get("guid")) and got.get("verified") is True,
                             f"{copy.get('name')!r} ({copy.get('guid')})"):
                return
            run.ops.set_active_sequence(free, guid=copy["guid"])
            if not run.check(f"{name}: the copy is active", active_guid(run, free) == copy["guid"], copy["guid"]):
                return
            # The copy holds the original's in / out (live b72, 9 Dec: 54-56 s, left by a stuck api_smoke run), so 1-3 s
            # moves the range back past the old in point: sequence.set_in_out orders its two Actions for that.
            io_ops = [{"op": "sequence.set_in_out", "inSeconds": 1.0, "outSeconds": 3.0}]
            try:
                was = (run.ops.apply_ops(free, ops=io_ops, dry_run=True).get("results") or [{}])[0].get("before")
                res = run.ops.apply_ops(free, ops=io_ops, label=f"{run.label} {name} in/out")
                ranged = run.check(f"{name}: in / out 1-3 s", res.get("verified") is True,
                                   f"before {was}, readBack {res['results'][0].get('readBack')}")
            except Exception as e:  # noqa: BLE001 - VERIFY_FAILED (committed) too: the copy is deleted in the end
                run.error(f"{name}: in / out 1-3 s", e,
                          write=getattr(e, "outcome", None) not in ("committed", "not_committed"))
                ranged = False
            if not ranged:
                return run.record("SKIP", f"{name}: AAF", "the copy's in / out did not read back as 1-3 s: no AAF of the "
                                                          "whole copy (its video mixdown could run for minutes)")
            folder.mkdir(parents=True, exist_ok=True)
            out = folder / "copy.aaf"
            kw = {k: v for k, (_, v) in AAF_OPTIONS.items()}
            try:
                data = run.ops.export_aaf(free, output=str(out), video_mixdown_preset=preset, stall_seconds=120.0, **kw)
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: AAF export", e, write=True)
            size = out.stat().st_size if out.is_file() else 0
            run.check(f"{name}: AAF: the .aaf is there", size > 0,
                      f"{size} bytes; {sorted(x.name for x in folder.iterdir())}; dialogSuspected {data.get('dialogSuspected')}")
            values = data.get("optionValues") or {}
            want = {("audioFileFormat" if p == "audioFormat" else p): (0 if p == "audioFormat" else v)
                    for p, v in AAF_OPTIONS.values()}
            want["videoMixdownPresetPath"] = str(Path(preset).resolve())
            for key, v in want.items():
                got_v = values.get(key)
                same = (str(got_v).replace("\\", "/").lower() == str(v).replace("\\", "/").lower()) if key == "videoMixdownPresetPath" else got_v == v
                run.check(f"{name}: AAF: {key} reads back", same, f"{got_v!r}, sent {v!r}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            run.check(f"{name}: output folder deleted", not folder.exists(), str(folder))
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
                            dry = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
                            if ((dry.get("results") or [{}])[0].get("target") or {}).get("guid") != s["guid"]:
                                raise AssertionError(f"the dry run names {dry.get('results')}")
                            run.ops.apply_ops(run.rpc, ops=ops, label=f"{run.label} {name} delete copy")
                        except Exception as e:  # noqa: BLE001
                            run.error(f"{name}: delete {s['name']!r}", e, write=True)
                            run.left.setdefault("sequences", []).append({"name": s["name"], "guid": s["guid"]})
                run.check(f"{name}: nothing left behind", [s["name"] for s in run.ops.list_sequences(run.rpc)["sequences"]] == names,
                          f"{len(names)} sequence(s)")

    @case(PURGE_CASE, covers=["MediaManager#purgeMediaCache"], write=True,
          doc="Only when --case names it (never in a default run): mediacache.purge (dry run first) deletes Premiere's "
              "media cache files; Premiere rebuilds them when the media is used again.")
    def case_purge(run):
        name = "mediacache.purge"
        if PURGE_CASE not in (run.args.case or []):
            return run.record("SKIP", name, f"only with --case {PURGE_CASE!r}: it deletes Premiere's media cache files")
        if dry(run, name, [{"op": "mediacache.purge"}]):
            apply(run, name, [{"op": "mediacache.purge"}])

    @case("source monitor: open, position, play, close",
          covers=["SourceMonitor#openProjectItem", "SourceMonitor#getProjectItem", "SourceMonitor#setPosition",
                  "SourceMonitor#getPosition", "SourceMonitor#play", "SourceMonitor#closeClip"], write=True,
          doc="The first footage item of the project opened in the Source Monitor (source.open; its dry run shows the "
              "clip it held), playhead to 1 s, played (the position moves after 0.8 s), stopped with play(0) (the "
              "position stays; cleanup stops it again if that failed), closed; the clip shown before is opened "
              "again when its name is unique in the project. Nothing in the project changes.")
    def case_source(run):
        name = "source monitor"
        items = [i for i in run.ops.list_project_items(run.rpc).get("items") or [] if i.get("mediaPath")]
        if not items:
            return run.record("SKIP", name, "no footage item in the project")
        ref = (f"{items[0]['bin']}/" if items[0].get("bin") else "") + items[0]["name"]
        try:
            preview = run.ops.apply_ops(run.rpc, ops=[{"op": "source.open", "item": ref}], dry_run=True)
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: dry run", e)
        before = (preview["results"][0].get("before") or {}).get("clip")
        played = stopped = False
        try:
            if apply(run, f"{name}: open {ref}", [{"op": "source.open", "item": ref}]):
                apply(run, f"{name}: position 1 s", [{"op": "source.set_position", "seconds": 1.0}])
                played = True
                apply(run, f"{name}: play", [{"op": "source.play", "speed": 1}])
                # play(0) stops it when the position then stays put (verified); recorded either way
                stopped = apply(run, f"{name}: stop (play 0)", [{"op": "source.play", "speed": 0}]) is not None
        finally:
            if played and not stopped:  # never leave the Source Monitor playing
                try:
                    run.apply([{"op": "source.play", "speed": 0}], f"{name}: stop (cleanup)")
                except Exception as e:  # noqa: BLE001
                    run.error(f"{name}: stop (cleanup)", e)
            apply(run, f"{name}: close", [{"op": "source.close"}])
            if before:
                same = [i for i in run.ops.list_project_items(run.rpc).get("items") or [] if i.get("name") == before]
                if len(same) == 1:
                    back = (f"{same[0]['bin']}/" if same[0].get("bin") else "") + before
                    apply(run, f"{name}: reopen {before}", [{"op": "source.open", "item": back}])
                else:
                    run.record("SKIP", f"{name}: reopen", f"{len(same)} items are named {before!r}: not reopened")
