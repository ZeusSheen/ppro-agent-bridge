#!/usr/bin/env python3
"""0.8 live evidence runner: prove, on the Premiere build that is running, that each UXP method the bridge exposes
works through the bridge's own public actions, and record that as evidence with the build number.

  python tests/live/uxp_live.py [--case NAME ...] [--list] [--write] [--risky] [--keep] [--media DIR]
                                [--url ws://127.0.0.1:8017] [--out DIR]

--media: a folder with broll_audio.mp4 (tests/live/make_media.py), for the cases that place a test clip (the razor
cases); without it they are skipped.

Why it exists (0.8 plan, review of 9 Dec 2026): "verified" must come from a real Premiere, never from whoever wrote
the code. Every case here drives the same actions a client uses (query, apply_ops and the action that exposes the
method), reads the result back, and puts back what it changed. Its report, uxp_live.json, is the only input that
scripts/uxp_coverage.py (--live) turns into status "verified" (pass) or "broken" (fail on this build); older smoke
runs on other builds are kept as notes, not as evidence.

A case declares the UXP methods it covers ("Class#method"); a covered method is verified only if the case passed.
A case may also credit methods from some of its steps only (step_covers {step-name prefix: [methods]}): the report
then holds one more entry per prefix, "<case> [<prefix>]" with partOf, judged by the steps whose name starts with that
prefix alone, so a setup step that fails (or passes) never decides about methods only a later step calls.
Cases run one at a time, in the order of CASES unless --case picks some. Read cases run without --write.

Risky cases (risky=True: a call that crashed Premiere once, e.g. "selection set / remove / clear", which took Premiere
27.1 b72 down on 9 Dec) never run by default: only when --case names them AND --risky is given. Around such a case
the runner turns the panel's dev-only flag on (api_smoke dev_flags riskySelection, a dev build's devOnly action) and
off again afterwards; without it the panel refuses the ops (UNSUPPORTED).

Safety (live_smoke.py's machinery, reused): refuses unless the open project's name starts with PAB_TEST; every
request is pinned to the project and sequence (guard); without --write every write is blocked before it leaves this
process; before the first write the saved .prproj is copied into the report folder; a write whose outcome is unknown
or partial stops all further writes; each case restores what it changed, and a restore that fails is reported as a
FAIL and listed under leftBehind.

Exit code: 0 no FAIL, 1 at least one FAIL, 2 refused or could not start.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from live_smoke import Refused, Smoke  # noqa: E402

CASES = {}  # name -> {"fn", "covers", "write", "doc"}


def case(name, covers, write=False, doc="", risky=False, step_covers=None):
    """Register a live case. covers: UXP methods as "Class#method" that a pass proves. risky: only with an explicit
    --case and --risky (the panel's dev-only flag is turned on around it). step_covers: {step-name prefix: [methods]},
    methods credited only by the steps whose name starts with that prefix (a part entry of the report)."""
    def deco(fn):
        if name in CASES:
            raise ValueError(f"duplicate live case {name}")
        CASES[name] = {"fn": fn, "covers": list(covers), "write": write, "doc": doc or (fn.__doc__ or "").strip(),
                       "risky": risky, "step_covers": {k: list(v) for k, v in (step_covers or {}).items()}}
        return fn
    return deco


def judge(steps):
    """A case's (or a part's) status from its steps: any FAIL fails it; all SKIP, or none, skips it; else a PASS."""
    if any(s["status"] == "FAIL" for s in steps):
        return "fail"
    if not steps or all(s["status"] == "SKIP" for s in steps):
        return "skipped"
    return "pass" if any(s["status"] == "PASS" for s in steps) else "skipped"


class _ConfirmedOps:
    """The ops module, with apply_ops confirming caution ops (unless a dry run)."""

    def __init__(self, mod):
        self._mod = mod

    def __getattr__(self, name):
        return getattr(self._mod, name)

    def apply_ops(self, rpc, **kw):
        kw.setdefault("confirm_caution", True)
        return self._mod.apply_ops(rpc, **kw)


class LiveRun(Smoke):
    """Smoke's connection, guard, backup and reporting; cases from CASES instead of Smoke's fixed phases."""

    def __init__(self, args, lib):
        super().__init__(args, lib)
        # Caution ops (ops.CAUTION_OPS) run here without CONFIRM_REQUIRED: the operator chose these cases, and every
        # write case works in the PAB_TEST project or on a copy it made (live_smoke's guard).
        self.ops = _ConfirmedOps(self.ops)
        self.report["runner"] = "uxp_live"
        self.report["cases"] = []
        self.backed_up = False

    def host(self):
        info = (self.ping or {}).get("hostInfo") or {}
        return {"version": info.get("version"), "build": info.get("buildNumber"), "locale": info.get("uiLocale")}

    def query(self, what, **params):
        """A query read with its own params as actions.json names them."""
        return self.ops.query(self.rpc, what=what, params=params or None)

    def apply(self, ops, label):
        return self.ops.apply_ops(self.rpc, ops=ops, label=f"{self.label} {label}")

    def dev_flag(self, on):
        """The panel's dev-only riskySelection flag (api_smoke dev_flags): True when the panel says it is now `on`."""
        try:
            reply = self.rpc("api_smoke", {"case": "dev_flags", "riskySelection": on})
        except Exception as e:  # noqa: BLE001 - recorded
            self.error(f"risky: dev flag riskySelection {'on' if on else 'off'}", e, write=True)
            return False
        now = ((reply.get("steps") or [{}])[0].get("detail") or {}).get("now") or {}
        return self.check(f"risky: dev flag riskySelection {'on' if on else 'off'}", now.get("riskySelection") is on,
                          f"{now}")

    def run_case(self, name, spec):
        if spec.get("risky") and not self.args.risky:
            self.record("SKIP", f"{name}", "a risky case (it crashed Premiere once): run it with --case and --risky")
            return "skipped"
        if spec["write"]:
            if not self.args.write:
                self.record("SKIP", f"{name}", "a write case: run with --write")
                return "skipped"
            if not self.backed_up:
                self.writes_allowed = True
                self.backed_up = self.backup()
                if not self.backed_up:
                    self.writes_allowed = False
                    self.record("SKIP", f"{name}", "no backup of the project file, so no writes")
                    return "skipped"
            if not self.can_write(name):
                return "skipped"
        start = len(self.results)  # after the run's one backup: a case is judged by its own steps only
        try:
            if spec.get("risky"):
                print(f"{'RUNNING':<11} {name}: a risky case; if Premiere quits, the last line above says where",
                      flush=True)
            if not spec.get("risky") or self.dev_flag(True):
                spec["fn"](self)
        except Refused:
            raise
        except Exception as e:  # noqa: BLE001 - recorded, the run goes on
            self.error(f"{name}: unexpected", e, write=spec["write"])
        finally:
            if spec.get("risky"):
                self.dev_flag(False)
        steps = self.results[start:]
        status = judge(steps)
        self.report["cases"].append({"name": name, "status": status, "covers": spec["covers"], "write": spec["write"],
                                     "steps": [s["name"] for s in steps]})
        for prefix, methods in (spec.get("step_covers") or {}).items():
            part = [s for s in steps if s["name"].startswith(prefix)]
            self.report["cases"].append({"name": f"{name} [{prefix}]", "status": judge(part), "covers": methods,
                                         "write": spec["write"], "steps": [s["name"] for s in part], "partOf": name})
        return status

    def run(self):
        try:
            self.bootstrap()
        except Refused as e:
            self.record("FAIL", "bootstrap", str(e))
            self.save()
            return 2
        self.report["host"] = self.host()
        self.report["date"] = datetime.now().isoformat(timespec="seconds")
        names = self.args.case or [n for n in CASES if not CASES[n]["risky"]]
        unknown = [n for n in names if n not in CASES]
        if unknown:
            self.record("FAIL", "cases", f"unknown case(s): {', '.join(unknown)}; --list shows them")
            self.save()
            return 2
        for n in names:
            self.run_case(n, CASES[n])
        self.save()
        whole = [c for c in self.report["cases"] if not c.get("partOf")]
        fails = sum(1 for c in whole if c["status"] == "fail")
        print(f"\n{len(whole)} case(s) on Premiere {self.report['host']}: "
              f"{sum(1 for c in whole if c['status'] == 'pass')} pass, {fails} fail; "
              f"report {self.out / 'uxp_live.json'}", flush=True)
        return 1 if fails or any(r["status"] == "FAIL" for r in self.results) else 0

    def save(self):
        self.write_json("uxp_live.json", self.report)


