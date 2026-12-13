"""The metadata category of the generic layer (0.8): the ops item.set_metadata_field / metadata.add_field /
properties.set_value / properties.clear_value and the reads item.metadata / item.c2pa / markers.details /
project.unique_id / properties.value, in the fake panel (broker/fake_parts/metadata.py) and the real panel
(plugin/lib/ops_metadata.js in node, against tests/panel/mocks.js) side by side.

The panel runs with the mock knob staleItems: a project item fetched before a transaction throws after it, so a
read-back that reuses the plan's item fails here. Nothing connects anywhere.

    python -m unittest discover -s tests -p "test_ops_metadata.py"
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
from fake_parts import metadata as part  # noqa: E402

HARNESS = REPO / "tests" / "panel" / "harness.js"
UXP_LIVE = REPO / "tests" / "live" / "uxp_live.py"
NODE = shutil.which("node")
VARIANTS = spec.action("apply_ops")["params"]["ops"]["items"]["variants"]
QUERY = spec.action("query")
LABEL = "Agent: test metadata"
OPS = ("item.set_metadata_field", "metadata.add_field", "properties.set_value", "properties.clear_value")
READS = ("item.metadata", "item.c2pa", "markers.details", "project.unique_id", "properties.value")
MOCK = {"staleItems": True}
COMMENT = "premierePrivateProjectMetaData:Column.PropertyText.Comment"


def harness(cmd, req):
    p = subprocess.run([NODE, str(HARNESS), cmd], input=json.dumps(req), capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError(f"harness {cmd} exited {p.returncode}: {p.stdout}\n{p.stderr}")
    out = json.loads(p.stdout)
    assert out.get("ok") is True, out
    assert "violations" not in out, out["violations"]  # a stale project item used after a transaction lands here
    return out


def panel_batch(steps, mock_knobs=None, **extra):
    knobs = dict(MOCK, **(mock_knobs or {}))
    return harness("batch", dict(extra, mock=knobs, steps=[{"action": a, "params": p} for a, p in steps]))


def setf(item, schema, field, value=None, **extra):
    op = dict({"op": "item.set_metadata_field", "item": item, "schema": schema, "field": field}, **extra)
    if value is not None:
        op["value"] = value
    return op


class FakeCase(unittest.TestCase):
    def setUp(self):
        fake.reset()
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

    def meta(self, item, source):
        data = self.ok("query", {"what": "item.metadata", "item": item})
        return next(e for e in data["entries"] if e["source"] == source)

    def field(self, item, source, name):
        return {f["name"]: f for f in self.meta(item, source)["fields"]}.get(name)


def snapshot():
    keep = ("items", "sequence", "markers", "metadata_schema", "c2pa_manifests")
    return json.dumps({k: fake.STATE.get(k) for k in keep}, sort_keys=True, default=str)


# ---------------------------------------------------------------- the spec

class SpecTest(unittest.TestCase):
    def test_the_variants(self):
        names = list(VARIANTS)
        self.assertEqual([n for n in names if n in OPS], list(OPS))
        for name in READS:
            self.assertIn(name, QUERY["variants"])
            self.assertIn(name, QUERY["params"]["what"]["enum"])
        self.assertIs(VARIANTS["metadata.add_field"].get("direct"), True)
        self.assertIn("not an undo step", VARIANTS["metadata.add_field"]["doc"])
        for name in ("item.set_metadata_field", "properties.set_value", "properties.clear_value"):
            self.assertNotIn("direct", VARIANTS[name])
        self.assertIs(VARIANTS["properties.clear_value"].get("removes"), True)
        for name in ("item.set_metadata_field", "metadata.add_field", "properties.set_value"):
            self.assertNotIn("removes", VARIANTS[name])
        check = spec.check_params
        self.assertEqual(check("apply_ops", {"ops": [setf("a", "iptc", "x:y", "v")]}),
                         ["params.ops[0].schema: must be one of project, xmp"])
        self.assertTrue(check("apply_ops", {"ops": [setf("a", "xmp", "dc:title")]}))  # neither value nor remove
        self.assertEqual(check("apply_ops", {"ops": [setf("a", "xmp", "dc:title", remove=True)]}), [])
        self.assertTrue(check("apply_ops", {"ops": [{"op": "metadata.add_field", "name": "x", "type": "date"}]}))
        self.assertEqual(check("query", {"what": "item.metadata"}), ["params.item: required"])
        self.assertEqual(check("query", {"what": "properties.value"}), ["params.key: required"])
        self.assertEqual(check("query", {"what": "markers.details", "track": "V1"}), ["params.track: unknown param"])
        self.assertEqual(check("query", {"what": "project.unique_id"}), [])

    def test_reply_keys_are_in_the_spec(self):
        keys = set(QUERY["reply"]) | set(QUERY["replyOptional"])
        fake.reset()
        try:
            for what, extra in (("item.metadata", {"item": "interview.mp4"}), ("item.c2pa", {"item": "interview.mp4"}),
                                ("markers.details", {}), ("project.unique_id", {"item": "interview.mp4"}),
                                ("properties.value", {"key": "k"})):
                reply = fake.dispatch({"id": "t", "action": "query", "params": dict(extra, what=what)})
                self.assertTrue(reply["ok"], reply)
                self.assertLessEqual(set(reply["data"]), keys, what)
        finally:
            fake.reset()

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
        for case in ("item.metadata", "item.c2pa", "markers.details", "markers.details (placed)", "project.unique_id",
                     "metadata field (xmp)", "metadata.add_field", "properties set / clear"):
            self.assertIn(case, names)


# ---------------------------------------------------------------- the XML rules (the fake's copy; parity holds the panel's)

class XmlRulesTest(unittest.TestCase):
    XML = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="r"><rdf:Description rdf:about="" xmlns:a="A" '
           "a:attr='one &amp; two'><a:t>x &lt; y</a:t><a:e/><a:alt><rdf:Alt><rdf:li xml:lang=\"x-default\">hi</rdf:li>"
           "</rdf:Alt></a:alt><a:s><a:inner>1</a:inner></a:s><!-- c --><a:c>t<!-- note --></a:c></rdf:Description>"
           "</rdf:RDF></x:xmpmeta>")

    def fields(self, xml):
        tree = part.parse_xml(xml)
        self.assertIsNotNone(tree)
        return {f["name"]: f for f in part.fields_of(xml, tree)}

    def test_fields_and_kinds(self):
        f = self.fields(self.XML)
        self.assertEqual({k: (v["kind"], v["value"]) for k, v in f.items()},
                         {"a:attr": ("attribute", "one & two"), "a:t": ("text", "x < y"), "a:e": ("text", ""),
                          "a:alt": ("alt", "hi"), "a:s": ("struct", None), "a:c": ("struct", None)})

    def test_edits_round_trip(self):
        f = self.fields(self.XML)
        for name, value in (("a:attr", "q\"'<&\n"), ("a:t", "<&>"), ("a:e", "now"), ("a:alt", "bye")):
            with self.subTest(field=name):
                out = part.set_field(self.XML, f[name], value)
                self.assertEqual(self.fields(out)[name]["value"], value)
                others = {k: v["value"] for k, v in self.fields(out).items() if k != name}
                self.assertEqual(others, {k: v["value"] for k, v in f.items() if k != name})
        for name in ("a:attr", "a:t", "a:alt"):
            self.assertNotIn(name, self.fields(part.remove_field(self.XML, f[name])))
        tree = part.parse_xml(self.XML)
        added = part.insert_field(self.XML, tree, {"qname": "a:new", "prefix": "a", "local": "new"}, "v")
        self.assertEqual(self.fields(added)["a:new"]["value"], "v")
        self.assertEqual(part.remove_field(added, self.fields(added)["a:new"]), self.XML)  # insert + remove: exact

    def test_unbalanced_and_undeclared(self):
        self.assertIsNone(part.parse_xml("<a><b></a>"))
        self.assertIsNone(part.parse_xml("<a>"))
        self.assertIsNone(part.parse_xml("</a>"))
        tree = part.parse_xml(self.XML)
        fake.reset()
        with self.assertRaises(fake.Coded) as cm:
            part.insert_field(self.XML, tree, {"qname": "zz:new", "prefix": "zz", "local": "new"}, "v")
        self.assertEqual(cm.exception.code, "NOT_FOUND")


# ---------------------------------------------------------------- the fake panel

class FakeOpsTest(FakeCase):
    ALL = [setf("interview.mp4", "project", "Column.PropertyText.Comment", "a <b> & c"),
           setf("interview.mp4", "xmp", "dc:title", "Title"),
           setf("EN/title.mov", "xmp", "xmp:CreatorTool", 'say "hi"'),
           setf("broll_city.mp4", "xmp", "xmpDM:logComment", "log"),
           {"op": "properties.set_value", "key": "pab.k", "value": "12"}]

    def test_a_dry_run_changes_nothing(self):
        before = snapshot()
        data = self.apply(self.ALL, dryRun=True)
        self.assertEqual((snapshot(), fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"]), (before, [], 0))
        self.assertEqual((data["dryRun"], data["count"]), (True, 5))
        self.assertNotIn("notUndoable", data)
        self.assertEqual([r["before"] for r in data["results"]],
                         [{"present": True, "value": ""}, {"present": True, "value": "interview.mp4"},
                          {"present": True, "value": "Video Agent Bridge harness"}, {"present": True, "value": ""},
                          {"present": False, "value": None}])
        self.assertNotIn("readBack", data["results"][0])

    def test_one_transaction_one_label_every_op_read_back(self):
        data = self.apply(self.ALL)
        self.assertEqual(fake.TRANSACTIONS, [LABEL])
        self.assertTrue(data["verified"])
        self.assertEqual([r["readBack"] for r in data["results"]],
                         [{"present": True, "value": "a <b> & c"}, {"present": True, "value": "Title"},
                          {"present": True, "value": 'say "hi"'}, {"present": True, "value": "log"},
                          {"present": True, "value": "12"}])
        self.assertEqual(self.field("interview.mp4", "project", COMMENT)["value"], "a <b> & c")
        self.assertIn("a &lt;b&gt; &amp; c", self.meta("interview.mp4", "project")["xml"])
        self.assertEqual(self.field("EN/title.mov", "xmp", "xmp:CreatorTool")["value"], 'say "hi"')
        self.assertEqual(self.field("CN/title.mov", "xmp", "xmp:CreatorTool")["value"], "Video Agent Bridge harness")
        row = self.ok("query", {"what": "properties.value", "key": "pab.k"})["entries"][0]
        self.assertEqual(row, {"key": "pab.k", "present": True, "value": "12", "asBool": None, "asFloat": 12.0,
                               "asInt": 12})

    def test_insert_then_remove_restores_the_xml_exactly(self):
        xml = self.meta("broll_city.mp4", "xmp")["xml"]
        self.apply([setf("broll_city.mp4", "xmp", "dc:description", "new", insert=True)])
        self.assertEqual(self.field("broll_city.mp4", "xmp", "dc:description")["value"], "new")
        data = self.apply([setf("broll_city.mp4", "xmp", "dc:description", remove=True)])
        self.assertEqual(data["results"][0]["readBack"], {"present": False, "value": None})
        self.assertEqual(self.meta("broll_city.mp4", "xmp")["xml"], xml)

    def test_schema_field_then_write_takes_two_requests(self):
        data = self.apply([{"op": "metadata.add_field", "name": "PABNote", "label": "PAB note"}])
        self.assertEqual(fake.TRANSACTIONS, [])  # a direct call
        self.assertEqual(data["notUndoable"], ["metadata.add_field"])
        self.assertIs(data["results"][0]["undoable"], False)
        self.assertEqual(data["results"][0]["readBack"], {"present": True, "returned": True})
        cols = next(e for e in self.ok("query", {"what": "item.metadata", "item": "interview.mp4"})["entries"]
                    if e["source"] == "columns")
        self.assertEqual(cols["columns"][-1], {"ColumnName": "PAB note", "ColumnID": "premierePrivateProjectMetaData:PABNote",
                                               "ColumnType": "text"})
        again = self.apply([{"op": "metadata.add_field", "name": "PABNote"}])  # already there: nothing called
        self.assertEqual((again["results"][0]["before"], again["results"][0]["readBack"]),
                         ({"present": True}, {"present": True, "returned": None}))
        self.apply([setf("interview.mp4", "project", "PABNote", "n", insert=True)])
        self.assertEqual(self.field("interview.mp4", "project", "premierePrivateProjectMetaData:PABNote")["value"], "n")
        self.fails("apply_ops", {"ops": [{"op": "metadata.add_field", "name": "Other"},
                                         setf("interview.mp4", "project", "Other", "n", insert=True)]}, "BAD_PARAMS")

    def test_clear_value(self):
        self.apply([{"op": "properties.set_value", "key": "pab.k", "value": "true", "persistent": False}])
        data = self.apply([{"op": "properties.clear_value", "key": "pab.k"}])
        self.assertEqual((data["results"][0]["before"], data["results"][0]["readBack"]),
                         ({"present": True, "value": "true"}, {"present": False, "value": None}))
        self.fails("apply_ops", {"ops": [{"op": "properties.clear_value", "key": "pab.k"}]}, "NOT_FOUND")

    def test_refusals(self):
        before = snapshot()
        cases = [
            ([setf("nope.mp4", "xmp", "dc:title", "x")], "NOT_FOUND"),
            ([setf("title.mov", "xmp", "dc:title", "x")], "AMBIGUOUS"),  # EN and CN renders
            ([setf("EN/", "xmp", "dc:title", "x")], "BAD_PARAMS"),
            ([setf("interview.mp4", "xmp", "title", "x")], "BAD_PARAMS"),  # xmp needs prefix:name
            ([setf("interview.mp4", "xmp", "dc:ti tle", "x")], "BAD_PARAMS"),
            ([setf("interview.mp4", "xmp", "dc:description", "x")], "NOT_FOUND"),  # absent, no insert
            ([setf("interview.mp4", "xmp", "zz:new", "x", insert=True)], "NOT_FOUND"),  # prefix not declared
            ([setf("interview.mp4", "xmp", "xmpDM:Tracks", "x")], "UNSUPPORTED"),  # structured
            ([setf("interview.mp4", "xmp", "dc:description", remove=True)], "NOT_FOUND"),
            ([setf("interview.mp4", "xmp", "dc:title", "x", remove=True)], "BAD_PARAMS"),
            ([setf("interview.mp4", "xmp", "dc:title", remove=True, insert=True)], "BAD_PARAMS"),
            ([setf("interview.mp4", "xmp", "dc:title", remove=False)], "BAD_PARAMS"),
            ([setf("interview.mp4", "xmp", "dc:title", "a"), setf("interview.mp4", "xmp", "dc:format", "b")],
             "BAD_PARAMS"),  # one op per item and schema
            ([{"op": "metadata.add_field", "name": "1bad"}], "BAD_PARAMS"),
            ([{"op": "properties.set_value", "key": "AgentBridge.restorePoint", "value": "x"}], "BAD_PARAMS"),
            ([{"op": "properties.set_value", "key": "bad key", "value": "x"}], "BAD_PARAMS"),
            ([{"op": "properties.clear_value", "key": "absent"}], "NOT_FOUND"),
            ([setf("interview.mp4", "project", COMMENT, "a"),
              setf("broll_city.mp4", "xmp", "dc:title", "b"),
              setf("broll_city.mp4", "project", "Column.Nope", "c")], "NOT_FOUND"),  # one bad op: nothing at all
        ]
        for ops_list, code in cases:
            with self.subTest(ops=ops_list):
                self.fails("apply_ops", {"ops": ops_list}, code)
        self.assertEqual((snapshot(), fake.TRANSACTIONS), (before, []))
        # two items, one field each, one request: fine
        self.apply([setf("interview.mp4", "project", COMMENT, "a"), setf("broll_city.mp4", "project", COMMENT, "b")])
        self.apply([{"op": "properties.set_value", "key": "k", "value": "1"}])
        self.fails("apply_ops", {"ops": [{"op": "properties.set_value", "key": "k", "value": "2"},
                                         {"op": "properties.clear_value", "key": "k"}]}, "BAD_PARAMS")  # one key twice
        fake.STATE["sequence"] = None
        self.fails("apply_ops", {"ops": [{"op": "properties.set_value", "key": "k", "value": "1"}]}, "NO_SEQUENCE")
        self.apply([setf("interview.mp4", "xmp", "dc:title", "no sequence needed")])
        fake.STATE["project"] = None
        self.fails("apply_ops", {"ops": [setf("interview.mp4", "xmp", "dc:title", "x")]}, "NO_PROJECT")

    def test_a_read_back_that_disagrees_is_verify_failed_committed(self):
        fake.OP_FAULTS["item.set_metadata_field"] = "ignore"
        reply = self.fails("apply_ops", {"ops": [setf("interview.mp4", "xmp", "dc:title", "x"),
                                                 {"op": "properties.set_value", "key": "k", "value": "1"}],
                                         "undoLabel": LABEL}, "VERIFY_FAILED", "committed")
        self.assertEqual(fake.TRANSACTIONS, [LABEL])
        self.assertEqual([r["verified"] for r in reply["data"]["results"]], [False, True])
        self.assertEqual(reply["data"]["results"][0]["readBack"], {"present": True, "value": "interview.mp4"})

    def test_a_build_failure_commits_nothing(self):
        before = snapshot()
        fake.OP_FAULTS["properties.set_value"] = "build"
        reply = self.fails("apply_ops", {"ops": [setf("interview.mp4", "xmp", "dc:title", "x"),
                                                 {"op": "properties.set_value", "key": "k", "value": "1"}]}, "INTERNAL")
        self.assertIn("nothing was committed", reply["error"])
        self.assertEqual((snapshot(), fake.TRANSACTIONS), (before, []))


class FakeReadsTest(FakeCase):
    def test_item_metadata(self):
        data = self.ok("query", {"what": "item.metadata", "item": "EN/title.mov"})
        self.assertEqual((data["clip"], data["count"]), ({"ref": "EN/title.mov", "name": "title.mov", "bin": "EN"}, 4))
        self.assertEqual([e["source"] for e in data["entries"]], ["project", "xmp", "columns", "panel"])
        proj, xmp, cols, panel = data["entries"]
        self.assertEqual((proj["available"], proj["parsed"], proj["fieldCount"], proj["truncated"], proj["error"]),
                         (True, True, 2, False, None))
        self.assertEqual(proj["length"], len(proj["xml"]))
        self.assertEqual([(f["name"], f["kind"], f["value"]) for f in xmp["fields"]],
                         [("xmp:CreatorTool", "attribute", "Video Agent Bridge harness"),
                          ("dc:title", "alt", "title.mov"),
                          ("dc:format", "text", "video/mp4"), ("xmpDM:logComment", "text", ""),
                          ("xmpDM:Tracks", "struct", None)])
        self.assertEqual((cols["format"], len(cols["columns"]), cols["form"]), ("json", 2, "project"))
        self.assertEqual((panel["format"], panel["columns"]), ("xml", None))
        self.fails("query", {"what": "item.metadata", "item": "title.mov"}, "AMBIGUOUS")
        self.fails("query", {"what": "item.metadata", "item": "nope"}, "NOT_FOUND")

    def test_a_long_xml_is_capped(self):
        self.apply([setf("interview.mp4", "xmp", "dc:format", "x" * 250000)])
        xmp = self.meta("interview.mp4", "xmp")
        self.assertEqual((len(xmp["xml"]), xmp["truncated"], xmp["parsed"]), (200000, True, True))
        self.assertGreater(xmp["length"], 250000)

    def test_item_c2pa(self):
        clip = self.ok("query", {"what": "item.c2pa", "item": "interview.mp4"})["clip"]
        self.assertEqual((clip["available"], clip["present"], clip["manifest"], clip["locationName"]),
                         (True, False, None, "NONE"))
        fake.STATE["c2pa_manifests"] = {"interview.mp4": '{"claim": 1}'}
        clip = self.ok("query", {"what": "item.c2pa", "item": "interview.mp4", "withValidation": True})["clip"]
        self.assertEqual((clip["present"], clip["format"], clip["length"], clip["parsed"], clip["manifestLocation"],
                          clip["withValidation"]), (True, "json", 12, {"claim": 1}, 1, True))
        fake.STATE["c2pa_manifests"] = {"interview.mp4": "{" + "x" * 200001}
        clip = self.ok("query", {"what": "item.c2pa", "item": "interview.mp4"})["clip"]
        self.assertEqual((clip["truncated"], clip["parsed"]), (True, None))
        self.assertIn("not parsed", clip["parseError"])
        fake.STATE["c2pa_absent"] = True
        clip = self.ok("query", {"what": "item.c2pa", "item": "interview.mp4"})["clip"]
        self.assertEqual((clip["available"], clip["present"]), (False, False))

    def test_markers_details(self):
        fake.STATE["markers"][0].update(colorIndex=3, url="https://example.test/", target="_blank")
        data = self.ok("query", {"what": "markers.details"})
        m = data["markers"][0]
        self.assertEqual((data["count"], m["name"], m["colorIndex"], m["url"], m["target"]),
                         (1, "harness marker", 3, "https://example.test/", "_blank"))
        self.assertEqual(m["color"], {"red": 0.9, "green": 0.5, "blue": 0.1, "alpha": 1})
        self.assertEqual(self.ok("query", {"what": "markers.details", "sequence": "fake-sequence-guid"})["count"], 1)
        self.assertEqual(self.ok("query", {"what": "markers.details", "sequence": "Sequence 01"})["count"], 1)
        self.fails("query", {"what": "markers.details", "sequence": "nope"}, "NOT_FOUND")

    def test_unique_id_and_properties(self):
        data = self.ok("query", {"what": "project.unique_id"})
        self.assertEqual([e["object"] for e in data["entries"]], ["project", "sequence"])
        data = self.ok("query", {"what": "project.unique_id", "item": "CN/title.mov"})
        self.assertEqual(data["entries"][2]["name"], "CN/title.mov")
        self.assertTrue(all(e["available"] and e["uniqueId"] for e in data["entries"]))
        row = self.ok("query", {"what": "properties.value", "key": "none"})["entries"][0]
        self.assertEqual(row, {"key": "none", "present": False, "value": None, "asBool": None, "asFloat": None,
                               "asInt": None})
        self.fails("query", {"what": "properties.value", "key": "AgentBridge.restorePoint"}, "BAD_PARAMS")

    def test_reads_change_nothing(self):
        before = snapshot()
        reads = ({"what": "item.metadata", "item": "interview.mp4"}, {"what": "item.c2pa", "item": "interview.mp4"},
                 {"what": "markers.details"}, {"what": "project.unique_id", "item": "interview.mp4"},
                 {"what": "properties.value", "key": "k"})
        for params in reads:
            self.ok("query", params)
        self.assertEqual((fake.TRANSACTIONS, fake.LAST_CTX["sideEffects"], snapshot()), ([], 0, before))
        fake.STATE["sequence"] = None
        self.fails("query", {"what": "markers.details"}, "NO_SEQUENCE")
        self.fails("query", {"what": "properties.value", "key": "k"}, "NO_SEQUENCE")
        self.assertEqual([e["object"] for e in self.ok("query", {"what": "project.unique_id"})["entries"]], ["project"])
        self.ok("query", {"what": "item.metadata", "item": "interview.mp4"})


# ---------------------------------------------------------------- the panel (node harness) next to the fake

def normalized(action, params, data):
    """What may differ between the fake and the mocks: marker guids and frame-snapped starts, the project's name,
    unique ids (the fake derives them from its own guids and refs)."""
    data = copy.deepcopy(data)
    if action == "query" and params.get("what") == "markers.details":
        for m in data["markers"]:
            for k in ("guid", "start", "end"):
                m.pop(k, None)
    if action == "query" and params.get("what") == "project.unique_id":
        for e in data["entries"]:
            e.pop("uniqueId")
            if e["object"] == "project":
                e.pop("name")
    return data


@unittest.skipIf(NODE is None, "node is not installed")
class PanelParityTest(FakeCase):
    """The same requests through the panel (mocks + MOCK knobs) and the fake: the same ok / code / outcome, the same
    data (reads and op results alike, after `normalized`), the same transactions."""

    SCENARIOS = {
        "every op, then the reads": [
            ("query", {"what": "item.metadata", "item": "interview.mp4"}),
            ("apply_ops", {"ops": FakeOpsTest.ALL, "undoLabel": LABEL}),
            ("query", {"what": "item.metadata", "item": "interview.mp4"}),
            ("query", {"what": "item.metadata", "item": "EN/title.mov"}),
            ("query", {"what": "properties.value", "key": "pab.k"}),
            ("apply_ops", {"ops": [{"op": "properties.clear_value", "key": "pab.k"}]}),
            ("query", {"what": "properties.value", "key": "pab.k"}),
            ("query", {"what": "item.c2pa", "item": "broll_city.mp4"}),
            ("query", {"what": "markers.details"}),
            ("query", {"what": "project.unique_id", "item": "EN/title.mov"})],
        "dry run": [("apply_ops", {"ops": FakeOpsTest.ALL, "dryRun": True}),
                    ("query", {"what": "item.metadata", "item": "interview.mp4"})],
        "schema field, insert, remove": [
            ("apply_ops", {"ops": [{"op": "metadata.add_field", "name": "PABNote", "type": "integer"}]}),
            ("apply_ops", {"ops": [{"op": "metadata.add_field", "name": "PABNote"}]}),
            ("apply_ops", {"ops": [setf("broll_city.mp4", "project", "PABNote", "7", insert=True)]}),
            ("query", {"what": "item.metadata", "item": "broll_city.mp4"}),
            ("apply_ops", {"ops": [setf("broll_city.mp4", "project", "PABNote", remove=True),
                                   setf("broll_city.mp4", "xmp", "xmp:CreatorTool", remove=True)]}),
            ("query", {"what": "item.metadata", "item": "broll_city.mp4"})],
        "escaping and the other field kinds": [
            ("apply_ops", {"ops": [setf("interview.mp4", "xmp", "xmp:CreatorTool", "a\"b'c<d>&\n\te"),
                                   setf("interview.mp4", "project", "Column.Intrinsic.Name", "x & y")]}),
            ("apply_ops", {"ops": [setf("interview.mp4", "xmp", "dc:description", "d", insert=True)]}),
            ("query", {"what": "item.metadata", "item": "interview.mp4"})],
        "refusals": [
            ("apply_ops", {"ops": [setf("nope.mp4", "xmp", "dc:title", "x")]}),
            ("apply_ops", {"ops": [setf("title.mov", "xmp", "dc:title", "x")]}),
            ("apply_ops", {"ops": [setf("interview.mp4", "xmp", "title", "x")]}),
            ("apply_ops", {"ops": [setf("interview.mp4", "xmp", "dc:description", "x")]}),
            ("apply_ops", {"ops": [setf("interview.mp4", "xmp", "zz:new", "x", insert=True)]}),
            ("apply_ops", {"ops": [setf("interview.mp4", "xmp", "xmpDM:Tracks", "x")]}),
            ("apply_ops", {"ops": [setf("interview.mp4", "xmp", "dc:title", "x", remove=True)]}),
            ("apply_ops", {"ops": [setf("interview.mp4", "xmp", "dc:title", "a"),
                                   setf("interview.mp4", "xmp", "dc:format", "b")]}),
            ("apply_ops", {"ops": [{"op": "metadata.add_field", "name": "Z"},
                                   setf("interview.mp4", "project", "Z", "n", insert=True)]}),
            ("apply_ops", {"ops": [{"op": "properties.set_value", "key": "AgentBridge.x", "value": "x"}]}),
            ("apply_ops", {"ops": [{"op": "properties.clear_value", "key": "absent"}]}),
            ("query", {"what": "item.metadata", "item": "nope"}),
            ("query", {"what": "item.c2pa", "item": "title.mov"}),
            ("query", {"what": "markers.details", "sequence": "nope"}),
            ("query", {"what": "properties.value", "key": "bad key"}),
            ("query", {"what": "item.metadata", "item": "interview.mp4"})],
        "properties read every way": [
            ("apply_ops", {"ops": [{"op": "properties.set_value", "key": "b", "value": "TRUE"},
                                   {"op": "properties.set_value", "key": "f", "value": "-2.5e1"},
                                   {"op": "properties.set_value", "key": "s", "value": "word", "persistent": False}]}),
            ("query", {"what": "properties.value", "key": "b"}),
            ("query", {"what": "properties.value", "key": "f"}),
            ("query", {"what": "properties.value", "key": "s"})],
    }

    def run_both(self, steps, mock_knobs=None, fake_setup=None):
        fake.reset()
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
                self.assertEqual(normalized(action, params, g["data"]), normalized(action, params, w["data"]))
        self.assertEqual(out["transactions"], fake_tx)

    def test_the_panel_answers_like_the_fake(self):
        for name, steps in self.SCENARIOS.items():
            with self.subTest(scenario=name):
                self.compare(steps, *self.run_both(steps))

    def test_c2pa_and_marker_links(self):
        steps = [("query", {"what": "item.c2pa", "item": "interview.mp4"}), ("query", {"what": "markers.details"})]

        def setup():
            fake.STATE["c2pa_manifests"] = {"interview.mp4": "<c2pa/>"}
            fake.STATE["markers"][0].update(url="https://example.test/", target="_top")

        want, fake_tx, out = self.run_both(steps, {"c2paManifests": {"interview.mp4": "<c2pa/>"}, "markerLinks": {
            "harness marker": {"url": "https://example.test/", "target": "_top"}}}, setup)
        self.compare(steps, want, fake_tx, out)
        self.assertEqual(out["replies"][0]["data"]["clip"]["format"], "xml")
        want, fake_tx, out = self.run_both(steps[:1], {"noC2pa": True}, lambda: fake.STATE.__setitem__("c2pa_absent", True))
        self.compare(steps[:1], want, fake_tx, out)
        # a project item's own markers (markers.details item: Markers.getMarkers(ClipProjectItem)); both params refused
        steps = [("query", {"what": "markers.details", "item": "interview.mp4"}),
                 ("query", {"what": "markers.details", "item": "broll_city.mp4"}),
                 ("query", {"what": "markers.details", "item": "interview.mp4", "sequence": "Sequence 01"}),
                 ("query", {"what": "markers.details", "item": "nothing.mp4"})]
        want, fake_tx, out = self.run_both(steps, {"itemMarkers": {"interview.mp4": [{"name": "cut", "start": 2}]}},
                                           lambda: fake.STATE.__setitem__("itemMarkers", {"interview.mp4": [
                                               {"name": "cut", "atSeconds": 2, "durationSeconds": 0, "type": "Comment",
                                                "comments": "", "guid": "fake-item-marker"}]}))
        self.compare(steps, want, fake_tx, out)
        self.assertEqual([r["data"]["count"] for r in out["replies"][:2]], [1, 0])
        self.assertEqual(out["replies"][2]["code"], "BAD_PARAMS")
        # a JSON manifest, parsed; another item without one (location NONE)
        steps = [("query", {"what": "item.c2pa", "item": "interview.mp4", "withValidation": True}),
                 ("query", {"what": "item.c2pa", "item": "broll_city.mp4"})]
        manifest = '{"active_manifest": "urn:x", "manifests": {}}'
        want, fake_tx, out = self.run_both(steps, {"c2paManifests": {"interview.mp4": manifest}},
                                           lambda: fake.STATE.__setitem__("c2pa_manifests", {"interview.mp4": manifest}))
        self.compare(steps, want, fake_tx, out)
        first, second = (r["data"]["clip"] for r in out["replies"])
        self.assertEqual((first["parsed"]["active_manifest"], first["locationName"], second["locationName"]),
                         ("urn:x", "EMBEDDED", "NONE"))
        self.assertEqual(first, want[0]["data"]["clip"])

    def test_read_back_mismatch(self):
        steps = [("apply_ops", {"ops": [setf("interview.mp4", "xmp", "dc:title", "x"),
                                        {"op": "properties.set_value", "key": "k", "value": "1"}],
                                "undoLabel": LABEL})]

        def setup():
            fake.OP_FAULTS["item.set_metadata_field"] = "ignore"

        want, fake_tx, out = self.run_both(steps, {"ignoreActions": ["createSetXMPMetadataAction"]}, setup)
        self.compare(steps, want, fake_tx, out)
        self.assertEqual(out["replies"][0]["code"], "VERIFY_FAILED")


@unittest.skipIf(NODE is None, "node is not installed")
class PanelOnlyTest(unittest.TestCase):
    def test_one_transaction_one_label_and_the_direct_call_after_it(self):
        out = panel_batch([("apply_ops", {"ops": FakeOpsTest.ALL, "undoLabel": LABEL}),
                           ("apply_ops", {"ops": [{"op": "metadata.add_field", "name": "PABNote"}]}),
                           ("query", {"what": "item.metadata", "item": "interview.mp4"})])
        first, second = out["replies"][0], out["replies"][1]
        self.assertTrue(first["ok"] and second["ok"], out["replies"])
        self.assertEqual(out["transactions"], [LABEL])
        self.assertEqual(out["sideEffects"], [1, 1, 0])
        self.assertEqual(second["data"]["notUndoable"], ["metadata.add_field"])

    def test_a_dry_run_and_the_reads_change_nothing(self):
        reads = [("query", {"what": "item.metadata", "item": "interview.mp4"}),
                 ("query", {"what": "item.c2pa", "item": "interview.mp4"}),
                 ("query", {"what": "markers.details"}),
                 ("query", {"what": "project.unique_id", "item": "interview.mp4"}),
                 ("query", {"what": "properties.value", "key": "k"})]
        out = panel_batch(reads + [("apply_ops", {"ops": FakeOpsTest.ALL + [{"op": "metadata.add_field", "name": "N"}],
                                                  "dryRun": True})] + reads)
        self.assertEqual(out["transactions"], [])
        self.assertEqual(out["sideEffects"], [0] * 11)
        self.assertEqual([r["data"] for r in out["replies"][:5]], [r["data"] for r in out["replies"][6:]])

    def test_a_failing_build_commits_nothing(self):
        steps = [("apply_ops", {"ops": [{"op": "properties.set_value", "key": "k", "value": "1"},
                                        setf("interview.mp4", "project", COMMENT, "x")]}),
                 ("query", {"what": "item.metadata", "item": "interview.mp4"}),
                 ("query", {"what": "properties.value", "key": "k"})]
        out = panel_batch(steps, {"failCreate": ["createSetProjectMetadataAction"]})
        reply = out["replies"][0]
        self.assertEqual((reply["code"], reply["outcome"]), ("INTERNAL", "not_committed"), reply)
        self.assertIn("ops[1] item.set_metadata_field: its action could not be built", reply["error"])
        self.assertEqual(out["transactions"], [])
        comment = {f["name"]: f for f in out["replies"][1]["data"]["entries"][0]["fields"]}[COMMENT]
        self.assertEqual((comment["value"], out["replies"][2]["data"]["entries"][0]["present"]), ("", False))

    def test_a_build_without_the_calls(self):
        """26.4 (the mocks' old scenario) and a 27.1 without Metadata: UNSUPPORTED ops, reads that say available false."""
        out = harness("batch", {"scenario": "26.4", "steps": [
            {"action": "apply_ops", "params": {"ops": [setf("interview.mp4", "xmp", "dc:title", "x")]}},
            {"action": "apply_ops", "params": {"ops": [{"op": "metadata.add_field", "name": "N"}]}},
            {"action": "query", "params": {"what": "item.metadata", "item": "interview.mp4"}},
            {"action": "query", "params": {"what": "item.c2pa", "item": "interview.mp4"}},
            {"action": "query", "params": {"what": "project.unique_id"}},
            {"action": "query", "params": {"what": "markers.details"}}]})
        r = out["replies"]
        self.assertEqual([(x["ok"], x.get("code")) for x in r[:2]], [(False, "UNSUPPORTED"), (False, "UNSUPPORTED")])
        self.assertEqual([e["available"] for e in r[2]["data"]["entries"]], [False] * 4)
        self.assertIs(r[3]["data"]["clip"]["available"], False)
        self.assertIs(r[4]["data"]["entries"][0]["available"], False)
        m = r[5]["data"]["markers"][0]
        self.assertEqual((m["color"], m["url"], m["target"]), (None, None, None))
        self.assertEqual(out["transactions"], [])
        out = panel_batch([("query", {"what": "item.metadata", "item": "interview.mp4"}),
                           ("apply_ops", {"ops": [setf("interview.mp4", "project", COMMENT, "x")]})], {"noMetadata": True})
        self.assertIn("not available", out["replies"][0]["data"]["entries"][0]["error"])
        self.assertEqual(out["replies"][1]["code"], "UNSUPPORTED")

    def test_the_stale_item_knob_bites(self):
        """A project item fetched before a transaction throws after it (and is recorded as a violation): the knob the
        parity tests run with would catch a read-back that reused the plan's item."""
        script = """
const { createMocks } = require(process.argv[1]);
(async () => {
  const m = createMocks({ mock: { staleItems: true } });
  const before = (await m.root.getItems())[0];
  const xml = await m.ppro.Metadata.getXMPMetadata(before);
  m.project.lockedAccess(() => m.project.executeTransaction((c) => { c.addAction(m.ppro.Metadata.createSetXMPMetadataAction(before, xml + " ")); }, "t"));
  let threw = null;
  try { await m.ppro.Metadata.getXMPMetadata(before); } catch (e) { threw = e.message; }
  const fresh = (await m.root.getItems())[0];
  const now = await m.ppro.Metadata.getXMPMetadata(fresh);
  process.stdout.write(JSON.stringify({ threw, changed: now === xml + " ", violations: m.record.violations.length }));
})();
"""
        p = subprocess.run([NODE, "-e", script, str(REPO / "tests" / "panel" / "mocks.js")], capture_output=True,
                           text=True, encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        got = json.loads(p.stdout)
        self.assertIn("no longer valid", got["threw"])
        self.assertEqual((got["changed"], got["violations"]), (True, 1))


if __name__ == "__main__":
    unittest.main()
