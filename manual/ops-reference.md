# Ops and reads reference (generated)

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

## Clips

Ops: `clip.set_speed`, `selection.clear`, `selection.remove`, `selection.set`. Reads: `clip.info`, `clip.speed`, `selection`.

### `clip.set_speed`

*undo step*

Set the speed of the clip under atSeconds on a video or audio track (ClipSpeed.createSetClipSpeedAction on a TrackItemSelection made in the transaction), with its linked clips (linked, default true: UXP lists no links, so the clips on the other kind's tracks with the same project item, start and end are taken; target.linked lists them). speed is a playback multiplier (2 = 200 %, more than 0, at most 100) or percent (200 = 2x); not both. reverse: play backwards (default: keep the clip's current direction); maintainPitch (default true); ripple (default false: later clips stay where they are). A speed that makes the clip longer sets its duration too (its media length / the new speed, on whole frames); duration (seconds) sets it explicitly. Premiere does not lengthen a clip for a slower speed (nor for ClipSpeedOptions' duration), so a clip that must grow also gets an end trim (TrackItem#createSetEndAction, end = start + the new length) after the speed change in the same transaction, when the room after it on its track is free for every clip of the op; otherwise none is lengthened and readBack.inTheWay / problems name the clip in the way (verified false). after.endTrims lists the trims. Premiere keeps the length on whole frames, so 2x may read back 1.994. Read back: every changed clip's speed (within 1 % or one frame of length), reversed flag, start and end (within one frame); a value that did not take is verified false with readBack.problems naming it.

  - `track` (string, required): Track label: V1, V2, ... or A1, A2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)
  - `speed` (number): Playback multiplier: 2 = 200 %, 0.5 = 50 % (more than 0, at most 100)
  - `percent` (number): The same as a percentage: 200 = 2x (more than 0)
  - `reverse` (boolean): Play backwards (default: the clip's current direction)
  - `maintainPitch` (boolean): Keep the audio pitch (default true)
  - `ripple` (boolean): Ripple the change into the clips after it (default false)
  - `linked` (boolean): Change the linked clips too (default true)
  - `duration` (number): The clip's new length in seconds (whole frames); default: as the speed gives it
  - one of: `speed`, `percent`
  - read back: TrackItem#getSpeed / #isSpeedReversed / #getStartTime / #getEndTime of the clip and its linked clips, fetched again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): clip.set_speed

### `selection.clear`

*direct; off in a release panel: Sequence#setSelection crashed Premiere 27.1 b72 (9 Dec 2026)*

OFF on every panel for now: UNSUPPORTED (selection.set crashed Premiere 27.1 b72 on 9 Dec) unless a dev build's api_smoke dev_flags turned riskySelection on for the session; select_items selects clips meanwhile. Empty the Timeline selection (Sequence#clearSelection). A direct call after the transaction, not an undo step. Read back: nothing selected (getSelection) and no clip reads getIsSelected() true.

  - no params
  - read back: Sequence#getSelection().getTrackItems() is empty and no clip's TrackItem#getIsSelected is true
  - live: pending live: selection set / remove / clear

### `selection.remove`

*direct; off in a release panel: Sequence#setSelection crashed Premiere 27.1 b72 (9 Dec 2026)*

OFF on every panel for now: UNSUPPORTED (selection.set crashed Premiere 27.1 b72 on 9 Dec) unless a dev build's api_smoke dev_flags turned riskySelection on for the session; select_items selects clips meanwhile. Take these clips out of the Timeline selection, the rest staying selected (TrackItemSelection#removeItem on a selection of what is selected now, then Sequence#setSelection; where removeItem does not work, the selection is set to what stays, or cleared: readBack.method says which). Each clip must be selected (PRECONDITION_FAILED otherwise). A direct call after the transaction, not an undo step.

  - `clips` (array of object, required): The clips, each {track, atSeconds} as clip ops take them
  - read back: Sequence#getSelection().getTrackItems(): the clips are gone, the others still there
  - live: pending live: selection set / remove / clear

### `selection.set`

*direct; off in a release panel: Sequence#setSelection crashed Premiere 27.1 b72 (9 Dec 2026)*

OFF on every panel for now: UNSUPPORTED (selection.set crashed Premiere 27.1 b72 on 9 Dec) unless a dev build's api_smoke dev_flags turned riskySelection on for the session; select_items selects clips meanwhile. Select exactly these clips in the Timeline (Sequence#setSelection with a TrackItemSelection.createWithTrackItems selection; the createEmptySelection callback form where that does not work: readBack.method says which). A direct call after the transaction, not an undo step; the clips are fetched again first. Read back: every clip is in the selection (getSelection) and getIsSelected() is not false; anything else selected but a linked clip (same name, start and end) is a problem.

  - `clips` (array of object, required): The clips, each {track, atSeconds} as clip ops take them
  - read back: Sequence#getSelection().getTrackItems() matched to the timeline's clips, with TrackItem#getIsSelected
  - live: pending live: selection set / remove / clear

### `clip.info`

*read*

The track item's own getters for the clip under atSeconds (video or audio), one row each {name, api, status ok / absent / threw, value}: name, duration (getDuration, seconds), matchName, type (getType), disabled, mediaType. selectionTest true adds selectionTest: a detached TrackItemSelection made with createEmptySelection and used only inside its callback (addItem the clip, read, removeItem it, read; each read by getTrackItems and by getItems, taken inside the callback: added, itemsAfterAdd, removed, itemsAfterRemove from the reader itemsVia names, reads {afterAdd, afterRemove: {getTrackItems, getItems}} each a count or {error}; live b72 10 Dec: getItems after removeItem rejected "The script object is no longer valid."), never passed to setSelection, so the Timeline selection is not touched. Changes nothing.

  - `track` (string, required): Track label: V1, V2, ... or A1, A2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)
  - `selectionTest` (boolean): Also run the detached selection test (default false)

### `clip.speed`

*read*

The speed of the clip under atSeconds: clip {track, name, start, end, duration, inPoint, outPoint, speed (a multiplier), reversed, linked: the same for its linked clips (same project item, start and end on the other kind's tracks)}. What inPoint / outPoint read on a clip that is not at 1x is not measured yet.

  - `track` (string, required): Track label: V1, V2, ... or A1, A2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)

### `selection`

*read*

The Timeline selection: count (Sequence#getSelection's items) and entries [{track, name, start, end, inSelection, isSelected}] in track order; isSelected is TrackItem#getIsSelected (null where the build lacks it), and a clip that reads it true without being in getSelection is listed with inSelection false. Changes nothing.

  - no params

## Effects

Ops: `effect.insert`, `effect.set_instance_name`, `keyframes.set_interpolation`, `mogrt.insert`, `mogrt.set_text`, `preset.save`. Reads: `effect.components`, `keyframes.interpolation`, `mogrt.installed_path`, `mogrt.text`.

### `effect.insert`

*undo step*

Insert an effect into the clip under atSeconds at a chain index (VideoComponentChain / AudioComponentChain#createInsertComponentAction(component, index)), in the request's one transaction: video clips by matchName (VideoFilterFactory.createComponent), audio clips by displayName in Premiere's UI language (AudioFilterFactory.createComponentByDisplayName), as list_effects lists them. index 0..the chain's length (the length appends): where the new effect ends up (it goes before the component at index; live b72 measured at the chain's end only). Live b72 (10 Dec): a fresh component gives no match name until it is in a chain, and an audio effect's match name is a GUID (降噪 = c6762838-...), so the read-back finds the new component by comparing the chain with the one before (one more entry, every other one in its order) and reports landedAt, its matchName and displayName there. Verified when it landed at index and, on video, its match name is matchName (an audio effect's display name is reported, not compared); else readBack.problem says what differs.

  - `track` (string, required): Track label: V1, V2, ... or A1, A2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)
  - `index` (integer, required): Where the effect ends up in the chain (0 = first; the chain's length appends)
  - `matchName` (string): Video: the effect's match name, e.g. AE.ADBE Gaussian Blur 2
  - `displayName` (string): Audio: the effect's display name in Premiere's UI language
  - read back: the clip's component chain (match names, in order) fetched again after the commit: the new component found by comparing it with the chain before (landedAt, matchName, displayName)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): effect.insert (video and audio)

### `effect.set_instance_name`

*undo step*

Give one component of the clip under atSeconds an instance name (the name the Effect Controls panel shows for it; its match name and display name stay), with Component#createSetInstanceNameAction in the request's one transaction. The component is the occurrence-th (default 1) with that match name in chain order, as param.set finds it (query effect.components lists them). Audio clips: UNSUPPORTED until a live test.

  - `track` (string, required): Track label: V1, V2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)
  - `matchName` (string, required): The component's match name, e.g. AE.ADBE Motion
  - `occurrence` (integer): The n-th instance of matchName in chain order (default 1)
  - `name` (string, required): The new instance name (not empty)
  - read back: Component#getInstanceName (awaited) of the component found again on the clip fetched again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): effect.set_instance_name

### `keyframes.set_interpolation`

*undo step*

Set the temporal interpolation of every keyframe of one param of the clip under atSeconds (video or audio), in the request's one transaction: one ComponentParam#createSetInterpolationAtKeyframeAction(key time, mode, false) per key (set_params' interpolation route, live b72 HOLD and LINEAR). Live b72 (10 Dec): Keyframe#setTemporalInterpolationMode on the Keyframe findNearestKeyframe gives returned true and left every key's mode as it was, so it is not used. mode: linear, hold, bezier, time, ... (Constants.InterpolationMode) or Premiere's number 0-8. The component and param are named as param.set names them; a param without keyframes is refused. Read back: every key's mode again, as keyframes.interpolation reads it.

  - `track` (string, required): Track label: V1, V2, ... or A1, A2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)
  - `matchName` (string, required): The component's match name, e.g. AE.ADBE Opacity
  - `occurrence` (integer): The n-th instance of matchName in chain order (default 1)
  - `index` (integer, required): The param's index in the component
  - `mode` (any, required): linear, hold, bezier, time, time_transition_start, time_transition_end, or Premiere's number 0-8
  - read back: each key's mode through Keyframe#getTemporalInterpolationMode (findNearestKeyframe) or ComponentParam#getInterpolationAtKeyframe, on the param fetched again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): keyframes.set_interpolation