# ---------------------------------------------------------------------------------------------- cases
# Each case: do it through public actions, read it back, put it back. Restores go in `finally` and record their own
# step, so a failed restore is visible.

def _top_video_track(run):
    seq = run.ops.get_sequence(run.rpc)
    return f"V{max(1, len(seq.get('videoTracks') or []))}"


def _track_name(run, label):
    tracks = run.query("clips", tracks=[label]).get("tracks") or []
    return tracks[0].get("name") if tracks else None


LUT_SCAN = 12  # footage items whose embedded LUT _live_lut reads (item.info, read only)
_LUT_GUID = re.compile(r"^\{?[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}?$")  # ppro_bridge.ops._LUT_ID


def _live_lut(run):
    """An input LUT id for the input LUT cases, only from what the bridge itself discovers (nothing downloaded or
    guessed), the first found: PAB_LIVE_LUT (a LUT id, or a saved .prproj whose LUTs ops.project_luts lists, e.g. a
    project where a camera LUT was once set as an input LUT), an item's input LUT (list_project_items), a LUT the
    active project's saved file lists (project_luts), a LUT embedded in one of the first LUT_SCAN footage items
    (item.info embeddedLutId, read only). (id, where it came from), or (None, None)."""
    env = os.environ.get("PAB_LIVE_LUT", "").strip()
    if env:
        if _LUT_GUID.match(env):
            return env.strip("{}").lower(), "PAB_LIVE_LUT"
        if env.lower().endswith(".prproj") and Path(env).is_file():
            try:
                for e in run.ops.project_luts(env):
                    if e.get("id"):
                        return e["id"], f"LUT {e.get('name') or e.get('file')} of {Path(env).name} (PAB_LIVE_LUT)"
            except Exception:  # noqa: BLE001 - unreadable: the other sources are tried
                pass
    items = run.ops.list_project_items(run.rpc).get("items") or []
    for r in items:
        if r.get("inputLutId"):
            return r["inputLutId"], f"the input LUT of {r.get('name')}"
    path = str((run.project or {}).get("path") or "").removeprefix("\\?\\")
    if path and Path(path).is_file():
        try:
            for e in run.ops.project_luts(path):
                if e.get("id"):
                    return e["id"], f"LUT {e.get('name') or e.get('file')} of the saved project file"
        except Exception:  # noqa: BLE001 - no LUT there: the next source
            pass
    for r in [i for i in items if i.get("mediaPath")][:LUT_SCAN]:
        ref = f"{r['bin']}/{r['name']}" if r.get("bin") else r.get("name")
        try:
            rows = {e["name"]: e for e in run.query("item.info", item=ref).get("entries") or []}
        except Exception:  # noqa: BLE001 - an ambiguous or unreadable item: the next one
            continue
        emb = rows.get("embeddedLutId") or {}
        if emb.get("status") == "ok" and emb.get("value"):
            return emb["value"], f"the LUT embedded in {ref}"
    return None, None


