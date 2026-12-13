#!/usr/bin/env python3
"""manual/ops-reference.md: every apply_ops op and query read added by the category fragments (ppro_bridge/spec_parts/,
0.8), generated from ppro_bridge/actions.json: its params, whether it is an undo step, its cautions and live evidence.
The built-in ops and reads (markers, clip name / disabled, param.set, ...) stay in manual/generic-ops.md.
manual/ae-reference.md (0.9): the same for After Effects, from ppro_bridge/actions_ae.json.

  python scripts/build_ops_reference.py           write them
  python scripts/build_ops_reference.py --check   exit 1 when one is out of date (tests/test_ops_reference.py)
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = REPO / "ppro_bridge" / "actions.json"
PARTS = REPO / "ppro_bridge" / "spec_parts"
OUT = REPO / "manual" / "ops-reference.md"
AE_SPEC = REPO / "ppro_bridge" / "actions_ae.json"
AE_PARTS = REPO / "ppro_bridge" / "spec_parts_ae"
AE_OUT = REPO / "manual" / "ae-reference.md"

HEADER = """# Ops and reads reference (generated)

Part of the ppro-bridge manual. Start at `SKILL.md`; `manual/generic-ops.md` explains `apply_ops` / `query` and holds
the built-in ops (markers, clip name / disabled, `param.set`, sequence in / out, track and bin names). This file lists
the ops and reads added in 0.8, one category per section, generated from `ppro_bridge/actions.json` by
`scripts/build_ops_reference.py` (do not edit it by hand). For ideas on combining them: the ppro-atlas skill (`ATLAS.md`).

How to read an entry:
- **undo step**: it runs in the request's one transaction (Edit > Undo takes the whole request back). **direct**: a
  call after the transaction, NOT an undo step (the reply lists it under `notUndoable`).
- **caution**: it removes or redirects the user's own work, or changes Premiere itself. The CLI refuses it unless
  `apply_ops --confirm-caution` (ask the user first; `--dry-run` needs no confirmation); the MCP server asks.
- **off in a release panel**: not proved live yet; a release panel answers `UNSUPPORTED`, a dev build runs it.
- **live**: the case of `tests/live/uxp_live.py` that ran it on Premiere.

Run an op: `python ppro.py apply_ops --json '[{"op": "track.set_locked", "track": "A2", "locked": true}]'`.
Run a read: `python ppro.py query --what clip.speed --params '{"track": "V1", "atSeconds": 3}'`.
"""


AE_HEADER = """# After Effects ops and reads reference (generated)

Part of the ppro-bridge manual. Start at `SKILL.md`; `manual/after-effects.md` explains the `ae` command; this file lists every op of
`ae apply_ops` and every read of `ae query`, one category per section, generated from `ppro_bridge/actions_ae.json` by
`scripts/build_ops_reference.py` (do not edit it by hand).

How to read an entry:
- Every op runs inside the request's one undo group: Edit > Undo takes the whole request back.
- **caution**: the CLI refuses it unless `--confirm-caution` (ask the user first; `--dry-run` needs none); the MCP
  server asks. **removes**: the MCP server runs a dry run first.
- Handles: beside each id param there is a ref param for what an earlier op of the same request made (`layerId` /
  `layerRef`, `compId` / `compRef`, `itemId` / `itemRef`, `parentId` / `parentRef`, `matteId` / `matteRef`, `toCompId` /
  `toCompRef`, `folderId` / `folderRef`, `parentFolderId` / `parentFolderRef`, `layerIds` / `layerRefs`). The entries
  leave the ref params out.
- "the layer": `layerId` (stable; prefer it), or `compId` / `comp` (a name only one item has) with `layer` (1-based
  index) or `layerName` (a name only one layer has). "the comp": `compId` or `comp`.
