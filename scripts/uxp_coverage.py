"""UXP API coverage table for the 0.8 goal ("cover every callable member of require('premierepro')").

Reads a probe_api dump (the API of one Premiere build), the panel source and actions.json, and writes one row per
callable method: what kind it is, whether the panel calls it, whether api_smoke has a case for it, and what live
evidence actions.json records. The `status` and `note` columns are kept from an earlier table when it is regenerated,
so they can be filled in by hand or by a phase's own script:

    status: verified | exposed | excluded | broken        (empty = not classified yet; the 0.8 gate is: none empty,
                                                           none "exposed")
    python scripts/uxp_coverage.py --probe ../live-runs/probe_20261209/probe_api_27.1-b72.json --out ../uxp_api_coverage.csv         [--live <uxp_live.json> ...] [--excluded tests/live/excluded.json]

--excluded: a JSON object {"Class#method": "reason"} (tests/live/excluded.json): those rows get status "excluded" and the
reason as their note, after --live, unless a live case verified them (a pass still wins, also over an earlier excluded).

Matching is by method name, so a name that several classes share (getName, getValue ...) counts as called for all of
them: the `sharedBy` column says how many classes have it. "probe" means the source only names the method (a typeof
check), without calling it.
"""
import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GENERIC = {"addEventListener", "dispatchEvent", "removeEventListener", "castOrThrow", "queryCast", "cast", "constructor",
           "equals", "stopPropagation", "stopImmediatePropagation", "preventDefault"}
# value objects and option bags: their setters ride along with the write that consumes them
VALUE_CLASSES = {"FootageInterpretation", "AAFExportOptions", "AddTransitionOptions", "OpenProjectOptions",
                 "CloseProjectOptions", "SequenceSettings", "TickTime", "PointF", "RectF", "Color", "FrameRate", "Guid",
                 "TimeDisplay", "MogrtText", "MogrtComment", "PointKeyframe", "Keyframe", "ClipSpeedOptions"}
# these change Premiere itself, not the project
SETTINGS_CLASSES = {"AppPreference", "ScratchDiskSettings", "IngestSettings", "ProjectSettings", "MediaManager",
                    "WorkspacesManager", "PluginSupport"}
READ = re.compile(r"^(get|is|can|has|find|query|distanceTo|alignTo|timecodeToTime|timeToTimecode|multiply|divide|subtract|"
                  r"add$|createWith|fromString)")


def kind_of(cls, name):
    if re.match(r"^(subscribe|unsubscribe|addGlobal|removeGlobal)", name):
        return "event"
    if READ.match(name):
        return "read"
    if cls in SETTINGS_CLASSES:
        return "settings-write"
    if cls in VALUE_CLASSES:
        return "value-setter"
    return "write"


