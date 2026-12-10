"""The project category of the generic layer (0.8): the ops item.new_adjustment_layer / item.new_transparent_video /
item.new_color_matte / project.set_ingest / project.set_scratch_disks (transaction) and project.import_sequences /
project.import_ae_comps / project.pause_growing / project.create / project.save_as / project.close (direct), and the
reads project.open_list / project.color_settings / project.views / project.settings, in the fake panel
(broker/fake_parts/project.py) and the real panel (plugin/lib/ops_project.js in node, against tests/panel/mocks.js)
side by side.

The panel runs with the mock knob newItemsMeasured (the ProjectActions argument lists measured live on 27.1 b72; the
build 72 block's guesses stay the default because test_panel.py's type-oracle tests assert them). Files are real:
every path points into a temporary folder. Nothing connects anywhere.

    python -m unittest discover -s tests -p "test_ops_project.py"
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
LABEL = "Agent: test project"
OPS = ("item.new_adjustment_layer", "item.new_transparent_video", "item.new_color_matte", "project.import_sequences",
       "project.import_ae_comps", "project.pause_growing", "project.set_ingest", "project.set_scratch_disks",
       "project.create", "project.save_as", "project.close", "project.open")
DIRECT = ["project.import_sequences", "project.import_ae_comps", "project.pause_growing", "project.create",
          "project.save_as", "project.close", "project.open"]
READS = ("project.open_list", "project.color_settings", "project.views", "project.settings")
MOCK = {"newItemsMeasured": True}
GUID = "6a9c2f4e-1b3d-4e5f-8a7b-9c0d1e2f3a4b"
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
    """The fake's project items, sequences and this category's own state, as JSON."""
    keys = ("project", "items", "otherSequences", "project_others", "project_ingest", "project_scratch",
            "project_growingPaused", "project_closed")
    return json.dumps({k: fake.STATE.get(k) for k in keys}, sort_keys=True, default=str)


class Files:
    """A temporary folder with a source .prproj, an .aep, a free folder and paths that do not exist."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.prproj = self.dir / "source.prproj"
        self.prproj.write_bytes(b"not really gzip")
        self.aep = self.dir / "comps.aep"
        self.aep.write_bytes(b"aep")
        self.folder = self.dir / "scratch"
        self.folder.mkdir()
        self.new = str(self.dir / "new.prproj")
        self.renamed = str(self.dir / "renamed.prproj")
        self.missing = str(self.dir / "missing.prproj")
        self.no_folder = str(self.dir / "nofolder" / "x.prproj")

    def close(self):
        self.tmp.cleanup()


