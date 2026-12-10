"""The export category of the generic layer (0.8): the direct ops export.encode_file / export.encode_item /
export.batch_start / export.launch_encoder / export.set_xmp / export.sequence_area / workspace.load /
app.set_preference / mediacache.purge / source.open / source.play / source.set_position / source.close, and the reads
export.extension / app.info / app.preference / time.convert, in the fake panel (broker/fake_parts/export.py) and the
real panel (plugin/lib/ops_export.js in node, against tests/panel/mocks.js) side by side.

The panel runs with the mock knob workspaceLoads (a loadWorkspace that works; without it the build 72 block's
violation stays, which keeps api_smoke from ever calling it). Files are real: every path points into a temporary
folder. Nothing connects anywhere and nothing is rendered.

    python -m unittest discover -s tests -p "test_ops_export.py"
"""

import helpers  # noqa: F401  (first: points PPRO_BRIDGE_URL at a dead port, so nothing here can reach 8017)

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import REPO

for _p in (REPO, REPO / "broker", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ppro_bridge import spec  # noqa: E402

import fake_panel as fake  # noqa: E402

HARNESS = REPO / "tests" / "panel" / "harness.js"
UXP_LIVE = REPO / "tests" / "live" / "uxp_live.py"
NODE = shutil.which("node")
VARIANTS = spec.action("apply_ops")["params"]["ops"]["items"]["variants"]
QUERY = spec.action("query")
LABEL = "Agent: test export"
OPS = ("export.encode_file", "export.encode_item", "export.batch_start", "export.launch_encoder", "export.set_xmp",
       "export.sequence_area", "workspace.load", "app.set_preference", "mediacache.purge", "source.open", "source.play",
       "source.set_position", "source.close", "app.event_message")
READS = ("export.extension", "app.info", "app.preference", "time.convert")
MOCK = {"workspaceLoads": True}
HANDLER_DEPS = "const handlerDeps = { ppro, uxp, core, timeline, projectLib, effects, exportJobs, capabilities, state, log, build };"
NO_UXP = HANDLER_DEPS.replace("ppro, uxp, ", "ppro, ")


def harness(cmd, req, bundle=None):
    args = [NODE, str(HARNESS), cmd] + (["--bundle", str(bundle)] if bundle else [])
    p = subprocess.run(args, input=json.dumps(req), capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError(f"harness {cmd} exited {p.returncode}: {p.stdout}\n{p.stderr}")
    out = json.loads(p.stdout)
    assert out.get("ok") is True, out
    assert "violations" not in out, out["violations"]
    return out


def panel_batch(steps, mock_knobs=None, bundle=None, **extra):
    knobs = dict(MOCK, **(mock_knobs or {}))
    return harness("batch", dict(extra, mock=knobs, steps=[{"action": a, "params": p} for a, p in steps]), bundle)


def rows(data):
    return {e["name"]: e for e in data["entries"]}


def state():
    keys = ("project", "items", "sequence", "exports", "export_encodes", "export_batches", "export_launches",
            "export_xmp", "export_prefs", "export_workspace", "export_purges", "export_source")
    return json.dumps({k: fake.STATE.get(k) for k in keys}, sort_keys=True, default=str)


class Files:
    """A temporary folder with a media file, two presets, a free folder and paths that do not exist."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.media = self.dir / "clip.mp4"
        self.media.write_bytes(b"not really media")
        self.preset = self.dir / "Match Source - High bitrate.epr"
        self.preset.write_bytes(b"<epr/>")
        self.wav = self.dir / "Waveform Audio 48kHz 16-bit.epr"
        self.wav.write_bytes(b"<epr/>")
        self.taken = self.dir / "taken.mp4"
        self.taken.write_bytes(b"old")
        self.folder = self.dir / "folder.mp4"
        self.folder.mkdir()
        self.out = str(self.dir / "out.mp4")
        self.out2 = str(self.dir / "out2.mp4")
        self.no_folder = str(self.dir / "nofolder" / "x.mp4")
        self.missing = str(self.dir / "missing.mp4")

    def close(self):
        self.tmp.cleanup()

    def encode_file(self, **extra):
        return dict({"op": "export.encode_file", "path": str(self.media), "presetPath": str(self.preset),
                     "outputPath": self.out}, **extra)

    def encode_item(self, **extra):
        return dict({"op": "export.encode_item", "item": "interview.mp4", "presetPath": str(self.preset),
                     "outputPath": self.out2}, **extra)

    def area(self, **extra):
        return dict({"op": "export.sequence_area", "presetPath": str(self.preset), "outputPath": self.out,
                     "area": "in_out"}, **extra)


class FakeCase(unittest.TestCase):
    def setUp(self):
        fake.reset()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("PPRO_FAKE_")]:
            del os.environ[key]
        os.environ["PPRO_FAKE_EXPORT_NOFILES"] = "1"  # the mocks write no file: neither does the fake here
        self.addCleanup(fake.reset)
        self.files = Files()
        self.addCleanup(self.files.close)

    def call(self, action, params):
        return fake.dispatch({"id": "t", "action": action, "params": params})

    def ok(self, action, params):
        reply = self.call(action, params)
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def fails(self, action, params, code, outcome="not_committed"):
        reply = self.call(action, params)
        self.assertFalse(reply["ok"], reply)
        self.assertEqual((reply["code"], reply["outcome"]), (code, outcome), reply["error"])
        return reply

    def apply(self, ops_list, **extra):
        return self.ok("apply_ops", dict(extra, ops=ops_list, undoLabel=LABEL))

    def refuse(self, op, code):
        return self.fails("apply_ops", {"ops": [op]}, code)


# ---------------------------------------------------------------- the spec

class SpecTest(unittest.TestCase):
    def test_the_variants(self):
        self.assertEqual([n for n in VARIANTS if n in OPS], list(OPS))
        self.assertEqual([n for n in QUERY["variants"] if n in READS], list(READS))
        self.assertEqual([n for n in OPS if VARIANTS[n].get("direct")], list(OPS))
        self.assertEqual([n for n in OPS if VARIANTS[n].get("removes")], ["mediacache.purge"])
        for n in OPS:
            self.assertIn("not an undo step", VARIANTS[n]["doc"], n)
        self.assertIn("CAUTION", VARIANTS["mediacache.purge"]["doc"])
        self.assertIn("delete Premiere's media cache files", VARIANTS["mediacache.purge"]["doc"])
        self.assertIn("EVERY job", VARIANTS["export.batch_start"]["doc"])
        exts = spec.action("export_sequence")["params"]["outputPath"]["extensions"]
        for n in ("export.encode_file", "export.encode_item", "export.sequence_area"):
            out = VARIANTS[n]["properties"]["outputPath"]
            self.assertEqual((out["localPath"], out["extensions"]), (True, exts), n)
            self.assertEqual(VARIANTS[n]["properties"]["presetPath"]["extensions"], [".epr"], n)
        self.assertEqual(VARIANTS["app.set_preference"]["properties"]["key"]["enum"],
                         ["SHOW_QUICKSTART_DIALOG", "AUTO_PEAK_GENERATION"])

    def test_evidence_names_a_live_case(self):
        out = subprocess.run([sys.executable, "-X", "utf8", str(UXP_LIVE), "--list"], capture_output=True, text=True,
                             encoding="utf-8", timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        heads = [line for line in out.stdout.splitlines() if line and not line.startswith(" ")]

        def listed(case_name):
            return any(line.startswith(case_name + " ") for line in heads)

        for name in OPS:
            with self.subTest(op=name):
                evidence = VARIANTS[name]["evidence"]
                self.assertTrue(spec.live_case(evidence), evidence)
                self.assertTrue(listed(spec.live_case(evidence)), evidence)
        self.assertTrue(listed("export reads: extension, app info, preference, time helpers"))

    def test_param_checks(self):
        cases = [
            ({"ops": [{"op": "export.encode_file", "path": "a.mp4", "presetPath": "p.epr", "outputPath": "o.bat"}]}, None),
            ({"ops": [{"op": "export.encode_file", "path": "a.mp4", "presetPath": "p.txt", "outputPath": "o.mp4"}]}, None),
            ({"ops": [{"op": "export.encode_file", "path": "a.mp4", "presetPath": "p.epr", "outputPath": "o.mp4",
                       "inSeconds": 1}]}, None),
            ({"ops": [{"op": "export.sequence_area", "presetPath": "p.epr", "outputPath": "o.mp4"}]},
             ["params.ops[0].area: required"]),
            ({"ops": [{"op": "export.set_xmp"}]}, None),
            ({"ops": [{"op": "app.set_preference", "key": "UNDO_MAX_LEVELS", "value": True}]}, None),
            ({"ops": [{"op": "app.set_preference", "key": "SHOW_QUICKSTART_DIALOG", "value": "true"}]},
             ["params.ops[0].value: expected boolean, got str"]),
            ({"ops": [{"op": "source.open"}]}, None),
            ({"ops": [{"op": "source.set_position", "seconds": -1}]}, None),
            ({"ops": [{"op": "workspace.load"}]}, ["params.ops[0].id: required"]),
        ]
        for params, want in cases:
            with self.subTest(params=params):
                got = spec.check_params("apply_ops", params)
                if want is None:
                    self.assertEqual(len(got), 1, got)
                else:
                    self.assertEqual(got, want)
        self.assertEqual(len(spec.check_params("query", {"what": "time.convert", "frameRate": 25})), 1)
        self.assertEqual(len(spec.check_params("query", {"what": "app.preference", "key": "NOPE"})), 1)
        self.assertEqual(spec.check_params("query", {"what": "app.info", "x": 1}), ["params.x: unknown param"])


# ---------------------------------------------------------------- the fake panel

class FakeOpsTest(FakeCase):
    def test_a_dry_run_changes_nothing(self):
        f = self.files
        before = state()
        data = self.apply([f.encode_file(), f.encode_item(), {"op": "export.batch_start"}, {"op": "mediacache.purge"},
                           {"op": "workspace.load", "id": "Color"},
                           {"op": "app.set_preference", "key": "SHOW_QUICKSTART_DIALOG", "value": False}], dryRun=True)
        self.assertEqual((state(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))
        self.assertEqual(len(data["notUndoable"]), 6)
        self.assertNotIn("readBack", data["results"][0])

    def test_encodes(self):
        f = self.files
        data = self.apply([f.encode_file(inSeconds=1, outSeconds=3), f.encode_item(startNow=False)])
        self.assertEqual((fake.TRANSACTIONS, data["notUndoable"]), ([], ["export.encode_file", "export.encode_item"]))
        self.assertEqual([(r["after"]["area"], r["after"]["areaValue"]) for r in data["results"]],
                         [("in_out", 1), ("full", 0)])  # ExtendScript's encoder numbers, not Constants.ExportArea
        self.assertEqual(data["results"][1]["after"]["startNow"], False)
        self.assertEqual(data["results"][0]["readBack"]["state"], "returned")
        self.assertEqual([e["call"] for e in fake.STATE["export_encodes"]], ["encodeFile", "encodeProjectItem"])
        for op, code in [(f.encode_file(path=f.missing), "NOT_FOUND"),
                         (f.encode_file(presetPath=str(f.dir / "none.epr")), "NOT_FOUND"),
                         (f.encode_file(outputPath=str(f.taken)), "PRECONDITION_FAILED"),
                         (f.encode_file(outputPath=str(f.folder)), "PRECONDITION_FAILED"),
                         (f.encode_file(outputPath=f.no_folder), "NOT_FOUND"),
                         (f.encode_file(outputPath=str(f.media).replace(".mp4", ".mp4")), "PRECONDITION_FAILED"),
                         (f.encode_file(inSeconds=3, outSeconds=1), "BAD_PARAMS"),
                         (f.encode_item(item="EN"), "BAD_PARAMS"),
                         (f.encode_item(item="title.mov"), "AMBIGUOUS"),
                         (f.encode_item(item="nothing.mp4"), "NOT_FOUND")]:
            with self.subTest(op=op):
                self.refuse(op, code)
        self.apply([f.encode_file(outputPath=str(f.taken), overwrite=True)])
        fake.STATE["export_ame"] = False
        for op in (f.encode_file(), {"op": "export.batch_start"}, {"op": "export.launch_encoder"}):
            self.refuse(op, "PRECONDITION_FAILED")
        fake.STATE["export_ame"] = True
        fake.STATE["export_fileCheck"] = False
        self.refuse(f.encode_file(), "UNSUPPORTED")

    def test_the_fake_writes_a_stand_in_file_unless_told_not_to(self):
        f = self.files
        del os.environ["PPRO_FAKE_EXPORT_NOFILES"]
        self.apply([f.encode_file(inSeconds=1, outSeconds=3), f.encode_item()])
        import wave
        for path, want in ((f.out, 2.0), (f.out2, 60.0)):
            with wave.open(path) as w:
                self.assertAlmostEqual(w.getnframes() / w.getframerate(), want, places=3)

    def test_the_same_output_twice_is_a_conflict(self):
        f = self.files
        reply = self.fails("apply_ops", {"ops": [f.encode_file(), f.encode_item(outputPath=f.out)]}, "BAD_PARAMS")
        self.assertIn("file:", reply["error"])

    def test_encoder_switches_and_app(self):
        data = self.apply([{"op": "export.batch_start"}, {"op": "export.launch_encoder"},
                           {"op": "export.set_xmp", "embedded": True, "sidecar": False}, {"op": "mediacache.purge"}])
        self.assertTrue(data["verified"])
        self.assertEqual(fake.STATE["export_xmp"], {"embedded": True, "sidecar": False})
        self.assertEqual((fake.STATE["export_batches"], fake.STATE["export_launches"], fake.STATE["export_purges"]), (1, 1, 1))
        self.assertIn("no getter", data["results"][2]["readBack"]["note"])

    def test_workspace_and_preference(self):
        data = self.apply([{"op": "workspace.load", "id": "Audio"}])
        self.assertEqual((data["results"][0]["before"], fake.STATE["export_workspace"]), ({"current": None}, "Audio"))
        reply = self.refuse({"op": "workspace.load", "id": "Gaming"}, "NOT_FOUND")
        self.assertEqual(reply["data"]["workspaces"], ["Editing", "Color", "Audio"])
        data = self.apply([{"op": "app.set_preference", "key": "AUTO_PEAK_GENERATION", "value": False}])
        r = data["results"][0]
        self.assertEqual((r["before"], r["after"], r["readBack"]["value"]),
                         ({"value": True}, {"value": False, "persistent": False}, False))
        got = rows(self.ok("query", {"what": "app.preference", "key": "AUTO_PEAK_GENERATION"}))
        self.assertIs(got["AUTO_PEAK_GENERATION"]["value"], False)

    def test_source_monitor(self):
        f = self.files
        for op in ({"op": "source.play"}, {"op": "source.set_position", "seconds": 1}):
            self.refuse(op, "PRECONDITION_FAILED")
        self.refuse({"op": "source.open", "item": "interview.mp4", "path": str(f.media)}, "BAD_PARAMS")
        self.refuse({"op": "source.open", "path": f.missing}, "NOT_FOUND")
        self.refuse({"op": "source.open", "item": "EN"}, "BAD_PARAMS")
        data = self.apply([{"op": "source.open", "item": "interview.mp4"}])
        self.assertEqual(data["results"][0]["readBack"]["clip"], "interview.mp4")
        data = self.apply([{"op": "source.set_position", "seconds": 2.5}])
        self.assertEqual(data["results"][0]["readBack"]["positionSeconds"], 2.5)
        data = self.apply([{"op": "source.play"}])
        self.assertTrue(data["results"][0]["readBack"]["moved"])
        data = self.apply([{"op": "source.play", "speed": 0}])
        self.assertEqual((data["results"][0]["readBack"]["moved"], data["verified"]), (False, True))
        data = self.apply([{"op": "source.open", "path": str(f.media)}, ])
        self.assertEqual((data["results"][0]["before"]["clip"], data["results"][0]["readBack"]["clip"]),
                         ("interview.mp4", "clip.mp4"))
        data = self.apply([{"op": "source.close", "all": True}])
        self.assertIsNone(data["results"][0]["readBack"]["clip"])
        self.assertEqual(fake.TRANSACTIONS, [])

    def test_sequence_area(self):
        f = self.files
        self.refuse(f.area(), "PRECONDITION_FAILED")  # no in / out yet
        self.refuse(f.area(area="work_area"), "PRECONDITION_FAILED")  # an empty work area
        self.apply([{"op": "sequence.set_in_out", "inSeconds": 1.0, "outSeconds": 3.0}])
        data = self.apply([f.area()])
        rb = data["results"][0]["readBack"]
        self.assertEqual((rb["state"], data["results"][0]["before"]["range"]), ("done", [1.001, 3.003]))  # on the frame grid
        job = self.ok("export_status", {"jobId": rb["jobId"]})["jobs"][0]
        self.assertEqual((job["state"], job["options"]), ("done", {"area": "in_out"}))
        self.apply([{"op": "workarea.set", "inSeconds": 2.0, "outSeconds": 4.0}])
        data = self.apply([f.area(area="work_area", outputPath=f.out2)])
        self.assertEqual(data["results"][0]["before"]["range"], [2.002, 4.004])
        self.apply([f.area(area="full", outputPath=str(f.dir / "full.mp4"))])
        fake.STATE["exports"][0]["state"] = "running"
        self.refuse(f.area(outputPath=str(f.dir / "busy.mp4")), "PRECONDITION_FAILED")


class FakeReadsTest(FakeCase):
    def test_reads_change_nothing(self):
        f = self.files
        before = state()
        ext = rows(self.ok("query", {"what": "export.extension", "presetPath": str(f.preset)}))
        wav = rows(self.ok("query", {"what": "export.extension", "presetPath": str(f.wav)}))
        self.assertEqual((ext["extension"]["value"], wav["extension"]["value"]), (".mp4", ".wav"))
        self.fails("query", {"what": "export.extension", "presetPath": str(f.dir / "none.epr")}, "NOT_FOUND")
        info = rows(self.ok("query", {"what": "app.info"}))
        self.assertEqual((info["isAMEInstalled"]["value"], info["workspaces"]["value"], info["currentWorkspace"]["status"]),
                         (True, ["Editing", "Color", "Audio"], "absent"))
        pref = rows(self.ok("query", {"what": "app.preference", "key": "UNDO_MAX_LEVELS"}))
        self.assertEqual(pref["UNDO_MAX_LEVELS"]["value"], "32")
        self.assertEqual((state(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))

    def test_time_convert(self):
        got = rows(self.ok("query", {"what": "time.convert", "seconds": 1.5, "frameRate": 25, "display": "FPS_25"}))
        self.assertEqual(got["timecode"]["value"], "00:00:01:12")
        self.assertEqual((got["alignToFrame"]["value"]["seconds"], got["alignToNearestFrame"]["value"]["seconds"],
                          got["frame"]["value"], got["createWithFrameAndFrameRate"]["value"]["seconds"]),
                         (1.48, 1.52, 37, 1.48))
        self.assertEqual((got["multiply"]["value"]["seconds"], got["divide"]["value"]["seconds"],
                          got["subtract"]["value"]["seconds"]), (3.0, 0.75, 0.02))
        back = rows(self.ok("query", {"what": "time.convert", "timecode": "00:00:01:12", "frameRate": 25,
                                      "display": "FPS_25"}))
        self.assertEqual(back["time"]["value"]["seconds"], 1.48)
        frames = rows(self.ok("query", {"what": "time.convert", "seconds": 2, "frameRate": 25}))
        self.assertEqual(frames["timecode"]["value"], "50")
        self.fails("query", {"what": "time.convert", "seconds": 1, "timecode": "1", "frameRate": 25}, "BAD_PARAMS")


# ---------------------------------------------------------------- the panel (node harness) next to the fake

@unittest.skipIf(NODE is None, "node is not installed")
class PanelParityTest(FakeCase):
    """The same requests through the panel and the fake: the same ok / code / outcome, the same per-op verified and
    result keys, the same transactions, the same read rows."""

    def scenarios(self):
        f = self.files
        return {
            "encodes": [
                ("apply_ops", {"ops": [f.encode_file(inSeconds=1, outSeconds=3)], "dryRun": True}),
                ("apply_ops", {"ops": [f.encode_file(inSeconds=1, outSeconds=3)], "undoLabel": LABEL}),
                ("apply_ops", {"ops": [f.encode_file(startNow=False, removeWhenDone=False, workArea="full")]}),
                ("apply_ops", {"ops": [f.encode_item(workArea="in_out")]}),
                ("apply_ops", {"ops": [f.encode_file(outputPath=f.out2, inSeconds=1, outSeconds=3, workAreaValue=0)]}),
                ("apply_ops", {"ops": [f.encode_file(path=f.missing)]}),
                ("apply_ops", {"ops": [f.encode_file(outputPath=str(f.taken))]}),
                ("apply_ops", {"ops": [f.encode_file(outputPath=str(f.folder))]}),
                ("apply_ops", {"ops": [f.encode_file(outputPath=f.no_folder)]}),
                ("apply_ops", {"ops": [f.encode_item(item="title.mov")]}),
                ("apply_ops", {"ops": [f.encode_item(item="EN")]}),
                ("apply_ops", {"ops": [f.encode_file(), f.encode_item(outputPath=f.out)]})],
            "encoder and app": [
                ("apply_ops", {"ops": [{"op": "export.batch_start"}, {"op": "export.launch_encoder"},
                                       {"op": "export.set_xmp", "sidecar": True}, {"op": "mediacache.purge"}]}),
                ("apply_ops", {"ops": [{"op": "export.set_xmp", "embedded": True, "sidecar": False}]}),
                ("apply_ops", {"ops": [{"op": "workspace.load", "id": "Color"}]}),
                ("apply_ops", {"ops": [{"op": "workspace.load", "id": "Gaming"}]}),
                ("apply_ops", {"ops": [{"op": "app.set_preference", "key": "SHOW_QUICKSTART_DIALOG", "value": False}]}),
                ("query", {"what": "app.preference", "key": "SHOW_QUICKSTART_DIALOG"}),
                ("apply_ops", {"ops": [{"op": "app.set_preference", "key": "SHOW_QUICKSTART_DIALOG", "value": True,
                                        "persistent": True}]})],
            "source monitor": [
                ("apply_ops", {"ops": [{"op": "source.play"}]}),
                ("apply_ops", {"ops": [{"op": "source.open", "item": "interview.mp4"}]}),
                ("apply_ops", {"ops": [{"op": "source.set_position", "seconds": 2}]}),
                ("apply_ops", {"ops": [{"op": "source.play", "speed": 1}]}),
                ("apply_ops", {"ops": [{"op": "source.play", "speed": 0}]}),
                ("apply_ops", {"ops": [{"op": "source.open", "path": str(f.media)}]}),
                ("apply_ops", {"ops": [{"op": "source.open", "path": f.missing}]}),
                ("apply_ops", {"ops": [{"op": "source.close"}]}),
                ("apply_ops", {"ops": [{"op": "source.close", "all": True}]})],
            "area": [
                ("apply_ops", {"ops": [f.area()]}),
                ("apply_ops", {"ops": [f.area(area="work_area")]}),
                ("apply_ops", {"ops": [{"op": "sequence.set_in_out", "inSeconds": 1.0, "outSeconds": 3.0}],
                               "undoLabel": LABEL}),
                ("apply_ops", {"ops": [f.area()], "dryRun": True}),
                ("apply_ops", {"ops": [f.area()]}),
                ("apply_ops", {"ops": [f.area(area="full", outputPath=f.out2, presetPath=str(f.dir / "none.epr"))]}),
                ("export_status", {})],
            "reads": [
                ("query", {"what": "export.extension", "presetPath": str(f.preset)}),
                ("query", {"what": "export.extension", "presetPath": str(f.wav)}),
                ("query", {"what": "app.info"}),
                ("query", {"what": "app.preference", "key": "UNDO_MAX_LEVELS"}),
                ("query", {"what": "time.convert", "seconds": 1.5, "frameRate": 25, "display": "FPS_25"}),
                ("query", {"what": "time.convert", "timecode": "00:00:01:12", "frameRate": 25, "display": "FPS_25"}),
                ("query", {"what": "time.convert", "seconds": 2, "frameRate": 25})],
        }

    def run_both(self, steps, knobs=None):
        fake.reset()
        want = [self.call(a, copy.deepcopy(p)) for a, p in steps]
        fake_tx = list(fake.TRANSACTIONS)
        out = panel_batch(steps, knobs)
        for (action, params), w, g in zip(steps, want, out["replies"]):
            self.assertEqual((g["ok"], g.get("code"), g.get("outcome")), (w["ok"], w.get("code"), w.get("outcome")),
                             f"{action} {params}: panel {g.get('error')} / fake {w.get('error')}")
            if not g["ok"]:
                continue
            self.assertEqual(set(g["data"]), set(w["data"]), action)
            if action == "apply_ops":
                self.assertEqual([r.get("verified") for r in g["data"]["results"]],
                                 [r.get("verified") for r in w["data"]["results"]])
                self.assertEqual([set(r) for r in g["data"]["results"]], [set(r) for r in w["data"]["results"]])
                for key in ("readBack", "before", "after", "target"):
                    self.assertEqual([set(r.get(key) or {}) for r in g["data"]["results"]],
                                     [set(r.get(key) or {}) for r in w["data"]["results"]], key)
            elif action == "query":
                self.assertEqual([(e["name"], e["api"], e["status"]) for e in g["data"]["entries"]],
                                 [(e["name"], e["api"], e["status"]) for e in w["data"]["entries"]], params)
                self.assertEqual([e["value"] for e in g["data"]["entries"] if e["name"] != "guid"],
                                 [e["value"] for e in w["data"]["entries"] if e["name"] != "guid"], params)
        self.assertEqual(out["transactions"], fake_tx)
        return out, want

    def test_the_panel_answers_like_the_fake(self):
        for name, steps in self.scenarios().items():
            with self.subTest(scenario=name):
                self.run_both(steps)

    def test_the_area_job_is_an_export_job(self):
        out, want = self.run_both(self.scenarios()["area"])
        job = out["replies"][-1]["data"]["jobs"][0]
        self.assertEqual((job["state"], job["options"], job["workAreaOnly"]), ("done", {"area": "in_out"}, False))
        self.assertEqual(set(job), set(want[-1]["data"]["jobs"][0]))


@unittest.skipIf(NODE is None, "node is not installed")
class PanelTest(unittest.TestCase):
    """What only the panel shows: an older build, a panel without file access, the encoder's own answers, the
    argument types the mocks check like the binding."""

    def setUp(self):
        self.files = Files()
        self.addCleanup(self.files.close)

    def test_an_older_build_refuses(self):
        f = self.files
        ops = [f.encode_file(), {"op": "export.batch_start"}, {"op": "workspace.load", "id": "Color"},
               {"op": "app.set_preference", "key": "SHOW_QUICKSTART_DIALOG", "value": False}, {"op": "mediacache.purge"},
               {"op": "source.open", "path": str(f.media)}]
        out = harness("batch", {"scenario": "26.4", "steps": [{"action": "apply_ops", "params": {"ops": [o]}} for o in ops]
                                + [{"action": "query", "params": {"what": "app.preference", "key": "UNDO_MAX_LEVELS"}}]})
        for reply in out["replies"]:
            self.assertEqual((reply["code"], reply["outcome"]), ("UNSUPPORTED", "not_committed"), reply)
        self.assertEqual(out["transactions"], [])

    def test_without_file_access_nothing_touches_a_file(self):
        import build_panel  # scripts/build_panel.py
        text = build_panel.build()
        self.assertIn(HANDLER_DEPS, text)
        f = self.files
        bundle = f.dir / "main.js"
        bundle.write_text(text.replace(HANDLER_DEPS, NO_UXP), encoding="utf-8")
        ops = [f.encode_file(), f.encode_item(), f.area(area="full"), {"op": "source.open", "path": str(f.media)}]
        out = panel_batch([("apply_ops", {"ops": [o]}) for o in ops], bundle=bundle)
        for reply in out["replies"]:
            self.assertEqual((reply["code"], reply["outcome"]), ("UNSUPPORTED", "not_committed"), reply)
        self.assertEqual(out["sideEffects"], [0] * len(ops))

    def test_no_media_encoder(self):
        f = self.files
        out = panel_batch([("apply_ops", {"ops": [f.encode_file()]}), ("apply_ops", {"ops": [{"op": "export.launch_encoder"}]}),
                           ("query", {"what": "app.info"})], {"noAME": True})
        for reply in out["replies"][:2]:
            self.assertEqual((reply["code"], reply["outcome"]), ("PRECONDITION_FAILED", "not_committed"), reply)
        self.assertIs(rows(out["replies"][2]["data"])["isAMEInstalled"]["value"], False)

    def test_an_encode_that_returns_false_or_does_not_answer(self):
        f = self.files
        out = panel_batch([("apply_ops", {"ops": [f.encode_file()]})], {"encodeFails": True})
        reply = out["replies"][0]
        self.assertEqual((reply["code"], reply["outcome"]), ("TRANSACTION_FAILED", "unknown"), reply)
        self.assertIn("returned false", reply["error"])
        out = panel_batch([("apply_ops", {"ops": [f.encode_item()]})], {"encodeHangs": True})
        rb = out["replies"][0]["data"]["results"][0]["readBack"]
        self.assertEqual((rb["state"], rb["returned"], out["replies"][0]["data"]["verified"]), ("pending", None, True))

    def test_a_render_that_fails_leaves_no_job(self):
        f = self.files
        out = panel_batch([("apply_ops", {"ops": [{"op": "sequence.set_in_out", "inSeconds": 1.0, "outSeconds": 3.0}]}),
                           ("apply_ops", {"ops": [f.area()]}), ("export_status", {})], {"exportFails": True})
        reply = out["replies"][1]
        self.assertEqual((reply["code"], reply["outcome"]), ("TRANSACTION_FAILED", "unknown"), reply)
        self.assertEqual(out["replies"][2]["data"]["jobs"], [])

    def test_the_encode_numbers_reach_the_encoder(self):
        f = self.files
        out = panel_batch([("apply_ops", {"ops": [f.encode_file(inSeconds=1, outSeconds=3)]}),
                           ("apply_ops", {"ops": [f.encode_file(outputPath=f.out2, workAreaValue=2)]})])
        self.assertEqual([r["data"]["results"][0]["after"]["areaValue"] for r in out["replies"]], [1, 2])

    @unittest.skipUnless(os.name == "nt", "drive-letter paths")
    def test_paths_reach_the_encoder_with_backslashes(self):
        """Live 27.1 b72 (10 Dec 2026): a preset path written with forward slashes was not read (encodeProjectItem returned true and
        wrote only the audio); every path the encoder gets is sent with backslashes, whatever the caller wrote."""
        f = self.files
        fwd = lambda p: str(p).replace("\\", "/")  # noqa: E731
        out = panel_batch([("apply_ops", {"ops": [f.encode_file(path=fwd(f.media), presetPath=fwd(f.preset), outputPath=fwd(f.out))]}),
                           ("apply_ops", {"ops": [f.encode_item(presetPath=fwd(f.preset), outputPath=fwd(f.out2))]}),
                           ("export_sequence", {"presetPath": fwd(f.preset), "outputPath": fwd(f.dir / "seq.mp4")})])
        for reply in out["replies"]:
            self.assertTrue(reply["ok"], reply)
        self.assertEqual([(e["call"], e.get("path"), e["preset"], e["outputPath"]) for e in out["encodes"]],
                         [("encodeFile", str(f.media), str(f.preset), f.out), ("encodeProjectItem", None, str(f.preset), f.out2)])
        self.assertEqual([(e["preset"], e["outputPath"]) for e in out["exports"]], [(str(f.preset), str(f.dir / "seq.mp4"))])
        # the reply still names the paths as given
        self.assertEqual(out["replies"][1]["data"]["results"][0]["after"]["presetPath"], fwd(f.preset))

    def test_a_close_that_keeps_the_clip_and_a_stop(self):
        out = panel_batch([("apply_ops", {"ops": [{"op": "source.open", "item": "interview.mp4"}]}),
                           ("apply_ops", {"ops": [{"op": "source.play"}]}),
                           ("apply_ops", {"ops": [{"op": "source.play", "speed": 0}]}),
                           ("apply_ops", {"ops": [{"op": "source.close"}]})], {"sourceKeepsClip": True})
        play, stop, close = (r["data"]["results"][0] for r in out["replies"][1:])
        self.assertEqual((play["verified"], play["readBack"]["moved"]), (True, True))
        self.assertEqual((stop["verified"], stop["readBack"]["moved"]), (True, False))
        self.assertEqual((close["verified"], close["readBack"]["clip"]), (True, "interview.mp4"))
        self.assertIn("keeps the last clip", close["readBack"]["note"])

    def test_the_area_oracle_finds_a_list_and_writes_only_in_the_run_folder(self):
        f = self.files
        params = {"case": "b72_export_area", "videoTrack": 1, "audioTrack": 0, "atSeconds": 12, "allowExport": True,
                  "outputPath": str(f.dir / "area.mp4"), "presetPath": "/fake/presets/h264.epr"}
        out = panel_batch([("api_smoke", params)], {"areaOracle": True})
        steps = {s["api"]: s for s in out["replies"][0]["data"]["steps"]}
        oracle = steps["EncoderManager#exportSequenceWithArea (type oracle over 6 positions, files only in the run folder)"]
        self.assertEqual(oracle["status"], "pass", oracle)
        self.assertEqual(Path(oracle["detail"]["path"]).parent, f.dir)
        self.assertTrue(oracle["detail"]["fileThere"])
        self.assertEqual(oracle["detail"]["calledThrough"]["args"][0], "Project")
        self.assertEqual(out["replies"][0]["data"]["leftovers"], [])

    def test_a_wrong_timecode_is_a_row_that_threw(self):
        out = panel_batch([("query", {"what": "time.convert", "timecode": "1:2", "frameRate": 25, "display": "FPS_25"})])
        got = rows(out["replies"][0]["data"])
        self.assertEqual((got["time"]["status"], len(got)), ("threw", 2))


if __name__ == "__main__":
    unittest.main()
