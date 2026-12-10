"""The sequences category of apply_ops / query (0.8): plugin/lib/ops_sequences.js, broker/fake_parts/sequences.py and
ppro_bridge/spec_parts/sequences.json. The fake in-process and the real panel in node (Premiere mocks, the
"sequences (0.8)" block of tests/panel/mocks.js) side by side: dry runs change nothing, one transaction carries one
label, every write reads back from objects fetched again after the commit (knob staleObjects invalidates the old ones,
as Premiere 27.1 b72 did), refusals agree, reads change nothing. Nothing here connects anywhere.

    python -m unittest discover -s tests -p "test_ops_sequences.py"
"""

import helpers  # noqa: F401  (first: points PPRO_BRIDGE_URL at a dead port, so nothing here can reach 8017)

import json
import os
import tempfile
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from helpers import REPO

for _p in (REPO, REPO / "broker"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ppro_bridge import ops, spec  # noqa: E402

import fake_panel as fake  # noqa: E402

HARNESS = REPO / "tests" / "panel" / "harness.js"
NODE = shutil.which("node")
VARIANTS = spec.action("apply_ops")["params"]["ops"]["items"]["variants"]
QUERIES = spec.action("query")["variants"]
FRAGMENT = json.loads((REPO / "ppro_bridge" / "spec_parts" / "sequences.json").read_text(encoding="utf-8"))
LABEL = "Agent: sequences test"
CLONE = "Clone of 01"
LIVE = {"fullSettings": True, "staleObjects": True}  # the mocks as Premiere 27.1 b72 behaved
PRESET = os.path.join(tempfile.gettempdir(), "presets", "HD 1080p 25 fps.sqpreset")  # any absolute local path

DIRECT = ["workarea.set", "sequence.create", "sequence.create_from_media", "sequence.open", "sequence.close",
          "sequence.delete", "sequence.subsequence", "scene.detect_edits"]


def harness(cmd, req):
    p = subprocess.run([NODE, str(HARNESS), cmd], input=json.dumps(req), capture_output=True, text=True,
                       encoding="utf-8", timeout=120)
    if p.returncode != 0:
        raise AssertionError(f"harness {cmd} exited {p.returncode}: {p.stdout}\n{p.stderr}")
    out = json.loads(p.stdout)
    assert out.get("ok") is True, out
    assert "violations" not in out, out["violations"]
    return out


def panel(steps, mock_knobs=None, **extra):
    req = dict(extra, steps=[{"action": a, "params": p} for a, p in steps])
    if mock_knobs is not None:
        req["mock"] = mock_knobs
    return harness("batch", req)


def apply(ops_list, **extra):
    return ("apply_ops", dict(extra, ops=ops_list, undoLabel=extra.pop("undoLabel", LABEL)))


CLONE_STEP = ("clone_sequence", {"asName": CLONE})


def entry(reply, name):
    return next(e for e in reply["entries"] if e["name"] == name)


def rounded(v):
    """Floats to 6 places, all the way down (the fake snaps through float seconds, the panel through ticks)."""
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, dict):
        return {k: rounded(x) for k, x in v.items()}
    if isinstance(v, list):
        return [rounded(x) for x in v]
    return v


# ---------------------------------------------------------------- the spec

class SpecTest(unittest.TestCase):
    def test_the_fragment_is_merged_in_order(self):
        names = list(FRAGMENT["apply_ops"])
        self.assertEqual([n for n in VARIANTS if n in FRAGMENT["apply_ops"]], names)
        self.assertEqual([n for n in QUERIES if n in FRAGMENT["query"]], ["sequence.settings", "workarea"])
        self.assertEqual([n for n in names if VARIANTS[n].get("direct")], DIRECT)
        self.assertEqual([n for n in names if VARIANTS[n].get("removes")], ["sequence.delete"])
        self.assertIn("sequence.delete", ops.REMOVING_OPS)
        for n in names:
            with self.subTest(op=n):
                self.assertTrue((spec.live_case(VARIANTS[n]["evidence"]) or "").startswith("sequences: "), VARIANTS[n]["evidence"])
                if VARIANTS[n].get("direct"):
                    self.assertIn("not an undo step", VARIANTS[n]["doc"].replace("NOT an undo step", "not an undo step"))

    def test_the_three_tables_list_the_same_names(self):
        self.assertEqual([n for n in fake.OPS if n in FRAGMENT["apply_ops"]], list(FRAGMENT["apply_ops"]))
        for n in FRAGMENT["apply_ops"]:
            self.assertEqual(fake.OPS[n][2], bool(VARIANTS[n].get("direct")), n)
        js = (REPO / "plugin" / "lib" / "ops_sequences.js").read_text(encoding="utf-8")
        self.assertNotIn("require(", js)
        self.assertNotIn("eval(", js)
        self.assertNotIn("Function(", js)
        self.assertNotIn("runTransaction", js)  # one transaction per request: apply_ops' own
        self.assertNotIn("lockedAccess", js)

    def test_param_checks(self):
        cases = [
            ({"op": "sequence.set_frame_size", "width": 1080}, ["params.ops[0].height: required"]),
            ({"op": "sequence.set_settings"}, ["params.ops[0]: needs one of " + ", ".join(
                VARIANTS["sequence.set_settings"]["requireOneOf"][0])]),
            ({"op": "sequence.set_settings", "fieldType": "SIDEWAYS"},
             ["params.ops[0].fieldType: must be one of PROGRESSIVE, UPPER_FIRST, LOWER_FIRST"]),
            ({"op": "sequence.create", "name": "x", "presetPath": "x.txt"},
             ["params.ops[0].presetPath: must end in .sqpreset"]),
            ({"op": "sequence.subsequence", "fromSeconds": 1}, ["params.ops[0].fromSeconds: needs toSeconds too"]),
            ({"op": "sequence.delete"}, ["params.ops[0].sequence: required"]),
            ({"op": "scene.detect_edits", "operation": "everything"},
             ["params.ops[0].operation: must be one of markers, cuts, subclips"]),
        ]
        for op, want in cases:
            with self.subTest(op=op):
                self.assertEqual(spec.check_params("apply_ops", {"ops": [op]}), want)
        self.assertEqual(spec.check_params("query", {"what": "workarea", "x": 1}), ["params.x: unknown param"])