LUT_SKIP = ("no item and no LUT of the saved project file to take an input LUT from, and no LUT embedded in the first "
            f"{LUT_SCAN} footage items: set PAB_LIVE_LUT to a LUT id or to a saved .prproj that uses one")


@case("track.rename (video)", covers=["VideoTrack#createSetNameAction"], write=True,
      doc="Rename the top video track through apply_ops track.rename, read it back, rename it back.")
def case_track_rename(run):
    label = _top_video_track(run)
    before = _track_name(run, label)
    if before is None:
        run.record("FAIL", "track.rename: read the name", f"query clips returned no track {label}")
        return
    temp = f"{run.label} track"
    try:
        run.apply([{"op": "track.rename", "track": label, "name": temp}], "rename track")
        run.check("track.rename: reads back", _track_name(run, label) == temp, f"{label}: {before!r} -> {temp!r}")
    finally:
        try:
            run.apply([{"op": "track.rename", "track": label, "name": before}], "rename track back")
            run.check("track.rename: restored", _track_name(run, label) == before, f"{label} back to {before!r}")
        except Exception as e:  # noqa: BLE001
            run.error("track.rename: restore", e, write=True)
            run.left.setdefault("trackNames", []).append({"track": label, "name": before})


# ---------------------------------------------------------------------------------------------- native razor
# Premiere 27.1 build 72 added SequenceEditor#createRazorTrackAction / #createRazorAllTracksAction; the bridge exposes
# them as the `razor` action (ops.razor). These cases place a test clip in live_smoke's scratch region (after the end
# of every clip on every track: plan_region refuses a region that is not empty), import its media into this run's
# own bin, razor it through the public action (a dry run first), read it back, then remove the pieces (remove_items
# dry run first: exactly what this run placed) and the bin, and compare the whole timeline and the project items with
# what they were before. Whether Premiere cuts the linked audio although razorLinkedTrackItems is false is not known
# yet: it is recorded as PASS (left whole) or KNOWN_ISSUE (cut), never as a FAIL of the case.

