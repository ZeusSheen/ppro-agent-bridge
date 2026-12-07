# Finishing tools and swapping clips

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Finishing tools

- **Scale**: `insert_clip` places media at 1:1 pixels, so a 4K clip in a 1080-wide
  sequence shows as a 2× crop. Check with `export_frames`, then
  `set_scale --track V3 --at <s> --fill` (or `--fit`, or `--value 50`). Keyframed
  Scale is refused rather than overwritten.
- **Frame rate**: `set_fps --item g01.mov --fps 59.94` makes a 60 fps render play
  frame-accurately in a 59.94 sequence.
- **Subclips**: `subclip --item interview.mp4 --in 12.4 --out 31.0 --name "Answer 3"
  --bin "Selects"` makes a project item of one take (`--dry-run` first shows where it
  lands and the snapped points, `sourceSnap`). Both points go onto the item's frames
  (its interpreted rate as Premiere reports it). The subclip lands in the source's bin
  unless `--bin` names another (a missing top-level bin is created; Premiere puts it
  next to its source, so it is then moved: `undoSteps` lists one or two steps). A name
  the target bin already has is refused: two items of one name make later commands
  ambiguous (`--allow-duplicate-name` only when meant). `verified` checks that the new
  item is there, in that bin (`VERIFY_FAILED`, committed, otherwise). Its range cannot be
  read back: 27.1 answers -400000 s ("not set") for a subclip's in/out over UXP, so the
  reply says `rangeVerified: false`. Placed whole with `insert_clip`, a subclip gave its
  length live (a 1-s subclip placed 1.001 s): check the clip with `list_items`.
- **Relinking**: `relink --item g01.mov --to "<renders>/g01_v2.mov" --dry-run` first.
  It refuses (`PRECONDITION_FAILED`, `data.comparison`) unless ffprobe finds the new
  file matches the media the item has now — duration within a frame, frame rate, video
  and audio presence; an offline item is compared with what Premiere reports — or
  `--force` is given. `uses` counts the item's clips in every sequence: they all change
  with it; `sameMedia` lists other items (subclips, duplicates) still on the old file:
  relinking a master does not move its subclips (live) — relink each one.
  It is not an undo step: to go back, relink to `previousPath`. To swap one clip for
  another file (a language version), use `replace_clip` instead.