# ---------------------------------------------------------------- the fake panel

class FakeCase(unittest.TestCase):
    def setUp(self):
        fake.reset()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("PPRO_FAKE_")]:
            del os.environ[key]
        self.addCleanup(fake.reset)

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

    def names(self):
        return [s["name"] for s in self.ok("list_sequences", {})["sequences"]]


class FakeSequencesTest(FakeCase):
    def setUp(self):
        super().setUp()
        self.ok(*CLONE_STEP)
        fake.TRANSACTIONS.clear()

    def state(self):
        return json.dumps({k: fake.STATE.get(k) for k in ("sequence", "otherSequences", "openSequences", "video",
                                                         "markers", "items")}, sort_keys=True, default=str)

    def test_reads_change_nothing(self):
        before = self.state()
        d = self.ok("query", {"what": "sequence.settings", "sequence": CLONE})
        self.assertEqual((d["sequence"], d["frameSize"], d["fps"]), (CLONE, {"width": 1080, "height": 1920}, 59.94))
        self.assertEqual(entry(d, "fieldType")["label"], "PROGRESSIVE")
        w = self.ok("query", {"what": "workarea"})
        self.assertEqual((w["sequence"], w["inPoint"], w["outPoint"]), ("Sequence 01", 0.0, 0.0))
        self.assertEqual(self.state(), before)
        self.assertEqual((fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), ([], 0))

    def test_a_dry_run_changes_nothing(self):
        before = self.state()
        d = self.ok("apply_ops", {"dryRun": True, "undoLabel": LABEL, "ops": [
            {"op": "sequence.set_frame_size", "width": 1080, "height": 1080, "sequence": CLONE},
            {"op": "sequence.set_zero_point", "seconds": 3600, "sequence": CLONE},
            {"op": "workarea.set", "inSeconds": 1, "outSeconds": 2, "sequence": CLONE},
            {"op": "sequence.create", "name": "Fresh"}]})
        self.assertEqual((d["dryRun"], d["count"], d["notUndoable"]), (True, 4, ["workarea.set", "sequence.create"]))
        self.assertNotIn("verified", d)
        self.assertEqual(self.state(), before)
        self.assertEqual((fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), ([], 0))

    def test_settings_on_a_clone_in_one_transaction(self):
        d = self.ok("apply_ops", {"undoLabel": LABEL, "ops": [
            {"op": "sequence.set_frame_size", "width": 1080, "height": 1080, "sequence": CLONE},
            {"op": "sequence.set_zero_point", "seconds": 3600, "sequence": CLONE}]})
        self.assertTrue(d["verified"])
        self.assertEqual(fake.TRANSACTIONS, [LABEL])
        self.assertEqual(d["results"][0]["readBack"], {"frameSize": {"width": 1080, "height": 1080}})
        s = self.ok("query", {"what": "sequence.settings", "sequence": CLONE})
        self.assertEqual(s["frameSize"], {"width": 1080, "height": 1080})
        self.assertAlmostEqual(entry(s, "zeroPoint")["value"], 3600, delta=0.01)
        active = self.ok("query", {"what": "sequence.settings"})
        self.assertEqual(active["frameSize"], {"width": 1080, "height": 1920})  # the active sequence is untouched
        d = self.ok("apply_ops", {"undoLabel": "two", "ops": [
            {"op": "sequence.set_settings", "sequence": CLONE, "frameRate": 25, "fieldType": "UPPER_FIRST",
             "maxRenderQuality": True}]})
        self.assertEqual(d["results"][0]["readBack"]["ignored"], [])
        self.assertEqual(fake.TRANSACTIONS, [LABEL, "two"])

    def test_refusals(self):
        cases = [
            ([{"op": "sequence.set_frame_size", "width": 1081, "height": 1080, "sequence": CLONE}], "BAD_PARAMS"),
            ([{"op": "sequence.set_frame_size", "width": 0, "height": 1080}], "BAD_PARAMS"),
            ([{"op": "sequence.set_zero_point", "seconds": 1, "sequence": "No such"}], "NOT_FOUND"),
            ([{"op": "workarea.set", "inSeconds": 3, "outSeconds": 3}], "BAD_PARAMS"),
            ([{"op": "sequence.delete", "sequence": "Sequence 01"}], "PRECONDITION_FAILED"),
            ([{"op": "sequence.create", "name": CLONE}], "PRECONDITION_FAILED"),
            ([{"op": "sequence.create", "name": ""}], "BAD_PARAMS"),
            ([{"op": "sequence.create_from_media", "name": "M", "items": ["nothing.mp4"]}], "NOT_FOUND"),
            ([{"op": "sequence.create_from_media", "name": "M", "items": ["title.mov"]}], "AMBIGUOUS"),
            ([{"op": "sequence.create_from_media", "name": "M", "items": ["EN/title.mov"], "bin": "No bin"}], "NOT_FOUND"),
            ([{"op": "scene.detect_edits"}], "PRECONDITION_FAILED"),
            ([{"op": "sequence.set_frame_size", "width": 2, "height": 2, "sequence": CLONE},
              {"op": "sequence.set_settings", "frameRate": 25, "sequence": CLONE}], "BAD_PARAMS"),
            ([{"op": "sequence.set_zero_point", "seconds": 1, "sequence": CLONE},
              {"op": "sequence.delete", "sequence": CLONE}], "BAD_PARAMS"),
        ]
        before = self.state()
        for ops_list, code in cases:
            with self.subTest(ops=ops_list):
                self.fails("apply_ops", {"ops": ops_list}, code)
        self.assertEqual(self.state(), before)
        self.assertEqual(fake.TRANSACTIONS, [])

    def test_lifecycle(self):
        d = self.ok("apply_ops", {"undoLabel": LABEL, "ops": [
            {"op": "sequence.create", "name": "Fresh"},
            {"op": "sequence.create_from_media", "name": "From clips", "items": ["interview.mp4", "EN/title.mov"],
             "bin": "EN"}]})
        self.assertEqual(d["notUndoable"], ["sequence.create", "sequence.create_from_media"])
        self.assertEqual(fake.TRANSACTIONS, [])  # direct calls only: no undo step
        self.assertEqual(d["results"][1]["readBack"]["bin"], "EN")
        self.assertEqual(self.names(), ["Sequence 01", CLONE, "Fresh", "From clips"])
        opened = self.ok("apply_ops", {"ops": [{"op": "sequence.open", "sequence": "Fresh"}]})
        self.assertEqual(opened["results"][0]["readBack"]["active"], "Fresh")
        self.assertEqual(self.ok("list_sequences", {})["activeSequence"], "Fresh")
        closed = self.ok("apply_ops", {"ops": [{"op": "sequence.close", "sequence": "Fresh"}]})
        self.assertEqual(closed["results"][0]["readBack"]["active"], "Sequence 01")
        gone = self.ok("apply_ops", {"ops": [{"op": "sequence.delete", "sequence": n} for n in ("Fresh", "From clips")]})
        self.assertTrue(gone["verified"])
        self.assertEqual(self.names(), ["Sequence 01", CLONE])

    def test_subsequence_takes_the_in_out_range(self):
        r = self.fails("apply_ops", {"ops": [{"op": "sequence.subsequence"}]}, "PRECONDITION_FAILED", "unknown")
        self.assertIn("no in and out point", r["error"])
        d = self.ok("apply_ops", {"undoLabel": LABEL, "ops": [
            {"op": "sequence.set_in_out", "inSeconds": 1, "outSeconds": 4},
            {"op": "sequence.subsequence", "fromSeconds": 1, "toSeconds": 4}]})
        self.assertEqual(fake.TRANSACTIONS, [LABEL])
        self.assertEqual(d["results"][1]["readBack"]["created"]["name"], "Sequence 01 Subsequence")
        r = self.fails("apply_ops", {"ops": [{"op": "sequence.subsequence", "fromSeconds": 2, "toSeconds": 4}]},
                       "PRECONDITION_FAILED", "unknown")
        self.assertIn("not the range asked", r["error"])

    def test_scene_detection_needs_a_selection(self):
        self.ok("select_items", {"videoTracks": [0], "atSeconds": 5})
        d = self.ok("apply_ops", {"ops": [{"op": "scene.detect_edits", "operation": "markers"}]})
        self.assertEqual((d["verified"], d["notUndoable"]), (True, ["scene.detect_edits"]))
        self.assertEqual(fake.STATE["sceneDetections"], [{"operation": "markers", "selected": 1}])
        rb = d["results"][0]["readBack"]
        self.assertEqual((rb["before"]["itemMarkers"], rb["after"]["itemMarkers"], rb["newMarkersOn"]),
                         ({"interview.mp4": 0}, {"interview.mp4": 0}, ["sequence"]))

    def test_scene_cuts_razor_the_selected_clip(self):
        self.ok("select_items", {"videoTracks": [0], "atSeconds": 5})
        d = self.ok("apply_ops", {"ops": [{"op": "scene.detect_edits", "operation": "cuts"}]})
        rb = d["results"][0]["readBack"]
        self.assertEqual((rb["before"]["clips"] + 1, rb["after"]["clips"], rb["newMarkersOn"]), (rb["after"]["clips"], 3, []))
        left, right = fake.STATE["video"][0]
        self.assertAlmostEqual(left["end"], 30.0, delta=0.02)  # on the frame grid
        self.assertEqual((left["start"], right["start"], right["end"]), (0.0, left["end"], 60.0))


