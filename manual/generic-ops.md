# Generic operations

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Generic operations (`apply_ops`, `query`)

Small edits that need no dedicated command go through one whitelisted layer. `apply_ops --json ops.json` takes a
list of ops (or `{"ops": [...]}`; inline JSON works too) and runs them in ONE transaction with ONE undo step:

```json
[{"op": "marker.add", "atSeconds": 9.0, "name": "Check this claim", "comments": "Source?"},
 {"op": "marker.set_color", "name": "Fact check", "atSeconds": 31.6, "colorIndex": 1},
 {"op": "clip.set_disabled", "track": "V3", "atSeconds": 12.0, "disabled": true},
 {"op": "param.set", "track": "V1", "atSeconds": 5.0, "matchName": "AE.ADBE Opacity", "index": 0, "value": 80}]
```

- Ops (each with its own param spec in actions.json, checked before anything runs; an unknown op is `BAD_PARAMS`):
  `marker.add`, `marker.remove`, `marker.set_name` (`newName`), `marker.set_comment`, `marker.set_color`
  (`colorIndex` 0–7), `marker.set_duration`, `marker.set_type`, `marker.move` (`toSeconds`); `clip.set_name`,
  `clip.set_disabled` (video and audio); `param.set` (a static number, boolean or point on a component the clip already
  has, by `matchName` / `occurrence` / `index` as `inspect_items` lists them; keyframed → `KEYFRAMED`);
  `sequence.set_in_out`, `sequence.set_player_position` (a direct call after the transaction, not an undo step:
  `notUndoable`); `track.rename` (video); `bin.create` (`parent` bin path), `bin.rename`. Each is a call api_smoke
  passed live on 27.1 (its `evidence` in actions.json). Audio clips and audio tracks are refused (`UNSUPPORTED`) until
  tested live.
- Targets: a clip = `track` label + a time inside it, a marker = `guid` or `name` (+ `atSeconds` when names repeat),
  a bin = its path; the sequence is the active one. Ops act on what exists before the request (colour a marker
  `marker.add` makes in a second request). Every target is resolved and every Action built before the
  transaction commits: one missing target, refused value or Action that fails to build commits nothing
  (`not_committed`, the message names `ops[i]`). Two ops writing the same property of one target, or touching a
  marker another op removes, are refused (`BAD_PARAMS`). At most 200 ops.
- `--dry-run` resolves and checks everything and lists each op's `target`, `before` and `after`. A real run reads
  every op back (`results[i].readBack`, `verified`); a mismatch is `VERIFY_FAILED` (committed: the step is in Undo).
- MCP: `apply_ops` is confirm-gated when an op removes something (`marker.remove`) or is a caution op.
- 0.8 added about 70 more ops and 30 reads (tracks, sequences, clip speed, project items, metadata, effects, MOGRT
  text, the project, export and Media Encoder, events): `manual/ops-reference.md` lists each with its params. Caution
  ops (`project.close`, `project.save_as`, `sequence.delete`, `mediacache.purge`, `export.batch_start`,
  `workspace.load`, `app.set_preference`) change the user's work or Premiere outside Edit > Undo: the CLI refuses them
  unless `--confirm-caution`; ask the user first.

`query --what <name>` is the read side: `clips` (`--track` repeatable, `--at` or `--from/--to`), `clip` (one
`--track` and `--at`: the component chain with params and keyframes), `markers`, `bins` (`--bin` path: bins and items
under it), `sequence` (frame size, fps, duration, player position, in / out point — null when unset — and tracks).