RAZOR_MEDIA = "broll_audio.mp4"


def _outside_region(run, items=None):
    """The user's clips: everything that starts before the scratch region, as comparable keys."""
    return sorted((c["track"], c.get("name"), round(c["start"], 6), round(c["end"], 6),
                   round(c.get("inPoint") or 0, 6), round(c.get("outPoint") or 0, 6))
                  for c in (items if items is not None else run.timeline())
                  if c["start"] < run.region_start - run.frame / 2)


def _razor_setup(run, name):
    """Import --media's B-roll into this run's bin and place it whole at the start of the scratch region on the top
    video track (its audio leg on the highest audio track). The placed video clip, or None (recorded why).
    run.razor_region: the scratch region was planned, so the teardown has a region to clean."""
    run.razor_region = False
    media = getattr(run.args, "media", None)
    if not media:
        run.record("SKIP", f"{name}: media", f"needs --media with {RAZOR_MEDIA} (tests/live/make_media.py)")
        return None
    path = (Path(media).expanduser() / RAZOR_MEDIA).resolve()
    if not path.is_file():
        run.record("FAIL", f"{name}: media", f"{path} not found")
        return None
    run.files, run.items, run.placements = {"broll": path}, {}, []
    run.before_timeline = run.timeline()
    run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
    if not run.plan_region():
        return None
    run.razor_region = True
    if not run.import_media():
        return None
    return run.insert(f"{name}: place the test clip", "broll", run.region_start)


def _razor_teardown(run):
    if not getattr(run, "razor_region", False):
        return
    run.razor_region = False
    run.capture()
    run.cleanup()
    run.remove_bins([run.bin])
    run.compare_after()


