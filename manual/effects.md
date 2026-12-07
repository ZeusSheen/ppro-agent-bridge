# Effect params, transitions and presets

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Effect params and transitions (`set_params`, `add_transition`)

`inspect_items` shows each clip's effect chain: components by `matchName` and
`occurrence` (the n-th instance of that match name, in chain order), params by
`index` with their values, and keyframes in media time (`timeBase: "media"`).
`set_params --track V3 --at <s> --json fx.json` writes to the one clip under `--at`;
the file is a list of components (or `{"components": [...]}`):

```json
[{"matchName": "AE.ADBE Opacity", "params": [
   {"index": 0, "timeBase": "clip", "keyframes": [{"t": 0.0, "value": 0}, {"t": 0.5, "value": 100}]}]},
 {"matchName": "AE.ADBE Gaussian Blur 2", "occurrence": 1, "params": [{"index": 0, "value": 12}]}]
```

- `timeBase` is required whenever `keyframes` is given: `media` = source-media
  seconds (what `inspect_items` reports), `clip` = seconds from the clip's first
  frame on the timeline, `sequence` = timeline seconds. Keyframes win over `value`.
- A component that is not on the clip yet is added (occurrence 2 on a clip
  without the effect creates two instances) and listed in `createdEffects`;
  `createdComponents` gives each new instance's chain `index` (read back; planned in
  a dry run). New effects are appended in request order. On a graphic or text clip
  (chain Opacity, Motion, `AE.ADBE Graphic Group`, effects, then its layer components
  such as `AE.ADBE Text`) they go right before the first layer: an effect after the
  layers does nothing (27.1, Basic Title: a blur at index 3 blurred the text, the same
  blur after Text left the frame unchanged). Premiere adds a graphic's layers about a
  second after it is placed (0.9 s measured), so on a graphic without layers
  `set_params` waits up to 2 s (`layerWait`: seconds, layers found); still none → the
  effects are appended with a `warning` (check `inspect_items`). Another instance of an
  effect that already sits after the layers is refused (`UNSUPPORTED`): remove that one
  first. So is any new effect on a graphic when Premiere's effect list
  (`VideoFilterFactory.getMatchNames`) cannot be read: layers could not be told from
  effects. `replace_clip` on a graphic re-creates its effects in the old order and leaves
  the graphic's own components (Graphic Group, layers) to the new clip
  (`graphicComponents`).
- The whole request is validated before the first change (`--dry-run` stops there): keyframes outside the
  clip (half a frame of tolerance) → `KEYFRAME_OUT_OF_RANGE`; a param that has
  keyframes refuses a static value or new keyframes (`KEYFRAMED`; animation switched on
  with no keys is fine, a static value switches it off); `clip`/`sequence`
  times on a speed-changed clip → `UNSUPPORTED` (give `media` times).
- The reply lists the params `set` and each keyframe's `mediaSeconds`; check the
  result with `inspect_items` (one undo step per call).
- `"interpolation"` on a param sets the keyframes' temporal interpolation: with
  `keyframes`, on the new ones (one more undo step, `[interpolation]`); alone, on every
  keyframe the param already has (that is how to ease a keyframed param — no
  `KEYFRAMED` refusal). Names come from UXP (`linear`, `hold`, `bezier`, `time`, …),
  or Premiere's number 0–8. UXP names no Auto Bezier or ease; measured on 27.1 with two
  keys from linear: `bezier` (5) keeps the straight line, the unnamed **3** eases both
  ends (Scale at 15 / 50 / 85 % of its change at a quarter / half / three quarters — the
  smooth zoom an editor asks for as "Auto Bezier"), 1 eases only into the last key, 2
  only out of the first. Position's two-key moves keep constant speed under 1, 2, 3 and
  5 (`hold` does hold it). The reply's `interpolation` lists, per param, the mode,
  `keyframeCount` and `samples` (the value at 0, 25, 50, 75, 100 % between the first and
  last key). The mode itself is not read back: the panel reads keyframes only through
  their time list.

