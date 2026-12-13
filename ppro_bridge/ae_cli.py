"""The CLI's `ae` command (0.9): one command for every After Effects action (ppro_bridge/actions_ae.json), so the
MCP server's `ae` tool comes from it too.

    ppro ae ping
    ppro ae inspect --params '{"comp": "Main"}'
    ppro ae query --what layer --params '{"layerId": 12}'
    ppro ae apply_ops --json ops.json --dry-run          then again without --dry-run
    ppro ae render --params '{"items": [3]}' --confirm-caution
    ppro ae apply_ops --json ops.json --project-prefix PAB_TEST

Params are checked against the action's spec here, and again by the After Effects panel. A caution action
(save_project, render, render_stop, render_pause, purge) and an apply_ops request with a caution op (project.set,
property.set_expression, project-wide clean-ups, ...) run only with --confirm-caution; a dry run of apply_ops needs
none. --project / --project-prefix pin the open After Effects project (the panel refuses any other). apply_ops that
is not a dry run must read back as asked, else VERIFY_FAILED.
"""

import json
from pathlib import Path

from . import paths, spec
from .errors import BridgeError


def action_names() -> list[str]:
    """The `ae` command's actions: every After Effects action but the development-only ones, without "ae."."""
    return [a["name"][3:] for a in spec.load_ae()["actions"] if not a.get("devOnly")]


def _bad(msg: str, **data) -> BridgeError:
    return BridgeError(msg, code="BAD_PARAMS", outcome="not_committed", data=data or None)


def _json_arg(source, what: str):
    """A dict / list as given, or JSON text ("{...}" / "[...]"), or a JSON file; None stays None."""
    if source is None or isinstance(source, (dict, list)):
        return source
    text = str(source).strip()
    if text.startswith(("{", "[")):
        where = "the inline JSON"
    else:
        p = Path(paths.check(text, what=what)).expanduser()
        if not p.is_file():
            raise BridgeError(f"File not found: {p.resolve()}", code="FILE_NOT_FOUND", outcome="not_committed")
        where, text = p.name, p.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise _bad(f"{what}: {where} is not valid JSON ({e})") from e


def _send(rpc, action: str, params: dict, guard: dict | None) -> dict:
    if not guard:
        return rpc(action, params)
    call = getattr(rpc, "call", None)  # the MCP server's connection: the raw reply envelope
    if callable(call):
        from .transport import _data
        return _data(action, call(action, params, guard=guard))
    from . import transport
    if rpc is transport.rpc:
        return transport._request(action, params, guard=guard)
    raise _bad("This connection cannot carry a project guard (--project / --project-prefix).")


def ae(rpc, *, name, params=None, json=None, what=None, dry_run=False, confirm_caution=False, label=None,
       project=None, project_prefix=None) -> dict:
    """Run After Effects action ae.<name> with `params` (a dict, JSON text or a JSON file); apply_ops takes its ops
    from `json` (a list, {"ops": [...]}, JSON text or a file), query its read from `what`."""
    if name not in action_names():
        raise _bad(f"Unknown After Effects action {name!r}; one of: {', '.join(action_names())}")
    action = f"ae.{name}"
    a = spec.action(action)
    p = _json_arg(params, "--params")
    if p is None:
        p = {}
    if not isinstance(p, dict):
        raise _bad("--params: a JSON object of the action's params")
    p = dict(p)
    if name == "apply_ops":
        listed = _json_arg(json, "--json")
        if isinstance(listed, dict) and set(listed) == {"ops"}:
            listed = listed["ops"]
        if listed is None and "ops" in p:
            listed = p["ops"]
        if not isinstance(listed, list) or not listed:
            raise _bad('ae apply_ops needs a non-empty list of ops (--json \'[{"op": "comp.create", ...}]\')')
        p["ops"] = listed
        if dry_run:
            p["dryRun"] = True
        if label:
            p["undoLabel"] = label
    elif json is not None or dry_run or label:
        raise _bad("--json, --dry-run and --label belong to ae apply_ops")
    if what is not None:
        if name != "query":
            raise _bad("--what belongs to ae query")
        p["what"] = what
    caution = []
    if a.get("caution"):
        caution.append({"action": action, "why": a["caution"]})
    if name == "apply_ops" and not p.get("dryRun"):
        variants = a["params"]["ops"]["items"]["variants"]
        caution += [{"index": i, "op": o.get("op"), "why": variants[o["op"]]["caution"]} for i, o in enumerate(p["ops"])
                    if isinstance(o, dict) and o.get("op") in variants and variants[o["op"]].get("caution")]
    if caution and not confirm_caution:
        why = "; ".join((f"ops[{c['index']}] {c['op']}: " if "op" in c else "") + c["why"] for c in caution)
        raise BridgeError(f"{action}: {why}. Nothing was sent. " +
                          ("Run it with --dry-run to check it, then " if name == "apply_ops" else "Run it ") +
                          "with --confirm-caution once the user agreed.", code="CONFIRM_REQUIRED", outcome="not_committed",
                          data={"caution": caution})
    problems = spec.check_params(action, p)
    if problems:
        raise _bad(f"{action}: " + "; ".join(problems), problems=problems)
    guard = {k: v for k, v in (("project", project), ("projectPrefix", project_prefix)) if v}
    data = _send(rpc, action, p, guard or None)
    if name == "apply_ops" and not p.get("dryRun"):
        results = data.get("results") or []
        if data.get("verified") is not True or len(results) != len(p["ops"]) or not all(r.get("verified") is True for r in results):
            raise BridgeError("ae apply_ops committed, but not every op reads back as asked (see data.results).",
                              code="VERIFY_FAILED", outcome="committed", data=data)
    return data


def removes_or_caution(args: dict) -> bool:
    """For the MCP gate: a caution action (save_project, render, ...), or an `ae apply_ops` call whose ops remove
    something or are caution ops (unreadable ops count)."""
    if args.get("name") != "apply_ops":
        return bool((spec.action(f"ae.{args.get('name')}") or {}).get("caution"))
    try:
        listed = _json_arg(args.get("json"), "--json")
    except Exception:  # noqa: BLE001  (the dry run reports what is wrong)
        return True
    if isinstance(listed, dict) and set(listed) == {"ops"}:
        listed = listed["ops"]
    if not isinstance(listed, list):
        return True
    variants = spec.action("ae.apply_ops")["params"]["ops"]["items"]["variants"]
    return any(not isinstance(o, dict) or o.get("op") not in variants or variants[o["op"]].get("removes") or
               variants[o["op"]].get("caution") for o in listed)