- **live**: the run of `tests/live/ae_live.py` that proved it.
"""
AE_REFS = {"layerRef", "compRef", "itemRef", "parentRef", "matteRef", "toCompRef", "folderRef", "parentFolderRef", "layerRefs"}


def _type(schema: dict) -> str:
    t = schema.get("type", "any")
    if isinstance(t, list):
        t = " | ".join(t)
    if "enum" in schema:
        t = " | ".join(json.dumps(v) for v in schema["enum"])
    if t == "array" and isinstance(schema.get("items"), dict):
        t = f"array of {_type(schema['items'])}"
    return t


def _params(variant: dict, tag: str) -> list:
    rows = []
    for name, schema in (variant.get("properties") or {}).items():
        if name == tag:
            continue
        bits = [f"`{name}` ({_type(schema)}"]
        if schema.get("required"):
            bits[0] += ", required"
        if "default" in schema:
            bits[0] += f", default {json.dumps(schema['default'])}"
        bits[0] += ")"
        if schema.get("doc"):
            bits.append(schema["doc"])
        rows.append("  - " + ": ".join(bits))
    if variant.get("requireOneOf"):
        rows.append("  - one of: " + "; ".join(", ".join(f"`{p}`" for p in group) if isinstance(group, list)
                                               else f"`{group}`" for group in variant["requireOneOf"]))
    return rows or ["  - no params"]


def _entry(name: str, variant: dict, kind: str) -> list:
    flags = []
    if kind == "op":
        flags.append("direct" if variant.get("direct") else "undo step")
        if variant.get("caution"):
            flags.append(f"caution: {variant['caution']}")
        if variant.get("devOnly"):
            flags.append(f"off in a release panel: {variant['devOnly']}")
    else:
        flags.append("read")
    lines = [f"### `{name}`", "", "*" + "; ".join(flags) + "*", "", variant["doc"], ""]
    lines += _params(variant, "op" if kind == "op" else "what")
    if kind == "op":
        lines.append(f"  - read back: {variant['readBack']}")
        lines.append(f"  - live: {variant['evidence']}")
    lines.append("")
    return lines


def render() -> str:
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    actions = {a["name"]: a for a in spec["actions"]}
    op_variants = actions["apply_ops"]["params"]["ops"]["items"]["variants"]
    read_variants = actions["query"]["variants"]
    out = [HEADER]
    for part in sorted(PARTS.glob("*.json")):
        doc = json.loads(part.read_text(encoding="utf-8"))
        ops, reads = sorted(doc.get("apply_ops", {})), sorted(doc.get("query", {}))
        if not ops and not reads:
            continue
        out.append(f"## {part.stem.capitalize()}\n")
        out.append("Ops: " + (", ".join(f"`{n}`" for n in ops) or "none") + ". Reads: "
                   + (", ".join(f"`{n}`" for n in reads) or "none") + ".\n")
        for n in ops:
            out += _entry(n, op_variants[n], "op")
        for n in reads:
            out += _entry(n, read_variants[n], "read")
    return "\n".join(out).rstrip() + "\n"


def _without_refs(variant: dict) -> dict:
    """An After Effects op without its ref params: an id whose only alternative is its ref is simply required."""
    props = {k: dict(v) for k, v in (variant.get("properties") or {}).items() if k not in AE_REFS}
    groups = []
    for group in variant.get("requireOneOf") or []:
        names = [n for n in group if n not in AE_REFS]
        if len(names) == 1:
            props[names[0]]["required"] = True
        else:
            groups.append(names)
    return dict(variant, properties=props, requireOneOf=groups)


def _ae_params(variant: dict, tag: str) -> list:
    """The params of an After Effects op or read: the five that name a layer (or the two that name a comp) as one line,
    and the settable fields of an object param (props) below it."""
    v = _without_refs(variant)
    props, rows = v["properties"], []
    for names, line in (({"layerId", "compId", "comp", "layer", "layerName"}, "the layer"), ({"compId", "comp"}, "the comp")):
        if names <= set(props):
            props = {k: x for k, x in props.items() if k not in names}
            v["requireOneOf"] = [g for g in v["requireOneOf"] if not set(g) <= names]
            rows.append(f"  - {line}")
            break
    for name, schema in props.items():
        rows += _params({"properties": {name: schema}}, tag) if name != tag else []
        fields = schema.get("properties") if schema.get("type") == "object" else None
        for field, f in (fields or {}).items():
            rows.append(f"    - `{field}` ({_type(f)})" + (f": {f['doc']}" if f.get("doc") else ""))
    if v["requireOneOf"]:
        rows += _params({"requireOneOf": v["requireOneOf"]}, tag)[-1:]
    return rows or ["  - no params"]


def render_ae() -> str:
    actions = {a["name"]: a for a in json.loads(AE_SPEC.read_text(encoding="utf-8"))["actions"]}
    op_variants = actions["ae.apply_ops"]["params"]["ops"]["items"]["variants"]
    read_variants = actions["ae.query"]["variants"]
    out = [AE_HEADER]
    for part in sorted(AE_PARTS.glob("*.json")):
        doc = json.loads(part.read_text(encoding="utf-8"))
        ops, reads = sorted(doc.get("apply_ops", {})), sorted(doc.get("query", {}))
        out.append(f"## {part.stem.capitalize()}\n")
        out.append("Ops: " + (", ".join(f"`{n}`" for n in ops) or "none") + ". Reads: "
                   + (", ".join(f"`{n}`" for n in reads) or "none") + ".\n")
        for n, v, kind in [(n, op_variants[n], "op") for n in ops] + [(n, read_variants[n], "read") for n in reads]:
            flags = [f"caution: {v['caution']}"] if v.get("caution") else []
            flags += ["removes"] if v.get("removes") else []
            out += [f"### `{n}`" + ("" if kind == "op" else " (read)"), ""] + (["*" + "; ".join(flags) + "*", ""] if flags else [])
            out += [v["doc"], ""] + _ae_params(v, "op" if kind == "op" else "what")
            if kind == "op":
                out += [f"  - read back: {v['readBack']}", f"  - {v['evidence']}"]
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    bad = 0
    for out, text in ((OUT, render()), (AE_OUT, render_ae())):
        name = f"manual/{out.name}"
        if "--check" in argv:
            current = out.read_text(encoding="utf-8") if out.exists() else None
            if current != text:
                print(f"{name} is out of date: run python scripts/build_ops_reference.py")
                bad = 1
            else:
                print(f"in sync: {name}")
        else:
            out.write_bytes(text.encode("utf-8"))
            print(f"wrote {name} ({text.count(chr(10))} lines)")
    return bad


if __name__ == "__main__":
    sys.exit(main())
