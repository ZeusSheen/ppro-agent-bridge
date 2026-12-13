"""Build ATLAS.md, the map of everything the bridge can do, and its two skill copies.

  python scripts/build_atlas.py                     write ATLAS.md, .claude/skills/ppro-atlas/SKILL.md and
                                                    .agents/skills/ppro-atlas/SKILL.md (only what changed)
  python scripts/build_atlas.py --check             write nothing; exit 1 when any of them is out of date
  python scripts/build_atlas.py --refresh-evidence  first rewrite tests/live/atlas_evidence.json from the coverage
                                                    table and the live-run reports, then build
        [--coverage ../uxp_api_coverage.csv] [--runs ../live-runs]

Inputs, all in the repository (so --check and tests/test_atlas.py give the same answer on any checkout):
  ppro_bridge/actions.json        the CLI commands (`commands`), apply_ops' op variants and query's read variants, each
                                  with its doc; an op's `evidence` names the live case that tests it
                                  ("pending live: <case>") or the api_smoke pass it came with
  ppro_bridge/spec_parts/*.json   which category file defines each 0.8 op and read (the domain of a leaf no
                                  LEAF_RULES rule takes)
  tests/live/uxp_live.py          the live cases (tests/live/cases/*.py): name, covers, risky
  tests/live/cases/legacy.py      LEGACY: the commands, ops and reads each legacy case drives
  tests/live/legacy_map.json      the UXP calls each command, op and read makes (static map of plugin/lib)
  tests/live/excluded.json        the UXP methods left out on purpose, with the reason
  tests/live/atlas_evidence.json  a snapshot of the evidence kept outside the repository, rewritten only by
                                  --refresh-evidence: the coverage table's status of every method
                                  (../uxp_api_coverage.csv, with its counts) and each live case's latest decided
                                  outcome on build 72 (../live-runs/*/uxp_live.json; a fail whose every failed step is
                                  NO_PANEL, i.e. Premiere had gone, does not count)

Marks (derived, never typed per leaf; marks() has the exact order):
  ✓  a live case that drives this leaf passed on build 72, or every UXP call legacy_map.json lists for it is verified
     in the coverage table, or (a command made of panel actions) every action it calls is ✓
  ⚠  a live case that drives it is risky=True (it crashed Premiere once), or needs a method excluded because it
     touches the user's own state (POLICY_EXCLUSIONS), or the op's doc says CAUTION (it removes or redirects the
     user's own work)
  ✗  switched off in the panel (doc "OFF on every panel"), or its cases failed on build 72 or cover only excluded
     methods, with none passing
  ·  no live evidence yet
The only hand-made parts are below, each with a comment: the domain of each leaf, a few case links the spec does not
carry (reads, razor), the short reasons printed next to ⚠ / ✗, purposes where the spec doc reads badly when cut to 12
words, and the prose sections (How pieces combine, Imagine, Limits). The build refuses a ⚠ / ✗ leaf without a reason,
a leaf without a domain, and an Imagine name that is not in the spec or not ✓ / ·.

Written as UTF-8 with LF line endings, only when the content changes.
"""

import argparse
import csv
import glob
import importlib
import json
import re
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SPEC = "ppro_bridge/actions.json"
PARTS = "ppro_bridge/spec_parts"
EXCLUDED = "tests/live/excluded.json"
EVIDENCE = "tests/live/atlas_evidence.json"
MASTER = "ATLAS.md"
COPIES = (".claude/skills/ppro-atlas/SKILL.md", ".agents/skills/ppro-atlas/SKILL.md")
OK, RISKY, OFF, OPEN = "✓", "⚠", "✗", "·"
MAX_PURPOSE_WORDS = 12
WRAP = 118  # prose line width, as the rest of the repository's Markdown


class AtlasError(Exception):
    """An input is missing, or the hand-made tables do not cover what the spec holds."""


def lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_json(root: Path, rel: str):
    path = root / rel
    if not path.is_file():
        raise AtlasError(f"{rel} is missing")
    return json.loads(path.read_bytes().decode("utf-8-sig"))


# ------------------------------------------------------------------------------------------------ the spec

def load_spec(root: Path) -> dict:
    """{"commands": {name: command}, "ops": {name: variant}, "reads": {name: variant}, "actions": {name: action},
    "category": {(kind, name): spec_parts file stem}}; dev-only commands are left out."""
    spec = read_json(root, SPEC)
    actions = {a["name"]: a for a in spec["actions"]}
    ops = actions["apply_ops"]["params"]["ops"]["items"]["variants"]
    reads = actions["query"]["variants"]
    commands = {c["name"]: c for c in spec["commands"] if not c.get("devOnly")}
    category = {}
    for path in sorted((root / PARTS).glob("*.json")):
        part = json.loads(path.read_bytes().decode("utf-8-sig"))
        for name in part.get("apply_ops") or {}:
            category[("op", name)] = path.stem
        for name in part.get("query") or {}:
            category[("read", name)] = path.stem
    return {"commands": commands, "ops": ops, "reads": reads, "actions": actions, "category": category}


def leaves(spec: dict):
    """(kind, name) of every leaf: commands, then ops, then reads, in spec order."""
    return ([("action", n) for n in spec["commands"]] + [("op", n) for n in spec["ops"]]
            + [("read", n) for n in spec["reads"]])


# ------------------------------------------------------------------------------------------------ live cases

def load_cases(root: Path) -> tuple[dict, dict]:
    """(CASES of tests/live/uxp_live.py: name -> {covers, risky, ...}, LEGACY of cases/legacy.py: case -> (cmds, covers))"""
    live = str(root / "tests" / "live")
    added = live not in sys.path
    if added:
        sys.path.insert(0, live)
    try:
        uxp_live = importlib.import_module("uxp_live")  # registers every case module (tests that import it share it)
        legacy = importlib.import_module("cases.legacy")
        return dict(uxp_live.CASES), dict(legacy.LEGACY)
    finally:
        if added:
            sys.path.remove(live)


