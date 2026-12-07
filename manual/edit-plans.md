# Edit plans

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Edit plans: B-roll and graphics in one pass (`apply_plan`)

When the edit is decided up front (B-roll over A-roll, graphics on an upper
track), write it as a plan and execute it instead of placing clips one by one:

```json
{
  "sequence": "Main", "media_root": "./media/",
  "commands": [
    {"command": "insert_clip", "id": "b01", "track": "V3", "timeline_at": 2.0,
     "src": "stock/b01.mp4", "src_in": 9.0, "src_out": 14.0, "scale": "fill"},
    {"command": "insert_clip", "id": "g01", "track": "V4", "timeline_at": 9.2,
     "src": "graphics/g01.mov", "src_in": 0, "src_out": 5.0},
    {"command": "insert_clip", "id": "g02", "track": "V4", "timeline_at": 16.0, "src": null},
    {"command": "note", "id": "flag1", "timeline_at": 9.0, "note": "Check this claim"}
  ]
}
```

- `src` is relative to `media_root` (itself relative to the plan file). A plan reaches
  only its own folder: a `media_root` outside the plan file's folder is `BAD_PARAMS`, and a
  `src` that leaves `media_root` (`..`, an absolute path elsewhere) is an `error` step —
  pass `--media-root <folder>` when the media really lie elsewhere. `src: null`
  means "built by hand" and is skipped; `note` commands are reported. With
  `--notes-as-markers` both become sequence markers the editor sees.
- Optional per command: `atrack` (e.g. "A4"; default: a free audio track, highest
  first — A1 dialogue is never the default), `scale` ("fit", "fill" or a percent), `video_only`
  (`true`: the picture only; once both legs are verified that clip's audio leg is taken off, step `audioLeg`).
- Always `--dry-run` first. It resolves media, matches/plans imports (into a bin
  named after the plan's `sequence`, or `--bin`), snaps both edges of every clip
  to the sequence frame grid, and reports `conflict` wherever the target track is
  already occupied. Nothing is written in a dry run.
- A real run refuses a plan whose `sequence` is not the active sequence
  (`--any-sequence` overrides) and stops — marking the rest `aborted` — if the active
  project or sequence changes mid-run, or a step's outcome is unknown.
- It imports, places each clip (undo label `plan <sequence>: <id>`), applies scale,
  then re-reads the timeline and marks each step `placed` only if the video AND the
  audio leg are really there, to half a frame. Exit code 1 if anything is
  `conflict`/`error`/`failed`/`unverified`/`aborted`.
- A range covering the whole file (`src_in` 0, `src_out` = its length) is placed as
  the whole clip (`placedWhole`), because an out point at the very end loses a frame;
  if the whole clip could run into the next clip, the range is placed instead and
  the step says `endClampRisk`.
- A file whose picture ends well before its audio (news downloads): a range past the
  last frame stops there (`pictureEnds`, with a warning) and is placed as a range.
  A file in a codec Premiere cannot import (VP9, AV1, Opus) is an `error` step with a
  `transcode` command, before anything is imported. An audio-only one (FLAC, as music)
  is converted to a WAV beside it instead, right before the import (step `convert`:
  `from`, `to`, `reuse`; a dry run writes nothing), and the WAV is imported and placed;
  media without a picture is verified by its audio leg alone.
- Re-running a plan on a timeline that already has it reports every step as a
  conflict — use `remove_items` on the range (or `--overwrite`) deliberately.
