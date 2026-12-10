"""Live evidence cases for the effects category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

The write cases that need a clip of their own work in the runner's scratch region only: u._razor_setup imports
--media's B-roll into the run's own bin and places it after the end of every clip on the top video track;
u._razor_teardown removes what the run placed (dry run first), removes the bin and compares the timeline and the
project items with what they were before. Without --media they are skipped.

  effect.set_instance_name          on the scratch clip: a dry run (nothing may change), then Motion's instance name
                                    through apply_ops, read back by query effect.components (display and match name
                                    unchanged); the clip goes with the teardown
  keyframes.interpolation (write)
                                    on the scratch clip: three Opacity keys made by set_params with interpolation hold,
                                    read by query keyframes.interpolation (modes HOLD, values, times, the source that
                                    gave the mode), then set_params interpolation linear and read again
  preset.save                       two scratch clips: the first's Motion (scale 137, rotation 12) saved as a .prfpset in
                                    the run folder (dry run first), the file checked and listed, applied to the second
                                    clip with apply_preset, Motion compared; the file deleted
  mogrt.set_text                    only on a MOGRT / graphics clip the test project already has (the bridge has no
                                    public action that inserts one: api_smoke's mogrt case only, and inserting may raise
                                    a font dialog): the first text layer's text (and its font size, when the template
                                    lets it change), a dry run first, read back by query mogrt.text, then put back as
                                    it was (loud when that fails); else SKIP
  mogrt: insert and remove          query mogrt.installed_path; Premiere's own "Basic Title.mogrt" (from that folder when
                                    it holds one, else the Premiere (Beta) install on the test machine, else SKIP) put
                                    after the end of every clip on the top video track by apply_ops mogrt.insert (dry
                                    run first), the clip read back; then the clip removed (remove_items, dry run first),
                                    the project items and bins the insert made removed (remove_project_items, dry run
                                    first) and the timeline and items compared with before
  mogrt: text                       the same insert; mogrt.text asked again for up to 5 s until it lists a text layer,
                                    read (every getter), changed by mogrt.set_text (text, font size, all caps, small
                                    caps), read back; the "mogrt text: MogrtText" steps alone credit the MogrtText
                                    methods (a JSON text layer is recorded under "json"); then font name (ArialMT,
                                    else Arial), faux bold, faux italic, each its own request when editable, and the
                                    MogrtComment entries' text, each credited by its own steps; the same cleanup
  effects reads
                                    read only: effect.components of the first video clip, keyframes.interpolation of the
                                    first keyframed param query clip finds, mogrt.text of the first clip with text
  ObjectMaskUtils.hasObjectMask     read only: effect.components of the first video clip gives a boolean for every
                                    component (its argument, the component, is a guess: null and objectMaskError when
                                    it is wrong)
"""

import time
import os
from pathlib import Path

INSTANCE_COVERS = ["Component#createSetInstanceNameAction", "Component#getInstanceName"]
MODE_COVERS = ["Keyframe#getTemporalInterpolationMode"]  # reached through ComponentParam#findNearestKeyframe (no row of its own)
TEXT_COVERS = ["MogrtText#getText", "MogrtText#setText", "MogrtText#isFontSizeEditable", "MogrtText#isUniformStyling"]
READ_COVERS = ["Component#getInstanceName"]
PRESET_COVERS = ["EffectPresets#createFile"]
MASK_COVERS = ["ObjectMaskUtils#hasObjectMask"]  # "#": scripts/uxp_coverage.py splits class and method there
INSERT_COVERS = ["SequenceEditor#getInstalledMogrtPath", "SequenceEditor#insertMogrtFromPath"]
# "mogrt: text" credits these from its "mogrt text: MogrtText ..." steps only (a MogrtText, or an object with its methods)
MOGRT_TEXT_COVERS = ["MogrtText#getText", "MogrtText#getFontName", "MogrtText#getFontSize", "MogrtText#getAllCaps",
                     "MogrtText#getSmallCaps", "MogrtText#getFauxBold", "MogrtText#getFauxItalic",
                     "MogrtText#isUniformStyling", "MogrtText#isFontNameEditable", "MogrtText#isFontSizeEditable",
                     "MogrtText#isFauxStylesEditable", "MogrtText#setText", "MogrtText#setFontSize",
                     "MogrtText#setAllCaps", "MogrtText#setSmallCaps"]
TEXT_STEP = "mogrt text"
TEXT_WAIT_S = 5.0  # mogrt.text asked again until it lists a text layer
# fix-live-7: "mogrt: text" credits these from steps of their own, each prefix a sibling of "mogrt text: MogrtText" (none
# starts with another), so a font the template refuses never fails the getters / setters credited above
FONT_STEP = f"{TEXT_STEP}: font name"
BOLD_STEP = f"{TEXT_STEP}: faux bold"
ITALIC_STEP = f"{TEXT_STEP}: faux italic"
COMMENT_STEP = f"{TEXT_STEP}: comment"
EXTRA_TEXT_COVERS = {FONT_STEP: ["MogrtText#setFontName"], BOLD_STEP: ["MogrtText#setFauxBold"],
                     ITALIC_STEP: ["MogrtText#setFauxItalic"], COMMENT_STEP: ["MogrtComment#getText"]}