# Hand-made case links the spec does not carry. Reads have no `evidence` field, and a few commands and ops are driven
# by cases outside cases/legacy.py's LEGACY table (uxp_live.py's own razor and track cases). Each value is a list of
# live case names (checked against the case registry: a name that is not a case stops the build).
HAND_CASES = {
    ("action", "razor"): ["razor (one video track)", "razor all video tracks"],
    # export_status polls a render job; the AAF and WAV export cases wait on it
    ("action", "export_status"): ["legacy: export_aaf", "legacy: export_sequence (WAV)"],
    ("op", "track.rename"): ["track.rename (video)"],
    ("read", "clip"): ["effects reads", "legacy: clip ops (name, disabled, param)"],
    ("read", "markers"): ["markers: comment, duration, type", "markers.details (placed)"],
    ("read", "clip.speed"): ["clip reads (speed, selection)"],
    ("read", "clip.info"): ["clip.set_speed", "clip.info selection test (detached)"],
    ("read", "selection"): ["clip reads (speed, selection)"],
    ("read", "effect.components"): ["effects reads", "effect.insert (video and audio)"],
    ("read", "keyframes.interpolation"): ["effects reads", "keyframes.interpolation (write)"],
    ("read", "mogrt.text"): ["mogrt: text"],
    ("read", "mogrt.installed_path"): ["mogrt: insert and remove"],
    ("read", "transcript.languages"): ["transcript reads"],
    ("read", "transcript.status"): ["transcript reads"],
    ("read", "export.extension"): ["export: extension of a preset"],
    ("read", "app.info"): ["export reads: extension, app info, preference, time helpers"],
    ("read", "app.preference"): ["export reads: extension, app info, preference, time helpers"],
    ("read", "time.convert"): ["export reads: extension, app info, preference, time helpers"],
    ("read", "item.info"): ["item reads: info, path, storage", "item.info (sequence item)"],
    ("read", "items.matching_path"): ["item reads: info, path, storage"],
    ("read", "project.storage"): ["item reads: info, path, storage"],
    ("read", "item.metadata"): ["item.metadata", "metadata columns / panel"],
    ("read", "item.c2pa"): ["item.c2pa"],
    ("read", "markers.details"): ["markers.details", "markers.details (placed)"],
    ("read", "project.unique_id"): ["project.unique_id"],
    ("read", "properties.value"): ["properties set / clear"],
    ("read", "project.open_list"): ["project reads: open list, colour, views, settings"],
    ("read", "project.color_settings"): ["project reads: open list, colour, views, settings"],
    ("read", "project.views"): ["project reads: open list, colour, views, settings"],
    ("read", "project.settings"): ["project reads: open list, colour, views, settings",
                                   "project reads: insertion bin, sequence by guid"],
    ("read", "sequence.settings"): ["sequences: settings read"],
    ("read", "workarea"): ["sequences: work area on a clone"],
    ("read", "tracks.state"): ["tracks.state"],
    ("read", "captions.items"): ["captions.items"],
    ("read", "clips.flags"): ["clips.flags (video)", "clips.flags (audio)"],
    # the transcript commands are driven by cases/events.py (legacy.py leaves them out)
    ("action", "import_transcript"): ["transcript: import, export"],
    ("action", "export_transcript"): ["transcript: import, export"],
    ("action", "transcribe_clip"): ["transcript: Speech-to-Text"],
    ("action", "list_transcripts"): ["transcript: Speech-to-Text"],
}
# Leaves proven outside the uxp_live cases (no case to link): the reason is the evidence.
HAND_VERIFIED = {
    ("action", "ping"): "every live run starts with it (live_smoke on b72: ping, compatible, probe)",
    ("action", "probe_api"): "its dump of build 72 is the coverage table's input",
    ("action", "list_presets"): "reads encoder presets from disk; it calls nothing in Premiere",
}
# Methods excluded because running them touches the user's own state, not because they fail: a leaf that needs one is
# ⚠ (opt-in), not ✗. The keys are excluded.json's.
POLICY_EXCLUSIONS = {"MediaManager#purgeMediaCache", "EncoderManager#startBatchEncode"}


def leaf_cases(spec: dict, cases: dict, legacy: dict) -> dict:
    """(kind, name) -> [case names]: an op's evidence ("pending live: <case>", or the Class#method an api_smoke pass
    names: every case covering it), LEGACY's command lists ("apply_ops <op>" and "query <read>" also link the apply_ops
    and query actions themselves) and HAND_CASES."""
    out = {leaf: [] for leaf in leaves(spec)}
    covering = {}
    for case_name, c in cases.items():
        for method in c.get("covers") or []:
            covering.setdefault(method, []).append(case_name)
    for name, variant in spec["ops"].items():
        evidence = (variant.get("evidence") or "").strip()
        m = re.match(r"(?:pending live|(?:passed|seen) live on Premiere [^:()]+ \([^)]*\)): (.+)$", evidence)
        if m:  # ppro_bridge/spec.py LIVE_EVIDENCE
            out[("op", name)].append(m.group(1))
        else:
            for method in re.findall(r"([A-Z]\w+#\w+)", evidence.split(":", 1)[0]):
                out[("op", name)].extend(covering.get(method, []))
    for case_name, (cmds, _covers) in legacy.items():
        for cmd in cmds:
            parts = cmd.split(" ", 1)
            if len(parts) == 2 and parts[0] in ("apply_ops", "query"):
                out[("op" if parts[0] == "apply_ops" else "read", parts[1])].append(case_name)
                out[("action", parts[0])].append(case_name)
            else:
                out.setdefault(("action", cmd), []).append(case_name)
    for key, names in HAND_CASES.items():
        out.setdefault(key, []).extend(names)
    unknown = sorted({n for names in out.values() for n in names if n not in cases})
    if unknown:
        raise AtlasError("case names that are not live cases: " + "; ".join(unknown))
    return {k: list(dict.fromkeys(v)) for k, v in out.items()}


def load_legacy_map(root: Path) -> dict:
    """tests/live/legacy_map.json: command (or "apply_ops <op>" / "query <read>") -> the UXP calls a run makes."""
    raw = read_json(root, "tests/live/legacy_map.json")
    return {k: v for k, v in raw.items() if not k.startswith("_")}


# ------------------------------------------------------------------------------------------------ evidence

def refresh_evidence(root: Path, coverage: Path, runs: Path) -> dict:
    """The snapshot tests/live/atlas_evidence.json holds, from the coverage table and the uxp_live reports."""
    if not coverage.is_file():
        raise AtlasError(f"{coverage} is missing")
    rows = list(csv.DictReader(lf(coverage.read_bytes().decode("utf-8-sig")).splitlines()))
    counts = {"rows": len(rows), "verified": 0, "excluded": 0, "broken": 0, "unclassified": 0}
    methods = {}
    for r in rows:
        status = (r.get("status") or "").strip() or "unclassified"
        counts[status if status in counts else "unclassified"] += 1
        methods[f"{r['class']}#{r['method']}"] = status
    decided, run_ids, hosts = {}, [], set()
    reports = [json.loads(Path(p).read_bytes().decode("utf-8-sig"))
               for p in glob.glob(str(runs / "*" / "uxp_live.json"))]
    for report in sorted(reports, key=lambda r: str(r.get("date"))):
        host = report.get("host") or {}
        if str(host.get("build")) != "72":  # the table is for build 72; other builds stay notes
            continue
        hosts.add(f"Premiere Pro {host.get('version')} build {host.get('build')}")
        run_ids.append(report.get("runId"))
        results = report.get("results") or []
        for c in report.get("cases") or []:
            status = c.get("status")
            if status == "fail":
                steps = set(c.get("steps") or [])
                fails = [r for r in results if r.get("status") == "FAIL" and r.get("name") in steps]
                if fails and all("NO_PANEL" in str(r.get("detail")) for r in fails):
                    status = "void"  # Premiere had gone (the crash of 10 Dec 00:39): not an outcome
            if status in ("pass", "fail"):
                decided[c["name"]] = status  # reports in date order: the latest decided outcome wins
            else:
                decided.setdefault(c["name"], "skipped")
    if len(hosts) != 1:
        raise AtlasError(f"expected the live runs of one build, found {sorted(hosts) or 'none'}")
    return {
        "_note": "Written by scripts/build_atlas.py --refresh-evidence: a snapshot of evidence kept outside the "
                 "repository (../uxp_api_coverage.csv and ../live-runs/*/uxp_live.json), so ATLAS.md builds the same "
                 "on any checkout. coverage: the table's status counts; methods: every row's status; cases: each live "
                 "case's latest decided outcome over the runs (pass or fail; a fail whose every failed step is "
                 "NO_PANEL does not count; skipped when never decided).",
        "host": hosts.pop(),
        "coverage": counts,
        "methods": dict(sorted(methods.items())),
        "runs": run_ids,
        "cases": dict(sorted(decided.items())),
    }


