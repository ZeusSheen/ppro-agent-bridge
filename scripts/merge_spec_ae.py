"""Merge the After Effects spec fragments into ppro_bridge/actions_ae.json (0.9), then re-render plugin_ae/lib/spec.js.

    python scripts/merge_spec_ae.py            merge; write the files that changed
    python scripts/merge_spec_ae.py --check    write nothing; exit 1 when a file is out of step

A fragment is ppro_bridge/spec_parts_ae/<category>.json: {"apply_ops": {op: variant}, "query": {what: variant}}, the
variant format of actions_ae.json. ae.apply_ops' ops variants and ae.query's variants are exactly the fragments', in
file-name order (the order plugin_ae/main.js lists its category modules in); everything else in actions_ae.json is
kept as it is. A name two fragments define is refused, writing nothing.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SPEC = REPO / "ppro_bridge" / "actions_ae.json"
PARTS = REPO / "ppro_bridge" / "spec_parts_ae"
sys.path.insert(0, str(HERE))
import sync_ae_shared  # noqa: E402


REFS = {"layerId": "layerRef", "compId": "compRef", "itemId": "itemRef", "parentId": "parentRef", "matteId": "matteRef",
        "toCompId": "toCompRef", "folderId": "folderRef", "parentFolderId": "parentFolderRef"}
LIST_REFS = {"layerIds": "layerRefs"}  # handlers_ae.js adds the handles' ids to the list of ids


def add_refs(variant: dict) -> None:
    """In-request handles (0.9): beside each id param, its ...Ref (the "as" of an earlier op in the request); an id the
    op requires may be given as its ref instead (requireOneOf), and every group naming the id accepts the ref."""
    props = variant.get("properties") or {}
    groups = [list(g) for g in variant.get("requireOneOf") or []]
    for field, ref in {**REFS, **LIST_REFS}.items():
        if field not in props:
            continue
        props[ref] = {"type": "string", "minLength": 1, "doc": f"In place of {field}: the handle (\"as\") of an earlier op in this request"}
        if field in LIST_REFS:
            props[ref] = {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1},
                          "doc": f"In place of {field}, or beside it: the handles (\"as\") of earlier ops in this request"}
        for g in groups:
            if field in g and ref not in g:
                g.append(ref)
        if props[field].get("required"):
            props[field] = {k: v for k, v in props[field].items() if k != "required"}
            groups.append([field, ref])
    if groups:
        variant["requireOneOf"] = groups


def merged() -> str:
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    ops, queries, problems = {}, {}, []
    for f in sorted(PARTS.glob("*.json")):
        part = json.loads(f.read_text(encoding="utf-8"))
        for kind, into in (("apply_ops", ops), ("query", queries)):
            for name, variant in (part.get(kind) or {}).items():
                if name in into:
                    problems.append(f"{f.name}: {kind} {name} is defined twice")
                into[name] = variant
    if problems:
        raise SystemExit("merge_spec_ae: " + "; ".join(problems))
    acts = {a["name"]: a for a in spec["actions"]}
    for variant in ops.values():
        add_refs(variant)
    items = acts["ae.apply_ops"]["params"]["ops"]["items"]
    items.setdefault("properties", {})["as"] = {
        "type": "string", "minLength": 1,
        "doc": "a handle for the comp, layer or item this op makes (comp.create, comp.duplicate, layer.add_*, layer.duplicate, "
               "layer.split (the second half), layer.precompose (the new comp), item.create_folder, item.import_file, "
               "item.import_placeholder); a later op of the request names it with a ...Ref param (layerRef, compRef, itemRef, parentRef, matteRef, toCompRef, folderRef, parentFolderRef; layerRefs, a list, for layer.precompose)"}
    items["variants"] = ops
    acts["ae.query"]["variants"] = queries
    acts["ae.query"]["params"]["what"]["enum"] = list(queries)
    return json.dumps(spec, indent=1, ensure_ascii=False) + "\n"


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    text = merged()
    current = SPEC.read_text(encoding="utf-8")
    if "--check" in argv:
        bad = current != text
        if bad:
            print("ppro_bridge/actions_ae.json is out of step with spec_parts_ae: run python scripts/merge_spec_ae.py")
        return 1 if bad or sync_ae_shared.main(["--check"]) else 0
    if current != text:
        SPEC.write_text(text, encoding="utf-8", newline="\n")
        print("merge_spec_ae: wrote ppro_bridge/actions_ae.json")
    return sync_ae_shared.main([])


if __name__ == "__main__":
    sys.exit(main())
