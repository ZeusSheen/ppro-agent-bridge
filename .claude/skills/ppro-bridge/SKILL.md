---
name: ppro-bridge
description: Drive Adobe Premiere Pro through the ppro-agent-bridge CLI for transcript-driven, closed-loop video editing. Use when asked to inspect a Premiere project or timeline, transcribe footage (local Whisper or Premiere Speech-to-Text), read or attach transcripts, export frames / contact sheets / OTIO, import media into bins, place clips or sentence-level cuts, execute a JSON edit plan (B-roll, graphics), scale clips to fit/fill, set effect params and keyframes, add or remove transitions, remove effects or keyframes, swap clips while keeping their effects, interpret footage frame rates, add timeline markers, remove clips, or assemble a rough cut / best-take edit from talking-head footage. Also After Effects (Beta) 27.1: `ae` (comps, layers, text, keys, render queue). Requires the broker running and the Video Agent Bridge UXP panel loaded in Premiere.
---

# Video Agent Bridge (v0.9.0)

Control a live Premiere Pro session via CLI. Architecture: `python ppro.py <action>`
→ local broker (localhost:8017) → UXP panel inside Premiere. Every command prints
one JSON object; exit code 0 = success.

Working directory for all commands: the `cli/` folder of this repository.
(`python -m ppro_bridge <action>` from the repository root is the same CLI: the code
lives in the `ppro_bridge/` package, and the scripts in `cli/` are thin wrappers.)

For the full map of what the bridge can do and ideas for what to build: the ppro-atlas skill (`ATLAS.md`).

## Preconditions (check before anything else)