def evidence_text(evidence: dict) -> str:
    return json.dumps(evidence, ensure_ascii=False, indent=1) + "\n"


# ------------------------------------------------------------------------------------------------ marks

def marks(spec: dict, cases: dict, links: dict, evidence: dict, excluded: dict, calls_map: dict) -> dict:
    """(kind, name) -> mark for every leaf. In order, the first that decides:
      1. an op switched off in the panel (doc "OFF on every panel")                              ✗
         (after 2-4: an op whose doc says CAUTION is ⚠ unless ✗)
      2. HAND_VERIFIED                                                                            ✓
      3. its live cases: any risky (or needing a POLICY_EXCLUSIONS method) ⚠; else any whose latest decided outcome
         is pass ✓; else any that failed, or that covers only excluded methods, ✗
      4. legacy_map.json's UXP calls for it: every one verified in the coverage table             ✓
      5. a command made of panel actions (spec `calls`): every action ✓ by 2-4                    ✓ (⚠ / ✗ if one is)
      6. otherwise                                                                                ·"""
    outcome = evidence["cases"]
    method_status = evidence["methods"]

    def is_excluded(method):
        return method in excluded or method_status.get(method) == "excluded"

    def case_mark(name):
        c = cases[name]
        covers = c.get("covers") or []
        if c.get("risky") or any(m in POLICY_EXCLUSIONS for m in covers):
            return RISKY
        if outcome.get(name) == "pass":
            return OK
        if outcome.get(name) == "fail" or (covers and all(is_excluded(m) for m in covers)):
            return OFF
        return OPEN

    def by_evidence(leaf, map_key):
        got = [case_mark(n) for n in links.get(leaf, [])]
        if leaf in HAND_VERIFIED:
            got.append(OK)
        for mark in (RISKY, OK, OFF):
            if mark in got:
                return mark
        methods = calls_map.get(map_key) or []
        if methods and all(method_status.get(m) == "verified" for m in methods):
            return OK
        return OPEN

    out = {}
    for kind, name in leaves(spec):
        leaf = (kind, name)
        variant = spec["ops"].get(name) if kind == "op" else None
        if variant and ((variant.get("doc") or "").startswith("OFF on every panel") or variant.get("devOnly")):
            # devOnly: a release panel refuses it (not proved live); a dev build runs it
            out[leaf] = OFF
            continue
        out[leaf] = by_evidence(leaf, {"action": name, "op": f"apply_ops {name}", "read": f"query {name}"}[kind])
        if variant and "CAUTION" in (variant.get("doc") or "") and out[leaf] != OFF:
            out[leaf] = RISKY  # the spec itself warns: it removes or redirects the user's own work
    action_mark = {name: by_evidence(("action", name), name) for name in spec["actions"]}
    for name, cmd in spec["commands"].items():
        leaf = ("action", name)
        if out[leaf] != OPEN or not cmd.get("calls"):
            continue
        got = [action_mark.get(a, OPEN) for a in cmd["calls"]]
        out[leaf] = RISKY if RISKY in got else OFF if OFF in got else OK if all(g == OK for g in got) else OPEN
    return out




# ------------------------------------------------------------------------------------------------ hand-made tables

# The tree's domains, in order. Every leaf lands in exactly one: actions by name (ACTION_DOMAIN), ops and reads by the
# first matching rule of LEAF_RULES ("op:<name>" / "read:<name>" against a regular expression). apply_ops and query are
# the tree's root, not a domain. A leaf no rule takes stops the build.
DOMAINS = ("Project", "Bins & items", "Sequences", "Tracks", "Clips & timing", "Effects, keyframes & presets",
           "Transitions", "Graphics: MOGRT & captions", "Audio", "Markers & metadata", "Transcripts",
           "Export & Media Encoder", "App, workspace & Source Monitor", "Events", "After Effects (0.9)")
ROOT_ACTIONS = ("apply_ops", "query")
ACTION_DOMAIN = {
    "Project": ["get_project", "open_project", "save_project"],
    "Bins & items": ["list_project_items", "import_media", "remove_project_items", "subclip", "relink", "set_fps",
                     "set_input_lut"],
    "Sequences": ["get_sequence", "list_sequences", "set_active_sequence", "clone_sequence"],
    "Clips & timing": ["list_items", "insert_clip", "remove_items", "razor", "split_clip", "cut_range", "extend_cut",
                       "shift_items", "snap_edges", "select_items", "set_scale", "replace_clip", "apply_plan",
                       "lint_timeline"],
    "Effects, keyframes & presets": ["inspect_items", "set_params", "remove_effect", "remove_keyframes", "list_effects",
                                     "list_effect_presets", "apply_preset"],
    "Transitions": ["list_transition_names", "add_transition", "remove_transition"],
    "Graphics: MOGRT & captions": ["conform_captions"],
    "Audio": ["set_volume", "add_audio_effect", "export_audio", "review_cuts"],
    "Markers & metadata": ["add_marker", "list_markers", "remove_marker"],
    "Transcripts": ["list_transcripts", "export_transcript", "import_transcript", "transcribe_clip"],
    "Export & Media Encoder": ["export_frame", "export_frames", "export_otio", "export_xml", "export_aaf",
                               "export_video", "list_presets"],
    "App, workspace & Source Monitor": ["ping", "probe_api"],
    "After Effects (0.9)": ["ae"],
}
LEAF_RULES = (
    (r"op:item\.set_metadata_field$", "Markers & metadata"),
    (r"op:item\.new_", "Bins & items"),
    (r"(op|read):project\.", "Project"),
    (r"read:item\.(metadata|c2pa)$", "Markers & metadata"),
    (r"(op|read):(bin|item|items)\.", "Bins & items"),
    (r"read:bins$", "Bins & items"),
    (r"op:(sequence|workarea|scene)\.", "Sequences"),
    (r"read:(sequence|sequence\.settings|workarea)$", "Sequences"),
    (r"(op|read):tracks?\.", "Tracks"),
    (r"(op|read):(clip|clips|selection)(\.|$)", "Clips & timing"),
    (r"(op|read):(effect|keyframes|param|preset)\.", "Effects, keyframes & presets"),
    (r"(op|read):(mogrt|captions)\.", "Graphics: MOGRT & captions"),
    (r"(op|read):(marker|markers|metadata|properties)(\.|$)", "Markers & metadata"),
    (r"read:transcript\.", "Transcripts"),
    (r"(op|read):export\.", "Export & Media Encoder"),
    (r"(op|read):(events\.watch|app\.event_message)$", "Events"),
    (r"(op|read):(app|workspace|source|mediacache|time)\.", "App, workspace & Source Monitor"),
)
# A 0.8 op or read no rule takes falls back to its spec_parts category's domain.
CATEGORY_DOMAIN = {"clips": "Clips & timing", "effects": "Effects, keyframes & presets", "events": "Events",
                   "export": "Export & Media Encoder", "items": "Bins & items", "metadata": "Markers & metadata",
                   "project": "Project", "sequences": "Sequences", "tracks": "Tracks"}

