"""set_input_lut: a project item's input LUT (Premiere's Clip > Modify > Color) from a LUT id, a name the saved
project file knows, or another item; one undo step, read back. The CLI side against the fake panel, the panel
handler through the node harness and its mocks (what Premiere itself does is api_smoke's input_lut case, live)."""

import contextlib
import gzip
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import BridgeError, fake_rpc

from ppro_bridge import cli, ops

import test_panel as panel

LUT_A = "11111111-2222-4333-8444-555555555555"
LUT_B = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
ZERO = "00000000-0000-0000-0000-000000000000"


def project_xml(*luts, streams=()) -> str:
    """A saved project's LUT entries, as Premiere 27.1 writes them (LUTAsset with the LUT inside, then the fields on
    each video stream that uses one)."""
    assets = "".join(
        f'\t<LUTAsset ObjectID="{570 + i}" ClassID="d72d54f3-d40e-486d-8784-6fe0703dbb8c" Version="1">\n'
        f"\t\t<Id>{lut_id}</Id>\n\t\t<Displayname>{name}</Displayname>\n\t\t<Filename>{file}</Filename>\n"
        f'\t\t<Blob Encoding="base64" BinaryHash="19c266da-d022-2cd2-faff-1f01000694c0">{"QUJD" * 4000}</Blob>\n'
        "\t</LUTAsset>\n" for i, (lut_id, name, file) in enumerate(luts))
    used = "".join(
        "\t<VideoStream ObjectID=\"514\" Version=\"25\">\n\t\t<InputLUTSpecified>true</InputLUTSpecified>\n"
        f"\t\t<InputLUTID>{lut_id}</InputLUTID>\n\t\t<InputLUTDisplayName>{name}</InputLUTDisplayName>\n"
        f"\t\t<InputLUTFileName>{file}</InputLUTFileName>\n\t</VideoStream>\n" for lut_id, name, file in streams)
    return '<?xml version="1.0" encoding="UTF-8" ?>\n<PremiereData Version="3">\n' + used + assets + "</PremiereData>\n"


class ProjectLutsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="ppro_lut_"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, text, packed=True, name="job.prproj"):
        path = self.dir / name
        data = text.encode("utf-8")
        path.write_bytes(gzip.compress(data) if packed else data)
        return path

    def test_reads_assets_and_stream_fields_from_a_gzipped_project(self):
        path = self.write(project_xml((LUT_A.upper(), "Camera to 709", "camera_to_709.cube"),
                                      (LUT_B, "Fish &amp; Chips", "fish &amp; chips.cube"),
                                      streams=[(LUT_A, "Camera to 709", "camera_to_709.cube"),
                                               ("{" + LUT_B + "}", "x", "x.cube")]))
        self.assertEqual(ops.project_luts(path), [  # one row per id; its LUTAsset is read before a stream's mention
            {"id": LUT_A, "name": "Camera to 709", "file": "camera_to_709.cube"},
            {"id": LUT_B, "name": "Fish & Chips", "file": "fish & chips.cube"}])
        only_streams = self.write(project_xml(streams=[("{" + LUT_B.upper() + "}", "x", "x.cube")]), name="s.prproj")
        self.assertEqual(ops.project_luts(only_streams), [{"id": LUT_B, "name": "x", "file": "x.cube"}])

    def test_plain_xml_no_luts_and_a_zero_id(self):
        self.assertEqual(ops.project_luts(self.write(project_xml(), packed=False)), [])
        path = self.write(project_xml((ZERO, "none", "none.cube"), (LUT_B, "B", "b.cube")), packed=False)
        self.assertEqual([e["id"] for e in ops.project_luts(path)], [LUT_B])

    def test_an_entry_across_a_read_boundary_is_found_once(self):
        filler = "<A>" + "x" * ((1 << 20) - 200) + "</A>\n"  # puts the entry on the first megabyte's edge
        text = project_xml((LUT_A, "Camera to 709", "camera_to_709.cube")).replace(
            '<PremiereData Version="3">\n', '<PremiereData Version="3">\n' + filler)
        self.assertEqual(ops.project_luts(self.write(text)),
                         [{"id": LUT_A, "name": "Camera to 709", "file": "camera_to_709.cube"}])