# fonts every Windows install has; the layer reads a PostScript name (live b72: "SimSun-ExtB"), so ArialMT first
FONT_PICKS = ("ArialMT", "Arial")
# Premiere's own title template: from the folder getInstalledMogrtPath names when it holds one, else the Premiere (Beta)
# install (_bundled; live b72 the call named the user's own template folder in the roaming profile, not the install's).
BASIC_TITLE = "Basic Title.mogrt"
# an After Effects template Premiere ships: its Graphic Parameters hold real MogrtText (live b72, 9 Dec 2026)
AE_TITLE = "[AE] Sports Package/Sports Lower Third Side.mogrt"
KEYFRAME_SOURCE = "Keyframe#getTemporalInterpolationMode (ComponentParam#findNearestKeyframe)"
MAX_SCAN = 60  # clips scanned for a MOGRT / keyframed param


def _bundled(rel: str) -> Path:
    """A file under the "Essential Graphics" folder of an installed Premiere (Beta first, then the release), searched in
    PAB_LIVE_ADOBE_ROOTS (os.pathsep between folders), then the Adobe folder in %ProgramFiles%; the first existing match, else the
    path under the last root (it then does not exist)."""
    roots = [Path(r) for r in os.environ.get("PAB_LIVE_ADOBE_ROOTS", "").split(os.pathsep) if r]
    roots.append(Path(os.environ.get("ProgramFiles", "")) / "Adobe")
    for root in roots:
        for app in sorted(root.glob("Adobe Premiere Pro*"), key=lambda p: ("(Beta)" not in p.name, p.name)):
            if (app / "Essential Graphics" / rel).is_file():
                return app / "Essential Graphics" / rel
    return roots[-1] / "Adobe Premiere Pro (Beta)" / "Essential Graphics" / rel


