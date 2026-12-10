"""The items category of the generic layer (0.8): the ops item.set_color_label / item.set_interpretation /
item.set_pixel_aspect_override / item.set_offline / item.attach_proxy / item.detach_proxy / bin.create_smart and the
reads item.info / items.matching_path / project.storage, in the fake panel (broker/fake_parts/items.py) and the real
panel (plugin/lib/ops_items.js in node, against tests/panel/mocks.js) side by side.

The panel runs with the mock knob staleItems (a ClipProjectItem fetched before a transaction throws after it, as one
did live on Premiere 27.1 build 72): a read-back or a direct call that reuses the plan's item is a violation here.
item.attach_proxy needs file access the ops modules do not get today (main.js passes no uxp): the panel and the fake
refuse it UNSUPPORTED; a bundle with uxp added to handlerDeps (and the fake's items_fileCheck knob) shows what it does
then. Nothing connects anywhere.

    python -m unittest discover -s tests -p "test_ops_items.py"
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
LABEL = "Agent: test items"
OPS = ("item.set_color_label", "item.set_interpretation", "item.set_pixel_aspect_override", "item.set_offline",
       "item.attach_proxy", "item.detach_proxy", "bin.create_smart", "item.rename", "item.move", "item.set_in_out",
       "item.refresh_media", "item.set_scale_to_frame")
READS = ("item.info", "items.matching_path", "project.storage")
MOCK = {"staleItems": True, "attachProxy": True}  # attachProxy: the mocks let the panel call it (it has file access)
HANDLER_DEPS = "const handlerDeps = { ppro, uxp, core, timeline, projectLib, effects, exportJobs, capabilities, state, log, build };"
NO_UXP = HANDLER_DEPS.replace("ppro, uxp, ", "ppro, ")


def label(item, index):
    return {"op": "item.set_color_label", "item": item, "index": index}


def interp(item="interview.mp4", **kw):
    return dict({"op": "item.set_interpretation", "item": item}, **kw)


def harness(cmd, req, bundle=None):
    args = [NODE, str(HARNESS), cmd] + (["--bundle", str(bundle)] if bundle else [])
    p = subprocess.run(args, input=json.dumps(req), capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError(f"harness {cmd} exited {p.returncode}: {p.stdout}\n{p.stderr}")
    out = json.loads(p.stdout)
    assert out.get("ok") is True, out
    assert "violations" not in out, out["violations"]  # a stale project item lands here
    return out


def panel_batch(steps, mock_knobs=None, bundle=None, **extra):
    knobs = dict(MOCK, **(mock_knobs or {}))
    return harness("batch", dict(extra, mock=knobs, steps=[{"action": a, "params": p} for a, p in steps]), bundle)


def project_state():
    """The fake's project items and this category's own state, as JSON."""
    return json.dumps({k: fake.STATE.get(k) for k in ("items", "bins", "items_media", "items_smartBins")},
                      sort_keys=True, default=str)


def rows(data):
    return {e["name"]: e for e in data["entries"]}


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

    def apply(self, ops_list, **extra):
        return self.ok("apply_ops", dict(extra, ops=ops_list, undoLabel=LABEL))

    def info(self, item):
        return rows(self.ok("query", {"what": "item.info", "item": item}))


# ---------------------------------------------------------------- the spec

class SpecTest(unittest.TestCase):
    def test_the_variants(self):
        self.assertEqual([n for n in VARIANTS if n in OPS], list(OPS))
        self.assertEqual([n for n in QUERY["variants"] if n in READS], list(READS))
        self.assertEqual([n for n in OPS if VARIANTS[n].get("direct")], ["item.attach_proxy", "item.refresh_media"])
        self.assertFalse(any(VARIANTS[n].get("removes") for n in OPS))
        self.assertIn("CAUTION", VARIANTS["item.set_offline"]["doc"])
        self.assertIn("not an undo step", VARIANTS["item.attach_proxy"]["doc"])
        self.assertTrue(VARIANTS["item.attach_proxy"]["properties"]["proxyPath"]["localPath"])

    def test_evidence_names_a_live_case(self):
        """Every op is pending live, and the case its evidence names exists in tests/live/uxp_live.py."""
        out = subprocess.run([sys.executable, "-X", "utf8", str(UXP_LIVE), "--list"], capture_output=True, text=True,
                             encoding="utf-8", timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        cases = [line.split("  ")[0].strip() for line in out.stdout.splitlines() if line and not line.startswith(" ")]
        for name in OPS:
            with self.subTest(op=name):
                evidence = VARIANTS[name]["evidence"]
                self.assertTrue(spec.live_case(evidence), evidence)
                self.assertIn(spec.live_case(evidence), cases)
        self.assertIn("item reads: info, path, storage", cases)

    def test_param_checks(self):
        cases = [
            ({"ops": [label("a", 16)]}, ["params.ops[0].index: must be <= 15"]),
            ({"ops": [label("a", -1)]}, ["params.ops[0].index: must be >= 0"]),
            # no key at all passes the spec (inputLutId "" alone must: it clears the LUT); the panel refuses it
            ({"ops": [{"op": "item.set_interpretation", "item": "a"}]}, []),
            ({"ops": [interp("a", inputLutId="")]}, []),
            ({"ops": [interp(alphaUsage="opaque")]}, None),
            ({"ops": [interp(ignoreAlpha="yes")]}, ["params.ops[0].ignoreAlpha: expected boolean, got str"]),
            ({"ops": [{"op": "item.set_pixel_aspect_override", "item": "a", "numerator": 0, "denominator": 1}]},
             ["params.ops[0].numerator: must be >= 1"]),
            ({"ops": [{"op": "item.attach_proxy", "item": "a", "proxyPath": "\\\\server\\share\\p.mp4"}]}, None),
            ({"ops": [{"op": "bin.create_smart", "name": "S"}]}, ["params.ops[0].query: required"]),
        ]
        for params, want in cases:
            with self.subTest(params=params):
                got = spec.check_params("apply_ops", params)
                if want is None:
                    self.assertEqual(len(got), 1, got)  # an enum / localPath problem: one, whatever its wording
                else:
                    self.assertEqual(got, want)
        self.assertEqual(spec.check_params("query", {"what": "item.info"}), ["params.item: required"])
        self.assertEqual(spec.check_params("query", {"what": "project.storage", "item": "a"}), ["params.item: unknown param"])


# ---------------------------------------------------------------- the fake panel

class FakeOpsTest(FakeCase):
    def test_a_dry_run_writes_nothing(self):
        before = project_state()
        data = self.apply([label("EN/title.mov", 3), interp(fieldType="progressive"),
                           {"op": "item.set_offline", "item": "broll_city.mp4"},
                           {"op": "bin.create_smart", "name": "Smart", "query": "mp4"}], dryRun=True)
        self.assertEqual((project_state(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))
        self.assertEqual(data["results"][0]["target"], {"item": "EN/title.mov", "kind": "clip"})
        self.assertEqual(data["results"][1]["before"], {"fieldType": -1})
        self.assertNotIn("readBack", data["results"][0])

    def test_labels_on_a_clip_and_a_bin_in_one_transaction(self):
        data = self.apply([label("EN/title.mov", 3), label("CN", 11)])
        self.assertEqual((fake.TRANSACTIONS, data["verified"]), ([LABEL], True))
        self.assertEqual([r["readBack"] for r in data["results"]],
                         [{"found": True, "colorLabel": 3, "method": "ClipProjectItem#createSetColorLabelAction"},
                          {"found": True, "colorLabel": 11, "method": "FolderItem#createSetColorLabelAction"}])
        self.assertEqual(self.info("EN/title.mov")["colorLabel"]["value"], 3)
        self.assertEqual(self.info("CN")["colorLabel"]["value"], 11)
        self.assertEqual(self.info("CN/title.mov")["colorLabel"]["value"], 0)
        data = self.apply([dict(label("CN", 5), via="projectItem")])
        self.assertEqual(data["results"][0]["readBack"]["method"], "ProjectItem#createSetColorLabelAction")
        self.assertEqual(self.info("CN")["colorLabel"]["value"], 5)

    def test_interpretation(self):
        data = self.apply([interp(alphaUsage="premultiplied", fieldType="upperFirst", ignoreAlpha=False, vrLayout=2,
                                  pixelAspectRatio=2, frameRate=25, inputLutId="abc-lut")])
        rb = data["results"][0]["readBack"]
        self.assertEqual((rb["ignored"], rb["unreadable"], data["verified"]), ([], [], True))
        self.assertEqual((rb["values"]["alphaUsage"], rb["values"]["fieldType"]), ("premultiplied", "upperFirst"))
        info = self.info("interview.mp4")
        self.assertEqual(info["interpretation.frameRate"]["value"], 25)
        self.assertEqual(info["interpretation.fieldType"]["label"], "upperFirst")
        self.assertEqual(info["inputLutId"]["value"], "abc-lut")  # the item's input LUT, as set_input_lut keeps it
        items = self.ok("list_project_items", {})["items"]
        self.assertEqual(next(i for i in items if i["name"] == "interview.mp4")["inputLutId"], "abc-lut")
        self.apply([interp(inputLutId="")])
        self.assertIsNone(self.info("interview.mp4")["inputLutId"]["value"])

    def test_vr_conform_is_a_number(self):
        """setVrConform takes a number (live b72: a boolean was "Illegal Parameter type"): a boolean goes as 1 / 0."""
        self.assertEqual(self.info("interview.mp4")["interpretation.vrConform"]["value"], 0)
        data = self.apply([interp(vrConform=True)])
        self.assertEqual((data["results"][0]["readBack"]["values"]["vrConform"], data["verified"]), (1, True))
        self.apply([interp(vrConform=0)])
        self.assertEqual(self.info("interview.mp4")["interpretation.vrConform"]["value"], 0)
        for bad in ("on", -1, 0.5):
            self.fails("apply_ops", {"ops": [interp(vrConform=bad)]}, "BAD_PARAMS")

    def test_a_key_premiere_ignores_is_verify_failed(self):
        fake.STATE["items_interpretationIgnores"] = ["vrLayout"]
        reply = self.fails("apply_ops", {"ops": [interp(vrLayout=2, invertAlpha=True)], "undoLabel": LABEL},
                           "VERIFY_FAILED", "committed")
        rb = reply["data"]["results"][0]["readBack"]
        self.assertEqual((rb["ignored"], rb["values"]["invertAlpha"]), (["vrLayout"], True))

    def test_pixel_aspect_offline_and_smart_bin(self):
        data = self.apply([{"op": "item.set_pixel_aspect_override", "item": "broll_city.mp4", "numerator": 2,
                            "denominator": 1},
                           {"op": "item.set_offline", "item": "EN/title.mov"},
                           {"op": "bin.create_smart", "name": "Smart", "query": "mp4", "parent": "EN"}])
        self.assertEqual((fake.TRANSACTIONS, data["verified"]), ([LABEL], True))
        self.assertEqual(self.info("broll_city.mp4")["interpretation.pixelAspectRatio"]["value"], 2)
        self.assertTrue(self.info("EN/title.mov")["offline"]["value"])
        self.assertEqual(data["results"][2]["readBack"], {"path": "EN/Smart", "found": True, "kind": "other"})
        self.assertEqual(self.info("EN")["itemCount"]["value"], 2)
        self.fails("apply_ops", {"ops": [{"op": "item.set_offline", "item": "EN/title.mov"}]}, "PRECONDITION_FAILED")
        self.fails("apply_ops", {"ops": [{"op": "bin.create_smart", "name": "Smart", "query": "x", "parent": "EN"}]},
                   "PRECONDITION_FAILED")

    def test_proxies(self):
        op = {"op": "item.attach_proxy", "item": "broll_city.mp4", "proxyPath": __file__}
        fake.STATE["items_fileCheck"] = False  # a panel without uxp in its ops deps cannot check the file
        self.fails("apply_ops", {"ops": [op]}, "UNSUPPORTED")
        fake.STATE["items_fileCheck"] = True
        self.fails("apply_ops", {"ops": [dict(op, proxyPath=str(Path(__file__).with_name("no_such_proxy.mp4")))]},
                   "NOT_FOUND")
        self.fails("apply_ops", {"ops": [{"op": "item.detach_proxy", "item": "broll_city.mp4"}]}, "PRECONDITION_FAILED")
        data = self.apply([op])
        self.assertEqual((fake.TRANSACTIONS, data["notUndoable"], fake.LAST_CTX["sideEffects"]),
                         ([], ["item.attach_proxy"], 1))
        self.assertEqual(data["results"][0]["readBack"], {"hasProxy": True, "proxyPath": __file__})
        self.fails("apply_ops", {"ops": [op]}, "PRECONDITION_FAILED")  # already has one
        data = self.apply([{"op": "item.detach_proxy", "item": "broll_city.mp4"}])
        self.assertEqual((fake.TRANSACTIONS, data["results"][0]["readBack"]["hasProxy"]), ([LABEL], False))

    def test_refusals(self):
        before = project_state()
        for op, code in [(label("nothing.mp4", 1), "NOT_FOUND"), (label("title.mov", 1), "AMBIGUOUS"),
                         (label("/", 1), "BAD_PARAMS"), (interp("EN", fieldType="default"), "BAD_PARAMS"),
                         (interp(), "BAD_PARAMS"),
                         ({"op": "item.set_offline", "item": "CN"}, "BAD_PARAMS"),
                         ({"op": "bin.create_smart", "name": "a/b", "query": "x"}, "BAD_PARAMS"),
                         ({"op": "bin.create_smart", "name": "S", "query": "x", "parent": "XX"}, "NOT_FOUND"),
                         ({"op": "bin.create_smart", "name": "interview.mp4", "query": "x"}, "PRECONDITION_FAILED")]:
            with self.subTest(op=op):
                self.fails("apply_ops", {"ops": [op]}, code)
        reply = self.fails("apply_ops", {"ops": [interp(fieldType="default"), {
            "op": "item.set_pixel_aspect_override", "item": "interview.mp4", "numerator": 1, "denominator": 1}]},
            "BAD_PARAMS")
        self.assertIn("both set interpretation of item:clip:interview.mp4", reply["error"])
        self.assertEqual((project_state(), fake.TRANSACTIONS), (before, []))


class FakeReadsTest(FakeCase):
    def test_reads_change_nothing(self):
        before = project_state()
        data = self.ok("query", {"what": "item.info", "item": "EN/title.mov"})
        self.assertEqual((data["bin"], data["count"]), ("EN", len(data["entries"])))
        r = rows(data)
        self.assertEqual((r["kind"]["value"], r["audioChannelCount"]["value"], r["interpretation.ignoreAlpha"]["value"]),
                         ("clip", 0, True))
        self.assertTrue(all(e["status"] == "ok" for e in data["entries"]))
        self.assertEqual(rows(self.ok("query", {"what": "item.info", "item": "EN"}))["itemCount"]["value"], 1)
        got = self.ok("query", {"what": "items.matching_path", "path": "TITLE.mov"})
        self.assertEqual([e["path"] for e in got["entries"]], ["CN/title.mov", "EN/title.mov"])
        storage = rows(self.ok("query", {"what": "project.storage"}))
        self.assertEqual((storage["capture"]["label"], storage["ingestEnabled"]["value"]), ("sameAsProject", False))
        self.fails("query", {"what": "item.info", "item": "title.mov"}, "AMBIGUOUS")
        self.fails("query", {"what": "items.matching_path", "path": "x", "item": "EN"}, "BAD_PARAMS")
        self.assertEqual((project_state(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))


# ---------------------------------------------------------------- the panel (node harness) next to the fake

@unittest.skipIf(NODE is None, "node is not installed")
class PanelParityTest(FakeCase):
    """The same requests through the panel (mocks: interview.mp4 / broll_city.mp4 in the root, title.mov in bins EN
    and CN) and the fake: the same ok / code / outcome, the same per-op verified and result keys, the same
    transactions, the same item.info rows."""

    SCENARIOS = {
        "labels and interpretation": [
            ("apply_ops", {"ops": [label("EN/title.mov", 3), label("CN", 11), interp(fieldType="upperFirst")],
                           "dryRun": True}),
            ("apply_ops", {"ops": [label("EN/title.mov", 3), label("CN", 11), interp(fieldType="upperFirst")],
                           "undoLabel": LABEL}),
            ("apply_ops", {"ops": [interp(alphaUsage="straight", ignoreAlpha=False, invertAlpha=True,
                                          pixelAspectRatio=0.9, removePullDown=True, frameRate=25,
                                          inputLutId="lut-1", vrConform=True, vrLayout=1, vrHorzView=180,
                                          vrVertView=90)], "undoLabel": LABEL}),
            ("query", {"what": "item.info", "item": "interview.mp4"}),
            ("query", {"what": "item.info", "item": "CN"})],
        "par, offline, proxy, smart bin": [
            ("apply_ops", {"ops": [{"op": "item.set_pixel_aspect_override", "item": "broll_city.mp4", "numerator": 2,
                                    "denominator": 1}, {"op": "item.set_offline", "item": "EN/title.mov"},
                                   {"op": "bin.create_smart", "name": "Smart", "query": "mp4"}], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [{"op": "item.set_offline", "item": "EN/title.mov"}]}),
            ("apply_ops", {"ops": [{"op": "bin.create_smart", "name": "Smart", "query": "mp4"}]}),
            ("apply_ops", {"ops": [{"op": "item.attach_proxy", "item": "broll_city.mp4", "proxyPath": __file__}]}),
            ("apply_ops", {"ops": [{"op": "item.detach_proxy", "item": "broll_city.mp4"}]}),
            ("query", {"what": "item.info", "item": "EN/title.mov"})],
        "rename, move, in / out, refresh, scale": [
            ("apply_ops", {"ops": [{"op": "item.rename", "item": "EN/title.mov", "name": "title EN.mov"},
                                   {"op": "item.rename", "item": "CN", "name": "ZH"},
                                   {"op": "item.set_in_out", "item": "interview.mp4", "inSeconds": 1, "outSeconds": 4},
                                   {"op": "item.set_scale_to_frame", "item": "broll_city.mp4"}],
                           "dryRun": True}),
            ("apply_ops", {"ops": [{"op": "item.rename", "item": "EN/title.mov", "name": "title EN.mov"},
                                   {"op": "item.rename", "item": "CN", "name": "ZH"},
                                   {"op": "item.set_in_out", "item": "interview.mp4", "inSeconds": 1, "outSeconds": 4},
                                   {"op": "item.set_scale_to_frame", "item": "broll_city.mp4"}], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [{"op": "item.move", "item": "EN/title EN.mov", "bin": "ZH"},
                                   {"op": "item.refresh_media", "item": "interview.mp4"}], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [{"op": "item.move", "item": "ZH", "bin": "EN"}], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [{"op": "item.move", "item": "EN/ZH", "bin": "EN"}]}),
            ("apply_ops", {"ops": [{"op": "item.move", "item": "EN", "bin": "EN/ZH"}]}),
            ("apply_ops", {"ops": [{"op": "item.rename", "item": "interview.mp4", "name": "broll_city.mp4"}]}),
            ("apply_ops", {"ops": [{"op": "item.set_in_out", "item": "EN", "inSeconds": 1}]}),
            ("query", {"what": "item.info", "item": "EN/ZH/title EN.mov"})],
        "reads and refusals": [
            ("query", {"what": "items.matching_path", "path": "title"}),
            ("query", {"what": "items.matching_path", "path": "interview", "item": "EN/title.mov",
                       "ignoreSubclips": True}),
            ("query", {"what": "project.storage"}),
            ("query", {"what": "item.info", "item": "title.mov"}),
            ("query", {"what": "item.info", "item": "nothing"}),
            ("apply_ops", {"ops": [label("nothing.mp4", 1)]}),
            ("apply_ops", {"ops": [interp("EN", fieldType="default")]}),
            ("apply_ops", {"ops": [interp()]}),
            ("apply_ops", {"ops": [interp(vrConform="yes")]}),
            ("apply_ops", {"ops": [interp(vrConform=1.5)]}),
            ("apply_ops", {"ops": [interp(vrConform=2)], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [interp(inputLutId="lut-2")], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [interp(inputLutId="")], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [{"op": "bin.create_smart", "name": "S", "query": "x", "parent": "XX"}]}),
            ("apply_ops", {"ops": [{"op": "bin.create_smart", "name": "interview.mp4", "query": "x"}]}),
            ("apply_ops", {"ops": [interp(fieldType="default"), {"op": "item.set_pixel_aspect_override",
                                                                 "item": "interview.mp4", "numerator": 1,
                                                                 "denominator": 1}]})],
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
            elif "entries" in g["data"] and params["what"] != "items.matching_path":
                self.assertEqual([(e["name"], e["api"], e["status"]) for e in g["data"]["entries"]],
                                 [(e["name"], e["api"], e["status"]) for e in w["data"]["entries"]], params)
        self.assertEqual(out["transactions"], fake_tx)
        return out, want

    def test_the_panel_answers_like_the_fake(self):
        for name, steps in self.SCENARIOS.items():
            with self.subTest(scenario=name):
                self.run_both(steps)

    def test_rename_move_in_out_values(self):
        out, want = self.run_both(self.SCENARIOS["rename, move, in / out, refresh, scale"])
        no_path = lambda rb: {k: v for k, v in rb.items() if k != "mediaPath"}  # noqa: E731 (the two media folders)
        for i in (1, 2, 3):
            self.assertEqual([no_path(r["readBack"]) for r in out["replies"][i]["data"]["results"]],
                             [no_path(r["readBack"]) for r in want[i]["data"]["results"]])
        self.assertEqual(out["replies"][2]["data"]["notUndoable"], ["item.refresh_media"])
        self.assertEqual([(r.get("ok"), r.get("code")) for r in out["replies"][4:8]],
                         [(False, "PRECONDITION_FAILED"), (False, "BAD_PARAMS"), (False, "PRECONDITION_FAILED"),
                          (False, "BAD_PARAMS")])
        for r in (out["replies"][8], want[8]):  # moved into ZH, then ZH into EN
            self.assertEqual(r["data"]["entries"][0]["value"], "EN/ZH/title EN.mov")

    def test_the_values_agree(self):
        out, want = self.run_both(self.SCENARIOS["labels and interpretation"])
        for i in (1, 2):
            self.assertEqual([r["readBack"] for r in out["replies"][i]["data"]["results"]],
                             [r["readBack"] for r in want[i]["data"]["results"]])
        skip = {"id", "mediaPath", "project", "projectItem.project"}  # the two projects' own names and paths
        for i in (3, 4):
            got = {e["name"]: (e["value"], e.get("label")) for e in out["replies"][i]["data"]["entries"] if e["name"] not in skip}
            fake_rows = {e["name"]: (e["value"], e.get("label")) for e in want[i]["data"]["entries"] if e["name"] not in skip}
            self.assertEqual(got, fake_rows)
        out, want = self.run_both(self.SCENARIOS["reads and refusals"][:3])
        self.assertEqual([e["path"] for e in out["replies"][0]["data"]["entries"]],
                         [e["path"] for e in want[0]["data"]["entries"]])
        self.assertEqual(out["replies"][2]["data"]["entries"], want[2]["data"]["entries"])


@unittest.skipIf(NODE is None, "node is not installed")
class PanelTest(unittest.TestCase):
    """What only the panel shows: the mocks' Action rules, an older build, attach_proxy with file access."""

    def test_one_transaction_and_a_key_premiere_ignores(self):
        out = panel_batch([("apply_ops", {"ops": [interp(vrLayout=2, invertAlpha=True), label("CN", 4)],
                                          "undoLabel": LABEL})], {"interpretationIgnores": ["vrLayout"]})
        reply = out["replies"][0]
        self.assertEqual((reply["code"], reply["outcome"], out["transactions"]), ("VERIFY_FAILED", "committed", [LABEL]))
        rb = reply["data"]["results"][0]["readBack"]
        self.assertEqual((rb["ignored"], rb["values"]["invertAlpha"]), (["vrLayout"], True))
        self.assertTrue(reply["data"]["results"][1]["verified"])

    def test_an_older_build_refuses_and_reads_say_absent(self):
        out = harness("batch", {"scenario": "26.4", "steps": [
            {"action": "apply_ops", "params": {"ops": [interp(fieldType="default")]}},
            {"action": "apply_ops", "params": {"ops": [{"op": "item.set_offline", "item": "interview.mp4"}]}},
            {"action": "apply_ops", "params": {"ops": [{"op": "bin.create_smart", "name": "S", "query": "x"}]}},
            {"action": "query", "params": {"what": "item.info", "item": "interview.mp4"}},
            {"action": "query", "params": {"what": "project.storage"}}]})
        for reply in out["replies"][:3]:
            self.assertEqual((reply["code"], reply["outcome"]), ("UNSUPPORTED", "not_committed"), reply)
        info = rows(out["replies"][3]["data"])
        self.assertEqual((info["isStill"]["status"], info["interpretation.fieldType"]["status"]), ("absent", "absent"))
        self.assertEqual(info["interpretation.frameRate"]["status"], "ok")  # the base mock's interpretation
        self.assertTrue(all(e["status"] == "absent" for e in out["replies"][4]["data"]["entries"]))

    def test_dry_runs_and_reads_touch_nothing(self):
        out = panel_batch([("apply_ops", {"ops": [label("EN", 2), {"op": "item.set_offline", "item": "interview.mp4"},
                                                  {"op": "bin.create_smart", "name": "S", "query": "x"}],
                                          "dryRun": True}),
                           ("query", {"what": "item.info", "item": "interview.mp4"}),
                           ("query", {"what": "items.matching_path", "path": "mp4"}),
                           ("query", {"what": "project.storage"})])
        self.assertEqual((out["transactions"], out["sideEffects"]), ([], [0, 0, 0, 0]))
        self.assertFalse(rows(out["replies"][1]["data"])["offline"]["value"])
        self.assertEqual(out["replies"][2]["data"]["count"], 2)

    def test_attach_proxy_with_file_access(self):
        """main.js passes uxp to the ops modules (since 9 Dec): the panel attaches (the mocks' getEntryWithUrl finds
        real files), refuses a file that is not there, and detaches again."""
        import build_panel  # scripts/build_panel.py
        text = build_panel.build()
        self.assertIn(HANDLER_DEPS, text)
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "main.js"
            bundle.write_text(text, encoding="utf-8")
            proxy = Path(tmp) / "proxy.mp4"
            proxy.write_bytes(b"proxy")
            missing = str(Path(tmp) / "missing.mp4")
            attach = {"op": "item.attach_proxy", "item": "broll_city.mp4", "proxyPath": str(proxy)}
            out = panel_batch([("apply_ops", {"ops": [dict(attach, proxyPath=missing)]}),
                               ("apply_ops", {"ops": [attach], "dryRun": True}),
                               ("apply_ops", {"ops": [attach]}),
                               ("apply_ops", {"ops": [attach]}),
                               ("apply_ops", {"ops": [{"op": "item.detach_proxy", "item": "broll_city.mp4"}],
                                              "undoLabel": LABEL})],
                              {"attachProxy": True}, bundle=bundle)
        missing_reply, dry, done, again, detach = out["replies"]
        self.assertEqual((missing_reply["code"], missing_reply["outcome"]), ("NOT_FOUND", "not_committed"))
        self.assertTrue(dry["ok"] and dry["data"]["dryRun"], dry)
        self.assertTrue(done["ok"], done)
        self.assertEqual((done["data"]["notUndoable"], done["data"]["results"][0]["readBack"]),
                         (["item.attach_proxy"], {"hasProxy": True, "proxyPath": str(proxy)}))
        self.assertEqual((again["code"], again["outcome"]), ("PRECONDITION_FAILED", "not_committed"))
        self.assertTrue(detach["ok"], detach)
        self.assertEqual(detach["data"]["results"][0]["readBack"]["hasProxy"], False)
        self.assertEqual((out["transactions"], out["sideEffects"]), ([LABEL], [0, 0, 1, 0, 1]))


if __name__ == "__main__":
    unittest.main()
