"""Live evidence cases for the sequences category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

Every write lands on a sequence the case makes itself: a plain copy of the active sequence (clone_sequence asName) or
a sequence it creates. Never the active sequence. Each case deletes what it made (apply_ops sequence.delete, a dry run
first) and then checks that the active sequence is the one it found. Cases that need the copy active (open / close,
subsequence, scene edit detection) switch to it through a request that is not pinned to the active sequence, and
switch back before anything else; a switch back that fails stops the run's writes (the guard would refuse them).
Read cases are read-only.
"""

import os
import re
import time
from pathlib import Path

# scene.detect_edits starts Premiere's detection and returns (live b72, 9 Dec: true, no marker yet): the case re-reads
# the copy's markers this long, this often, while the copy is still active
SCENE_WAIT_S = 90  # live b72 9 Dec: nothing in 20 s on an edited reel with many shot changes
SCENE_POLL_S = 2

SETTINGS_GETTERS = {  # sequence.settings entry -> the method a status "ok" read proves
    "frameSize": "SequenceSettings#getVideoFrameRect", "previewFrameSize": "SequenceSettings#getPreviewFrameRect",
    "frameRate": "SequenceSettings#getVideoFrameRate", "pixelAspect": "SequenceSettings#getVideoPixelAspectRatio",
    "fieldType": "SequenceSettings#getVideoFieldType", "videoDisplayFormat": "SequenceSettings#getVideoDisplayFormat",
    "audioSampleRate": "SequenceSettings#getAudioSampleRate", "audioDisplayFormat": "SequenceSettings#getAudioDisplayFormat",
    "audioChannelType": "SequenceSettings#getAudioChannelType", "audioChannelCount": "SequenceSettings#getAudioChannelCount",
    "editingMode": "SequenceSettings#getEditingMode", "maxRenderQuality": "SequenceSettings#getMaxRenderQuality",
    "maximumBitDepth": "SequenceSettings#getMaximumBitDepth",
    "compositeInLinearColor": "SequenceSettings#getCompositeInLinearColor",
    "previewCodec": "SequenceSettings#getPreviewCodec", "previewFileFormat": "SequenceSettings#getPreviewFileFormat",
}
# measured readable on 27.1 b72 (api_smoke: only VideoFrameRate gave fields): the read case requires this one; every
# other getter (the rest of SequenceSettings, zero point, time display formats, isDoneAnalyzing...) is reported as PASS
# or KNOWN_ISSUE and is not in the case's covers until a live run shows it readable
REQUIRED_READS = ("frameRate",)
REPORTED_READS = ("zeroPoint", "videoTimeDisplayFormat", "audioTimeDisplayFormat", "doneAnalyzingForVideoEffects")

# set_settings, one key per request: (key, a value, another value: the one that differs from the current is used)
SETTER_TRIALS = (
    ("frameRate", 25, 30),
    ("pixelAspect", "DVPAL", "SQUARE"),
    ("fieldType", "UPPER_FIRST", "PROGRESSIVE"),
    ("videoDisplayFormat", "FPS_25", "FRAMES"),
    ("audioSampleRate", 44100, 48000),
    ("audioDisplayFormat", "MILLISECONDS", "SAMPLE_RATE"),
    ("maxRenderQuality", True, False),
    ("maximumBitDepth", True, False),
    ("compositeInLinearColor", True, False),
    ("previewFrameSize", {"width": 540, "height": 960}, {"width": 720, "height": 1280}),
)
SETTER_METHODS = {"frameRate": "setVideoFrameRate", "pixelAspect": "setVideoPixelAspectRatio",
                  "fieldType": "setVideoFieldType", "videoDisplayFormat": "setVideoDisplayFormat",
                  "audioSampleRate": "setAudioSampleRate", "audioDisplayFormat": "setAudioDisplayFormat",
                  "maxRenderQuality": "setMaxRenderQuality", "maximumBitDepth": "setMaximumBitDepth",
                  "compositeInLinearColor": "setCompositeInLinearColor", "previewFrameSize": "setPreviewFrameRect"}


CODEC_SCAN = 20  # sequences whose preview format / codec the previewCodec case reads (read only)
CODEC_TRIES = 3  # (format, codec) pairs it tries on its copy
# a sequence preset of Premiere's own install: PAB_LIVE_PRESET, else the first of these found under an install folder
PRESET_PICKS = ("Legacy/ARRI/1080p/ARRI 1080p 25fps.sqpreset", "HD 1080p/HD 1080p 25 fps.sqpreset")
# Premiere's install folders: PAB_LIVE_ADOBE_ROOTS (folders that hold "Adobe Premiere Pro*", os.pathsep between them),
# then %ProgramFiles%\Adobe
PRESET_ROOTS = tuple(r for r in os.environ.get("PAB_LIVE_ADOBE_ROOTS", "").split(os.pathsep) if r) + (
    str(Path(os.environ.get("ProgramFiles", "")) / "Adobe"),)
