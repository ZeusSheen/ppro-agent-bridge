"""The clips category of the generic layer (0.8): the ops clip.set_speed / selection.set / selection.clear /
selection.remove and the reads clip.speed / selection, in the fake panel (broker/fake_parts/clips.py) and the real panel
(plugin/lib/ops_clips.js in node, against tests/panel/mocks.js) side by side.

The panel runs with the mock knobs clipSpeedLive (ClipSpeed as measured live on Premiere 27.1 build 72: a multiplier,
setters that return the options, the Action taking a TrackItemSelection made in the same lockedAccess) and staleClips
(a track item fetched before a transaction throws after it): a read-back or a direct call that reuses the plan's
objects, or a selection made outside the transaction's lock, is a violation here. Nothing connects anywhere.

The selection ops are off (UNSUPPORTED) since selection.set crashed Premiere 27.1 b72 on 9 Dec, unless the dev-only
flag riskySelection is on (api_smoke dev_flags, RISKY_ON): their tests turn it on first.

    python -m unittest discover -s tests -p "test_ops_clips.py"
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
UXP_LIVE = REPO / "tests" / "live" / "uxp_live.py"
NODE = shutil.which("node")
VARIANTS = spec.action("apply_ops")["params"]["ops"]["items"]["variants"]
QUERY = spec.action("query")
LABEL = "Agent: test clips"
OPS = ("clip.set_speed", "selection.set", "selection.clear", "selection.remove")
READS = ("clip.speed", "clip.info", "selection")
MOCK = {"clipSpeedLive": True, "staleClips": True}
FRAME = 1001 / 60000
# The mocks' V2 b-roll (10-15 s, source 2-7 s), which the fake's default timeline lacks: added to the fake so the two
# timelines are the same.
BROLL = {"name": "broll_city.mp4", "start": 10.0, "end": 15.0, "inPoint": 2.0, "outPoint": 7.0, "scale": 100.0}
V1 = {"track": "V1", "atSeconds": 5.0}
A1 = {"track": "A1", "atSeconds": 5.0}
V2 = {"track": "V2", "atSeconds": 12.0}
RISKY_ON = ("api_smoke", {"case": "dev_flags", "riskySelection": True})  # the dev-only flag for the selection ops
BLOCKER = {"name": "blocker.mp4", "start": 40.0, "end": 45.0, "inPoint": 0.0, "outPoint": 5.0, "scale": 100.0}


def speed(**kw):
    return dict({"op": "clip.set_speed", "track": "V1", "atSeconds": 5.0}, **kw)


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
    assert "violations" not in out, out["violations"]  # a stale item, or a selection from another lock, lands here
    return out


def panel_batch(steps, mock_knobs=None, **extra):
    knobs = dict(MOCK, **(mock_knobs or {}))
    return harness("batch", dict(extra, mock=knobs, steps=[{"action": a, "params": p} for a, p in steps]))


def timeline():
    """The fake's clips (and its selection) as JSON."""
    return json.dumps({k: fake.STATE.get(k) for k in ("video", "audio", "selection")}, sort_keys=True, default=str)


class FakeCase(unittest.TestCase):
    def setUp(self):
        seed_fake()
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

    def clip(self, track="V1", at=5.0):
        return self.ok("query", {"what": "clip.speed", "track": track, "atSeconds": at})["clip"]


# ---------------------------------------------------------------- the spec

class SpecTest(unittest.TestCase):
    def test_the_variants(self):
        self.assertEqual([n for n in VARIANTS if n in OPS], list(OPS))
        self.assertEqual([n for n in QUERY["variants"] if n in READS], list(READS))
        self.assertEqual([n for n in OPS if VARIANTS[n].get("direct")], ["selection.set", "selection.clear",
                                                                         "selection.remove"])
        self.assertFalse(any(VARIANTS[n].get("removes") for n in OPS))
        self.assertEqual(VARIANTS["clip.set_speed"]["requireOneOf"], [["speed", "percent"]])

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
        for case in ("clip.set_speed", "selection set / remove / clear", "clip reads (speed, selection)"):
            self.assertIn(case, cases)

    def test_param_checks(self):
        cases = [
            ({"ops": [{"op": "clip.set_speed", "track": "V1", "atSeconds": 1}]}, ["params.ops[0]: needs one of speed, percent"]),
            ({"ops": [speed(speed=101)]}, ["params.ops[0].speed: must be <= 100"]),
            ({"ops": [speed(percent=20000)]}, ["params.ops[0].percent: must be <= 10000"]),
            ({"ops": [speed(speed="2")]}, ["params.ops[0].speed: expected number, got str"]),
            ({"ops": [{"op": "selection.set", "clips": []}]}, ["params.ops[0].clips: needs at least 1 item(s)"]),
            ({"ops": [{"op": "selection.set", "clips": [{"track": "V1"}]}]}, ["params.ops[0].clips[0].atSeconds: required"]),
            ({"ops": [{"op": "selection.clear", "clips": [V1]}]}, ["params.ops[0].clips: unknown param"]),
        ]
        for params, want in cases:
            with self.subTest(params=params):
                self.assertEqual(spec.check_params("apply_ops", params), want)
        self.assertEqual(spec.check_params("query", {"what": "clip.speed", "track": "V1"}), ["params.atSeconds: required"])
        self.assertEqual(spec.check_params("query", {"what": "selection", "track": "V1"}), ["params.track: unknown param"])


