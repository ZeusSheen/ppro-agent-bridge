# Cutting without a razor

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Cutting without a razor (`split_clip`, `cut_range`, `extend_cut`)

Premiere 27.1 has no razor over UXP, and re-placing source ranges loses what the
editor did to a clip (volume, scaling, effects). These commands build every piece
from the clip itself, so attributes survive:
- `split_clip --track V1 --at s` clones the clip into free timeline 10 s after the
  sequence end, trims the original's tail and the copy's head to the cut, clones
  the copy to the cut and removes the parked copy: 5 undo steps (`[1/5]`…`[5/5]`).
  It never MOVES a clip there. Video and audio are separate clips here —
  split each track (or use `cut_range`). At a clip edge it does nothing.
- **Native razor (Premiere 27.1 build 72+, passed live on build 72).** Build 72
  added `SequenceEditor#createRazorTrackAction` / `createRazorAllTracksAction`. When `ping`
  reports `capabilities.razor` true, `split_clip` cuts with it instead: ONE undo step
  (`<label>: split V1 … [razor]`), `linked` false (the other tracks must stay as they were:
  the whole-timeline check after it fails the split otherwise). `method` is `"razor"` or
  `"clone_trim"`, `methodReason` says why; `--no-razor` forces clone + trim. `cut_range` and
  `extend_cut` still use clone + trim.