- **Input LUT** (not yet run on a real Premiere: `api_smoke`'s `input_lut` case measures it): log footage
  that needs its camera's LUT, what Premiere sets under Clip › Modify › Color › Input LUT. `list_project_items`
  shows what each item has (`inputLutId`, a GUID; null = none). `set_input_lut --item "Day 2/A001_C003.MP4"
  --item "Day 2/A001_C004.MP4" --like "A001_C001.MP4" --dry-run` first: it lists each item's LUT now (`before`)
  and whether it would change (`changes`). `--like` copies the LUT of an item that already has it — the safest
  form, because the project knows that LUT. `--lut` takes the id itself, or a display or file name
  (`"1_SGamut3CineSLog3_To_LC-709"`, with or without `.cube`), which is looked up among the LUTs the saved project
  file knows: an unknown name is `NOT_FOUND` with them in `data.known` (a LUT put on a clip a moment ago is there
  after a save). `--none` takes the LUT off. Premiere gave one LUT file the same id in every project on a machine
  (two LUTs across nine projects), so an id read in one project can be passed in another; whether Premiere takes
  a LUT the project has never used is not measured yet. The LUT belongs to the project item: every clip of it, in
  every sequence, changes, so each `--item` must name exactly one item. One undo step for all items; items that
  already have the LUT stay out of it (`changed`); every item is read back (`VERIFY_FAILED`, committed, when one
  disagrees). Sequences are refused (`UNSUPPORTED`). Look at the picture afterwards (`export_frames`).
- **Markers**: put fact-check flags and open questions on the timeline with
  `add_marker` rather than only in chat; colours: green, red, purple, orange,
  yellow, white, blue, cyan. `list_markers` reads them back (guid, colour name);
  `remove_marker --name "…" [--at s]` (or `--guid`) takes one off again — your own
  flags once they are dealt with, or a marker the user asked you to remove.
- **Removal**: `remove_items --dry-run` first; the default mode only removes clips
  entirely inside the range, so neighbours are never trimmed by accident. `--ripple`
  moves later clips (graphics, music) along: its dry run lists `mayShift`, a real
  run needs `--confirm-ripple` and reports `shifted`.

## Swapping clips without losing the editor's work (`replace_clip`)

Language versions, re-rendered graphics, new takes: never delete-and-re-place an
edited clip by hand. First `inspect_items` (and `export_otio` for transitions) to
see what was done to it, then `replace_clip --dry-run`, then for real. It carries
over the source range, Motion/Opacity params and keyframes, added filters
(re-created by match name and occurrence) and the clip's transitions, then re-reads
everything and reports `verified` only if placement is within a frame and every
param, keyframe and transition matches. The new item's audio goes to the highest audio
track that is free over the clip (`audioRoute` in the dry run); when none is free
it refuses until `--atrack` names one. Speed-changed clips are refused. Keyframes
that would land outside the new source range are refused while planning, so the dry
run already says so (`KEYFRAME_OUT_OF_RANGE`); `--drop-outside-keyframes` drops them
instead and lists them in `droppedKeyframes`. If a step fails after the old clip was
removed, the reply has outcome `partial` and `data.completed`: the old clip is gone,
so finish the swap by hand or undo the listed steps. Lessons it encodes:
- **Transitions have an owner and a side.** At the clip's start, one entirely after
  the cut is the clip's own; one entirely before it is the previous clip's
  outgoing-only fade (a name super fading out into the next graphic); one across the
  cut is shared. Mirrored at the end. The dry run lists the clip's own and shared ones
  in `transitions` (`owner`, `before`/`after` seconds) and the neighbours' in
  `neighbourTransitions`. A neighbour's is never re-added on the new clip — but removing
  the old clip deletes it in Premiere, so the swap checks it afterwards and puts it
  back exactly on the neighbour (`status`: `kept`, `restored`, `missing`). A shared
  transition is refused while planning when it is off-centre or the new range lacks
  the handle it covers (frames before the in point / after the out point).
- **Components the new clip cannot get** are refused before anything is written, also
  in the dry run (`UNSUPPORTED`, `data.effects`): Premiere 27's colour-tool container
  `AE.ADBE CompoundComponent` (Color And Contrast, Color Shift, Texture, Unsharp Mask;
  UXP shows none of its settings, so the bridge cannot tell whether it grades
  anything), or anything the panel cannot create (it asks with a `set_params` dry run on
  the old clip; an older panel cannot answer and the report's `notes` say so). Ask the
  user to look at the clip's Effect Controls: if it changes nothing,
  `--skip-effect "AE.ADBE CompoundComponent"` swaps without it (`skippedEffects`);
  otherwise the user swaps that clip in Premiere (Clip > Replace With Clip).
- **Source points land on frames.** Premiere puts an in/out point on the start of the
  frame under it, so `--out 4.554545` (5 µs short of frame 273 at 59.94) would be a
  frame short. An explicit `--in/--out` is snapped to the nearest source frame first
  (`sourceSnap`: the sequence's frames for media at or near its rate, else the file's
  own); the old clip's own range is used as Premiere read it.
- **Interpretation must match.** If the old item was interpreted at 59.94 and the
  new file is 60 fps, run `set_fps --fps 59.94` on the new item first, or clips
  come out a frame short (and adjacent pieces leave a one-frame gap).
- A range covering the whole media is placed as the whole clip (an out point at
  the very end is clamped against the native duration and loses a frame).
- Keyframe times are media time, so they move with the in point when `--in` changes
  (`keyframeShift` in the report).
- Transition durations are snapped to whole frames (+0.1 frame) — otherwise
  Premiere's tick rounding drops one (25 → 24 frames).
- Frame holds (clip menu) and time remapping are not exposed to UXP: pass an
  explicit `--in/--out` over a static stretch of the new media instead. On 27.1 no
  clip's component chain lists Time Remapping (Opacity and Motion only; a .prproj keeps
  it outside the chain, on the clip), and what UXP reports for a clip whose speed is
  keyframed there is unmeasured: look at the clip in Premiere before editing one.
- Check the new asset itself: a translated title can be bilingual (original
  language first), so the old clip's range may show the wrong half.
