"""Merge the per-category spec fragments into ppro_bridge/actions.json, then regenerate plugin/lib/spec.js.

    python scripts/merge_spec.py            merge; write the files that changed
    python scripts/merge_spec.py --check    write nothing; exit 1 when a file is out of step with the fragments

A fragment is ppro_bridge/spec_parts/<category>.json:

    {"apply_ops": {"<op name>": {variant}, ...}, "query": {"<what>": {variant}, ...}}

with each variant in the format actions.json uses (apply_ops: params.ops.items.variants; query: variants). Both keys
are optional. actions.json stays the shipped source of truth: fragments are inputs, and the panel, the fake panel, the
CLI and the tests read actions.json only.

What the merge does, and nothing else:
  - the built-in variants (BUILTIN_OPS / BUILTIN_QUERIES below: the ones plugin/lib/handlers_ops.js defines itself)
    stay as actions.json has them, first, in their order;
  - every fragment variant follows, fragments in file-name order, variants in the order the fragment lists them (the
    order plugin/main.js lists the category modules in, and broker/fake_panel.py its parts);
  - a variant that is neither built-in nor in a fragment is dropped (its fragment went, or renamed it);
  - query's params.what.enum is the list of its variants (apply_ops' op tag has no enum: its variants are the list);
  - plugin/lib/spec.js is rendered by scripts/panel_spec.py, as scripts/sync_version.py does.
Refused, writing nothing: a name two fragments define, a fragment variant named like a built-in one, a file that is
not a fragment, and an actions.json that json.dumps(indent=1) does not reproduce byte for byte (the merge would
reformat it). With no fragments both files stay byte-identical.
"""

import argparse
import copy
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SPEC = REPO / "ppro_bridge" / "actions.json"
PARTS = REPO / "ppro_bridge" / "spec_parts"
SPEC_JS = REPO / "plugin" / "lib" / "spec.js"

# The variants plugin/lib/handlers_ops.js (and broker/fake_panel.py) define themselves, in actions.json order.
# tests/test_category_parts.py keeps the three in step.
BUILTIN_OPS = ("marker.add", "marker.remove", "marker.set_name", "marker.set_comment", "marker.set_color",
               "marker.set_duration", "marker.set_type", "marker.move", "clip.set_name", "clip.set_disabled",
               "param.set", "sequence.set_in_out", "sequence.set_player_position", "track.rename", "bin.create",
               "bin.rename")
BUILTIN_QUERIES = ("clips", "clip", "markers", "bins", "sequence")

KINDS = ("apply_ops", "query")  # a fragment's keys: the two actions with variants
CATEGORY = re.compile(r"^[a-z][a-z0-9_]*$")  # <category>.json, ops_<category>.js, fake_parts/<category>.py
OP_NAME = re.compile(r"^[a-z]+\.[a-z_]+$")  # tests/test_apply_ops.py holds every op to it
QUERY_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)?$")
# A variant's keys (tests/test_spec.py VARIANT_KEYS).
VARIANT_KEYS = {"doc", "properties", "requireOneOf", "additionalProperties", "readBack", "evidence", "removes",
                "direct", "caution", "devOnly"}


class MergeError(Exception):
    """The merge is refused; `problems` lists every reason found, not only the first."""

    def __init__(self, problems):
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f'"{key}" is there twice')
        seen[key] = value
    return seen