# set_settings keys judged against the values a preset sequence reads (one case each: a key whose value is the same on
# the copy is not judged, and its case claims nothing)
PRESET_KEYS = {"editingMode": "SequenceSettings#setEditingMode", "previewCodec": "SequenceSettings#setPreviewCodec",
               "previewFileFormat": "SequenceSettings#setPreviewFileFormat"}


def _preset_file():
    """A .sqpreset of Premiere's install folder, or None."""
    env = os.environ.get("PAB_LIVE_PRESET")
    if env:
        return Path(env) if Path(env).is_file() else None
    for root in PRESET_ROOTS:
        base = Path(root)
        if not base.is_dir():
            continue
        installs = sorted(base.glob("Adobe Premiere Pro*"), key=lambda q: ("(Beta)" not in q.name, q.name))
        for inst in installs:
            folder = inst / "Settings" / "SequencePresets"
            for pick in PRESET_PICKS:
                if (folder / pick).is_file():
                    return folder / pick
    return None


def _entry(reply, name):
    return next((e for e in reply.get("entries") or [] if e.get("name") == name), {})


def _current(reply, key):
    """A settings entry as set_settings names its value: the label for enums, the number for rates, else the value."""
    e = _entry(reply, key)
    v = e.get("value")
    if e.get("label") is not None:
        return e["label"]
    if isinstance(v, dict) and "value" in v and key in ("frameRate", "audioSampleRate"):
        return v["value"]
    if isinstance(v, dict) and "width" in v:
        return {"width": v["width"], "height": v["height"]}
    return v


def _differs(cur, want):
    if isinstance(want, (int, float)) and not isinstance(want, bool) and isinstance(cur, (int, float)):
        return abs(cur - want) > 0.01
    return cur != want