def methods_of(entry):
    out = set()
    # classes list static / proto; helper objects (Transcript, EventManager, SourceMonitor, ProjectActions ...) list
    # members: count them too, or their methods never get a row
    for key in ("static", "proto", "members"):
        for m in entry.get(key, []) if isinstance(entry, dict) else []:
            m = str(m)
            if re.search(r"\(\d*\)$", m):
                name = re.sub(r"\(.*$", "", m)
                if name not in GENERIC:
                    out.add(name)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--probe", required=True, help="probe_api --output dump")
    ap.add_argument("--out", required=True, help="CSV to write (status / note columns are kept if it exists)")
    ap.add_argument("--live", action="append", default=[],
                    help="a tests/live/uxp_live.py report (uxp_live.json; repeatable, oldest first): a passing case marks "
                         "the methods it covers verified, a failing one broken, with the build; only rows whose status is "
                         "empty or was set by an earlier --live are changed")
    ap.add_argument("--smoke", action="append", default=[],
                    help="an api_smoke report.json (repeatable, oldest first): fills the smoke column from its PASS / FAIL "
                         "steps that name Class#method or Class.method; a later build overrides an earlier one")
    ap.add_argument("--excluded", default=None,
                    help='a JSON object {"Class#method": "reason"} (tests/live/excluded.json): those rows become status '
                         '"excluded" with the reason as note, unless a live case verified them')
    a = ap.parse_args()

    dump = json.loads(Path(a.probe).read_text(encoding="utf-8"))
    dump = dump.get("data", dump)
    host = dump.get("host", {})
    classes = dump["premierepro"]

    lib = ROOT / "plugin" / "lib"
    src = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in sorted(lib.glob("*.js"))
                    if p.name not in ("probe.js", "smoke.js"))
    smoke = (lib / "smoke.js").read_text(encoding="utf-8", errors="ignore") if (lib / "smoke.js").is_file() else ""
    spec = json.loads((ROOT / "ppro_bridge" / "actions.json").read_text(encoding="utf-8"))
    evidence = re.findall(r'"evidence": "([^"]+)"', json.dumps(spec, ensure_ascii=False))

    smoke_of = {}  # (class, method) -> "pass b41" / "FAIL b41"
    for path in a.smoke:
        rep = json.loads(Path(path).read_text(encoding="utf-8"))
        rep = rep.get("data", rep)
        ping = rep.get("ping") or {}
        info = ping.get("hostInfo") or ping.get("host") or (ping.get("data") or {}).get("hostInfo") or {}
        build = info.get("buildNumber") if isinstance(info, dict) else None
        tag = f"b{build}" if build else Path(path).parent.name
        for step in rep.get("results", []):
            if step.get("status") not in ("PASS", "FAIL"):
                continue
            for c, m in re.findall(r"\b([A-Z][A-Za-z]+)[#.]([a-z][A-Za-z]+)\b", step.get("name", "")):
                smoke_of[(c, m)] = ("pass " if step["status"] == "PASS" else "FAIL ") + tag

    live_of = {}  # (class, method) -> ("verified" | "broken", note)
    for path in a.live:
        rep = json.loads(Path(path).read_text(encoding="utf-8"))
        build = (rep.get("host") or {}).get("build")
        if rep.get("runner") != "uxp_live" or (rep.get("ping") or {}).get("modules") == "fake":
            print(f"skipped {path}: not a uxp_live run on a real Premiere")
            continue
        for c in rep.get("cases", []):
            if c.get("status") not in ("pass", "fail"):
                continue
            for cm in c.get("covers", []):
                cls, _, m = cm.partition("#")
                st = "verified" if c["status"] == "pass" else "broken"
                # a pass in any case wins: a failing case also lists the methods it only passes through (a copy it
                # makes, a read it uses), so its failure is not evidence against each of them; broken = no case passed
                if live_of.get((cls, m), ("",))[0] == "verified" and st == "broken":
                    continue
                live_of[(cls, m)] = (st, f"live b{build} {str(rep.get('date', ''))[:10]}: {c['name']}")

    excluded = {}
    if a.excluded:
        raw = json.loads(Path(a.excluded).read_text(encoding="utf-8"))
        excluded = {k: str(v) for k, v in raw.items() if not k.startswith("_")}
        bad = [k for k in excluded if not re.match(r"^[A-Z][A-Za-z0-9]*#[a-zA-Z][A-Za-z0-9]*$", k)]
        if bad:
            ap.error(f"--excluded: keys must be Class#method: {bad}")

    kept = {}
    out_path = Path(a.out)
    if out_path.is_file():
        with out_path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                kept[(r.get("class"), r.get("method"))] = (r.get("status", ""), r.get("note", ""))

    owners = Counter()
    per_class = {c: methods_of(v) for c, v in classes.items()}
    for ms in per_class.values():
        owners.update(ms)

    rows, tally = [], Counter()
    for cls in sorted(per_class):
        for m in sorted(per_class[cls]):
            called = bool(re.search(r"\." + re.escape(m) + r"\s*\(", src))
            named = bool(re.search(r"[\"'`]" + re.escape(m) + r"[\"'`]", src))
            use = "called" if called else ("probe" if named else "no")
            has_case = bool(re.search(re.escape(cls) + r"#" + re.escape(m) + r"\b", smoke))
            ev = next((e for e in evidence if re.search(re.escape(cls) + r"#" + re.escape(m) + r"\b", e)), "")
            ev_short = ""
            if ev:
                b = re.search(r"\bb(\d+)\b", ev)
                ev_short = ("pass" if ": pass" in ev else "noted") + (f" b{b.group(1)}" if b else "")
            k = kind_of(cls, m)
            status, note = kept.get((cls, m), ("", ""))
            # an earlier --excluded row is set again below, so a later live pass can still turn it verified
            if (cls, m) in live_of and (not status or note.startswith("live ") or status == "excluded"):
                status, note = live_of[(cls, m)]
            if f"{cls}#{m}" in excluded and status != "verified":
                status, note = "excluded", excluded[f"{cls}#{m}"]
            rows.append({"class": cls, "method": m, "kind": k, "panel": use, "sharedBy": owners[m],
                         "smokeCase": "yes" if has_case else "", "evidence": ev_short,
                         "smoke": smoke_of.get((cls, m), ""), "status": status, "note": note})
            tally[(k, use)] += 1
            tally[("all", use)] += 1
            if status:
                tally[("status", status)] += 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    total = len(rows)
    print(f"Premiere {host.get('version')} build {host.get('buildNumber')}: {len(per_class)} classes, {total} callable methods")
    print(f"  called by the panel {tally[('all', 'called')]} | only probed {tally[('all', 'probe')]} | not used {tally[('all', 'no')]}")
    for k in ("read", "write", "value-setter", "settings-write", "event"):
        n = sum(v for (kk, _), v in tally.items() if kk == k)
        print(f"  {k:15} {n:4}  called {tally[(k, 'called')]:3}  probe {tally[(k, 'probe')]:3}  not used {tally[(k, 'no')]:3}")
    print(f"  with an api_smoke case {sum(1 for r in rows if r['smokeCase'])} | with live evidence in actions.json "
          f"{sum(1 for r in rows if r['evidence'].startswith('pass'))}")
    live = [r for r in rows if r["smoke"].startswith("pass") or r["evidence"].startswith("pass")]
    print(f"  live pass in a smoke report or actions.json: {len(live)} (of them called by the panel "
          f"{sum(1 for r in live if r['panel'] == 'called')}) | latest smoke FAIL: "
          f"{[r['class'] + '.' + r['method'] for r in rows if r['smoke'].startswith('FAIL')]}")
    unknown = sorted(k for k in excluded if tuple(k.split("#")) not in {(r["class"], r["method"]) for r in rows})
    if unknown:
        print(f"  --excluded names methods this build does not have: {unknown}")
    done = {s: tally[("status", s)] for s in ("verified", "exposed", "excluded", "broken")}
    print(f"  classified: {done} | unclassified {total - sum(done.values())}")
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
