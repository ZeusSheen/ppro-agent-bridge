"""Rehearsal of tests/live/uxp_live.py (the 0.8 live evidence runner) against a broker and the fake panel on a free
port (never 8017), and of scripts/uxp_coverage.py refusing to take a fake run as evidence."""

import contextlib
import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import REPO, Bridge, env  # noqa: E402  (also points PPRO_BRIDGE_URL at a dead port)

RUNNER = REPO / "tests" / "live" / "uxp_live.py"
COVERAGE = REPO / "scripts" / "uxp_coverage.py"


class UxpLiveAgainstFake(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.bridges = []

    def tearDown(self):
        for b in self.bridges:
            b.stop()
        self._tmp.cleanup()

    def bridge(self, project="PAB_TEST_fake", broker_env=None):
        b = Bridge(panel_env={"PPRO_FAKE_PROJECT_NAME": project}, broker_env=broker_env)
        self.bridges.append(b)
        self.assertNotIn(":8017", b.url)
        return b

    def run_live(self, bridge, *args):
        out = self.root / f"out_{len(list(self.root.glob('out_*')))}"
        proc = subprocess.run([sys.executable, str(RUNNER), "--url", bridge.url, "--out", str(out), *args],
                              env=env(PPRO_BRIDGE_URL=bridge.url), capture_output=True, text=True,
                              encoding="utf-8", timeout=120)
        path = out / "uxp_live.json"
        return proc, (json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None), path

    def test_list_names_every_case_and_what_it_covers(self):
        proc = subprocess.run([sys.executable, str(RUNNER), "--list"], capture_output=True, text=True,
                              encoding="utf-8", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("covers VideoTrack#createSetNameAction", proc.stdout)
        self.assertIn("razor (one video track)", proc.stdout)
        self.assertIn("covers SequenceEditor#createRazorTrackAction", proc.stdout)
        self.assertIn("razor all video tracks", proc.stdout)
        self.assertIn("covers SequenceEditor#createRazorAllTracksAction", proc.stdout)

    def test_write_case_passes_and_puts_the_track_name_back(self):
        b = self.bridge()
        proc, report, _ = self.run_live(b, "--write")
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        case = next(c for c in report["cases"] if c["name"] == "track.rename (video)")
        self.assertEqual(case["status"], "pass", proc.stdout)
        self.assertIn("VideoTrack#createSetNameAction", case["covers"])
        statuses = {r["name"]: r["status"] for r in report["results"]}
        self.assertEqual(statuses.get("track.rename: restored"), "PASS", proc.stdout)
        self.assertEqual(report["runner"], "uxp_live")

    def test_razor_cases_without_media_are_skipped(self):
        b = self.bridge()
        proc, report, _ = self.run_live(b, "--write", "--case", "razor (one video track)")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual([c["status"] for c in report["cases"]], ["skipped"], proc.stdout)
        self.assertIn("needs --media", proc.stdout)

    def test_razor_cases_cut_the_test_clip_and_put_everything_back(self):
        media = self.root / "media"
        media.mkdir()
        (media / "broll_audio.mp4").write_bytes(b"not decoded by the fake panel")
        b = self.bridge()
        proc, report, _ = self.run_live(b, "--write", "--media", str(media), "--case", "razor (one video track)",
                                        "--case", "razor all video tracks")
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual({c["name"]: c["status"] for c in report["cases"]},
                         {"razor (one video track)": "pass", "razor all video tracks": "pass"}, proc.stdout)
        statuses = {}
        for r in report["results"]:
            statuses.setdefault(r["name"], []).append(r["status"])
        for name in ("razor: dry run changes nothing", "razor: verified by the panel", "razor: V4 read back as two pieces",
                     "razor: user clips untouched", "razor: linked audio leg left whole",
                     "razor all: verified by the panel", "razor all: V3 read back as two pieces",
                     "razor all: V4 read back as two pieces"):
            self.assertEqual(statuses.get(name), ["PASS"], f"{name}: {proc.stdout}")
        self.assertEqual(statuses.get("cleanup: remove placed clips"), ["PASS", "PASS"], proc.stdout)
        self.assertEqual(statuses.get("cleanup: remove test bins"), ["PASS", "PASS"], proc.stdout)
        self.assertEqual(statuses.get("after: timeline restored"), ["PASS", "PASS"], proc.stdout)
        self.assertEqual(statuses.get("after: project items"), ["PASS", "PASS"], proc.stdout)
        self.assertFalse(any(report["leftBehind"].values()), report["leftBehind"])

    def test_risky_cases_run_only_named_and_with_risky(self):
        media = self.root / "media"
        media.mkdir()
        (media / "broll_audio.mp4").write_bytes(b"not decoded by the fake panel")
        # every case with media runs first, well over the broker's 300 writes a minute: no limit on this broker
        b = self.bridge(broker_env={"PPRO_WRITE_LIMIT": 0})
        proc, report, _ = self.run_live(b, "--write", "--media", str(media))
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertNotIn("selection set / remove / clear", [c["name"] for c in report["cases"]], proc.stdout)
        self.assertNotIn("dev_flags", proc.stdout)
        name = "selection set / remove / clear"
        proc, report, _ = self.run_live(b, "--write", "--media", str(media), "--case", name)
        self.assertEqual(report["cases"], [], proc.stdout)  # not run (as a write case without --write)
        self.assertEqual([(r["name"], r["status"]) for r in report["results"] if r["name"] == name], [(name, "SKIP")])
        self.assertIn("--risky", proc.stdout)
        proc, report, _ = self.run_live(b, "--write", "--risky", "--media", str(media), "--case", name)
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual([c["status"] for c in report["cases"]], ["pass"], proc.stdout)
        statuses = [(r["name"], r["status"]) for r in report["results"]]
        self.assertEqual([s for n, s in statuses if n.startswith("risky: dev flag")], ["PASS", "PASS"], proc.stdout)
        self.assertEqual(statuses[-1][0] if statuses[-1][0].startswith("risky") else
                         next(n for n, _ in reversed(statuses) if n.startswith("risky")), "risky: dev flag riskySelection off")
        self.assertFalse(any(report["leftBehind"].values()), report["leftBehind"])

    def test_without_write_the_write_cases_are_skipped(self):
        b = self.bridge()
        proc, report, _ = self.run_live(b)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(all(c["status"] == "skipped" for c in report["cases"] if c["write"]), proc.stdout)

    def test_refuses_a_project_that_is_not_a_test_project(self):
        b = self.bridge(project="Client job")
        proc, report, _ = self.run_live(b, "--write")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_unknown_case_is_refused(self):
        b = self.bridge()
        proc, _, _ = self.run_live(b, "--case", "no such case")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_caption_clone_case_works_on_a_copy_and_leaves_nothing(self):
        """captions: track ops on a clone (fix-live-4). The fake's sequence has a caption track already, so its copy
        needs no .srt; C1 is read, written in one request and read back; the copy goes."""
        media = self.root / "media"
        (media / "captions").mkdir(parents=True)
        cues = [f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\nLine {i}\n" for i in (1, 2)]
        (media / "captions" / "captions_test.srt").write_text("\n".join(cues), encoding="utf-8")
        b = self.bridge()
        proc, report, _ = self.run_live(b, "--write", "--media", str(media), "--case", "captions: track ops on a clone")
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        got = {c["name"]: (c["status"], c.get("partOf")) for c in report["cases"]}
        self.assertEqual(got, {
            "captions: track ops on a clone": ("pass", None),
            "captions: track ops on a clone [captions clone: C1 reads]": ("pass", "captions: track ops on a clone"),
            "captions: track ops on a clone [captions clone: C1 items]": ("pass", "captions: track ops on a clone"),
            "captions: track ops on a clone [captions clone: C1 ops]": ("pass", "captions: track ops on a clone")})
        st = {r["name"]: r["status"] for r in report["results"]}
        self.assertEqual(st["captions clone: no copy left"], "PASS", proc.stdout)
        self.assertEqual(st["captions clone: project items as before"], "PASS", proc.stdout)
        self.assertFalse(any(report["leftBehind"].values()), report["leftBehind"])

    def test_step_covers_credit_methods_from_their_own_steps_only(self):
        """A failing setup step fails the case but leaves the methods only a later step calls uncredited (skipped);
        the part entries carry partOf and are judged by their own steps (fix-live-4: the AAF and MOGRT cases)."""
        if str(RUNNER.parent) not in sys.path:
            sys.path.insert(0, str(RUNNER.parent))
        import uxp_live
        run = object.__new__(uxp_live.LiveRun)
        run.args = SimpleNamespace(risky=False, write=False)
        run.results, run.report = [], {"cases": []}

        def failing_setup(r):
            r.record("FAIL", "x: in / out 1-3 s", "VERIFY_FAILED")
            r.record("SKIP", "x: AAF", "not run")

        def passing(r):
            r.record("PASS", "x: in / out 1-3 s")
            r.record("PASS", "x: AAF: the file")
            r.record("FAIL", "x: AAF: an option")

        parts = {"x: in / out": ["Sequence#createSetInPointAction"], "x: AAF": ["AAFExportOptions#setEmbedAudio"]}
        with contextlib.redirect_stdout(io.StringIO()):
            for fn in (failing_setup, passing):
                run.run_case("x", {"fn": fn, "covers": [], "write": False, "risky": False, "step_covers": parts})
        got = [(c["name"], c["status"], c.get("partOf"), c["covers"]) for c in run.report["cases"]]
        self.assertEqual(got, [
            ("x", "fail", None, []),
            ("x [x: in / out]", "fail", "x", ["Sequence#createSetInPointAction"]),
            ("x [x: AAF]", "skipped", "x", ["AAFExportOptions#setEmbedAudio"]),
            ("x", "fail", None, []),
            ("x [x: in / out]", "pass", "x", ["Sequence#createSetInPointAction"]),
            ("x [x: AAF]", "fail", "x", ["AAFExportOptions#setEmbedAudio"])])
        self.assertEqual(run.report["cases"][2]["steps"], ["x: AAF"])

    def test_coverage_script_does_not_count_a_fake_run_as_evidence(self):
        b = self.bridge()
        proc, report, path = self.run_live(b, "--write")
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        probe = {"host": {"version": "27.1.0", "buildNumber": "0"},
                 "premierepro": {"VideoTrack": {"proto": ["createSetNameAction(0)"]}}}
        probe_path = self.root / "probe.json"
        probe_path.write_text(json.dumps(probe), encoding="utf-8")
        out = self.root / "coverage.csv"
        cov = subprocess.run([sys.executable, str(COVERAGE), "--probe", str(probe_path), "--out", str(out),
                              "--live", str(path)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cov.returncode, 0, cov.stdout + cov.stderr)
        self.assertIn("not a uxp_live run on a real Premiere", cov.stdout)
        with out.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]["status"], "")

    def test_coverage_script_takes_a_real_run_as_evidence(self):
        report = {"runner": "uxp_live", "ping": {"modules": "commonjs"}, "host": {"build": "72"}, "date": "2026-12-09",
                  "cases": [{"name": "track.rename (video)", "status": "pass",
                             "covers": ["VideoTrack#createSetNameAction"]}]}
        live = self.root / "uxp_live.json"
        live.write_text(json.dumps(report), encoding="utf-8")
        probe = {"host": {"version": "27.1.0", "buildNumber": "72"},
                 "premierepro": {"VideoTrack": {"proto": ["createSetNameAction(0)", "getIndex(0)"]}}}
        probe_path = self.root / "probe.json"
        probe_path.write_text(json.dumps(probe), encoding="utf-8")
        out = self.root / "coverage.csv"
        cov = subprocess.run([sys.executable, str(COVERAGE), "--probe", str(probe_path), "--out", str(out),
                              "--live", str(live)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cov.returncode, 0, cov.stdout + cov.stderr)
        with out.open(encoding="utf-8-sig", newline="") as f:
            rows = {r["method"]: r for r in csv.DictReader(f)}
        self.assertEqual(rows["createSetNameAction"]["status"], "verified")
        self.assertTrue(rows["createSetNameAction"]["note"].startswith("live b72"))
        self.assertEqual(rows["getIndex"]["status"], "")

    def test_coverage_script_marks_the_excluded_rows_and_a_live_pass_still_wins(self):
        probe = {"host": {"version": "27.1.0", "buildNumber": "72"},
                 "premierepro": {"VideoTrack": {"proto": ["createSetNameAction(0)", "subscribeToEvent(0)", "getIndex(0)"]}}}
        probe_path = self.root / "probe.json"
        probe_path.write_text(json.dumps(probe), encoding="utf-8")
        excluded = self.root / "excluded.json"
        excluded.write_text(json.dumps({"_note": "x", "VideoTrack#subscribeToEvent": "argument unknown",
                                        "VideoTrack#createSetNameAction": "left out"}), encoding="utf-8")
        out = self.root / "coverage.csv"

        def run(*extra):
            cov = subprocess.run([sys.executable, str(COVERAGE), "--probe", str(probe_path), "--out", str(out),
                                  "--excluded", str(excluded), *extra], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
            self.assertEqual(cov.returncode, 0, cov.stdout + cov.stderr)
            with out.open(encoding="utf-8-sig", newline="") as f:
                return {r["method"]: r for r in csv.DictReader(f)}

        rows = run()
        self.assertEqual((rows["subscribeToEvent"]["status"], rows["subscribeToEvent"]["note"]),
                         ("excluded", "argument unknown"))
        self.assertEqual(rows["createSetNameAction"]["status"], "excluded")
        self.assertEqual(rows["getIndex"]["status"], "")
        live = self.root / "uxp_live.json"
        live.write_text(json.dumps({"runner": "uxp_live", "ping": {"modules": "commonjs"}, "host": {"build": "72"},
                                    "date": "2026-12-10", "cases": [
                                        {"name": "track.rename (video)", "status": "pass",
                                         "covers": ["VideoTrack#createSetNameAction"]},
                                        {"name": "subscribe", "status": "fail",
                                         "covers": ["VideoTrack#subscribeToEvent"]}]}), encoding="utf-8")
        rows = run("--live", str(live))  # the kept excluded rows: a pass wins, a failure stays excluded
        self.assertEqual(rows["createSetNameAction"]["status"], "verified")
        self.assertEqual(rows["subscribeToEvent"]["status"], "excluded")
        bad = self.root / "bad.json"
        bad.write_text(json.dumps({"VideoTrack.subscribeToEvent": "dot form"}), encoding="utf-8")
        cov = subprocess.run([sys.executable, str(COVERAGE), "--probe", str(probe_path), "--out", str(out),
                              "--excluded", str(bad)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(cov.returncode, 2, cov.stdout + cov.stderr)

    def test_the_excluded_list_names_methods_as_class_hash_method_with_a_reason(self):
        raw = json.loads((REPO / "tests" / "live" / "excluded.json").read_text(encoding="utf-8"))
        entries = {k: v for k, v in raw.items() if not k.startswith("_")}
        self.assertTrue(entries)
        for k, v in entries.items():
            self.assertRegex(k, r"^[A-Z][A-Za-z0-9]*#[a-zA-Z][A-Za-z0-9]*$")
            self.assertGreater(len(v), 12, k)


if __name__ == "__main__":
    unittest.main()
