#!/usr/bin/env python3
"""Batch 0 of the UXP port: find out which documented UXP calls really work on this Premiere build.

  python tests/live/api_smoke.py --media DIR [--case NAME ...] [--audio-effect NAME] [--mogrt auto|PATH]
                                 [--allow-track-add] [--phone-media FILE] [--watch-tracks] [--video-preset EPR]
                                 [--b72-writes] [--b72-export] [--b72-risky]
                                 [--keep] [--url ws://127.0.0.1:8017] [--out DIR]

1. probe_api: the full API inventory of this build (probe_api.json) and the watch list of calls the port needs.
2. api_smoke, case by case (the panel's fixed test cases, see plugin/lib/smoke.js), on a scratch clip that this run
   places after the end of the active sequence: every step is pass / fail / absent / error / skipped, read back by
   the panel, and each case puts back what it changed.
3. Checks from this side: the FCP XML / AAF files the converter case wrote, the project file's time stamp around
   Project#save, a video export through export_sequence with an H.264 preset (time, ffprobe), export_frame timings
   (backlog item e), black frames on --phone-media (item c), and with --watch-tracks how long get_sequence takes to
   see a track you add by hand (item d).

Needs a dev build of the panel (ping: build.dev true, the repository's plugin/): release exports and .ccx packages
register no api_smoke, and the runner stops with exit code 2 and says so.

Safety (on top of live_smoke.py's, whose machinery this reuses): refuses unless the open project's name starts with
PAB_TEST, and the panel refuses api_smoke itself in any other project. Every request is pinned to the project and
sequence (guard). The .prproj is copied into the report folder before the first write. Writes go to the scratch
region (top video track, highest audio track, past the sequence end) and to objects the cases create and remove
(a marker, a bin, a subclip, a sequence clone). The test media goes into a bin PAB_API_<run id>, removed at the end
with remove_project_items after a dry run (kept, with a note, under --keep or while a sequence uses it). Opt-ins:
--mogrt (inserts a template: font dialogs are possible), --allow-track-add (Premiere may add tracks that no API
removes), --phone-media, --watch-tracks (asks you to add a track). A case whose outcome is unknown, or a stuck panel,
stops the remaining cases; cleanup still runs.

Premiere 27.1 build 72 (b72_*): members Adobe has not documented or typed yet, whose argument lists are unknown.
b72_signatures runs by default and changes nothing: typeof / length / source text of each member, candidate argument
lists for each create*Action built inside lockedAccess and never added to a transaction, a positional type oracle
(per argument position: which types the binding accepts, from its "Not Enough Parameters" / "Illegal Parameter type"
errors; build-only, and for exportSequenceWithArea / EffectPresets.createFile only up to positions where every call
still errors), and reads (track lock / target / mute, open projects, workspace ids); it fails a step if anything
moved. b72_subclip_time (default too, like project_items) makes a subclip of the test media (1.001-3.003 s) in this
run's bin, places it whole after everything on the scratch tracks, records every time reader of the subclip, its
Media, its source and the placed clips (which one gives the subclip's start in the source file?), then removes the
placed clips and the subclip. The others execute undocumented actions, so they are opt-in, to be run once
b72_signatures has shown which forms build:
  --b72-writes  b72_track_state (lock, then target, the scratch video and audio tracks, each put back at once and read
                back; a lock it cannot take off stops the remaining writes and is printed as LOCKED: unlock it in
                the track header), b72_clip_speed (the scratch clip at 200 %, reversed, back to 100 % forward,
                ripple off), b72_new_items (an adjustment layer, a colour matte and a transparent video made in
                this run's bin, then removed) and b72_settings_types (on a clone of the active sequence that stays
                inactive and is deleted: every value form for setVideoPixelAspectRatio, setVideoDisplayFormat,
                setAudioSampleRate and setAudioDisplayFormat, one createSetSettingsAction per try, which reads back)
                and b72_preset_file (EffectPresets.createFile: the argument count with strings into a missing folder,
                then the options-object forms live b72's errors point at (<object>, [Component], {name, path / filePath
                / presetPath / outputPath / file, timingMode / type / kind}; the first that returns stops every later
                call; the file's first characters reported), then plausible forms with the scratch clip's Motion component, each writing its own
                pab_b72_preset_*.prfpset into --out, never over an existing file; when none returns, the positional
                type oracle over its 3 positions (timing-mode constants first at position 3, a path into --out,
                numbers, Component / [Component] / VideoComponentChain / TrackItem ...; full lists, up to 4400
                calls / 60 s); the runner checks the file; the scratch clip's chain must be unchanged)
                and b72_mogrt_dump (Premiere's Basic Title.mogrt, or --mogrt PATH, inserted one second past the
                scratch clip on its track; every component and every param's getStartValue / getValueAtTime
                described (type, class, keys, prototype members, String / JSON cut to 300, MogrtText / MogrtComment
                instanceof and casts) right after the insert and 2.5 s later, MogrtText's static members listed;
                the clip and any project item it made removed. Why mogrt.text found no text on live b72).
  --b72-risky   b72_selection, last: Sequence#setSelection in round 3's form only (createEmptySelection callback,
                addItem of the scratch video clip, setSelection inside it), the call that crashed Premiere 27.1 b72
                on 9 Dec in another form. One request per step (before / set / reads / restore); before each the
                runner prints the step (flushed) and saves report.json, so if Premiere quits the last line says where.
                Nothing is written while the timeline selection is not empty.
  --b72-export  b72_export_area (two seconds of the scratch clip as sequence in/out, rendered with
                exportSequenceWithArea and the video export check's preset into --out, one file per argument form
                tried, never over an existing file; then the same two seconds as the work area; ffprobe checks
                each length; when no form renders, a type oracle over 6 positions (files only in --out, the preset
                a copy there); the in/out and the work area are put back).
The signature findings are printed at the end ("b72 findings") and kept in report.json (b72Summary).

Output: report.json, api_smoke.md (one row per step: case | api | status | detail | ms) and probe_api.json in --out.
Exit code: 0 no fail/error, 1 at least one, 2 refused or could not start.
"""

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from live_smoke import PREFIX, REPO, Refused, Smoke, norm_path  # noqa: E402