def register(case, u):
    """case: uxp_live.case (decorator: name, covers=["Class#method"], write=bool, doc=...); u: the uxp_live module
    (u.LiveRun's helpers through the `run` argument each case receives: run.query, run.apply, run.rpc, run.ops,
    run.record / run.check / run.error, run.can_write, run.label; u._top_video_track(run), u._track_name(run, label))."""

    def near(a, b, tol):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= tol

    def mid(c):
        return (c["start"] + c["end"]) / 2

    def components(run, track, at):
        return run.query("effect.components", track=track, atSeconds=at)

    def apply_one(run, name, op, scratch=True):
        """apply_ops with one op; the reply, or None (recorded). scratch: the op is on the run's scratch clip (the
        region's placements are captured after it)."""
        try:
            got = run.apply([op], name)
        except Exception as e:  # noqa: BLE001 - VERIFY_FAILED and the rest are recorded; the teardown still runs
            run.error(name, e, write=True)
            return None
        finally:
            if scratch:
                run.capture()
        res = (got.get("results") or [{}])[0]
        run.check(f"{name}: verified by the panel", got.get("verified") is True, f"readBack {res.get('readBack')}")
        return got

    def video_clips(run):
        return [c for c in run.timeline() if c["kind"] == "video" and c["end"] > c["start"]][:MAX_SCAN]

    # ------------------------------------------------------------------ effect.set_instance_name

    @case("effect.set_instance_name", write=True, covers=INSTANCE_COVERS,
          doc="Place a test clip after the sequence end (--media); read its components (effect.components); a dry run "
              "of effect.set_instance_name on AE.ADBE Motion (nothing may change); set it; read back the instance name "
              "(match and display name unchanged); remove the clip.")
    def case_instance_name(run):
        name = "effect.set_instance_name"
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            at = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            before = components(run, run.vlabel, at)
            motion = next((e for e in before.get("entries") or [] if e.get("matchName") == "AE.ADBE Motion"), None)
            if not run.check(f"{name}: before", bool(motion) and isinstance(motion.get("instanceName"), str),
                             f"{[(e.get('matchName'), e.get('instanceName')) for e in before.get('entries') or []]}"):
                return
            op = {"op": "effect.set_instance_name", "track": run.vlabel, "atSeconds": at, "matchName": "AE.ADBE Motion",
                  "name": f"{run.label} motion"}
            try:
                dry = run.ops.apply_ops(run.rpc, ops=[op], dry_run=True)
                same = components(run, run.vlabel, at)
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and same == before,
                          f"before {(dry.get('results') or [{}])[0].get('before')}")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: dry run", e)
                return
            if not apply_one(run, name, op):
                return
            now = components(run, run.vlabel, at)
            got = next((e for e in now.get("entries") or [] if e.get("index") == motion.get("index")), {})
            run.check(f"{name}: effect.components reads the new name", got.get("instanceName") == op["name"]
                      and got.get("matchName") == "AE.ADBE Motion" and got.get("displayName") == motion.get("displayName"),
                      f"{motion.get('instanceName')!r} -> {got.get('instanceName')!r} (display {got.get('displayName')!r})")
        finally:
            u._razor_teardown(run)

    # ------------------------------------------------------------------ preset.save

    def motion_values(run, at):
        """Motion's Scale (param 1) and Rotation (param 4) on the top video track's clip under `at`, from query clip."""
        clip = run.ops.query(run.rpc, what="clip", track=run.vlabel, at=at).get("clip") or {}
        motion = next((c for c in clip.get("components") or [] if c.get("matchName") == "AE.ADBE Motion"), {})
        params = {p.get("index"): p.get("value") for p in motion.get("params") or []}
        return {"scale": params.get(1), "rotation": params.get(4)}

    @case("preset.save", write=True, covers=PRESET_COVERS,
          doc="Place two test clips after the sequence end (--media); set the first one's Motion scale 137 and rotation "
              "12 (set_params); preset.save its Motion into a new .prfpset in the run folder (a dry run first: no file); "
              "check the file (there, not empty, XML; its first characters reported) and that list_effect_presets reads "
              "the preset from it; apply_preset it to the second clip and compare Motion scale / rotation with the "
              "first's; delete the file and remove the clips.")
    def case_preset_save(run):
        name = "preset.save"
        path = Path(run.out) / f"pab_live_preset_{run.run_id}.prfpset"
        pname = f"{run.label} preset"
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            at1 = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            second = run.insert(f"{name}: place a second test clip", "broll", clip["end"] + 1.0)
            if not second:
                return
            at2 = second["start"] + min(1.0, (second["end"] - second["start"]) / 4)
            vt = int(run.vlabel[1:]) - 1
            try:
                run.rpc("set_params", {"videoTrack": vt, "atSeconds": at1, "undoLabel": f"{run.label}: preset source",
                                       "components": [{"matchName": "AE.ADBE Motion", "params": [
                                           {"index": 1, "value": 137}, {"index": 4, "value": 12}]}]})
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: set_params on the first clip", e, write=True)
                return
            finally:
                run.capture()
            want = motion_values(run, at1)
            if not run.check(f"{name}: the first clip reads scale 137, rotation 12",
                             near(want["scale"], 137, 1e-3) and near(want["rotation"], 12, 1e-3), f"{want}"):
                return
            op = {"op": "preset.save", "track": run.vlabel, "atSeconds": at1, "components": ["AE.ADBE Motion"],
                  "path": str(path), "name": pname, "description": "ppro-agent-bridge live test"}
            try:
                dry = run.ops.apply_ops(run.rpc, ops=[op], dry_run=True)
                run.check(f"{name}: dry run writes nothing", dry.get("dryRun") is True and not path.exists(),
                          f"{(dry.get('results') or [{}])[0].get('after')}")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: dry run", e)
                return
            if not apply_one(run, name, op):
                return
            head = path.read_bytes()[:120] if path.is_file() else b""
            run.check(f"{name}: the file is written", path.is_file() and path.stat().st_size > 0
                      and head.lstrip().startswith(b"<?xml"),
                      f"{path} ({path.stat().st_size if path.is_file() else 0} bytes), starts {head[:80]!r}")
            try:
                listed = run.ops.list_effect_presets(run.rpc, file=str(path))
                names = [x.get("name") for x in listed.get("presets") or []]
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: list_effect_presets reads the file", e)
                return
            if not run.check(f"{name}: list_effect_presets reads it", pname in names, f"presets {names}"):
                return
            try:
                run.ops.apply_preset(run.rpc, track=run.vlabel, preset=pname, at=at2, file=str(path),
                                     label=f"{run.label}: apply the saved preset")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: apply_preset to the second clip", e, write=True)
                return
            finally:
                run.capture()
            got = motion_values(run, at2)
            run.check(f"{name}: the second clip reads the first's Motion", near(got["scale"], want["scale"], 1e-3)
                      and near(got["rotation"], want["rotation"], 1e-3), f"first {want}, second {got}")
        finally:
            try:
                if path.exists():
                    path.unlink()
                run.check(f"{name}: preset file deleted", not path.exists(), str(path))
            except OSError as e:
                run.error(f"{name}: delete {path}", e)
            u._razor_teardown(run)

    # ------------------------------------------------------------------ keyframes.interpolation

    def interpolation(run, at):
        return run.query("keyframes.interpolation", track=run.vlabel, atSeconds=at, matchName="AE.ADBE Opacity", index=0)

    @case("keyframes.interpolation (write)", write=True, covers=MODE_COVERS,
          doc="Place a test clip after the sequence end (--media); set_params puts three Opacity keys on it (clip time "
              "0.5 / 1.0 / 1.5 s: 100 / 50 / 100) with interpolation hold; query keyframes.interpolation reads three "
              "keys, HOLD each, from Keyframe#getTemporalInterpolationMode; set_params interpolation linear; read "
              "LINEAR; remove the clip.")
    def case_interpolation(run):
        name = "keyframes.interpolation"
        try:
            clip = u._razor_setup(run, name)
            if not clip:
                return
            at = clip["start"] + min(1.0, (clip["end"] - clip["start"]) / 4)
            vt = int(run.vlabel[1:]) - 1
            keys = [{"t": 0.5, "value": 100}, {"t": 1.0, "value": 50}, {"t": 1.5, "value": 100}]
            try:
                run.rpc("set_params", {"videoTrack": vt, "atSeconds": at, "undoLabel": f"{run.label}: hold keys",
                                       "components": [{"matchName": "AE.ADBE Opacity", "params": [
                                           {"index": 0, "timeBase": "clip", "keyframes": keys, "interpolation": "hold"}]}]})
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: set_params hold keys", e, write=True)
                return
            finally:
                run.capture()
            got = interpolation(run, at)
            entries = got.get("entries") or []
            want_at = [clip["start"] + k["t"] for k in keys]
            run.check(f"{name}: three keys, HOLD, at the times and values set", len(entries) == 3
                      and all(e.get("mode") == 4 and e.get("modeName") == "HOLD" for e in entries)
                      and all(near(e.get("sequenceSeconds"), w, run.frame) for e, w in zip(entries, want_at))
                      and all(near(e.get("value"), k["value"], 1e-3) for e, k in zip(entries, keys)),
                      f"{[(e.get('t'), e.get('sequenceSeconds'), e.get('value'), e.get('modeName')) for e in entries]}")
            run.check(f"{name}: the mode came from Keyframe#getTemporalInterpolationMode",
                      bool(entries) and all(e.get("source") == KEYFRAME_SOURCE for e in entries),
                      f"sources {[e.get('source') for e in entries]}; errors {(got.get('clip') or {}).get('sourceErrors')}")
            try:
                run.rpc("set_params", {"videoTrack": vt, "atSeconds": at, "undoLabel": f"{run.label}: linear keys",
                                       "components": [{"matchName": "AE.ADBE Opacity", "params": [
                                           {"index": 0, "interpolation": "linear"}]}]})
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: set_params linear", e, write=True)
                return
            entries = interpolation(run, at).get("entries") or []
            run.check(f"{name}: LINEAR after set_params linear", len(entries) == 3
                      and all(e.get("mode") == 0 for e in entries), f"{[e.get('modeName') for e in entries]}")
        finally:
            u._razor_teardown(run)

    # ------------------------------------------------------------------ mogrt.set_text

    def first_text(run):
        """The first clip on a video track with a MOGRT text layer that is not keyframed: (clip, mogrt.text reply,
        entry), or None."""
        for c in video_clips(run):
            try:
                got = run.query("mogrt.text", track=c["track"], atSeconds=mid(c))
            except Exception:  # noqa: BLE001 - an unreadable clip is no candidate
                continue
            entry = next((e for e in got.get("entries") or [] if e.get("kind") == "text" and not e.get("keyframed")), None)
            if entry:
                return c, got, entry
        return None

    @case("mogrt.set_text", write=True, covers=TEXT_COVERS,
          doc="Only on a MOGRT / graphics clip the test project already has (else SKIP: the bridge cannot insert one "
              "without api_smoke, and inserting may raise a font dialog): its first text layer's text, and its font "
              "size when editable, a dry run first; read back by mogrt.text; put back as it was.")
    def case_set_text(run):
        name = "mogrt.set_text"
        found = first_text(run)
        if not found:
            run.record("SKIP", name, f"no MOGRT / graphics clip with a text layer among the first {MAX_SCAN} video clips "
                                     "of the active sequence (the bridge has no public action that inserts one)")
            return
        clip, before, entry = found
        at = mid(clip)
        op = {"op": "mogrt.set_text", "track": clip["track"], "atSeconds": at, "layer": entry["layer"],
              "text": f"{run.label} text"}
        undo = {"op": "mogrt.set_text", "track": clip["track"], "atSeconds": at, "layer": entry["layer"],
                "text": entry.get("text")}
        size = entry.get("fontSize")
        if (entry.get("editable") or {}).get("fontSize") is True and isinstance(size, (int, float)):
            op["fontSize"] = size + 1
            undo["fontSize"] = size
        changed = False
        try:
            try:
                dry = run.ops.apply_ops(run.rpc, ops=[op], dry_run=True)
                same = run.query("mogrt.text", track=clip["track"], atSeconds=at)
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and same == before,
                          f"{clip['track']} {clip.get('name')!r} layer {entry['layer']}: before "
                          f"{(dry.get('results') or [{}])[0].get('before')}")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: dry run", e)
                return
            changed = True
            if not apply_one(run, name, op, scratch=False):
                return
            now = run.query("mogrt.text", track=clip["track"], atSeconds=at)
            got = next((e for e in now.get("entries") or [] if e.get("layer") == entry["layer"]), {})
            run.check(f"{name}: mogrt.text reads the new text", got.get("text") == op["text"]
                      and ("fontSize" not in op or near(got.get("fontSize"), op["fontSize"], 1e-3)),
                      f"{entry.get('text')!r} / {size} -> {got.get('text')!r} / {got.get('fontSize')}")
        finally:
            if changed:
                try:
                    run.apply([undo], f"{name} put back")
                    back = run.query("mogrt.text", track=clip["track"], atSeconds=at)
                    again = next((e for e in back.get("entries") or [] if e.get("layer") == entry["layer"]), {})
                    run.check(f"{name}: put back", again.get("text") == entry.get("text")
                              and ("fontSize" not in undo or near(again.get("fontSize"), size, 1e-3)),
                              f"{again.get('text')!r} / {again.get('fontSize')}")
                except Exception as e:  # noqa: BLE001
                    run.error(f"{name}: PUT BACK FAILED (set layer {entry['layer']} of {clip['track']} "
                              f"{clip.get('name')!r} back to {entry.get('text')!r} by hand)", e, write=True)
                    run.left.setdefault("mogrtText", []).append({"track": clip["track"], "atSeconds": at,
                                                                 "layer": entry["layer"], "text": entry.get("text")})


    # ------------------------------------------------------------------ mogrt.insert

    def item_ref(i):
        return f"{i['bin']}/{i['name']}" if i.get("bin") else i["name"]

    def bins_now(run):
        return {e.get("path") for e in run.query("bins").get("entries") or [] if e.get("kind") == "bin"}

    def remove_new_items(run, name, before_items, before_bins):
        """The project items and bins that appeared since before_* (the template the insert brought in), removed with
        remove_project_items after a dry run that must list exactly them."""
        key = lambda i: (i.get("bin") or "", i.get("name"), i.get("mediaPath"))  # noqa: E731
        old = {key(i) for i in before_items}
        new_items = [item_ref(i) for i in run.ops.list_project_items(run.rpc).get("items") or [] if key(i) not in old]
        new_bins = sorted(b for b in bins_now(run) - before_bins if b)
        top_bins = [b for b in new_bins if not any(b.startswith(o + "/") for o in new_bins if o != b)]
        loose = [r for r in new_items if not any(r.startswith(b + "/") for b in top_bins)]
        if not loose and not top_bins:
            return run.record("PASS", f"{name}: no project item to remove", "the insert added none")
        inside = lambda r: r in new_items or r in top_bins or any(r.startswith(b + "/") for b in top_bins)  # noqa: E731
        try:
            dry = run.ops.remove_project_items(run.rpc, item=loose or None, bin=top_bins or None, dry_run=True)
            listed = sorted(str(i.get("ref")) for i in dry.get("items") or [])
            if dry.get("wouldRefuse") or not all(inside(r) for r in listed):
                run.left["projectItems"].extend(loose + [f"bin {b}" for b in top_bins])
                return run.record("FAIL", f"{name}: remove the template's items", f"the dry run lists {listed} "
                                  f"(refuse: {dry.get('wouldRefuse')}), expected only {loose + top_bins}: not removing")
            run.ops.remove_project_items(run.rpc, item=loose or None, bin=top_bins or None,
                                         label=f"{run.label}: {name} items")
        except Exception as e:  # noqa: BLE001
            run.left["projectItems"].extend(loose + [f"bin {b}" for b in top_bins])
            return run.error(f"{name}: remove the template's items", e, write=True)
        run.check(f"{name}: the template's items removed", not any(
            key(i) not in old for i in run.ops.list_project_items(run.rpc).get("items") or [])
            and not (bins_now(run) - before_bins), f"items {loose}, bins {top_bins}")

    def mogrt_template(run, name):
        """Premiere's Basic Title.mogrt: from the folder mogrt.installed_path names, else the Premiere (Beta) install
        of the test machine; None (recorded) when neither holds it."""
        try:
            got = run.query("mogrt.installed_path")
            entry = (got.get("entries") or [{}])[0]
            folder = entry.get("path")
            run.check(f"{name}: mogrt.installed_path", isinstance(folder, str) and folder != "", f"{entry}")
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: mogrt.installed_path", e)
            folder = None
        # PAB_LIVE_MOGRT: another template (e.g. an After Effects one: Premiere's own "Basic Title" is a Premiere
        # graphic whose source text reads back empty on 27.1 b72; MogrtText seems to be for AE-made templates)
        override = os.environ.get("PAB_LIVE_MOGRT")
        candidates = (([Path(override)] if override else []) + [_bundled(AE_TITLE)]
                      + ([Path(folder) / BASIC_TITLE] if folder else []) + [_bundled(BASIC_TITLE)])
        path = next((c for c in candidates if c.is_file()), None)
        if not path:
            run.record("SKIP", f"{name}: template", f"no {BASIC_TITLE} in {[str(c.parent) for c in candidates]}")
        return path

    def mogrt_session(run, name, path, body=None):
        """Basic Title.mogrt put after the end of every clip on the top video track (mogrt.insert, dry run first),
        body(clip, mid) run on it, then the clip, the project items and bins the insert made removed (dry runs first)
        and the timeline and items compared with before. Steps are named `name: ...`."""
        run.files, run.items, run.placements = {}, {}, []
        run.before_timeline = run.timeline()
        run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
        before_bins = bins_now(run)
        if not run.plan_region():
            return
        at = run.region_start
        op = {"op": "mogrt.insert", "path": str(path), "track": run.vlabel, "atSeconds": at}
        try:
            try:
                dry = run.ops.apply_ops(run.rpc, ops=[op], dry_run=True)
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and not run.region_items(),
                          f"{(dry.get('results') or [{}])[0].get('target')}")
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: dry run", e)
            res = apply_one(run, name, op)
            if not res:
                return
            rb = (res.get("results") or [{}])[0].get("readBack") or {}
            clip = rb.get("clip") or {}
            if not run.check(f"{name}: the clip is there", clip.get("track") == run.vlabel
                             and near(clip.get("start"), at, run.frame / 2),
                             f"{clip}, returned {rb.get('returned')}, {rb.get('textLayers')} text layer(s) in the "
                             f"read-back, new items {rb.get('newItems')}"):
                return
            if body:
                body(clip, (clip.get("start", at) + clip.get("end", at + 1)) / 2)
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            run.capture()
            run.cleanup()
            if not run.left.get("clips"):
                remove_new_items(run, name, run.before_items, before_bins)
            run.compare_after()

    @case("mogrt: insert and remove", write=True, covers=INSERT_COVERS,
          doc="query mogrt.installed_path; Premiere's own Basic Title.mogrt (from that folder, else the Premiere (Beta) "
              "install of the test machine, else SKIP) inserted after the end of every clip on the top video track "
              "(apply_ops mogrt.insert, dry run first), the clip read back where it was put (its text is the case "
              "'mogrt: text'); then the clip, the project items and bins the insert made removed (dry runs first) and "
              "the timeline and items compared with before.")
    def case_mogrt_insert(run):
        name = "mogrt.insert"
        path = mogrt_template(run, name)
        if path:
            mogrt_session(run, name, path)

    def layer_now(run, track, at, layer):
        now = run.query("mogrt.text", track=track, atSeconds=at)
        return next((e for e in now.get("entries") or [] if e.get("layer") == layer), {})

    def set_font(run, track, at, layer):
        """fontName changed to the first of FONT_PICKS the layer takes (each in its own request); judged by mogrt.text
        read afterwards. A pick Premiere ignores (VERIFY_FAILED, committed on the scratch clip) is noted, not failed,
        so the next one can still pass."""
        before = layer.get("fontName")
        tried = []
        for font in [f for f in FONT_PICKS if f != before]:
            op = {"op": "mogrt.set_text", "track": track, "atSeconds": at, "layer": layer["layer"], "fontName": font}
            try:
                got = run.apply([op], f"{FONT_STEP} {font}")
                rb = (got.get("results") or [{}])[0].get("readBack") or {}
            except Exception as e:  # noqa: BLE001 - VERIFY_FAILED: Premiere kept another name; the next pick is tried
                if getattr(e, "code", None) != "VERIFY_FAILED":
                    return run.error(f"{FONT_STEP}: {font}", e, write=True)
                data = e.data if isinstance(getattr(e, "data", None), dict) else {}
                rb = ((data.get("results") or [{}])[0].get("readBack") or {})
            finally:
                run.capture()
            now = layer_now(run, track, at, layer["layer"]).get("fontName")
            tried.append(f"{font!r}: panel {rb.get('values')}, mogrt.text {now!r}")
            if now == font:
                return run.record("PASS", f"{FONT_STEP}: {before!r} -> {font!r}", "; ".join(tried))
        return run.record("FAIL", f"{FONT_STEP}: none of {list(FONT_PICKS)} taken",
                          "; ".join(tried) or f"the layer reads {before!r}")

    def set_flag(run, step, key, track, at, layer):
        """One faux style flipped in a request of its own, read back by the panel and by mogrt.text."""
        want = not bool(layer.get(key))
        op = {"op": "mogrt.set_text", "track": track, "atSeconds": at, "layer": layer["layer"], key: want}
        if not apply_one(run, f"{step} {want}", op):
            return
        now = layer_now(run, track, at, layer["layer"])
        run.check(f"{step}: mogrt.text reads {want}", now.get(key) is want, f"{key} {layer.get(key)} -> {now.get(key)}")

    def extras(run, track, at, layer, entries):
        """fix-live-7: font name, faux bold, faux italic (each its own request, when the template lets them change) and
        the MogrtComment entries' text; each under its own step prefix (EXTRA_TEXT_COVERS)."""
        comments = [e for e in entries if e.get("kind") == "comment"]
        real = [e for e in comments if e.get("source") == "MogrtComment"]
        if not real:
            run.record("SKIP", f"{COMMENT_STEP}: MogrtComment#getText",
                       f"no MogrtComment entry ({[(e.get('source'), e.get('param')) for e in comments] or 'no comment'})")
        else:
            # the panel reads each comment with getText (null when it is absent or throws; "" is a real answer)
            run.check(f"{COMMENT_STEP}: MogrtComment#getText", all(isinstance(e.get("text"), str) for e in real),
                      f"{[((e.get('param') or {}).get('name'), e.get('text')) for e in real]}")
        if layer.get("source") not in ("MogrtText", "MogrtText-like"):
            for step in (FONT_STEP, BOLD_STEP, ITALIC_STEP):
                run.record("SKIP", step, f"the text layer is {layer.get('source')}, not a MogrtText")
            return
        editable = layer.get("editable") or {}
        if editable.get("fontName") is True:
            set_font(run, track, at, layer)
        else:
            run.record("SKIP", FONT_STEP, f"the template does not let the font change (editable {editable})")
        if editable.get("fauxStyles") is True:
            set_flag(run, BOLD_STEP, "fauxBold", track, at, layer)
            set_flag(run, ITALIC_STEP, "fauxItalic", track, at, layer)
        else:
            for step in (BOLD_STEP, ITALIC_STEP):
                run.record("SKIP", step, f"the template does not let faux styles change (editable {editable})")

    @case("mogrt: text", write=True, covers=[],
          step_covers={f"{TEXT_STEP}: MogrtText": MOGRT_TEXT_COVERS, **EXTRA_TEXT_COVERS},
          doc="Basic Title.mogrt inserted as in 'mogrt: insert and remove'; mogrt.text asked again for up to "
              f"{TEXT_WAIT_S:g} s until it lists a text layer (Premiere adds a graphic's layers about a second after "
              "placing it); the layer's source says how its value was read. A MogrtText (or an object with its "
              "methods): every getter a value, mogrt.set_text text, font size (when editable), all caps and small "
              "caps, read back; those steps alone credit the MogrtText methods. Then, each in its own request and "
              "credited by its own steps only: the font name (when editable) to ArialMT, else Arial; faux bold, then "
              "faux italic (when faux styles are editable), each read back by mogrt.text; and every MogrtComment "
              "entry's text (MogrtComment#getText: a string). A JSON text layer: the same, recorded "
              "under 'json' (no MogrtText method runs). No text layer: a FAIL that credits nothing. Then the clip, "
              "the template's items and bins removed and the timeline and items compared with before.")
    def case_mogrt_text(run):
        name = TEXT_STEP
        path = mogrt_template(run, name)
        if not path:
            return

        def body(clip, mid_at):
            entries, waited = [], 0.0
            while True:
                # the inserted clip's own track (live b72: asking run.vlabel found nothing while the clip's track did)
                entries = run.query("mogrt.text", track=clip.get("track") or run.vlabel, atSeconds=mid_at).get("entries") or []
                if any(e.get("kind") == "text" for e in entries) or waited >= TEXT_WAIT_S:
                    break
                time.sleep(0.5)
                waited += 0.5
            layer = next((e for e in entries if e.get("kind") == "text"), None)
            if not run.check(f"{name}: a text layer", layer is not None,
                             f"after {waited:g} s: {[(e.get('kind'), e.get('source'), e.get('param')) for e in entries] or 'nothing'}"
                             + ("" if layer else " (api_smoke --b72-writes b72_mogrt_dump shows what the params hold)")):
                return
            part = f"{name}: {'json' if layer.get('source') == 'json' else 'MogrtText'}"
            editable = layer.get("editable") or {}
            run.check(f"{part}: mogrt.text reads every getter", isinstance(layer.get("text"), str)
                      and isinstance(layer.get("fontName"), str) and isinstance(layer.get("fontSize"), (int, float))
                      and all(isinstance(layer.get(k), bool) for k in ("allCaps", "smallCaps", "fauxBold", "fauxItalic",
                                                                       "uniformStyling"))
                      and all(isinstance(editable.get(k), bool) for k in ("fontName", "fontSize", "fauxStyles")),
                      f"source {layer.get('source')} {layer.get('via') or ''}, "
                      f"{ {k: layer.get(k) for k in ('text', 'fontName', 'fontSize', 'allCaps', 'smallCaps', 'fauxBold', 'fauxItalic', 'uniformStyling', 'editable')} }")
            track = clip.get("track") or run.vlabel
            # all caps and small caps are exclusive in a text style: asked together, Premiere kept small caps (live
            # b72); so the text, font size and all caps first, small caps in a request of its own
            change = {"op": "mogrt.set_text", "track": track, "atSeconds": mid_at, "layer": layer["layer"],
                      "text": f"{run.label} title", "allCaps": not bool(layer.get("allCaps"))}
            if editable.get("fontSize") is True and isinstance(layer.get("fontSize"), (int, float)):
                change["fontSize"] = float(layer["fontSize"]) + 10
            if not apply_one(run, f"{part}: mogrt.set_text", change):
                return
            caps = {"op": "mogrt.set_text", "track": track, "atSeconds": mid_at, "layer": layer["layer"],
                    "smallCaps": not bool(layer.get("smallCaps")), "allCaps": False}
            if not apply_one(run, f"{part}: mogrt.set_text (small caps)", caps):
                return
            change["smallCaps"], change["allCaps"] = caps["smallCaps"], False
            now = run.query("mogrt.text", track=track, atSeconds=mid_at)
            again = next((e for e in now.get("entries") or [] if e.get("layer") == layer["layer"]), {})
            run.check(f"{part}: mogrt.text reads the new values", again.get("text") == change["text"]
                      and again.get("allCaps") is change["allCaps"] and again.get("smallCaps") is change["smallCaps"]
                      and ("fontSize" not in change or near(again.get("fontSize"), change["fontSize"], 1e-3)),
                      f"{again.get('text')!r}, allCaps {again.get('allCaps')}, smallCaps {again.get('smallCaps')}, "
                      f"fontSize {again.get('fontSize')}"
                      + ("" if "fontSize" in change else " (font size not editable: unchanged)"))
            extras(run, track, mid_at, layer, entries)

        mogrt_session(run, f"{name} setup", path, body)

    # ------------------------------------------------------------------ reads

    @case("effects reads", covers=READ_COVERS,
          doc="Read only: effect.components of the first video clip (every entry a match name, an instance name and "
              "a param count); keyframes.interpolation of the first keyframed param query clip shows (as many keys, "
              "each with a mode), else SKIP; mogrt.text of the first clip that has text, else SKIP.")
    def case_reads(run):
        name = "effects reads"
        clips = video_clips(run)
        if not clips:
            run.record("SKIP", name, "the active sequence has no video clips")
            return
        c = clips[0]
        try:
            got = components(run, c["track"], mid(c))
            entries = got.get("entries") or []
            run.check(f"{name}: effect.components", bool(entries) and all(
                isinstance(e.get("matchName"), str) and isinstance(e.get("instanceName"), str)
                and isinstance(e.get("paramCount"), int) for e in entries),
                f"{c['track']} {c.get('name')!r}: {[(e.get('matchName'), e.get('instanceName')) for e in entries]}")
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: effect.components", e)
        keyed = None
        for c in clips:
            try:
                comps = (run.query("clip", track=c["track"], atSeconds=mid(c)).get("clip") or {}).get("components") or []
            except Exception:  # noqa: BLE001
                continue
            for comp in comps:
                p = next((x for x in comp.get("params") or [] if x.get("keyframed") and x.get("keyframes")), None)
                if p:
                    keyed = (c, comp, p)
                    break
            if keyed:
                break
        if not keyed:
            run.record("SKIP", f"{name}: keyframes.interpolation", f"no keyframed param on the first {MAX_SCAN} video clips")
        else:
            c, comp, p = keyed
            try:
                got = run.query("keyframes.interpolation", track=c["track"], atSeconds=mid(c), matchName=comp["matchName"],
                                occurrence=comp.get("occurrence") or 1, index=p["index"])
                entries = got.get("entries") or []
                want = p.get("keyframesTruncated") or len(p.get("keyframes") or [])
                run.check(f"{name}: keyframes.interpolation", len(entries) == want
                          and all(isinstance(e.get("mode"), int) for e in entries),
                          f"{c['track']} {comp['matchName']}#{p['index']}: {[(e.get('t'), e.get('modeName'), e.get('source')) for e in entries]}; "
                          f"errors {(got.get('clip') or {}).get('sourceErrors')}")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: keyframes.interpolation", e)
        found = first_text(run)
        if not found:
            run.record("SKIP", f"{name}: mogrt.text", f"no MOGRT text layer on the first {MAX_SCAN} video clips")
        else:
            c, got, entry = found
            run.check(f"{name}: mogrt.text", isinstance(entry.get("text"), str) and got.get("count") == len(got.get("entries") or []),
                      f"{c['track']} {c.get('name')!r}: {[(e.get('kind'), e.get('layer'), e.get('text'), e.get('fontName'), e.get('fontSize')) for e in got.get('entries') or []]}")

    @case("ObjectMaskUtils.hasObjectMask", covers=MASK_COVERS,
          doc="Read only: effect.components of the first video clip: hasObjectMask is a boolean for every component "
              "(called with the component; a wrong argument gives null and clip.objectMaskError).")
    def case_object_mask(run):
        name = "ObjectMaskUtils.hasObjectMask"
        clips = video_clips(run)
        if not clips:
            run.record("SKIP", name, "the active sequence has no video clips")
            return
        c = clips[0]
        try:
            got = components(run, c["track"], mid(c))
        except Exception as e:  # noqa: BLE001
            run.error(name, e)
            return
        entries = got.get("entries") or []
        run.check(name, bool(entries) and all(isinstance(e.get("hasObjectMask"), bool) for e in entries),
                  f"{[(e.get('matchName'), e.get('hasObjectMask')) for e in entries]}; "
                  f"error {(got.get('clip') or {}).get('objectMaskError')}")