class FakeCase(unittest.TestCase):
    def setUp(self):
        fake.reset()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("PPRO_FAKE_")]:
            del os.environ[key]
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
        self.assertEqual([n for n in OPS if VARIANTS[n].get("direct")], DIRECT)
        self.assertEqual([n for n in OPS if VARIANTS[n].get("removes")], ["project.close"])
        for n in DIRECT:
            self.assertIn("not an undo step", VARIANTS[n]["doc"], n)
        self.assertIn("CAUTION", VARIANTS["project.close"]["doc"])
        self.assertIn("LOST", VARIANTS["project.close"]["doc"])
        self.assertIn("NEW file", VARIANTS["project.save_as"]["doc"])
        for n, key, ext in [("project.import_sequences", "projectPath", [".prproj"]), ("project.create", "path", [".prproj"]),
                            ("project.save_as", "path", [".prproj"]), ("project.import_ae_comps", "aepPath", [".aep", ".aepx"])]:
            self.assertTrue(VARIANTS[n]["properties"][key]["localPath"], n)
            self.assertEqual(VARIANTS[n]["properties"][key]["extensions"], ext, n)

    def test_evidence_names_a_live_case(self):
        out = subprocess.run([sys.executable, "-X", "utf8", str(UXP_LIVE), "--list"], capture_output=True, text=True,
                             encoding="utf-8", timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        heads = [line for line in out.stdout.splitlines() if line and not line.startswith(" ")]

        def listed(case_name):  # a case line: its name, then spaces, then write / read (long names run on)
            return any(line.startswith(case_name + " ") for line in heads)

        for name in OPS:
            with self.subTest(op=name):
                evidence = VARIANTS[name]["evidence"]
                self.assertTrue(spec.live_case(evidence), evidence)
                self.assertTrue(listed(spec.live_case(evidence)), evidence)
        self.assertTrue(listed("project reads: open list, colour, views, settings"))

    def test_param_checks(self):
        cases = [
            ({"ops": [{"op": "item.new_color_matte"}]}, ["params.ops[0].color: required"]),
            ({"ops": [{"op": "project.import_sequences", "projectPath": "a.prproj", "sequences": []}]},
             ["params.ops[0].sequences: needs at least 1 item(s)"]),
            ({"ops": [{"op": "project.import_sequences", "projectPath": "a.txt", "sequences": [GUID]}]}, None),
            ({"ops": [{"op": "project.import_ae_comps", "aepPath": "a.mov"}]}, None),
            ({"ops": [{"op": "project.pause_growing"}]}, ["params.ops[0].pause: required"]),
            ({"ops": [{"op": "project.set_scratch_disks"}]}, None),
            ({"ops": [{"op": "project.close"}]}, ["params.ops[0].project: required"]),
            ({"ops": [{"op": "project.create", "path": "\\\\server\\share\\a.prproj"}]}, None),
            ({"ops": [{"op": "project.save_as", "project": "p", "path": "b.prproj", "overwrite": "yes"}]},
             ["params.ops[0].overwrite: expected boolean, got str"]),
            ({"ops": [{"op": "project.save_as", "path": "b.prproj"}]}, ["params.ops[0].project: required"]),
        ]
        for params, want in cases:
            with self.subTest(params=params):
                got = spec.check_params("apply_ops", params)
                if want is None:
                    self.assertEqual(len(got), 1, got)
                else:
                    self.assertEqual(got, want)
        self.assertEqual(spec.check_params("query", {"what": "project.views", "x": 1}), ["params.x: unknown param"])


# ---------------------------------------------------------------- the fake panel

class FakeOpsTest(FakeCase):
    def test_a_dry_run_writes_nothing(self):
        f = self.files
        before = state()
        data = self.apply([{"op": "item.new_adjustment_layer"}, {"op": "project.set_ingest", "enabled": True},
                           {"op": "project.set_scratch_disks", "capture": "myDocuments"},
                           {"op": "project.create", "path": f.new}, {"op": "project.pause_growing", "pause": True}],
                          dryRun=True)
        self.assertEqual((state(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))
        self.assertEqual(data["notUndoable"], ["project.create", "project.pause_growing"])
        self.assertNotIn("readBack", data["results"][0])
        self.assertFalse(os.path.exists(f.new))

    def test_new_items(self):
        for op, name in [("item.new_adjustment_layer", "Adjustment Layer"), ("item.new_transparent_video", "Transparent Video")]:
            data = self.apply([{"op": op}])
            self.assertEqual(data["results"][0]["readBack"]["created"], {"path": name, "name": name, "kind": "clip", "bin": ""})
        data = self.apply([{"op": "item.new_color_matte", "color": "#FF8000"}])
        self.assertEqual(data["results"][0]["after"]["color"], [1.0, 0.502, 0.0, 1.0])
        self.assertEqual(fake.TRANSACTIONS, [LABEL] * 3)
        self.assertIn("Color Matte", [i["name"] for i in self.ok("list_project_items", {})["items"]])
        reply = self.fails("apply_ops", {"ops": [{"op": "item.new_adjustment_layer"}, {"op": "item.new_transparent_video"}]},
                           "BAD_PARAMS")
        self.assertIn("project:items", reply["error"])
        for op, code in [({"op": "item.new_adjustment_layer", "name": "Adj"}, "UNSUPPORTED"),
                         ({"op": "item.new_transparent_video", "bin": "EN"}, "UNSUPPORTED"),
                         ({"op": "item.new_color_matte", "color": [1, 0]}, "BAD_PARAMS"),
                         ({"op": "item.new_color_matte", "color": [2, 0, 0]}, "BAD_PARAMS"),
                         ({"op": "item.new_color_matte", "color": "red"}, "BAD_PARAMS")]:
            with self.subTest(op=op):
                self.refuse(op, code)

    def test_import_sequences(self):
        f = self.files
        op = {"op": "project.import_sequences", "projectPath": str(f.prproj), "sequences": [GUID]}
        fake.STATE["project_fileCheck"] = False
        self.refuse(op, "UNSUPPORTED")
        fake.STATE["project_fileCheck"] = True
        before = state()
        for bad_op, code in [(dict(op, projectPath=f.missing), "NOT_FOUND"),
                             (dict(op, projectPath=fake.STATE["project"]["path"]), "PRECONDITION_FAILED"),
                             (dict(op, sequences=["Sequence 01"]), "BAD_PARAMS"),
                             (dict(op, sequences=[GUID, GUID]), "BAD_PARAMS")]:
            with self.subTest(op=bad_op):
                self.refuse(bad_op, code)
        self.assertEqual(state(), before)
        data = self.apply([op])
        self.assertEqual((fake.TRANSACTIONS, data["notUndoable"]), ([], ["project.import_sequences"]))
        rb = data["results"][0]["readBack"]
        self.assertEqual((len(rb["newSequences"]), rb["sequenceCount"]["after"] - rb["sequenceCount"]["before"]), (1, 1))
        guid = rb["newSequences"][0]["guid"]
        self.apply([{"op": "sequence.delete", "sequence": guid}])
        self.assertEqual([s["guid"] for s in self.ok("list_sequences", {})["sequences"]], ["fake-sequence-guid"])
        # a name resolves when the source project is open
        fake.STATE["project_others"] = [{"name": "source.prproj", "path": str(f.prproj), "guid": "src",
                                         "sequences": [{"name": "Edit", "guid": GUID}]}]
        data = self.apply([dict(op, sequences=["Edit"])])
        self.assertEqual(data["results"][0]["target"]["sequences"], [GUID])
        self.refuse(dict(op, sequences=["Nope"]), "NOT_FOUND")

    def test_import_ae_comps(self):
        f = self.files
        op = {"op": "project.import_ae_comps", "aepPath": str(f.aep), "comps": ["Title", "Lower third"], "bin": "EN"}
        self.refuse(dict(op, bin="XX"), "NOT_FOUND")
        self.refuse(dict(op, aepPath=str(f.dir / "no.aep")), "NOT_FOUND")
        self.refuse(dict(op, comps=["A", "A"]), "BAD_PARAMS")
        fake.STATE["project_aeInstalled"] = False
        self.refuse(op, "PRECONDITION_FAILED")
        fake.STATE["project_aeInstalled"] = True
        data = self.apply([op])
        self.assertEqual([i["path"] for i in data["results"][0]["readBack"]["newItems"]], ["EN/Title", "EN/Lower third"])
        data = self.apply([{"op": "project.import_ae_comps", "aepPath": str(f.aep)}])
        self.assertEqual(data["results"][0]["target"]["comps"], "all")

    def test_pause_growing(self):
        data = self.apply([{"op": "project.pause_growing", "pause": True}])
        self.assertEqual((data["notUndoable"], fake.STATE["project_growingPaused"]), (["project.pause_growing"], True))
        self.assertIn("no getter", data["results"][0]["readBack"]["note"])

    def test_settings(self):
        f = self.files
        data = self.apply([{"op": "project.set_ingest", "enabled": True},
                           {"op": "project.set_scratch_disks", "capture": "myDocuments", "videoPreview": str(f.folder)}])
        self.assertEqual((fake.TRANSACTIONS, data["verified"]), ([LABEL], True))
        self.assertEqual(data["results"][1]["before"], {"capture": "sameAsProject", "videoPreview": "sameAsProject"})
        got = rows(self.ok("query", {"what": "project.settings"}))
        self.assertEqual((got["project.ingestEnabled"]["value"], got["project.scratch.capture"]["label"],
                          got["project.scratch.videoPreview"]["value"]), (True, "myDocuments", str(f.folder)))
        self.refuse({"op": "project.set_scratch_disks", "capture": str(f.dir / "none")}, "NOT_FOUND")
        self.refuse({"op": "project.set_scratch_disks", "capture": ""}, "BAD_PARAMS")
        fake.STATE["project_scratchPathsIgnored"] = True
        reply = self.fails("apply_ops", {"ops": [{"op": "project.set_scratch_disks", "audioPreview": str(f.folder)}],
                                         "undoLabel": LABEL}, "VERIFY_FAILED", "committed")
        self.assertEqual(reply["data"]["results"][0]["readBack"]["ignored"], ["audioPreview"])
        fake.STATE["project_fileCheck"] = False
        self.refuse({"op": "project.set_scratch_disks", "capture": str(f.folder)}, "UNSUPPORTED")
        self.apply([{"op": "project.set_scratch_disks", "capture": "sameAsProject"}])  # constants need no file check

    def test_create_save_as_close(self):
        f = self.files
        active = dict(fake.STATE["project"])
        self.refuse({"op": "project.create", "path": str(f.prproj)}, "PRECONDITION_FAILED")
        self.refuse({"op": "project.create", "path": f.no_folder}, "NOT_FOUND")
        data = self.apply([{"op": "project.create", "path": f.new}])
        rb = data["results"][0]["readBack"]
        self.assertEqual((rb["created"]["path"], rb["active"]["guid"], data["notUndoable"]),
                         (f.new, active["guid"], ["project.create"]))
        self.assertEqual(self.ok("query", {"what": "project.open_list"})["count"], 2)
        self.refuse({"op": "project.save_as", "project": f.new, "path": str(f.prproj)}, "PRECONDITION_FAILED")
        self.refuse({"op": "project.save_as", "project": f.new, "path": active["path"]}, "PRECONDITION_FAILED")
        self.refuse({"op": "project.save_as", "project": f.new, "path": f.new}, "BAD_PARAMS")
        self.refuse({"op": "project.save_as", "project": "nothing", "path": f.renamed}, "NOT_FOUND")
        data = self.apply([{"op": "project.save_as", "project": f.new, "path": f.renamed}])
        self.assertEqual(data["results"][0]["readBack"]["project"]["path"], f.renamed)
        self.refuse({"op": "project.close", "project": active["guid"]}, "PRECONDITION_FAILED")  # the active one
        data = self.apply([{"op": "project.close", "project": f.renamed}])
        self.assertEqual((data["results"][0]["readBack"]["closed"], data["results"][0]["readBack"]["open"]), (True, 1))
        self.assertEqual(data["results"][0]["after"]["promptIfDirty"], False)
        self.refuse({"op": "project.close", "project": active["guid"], "allowActive": True}, "PRECONDITION_FAILED")
        self.assertEqual(fake.STATE["project"], active)
        self.assertEqual(fake.TRANSACTIONS, [])

    def test_open_a_saved_project_and_keep_the_active_one(self):
        f = self.files
        before = dict(fake.STATE["project"])
        self.refuse({"op": "project.open", "path": f.missing}, "NOT_FOUND")
        self.refuse({"op": "project.open", "path": str(f.aep)}, "BAD_PARAMS")
        data = self.apply([{"op": "project.create", "path": f.new}])
        self.refuse({"op": "project.open", "path": f.new}, "NOT_FOUND")  # not saved yet: no file
        data = self.apply([{"op": "project.close", "project": f.new, "save": True}])
        self.assertTrue(Path(f.new).is_file())
        data = self.apply([{"op": "project.open", "path": f.new}])
        rb = data["results"][0]["readBack"]
        self.assertEqual((rb["opened"]["path"], rb["active"]["guid"], data["notUndoable"]),
                         (f.new, before["guid"], ["project.open"]))
        self.assertTrue(rb["options"] and not any(rb["options"].values()))
        self.refuse({"op": "project.open", "path": f.new}, "PRECONDITION_FAILED")  # open already
        self.apply([{"op": "project.close", "project": f.new}])
        self.assertEqual(fake.STATE["project"], before)

    def test_create_open_and_close_the_active_one(self):
        f = self.files
        before = dict(fake.STATE["project"])
        data = self.apply([{"op": "project.create", "path": f.new, "open": True}])
        self.assertEqual(data["results"][0]["readBack"]["active"]["path"], f.new)
        data = self.apply([{"op": "project.close", "project": f.new, "allowActive": True, "save": True}])
        rb = data["results"][0]["readBack"]
        self.assertEqual((rb["closed"], rb["saved"], rb["active"]["guid"]), (True, True, before["guid"]))
        self.assertEqual(fake.STATE["project"]["guid"], before["guid"])


class FakeReadsTest(FakeCase):
    def test_reads_change_nothing(self):
        before = state()
        fake.STATE["project_selection"] = ["EN/title.mov"]
        fake.STATE["project_production"] = {"name": "Prod", "path": "/fake/prod"}
        lst = self.ok("query", {"what": "project.open_list"})
        self.assertEqual(lst["entries"][0]["isActive"], True)
        self.assertEqual(rows(self.ok("query", {"what": "project.color_settings"}))["graphicsWhiteLuminance"]["value"], 100)
        views = self.ok("query", {"what": "project.views"})
        self.assertEqual(views["entries"][0]["selection"], [{"name": "title.mov", "kind": "clip", "path": "EN/title.mov"}])
        s = rows(self.ok("query", {"what": "project.settings"}))
        self.assertEqual((s["isProject"]["value"], s["production"]["value"]["name"], s["production.scratch.capture"]["label"]),
                         (True, "Prod", "sameAsProject"))
        del fake.STATE["project_selection"], fake.STATE["project_production"]
        self.assertEqual((state(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))


# ---------------------------------------------------------------- the panel (node harness) next to the fake

@unittest.skipIf(NODE is None, "node is not installed")
class PanelParityTest(FakeCase):
    """The same requests through the panel and the fake: the same ok / code / outcome, the same per-op verified and
    result keys, the same transactions, the same read rows."""

    def scenarios(self):
        f = self.files
        imp = {"op": "project.import_sequences", "projectPath": str(f.prproj), "sequences": [GUID]}
        ae = {"op": "project.import_ae_comps", "aepPath": str(f.aep), "comps": ["Title"], "bin": "EN"}
        return {
            "new items": [
                ("apply_ops", {"ops": [{"op": "item.new_adjustment_layer"}], "dryRun": True}),
                ("apply_ops", {"ops": [{"op": "item.new_adjustment_layer"}], "undoLabel": LABEL}),
                ("apply_ops", {"ops": [{"op": "item.new_transparent_video"}], "undoLabel": LABEL}),
                ("apply_ops", {"ops": [{"op": "item.new_color_matte", "color": [0.2, 0.4, 0.6]}], "undoLabel": LABEL}),
                ("apply_ops", {"ops": [{"op": "item.new_adjustment_layer"}, {"op": "item.new_color_matte", "color": "#000000"}]}),
                ("apply_ops", {"ops": [{"op": "item.new_adjustment_layer", "bin": "EN"}]}),
                ("apply_ops", {"ops": [{"op": "item.new_color_matte", "color": "blue"}]})],
            "imports and growing": [
                ("apply_ops", {"ops": [imp], "dryRun": True}),
                ("apply_ops", {"ops": [imp]}),
                ("apply_ops", {"ops": [dict(imp, projectPath=f.missing)]}),
                ("apply_ops", {"ops": [dict(imp, sequences=["Sequence 01"])]}),
                ("apply_ops", {"ops": [ae]}),
                ("apply_ops", {"ops": [dict(ae, bin="XX")]}),
                ("apply_ops", {"ops": [{"op": "project.import_ae_comps", "aepPath": str(f.aep)}]}),
                ("apply_ops", {"ops": [{"op": "project.pause_growing", "pause": False}]})],
            "settings": [
                ("query", {"what": "project.settings"}),
                # a dry run calls no setter (the scratch disk settings object is the project's live one, b72)
                ("apply_ops", {"ops": [{"op": "project.set_ingest", "enabled": True},
                                       {"op": "project.set_scratch_disks", "cclLibraries": "myDocuments"}],
                               "dryRun": True}),
                ("query", {"what": "project.settings"}),
                ("apply_ops", {"ops": [{"op": "project.set_ingest", "enabled": True},
                                       {"op": "project.set_scratch_disks", "cclLibraries": "myDocuments",
                                        "capsuleMedia": str(f.folder)}], "undoLabel": LABEL}),
                ("query", {"what": "project.settings"}),
                ("apply_ops", {"ops": [{"op": "project.set_scratch_disks", "capture": str(f.dir / "none")}]}),
                ("apply_ops", {"ops": [{"op": "project.set_ingest", "enabled": False},
                                       {"op": "project.set_scratch_disks", "cclLibraries": "sameAsProject",
                                        "capsuleMedia": "sameAsProject"}], "undoLabel": LABEL})],
            "project files": [
                ("apply_ops", {"ops": [{"op": "project.create", "path": f.new}], "dryRun": True}),
                ("apply_ops", {"ops": [{"op": "project.create", "path": f.new}]}),
                ("query", {"what": "project.open_list"}),
                ("apply_ops", {"ops": [{"op": "project.create", "path": str(f.prproj)}]}),
                ("apply_ops", {"ops": [{"op": "project.save_as", "project": f.new, "path": str(f.prproj)}]}),
                ("apply_ops", {"ops": [{"op": "project.save_as", "project": f.new, "path": f.renamed}]}),
                ("apply_ops", {"ops": [{"op": "project.close", "project": f.renamed}], "dryRun": True}),
                ("apply_ops", {"ops": [{"op": "project.close", "project": f.renamed}]}),
                ("apply_ops", {"ops": [{"op": "project.close", "project": f.renamed}]}),
                ("query", {"what": "project.open_list"})],
            "reads": [
                ("query", {"what": "project.open_list"}),
                ("query", {"what": "project.color_settings"}),
                ("query", {"what": "project.views"})],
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
            elif params["what"] in ("project.color_settings", "project.settings"):
                self.assertEqual([(e["name"], e["api"], e["status"], e.get("label")) for e in g["data"]["entries"]],
                                 [(e["name"], e["api"], e["status"], e.get("label")) for e in w["data"]["entries"]], params)
            else:
                self.assertEqual([set(e) for e in g["data"]["entries"]], [set(e) for e in w["data"]["entries"]], params)
        self.assertEqual(out["transactions"], fake_tx)
        return out, want

    def test_the_panel_answers_like_the_fake(self):
        for name, steps in self.scenarios().items():
            with self.subTest(scenario=name):
                self.run_both(steps)

    def test_the_values_agree(self):
        out, want = self.run_both(self.scenarios()["new items"][1:4])
        self.assertEqual([r["data"]["results"][0]["readBack"]["created"]["name"] for r in out["replies"]],
                         ["Adjustment Layer", "Transparent Video", "Color Matte"])
        self.assertEqual([r["data"]["results"][0]["readBack"] for r in out["replies"]],
                         [r["data"]["results"][0]["readBack"] for r in want])
        out, want = self.run_both(self.scenarios()["settings"])
        def rows(r):  # the two sequences' own guids aside (harness / fake)
            return [(e["name"], {k: v for k, v in e["value"].items() if k != "guid"} if e["name"] == "getSequence"
                     else e["value"]) for e in r["data"]["entries"][2:]]
        for i in (0, 2):
            self.assertEqual(rows(out["replies"][i]), rows(want[i]))
            self.assertIs(next(e for e in out["replies"][i]["data"]["entries"] if e["name"] == "getSequence")
                          ["value"]["sameAsActive"], True)


@unittest.skipIf(NODE is None, "node is not installed")
class PanelTest(unittest.TestCase):
    """What only the panel shows: an older build, a panel without file access, Premiere switching projects, the
    measured argument lists, the selection read."""

    def setUp(self):
        self.files = Files()
        self.addCleanup(self.files.close)

    def test_an_older_build_refuses_and_reads_say_absent(self):
        f = self.files
        ops = [{"op": "item.new_adjustment_layer"}, {"op": "project.set_ingest", "enabled": True},
               {"op": "project.pause_growing", "pause": True}, {"op": "project.create", "path": f.new},
               {"op": "project.import_sequences", "projectPath": str(f.prproj), "sequences": [GUID]}]
        out = harness("batch", {"scenario": "26.4", "steps": [{"action": "apply_ops", "params": {"ops": [o]}} for o in ops]
                                + [{"action": "query", "params": {"what": w}} for w in READS]})
        for reply in out["replies"][:len(ops)] + out["replies"][len(ops):len(ops) + 1] + out["replies"][len(ops) + 2:len(ops) + 3]:
            self.assertEqual((reply["code"], reply["outcome"]), ("UNSUPPORTED", "not_committed"), reply)
        colour = out["replies"][len(ops) + 1]["data"]
        self.assertEqual(colour["entries"][0]["status"], "absent")
        settings = rows(out["replies"][len(ops) + 3]["data"])
        self.assertEqual((settings["isProject"]["status"], settings["production"]["status"]), ("absent", "absent"))
        self.assertEqual(out["transactions"], [])

    def test_without_file_access_nothing_touches_a_file(self):
        import build_panel  # scripts/build_panel.py
        text = build_panel.build()
        self.assertIn(HANDLER_DEPS, text)
        f = self.files
        bundle = f.dir / "main.js"
        bundle.write_text(text.replace(HANDLER_DEPS, NO_UXP), encoding="utf-8")
        ops = [{"op": "project.import_sequences", "projectPath": str(f.prproj), "sequences": [GUID]},
               {"op": "project.import_ae_comps", "aepPath": str(f.aep)}, {"op": "project.create", "path": f.new},
               {"op": "project.save_as", "project": "PAB_TEST_harness", "path": f.renamed}, {"op": "project.set_scratch_disks", "capture": str(f.folder)}]
        out = panel_batch([("apply_ops", {"ops": [o]}) for o in ops], bundle=bundle)
        for reply in out["replies"]:
            self.assertEqual((reply["code"], reply["outcome"]), ("UNSUPPORTED", "not_committed"), reply)
        self.assertEqual(out["sideEffects"], [0] * len(ops))

    def test_the_guessed_argument_lists_are_not_the_measured_ones(self):
        """Without the knob the build 72 block's guesses stand: (Sequence, string) is not (project)."""
        out = harness("batch", {"steps": [{"action": "apply_ops", "params": {"ops": [{"op": "item.new_adjustment_layer"}]}}]})
        reply = out["replies"][0]
        self.assertEqual((reply["ok"], reply["outcome"]), (False, "not_committed"), reply)
        self.assertIn("Illegal Parameter type", reply["error"])

    def test_a_new_project_made_active_is_put_back(self):
        f = self.files
        out = panel_batch([("apply_ops", {"ops": [{"op": "project.create", "path": f.new}]}),
                           ("query", {"what": "project.open_list"}),
                           ("apply_ops", {"ops": [{"op": "project.create", "path": f.renamed, "open": True}]})],
                          {"projectCreateActivates": True})
        rb = out["replies"][0]["data"]["results"][0]["readBack"]
        self.assertEqual((rb["activeChangedByPremiere"], rb["activeRestored"], rb["active"]["name"]),
                         (True, True, "PAB_TEST_harness"))
        self.assertEqual([e["isActive"] for e in out["replies"][1]["data"]["entries"]], [True, False])
        rb = out["replies"][2]["data"]["results"][0]["readBack"]
        self.assertEqual((rb["active"]["path"], out["replies"][2]["data"]["verified"]), (f.renamed, True))

    def test_closing_the_harness_project_needs_allow_active(self):
        f = self.files
        out = panel_batch([("apply_ops", {"ops": [{"op": "project.close", "project": "PAB_TEST_harness"}]}),
                           ("apply_ops", {"ops": [{"op": "project.close", "project": "PAB_TEST_harness",
                                                   "allowActive": True}]}),
                           ("apply_ops", {"ops": [{"op": "project.create", "path": f.new}]}),
                           ("apply_ops", {"ops": [{"op": "project.close", "project": "PAB_TEST_harness"}]})])
        only, also_only, made, active = out["replies"]
        self.assertEqual((only["code"], also_only["code"]), ("PRECONDITION_FAILED", "PRECONDITION_FAILED"))
        self.assertIn("only open project", only["error"])
        self.assertTrue(made["ok"], made)
        self.assertEqual(active["code"], "PRECONDITION_FAILED")
        self.assertIn("allowActive", active["error"])

    def test_import_failing_and_a_selection(self):
        f = self.files
        out = panel_batch([("apply_ops", {"ops": [{"op": "project.import_sequences", "projectPath": str(f.prproj),
                                                   "sequences": [GUID]}]}),
                           ("query", {"what": "project.views"}),
                           ("apply_ops", {"ops": [{"op": "project.import_ae_comps", "aepPath": str(f.aep)}]})],
                          {"importSequencesFails": True, "projectSelection": ["interview.mp4"], "noAE": True})
        failed, views, ae = out["replies"]
        self.assertEqual((failed["code"], failed["outcome"]), ("TRANSACTION_FAILED", "unknown"))  # the code's own default
        self.assertEqual(views["data"]["entries"][0]["selection"], [{"name": "interview.mp4", "kind": "clip",
                                                                     "path": "interview.mp4"}])
        self.assertEqual((ae["code"], ae["outcome"]), ("PRECONDITION_FAILED", "not_committed"))


if __name__ == "__main__":
    unittest.main()
