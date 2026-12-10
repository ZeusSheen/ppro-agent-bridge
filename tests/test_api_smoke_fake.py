"""Rehearsal of tests/live/api_smoke.py against a broker and the fake panel on a free port (never 8017).

The fake has no Premiere API: probe_api answers a canned inventory and every api_smoke step is "skipped", so this
checks the runner itself - the PAB_TEST refusal, the scratch clip, the case loop, the report files, the cleanup.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import REPO, Bridge, env  # noqa: E402  (also points PPRO_BRIDGE_URL at a dead port)

RUNNER = REPO / "tests" / "live" / "api_smoke.py"


class ApiSmokeAgainstFake(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "broll_audio.mp4").write_bytes(b"x")
        self.bridges = []

    def tearDown(self):
        for b in self.bridges:
            b.stop()
        self._tmp.cleanup()

    def bridge(self, project="PAB_TEST_fake", **panel_env):
        b = Bridge(panel_env={"PPRO_FAKE_PROJECT_NAME": project, "PPRO_FAKE_MEDIA_SECONDS": "6", **panel_env})
        self.bridges.append(b)
        self.assertNotIn(":8017", b.url)
        return b

    def project_items(self, bridge):
        from ppro_bridge import transport
        return transport.make_rpc(url=bridge.url)("list_project_items")["items"]

    def run_it(self, bridge, *args):
        out = self.root / f"out_{len(list(self.root.glob('out_*')))}"
        proc = subprocess.run([sys.executable, str(RUNNER), "--media", str(self.media), "--url", bridge.url,
                               "--out", str(out), *args], env=env(PPRO_BRIDGE_URL=bridge.url), capture_output=True,
                              text=True, encoding="utf-8", timeout=300)
        path = out / "report.json"
        report = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        return proc, report, out

    def test_full_run_writes_the_reports_and_cleans_up(self):
        b = self.bridge()
        proc, report, out = self.run_it(b)
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        fails = [r for r in report["results"] if r["status"] == "FAIL"
                 and not r["name"].startswith(("read: panel code is current", "check: Project#save"))]
        self.assertEqual(fails, [], proc.stdout)
        st = {r["name"]: r["status"] for r in report["results"]}
        self.assertEqual(st["probe_api"], "PASS", proc.stdout)
        self.assertEqual(st["setup"], "PASS", proc.stdout)
        self.assertEqual(st["cleanup: remove placed clips"], "PASS", proc.stdout)
        self.assertEqual(st["api: implicit_track"], "SKIP")  # opt-in
        for case in ("b72_track_state", "b72_clip_speed", "b72_new_items", "b72_export_area", "b72_settings_types",
                     "b72_selection"):
            self.assertEqual(st[f"api: {case}"], "SKIP", case)  # opt-in: --b72-writes / --b72-export / --b72-risky
        self.assertEqual(list(report["cases"])[0], "b72_signatures")  # read only, before any write case
        self.assertEqual(list(report["cases"])[1], "b72_subclip_time")  # default: removes what it makes
        self.assertEqual(sorted(report["cases"]), sorted(c for c in report["cases"]))
        self.assertIn("markers", report["cases"])
        self.assertIn("sequences", report["cases"])
        self.assertTrue((out / "probe_api.json").is_file())
        self.assertIn("| markers |", (out / "api_smoke.md").read_text(encoding="utf-8"))
        self.assertEqual(report["leftBehind"]["clips"], [])
        self.assertEqual(report["guard"]["projectPrefix"], "PAB_TEST")
        self.assertEqual(st["cleanup: remove test bins"], "PASS", proc.stdout)  # remove_project_items, dry run first
        self.assertEqual(report["leftBehind"]["projectItems"], [])
        self.assertFalse([i for i in self.project_items(b) if i["bin"].startswith("PAB_API_")])

    def test_b72_cases_are_opt_in_and_summarised_at_the_end(self):
        b = self.bridge()
        preset = self.root / "h264.epr"
        preset.write_bytes(b"x")
        cases = [x for c in ("b72_signatures", "b72_track_state", "b72_clip_speed", "b72_new_items", "b72_export_area")
                 for x in ("--case", c)]
        proc, report, _ = self.run_it(b, *cases, "--video-preset", str(preset))
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertEqual(list(report["cases"]), ["b72_signatures"])
        tail = proc.stdout[proc.stdout.index("b72 findings"):]
        self.assertIn("b72_signatures", tail)
        self.assertLess(proc.stdout.index("b72 findings"), proc.stdout.index(" passed, "))  # before the counts line
        self.assertEqual(report["b72Summary"], [l.strip() for l in tail.splitlines()[1:2]])
        proc, report, _ = self.run_it(b, *cases, "--b72-writes", "--b72-export", "--video-preset", str(preset))
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertEqual(list(report["cases"]), ["b72_signatures", "b72_clip_speed", "b72_new_items", "b72_track_state",
                                                 "b72_export_area"])
        st = {r["name"]: r["status"] for r in report["results"]}
        self.assertEqual(st["check: b72 export file (in to out)"], "SKIP", proc.stdout)  # the fake renders nothing
        self.assertNotIn("b72: TRACK LOCK LEFT ON", st)
        fails = [r for r in report["results"] if r["status"] == "FAIL"
                 and not r["name"].startswith(("read: panel code is current", "check: Project#save"))]
        self.assertEqual(fails, [], proc.stdout)
        self.assertEqual(st["cleanup: remove test bins"], "PASS", proc.stdout)
        self.assertEqual(len(report["b72Summary"]), 5)

    def test_b72_selection_sends_one_step_per_request_and_saves_first(self):
        b = self.bridge()
        proc, report, out = self.run_it(b, "--case", "b72_selection", "--b72-risky")
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertIn("RUNNING     api: b72_selection step before", proc.stdout)
        self.assertEqual(report["lastRiskyStep"], "b72_selection before")
        st = {r["name"]: r["status"] for r in report["results"]}
        # the fake panel skips every step, so the before step does not pass and nothing is set
        self.assertEqual(st["api: b72_selection: set"], "SKIP", proc.stdout)
        self.assertNotIn("step set", proc.stdout)
        self.assertEqual(list(report["cases"]), ["b72_selection"])

    def test_track_state_after_writes_stopped_is_a_skip_not_a_crash(self):
        import types
        sys.path.insert(0, str(RUNNER.parent))
        import api_smoke
        recorded = []
        fake = types.SimpleNamespace(run_case=lambda case: False, vlabel="V4", alabel="A4", writes_stopped="earlier",
                                     record=lambda *a, **k: recorded.append(a))
        self.assertFalse(api_smoke.ApiSmoke.track_state(fake))
        self.assertEqual(recorded, [])

    def test_one_case_only(self):
        b = self.bridge()
        proc, report, _ = self.run_it(b, "--case", "keyframes")
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        self.assertEqual(list(report["cases"]), ["keyframes"])
        st = {r["name"]: r["status"] for r in report["results"]}
        self.assertEqual(st["cleanup: remove test bins"], "PASS", proc.stdout)  # the runner's bin goes last

    def test_a_named_project_runs_and_its_bin_is_removed(self):
        b = self.bridge(project="Real Job 2026.prproj")
        proc, report, _ = self.run_it(b, "--allow-project", "Real Job 2026.prproj", "--case", "markers",
                                      "--sample-frames", "3")
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        st = {r["name"]: r["status"] for r in report["results"]}
        self.assertEqual(st["setup"], "PASS", proc.stdout)
        self.assertEqual(st["check: sampled sequence frames"], "PASS", proc.stdout)
        self.assertNotIn("projectPrefix", report["guard"])
        self.assertIn("projectGuid", report["guard"])
        self.assertEqual(st["cleanup: remove test bins"], "PASS", proc.stdout)
        self.assertFalse([i for i in self.project_items(b) if i["bin"].startswith("PAB_API_")])
        proc, report, _ = self.run_it(b, "--allow-project", "Some Other.prproj")
        self.assertEqual(proc.returncode, 2, proc.stdout)

    def test_keep_leaves_the_clips_and_the_bin(self):
        b = self.bridge()
        proc, report, _ = self.run_it(b, "--case", "markers", "--keep")
        self.assertIsNotNone(report, proc.stdout + proc.stderr)
        st = {r["name"]: r["status"] for r in report["results"]}
        self.assertEqual(st["cleanup: remove test bins"], "SKIP", proc.stdout)
        self.assertTrue(any(x.startswith("bin PAB_API_") for x in report["leftBehind"]["projectItems"]))
        self.assertTrue([i for i in self.project_items(b) if i["bin"].startswith("PAB_API_")])

    def test_other_projects_are_refused(self):
        b = self.bridge(project="Real Job 2026.prproj")
        proc, report, _ = self.run_it(b)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertEqual({r["name"]: r["status"] for r in report["results"]}["bootstrap"], "FAIL")
        self.assertNotIn("cases", {k for k, v in report.items() if v})

    def test_a_release_panel_is_named_before_anything_runs(self):
        """A release build (ping build.dev false) has no api_smoke: the runner says so, in any project, and stops."""
        for project in ("PAB_TEST_fake", "Real Job 2026.prproj"):
            with self.subTest(project=project):
                b = self.bridge(project=project, PPRO_FAKE_RELEASE="1")
                before = self.project_items(b)
                proc, report, _ = self.run_it(b)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                boot = next(r for r in report["results"] if r["name"] == "bootstrap: dev build")
                self.assertEqual(boot["status"], "FAIL")
                self.assertIn("release build", boot["detail"])
                self.assertIn("dev checkout", boot["detail"])
                self.assertEqual(report["cases"], {})
                self.assertEqual(self.project_items(b), before)


if __name__ == "__main__":
    unittest.main()