# ---------------------------------------------------------------- the real panel (node, Premiere mocks)

@unittest.skipIf(NODE is None, "node is not installed")
class PanelSequencesTest(unittest.TestCase):
    def test_settings_read_field_by_field_and_changes_nothing(self):
        out = panel([("query", {"what": "sequence.settings"}), ("query", {"what": "workarea"}),
                     ("query", {"what": "sequence.settings", "sequence": "harness-sequence-guid"})], LIVE)
        d, w, by_guid = (r["data"] for r in out["replies"])
        self.assertEqual((out["transactions"], out["sideEffects"]), ([], [0, 0, 0]))
        self.assertEqual((d["frameSize"], d["fps"], d["timebase"]), ({"width": 1080, "height": 1920}, 59.94, "4237833600"))
        self.assertEqual([e["status"] for e in d["entries"]], ["ok"] * d["count"])
        self.assertEqual(entry(d, "frameSize")["value"], {"width": 1080, "height": 1920})  # accessors read, not {}
        self.assertEqual(entry(d, "frameRate")["value"]["ticksPerFrame"], 4237833600)
        self.assertEqual((entry(d, "pixelAspect")["label"], entry(d, "audioChannelType")["label"]), ("SQUARE", "STEREO"))
        self.assertEqual(entry(d, "videoTimeDisplayFormat")["value"], {"type": 102})
        self.assertEqual(by_guid["sequence"], "Sequence 01")
        self.assertEqual((w["inPoint"], w["outPoint"]), (0, 0))
        spec_keys = set(spec.action("query")["reply"]) | set(spec.action("query")["replyOptional"])
        self.assertLessEqual(set(d) | set(w), spec_keys)

    def test_a_stale_read_back_is_read_once_more(self):
        """27.1 betas: objects go invalid for a moment after an edit (forum 12332 / 12480 / 11999). apply_ops reads a
        read-back that met "The script object is no longer valid." once more, everything fetched again."""
        steps = [CLONE_STEP, apply([{"op": "sequence.set_zero_point", "seconds": 3600, "sequence": CLONE}])]
        out = panel(steps, dict(LIVE, staleOnce=LABEL))
        reply = out["replies"][1]
        self.assertTrue(reply["ok"], reply)
        res = reply["data"]["results"][0]
        self.assertEqual((res["verified"], res.get("staleRetry")), (True, True))
        plain = panel(steps, LIVE)["replies"][1]["data"]["results"][0]
        self.assertNotIn("staleRetry", plain)

    def test_unreadable_and_absent_getters_are_named(self):
        out = panel([("query", {"what": "sequence.settings"})], {"fullSettings": True, "opaqueSettings": ["getVideoFieldType"]})
        d = out["replies"][0]["data"]
        self.assertEqual((entry(d, "fieldType")["status"], entry(d, "fieldType")["value"]), ("unreadable", None))
        small = panel([("query", {"what": "sequence.settings"})])["replies"][0]["data"]  # the api_smoke getSettings
        self.assertEqual(entry(small, "frameSize")["status"], "ok")
        self.assertEqual(entry(small, "fieldType")["status"], "absent")
        old = panel([("query", {"what": "workarea"})], scenario="26.4")["replies"][0]
        self.assertEqual((old["ok"], old["code"]), (False, "UNSUPPORTED"))

    def test_work_area_one_end_at_a_time_and_the_preset_method(self):
        steps = [CLONE_STEP,
                 apply([{"op": "workarea.set", "inSeconds": 1, "outSeconds": 3, "sequence": CLONE}]),
                 apply([{"op": "workarea.set", "inSeconds": 0.5, "sequence": CLONE}]),
                 apply([{"op": "workarea.set", "outSeconds": 2.5, "sequence": CLONE}]),
                 apply([{"op": "workarea.set", "inSeconds": 2.6, "sequence": CLONE}]),
                 apply([{"op": "sequence.create", "name": "From preset", "presetPath": PRESET}])]
        out = panel(steps, LIVE)
        replies = out["replies"]
        methods = [r["data"]["results"][0]["readBack"]["method"] for r in replies[1:4]]
        self.assertEqual(methods, ["setWorkAreaInOutPoints", "setWorkAreaInPoint", "setWorkAreaOutPoint"])
        rb = replies[3]["data"]["results"][0]["readBack"]
        self.assertAlmostEqual(rb["inPoint"], 0.5, delta=0.02)
        self.assertAlmostEqual(rb["outPoint"], 2.5, delta=0.02)
        self.assertEqual((replies[4]["ok"], replies[4]["code"]), (False, "BAD_PARAMS"))  # in after the kept out
        self.assertEqual(replies[5]["data"]["results"][0]["readBack"]["method"], "createSequenceWithPresetPath")
        fake.reset()
        self.addCleanup(fake.reset)
        fake_replies = [fake.dispatch({"id": "t", "action": a, "params": dict(p)}) for a, p in steps]
        self.assertEqual([r["data"]["results"][0]["readBack"]["method"] for r in fake_replies[1:4]], methods)
        self.assertEqual((fake_replies[4]["ok"], fake_replies[4]["code"]), (False, "BAD_PARAMS"))
        self.assertEqual(fake_replies[5]["data"]["results"][0]["readBack"]["method"], "createSequenceWithPresetPath")

    def test_writes_on_a_clone_read_back_from_fresh_objects(self):
        out = panel([CLONE_STEP,
                     apply([{"op": "sequence.set_frame_size", "width": 1080, "height": 1080, "sequence": CLONE},
                            {"op": "sequence.set_zero_point", "seconds": 3600, "sequence": CLONE},
                            {"op": "workarea.set", "inSeconds": 1, "outSeconds": 3, "sequence": CLONE}]),
                     apply([{"op": "sequence.set_settings", "sequence": CLONE, "frameRate": 25, "pixelAspect": "DVPAL",
                             "fieldType": "UPPER_FIRST", "audioSampleRate": 44100, "maxRenderQuality": True,
                             "previewFrameSize": {"width": 540, "height": 540}, "videoDisplayFormat": "FPS_25",
                             "audioDisplayFormat": "MILLISECONDS", "editingMode": "mode", "previewCodec": 5,
                             "previewFileFormat": "fmt", "maximumBitDepth": True, "compositeInLinearColor": True}],
                           undoLabel="settings"),
                     ("query", {"what": "sequence.settings", "sequence": CLONE}),
                     ("query", {"what": "sequence.settings"}), ("query", {"what": "workarea", "sequence": CLONE}),
                     ("list_sequences", {})], LIVE)
        replies = out["replies"]
        for r in replies:
            self.assertTrue(r["ok"], r)
        first, second, clone, active, area, listing = (r["data"] for r in replies[1:])
        self.assertTrue(first["verified"] and second["verified"])
        self.assertEqual(first["notUndoable"], ["workarea.set"])
        self.assertEqual(out["transactions"][2:], [LABEL, "settings"])  # one label per request
        self.assertEqual(clone["frameSize"], {"width": 1080, "height": 1080})
        self.assertEqual(entry(clone, "frameRate")["value"]["value"], 25)
        self.assertEqual(entry(clone, "fieldType")["label"], "UPPER_FIRST")
        self.assertEqual(entry(clone, "pixelAspect")["label"], "DVPAL")
        self.assertAlmostEqual(entry(clone, "zeroPoint")["value"], 3600, delta=0.01)
        self.assertEqual((round(area["inPoint"], 3), round(area["outPoint"], 3)), (1.001, 3.003))
        self.assertEqual(active["frameSize"], {"width": 1080, "height": 1920})  # the active sequence is untouched
        self.assertEqual(listing["activeSequence"], "Sequence 01")

    def test_a_setting_premiere_ignores_is_named(self):
        out = panel([CLONE_STEP, apply([{"op": "sequence.set_settings", "sequence": CLONE, "fieldType": "LOWER_FIRST",
                                         "maxRenderQuality": True}])],
                    dict(LIVE, ignoredSettings=["setVideoFieldType"]))
        r = out["replies"][1]
        self.assertEqual((r["ok"], r["code"], r["outcome"]), (False, "VERIFY_FAILED", "committed"))
        rb = r["data"]["results"][0]["readBack"]
        self.assertEqual((rb["ignored"], rb["unreadable"]), (["fieldType"], []))
        out = panel([CLONE_STEP, apply([{"op": "sequence.set_settings", "sequence": CLONE, "fieldType": "LOWER_FIRST"}])],
                    dict(LIVE, opaqueSettings=["getVideoFieldType"]))
        self.assertEqual(out["replies"][1]["data"]["results"][0]["readBack"]["unreadable"], ["fieldType"])

    def test_the_preview_file_format_is_set_before_its_codec(self):
        # a format that brings its own codec: the codec asked in the same request must be set after it
        out = panel([CLONE_STEP, apply([{"op": "sequence.set_settings", "sequence": CLONE, "previewCodec": "MPEG I-Frame",
                                         "previewFileFormat": "I-Frame Only MPEG"}]),
                     ("query", {"what": "sequence.settings", "sequence": CLONE})],
                    dict(LIVE, formatResetsCodec=True))
        r = out["replies"][1]
        self.assertTrue(r["ok"] and r["data"]["verified"], r)
        self.assertEqual(r["data"]["results"][0]["readBack"]["values"],
                         {"previewCodec": "MPEG I-Frame", "previewFileFormat": "I-Frame Only MPEG"})
        clone = out["replies"][2]["data"]
        self.assertEqual((entry(clone, "previewCodec")["value"], entry(clone, "previewFileFormat")["value"]),
                         ("MPEG I-Frame", "I-Frame Only MPEG"))

    def test_frame_size_on_the_small_settings_and_when_premiere_keeps_it(self):
        out = panel([CLONE_STEP, apply([{"op": "sequence.set_frame_size", "width": 720, "height": 720, "sequence": CLONE}])])
        self.assertTrue(out["replies"][1]["data"]["verified"])
        out = panel([CLONE_STEP, apply([{"op": "sequence.set_frame_size", "width": 720, "height": 720, "sequence": CLONE}])],
                    dict(LIVE, frameSizeIgnored=True))
        r = out["replies"][1]
        self.assertEqual((r["code"], r["outcome"]), ("VERIFY_FAILED", "committed"))
        self.assertEqual(r["data"]["results"][0]["readBack"]["frameSize"], {"width": 1080, "height": 1920})

    def test_a_dry_run_changes_nothing(self):
        out = panel([apply([{"op": "sequence.set_frame_size", "width": 1080, "height": 1080},
                            {"op": "sequence.create", "name": "Fresh"},
                            {"op": "workarea.set", "inSeconds": 1, "outSeconds": 2}], dryRun=True),
                     ("list_sequences", {}), ("query", {"what": "sequence.settings"}), ("query", {"what": "workarea"})], LIVE)
        d, listing, s, w = (r["data"] for r in out["replies"])
        self.assertEqual((d["dryRun"], d["notUndoable"]), (True, ["sequence.create", "workarea.set"]))
        self.assertEqual((out["transactions"], out["sideEffects"][0]), ([], 0))
        self.assertEqual([x["name"] for x in listing["sequences"]], ["Sequence 01"])
        self.assertEqual((s["frameSize"]["height"], w["outPoint"]), (1920, 0))

    def test_create_never_switches_the_active_sequence_silently(self):
        steps = [apply([{"op": "sequence.create", "name": "Fresh"},
                        {"op": "sequence.create_from_media", "name": "From clips",
                         "items": ["interview.mp4", "EN/title.mov"], "bin": "EN"}]),
                 ("list_sequences", {}), ("query", {"what": "bins", "bin": "EN"})]
        for knobs, switched in ((LIVE, False), (dict(LIVE, createActivates=True), True)):
            with self.subTest(createActivates=switched):
                out = panel(steps, knobs)
                d, listing, bins = (r["data"] if r["ok"] else self.fail(r) for r in out["replies"])
                self.assertEqual((out["transactions"], d["notUndoable"]), ([], ["sequence.create", "sequence.create_from_media"]))
                for res, name in zip(d["results"], ("Fresh", "From clips")):
                    rb = res["readBack"]
                    self.assertEqual((rb["created"]["name"], rb["activeChangedByPremiere"], rb["active"]),
                                     (name, switched, "Sequence 01"))
                    self.assertEqual(rb["activeRestored"], True if switched else None)
                    self.assertEqual("note" in rb, switched)
                self.assertEqual(d["results"][1]["readBack"]["bin"], "EN")
                self.assertEqual(listing["activeSequence"], "Sequence 01")
                self.assertIn("EN/From clips", [e["path"] for e in bins["entries"]])

    def test_open_close_delete(self):
        out = panel([CLONE_STEP,
                     apply([{"op": "sequence.open", "sequence": CLONE}]), ("list_sequences", {}),
                     apply([{"op": "sequence.close", "sequence": CLONE}]), ("list_sequences", {}),
                     apply([{"op": "sequence.delete", "sequence": CLONE}]), ("list_sequences", {})], LIVE)
        replies = [r["data"] if r["ok"] else self.fail(r) for r in out["replies"]]
        self.assertEqual(replies[1]["results"][0]["readBack"]["active"], CLONE)
        self.assertEqual(replies[2]["activeSequence"], CLONE)
        self.assertEqual(replies[3]["results"][0]["readBack"]["active"], "Sequence 01")
        self.assertEqual(replies[4]["activeSequence"], "Sequence 01")
        self.assertEqual(replies[5]["notUndoable"], ["sequence.delete"])
        self.assertEqual([s["name"] for s in replies[6]["sequences"]], ["Sequence 01"])

    def test_subsequence_and_scene_detection(self):
        out = panel([apply([{"op": "sequence.set_in_out", "inSeconds": 1, "outSeconds": 4},
                            {"op": "sequence.subsequence", "fromSeconds": 1, "toSeconds": 4}]),
                     ("list_sequences", {}),
                     apply([{"op": "scene.detect_edits"}]),
                     ("select_items", {"videoTracks": [0], "atSeconds": 5}),
                     apply([{"op": "scene.detect_edits", "operation": "cuts"}])],
                    {"fullSettings": True, "createActivates": True})  # set_in_out (built in) holds its sequence
        sub, listing, none, _, scene = out["replies"]
        self.assertTrue(sub["ok"], sub)
        rb = sub["data"]["results"][1]["readBack"]
        self.assertEqual((rb["created"]["name"], rb["activeRestored"]), ("Sequence 01 Subsequence", True))
        self.assertEqual(listing["data"]["activeSequence"], "Sequence 01")
        self.assertEqual((none["ok"], none["code"], none["outcome"]), (False, "PRECONDITION_FAILED", "not_committed"))
        self.assertTrue(scene["ok"], scene)
        self.assertEqual(scene["data"]["results"][0]["readBack"]["returned"], True)
        self.assertEqual(out["transactions"], [LABEL])

    def test_scene_markers_on_the_clips_project_item_are_reported(self):
        """Live b72: CREATEMARKER returned true and no sequence marker came; the op counts the selected clips' project
        item markers too (Markers.getMarkers(ClipProjectItem)) and names where new ones are."""
        out = panel([("select_items", {"videoTracks": [0], "atSeconds": 5}),
                     apply([{"op": "scene.detect_edits", "operation": "markers"}]),
                     ("query", {"what": "markers.details", "item": "interview.mp4"})],
                    {"sceneMarkersOnItem": True, "itemMarkers": {"interview.mp4": [{"name": "old", "start": 0.5}]}})
        scene, details = out["replies"][1:]
        self.assertTrue(scene["ok"], scene)
        rb = scene["data"]["results"][0]["readBack"]
        self.assertEqual((rb["before"]["itemMarkers"], rb["after"]["itemMarkers"], rb["newMarkersOn"]),
                         ({"interview.mp4": 1}, {"interview.mp4": 2}, ["item interview.mp4"]))
        self.assertEqual(rb["before"]["markers"], rb["after"]["markers"])  # nothing on the sequence
        d = details["data"]
        self.assertEqual((d["clip"]["ref"], d["count"], [m["name"] for m in d["markers"]]),
                         ("interview.mp4", 2, ["old", "Scene edit"]))
        self.assertNotIn("sequence", d)

    def test_set_in_out_reads_back_through_the_sequence_fetched_again(self):
        """With stale objects (the knob), the built-in set_in_out reads back through the sequence fetched again by
        its guid (fix-live-4): verified at once, no stale retry."""
        out = panel([apply([{"op": "sequence.set_in_out", "inSeconds": 1, "outSeconds": 4}])], LIVE)
        r = out["replies"][0]
        self.assertTrue(r["ok"], r)
        res = r["data"]["results"][0]
        self.assertEqual((res["verified"], res.get("staleRetry")), (True, None))
        self.assertAlmostEqual(res["readBack"]["inPoint"], 1.001, places=3)

    def test_set_in_out_moves_a_range_back_before_the_old_in(self):
        """Live b72 (uxp_live events, 9 Dec): a copy at in / out 54-56 s set to 1-3 s read back the in point unset.
        The mocks' knob inOutClears models it; the op puts the out point's Action first then, so both land."""
        knobs = dict(LIVE, inOutClears=True)
        out = panel([apply([{"op": "sequence.set_in_out", "inSeconds": 54, "outSeconds": 56}]),
                     apply([{"op": "sequence.set_in_out", "inSeconds": 1, "outSeconds": 3}]),
                     apply([{"op": "sequence.set_in_out", "inSeconds": 10, "outSeconds": 12}]),
                     apply([{"op": "sequence.set_in_out", "outSeconds": 5}])], knobs)
        first, back, forward, alone = out["replies"]
        for r in (first, back, forward):
            self.assertTrue(r["ok"], r)
        rb = back["data"]["results"][0]["readBack"]
        self.assertEqual((round(rb["inPoint"], 3), round(rb["outPoint"], 3)), (1.001, 3.003))
        self.assertNotIn("unset", rb)
        self.assertEqual(round(forward["data"]["results"][0]["readBack"]["outPoint"], 3), 11.995)
        # an out point alone before the in point: Premiere's own rule clears the in; the reply says so
        self.assertTrue(alone["ok"], alone)
        rb = alone["data"]["results"][0]["readBack"]
        self.assertEqual((rb["inPoint"], rb["unset"]), (None, ["inPoint"]))