# ---------------------------------------------------------------- the fake panel

class FakeSpeedTest(FakeCase):
    def test_a_dry_run_writes_nothing(self):
        before = timeline()
        data = self.apply([speed(speed=2)], dryRun=True)
        self.assertEqual((timeline(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))
        r = data["results"][0]
        self.assertEqual(r["target"]["linked"], [{"track": "A1", "name": "interview.mp4", "start": 0.0, "end": 60.0}])
        self.assertEqual([x["end"] for x in r["after"]["items"]], [30.0, 30.0])
        self.assertNotIn("readBack", r)

    def test_2x_reversed_and_back_with_the_duration(self):
        data = self.apply([speed(speed=2)])
        self.assertEqual((fake.TRANSACTIONS, data["verified"]), ([LABEL], True))
        v, a = self.clip(), self.clip("A1")
        for x in (v, a):  # video and its linked audio both 2x, the length halved (on whole frames)
            self.assertAlmostEqual(x["speed"], 2, delta=0.01)
            self.assertAlmostEqual(x["end"], 30.0, delta=FRAME)
        self.assertEqual(v["linked"][0]["track"], "A1")
        data = self.apply([speed(speed=2, reverse=True)])
        self.assertTrue(data["verified"])
        self.assertEqual((self.clip()["reversed"], self.clip("A1")["reversed"]), (True, True))
        data = self.apply([speed(speed=1, reverse=False, duration=60.0)])
        self.assertTrue(data["verified"])
        self.assertEqual(data["results"][0]["after"]["duration"], fake.snap(60.0))
        v = self.clip()
        self.assertEqual((v["speed"], v["reversed"]), (1, False))
        self.assertAlmostEqual(v["end"], 60.0, delta=FRAME)
        self.assertEqual(len(fake.TRANSACTIONS), 3)

    def test_a_slower_speed_sets_the_duration(self):
        self.apply([speed(speed=2)])
        data = self.apply([speed(speed=1)])  # no duration given: the media length / the new speed
        after = data["results"][0]["after"]
        self.assertTrue(after["durationFromSpeed"])
        self.assertAlmostEqual(after["duration"], 60.0, delta=FRAME)
        self.assertAlmostEqual(self.clip()["end"], 60.0, delta=FRAME)

    def test_percent_ripple_pitch_and_linked_false(self):
        data = self.apply([speed(percent=50, linked=False, maintainPitch=False, ripple=True, atSeconds=1.0)])
        r = data["results"][0]
        self.assertEqual((r["after"]["speed"], r["after"]["maintainPitch"], r["after"]["ripple"]), (0.5, False, True))
        self.assertEqual(r["target"]["linked"], [])
        self.assertEqual(self.clip("A1")["speed"], 1)  # the audio left alone
        self.assertEqual(self.clip()["speed"], 0.5)

    def test_a_slower_speed_trims_the_end_out(self):
        """Live b72: a slower speed (setDuration too) left the clip short; the op adds an end trim per clip."""
        self.apply([speed(speed=2)])
        data = self.apply([speed(speed=1, duration=60.0)])
        after = data["results"][0]["after"]
        self.assertEqual([x["track"] for x in after["endTrims"]], ["V1", "A1"])
        self.assertAlmostEqual(after["endTrims"][0]["end"], 60.0, delta=FRAME)
        self.assertNotIn("inTheWay", after)
        for x in (self.clip(), self.clip("A1")):
            self.assertAlmostEqual(x["end"], 60.0, delta=FRAME)
            self.assertAlmostEqual(x["outPoint"], 60.0, delta=FRAME)  # the source plays on at 1x
        data = self.apply([speed(speed=4)])  # faster: shorter, no trim
        self.assertNotIn("endTrims", data["results"][0]["after"])

    def test_an_end_trim_that_does_not_take_is_verify_failed(self):
        fake.STATE["speedEndIgnored"] = True
        self.apply([speed(speed=2)])
        reply = self.fails("apply_ops", {"ops": [speed(speed=1)], "undoLabel": LABEL}, "VERIFY_FAILED", "committed")
        problems = reply["data"]["results"][0]["readBack"]["problems"]
        self.assertTrue(all("the end trim after the speed change did not take" in p for p in problems), problems)
        self.assertEqual(len(problems), 2)  # V1 and A1

    def test_a_clip_in_the_way_stops_every_trim_and_is_named(self):
        self.apply([speed(speed=2)])  # V1 / A1 now end at 30 s
        fake.STATE["video"][0].append(copy.deepcopy(BLOCKER))  # 40-45 s on V1, in the room the slower speed needs
        reply = self.fails("apply_ops", {"ops": [speed(speed=1)], "undoLabel": LABEL}, "VERIFY_FAILED", "committed")
        r = reply["data"]["results"][0]
        self.assertEqual(r["after"]["inTheWay"], [{"track": "V1", "name": "blocker.mp4", "start": 40.0, "end": 45.0}])
        self.assertNotIn("endTrims", r["after"])
        self.assertEqual(r["readBack"]["inTheWay"], r["after"]["inTheWay"])
        problems = r["readBack"]["problems"]
        self.assertEqual(len(problems), 2)
        self.assertTrue(all('V1 "blocker.mp4" (40-45s) is in the way' in p for p in problems), problems)
        self.assertAlmostEqual(self.clip("A1")["end"], 30.0, delta=FRAME)  # A1 had room, but stays with its video

    def test_refusals(self):
        before = timeline()
        for op, code in [(speed(speed=0), "BAD_PARAMS"), (speed(speed=-1), "BAD_PARAMS"), (speed(percent=0), "BAD_PARAMS"),
                         (speed(speed=2, percent=200), "BAD_PARAMS"), (speed(speed=2, duration=0.001), "BAD_PARAMS"),
                         (speed(speed=2, track="X1"), "BAD_PARAMS"), (speed(speed=2, track="V3"), "NOT_FOUND"),
                         (speed(speed=2, track="V9"), "NOT_FOUND")]:
            with self.subTest(op=op):
                self.fails("apply_ops", {"ops": [op]}, code)
        reply = self.fails("apply_ops", {"ops": [speed(speed=2), speed(speed=3, track="A1")]}, "BAD_PARAMS")
        self.assertIn("both set speed of clip:A1@0.0", reply["error"])  # A1 is V1's linked clip
        self.assertEqual((timeline(), fake.TRANSACTIONS), (before, []))

    def test_reads_change_nothing(self):
        before = timeline()
        self.assertEqual(self.ok("query", {"what": "clip.speed", "track": "V2", "atSeconds": 12})["clip"]["linked"], [])
        self.assertEqual(self.ok("query", {"what": "selection"}), {"what": "selection", "sequence": "Sequence 01",
                                                                   "count": 0, "entries": []})
        self.fails("query", {"what": "clip.speed", "track": "V1", "atSeconds": 99}, "NOT_FOUND")
        self.assertEqual((timeline(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))


class FakeSelectionOffTest(FakeCase):
    def test_off_without_the_dev_flag_even_as_a_dry_run(self):
        before = timeline()
        for ops_list in ([{"op": "selection.set", "clips": [V1]}], [{"op": "selection.clear"}],
                         [{"op": "selection.remove", "clips": [V1]}]):
            for dry in (False, True):
                with self.subTest(op=ops_list[0]["op"], dry=dry):
                    reply = self.fails("apply_ops", {"ops": ops_list, "dryRun": dry}, "UNSUPPORTED")
                    self.assertIn("crashed Premiere 27.1 b72", reply["error"])
        self.assertEqual((timeline(), fake.TRANSACTIONS), (before, []))
        self.ok("query", {"what": "selection"})  # the read stays on

    def test_dev_flags_turns_them_on_and_off(self):
        d = self.ok(*RISKY_ON)
        self.assertEqual(d["steps"][0]["detail"]["now"], {"riskySelection": True})
        self.apply([{"op": "selection.set", "clips": [V1]}])
        self.ok("api_smoke", {"case": "dev_flags"})  # riskySelection absent: off
        self.fails("apply_ops", {"ops": [{"op": "selection.clear"}]}, "UNSUPPORTED")


class FakeSelectionTest(FakeCase):
    def setUp(self):
        super().setUp()
        self.ok(*RISKY_ON)

    def keys(self):
        return [(e["track"], e["start"]) for e in self.ok("query", {"what": "selection"})["entries"]]

    def test_set_remove_clear(self):
        data = self.apply([{"op": "selection.set", "clips": [V1, A1, V2]}])
        self.assertEqual((fake.TRANSACTIONS, data["notUndoable"], data["verified"]), ([], ["selection.set"], True))
        self.assertEqual(fake.LAST_CTX["sideEffects"], 1)
        self.assertEqual(self.keys(), [("V1", 0.0), ("V2", 10.0), ("A1", 0.0)])
        data = self.apply([{"op": "selection.remove", "clips": [A1, V2]}])
        self.assertEqual(data["results"][0]["readBack"]["method"], "createEmptySelection")
        self.assertEqual(self.keys(), [("V1", 0.0)])
        self.fails("apply_ops", {"ops": [{"op": "selection.remove", "clips": [V2]}]}, "PRECONDITION_FAILED")
        data = self.apply([{"op": "selection.clear"}])
        self.assertEqual(data["results"][0]["before"]["count"], 1)
        self.assertEqual(self.keys(), [])

    def test_speed_and_selection_in_one_request(self):
        data = self.apply([speed(speed=2), {"op": "selection.set", "clips": [V2]}])
        self.assertEqual((fake.TRANSACTIONS, data["notUndoable"], data["verified"]), ([LABEL], ["selection.set"], True))

    def test_refusals(self):
        before = timeline()
        self.fails("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1, {"track": "V1", "atSeconds": 9}]}]},
                   "BAD_PARAMS")  # the same clip twice
        self.fails("apply_ops", {"ops": [{"op": "selection.set", "clips": [{"track": "V3", "atSeconds": 1}]}]}, "NOT_FOUND")
        self.fails("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1]}, {"op": "selection.clear"}]}, "BAD_PARAMS")
        self.fails("apply_ops", {"ops": [{"op": "selection.remove", "clips": [V1]}]}, "PRECONDITION_FAILED")
        self.assertEqual((timeline(), fake.TRANSACTIONS), (before, []))


# ---------------------------------------------------------------- the panel (node harness) next to the fake

@unittest.skipIf(NODE is None, "node is not installed")
class PanelParityTest(FakeCase):
    """The same requests through the panel (mocks: V1 / A1 interview 0-60 s, V2 b-roll 10-15 s) and the fake (seeded
    with that b-roll): the same ok / code / outcome, the same per-op verified and result keys, the same transactions."""

    SCENARIOS = {
        "speed round trip": [
            ("apply_ops", {"ops": [speed(speed=2)], "dryRun": True}),
            ("apply_ops", {"ops": [speed(speed=2)], "undoLabel": LABEL}),
            ("query", {"what": "clip.speed", "track": "V1", "atSeconds": 5}),
            ("apply_ops", {"ops": [speed(speed=2, reverse=True)], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [speed(speed=1, reverse=False)], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [speed(percent=50, linked=False)], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [speed(speed=1, duration=30.0, track="A1")], "undoLabel": LABEL}),
            ("query", {"what": "clip.speed", "track": "A1", "atSeconds": 5})],
        "selection off": [
            ("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1]}], "dryRun": True}),
            ("apply_ops", {"ops": [{"op": "selection.clear"}]}),
            ("apply_ops", {"ops": [speed(speed=2), {"op": "selection.set", "clips": [V2]}], "undoLabel": LABEL})],
        "speed back with an end trim": [
            ("apply_ops", {"ops": [speed(speed=2)], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [speed(speed=1, duration=60.0)], "dryRun": True}),
            ("apply_ops", {"ops": [speed(speed=1, duration=60.0)], "undoLabel": LABEL}),
            ("query", {"what": "clip.speed", "track": "V1", "atSeconds": 5}),
            ("apply_ops", {"ops": [speed(speed=0.5, track="V2", atSeconds=12, linked=False)], "undoLabel": LABEL}),
            ("query", {"what": "clip.speed", "track": "V2", "atSeconds": 12})],
        "selection": [
            RISKY_ON,
            ("query", {"what": "selection"}),
            ("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1, A1, V2]}], "dryRun": True}),
            ("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1, A1, V2]}]}),
            ("query", {"what": "selection"}),
            ("apply_ops", {"ops": [{"op": "selection.remove", "clips": [A1]}]}),
            ("apply_ops", {"ops": [{"op": "selection.remove", "clips": [A1]}]}),
            ("apply_ops", {"ops": [speed(speed=2), {"op": "selection.set", "clips": [V1, V2]}], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [{"op": "selection.clear"}]}),
            ("query", {"what": "selection"})],
        "refusals": [
            RISKY_ON,
            ("apply_ops", {"ops": [speed(speed=0)]}),
            ("apply_ops", {"ops": [speed(speed=2, percent=200)]}),
            ("apply_ops", {"ops": [speed(speed=200)]}),
            ("apply_ops", {"ops": [speed(speed=2, duration=0.001)]}),
            ("apply_ops", {"ops": [speed(speed=2, track="V3")]}),
            ("apply_ops", {"ops": [speed(speed=2), speed(speed=3, track="A1")]}),
            ("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1, V1]}]}),
            ("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1]}, {"op": "selection.remove", "clips": [V1]}]}),
            ("apply_ops", {"ops": [{"op": "selection.remove", "clips": [V2]}]}),
            ("query", {"what": "clip.speed", "track": "V2", "atSeconds": 30})],
    }

    def run_both(self, steps, knobs=None):
        seed_fake()
        want = [self.call(a, copy.deepcopy(p)) for a, p in steps]
        fake_tx = list(fake.TRANSACTIONS)
        out = panel_batch(steps, knobs)
        for (action, params), w, g in zip(steps, want, out["replies"]):
            self.assertEqual((g["ok"], g.get("code"), g.get("outcome")), (w["ok"], w.get("code"), w.get("outcome")),
                             f"{action} {params}: panel {g.get('error')} / fake {w.get('error')}")
            if g["ok"]:
                self.assertEqual(set(g["data"]), set(w["data"]), action)
                if action == "apply_ops":
                    self.assertEqual([r.get("verified") for r in g["data"]["results"]],
                                     [r.get("verified") for r in w["data"]["results"]])
                    self.assertEqual([set(r) for r in g["data"]["results"]], [set(r) for r in w["data"]["results"]])
                    self.assertEqual([set(r.get("readBack") or {}) for r in g["data"]["results"]],
                                     [set(r.get("readBack") or {}) for r in w["data"]["results"]])
        self.assertEqual(out["transactions"], fake_tx)
        return out, want

    def test_clip_info_and_the_speed_options(self):
        steps = [("query", {"what": "clip.info", "track": "V1", "atSeconds": 5, "selectionTest": True}),
                 ("query", {"what": "clip.info", "track": "A1", "atSeconds": 5}),
                 ("apply_ops", {"ops": [speed(speed=2)], "undoLabel": LABEL})]
        out, want = self.run_both(steps)
        for i in (0, 1):
            got, fake_rows = out["replies"][i]["data"], want[i]["data"]
            self.assertEqual([(e["name"], e["api"], e["status"]) for e in got["entries"]],
                             [(e["name"], e["api"], e["status"]) for e in fake_rows["entries"]])
            dur = next(e["value"] for e in got["entries"] if e["name"] == "duration")
            self.assertAlmostEqual(dur, got["clip"]["end"] - got["clip"]["start"], delta=1e-6)
        self.assertEqual({k: v for k, v in out["replies"][0]["data"]["selectionTest"].items() if k not in ("api", "returned")},
                         {k: v for k, v in want[0]["data"]["selectionTest"].items() if k not in ("api", "returned")})
        rb = out["replies"][2]["data"]["results"][0]["readBack"]
        self.assertEqual(len(rb["options"]), 2)  # the video clip and its linked audio, one Action each
        for o in rb["options"]:
            for k in ("speed", "reverse", "maintainPitch", "ripple", "audioTimeScalerMode"):
                self.assertEqual(o[k], rb["optionsAsked"][k], k)

    def test_the_panel_answers_like_the_fake(self):
        for name, steps in self.SCENARIOS.items():
            with self.subTest(scenario=name):
                self.run_both(steps)

    def test_the_values_agree(self):
        out, want = self.run_both(self.SCENARIOS["speed round trip"][:3])
        got, fake_clip = out["replies"][2]["data"]["clip"], want[2]["data"]["clip"]
        for k in ("start", "end", "speed", "reversed", "inPoint", "outPoint"):
            self.assertAlmostEqual(got[k], fake_clip[k], delta=1e-6, msg=k)
        self.assertEqual([x["track"] for x in got["linked"]], ["A1"])
        self.assertAlmostEqual(got["speed"], 2, delta=0.01)
        out, want = self.run_both(self.SCENARIOS["selection"][:5])
        self.assertEqual(out["replies"][4]["data"]["entries"], want[4]["data"]["entries"])
        out, want = self.run_both(self.SCENARIOS["speed back with an end trim"])
        for i in (3, 5):
            got, fake_clip = out["replies"][i]["data"]["clip"], want[i]["data"]["clip"]
            for k in ("start", "end", "speed", "inPoint", "outPoint"):
                self.assertAlmostEqual(got[k], fake_clip[k], delta=1e-6, msg=f"{i} {k}")
        self.assertAlmostEqual(out["replies"][3]["data"]["clip"]["end"], 60.0, delta=FRAME)
        self.assertAlmostEqual(out["replies"][5]["data"]["clip"]["end"], 20.0, delta=FRAME)  # 5 s at half speed
        got, fake_trims = (r[2]["data"]["results"][0]["after"]["endTrims"] for r in (out["replies"], want))
        self.assertEqual([x["track"] for x in got], [x["track"] for x in fake_trims])
        for g, w in zip(got, fake_trims):
            self.assertAlmostEqual(g["end"], w["end"], delta=1e-6)

    def test_an_end_trim_that_does_not_take(self):
        out = panel_batch([("apply_ops", {"ops": [speed(speed=2)]}),
                           ("apply_ops", {"ops": [speed(speed=1)], "undoLabel": LABEL})], {"speedEndIgnored": True})
        reply = out["replies"][1]
        self.assertEqual((reply["code"], reply["outcome"]), ("VERIFY_FAILED", "committed"), reply)
        problems = reply["data"]["results"][0]["readBack"]["problems"]
        self.assertTrue(any("the end trim after the speed change did not take" in p for p in problems), problems)

    def test_a_clip_in_the_way(self):
        """The mocks' V2 b-roll (10-15 s) at half speed needs 10-20 s; a copy of it at 17 s is in the way."""
        steps = [("clone_clip", {"kind": "video", "track": 1, "atSeconds": 12, "offsetSeconds": 7, "undoLabel": LABEL}),
                 ("apply_ops", {"ops": [speed(speed=0.5, track="V2", atSeconds=12)], "undoLabel": LABEL})]
        out = panel_batch(steps)
        self.assertTrue(out["replies"][0]["ok"], out["replies"][0])
        reply = out["replies"][1]
        self.assertEqual((reply["code"], reply["outcome"]), ("VERIFY_FAILED", "committed"), reply)
        r = reply["data"]["results"][0]
        self.assertEqual([b["track"] for b in r["after"]["inTheWay"]], ["V2"])
        self.assertAlmostEqual(r["after"]["inTheWay"][0]["start"], 17.0, delta=FRAME)
        self.assertNotIn("endTrims", r["after"])
        self.assertTrue(all("is in the way" in p for p in r["readBack"]["problems"]), r["readBack"])


@unittest.skipIf(NODE is None, "node is not installed")
class PanelTest(unittest.TestCase):
    """What only the panel shows: the Action's arguments, the mocks' live rules, the fallbacks."""

    def test_one_transaction_one_label_and_the_selection_made_in_it(self):
        out = panel_batch([("apply_ops", {"ops": [speed(speed=2), speed(speed=0.5, track="V2", atSeconds=12)],
                                          "undoLabel": LABEL}),
                           ("query", {"what": "clip.speed", "track": "V2", "atSeconds": 11})])
        reply = out["replies"][0]
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((out["transactions"], out["sideEffects"][0]), ([LABEL], 1))
        v2 = out["replies"][1]["data"]["clip"]
        self.assertAlmostEqual(v2["speed"], 0.5, delta=0.005)
        self.assertAlmostEqual(v2["end"], 20.0, delta=FRAME)  # 5 s at half speed: the duration was set (10 s)

    def test_an_older_build_refuses(self):
        out = harness("batch", {"scenario": "26.4", "steps": [
            {"action": RISKY_ON[0], "params": RISKY_ON[1]},
            {"action": "apply_ops", "params": {"ops": [speed(speed=2)]}},
            {"action": "apply_ops", "params": {"ops": [{"op": "selection.set", "clips": [V1]}]}}]})
        _, speed_reply, select_reply = out["replies"]
        self.assertEqual((speed_reply["code"], speed_reply["outcome"]), ("UNSUPPORTED", "not_committed"))
        # the selection is set in the documented callback form on every build
        self.assertTrue(select_reply["ok"], select_reply)
        self.assertEqual(select_reply["data"]["results"][0]["readBack"]["method"], "createEmptySelection")

    def test_selection_fallbacks(self):
        steps = [RISKY_ON,
                 ("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1, V2]}]}),
                 ("apply_ops", {"ops": [{"op": "selection.remove", "clips": [V2]}]}),
                 ("query", {"what": "selection"})]
        # only Adobe's documented form (createEmptySelection callback: addItem + setSelection inside it), whether or
        # not createWithTrackItems / removeItem exist; removing every selected clip clears the selection
        for knobs in (None, {"noSelectionWithItems": True}, {"noRemoveItem": True}):
            out = panel_batch(steps, knobs)
            self.assertEqual([r["data"]["results"][0]["readBack"]["method"] for r in out["replies"][1:3]],
                             ["createEmptySelection", "createEmptySelection"], knobs)
            self.assertEqual([e["track"] for e in out["replies"][3]["data"]["entries"]], ["V1"])
        out = panel_batch(steps[:2] + [("apply_ops", {"ops": [{"op": "selection.remove", "clips": [V1, V2]}]})])
        self.assertEqual(out["replies"][2]["data"]["results"][0]["readBack"]["method"], "clearSelection")
        self.assertEqual(out["replies"][2]["data"]["results"][0]["readBack"]["count"], 0)

    def test_off_without_the_dev_flag_and_the_flag_dies_with_the_panel(self):
        steps = [("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1]}], "dryRun": True}),
                 ("apply_ops", {"ops": [{"op": "selection.clear"}]}),
                 ("apply_ops", {"ops": [{"op": "selection.remove", "clips": [V1]}]}),
                 ("query", {"what": "selection"}),
                 RISKY_ON, ("apply_ops", {"ops": [{"op": "selection.clear"}]}),
                 ("api_smoke", {"case": "dev_flags", "riskySelection": False}),
                 ("apply_ops", {"ops": [{"op": "selection.clear"}]})]
        out = panel_batch(steps)
        codes = [(r.get("code"), r.get("outcome")) if not r["ok"] else "ok" for r in out["replies"]]
        off = ("UNSUPPORTED", "not_committed")
        self.assertEqual(codes, [off, off, off, "ok", "ok", "ok", "ok", off])
        self.assertIn("crashed Premiere 27.1 b72", out["replies"][0]["error"])
        self.assertEqual(out["sideEffects"][:4], [0, 0, 0, 0])
        self.assertEqual(panel_batch([("apply_ops", {"ops": [{"op": "selection.clear"}]})])["replies"][0]["code"],
                         "UNSUPPORTED")  # a new panel load: off again

    def test_a_selection_premiere_ignores(self):
        out = panel_batch([RISKY_ON, ("apply_ops", {"ops": [{"op": "selection.set", "clips": [V1]}]})],
                          {"selectionIgnored": True})
        reply = out["replies"][1]
        self.assertEqual((reply["code"], reply["outcome"]), ("TRANSACTION_FAILED", "unknown"), reply)

    def test_dry_runs_and_reads_touch_nothing(self):
        out = panel_batch([RISKY_ON,
                           ("apply_ops", {"ops": [speed(speed=2), {"op": "selection.set", "clips": [V1]}],
                                          "dryRun": True}),
                           ("query", {"what": "clip.speed", "track": "V1", "atSeconds": 5}),
                           ("query", {"what": "selection"})])
        self.assertEqual((out["transactions"], out["sideEffects"][1:]), ([], [0, 0, 0]))
        self.assertEqual(out["replies"][2]["data"]["clip"]["speed"], 1)
        self.assertEqual(out["replies"][3]["data"]["count"], 0)


if __name__ == "__main__":
    unittest.main()