class SetInputLutTest(unittest.TestCase):
    """ops.set_input_lut against the fake panel (its demo project: interview.mp4, broll_city.mp4, EN / CN title.mov)."""

    def setUp(self):
        self.rpc, self.fake, self.calls = fake_rpc()
        self.dir = Path(tempfile.mkdtemp(prefix="ppro_lut_"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def writes(self):
        return [p for a, p in self.calls if a == "set_input_lut" and not p.get("dryRun")]

    def luts(self):
        return {(f"{i['bin']}/" if i["bin"] else "") + i["name"]: i["inputLutId"]
                for i in ops.list_project_items(self.rpc)["items"]}

    def project_file(self, *luts):
        path = self.dir / "job.prproj"
        path.write_bytes(gzip.compress(project_xml(*luts).encode("utf-8")))
        self.fake.STATE["project"]["path"] = str(path)
        return path

    def test_an_id_on_two_items_is_one_undo_step_and_read_back(self):
        r = ops.set_input_lut(self.rpc, item=["broll_city.mp4", "CN/title.mov"], lut=LUT_A.upper(), label="camera LUT")
        self.assertEqual((r["verified"], r["changed"], r["lutId"], r["undoLabel"]), (True, 2, LUT_A, "camera LUT"))
        self.assertEqual(r["items"], [{"item": "broll_city.mp4", "before": None, "changes": True, "after": LUT_A},
                                      {"item": "CN/title.mov", "before": None, "changes": True, "after": LUT_A}])
        self.assertEqual(r["lut"], {"id": LUT_A, "source": "id"})
        self.assertEqual(self.fake.TRANSACTIONS, ["camera LUT"])
        self.assertEqual(self.luts(), {"interview.mp4": None, "broll_city.mp4": LUT_A, "EN/title.mov": None,
                                       "CN/title.mov": LUT_A})
        self.assertEqual(self.writes()[0]["items"], [{"name": "broll_city.mp4", "binPath": ""},
                                                     {"name": "title.mov", "binPath": "CN"}])
        self.assertNotIn("get_project", [a for a, _ in self.calls])  # an id needs no project file

    def test_like_copies_another_items_lut_and_leaves_items_that_have_it(self):
        ops.set_input_lut(self.rpc, item="broll_city.mp4", lut=LUT_A)
        r = ops.set_input_lut(self.rpc, item=["interview.mp4", "broll_city.mp4"], like="broll_city.mp4")
        self.assertEqual((r["changed"], r["verified"]), (1, True))
        self.assertEqual(r["lut"], {"id": LUT_A, "source": "like", "like": "broll_city.mp4"})
        self.assertEqual([(i["item"], i["changes"]) for i in r["items"]],
                         [("interview.mp4", True), ("broll_city.mp4", False)])
        again = ops.set_input_lut(self.rpc, item="interview.mp4", like="broll_city.mp4")
        self.assertEqual((again["changed"], again["verified"]), (0, True))
        self.assertNotIn("undoLabel", again)
        self.assertEqual(len(self.fake.TRANSACTIONS), 2)  # the third call changed nothing: no undo step

    def test_like_an_item_without_a_lut_is_refused(self):
        with self.assertRaises(BridgeError) as cm:
            ops.set_input_lut(self.rpc, item="interview.mp4", like="broll_city.mp4")
        self.assertEqual((cm.exception.code, cm.exception.outcome), ("PRECONDITION_FAILED", "not_committed"))
        self.assertEqual([a for a, _ in self.calls if a == "set_input_lut"], [])

    def test_none_takes_it_off(self):
        ops.set_input_lut(self.rpc, item="broll_city.mp4", lut=LUT_A)
        r = ops.set_input_lut(self.rpc, item="broll_city.mp4", none=True)
        self.assertEqual((r["lutId"], r["changed"], r["verified"]), (None, 1, True))
        self.assertEqual(r["items"], [{"item": "broll_city.mp4", "before": LUT_A, "changes": True, "after": None}])
        self.assertEqual(self.writes()[-1], {"items": [{"name": "broll_city.mp4", "binPath": ""}], "none": True})
        self.assertIsNone(self.luts()["broll_city.mp4"])

    def test_dry_run_says_what_would_change_and_writes_nothing(self):
        ops.set_input_lut(self.rpc, item="broll_city.mp4", lut=LUT_A)
        r = ops.set_input_lut(self.rpc, item=["broll_city.mp4", "interview.mp4"], lut=LUT_B, dry_run=True, label="x")
        self.assertEqual((r["dryRun"], r["changed"], r["lutId"]), (True, 2, LUT_B))
        self.assertEqual(r["items"], [{"item": "broll_city.mp4", "before": LUT_A, "changes": True},
                                      {"item": "interview.mp4", "before": None, "changes": True}])
        self.assertNotIn("verified", r)
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual(self.luts()["broll_city.mp4"], LUT_A)

    def test_a_name_is_looked_up_in_the_saved_project_file(self):
        self.project_file((LUT_A, "Camera to 709", "camera_to_709.cube"), (LUT_B, "Look B", "look_b.cube"))
        for name in ("Camera to 709", "camera to 709", "camera_to_709.cube", "CAMERA_TO_709", "Camera to 709.cube"):
            with self.subTest(name=name):
                r = ops.set_input_lut(self.rpc, item="broll_city.mp4", lut=name, dry_run=True)
                self.assertEqual(r["lut"], {"id": LUT_A, "name": "Camera to 709", "file": "camera_to_709.cube",
                                            "source": "project file"})
        r = ops.set_input_lut(self.rpc, item="broll_city.mp4", lut="Look B")
        self.assertEqual((r["lutId"], r["verified"]), (LUT_B, True))

    def test_an_unknown_name_lists_what_the_project_knows(self):
        self.project_file((LUT_A, "Camera to 709", "camera_to_709.cube"))
        with self.assertRaises(BridgeError) as cm:
            ops.set_input_lut(self.rpc, item="broll_city.mp4", lut="Other look")
        e = cm.exception
        self.assertEqual((e.code, e.outcome), ("NOT_FOUND", "not_committed"))
        self.assertIn("Camera to 709", str(e))
        self.assertEqual([k["id"] for k in e.data["known"]], [LUT_A])
        self.assertIn("--like", e.hint)
        self.assertEqual([a for a, _ in self.calls if a == "set_input_lut"], [])

    def test_a_name_without_a_readable_project_file_is_refused(self):
        b = chr(92)
        cases = {"no file on disk": str(self.dir / "missing.prproj"), "never saved": "",
                 "on a share": b * 2 + "nas" + b + "jobs" + b + "job.prproj"}
        for label, path in cases.items():
            with self.subTest(case=label):
                self.fake.STATE["project"]["path"] = path
                with self.assertRaises(BridgeError) as cm:
                    ops.set_input_lut(self.rpc, item="broll_city.mp4", lut="Camera to 709")
                self.assertEqual((cm.exception.code, cm.exception.data["known"]), ("NOT_FOUND", []))
        self.assertEqual([a for a, _ in self.calls if a == "set_input_lut"], [])

    def test_two_luts_of_one_name_need_the_id(self):
        self.project_file((LUT_A, "Look", "look_v1.cube"), (LUT_B, "Look", "look_v2.cube"))
        with self.assertRaises(BridgeError) as cm:
            ops.set_input_lut(self.rpc, item="broll_city.mp4", lut="look")
        self.assertEqual(cm.exception.code, "AMBIGUOUS")
        self.assertEqual(ops.set_input_lut(self.rpc, item="broll_city.mp4", lut="look_v2", dry_run=True)["lutId"], LUT_B)

    def test_each_item_must_name_one_project_item(self):
        for kwargs, code in (({"item": "title.mov", "lut": LUT_A}, "AMBIGUOUS"),
                             ({"item": "nope.mp4", "lut": LUT_A}, "NOT_FOUND"),
                             ({"item": "broll_city.mp4", "like": "title.mov"}, "AMBIGUOUS"),
                             ({"item": [], "lut": LUT_A}, "BAD_PARAMS"),
                             ({"item": "broll_city.mp4"}, "BAD_PARAMS"),
                             ({"item": "broll_city.mp4", "lut": LUT_A, "none": True}, "BAD_PARAMS"),
                             ({"item": "broll_city.mp4", "lut": LUT_A, "like": "interview.mp4"}, "BAD_PARAMS"),
                             ({"item": "broll_city.mp4", "lut": "  "}, "BAD_PARAMS")):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(BridgeError) as cm:
                    ops.set_input_lut(self.rpc, **kwargs)
                self.assertEqual((cm.exception.code, cm.exception.outcome), (code, "not_committed"))
        self.assertEqual([a for a, _ in self.calls if a == "set_input_lut"], [])
        self.assertEqual(self.fake.TRANSACTIONS, [])

    def test_the_same_item_named_twice_is_sent_once(self):
        r = ops.set_input_lut(self.rpc, item=["broll_city.mp4", "/broll_city.mp4"], lut=LUT_A)
        self.assertEqual((r["changed"], len(r["items"])), (1, 1))

    def test_a_failed_transaction_changes_nothing(self):
        self.fake.FAIL_TRANSACTIONS.add("camera LUT")
        with self.assertRaises(BridgeError) as cm:
            ops.set_input_lut(self.rpc, item="broll_city.mp4", lut=LUT_A, label="camera LUT")
        self.assertEqual(cm.exception.code, "TRANSACTION_FAILED")
        self.assertIsNone(self.luts()["broll_city.mp4"])

    def test_the_cli_command(self):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code = cli.main(["set_input_lut", "--item", "broll_city.mp4", "--lut", LUT_A, "--dry-run"], rpc=self.rpc)
        reply = json.loads(printed.getvalue())
        self.assertEqual((code, reply["ok"], reply["data"]["dryRun"], reply["data"]["changed"]), (0, True, True, 1))
        parser = cli.build_parser(only="set_input_lut")
        for argv in (["set_input_lut", "--item", "a.mp4"],                                   # no LUT named
                     ["set_input_lut", "--item", "a.mp4", "--lut", LUT_A, "--none"],         # two of them
                     ["set_input_lut", "--lut", LUT_A]):                                     # no item
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                with contextlib.redirect_stderr(io.StringIO()):
                    parser.parse_args(argv)
        args = parser.parse_args(["set_input_lut", "--item", "a.mp4", "--item", "b.mp4", "--like", "c.mp4"])
        self.assertEqual((args.item, args.like, args.lut, args.none, args.dry_run),
                         (["a.mp4", "b.mp4"], "c.mp4", None, False, False))


@unittest.skipUnless(panel.NODE, "node is not on PATH")
class PanelSetInputLutTest(unittest.TestCase):
    """The panel's handler on the mocks (default project: interview.mp4, broll_city.mp4, EN / CN title.mov and the
    sequence's own item)."""

    BROLL = {"items": [{"name": "broll_city.mp4"}]}

    def test_set_read_back_like_another_and_clear_in_single_undo_steps(self):
        out = panel.batch([
            {"action": "list_project_items", "params": {}},
            {"action": "set_input_lut", "params": dict(self.BROLL, lutId=LUT_A, dryRun=True)},
            {"action": "set_input_lut", "params": {"items": [{"name": "broll_city.mp4"}, {"name": "title.mov", "binPath": "CN"},
                                                             {"name": "broll_city.mp4", "binPath": ""}],
                                                   "lutId": LUT_A, "undoLabel": "camera LUT"}},
            {"action": "list_project_items", "params": {}},
            {"action": "set_input_lut", "params": dict(self.BROLL, lutId=LUT_A.upper())},
            {"action": "set_input_lut", "params": dict(self.BROLL, none=True)},
            {"action": "list_project_items", "params": {}},
        ])
        first, dry, done, listed, again, cleared, end = (r["data"] if r["ok"] else self.fail(r) for r in out["replies"])
        by = lambda d: {(f"{i['bin']}/" if i["bin"] else "") + i["name"]: i.get("inputLutId", "absent")  # noqa: E731
                        for i in d["items"]}
        self.assertEqual(by(first)["broll_city.mp4"], None)
        self.assertEqual(dry, {"dryRun": True, "lutId": LUT_A, "changed": 1,
                               "items": [{"item": "broll_city.mp4", "before": None, "changes": True}]})
        self.assertEqual((done["verified"], done["changed"], done["undoLabel"]), (True, 2, "camera LUT"))
        self.assertEqual(done["items"], [{"item": "broll_city.mp4", "before": None, "changes": True, "after": LUT_A},
                                         {"item": "CN/title.mov", "before": None, "changes": True, "after": LUT_A}])
        self.assertEqual((by(listed)["broll_city.mp4"], by(listed)["CN/title.mov"], by(listed)["EN/title.mov"]),
                         (LUT_A, LUT_A, None))
        self.assertEqual((again["changed"], again["verified"], "undoLabel" in again), (0, True, False))
        self.assertEqual((cleared["lutId"], cleared["changed"], cleared["items"][0]["before"], cleared["items"][0]["after"]),
                         (None, 1, LUT_A, None))
        self.assertEqual(by(end)["broll_city.mp4"], None)
        self.assertEqual(out["transactions"], ["camera LUT", "Agent: clear the input LUT of 1 item(s)"])

    def test_refusals_change_nothing(self):
        cases = [
            ({"items": [{"name": "title.mov"}], "lutId": LUT_A}, {}, "AMBIGUOUS"),
            ({"items": [{"name": "nope.mp4"}], "lutId": LUT_A}, {}, "NOT_FOUND"),
            ({"items": [{"name": "Sequence 01"}], "lutId": LUT_A}, {}, "UNSUPPORTED"),
            (dict(self.BROLL, lutId=LUT_A), {"mock": {"noInputLut": True}}, "UNSUPPORTED"),
            (dict(self.BROLL), {}, "BAD_PARAMS"),
            (dict(self.BROLL, lutId=LUT_A, none=True), {}, "BAD_PARAMS"),
            (dict(self.BROLL, lutId="", none=False), {}, "BAD_PARAMS"),
            (dict(self.BROLL, lutId=ZERO), {}, "BAD_PARAMS"),
            ({"items": [], "none": True}, {}, "BAD_PARAMS"),
            (dict(self.BROLL, lutId=LUT_A), {"scenario": "no-project"}, "NO_PROJECT"),
        ]
        for params, extra, code in cases:
            with self.subTest(params=params, extra=extra):
                out = panel.call("set_input_lut", params, **extra)
                self.assertEqual((out["reply"]["code"], out["reply"]["outcome"]), (code, "not_committed"), out["reply"])
                self.assertEqual((out["transactions"], out["sideEffects"]), ([], 0))

    def test_a_read_back_that_disagrees_is_verify_failed_and_committed(self):
        out = panel.call("set_input_lut", dict(self.BROLL, lutId=LUT_A),
                         mock={"ignoreActions": ["createSetInputLUTIDAction"]})
        r = out["reply"]
        self.assertEqual((r["ok"], r["code"], r["outcome"]), (False, "VERIFY_FAILED", "committed"))
        self.assertEqual((r["data"]["verified"], r["data"]["items"][0]["after"]), (False, None))
        self.assertEqual(len(out["transactions"]), 1)

    def test_an_action_premiere_cannot_build_and_a_refused_transaction(self):
        out = panel.call("set_input_lut", dict(self.BROLL, lutId=LUT_A), mock={"failCreate": ["createSetInputLUTIDAction"]})
        self.assertEqual((out["reply"]["code"], out["reply"]["outcome"], out["transactions"]), ("INTERNAL", "not_committed", []))
        self.assertIn("[createSetInputLUTIDAction]", out["reply"]["error"])
        out = panel.call("set_input_lut", dict(self.BROLL, lutId=LUT_A, undoLabel="camera LUT"),
                         mock={"failTransactions": ["camera LUT"]})
        self.assertEqual(out["reply"]["code"], "TRANSACTION_FAILED")

    def test_a_build_without_the_getter_lists_items_without_the_key(self):
        d = panel.reply_ok(self, panel.call("list_project_items", {}, mock={"noInputLut": True}))
        self.assertTrue(d["items"])
        self.assertTrue(all("inputLutId" not in i for i in d["items"]))
        d = panel.reply_ok(self, panel.call("list_project_items", {}))
        rows = {i["name"]: i for i in d["items"]}
        self.assertIsNone(rows["broll_city.mp4"]["inputLutId"])
        self.assertNotIn("inputLutId", rows["Sequence 01"])  # a sequence has no input LUT to read

    def test_the_smoke_case_reads_sets_clears_and_puts_the_item_back(self):
        out = panel.batch([
            {"action": "set_input_lut", "params": dict(self.BROLL, lutId=LUT_B)},
            {"action": "api_smoke", "params": dict(panel.SMOKE_PARAMS, case="input_lut")},
            {"action": "api_smoke", "params": {"case": "input_lut", "itemName": "interview.mp4"}},
            {"action": "list_project_items", "params": {}},
        ])
        _, smoke, read_only, listed = (r["data"] if r["ok"] else self.fail(r) for r in out["replies"])
        self.assertEqual([s for s in smoke["steps"] if s["status"] != "pass"], [])
        self.assertEqual(smoke["leftovers"], [])
        apis = [s["api"] for s in smoke["steps"]]
        self.assertIn('ClipProjectItem#createSetInputLUTIDAction ("" clears)', apis)
        self.assertEqual(apis[-1], 'cleanup: input LUT of "broll_city.mp4"')
        self.assertEqual([s["status"] for s in read_only["steps"]], ["pass", "pass", "pass", "skipped", "pass"])
        self.assertEqual({i["name"]: i.get("inputLutId") for i in listed["items"]}["broll_city.mp4"], LUT_B)


if __name__ == "__main__":
    unittest.main()
