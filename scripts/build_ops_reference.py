#!/usr/bin/env python3
"""manual/ops-reference.md: every apply_ops op and query read added by the category fragments (ppro_bridge/spec_parts/,
0.8), generated from ppro_bridge/actions.json: its params, whether it is an undo step, its cautions and live evidence.
The built-in ops and reads (markers, clip name / disabled, param.set, ...) stay in manual/generic-ops.md.

  python scripts/build_ops_reference.py           write it
  python scripts/build_ops_reference.py --check   exit 1 when it is out of date (tests/test_ops_reference.py)
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = REPO / "ppro_bridge" / "actions.json"
PARTS = REPO / "ppro_bridge" / "spec_parts"
OUT = REPO / "manual" / "ops-reference.md"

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


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    text = render()
    if "--check" in argv:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else None
        if current != text:
            print("manual/ops-reference.md is out of date: run python scripts/build_ops_reference.py")
            return 1
        print("in sync: manual/ops-reference.md")
        return 0
    OUT.write_bytes(text.encode("utf-8"))
    print(f"wrote manual/ops-reference.md ({text.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