def _razor(run, name, at, *, all_tracks=False):
    """ops.razor on the top video track at `at`: a dry run first (nothing may change), then the cut. Its reply, or
    None (recorded why)."""
    user = _outside_region(run)
    region = [run.key(c) for c in run.region_items()]
    try:
        dry = run.ops.razor(run.rpc, track=run.vlabel, at=at, all_tracks=all_tracks, dry_run=True,
                            expect_seq=run.seq.get("name"))
    except Exception as e:  # noqa: BLE001
        run.error(f"{name}: dry run", e)
        return None
    target = next((e for e in dry.get("tracks") or [] if e.get("track") == run.vlabel), {})
    run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and not dry.get("razored")
              and target.get("crossing") is True and [run.key(c) for c in run.region_items()] == region,
              f"would cut {run.vlabel} at {dry.get('cutSeconds')}s with {dry.get('method')}")
    try:
        got = run.ops.razor(run.rpc, track=run.vlabel, at=at, all_tracks=all_tracks, label=f"{run.label}: {name}",
                            expect_seq=run.seq.get("name"))
    except Exception as e:  # noqa: BLE001
        run.error(name, e, write=True)
        return None
    finally:
        run.capture()
    run.check(f"{name}: user clips untouched", _outside_region(run) == user, "every clip before the scratch region")
    return got


def _check_pieces(run, name, label, clip, cut):
    """On `label`: `clip` (as placed) is now two pieces meeting exactly at `cut`, its source continuing."""
    pieces = sorted((c for c in run.placements if c["track"] == label), key=lambda c: c["start"])
    ok = (len(pieces) == 2 and abs(pieces[0]["start"] - clip["start"]) <= 1e-6 and abs(pieces[0]["end"] - cut) <= 1e-6
          and abs(pieces[1]["start"] - cut) <= 1e-6 and abs(pieces[1]["end"] - clip["end"]) <= 1e-6
          and abs((pieces[0].get("outPoint") or 0) - (pieces[1].get("inPoint") or 0)) <= 1e-6)
    run.check(f"{name}: {label} read back as two pieces", ok,
              "; ".join(f"{c['start']:.6f}-{c['end']:.6f} (source {c.get('inPoint')}-{c.get('outPoint')})"
                        for c in pieces))
    return ok


def _check_audio_leg(run, name, clip):
    legs = [c for c in run.placements if c["track"] == run.alabel]
    if not legs:
        return run.record("SKIP", f"{name}: linked audio leg", f"no audio leg on {run.alabel}")
    whole = len(legs) == 1 and abs(legs[0]["start"] - clip["start"]) <= run.frame / 2
    return run.record("PASS" if whole else "KNOWN_ISSUE", f"{name}: linked audio leg left whole",
                      f"{run.alabel}: {len(legs)} clip(s)" + ("" if whole else ": Premiere cut the linked audio too "
                                                                             "(razorLinkedTrackItems false)"))


@case("razor (one video track)", covers=["SequenceEditor#createRazorTrackAction"], write=True,
      doc="Place a test clip after the sequence end on the top video track (--media), razor it in the middle through "
          "the razor action (dry run first), read it back, remove the pieces and the bin.")
def case_razor_track(run):
    name = "razor"
    try:
        clip = _razor_setup(run, name)
        if not clip:
            return
        cut = run.snap((clip["start"] + clip["end"]) / 2)
        got = _razor(run, name, cut)
        if got is None:
            return
        entry = next((e for e in got.get("tracks") or [] if e.get("track") == run.vlabel), {})
        run.check(f"{name}: verified by the panel", got.get("verified") is True and entry.get("split") is True,
                  f"cutSeconds {got.get('cutSeconds')}, {got.get('method')}, undo {got.get('undoLabel')!r}")
        _check_pieces(run, name, run.vlabel, clip, got.get("cutSeconds", cut))
        try:
            left = run.inspect_clip((clip["start"] + cut) / 2)
            right = run.inspect_clip((cut + clip["end"]) / 2)
            names = [[c.get("matchName") for c in x.get("components") or []] for x in (left, right)]
            run.check(f"{name}: both pieces keep the clip's components", names[0] == names[1] and bool(names[0]),
                      " | ".join(", ".join(n) for n in names))
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: inspect the pieces", e)
        _check_audio_leg(run, name, clip)
    finally:
        _razor_teardown(run)


