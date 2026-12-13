"""0.9: the After Effects plugin (plugin_ae/) in node against tests/ae/mock_ae.js: its shared files are in step with
the Premiere panel's, its spec is actions_ae.json's, every ae.* action checks its params, writes run in one undo
group and are read back, the frame export refuses what export_frame refuses. The live side is tests/live (AE).

    python -m unittest discover -s tests -p "test_ae_plugin.py"
"""

import helpers  # noqa: F401

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import REPO

sys.path.insert(0, str(REPO / "scripts"))
import sync_ae_shared  # noqa: E402

from ppro_bridge import spec  # noqa: E402

NODE = shutil.which("node")
RUNNER = REPO / "tests" / "ae" / "run_handlers.js"


class SharedFilesTest(unittest.TestCase):
    def test_the_shared_files_and_the_spec_are_in_step(self):
        self.assertEqual(sync_ae_shared.main(["--check"]), 0)

    def test_the_build_flag_is_one_literal(self):
        # the release export and the installer check rewrite / read exactly one `dev: true|false` (comments count)
        text = (REPO / "plugin_ae" / "lib" / "build.js").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"\bdev\s*:\s*(true|false)\b", text)), 1, text)

    def test_every_measured_api_member_is_used_or_left_out_with_a_reason(self):
        import ae_coverage  # scripts/ (on the path through sync_ae_shared's import)
        self.assertEqual(ae_coverage.main(["--check"]), 0)

    def test_every_ae_action_is_named_ae_and_has_a_handler(self):
        names = spec.ae_action_names()
        self.assertTrue(names and all(n.startswith("ae.") for n in names), names)
        lib = REPO / "plugin_ae" / "lib"
        files = [lib / "handlers_ae.js", lib / "smoke_ae.js"] + sorted(lib.glob("ops_*.js"))  # a category may add an action
        text = "".join(f.read_text(encoding="utf-8") for f in files)
        for n in names:
            self.assertIn(f'"{n}":', text, n)
        self.assertFalse(set(names) & set(spec.action_names()))

    def test_the_manifest_asks_for_localhost_only_and_never_code_from_strings(self):
        m = json.loads((REPO / "plugin_ae" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((m["id"], m["main"], m["host"][0]["app"]), ("org.pproagentbridge.ae", "main.js", "aftereffects"))
        self.assertEqual(m["requiredPermissions"]["network"]["domains"], ["ws://localhost/"])
        self.assertNotIn("allowCodeGenerationFromStrings", json.dumps(m))
        for f in (REPO / "plugin_ae").rglob("*.js"):
            src = f.read_text(encoding="utf-8")
            self.assertNotIn("new Function", src, f)
            self.assertNotRegex(src, r"\beval\(", f)

    def test_ae_actions_are_routed_to_after_effects(self):
        from ppro_bridge import transport
        self.assertEqual(transport.request_message("ae.ping", {}).get("host"), "ae")
        self.assertNotIn("host", transport.request_message("ping", {}))
        self.assertEqual(spec.kind("ae.apply_ops"), "write")
        self.assertEqual(spec.kind("ae.frame"), "read")


@unittest.skipUnless(NODE, "node not on PATH")
class CategoryModulesTest(unittest.TestCase):
    """Every op, query and action of the spec has exactly one implementation in plugin_ae, and the reverse."""

    @classmethod
    def setUpClass(cls):
        p = subprocess.run([NODE, str(REPO / "tests" / "ae" / "list_ops.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
        if p.returncode:
            raise AssertionError(p.stderr)
        cls.mods = json.loads(p.stdout)
        cls.acts = {a["name"]: a for a in json.loads((REPO / "ppro_bridge" / "actions_ae.json").read_text(encoding="utf-8"))["actions"]}

    def test_main_loads_every_category_module_in_file_name_order(self):
        main = (REPO / "plugin_ae" / "main.js").read_text(encoding="utf-8")
        listed = list(__import__("re").findall(r'require\("\./lib/(ops_[a-z_]+\.js)"\)', main))
        self.assertEqual(listed, sorted(self.mods))

    def _base_ops(self):
        # the slice's ops live in handlers_ae.js itself: "name": (p, op, planned) => ...
        text = (REPO / "plugin_ae" / "lib" / "handlers_ae.js").read_text(encoding="utf-8")
        return __import__("re").findall(r'^    "([a-z_]+\.[a-z_]+)": \(p, op, planned', text, flags=__import__("re").M)

    def test_every_op_in_the_spec_is_implemented_once_and_nothing_else(self):
        spec_ops = set(self.acts["ae.apply_ops"]["params"]["ops"]["items"]["variants"])
        impl = [n for m in self.mods.values() for n in m["ops"]] + self._base_ops()
        self.assertEqual(len(impl), len(set(impl)), "an op is defined twice")
        self.assertEqual(spec_ops, set(impl))

    def test_every_query_in_the_spec_is_implemented_once_and_nothing_else(self):
        spec_q = set(self.acts["ae.query"]["variants"])
        impl = [n for m in self.mods.values() for n in m["queries"]]
        self.assertEqual(len(impl), len(set(impl)))
        self.assertEqual(spec_q, set(impl))

    def test_module_actions_are_in_the_spec(self):
        for m in self.mods.values():
            for a in m["actions"]:
                self.assertIn(a, self.acts)
                if self.acts[a]["kind"] != "read":  # a module's write action is never an undo step: it carries a caution
                    self.assertTrue(self.acts[a].get("caution"), a)


@unittest.skipUnless(NODE, "node not on PATH")
class HandlersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        p = subprocess.run([NODE, str(RUNNER), cls.tmp.name], capture_output=True, text=True, encoding="utf-8", timeout=60)
        if p.returncode != 0:
            raise AssertionError(p.stdout + p.stderr)
        cls.out = json.loads(p.stdout)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_ping(self):
        d = self.out["ping"]["data"]
        self.assertEqual((d["pong"], d["hostInfo"]["name"]), (True, "aftereffects"))
        self.assertEqual(sorted(d["actions"]), sorted(spec.ae_action_names()))  # the runner passes every name

    def test_a_dry_run_changes_nothing(self):
        self.assertTrue(self.out["dry"]["ok"], self.out["dry"])
        self.assertEqual(self.out["itemsAfterDry"], 0)
        self.assertEqual(self.out["dry"]["data"]["dryRun"], True)

    def test_three_ops_in_one_undo_group_each_read_back(self):
        a = self.out["apply"]
        self.assertTrue(a["ok"], a)
        self.assertEqual([r["verified"] for r in a["data"]["results"]], [True, True, True])
        self.assertEqual((self.out["undo"], self.out["openGroups"]), (["Agent: test"], 0))
        layers = self.out["inspect"]["data"]["layers"]
        self.assertEqual([(l["index"], l["name"], l["type"]) for l in layers], [(1, "hi", "TextLayer"), (2, "red", "AVLayer")])

    def test_frame_export_and_its_refusals(self):
        self.assertTrue(self.out["frame"]["ok"], self.out["frame"])
        self.assertEqual(self.out["frameAgain"]["code"], "PRECONDITION_FAILED")
        self.assertEqual(self.out["framePast"]["code"], "BAD_PARAMS")
        self.assertEqual(self.out["frameNoFolder"]["code"], "NOT_FOUND")
        self.assertEqual(self.out["noTarget"]["code"], "BAD_PARAMS")

    def test_refusals_change_nothing(self):
        for key, code in (("duplicate", "PRECONDITION_FAILED"), ("missingComp", "NOT_FOUND"), ("notAComp", "BAD_PARAMS"),
                          ("badOp", "BAD_PARAMS")):
            r = self.out[key]
            self.assertEqual((r["ok"], r["code"]), (False, code), (key, r))
            if key != "badOp":
                self.assertEqual((r["outcome"], r["sideEffects"]), ("not_committed", 0), (key, r))

    def test_an_op_on_something_made_earlier_in_the_request_is_checked_when_it_runs(self):
        dry = self.out["deferDry"]
        self.assertTrue(dry["ok"], dry)
        self.assertEqual([r.get("deferred", False) for r in dry["data"]["results"]], [False, True])

    def test_a_failure_after_ops_ran_is_a_partial_commit_with_their_read_backs(self):
        r = self.out["deferTypo"]
        self.assertEqual((r["ok"], r["code"], r["outcome"], r["sideEffects"]), (False, "TRANSACTION_FAILED", "partial", 1), r)
        self.assertEqual((r["data"]["failedAt"], r["data"]["cause"]), (1, "NOT_FOUND"))
        self.assertEqual([x["op"] for x in r["data"]["results"]], ["comp.create"])
        self.assertIn("Edit > Undo", r["error"])
        self.assertEqual(self.out["groupsAfterTypo"], 0)  # the undo group is closed

    def test_without_an_earlier_creating_op_a_missing_target_is_refused_before_anything_runs(self):
        r = self.out["noCreateBefore"]
        self.assertEqual((r["ok"], r["code"], r["outcome"], r["sideEffects"]), (False, "NOT_FOUND", "not_committed", 0), r)

    def test_a_handle_names_what_an_earlier_op_made(self):
        r = self.out["handles"]
        self.assertTrue(r["ok"], r)
        h = r["data"]["handles"]["h"]
        self.assertEqual(r["data"]["results"][0]["handle"], {"name": "h", "id": h})
        self.assertEqual([x["target"]["compId"] for x in r["data"]["results"][1:]], [h, h])
        dry = self.out["handlesDry"]
        self.assertTrue(dry["ok"], dry)
        self.assertEqual([x.get("deferred", False) for x in dry["data"]["results"]], [False, True])
        listed = self.out["listDry"]
        self.assertTrue(listed["ok"], listed)
        self.assertEqual([x.get("deferred", False) for x in listed["data"]["results"]], [False, True, True])
        for key in ("handleUnknown", "handleTwice", "listUnknown"):
            r = self.out[key]
            self.assertEqual((r["ok"], r["code"], r["outcome"], r["sideEffects"]), (False, "BAD_PARAMS", "not_committed", 0), (key, r))

    def test_ops_run_in_order_and_each_is_read_back(self):
        r = self.out["inOrder"]
        self.assertTrue(r["ok"], r)
        self.assertEqual([x["verified"] for x in r["data"]["results"]], [True, True, True])
        self.assertEqual([x["readBack"]["layer"]["name"] for x in r["data"]["results"][1:]], ["one", "two"])
        self.assertEqual(r["data"]["results"][1]["target"]["comp"], "PAB C")


@unittest.skipUnless(NODE, "node not on PATH")
class RenderJobTest(unittest.TestCase):
    def test_how_a_render_job_ends(self):
        run = subprocess.run([NODE, str(REPO / "tests" / "ae" / "run_render.js")], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), {
            "done": "done", "stopped": "stopped", "stoppedBackToQueued": "stopped", "stoppedByTheUser": "stopped",
            "error": "failed", "errorWhileStopping": "failed", "neverRendered": "failed"})


class AeCommandTest(unittest.TestCase):
    """ppro ae (ppro_bridge/ae_cli.py) with a recording rpc: what it sends, and what it refuses before sending."""

    def setUp(self):
        from ppro_bridge import ae_cli
        self.ae = ae_cli.ae
        self.sent = []

    def rpc(self, reply=None):
        def call(action, params):
            self.sent.append((action, params))
            return reply if reply is not None else {"ok": True}
        return call

    def test_a_read_is_sent_as_given(self):
        self.ae(self.rpc(), name="query", what="layer", params='{"layerId": 3}')
        self.assertEqual(self.sent, [("ae.query", {"layerId": 3, "what": "layer"})])

    def test_a_caution_action_needs_confirm_caution(self):
        from ppro_bridge.errors import BridgeError
        with self.assertRaises(BridgeError) as e:
            self.ae(self.rpc(), name="purge", params={"target": "IMAGE_CACHES"})
        self.assertEqual((e.exception.code, self.sent), ("CONFIRM_REQUIRED", []))
        self.ae(self.rpc(), name="purge", params={"target": "IMAGE_CACHES"}, confirm_caution=True)
        self.assertEqual(self.sent, [("ae.purge", {"target": "IMAGE_CACHES"})])

    def test_a_caution_op_needs_confirm_caution_but_its_dry_run_does_not(self):
        from ppro_bridge.errors import BridgeError
        ops = [{"op": "project.set", "props": {"timeDisplayType": "FRAMES"}}]
        with self.assertRaises(BridgeError) as e:
            self.ae(self.rpc({"results": [{"verified": True}], "verified": True}), name="apply_ops", json=ops)
        self.assertEqual((e.exception.code, self.sent), ("CONFIRM_REQUIRED", []))
        self.ae(self.rpc({"dryRun": True}), name="apply_ops", json=ops, dry_run=True)
        self.assertEqual(self.sent, [("ae.apply_ops", {"ops": ops, "dryRun": True})])

    def test_params_are_checked_before_anything_is_sent(self):
        from ppro_bridge.errors import BridgeError
        with self.assertRaises(BridgeError) as e:
            self.ae(self.rpc(), name="apply_ops", json=[{"op": "app.quit"}])
        self.assertEqual((e.exception.code, self.sent), ("BAD_PARAMS", []))
        with self.assertRaises(BridgeError):
            self.ae(self.rpc(), name="smoke", params={"case": "enums"})  # development builds only: not a command

    def test_an_apply_that_does_not_read_back_is_verify_failed(self):
        from ppro_bridge.errors import BridgeError
        ops = [{"op": "comp.create", "name": "PAB X", "width": 10, "height": 10, "durationSeconds": 1, "frameRate": 25}]
        with self.assertRaises(BridgeError) as e:
            self.ae(self.rpc({"results": [{"verified": False}], "verified": False}), name="apply_ops", json=ops)
        self.assertEqual((e.exception.code, e.exception.outcome), ("VERIFY_FAILED", "committed"))

    def test_a_guard_needs_a_connection_that_carries_it(self):
        from ppro_bridge.errors import BridgeError
        with self.assertRaises(BridgeError) as e:
            self.ae(self.rpc(), name="ping", project_prefix="PAB_TEST")
        self.assertEqual(e.exception.code, "BAD_PARAMS")
        seen = []

        class Conn:
            def __call__(self, action, params):
                raise AssertionError("a guarded call goes through call()")

            def call(self, action, params, guard=None):
                seen.append((action, guard))
                return {"ok": True, "data": {"pong": True}}

        self.assertEqual(self.ae(Conn(), name="ping", project_prefix="PAB_TEST"), {"pong": True})
        self.assertEqual(seen, [("ae.ping", {"projectPrefix": "PAB_TEST"})])

    def test_the_mcp_gate_dry_runs_removing_and_caution_ops_only(self):
        from ppro_bridge import ae_cli
        self.assertTrue(ae_cli.removes_or_caution({"name": "apply_ops", "json": '[{"op": "layer.remove", "layerId": 1}]'}))
        self.assertTrue(ae_cli.removes_or_caution({"name": "apply_ops", "json": [{"op": "project.reduce", "keepItemIds": [1]}]}))
        self.assertFalse(ae_cli.removes_or_caution({"name": "apply_ops", "json": [{"op": "layer.add_null", "comp": "x"}]}))
        self.assertFalse(ae_cli.removes_or_caution({"name": "query", "what": "app"}))
        self.assertTrue(ae_cli.removes_or_caution({"name": "render", "params": {"items": [1]}}))

    def test_over_mcp_a_caution_action_is_refused_until_confirmed(self):
        from ppro_bridge.mcp import tools
        sent = []

        def rpc(action, params=None):
            sent.append((action, params))
            return {"jobId": "j", "started": True}

        args = {"name": "render", "params": '{"items": [1]}'}
        refused = tools.call_tool("ae", args, rpc)["structuredContent"]
        self.assertEqual((refused["code"], refused["sent"], sent), ("CONFIRM_REQUIRED", False, []), refused)
        self.assertIn("QUEUED", refused["error"])
        # a caller cannot give the CLI's flag itself: only confirm: true does
        own = tools.call_tool("ae", dict(args, confirm_caution=True), rpc)["structuredContent"]
        self.assertEqual((own["ok"], sent), (False, []), own)
        done = tools.call_tool("ae", refused["confirmCall"]["arguments"], rpc)["structuredContent"]
        self.assertTrue(done["ok"], done)
        self.assertEqual(sent, [("ae.render", {"items": [1]})])


class DevloaderAfterEffectsTest(unittest.TestCase):
    """The devloader's After Effects host (0.9): its processes, its UDT client, its plugin folder and code hash."""

    def test_after_effects_processes_are_found_in_tasklist_output(self):
        from ppro_bridge import devloader
        text = ('"AfterFX (Beta).exe","14104","Console","10","1,234,000 K"\r\n'
                '"AfterFX.exe","222","Console","10","9 K"\r\n"Adobe Premiere Pro.exe","333","Console","10","9 K"\r\n')
        self.assertEqual(devloader.parse_tasklist(text, devloader.AE_IMAGES), {14104, 222})
        self.assertEqual(devloader.parse_tasklist(text), {333})  # the default stays Premiere's

    def test_udt_clients_are_told_apart(self):
        from ppro_bridge import devloader
        self.assertTrue(devloader.is_after_effects({"appId": "aftereffects", "appVersion": "27.1.0"}))
        self.assertTrue(devloader.is_after_effects({"appId": "AEFT"}))
        self.assertFalse(devloader.is_after_effects({"appId": "premierepro"}))
        self.assertFalse(devloader.is_premiere({"appId": "aftereffects"}))

    def test_the_plugin_and_python_hash_the_same_files(self):
        from ppro_bridge import devloader, panelhash
        host = devloader.AE_HOST
        self.assertEqual(host.plugin_dir, REPO / "plugin_ae")
        self.assertEqual(host.fixed, ("main.js", "manifest.json"))
        self.assertRegex(panelhash.code_hash(host.plugin_dir, fixed=host.fixed) or "", r"^[0-9a-f]{8}$")
        self.assertIsNone(panelhash.code_hash(host.plugin_dir))  # Premiere's set needs an index.html
        js = (REPO / "plugin_ae" / "lib" / "codehash.js").read_text(encoding="utf-8")
        self.assertIn('const FIXED = ["main.js", "manifest.json"];', js)


if __name__ == "__main__":
    unittest.main()