# ---------------------------------------------------------------- fake and panel agree

@unittest.skipIf(NODE is None, "node is not installed")
class ParityTest(FakeCase):
    STEPS = [
        CLONE_STEP,
        ("query", {"what": "sequence.settings", "sequence": CLONE}),
        ("query", {"what": "sequence.settings", "sequence": "No such"}),
        ("query", {"what": "workarea", "sequence": CLONE}),
        apply([{"op": "sequence.set_frame_size", "width": 1081, "height": 1080, "sequence": CLONE}]),
        apply([{"op": "sequence.set_frame_size", "width": 1080, "height": 0}]),
        apply([{"op": "sequence.set_zero_point", "seconds": 1, "sequence": "No such"}]),
        apply([{"op": "sequence.set_frame_size", "width": 2, "height": 2, "sequence": CLONE},
               {"op": "sequence.set_settings", "frameRate": 25, "sequence": CLONE}]),
        apply([{"op": "workarea.set", "inSeconds": 3, "outSeconds": 3, "sequence": CLONE}]),
        apply([{"op": "sequence.delete", "sequence": "Sequence 01"}]),
        apply([{"op": "sequence.create", "name": CLONE}]),
        apply([{"op": "sequence.create_from_media", "name": "M", "items": ["title.mov"]}]),
        apply([{"op": "sequence.create_from_media", "name": "M", "items": ["nothing.mp4"]}]),
        apply([{"op": "sequence.create_from_media", "name": "M", "items": ["interview.mp4"], "bin": "No bin"}]),
        apply([{"op": "scene.detect_edits"}]),
        apply([{"op": "sequence.subsequence"}]),
        apply([{"op": "sequence.subsequence", "fromSeconds": 4, "toSeconds": 1}]),
        apply([{"op": "sequence.set_frame_size", "width": 1080, "height": 1080, "sequence": CLONE},
               {"op": "sequence.set_settings", "sequence": "Sequence 01", "maxRenderQuality": True},
               {"op": "sequence.set_zero_point", "seconds": 10, "sequence": CLONE},
               {"op": "workarea.set", "inSeconds": 1, "outSeconds": 2, "sequence": CLONE}]),
        apply([{"op": "sequence.create", "name": "Fresh"}]),
        apply([{"op": "sequence.open", "sequence": "Fresh"}]),
        apply([{"op": "sequence.delete", "sequence": "Fresh"}]),
        apply([{"op": "sequence.close", "sequence": "Fresh"}]),
        apply([{"op": "sequence.delete", "sequence": "Fresh"}, {"op": "sequence.delete", "sequence": CLONE}]),
        ("list_sequences", {}),
    ]

    def test_fake_and_panel_answer_alike(self):
        want = [self.call(a, p) for a, p in self.STEPS]
        got = panel(self.STEPS, LIVE)["replies"]
        for (action, params), w, g in zip(self.STEPS, want, got):
            with self.subTest(action=action, params=params):
                self.assertEqual((g["ok"], g.get("code"), g.get("outcome")), (w["ok"], w.get("code"), w.get("outcome")),
                                 f"panel: {g.get('error')} / fake: {w.get('error')}")
                if g["ok"] and action == "apply_ops":
                    gd, wd = g["data"], w["data"]
                    self.assertEqual([r["verified"] for r in gd["results"]], [r["verified"] for r in wd["results"]])
                    self.assertEqual(gd.get("notUndoable"), wd.get("notUndoable"))
                    self.assertEqual(rounded([r["after"] for r in gd["results"]]), rounded([r["after"] for r in wd["results"]]))
                if g["ok"] and action == "query" and params["what"] == "sequence.settings":
                    self.assertEqual([(e["name"], e["status"], e.get("label")) for e in g["data"]["entries"]],
                                     [(e["name"], e["status"], e.get("label")) for e in w["data"]["entries"]])
                    self.assertEqual((g["data"]["frameSize"], g["data"]["fps"]), (w["data"]["frameSize"], w["data"]["fps"]))
        self.assertEqual([s["name"] for s in got[-1]["data"]["sequences"]], ["Sequence 01"])


if __name__ == "__main__":
    unittest.main()
