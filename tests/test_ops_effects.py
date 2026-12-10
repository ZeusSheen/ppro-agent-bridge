"""The effects category of the generic layer (0.8): the ops effect.set_instance_name / mogrt.set_text and the reads
effect.components / keyframes.interpolation / mogrt.text, in the fake panel (broker/fake_parts/effects.py) and the real
panel (plugin/lib/ops_effects.js in node, against tests/panel/mocks.js) side by side.

The panel runs with the mock knobs staleClips (a track item fetched before a transaction throws after it: a read-back
that reuses the plan's clip is a violation here) and mogrtClips (a MOGRT clip on V3, the same one
fake_parts/effects.seed_mogrt puts in the fake). The mocks' MogrtText setters apply a macrotask after they are called,
so an op that builds its Action without awaiting them writes the old value and fails its read-back. Nothing here is
measured live: the evidence of both ops is "pending live" (tests/live/cases/effects.py). Nothing connects anywhere.

    python -m unittest discover -s tests -p "test_ops_effects.py"
"""

import helpers  # noqa: F401  (first: points PPRO_BRIDGE_URL at a dead port, so nothing here can reach 8017)

import copy
import json
import os
import shutil
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import REPO

for _p in (REPO, REPO / "broker"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ppro_bridge import spec  # noqa: E402

import fake_panel as fake  # noqa: E402
from fake_parts import effects as fake_effects  # noqa: E402

HARNESS = REPO / "tests" / "panel" / "harness.js"
UXP_LIVE = REPO / "tests" / "live" / "uxp_live.py"
NODE = shutil.which("node")
VARIANTS = spec.action("apply_ops")["params"]["ops"]["items"]["variants"]
QUERY = spec.action("query")
LABEL = "Agent: test effects"
OPS = ("mogrt.insert", "preset.save", "effect.set_instance_name", "mogrt.set_text", "effect.insert",
       "keyframes.set_interpolation")
READS = ("effect.components", "keyframes.interpolation", "mogrt.text", "mogrt.installed_path")
LIVE_CASES = ("preset.save", "effect.set_instance_name", "mogrt.set_text", "keyframes.interpolation (write)",
              "effects reads", "ObjectMaskUtils.hasObjectMask",
              "mogrt: insert and remove", "mogrt: text")
# The MOGRT clip on V3 (20-25 s): three text layers (the second's font size locked, the third mixed styling) and a
# comment; the fourth / fifth layers repeat a text (AMBIGUOUS) and are keyframed.
MOGRT = {"track": "V3", "start": 20.0, "end": 25.0, "comment": "a note",
         "layers": [{"text": "Hello", "fontName": "Inter-Bold", "fontSize": 80.0},
                    {"text": "World", "editable": {"fontSize": False}},
                    {"text": "Mixed", "uniformStyling": False},
                    {"text": "Twice"}, {"text": "Twice", "keyframed": True}]}
MOCK = {"staleClips": True, "mogrtClips": [MOGRT]}
# The mocks' V2 b-roll (10-15 s, source 2-7 s; Motion > Rotation keyed at media 3 s and 5 s, 0 and 90), which the
# fake's default timeline lacks: added to the fake with the mocks' chain order (Motion, Opacity).
BROLL = {"name": "broll_city.mp4", "start": 10.0, "end": 15.0, "inPoint": 2.0, "outPoint": 7.0, "scale": 100.0}
V1 = {"track": "V1", "atSeconds": 5.0}
V2 = {"track": "V2", "atSeconds": 12.0}
V3 = {"track": "V3", "atSeconds": 21.0}
ROTATION = dict(V2, matchName="AE.ADBE Motion", index=4)
HOLD_ROTATION = ("set_params", {"videoTrack": 1, "atSeconds": 12, "undoLabel": LABEL,
                                "components": [{"matchName": "AE.ADBE Motion", "params": [{"index": 4, "interpolation": "hold"}]}]})


def name_op(**kw):
    return dict({"op": "effect.set_instance_name", "track": "V1", "atSeconds": 5.0, "matchName": "AE.ADBE Motion",
                 "name": "Push in"}, **kw)


def text_op(**kw):
    return dict({"op": "mogrt.set_text", "track": "V3", "atSeconds": 21.0, "layer": 0}, **kw)


def seed_fake():
    fake.reset()
    clip = copy.deepcopy(BROLL)
    motion, opacity = fake.make_component("AE.ADBE Motion"), fake.make_component("AE.ADBE Opacity")
    rotation = motion["params"][4]
    rotation["keyframed"] = True
    rotation["keyframes"] = [{"t": 3.0, "value": 0.0}, {"t": 5.0, "value": 90.0}]
    clip["components"] = [motion, opacity]
    fake.STATE["video"][1].append(clip)
    fake_effects.seed_mogrt(copy.deepcopy(MOGRT))
    for kind in ("video", "audio"):  # the fake makes a clip's chain on first use: made now, a read changes nothing after
        for clips in fake.STATE[kind]:
            for clip in clips:
                fake.chain(clip, kind)


def harness(cmd, req):
    p = subprocess.run([NODE, str(HARNESS), cmd], input=json.dumps(req), capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError(f"harness {cmd} exited {p.returncode}: {p.stdout}\n{p.stderr}")
    out = json.loads(p.stdout)
    assert out.get("ok") is True, out
    assert "violations" not in out, out["violations"]  # a stale track item lands here
    return out


def panel_batch(steps, mock_knobs=None, **extra):
    knobs = dict(MOCK, **(mock_knobs or {}))
    return harness("batch", dict(extra, mock=knobs, steps=[{"action": a, "params": p} for a, p in steps]))


def state():
    """The fake's timeline as JSON."""
    return json.dumps({k: fake.STATE.get(k) for k in ("video", "audio")}, sort_keys=True, default=str)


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

    def read(self, what, **params):
        return self.ok("query", dict(params, what=what))


# ---------------------------------------------------------------- the spec

class SpecTest(unittest.TestCase):
    def test_the_variants(self):
        self.assertEqual([n for n in VARIANTS if n in OPS], list(OPS))
        self.assertEqual([n for n in QUERY["variants"] if n in READS], list(READS))
        self.assertEqual([n for n in OPS if VARIANTS[n].get("direct") or VARIANTS[n].get("removes")],
                         ["mogrt.insert", "preset.save"])  # fix-live-6: set_interpolation is an Action now
        self.assertEqual(VARIANTS["mogrt.insert"]["properties"]["path"]["extensions"], [".mogrt"])
        self.assertFalse(VARIANTS["preset.save"].get("removes"))
        self.assertEqual(VARIANTS["mogrt.set_text"]["requireOneOf"],
                         [["text", "fontName", "fontSize", "allCaps", "smallCaps", "fauxBold", "fauxItalic"]])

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
        for case in LIVE_CASES:
            self.assertIn(case, cases)

    def test_param_checks(self):
        cases = [
            ({"ops": [text_op()]}, ["params.ops[0]: needs one of text, fontName, fontSize, allCaps, smallCaps, fauxBold, fauxItalic"]),
            ({"ops": [text_op(fontSize="9")]}, ["params.ops[0].fontSize: expected number, got str"]),
            ({"ops": [{"op": "mogrt.set_text", "track": "V3", "atSeconds": 21, "text": "x"}]}, ["params.ops[0].layer: required"]),
            ({"ops": [name_op(occurrence=0)]}, ["params.ops[0].occurrence: must be >= 1"]),
            ({"ops": [name_op(name=None)]}, ["params.ops[0].name: required"]),
        ]
        for params, want in cases:
            with self.subTest(params=params):
                self.assertEqual(spec.check_params("apply_ops", params), want)
        self.assertEqual(spec.check_params("query", dict(ROTATION, what="keyframes.interpolation", index=-1)),
                         ["params.index: must be >= 0"])
        self.assertEqual(spec.check_params("query", {"what": "mogrt.text", "track": "V3"}), ["params.atSeconds: required"])
        self.assertEqual(spec.check_params("query", dict(V1, what="effect.components", matchName="x")),
                         ["params.matchName: unknown param"])


# ---------------------------------------------------------------- the fake panel

class FakeEffectsTest(FakeCase):
    def test_components_and_instance_names(self):
        before = state()
        d = self.read("effect.components", **V1)
        self.assertEqual([(e["matchName"], e["instanceName"], e["occurrence"], e["hasObjectMask"]) for e in d["entries"]],
                         [("AE.ADBE Opacity", "Opacity", 1, False), ("AE.ADBE Motion", "Motion", 1, False)])
        self.assertEqual(self.read("effect.components", track="A1", atSeconds=5)["entries"][0]["hasObjectMask"], None)
        dry = self.apply([name_op()], dryRun=True)
        self.assertEqual((state(), fake.TRANSACTIONS), (before, []))
        self.assertEqual(dry["results"][0]["before"], {"instanceName": "Motion"})
        self.assertNotIn("readBack", dry["results"][0])
        data = self.apply([name_op()])
        self.assertEqual((data["verified"], fake.TRANSACTIONS), (True, [LABEL]))
        self.assertEqual(data["results"][0]["readBack"], {"instanceName": "Push in"})
        motion = [e for e in self.read("effect.components", **V1)["entries"] if e["matchName"] == "AE.ADBE Motion"][0]
        self.assertEqual((motion["instanceName"], motion["displayName"]), ("Push in", "Motion"))

    def test_instance_name_refusals(self):
        before = state()
        for op, code in [(name_op(track="A1"), "UNSUPPORTED"), (name_op(name=""), "BAD_PARAMS"),
                         (name_op(matchName="AE.ADBE Crop"), "NOT_FOUND"), (name_op(occurrence=2), "NOT_FOUND"),
                         (name_op(atSeconds=99), "NOT_FOUND"), (name_op(track="X1"), "BAD_PARAMS")]:
            with self.subTest(op=op):
                self.fails("apply_ops", {"ops": [op]}, code)
        reply = self.fails("apply_ops", {"ops": [name_op(), name_op(name="Other")]}, "BAD_PARAMS")
        self.assertIn("both set instanceName of", reply["error"])
        self.assertEqual((state(), fake.TRANSACTIONS), (before, []))

    def test_an_instance_name_premiere_ignores_is_verify_failed(self):
        fake.STATE["instanceNameIgnored"] = True
        reply = self.fails("apply_ops", {"ops": [name_op()], "undoLabel": LABEL}, "VERIFY_FAILED", "committed")
        self.assertEqual(reply["data"]["results"][0]["readBack"], {"instanceName": "Motion"})

    def test_interpolation_reads_each_key(self):
        d = self.read("keyframes.interpolation", **ROTATION)
        self.assertEqual(d["clip"]["param"], "Rotation")
        self.assertEqual([(e["t"], e["sequenceSeconds"], e["value"], e["mode"], e["modeName"]) for e in d["entries"]],
                         [(3.0, 11.0, 0.0, 0, "LINEAR"), (5.0, 13.0, 90.0, 0, "LINEAR")])
        self.ok(*HOLD_ROTATION)
        d = self.read("keyframes.interpolation", **ROTATION)
        self.assertEqual([(e["mode"], e["modeName"]) for e in d["entries"]], [(4, "HOLD"), (4, "HOLD")])
        none = self.read("keyframes.interpolation", **dict(V1, matchName="AE.ADBE Opacity", index=0))
        self.assertEqual((none["count"], none["entries"], none["clip"]["timeVarying"]), (0, [], False))
        self.fails("query", dict(ROTATION, what="keyframes.interpolation", index=40), "NOT_FOUND")
        self.fails("query", dict(ROTATION, what="keyframes.interpolation", matchName="AE.ADBE Crop"), "NOT_FOUND")

    def test_mogrt_text_lists_layers_and_comments(self):
        d = self.read("mogrt.text", **V3)
        self.assertEqual([(e["kind"], e["layer"], e["text"]) for e in d["entries"]],
                         [("text", 0, "Hello"), ("text", 1, "World"), ("text", 2, "Mixed"), ("text", 3, "Twice"),
                          ("text", 4, "Twice"), ("comment", None, "a note")])
        first, mixed = d["entries"][0], d["entries"][2]
        self.assertEqual((first["fontName"], first["fontSize"], first["uniformStyling"]), ("Inter-Bold", 80.0, True))
        self.assertEqual((mixed["fontName"], mixed["fontSize"], mixed["uniformStyling"]), (None, None, False))
        self.assertEqual(d["entries"][1]["editable"], {"fontName": True, "fontSize": False, "fauxStyles": True})
        self.assertEqual(self.read("mogrt.text", **V1)["count"], 0)

    def test_set_text_by_number_and_by_text(self):
        before = state()
        dry = self.apply([text_op(text="Hi", fontSize=60.0, fauxBold=True)], dryRun=True)
        self.assertEqual((state(), fake.TRANSACTIONS), (before, []))
        self.assertEqual(dry["results"][0]["before"], {"text": "Hello", "fontSize": 80.0, "fauxBold": False})
        data = self.apply([text_op(text="Hi", fontSize=60.0, fauxBold=True)])
        self.assertTrue(data["verified"])
        self.assertEqual(data["results"][0]["readBack"], {"values": {"text": "Hi", "fontSize": 60.0, "fauxBold": True},
                                                          "ignored": []})
        data = self.apply([text_op(layer="World", text="Earth", allCaps=True, smallCaps=True, fauxItalic=True,
                                   fontName="Inter-Regular")])
        self.assertTrue(data["verified"])
        self.assertEqual(data["results"][0]["target"]["layer"], 1)
        d = self.read("mogrt.text", **V3)
        self.assertEqual([e["text"] for e in d["entries"][:2]], ["Hi", "Earth"])
        self.assertEqual((d["entries"][1]["allCaps"], d["entries"][1]["fontName"]), (True, "Inter-Regular"))
        self.assertEqual(fake.TRANSACTIONS, [LABEL, LABEL])

    def test_set_text_refusals(self):
        before = state()
        for op, code in [(text_op(layer=-1, text="x"), "BAD_PARAMS"), (text_op(layer=True, text="x"), "BAD_PARAMS"),
                         (text_op(layer="", text="x"), "BAD_PARAMS"), (text_op(fontSize=0), "BAD_PARAMS"),
                         (text_op(fontName=""), "BAD_PARAMS"), (text_op(layer=9, text="x"), "NOT_FOUND"),
                         (text_op(layer="Nope", text="x"), "NOT_FOUND"), (text_op(layer="Twice", text="x"), "AMBIGUOUS"),
                         (text_op(layer=1, fontSize=20), "PRECONDITION_FAILED"), (text_op(layer=4, text="x"), "KEYFRAMED"),
                         (text_op(track="A1", atSeconds=5, text="x"), "UNSUPPORTED"),
                         (text_op(track="V1", atSeconds=5, text="x"), "NOT_FOUND")]:
            with self.subTest(op=op):
                self.fails("apply_ops", {"ops": [op]}, code)
        reply = self.fails("apply_ops", {"ops": [text_op(text="a"), text_op(layer="Hello", fontSize=10)]}, "BAD_PARAMS")
        self.assertIn("both set mogrtText of", reply["error"])
        self.assertEqual((state(), fake.TRANSACTIONS), (before, []))

    def test_a_key_premiere_ignores_is_named(self):
        fake.STATE["mogrtIgnored"] = ["fontSize"]
        reply = self.fails("apply_ops", {"ops": [text_op(text="Hi", fontSize=60.0)], "undoLabel": LABEL},
                           "VERIFY_FAILED", "committed")
        rb = reply["data"]["results"][0]["readBack"]
        self.assertEqual((rb["values"], rb["ignored"]), ({"text": "Hi", "fontSize": 80.0}, ["fontSize"]))
        self.assertIn("fontSize reads 80.0, asked 60.0", rb["problems"][0])

    def test_reads_change_nothing(self):
        before = state()
        for what, params in (("effect.components", V2), ("keyframes.interpolation", ROTATION), ("mogrt.text", V3)):
            self.read(what, **params)
        self.fails("query", dict(V1, what="effect.components", atSeconds=99), "NOT_FOUND")
        self.assertEqual((state(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))


# ---------------------------------------------------------------- the panel beside the fake

@unittest.skipIf(NODE is None, "node is not installed")
class PanelParityTest(FakeCase):
    """The same requests through the panel (mocks) and the fake (seeded the same way): the same ok / code / outcome, the
    same per-op verified, result and read-back keys, the same transactions."""

    SCENARIOS = {
        "instance name": [
            ("query", dict(V1, what="effect.components")),
            ("apply_ops", {"ops": [name_op()], "dryRun": True}),
            ("apply_ops", {"ops": [name_op(), name_op(track="V2", atSeconds=12, matchName="AE.ADBE Opacity", name="Fade")],
                           "undoLabel": LABEL}),
            ("query", dict(V2, what="effect.components")),
            ("apply_ops", {"ops": [name_op(track="A1")]}),
            ("apply_ops", {"ops": [name_op(occurrence=2)]}),
            ("apply_ops", {"ops": [name_op(name="")]}),
            ("query", {"what": "effect.components", "track": "A1", "atSeconds": 5})],
        "interpolation": [
            ("query", dict(ROTATION, what="keyframes.interpolation")),
            HOLD_ROTATION,
            ("query", dict(ROTATION, what="keyframes.interpolation")),
            ("query", dict(V1, what="keyframes.interpolation", matchName="AE.ADBE Opacity", index=0)),
            ("query", dict(ROTATION, what="keyframes.interpolation", index=40))],
        "mogrt text": [
            ("query", dict(V3, what="mogrt.text")),
            ("apply_ops", {"ops": [text_op(text="Hi", fontSize=60.0, fauxBold=True)], "dryRun": True}),
            ("apply_ops", {"ops": [text_op(text="Hi", fontSize=60.0, fauxBold=True)], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [text_op(layer="World", text="Earth", allCaps=True, fontName="Inter-Regular")],
                           "undoLabel": LABEL}),
            ("query", dict(V3, what="mogrt.text")),
            ("query", dict(V1, what="mogrt.text"))],
        "insert and set interpolation": [
            ("apply_ops", {"ops": [{"op": "effect.insert", "track": "V1", "atSeconds": 5, "index": 2,
                                    "matchName": "AE.ADBE Gaussian Blur 2"}], "dryRun": True}),
            ("apply_ops", {"ops": [{"op": "effect.insert", "track": "V1", "atSeconds": 5, "index": 2,
                                    "matchName": "AE.ADBE Gaussian Blur 2"},
                                   {"op": "effect.insert", "track": "A1", "atSeconds": 5, "index": 0,
                                    "displayName": "DeNoise"}], "undoLabel": LABEL}),
            ("query", dict(V1, what="effect.components")),
            ("apply_ops", {"ops": [{"op": "effect.insert", "track": "V1", "atSeconds": 5, "index": 9,
                                    "matchName": "AE.ADBE Gaussian Blur 2"}]}),
            ("apply_ops", {"ops": [{"op": "effect.insert", "track": "V1", "atSeconds": 5, "index": 0,
                                    "displayName": "DeNoise"}]}),
            ("apply_ops", {"ops": [{"op": "effect.insert", "track": "V1", "atSeconds": 5, "index": 0,
                                    "matchName": "AE.ADBE No Such"}]}),
            HOLD_ROTATION,
            ("apply_ops", {"ops": [dict(ROTATION, op="keyframes.set_interpolation", mode="linear")],
                           "undoLabel": LABEL}),
            ("query", dict(ROTATION, what="keyframes.interpolation")),
            ("apply_ops", {"ops": [dict(V1, op="keyframes.set_interpolation", matchName="AE.ADBE Opacity", index=0,
                                        mode="hold")]}),
            ("apply_ops", {"ops": [dict(ROTATION, op="keyframes.set_interpolation", mode="wobbly")]})],
        "mogrt refusals": [
            ("apply_ops", {"ops": [text_op(layer=-1, text="x")]}),
            ("apply_ops", {"ops": [text_op(fontSize=0)]}),
            ("apply_ops", {"ops": [text_op(layer=9, text="x")]}),
            ("apply_ops", {"ops": [text_op(layer="Twice", text="x")]}),
            ("apply_ops", {"ops": [text_op(layer=1, fontSize=20)]}),
            ("apply_ops", {"ops": [text_op(layer=4, text="x")]}),
            ("apply_ops", {"ops": [text_op(track="A1", atSeconds=5, text="x")]}),
            ("apply_ops", {"ops": [text_op(track="V1", atSeconds=5, text="x")]}),
            ("apply_ops", {"ops": [text_op(text="a"), text_op(layer="Hello", fontSize=10)]})],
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
                if action == "query":
                    self.assertEqual(set(g["data"]["clip"]), set(w["data"]["clip"]), params)
                    self.assertEqual([set(e) for e in g["data"]["entries"]], [set(e) for e in w["data"]["entries"]], params)
        self.assertEqual(out["transactions"], fake_tx)
        return out, want

    def test_the_panel_answers_like_the_fake(self):
        for name, steps in self.SCENARIOS.items():
            with self.subTest(scenario=name):
                self.run_both(steps)

    @staticmethod
    def preset_steps(folder):
        def save(**kw):
            return dict({"op": "preset.save", "track": "V1", "atSeconds": 5.0, "components": ["AE.ADBE Motion"],
                         "path": str(Path(folder) / "a.prfpset"), "name": "Push in"}, **kw)
        return [
            ("apply_ops", {"ops": [save()], "dryRun": True}),
            ("apply_ops", {"ops": [save(description="from the bridge")], "undoLabel": LABEL}),
            ("apply_ops", {"ops": [save()]}),
            ("apply_ops", {"ops": [save(path=str(Path(folder) / "none" / "x.prfpset"))]}),
            ("apply_ops", {"ops": [save(path=str(Path(folder) / "x.txt"))]}),
            ("apply_ops", {"ops": [save(path=str(Path(folder) / "c.prfpset"), components=["AE.ADBE Nope"])]}),
            ("apply_ops", {"ops": [save(path=str(Path(folder) / "c.prfpset"), components=["AE.ADBE Motion", "AE.ADBE Motion"])]}),
            ("apply_ops", {"ops": [save(path=str(Path(folder) / "c.prfpset"), components=[])]}),
            ("apply_ops", {"ops": [save(path=str(Path(folder) / "c.prfpset"), components=[7])]}),
            ("apply_ops", {"ops": [save(path=str(Path(folder) / "c.prfpset"), track="A1")]}),
            ("apply_ops", {"ops": [save(path=str(Path(folder) / "b.prfpset"), components=[1, 0], timingMode="in")],
                           "undoLabel": LABEL})]

    def test_preset_save(self):
        """preset.save (EffectPresets.createFile, a direct call): the same answers from the panel (mocks) and the fake,
        each writing into a folder of its own; a dry run writes nothing; no transaction."""
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            seed_fake()
            want = [self.call(act, copy.deepcopy(p)) for act, p in self.preset_steps(a)]
            out = panel_batch(self.preset_steps(b))
            for i, (w, g) in enumerate(zip(want, out["replies"])):
                self.assertEqual((g["ok"], g.get("code"), g.get("outcome")), (w["ok"], w.get("code"), w.get("outcome")),
                                 f"step {i}: panel {g.get('error')} / fake {w.get('error')}")
                if g["ok"]:
                    self.assertEqual([r.get("verified") for r in g["data"]["results"]],
                                     [r.get("verified") for r in w["data"]["results"]], i)
                    self.assertEqual([set(r.get("readBack") or {}) for r in g["data"]["results"]],
                                     [set(r.get("readBack") or {}) for r in w["data"]["results"]], i)
            self.assertEqual((out["transactions"], list(fake.TRANSACTIONS)), ([], []))
            for folder in (a, b):
                self.assertEqual(sorted(x.name for x in Path(folder).iterdir()), ["a.prfpset", "b.prfpset"])
                self.assertTrue((Path(folder) / "a.prfpset").read_text(encoding="utf-8").startswith("<?xml"))
            data = out["replies"][1]["data"]
            self.assertEqual((data["notUndoable"], data["results"][0]["readBack"]["exists"]), (["preset.save"], True))
            self.assertEqual(data["results"][0]["after"]["components"], ["AE.ADBE Motion"])
            self.assertEqual(out["replies"][10]["data"]["results"][0]["after"]["timingMode"], "in")
            self.assertEqual([r.get("code") for r in out["replies"][2:10]],
                             ["PRECONDITION_FAILED", "NOT_FOUND", "BAD_PARAMS", "NOT_FOUND", "BAD_PARAMS", "BAD_PARAMS",
                              "NOT_FOUND", "UNSUPPORTED"])
            self.assertEqual(fake.STATE["presetFiles"][0]["components"], ["AE.ADBE Motion"])

    def test_the_values_agree(self):
        out, want = self.run_both(self.SCENARIOS["interpolation"])
        for i in (0, 2):
            got, fake_entries = out["replies"][i]["data"]["entries"], want[i]["data"]["entries"]
            self.assertEqual([(e["t"], e["sequenceSeconds"], e["value"], e["mode"], e["modeName"], e["source"]) for e in got],
                             [(e["t"], e["sequenceSeconds"], e["value"], e["mode"], e["modeName"], e["source"]) for e in fake_entries])
        self.assertEqual([e["modeName"] for e in out["replies"][2]["data"]["entries"]], ["HOLD", "HOLD"])
        out, want = self.run_both(self.SCENARIOS["mogrt text"])
        for i in (0, 4):
            self.assertEqual(out["replies"][i]["data"]["entries"], want[i]["data"]["entries"], i)
        out, want = self.run_both(self.SCENARIOS["instance name"])
        names = lambda d: sorted((e["matchName"], e["instanceName"], e["hasObjectMask"]) for e in d["entries"])  # noqa: E731
        for i in (0, 3, 7):
            self.assertEqual(names(out["replies"][i]["data"]), names(want[i]["data"]), i)


@unittest.skipIf(NODE is None, "node is not installed")
class PanelTest(unittest.TestCase):
    """What only the panel shows: awaited setters, the fallbacks, older builds."""

    def test_one_transaction_one_label_and_reads_touch_nothing(self):
        out = panel_batch([("query", dict(V3, what="mogrt.text")), ("query", dict(V1, what="effect.components")),
                           ("query", dict(ROTATION, what="keyframes.interpolation")),
                           ("apply_ops", {"ops": [name_op(), text_op(text="Hi")], "dryRun": True}),
                           ("apply_ops", {"ops": [name_op(), text_op(text="Hi")], "undoLabel": LABEL})])
        self.assertEqual(out["sideEffects"], [0, 0, 0, 0, 1])
        self.assertEqual(out["transactions"], [LABEL])
        self.assertTrue(out["replies"][4]["data"]["verified"], out["replies"][4])

    def test_text_held_another_way_is_found_and_set(self):
        """Live b72 (9 Dec): mogrt.text found no MogrtText (instanceof) on Basic Title.mogrt. A text layer with
        MogrtText's methods under another class, and one held as an Essential Graphics JSON string, are read and
        written too; `source` says which."""
        clip = {"track": "V3", "start": 20.0, "end": 25.0,
                "layers": [{"text": "Hello", "fontSize": 80.0, "as": "like"},
                           {"text": "World", "fontName": "Inter-Bold", "as": "json", "editable": {"fontName": False}}]}
        q = ("query", dict(V3, what="mogrt.text"))
        ops = [text_op(text="Hi", fontSize=60.0, allCaps=True), text_op(layer=1, text="Earth", fontSize=40.0, fauxBold=True)]
        out = panel_batch([q, ("apply_ops", {"ops": ops, "dryRun": True}), q,
                           ("apply_ops", {"ops": ops, "undoLabel": LABEL}), q,
                           ("apply_ops", {"ops": [text_op(layer=1, fontName="Arial")]})], {"mogrtClips": [clip]})
        first, dry, same, wrote, now, locked = out["replies"]
        e = first["data"]["entries"]
        self.assertEqual([(x["layer"], x["source"], x["text"]) for x in e], [(0, "MogrtText-like", "Hello"), (1, "json", "World")])
        self.assertEqual((e[1]["fontName"], e[1]["fontSize"], e[1]["uniformStyling"], e[1]["editable"]),
                         ("Inter-Bold", 50, True, {"fontName": False, "fontSize": True, "fauxStyles": True}))
        self.assertTrue(dry["ok"], dry)
        self.assertEqual(same["data"], first["data"])  # the dry run changed nothing
        self.assertTrue(wrote["ok"], wrote)
        self.assertTrue(wrote["data"]["verified"])
        e = now["data"]["entries"]
        self.assertEqual((e[0]["text"], e[0]["fontSize"], e[0]["allCaps"]), ("Hi", 60.0, True))
        self.assertEqual((e[1]["text"], e[1]["fontSize"], e[1]["fauxBold"], e[1]["source"]), ("Earth", 40.0, True, "json"))
        self.assertEqual((locked["code"], locked["outcome"]), ("PRECONDITION_FAILED", "not_committed"))
        self.assertEqual(out["transactions"], [LABEL])

    def test_a_key_premiere_ignores_is_named(self):
        out = panel_batch([("apply_ops", {"ops": [text_op(text="Hi", fontSize=60.0)], "undoLabel": LABEL})],
                          {"mogrtIgnored": ["fontSize"]})
        reply = out["replies"][0]
        self.assertEqual((reply["code"], reply["outcome"]), ("VERIFY_FAILED", "committed"), reply)
        rb = reply["data"]["results"][0]["readBack"]
        self.assertEqual((rb["values"], rb["ignored"]), ({"text": "Hi", "fontSize": 80}, ["fontSize"]))
        self.assertIn("fontSize reads 80, asked 60", rb["problems"][0])

    def test_an_instance_name_premiere_ignores(self):
        out = panel_batch([("apply_ops", {"ops": [name_op()], "undoLabel": LABEL})],
                          {"ignoreActions": ["createSetInstanceNameAction"]})
        reply = out["replies"][0]
        self.assertEqual((reply["code"], reply["outcome"]), ("VERIFY_FAILED", "committed"), reply)
        self.assertEqual(reply["data"]["results"][0]["readBack"], {"instanceName": "Motion"})

    def test_mode_sources_fall_back_and_say_why(self):
        q = ("query", dict(ROTATION, what="keyframes.interpolation"))
        first = "Keyframe#getTemporalInterpolationMode (ComponentParam#findNearestKeyframe)"
        second = "ComponentParam#getInterpolationAtKeyframe"
        d = panel_batch([HOLD_ROTATION, q], {"noFindNearestKeyframe": True})["replies"][1]["data"]
        self.assertEqual([(e["mode"], e["source"]) for e in d["entries"]], [(4, second), (4, second)])
        self.assertEqual(d["clip"]["sourceErrors"], {first: "not available on this Premiere build"})
        d = panel_batch([q], {"noFindNearestKeyframe": True, "noInterpolationAtKeyframe": True})["replies"][0]["data"]
        self.assertEqual([(e["mode"], e["modeName"], e["source"]) for e in d["entries"]], [(None, None, None)] * 2)
        self.assertEqual(set(d["clip"]["sourceErrors"]), {first, second})
        self.assertEqual([e["value"] for e in d["entries"]], [0, 90])  # the values read all the same

    def test_insert_finds_the_new_component_in_the_chain(self):
        """Live b72 (10 Dec): a fresh factory component has no match name until a chain holds it, and an audio
        effect's is a GUID (the mocks: 降噪). The insert is verified from the chain itself: landedAt, matchName and
        displayName of the one new entry, the panel and the fake alike."""
        ins = [{"op": "effect.insert", "track": "V1", "atSeconds": 5, "index": 1, "matchName": "AE.ADBE Gaussian Blur 2"},
               {"op": "effect.insert", "track": "A1", "atSeconds": 5, "index": 1, "displayName": "降噪"}]
        seed_fake()
        want = fake.dispatch({"id": "t", "action": "apply_ops", "params": {"ops": copy.deepcopy(ins), "undoLabel": LABEL}})
        self.addCleanup(fake.reset)
        reply = panel_batch([("apply_ops", {"ops": ins, "undoLabel": LABEL})])["replies"][0]
        for got in (reply, want):
            self.assertTrue(got["ok"], got)
            video, audio = got["data"]["results"]
            self.assertEqual((video["after"]["matchName"], audio["after"]["matchName"]), ("AE.ADBE Gaussian Blur 2", None))
            self.assertEqual({k: video["readBack"][k] for k in ("index", "landedAt", "matchName", "displayName")},
                             {"index": 1, "landedAt": 1, "matchName": "AE.ADBE Gaussian Blur 2", "displayName": "Gaussian Blur"})
            self.assertEqual({k: audio["readBack"][k] for k in ("index", "landedAt", "matchName", "displayName")},
                             {"index": 1, "landedAt": 1, "matchName": "c6762838-e451-4d22-9c90-b0eaa734605a",
                              "displayName": "降噪"})
            self.assertNotIn("problem", video["readBack"])

    def test_an_insert_premiere_puts_elsewhere_is_named(self):
        out = panel_batch([("apply_ops", {"ops": [{"op": "effect.insert", "track": "V1", "atSeconds": 5, "index": 0,
                                                   "matchName": "AE.ADBE Gaussian Blur 2"}], "undoLabel": LABEL})],
                          {"insertAfterIndex": True})
        reply = out["replies"][0]
        self.assertEqual((reply["code"], reply["outcome"]), ("VERIFY_FAILED", "committed"), reply)
        rb = reply["data"]["results"][0]["readBack"]
        self.assertEqual((rb["index"], rb["landedAt"], rb["matchName"]), (0, 1, "AE.ADBE Gaussian Blur 2"))
        self.assertEqual(rb["problem"], "Premiere put the effect at 1, not at 0")

    def test_set_interpolation_is_one_action_per_key(self):
        """Live b72 (10 Dec): Keyframe#setTemporalInterpolationMode changed only the Keyframe object (the mocks do the
        same), so the op builds ComponentParam#createSetInterpolationAtKeyframeAction per key in the one transaction."""
        q = ("query", dict(ROTATION, what="keyframes.interpolation"))
        op = ("apply_ops", {"ops": [dict(ROTATION, op="keyframes.set_interpolation", mode="hold")], "undoLabel": LABEL})
        out = panel_batch([q, op, q])
        first, wrote, now = out["replies"]
        self.assertEqual([e["modeName"] for e in first["data"]["entries"]], ["LINEAR", "LINEAR"])
        self.assertTrue(wrote["ok"], wrote)
        self.assertNotIn("notUndoable", wrote["data"])
        rb = wrote["data"]["results"][0]["readBack"]
        self.assertEqual((rb["modes"], rb["method"]), ([4, 4], "ComponentParam#createSetInterpolationAtKeyframeAction"))
        self.assertEqual([e["modeName"] for e in now["data"]["entries"]], ["HOLD", "HOLD"])
        self.assertEqual(out["transactions"], [LABEL])
        no = panel_batch([op], {"noSetInterpolationAction": True})["replies"][0]
        self.assertEqual((no["code"], no["outcome"]), ("UNSUPPORTED", "not_committed"))

    def test_object_mask_and_instance_name_unreadable(self):
        d = panel_batch([("query", dict(V1, what="effect.components"))], {"objectMaskThrows": True})["replies"][0]["data"]
        self.assertEqual([e["hasObjectMask"] for e in d["entries"]], [None, None])
        self.assertIn("Illegal Parameter type", d["clip"]["objectMaskError"])
        out = panel_batch([("query", dict(V1, what="effect.components")), ("apply_ops", {"ops": [name_op()]})],
                          {"noInstanceName": True})
        self.assertEqual([e["instanceName"] for e in out["replies"][0]["data"]["entries"]], [None, None])
        self.assertEqual((out["replies"][1]["code"], out["replies"][1]["outcome"]), ("UNSUPPORTED", "not_committed"))

    def test_preset_save_needs_file_access_and_the_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            op = {"op": "preset.save", "track": "V1", "atSeconds": 5.0, "components": ["AE.ADBE Motion"],
                  "path": str(Path(tmp) / "p.prfpset"), "name": "P"}
            r = panel_batch([("apply_ops", {"ops": [op]})], {"noEntryWithUrl": True})["replies"][0]
            self.assertEqual((r["code"], r["outcome"]), ("UNSUPPORTED", "not_committed"))
            self.assertIn("cannot check files", r["error"])
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_an_older_build_refuses(self):
        out = harness("batch", {"scenario": "26.4", "steps": [
            {"action": "query", "params": dict(V1, what="mogrt.text")},
            {"action": "apply_ops", "params": {"ops": [name_op()]}},
            {"action": "query", "params": dict(V1, what="effect.components")}]})
        text, name, comps = out["replies"]
        self.assertEqual((text["code"], name["code"]), ("UNSUPPORTED", "UNSUPPORTED"))
        self.assertEqual([e["instanceName"] for e in comps["data"]["entries"]], [None, None])
        self.assertEqual(out["sideEffects"], [0, 0, 0])


# ---------------------------------------------------------------- mogrt.insert / mogrt.installed_path

def insert_op(path, **kw):
    return dict({"op": "mogrt.insert", "path": str(path), "track": "V2", "atSeconds": 70.0}, **kw)


def insert_steps(folder):
    """The same requests for the fake and the panel; folder holds t.mogrt (a file) and d.mogrt (a folder)."""
    good = Path(folder) / "t.mogrt"
    return [
        ("query", {"what": "mogrt.installed_path"}),
        ("apply_ops", {"ops": [insert_op(good)], "dryRun": True}),
        ("query", {"what": "clips", "tracks": ["V2"]}),
        ("apply_ops", {"ops": [insert_op(good)], "undoLabel": LABEL}),
        ("query", {"what": "mogrt.text", "track": "V2", "atSeconds": 72.0}),
        ("apply_ops", {"ops": [text_op(track="V2", atSeconds=72.0, text="Hi", allCaps=True)], "undoLabel": LABEL}),
        ("apply_ops", {"ops": [insert_op(good, atSeconds=30.0)]}),
        ("apply_ops", {"ops": [insert_op(good, track="A1")]}),
        ("apply_ops", {"ops": [insert_op(good, audioTrack="V1")]}),
        ("apply_ops", {"ops": [insert_op(good, track="V9")]}),
        ("apply_ops", {"ops": [insert_op(Path(folder) / "none.mogrt", atSeconds=90.0)]}),
        ("apply_ops", {"ops": [insert_op(Path(folder) / "d.mogrt", atSeconds=90.0)]}),
        ("apply_ops", {"ops": [insert_op(Path(folder) / "t.txt", atSeconds=90.0)]})]


def mogrt_folder(tmp):
    (Path(tmp) / "t.mogrt").write_bytes(b"not a real template")
    (Path(tmp) / "d.mogrt").mkdir()
    return tmp


class FakeMogrtInsertTest(FakeCase):
    def test_insert_then_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            steps = insert_steps(mogrt_folder(tmp))
            got = [self.call(a, copy.deepcopy(p)) for a, p in steps]
        self.assertEqual([(r["ok"], r.get("code")) for r in got],
                         [(True, None)] * 6 + [(False, "PRECONDITION_FAILED"), (False, "BAD_PARAMS"), (False, "BAD_PARAMS"),
                                               (False, "NOT_FOUND"), (False, "NOT_FOUND"), (False, "BAD_PARAMS"),
                                               (False, "BAD_PARAMS")])
        self.assertEqual(got[0]["data"]["entries"], [{"path": fake_effects.INSTALLED_MOGRT, "folder": False}])
        self.assertEqual(len(got[2]["data"]["tracks"][0]["clips"]), 1)  # the dry run placed nothing
        data = got[3]["data"]
        self.assertEqual((data["notUndoable"], data["verified"]), (["mogrt.insert"], True))
        rb = data["results"][0]["readBack"]
        self.assertEqual((rb["clip"]["start"], rb["textLayers"], rb["newItems"]), (fake.snap(70.0), 1, []))
        self.assertEqual([e["text"] for e in got[4]["data"]["entries"]], [""])
        self.assertTrue(got[5]["data"]["verified"])
        self.assertEqual(list(fake.TRANSACTIONS), [LABEL])  # the insert is direct: only set_text's transaction


@unittest.skipIf(NODE is None, "node is not installed")
class PanelMogrtInsertTest(FakeCase):
    def test_the_panel_answers_like_the_fake(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            seed_fake()
            want = [self.call(act, copy.deepcopy(p)) for act, p in insert_steps(mogrt_folder(a))]
            fake_tx = list(fake.TRANSACTIONS)
            out = panel_batch(insert_steps(mogrt_folder(b)))
        for i, (w, g) in enumerate(zip(want, out["replies"])):
            self.assertEqual((g["ok"], g.get("code"), g.get("outcome")), (w["ok"], w.get("code"), w.get("outcome")),
                             f"step {i}: panel {g.get('error')} / fake {w.get('error')}")
            if g["ok"] and "results" in g["data"]:
                self.assertEqual([r.get("verified") for r in g["data"]["results"]],
                                 [r.get("verified") for r in w["data"]["results"]], i)
                self.assertEqual([set(r.get("readBack") or {}) for r in g["data"]["results"]],
                                 [set(r.get("readBack") or {}) for r in w["data"]["results"]], i)
        self.assertEqual(out["transactions"], fake_tx)
        self.assertEqual(out["sideEffects"][:4], [0, 0, 0, 1])
        rb = out["replies"][3]["data"]["results"][0]["readBack"]
        self.assertEqual((rb["clip"]["name"], rb["returned"], rb["textLayers"]), ("Title.mogrt", 1, 1))
        self.assertEqual(out["replies"][0]["data"]["entries"][0]["path"], fake_effects.INSTALLED_MOGRT)

    def test_without_the_call_or_file_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            op = insert_op(Path(mogrt_folder(tmp)) / "t.mogrt")
            r = panel_batch([("apply_ops", {"ops": [op]})], {"noEntryWithUrl": True})["replies"][0]
            self.assertEqual((r["code"], r["outcome"]), ("UNSUPPORTED", "not_committed"))
            self.assertIn("cannot check files", r["error"])


if __name__ == "__main__":
    unittest.main()