# Purposes where the spec doc, cut to 12 words, reads badly (an API name, a CAUTION, a cut mid-thought). Every other
# leaf takes purpose_of(doc). At most 12 words (the build checks).
PURPOSE = {
    ("action", "get_sequence"): "active sequence: frame size, fps, tracks and its fingerprint",
    ("action", "open_project"): "open a .prproj, or bring an open one to the front",
    ("action", "set_active_sequence"): "switch the active sequence by name or guid",
    ("action", "select_items"): "select Timeline clips for Premiere's own panels (Enhance Audio)",
    ("action", "list_items"): "clips on the timeline with source in / out and media path",
    ("action", "inspect_items"): "each clip's effect chain, param values, keyframes and transitions",
    ("action", "export_frame"): "one frame of the program output as an image",
    ("action", "export_frames"): "several frames, optionally one contact sheet",
    ("action", "export_otio"): "the timeline as OpenTimelineIO JSON with media paths and transitions",
    ("action", "list_transcripts"): "which clips have a transcript, plus Speech-to-Text jobs",
    ("action", "export_transcript"): "save a clip's Premiere transcript JSON",
    ("action", "import_transcript"): "attach a transcript file to a clip, verified by word count",
    ("action", "transcribe_clip"): "Premiere Speech-to-Text: start, poll, export",
    ("action", "add_marker"): "sequence marker with name, comment, duration and colour",
    ("action", "list_markers"): "the active sequence's markers with their colours",
    ("action", "remove_marker"): "remove one sequence marker by guid or name",
    ("action", "list_sequences"): "every sequence with guid, active flag and restore-point flag",
    ("action", "clone_sequence"): "a restore point before risky edits, or a named copy",
    ("action", "insert_clip"): "place a project item, or a source range, at a time",
    ("action", "set_scale"): "Motion > Scale per clip: a percent, fit or fill",
    ("action", "set_fps"): "interpret footage at another frame rate",
    ("action", "subclip"): "a subclip of a project item in a bin, read back",
    ("action", "relink"): "point an item at another media file after checking it matches",
    ("action", "set_input_lut"): "set or clear project items' input LUT",
    ("action", "remove_items"): "remove clips in a range, optionally rippling the gap closed",
    ("action", "apply_plan"): "execute a JSON edit plan: imports, placements, scale, markers",
    ("action", "replace_clip"): "Replace With Clip keeping range, effects, keyframes and transitions",
    ("action", "set_params"): "effect params and keyframes on a clip, from a JSON file",
    ("action", "set_volume"): "clip volume in dB on one clip or a range",
    ("action", "add_transition"): "a video transition at a clip's start or end, frame-snapped",
    ("action", "remove_transition"): "remove the video transition at a clip's start or end",
    ("action", "remove_effect"): "remove one added effect from a clip, chain read back",
    ("action", "remove_keyframes"): "remove keyframes of one param in a range, or all of them",
    ("action", "razor"): "native razor: cut the clip under a time, one undo step",
    ("action", "split_clip"): "split a clip keeping every attribute (razor, or clone + trim)",
    ("action", "cut_range"): "remove a time range on all tracks; close the gap in sync",
    ("action", "extend_cut"): "open up a cut with more source; everything after moves right",
    ("action", "snap_edges"): "put clip edges that drifted off the frame grid back on it",
    ("action", "shift_items"): "move every clip after a time by whole frames, in sync",
    ("action", "conform_captions"): "trim pre-rendered caption pieces to SRT line boundaries",
    ("action", "review_cuts"): "listening report: breaths, clipped words, room-tone jumps, clicks",
    ("action", "lint_timeline"): "slivers, tight cuts, gaps, overlaps, A/V mismatches, clips past the end",
    ("action", "export_audio"): "the sequence audio as a WAV for analysis",
    ("action", "list_presets"): "encoder presets (.epr) on disk with the format each writes",
    ("action", "export_video"): "render the sequence with a preset, checked with ffprobe",
    ("action", "export_aaf"): "AAF export with every option, as a polled job",
    ("action", "export_xml"): "Final Cut Pro 7 XML of the sequence, checked",
    ("action", "list_effects"): "video and audio effects Premiere can add",
    ("action", "add_audio_effect"): "add an audio effect by name to one clip or a range",
    ("action", "probe_api"): "inventory of this build's UXP API, diffable against an earlier dump",
    ("action", "list_effect_presets"): "effect presets (.prfpset) on disk, and which apply_preset can replay",
    ("action", "apply_preset"): "apply a .prfpset to a clip or a range through set_params",
    ("action", "apply_ops"): "many ops in one transaction, one undo step, each read back",
    ("action", "query"): "named reads: clips, effects, markers, bins, settings and more",
    ("op", "marker.remove"): "remove one marker (refused when none or several match)",
    ("op", "clip.set_name"): "rename the clip instance under a time",
    ("op", "clip.set_disabled"): "disable or enable the clip under a time",
    ("op", "param.set"): "a static value for one param of an existing component",
    ("op", "sequence.set_in_out"): "set the active sequence's in and / or out point",
    ("op", "sequence.set_player_position"): "move the playhead",
    ("op", "bin.create"): "create a bin in the root or in a parent bin",
    ("op", "bin.rename"): "rename a bin",
    ("op", "clip.set_speed"): "speed, reverse and pitch of a clip and its linked clips",
    ("op", "selection.set"): "set the Timeline selection",
    ("op", "selection.clear"): "clear the Timeline selection",
    ("op", "selection.remove"): "take clips out of the Timeline selection",
    ("op", "mogrt.insert"): "insert a .mogrt as a new clip on a video track",
    ("op", "preset.save"): "save a clip's components as an effect preset (.prfpset)",
    ("op", "effect.set_instance_name"): "name one component as Effect Controls shows it",
    ("op", "mogrt.set_text"): "change a MOGRT text layer: text, font, size, caps",
    ("op", "effect.insert"): "insert an effect at an exact chain index",
    ("op", "keyframes.set_interpolation"): "set every keyframe of one param to linear, hold, bezier...",
    ("op", "events.watch"): "listen to Premiere's events for 1-30 s, return what arrived",
    ("op", "export.encode_file"): "queue a media file, or a range of it, in Media Encoder",
    ("op", "export.encode_item"): "queue a clip or sequence item in Media Encoder",
    ("op", "export.batch_start"): "start Media Encoder's whole queue",
    ("op", "export.launch_encoder"): "start Adobe Media Encoder if it is not running",
    ("op", "export.set_xmp"): "embedded or sidecar XMP on sequence exports",
    ("op", "export.sequence_area"): "render part of the sequence inside Premiere",
    ("op", "workspace.load"): "switch Premiere's workspace",
    ("op", "app.set_preference"): "set one of Premiere's boolean preferences",
    ("op", "mediacache.purge"): "delete Premiere's media cache files",
    ("op", "source.open"): "open a project item or media file in the Source Monitor",
    ("op", "source.play"): "play the Source Monitor at a speed",
    ("op", "source.set_position"): "move the Source Monitor's playhead",
    ("op", "source.close"): "close the Source Monitor's clip, or all of them",
    ("op", "app.event_message"): "post an info, warning or error to Premiere's Events panel",
    ("op", "item.set_color_label"): "set the colour label of a project item or bin",
    ("op", "item.set_interpretation"): "interpret footage: frame rate, alpha, fields, PAR, input LUT, VR",
    ("op", "item.set_pixel_aspect_override"): "override an item's pixel aspect ratio",
    ("op", "item.set_offline"): "take a project item's media offline",
    ("op", "item.attach_proxy"): "attach a proxy file to a project item",
    ("op", "item.detach_proxy"): "take a project item's proxy off",
    ("op", "bin.create_smart"): "create a smart bin (a saved search)",
    ("op", "item.rename"): "rename a project item or bin",
    ("op", "item.move"): "move a project item or bin into another bin",
    ("op", "item.set_in_out"): "set a footage item's own in / out point",
    ("op", "item.refresh_media"): "make Premiere read an item's media file again",
    ("op", "item.set_scale_to_frame"): "turn on scale to frame size for a footage item",
    ("op", "item.set_metadata_field"): "write, add or clear one project metadata field of an item",
    ("op", "metadata.add_field"): "add your own field to the project's metadata schema",
    ("op", "properties.set_value"): "set a custom property stored on the active sequence",
    ("op", "properties.clear_value"): "clear a custom property of the active sequence",
    ("op", "item.new_adjustment_layer"): "make a new adjustment layer item",
    ("op", "item.new_transparent_video"): "make a new transparent video item",
    ("op", "item.new_color_matte"): "make a new colour matte item",
    ("op", "project.import_sequences"): "import sequences from another .prproj",
    ("op", "project.import_ae_comps"): "import After Effects comps through Dynamic Link",
    ("op", "project.pause_growing"): "pause or resume growing-file monitoring",
    ("op", "project.set_ingest"): "turn the project's ingest setting on or off",
    ("op", "project.set_scratch_disks"): "change the project's scratch disks",
    ("op", "project.create"): "create a new, empty project file",
    ("op", "project.save_as"): "save a project under a new file (Premiere moves to it)",
    ("op", "project.close"): "close an open project",
    ("op", "project.open"): "open a project file that is not open yet",
    ("op", "sequence.set_frame_size"): "change a sequence's frame size (any sequence, active or not)",
    ("op", "sequence.set_settings"): "frame rate, fields, PAR, audio rate, preview format, bit depth...",
    ("op", "sequence.set_zero_point"): "set a sequence's starting timecode",
    ("op", "workarea.set"): "set a sequence's work area",
    ("op", "sequence.create"): "create an empty sequence, optionally from a preset",
    ("op", "sequence.create_from_media"): "new sequence from project items (New Sequence From Clip)",
    ("op", "sequence.open"): "open a sequence in the Timeline (makes it active)",
    ("op", "sequence.close"): "close a sequence's Timeline tab",
    ("op", "sequence.delete"): "delete a sequence from the project",
    ("op", "sequence.subsequence"): "a new sequence from the in / out range",
    ("op", "scene.detect_edits"): "Scene Edit Detection on the selected clips",
    ("op", "track.set_locked"): "lock or unlock a video, audio or caption track",
    ("op", "track.set_targeted"): "target or untarget a track",
    ("op", "track.set_muted"): "mute or unmute a video, audio or caption track",
    ("op", "track.set_name"): "rename an audio or caption track",
    ("read", "clips"): "clips on tracks: times, source in / out, speed, media path",
    ("read", "clip"): "one clip's component chain with params and keyframes",
    ("read", "bins"): "bins and project items under a bin path",
    ("read", "sequence"): "frame size, fps, duration, playhead, in / out, tracks",
    ("read", "clip.speed"): "speed and reverse flag of the clip under a time",
    ("read", "clip.info"): "every getter of the clip under a time",
    ("read", "selection"): "the Timeline selection",
    ("read", "effect.components"): "every component of a clip in chain order, with instance names",
    ("read", "keyframes.interpolation"): "one param's keyframes with their interpolation",
    ("read", "mogrt.text"): "the text layers of a MOGRT clip (After Effects templates)",
    ("read", "mogrt.installed_path"): "where Premiere installs Motion Graphics templates",
    ("read", "transcript.languages"): "Speech-to-Text languages and installed language packs",
    ("read", "transcript.status"): "whether an item has a transcript",
    ("read", "export.extension"): "the file extension a preset writes",
    ("read", "app.info"): "Premiere facts: After Effects / Media Encoder installed, workspace names",
    ("read", "app.preference"): "read one Premiere preference",
    ("read", "time.convert"): "seconds, timecode and frames with Premiere's own helpers",
    ("read", "item.info"): "everything readable about a project item or bin",
    ("read", "items.matching_path"): "project items whose media path matches a file",
    ("read", "project.storage"): "the project's scratch disks and ingest setting",
    ("read", "item.metadata"): "an item's project, XMP, column and panel metadata",
    ("read", "item.c2pa"): "an item's C2PA (Content Credentials) manifest",
    ("read", "markers.details"): "markers with colour, target and URL, of a sequence or clip",
    ("read", "project.unique_id"): "unique ids of the project, sequence and items",
    ("read", "properties.value"): "one custom property of the active sequence",
    ("read", "project.open_list"): "the projects open in this Premiere",
    ("read", "project.color_settings"): "the project's colour settings",
    ("read", "project.views"): "Project panel views and their selection",
    ("read", "project.settings"): "project-level settings, insertion bin, sequence by guid",
    ("read", "sequence.settings"): "every SequenceSettings getter of a sequence",
    ("read", "workarea"): "a sequence's work area in / out",
    ("read", "tracks.state"): "every track: locked, targeted, muted, name, index",
    ("read", "captions.items"): "the items on a caption track with their times",
    ("read", "clips.flags"): "per clip: selected, track index, media type, adjustment layer, reversed",
}

