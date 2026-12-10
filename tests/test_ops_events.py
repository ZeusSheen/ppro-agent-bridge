"""The events category of the generic layer (0.8): the op events.watch and the reads transcript.languages /
transcript.status, in the fake panel (broker/fake_parts/events.py) and the real panel (plugin/lib/ops_events.js in
node, against tests/panel/mocks.js) side by side.

events.watch listens for `seconds` (1 here: the panel really waits), so the harness steps that watch are few. The mocks
fire "ProjectEvent.Dirty" after a transaction, "TrackLockChangedEvent" on a track whose lock changed and
"TrackInfoChangedEvent" after Track#setMute; the fake makes up the same events. Nothing here is measured live: the
evidence is "pending live" (tests/live/cases/events.py). Nothing connects anywhere.

    python -m unittest discover -s tests -p "test_ops_events.py"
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
LABEL = "Agent: test events"
OPS = ("events.watch",)
READS = ("transcript.languages", "transcript.status")
LIVE_CASES = ("events.watch (marker + lock)", "transcript reads",
              "transcript: import, export", "transcript: Speech-to-Text")


def watch(**kw):
    return dict({"op": "events.watch", "seconds": 1}, **kw)


MARKER = {"op": "marker.add", "name": "events test", "atSeconds": 70.0}
LOCK = {"op": "track.set_locked", "track": "V4", "locked": True}
UNLOCK = {"op": "track.set_locked", "track": "V4", "locked": False}


def harness(cmd, req):
    p = subprocess.run([NODE, str(HARNESS), cmd], input=json.dumps(req), capture_output=True, text=True,
                       encoding="utf-8", timeout=120)
    if p.returncode != 0:
        raise AssertionError(f"harness {cmd} exited {p.returncode}: {p.stdout}\n{p.stderr}")
    out = json.loads(p.stdout)
    assert out.get("ok") is True, out
    assert "violations" not in out, out["violations"]
    return out


def panel_batch(steps, mock_knobs=None, **extra):
    return harness("batch", dict(extra, mock=mock_knobs or {}, steps=[{"action": a, "params": p} for a, p in steps]))


def seen(rb):
    return [(e["target"], e["event"]) for e in rb["events"]]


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


# ---------------------------------------------------------------- the spec

class SpecTest(unittest.TestCase):
    def test_the_variants(self):
        self.assertEqual([n for n in VARIANTS if n in OPS], list(OPS))
        self.assertEqual([n for n in QUERY["variants"] if n in READS], list(READS))
        self.assertTrue(VARIANTS["events.watch"]["direct"])
        self.assertFalse(VARIANTS["events.watch"].get("removes"))

    def test_evidence_names_a_live_case(self):
        out = subprocess.run([sys.executable, "-X", "utf8", str(UXP_LIVE), "--list"], capture_output=True, text=True,
                             encoding="utf-8", timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        cases = [line.split("  ")[0].strip() for line in out.stdout.splitlines() if line and not line.startswith(" ")]
        evidence = VARIANTS["events.watch"]["evidence"]
        self.assertTrue(spec.live_case(evidence), evidence)
        self.assertIn(spec.live_case(evidence), cases)
        for case in LIVE_CASES:
            self.assertIn(case, cases)

    def test_param_checks(self):
        cases = [
            ({"ops": [watch(seconds=31)]}, ["params.ops[0].seconds: must be <= 30"]),
            ({"ops": [watch(seconds=0.5)]}, ["params.ops[0].seconds: must be >= 1"]),
            ({"ops": [{"op": "events.watch"}]}, ["params.ops[0].seconds: required"]),
            ({"ops": [watch(targets=[])]}, ["params.ops[0].targets: needs at least 1 item"]),
        ]
        for params, want in cases:
            with self.subTest(params=params):
                got = spec.check_params("apply_ops", params)
                self.assertEqual(len(got), 1, got)
                self.assertTrue(got[0].startswith(want[0].split(":")[0]), got)
        self.assertTrue(spec.check_params("apply_ops", {"ops": [watch(targets=["nope"])]}))
        self.assertEqual(spec.check_params("query", {"what": "transcript.status"}), ["params.item: required"])
        self.assertEqual(spec.check_params("query", {"what": "transcript.languages", "x": 1}), ["params.x: unknown param"])


# ---------------------------------------------------------------- the fake panel

class FakeEventsTest(FakeCase):
    def test_a_watch_sees_the_requests_own_changes(self):
        data = self.ok("apply_ops", {"ops": [watch(triggerTest=True), MARKER, LOCK], "undoLabel": LABEL})
        self.assertEqual((data["notUndoable"], data["verified"]), (["events.watch"], True))
        rb = data["results"][0]["readBack"]
        self.assertEqual(seen(rb), [("project", "ProjectEvent.Dirty"), ("V4", "TrackLockChangedEvent"),
                                    ("V4", "TrackInfoChangedEvent"), ("V4", "TrackInfoChangedEvent")])
        self.assertEqual(rb["listeners"]["added"], rb["listeners"]["removed"])
        self.assertEqual(rb["listeners"]["added"], 9 + 3 + 8 * 3 + 5 + 1)
        self.assertEqual(rb["trigger"], {"track": "V4", "muted": False, "flipped": True, "restored": True})
        self.assertEqual(list(fake.TRANSACTIONS), [LABEL])
        self.ok("apply_ops", {"ops": [UNLOCK]})

    def test_a_quiet_watch_is_verified_and_a_dry_run_lists_the_names(self):
        rb = self.ok("apply_ops", {"ops": [watch(targets=["project", "workspace"])]})["results"][0]["readBack"]
        self.assertEqual((rb["count"], rb["listeners"]["added"]), (0, 10))
        dry = self.ok("apply_ops", {"ops": [watch(targets=["snap"])], "dryRun": True})
        self.assertEqual([x["target"] for x in dry["results"][0]["after"]["listening"]], ["snap"])
        self.assertEqual(len(dry["results"][0]["after"]["listening"][0]["events"]), 7)

    def test_transcript_reads(self):
        langs = self.ok("query", {"what": "transcript.languages"})
        self.assertEqual({e["languageCode"]: e["packAvailable"] for e in langs["entries"]}["ko-KR"], False)
        self.assertTrue(all(e["packAvailable"] for e in langs["entries"] if e["languageCode"] != "ko-KR"))
        st = self.ok("query", {"what": "transcript.status", "item": "interview.mp4", "parse": True})["entries"][0]
        self.assertEqual((st["item"], st["hasTranscript"], st["parsed"], st["speechToTextRunning"]),
                         ("interview.mp4", True, True, False))
        self.assertGreater(st["words"], 0)
        st = self.ok("query", {"what": "transcript.status", "item": "broll_city.mp4"})["entries"][0]
        self.assertEqual((st["hasTranscript"], st["words"], "parsed" in st), (False, None, False))
        self.fails("query", {"what": "transcript.status", "item": "title.mov"}, "AMBIGUOUS")
        self.fails("query", {"what": "transcript.status", "item": "EN"}, "BAD_PARAMS")
        self.fails("query", {"what": "transcript.status", "item": "nope.mov"}, "NOT_FOUND")


# ---------------------------------------------------------------- the panel against the mocks

@unittest.skipIf(NODE is None, "node is not installed")
class PanelParityTest(FakeCase):
    STEPS = [
        ("query", {"what": "transcript.languages"}),
        ("query", {"what": "transcript.status", "item": "interview.mp4", "parse": True}),
        ("query", {"what": "transcript.status", "item": "broll_city.mp4"}),
        ("query", {"what": "transcript.status", "item": "nope.mov"}),
        ("apply_ops", {"ops": [watch(triggerTest=True), MARKER, LOCK], "dryRun": True}),
        ("apply_ops", {"ops": [watch(triggerTest=True, subscribe=True), MARKER, LOCK], "undoLabel": LABEL}),
        ("apply_ops", {"ops": [UNLOCK]}),
        ("apply_ops", {"ops": [watch(seconds=40)]}),
        ("apply_ops", {"ops": [watch(targets=["nope"])]}),
    ]

    def test_the_panel_answers_like_the_fake(self):
        want = [self.call(a, copy.deepcopy(p)) for a, p in self.STEPS]
        fake_tx = list(fake.TRANSACTIONS)
        out = panel_batch(self.STEPS)
        for i, ((action, params), w, g) in enumerate(zip(self.STEPS, want, out["replies"])):
            self.assertEqual((g["ok"], g.get("code"), g.get("outcome")), (w["ok"], w.get("code"), w.get("outcome")),
                             f"step {i}: panel {g.get('error')} / fake {w.get('error')}")
            if not g["ok"]:
                continue
            self.assertEqual(set(g["data"]), set(w["data"]), i)
            if action == "apply_ops":
                self.assertEqual([r.get("verified") for r in g["data"]["results"]],
                                 [r.get("verified") for r in w["data"]["results"]], i)
                for key in ("readBack", "after", "target"):
                    self.assertEqual([set(r.get(key) or {}) - {"subscribe"} for r in g["data"]["results"]],
                                     [set(r.get(key) or {}) - {"subscribe"} for r in w["data"]["results"]], (i, key))
            else:  # the mocks list 8 languages, the fake 19: the shape is compared
                self.assertEqual({frozenset(e) for e in g["data"]["entries"]}, {frozenset(e) for e in w["data"]["entries"]}, i)
        self.assertEqual(out["transactions"], fake_tx)
        rb, frb = out["replies"][5]["data"]["results"][0]["readBack"], want[5]["data"]["results"][0]["readBack"]
        self.assertEqual(seen(rb), seen(frb))
        self.assertEqual(rb["listeners"], frb["listeners"])
        self.assertEqual(rb["trigger"], frb["trigger"])
        self.assertGreaterEqual(rb["seconds"], 1.0)
        self.assertEqual(rb["subscribe"]["errors"], [])
        self.assertEqual(rb["subscribe"]["calls"], 8 * 3 + 5)  # every track and the encoder, each event name
        self.assertEqual(out["replies"][4]["data"]["results"][0]["after"],
                         want[4]["data"]["results"][0]["after"])
        st = out["replies"][1]["data"]["entries"][0]
        self.assertEqual((st["hasTranscript"], st["parsed"], st["words"] > 0), (True, True, True))
        self.assertEqual(out["sideEffects"][:5], [0, 0, 0, 0, 0])

    def test_subscribe_errors_are_reported_and_the_watch_still_runs(self):
        out = panel_batch([("apply_ops", {"ops": [watch(targets=["tracks"], subscribe=True), LOCK]})],
                          {"subscribeThrows": True})
        rb = out["replies"][0]["data"]["results"][0]["readBack"]
        self.assertEqual(rb["subscribe"]["ok"], 0)
        self.assertIn("Illegal Parameter type", rb["subscribe"]["errors"][0]["error"])
        self.assertEqual(seen(rb), [("V4", "TrackLockChangedEvent")])
        self.assertTrue(out["replies"][0]["data"]["verified"])

    def test_stale_tracks_come_off_through_fresh_objects(self):
        """A track object fetched before the transaction is stale after it (knob staleTracks: reading it is a violation,
        which harness() refuses): the listeners come off through the tracks fetched again."""
        out = panel_batch([("apply_ops", {"ops": [watch(targets=["tracks", "sequence"]), LOCK], "undoLabel": LABEL})],
                          {"staleTracks": True})
        data = out["replies"][0]["data"]
        rb = data["results"][0]["readBack"]
        self.assertTrue(data["verified"], rb)
        self.assertEqual(rb["listeners"], {"added": 27, "failed": 0, "removed": 27, "removeFailed": 0, "refetched": 24})
        self.assertEqual(seen(rb), [("V4", "TrackLockChangedEvent")])

    def test_an_older_build_refuses(self):
        out = harness("batch", {"scenario": "26.4", "steps": [
            {"action": "apply_ops", "params": {"ops": [watch(targets=["workspace"])]}}]})
        self.assertEqual((out["replies"][0]["code"], out["replies"][0]["outcome"]), ("UNSUPPORTED", "not_committed"))


if __name__ == "__main__":
    unittest.main()