def register(case, u):
    """case: uxp_live.case (decorator: name, covers=["Class#method"], write=bool, doc=...); u: the uxp_live module
    (u.LiveRun's helpers through the `run` argument each case receives: run.query, run.apply, run.rpc, run.ops,
    run.record / run.check / run.error, run.can_write, run.label; u._top_video_track(run), u._track_name(run, label))."""

    # ------------------------------------------------------------------ helpers

    def listing(run, rpc=None):
        return run.ops.list_sequences(rpc or run.rpc)

    def active_guid(run, rpc=None):
        return next((s["guid"] for s in listing(run, rpc)["sequences"] if s.get("active")), None)

    def free_rpc(run):
        """A request pinned to the project only: the one way to work while another sequence is active."""
        return run.make_rpc({k: v for k, v in run.guard.items() if k not in ("sequence", "sequenceGuid")})

    def note(run, quiet, name, ok, detail=""):
        """run.check, except that with `quiet` a success is recorded as SKIP: the cleanup of a case that found nothing
        to test must not make it pass (a case passes on any PASS step)."""
        if ok and quiet:
            return run.record("SKIP", name, f"cleanup: {detail}")
        return run.check(name, ok, detail)

    def apply(run, rpc, name, ops, *, dry_run=False):
        return run.ops.apply_ops(rpc, ops=ops, label=f"{run.label} {name}", dry_run=dry_run)

    def make_copy(run, name, title, quiet=False):
        """A plain copy of the active sequence (clone_sequence asName): {name, guid}, or None (recorded why)."""
        try:
            got = run.ops.clone_sequence(run.rpc, as_name=title, label=f"{run.label} {name} copy")
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: copy the active sequence", e, write=True)
            return None
        clone = got.get("clone") or {}
        ok = bool(clone.get("guid")) and clone.get("name") == title
        note(run, quiet, f"{name}: copy made", ok, f"{clone.get('name')!r} ({clone.get('guid')})")
        return clone if ok else None

    def delete(run, name, seq, quiet=False):
        """sequence.delete on a sequence this case made: a dry run, then the delete; read back gone."""
        ops = [{"op": "sequence.delete", "sequence": seq["guid"]}]
        try:
            dry = apply(run, run.rpc, f"{name} delete", ops, dry_run=True)
            target = (dry.get("results") or [{}])[0].get("target") or {}
            note(run, quiet, f"{name}: delete dry run names only {seq['name']!r}", target.get("guid") == seq["guid"]
                 and dry.get("dryRun") is True, f"{target}")
            apply(run, run.rpc, f"{name} delete", ops)
            gone = all(s.get("guid") != seq["guid"] for s in listing(run)["sequences"])
            note(run, quiet, f"{name}: {seq['name']!r} deleted", gone, seq["guid"])
            if gone:
                return True
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: delete {seq['name']!r}", e, write=True)
        run.left.setdefault("sequences", []).append({"name": seq["name"], "guid": seq["guid"]})
        return False

    def back_to(run, name, free, guid, quiet=False):
        """Make the sequence the run is pinned to active again (when it is not); a failure stops further writes."""
        try:
            if active_guid(run, free) != guid:
                run.ops.set_active_sequence(free, guid=guid)
            ok = active_guid(run, free) == guid
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: switch back", e, write=True)
            ok = False
        note(run, quiet, f"{name}: the original sequence is active again", ok, guid)
        if not ok and not run.writes_stopped:
            run.writes_stopped = f"{name}: the original sequence could not be made active again"
        return ok

    def active_unchanged(run, name, guid, names_before, quiet=False):
        try:
            now = listing(run)
            same = [s["name"] for s in now["sequences"]] == names_before
            note(run, quiet, f"{name}: active sequence unchanged, nothing left behind",
                 active_guid(run) == guid and same,
                 f"active {now.get('activeSequence')!r}, {len(now['sequences'])} sequence(s)")
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: final check", e)

    def start(run):
        """(the active sequence's guid, the sequence names, their guids) before a case writes anything."""
        before = listing(run)
        return next((s["guid"] for s in before["sequences"] if s.get("active")), None), \
            [s["name"] for s in before["sequences"]], {s["guid"] for s in before["sequences"]}

    def sweep(run, name, guids, quiet=False):
        """Delete what this case made and did not delete itself: a sequence new since start() whose name carries the
        run's label (a write whose read-back failed raises before the case learns the new sequence's guid)."""
        try:
            stray = [s for s in listing(run)["sequences"] if s.get("guid") not in guids
                     and run.label in (s.get("name") or "") and not s.get("active")]
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: look for leftovers", e)
            return
        for s in stray:
            delete(run, name, {"name": s["name"], "guid": s["guid"]}, quiet)

    # ------------------------------------------------------------------ reads

    @case("sequences: settings read",
          covers=["Sequence#getSettings", "Sequence#getFrameSize", "Sequence#getTimebase",
                  "SequenceSettings#getVideoFrameRate", "WorkAreaUtils#getWorkAreaInPoint",
                  "WorkAreaUtils#getWorkAreaOutPoint"],
          doc="query sequence.settings and workarea on the active sequence (read-only): frame size, fps, the frame "
              "rate getter and the work area must read; every other getter is reported (PASS readable, KNOWN_ISSUE "
              "not) and is not claimed.")
    def case_settings_read(run):
        name = "sequences: settings read"
        try:
            before = listing(run)
            d = run.query("sequence.settings")
            w = run.query("workarea")
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
            return
        size = d.get("frameSize") or {}
        run.check(f"{name}: frame size and fps", bool(size.get("width")) and bool(d.get("fps")),
                  f"{size.get('width')}x{size.get('height')} @ {d.get('fps')} (timebase {d.get('timebase')})")
        for key in REQUIRED_READS:
            e = _entry(d, key)
            run.check(f"{name}: {key}", e.get("status") == "ok", f"{e.get('api')}: {e.get('status')} {e.get('value')!r}")
        for key in [k for k in SETTINGS_GETTERS if k not in REQUIRED_READS] + list(REPORTED_READS):
            e = _entry(d, key)
            run.record("PASS" if e.get("status") == "ok" else "KNOWN_ISSUE", f"{name}: {key}",
                       f"{e.get('api')}: {e.get('status')} {e.get('value')!r}" +
                       (f" ({e['label']})" if e.get("label") else ""))
        run.check(f"{name}: work area", isinstance(w.get("inPoint"), (int, float)) and
                  isinstance(w.get("outPoint"), (int, float)), f"{w.get('inPoint')} - {w.get('outPoint')} s")
        run.check(f"{name}: changed nothing", listing(run) == before, "list_sequences before and after")

    # ------------------------------------------------------------------ writes on a copy

    @case("sequences: frame size and zero point on a clone",
          covers=["Sequence#createSetSettingsAction", "SequenceSettings#setVideoFrameRect",
                  "Sequence#createSetZeroPointAction", "Project#deleteSequence"], write=True,
          doc="Copy the active sequence, set the copy's frame size to 1080x1080 and its zero point to 1 h through "
              "apply_ops (one request, a dry run first), read both back with sequence.settings on the copy, delete the "
              "copy; the active sequence must be unchanged.")
    def case_frame_size(run):
        name = "sequences: frame size"
        guid, names, guids = start(run)
        mine = run.query("sequence.settings").get("frameSize")
        copy = make_copy(run, name, f"{run.label} frame size")
        if not copy:
            return
        try:
            ops = [{"op": "sequence.set_frame_size", "width": 1080, "height": 1080, "sequence": copy["guid"]},
                   {"op": "sequence.set_zero_point", "seconds": 3600, "sequence": copy["guid"]}]
            dry = apply(run, run.rpc, name, ops, dry_run=True)
            after = run.query("sequence.settings", sequence=copy["guid"])
            run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and after.get("frameSize") ==
                      dry["results"][0].get("before", {}).get("frameSize"), f"{after.get('frameSize')}")
            got = apply(run, run.rpc, name, ops)
            run.check(f"{name}: verified by the panel", got.get("verified") is True,
                      "; ".join(f"{r['op']}: {r.get('readBack')}" for r in got.get("results") or []))
            s = run.query("sequence.settings", sequence=copy["guid"])
            zero = _entry(s, "zeroPoint").get("value")
            run.check(f"{name}: sequence.settings reads 1080x1080 and 3600 s", s.get("frameSize") ==
                      {"width": 1080, "height": 1080} and isinstance(zero, (int, float)) and abs(zero - 3600) < 0.05,
                      f"{s.get('frameSize')}, zero point {zero}")
            now = run.query("sequence.settings")
            run.check(f"{name}: the active sequence keeps its frame size", now.get("frameSize") == mine and
                      now.get("guid") == guid, f"{now.get('sequence')}: {now.get('frameSize')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            delete(run, name, copy)
            sweep(run, name, guids)
            active_unchanged(run, name, guid, names)

    @case("sequences: settings setters on a clone",
          covers=["SequenceSettings#" + m for m in SETTER_METHODS.values()], write=True,
          doc="Copy the active sequence and try each set_settings key on the copy in its own request (a value that "
              "differs from the current one): PASS when it reads back, FAIL naming the key when Premiere ignores it "
              "or it cannot be read; then delete the copy.")
    def case_setters(run):
        name = "sequences: setters"
        guid, names, guids = start(run)
        copy = make_copy(run, name, f"{run.label} setters")
        if not copy:
            return
        try:
            now = run.query("sequence.settings", sequence=copy["guid"])
            for key, a, b in SETTER_TRIALS:
                cur = _current(now, key)
                want = a if _differs(cur, a) else b
                op = {"op": "sequence.set_settings", "sequence": copy["guid"], key: want}
                try:
                    got = apply(run, run.rpc, f"{name} {key}", [op])
                    rb = got["results"][0].get("readBack") or {}
                    run.check(f"{name}: {key}", True, f"{cur!r} -> {want!r}: {rb.get('values', {}).get(key)!r}")
                except run.BridgeError as e:
                    rb = (((e.data or {}).get("results") or [{}])[0] or {}).get("readBack") or {}
                    why = "ignored" if key in (rb.get("ignored") or []) else "unreadable" \
                        if key in (rb.get("unreadable") or []) else e.code
                    run.record("FAIL", f"{name}: {key}", f"{SETTER_METHODS[key]} {why}: {cur!r} -> {want!r}, "
                               f"read {rb.get('values', {}).get(key)!r} ({e})")
                    if e.outcome in ("unknown", "partial"):
                        run.error(f"{name}: {key}", e, write=True)
                        break
                now = run.query("sequence.settings", sequence=copy["guid"])
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            delete(run, name, copy)
            sweep(run, name, guids)
            active_unchanged(run, name, guid, names)

    @case("sequences: work area on a clone", covers=["WorkAreaUtils#setWorkAreaInOutPoints",
                                                     "WorkAreaUtils#setWorkAreaInPoint", "WorkAreaUtils#setWorkAreaOutPoint"],
          write=True,
          doc="Copy the active sequence, set the copy's work area to 1-3 s through apply_ops workarea.set (both ends: "
              "setWorkAreaInOutPoints), then its in point alone to 0.5 s (setWorkAreaInPoint), then its out point alone "
              "to 2.5 s (setWorkAreaOutPoint), each a direct call read back with query workarea (the other end kept); "
              "delete the copy.")
    def case_work_area(run):
        name = "sequences: work area"
        guid, names, guids = start(run)
        copy = make_copy(run, name, f"{run.label} work area")
        if not copy:
            return
        try:
            for label, op, want in (("both ends", {"inSeconds": 1, "outSeconds": 3}, (1.0, 3.0)),
                                    ("in point alone", {"inSeconds": 0.5}, (0.5, 3.0)),
                                    ("out point alone", {"outSeconds": 2.5}, (0.5, 2.5))):
                got = apply(run, run.rpc, f"{name} {label}", [dict({"op": "workarea.set", "sequence": copy["guid"]}, **op)])
                rb = got["results"][0].get("readBack") or {}
                method = {"both ends": "setWorkAreaInOutPoints", "in point alone": "setWorkAreaInPoint",
                          "out point alone": "setWorkAreaOutPoint"}[label]
                run.check(f"{name} {label}: verified, not an undo step, with {method}", got.get("verified") is True and
                          got.get("notUndoable") == ["workarea.set"] and rb.get("method") == method, f"{rb}")
                w = run.query("workarea", sequence=copy["guid"])
                run.check(f"{name} {label}: query workarea reads {want[0]} - {want[1]} s",
                          abs((w.get("inPoint") or 0) - want[0]) < 0.05 and abs((w.get("outPoint") or 0) - want[1]) < 0.05,
                          f"{w.get('inPoint')} - {w.get('outPoint')} s")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            delete(run, name, copy)
            sweep(run, name, guids)
            active_unchanged(run, name, guid, names)

    def preset_values(run, name, free=None):
        """The editing mode and preview settings a sequence made from the preset reads: made once per run (by the
        preset case, else here: created, read, deleted). {key: value} or None (recorded why)."""
        cached = getattr(run, "preset_settings", None)
        if cached is not None:
            return cached
        preset = _preset_file()
        if not preset:
            run.record("SKIP", f"{name}: preset", "no .sqpreset found (set PAB_LIVE_PRESET to one of Premiere's own)")
            return None
        guid, names, guids = start(run)
        made = None
        free = free or free_rpc(run)
        try:
            got = apply(run, run.rpc, f"{name} preset", [{"op": "sequence.create", "name": f"{run.label} preset",
                                                          "presetPath": str(preset)}])
            made = (got["results"][0].get("readBack") or {}).get("created")
            if not made:
                run.record("FAIL", f"{name}: preset sequence", f"none created from {preset}")
                return None
            d = run.query("sequence.settings", sequence=made["guid"])
            run.preset_settings = {k: _current(d, k) for k in PRESET_KEYS}
            run.preset_settings["_fps"] = d.get("fps")
            run.preset_settings["_frameSize"] = d.get("frameSize")
            run.preset_settings["_method"] = (got["results"][0].get("readBack") or {}).get("method")
            run.preset_settings["_file"] = str(preset)
            return run.preset_settings
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: preset sequence", e, write=True)
            return None
        finally:
            if back_to(run, name, free, guid, quiet=True):
                if made:
                    delete(run, name, made, quiet=True)
                sweep(run, name, guids, quiet=True)

    @case("sequences: create with a preset file", covers=["Project#createSequenceWithPresetPath"], write=True,
          doc="sequence.create with presetPath, a .sqpreset of Premiere's own install (PAB_LIVE_PRESET, else ARRI 1080p "
              "25fps / HD 1080p 25 fps under the install folder; skipped without one): a dry run first (nothing "
              "changes), created with createSequenceWithPresetPath (readBack.method), the active sequence kept, its "
              "settings read (frame rate and size as the preset file names them), then deleted.")
    def case_preset(run):
        name = "sequences: preset"
        preset = _preset_file()
        if not preset:
            return run.record("SKIP", name, "no .sqpreset found (set PAB_LIVE_PRESET to one of Premiere's own)")
        guid, names, guids = start(run)
        try:
            dry = apply(run, run.rpc, name, [{"op": "sequence.create", "name": f"{run.label} preset",
                                              "presetPath": str(preset)}], dry_run=True)
            run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and
                      [s["name"] for s in listing(run)["sequences"]] == names, f"{dry['results'][0].get('target')}")
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: dry run", e)
        vals = preset_values(run, name)
        if not vals:
            return
        fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", preset.name, re.I)
        size = re.search(r"(\d{3,4})p", preset.name)
        want_fps = float(fps.group(1)) if fps else None
        got_size = vals.get("_frameSize") or {}
        run.check(f"{name}: made with createSequenceWithPresetPath, the preset's frame rate and size",
                  vals.get("_method") == "createSequenceWithPresetPath"
                  and (want_fps is None or abs((vals.get("_fps") or 0) - want_fps) < 0.01)
                  and (not size or got_size.get("height") == int(size.group(1))),
                  f"{preset.name}: {vals.get('_fps')} fps, {got_size}; editingMode {vals.get('editingMode')!r}, "
                  f"preview {vals.get('previewCodec')!r} / {vals.get('previewFileFormat')!r}")
        active_unchanged(run, name, guid, names)

    def preset_key_case(key, method):
        @case(f"sequences: {key} from a preset on a clone", covers=[method], write=True,
              doc=f"The value a sequence made from a preset file reads for {key} (the preset case's sequence, else one "
                  f"made and deleted here), set on a copy of the active sequence through set_settings {key} (its own "
                  "request), read back with sequence.settings; the copy deleted. Not judged (SKIP, claims nothing) when "
                  "the copy already has that value.")
        def run_key(run):
            name = f"sequences: {key}"
            vals = preset_values(run, name)
            if not vals:
                return
            guid, names, guids = start(run)
            copy = make_copy(run, name, f"{run.label} {key}", quiet=True)
            if not copy:
                return
            try:
                cur = _current(run.query("sequence.settings", sequence=copy["guid"]), key)
                want = vals.get(key)
                if want is None or cur == want:
                    run.record("SKIP", f"{name}: not judged", f"the copy reads {cur!r}, the preset {want!r}")
                    return
                got = apply(run, run.rpc, name, [{"op": "sequence.set_settings", "sequence": copy["guid"], key: want}])
                rb = got["results"][0].get("readBack") or {}
                now = _current(run.query("sequence.settings", sequence=copy["guid"]), key)
                run.check(f"{name}: {cur!r} -> {want!r}", got.get("verified") is True and now == want,
                          f"readBack {rb.get('values', rb)}; sequence.settings reads {now!r}")
            except Exception as e:  # noqa: BLE001
                run.error(name, e, write=True)
            finally:
                delete(run, name, copy, quiet=True)
                sweep(run, name, guids, quiet=True)
                active_unchanged(run, name, guid, names, quiet=True)
        return run_key

    for _key, _method in PRESET_KEYS.items():
        if _key != "previewCodec":  # its own case below: a codec belongs to a preview file format
            preset_key_case(_key, _method)

    def preview_pair(run, guid):
        """(previewFileFormat, previewCodec) a sequence reads."""
        d = run.query("sequence.settings", sequence=guid)
        return _current(d, "previewFileFormat"), _current(d, "previewCodec")

    def codec_candidates(run, name, here, skip):
        """(format, codec, where) pairs Premiere itself produced, a codec of the copy's own format first: every other
        sequence of the project (sequence.settings, read only, at most CODEC_SCAN), else the preset's pair (a sequence
        made from the preset and deleted: only when the project gives none). Pairs equal to `here` are left out."""
        def usable(pairs):
            seen, out = set(), []
            for fmt, codec, where in pairs:
                if codec is None or fmt is None or (fmt, codec) == here or (fmt, codec) in seen:
                    continue
                seen.add((fmt, codec))
                out.append((fmt, codec, where))
            return sorted(out, key=lambda p: p[0] != here[0])  # stable: same format first

        pairs = []
        for s in listing(run)["sequences"][:CODEC_SCAN]:
            if s.get("guid") in skip:
                continue
            try:
                fmt, codec = preview_pair(run, s["guid"])
            except Exception:  # noqa: BLE001 - an unreadable sequence: the next one
                continue
            pairs.append((fmt, codec, f"sequence {s.get('name')!r}"))
        if usable(pairs):
            return usable(pairs)
        vals = preset_values(run, name) or {}
        return usable([(vals.get("previewFileFormat"), vals.get("previewCodec"),
                        f"preset {Path(vals.get('_file') or '').name}")])

    def set_quiet(run, name, guid, ops_fields):
        """sequence.set_settings on the copy; (verified, readBack) without recording a step (a VERIFY_FAILED gives its
        readBack, committed on the copy); any other error is raised."""
        try:
            got = apply(run, run.rpc, name, [dict({"op": "sequence.set_settings", "sequence": guid}, **ops_fields)])
            return got.get("verified") is True, (got.get("results") or [{}])[0].get("readBack") or {}
        except Exception as e:  # noqa: BLE001
            if getattr(e, "code", None) != "VERIFY_FAILED":
                raise
            data = e.data if isinstance(getattr(e, "data", None), dict) else {}
            return False, (data.get("results") or [{}])[0].get("readBack") or {}

    @case("sequences: previewCodec with its file format on a clone", covers=["SequenceSettings#setPreviewCodec"],
          write=True,
          doc="A codec belongs to a preview file format (full2, b72: 'MPEG I-Frame' asked alone while the copy's format "
              "was QuickTime read back unchanged). On a copy of the active sequence: a (format, codec) pair Premiere "
              "itself produced (another sequence of the project, else the preset's; a codec of the copy's own format "
              "first) set through set_settings, format and codec in ONE request (the panel sets the format first), read "
              "back with sequence.settings. When the format changes too, a format-only request goes first and the codec "
              "it brings is read, so a codec the format brings by itself is never taken for the setter's work (that "
              "pair is then not judged). A codec that does not stick is a KNOWN_ISSUE with what was asked and read "
              "(no PASS: the setter is left for the excluded list). The copy deleted.")
    def case_preview_codec(run):
        name = "sequences: previewCodec"
        guid, names, guids = start(run)
        copy = make_copy(run, name, f"{run.label} previewCodec", quiet=True)
        if not copy:
            return
        tried = []
        try:
            here = preview_pair(run, copy["guid"])
            pairs = codec_candidates(run, name, here, {copy["guid"]})
            if not pairs:
                return run.record("SKIP", f"{name}: not judged", f"no other (format, codec) pair than the copy's {here}")
            for fmt, codec, where in pairs[:CODEC_TRIES]:
                now = preview_pair(run, copy["guid"])
                if (fmt, codec) == now:  # an earlier try left the copy there: nothing to show
                    tried.append(f"{where} {fmt!r}/{codec!r}: the copy reads that already (not judged)")
                    continue
                if fmt != now[0]:
                    set_quiet(run, f"{name} format only", copy["guid"], {"previewFileFormat": fmt})
                    brought = preview_pair(run, copy["guid"])
                    if brought == (fmt, codec):
                        tried.append(f"{where} {fmt!r}/{codec!r}: the format alone brings that codec (not judged)")
                        continue
                    now = brought
                ok, rb = set_quiet(run, name, copy["guid"], {"previewFileFormat": fmt, "previewCodec": codec})
                got = preview_pair(run, copy["guid"])
                if ok and got == (fmt, codec):
                    return run.record("PASS", f"{name}: {now[1]!r} -> {codec!r} ({fmt!r})",
                                      f"{where}; readBack {rb.get('values')}; sequence.settings reads {got}"
                                      + (f"; before: {'; '.join(tried)}" if tried else ""))
                tried.append(f"{where} {fmt!r}/{codec!r}: readBack {rb.get('values')} ignored {rb.get('ignored')}, "
                             f"sequence.settings reads {got}")
            if all(t.endswith("(not judged)") for t in tried):
                return run.record("SKIP", f"{name}: not judged", "; ".join(tried))
            run.record("KNOWN_ISSUE", f"{name}: Premiere kept its codec",
                       f"copy {here}; SequenceSettings#setPreviewCodec awaited before createSetSettingsAction, its format "
                       f"set first in the same request: {'; '.join(tried)}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            delete(run, name, copy, quiet=True)
            sweep(run, name, guids, quiet=True)
            active_unchanged(run, name, guid, names, quiet=True)

    @case("sequences: create, open, close, delete",
          covers=["Project#createSequence", "Project#openSequence", "Project#closeSequence", "Project#deleteSequence"],
          write=True,
          doc="Create an empty sequence (dry run first; the active sequence must stay), open it (it becomes active), "
              "close it, switch back to the original if needed, delete it (dry run first).")
    def case_lifecycle(run):
        name = "sequences: lifecycle"
        guid, names, guids = start(run)
        title = f"{run.label} new"
        free = free_rpc(run)
        made = None
        try:
            create = [{"op": "sequence.create", "name": title}]
            dry = apply(run, run.rpc, name, create, dry_run=True)
            run.check(f"{name}: create dry run changes nothing", dry.get("dryRun") is True and
                      [s["name"] for s in listing(run)["sequences"]] == names, f"{dry.get('notUndoable')}")
            got = apply(run, run.rpc, name, create)
            rb = got["results"][0].get("readBack") or {}
            made = rb.get("created")
            run.check(f"{name}: created, the active sequence kept", bool(made) and active_guid(run) == guid,
                      f"{made}; Premiere switched: {rb.get('activeChangedByPremiere')}, restored: {rb.get('activeRestored')}")
            if not made:
                return
            opened = apply(run, free, name, [{"op": "sequence.open", "sequence": made["guid"]}])
            run.check(f"{name}: opened (active)", opened.get("verified") is True, f"{opened['results'][0].get('readBack')}")
            closed = apply(run, free, name, [{"op": "sequence.close", "sequence": made["guid"]}])
            run.check(f"{name}: closed", closed.get("verified") is True, f"{closed['results'][0].get('readBack')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if back_to(run, name, free, guid):
                if made:
                    delete(run, name, {"name": made.get("name") or title, "guid": made["guid"]})
                sweep(run, name, guids)
            active_unchanged(run, name, guid, names)

    @case("sequences: create from media", covers=["Project#createSequenceFromMedia"], write=True,
          doc="Create a sequence from the first project item with media (query bins; dry run first), check it is "
              "new, the active sequence kept; delete it.")
    def case_from_media(run):
        name = "sequences: from media"
        guid, names, guids = start(run)
        free = free_rpc(run)
        made = None
        try:
            entries = run.query("bins").get("entries") or []
            item = next((e for e in entries if e.get("kind") == "clip" and e.get("mediaPath")), None)
            if not item:
                run.record("SKIP", name, "no project item with media")
                return
            ops = [{"op": "sequence.create_from_media", "name": f"{run.label} from media", "items": [item["path"]]}]
            dry = apply(run, run.rpc, name, ops, dry_run=True)
            run.check(f"{name}: dry run changes nothing", [s["name"] for s in listing(run)["sequences"]] == names,
                      f"{dry['results'][0].get('target')}")
            got = apply(run, run.rpc, name, ops)
            rb = got["results"][0].get("readBack") or {}
            made = rb.get("created")
            run.check(f"{name}: created, the active sequence kept", bool(made) and active_guid(run) == guid,
                      f"{made} from {item['path']!r}, bin {rb.get('bin')!r}; switched: {rb.get('activeChangedByPremiere')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if made is not None or len(listing(run, free)["sequences"]) != len(names):
                if back_to(run, name, free, guid):
                    if made:
                        delete(run, name, made)
                    sweep(run, name, guids)
            active_unchanged(run, name, guid, names)

    @case("sequences: subsequence on a clone", covers=["Sequence#createSubsequence"], write=True,
          doc="Copy the active sequence, make the copy active (a request not pinned to the original), set its in / out "
              "to 0-1 s and make a subsequence in one request, switch back, delete the subsequence and the copy.")
    def case_subsequence(run):
        name = "sequences: subsequence"
        guid, names, guids = start(run)
        copy = make_copy(run, name, f"{run.label} subsequence")
        if not copy:
            return
        free = free_rpc(run)
        made = None
        try:
            run.ops.set_active_sequence(free, guid=copy["guid"])
            got = apply(run, free, name, [{"op": "sequence.set_in_out", "inSeconds": 0, "outSeconds": 1},
                                          {"op": "sequence.subsequence", "fromSeconds": 0, "toSeconds": 1}])
            rb = got["results"][1].get("readBack") or {}
            made = rb.get("created")
            run.check(f"{name}: subsequence made, the copy still active", bool(made) and active_guid(run, free) ==
                      copy["guid"], f"{made}, range {rb.get('range')}, switched: {rb.get('activeChangedByPremiere')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if back_to(run, name, free, guid):
                if made:
                    delete(run, name, made)
                delete(run, name, copy)
            sweep(run, name, guids)
            active_unchanged(run, name, guid, names)

    def scene_markers(run, free, refs):
        """Marker counts now: the copy's (it is the active sequence) and each project item's (markers.details item)."""
        seq = len(run.ops.list_markers(free).get("markers") or [])
        items = {}
        for ref in refs:
            try:
                items[ref] = run.ops.query(free, what="markers.details", params={"item": ref}).get("count")
            except Exception as e:  # noqa: BLE001 - reported as unreadable
                items[ref] = f"unreadable: {e}"
        return seq, items

    def track_clips(run, free, label):
        tracks = run.ops.query(free, what="clips").get("tracks") or []
        return len(next((t.get("clips") or [] for t in tracks if t.get("label") == label), []))

    def scene_once(run, operation):
        """One detection on a copy of its own: select the shortest video clip, scene.detect_edits, poll, delete."""
        name = f"sequences: scene detection ({operation})"
        guid, names, guids = start(run)
        copy = make_copy(run, name, f"{run.label} scenes {operation}", quiet=True)
        if not copy:
            return
        free = free_rpc(run)
        skipped = False
        try:
            run.ops.set_active_sequence(free, guid=copy["guid"])
            tracks = run.ops.query(free, what="clips").get("tracks") or []
            clips = [(t["label"], c) for t in tracks if t.get("kind") == "video" for c in t.get("clips") or []]
            if not clips:
                skipped = True
                run.record("SKIP", name, "the copy has no video clip to select")
                return
            label, clip = min(clips, key=lambda lc: lc[1]["end"] - lc[1]["start"])
            run.ops.select_items(free, track=[label], at=(clip["start"] + clip["end"]) / 2)
            on_track = track_clips(run, free, label)
            got = apply(run, free, name, [{"op": "scene.detect_edits", "operation": operation}])
            rb = got["results"][0].get("readBack") or {}
            before = rb.get("before") or {}
            refs = sorted((before.get("itemMarkers") or {}).keys())
            run.check(f"{name}: ran on {label} {clip.get('name')!r}", got.get("verified") is True,
                      f"returned {rb.get('returned')!r}; before {before}, after {rb.get('after')}, "
                      f"new markers on {rb.get('newMarkersOn')}; the call {rb.get('call')}")
            # the call only starts the detection (Promise<boolean>): poll while the copy is still the active sequence
            t0, waited = time.monotonic(), 0.0
            while True:
                if operation == "cuts":
                    now = track_clips(run, free, label)
                    done = now > on_track
                else:
                    seq_n, item_n = scene_markers(run, free, refs)
                    where = (["sequence"] if seq_n > (before.get("markers") or 0) else []) + [
                        f"item {r}" for r, n in item_n.items()
                        if isinstance(n, int) and isinstance((before.get("itemMarkers") or {}).get(r), int)
                        and n > before["itemMarkers"][r]]
                    done = bool(where)
                waited = time.monotonic() - t0
                if done or waited >= SCENE_WAIT_S:
                    break
                time.sleep(SCENE_POLL_S)
            polled = f"after {waited:.0f} s of polling every {SCENE_POLL_S} s"
            if operation == "cuts":
                run.check(f"{name}: clips on {label} after the detection", done,
                          f"{on_track} before, {now} now, {polled}" + ("" if done else
                          f"; no new cut in {SCENE_WAIT_S} s: slower than that, or no scene change in {clip.get('name')!r}"))
            else:
                run.check(f"{name}: new markers after the detection", done,
                          f"on {where or 'nothing'} (sequence {before.get('markers')} -> {seq_n}; items "
                          f"{before.get('itemMarkers')} -> {item_n}), {polled}" + ("" if done else
                          f"; none in {SCENE_WAIT_S} s: slower than that, or no scene change in {clip.get('name')!r}"))
                # markers on a project item outlive the copy (its clips share the project items) and the bridge has no
                # op that removes an item's markers: reported, left for the user
                was = before.get("itemMarkers") or {}
                grown = {r: n - was[r] for r, n in item_n.items()
                         if isinstance(n, int) and isinstance(was.get(r), int) and n > was[r]}
                run.left.setdefault("itemMarkers", []).extend(
                    f"{d} scene marker(s) on project item {r} (remove them in Premiere)" for r, d in grown.items())
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if back_to(run, name, free, guid, skipped):
                delete(run, name, copy, skipped)
                sweep(run, name, guids, skipped)
            active_unchanged(run, name, guid, names, skipped)

    @case("sequences: scene edit detection on a clone", covers=["SequenceUtils.performSceneEditDetectionOnSelection"],
          write=True,
          doc="Twice, each on a copy of the active sequence made active: select the shortest clip on its video tracks "
              "(select_items: the Timeline selection, which the op passes as Sequence#getSelection) and run "
              "scene.detect_edits, recording what its Promise resolved to and after how long. markers (CREATEMARKER): "
              "re-read the copy's markers and the markers of the selected clip's project item (markers.details item) every 2 s for up to 90 s and report where new ones "
              "appeared (none: FAIL; item markers outlive the copy: listed under leftBehind.itemMarkers). cuts "
              "(APPLYCUT): count the clips on that track before and, polled the same way, after (no more: FAIL). Each "
              "copy is deleted, the original made active again. Skipped when the copy has no video clip.")
    def case_scene(run):
        for operation in ("markers", "cuts"):
            if not run.can_write(f"sequences: scene detection ({operation})"):
                return
            scene_once(run, operation)