# The words printed after a ⚠ / ✗ mark (at most 6 words for ⚠, 8 for ✗). The build refuses a ⚠ / ✗ leaf without one,
# and a reason on a leaf that is no longer ⚠ / ✗ (so a stale reason never sits next to a ✓).
REASONS = {
    ("action", "select_items"): "setSelection crashed Premiere 27.1 b72",
    ("op", "selection.set"): "off: setSelection crashed Premiere 27.1 b72",
    ("op", "selection.clear"): "off: setSelection crashed Premiere 27.1 b72",
    ("op", "selection.remove"): "off: setSelection crashed Premiere 27.1 b72",
    ("op", "export.batch_start"): "renders every job in AME's queue",
    ("op", "workspace.load"): "resets the user's unsaved layout",
    ("op", "export.sequence_area"): "release: off; hung Premiere's export preparation",
    ("op", "mediacache.purge"): "release: off; untested (deletes the cache)",
    ("op", "project.import_ae_comps"): "release: off; untested (needs an AE project)",
    ("op", "scene.detect_edits"): "release: off; does nothing on b72",
    ("op", "item.set_offline"): "takes the user's media offline",
    ("op", "project.save_as"): "Premiere moves onto the new file",
    ("op", "project.close"): "unsaved changes lost unless saved",
}