CASES = ["b72_signatures",  # read only, first: it sees the scratch region before any write
         "b72_subclip_time",  # a subclip placed after the scratch clip and read; removed again
         "markers", "clip_props", "track", "selection", "blend_mode", "keyframes", "components", "lumetri",
         "transitions", "audio_filter", "sequence_points", "properties", "project_items", "relink", "input_lut",
         "source_monitor",
         "converter_exports", "mogrt", "sequences", "sequence_settings", "implicit_track",
         # opt-in, late: a lock left on blocks only what follows; the export may render longest
         "b72_clip_speed", "b72_new_items", "b72_settings_types", "b72_track_state", "b72_export_area",
         "b72_preset_file", "b72_mogrt_dump",
         "b72_selection",  # --b72-risky, the last write: if it takes Premiere down, nothing else is lost
         "save"]  # the bin goes last (remove_bin)
# --b72-writes (b72_export_area: --b72-export; b72_selection: --b72-risky)
B72_WRITES = ("b72_track_state", "b72_clip_speed", "b72_new_items", "b72_settings_types", "b72_preset_file",
              "b72_mogrt_dump")
# b72_mogrt_dump's template when --mogrt names none: from Premiere's installed templates folder, else the Premiere
# (Beta) or release install under PAB_LIVE_ADOBE_ROOTS or %ProgramFiles%\Adobe (tests/live/cases/effects.py does the same)
BASIC_TITLE = "Basic Title.mogrt"
ADOBE_ROOTS = [r for r in os.environ.get("PAB_LIVE_ADOBE_ROOTS", "").split(os.pathsep) if r] + [
    str(Path(os.environ.get("ProgramFiles", "")) / "Adobe")]
BUNDLED_MOGRT = next((app / "Essential Graphics" / BASIC_TITLE
                      for root in ADOBE_ROOTS
                      for app in sorted(Path(root).glob("Adobe Premiere Pro*"), key=lambda p: "(Beta)" not in p.name)
                      if (app / "Essential Graphics" / BASIC_TITLE).is_file()),
                     Path(ADOBE_ROOTS[-1]) / "Adobe Premiere Pro (Beta)" / "Essential Graphics" / BASIC_TITLE)
SELECTION_STEPS = ("before", "set", "reads", "restore")
PREFERRED_AUDIO = ("DeNoise", "降噪", "Parametric Equalizer", "参数均衡器", "Hard Limiter", "强制限幅", "Dynamics", "动态")
STATUS = {"pass": "PASS", "fail": "FAIL", "error": "FAIL", "absent": "KNOWN_ISSUE", "skipped": "SKIP"}
STOP_CODES = {"PANEL_STUCK", "PANEL_TIMEOUT", "PANEL_DISCONNECTED", "TIMEOUT", "CONNECTION_CLOSED"}
RELEASE_BUILD = ("the loaded panel is a release build (ping: build.dev false), and only dev builds register api_smoke "
                 "(tests that change Premiere stay out of releases). Run this smoke from a dev checkout: load that "
                 "checkout's plugin/ folder in UXP Developer Tool (start_bridge.bat does it), then run this script from it; "
                 "in a release copy, set plugin/lib/build.js to dev: true first and Reload the panel")


def detail_of(reply, api) -> dict:
    """The dict detail of one step of a case reply ({} when there is none)."""
    for step in (reply or {}).get("steps") or []:
        if step.get("api") == api and isinstance(step.get("detail"), dict):
            return step["detail"]
    return {}


def find_video_preset(explicit=None):
    """An H.264 'Match Source' preset next to the running Premiere (or --video-preset)."""
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    from ppro_bridge import media
    for exe in media.premiere_executables():
        root = Path(exe).parent / "MediaIO" / "systempresets"
        if not root.is_dir():
            continue
        found = sorted(root.rglob("*.epr"))
        for want in ("Match Source - Adaptive High Bitrate", "Match Source - High bitrate", "Match Source"):
            hits = [p for p in found if want.lower() in p.stem.lower() and "48323634" in p.parent.name]
            if hits:
                return str(hits[0])
    return None


