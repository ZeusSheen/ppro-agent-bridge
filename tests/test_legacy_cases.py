"""The legacy live cases (tests/live/cases/legacy.py) and their map (tests/live/legacy_map.json): every case claims only
calls its commands make, by the map; and a rehearsal against the fake panel on a free port (never 8017), where every
legacy case passes (or says why it cannot run) and leaves nothing behind, exports included.

    python -m unittest discover -s tests -p "test_legacy_cases.py"
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import REPO, Bridge, env  # noqa: E402  (also points PPRO_BRIDGE_URL at a dead port)

LIVE = REPO / "tests" / "live"
RUNNER = LIVE / "uxp_live.py"
if str(LIVE) not in sys.path:
    sys.path.insert(0, str(LIVE))

import uxp_live  # noqa: E402
from cases import legacy  # noqa: E402

METHOD = re.compile(r"^[A-Z][A-Za-z0-9]*#[a-z][A-Za-z0-9]*$")
RISKY = ("legacy: select_items",)
NAMED_ONLY = "legacy: export_aaf"


class LegacyMap(unittest.TestCase):
    def setUp(self):
        self.map = legacy.legacy_map()
        self.commands = {k: v for k, v in self.map.items() if not k.startswith("_")}

    def test_the_map_names_methods_as_class_hash_method(self):
        self.assertIsInstance(self.map.get("_note"), str)
        for cmd, methods in self.commands.items():
            self.assertIsInstance(methods, list, cmd)
            self.assertTrue(methods, cmd)
            self.assertEqual(len(methods), len(set(methods)), cmd)
            for m in methods:
                self.assertRegex(m, METHOD, cmd)

    def test_composite_commands_are_the_union_of_their_actions(self):
        for cmd, actions in self.map["_via"].items():
            union = {m for a in actions for m in self.commands.get(a, [])}
            self.assertEqual(set(self.commands[cmd]), union, cmd)

    def test_every_cover_is_a_call_of_the_case_commands(self):
        for name, (cmds, covers) in legacy.LEGACY.items():
            unknown = [c for c in cmds if c not in self.commands]
            self.assertEqual(unknown, [], name)
            reach = {m for c in cmds for m in self.commands[c]}
            self.assertEqual(sorted(set(covers) - reach), [], name)
            self.assertTrue(covers, name)

    def test_the_cases_are_registered_with_those_covers(self):
        self.assertIn("legacy", uxp_live.CATEGORY_CASES)
        registered = {n: c for n, c in uxp_live.CASES.items() if n.startswith("legacy:")}
        self.assertEqual(set(registered), set(legacy.LEGACY))
        for name, spec in registered.items():
            self.assertEqual(spec["covers"], legacy.LEGACY[name][1], name)
            self.assertEqual(spec["risky"], name in RISKY, name)
            self.assertTrue(spec["doc"].isascii(), name)  # --list prints docs in the console's encoding


class LegacyAgainstFake(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        (self.media / "broll_audio.mp4").write_bytes(b"not decoded by the fake panel")
        # a run of every case with media goes well over the broker's 300 writes a minute: no limit on this broker
        self.bridge = Bridge(panel_env={"PPRO_FAKE_PROJECT_NAME": "PAB_TEST_fake"}, broker_env={"PPRO_WRITE_LIMIT": 0})
        self.assertNotIn(":8017", self.bridge.url)

    def tearDown(self):
        self.bridge.stop()
        self._tmp.cleanup()

    def run_live(self, *args):
        out = self.root / f"out_{len(list(self.root.glob('out_*')))}"
        proc = subprocess.run([sys.executable, str(RUNNER), "--url", self.bridge.url, "--out", str(out), *args],
                              env=env(PPRO_BRIDGE_URL=self.bridge.url), capture_output=True, text=True,
                              encoding="utf-8", timeout=300)
        path = out / "uxp_live.json"
        self.assertTrue(path.is_file(), proc.stdout + proc.stderr)
        return proc, json.loads(path.read_text(encoding="utf-8")), out

    def test_every_legacy_case_passes_and_leaves_nothing(self):
        names = [n for n in legacy.LEGACY if n not in RISKY]
        args = ["--write", "--media", str(self.media)]  # export_aaf is named, so it runs
        for n in names:
            args += ["--case", n]
        proc, report, out = self.run_live(*args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        statuses = {c["name"]: c["status"] for c in report["cases"]}
        # the fake project has no item with an input LUT and no saved project file to take one from
        want = {n: "skipped" if n == "legacy: set_input_lut (own item)" else "pass" for n in names}
        self.assertEqual(statuses, want, proc.stdout)
        self.assertIn("no item and no LUT of the saved project file", proc.stdout)
        self.assertFalse(any(report["leftBehind"].values()), report["leftBehind"])
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["uxp_live.json"])  # exports deleted
        for name in ("cleanup: remove placed clips", "cleanup: remove test bins", "after: timeline restored",
                     "after: project items"):
            self.assertNotIn("FAIL", [r["status"] for r in report["results"] if r["name"] == name], name)

    def test_without_media_the_media_cases_skip_and_the_rest_pass(self):
        args = ["--write"]
        for n in legacy.LEGACY:
            if n not in RISKY:
                args += ["--case", n]
        proc, report, _ = self.run_live(*args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        statuses = {c["name"]: c["status"] for c in report["cases"]}
        for n in ("legacy: read project and sequence", "legacy: read audio clips", NAMED_ONLY, "legacy: markers", "legacy: bins", "legacy: player position",
                  "legacy: clone, switch, in/out on a copy", "legacy: export_otio"):
            self.assertEqual(statuses[n], "pass", n)
        for n in ("legacy: import, insert, remove", "legacy: trim_clip (video and audio)", "legacy: subclip",
                  "legacy: audio effect and volume"):
            self.assertEqual(statuses[n], "skipped", n)

    def test_the_risky_cases_run_only_named_with_risky(self):
        proc, report, _ = self.run_live("--write", "--media", str(self.media))
        self.assertFalse([c for c in report["cases"] if c["name"] in RISKY], proc.stdout)
        self.assertEqual([c["status"] for c in report["cases"] if c["name"] == NAMED_ONLY], ["skipped"])
        args = ["--write", "--risky", "--media", str(self.media)]
        for n in RISKY:
            args += ["--case", n]
        proc, report, out = self.run_live(*args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual({c["name"]: c["status"] for c in report["cases"]}, {n: "pass" for n in RISKY}, proc.stdout)
        self.assertFalse(any(report["leftBehind"].values()), report["leftBehind"])
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["uxp_live.json"])

    def test_a_case_that_shows_only_part_of_its_covers_fails(self):
        run = _Recorder()
        legacy.prove(run, "x", 0, ["x: a", "x: b"])
        self.assertEqual(run.results, [])  # nothing shown, nothing claimed
        run.record("PASS", "x: a")
        legacy.prove(run, "x", 0, ["x: a", "x: b"])
        self.assertEqual(run.results[-1]["status"], "FAIL")
        self.assertIn("x: b", run.results[-1]["detail"])


class _Recorder:
    def __init__(self):
        self.results = []

    def record(self, status, name, detail=""):
        self.results.append({"status": status, "name": name, "detail": detail})


if __name__ == "__main__":
    unittest.main()