def purpose_of(doc: str) -> str:
    """The doc's first clause without parentheticals, at most MAX_PURPOSE_WORDS words."""
    text = re.sub(r"\s*\([^()]*\)", "", doc)
    text = re.split(r"(?<=[a-z0-9)])[.;:](?:\s|$)", text)[0]
    out = " ".join(text.split()[:MAX_PURPOSE_WORDS]).rstrip(",;:")
    return out[:1].lower() + out[1:] if out[:1].isupper() and not out[1:2].isupper() else out


def domain_of(spec: dict, kind: str, name: str) -> str:
    if kind == "action":
        for domain, names in ACTION_DOMAIN.items():
            if name in names:
                return domain
        raise AtlasError(f"action {name} has no domain in ACTION_DOMAIN")
    key = f"{kind}:{name}"
    for pattern, domain in LEAF_RULES:
        if re.match(pattern, key):
            return domain
    if spec["category"].get((kind, name)) in CATEGORY_DOMAIN:
        return CATEGORY_DOMAIN[spec["category"][(kind, name)]]
    raise AtlasError(f"{kind} {name} matches no rule in LEAF_RULES")


# ------------------------------------------------------------------------------------------------ prose

COMBINE = """\
- **One request, many ops.** Put every small write of one idea in one `apply_ops` list (up to 200): it commits as
  ONE transaction, Edit > Undo takes it all back, and one bad target commits nothing (`not_committed`, `ops[i]`).
- **Dry run, apply, read back.** `--dry-run` resolves every target and shows `before` / `after`; the real run reads
  every op back (`results[i].readBack`, `verified`). Trust `verified`, not the absence of an error.
- **Transaction ops vs direct ops.** Ops built on Premiere Actions are undoable. Direct ops (`op*` in the tree:
  playhead, track mute, Media Encoder, Source Monitor, sequence create / open / delete, MOGRT insert, project files,
  events.watch...) run after the transaction and come back under `notUndoable`: plan their way back yourself.
- **Objects go stale.** Each request finds clips, tracks and items afresh (track + time, path, guid); re-read after
  every write instead of carrying what you saw before it.
- **Branch, try, compare, keep.** `clone_sequence` (a restore point) or `sequence.subsequence`, edit the copy,
  `export_frames` / `export_otio` / `export_video` both, keep the better one, `sequence.delete` the other.
- **React instead of poll.** `events.watch` (1-30 s per request; loop it) reports what the editor did: track locks
  and mutes, sequence and project changes, encoder progress, workspace switches. Every other request waits while it
  listens (ops in the same request still run), so keep watches short; between them read with `query`, act with
  `apply_ops`, tell the editor with `marker.add` or `app.event_message`.
- **See before you claim.** `export_frame` / `export_frames` (contact sheet) show the picture, `export_audio` and
  `review_cuts` the sound, `export_otio` the structure, `lint_timeline` the mistakes. Look, then loop.
- **Pin the target.** `--expect-seq NAME` and `--expect-fingerprint FP` (from `get_sequence`) refuse to write over a
  timeline the editor changed in between.
- **Commands are compositions.** `cut_range`, `split_clip`, `replace_clip`, `apply_plan`, `apply_preset` are built
  from the same panel actions and reads: when no command fits, compose ops and reads the same way.
"""

# Each idea: (title, pitch, [names it uses: actions, ops or reads; each must be ✓ or ·], caveat or "").
IMAGINE = (
    ("The co-editor that watches",
     "It sits beside the editor: every lock, mute, marker and sequence switch arrives as an event, and the agent "
     "answers with the next move as a coloured, typed marker carrying its reasoning, never touching the cut itself.",
     ["events.watch", "tracks.state", "selection", "clips", "markers.details", "marker.add", "marker.set_color",
      "marker.set_comment", "app.event_message"],
     "events.watch listens 1-30 s per request and other requests wait meanwhile: short watches in a loop, "
     "reads and markers between them; the selection is read, never set."),
    ("Beat-stepped speed choreography",
     "Find the beats in the music bed, razor every shot on them, give each segment its own speed (2x into the drop, "
     "reverse on the breakdown, 1x on the hit) and punch Scale with hold keyframes; every segment is read back.",
     ["export_audio", "razor", "clip.set_speed", "clip.speed", "set_params", "keyframes.set_interpolation",
      "keyframes.interpolation", "export_frames"],
     "No time remapping over UXP: speed steps per segment, so a ramp is many short segments."),
    ("Lower-third factory",
     "One After Effects .mogrt and a spreadsheet of 100 names, titles and sizes: insert, fill and verify every super, "
     "then one contact sheet of all of them for a single glance of approval.",
     ["mogrt.installed_path", "mogrt.insert", "mogrt.text", "mogrt.set_text", "export_frames",
      "remove_project_items"],
     "Only After Effects-made templates expose their text (Premiere-made ones read empty); a template's font size "
     "may be locked (check `editable`); all caps and small caps are exclusive, set them in separate requests; an "
     "insert must land at or after the sequence end for now."),
    ("Looks that travel",
     "Lift a grade and motion stack off a hero shot into a .prfpset, replay it across a scene, slot extra effects at "
     "exact chain positions, and name each instance so the next pass can find and retune it.",
     ["effect.components", "preset.save", "list_effect_presets", "apply_preset", "effect.insert",
      "effect.set_instance_name", "param.set", "inspect_items"],
     "apply_preset skips and reports what UXP cannot write (hidden params)."),
    ("A version tree of the edit",
     "Every experiment is a branch: clone, change, render, compare frame by frame, keep the winner. Each branch "
     "carries its reasoning in a sequence property, so the project itself remembers why a version exists.",
     ["clone_sequence", "sequence.subsequence", "properties.set_value", "properties.value", "export.encode_item",
      "export_frames", "export_otio", "list_sequences", "sequence.delete"],
     "Media Encoder renders after the reply: wait for the output file."),
    ("Radio edit at scale, inside Premiere",
     "Premiere's own Speech-to-Text transcribes every interview, words become cut ranges, the cuts are judged by ear, "
     "and the result is linted before a human hears it.",
     ["transcript.languages", "transcribe_clip", "transcript.status", "export_transcript", "insert_clip",
      "cut_range", "extend_cut", "review_cuts", "lint_timeline"],
     "Caption tracks cannot be made over UXP: render captions as overlays and conform_captions them."),
    ("A project that sorts itself",
     "Dump 500 clips in; the agent reads each one's metadata and media facts, writes its own schema fields, builds "
     "smart bins over them, colour-labels by camera and fixes interpretation before anyone opens a bin.",
     ["import_media", "item.info", "item.metadata", "metadata.add_field", "item.set_metadata_field",
      "bin.create_smart", "bin.create", "item.move", "item.set_color_label", "item.set_interpretation"],
     ""),
    ("Proxy pipeline end to end",
     "Find heavy media, encode proxies through Media Encoder, attach them, and flip back to full resolution for the "
     "export: no Ingest dialog, no manual relinking.",
     ["list_project_items", "item.info", "export.encode_file", "item.attach_proxy", "item.detach_proxy",
      "items.matching_path"],
     "Media Encoder renders after the reply; attach a proxy only once its file exists."),
    ("One edit, every shape",
     "From the 16:9 master, clone a 9:16 and a 1:1, find the subject in exported frames, and reframe each clip with "
     "Motion scale and position keyframes so faces stay inside the vertical safe area.",
     ["clone_sequence", "sequence.set_frame_size", "export_frames", "set_scale", "set_params", "param.set",
      "export_video"],
     "Finding the subject is the agent's work on the frames; the bridge moves Motion."),
    ("Takes auditioned in the Source Monitor",
     "Before cutting anything in, the agent cues each candidate take in the Source Monitor at the exact frame and "
     "plays it, so the editor judges it in Premiere's own viewer; the chosen one goes in with one command.",
     ["source.open", "source.set_position", "source.play", "source.close", "insert_clip"],
     ""),
    ("Scene grades on adjustment layers",
     "One adjustment layer per scene with Lumetri inserted on it, the look keyframed across the scene boundary, and "
     "a colour matte for the fade into the end card.",
     ["item.new_adjustment_layer", "item.new_color_matte", "insert_clip", "effect.insert", "set_params",
      "keyframes.set_interpolation", "export_frames"],
     ""),
    ("Hand-off robot",
     "One pass packs the cut for the colourist and the mixer (AAF with media, FCP XML, OTIO, every marker as a note "
     "sheet) and later brings their returned sequences back into the project.",
     ["export_aaf", "export_xml", "export_otio", "markers.details", "project.import_sequences"],
     "Premiere may hold a modal AAF export log until someone clicks OK."),
    ("Provenance and notes audit before publishing",
     "Every source checked for Content Credentials, every marker typed and coloured as a review note with a "
     "duration, and the unresolved notes listed before the export starts.",
     ["item.c2pa", "item.metadata", "list_project_items", "markers.details", "marker.set_type",
      "marker.set_duration", "marker.set_color"],
     ""),
    ("A timeline that heals itself",
     "Lint finds slivers, drifted edges, gaps and A/V mismatches; the agent fixes what is mechanical, disables what "
     "is doubtful, and leaves a marker on everything a human must decide.",
     ["lint_timeline", "snap_edges", "clips.flags", "clip.set_disabled", "remove_items", "marker.add",
      "review_cuts"],
     ""),
    ("Progress you can see inside Premiere",
     "Long batch jobs narrate themselves in Premiere's Events panel (started, 40 of 120 done, a warning) while the "
     "editor keeps working; encoder events tell the agent when a render is done.",
     ["app.event_message", "events.watch", "export_video", "export.encode_item"],
     "Nothing reads the Events panel back over UXP; while events.watch listens, other requests wait."),
    ("Same cut, every deliverable",
     "Clone a sequence per platform, set its settings, work area and starting timecode, and queue every master in "
     "Media Encoder with embedded XMP, all from one plan.",
     ["clone_sequence", "sequence.set_settings", "sequence.set_zero_point", "workarea.set", "export.set_xmp",
      "export.encode_item", "export.extension", "list_presets"],
     ""),
    ("A room-tone and level doctor",
     "Render the mix, listen to every dialogue cut for room-tone jumps, clicks and clipped words, add DeNoise where "
     "the floor jumps, even out levels clip by clip, then render again and prove the report came back clean.",
     ["export_audio", "review_cuts", "add_audio_effect", "set_volume", "effect.components", "remove_effect",
      "extend_cut"],
     "No track volume or audio transitions over UXP: levels live on clips, fades are Level keyframes."),
    ("B-roll that follows the words",
     "Read the transcript, find the nouns worth showing, pull matching shots by metadata and media path, lay them "
     "over the speaker with an edit plan, fill the frame, and leave a sourced marker on every placement.",
     ["export_transcript", "bins", "item.metadata", "items.matching_path", "apply_plan", "set_scale",
      "replace_clip", "add_marker", "export_frames"],
     ""),
)