`add_transition --track V3 --at <s inside the clip> --match-name "<name>" --duration 0.5
--edge start|end` adds a video transition at that edge, single-sided unless
`--double-sided` (centred on the cut). Names come from `list_transition_names`; the
duration is snapped to whole frames, so Premiere's tick rounding cannot drop one.
An edit point holds one transition, and Premiere keeps the one already there: where
the cut has one — the neighbour's included (the clip before it fading out) — the
command refuses with `TRANSITION_EXISTS` and writes nothing (`data.existing`); take
it off first with `remove_transition` (the `hint` gives the command), when replacing
it is what the user wants. The result is read back from OTIO (`verified`, `transition`
with seconds `before`/`after` the cut); nothing there afterwards is `VERIFY_FAILED`
(outcome `committed`).

### Taking things off a clip (`remove_transition`, `remove_effect`, `remove_keyframes`)

Each removes one thing, in one undo step, and refuses with `NOT_FOUND` (nothing
changed) when it is not there. `--dry-run` first: it says what would go, and
`wouldRefuse` where a real run would refuse.
- `remove_transition --track V3 --at <s inside the clip> --edge start|end` finds the
  transition in an OTIO export and reports it (`transition`: name, seconds
  `before`/`after` the cut, `owner`). An edit point holds one transition, whichever
  clip it lies on: at a clip's start that can be the previous clip's fade-out
  (`owner: "previous"`; `"next"` mirrored, `"shared"` across the cut, `"clip"` its
  own). Look at `owner` in the dry run before removing a neighbour's fade. Premiere
  takes a transition off only through one of the two clips at its cut, and 27.1 files
  it under one of them (live, builds 41 and 49): a fade lying entirely after the cut
  under the START of the clip that starts there, any other — across the cut, or
  entirely before it — under the END of the clip that ends there; the other clip's
  call leaves it where it is. The command asks that edge first (`asks` in the dry
  run, in order; `via` says whose call took it: `"clip"`, or `"neighbour"` for the
  clip on the other side of the cut), reads a fresh export after EVERY call, and asks
  the other edge only when the first changed nothing (`calls`; `undoSteps`: one per
  call made). A call can take more than the one asked for: on 27.1 a clip's END call
  also takes the transition at that clip's START (live 17 Nov 2026 on build 49 and
  7 Dec 2026 on build 68, every time). Each other transition a call took is put back
  at once with `add_transition` — same match name, length and side, one more undo
  step each (`restored`, and a `note`: settings changed in Effect Controls are not
  kept) — and the track is read again: the transition gone and every other one back
  as it was is `verified`. One that cannot be put back exactly (`restored[].status`
  `missing` or `changed`), or the transition still there after both edges, is
  `VERIFY_FAILED` (committed): `data.calls` names each call and what it took
  (`alsoGone`), `hint` gives the `add_transition` command for each one missing, and
  Edit > Undo in Premiere goes back step by step. B3 (0.7.2 and earlier): on V1
  A|B|C with a transition across every cut, taking off the one at C's start also took
  B's start transition, 4 times of 4. 0.7.3 on build 68 (7 Dec 2026, PAB_TEST): the
  one at P2's start of P0|P1|P2|P3|P4 went alone (the one at P1's start was taken and
  put back), and the remove-and-add loop over all four cuts ended as asked — never
  chain remove and add in a loop with a bridge older than 0.7.3. The panel cannot count a
  transition added over UXP, so `removed` can be null: OTIO is the proof (`verified`).
  Audio transitions are not reachable over UXP.