@case("razor all video tracks", covers=["SequenceEditor#createRazorAllTracksAction"], write=True,
      doc="The same test clip, cloned onto the video track below when there is one, both in the scratch region (no "
          "user clip lies there on any track); razor every video track in the middle, read back, clean up.")
def case_razor_all_tracks(run):
    name = "razor all"
    try:
        clip = _razor_setup(run, name)
        if not clip:
            return
        cut = run.snap((clip["start"] + clip["end"]) / 2)
        labels = [run.vlabel]
        if run.vt > 0:
            try:
                run.rpc("clone_clip", {"kind": "video", "track": run.vt, "atSeconds": cut, "offsetSeconds": 0.0,
                                       "trackOffset": -1, "undoLabel": f"{run.label}: {name} copy below"})
                labels.append(f"V{run.vt}")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: copy onto V{run.vt}", e, write=True)
                return
            finally:
                run.capture()
        got = _razor(run, name, cut, all_tracks=True)
        if got is None:
            return
        split = {e.get("track"): e.get("split") for e in got.get("tracks") or []}
        run.check(f"{name}: verified by the panel", got.get("verified") is True and all(split.get(x) for x in labels),
                  f"{got.get('method')}: {split}")
        for label in labels:
            _check_pieces(run, name, label, clip, got.get("cutSeconds", cut))
        _check_audio_leg(run, name, clip)
    finally:
        _razor_teardown(run)


# ---------------------------------------------------------------------------------------------- category cases
# One module per category (tests/live/cases/<category>.py), each owned by whoever writes that category.

CATEGORY_CASES = ("clips", "coverage", "effects", "events", "export", "items", "legacy", "metadata", "project", "sequences",
                  "tracks")


def _register_categories():
    import importlib
    for cat in CATEGORY_CASES:
        importlib.import_module(f"cases.{cat}").register(case, sys.modules[__name__])


_register_categories()


# ---------------------------------------------------------------------------------------------- main

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--case", action="append", help="run only this case (repeatable); --list shows the names")
    ap.add_argument("--list", action="store_true", help="list the cases and what they cover, then stop")
    ap.add_argument("--write", action="store_true", help="allow the write cases (PAB_TEST* projects only)")
    ap.add_argument("--risky", action="store_true", help="also run the risky cases named with --case (they crashed "
                                                          "Premiere once); never part of a run without --case")
    ap.add_argument("--keep", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--any-project", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--media", default=None,
                    help=f"folder with {RAZOR_MEDIA} (tests/live/make_media.py) for the cases that place a test clip")
    ap.add_argument("--url", default=None)
    ap.add_argument("--out", default=None, help="report folder (default: a pab_smoke_<run id> folder in the temp dir)")
    a = ap.parse_args(argv)
    a.any_project = False  # never: evidence comes from a PAB_TEST* project only
    return a


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.list:
        for n, c in CASES.items():
            parts = "".join(f"; from steps {p!r}: {', '.join(m)}" for p, m in c["step_covers"].items())
            print(f"{n:32} {'write' if c['write'] else 'read ':5}{' RISKY (--case + --risky only)' if c['risky'] else ''} covers {', '.join(c['covers'])}{parts}\n    {c['doc']}")
        return 0
    try:
        from ppro_bridge import media, ops, replace, spec, transport
        from ppro_bridge.console import utf8_stdio
        from ppro_bridge.errors import BridgeError
    except ImportError as e:
        print(f"FAIL        bootstrap  cannot import ppro_bridge ({e})", flush=True)
        return 2
    utf8_stdio()
    lib = {"ops": ops, "replace": replace, "spec": spec, "transport": transport, "media": media,
           "BridgeError": BridgeError}
    return LiveRun(args, lib).run()


if __name__ == "__main__":
    sys.exit(main())
