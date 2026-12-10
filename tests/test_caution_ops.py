"""Caution ops (0.8): apply_ops ops whose variant carries "caution" (they remove or redirect the user's own work, or
change Premiere itself, outside Edit > Undo) are refused by the CLI unless confirm_caution, and the MCP server
confirm-gates them (a dry run first, then the confirmed call sets confirm_caution itself)."""
import helpers  # noqa: F401  (first: points PPRO_BRIDGE_URL at a dead port)

import json
import shutil
import subprocess
import unittest
from unittest import mock

from helpers import REPO

from ppro_bridge import cli, ops, spec  # noqa: E402
from ppro_bridge.errors import BridgeError  # noqa: E402
from ppro_bridge.mcp import tools  # noqa: E402

VARIANTS = spec.action("apply_ops")["params"]["ops"]["items"]["variants"]
WORKSPACE = [{"op": "workspace.load", "id": "Editing"}]


class CautionOpsTest(unittest.TestCase):
    def test_the_caution_ops_and_their_reasons(self):
        self.assertEqual(ops.CAUTION_OPS, {"project.close", "project.save_as", "sequence.delete", "mediacache.purge",
                                           "export.batch_start", "workspace.load", "app.set_preference"})
        for name in ops.CAUTION_OPS:
            with self.subTest(op=name):
                self.assertGreater(len(VARIANTS[name]["caution"]), 20)
                self.assertTrue(VARIANTS[name].get("direct"), "a caution op runs outside the transaction")
        self.assertLessEqual(ops.CAUTION_OPS, ops.REMOVING_OPS)  # the MCP gate covers them

    def test_refused_without_confirmation_and_nothing_is_sent(self):
        sent = []
        with mock.patch.object(ops.items, "require_command"), mock.patch.object(ops.items, "check_expect_seq"):
            with self.assertRaises(BridgeError) as cm:
                ops.apply_ops(lambda a, p=None: sent.append(a), ops=WORKSPACE + [{"op": "mediacache.purge"}])
        e = cm.exception
        self.assertEqual((e.code, e.outcome), ("CONFIRM_REQUIRED", "not_committed"))
        self.assertEqual([c["op"] for c in e.data["caution"]], ["workspace.load", "mediacache.purge"])
        self.assertIn("--confirm-caution", str(e))
        self.assertEqual(sent, [])

    def test_a_dry_run_and_a_confirmed_run_are_sent(self):
        for kw in ({"dry_run": True}, {"confirm_caution": True}):
            with self.subTest(**kw):
                sent = []

                def rpc(action, params=None):
                    sent.append((action, params))
                    return {"dryRun": True, "results": []} if params["dryRun"] else \
                        {"verified": True, "results": [{"verified": True}]}

                with mock.patch.object(ops.items, "require_command"), \
                        mock.patch.object(ops.items, "check_expect_seq"):
                    ops.apply_ops(rpc, ops=WORKSPACE, **kw)
                self.assertEqual([a for a, _ in sent], ["apply_ops"])
                self.assertEqual(sent[0][1]["dryRun"], bool(kw.get("dry_run")))

    def test_other_ops_need_no_confirmation(self):
        self.assertNotIn("marker.add", ops.CAUTION_OPS)
        self.assertNotIn("marker.remove", ops.CAUTION_OPS)  # 0.7's removal: gated by the MCP server only

    def test_the_cli_flag(self):
        args = cli.build_parser().parse_args(["apply_ops", "--json", "[]", "--confirm-caution"])
        self.assertTrue(args.confirm_caution)

    def test_the_mcp_server_gates_and_confirms_them(self):
        seen = []

        def execute(tool, args, rpc, internal=None):
            seen.append((dict(args), dict(internal or {})))
            return {"ok": True, "data": {"dryRun": bool(args.get("dry_run"))}}

        with mock.patch.object(tools, "_execute", execute):
            result = tools.call_tool("apply_ops", {"json": WORKSPACE}, None)
            obj = result["structuredContent"]
            self.assertTrue(obj.get("confirmRequired"), obj)
            self.assertTrue(seen[-1][0].get("dry_run"))
            confirmed = obj["confirmCall"]["arguments"]
            self.assertIs(confirmed.get("confirm"), True)
            tools.call_tool(obj["confirmCall"]["name"], confirmed, None)
            self.assertFalse(seen[-1][0].get("dry_run"))
            self.assertIs(seen[-1][1].get("confirm_caution"), True)
        # not the caller's to pass (checked by the real _execute: nothing is sent)
        obj = tools.call_tool("apply_ops", {"json": WORKSPACE, "confirm_caution": True}, None)["structuredContent"]
        self.assertEqual((obj["code"], obj["sent"]), ("BAD_PARAMS", False))


NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed")
class DevOnlyOpsTest(unittest.TestCase):
    """Ops not proved live (variant devOnly) are refused by a release panel (build.js dev: false) before anything
    else; a dev panel runs them as before."""

    def call(self, op, dev):
        req = {"action": "apply_ops", "params": {"ops": [op], "dryRun": True}, "dev": dev}
        p = subprocess.run([NODE, str(REPO / "tests" / "panel" / "harness.js"), "call"], input=json.dumps(req),
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["reply"]

    def test_the_dev_only_ops(self):
        self.assertEqual({n for n, v in VARIANTS.items() if v.get("devOnly")},
                         {"selection.set", "selection.clear", "selection.remove", "export.sequence_area",
                          "scene.detect_edits", "project.import_ae_comps", "mediacache.purge"})

    def test_a_release_panel_refuses_them_and_a_dev_panel_does_not(self):
        op = {"op": "scene.detect_edits", "operation": "markers"}
        rel = self.call(op, False)
        self.assertEqual(rel["code"], "UNSUPPORTED")
        self.assertIn("off in a release panel", rel["error"])
        dev = self.call(op, True)
        self.assertNotIn("off in a release panel", dev.get("error", ""))
        self.assertEqual(self.call({"op": "marker.add", "atSeconds": 1, "name": "x"}, False).get("ok"), True)

    def test_transcript_status_never_calls_the_crashing_form_in_a_release_panel(self):
        """TextSegments.importFromJSON(json, callback) crashed Premiere 27.1 b72 (10 Dec 2026, twice): a release
        panel's transcript.status parse skips it; a dev panel still tries it."""
        def status(dev):
            req = {"action": "query", "params": {"what": "transcript.status", "item": "interview.mp4", "parse": True},
                   "dev": dev}
            p = subprocess.run([NODE, str(REPO / "tests" / "panel" / "harness.js"), "call"], input=json.dumps(req),
                               capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)["reply"]["data"]["entries"][0]
        rel = status(False)
        self.assertTrue(rel["parsed"])
        self.assertTrue(rel["textSegments"]["status"].startswith("off in a release panel"))
        self.assertIn("callback", status(True)["textSegments"])


if __name__ == "__main__":
    unittest.main()
