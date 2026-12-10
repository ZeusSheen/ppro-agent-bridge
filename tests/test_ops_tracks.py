"""The tracks category of the generic layer (0.8): the ops track.set_locked / track.set_targeted / track.set_muted /
track.set_name and the reads tracks.state / captions.items / clips.flags, in the fake panel (broker/fake_parts/tracks.py)
and the real panel (plugin/lib/ops_tracks.js in node, against tests/panel/mocks.js) side by side.

The panel runs with the mock knob staleTracks: a track object fetched before a transaction throws after it, as on
Premiere 27.1 build 72, so a read-back (or a direct call) that reuses the plan's track fails here. Nothing connects
anywhere.

    python -m unittest discover -s tests -p "test_ops_tracks.py"
"""

import helpers  # noqa: F401  (first: points PPRO_BRIDGE_URL at a dead port, so nothing here can reach 8017)

import copy
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from helpers import REPO

for _p in (REPO, REPO / "broker"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ppro_bridge import spec  # noqa: E402

import fake_panel as fake  # noqa: E402

HARNESS = REPO / "tests" / "panel" / "harness.js"
MOCKS = REPO / "tests" / "panel" / "mocks.js"
UXP_LIVE = REPO / "tests" / "live" / "uxp_live.py"
NODE = shutil.which("node")
VARIANTS = spec.action("apply_ops")["params"]["ops"]["items"]["variants"]
QUERY = spec.action("query")
LABEL = "Agent: test tracks"
OPS = ("track.set_locked", "track.set_targeted", "track.set_muted", "track.set_name")
READS = ("tracks.state", "captions.items", "clips.flags")
# The fake's default caption track, given to the panel's mocks too; staleTracks: stale track objects throw.
CAPTIONS = [{"name": "Subtitle 1", "items": [[1.0, 3.0], [3.5, 6.0]]}]
MOCK = {"staleTracks": True, "captionTracks": CAPTIONS}
# The mocks' V2 b-roll (10-15 s, source 2-7 s), which the fake's default timeline lacks: added to the fake so the two
# timelines are the same.
BROLL = {"name": "broll_city.mp4", "start": 10.0, "end": 15.0, "inPoint": 2.0, "outPoint": 7.0, "scale": 100.0}


def seed_fake():
    fake.reset()
    fake.STATE["video"][1].append(copy.deepcopy(BROLL))


def harness(cmd, req):
    p = subprocess.run([NODE, str(HARNESS), cmd], input=json.dumps(req), capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError(f"harness {cmd} exited {p.returncode}: {p.stdout}\n{p.stderr}")
    out = json.loads(p.stdout)
    assert out.get("ok") is True, out
    assert "violations" not in out, out["violations"]  # a stale track object used after a transaction lands here
    return out


def panel_batch(steps, mock_knobs=None, **extra):
    knobs = dict(MOCK, **(mock_knobs or {}))
    return harness("batch", dict(extra, mock=knobs, steps=[{"action": a, "params": p} for a, p in steps]))


class FakeCase(unittest.TestCase):
    def setUp(self):
        seed_fake()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("PPRO_FAKE_")]:
            del os.environ[key]
        self.addCleanup(fake.reset)
        fake.OP_FAULTS.clear()
        self.addCleanup(fake.OP_FAULTS.clear)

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

    def tracks(self):
        return {t["label"]: t for t in self.ok("query", {"what": "tracks.state"})["tracks"]}


def snapshot():
    return json.dumps({k: fake.STATE.get(k) for k in ("video", "audio", "selection", "trackNames", "tracks_flags",
                                                     "tracks_captions")}, sort_keys=True, default=str)


# ---------------------------------------------------------------- the spec

class SpecTest(unittest.TestCase):
    def test_the_variants(self):
        self.assertEqual([n for n in VARIANTS if n.startswith("track.set_")], list(OPS))
        for name in READS:
            self.assertIn(name, QUERY["variants"])
            self.assertIn(name, QUERY["params"]["what"]["enum"])
        self.assertIs(VARIANTS["track.set_muted"].get("direct"), True)
        for name in ("track.set_locked", "track.set_targeted", "track.set_name"):
            self.assertNotIn("direct", VARIANTS[name])
        self.assertIn("not an undo step", VARIANTS["track.set_muted"]["doc"])
        for name in OPS:
            self.assertNotIn("removes", VARIANTS[name])
        self.assertEqual(spec.check_params("apply_ops", {"ops": [{"op": "track.set_locked", "track": "V1",
                                                                  "locked": "yes"}]}),
                         ["params.ops[0].locked: expected boolean, got str"])
        self.assertEqual(spec.check_params("query", {"what": "captions.items"}), ["params.track: required"])
        self.assertEqual(spec.check_params("query", {"what": "clips.flags", "fromSeconds": 1}),
                         ["params.fromSeconds: needs toSeconds too"])
        self.assertEqual(spec.check_params("query", {"what": "tracks.state", "track": "V1"}),
                         ["params.track: unknown param"])

    def test_every_evidence_names_a_live_case(self):
        """Each op's evidence is exactly "pending live: <uxp_live case>", and that case exists."""
        p = subprocess.run([sys.executable, str(UXP_LIVE), "--list"], capture_output=True, text=True, encoding="utf-8",
                           timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        names = {line[:32].rstrip() for line in p.stdout.splitlines() if line and not line.startswith(" ")}
        for name in OPS:
            ev = VARIANTS[name]["evidence"]
            self.assertTrue(spec.live_case(ev), ev)
            self.assertIn(spec.live_case(ev), names, name)
        for case in ("tracks.state", "captions.items", "clips.flags (video)", "clips.flags (audio)",
                     "caption track ops", "captions: track ops on a clone"):
            self.assertIn(case, names)


# ---------------------------------------------------------------- the fake panel

class FakeOpsTest(FakeCase):
    ALL = [{"op": "track.set_locked", "track": "V4", "locked": True},
           {"op": "track.set_targeted", "track": "A4", "targeted": True},
           {"op": "track.set_muted", "track": "A4", "muted": True},
           {"op": "track.set_name", "track": "A2", "name": "Music"},
           {"op": "track.set_name", "track": "C1", "name": "EN subs"}]

    def test_a_dry_run_changes_nothing(self):
        before, state = snapshot(), self.tracks()
        data = self.apply(self.ALL, dryRun=True)
        self.assertEqual((snapshot(), self.tracks()), (before, state))
        self.assertEqual(fake.TRANSACTIONS, [])
        self.assertEqual(fake.LAST_CTX["sideEffects"], 0)
        self.assertEqual((data["dryRun"], data["count"], data["notUndoable"]), (True, 5, ["track.set_muted"]))
        self.assertNotIn("verified", data)
        self.assertEqual([r["before"] for r in data["results"]],
                         [{"locked": False}, {"targeted": False}, {"muted": False}, {"name": "Audio 2"},
                          {"name": "Subtitle 1"}])
        self.assertNotIn("readBack", data["results"][0])

    def test_one_transaction_one_label_every_op_read_back(self):
        data = self.apply(self.ALL)
        self.assertEqual(fake.TRANSACTIONS, [LABEL])
        self.assertEqual(fake.LAST_CTX["sideEffects"], 2)  # the transaction, then setMute
        self.assertTrue(data["verified"])
        self.assertEqual([r["readBack"] for r in data["results"]],
                         [{"locked": True}, {"targeted": True}, {"muted": True}, {"name": "Music"},
                          {"name": "EN subs"}])
        self.assertIs(data["results"][2]["undoable"], False)
        t = self.tracks()
        self.assertEqual((t["V4"]["locked"], t["A4"]["targeted"], t["A4"]["muted"], t["A2"]["name"], t["C1"]["name"]),
                         (True, True, True, "Music", "EN subs"))
        self.assertEqual(self.ok("get_sequence", {})["audioTracks"][1]["name"], "Music")
        # and back
        self.apply([{"op": "track.set_locked", "track": "V4", "locked": False},
                    {"op": "track.set_targeted", "track": "A4", "targeted": False},
                    {"op": "track.set_muted", "track": "A4", "muted": False}])
        t = self.tracks()
        self.assertEqual((t["V4"]["locked"], t["A4"]["targeted"], t["A4"]["muted"]), (False, False, False))

    def test_mute_alone_is_a_direct_call(self):
        data = self.apply([{"op": "track.set_muted", "track": "C1", "muted": True}])
        self.assertEqual(fake.TRANSACTIONS, [])
        self.assertEqual(fake.LAST_CTX["sideEffects"], 1)
        self.assertEqual(data["notUndoable"], ["track.set_muted"])
        self.assertIs(self.tracks()["C1"]["muted"], True)

    def test_refusals(self):
        before = snapshot()
        cases = [
            ([{"op": "track.set_locked", "track": "X1", "locked": True}], "BAD_PARAMS"),
            ([{"op": "track.set_locked", "track": "V0", "locked": True}], "BAD_PARAMS"),
            ([{"op": "track.set_locked", "track": "V9", "locked": True}], "NOT_FOUND"),
            ([{"op": "track.set_targeted", "track": "A5", "targeted": True}], "NOT_FOUND"),
            ([{"op": "track.set_muted", "track": "C2", "muted": True}], "NOT_FOUND"),
            ([{"op": "track.set_name", "track": "V1", "name": "x"}], "BAD_PARAMS"),
            ([{"op": "track.set_name", "track": "A1", "name": ""}], "BAD_PARAMS"),
            ([{"op": "track.set_name", "track": "C3", "name": "x"}], "NOT_FOUND"),
            ([{"op": "track.set_locked", "track": "V1", "locked": "yes"}], "BAD_PARAMS"),
            ([{"op": "track.set_locked", "track": "V1", "locked": True},
              {"op": "track.set_locked", "track": "v1", "locked": False}], "BAD_PARAMS"),  # one property twice
            ([{"op": "track.set_name", "track": "A1", "name": "a"},
              {"op": "track.set_locked", "track": "A2", "locked": True},
              {"op": "track.set_name", "track": "A9", "name": "b"}], "NOT_FOUND"),  # one bad op: nothing at all
        ]
        for ops_list, code in cases:
            with self.subTest(ops=ops_list):
                self.fails("apply_ops", {"ops": ops_list}, code)
        self.assertEqual((snapshot(), fake.TRANSACTIONS), (before, []))
        reply = self.fails("apply_ops", {"ops": [{"op": "track.set_name", "track": "V2", "name": "x"}]}, "BAD_PARAMS")
        self.assertIn("track.rename renames it", reply["error"])
        self.apply([{"op": "track.set_locked", "track": "A1", "locked": True},
                    {"op": "track.set_muted", "track": "A1", "muted": True}])  # two properties of one track: fine
        fake.STATE["sequence"] = None
        self.fails("apply_ops", {"ops": [{"op": "track.set_locked", "track": "V1", "locked": True}]}, "NO_SEQUENCE")

    def test_a_read_back_that_disagrees_is_verify_failed_committed(self):
        fake.OP_FAULTS["track.set_locked"] = "ignore"
        reply = self.fails("apply_ops", {"ops": [{"op": "track.set_locked", "track": "V2", "locked": True},
                                                 {"op": "track.set_targeted", "track": "V2", "targeted": True}],
                                         "undoLabel": LABEL}, "VERIFY_FAILED", "committed")
        self.assertEqual(fake.TRANSACTIONS, [LABEL])
        self.assertEqual([r["verified"] for r in reply["data"]["results"]], [False, True])
        self.assertEqual(reply["data"]["results"][0]["readBack"], {"locked": False})

    def test_a_build_failure_commits_nothing(self):
        before = snapshot()
        fake.OP_FAULTS["track.set_name"] = "build"
        reply = self.fails("apply_ops", {"ops": [{"op": "track.set_locked", "track": "V2", "locked": True},
                                                 {"op": "track.set_name", "track": "A2", "name": "x"}]}, "INTERNAL")
        self.assertIn("nothing was committed", reply["error"])
        self.assertEqual((snapshot(), fake.TRANSACTIONS), (before, []))


class FakeReadsTest(FakeCase):
    def test_tracks_state(self):
        data = self.ok("query", {"what": "tracks.state"})
        self.assertEqual([t["label"] for t in data["tracks"]], ["V1", "V2", "V3", "V4", "A1", "A2", "A3", "A4", "C1"])
        self.assertEqual(data["count"], 9)
        c1 = data["tracks"][-1]
        self.assertEqual(c1, {"label": "C1", "kind": "caption", "index": 0, "trackIndex": 0, "name": "Subtitle 1",
                              "locked": False, "targeted": True, "muted": False, "id": "caption:0", "mediaType": "DATA",
                              "mediaTypeName": "DATA", "clipCount": 2})
        self.assertEqual([(t["targeted"], t["clipCount"]) for t in data["tracks"][:4]],
                         [(True, 1), (False, 1), (False, 0), (False, 0)])
        fake.STATE["tracks_captions"] = []
        self.assertEqual(self.ok("query", {"what": "tracks.state"})["count"], 8)

    def test_captions_items(self):
        data = self.ok("query", {"what": "captions.items", "track": "c1"})
        self.assertEqual((data["track"], data["count"]), ("C1", 2))
        self.assertEqual(data["entries"], [{"index": 0, "start": 1.0, "end": 3.0, "duration": 2.0},
                                           {"index": 1, "start": 3.5, "end": 6.0, "duration": 2.5}])
        self.fails("query", {"what": "captions.items", "track": "V1"}, "BAD_PARAMS")
        self.fails("query", {"what": "captions.items", "track": "C2"}, "NOT_FOUND")
        self.fails("query", {"what": "captions.items", "track": "Q1"}, "BAD_PARAMS")

    def test_clips_flags(self):
        self.ok("select_items", {"videoTracks": [1], "atSeconds": 12.0})
        fake.STATE["video"][1][0].update(adjustmentLayer=True, reversed=True)
        data = self.ok("query", {"what": "clips.flags"})
        self.assertEqual([t["label"] for t in data["tracks"]], ["V1", "V2", "V3", "V4", "A1", "A2", "A3", "A4"])
        v2 = data["tracks"][1]["clips"]
        self.assertEqual(v2, [{"name": "broll_city.mp4", "start": 10.0, "end": 15.0, "selected": True, "trackIndex": 1,
                               "mediaType": "VIDEO", "mediaTypeName": "VIDEO", "adjustmentLayer": True,
                               "speedReversed": True}])
        a1 = self.ok("query", {"what": "clips.flags", "track": "A1", "atSeconds": 5})["tracks"]
        self.assertEqual([(c["selected"], c["mediaType"], c["trackIndex"]) for c in a1[0]["clips"]], [(False, "AUDIO", 0)])
        self.assertEqual(self.ok("query", {"what": "clips.flags", "track": "V2", "fromSeconds": 0,
                                           "toSeconds": 5})["tracks"][0]["clips"], [])
        self.fails("query", {"what": "clips.flags", "track": "C1"}, "BAD_PARAMS")
        self.fails("query", {"what": "clips.flags", "atSeconds": 1, "fromSeconds": 0, "toSeconds": 2}, "BAD_PARAMS")
        self.fails("query", {"what": "clips.flags", "fromSeconds": 5, "toSeconds": 1}, "BAD_PARAMS")
        self.fails("query", {"what": "clips.flags", "track": "V9"}, "NOT_FOUND")

    def test_reads_change_nothing(self):
        before = snapshot()
        for params in ({"what": "tracks.state"}, {"what": "captions.items", "track": "C1"}, {"what": "clips.flags"}):
            self.ok("query", params)
        self.assertEqual(fake.TRANSACTIONS, [])
        self.assertEqual(fake.LAST_CTX["sideEffects"], 0)
        self.assertEqual(snapshot(), before)
        fake.STATE["sequence"] = None
        for params in ({"what": "tracks.state"}, {"what": "captions.items", "track": "C1"}, {"what": "clips.flags"}):
            self.fails("query", params, "NO_SEQUENCE")


# ---------------------------------------------------------------- the panel (node harness) next to the fake

@unittest.skipIf(NODE is None, "node is not installed")
class PanelParityTest(FakeCase):
    """The same requests through the panel (mocks + MOCK knobs) and the fake: the same ok / code / outcome, the same
    data (reads and op results alike), the same transactions."""

    SCENARIOS = {
        "every op, then the reads": [
            ("query", {"what": "tracks.state"}),
            ("apply_ops", {"ops": FakeOpsTest.ALL, "undoLabel": LABEL}),
            ("query", {"what": "tracks.state"}),
            ("query", {"what": "captions.items", "track": "C1"}),
            ("query", {"what": "clips.flags"}),
            ("get_sequence", {})],
        "dry run": [("apply_ops", {"ops": FakeOpsTest.ALL, "dryRun": True}), ("query", {"what": "tracks.state"})],
        "a direct call after a transaction on the same track": [
            ("apply_ops", {"ops": [{"op": "track.set_locked", "track": "V3", "locked": True},
                                   {"op": "track.set_muted", "track": "V3", "muted": True},
                                   {"op": "track.set_name", "track": "C1", "name": "ZH"}]}),
            ("apply_ops", {"ops": [{"op": "track.set_muted", "track": "V3", "muted": False}]}),
            ("query", {"what": "tracks.state"})],
        "refusals": [
            ("apply_ops", {"ops": [{"op": "track.set_locked", "track": "X1", "locked": True}]}),
            ("apply_ops", {"ops": [{"op": "track.set_locked", "track": "V9", "locked": True}]}),
            ("apply_ops", {"ops": [{"op": "track.set_targeted", "track": "C2", "targeted": True}]}),
            ("apply_ops", {"ops": [{"op": "track.set_muted", "track": "A7", "muted": True}]}),
            ("apply_ops", {"ops": [{"op": "track.set_name", "track": "V1", "name": "x"}]}),
            ("apply_ops", {"ops": [{"op": "track.set_name", "track": "A1", "name": ""}]}),
            ("apply_ops", {"ops": [{"op": "track.set_locked", "track": "A1", "locked": True},
                                   {"op": "track.set_locked", "track": "a1", "locked": False}]}),
            ("apply_ops", {"ops": [{"op": "track.set_name", "track": "A1", "name": "a"},
                                   {"op": "track.set_name", "track": "A9", "name": "b"}]}),
            ("query", {"what": "captions.items", "track": "A1"}),
            ("query", {"what": "captions.items", "track": "C4"}),
            ("query", {"what": "clips.flags", "track": "C1"}),
            ("query", {"what": "clips.flags", "track": "V7"}),
            ("query", {"what": "clips.flags", "fromSeconds": 3, "toSeconds": 2}),
            ("query", {"what": "clips.flags", "atSeconds": 1, "fromSeconds": 0, "toSeconds": 2}),
            ("query", {"what": "tracks.state"})],
        "selection and ranges": [
            ("select_items", {"videoTracks": [0, 1], "atSeconds": 12.0}),
            ("query", {"what": "clips.flags"}),
            ("query", {"what": "clips.flags", "track": "V2", "fromSeconds": 0, "toSeconds": 9}),
            ("query", {"what": "clips.flags", "track": "a1", "atSeconds": 59})],
    }

    def run_both(self, steps, mock_knobs=None, fake_setup=None):
        seed_fake()
        if fake_setup:
            fake_setup()
        want = [self.call(a, copy.deepcopy(p)) for a, p in steps]
        fake_tx = list(fake.TRANSACTIONS)
        out = panel_batch(steps, mock_knobs)
        return want, fake_tx, out

    def compare(self, steps, want, fake_tx, out):
        for (action, params), w, g in zip(steps, want, out["replies"]):
            with self.subTest(action=action, params=params):
                self.assertEqual((g["ok"], g.get("code"), g.get("outcome")), (w["ok"], w.get("code"), w.get("outcome")),
                                 f"{action}: panel {g.get('error')} / fake {w.get('error')}")
                if not g["ok"]:
                    if w.get("code") == "VERIFY_FAILED":
                        self.assertEqual(g["data"], w["data"])
                    continue
                if action in ("query", "apply_ops"):
                    self.assertEqual(g["data"], w["data"])
                elif action == "get_sequence":
                    self.assertEqual([t["name"] for t in g["data"]["audioTracks"]],
                                     [t["name"] for t in w["data"]["audioTracks"]])
        self.assertEqual(out["transactions"], fake_tx)

    def test_the_panel_answers_like_the_fake(self):
        for name, steps in self.SCENARIOS.items():
            with self.subTest(scenario=name):
                self.compare(steps, *self.run_both(steps))

    def test_item_flags(self):
        steps = [("query", {"what": "clips.flags", "track": "V2"})]

        def setup():
            fake.STATE["video"][1][0].update(adjustmentLayer=True, reversed=True)

        want, fake_tx, out = self.run_both(steps, {"itemFlags": [{"track": "V2", "start": 10, "adjustmentLayer": True,
                                                                  "speedReversed": True}]}, setup)
        self.compare(steps, want, fake_tx, out)
        clip = out["replies"][0]["data"]["tracks"][0]["clips"][0]
        self.assertEqual((clip["adjustmentLayer"], clip["speedReversed"]), (True, True))

    def test_a_sequence_without_caption_tracks(self):
        steps = [("query", {"what": "tracks.state"}), ("query", {"what": "captions.items", "track": "C1"}),
                 ("apply_ops", {"ops": [{"op": "track.set_locked", "track": "C1", "locked": True}]})]
        want, fake_tx, out = self.run_both(steps, {"captionTracks": []},
                                           lambda: fake.STATE.__setitem__("tracks_captions", []))
        self.compare(steps, want, fake_tx, out)
        self.assertEqual(out["replies"][0]["data"]["count"], 8)

    def test_read_back_mismatch(self):
        steps = [("apply_ops", {"ops": [{"op": "track.set_locked", "track": "V2", "locked": True},
                                        {"op": "track.set_targeted", "track": "V2", "targeted": True}],
                                "undoLabel": LABEL})]

        def setup():
            fake.OP_FAULTS["track.set_locked"] = "ignore"

        want, fake_tx, out = self.run_both(steps, {"ignoreActions": ["createSetLockedAction"]}, setup)
        self.compare(steps, want, fake_tx, out)
        self.assertEqual(out["replies"][0]["code"], "VERIFY_FAILED")


@unittest.skipIf(NODE is None, "node is not installed")
class PanelOnlyTest(unittest.TestCase):
    def test_one_transaction_one_label_and_the_direct_call_after_it(self):
        out = panel_batch([("apply_ops", {"ops": FakeOpsTest.ALL, "undoLabel": LABEL}),
                           ("query", {"what": "tracks.state"})])
        reply = out["replies"][0]
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(out["transactions"], [LABEL])
        self.assertEqual(out["sideEffects"][0], 2)  # the transaction, then setMute
        self.assertEqual(out["sideEffects"][1], 0)  # a read
        self.assertEqual(reply["data"]["notUndoable"], ["track.set_muted"])
        self.assertTrue(all(r["verified"] for r in reply["data"]["results"]))

    def test_a_dry_run_and_the_reads_change_nothing(self):
        steps = [("query", {"what": "tracks.state"}),
                 ("apply_ops", {"ops": FakeOpsTest.ALL, "dryRun": True}),
                 ("query", {"what": "captions.items", "track": "C1"}),
                 ("query", {"what": "clips.flags"}),
                 ("query", {"what": "tracks.state"})]
        out = panel_batch(steps)
        self.assertEqual(out["transactions"], [])
        self.assertEqual(out["sideEffects"], [0, 0, 0, 0, 0])
        self.assertEqual(out["replies"][0]["data"], out["replies"][4]["data"])

    def test_a_failing_build_commits_nothing(self):
        steps = [("apply_ops", {"ops": [{"op": "track.set_name", "track": "A2", "name": "x"},
                                        {"op": "track.set_locked", "track": "V2", "locked": True}]}),
                 ("query", {"what": "tracks.state"})]
        out = panel_batch(steps, {"failCreate": ["createSetLockedAction"]})
        reply = out["replies"][0]
        self.assertEqual((reply["code"], reply["outcome"]), ("INTERNAL", "not_committed"), reply)
        self.assertIn("ops[1] track.set_locked: its action could not be built", reply["error"])
        self.assertEqual(out["transactions"], [])
        tracks = {t["label"]: t for t in out["replies"][1]["data"]["tracks"]}
        self.assertEqual((tracks["A2"]["name"], tracks["V2"]["locked"]), ("Audio 2", False))
        out = panel_batch([("apply_ops", {"ops": [{"op": "track.set_locked", "track": "V2", "locked": True},
                                                  {"op": "track.set_muted", "track": "V2", "muted": True}],
                                          "undoLabel": LABEL}),
                           ("query", {"what": "tracks.state"})], {"failTransactions": [LABEL]})
        self.assertEqual((out["replies"][0]["code"], out["replies"][0]["outcome"]), ("TRANSACTION_FAILED", "unknown"))
        v2 = out["replies"][1]["data"]["tracks"][1]
        self.assertEqual((v2["locked"], v2["muted"]), (False, False))  # the direct call never ran

    def test_an_older_premiere_refuses(self):
        """26.4 (the mocks' old scenario): no createSetLockedAction / caption tracks: UNSUPPORTED / none listed."""
        out = harness("batch", {"scenario": "26.4", "steps": [
            {"action": "apply_ops", "params": {"ops": [{"op": "track.set_locked", "track": "V1", "locked": True}]}},
            {"action": "apply_ops", "params": {"ops": [{"op": "track.set_name", "track": "C1", "name": "x"}]}},
            {"action": "query", "params": {"what": "captions.items", "track": "C1"}},
            {"action": "query", "params": {"what": "tracks.state"}}]})
        r = out["replies"]
        self.assertEqual([(x["ok"], x.get("code")) for x in r[:3]],
                         [(False, "UNSUPPORTED"), (False, "UNSUPPORTED"), (False, "NOT_FOUND")])
        self.assertEqual([t["label"] for t in r[3]["data"]["tracks"]][-1], "A4")
        self.assertEqual(out["transactions"], [])

    def test_the_stale_track_knob_bites(self):
        """A track fetched before a transaction throws after it (and is recorded as a violation): the knob the parity
        tests run with would catch a read-back that reused the plan's track."""
        script = """
const { createMocks } = require(process.argv[1]);
(async () => {
  const m = createMocks({ mock: { staleTracks: true } });
  const seq = m.sequence();
  const before = await seq.getVideoTrack(0);
  const lockedBefore = before.locked;
  m.project.lockedAccess(() => m.project.executeTransaction((c) => { c.addAction(before.createSetLockedAction(true)); }, "t"));
  let threw = null;
  try { before.locked; } catch (e) { threw = e.message; }
  const fresh = await seq.getVideoTrack(0);
  process.stdout.write(JSON.stringify({ lockedBefore, threw, freshLocked: fresh.locked, violations: m.record.violations.length }));
})();
"""
        p = subprocess.run([NODE, "-e", script, str(MOCKS)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        got = json.loads(p.stdout)
        self.assertEqual((got["lockedBefore"], got["freshLocked"], got["violations"]), (False, True, 1))
        self.assertIn("The script object is no longer valid.", got["threw"])


if __name__ == "__main__":
    unittest.main()
