"""The fake panel's category parts: broker/fake_parts/<category>.py, the mirror of plugin/lib/ops_<category>.js.

broker/fake_panel.py has the built-in ops and queries of apply_ops / query; a part adds the ones of its category.
A part is a plain module with

    fp = None      # set by fake_panel.merge_parts to the fake panel module itself, before any request runs
    OPS = {"<noun>.<verb>": (needs, plan, direct), ...}         # fake_panel.OPS' shape
    QUERIES = {"<what>": fn, ...}                               # fake_panel.QUERIES' shape

  - an op is named after the object it acts on and what it does (track.set_locked, item.set_label), letters only
    before the dot: the prefix is not the category (tracks_clips.x is not an op name)

  - needs: "sequence" or "project" (what the request requires, as the panel's op says it)
  - plan(env, op) -> {"target", "keys": [(target, property), ...], "before"?, "after", "apply": fn(),
    "read_back": fn() -> (readBack, verified)}; it changes nothing: apply() makes the change after every op of the
    request has been planned, read_back() reads the result from fp.STATE again. Refusals are fp.Coded(code, message)
  - direct: True for an op Premiere has no Action for (it runs after the transaction and is not an undo step)
  - fn(params) -> the query's reply (with "what"); a read changes nothing in fp.STATE

Reach the fake's project and helpers through `fp` inside functions (fp.STATE, fp.Coded, fp.require_sequence(),
fp.snap(), fp.parse_track_label(), fp.item_at(), fp.describe() ...), never at import time and never by
`import fake_panel`: run as a script that file is __main__, and a second copy of it would have its own STATE.

fake_panel.py lists the parts (PARTS, one import line each) and refuses, when it loads, a name defined twice. The
same names are variants in ppro_bridge/actions.json (ppro_bridge/spec_parts/<category>.json through
scripts/merge_spec.py) and entries of the panel's module; tests/test_category_parts.py holds the three together.
"""
