# Audio

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Clip volume (`set_volume`)

`set_volume --track A1 --at s --db -6` sets the clip's Volume › Level as Premiere
shows it (0 dB = as recorded, max +15) on that clip, or on the clips entirely inside
`--from/--to` (half a frame of slack; one undo step each), and reads it back. A clip
that only touches the range — the neighbour ending where it starts, or starting where
it ends — is left alone and listed in `skipped`; `--mode overlap` takes those too
(the 0.5 behaviour). `set_scale --from/--to` works the same way. UXP stores Level linearly:
`dB = 20·log10(level) + 15` (0 dB = 0.17782794). A keyframed Level is refused
(`KEYFRAMED`) before anything changes; edit keyframes with `set_params --track A1`
(component "Internal Volume Mono", or "Internal Volume Stereo" for stereo clips — both seen on 27.1; param
names follow Premiere's UI language, so address Level by index 1). Track volume,
pan and loudness normalisation are not reachable from UXP: measure with
`review_cuts --render` and adjust clip volume. Clip audio effects are: see below.

## Audio effects (`list_effects`, `add_audio_effect`)

`list_effects --kind audio` lists Premiere's audio effects by display name, in its UI
language (55 on a Chinese 27.1: "降噪", "自适应降噪", "参数均衡器" …; UXP gives no match
names for them). `add_audio_effect --track A1 --at <s> --name "降噪"` appends one to the
clip under `--at` in one undo step and reads the chain back (`verified`; `component` lists
every param's index, name and value). The match name shows once the effect is on the clip
(降噪's is a GUID); `--name` takes a match name too, looked up by creating each listed
effect (which commits nothing). Premiere turns animation on for audio-effect params with
no keyframes (all six of 降噪's report `keyframed` and an empty key list right after
adding): `set_params --track A1` by index still sets a static value there — it switches
that param's animation off in the same undo step (live 27.1) — or adds keyframes. Only a
param with real keyframes is refused (`KEYFRAMED`). Video effects are added by
`set_params` itself (match names from `list_effects --kind video`).

A mic recorded on one channel (a wireless lav on the right channel of a camera, the left silent): `add_audio_effect
--track A1 --from 0 --to <end> --name "Fill Left with Right"` (the name in Premiere's UI language: 用右侧填充左侧) on
the dialogue clips. The shadow mix does not apply effects, so `review_cuts --render` is the one to listen with.

## Premiere's own panels (`select_items`)

Some features exist only in Premiere's panels. Enhance Audio (增强音频, Firefly audio
models) is one: it is not among the effects UXP can add — on 27.1 the factory refuses its
display name, its English name and its match name — and its toggle in the Properties
panel adds the component and starts the processing. Properties acts on every selected
clip, so select the clips and ask the user to flip it once.
`select_items --track A1 --from 120 --to 180` selects the A1 clips entirely inside that
range (`--mode overlap`: also those crossing its edges; `--at s`: the clip under that
time on each `--track`), replacing the selection, and reads it back (`verified`;
`selected` lists the clips, `before` / `after` count the selection). Only those clips: an
A1 clip's linked video is not added, so name both tracks for both. `--clear` empties the
selection. Nothing in the project changes and it is not an undo step. Once Enhance Audio
is on, its component (match name `e8685c92-4799-4799-42b1-dbc3df3e3b2d`: dialogue,
reverb, ambience, music and SFX levels) shows in `inspect_items --track A1`, and
`set_params --track A1` writes its params by index.