### `mogrt.insert`

*direct*

Insert a Motion Graphics template (.mogrt) as a new clip on a video track at atSeconds (snapped to the sequence's frame grid), with SequenceEditor#insertMogrtFromPath inside project.lockedAccess: a direct call after the request's transaction (Premiere has no Action for it; whether Edit > Undo takes it back is not measured). Until a live run shows whether the insert ripples later clips, atSeconds must lie at or after the end of the sequence (Sequence#getEndTime), else PRECONDITION_FAILED. audioTrack (default A1) is the audio track index the call takes (a template with sound puts it there). Read back: the clip that now starts at atSeconds on that track (its name, start, end), the number of track items the call returned, its MOGRT text layers (query mogrt.text lists them; mogrt.set_text changes them) and the project items that were not there before (the template's own item, to remove with remove_project_items when it is no longer wanted). Premiere may show a font dialog for a template with missing fonts.

  - `path` (string, required): The .mogrt file (query mogrt.installed_path names Premiere's templates folder)
  - `track` (string, required): Video track label: V1, V2, ...
  - `atSeconds` (number, required): Where the clip starts (sequence seconds): at or after the end of the sequence
  - `audioTrack` (string): Audio track label for a template's sound (default A1)
  - read back: the clip on that video track at atSeconds (track items read again after the call), the MogrtText layers of its chain, the project items new since the plan
  - live: passed live on Premiere 27.1 b72 (Dec 2026): mogrt: insert and remove

### `mogrt.set_text`

*undo step*

Change one text layer of a MOGRT / graphics clip under atSeconds (video tracks): its text, font name, font size, all caps, small caps, faux bold or faux italic; give at least one. layer is the layer number query mogrt.text lists (0, 1, ...) or the layer's current text (exact; two layers with that text are AMBIGUOUS). The layer's value is read fresh (ComponentParam#getStartValue: a MogrtText), each MogrtText setter is called and awaited before the Action is built, and the value is written back with ComponentParam#createSetValueAction(createKeyframe(the MogrtText)) in the request's one transaction, the set_params path for static values. A font name, font size or faux style the template does not let change (isFontNameEditable / isFontSizeEditable / isFauxStylesEditable false) is PRECONDITION_FAILED before anything is built; a keyframed Source Text is KEYFRAMED. Read back: every key given, from the layer read again; a key Premiere ignored makes verified false and readBack.ignored names it. Audio clips: UNSUPPORTED.

  - `track` (string, required): Track label: V1, V2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)
  - `layer` (any, required): The text layer: its number in query mogrt.text (an integer from 0) or its current text (a string)
  - `text` (string): The new text
  - `fontName` (string): The font's name as Premiere reports it (mogrt.text fontName)
  - `fontSize` (number): The font size (more than 0)
  - `allCaps` (boolean)
  - `smallCaps` (boolean)
  - `fauxBold` (boolean)
  - `fauxItalic` (boolean)
  - one of: `text`, `fontName`, `fontSize`, `allCaps`, `smallCaps`, `fauxBold`, `fauxItalic`
  - read back: MogrtText#getText / getFontName / getFontSize / getAllCaps / getSmallCaps / getFauxBold / getFauxItalic (awaited) of the layer's ComponentParam#getStartValue, read again on the clip fetched again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): mogrt: text

### `preset.save`

*direct*

Save an effect preset (.prfpset) from components of the video clip under atSeconds, with EffectPresets.createFile (a direct call after the request's transaction, not an undo step: it writes a file and changes nothing in the project). components: match names (the first of that name in chain order) or chain indexes as query effect.components lists them, each once. path: a new .prfpset in a folder that exists (never overwritten). timingMode: how keyframes follow the clip's length (scale, the default; in: anchored to the in point; out: to the out point). The argument form is the one guess made from live b72's errors (createFile(the clip, [components], {name, path, timingMode, description})); api_smoke b72_preset_file measures it. Read back: the file exists. Audio clips: UNSUPPORTED until a live test.

  - `track` (string, required): Track label: V1, V2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)
  - `components` (array, required): The components to save: match names (e.g. AE.ADBE Motion) or chain indexes (0, 1, ...)
  - `path` (string, required): The new preset file (.prfpset), absolute; its folder must exist
  - `name` (string, required): The preset's name (as the Effects panel shows it)
  - `timingMode` ("scale" | "in" | "out"): Keyframe timing: scale (default), in (anchor to in point), out (anchor to out point)
  - `description` (string): The preset's description (default empty)
  - read back: the file at path exists afterwards (uxp localFileSystem)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): preset.save

### `effect.components`

*read*

Every component of the clip under atSeconds (video or audio), in chain order: entries [{index, matchName, displayName, instanceName (Component#getInstanceName, awaited; null where this build lacks it), occurrence (the n-th of its match name), paramCount, hasObjectMask (ObjectMaskUtils.hasObjectMask(component) on a video clip's components, its argument not measured yet; null when it cannot be read, and on audio)}]; clip {track, name, start, end, objectMaskError (the first error hasObjectMask gave, if any)}. Changes nothing.

  - `track` (string, required): Track label: V1, V2, ... or A1, A2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)

### `keyframes.interpolation`

*read*

The keyframes of one param of the clip under atSeconds, in time order: entries [{index, t (media seconds: the time base keyframes are kept in), sequenceSeconds (where it lies on the timeline, start + t - inPoint, at speed 1 only; else null), value, mode (Premiere's temporal interpolation number: Constants.InterpolationMode LINEAR 0, HOLD 4, BEZIER 5, TIME 6, ...), modeName, source (which call gave the mode: Keyframe#getTemporalInterpolationMode on the Keyframe ComponentParam#findNearestKeyframe gives for that time, else ComponentParam#getInterpolationAtKeyframe; null when neither could be read)}]; clip {track, name, start, end, inPoint, speed, matchName, occurrence, index, param (its display name), timeVarying, sourceErrors (the first error of each way of reading a mode)}. Neither way is measured live yet. A param without keyframes gives count 0. The component and param are named as param.set names them. Changes nothing.

  - `track` (string, required): Track label: V1, V2, ... or A1, A2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)
  - `matchName` (string, required): The component's match name, e.g. AE.ADBE Opacity
  - `occurrence` (integer): The n-th instance of matchName in chain order (default 1)
  - `index` (integer, required): The param's index in the component

### `mogrt.installed_path`

*read*

The folder Premiere installs Motion Graphics templates into (SequenceEditor.getInstalledMogrtPath): entries [{path (null when Premiere gives none), folder (true when it is a folder this panel can see, false when not, null when the panel cannot check files)}]. Live b72 (api_smoke, 9 Dec 2026) it named the user's own templates folder in the roaming profile (Adobe/Common/Motion Graphics Templates), not the templates bundled with Premiere (Essential Graphics in Premiere's program folder). Changes nothing.

  - no params

### `mogrt.text`

*read*

The text of a MOGRT / graphics clip under atSeconds: every param of every component whose value (ComponentParam#getStartValue) is a MogrtText or a MogrtComment, in chain order. entries [{kind (text | comment), layer (text layers: 0, 1, ..., the number mogrt.set_text takes; comments: null), component {index, matchName, displayName}, param {index, name}, text, keyframed, and for text layers fontName, fontSize, allCaps, smallCaps, fauxBold, fauxItalic (each null when it cannot be read: the getters throw on mixed styling), uniformStyling, editable {fontName, fontSize, fauxStyles}}]; clip {track, name, start, end}. A clip without any gives count 0. UNSUPPORTED on a build without MogrtText. Changes nothing.

  - `track` (string, required): Track label: V1, V2, ...
  - `atSeconds` (number, required): Any sequence time inside the clip (seconds)

## Events

Ops: `events.watch`. Reads: `transcript.languages`, `transcript.status`.

### `events.watch`

*direct*

Listen to Premiere's events for `seconds` (1-30) and return what arrived: the bridge answers requests, so events are pulled. The listeners go on (EventManager.addEventListener on the project, the active sequence, every video and audio track and the encoder; addGlobalEventListener for workspace and snap events) before the request's transaction, so the other ops of the same request (marker.add, track.set_locked, ...) commit while it listens; then it waits until `seconds` have passed and takes every listener off again, whatever happens (a timer takes them off as well should the request fail before). A direct op: not an undo step, nothing in the project changes, other requests wait for it. Event names come from Constants (ProjectEvent, SequenceEvent, Video/AudioTrackEvent, EncoderEvent, WorkspaceEvent, SnapEvent, OperationCompleteEvent); ProjectEvent.PROJECT_ITEM_SELECTION_CHANGED is never listened to (it crashed Premiere on a Shift+click, forum thread 11510). subscribe: also call the target's undocumented subscribeToEvent(eventName) first (tracks, encoder; its arguments are a guess, each call's result or error is reported, and nothing is known to undo it). triggerTest: flip the mute of the top video track and back during the watch (Track#setMute, a direct call). Read back: seconds watched, listeners added / removed, events [{t (seconds from the start), target (project, sequence, V1, A2, encoder, workspace, snap), event, key, fields (the event's primitive values)}] (at most 200; the rest counted in dropped), eventNames {name: count}, and the trigger's own read-back. Verified: at least one listener went on and every one came off (and the trigger put the mute back); a quiet watch is still verified.

  - `seconds` (number, required): How long to listen (1-30 s; the request waits that long)
  - `targets` (array of "project" | "sequence" | "tracks" | "encoder" | "workspace" | "snap"): What to listen to (default project, sequence, tracks, encoder, workspace; snap events only come from the user's mouse)
  - `subscribe` (boolean, default false): Also call subscribeToEvent(eventName) on tracks and the encoder before listening (undocumented; arguments guessed; nothing is known to undo a subscription)
  - `triggerTest` (boolean, default false): Flip the top video track's mute and back during the watch, so a track event should arrive
  - read back: what the listeners collected while the watch ran, the count of listeners EventManager took and gave back, the trigger's mute read again (Track#isMuted) after it was put back
  - live: passed live on Premiere 27.1 b72 (Dec 2026): events.watch (marker + lock)

### `transcript.languages`

*read*

The languages Premiere's Speech-to-Text offers (Transcript.querySupportedLanguages): entries [{languageCode, locale, displayString (null where the build gives a plain code), packAvailable (Transcript.isLanguagePackAvailable: whether its language pack is installed; null when it cannot be read)}]. transcribe_clip needs the pack installed; nothing is ever downloaded. Changes nothing.

  - no params

### `transcript.status`

*read*

One project item's transcript: entries [{item (its path), hasTranscript (Transcript.hasTranscript), words, segments, language (from Transcript.exportToJSON's JSON; null without a transcript), jsonBytes, speechToTextRunning (a transcribe_clip job of this panel still runs on it), exportError (when the export failed)}]. parse: also hand the exported JSON to Transcript.importFromJSON and say whether it gave a TextSegments object (parsed), and try the TextSegments class's own forms (textSegments: callback = TextSegments.importFromJSON(json, callback) {status, returned, isObject}; export = TextSegments.exportToJSON(textSegments), an argument form not in Adobe's typings {status, form, words, jsonBytes, from}; a dev build only: the callback form crashed Premiere 27.1 b72, so a release panel says textSegments {status: off ...}); nothing is attached to any item. Changes nothing.

  - `item` (string, required): The clip: "Bin/Sub bin/name" or a name unique in the project
  - `parse` (boolean, default false): Also parse the exported transcript with Transcript.importFromJSON (no Action)

## Export

Ops: `app.event_message`, `app.set_preference`, `export.batch_start`, `export.encode_file`, `export.encode_item`, `export.launch_encoder`, `export.sequence_area`, `export.set_xmp`, `mediacache.purge`, `source.close`, `source.open`, `source.play`, `source.set_position`, `workspace.load`. Reads: `app.info`, `app.preference`, `export.extension`, `time.convert`.

### `app.event_message`

*direct*

Post a message to Premiere's Events panel (PluginSupport.setSDKEventMessage(message, eventType), level information (default), warning or error: PluginSupport.EVENT_TYPE_*). A direct call, not an undo step: it runs after the request's transaction and the reply lists it under notUndoable. Nothing reads the Events panel back over UXP: verified is the call's own answer (its Promise resolved true).

  - `message` (string, required): The text to show
  - `level` ("information" | "warning" | "error", default "information")
  - read back: the boolean PluginSupport.setSDKEventMessage resolved to (the Events panel has no reader)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): app: an Events panel message

### `app.set_preference`

*direct; caution: changes one of Premiere's own preferences (persistent: for every later session too)*

Set one of Premiere's boolean preferences (AppPreference.setValue with a real boolean): SHOW_QUICKSTART_DIALOG (the start screen) or AUTO_PEAK_GENERATION (audio peak files made on import). Other keys are refused. persistent false (default): for this session only (PROPERTY_NON_PERSISTENT). A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - `key` ("SHOW_QUICKSTART_DIALOG" | "AUTO_PEAK_GENERATION", required)
  - `value` (boolean, required)
  - `persistent` (boolean, default false): Keep it after Premiere restarts (PROPERTY_PERSISTENT)
  - read back: AppPreference.getValue after the call ("true" / "false" read as booleans)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): app: set a preference and put it back

### `export.batch_start`

*direct; caution: starts every job in Adobe Media Encoder's queue, the user's own included*

CAUTION: start Adobe Media Encoder's queue (EncoderManager#startBatchEncode): EVERY job waiting there starts, the user's own included. Refused when Media Encoder is not installed. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - no params
  - read back: the call's own answer within 3 s (no getter reads the queue)
  - live: seen live on Premiere 27.1 b72 (Dec 2026): export: queue, launch the encoder, start the batch (AME)

### `export.encode_file`

*direct*

Queue a media file in Adobe Media Encoder (EncoderManager#encodeFile) to encode with a preset into outputPath, optionally only inSeconds..outSeconds of it. Media Encoder renders the file afterwards: the reply never waits for it (readBack.state returned / pending; watch outputPath). Refused: no Media Encoder (isAMEInstalled false), a missing input or preset, outputPath a folder, its folder missing, an existing file unless overwrite, the input itself as output, a panel that cannot check files. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable. Drive-letter paths reach the encoder with backslashes, however they were written (on 27.1 b72 a preset path with forward slashes was not read: the call still returned true and only the audio was written, as .aac + .xmp).

  - `path` (string, required): The media file to encode
  - `presetPath` (string, required): An .epr encoder preset (list_presets finds them)
  - `outputPath` (string, required): The file to write (its folder must exist); an existing file only with overwrite
  - `inSeconds` (number): Start of the range in the file (seconds)
  - `outSeconds` (number): End of the range (seconds)
  - `workArea` ("full" | "in_out" | "work_area"): The part to encode, default in_out with a range, else full; sent as ExtendScript's encoder numbers (full 0, in_out 1, work_area 2), not Constants.ExportArea (live 27.1 b72: IN_TO_OUT 0 encoded the whole file)
  - `workAreaValue` (integer): Experiments only: the raw workArea number sent, instead of workArea's (full 0, in_out 1, work_area 2)
  - `startNow` (boolean, default true): startQueueImmediately: Media Encoder starts its queue at once (false: export.batch_start starts it)
  - `removeWhenDone` (boolean, default true): removeUponCompletion: the job leaves Media Encoder's queue when it is done
  - `overwrite` (boolean, default false): Replace an existing file at outputPath
  - read back: the call's answer within 3 s (true: queued; pending: no answer yet) and whether outputPath exists
  - live: passed live on Premiere 27.1 b72 (Dec 2026): export: encode a 2-second range of a test file (AME)

### `export.encode_item`

*direct*

Queue a project item (a clip, or a sequence's own item: its sequence is rendered) in Adobe Media Encoder (EncoderManager#encodeProjectItem) to encode with a preset into outputPath. encodeProjectItem takes no times: workArea in_out encodes between the item's own in / out marks. Media Encoder renders the file afterwards: the reply never waits for it. Refused as export.encode_file, and a bin or an item that is not in the project. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable. Drive-letter paths reach the encoder with backslashes, however they were written (on 27.1 b72 a preset path with forward slashes was not read: the call still returned true and only the audio was written, as .aac + .xmp).

  - `item` (string, required): Project item path ("bin/sub/name"), or a name that only one item has
  - `presetPath` (string, required): An .epr encoder preset (list_presets finds them)
  - `outputPath` (string, required): The file to write (its folder must exist); an existing file only with overwrite
  - `workArea` ("full" | "in_out" | "work_area"): The part to encode, default full; sent as ExtendScript's encoder numbers (full 0, in_out 1, work_area 2), not Constants.ExportArea (live 27.1 b72: IN_TO_OUT 0 encoded the whole file)
  - `workAreaValue` (integer): Experiments only: the raw workArea number sent, instead of workArea's (full 0, in_out 1, work_area 2)
  - `startNow` (boolean, default true): startQueueImmediately: Media Encoder starts its queue at once (false: export.batch_start starts it)
  - `removeWhenDone` (boolean, default true): removeUponCompletion: the job leaves Media Encoder's queue when it is done
  - `overwrite` (boolean, default false): Replace an existing file at outputPath
  - read back: the call's answer within 3 s (true: queued; pending: no answer yet) and whether outputPath exists
  - live: passed live on Premiere 27.1 b72 (Dec 2026): export: encode a project item (AME)

### `export.launch_encoder`

*direct*

Start Adobe Media Encoder if it is not running (EncoderManager#launchEncoder). Refused when it is not installed. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - no params
  - read back: the call's own answer within 3 s
  - live: passed live on Premiere 27.1 b72 (Dec 2026): export: launch the encoder

### `export.sequence_area`

*direct; off in a release panel: EncoderManager#exportSequenceWithArea is undocumented and left Premiere stuck preparing an export (b72, 9 Dec 2026)*

Render part of the active sequence inside Premiere (EncoderManager#exportSequenceWithArea, export immediately): area full, in_out (the sequence's in / out, which must be set) or work_area. Runs as an export job like export_sequence {wait: false}: the reply comes once it ended or after 3 s with state running (export_status / export_video --job). EXPERIMENTAL: the argument list is not documented (27.1 b72 refused two guesses); one render at a time. Refused as export.encode_file's output rules, a missing preset, a running export job. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable. Drive-letter paths reach the encoder with backslashes, however they were written (on 27.1 b72 a preset path with forward slashes was not read: the call still returned true and only the audio was written, as .aac + .xmp).

  - `presetPath` (string, required): An .epr encoder preset (list_presets finds them)
  - `outputPath` (string, required): The file to write (its folder must exist); an existing file only with overwrite
  - `area` ("full" | "in_out" | "work_area", required): full, in_out (sequence in / out) or work_area
  - `overwrite` (boolean, default false): Replace an existing file at outputPath
  - read back: the export job's state (done / running) and whether outputPath exists
  - live: pending live: export: render a 2-second work area of the sequence

### `export.set_xmp`

*direct*

Switch the XMP metadata Premiere writes when it exports a sequence: embedded in the file (EncoderManager#setEmbeddedXMPEnabled) and / or a sidecar .xmp beside it (setSidecarXMPEnabled). No getter reads either switch back: verified is the calls' own answer, and the old values cannot be read first. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - `embedded` (boolean): Embed XMP in exported files
  - `sidecar` (boolean): Write a sidecar .xmp beside exported files
  - one of: `embedded`, `sidecar`
  - read back: the setters' own answers (no getter exists)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): export: XMP switches (set back to the assumed defaults)

### `mediacache.purge`

*direct; caution: deletes Premiere's media cache files for every project; off in a release panel: not run live yet: it deletes the user's own media cache*

CAUTION, a removal: delete Premiere's media cache files (MediaManager.purgeMediaCache): conformed audio, peak files and indexes of every project's media. Premiere builds them again when the media is next used (slow for long footage). Nothing in a project changes. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - no params
  - read back: the call's own answer within 3 s
  - live: pending live: media cache: purge (explicit --case only)

### `source.close`

*direct*

Close the Source Monitor's clip (SourceMonitor.closeClip), or every clip it holds with all true (closeAllClips). Nothing in the project changes. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - `all` (boolean, default false)
  - read back: SourceMonitor.getProjectItem no longer shows that clip (read again after 0.5 s); where Premiere keeps reporting it (live b72), the call's own answer
  - live: passed live on Premiere 27.1 b72 (Dec 2026): source monitor: open, position, play, close

### `source.open`

*direct*

Open a project item (item) or a media file (path) in the Source Monitor (SourceMonitor.openProjectItem / openFilePath). Refused: both or neither, a bin, a missing file. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - `item` (string): Project item path or unique name
  - `path` (string): A media file
  - one of: `item`, `path`
  - read back: SourceMonitor.getProjectItem shows that item (polled for up to 2 s)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): source monitor: open, position, play, close

### `source.play`

*direct*

Play the Source Monitor's clip (SourceMonitor.play(speed)); it keeps playing until source.play with speed 0 (which stops it, when the position then stays put), source.close or the user. Refused when no clip is open. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - `speed` (number, default 1): Playback speed (1 = normal; 0 stops)
  - read back: SourceMonitor.getPosition 0.8 s after the call moved (speed 0: two reads 0.3 s apart agree)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): source monitor: open, position, play, close

### `source.set_position`

*direct*

Move the Source Monitor's playhead (SourceMonitor.setPosition). Refused when no clip is open. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - `seconds` (number, required)
  - read back: SourceMonitor.getPosition (within 0.05 s)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): source monitor: open, position, play, close

### `workspace.load`

*direct; caution: switches the workspace; the user's unsaved panel layout is lost*

Switch Premiere's workspace (WorkspacesManager#loadWorkspace(id)); id is a name app.info lists, in the UI language. The UI layout changes; no getter reads the current workspace, so verified is the call's own answer and the previous one cannot be read first. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - `id` (string, required): A workspace name from app.info (workspaces)
  - read back: the call's own answer (no getter for the current workspace on 27.1 b72)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): workspace: load another and back

### `app.info`

*read*

Premiere application facts, getter by getter: entries [{name, api, status, value}]: isAEInstalled (Utils), isAMEInstalled (EncoderManager), workspaces (WorkspacesManager#getWorkspaceIDs: names in the UI language), currentWorkspace (status absent: no getter on 27.1 b72). Reads only.

  - no params

### `app.preference`

*read*

One Premiere preference (AppPreference.getValue, Constants.PreferenceKey): entries [{name: key, api, status, value}]; "true" / "false" read as booleans. Reads only.

  - `key` ("ALLOW_DUPLICATE_MEDIA_DURING_PROJECT_IMPORT" | "AUTO_PEAK_GENERATION" | "DEFAULT_AUDIO_TRANSITION" | "DEFAULT_AUDIO_TRANSITION_DURATION_IN_FRAMES" | "DEFAULT_AUDIO_TRANSITION_DURATION_IN_SECONDS" | "DEFAULT_AUDIO_TRANSITION_DURATION_UNIT" | "DEFAULT_VIDEO_TRANSITION" | "DEFAULT_VIDEO_TRANSITION_DURATION_IN_FRAMES" | "DEFAULT_VIDEO_TRANSITION_DURATION_IN_SECONDS" | "DEFAULT_VIDEO_TRANSITION_DURATION_UNIT" | "EXPORT_FRAME_PATH" | "EXPORT_MEDIA_PATH" | "IMPORT_EXPORTED_FRAMES_INTO_PROJECT" | "IMPORT_WORKSPACE" | "MULTITHREADED_PEAKFILE_GENERATION" | "SELECTION_FOLLOWS_PLAYHEAD" | "SHOW_LOAD_ERROR_DIALOG" | "SHOW_QUICKSTART_DIALOG" | "STILL_IMAGES_DEFAULT_FRAMERATE" | "STILL_IMAGES_DEFAULT_IS_DROP_FRAME" | "UNDO_MAX_LEVELS" | "WRITE_CLIP_MARKERS_TO_XMP", required)

### `export.extension`

*read*

The file extension a preset writes for the active sequence (EncoderManager.getExportFileExtension): entries [{name: extension, api, status, value}]. Reads only.

  - `presetPath` (string, required): An .epr encoder preset (list_presets finds them)

### `time.convert`

*read*

Convert a time with Premiere's own helpers, one row each (status ok / absent / threw): frameRate (FrameRate.createWithValue), time (TickTime.timecodeToTime for a timecode, createWithSeconds for seconds), timecode (timeToTimecode), alignToFrame, alignToNearestFrame, frame (the frame index), createWithFrameAndFrameRate (that frame's start), multiply / divide (by 2), subtract (the offset into the frame), createWithTicks (TickTime.createWithTicks of the time's own ticks: the same time), add (the time plus its frame's start), guid (Guid.fromString, then Guid#toString: the same text). Times as {seconds, ticks}. display: Constants.VideoDisplayFormatType (FRAMES counts frames; FPS_25 etc. give timecode). Reads only.

  - `timecode` (string): A timecode in the display's format, e.g. 00:00:01:12
  - `seconds` (number)
  - `frameRate` (number, required): Frames per second, e.g. 25 or 29.97
  - `display` ("FPS_23_976" | "FPS_25" | "FPS_29_97" | "FPS_29_97_NON_DROP" | "FRAMES" | "FEET_FRAME_16mm" | "FEET_FRAME_35mm", default "FRAMES")
  - one of: `timecode`, `seconds`

## Items

Ops: `bin.create_smart`, `item.attach_proxy`, `item.detach_proxy`, `item.move`, `item.refresh_media`, `item.rename`, `item.set_color_label`, `item.set_in_out`, `item.set_interpretation`, `item.set_offline`, `item.set_pixel_aspect_override`, `item.set_scale_to_frame`. Reads: `item.info`, `items.matching_path`, `project.storage`.

### `bin.create_smart`

*undo step*

Create a smart bin (a saved search) in `parent` (a bin path; default the root) with FolderItem#createSmartBinAction(name, query), in the request's one transaction. A parent that already holds an item of that name is refused. Read back: exactly one item of that name in the parent, listed again after the commit.

  - `name` (string, required): The smart bin's name (no "/")
  - `query` (string, required): The search text, as typed in the Project panel's search box
  - `parent` (string): Bin path the smart bin goes into; default the root
  - read back: FolderItem#getItems of the parent: exactly one item with that name (listed again after the commit)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): bin.create_smart

### `item.attach_proxy`

*direct*

Attach a proxy file to a project item (ClipProjectItem#attachProxy(path, false): a proxy, never the full-resolution media). A direct call, not an undo step and not in Edit > Undo: it runs after the request's transaction, on the item found again, and the reply lists it under notUndoable (item.detach_proxy takes it off). Refused before anything changes: a proxyPath that does not exist (NOT_FOUND), a panel that cannot check that it exists (UNSUPPORTED), an item that cannot take a proxy (canProxy false) or already has one, a sequence.

  - `item` (string, required): Project item path ("bin/sub/name"), or a name that only one item has
  - `proxyPath` (string, required): The proxy file (an existing local file, same frame aspect and length as the media)
  - read back: ClipProjectItem#hasProxy and #getProxyPath (the item found again after the call)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): item proxy (attach / detach)

### `item.detach_proxy`

*undo step*

Take a project item's proxy off (ClipProjectItem#createDetachProxyAction(), in the request's one transaction); the proxy file stays on disk. An item without a proxy is PRECONDITION_FAILED.

  - `item` (string, required): Project item path ("bin/sub/name"), or a name that only one item has
  - read back: ClipProjectItem#hasProxy (the item found again after the commit)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): item proxy (attach / detach)

### `item.move`

*undo step*

Move a project item or a bin into another bin (FolderItem#createMoveItemAction(item, newParent) on the bin that holds it), in the request's one transaction. `bin` is the destination's path ("" = the root bin). Refused: the bin it is in already, a bin into itself or a bin inside it, a destination that holds an item of that name. Read back: the item at its new path, nothing at the old one.

  - `item` (string, required): Project item or bin path, or a name that only one item has
  - `bin` (string, required): The destination bin's path; "" is the root bin
  - read back: projectLib.walkTree: the item at destination/name (same kind), nothing left at the old path
  - live: passed live on Premiere 27.1 b72 (Dec 2026): items: rename, move (own bin)

### `item.refresh_media`

*direct*

Refresh a footage item's media (ClipProjectItem#refreshMedia: Premiere reads the file again). A direct call, not an undo step: it runs after the request's transaction and the reply lists it under notUndoable. Read back: what the call returned, the item's media path (it must not change) and whether it is offline.

  - `item` (string, required): Footage item path, or a name that only one item has
  - read back: the call's returned boolean; ClipProjectItem#getMediaFilePath (unchanged) and #isOffline on the item found again
  - live: passed live on Premiere 27.1 b72 (Dec 2026): items: in/out, refresh (own)

### `item.rename`

*undo step*

Rename a project item (ClipProjectItem#createSetNameAction) or a bin (FolderItem#createSetNameAction), in the request's one transaction. `item` is its path as query bins lists it (a bare name must be unique); a name its bin already holds is refused. Read back: the new path is there (one item of that kind), the old one gone; after.method / readBack.method name the call.

  - `item` (string, required): Project item or bin path ("bin/sub/name"), or a name that only one item has
  - `name` (string, required): The new name (no "/")
  - read back: projectLib.walkTree: the item at its new path (same kind), nothing left at the old path
  - live: passed live on Premiere 27.1 b72 (Dec 2026): items: rename, move (own bin)

### `item.set_color_label`

*undo step*

Set the colour label of a project item or a bin (ClipProjectItem / FolderItem / ProjectItem#createSetColorLabelAction, in the request's one transaction). `item` is its path as query bins lists it ("bin/sub/name"; a bare name is looked for anywhere and must be unique). Read back from the item found again after the commit (getColorLabelIndex). via "projectItem" builds the Action on the raw ProjectItem (ProjectItem#createSetColorLabelAction) instead of its ClipProjectItem / FolderItem cast; after.method / readBack.method name the class that built it.

  - `item` (string, required): Project item or bin path ("bin/sub/name"), or a name that only one item has
  - `index` (integer, required): Label index 0-15 (Constants.ProjectItemColorLabel, in Premiere's own order)
  - `via` ("own" | "projectItem", default "own"): own: the ClipProjectItem / FolderItem cast (default); projectItem: the raw ProjectItem
  - read back: ClipProjectItem / FolderItem#getColorLabelIndex (the item found again after the commit)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): item.set_color_label

### `item.set_in_out`

*undo step*

Set a footage item's own in and / or out point (ClipProjectItem#createSetInPointAction / createSetOutPointAction, source seconds), in the request's one transaction; what a whole-clip insert then places. Read back with ClipProjectItem#getInPoint / getOutPoint(Constants.MediaType: video, or audio with mediaType audio) on the item found again, within one frame of its interpreted frame rate. Sequences and bins are refused.

  - `item` (string, required): Footage item path, or a name that only one item has
  - `inSeconds` (number): The new in point, source seconds
  - `outSeconds` (number): The new out point, source seconds
  - `mediaType` ("video" | "audio", default "video"): The media type the read-back asks for
  - one of: `inSeconds`, `outSeconds`
  - read back: ClipProjectItem#getInPoint / #getOutPoint(MediaType) on the item found again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): items: in/out, refresh (own)

### `item.set_interpretation`

*undo step*

Interpret footage (Modify > Interpret Footage): read the item's FootageInterpretation, call the setter of every key given, apply it with ClipProjectItem#createSetFootageInterpretationAction in the request's one transaction. At least one key (none is BAD_PARAMS). Each key is read back from the item found again; a key Premiere ignores makes verified false and is named in readBack.ignored. Frame rate and input LUT: set_fps / set_input_lut are the live-verified commands; the keys here go through the interpretation object instead. A sequence item is UNSUPPORTED.

  - `item` (string, required): Project item path ("bin/sub/name"), or a name that only one item has
  - `alphaUsage` ("none" | "straight" | "premultiplied" | "ignore"): FootageInterpretation#setAlphaUsage (ALPHACHANNEL_*)
  - `fieldType` ("default" | "progressive" | "upperFirst" | "lowerFirst"): FootageInterpretation#setFieldType (FIELD_TYPE_*)
  - `ignoreAlpha` (boolean): FootageInterpretation#setIgnoreAlpha
  - `invertAlpha` (boolean): FootageInterpretation#setInvertAlpha
  - `pixelAspectRatio` (number): FootageInterpretation#setPixelAspectRatio (1 = square pixels)
  - `removePullDown` (boolean): FootageInterpretation#setRemovePullDown
  - `frameRate` (number): FootageInterpretation#setFrameRate (frames per second)
  - `inputLutId` (string): FootageInterpretation#setInputLUTID (a LUT id; "" takes the input LUT off)
  - `vrConform` (any): FootageInterpretation#setVrConform: a non-negative integer (the value getVrConform reads; 0 on non-VR footage, live b72), or a boolean sent as 1 / 0 (setVrConform takes a number: a boolean was Illegal Parameter type live)
  - `vrLayout` (integer): FootageInterpretation#setVrLayout (the value getVrLayout reads)
  - `vrHorzView` (number): FootageInterpretation#setVrHorzView (degrees)
  - `vrVertView` (number): FootageInterpretation#setVrVertView (degrees)
  - read back: every FootageInterpretation getter of a key given, on the item found again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): item.set_interpretation

### `item.set_offline`

*undo step*

CAUTION, like a removal: take a project item's media offline (ClipProjectItem#createSetOfflineAction(), in the request's one transaction). Every clip of it in every sequence shows Media Offline until the item is relinked (relink) or the step is undone (Edit > Undo). The media file itself is not touched. An item that is already offline, or a sequence, is refused.

  - `item` (string, required): Project item path ("bin/sub/name"), or a name that only one item has
  - read back: ClipProjectItem#isOffline (the item found again after the commit)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): item.set_offline

### `item.set_pixel_aspect_override`

*undo step*

Override a project item's pixel aspect ratio with numerator:denominator (ClipProjectItem#createSetOverridePixelAspectRatioAction(numerator, denominator), in the request's one transaction), e.g. 1:1 square, 2:1 anamorphic. Read back as the interpretation's pixel aspect ratio of the item found again. A sequence item is UNSUPPORTED.

  - `item` (string, required): Project item path ("bin/sub/name"), or a name that only one item has
  - `numerator` (integer, required)
  - `denominator` (integer, required)
  - read back: FootageInterpretation#getPixelAspectRatio = numerator / denominator (the item found again after the commit)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): item.set_pixel_aspect_override

### `item.set_scale_to_frame`

*undo step*

Turn on scale to frame size for a footage item (ClipProjectItem#createSetScaleToFrameSizeAction), in the request's one transaction: instances placed afterwards are scaled to the sequence frame. One-way (the typings have no Action that turns it off). Premiere has no getter for it, so verified says only that the item is still there; the Motion scale of an instance placed afterwards (query clip) shows it.

  - `item` (string, required): Footage item path, or a name that only one item has
  - read back: none for the setting itself (no getter): the item found again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): items: scale to frame (own)

### `item.info`

*read*

Everything readable about one project item or bin, getter by getter: entries [{name, api, status (ok / absent: no such getter on this build / unreadable / threw), value, label? (a constant's name), error?}]: path, kind (clip / bin), id, parent and parent bin, project, colour label (the item's own class and ProjectItem), and for a clip: content type, isSequence / isStill / isMulticam / isMerged / offline, media path, video frame rect, audio channel count and type, canProxy / hasProxy / proxy path, embedded and input LUT ids, originating project path, the sequence (a sequence item), and every FootageInterpretation getter (interpretation.*: alpha usage, field type, ignore / invert alpha, pixel aspect ratio, remove pulldown, frame rate, input LUT, VR conform / layout / horizontal and vertical view). bin is the item's bin path. Reads only.

  - `item` (string, required): Project item or bin path ("bin/sub/name"), or a name that only one item has

### `items.matching_path`

*read*

The project items whose media path matches `path` (ClipProjectItem#findItemsMatchingMediaPath(path, ignoreSubclips), called on `item`, default the first clip of the project tree that is not a sequence): entries [{path, kind, name, bin, mediaPath}] (path null for an item the project tree does not list). Reads only.

  - `path` (string, required): The media path (or the part of it) to match
  - `ignoreSubclips` (boolean): Leave subclips out (default false)
  - `item` (string): The clip item to call it on (path or unique name); default the first clip in the project tree that is not a sequence

### `project.storage`

*read*

The project's scratch disks and ingest setting, read only (ProjectSettings.getScratchDiskSettings / getIngestSettings): entries [{name, api, status, value, label?}], one per scratch disk folder type (ScratchDiskSettings#getScratchDiskPath(FOLDERTYPE_*): capture, videoPreview, audioPreview, autoSave, cclLibraries, capsuleMedia; label sameAsProject / myDocuments for those constants) and ingestEnabled (IngestSettings#getIsIngestEnabled). Changing them is not offered here (settings writes).

  - no params

## Metadata

Ops: `item.set_metadata_field`, `metadata.add_field`, `properties.clear_value`, `properties.set_value`. Reads: `item.c2pa`, `item.metadata`, `markers.details`, `project.unique_id`, `properties.value`.

### `item.set_metadata_field`

*undo step*

Write, add or take out ONE field of a project item's project metadata (schema project: Metadata.createSetProjectMetadataAction with the item's XML changed in that field and the field's local name as the changed field) or XMP (schema xmp: Metadata.createSetXMPMetadataAction with the XMP packet changed in that field), in the request's one transaction. field is prefix:name as the XML writes it (item.metadata lists them; for project a bare name means premierePrivateProjectMetaData:<name>). Text fields, attributes of rdf:Description and single-item rdf:Alt / Seq / Bag fields are written; a structured field is UNSUPPORTED. A field the item's XML lacks is NOT_FOUND unless insert: true (its prefix must be declared in the XML; a project field of your own must be in the project's schema first: metadata.add_field, in an earlier request). remove: true takes the field out of the XML. One op per item and schema in a request. The item is fetched again for the read-back.

  - `item` (string, required): The project item: bin/sub/name, or a name found anywhere (as insert_clip names items)
  - `schema` ("project" | "xmp", required)
  - `field` (string, required): prefix:name as the XML writes it, e.g. premierePrivateProjectMetaData:Column.PropertyText.Comment or dc:description
  - `value` (string): The new value (plain text: the op escapes it)
  - `insert` (boolean): Add the field when the item's XML lacks it (default false: NOT_FOUND)
  - `remove` (boolean): Take the field out of the XML instead of writing a value
  - one of: `value`, `remove`
  - read back: The field in Metadata.getProjectMetadata / getXMPMetadata of the item fetched again after the commit: present and value
  - live: passed live on Premiere 27.1 b72 (Dec 2026): metadata field (project)

### `metadata.add_field`

*direct*

Add a field of your own to the project's metadata schema (Metadata.addPropertyToProjectMetadataSchema(name, label, Metadata.METADATA_TYPE_*)): it becomes premierePrivateProjectMetaData:<name>, which item.set_metadata_field with insert: true can then write in a later request. A direct call, not an undo step and not in Edit > Undo: it runs after the transaction, the reply lists it under notUndoable, and the bridge has no way to take the field out of the schema again. Already in the schema (getProjectColumnsMetadata names it, as a whole word anywhere in its string: a name equal to an existing column's label or id counts as present): nothing is called.

  - `name` (string, required): Field name: a letter or _, then letters, digits, _ . -
  - `label` (string): Column label in the Project panel (default the name)
  - `type` ("text" | "integer" | "real" | "boolean"): Default text
  - read back: Metadata.getProjectColumnsMetadata names the field after the call (or, when it cannot be read, the call returned true)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): metadata.add_field

### `properties.clear_value`

*undo step*

Clear a custom property of the active sequence (Properties#createClearValueAction(key), in the request's one transaction). A key the sequence has no value for is NOT_FOUND; keys starting with AgentBridge. are refused.

  - `key` (string, required): 1-128 characters of A-Z a-z 0-9 _ . : -
  - read back: Properties#hasValue is false on the sequence's Properties fetched again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): properties set / clear

### `properties.set_value`

*undo step*

Set a custom property of the active sequence (Properties.getProperties(sequence)#createSetValueAction(key, value, Constants.PropertyType.PERSISTENT or NON_PERSISTENT), in the request's one transaction). Keys starting with AgentBridge. belong to the bridge and are refused.

  - `key` (string, required): 1-128 characters of A-Z a-z 0-9 _ . : -
  - `value` (string, required)
  - `persistent` (boolean): Saved with the project (default true)
  - read back: Properties#hasValue / getValue of the sequence's Properties fetched again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): properties set / clear

### `item.c2pa`

*read*

A project item's C2PA manifest (C2PAService.getManifest(its media file path, withValidation)): clip {ref, name, bin, available (false when this build has no C2PAService), withValidation, present, manifestLocation (0 none, 1 embedded, 2 side car, 4 cloud) and locationName, manifest (the JSON text, at most 200000 characters: length, truncated), format (json / xml / text), parsed (the manifest parsed, when it is JSON and not truncated), parseError, error}. An item without a media path is not looked up (error says so).

  - `item` (string, required): The project item: bin/sub/name, or a name found anywhere
  - `withValidation` (boolean): getManifest's second argument: validate the manifest too (default false)

### `item.metadata`

*read*

A project item's metadata in four entries (source project / xmp / columns / panel). project and xmp: Metadata.getProjectMetadata / getXMPMetadata of the item, the XML string (xml, at most 200000 characters: length, truncated), parsed (the tags balance), fieldCount and fields [{name, kind: text / attribute / alt / seq / bag / struct, value}] (the children and attributes of each top-level rdf:Description, at most 500), error. columns and panel: Metadata.getProjectColumnsMetadata (tried with the item, then the project, then no argument) / getProjectPanelMetadata (the project, then no argument), raw string (capped the same), format (json / xml / text), columns (the JSON list, else null), form (the argument form that answered). A getter this build lacks or that throws gives available false or error, never a failed read. clip: ref, name, bin.

  - `item` (string, required): The project item: bin/sub/name, or a name found anywhere

### `markers.details`

*read*

Every marker of a sequence (or, with item, of a project item: its clip markers, Markers.getMarkers(ClipProjectItem); the reply then has clip {ref, name, bin} instead of sequence) in start order, the markers read's fields (guid, name, comments, start, duration, end, type, colorIndex) plus color (Marker#getColor: {red, green, blue, alpha}, 0..1), target (getTarget) and url (getUrl); a value that cannot be read is null.

  - `sequence` (string): The sequence: its guid or exact name; default the active sequence
  - `item` (string): A project item instead of a sequence: bin/sub/name, or a name found anywhere

### `project.unique_id`

*read*

UniqueSerializeable#getUniqueID (through UniqueSerializeable.queryCast, else cast) of the project, the active sequence (when there is one) and the item given: entries [{object: project / sequence / item, name, available, uniqueId, form, error}]. Read-only.

  - `item` (string): A project item too: bin/sub/name, or a name found anywhere

### `properties.value`

*read*

One custom property of the active sequence (Properties.getProperties(sequence)): entries [{key, present (hasValue), value (getValue), asBool / asFloat / asInt (getValueAsBool / getValueAsFloat / getValueAsInt; null when absent or unreadable)}].

  - `key` (string, required): 1-128 characters of A-Z a-z 0-9 _ . : -

## Project

Ops: `item.new_adjustment_layer`, `item.new_color_matte`, `item.new_transparent_video`, `project.close`, `project.create`, `project.import_ae_comps`, `project.import_sequences`, `project.open`, `project.pause_growing`, `project.save_as`, `project.set_ingest`, `project.set_scratch_disks`. Reads: `project.color_settings`, `project.open_list`, `project.settings`, `project.views`.

### `item.new_adjustment_layer`

*undo step*

Make a new adjustment layer project item (ProjectActions.createAdjustmentLayerProjectItemAction(project), the argument list measured on 27.1 b72), in the request's one transaction (Edit > Undo takes it back). Premiere puts it in the root bin under its own localised name ("Adjustment Layer", "调整图层"): readBack.created names it. name and bin are UNSUPPORTED for now (the item exists only after the commit, and naming or moving it needs a second step apply_ops does not offer). One op that adds project items per request (the project tree before and after is its read-back).

  - `name` (string): UNSUPPORTED for now (refused, nothing changed): Premiere names the item
  - `bin` (string): UNSUPPORTED for now (refused, nothing changed): the item lands in the root bin
  - read back: the project tree (walkTree, item ids) after the commit: exactly one new clip item, its path and name
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: new items (adjustment layer, transparent video, colour matte)

### `item.new_color_matte`

*undo step*

Make a new colour matte project item (ProjectActions.createColorMatteProjectItemAction(project, ppro.Color), measured on 27.1 b72), in the request's one transaction. color: [r, g, b] or [r, g, b, a] each 0-1, or "#RRGGBB" / "#RRGGBBAA"; the channel scale ppro.Color takes is NOT measured (0-1 assumed) and no getter reads a matte's colour back, so only the new item is verified. Root bin, Premiere's own name; name and bin are UNSUPPORTED for now. One op that adds project items per request.

  - `color` (any, required): [r, g, b] / [r, g, b, a] each 0-1, or "#RRGGBB" / "#RRGGBBAA"
  - `name` (string): UNSUPPORTED for now (refused, nothing changed)
  - `bin` (string): UNSUPPORTED for now (refused, nothing changed)
  - read back: the project tree after the commit: exactly one new clip item (the colour itself has no getter)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: new items (adjustment layer, transparent video, colour matte)

### `item.new_transparent_video`

*undo step*

Make a new transparent video project item (ProjectActions.createTransparentVideoProjectItemAction(project), measured on 27.1 b72), in the request's one transaction. Root bin, Premiere's own name (readBack.created); name and bin are UNSUPPORTED for now, as for item.new_adjustment_layer. One op that adds project items per request.

  - `name` (string): UNSUPPORTED for now (refused, nothing changed)
  - `bin` (string): UNSUPPORTED for now (refused, nothing changed)
  - read back: the project tree after the commit: exactly one new clip item
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: new items (adjustment layer, transparent video, colour matte)

### `project.close`

*direct; caution: closes an open project; unsaved changes are lost unless save is true*

CAUTION, like a removal: close an open project (Project#close(CloseProjectOptions)). Unsaved changes are LOST unless save is true (Project#save first) or promptIfDirty lets Premiere ask. Every CloseProjectOptions setter is set, false unless asked: promptIfDirty, saveWorkspace, showCancelButton, isAppBeingPreparedToQuit. Refused: the only open project, the active project unless allowActive is true. A direct call, not an undo step and not in Edit > Undo; the reply lists it under notUndoable. project: its guid, path or name (project.open_list).

  - `project` (string, required): The open project to close: guid, path or name
  - `save` (boolean, default false): Project#save before closing
  - `promptIfDirty` (boolean, default false): CloseProjectOptions#setPromptIfDirty (a dialog someone must answer)
  - `saveWorkspace` (boolean, default false): CloseProjectOptions#setSaveWorkspace
  - `showCancelButton` (boolean, default false): CloseProjectOptions#setShowCancelButton
  - `isAppBeingPreparedToQuit` (boolean, default false): CloseProjectOptions#setIsAppBeingPreparedToQuit
  - `allowActive` (boolean, default false): Allow closing the active project
  - read back: Project.getOpenProjects after the call no longer lists the project's guid
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: create, save as, close (own files)

### `project.create`

*direct*

Create a new, empty project file (Project.createProject(path)). A direct call, not an undo step; the reply lists it under notUndoable. path must not exist yet (any file or folder there is refused) and its folder must. open false (default): if Premiere makes the new project active, the previous one is brought back to the front (Project.open on the open project, every dialog off); the new project stays open in the background (project.close closes it). open true: the new project is made the active one. readBack.active says which project is active now. Refused when the panel cannot check files.

  - `path` (string, required): The new .prproj (must not exist; its folder must)
  - `open` (boolean, default false): Leave the new project as the active one (default false: the previous one stays active)
  - read back: Project.getOpenProjects after the call: a project at that path is open, and the active one is the one asked for
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: create, save as, close (own files)

### `project.import_ae_comps`

*direct; off in a release panel: not run live yet: it needs an After Effects project*

Import After Effects compositions through Dynamic Link (Project#importAEComps(aepPath, comps, bin), or #importAllAEComps(aepPath, bin) without comps) into `bin` (default the root). A direct call, not an undo step and not in Edit > Undo; the reply lists it under notUndoable. Refused before anything changes: a file that does not exist (NOT_FOUND), After Effects not installed (Utils.isAEInstalled false), a bin that does not exist, a panel that cannot check files. One op that adds project items per request.

  - `aepPath` (string, required): The After Effects project (an existing local file)
  - `comps` (array of string): Composition names; default every composition
  - `bin` (string): Bin path to import into; default the root
  - read back: the project tree after the call: at least one new clip item per composition asked (one for all) in that bin
  - live: pending live: project: import AE comps

### `project.import_sequences`

*direct*

Import sequences from another .prproj into the active project (Project#importSequences(projectPath, sequenceGuids)). A direct call, not an undo step and not in Edit > Undo: it runs after the request's transaction and the reply lists it under notUndoable (sequence.delete removes what came in). The source file is only read. sequences are guids; a name is looked up only when the source project is open in this Premiere (nothing is opened to look). Refused before anything changes: the active project's own file, a file that does not exist (NOT_FOUND), a file Premiere says is not a project, a panel that cannot check files. If Premiere switches the active sequence, it is switched back. Read back: the new sequences (by guid), the sequence count, guids that two sequences now share, new project items.

  - `projectPath` (string, required): The .prproj to import from (an existing local file; never the active project's own)
  - `sequences` (array of string, required): Sequence guids (or names, when that project is open in this Premiere)
  - read back: Project#getSequences after the call: one new guid per sequence asked, the count up by as many, no guid shared
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: import sequences from a copy

### `project.open`

*direct*

Open a Premiere project file that is not open yet (Project.open(path, OpenProjectOptions)) with every dialog off (convert, locate file, warning, resolve fonts) and no recent-list entry (setAddToMRUList false); readBack.options is what the options object read back. The project that was active is brought back to the front afterwards (keepActive, default true; activeChangedByPremiere / activeRestored say what happened). A direct call, not an undo step: it runs after the request's transaction and the reply lists it under notUndoable. Refused: a file that is not there or not a project, a project that is open already. Close it with project.close.

  - `path` (string, required): The .prproj to open
  - `keepActive` (boolean, default true): Bring the project that was active back to the front (default true)
  - read back: Project.getOpenProjects lists the file (its guid), and the active project is the one before (keepActive) or the opened one
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: open, save, close

### `project.pause_growing`

*direct*

Pause or resume growing-file monitoring of the active project (Project#pauseGrowing(pause)). A direct call, not an undo step; the reply lists it under notUndoable. No getter reads the state back: verified is the call's own answer (true).

  - `pause` (boolean, required): true pauses growing files, false resumes them
  - read back: the value Project#pauseGrowing returned (no getter exists)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: pause growing

### `project.save_as`

*direct; caution: Premiere then works on the new file: later saves go there, not to the old one*

Save an open project under a new file (Project#saveAs(path)). CAUTION: Premiere then works on the NEW file: that open project's path changes to `path`, and later saves go there, not to the old file (which stays as it was last saved). A direct call, not an undo step; the reply lists it under notUndoable. project: its guid, path or name, always named (the active one too). Refused: an existing file unless overwrite is true, the file of any open project (never saved over, overwrite or not), a folder, a folder that does not exist, a panel that cannot check files.

  - `path` (string, required): The new .prproj
  - `project` (string, required): The open project: guid, path or name (project.open_list); always named, the active one too
  - `overwrite` (boolean, default false): Replace an existing file at path (never an open project's file)
  - read back: the project (found again by guid among the open projects) now has that path
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: create, save as, close (own files)

### `project.set_ingest`

*undo step*

Turn the active project's ingest setting on or off (ProjectSettings.getIngestSettings, IngestSettings#setIngestEnabled, ProjectSettings.createSetIngestSettingsAction(project, settings)), in the request's one transaction. The ingest preset itself is not reachable over UXP. Read back through getIsIngestEnabled.

  - `enabled` (boolean, required)
  - read back: IngestSettings#getIsIngestEnabled of settings fetched again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: ingest setting (restored)

### `project.set_scratch_disks`

*undo step*

Change the active project's scratch disks (ProjectSettings.getScratchDiskSettings, ScratchDiskSettings#setScratchDiskPath(FOLDERTYPE_*, value) for each key given, ProjectSettings.createSetScratchDiskSettingsAction(project, settings)), in the request's one transaction. A value is sameAsProject, myDocuments (the FOLDER_* constants) or an existing folder (whether Premiere takes a folder path is NOT measured: a key it ignores makes verified false and is named in readBack.ignored).

  - `capture` (string): sameAsProject, myDocuments or a folder
  - `videoPreview` (string): sameAsProject, myDocuments or a folder
  - `audioPreview` (string): sameAsProject, myDocuments or a folder
  - `autoSave` (string): sameAsProject, myDocuments or a folder
  - `cclLibraries` (string): sameAsProject, myDocuments or a folder
  - `capsuleMedia` (string): sameAsProject, myDocuments or a folder
  - one of: `capture`, `videoPreview`, `audioPreview`, `autoSave`, `cclLibraries`, `capsuleMedia`
  - read back: ScratchDiskSettings#getScratchDiskPath of each key given, on settings fetched again after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): project: scratch disks (restored)

### `project.color_settings`

*read*

The active project's colour settings (Project#getColorSettings), getter by getter: entries [{name, api, status (ok / absent / unreadable / threw), value, error?}]: graphicsWhiteLuminance, supportedGraphicsWhiteLuminances (documented), then any other get / is / has method the object has (api says "found on the object"). Reads only.

  - no params

### `project.open_list`

*read*

The projects open in this Premiere (Project.getOpenProjects): entries [{name, path, guid, isActive}]. Paths only, never the files' contents. Reads only.

  - no params

### `project.settings`

*read*

Project-level settings, getter by getter: entries [{name, api, status, value, label?, error?}]: isProject (Project.isProject on the active project's path), getProject (Project.getProject on its guid), insertionBin (Project#getInsertionBin: {name}), getSequence (Project#getSequence on the active sequence's guid: {name, guid, sameAsActive}), production (PRProduction.getActiveProduction: null when the project is not in a production) and, in a production, production.scratch.* (its scratch disks), project.scratch.* (ProjectSettings.getScratchDiskSettings: capture, videoPreview, audioPreview, autoSave, cclLibraries, capsuleMedia; label sameAsProject / myDocuments) and project.ingestEnabled. Reads only.

  - no params

### `project.views`

*read*

The Project panel views (ProjectUtils.getProjectViewIds): entries [{viewId, status, project {name, path, guid}, isActive, selection [{name, kind (clip / sequence / bin / other), path (the item's path in the active project, else null)}], selectionCount, error?}] (getProjectFromViewId, getSelectionFromViewId), and selection {status, api, items, count}: the active project's selection through ProjectUtils.getSelection(project) (ProjectItemSelection#getItems). Reads only; the selection cannot be set over UXP.

  - no params

## Sequences

Ops: `scene.detect_edits`, `sequence.close`, `sequence.create`, `sequence.create_from_media`, `sequence.delete`, `sequence.open`, `sequence.set_frame_size`, `sequence.set_settings`, `sequence.set_zero_point`, `sequence.subsequence`, `workarea.set`. Reads: `sequence.settings`, `workarea`.

### `scene.detect_edits`

*direct; off in a release panel: SequenceUtils#performSceneEditDetectionOnSelection returned true but changed nothing on b72*

Scene Edit Detection on the clips selected in the active sequence's Timeline (SequenceUtils.performSceneEditDetectionOnSelection(operation, selection), signature from Adobe's docs): markers adds clip markers at the detected cuts, cuts razors the clips there, subclips makes subclips. A direct call, not an undo step (runs after the request's transaction). Nothing selected is PRECONDITION_FAILED (select_items first). The call starts the detection and returns: Premiere may add the markers / cuts / subclips later, in the background (27.1 b72: true, no marker yet when it returned), or find no cut; verified means the call returned true. The readBack counts sequence markers, timeline clips and project items before and right after the call; read them again later (list_markers) for the result.

  - `operation` ("markers" | "cuts" | "subclips"): What to do at each detected cut (default markers)
  - read back: the call's result; sequence markers, timeline clips and project items counted before and after
  - live: pending live: sequences: scene edit detection on a clone

### `sequence.close`

*direct*

Close a sequence's Timeline tab (Project#closeSequence). It stays in the project. Closing the active sequence makes Premiere activate another open one (or none): the readBack names it. A direct Project call, not an undo step.

  - `sequence` (string, required): The sequence: its guid or exact name (list_sequences)
  - read back: the call's result, Project#getSequences (still there) and Project#getActiveSequence (no longer this one)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: create, open, close, delete

### `sequence.create`

*direct*

Create an empty sequence (Project#createSequence, or Project#createSequenceWithPresetPath with presetPath). A direct Project call, not an undo step; it runs after the request's transaction, so ops of the same request cannot configure it. A sequence name already in the project is refused. Should Premiere make the new sequence active, the previous active sequence is made active again and the readBack says so (activeChangedByPremiere, activeRestored).

  - `name` (string, required)
  - `presetPath` (string): A .sqpreset file; default Premiere's default preset
  - read back: Project#getSequences before and after (exactly one new guid, with that name) and Project#getActiveSequence
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: create, open, close, delete

### `sequence.create_from_media`

*direct*

Create a sequence from project items, like New Sequence From Clip (Project#createSequenceFromMedia(name, items, bin)). items: item refs as query bins names them ("bin/sub/name", or a name found anywhere). A direct Project call, not an undo step (runs after the request's transaction). A sequence name already in the project is refused; a new active sequence is switched back as for sequence.create.

  - `name` (string, required)
  - `items` (array of string, required): Project item refs: "bin/name" or a name
  - `bin` (string): Bin path for the new sequence; default Premiere's choice
  - read back: Project#getSequences before and after, Project#getActiveSequence, and the project tree (the new sequence's bin when bin is given)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: create from media

### `sequence.delete`

*direct; caution: deletes a sequence; Edit > Undo does not bring it back*

Delete a sequence from the project (Project#deleteSequence: no dialog). A direct Project call, NOT an undo step: Edit > Undo does not bring it back. The active sequence is refused (PRECONDITION_FAILED): make another one active first. The MCP server asks for confirmation.

  - `sequence` (string, required): The sequence: its guid or exact name (list_sequences)
  - read back: Project#getSequences afterwards (the guid is gone)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: create, open, close, delete

### `sequence.open`

*direct*

Open a sequence in the Timeline (Project#openSequence): it becomes the active sequence. A direct Project call, not an undo step. A request pinned to the previous sequence (guard) is refused until that one is active again (set_active_sequence).

  - `sequence` (string, required): The sequence: its guid or exact name (list_sequences)
  - read back: the call's result and Project#getActiveSequence (the opened sequence)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: create, open, close, delete

### `sequence.set_frame_size`

*undo step*

Change a sequence's frame size (width x height, even pixels): one SequenceSettings from Sequence#getSettings, a new ppro.RectF set with setVideoFrameRect, Sequence#createSetSettingsAction (the recipe measured on 27.1 b72; editing the RectF getVideoFrameRect returns does not work). Works on any sequence of the project, active or not. Odd or zero sizes are BAD_PARAMS. Shares its conflict key with sequence.set_settings: one settings change per sequence per request.

  - `width` (integer, required): Frame width in pixels, even, > 0
  - `height` (integer, required): Frame height in pixels, even, > 0
  - `sequence` (string): The sequence: its guid or exact name (list_sequences); default the active sequence
  - read back: Sequence#getFrameSize of the sequence fetched again by guid after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: frame size and zero point on a clone

### `sequence.set_settings`

*undo step*

Change sequence settings in one SequenceSettings and one Sequence#createSetSettingsAction: each given key calls its setter (frameRate -> setVideoFrameRate(FrameRate.createWithValue(fps)), pixelAspect -> setVideoPixelAspectRatio(SequenceSettings.PAR_<name>), fieldType / videoDisplayFormat / audioDisplayFormat -> the Constants value of that name, audioSampleRate -> setAudioSampleRate(FrameRate.createWithValue(Hz)), previewFrameSize -> a new RectF, the rest as given; previewFileFormat is set before previewCodec, as a codec belongs to a preview file format: give both to change format and codec). The setters are untested live (signatures from Adobe's docs): each key is read back on its own, and a key Premiere ignored or that cannot be read makes verified false with the key named (readBack.ignored / readBack.unreadable). Frame size: sequence.set_frame_size. Audio channel type / count have no setter. Shares its conflict key with sequence.set_frame_size.

  - `frameRate` (number): Video frame rate in frames per second (59.94 is 60000/1001: give 59.94005994005994)
  - `pixelAspect` ("SQUARE" | "DVNTSC" | "DVNTSCWide" | "DVPAL" | "DVPALWide" | "Anamorphic" | "DVCProHD" | "HDAnamorphic1080"): Pixel aspect ratio by its Premiere name (SQUARE = 1:1)
  - `fieldType` ("PROGRESSIVE" | "UPPER_FIRST" | "LOWER_FIRST")
  - `videoDisplayFormat` ("FPS_23_976" | "FPS_25" | "FPS_29_97" | "FPS_29_97_NON_DROP" | "FRAMES" | "FEET_FRAME_16mm" | "FEET_FRAME_35mm"): Video time display format
  - `audioSampleRate` (number): Audio sample rate in Hz
  - `audioDisplayFormat` ("SAMPLE_RATE" | "MILLISECONDS")
  - `editingMode` (string): Editing mode id, as sequence.settings reads it
  - `maxRenderQuality` (boolean)
  - `maximumBitDepth` (boolean)
  - `compositeInLinearColor` (boolean)
  - `previewCodec` (any): Preview codec, as sequence.settings reads it (a number or a string)
  - `previewFileFormat` (any): Preview file format, as sequence.settings reads it (a number or a string)
  - `previewFrameSize` (object): Preview frame size
  - `sequence` (string): The sequence: its guid or exact name (list_sequences); default the active sequence
  - one of: `frameRate`, `pixelAspect`, `fieldType`, `videoDisplayFormat`, `audioSampleRate`, `audioDisplayFormat`, `editingMode`, `maxRenderQuality`, `maximumBitDepth`, `compositeInLinearColor`, `previewCodec`, `previewFileFormat`, `previewFrameSize`
  - read back: each given key through its SequenceSettings getter, on settings fetched again (sequence by guid) after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: settings setters on a clone

### `sequence.set_zero_point`

*undo step*

Set a sequence's zero point (its starting timecode) with Sequence#createSetZeroPointAction, on that sequence's frame grid. Any sequence of the project, active or not.

  - `seconds` (number, required): The zero point in seconds (3600 = 01:00:00:00)
  - `sequence` (string): The sequence: its guid or exact name (list_sequences); default the active sequence
  - read back: Sequence#getZeroPoint of the sequence fetched again by guid after the commit
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: frame size and zero point on a clone

### `sequence.subsequence`

*direct*

A new sequence from a sequence's in / out range (Sequence#createSubsequence(ignoreTrackTargeting)), as Premiere's Make Subsequence. createSubsequence is not an Action, so this is a direct call, not an undo step, run after the request's transaction: a sequence.set_in_out earlier in the same request sets the range first (active sequence). fromSeconds / toSeconds, when given, must be the in / out points at that moment (within half a frame), else PRECONDITION_FAILED; unset in / out points are refused too. A new active sequence is switched back as for sequence.create.

  - `fromSeconds` (number): Expected in point (s)
  - `toSeconds` (number): Expected out point (s)
  - `ignoreTrackTargeting` (boolean): Take every track, not only the targeted ones (default false)
  - `sequence` (string): The sequence: its guid or exact name (list_sequences); default the active sequence
  - read back: Sequence#getInPoint / getOutPoint before the call, Project#getSequences before and after (one new guid), Project#getActiveSequence
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: subsequence on a clone

### `workarea.set`

*direct*

Set a sequence's work area on that sequence's frame grid: both ends (WorkAreaUtils.setWorkAreaInOutPoints), or one end only, the other kept (inSeconds alone: setWorkAreaInPoint; outSeconds alone: setWorkAreaOutPoint; after.method and readBack.method name the call). An end that would fall before the other is refused. A direct call, not an undo step (Premiere has no Action for it): it runs after the request's transaction and the reply lists it under notUndoable.

  - `inSeconds` (number)
  - `outSeconds` (number)
  - `sequence` (string): The sequence: its guid or exact name (list_sequences); default the active sequence
  - one of: `inSeconds`, `outSeconds`
  - read back: WorkAreaUtils.getWorkAreaInPoint / getWorkAreaOutPoint on the sequence fetched again by guid
  - live: passed live on Premiere 27.1 b72 (Dec 2026): sequences: work area on a clone

### `sequence.settings`

*read*

A sequence's settings, every SequenceSettings getter read field by field (they are host objects that JSON shows as {}): entries [{name, api, status (ok / absent: no such getter on this build / unreadable: no readable field / threw), value, label (the constant's name, for enums)}], plus the sequence's zero point, video / audio time display formats and isDoneAnalyzingForVideoEffects; frameSize (Sequence#getFrameSize), timebase (ticks per frame) and fps.

  - `sequence` (string): The sequence: its guid or exact name (list_sequences); default the active sequence

### `workarea`

*read*

A sequence's work area: inPoint / outPoint in seconds (WorkAreaUtils.getWorkAreaInPoint / getWorkAreaOutPoint).

  - `sequence` (string): The sequence: its guid or exact name (list_sequences); default the active sequence

## Tracks

Ops: `track.set_locked`, `track.set_muted`, `track.set_name`, `track.set_targeted`. Reads: `captions.items`, `clips.flags`, `tracks.state`.

### `track.set_locked`

*undo step*

Lock or unlock a video, audio or caption track (VideoTrack / AudioTrack / CaptionTrack#createSetLockedAction, in the request's one transaction). The track is read again after the commit: a track object from before a transaction is no longer valid after it.

  - `track` (string, required): Track label: V1, V2, ..., A1, A2, ... or C1, C2, ... (caption tracks)
  - `locked` (boolean, required)
  - read back: VideoTrack / AudioTrack / CaptionTrack#locked (the track fetched again after the commit)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): track.set_locked

### `track.set_muted`

*direct*

Mute or unmute a video, audio or caption track (Track#setMute). A direct call, not an undo step and not in Edit > Undo: Premiere offers no Action for it, so it runs after the transaction (on the track fetched again) and the reply lists it under notUndoable.

  - `track` (string, required): Track label: V1, V2, ..., A1, A2, ... or C1, C2, ... (caption tracks)
  - `muted` (boolean, required)
  - read back: VideoTrack / AudioTrack / CaptionTrack#isMuted (the track fetched again after the call)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): track.set_muted

### `track.set_name`

*undo step*

Rename an audio or caption track (AudioTrack / CaptionTrack#createSetNameAction, in the request's one transaction). Video tracks: track.rename (a video label here is BAD_PARAMS).

  - `track` (string, required): Track label: A1, A2, ... or C1, C2, ... (caption tracks)
  - `name` (string, required)
  - read back: AudioTrack / CaptionTrack#name (the track fetched again after the commit)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): track.set_name (audio)

### `track.set_targeted`

*undo step*

Target or untarget a video, audio or caption track (VideoTrack / AudioTrack / CaptionTrack#createSetTargetedAction, in the request's one transaction). The track is read again after the commit.

  - `track` (string, required): Track label: V1, V2, ..., A1, A2, ... or C1, C2, ... (caption tracks)
  - `targeted` (boolean, required)
  - read back: VideoTrack / AudioTrack / CaptionTrack#isTargeted (the track fetched again after the commit)
  - live: passed live on Premiere 27.1 b72 (Dec 2026): track.set_targeted

### `captions.items`

*read*

The items on one caption track, in start order: index, start, end, duration (sequence seconds; CaptionDataClipTrackItem#getStartTime / getEndTime / getDuration). A caption track the sequence does not have is NOT_FOUND.

  - `track` (string, required): Caption track label: C1, C2, ...

### `clips.flags`

*read*

Per clip on a video or audio track (default every one), in start order: name, start, end, selected (getIsSelected), trackIndex (getTrackIndex), mediaType / mediaTypeName (getMediaType, as tracks.state gives them), adjustmentLayer (isAdjustmentLayer), speedReversed (isSpeedReversed); optionally only those under atSeconds or touching [fromSeconds, toSeconds]. A flag that cannot be read is null.

  - `track` (string): One track label: V1, V2, ... or A1, A2, ... (default every video and audio track)
  - `atSeconds` (number)
  - `fromSeconds` (number)
  - `toSeconds` (number)

### `tracks.state`

*read*

Every video, audio and caption track of the active sequence, in that order: label (V1 / A1 / C1 ...), kind, index, trackIndex (Track#getIndex), name, locked, targeted, muted, id, mediaType (the Guid Track#getMediaType gives, as a string), mediaTypeName (VIDEO / AUDIO / DATA when it is one of Constants.MediaType, else null), clipCount (clips, or caption items). A flag that cannot be read is null.

  - no params