def area_paths(base: Path):
    """The files b72_export_area may write for outputPath `base`: <stem>_form<n><ext>, one per argument form (smoke.js
    formPath)."""
    return [base.with_name(f"{base.stem}_form{tag}{n}{base.suffix}") for tag in ("", "wa") for n in range(1, 6)]


class ApiSmoke(Smoke):
    def __init__(self, args, lib):
        if not args.out:
            args.out = str(Path(os.environ.get("TEMP") or "/tmp") / f"pab_api_{time.strftime('%Y%m%d_%H%M%S')}")
        super().__init__(args, lib)
        self.bin = f"PAB_API_{self.run_id}"
        self.label = f"PAB_API {self.run_id}"
        self.cases = {}
        self.report["cases"] = self.cases

    # ------------------------------------------------------------------ setup

    def setup(self):
        media = Path(self.args.media)
        self.files = {"broll": (media / "broll_audio.mp4").resolve()}
        if self.args.phone_media:
            self.files["phone"] = Path(self.args.phone_media).resolve()
        missing = [str(p) for p in self.files.values() if not p.is_file()]
        if missing:
            self.record("FAIL", "setup: media", "missing " + ", ".join(missing))
            return False
        self.before_timeline = self.timeline()
        if not self.backup() or not self.plan_region():
            return False
        self.writes_allowed = True
        try:
            self.ops.import_media(self.rpc, path=[str(p) for p in self.files.values()], bin=self.bin)
        except Exception as e:  # noqa: BLE001
            self.error("setup: import_media", e, write=True)
            return False
        items = self.ops.list_project_items(self.rpc).get("items") or []
        for key, path in self.files.items():
            hits = [i for i in items if norm_path(i.get("mediaPath")) == norm_path(path) and i.get("bin") == self.bin]
            if hits:
                self.items[key] = hits[0]
        if "broll" not in self.items:
            self.record("FAIL", "setup: import_media", f"broll_audio.mp4 not found in bin {self.bin}")
            return False
        self.left["projectItems"].append(f"bin {self.bin} (imported media)")
        clip = self.insert("setup: scratch clip", "broll", self.region_start)
        if not clip:
            return False
        self.scratch = clip
        self.mid = clip["start"] + min(2.0, (clip["end"] - clip["start"]) / 2)
        self.copy = self.out / f"broll_copy_{self.run_id}.mp4"
        shutil.copy2(self.files["broll"], self.copy)
        return self.record("PASS", "setup", f"scratch clip {clip['name']} {clip['start']:.3f}-{clip['end']:.3f}s "
                                            f"on {self.vlabel}/{self.alabel}")

    def params(self, case):
        base = {"case": case, "videoTrack": self.vt, "audioTrack": self.at, "atSeconds": round(self.mid, 6),
                "itemName": self.ref("broll"), "outputDir": str(self.out)}
        if case in ("markers", "sequence_points"):
            base["atSeconds"] = round(self.region_start + 1.0, 6)
        if case == "relink":
            base["copyPath"] = str(self.copy)
        if case == "input_lut":  # without --lut-id the case only reads; a name / path is tried only when given
            for key, value in (("lutId", self.args.lut_id), ("lutName", self.args.lut_name),
                               ("lutPath", self.args.lut_path)):
                if value:
                    base[key] = value
        if case == "implicit_track":
            base["allowTrackAdd"] = True
        if case == "converter_exports" and self.args.aaf:
            base["allowAaf"] = True
        if case in B72_WRITES and self.args.b72_writes:
            base["allowB72Writes"] = True
        if case in ("b72_signatures", "b72_new_items"):  # the run's own bin: new items go there (signatures: built only)
            base["binName"] = self.bin
        if "/" in base["itemName"]:
            base["binPath"], base["itemName"] = base["itemName"].rsplit("/", 1)
        if self.args.allow_project:
            base["allowProject"] = self.args.allow_project
        return base

    # ------------------------------------------------------------------ cases

    def run_case(self, case, extra=None):
        name = f"api: {case}"
        if self.writes_stopped:
            return self.record("SKIP", name, "stopped after an uncertain write")
        params = self.params(case)
        params.update(extra or {})
        try:
            reply = self.rpc("api_smoke", params)
        except self.BridgeError as e:
            self.error(name, e, write=True)
            if e.code in STOP_CODES and not self.writes_stopped:
                self.writes_stopped = f"{name}: {e.code}"
            return None
        finally:
            self.capture()
        key = case if case not in self.cases else f"{case} #{len([k for k in self.cases if k.startswith(case)]) + 1}"
        self.cases[key] = reply
        for step in reply.get("steps") or []:
            detail = json.dumps(step.get("detail"), ensure_ascii=False) if step.get("detail") is not None else ""
            self.record(STATUS.get(step["status"], "FAIL"), f"{name}: {step['api']}",
                        (detail[:240] + ("…" if len(detail) > 240 else "")) + f" ({step.get('ms', 0)} ms)")
        if reply.get("leftovers"):
            self.left.setdefault("caseLeftovers", []).extend(f"{case}: {x}" for x in reply["leftovers"])
            self.record("FAIL", f"{name}: leftovers", "; ".join(reply["leftovers"]))
        return reply

    def audio_filter(self):
        listing = self.run_case("audio_filter")
        if not listing:
            return
        names = detail_of(listing, "AudioFilterFactory.getDisplayNames").get("names") or []
        pick = self.args.audio_effect or next((n for want in PREFERRED_AUDIO for n in names if n == want), None)
        if not pick:
            return self.record("SKIP", "api: audio_filter (add)", "no preferred effect name in the list; pass --audio-effect")
        self.run_case("audio_filter", {"displayName": pick})

    def mogrt(self):
        info = self.run_case("mogrt")
        if not info or not self.args.mogrt:
            return
        path = self.args.mogrt
        if path == "auto":
            folder = detail_of(info, "SequenceEditor.getInstalledMogrtPath").get("path")
            found = sorted(Path(folder).rglob("*.mogrt")) if folder and Path(folder).is_dir() else []
            if not found:
                return self.record("SKIP", "api: mogrt (insert)", f"no .mogrt under {folder!r}")
            path = str(found[0])
        self.run_case("mogrt", {"mogrtPath": path})

    def mogrt_dump(self):
        """b72_mogrt_dump: Basic Title.mogrt (or --mogrt PATH) one second past the scratch clip's end on its track."""
        name = "api: b72_mogrt_dump"
        path = Path(self.args.mogrt) if self.args.mogrt and self.args.mogrt != "auto" else None
        if path is None:
            try:
                folder = (self.ops.query(self.rpc, what="mogrt.installed_path").get("entries") or [{}])[0].get("path")
            except self.BridgeError:
                folder = None
            candidates = ([Path(folder) / BASIC_TITLE] if folder else []) + [BUNDLED_MOGRT]
            path = next((c for c in candidates if c.is_file()), None)
        if not path or not path.is_file():
            return self.record("SKIP", name, f"no {BASIC_TITLE} in Premiere's templates folder or {BUNDLED_MOGRT.parent}; "
                                             "pass --mogrt PATH")
        at = self.snap(self.scratch["end"] + 1.0)
        return self.run_case("b72_mogrt_dump", {"mogrtPath": str(path), "atSeconds": round(at, 6)})

    def save(self):
        proj = Path((self.project.get("path") or "").removeprefix("\\\\?\\"))
        before = proj.stat().st_mtime if proj.is_file() else None
        reply = self.run_case("save")
        after = proj.stat().st_mtime if proj.is_file() else None
        if before is None:
            self.record("SKIP", "check: Project#save wrote the file", "no saved project file to compare")
        elif reply is not None:
            self.check("check: Project#save wrote the file", before is not None and after is not None and after > before,
                       f"mtime {before} -> {after}")

    def track_state(self):
        """b72_track_state: a lock it could not take off blocks every edit on that track (the cleanup's too)."""
        reply = self.run_case("b72_track_state")
        tracks = f"{self.vlabel} / {self.alabel}"
        if reply is None:
            if not self.writes_stopped:
                self.writes_stopped = "b72_track_state: no answer"
            return self.record("FAIL", "b72: TRACK LOCK STATE UNKNOWN", f"the case did not answer: look at {tracks} in "
                                                                       "Premiere and unlock them if they are locked")
        if not reply:  # not run (writes already stopped): run_case recorded the SKIP
            return False
        stuck = [x for x in reply.get("leftovers") or [] if "LOCKED" in x]
        if stuck:
            if not self.writes_stopped:
                self.writes_stopped = "b72_track_state: a scratch track may still be locked"
            self.record("FAIL", "b72: TRACK LOCK LEFT ON", "; ".join(stuck) + " (the remaining writes are skipped; the "
                                                         "cleanup cannot remove clips from a locked track)")

    def risky_selection(self):
        """b72_selection, one request per step. Before each: the step printed (flushed) and report.json saved, so a
        Premiere that quits mid-call leaves the step it died in on screen and on disk."""
        name = "api: b72_selection"
        if not self.args.b72_risky:
            return self.record("SKIP", name, "opt-in: --b72-risky (Sequence#setSelection crashed Premiere 27.1 b72 once)")
        status = {}
        for step in SELECTION_STEPS:
            if step == "reads" and status.get("set") != "pass":
                continue  # nothing selected to read
            self.report["lastRiskyStep"] = f"b72_selection {step}"
            self.write_json("report.json", dict(self.report, partial=True))
            print(f"{'RUNNING':<11} {name} step {step}: if Premiere quits now, this is the call", flush=True)
            reply = self.run_case("b72_selection", {"allowB72Risky": True, "selectionStep": step})
            if reply is None:
                self.record("FAIL", f"{name}: no answer at step {step}", "the panel did not reply: if Premiere quit, "
                            f"the crash is in step {step}; see the panel log's last 'api_smoke b72_selection' line")
                return None
            steps = reply.get("steps") or []
            status[step] = steps[0]["status"] if steps else None
            if step == "before" and status[step] != "pass":
                return self.record("SKIP", f"{name}: set", "the before step did not pass (something is selected, or no "
                                                         "scratch clip): nothing written")
        return status  # report["lastRiskyStep"] stays: the last step sent

    def export_area(self):
        """b72_export_area: a short in/out range, then the same range as the work area, rendered with
        exportSequenceWithArea; each file's length checked with ffprobe."""
        name = "api: b72_export_area"
        if not self.args.b72_export:
            return self.record("SKIP", name, "opt-in: --b72-export (renders a file)")
        if self.writes_stopped:
            return self.record("SKIP", name, "stopped after an uncertain write")
        preset = find_video_preset(self.args.video_preset)
        if not preset:
            return self.record("SKIP", name, "no H.264 Match Source preset found; pass --video-preset")
        base = self.out / f"export_area_{self.run_id}.mp4"
        taken = [str(p) for p in area_paths(base) if p.exists()]
        if taken:  # the panel writes <stem>_form<n><ext>, one per form it tries: never over an existing file
            return self.record("FAIL", name, f"not overwriting {', '.join(taken)}")
        # the panel's oracle may pass the preset where the output goes: it only ever gets a copy in the run's folder
        copy = self.out / f"export_area_preset_{self.run_id}.epr"
        shutil.copyfile(preset, copy)
        reply = self.run_case("b72_export_area", {"allowExport": True, "outputPath": str(base), "presetPath": str(copy)})
        oracle = next((s for s in (reply or {}).get("steps") or [] if "type oracle over 6" in s.get("api", "")), None)
        if oracle and oracle.get("status") == "pass" and isinstance(oracle.get("detail"), dict):
            got = Path(oracle["detail"].get("path") or "")
            info = self.media.probe_media(str(got)) if got.is_file() else {}
            self.check("check: b72 export file (oracle)", got.is_file(), f"{got.name}: {info.get('duration')}s; "
                       f"list {oracle['detail'].get('calledThrough')}", probe=info)
        for label in ("in to out", "work area"):
            check = f"check: b72 export file ({label})"
            step = next((s for s in (reply or {}).get("steps") or []
                         if s.get("api") == f"EncoderManager#exportSequenceWithArea ({label})"), None)
            if not step or step.get("status") != "pass" or not isinstance(step.get("detail"), dict):
                self.record("SKIP", check, "the export step did not pass")
                continue
            d = step["detail"]
            path = Path(d.get("path") or "")
            lo, hi = (list(d.get("inOut") or []) + [None, None])[:2]
            want = hi - lo if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) else None
            info = self.media.probe_media(str(path)) if path.is_file() else {}
            got = info.get("duration")
            ok = (path.is_file() and path.stat().st_size > 0 and want is not None and got is not None
                  and abs(float(got) - want) <= max(2 * self.frame, 0.1))
            self.check(check, ok, f"{path.name}: {got}s, want {want}s ({label} {lo}-{hi}; the whole sequence is "
                                  f"{self.seq.get('durationSeconds')}s); form {d.get('form')}", probe=info)

    def b72_summary(self):
        """One line per b72 step, printed at the end of the run and kept in report.json."""
        lines = []
        for key, reply in self.cases.items():
            if not key.startswith("b72_"):
                continue
            for s in (reply or {}).get("steps") or []:
                d = s.get("detail") if isinstance(s.get("detail"), dict) else {}
                parts = [f"{s.get('status', '?'):<7} {s.get('api')}"]
                shape = d.get("shape")
                if isinstance(shape, dict) and shape.get("typeof"):
                    parts.append(f"[{shape.get('typeof')}/{shape.get('length', '-')}]")
                cands = d.get("candidates")
                if isinstance(cands, list):
                    built = [c.get("args") for c in cands if c.get("built")]
                    threw = [c for c in cands if not c.get("built")]
                    parts.append(("builds " + ", ".join(built)) if built else "nothing builds")
                    if threw:
                        parts.append(f"| {threw[0].get('args')} threw: {str(threw[0].get('threw'))[:70]}")
                if isinstance(d.get("accepted"), dict):  # the type oracle: accepted types per position
                    parts.append("accepts " + " | ".join(f"{k}: {','.join(v)}" for k, v in d["accepted"].items() if v))
                    if isinstance(d.get("built"), dict):
                        parts.append(f"builds ({', '.join(d['built'].get('args') or [])})")
                    if d.get("calledThrough"):
                        parts.append(f"CALLED THROUGH {json.dumps(d['calledThrough'], ensure_ascii=False)[:60]}")
                for k in ("form", "want", "got", "LOCKED", "why", "locked", "targeted", "count", "ids", "unit", "start", "args"):
                    if d.get(k) is not None:
                        parts.append(f"{k} {json.dumps(d[k], ensure_ascii=False)[:80]}")
                if isinstance(d.get("defaults"), dict):  # ClipSpeedOptions: what a fresh one reads (the speed unit)
                    parts.append(f"defaults {json.dumps(d['defaults'], ensure_ascii=False)[:110]}")
                tracks = {k: v for k, v in d.items() if isinstance(v, dict) and "locked" in v and "kind" in v}
                if tracks:  # the track state reads, as label:locked targeted muted (1 / 0 / ? unreadable)
                    flags = ("locked", "targeted", "muted")
                    parts.append(" ".join(k + ":" + "".join("1" if v.get(f) is True else "0" if v.get(f) is False else "?"
                                                            for f in flags) for k, v in tracks.items())
                                 + " (locked targeted muted)")
                if not isinstance(s.get("detail"), dict) and s.get("detail"):
                    parts.append(str(s["detail"])[:90])
                lines.append(" ".join(parts)[:300])
        if lines:
            self.report["b72Summary"] = lines
            print("\nb72 findings (Premiere 27.1 build 72; details in report.json):\n  " + "\n  ".join(lines), flush=True)

    def preset_file(self):
        """b72_preset_file: the form that returned wrote its file into --out (checked on disk; the file stays)."""
        reply = self.run_case("b72_preset_file") or {}
        # a guessed form that returned, else the type oracle's argument list that returned
        step = next((s for s in reply.get("steps") or [] if isinstance(s.get("detail"), dict)
                     and (s["detail"].get("form") or s["detail"].get("calledThrough")) and s["detail"].get("path")), None)
        if not step or step.get("status") != "pass":
            return self.record("SKIP", "check: b72 preset file", "no argument list of EffectPresets.createFile returned")
        p = Path(step["detail"]["path"])
        inside = p.resolve().parent == Path(self.out).resolve()
        how = step["detail"].get("form") or (step["detail"].get("calledThrough") or {}).get("args")
        return self.check("check: b72 preset file written (in --out)", inside and p.is_file() and p.stat().st_size > 0,
                          f"{p} ({p.stat().st_size if p.is_file() else 0} bytes), arguments {how}")

    def converter_files(self):
        reply = self.cases.get("converter_exports") or {}
        for step in reply.get("steps") or []:
            path = step["detail"].get("path") if isinstance(step.get("detail"), dict) else None
            if step["status"] == "pass" and path:
                p = Path(path)
                self.check(f"check: {p.suffix} file written", p.is_file() and p.stat().st_size > 0,
                           f"{p} ({p.stat().st_size if p.is_file() else 0} bytes)")

    # ------------------------------------------------------------------ checks from this side

    def export_video(self):
        preset = find_video_preset(self.args.video_preset)
        if not preset:
            return self.record("SKIP", "check: export_sequence (video)", "no H.264 Match Source preset found; pass --video-preset")
        out = self.out / f"export_{self.run_id}.mp4"
        t0 = time.monotonic()
        try:
            self.rpc("export_sequence", {"outputPath": str(out), "presetPath": preset})
        except Exception as e:  # noqa: BLE001
            return self.error("check: export_sequence (video)", e)
        seconds = time.monotonic() - t0
        info = self.media.probe_media(str(out)) if out.is_file() else {}
        self.check("check: export_sequence (video)", out.is_file() and out.stat().st_size > 0,
                   f"{seconds:.1f}s; {info.get('width')}x{info.get('height')} {info.get('fps')} fps "
                   f"{info.get('duration')}s; preset {Path(preset).name}", seconds=seconds, probe=info)

    def frame_timings(self, at, tag, sizes=((None, None), (270, 480))):
        frames = self.out / "frames"
        frames.mkdir(exist_ok=True)
        rows = []
        for w, h in sizes:
            for attempt in (1, 2):
                try:
                    r = self.ops.export_frame(self.rpc, dir=frames, name=f"{tag}_{w or 'seq'}_{attempt}.png", at=at,
                                              width=w, height=h)
                except Exception as e:  # noqa: BLE001
                    self.error(f"check: export_frame {tag}", e)
                    continue
                rows.append({"size": f"{w}x{h}" if w else "sequence", "attempt": attempt,
                             "exportSeconds": r.get("exportSeconds"), "waitedSeconds": r.get("waitedSeconds"),
                             "black": r.get("black"), "pixels": [r.get("pixelWidth"), r.get("pixelHeight")]})
        self.report.setdefault("frames", {})[tag] = rows
        detail = "; ".join(f"{r['size']}#{r['attempt']} {r['exportSeconds']}s+{r['waitedSeconds']}s"
                           + (" BLACK" if r["black"] else "") for r in rows)
        self.record("PASS" if rows else "FAIL", f"check: export_frame timings ({tag})", detail)
        return rows

    def phone_media(self):
        if "phone" not in self.items:
            return
        at = self.snap(self.scratch["end"] + 2.0)
        clip = self.insert("check: place phone media", "phone", at)
        if not clip:
            return
        times = [clip["start"] + f * (clip["end"] - clip["start"]) for f in (0.1, 0.5, 0.9)]
        black = []
        for t in times:
            rows = self.frame_timings(t, f"phone_{t:.2f}", sizes=((None, None),))
            black += [t for r in rows if r["black"]]
        self.record("KNOWN_ISSUE" if black else "PASS", "check: phone media frames",
                    f"black at {sorted(set(round(t, 2) for t in black))}" if black else "no black frames",
                    item=self.items["phone"])

    def sample_frames(self):
        """Read only: frames across the real sequence, before any write (black frames: backlog item c)."""
        n = self.args.sample_frames or 0
        end = float(self.seq.get("durationSeconds") or 0)
        if n <= 0 or end <= 0:
            return
        times = [self.snap(end * (i + 0.5) / n) for i in range(n)]
        black = []
        for t in times:
            rows = self.frame_timings(t, f"sample_{t:.2f}", sizes=((None, None),))
            black += [round(t, 2) for r in rows if r["black"]]
        self.record("KNOWN_ISSUE" if black else "PASS", "check: sampled sequence frames",
                    f"{len(times)} times, black at {sorted(set(black))}" if black else f"{len(times)} times, none black")

    def remove_bin(self):
        """The runner's bin and the media imported into it: remove_project_items (dry run first; refused while a
        sequence uses an item), not the panel's cleanup_bin case, which checks no uses."""
        if "broll" not in self.items:
            return
        self.remove_bins([self.bin])

    def watch_tracks(self):
        if not self.args.watch_tracks or not sys.stdin.isatty():
            return self.record("SKIP", "check: track count after adding a track", "needs --watch-tracks and a terminal")
        n0 = len(self.ops.get_sequence(self.rpc).get("videoTracks") or [])
        input(f"\nThe sequence has {n0} video tracks. Add ONE video track in Premiere (Sequence > Add Tracks), "
              "then press Enter here... ")
        t0 = time.monotonic()
        seen = None
        while time.monotonic() - t0 < 30:
            n = len(self.ops.get_sequence(self.rpc).get("videoTracks") or [])
            if n > n0:
                seen = time.monotonic() - t0
                break
            time.sleep(0.25)
        self.left["projectItems"].append("the video track you added by hand")
        self.record("PASS" if seen is not None and seen < 1 else "KNOWN_ISSUE", "check: track count after adding a track",
                    f"get_sequence saw it after {seen:.2f}s" if seen is not None else "not seen within 30 s")

    # ------------------------------------------------------------------ run

    def write_markdown(self):
        lines = ["# api_smoke " + self.run_id, "", f"Host: {json.dumps((self.ping or {}).get('hostInfo'))}", "",
                 "| case | api | status | detail | ms |", "|---|---|---|---|---|"]
        for case, reply in self.cases.items():
            for s in reply.get("steps") or []:
                detail = json.dumps(s.get("detail"), ensure_ascii=False) if s.get("detail") is not None else ""
                detail = detail.replace("|", "\\|")[:300]
                lines.append(f"| {case} | {s['api']} | {s['status']} | {detail} | {s.get('ms', '')} |")
        (self.out / "api_smoke.md").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    def release_panel(self) -> bool:
        """A release panel (ping build.dev false) has no api_smoke at all: say so before anything else."""
        build = (getattr(self, "ping", None) or {}).get("build")
        if isinstance(build, dict) and build.get("dev") is False:
            self.record("FAIL", "bootstrap: dev build", RELEASE_BUILD)
            return True
        return False

    def run(self):
        try:
            self.bootstrap()
        except Refused as e:
            if not self.release_panel():
                self.record("FAIL", "bootstrap", f"refused: {e}")
            return self.finish(2)
        except self.BridgeError as e:
            self.record("FAIL", "bootstrap", f"{e.code} ({e.outcome}): {e}")
            return self.finish(2)
        if self.release_panel():
            return self.finish(2)
        named = self.args.allow_project and (self.project or {}).get("name") == self.args.allow_project
        if not self.is_test_project and not named:
            self.record("FAIL", "bootstrap", f"api_smoke runs only in a {PREFIX}* project or the one --allow-project names "
                                             f"(open: {(self.project or {}).get('name')!r})")
            return self.finish(2)
        try:
            self.check_ping()
            if "api_smoke" not in (self.ping.get("actions") or []):
                self.record("FAIL", "bootstrap", "the loaded panel has no api_smoke: load the v0.5 panel and Reload")
                return self.finish(2)
            summary = self.ops.probe_api(self.rpc, output=self.out / "probe_api.json")
            self.report["probe"] = summary
            self.record("PASS", "probe_api", f"{summary['counts']}; missing {summary['missing']}; "
                                             f"unknown {summary['unknown']}")
            self.sample_frames()
            if self.setup():
                wanted = self.args.case or CASES
                for case in [c for c in CASES if c in wanted]:
                    if case == "audio_filter":
                        self.audio_filter()
                    elif case == "mogrt":
                        self.mogrt()
                    elif case == "save":
                        continue  # after the cleanup: the saved file must not hold this run's clips and bin
                    elif case == "implicit_track" and not self.args.allow_track_add:
                        self.record("SKIP", "api: implicit_track", "opt-in: --allow-track-add")
                    elif case == "b72_selection":
                        self.risky_selection()
                    elif case in B72_WRITES and not self.args.b72_writes:
                        self.record("SKIP", f"api: {case}", "opt-in: --b72-writes")
                    elif case == "b72_track_state":
                        self.track_state()
                    elif case == "b72_export_area":
                        self.export_area()
                    elif case == "b72_preset_file":
                        self.preset_file()
                    elif case == "b72_mogrt_dump":
                        self.mogrt_dump()
                    else:
                        self.run_case(case)
                self.converter_files()
                self.export_video()
                self.frame_timings(self.mid, "scratch")
                self.phone_media()
                self.watch_tracks()
        except Exception as e:  # noqa: BLE001
            self.error("harness: unexpected error", e)
        finally:
            try:
                if self.placements or getattr(self, "scratch", None):
                    self.cleanup()
                self.remove_bin()  # skipped with a note under --keep or while clips of this run are left
            except Exception as e:  # noqa: BLE001 - e.g. a stuck panel: report what is left instead of a traceback
                self.error("cleanup: unexpected error", e)
                self.left["clips"] = self.left.get("clips") or [
                    {k: c.get(k) for k in ("track", "name", "start", "end")} for c in self.placements]
            if "save" in (self.args.case or CASES) and getattr(self, "scratch", None):
                clean = (not self.left.get("clips") and not self.left.get("caseLeftovers")
                         and not any(x.startswith(f"bin {self.bin}") for x in self.left.get("projectItems") or []))
                if clean:
                    self.save()
                else:
                    self.record("SKIP", "api: save", "not saving: this run left something in the project")
            self.write_markdown()
            self.b72_summary()
        return self.finish(1 if any(r["status"] == "FAIL" for r in self.results) else 0)


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="api_smoke", description="UXP API smoke test (PAB_TEST* projects only).")
    p.add_argument("--media", required=True, help="folder with broll_audio.mp4 (tests/live/make_media.py)")
    p.add_argument("--case", action="append", choices=CASES, help="only these cases (repeatable; default all)")
    p.add_argument("--audio-effect", help="audio effect display name for audio_filter (default: a known DeNoise/EQ name)")
    p.add_argument("--lut-id", help="input_lut: the id (GUID) of an input LUT this machine has, to set and take off again")
    p.add_argument("--lut-name", help="input_lut: a LUT file name, to see whether the action takes one for an id")
    p.add_argument("--lut-path", help="input_lut: a LUT file's path, to see whether the action takes one for an id")
    p.add_argument("--mogrt", help="'auto' (first template in Premiere's folder) or a .mogrt path; default: no insert")
    p.add_argument("--allow-track-add", action="store_true", help="run implicit_track (may add tracks no API removes)")
    p.add_argument("--phone-media", help="a phone clip to place and export frames from (black-frame check)")
    p.add_argument("--watch-tracks", action="store_true", help="ask you to add a track, time when get_sequence sees it")
    p.add_argument("--video-preset", help="an H.264 .epr for the video export check (default: found next to Premiere)")
    p.add_argument("--aaf", action="store_true", help="converter_exports also writes an AAF (a modal log may block it)")
    p.add_argument("--b72-writes", action="store_true", help="run b72_track_state, b72_clip_speed, b72_new_items, "
                                                             "b72_settings_types, b72_preset_file and b72_mogrt_dump "
                                                             "(undocumented build 72 actions, executed on the scratch "
                                                             "tracks, the scratch clip, this run's bin, a sequence clone "
                                                             "it deletes, preset files in --out and a MOGRT it inserts "
                                                             "past the scratch clip and removes)")
    p.add_argument("--b72-risky", action="store_true", help="run b72_selection (Sequence#setSelection, which crashed "
                                                            "Premiere 27.1 b72 once; one request per step, round 3's "
                                                            "form only)")
    p.add_argument("--b72-export", action="store_true", help="run b72_export_area (renders two seconds of the scratch "
                                                             "clip into --out with exportSequenceWithArea)")
    p.add_argument("--keep", action="store_true", help="leave the scratch clips (and the test bin) in place")
    p.add_argument("--allow-project", help="the exact name of a non-PAB_TEST project you agreed to test in "
                                           "(its .prproj is backed up first)")
    p.add_argument("--sample-frames", type=int, default=0, help="read only: export N frames across the sequence first")
    p.add_argument("--url", help="broker URL (default: PPRO_BRIDGE_URL or ws://127.0.0.1:8017)")
    p.add_argument("--out", help="report folder (default: pab_api_<run id> in the temp directory)")
    args = p.parse_args(argv)
    # live_smoke's bootstrap: a named project passes as "any project" (read rules), then run() checks the exact name
    args.any_project = bool(args.allow_project)
    args.write = not args.allow_project
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    if str(REPO) not in sys.path:
        sys.path.insert(1, str(REPO))
    try:
        from ppro_bridge import media, ops, replace, spec, transport
        from ppro_bridge.console import utf8_stdio
        from ppro_bridge.errors import BridgeError
    except ImportError as e:
        print(f"FAIL        bootstrap  cannot import ppro_bridge ({e})", flush=True)
        return 2
    utf8_stdio()
    if not Path(args.media).is_dir():
        print(f"FAIL        bootstrap  --media {args.media!r} is not a folder", flush=True)
        return 2
    lib = {"ops": ops, "replace": replace, "spec": spec, "transport": transport, "media": media,
           "BridgeError": BridgeError}
    return ApiSmoke(args, lib).run()


if __name__ == "__main__":
    sys.exit(main())
