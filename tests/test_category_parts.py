"""The category parts of the generic layer (0.8): apply_ops' ops and query's reads may live one category per file in
four places - plugin/lib/ops_<category>.js (the panel), ppro_bridge/spec_parts/<category>.json (the spec, merged into
actions.json by scripts/merge_spec.py), broker/fake_parts/<category>.py (the fake panel) - and reach the CLI through
query --params / apply_ops --json.

Checked here: the repository's three lists name the same categories with the same names in the same order;
actions.json is what the fragments give; the merge (idempotent, refuses duplicates); the fake's merge; and one
made-up category "zz" taken through all four places in a temporary copy (the real panel in node, its bundle, both code
hashes, the .ccx file list, the fake, the library and the CLI). Nothing here connects anywhere.

    python -m unittest discover -s tests -p "test_category_parts.py"
"""

import helpers  # noqa: F401  (first: points PPRO_BRIDGE_URL at a dead port, so nothing here can reach 8017)

import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from helpers import REPO, fake_rpc

for _p in (REPO, REPO / "broker"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from ppro_bridge import ccx, cli, ops, panelhash, spec  # noqa: E402
from ppro_bridge.errors import BridgeError  # noqa: E402

import fake_panel as fake  # noqa: E402


def _load(name, path):
    module_spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


merge_spec = _load("_test_merge_spec", REPO / "scripts" / "merge_spec.py")
panel_spec = _load("_test_panel_spec_parts", REPO / "scripts" / "panel_spec.py")

PLUGIN = REPO / "plugin"
LIB = PLUGIN / "lib"
SPEC_PATH = REPO / "ppro_bridge" / "actions.json"
SPEC_PARTS = REPO / "ppro_bridge" / "spec_parts"
FAKE_PARTS = REPO / "broker" / "fake_parts"
HARNESS = REPO / "tests" / "panel" / "harness.js"
BUILD_PANEL = REPO / "scripts" / "build_panel.py"
NODE = shutil.which("node")
VERSION = (REPO / "VERSION").read_text(encoding="utf-8").strip()
MODULE_LINE = re.compile(r'^  \["([a-z][a-z0-9_]*)", require\("\./lib/ops_([a-z][a-z0-9_]*)\.js"\)\],$')
LIST_START = "const opsModules = [\n"

# One made-up category, "zz": an op and a read written with the shared helpers, as a real category would be.
ZZ_FRAGMENT = {
    "apply_ops": {
        "zz.set_comment": {
            "doc": "Test fragment: replace one marker's comments, like marker.set_comment.",
            "properties": {"guid": {"type": "string"}, "name": {"type": "string"},
                           "atSeconds": {"type": "number"}, "comments": {"type": "string", "required": True}},
            "requireOneOf": [["guid", "name"]],
            "readBack": "Marker#getComments",
            "evidence": "a test fragment (tests/test_category_parts.py): pass on the node harness, not a live call",
        },
    },
    "query": {
        "zz.count": {
            "doc": "Test fragment: how many markers of the active sequence have this name.",
            "properties": {"name": {"type": "string", "required": True, "doc": "The markers' exact name"}},
        },
    },
}
ZZ_MODULE = """/* A test category module (tests/test_category_parts.py). */
module.exports = function (deps, shared) {
  const core = deps.core;
  return {
    ops: {
      "zz.set_comment": {
        needs: "sequence",
        async plan(env, op) {
          const t = await shared.markerTarget(env, op);
          return {
            target: shared.briefMarker(t.d), keys: [[shared.markerKey(t.d), "comments"]],
            before: { comments: t.d.comments }, after: { comments: op.comments },
            build: () => t.m.createSetCommentsAction(op.comments),
            async readBack() {
              const d = await shared.markerNow(env, t);
              return d ? { readBack: { comments: d.comments }, verified: d.comments === op.comments }
                : { readBack: { found: false }, verified: false };
            },
          };
        },
      },
    },
    queries: {
      "zz.count": async (p, ctx) => {
        const { sequence } = await core.requireSequence(ctx);
        const hits = (await shared.readMarkers(sequence)).list.filter((h) => h.d.name === p.name);
        return { what: "zz.count", sequence: sequence.name, count: hits.length };
      },
    },
  };
};
"""
ZZ_PART = '''"""A test part (tests/test_category_parts.py): the fake side of the category zz."""

fp = None  # the fake panel module, set by fake_panel.merge_parts


def _op_set_comment(env, op):
    m, d = fp._marker_target(env, op)

    def apply():
        m["comments"] = op["comments"]

    def read_back():
        now = fp._marker_now(m)
        if now is None:
            return {"found": False}, False
        return {"comments": now["comments"]}, now["comments"] == op["comments"]

    return {"target": fp._brief_marker(d), "keys": [(fp._marker_key(d), "comments")],
            "before": {"comments": d["comments"]}, "after": {"comments": op["comments"]},
            "apply": apply, "read_back": read_back}


def _q_count(p):
    _, seq = fp.require_sequence()
    return {"what": "zz.count", "sequence": seq["name"],
            "count": sum(1 for m in fp.STATE["markers"] if m["name"] == p["name"])}


OPS = {"zz.set_comment": ("sequence", _op_set_comment, False)}
QUERIES = {"zz.count": _q_count}
'''
# Factories called with stand-ins for deps and shared, to list a module's names without running the panel: a module's
# top level only binds names (const core = deps.core ...), which a stand-in answers with itself.
NAMES_JS = """
const stub = new Proxy(function () {}, {
  get: (t, k) => (k === Symbol.toPrimitive ? () => 0 : stub), apply: () => stub, construct: () => stub,
});
const out = {};
for (const file of process.argv.slice(1)) {
  const made = require(file)(stub, stub);
  out[file] = { ops: Object.keys(made.ops || {}), queries: Object.keys(made.queries || {}) };
}
process.stdout.write(JSON.stringify(out));
"""


def read_json(path):
    return json.loads(Path(path).read_bytes().decode("utf-8"))


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def variants_of(doc):
    """(apply_ops' variants, query's variants) of a spec document."""
    by_name = {a["name"]: a for a in doc["actions"]}
    return by_name["apply_ops"]["params"]["ops"]["items"]["variants"], by_name["query"]["variants"]


def listed_modules(main_js: Path):
    """The category modules main.js lists: [(category, file category)] from the lines of its opsModules array."""
    text = main_js.read_bytes().decode("utf-8")
    body = text.split(LIST_START, 1)[1].split("];\n", 1)[0]
    out = []
    for line in body.splitlines():
        m = MODULE_LINE.match(line)
        if not m:
            raise AssertionError(f"plugin/main.js: opsModules holds a line that is not one module: {line!r}")
        out.append(m.groups())
    return out


def module_names(files):
    """{file name: (op names, query names)} of category modules, in their own order (node)."""
    files = [Path(f) for f in files]
    if not files:
        return {}
    p = subprocess.run([NODE, "-e", NAMES_JS, *map(str, files)], capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    if p.returncode != 0:
        raise AssertionError(f"listing the modules' names failed: {p.stderr}")
    out = json.loads(p.stdout)
    return {f.name: (out[str(f)]["ops"], out[str(f)]["queries"]) for f in files}


def harness(cmd, req, main_js, expect_ok=True):
    p = subprocess.run([NODE, str(HARNESS), cmd, "--bundle", str(main_js)], input=json.dumps(req), capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    if not expect_ok:
        return p
    if p.returncode != 0:
        raise AssertionError(f"harness {cmd} exited {p.returncode}: {p.stdout}\n{p.stderr}")
    out = json.loads(p.stdout)
    assert out.get("ok") is True, out
    assert "violations" not in out, out["violations"]
    return out


def temp_plugin(root: Path, modules: dict, listed=None) -> Path:
    """A copy of plugin/ under root with extra lib/ops_<category>.js files ({category: source}) listed in main.js'
    opsModules (`listed`: the (category, file category) pairs to list; default each module once). Returns main.js."""
    plugin = root / "plugin"
    shutil.copytree(PLUGIN, plugin)
    for category, source in modules.items():
        write(plugin / "lib" / f"ops_{category}.js", source)
    pairs = [(c, c) for c in modules] if listed is None else listed
    main = plugin / "main.js"
    text = main.read_bytes().decode("utf-8")
    assert text.count(LIST_START) == 1
    lines = "".join(f'  ["{name}", require("./lib/ops_{file}.js")],\n' for name, file in pairs)
    write(main, text.replace(LIST_START, LIST_START + lines))
    return main


@contextlib.contextmanager
def spec_as(doc):
    """ppro_bridge.spec answering from `doc` instead of actions.json (the fake, the library and the CLI read it)."""
    actions = {a["name"]: a for a in doc["actions"]}
    with mock.patch.object(spec, "load", lambda: doc), mock.patch.object(spec, "_actions", lambda: actions), \
            mock.patch.object(ops, "QUERY_NAMES", tuple(actions["query"]["params"]["what"]["enum"])), \
            mock.patch.object(ops, "OP_NAMES", tuple(actions["apply_ops"]["params"]["ops"]["items"]["variants"])):
        yield


# ---------------------------------------------------------------- the repository's lists

class RepositoryListsTest(unittest.TestCase):
    """What is in the repository now: every category has its three files, listed where they must be, in one order."""

    def categories(self):
        return sorted(p.stem for p in SPEC_PARTS.glob("*.json")) if SPEC_PARTS.is_dir() else []

    def test_the_built_in_tables_are_the_merge_scripts_lists(self):
        js = (LIB / "handlers_ops.js").read_text(encoding="utf-8")
        table = js.split("const OPS = {", 1)[1].split("\n  };", 1)[0]
        self.assertEqual(re.findall(r'(?m)^    "([a-z]+\.[a-z_]+)": ', table), list(merge_spec.BUILTIN_OPS))
        queries = js.split("const QUERIES = {", 1)[1].split("\n  };", 1)[0]
        self.assertEqual(re.findall(r"(?m)^    async (\w+)\(", queries), list(merge_spec.BUILTIN_QUERIES))
        ops_variants, query_variants = variants_of(spec.load())
        self.assertEqual(list(ops_variants)[:len(merge_spec.BUILTIN_OPS)], list(merge_spec.BUILTIN_OPS))
        self.assertEqual(list(query_variants)[:len(merge_spec.BUILTIN_QUERIES)], list(merge_spec.BUILTIN_QUERIES))
        self.assertEqual(merge_spec.VARIANT_KEYS, {"doc", "properties", "requireOneOf", "additionalProperties",
                                                   "readBack", "evidence", "removes", "direct", "caution", "devOnly"})

    def test_the_name_rules_are_the_same_in_the_three_places(self):
        js = (LIB / "handlers_ops.js").read_text(encoding="utf-8")
        for rule, fake_rule in ((merge_spec.CATEGORY, fake.PART_NAME), (merge_spec.OP_NAME, fake.PART_OP_NAME),
                                (merge_spec.QUERY_NAME, fake.PART_QUERY_NAME)):
            self.assertEqual(rule.pattern, f"^{fake_rule.pattern}$")
            self.assertIn(f"/{rule.pattern}/", js)

    def test_every_category_has_its_three_files_in_the_three_lists(self):
        categories = self.categories()
        self.assertEqual(sorted(p.stem[4:] for p in LIB.glob("ops_*.js")), categories, "plugin/lib/ops_<category>.js")
        self.assertEqual(sorted(p.stem for p in FAKE_PARTS.glob("*.py") if p.stem != "__init__"), categories,
                         "broker/fake_parts/<category>.py")
        listed = listed_modules(PLUGIN / "main.js")
        self.assertEqual([name for name, _ in listed], categories, "plugin/main.js opsModules, in category order")
        self.assertEqual([file for _, file in listed], categories, "a module is listed under its file's category")
        self.assertEqual([name for name, _ in fake.PARTS], categories, "broker/fake_panel.py PARTS, in category order")
        for name, part in fake.PARTS:
            self.assertEqual(Path(part.__file__).resolve(), (FAKE_PARTS / f"{name}.py").resolve())
            self.assertIs(part.fp, fake)
        for path in LIB.glob("ops_*.js"):  # an op name is only ever a key of a table: never eval, never a call by name
            js = path.read_text(encoding="utf-8")
            self.assertNotIn("eval(", js, path.name)
            self.assertNotIn("Function(", js, path.name)

    def test_actions_json_is_what_the_fragments_give(self):
        """Fails until `python scripts/merge_spec.py` has run after a fragment changed."""
        changed, notes = merge_spec.run(check=True)
        self.assertEqual(([p.name for p in changed], notes), ([], []), "run python scripts/merge_spec.py")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(merge_spec.main(["--check"]), 0)

    def test_the_fake_has_every_name_in_spec_order(self):
        ops_variants, query_variants = variants_of(spec.load())
        self.assertEqual(list(fake.OPS), list(ops_variants))
        self.assertEqual(list(fake.QUERIES), list(query_variants))
        for name, (_, _, direct) in fake.OPS.items():
            self.assertEqual(direct, bool(ops_variants[name].get("direct")), name)

    @unittest.skipIf(NODE is None, "node is not installed")
    def test_each_category_lists_the_same_names_in_its_three_files(self):
        parts = dict(fake.PARTS)
        names = module_names(LIB / f"ops_{c}.js" for c in self.categories())
        for category in self.categories():
            with self.subTest(category=category):
                fragment = read_json(SPEC_PARTS / f"{category}.json")
                want = (list(fragment.get("apply_ops", {})), list(fragment.get("query", {})))
                self.assertEqual(names[f"ops_{category}.js"], want, "plugin/lib: the fragment's names, in its order")
                self.assertEqual((list(parts[category].OPS), list(parts[category].QUERIES)), want, "broker/fake_parts")


# ---------------------------------------------------------------- scripts/merge_spec.py

class MergeSpecTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec_path = self.root / "actions.json"
        self.spec_js = self.root / "lib" / "spec.js"
        self.parts = self.root / "spec_parts"
        shutil.copyfile(SPEC_PATH, self.spec_path)
        write(self.spec_js, (LIB / "spec.js").read_bytes().decode("utf-8"))
        # the shipped fragments are the baseline: merging exactly these gives the shipped files
        self.parts.mkdir()
        for real in sorted(SPEC_PARTS.glob("*.json")):
            shutil.copyfile(real, self.parts / real.name)
        self.base_ops, self.base_queries = (list(v) for v in variants_of(read_json(SPEC_PATH)))

    def run_merge(self, check=False):
        return merge_spec.run(self.spec_path, self.parts, self.spec_js, VERSION, check=check)

    def fragment(self, category, doc):
        return write(self.parts / f"{category}.json", json.dumps(doc, indent=1) + "\n")

    def refused(self, *needles):
        before = (self.spec_path.read_bytes(), self.spec_js.read_bytes())
        with self.assertRaises(merge_spec.MergeError) as cm:
            self.run_merge()
        text = "\n".join(cm.exception.problems)
        for needle in needles:
            self.assertIn(needle, text)
        self.assertEqual((self.spec_path.read_bytes(), self.spec_js.read_bytes()), before, "a refusal writes nothing")
        return cm.exception.problems

    def test_no_fragments_changes_nothing(self):
        before = (self.spec_path.read_bytes(), self.spec_js.read_bytes())
        self.assertEqual(self.run_merge(), ([], []))  # the shipped fragments only
        write(self.parts / "notes.txt", "not a fragment\n")
        self.assertEqual(self.run_merge(), ([], []))  # a file that is not a fragment is ignored
        self.assertEqual((self.spec_path.read_bytes(), self.spec_js.read_bytes()), before)
        self.assertEqual(before, (SPEC_PATH.read_bytes(), (LIB / "spec.js").read_bytes()))

    def test_a_fragment_adds_its_variants_and_nothing_else(self):
        before = read_json(self.spec_path)
        self.fragment("zz", ZZ_FRAGMENT)
        self.assertEqual([p.name for p in self.run_merge(check=True)[0]], ["actions.json", "spec.js"])
        self.assertEqual(read_json(self.spec_path), before, "--check writes nothing")
        changed, notes = self.run_merge()
        self.assertEqual([p.name for p in changed], ["actions.json", "spec.js"])
        self.assertEqual(notes, ["added apply_ops variant zz.set_comment (spec_parts/zz.json)",
                                 "added query variant zz.count (spec_parts/zz.json)"])
        after = read_json(self.spec_path)
        ops_variants, query_variants = variants_of(after)
        self.assertEqual(list(ops_variants), self.base_ops + ["zz.set_comment"])
        self.assertEqual(list(query_variants), self.base_queries + ["zz.count"])
        self.assertEqual(ops_variants["zz.set_comment"], ZZ_FRAGMENT["apply_ops"]["zz.set_comment"])
        query = next(a for a in after["actions"] if a["name"] == "query")
        self.assertEqual(query["params"]["what"]["enum"], list(query_variants))
        # everything else is as it was: take the additions out again and the document is the old one
        del ops_variants["zz.set_comment"], query_variants["zz.count"]
        query["params"]["what"]["enum"].remove("zz.count")
        self.assertEqual(after, before)
        self.assertEqual(self.spec_js.read_bytes().decode("utf-8"),
                         panel_spec.render(read_json(self.spec_path), VERSION))
        self.assertNotIn(b"\r", self.spec_path.read_bytes() + self.spec_js.read_bytes())

    def test_the_merge_is_idempotent_and_follows_the_fragments(self):
        self.fragment("zz", ZZ_FRAGMENT)
        self.run_merge()
        once = (self.spec_path.read_bytes(), self.spec_js.read_bytes())
        self.assertEqual(self.run_merge(), ([], []))
        self.assertEqual((self.spec_path.read_bytes(), self.spec_js.read_bytes()), once)
        # an edited variant is updated, a second fragment sorts by file name, a removed fragment's variants go
        edited = json.loads(json.dumps(ZZ_FRAGMENT))
        edited["query"]["zz.count"]["doc"] = "Test fragment: edited."
        self.fragment("zz", edited)
        self.fragment("aa", {"query": {"aa.first": {"doc": "Test fragment: sorts before zz.", "properties": {}}}})
        changed, notes = self.run_merge()
        self.assertEqual(notes, ["added query variant aa.first (spec_parts/aa.json)",
                                 "updated query variant zz.count (spec_parts/zz.json)"])
        self.assertEqual(list(variants_of(read_json(self.spec_path))[1]),
                         list(merge_spec.BUILTIN_QUERIES) + ["aa.first"]
                         + self.base_queries[len(merge_spec.BUILTIN_QUERIES):] + ["zz.count"])
        (self.parts / "zz.json").unlink()
        (self.parts / "aa.json").unlink()
        changed, notes = self.run_merge()
        self.assertEqual(sorted(notes), ["dropped apply_ops variant zz.set_comment (no fragment defines it)",
                                         "dropped query variant aa.first (no fragment defines it)",
                                         "dropped query variant zz.count (no fragment defines it)"])
        self.assertEqual((self.spec_path.read_bytes(), self.spec_js.read_bytes()),
                         (SPEC_PATH.read_bytes(), (LIB / "spec.js").read_bytes()), "back to the shipped files, byte for byte")

    def test_duplicates_and_built_in_names_are_refused(self):
        self.fragment("zz", ZZ_FRAGMENT)
        self.fragment("zy", {"query": ZZ_FRAGMENT["query"]})
        self.refused("spec_parts/zz.json: query 'zz.count' is also in spec_parts/zy.json")
        (self.parts / "zy.json").unlink()
        clash = {"apply_ops": {"marker.add": ZZ_FRAGMENT["apply_ops"]["zz.set_comment"]},
                 "query": {"clips": ZZ_FRAGMENT["query"]["zz.count"]}}
        self.fragment("zy", clash)
        self.refused("spec_parts/zy.json: apply_ops 'marker.add' already exists outside the fragments",
                     "spec_parts/zy.json: query 'clips' already exists outside the fragments")

    def test_a_file_that_is_not_a_fragment_is_refused(self):
        good_op = ZZ_FRAGMENT["apply_ops"]["zz.set_comment"]
        cases = [
            ("Bad-Name", ZZ_FRAGMENT, "a fragment is named <category>.json"),
            ("zz", {"actions": []}, "the keys apply_ops and / or query only"),
            ("zz", {"query": []}, "query must be an object of variants by name"),
            ("zz", {"apply_ops": {"SetComment": good_op}}, "the name must match"),
            ("zz", {"apply_ops": {"zz.x": dict(good_op, reply=["x"])}}, "unknown variant key 'reply'"),
            ("zz", {"apply_ops": {"zz.x": {k: v for k, v in good_op.items() if k != "evidence"}}}, "needs evidence"),
            ("zz", {"query": {"zz.x": {"doc": "A doc."}}}, "needs properties"),
            ("zz", {"query": {"zz.x": {"doc": "A doc.", "properties": {"what": {"type": "string"}}}}},
             "must not redefine the tag param"),
            ("zz", {"query": {"zz.x": {"doc": "A doc.", "properties": {}, "removes": True}}}, "removes is for apply_ops"),
            ("zz", {"query": {"zz.x": {"doc": "A doc.", "properties": {}, "caution": "x"}}}, "caution is for apply_ops"),
        ]
        for category, doc, needle in cases:
            with self.subTest(needle=needle):
                path = self.fragment(category, doc)
                self.refused(needle)
                path.unlink()
        write(self.parts / "zz.json", '{"query": {"zz.a": {"doc": "x", "properties": {}}, "zz.a": {"doc": "y", "properties": {}}}}')
        self.refused('"zz.a" is there twice')

    def test_a_reformatted_actions_json_is_left_alone(self):
        self.fragment("zz", ZZ_FRAGMENT)
        write(self.spec_path, json.dumps(read_json(self.spec_path), indent=2) + "\n")
        self.refused("the merge would reformat the whole file")

    def test_the_command_line(self):
        out = subprocess.run([sys.executable, str(REPO / "scripts" / "merge_spec.py"), "--check"], capture_output=True,
                             text=True, encoding="utf-8", timeout=60)
        self.assertEqual((out.returncode, out.stderr), (0, ""), out.stdout)
        self.assertIn("nothing to do", out.stdout)


# ---------------------------------------------------------------- the fake panel's merge

class FakeMergeTest(unittest.TestCase):
    def part(self, **attrs):
        return types.SimpleNamespace(**dict({"fp": None, "OPS": {}, "QUERIES": {}}, **attrs))

    def merge(self, *parts):
        ops_table, queries = dict(fake.OPS), dict(fake.QUERIES)
        fake.merge_parts(ops_table, queries, tuple(parts), fake)
        return ops_table, queries

    def test_no_parts_changes_nothing(self):
        self.assertEqual(self.merge(), (fake.OPS, fake.QUERIES))

    def test_a_part_adds_its_names_and_gets_the_fake(self):
        def plan(env, op):
            return {}

        def read(p):
            return {"what": "zz.count"}

        part = self.part(OPS={"zz.set_comment": ("project", plan, False)}, QUERIES={"zz.count": read})
        ops_table, queries = self.merge(("zz", part))
        self.assertEqual(list(ops_table), list(fake.OPS) + ["zz.set_comment"])
        self.assertEqual(list(queries), list(fake.QUERIES) + ["zz.count"])
        self.assertIs(part.fp, fake)
        self.assertNotIn("zz.count", fake.QUERIES)  # the test's copies, not the fake's own tables

    def test_refusals(self):
        def fn(*args):
            return {}

        good = self.part(QUERIES={"zz.count": fn})
        cases = [
            ((("zz", good), ("zy", self.part(QUERIES={"zz.count": fn}))),
             'query "zz.count" is defined twice (fake_parts/zz.py and fake_parts/zy.py)'),
            ((("zz", self.part(OPS={"marker.add": ("sequence", fn, False)})),),
             'op "marker.add" is defined twice (fake_panel.py and fake_parts/zz.py)'),
            ((("zz", self.part(QUERIES={"clips": fn})),), 'query "clips" is defined twice (fake_panel.py and fake_parts/zz.py)'),
            ((("zz", good), ("zz", good)), "fake_parts/zz.py is listed twice"),
            ((("Zz", good),), "every entry of PARTS is (category, module)"),
            ((good,), "every entry of PARTS is (category, module)"),
            ((("zz", types.SimpleNamespace(OPS={})),), "has no QUERIES dict"),
            ((("zz", self.part(OPS={"zz.x": ("timeline", fn, False)})),), 'op "zz.x" is not ("sequence" | "project"'),
            ((("zz", self.part(OPS={"zz.x": fn})),), 'op "zz.x" is not ("sequence" | "project"'),
            ((("zz", self.part(OPS={"SetX": ("project", fn, False)})),), '"SetX" is not a name for an op'),
            ((("zz", self.part(QUERIES={"zz.x": "clips"})),), 'query "zz.x" is not a function'),
        ]
        for parts, needle in cases:
            with self.subTest(needle=needle):
                with self.assertRaises(ValueError) as cm:
                    self.merge(*parts)
                self.assertIn(needle, str(cm.exception))


# ---------------------------------------------------------------- one category through all four places

@unittest.skipIf(NODE is None, "node is not installed")
class CategoryEndToEndTest(unittest.TestCase):
    """The made-up category zz in a temporary copy: fragment -> merged spec -> spec.js, module -> panel (and its
    bundle, hashes and package list), part -> fake, and the library / CLI on top."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        root = Path(cls.tmp.name)
        cls.main = temp_plugin(root, {"zz": ZZ_MODULE})
        cls.plugin = cls.main.parent
        spec_path = root / "actions.json"
        shutil.copyfile(SPEC_PATH, spec_path)
        write(root / "spec_parts" / "zz.json", json.dumps(ZZ_FRAGMENT, indent=1) + "\n")
        changed, _ = merge_spec.run(spec_path, root / "spec_parts", cls.plugin / "lib" / "spec.js", VERSION)
        assert [p.name for p in changed] == ["actions.json", "spec.js"], changed
        cls.merged = read_json(spec_path)
        cls.part = _load("_test_fake_part_zz", write(root / "fake_parts" / "zz.py", ZZ_PART))

    STEPS = [
        ("query", {"what": "zz.count", "name": "harness marker"}),
        ("apply_ops", {"ops": [{"op": "zz.set_comment", "name": "harness marker", "comments": "from zz"}],
                       "undoLabel": "Agent: zz"}),
        ("query", {"what": "markers"}),
        ("apply_ops", {"ops": [{"op": "zz.set_comment", "name": "harness marker", "comments": "a"},
                               {"op": "marker.set_comment", "name": "harness marker", "comments": "b"}]}),
        ("apply_ops", {"ops": [{"op": "zz.set_comment", "name": "No such marker", "comments": "a"}]}),
        ("query", {"what": "zz.count"}),
        ("query", {"what": "zz.count", "name": "x", "bin": "EN"}),
    ]

    def fake_replies(self):
        """The same steps on the fake with the part merged in and the merged spec (restored afterwards)."""
        fake.reset()
        self.addCleanup(fake.reset)
        ops_table, queries = dict(fake.OPS), dict(fake.QUERIES)
        fake.merge_parts(ops_table, queries, (("zz", self.part),), fake)
        with mock.patch.object(fake, "OPS", ops_table), mock.patch.object(fake, "QUERIES", queries), \
                spec_as(self.merged):
            replies = [fake.dispatch({"id": "t", "action": a, "params": p}) for a, p in self.STEPS]
            return replies, list(fake.TRANSACTIONS)

    def check_replies(self, replies, transactions):
        count, wrote, markers, conflict, missing, bad1, bad2 = replies
        self.assertEqual((count["ok"], count["data"]["what"], count["data"]["count"]), (True, "zz.count", 1), count)
        self.assertTrue(wrote["ok"], wrote)
        result = wrote["data"]["results"][0]
        self.assertEqual((wrote["data"]["verified"], wrote["data"]["undoLabel"], result["op"], result["before"],
                          result["after"], result["readBack"], result["verified"]),
                         (True, "Agent: zz", "zz.set_comment", {"comments": ""}, {"comments": "from zz"},
                          {"comments": "from zz"}, True))
        self.assertEqual(markers["data"]["markers"][0]["comments"], "from zz")
        # a category op is planned with the built-in ones: one conflict check, one transaction, nothing committed
        self.assertEqual((conflict["ok"], conflict["code"], conflict["outcome"]), (False, "BAD_PARAMS", "not_committed"))
        self.assertIn("ops[0] (zz.set_comment) and ops[1] (marker.set_comment) both set comments of marker:",
                      conflict["error"])
        self.assertEqual((missing["code"], missing["outcome"]), ("NOT_FOUND", "not_committed"))
        self.assertIn("ops[0] zz.set_comment: No marker", missing["error"])
        self.assertEqual(bad1["data"]["problems"], ["params.name: required"])  # the fragment's param spec is checked
        self.assertEqual(bad2["data"]["problems"], ["params.bin: unknown param"])
        self.assertEqual(transactions, ["Agent: zz"])

    def test_the_panel_runs_the_category(self):
        d = harness("describe", {}, self.main)
        self.assertEqual((d["specMismatch"], d["handlers"]), (None, [a["name"] for a in self.merged["actions"]]))
        out = harness("batch", {"steps": [{"action": a, "params": p} for a, p in self.STEPS]}, self.main)
        self.check_replies(out["replies"], out["transactions"])

    def test_the_fake_runs_the_category_like_the_panel(self):
        replies, transactions = self.fake_replies()
        self.check_replies(replies, transactions)
        panel = harness("batch", {"steps": [{"action": a, "params": p} for a, p in self.STEPS]}, self.main)["replies"]
        for (action, params), got, want in zip(self.STEPS, panel, replies):
            with self.subTest(action=action, params=params):
                self.assertEqual((got["ok"], got.get("code"), got.get("outcome")),
                                 (want["ok"], want.get("code"), want.get("outcome")))
                if "problems" in (got.get("data") or {}):  # the spec check: the same problems, the same words
                    self.assertEqual((got["error"], got["data"]), (want["error"], want["data"]))

    def test_the_library_and_the_cli_reach_the_category(self):
        rpc, reloaded, calls = fake_rpc()
        self.addCleanup(reloaded.reset)
        ops_table, queries = dict(reloaded.OPS), dict(reloaded.QUERIES)
        reloaded.merge_parts(ops_table, queries, (("zz", self.part),), reloaded)
        with mock.patch.object(reloaded, "OPS", ops_table), mock.patch.object(reloaded, "QUERIES", queries), \
                spec_as(self.merged):
            self.assertEqual(ops.query(rpc, what="zz.count", params={"name": "harness marker"})["count"], 1)
            self.assertEqual(ops.query(rpc, what="zz.count", params='{"name": "nobody"}')["count"], 0)
            params_file = write(Path(self.tmp.name) / "count.json", '{"name": "harness marker"}')
            self.assertEqual(ops.query(rpc, what="zz.count", params=str(params_file))["count"], 1)
            for kwargs, needle in (({"what": "zz.count"}, "params.name: required"),
                                   ({"what": "zz.count", "at": 1.0}, "query --what zz.count takes --params only; not --at"),
                                   ({"what": "zz.count", "params": {"name": "x", "what": "clips"}}, "--what names the read"),
                                   ({"what": "zz.count", "params": "[1]"}, "--what names the read"),
                                   ({"what": "zz.count", "params": "{nope"}, "is not valid JSON"),
                                   ({"what": "bins", "bin": "EN", "params": {"bin": "EN"}}, "bin is given by an option and in --params"),
                                   ({"what": "markers", "params": {"name": "x"}}, "params.name: unknown param")):
                with self.subTest(kwargs=kwargs):
                    with self.assertRaises(BridgeError) as cm:
                        ops.query(rpc, **kwargs)
                    self.assertEqual(cm.exception.code, "BAD_PARAMS")
                    self.assertIn(needle, str(cm.exception))
            data = ops.apply_ops(rpc, ops=[{"op": "zz.set_comment", "name": "harness marker", "comments": "lib"}])
            self.assertEqual((data["verified"], data["results"][0]["readBack"]), (True, {"comments": "lib"}))

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cli.main(["query", "--what", "zz.count", "--params", '{"name": "harness marker"}'], rpc=rpc)
            self.assertEqual((code, json.loads(buf.getvalue())["data"]["count"]), (0, 1))
        # the built-in reads take --params too (the spec decides), and their own options as before
        rpc, reloaded, calls = fake_rpc()
        self.assertEqual(ops.query(rpc, what="bins", params={"bin": "EN"}), ops.query(rpc, what="bins", bin="EN"))
        self.assertEqual(ops.query(rpc, what="clip", track="V1", at=5.0, params={"maxKeyframes": 3}),
                         ops.query(rpc, what="clip", track="V1", at=5.0, max_keyframes=3))

    def test_the_build_the_hashes_and_the_package_take_the_new_file(self):
        self.assertEqual(module_names([self.plugin / "lib" / "ops_zz.js"]),
                         {"ops_zz.js": (["zz.set_comment"], ["zz.count"])})
        self.assertIn(("zz", "zz"), listed_modules(self.main))  # the real categories are listed too
        # both code hashes (the panel's own, Python's) count lib/ops_zz.js
        files = {rel: (self.plugin / rel).read_bytes() for rel in ccx.plugin_files(self.plugin)}
        self.assertIn("lib/ops_zz.js", files)  # the .ccx package's file list
        whole = panelhash.code_hash(self.plugin)
        self.assertEqual(whole, panelhash.hash_files(files))
        self.assertNotEqual(whole, panelhash.hash_files({k: v for k, v in files.items() if k != "lib/ops_zz.js"}))
        ping = harness("call", {"action": "ping", "params": {"probe": True}}, self.main)["reply"]["data"]
        self.assertEqual(ping["codeHash"], whole)
        # the one-file bundle (scripts/build_panel.py) holds the module and runs it
        out = Path(self.tmp.name) / "bundle" / "main.js"
        p = subprocess.run([sys.executable, str(BUILD_PANEL), "--out", str(out), "--plugin", str(self.plugin), "--assets"],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('definitions["./lib/ops_zz.js"]', out.read_text(encoding="utf-8"))
        d = harness("describe", {}, out)
        self.assertEqual((d["modules"], d["specMismatch"]), ("bundle", None))
        reply = harness("call", {"action": "query", "params": {"what": "zz.count", "name": "harness marker"}}, out)["reply"]
        self.assertEqual(reply["data"]["count"], 1)


@unittest.skipIf(NODE is None, "node is not installed")
class PanelMergeRefusalsTest(unittest.TestCase):
    """handlers_ops.js mergeModules: a panel with a wrong category module does not load, and says why."""

    def load(self, modules, listed=None):
        with tempfile.TemporaryDirectory() as tmp:
            return harness("describe", {}, temp_plugin(Path(tmp), modules, listed), expect_ok=False)

    def test_the_copy_itself_loads(self):
        p = self.load({})
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_refusals(self):
        def module(body):
            return f"module.exports = function (deps, shared) {{\n  return {body};\n}};\n"

        op = '{ needs: "sequence", async plan(env, op) { return {}; } }'
        cases = [
            ({"zz": ZZ_MODULE, "zy": module('{ queries: { "zz.count": async () => ({}) } }')}, None,
             'query "zz.count" is defined twice (ops_zz.js and ops_zy.js)'),
            ({"zz": module(f'{{ ops: {{ "marker.add": {op} }} }}')}, None,
             'op "marker.add" is defined twice (handlers_ops.js and ops_zz.js)'),
            ({"zz": module('{ queries: { clips: async () => ({}) } }')}, None,
             'query "clips" is defined twice (handlers_ops.js and ops_zz.js)'),
            ({"zz": ZZ_MODULE}, [("zz", "zz"), ("zz", "zz")], "ops_zz.js is listed twice"),
            ({"zz": module("null")}, None, "ops_zz.js did not return { ops, queries }"),
            ({"zz": module("{ ops: {}, handlers: {} }")}, None, "ops_zz.js returned handlers"),
            ({"zz": module('{ ops: { "zz.x": { needs: "timeline", plan() {} } } }')}, None,
             'ops_zz.js: op "zz.x" is not { needs'),
            ({"zz": module(f'{{ ops: {{ "SetX": {op} }} }}')}, None, 'ops_zz.js: "SetX" is not a name for an op'),
            ({"zz": module('{ queries: { "zz.x": "clips" } }')}, None, 'ops_zz.js: query "zz.x" is not a function'),
        ]
        for modules, listed, needle in cases:
            with self.subTest(needle=needle):
                p = self.load(modules, listed)
                self.assertNotEqual(p.returncode, 0, p.stdout)
                out = json.loads(p.stdout)  # the harness reports the load error; the panel never came up
                self.assertIs(out["ok"], False)
                self.assertIn("Video Agent Bridge ops modules: " + needle, out["error"])


if __name__ == "__main__":
    unittest.main()