Run `python ppro.py ping`. If it fails: the bridge isn't running — ask the user to
double-click `start_bridge.bat` in the repository root (the broker with
`--load-panel`: it loads the panel into Premiere by itself, also after a Premiere
restart; its window must stay open). UXP Developer Tool runs only while it loads:
for each Premiere that starts, the broker starts UDT minimized, loads the panel,
waits until it answers and closes UDT again (also after a failed load; the window
says "Closed the UXP Developer Tool the bridge started"). The panel keeps running
without UDT. A UDT the user opened is used as it is and never closed. If the list of running
programs cannot be read, no UDT is started until it can be (the window says so). UDT's
service accepts any connection and can load any folder into Premiere, so do not
ask the user to keep it open.
Closing the panel does not stop the bridge: on 27.1 its code keeps running while it
is closed (82 s closed, every ping answered, same `loadedAt`), and reopening it
(Window → UXP Plugins → Video Agent Bridge) shows the same page, no reload. Untested: a
.ccx install after a Premiere restart with the panel closed may not load it until it
is opened. While the panel has no broker it shows a **Start bridge** button, the same as the
double-click: on the first click UXP asks the user to allow it, then the panel opens
`start_bridge.bat` (an installed .ccx: the path in its `launcher.json`;
`start_bridge.pyw` beside it where UXP refuses a .bat) and connects within ~20 s; its
log says what failed. Nothing starts without the click, so ask the user to click it.
`--load-panel` loads nothing over a connected panel that already runs that code, is
busy or is installed (its window says "Did not load the panel"; then it does not
start UDT at all), so the click does not reload the panel; a panel with other code
is replaced as before.
`python -m ppro_bridge.doctor` reports what this machine is missing (users set up
with `setup_bridge.bat`, a setup window). Report the failure instead of retrying
blindly. `transcribe.py` works without Premiere. A broker window that closes with
`Cannot listen on 127.0.0.1:8017` (or `[::1]:8017`) `… It is held by PID n (name)`
means another program holds the port — usually a second broker: ask the user to close
that one. The broker refuses to run beside it, because the panel would reach that
program instead.
`AUTH_FAILED`: the broker refused the pairing token. The CLI pairs by itself
(it proves the token from `%USERPROFILE%\.ppro-agent-bridge\token`, which the broker
creates, without sending it), so this means a CLI older than the broker (0.4 sends
none), a different Windows user, or a `PPRO_BRIDGE_TOKEN` / `PPRO_BRIDGE_TOKEN_FILE`
that differs between the two. `BROKER_UNVERIFIED`: what answers on the port did not
prove it knows the token — a broker older than 0.7 (ask the user to restart
`start_bridge.bat` from this folder) or another program holding the port (report it;
nothing was sent). The panel's status line "Not paired: ..." is the same check from
its side: it runs nothing until the broker proves the token; "Refused: ... pairing
token" means a panel older than 0.7 (Reload it). Never print or copy the token. The broker logs every request to
`%USERPROFILE%\.ppro-agent-bridge\audit\audit-YYYY-MM-DD.jsonl` (action, outcome,
queue/run ms, the sequence and track counts Premiere reported): read it when you
need to know what happened earlier in a session.
One panel at a time: while a panel is connected, the broker refuses a second one
(another Premiere window, Premiere (Beta), a second copy of the panel).
The CLI keeps working through the first one — `get_project` shows which project
that is. The refused panel's status line reads `Refused: A live Video Agent Bridge panel
is already connected — retrying in N s`, and the audit log gets `{"event":
"refused", "reason": "live_panel"}`. If the user meant the refused one, ask them to
quit the other Premiere, or unload that panel in UXP Developer Tool (closing it is not
enough: a closed panel stays connected): the refused one takes over at its next retry
(30 s at most) or at once with its Reconnect button. A Reload in UXP
Developer Tool is not a second panel: the old one disconnects first.

Read the ping reply:
- `"compatible": true` means CLI, broker and panel are the same version, the panel
  speaks protocol 2, and this Premiere build is not denied. Otherwise read
  `warning`: an older panel — or `"stale": true`, the loaded panel's code differs
  from this repository's `plugin/` — needs a Reload in UXP Developer Tool, an older
  broker needs `broker.py` restarted. Commands that need the current panel refuse an
  older one with `PANEL_OUTDATED` rather than editing through it.
- `"stuck"`: a request never finished and the panel refuses everything but ping —
  ask the user to save the project and Reload the panel.
- `"denied"`: this Premiere build is on the panel's denylist (`denied.reason`). The
  panel answers ping only; everything else fails with `HOST_DENIED`. Tell the user
  the reason; do not try to work around it.
- `hostWorkaround` (0.7.2+, `{skipped, error}`): Premiere's own API module (`require("premierepro")`)
  failed to load in this build, and the panel loaded it without the classes in `skipped`.
  Seen on Premiere Pro (Beta) 27.1 builds 46 and 48 (Nov 2026: `CaptionDataClipTrackItem`),
  a Premiere bug that stops every UXP plugin. Commands work as before; only the items of a
  caption track cannot be read. `warning` says so: tell the user once. When the module does
  not load even so, `denied.match` is `"premierepro"` and the panel answers ping only: ask
  the user to work in another Premiere build (the release one) until Adobe fixes it.
- `capabilities`: what this Premiere build offers, each flag `true`, `false` or
  `"unknown"` (not probed yet; some flags need an open sequence). `ping --probe`
  probes again. An action whose capability is `false` fails with `UNSUPPORTED` —
  e.g. `transcribe_clip` needs `capabilities.transcribe` (Premiere 26.5+).
- `build`: `dev: false` is a release panel (a release export or a .ccx package). It
  is the same panel minus the test actions that change Premiere (`api_smoke`, which
  only `tests/live/api_smoke.py` runs, from a dev build: `plugin/lib/build.js` saying
  `dev: true`); every command works.
  `packaged: true`: installed from a .ccx rather than loaded by UXP Developer Tool.
  Panels before 0.6 send no `build`.
- `update` (from the broker, 0.7+): `{latest, url, published, newer, skipped,
  checkedAt}` from its update check, or `null` (check off, not run yet, or an older
  broker). `newer: true` and `skipped: false`: tell the user once that `latest` is out
  (`url` is its release page); never update anything yourself. The broker is the only
  part that goes online: once a day at most, one HTTPS GET of GitHub's releases API for
  this repository, nothing about the machine or the projects sent; it keeps only the
  version, date and release URL (`%USERPROFILE%\.ppro-agent-bridge\update.json`). Off:
  `PPRO_UPDATE_CHECK=0` in the broker's environment, or `{"updateCheck": false}` in
  `%USERPROFILE%\.ppro-agent-bridge\settings.json`; the panel's "Skip this version"
  writes `"skipVersion"` there (a newer release shows again). `python -m
  ppro_bridge.doctor` prints the same as one line.

Then run `python ppro.py get_sequence` once: it gives frame size (vertical
sequences are common), fps, duration and every track's name and clip count.
Never assume 1920×1080 or a frame rate.

## Commands

| Command | Purpose |
|---|---|
| `python ppro.py ping [--probe]` | Liveness check + version/protocol handshake (`compatible`, `actions`, `capabilities`, `denied`, the broker's `update`); `--probe` re-checks capabilities |
| `python ppro.py get_project` | Active project name / path / guid / active sequence |
| `python ppro.py get_sequence` | Frame size, fps, duration, tracks (name, clip count), player position, guid, `fingerprint` (for `--expect-fingerprint` on writes) |
| `python ppro.py set_active_sequence --name "Seq" [--guid g]` | Open another sequence of the project in the Timeline so the next commands work on it (read back; changes no content); `get_project` then confirms it for up to ~2 s (`confirmed`): two quick switches once replied switched while Premiere stayed put, so still another sequence is `VERIFY_FAILED` (committed) |
| `python ppro.py open_project --path "<folder>/x.prproj"` | Open a project, or bring one that is already open to the front, so the next commands work on it (no dialogs; projects already open stay open, nothing is saved or closed); `get_project` then confirms it (`confirmed`). An already open project is only brought forward, not reloaded (27.1 b41, live: a sequence not yet saved was still there after switching away and back); there is no list of open projects over UXP, so name the file. Refused while an export runs (`EXPORT_RUNNING`), and before anything is sent when the file points at a network path, which opening it could offer the user's Windows credentials to (`PRECONDITION_FAILED`, `data.references`: ask the user to open it in Premiere, or to map a drive letter and relink). A file that is not a Premiere project is refused too: with every dialog off Premiere still opens a modal error for one and nothing runs until someone clicks OK (27.1 b41, live). Open only a project the user named |
| `python ppro.py select_items --track A1 (--at s \| --from s --to s) [--mode inside\|overlap] [--clear] [--dry-run] [--expect-seq NAME]` | Select clips in the Timeline (replacing the selection) for what only Premiere's panels do, e.g. Properties › Enhance Audio on every selected clip; read back, no undo step (see "Premiere's own panels" (manual/audio.md)) |
| `python ppro.py list_items [--track V3] [--kind video\|audio]` | Clips on the timeline as JSON: start/end (sequence s), in/out (source s), project item, media path |
| `python ppro.py inspect_items [--track V5] [--from s --to s] [--output f.json]` | What an editor changed: each clip's effect chain (Motion, Opacity, filters, with `occurrence`) with param values, keyframes (media time); transitions are listed but read their names/positions from `export_otio` |
| `python ppro.py set_params --track V5 --at s --json f.json [--dry-run] [--label "text"] [--expect-seq NAME]` | Effect params and keyframes on the clip under `--at` (see "Effect params and transitions" (manual/effects.md)); on an audio track (`A1`) the params of components the clip already has (add an audio effect with `add_audio_effect`) |
| `python ppro.py set_volume --track A1 (--at s \| --from s --to s [--mode inside\|overlap]) --db -6 [--dry-run] [--label "text"] [--expect-seq NAME]` | Clip volume in dB as Premiere shows it (0 = as recorded, max +15), one clip or the clips entirely inside a range (`--mode overlap`: every clip touching it); verified |
| `python ppro.py add_transition --track V5 --at s --match-name NAME --duration s --edge start\|end [--double-sided] [--label "text"] [--expect-seq NAME]` | A video transition on the start or end of the clip under `--at`; refused where that edit point already has one (`TRANSITION_EXISTS`); read back from OTIO |
| `python ppro.py remove_transition --track V5 --at s --edge start\|end [--dry-run] [--label "text"] [--expect-seq NAME]` | Remove the video transition at that edge of the clip under `--at` (one undo step); found in OTIO and checked there after every call; a transition Premiere takes along is put back (`restored`; Effect Controls settings are not kept), else `VERIFY_FAILED`, `owner` says which clip it lay on; none there → `NOT_FOUND` |
| `python ppro.py remove_effect --track V5\|A1 --at s --match-name NAME [--occurrence n] [--dry-run] [--label "text"] [--expect-seq NAME]` | Remove one added effect (filter) from the clip under `--at` (one undo step); Motion, Opacity, Time Remapping and the audio volume are refused (`UNSUPPORTED`); chain read back |
| `python ppro.py remove_keyframes --track V5\|A1 --at s --match-name NAME [--occurrence n] --param INDEX (--all \| --from s --to s --time-base media\|clip\|sequence) [--keep-value] [--dry-run] [--label "text"] [--expect-seq NAME]` | Remove one param's keyframes in a range, or all of them (animation off; `--keep-value` keeps the clip's middle value); one undo step, read back |
| `python ppro.py replace_clip --track V5 --at s --with "item" [--in s --out s] [--atrack A3] [--drop-outside-keyframes] [--skip-effect NAME] [--expect-seq NAME] [--dry-run]` | Premiere's "Replace With Clip", keeping effect params, keyframes, added filters and the clip's own transitions without touching a neighbour's; verifies by reading back |
| `python ppro.py list_transition_names` | Video transition match names (e.g. `AE.Impact_Film_Dissolve`) |
| `python ppro.py list_project_items` | Project panel clips with bin path, media path and `inputLutId` (the id of the item's input LUT; null = none) |
| `python ppro.py list_transcripts [--jobs]` | Every project clip + hasTranscript flag, plus the Speech-to-Text jobs; `--jobs`: only the jobs |
| `python ppro.py export_transcript --output f.json [--item "bin/name"]` | Export a clip's Premiere transcript |
| `python transcribe.py <media file> --output f.json [--language en] [--model large-v3] [--digest]` | LOCAL Whisper transcription → Adobe-format JSON. GPU auto-detected; on CPU use `--model medium` |
| `python ppro.py transcribe_clip --item "name" [--language en-US] [--wait 600] [--output f.json]` | PREMIERE Speech-to-Text (26.5+) on one clip; waits for it and exports the transcript (`--wait 0`: start only) |
| `python transcript_digest.py f.json [--json] [--min-conf 0.8]` | Transcript → sentence list with timecodes |
| `python ppro.py import_transcript --item "name" --file f.json [--replace]` | Attach a transcript JSON to a clip in Premiere and verify it by reading it back (optional; digest works without it) |
| `python ppro.py export_otio --output f.otio` | Timeline structure as OpenTimelineIO (includes each clip's source media path) |
| `python ppro.py probe_api [--output dump.json] [--diff old.json] [--no-instances]` | This Premiere build's UXP API (every class, method and instance member) and a `watch` list of the calls the UXP port needs (`missing`, `unknown`); `--diff` shows what a Premiere update added or removed |
| `python ppro.py export_frame --dir d [--at sec] [--width W --height H]` | One frame of the program output (default: sequence frame size); real path in `resolvedPath`; `--at` at or past the sequence end is refused (Premiere would return the 0 s frame) |
| `python ppro.py export_frames --dir d --at 4,18.5,31.6 [--sheet]` | Several frames at once, optionally a labelled contact sheet (needs Pillow) |
| `python ppro.py import_media --path f [--path f2 ...] [--bin "Name"] [--force]` | Import media into the root or a top-level bin (created if missing); returns `newItems` names. Audio-only files Premiere cannot read (FLAC — a FLAC hung the panel on 27.1 —, Opus, Vorbis) are converted first to a 48 kHz 24-bit WAV beside the original, which is imported instead (`converted`; a WAV of the same length there is reused, another one is left alone and the new one is `<name> (48k).wav`). Files with a picture Premiere cannot read (VP9, AV1, Opus in a video: YouTube downloads) are refused first with an ffmpeg command each (`UNSUPPORTED`), and so is a failed conversion; `--force` sends every file as it is |
| `python ppro.py remove_project_items (--bin "Bin[/Sub]" \| --item "bin/name") [...] [--dry-run] [--label "text"]` | Remove bins (with everything inside) and project items from the project in one undo step; media files stay on disk. Refused while any sequence uses an item (`IN_USE`, `data.inUse` says where) or a sequence would go with them (`UNSUPPORTED`); `--dry-run` lists `items`, `inUse`, `wouldRefuse` |
| `python ppro.py insert_clip --item "name" [--at sec] [--vtrack N] [--atrack N] [--video-only] [--mode overwrite\|insert] [--in sec --out sec] [--expect-seq NAME] [--label "text"]` | Place a clip — with `--in/--out`, only that source range ("cut by sentence"); `--video-only`: the picture without its sound (B-roll): the audio leg lands on the highest free audio track, or `--atrack`, and only that clip is taken off again (`audioRemoved`) |
| `python ppro.py apply_plan plan.json [--dry-run] [--only ids] [--notes-as-markers] [--overwrite] [--any-sequence] [--report r.json]` | Execute a JSON edit plan (see manual/edit-plans.md) |
| `python ppro.py set_scale --track V3 (--at s \| --from s --to s [--mode inside\|overlap]) (--value % \| --fit \| --fill) [--expect-seq NAME] [--dry-run]` | Motion › Scale; fit/fill computed per clip from the media size as Premiere shows it (ffprobe, rotation applied: a Sony or phone clip stored 3840×2160 with a 90° rotation is 2160×3840, `rotation` in the row); a range takes only clips entirely inside it unless `--mode overlap` |
| `python ppro.py set_fps --item "name" [--item …] --fps 59.94 [--dry-run]` | Interpret footage: override frame rate (changes the item in every sequence) |
| `python ppro.py subclip --item "name" --in s --out s --name "New" [--bin "Bin"] [--video-only\|--audio-only] [--allow-duplicate-name] [--dry-run] [--label "text"]` | A subclip (source seconds snapped to the item's frames, hard boundaries) in a bin (default: the source's; a missing top-level bin is created); a name already in that bin is refused (`PRECONDITION_FAILED`); read back (`item`, `readBack`, `verified`) |
| `python ppro.py relink --item "name" --to "<folder>/new.mov" [--force] [--dry-run]` | Point a project item at another media file once ffprobe finds it matches the old media (duration within a frame, fps, video/audio; `--force` skips); every sequence using the item follows (`uses`); read back; not an undo step |
| `python ppro.py set_input_lut --item "bin/name" [--item …] (--lut "<id or name>" \| --like "item" \| --none) [--dry-run] [--label "text"]` | A project item's input LUT (Premiere's Clip › Modify › Color › Input LUT): a LUT id, a LUT name the saved project file knows, or the one another item has; `--none` takes it off; one undo step for all items, each read back (`verified`); the item changes in every sequence |
| `python ppro.py add_marker --at s --name "…" [--comment "…"] [--duration s] [--color red]` | Sequence marker (flags, notes for the editor) |
| `python ppro.py list_markers` | The active sequence's markers in start order: `guid`, name, comments, start / duration (sequence s), type, `colorIndex` and `color` (the name `--color` takes) |
| `python ppro.py remove_marker (--guid g \| --name "…" [--at s]) [--dry-run] [--label "text"] [--expect-seq NAME]` | Remove ONE marker; a name several markers share needs `--at` (its start, half a frame of tolerance) or `--guid`, else `AMBIGUOUS` and nothing changes; one undo step, read back |
| `python ppro.py list_sequences` | Every sequence in the project: name, guid, `active`, `restorePoint` (`clone_sequence`'s record: source, created, `renamed`; null for other sequences) |
| `python ppro.py clone_sequence [--name "Seq" \| --guid g] [--as "New name"] [--keep 5] [--dry-run] [--label "text"]` | Restore point before a risky edit: a clone named `"<name> [restore YYYY-MM-DD HH:MM]"`, tagged, not made active (`clone.guid` in the reply); then deletes the oldest restore points of that sequence beyond `--keep` (the new one counts; never an untagged, renamed or active sequence). `--as`: a plain copy under that name for another version of the cut (not tagged, nothing pruned; a name already taken is `PRECONDITION_FAILED`) |
| `python ppro.py save_project` | Save the project (`Project#save`) and check that the project file's time stamp changed (`VERIFY_FAILED` when it did not) |
| `python ppro.py remove_items --track V3 [--track V4] --from s --to s [--mode inside\|overlap] [--only-name "clip" ...] [--ripple --confirm-ripple] [--expect-seq NAME] [--dry-run]` | Remove clips in a range (default: only clips entirely inside); `--only-name`: refused (`PRECONDITION_FAILED`, `data.others`) unless every clip it would remove has that clip name; `--ripple` closes the gap and reports what moved |
| `python ppro.py razor --track V1 --at s [--linked \| --all-tracks] [--dry-run] [--label "text"] [--expect-seq NAME]` | Premiere's native razor (27.1 build 72+, passed live on build 72): cut the clip across `--at` (snapped to the frame grid) in ONE undo step; `--linked` also cuts its linked items, `--all-tracks` every track of that kind. Read back: `verified` = the clip now ends exactly at the cut and a piece starts there, source continuing; `others` shows what happened on the other tracks. `BAD_PARAMS` with no clip there or on an edit point; `UNSUPPORTED` on a build without it |
| `python ppro.py split_clip --track V1 --at s [--no-razor] [--render-check [--render-dir d]] [--dry-run] [--label "text"] [--expect-seq NAME]` | Split the clip under `--at`, both halves keeping every clip attribute: with the native razor (1 undo step) when `ping` reports `capabilities.razor` true, else (or with `--no-razor`) by clone + trim (5 undo steps, no clip moved); `method` / `methodReason` say which ran (razor path pending a live test on build 72); `--render-check` proves both play in Premiere's render |
| `python ppro.py cut_range --from s --to s [--track V1 ...] [--no-ripple] [--captions V3 --srt f.srt [--srt-offset s]] [--render-check [--render-dir d]] [--dry-run] [--label "text"] [--expect-seq NAME]` | Remove a time range from every track (or the `--track` ones) and close the gap on all of them in sync |
| `python ppro.py extend_cut --at s [--out s] [--in s] [--track V1 ...] [--extend V1 ...] [--captions V3 --srt f.srt] [--allow-silent] [--render-check [--render-dir d]] [--dry-run] [--label "text"] [--expect-seq NAME]` | Open up a cut (breathing room) with more of the clips' own source; everything after it moves right on all tracks in sync |
| `python ppro.py shift_items --from s --by s [--track V1 ...] [--dry-run] [--label "text"] [--expect-seq NAME]` | Move every clip starting at/after `--from` on every track (or the `--track` ones) by whole frames (negative: left) in one undo step, in sync — room before a clip with no edit point to open, or a gap closed |
| `python ppro.py snap_edges [--track V1 ...] [--dry-run] [--label "text"] [--expect-seq NAME]` | Put clip edges that drifted microseconds off the frame grid back on it (lint `OFF_GRID`), so the picture cuts with the sound; verified to the microsecond |
| `python ppro.py conform_captions --track V3 --srt f.srt [--offset s] [--dry-run] [--label "text"] [--expect-seq NAME]` | Trim the pieces of a pre-rendered caption movie so no line flashes in or is cut off at a cut |
| `python ppro.py review_cuts [--track A1] [--render] [--words tr.json] [--pre-roll 0.25] [--post-roll 0.35] [--out-dir d] [--output r.json]` | Listening report: breathing room, clipped words, level jumps and clicks at every cut, plus the timeline lint; exit 1 unless clean |
| `python ppro.py lint_timeline [--sliver 0.5]` | Slivers, cuts too close, gaps, overlaps, V/A cut mismatches, clips past the end, edges off the frame grid; exit 1 on an error-severity issue |
| `python ppro.py export_audio --output f.wav [--track A1] [--render]` | The sequence's audio as a WAV: shadow mix of the source files, or Premiere's own render |
| `python ppro.py list_presets [--format h264]` | Encoder presets (`.epr`) on disk with the format each writes: Premiere's own (next to the running Premiere, or `PPRO_PRESET_DIR`) and the user's (Adobe Media Encoder's Presets folders); no panel needed |
| `python ppro.py export_video --preset NAME\|PATH --output f.mp4 [--format h264] [--overwrite] [--dry-run] [--detach] [--stall-seconds 180]` / `export_video --job ID [--detach]` | Render the active sequence with a preset inside Premiere (a job with no time limit), then check the file with ffprobe (frame size, fps, length against the sequence: a mismatch is a warning and `verified` false); `--detach` returns the job at once, `--job` waits for it later; see "Rendering a deliverable" (manual/rendering.md) |
| `python ppro.py export_aaf --output f.aaf [--embed-audio\|--no-embed-audio] [--audio-format wav\|aiff] [--sample-rate 48000] [--bits-per-sample 16\|24] [--handle-frames n] [--trim-sources] [--mixdown-video] [--video-mixdown-preset p.epr] [--render-audio-effects] [--explode-to-mono] [--interleave-without-effects] [--preserve-parent-folder] [--overwrite] [--dry-run] [--detach] [--stall-seconds 180]` / `export_aaf --job ID [--detach]` | The active sequence as an AAF, as a job with no time limit; the file must be new and not empty. Premiere may hold it with a modal "AAF export log" until the user clicks OK: the reply's `hint` says so; see "Rendering a deliverable" (manual/rendering.md) |
| `python ppro.py export_xml --output f.xml [--overwrite]` | The active sequence as Final Cut Pro 7 XML (no dialog); the file must start with `<?xml` and hold `<xmeml>` |
| `python ppro.py list_effects [--kind audio\|video]` | Effects Premiere can add: video filters (match + display name), audio filters (display name only, in Premiere's UI language) |
| `python ppro.py add_audio_effect --track A1 (--at s \| --from s --to s [--mode inside\|overlap]) --name "降噪" [--dry-run] [--label "text"] [--expect-seq NAME]` | Add an audio effect by its display name (or match name) to the clip under `--at`, or to each clip in a range (`count`, `clips`, `skipped`): one undo step per clip, verified; an unknown name is `NOT_FOUND` with the closest names (`data.closeNames`) |
| `python ppro.py list_effect_presets [--search text] [--file f.prfpset] [--locale zh_CN]` | Effect presets (`.prfpset`) on disk: Premiere's own (Factory, Lumetri, in its UI language) and the user's, with bin path, effects, animation, anchoring and `replay` (full / partial with reasons / none) for `apply_preset`; works without the bridge |
| `python ppro.py apply_preset --track V2 (--at s \| --from s --to s [--mode inside\|overlap]) --preset "name" [--file f.prfpset] [--locale zh_CN] [--dry-run] [--label "text"] [--expect-seq NAME]` | Apply an effect preset by translating it to `set_params` (one request per clip, keyframes in clip time per the preset's anchoring); what UXP cannot write is skipped and reported; verified (see "Effect presets" (manual/effects.md)) |
| `python ppro.py apply_ops --json ops.json [--label "text"] [--dry-run] [--expect-seq NAME]` | Several whitelisted small writes (`ops`: markers, clip name / disabled, a static param value, sequence in / out and playhead, track and bin names) in ONE transaction and one undo step; each op read back (see "Generic operations" (manual/generic-ops.md)) |
| `python ppro.py query --what clips\|clip\|markers\|bins\|sequence [--track V1] [--at s] [--from s --to s] [--bin path] [--max-keyframes n]` | Whitelisted reads by name: clips on tracks, one clip's components and params, markers, bins and items, the sequence's settings, in / out and player position |
| `python ppro.py ae ACTION [--what READ] [--params JSON] [--json ops.json] [--dry-run] [--confirm-caution] [--project NAME]` | After Effects: `ping`, `inspect`, `query`, `apply_ops` (one undo step, each op read back), `frame`, `save_project`, `render`, `render_stop`; read `manual/after-effects.md` first |

Track indices are 0-based (0 = V1) and must exist — the bridge never adds a track.
`--mode overwrite` (default) replaces what's under it; `insert` pushes content
rightward. `--in/--out` come as a pair, in SOURCE seconds. Always pass `--label`
describing the edit intent — it becomes the user's undo-history entry.

**Item names.** When two project items share a name and point at different media
(an EN and a CN render, say), commands refuse with `AMBIGUOUS` and list them;
name one as `"<bin path>/<name>"` (`"/name"` for the root bin), e.g.
`--with "CN/g01.mov"`. `set_fps` and `relink` need a unique item even when the media is the same.

**Failures.** A failed reply carries `code` and `outcome`:
- `not_committed` — nothing changed. Fix the cause and retry.
- `committed` — the write ran but did not achieve what was asked (e.g.
  `TRANSCRIPT_NOT_IMPORTED`). Read the message; do not simply repeat it.
- `partial` — a multi-step command stopped half-way; `data.completed` lists the
  steps that landed (e.g. `replace_clip` after the old clip was removed). Look at
  the range, then finish by hand or undo those steps.
- `unknown` (timeouts, disconnects, `PANEL_TIMEOUT`, `PANEL_STUCK`) — the change may
  still land: `list_items` the range before retrying, never repeat a write blindly.
  Read commands never report `unknown` — except `export_video`'s `EXPORT_STALLED` /
  `EXPORT_LOST`: the project is untouched, but the render may still write its file.

`BRIDGE_BUSY` is safe to retry; `PANEL_OUTDATED` means Reload the panel; `BAD_PARAMS`
lists what was wrong with the request (the panel checks every request against its
action spec before running anything; one undo step of more than 1000 actions is
refused too — a runaway guard, real edits stay far below it). `INTERNAL` with a
`[read]` prefix: the panel could not read a track or its clips and refused rather
than treat it as empty — nothing changed; retry once, then ask the user to Reload
the panel. `WRITE_LIMIT`: more than 300 writes in a
minute (a runaway-script guard; real jobs peak near 120) — stop and look at what is
looping before retrying; replies warn from 200. Paths Premiere would open are checked
as typed, by the CLI and again by the panel itself: a network path (`\\host\share\…`,
`//host/…`, `\\?\UNC\…`, which would offer the user's Windows credentials to that
host), a Windows device path (`\\.\…`, `\??\…`) or an NTFS data stream
(`clip.mov:x`) is `BAD_PARAMS` and nothing is sent — copy the file to a local disk, or
ask the user to map a drive letter to the share (there is no override);
`\\?\<drive>:\…` (how Premiere reports project paths) is a local path and fine;
exports keep their extension (`.png`, `.wav`, `.otio`, presets `.epr`; `export_video` the one its preset's format
writes), and the panel refuses any other extension itself. The CLI also follows every symbolic link or junction in
a path (reading the link, never opening its target) and refuses one that leads to a network or device path; a mapped
drive letter stays fine. The same rules apply to every file the CLI opens itself — plans, transcripts, SRT, `--json`
params, `--diff`, `transcribe.py` media —, and what it writes itself (`inspect_items` / `probe_api` /
`export_transcript` / `transcribe_clip` / `review_cuts --output`, `apply_plan --report`, `transcribe.py --output`)
must end in `.json`. A suggested ffmpeg command leaves out a file name holding `$`, `` ` ``, `%` or `!` (a shell
would expand it): pass that path as one argument yourself.

**Guards.** Pass `--expect-seq "<sequence name>"` on writes when the user may be
clicking around in Premiere; a different active sequence is refused
(`SEQUENCE_MISMATCH`). Underneath, every request can carry a guard that the panel
checks on the very project and sequence it is about to touch — project name, name
prefix or guid, sequence name or guid, and the timeline `fingerprint` (below) — and
refuses with `PROJECT_MISMATCH` / `SEQUENCE_MISMATCH` / `PRECONDITION_FAILED` before
changing anything. Python callers set it once:
`rpc = transport.make_rpc(guard={...})` (keys `project`, `projectPrefix`,
`projectGuid`, `sequence`, `sequenceGuid`, `fingerprint`), then
`ppro_bridge.ops.<command>(rpc, ...)` (one function per CLI command, same option names).

When the user edits while you plan (or between your read and your write), pin the
timeline itself: `get_sequence` returns a `fingerprint` (a hash of every clip's
position, source range, speed, disabled state and media); pass it as
`--expect-fingerprint <fp>` on any write command. Right before the command's first
write (or, for a dry run, after it) the timeline is read again; if it changed, the
command is refused with `PRECONDITION_FAILED` and nothing is written — read it again
and re-plan. Markers and effect params are not in the fingerprint. Python:
`rpc = items.fingerprint_guard(rpc, fp)` (the CLI's client-side check), or let the
panel check it on the very timeline it is about to change:
`rpc = transport.make_rpc(guard={"fingerprint": fp})` — every write that is not a
dry run is refused with `PRECONDITION_FAILED` unless the active sequence still has
`fp` (reads ignore it; combine it with project/sequence pins as you like).

## Detailed guides (`manual/`)

The detail behind most commands - measured limits, refusals, workflows and lessons from real jobs - is in
the `manual/` folder at the repository root, one file per topic. Read the matching file before you first use
one of its commands in a session; this file keeps only what every session needs.

| File | Read before |
|---|---|
| `manual/install-ccx.md` | installing or rebuilding the panel as a .ccx package (`scripts/build_ccx.py`, UPIA) |
| `manual/transcripts.md` | `transcribe.py`, `transcribe_clip`, `export_transcript`, `import_transcript`, `list_transcripts`, captions on a finished cut |
| `manual/rough-cut.md` | cutting from a transcript (take selection, `insert_clip --in/--out`), `review_cuts`, `lint_timeline`, `export_audio` |
| `manual/cutting.md` | `split_clip`, `cut_range`, `extend_cut`, `shift_items`, `snap_edges`, `conform_captions`, `--render-check` |
| `manual/audio.md` | `set_volume`, `list_effects`, `add_audio_effect`, `select_items` (Enhance Audio) |
| `manual/edit-plans.md` | `apply_plan` (B-roll and graphics in one pass) |
| `manual/finishing.md` | `set_scale`, `set_fps`, `subclip`, `relink`, markers, `remove_items`, `replace_clip` |
| `manual/effects.md` | `inspect_items`, `set_params`, `add_transition`, `remove_transition`, `remove_effect`, `remove_keyframes`, `list_effect_presets`, `apply_preset` |
| `manual/color.md` | a skin-tone match or softening with Lumetri over `set_params` |
| `manual/generic-ops.md` | `apply_ops`, `query` |
| `manual/ops-reference.md` | every op and read added in 0.8 (tracks, sequences, clips, items, metadata, effects, project, export, events): params, undo or not, cautions (generated) |
| `manual/after-effects.md` | `ae` (After Effects: comps, layers, text, keys, effects, masks, markers, the render queue) |
| `manual/ae-reference.md` | every `ae apply_ops` op and `ae query` read: params, cautions (generated; search it for the op) |
| `manual/rendering.md` | `list_presets`, `export_video`, `export_aaf`, `export_xml` |
| `manual/mcp.md` | running the bridge as an MCP server (`python -m ppro_bridge.mcp`) |

## The three layers and their coordinate systems

1. **Semantic** — transcript digest: sentences with speaker/start/end in
   SOURCE-CLIP seconds.
2. **Structure** — OTIO export: which source file each timeline clip uses, its
   source range, its sequence position.
3. **Perception** — `export_frame` renders the program output (all tracks
   composited); `--at` is SEQUENCE seconds, inside the sequence: at or past its end
   Premiere hands back the frame at 0 s and calls it exported, so the bridge refuses
   such a time (`BAD_PARAMS`). `"black": true` (with a `warning`)
   means the PNG is all black: on a real job some phone clips exported black while
   the Program monitor showed them, so ask the user to look before acting on it.
   `exportSeconds` / `waitedSeconds` say where the time went. A file of the same name
   from an earlier export is overwritten; one Premiere did not rewrite is not reported
   as the result (`resolvedPath` null, `staleFiles`).

Conversion: `sequence_time = clip_position + (source_time − source_range_start)`.
The two systems coincide only while a full clip sits at position 0 — never rely
on this after the first cut. One source sentence maps to multiple sequence
positions if the clip is used more than once: convert per clip instance via
OTIO, never a global lookup.

## Discipline and limits

- NEVER edit without a digest or explicit user timecodes — no blind cutting.
- Proper nouns from ASR are unreliable (names and places are frequently misspelled).
  Fine for cut decisions; NEVER copy transcript spelling into captions or
  on-screen text without verification.
- Speed-remapped clips break the coordinate formula — unsupported; stop and say so.
- Same-named items with different media are refused (`AMBIGUOUS`); ask which one
  is meant if the bin path doesn't make it obvious.
- Every write lands in Undo history under your `--label`; range placements are
  three labelled steps (`[1/3]`…) — say so when reporting. `set_scale`,
  `set_fps`, `remove_items`, `add_transition`, `add_audio_effect`, `remove_effect`, `remove_keyframes`,
  `remove_transition` (two when the first edge it asks changes nothing, plus one per transition it puts back: `undoSteps`) and `shift_items` are one step each (a move —
  `shift_items`, `cut_range`, `extend_cut`, `split_clip` — adds one per video transition it puts back); `subclip` is
  one (two when it is moved into its bin), `relink` none (relink back to undo it), `select_items` none (a
  selection is not an edit), `set_input_lut` one for all its items; `set_params` is
  one more when it adds effects (`[add effects]`) and one more when it gives new
  keyframes an interpolation (`[interpolation]`), `add_marker --color` is two,
  `remove_marker` one, `apply_ops` one for all its ops (its playhead op none), `clone_sequence` two (`[1/2 clone]`, `[2/2 name + tag]`; the
  restore points it prunes and `save_project` are direct calls, not undo steps),
  `set_volume` is one per clip, `apply_preset` one to three per clip (as `set_params`), `split_clip` five (`[1/5]`…`[5/5]`; one, `[razor]`, with the native razor), `razor` one, `extend_cut` one plus one per
  extended clip, `snap_edges` one per moved or trimmed clip edge, and `replace_clip`, `cut_range` (five per split, one
  per trim, one for the removal, one for the ripple) and `conform_captions` several labelled steps (`undoSteps` in the
  reply). `--render-check` adds none (a render changes nothing). `insert_clip --video-only` and a plan's `video_only` add one per clip (taking the
  audio leg off), `add_audio_effect --from/--to` is one per clip, `clone_sequence --as` two.
- Restore point before a risky edit (a re-cut, a batch of `cut_range` / `extend_cut` /
  `replace_clip` on a sequence the user has worked on): `clone_sequence` copies the
  sequence as `"<name> [restore YYYY-MM-DD HH:MM]"` and leaves the original active, so
  you keep editing the original; `--keep 5` (default) deletes only the oldest of that
  sequence's own restore points, never one the user renamed or has active (a copy of
  a restore point is not one). `save_project` puts it on disk too. Tell the user the
  restore point's name; to go back, `set_active_sequence --guid <clone.guid>`. A clone
  that cannot be found, named or tagged afterwards is `VERIFY_FAILED` (committed):
  look in the Project panel.
- Before writing to a track, `list_items --track Vn` (or an `apply_plan --dry-run`)
  to see what is already there; overwrite mode replaces whatever is underneath. The user moves clips and tracks while
  you work (on a real job a caption track and a graphic swapped places within minutes, and a removal by track number
  deleted the graphic): never chain a listing and a removal in one command. Read the listing, then remove with
  `--only-name "<your clip>"` and `--expect-fingerprint` from that same read; swap your own overlay with `replace_clip
  --track <where it is now>`.
- Media with an audio stream placed with `--atrack 0` lands on A1 — usually the
  dialogue. Route B-roll audio to a free track, or let `apply_plan` choose.
- Clean up what you imported for a test or a discarded draft with
  `remove_project_items --bin "<your bin>" --dry-run` first, then for real. It reads
  every sequence in the project and refuses while anything is still used; remove those
  clips (`remove_items`) first, never `--item` the user's own footage without asking.
- Do not run write operations on production projects without explicit user
  confirmation; prefer test projects or copies. `import_transcript` and
  `transcribe_clip` change the project too.
- If a command errors with a `[step name]` prefix, report the step verbatim.
- Premiere's own Speech-to-Text is available (`transcribe_clip`, 26.5+), but you
  don't need it for editing decisions — transcribe.py is the default.