- `razor --track V1 --at s [--linked | --all-tracks] [--dry-run]` is the razor on its own:
  `atSeconds` is snapped to the sequence frame grid; Constants.MediaType VIDEO / AUDIO
  (by the track's kind) and alignment VIDEO are passed. Refused before any change with
  `BAD_PARAMS` when no clip lies across the time on that track or the time is an edit point
  (an edge within half a frame), `UNSUPPORTED` on a build without the method. The reply's
  `tracks` (the track, or every track of that kind with `--all-tracks`) and `others` (other
  tracks with a clip across the time, e.g. its linked audio) list the clips at the cut before
  and after with `split`; `verified` = every target clip now ends exactly at the cut and a
  piece starts there with its source continuing (`VERIFY_FAILED`, committed, otherwise).
  Not yet measured live: whether effects and keyframes stay on both halves, whether linked
  items follow with `linked` false, and whether the pieces render — run
  `tests/live/uxp_live.py --write --media DIR` (cases "razor (one video track)" and "razor all
  video tracks") on build 72 before relying on it.
- **B1 (fixed in 0.6.0):** on Premiere 27.1 a clip moved past another clip on its track
  (createMoveAction, which split_clip used for its last step up to 0.6.0-dev) renders
  silent (−180 dB) or blank (0 opaque pixels), and once the clip it passed over went
  silent too, while `list_items` and `inspect_items` look right. Clones placed across
  clips render fine (measured by render on 3 Nov 2026). Now no command moves a clip
  past another: `trim_clip moveTo` refuses such a path (`PRECONDITION_FAILED`), and
  `shift_items` keeps every clip in order (a left shift earliest first, a right shift
  latest first).
- **B2 (fixed in 0.7):** on 27.1 a `shift_items` step (createMoveAction) moves the clips but
  not their video transitions: the OTIO export shows them gone from the moved clips, and a
  ghost can play at the old time until the sequence is reopened. `shift_items`, `cut_range`,
  `extend_cut` and `split_clip` read every video transition from OTIO before their first
  write and afterwards put each one that went back on its clip's edge (`add_transition`, one
  undo step each; a split hands the clip's end edge to the right piece), then check them all
  with a second export. `transitions` lists each one next to the edit with `status`: `kept`,
  `restored`, `missing` (with `reason`: off-centre, no match name, not there after adding) or
  `split` (a dissolve across a cut the edit opened — no cut is left, so add it again by hand
  on the side you want); `transitionsVerified` is false and a warning is added when one is
  not back; `unexpectedTransitions` lists any found where none was expected. The dry run
  lists them as `moves` / `stays` / `split`. A transition at a moment `cut_range` removed is
  not looked for. Audio transitions are not reachable over UXP. A timeline rippled with 0.6
  or earlier: compare `export_otio`'s transitions with a restore point's.
  Live on 27.1 (6 Nov 2026): at a cut with a clip on both sides Premiere centres an added
  transition even when asked for a single-sided one, and drops the half over a neighbour
  that has no media to cover it (a 15-frame fade-in came back as 8 frames); and a transition
  added over UXP is not among the track's transition items, moved or not (live, build 41), so only
  OTIO shows it. So a one-sided fade next to a neighbour is planned before
  anything is added. Premiere drops the half before the cut unless the incoming clip has media
  before its in point, and the half after it unless the outgoing clip has media after its out
  point. A fade-in on the clip's head is therefore asked for centred at twice its length when
  the clip itself has no media before its in point (that half goes) and the outgoing neighbour
  has at least the fade's length after its out point (the half that stays); a fade-out on its
  tail mirrors that (`note`). Anything else — the clip has a handle on that side, the
  neighbour's is too short, or ffprobe cannot read a media length — gets nothing: `missing`,
  with a `reason` saying how to add it by hand
  (drag it onto the edge, Effect Controls › Alignment "Start at Cut" / "End at Cut", and the
  duration). The dry run's `readd` says which (`single-sided`, `two-sided`, `centred`, `by
  hand`). A transition the bridge added that came out wrong comes off with `remove_transition`.
- **Timelines cut before the fix** — with `split_clip` or `cut_range` of bridge 0.4.0 to
  0.5.1, or 0.6.0-dev before 3 Nov 2026 — can hold such pieces (the right piece of each
  split, and clips it passed on its way back). Find them by render, not by listing:
  `review_cuts --render` (a dialogue piece that went silent reads as a long pause) and
  `export_frames` in the middle of each piece (blank frames). Repair: video — a 1-frame
  nudge and back (`trim_clip moveTo` where the track has room) brought the picture
  back live; audio — a nudge did NOT, so remove the piece and place the same source
  range again (`insert_clip --in/--out`), then restore its volume and effects
  (`set_volume`, `set_params`).
- `--render-check` (split_clip, cut_range, extend_cut; opt-in) proves an edit by
  render. After the verified edit it renders the sequence's audio once (as
  `review_cuts --render`; ~5 s for 4 minutes) and a frame in the middle of every video
  piece it made, trimmed or moved, and reports `renderCheck` per piece. Only those: the
  clips a split's clone was placed across are not checked (they rendered fine in every
  test since the fix; old B1 once silenced one) — `review_cuts --render` listens to the
  whole track (a silent piece reads as a long pause).
  - each audio piece is compared with its own source: `silent`, or `missing` when the
    render has sound but not this clip's waveform (music over a silent piece cannot
    hide it). Lags up to ±50 ms are searched: Premiere's render of AAC media can run
    21 ms (one AAC frame) ahead of ffmpeg's decode, and that varies from render to render.
  - a frame with 0 opaque or bright pixels is `blank`; a piece past the end Premiere
    reports is `notRendered` (the B1 ghost). Where another video track has a clip too
    (`covered`), a drawn frame proves nothing: `uncertain` (a warning) — look at it.
  - Disabled clips are listed as `disabled` and not measured. A clip turned down to
    silence on purpose (volume, a fade over the whole piece) reads as `silent`: check
    its volume (`inspect_items`) before repairing anything.
  - `silent`, `missing`, `blank` or `notRendered` is `RENDER_CHECK_FAILED` (outcome `committed`: the edit stays, the
    `hint` says how to repair). It needs ffmpeg, Pillow for frames and the WAV preset;
    `--render-dir` keeps the files.
- `cut_range --from a --to b` removes `[a, b)` from every track (or the `--track`
  ones) and keeps them in sync: clips crossing both edges are split, clips crossing
  one edge are trimmed, clips inside are removed, then everything after `b` on
  those tracks moves left by `b − a` in ONE undo step (`shift_items`). Premiere's
  own ripple works per track and desyncs tracks with gaps; this does not. Times
  snap to the frame grid. With `--track` the other tracks stay put and `notMoved`
  lists what is now out of sync. Markers do not move (the report says so).
  `--no-ripple` leaves the gap.
- Both `--dry-run` first: they plan the exact steps against a model of the
  timeline and write nothing. A real run reads back every step and the whole
  timeline (`verified`); a failure after the first write is `partial`, with
  `data.completed` and, for a split, `data.parked` (where a parked copy sits).
- Speed-changed clips crossing a cut are refused (`UNSUPPORTED`).
- `extend_cut --at T --out 0.3` / `--in 0.25` is the opposite: breathing room from
  the clips' own source. Everything at/after T moves right by out + in in one
  `shift_items` step, then the clip ending at T gets a longer tail and the clip
  starting there a longer head (3 undo steps for one track pair). `--extend V1
  --extend A1` limits which tracks get longer clips: the others (graphics, captions,
  SFX cut in parallel) keep a short gap there, so nothing from cut material comes
  back; without `--extend`, a clip without enough source is left with a gap and
  listed in `gaps`. Clips crossing T (music under the cut) are untouched. Check the
  source first: extending into the next word is worse than a tight cut.
- Keyframes stay at their media time when a clip gets longer, so the added source
  holds the last (tail) or first (head) keyframe's value. `extend_cut` lists
  keyframed Level and Opacity on the extended clips under `heldKeyframes`, and refuses
  (`KEYFRAMED`, nothing changed) when one would hold the extension silent or at 0
  opacity — a 2-frame fade-out at the old end does exactly that. Take the held
  keyframe off with `remove_keyframes` first (the refusal's `hint` spells out the
  command for each one: just that key, so a fade at the clip's other end stays), then
  run `extend_cut` again — or pass `--allow-silent`. The shadow mix in `review_cuts`
  does not apply keyframes, so it cannot hear this; `--render` can.
- Leave the music out of `--track` when it runs under the cuts: `cut_range` would
  cut it at every edit and the music would jump.
- To tighten a cut, cut the extra pause out with `cut_range` (then `review_cuts`
  again).
- To open room where no clip edge is (before a clip, inside a gap), `extend_cut`
  refuses with `NOT_FOUND`: use `shift_items --from <s> --by <s>` (`--dry-run` lists
  `moves`, `stays` — clips crossing `--from`, such as music, stay put — and
  `notMoved` with `--track`). Moving left is refused when a clip that stays is in the
  way (`PRECONDITION_FAILED`): one that ends after where its own track's first moving
  clip lands. A music bed under everything (nothing moves on its track) never is.

## Pre-rendered captions (`conform_captions`)

A caption movie (one long render of all lines, cut into pieces on an upper track
as the A-roll is cut) shows the wrong line for a few frames when a cut lands just
before a line change. With the SRT the movie was rendered from:
- `conform_captions --track V3 --srt captions.srt` trims a piece that starts more
  than 2 frames into a line and would show less than 0.5 s of it to the next line's
  start (a line with longer to run is simply joined in progress), and a piece whose
  tail shows less than 0.5 s of a new line back to that line's start. A frame shows
  the line current at its start, so trims snap to the first frame of the new line.
  SRT times are the movie's own time (`--offset` adds seconds). `changes` lists each
  trim, `flagged` what a trim cannot fix.
- `cut_range` / `extend_cut --captions V3 --srt captions.srt` run it right after
  the edit.
- Captions burnt into the A-roll picture cannot be conformed — cut in pauses.