LIMITS = """\
- No UXP call for: adding or deleting tracks, track volume / pan, time remapping, link / unlink, audio transitions,
  undo / redo (use restore points and inverse transactions), hidden params.
- Caption tracks: UXP cannot create one or change its text. Place an .srt by hand once (Premiere offers a caption
  track); after that the bridge reads its items and locks, targets, mutes or renames it.
- `Sequence#setSelection` crashed Premiere 27.1 b72: the selection ops are off and `select_items` is risky.
  `TextSegments.importFromJSON` crashed it too: attach transcripts with `import_transcript`.
- Scene Edit Detection returns true and changes nothing on b72. `exportSequenceWithArea` hung export preparation:
  render with `export_video` or `export.encode_item`.
- Premiere-made MOGRTs (Basic Title) expose no source text over UXP; After Effects-made ones do.
- `export.batch_start` renders whatever waits in Media Encoder's queue, the user's own jobs included.
- On b72 a subclip's track item reads in / out relative to the subclip, and its source start cannot be read.
"""


# ------------------------------------------------------------------------------------------------ render

def gather(root: Path) -> dict:
    spec = load_spec(root)
    cases, legacy = load_cases(root)
    links = leaf_cases(spec, cases, legacy)
    evidence = read_json(root, EVIDENCE)
    mk = marks(spec, cases, links, evidence, read_json(root, EXCLUDED), load_legacy_map(root))
    return {"spec": spec, "marks": mk, "evidence": evidence}


def leaf_purpose(spec: dict, kind: str, name: str) -> str:
    if (kind, name) in PURPOSE:
        return PURPOSE[(kind, name)]
    if kind == "action":
        return purpose_of(spec["commands"][name]["doc"])
    return purpose_of((spec["ops"] if kind == "op" else spec["reads"])[name]["doc"])


def name_index(spec: dict) -> dict:
    """bare name -> (kind, name); a name two kinds shared would be ambiguous in the Imagine section."""
    out = {}
    for kind, name in leaves(spec):
        if name in out:
            raise AtlasError(f"{name} is both {out[name][0]} and {kind}")
        out[name] = (kind, name)
    return out


def check_tables(spec: dict, mk: dict) -> None:
    problems = []
    for (kind, name), mark in mk.items():
        if len(leaf_purpose(spec, kind, name).split()) > MAX_PURPOSE_WORDS:
            problems.append(f"{kind} {name}: purpose longer than {MAX_PURPOSE_WORDS} words")
        reason = REASONS.get((kind, name))
        if mark in (RISKY, OFF) and not reason:
            problems.append(f"{kind} {name} is {mark}: add its reason to REASONS")
        if mark not in (RISKY, OFF) and reason:
            problems.append(f"{kind} {name} is {mark} now: drop its reason from REASONS")
        if reason and len(reason.split()) > (6 if mark == RISKY else 8):
            problems.append(f"{kind} {name}: reason too long")
        if not (kind == "action" and name in ROOT_ACTIONS):
            try:
                domain_of(spec, kind, name)
            except AtlasError as e:
                problems.append(str(e))
    for key in list(PURPOSE) + list(REASONS) + list(HAND_CASES) + list(HAND_VERIFIED):
        if key not in mk and not (key[0] == "action" and key[1] in spec["actions"]):
            problems.append(f"{key[0]} {key[1]}: in a hand table but not in the spec")
    names = name_index(spec)
    for title, _pitch, used, _caveat in IMAGINE:
        for n in used:
            if n not in names:
                problems.append(f"Imagine '{title}': {n} is not an action, op or read")
            elif mk[names[n]] not in (OK, OPEN):
                problems.append(f"Imagine '{title}': {n} is {mk[names[n]]} (only {OK} or {OPEN} may be used)")
    if problems:
        raise AtlasError("\n  ".join(["the hand-made tables do not fit the spec:"] + problems))