def read_parts(parts_dir=PARTS) -> list:
    """[(category, fragment dict)] in file-name order; [] when the folder is missing or empty. Raises MergeError for a
    file that is not a fragment (every problem of every file)."""
    parts_dir = Path(parts_dir)
    if not parts_dir.is_dir():
        return []
    parts, problems = [], []
    for path in sorted(parts_dir.iterdir(), key=lambda p: p.name):
        if not path.is_file() or path.suffix != ".json":
            continue  # notes next to the fragments are not fragments
        where = f"spec_parts/{path.name}"
        if not CATEGORY.match(path.stem):
            problems.append(f"{where}: a fragment is named <category>.json with a category of a-z, 0-9 and _")
            continue
        try:
            doc = json.loads(path.read_bytes().decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
        except (OSError, ValueError) as e:
            problems.append(f"{where}: cannot be read as JSON ({e})")
            continue
        if not isinstance(doc, dict) or set(doc) - set(KINDS):
            problems.append(f"{where}: must be an object with the keys apply_ops and / or query only")
            continue
        for kind in KINDS:
            variants = doc.get(kind, {})
            if not isinstance(variants, dict):
                problems.append(f"{where}: {kind} must be an object of variants by name")
                continue
            for name, variant in variants.items():
                problems += [f"{where}: {kind} {name!r}: {p}" for p in _variant_problems(kind, name, variant)]
        parts.append((path.stem, doc))
    if problems:
        raise MergeError(problems)
    return parts


def _variant_problems(kind: str, name: str, variant) -> list:
    pattern = OP_NAME if kind == "apply_ops" else QUERY_NAME
    probs = [] if pattern.match(name) else [f"the name must match {pattern.pattern}"]
    if not isinstance(variant, dict):
        return probs + ["a variant is an object"]
    probs += [f"unknown variant key {k!r}" for k in variant if k not in VARIANT_KEYS]
    if not isinstance(variant.get("doc"), str) or not variant["doc"]:
        probs.append("needs a doc")
    if not isinstance(variant.get("properties"), dict):
        probs.append("needs properties (an object; {} when it takes no params)")
    elif (variant["properties"].get("op" if kind == "apply_ops" else "what")) is not None:
        probs.append("its properties must not redefine the tag param")
    if kind == "apply_ops":
        probs += [f"needs {k} (how it is read back / the live test it passed)" for k in ("readBack", "evidence")
                  if not isinstance(variant.get(k), str) or not variant[k]]
        if "caution" in variant and (not isinstance(variant["caution"], str) or not variant["caution"]):
            probs.append("caution is a sentence: what the op does to the user's own work or Premiere")
        if "devOnly" in variant and (not isinstance(variant["devOnly"], str) or not variant["devOnly"]):
            probs.append("devOnly is a sentence: why a release panel refuses the op")
    else:
        probs += [f"{k} is for apply_ops variants" for k in ("readBack", "removes", "direct", "caution", "devOnly")
                  if k in variant]
    return probs


def _holders(spec: dict):
    """(apply_ops' ops item schema, the query action): the two dicts that hold `variants`."""
    actions = {a["name"]: a for a in spec["actions"]}
    try:
        return actions["apply_ops"]["params"]["ops"]["items"], actions["query"]
    except KeyError as e:
        raise MergeError(f"actions.json has no apply_ops / query action with variants ({e})") from e


def merge(spec: dict, parts: list) -> tuple:
    """(the merged spec, notes): a new dict, `spec` untouched. Raises MergeError (see the module text)."""
    out = copy.deepcopy(spec)
    ops_holder, query = _holders(out)
    problems, notes = [], []
    plan = (("apply_ops", ops_holder, BUILTIN_OPS, ops_holder.get("properties", {}).get("op")),
            ("query", query, BUILTIN_QUERIES, query["params"].get("what")))
    for kind, holder, builtin, tag in plan:
        have = holder["variants"]
        missing = [n for n in builtin if n not in have]
        if missing:
            problems.append(f"actions.json lacks the built-in {kind} variant(s) {', '.join(missing)}")
            continue
        merged = {n: have[n] for n in builtin}
        owner = {}
        for category, doc in parts:
            for name, variant in doc.get(kind, {}).items():
                if name in builtin:
                    problems.append(f"spec_parts/{category}.json: {kind} {name!r} already exists outside the fragments "
                                    "(plugin/lib/handlers_ops.js defines it)")
                elif name in owner:
                    problems.append(f"spec_parts/{category}.json: {kind} {name!r} is also in "
                                    f"spec_parts/{owner[name]}.json")
                else:
                    owner[name] = category
                    merged[name] = copy.deepcopy(variant)
        for name in have:
            if name not in merged:
                notes.append(f"dropped {kind} variant {name} (no fragment defines it)")
        for name in merged:
            if name not in have:
                notes.append(f"added {kind} variant {name} (spec_parts/{owner[name]}.json)")
            elif have[name] != merged[name]:
                notes.append(f"updated {kind} variant {name} (spec_parts/{owner[name]}.json)")
        holder["variants"] = merged
        if isinstance(tag, dict) and "enum" in tag:
            tag["enum"] = list(merged)
    if problems:
        raise MergeError(problems)
    return out, notes


def dump(spec: dict, ensure_ascii: bool = True) -> str:
    """actions.json's text: one-space indent, LF, a final newline."""
    return json.dumps(spec, indent=1, ensure_ascii=ensure_ascii) + "\n"


def _panel_spec():
    """scripts/panel_spec.py, loaded by path (as scripts/sync_version.py does: scripts/ is not a package)."""
    module_spec = importlib.util.spec_from_file_location("_panel_spec_for_merge", HERE / "panel_spec.py")
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def run(spec_path=SPEC, parts_dir=PARTS, spec_js=SPEC_JS, version=None, check=False) -> tuple:
    """Merge the fragments of parts_dir into spec_path and render spec_js. Returns (changed, notes): the files that
    differ from what the fragments give (written unless `check`), and what changed in words. Raises MergeError."""
    spec_path, spec_js = Path(spec_path), Path(spec_js)
    text = spec_path.read_bytes().decode("utf-8")
    spec = json.loads(text)
    ascii_only = next((flag for flag in (True, False) if dump(spec, flag) == text), None)
    if ascii_only is None:
        raise MergeError(f"{spec_path.name} is not written the way json.dumps(indent=1) writes it (LF, a final "
                         "newline); the merge would reformat the whole file, so it does nothing")
    merged, notes = merge(spec, read_parts(parts_dir))
    if version is None:
        version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    outputs = ((spec_path, dump(merged, ascii_only)), (spec_js, _panel_spec().render(merged, version)))
    changed = []
    for path, new in outputs:
        old = path.read_bytes().decode("utf-8") if path.is_file() else None
        if old == new:
            continue
        changed.append(path)
        if not check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(new.encode("utf-8"))
    return changed, notes


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Merge ppro_bridge/spec_parts/*.json into ppro_bridge/actions.json "
                                                 "and regenerate plugin/lib/spec.js.")
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 when a file is out of step")
    args = parser.parse_args(argv)
    try:
        changed, notes = run(check=args.check)
    except MergeError as e:
        for p in e.problems:
            print(f"merge_spec: {p}", file=sys.stderr)
        return 2
    for note in notes:
        print(f"merge_spec: {note}")
    for path in changed:
        rel = path.relative_to(REPO).as_posix()
        print(f"merge_spec: {rel} is out of step: run python scripts/merge_spec.py" if args.check
              else f"merge_spec: wrote {rel}")
    if not changed:
        print("merge_spec: nothing to do (actions.json and spec.js are in step with the fragments)")
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    sys.exit(main())