- `remove_effect --track V3 --at <s> --match-name "AE.ADBE Gaussian Blur 2"
  [--occurrence 2]` takes the n-th instance in chain order (`inspect_items` lists
  `occurrence`). Built-in components (Motion, Opacity, Time Remapping, an audio
  clip's "Internal Volume …") are refused with `UNSUPPORTED` — set their params
  instead. The reply has the chain before and after (`verified`).
- `remove_keyframes --track A1 --at <s> --match-name "Internal Volume Mono" --param 1
  --from 9.983 --to 10.0 --time-base media` removes the keys in that range (both ends
  included, 1 µs of slack; the range may reach past the clip, where a trim left
  keyframes). `--all` removes every key and switches animation off; so does a range
  that covers them all (`animationOff`). Which value Premiere keeps then is unmeasured
  (`valueAfter` reports it); `--keep-value` sets the value the param had at the middle
  of the clip — its body value, past any fade — in the same step. Audio params are
  animated by default: "no keyframes" there means no keys, not the stopwatch.

## Effect presets (`list_effect_presets`, `apply_preset`)

Premiere's effect presets (`.prfpset`: Factory Presets — PiP moves, blurs, bevels —,
Lumetri looks, and the user's own) are replayed through `set_params`; the panel adds
nothing. `list_effect_presets --search 画中画` lists them (name, bin path, `fileIndex`
into `files`, effects in Effect Controls order, `animated`, `anchor`, `replay` with
`reasons`; search: there are some 450, 325 of them Lumetri looks):
Premiere's own next to the running Premiere in its UI language
(`LocalizedPresets/<uiLocale>`; `--locale en_US` or `PPRO_EFFECT_PRESET_DIR` for
others), the user's from `Documents/Adobe/Premiere Pro [(Beta)]/<newest version>/Profile-*`.
`apply_preset --track V2 --at 12 --preset "画中画 25% LL 至 LR" --dry-run` shows the
exact `set_params` request per clip; then without `--dry-run`. A name in several bins
is `AMBIGUOUS` — name it as `"<bin path>/<name>"` or pass `--file`.
- Motion and Opacity params go to the clip's own components; every other effect is
  added as a new instance (as Premiere does), so applying twice stacks two. A Motion
  param already keyframed on the clip is refused (`KEYFRAMED`, with the
  `remove_keyframes` command in `hint`), as is an animated preset on a speed-changed clip.
- Keyframes are written in `clip` time by the preset's `anchor`: `scale` (Type 0)
  stretches them to each clip's length, `in` keeps their offsets from the clip's start,
  `out` from its end. Keys falling outside a short clip become a key on the clip's edge
  holding the curve's value there (`adjusted[].keysOutsideClip`). Linear and hold keys
  stay linear and hold; bezier keys get Premiere's eased mode 3 — the preset's own ease
  handles and a position's path handles cannot be set over UXP (the reply says so).
- Skipped, and listed in `skipped` / `effects[].skippedParams` (`replay: "partial"`;
  nothing applicable is `UNSUPPORTED`, nothing changed): audio presets (audio effects
  go by display name: `add_audio_effect`), effects with masks (UXP cannot create one),
  effects this Premiere does not offer (`list_effects --kind video`; the old Transform
  `AE.ADBE Geometry` is written as `AE.ADBE Geometry2`), arbitrary-data params (LUTs,
  curves: every Lumetri look), colours (unverified over UXP: `value` gives the hex to
  set by hand), and effects whose params no longer line up with this Premiere's. Params
  are matched by index; names (in the language that saved the preset) are compared as a
  check: a name found at another index means the params moved (27.1's Lumetri has 130
  where its presets have 98: refused), a name found nowhere is a renamed param (Factory
  Presets say 定位点 where 27.1 says 锚点: accepted, in `notes`). 27.1 names an added
  effect's params only once it is on a clip, so a dry run cannot check them
  (`effects[].paramsChecked: false`): a real run adds them to the first clip, checks them
  there and takes a misfit off again (`checkedOnClip`: added, removed, undo steps); when
  nothing is left it is `UNSUPPORTED` with outcome `committed` (the clip is as it was).
- On 27.1 (2 Nov, live) Fast Blur, Bevel Edges, Solarize and Convolution Kernel are not
  offered, so the Factory presets that replay are the 38 PiP Motion presets; Lumetri
  looks are refused; Transform (`AE.ADBE Geometry2`) matches old Transform presets.
- Each clip is one `set_params` call: one undo step, one more when it adds effects
  (`[add effects]`), one more for keyframe interpolation (`[interpolation]`); `undoSteps`
  counts them. Every request is dry-run before the first write; afterwards the clips are
  read back (`verified`, else `VERIFY_FAILED`, committed). A failure on a later clip is
  `partial` with `data.completed`.