def tree_lines(spec: dict, mk: dict) -> list:
    width = max(len(n) for _, n in leaves(spec))

    def leaf(prefix, kind, name):
        reason = REASONS.get((kind, name))
        text = leaf_purpose(spec, kind, name) + (f"  [{reason}]" if reason else "")
        tag = kind + ("*" if kind == "op" and spec["ops"][name].get("direct") else "")
        return f"{prefix}{mk[(kind, name)]} {tag:<6} {name:<{width}}  {text}".rstrip()

    lines = ["ppro-agent-bridge"]
    for name in ROOT_ACTIONS:
        lines.append(leaf("┣━━━ ", "action", name))
    by_domain = {d: [] for d in DOMAINS}
    for kind, name in leaves(spec):
        if not (kind == "action" and name in ROOT_ACTIONS):
            by_domain[domain_of(spec, kind, name)].append((kind, name))
    for i, domain in enumerate(DOMAINS):
        last = i == len(DOMAINS) - 1
        items = by_domain[domain]
        lines.append(("┗━ " if last else "┣━ ") + f"{domain} ({len(items)})")
        pad = "   " if last else "┃  "
        for j, (kind, name) in enumerate(items):
            lines.append(leaf(pad + ("┗ " if j == len(items) - 1 else "┣ "), kind, name))
    return lines


def render(root: Path = REPO) -> str:
    data = gather(root)
    spec, mk, ev = data["spec"], data["marks"], data["evidence"]
    check_tables(spec, mk)
    cov = ev["coverage"]
    n_cmd, n_ops, n_reads = len(spec["commands"]), len(spec["ops"]), len(spec["reads"])
    tally = {m: sum(1 for v in mk.values() if v == m) for m in (OK, RISKY, OFF, OPEN)}
    description = (f"Map of everything the Video Agent Bridge can do in Premiere ({n_cmd} CLI actions, {n_ops} apply_ops "
                   f"ops, {n_reads} query reads, each marked with its live evidence) and ideas for combining them "
                   "into things nobody has built in Premiere. Load it when planning anything ambitious in Premiere, "
                   "when asked what the bridge can do, when designing a new automated edit, workflow or effect, and "
                   "before saying something is impossible in Premiere.")
    out = ["---", "name: ppro-atlas", f"description: {description}", "---", "",
           "# Premiere Pro bridge atlas", "",
           "Generated by `scripts/build_atlas.py` from `ppro_bridge/actions.json` and the live evidence "
           "(`tests/live/atlas_evidence.json`): change the script, not this file.",
           f"The bridge drives a live Premiere Pro over UXP: **{n_cmd} CLI actions**, **{n_ops} `apply_ops` ops**, "
           f"**{n_reads} `query` reads**. On {ev['host']}, {cov['verified']} of the {cov['rows']} UXP methods in "
           f"the coverage table are verified live, {cov['excluded']} excluded on purpose, {cov['broken']} broken, "
           f"{cov['unclassified']} not yet classified.",
           "", "Everything composes from three primitives:", "",
           "- **CLI actions**: `python ppro.py <action> ...` from `cli/` (or `python -m ppro_bridge <action>`), one "
           "JSON reply each.",
           "- **`apply_ops --json ops.json`**: many ops in ONE transaction = one Edit > Undo step; `--dry-run` first; "
           "every op is read back and the reply says `verified`.",
           "- **`query --what <read>`**: named reads (`--params '{...}'` carries a read's own options).", "",
           "Preconditions and safety are in the ppro-bridge skill (`SKILL.md`): `ping` first, never print the pairing "
           "token, write only where the user asked, dry run first; read a command's `manual/` file before its first "
           "use.", "",
           "## The tree", "",
           f"{OK} live on build 72: its case passed, or every UXP call / panel action it makes did ({tally[OK]}); "
           f"{RISKY} risky or opt-in ({tally[RISKY]}); {OFF} off, excluded or failing ({tally[OFF]}); {OPEN} not "
           f"yet live ({tally[OPEN]}). `action` = CLI command, `op` = an `apply_ops` op (`op*`: a direct call, not "
           "an undo step), `read` = a `query --what` read.", "",
           "```"]
    out += tree_lines(spec, mk)
    out += ["```", "", "## How pieces combine", "", COMBINE.rstrip("\n"), "",
            "## Imagine", "",
            f"Each idea is buildable today from {OK} and {OPEN} leaves, and none exists in Premiere as a feature. "
            "Build one, then invent the next: the tree is the palette, these are only the first sketches.", ""]
    for i, (title, pitch, used, caveat) in enumerate(IMAGINE, 1):
        out += textwrap.wrap(f"**{i}. {title}.** {pitch}", WRAP)
        out += textwrap.wrap("uses: " + ", ".join(f"`{n}`" for n in used), WRAP, break_on_hyphens=False)
        if caveat:
            out += textwrap.wrap(f"caveat: {caveat}", WRAP)
        out.append("")
    out += ["## Limits worth knowing", "", LIMITS.rstrip("\n"), ""]
    return "\n".join(out)


def wanted(root: Path = REPO) -> dict:
    text = render(root)
    return {MASTER: text, **{rel: text for rel in COPIES}}


def drift(root: Path, want: dict) -> list:
    return [rel for rel, text in want.items()
            if not (root / rel).is_file() or (root / rel).read_bytes() != text.encode("utf-8")]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="build_atlas", description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 when a file is out of date")
    parser.add_argument("--refresh-evidence", action="store_true",
                        help=f"rewrite {EVIDENCE} from --coverage and --runs first")
    parser.add_argument("--coverage", default=str(REPO.parent / "uxp_api_coverage.csv"))
    parser.add_argument("--runs", default=str(REPO.parent / "live-runs"))
    args = parser.parse_args(argv)
    if args.check and args.refresh_evidence:
        parser.error("--check and --refresh-evidence do not go together")
    try:
        if args.refresh_evidence:
            text = evidence_text(refresh_evidence(REPO, Path(args.coverage), Path(args.runs)))
            path = REPO / EVIDENCE
            if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
                path.write_bytes(text.encode("utf-8"))
                print(f"wrote  {EVIDENCE}")
        want = wanted(REPO)
    except (AtlasError, OSError, ValueError, KeyError) as e:
        print(f"build_atlas: {e}")
        return 1
    stale = drift(REPO, want)
    lines = want[MASTER].count("\n")
    if args.check:
        for rel in stale:
            print(f"DRIFT  {rel}")
        if stale:
            print(f"{len(stale)} file(s) out of date: run python scripts/build_atlas.py")
            return 1
        print(f"in sync: {MASTER} ({lines} lines) and its {len(COPIES)} copies")
        return 0
    for rel in stale:
        path = REPO / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(want[rel].encode("utf-8"))
        print(f"wrote  {rel}")
    print((f"{len(stale)} file(s) written" if stale else "already in sync") + f" ({MASTER}: {lines} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
