# After Effects (`ae`)

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, failures and guards);
this file holds the detail for the `ae` command. Every op and read with its params: `manual/ae-reference.md`
(generated; search it for the op's heading, do not read it whole).

Measured on After Effects (Beta) 27.1 build 71, the first with the UXP API this needs. After Effects has a plugin of
its own (`plugin_ae/`) and shares the broker with Premiere; each app has its own queue. No ExtendScript, no `eval`.

## Before anything else

1. `python ppro.py ae ping`: the app's version and `project.file` (null: never saved). `NO_PANEL`: After Effects is not
   open or its plugin is not loaded. The bridge loads it when the setup window's "Connect After Effects too" switch is
   on (`python -m ppro_bridge.doctor --after-effects on`, with the user's OK, then the bridge has to be started
   again), or when it was started with `start_bridge_ae.bat`; it needs the UXP Developer Tool, as the Premiere panel does.
   Proved with a UXP Developer Tool the user had open; the broker starting its own for After Effects is not tested yet,
   so if nothing loads, ask the user to open the tool.
2. `python ppro.py ae inspect`: the project's items with their ids; `--params '{"comp": "Main"}'`: that comp's layers,
   top first. Address things by id from here on: names repeat and indexes move.
3. Write to a project the user works in only when they ask. `--project NAME` or `--project-prefix PAB_TEST` makes After
   Effects refuse when another project is open.

## Commands

| Command | Does |
|---|---|
| `ae query --what layer --params '{"layerId": 12}'` | One read: `comp`, `layer`, `text`, `properties`, `property`, `effects`, `masks`, `markers`, `render_queue`, `fonts`, `selection`, ... |
| `ae apply_ops --json ops.json --dry-run`, then without `--dry-run` | Writes, in one undo step, each read back |
| `ae frame --params '{"compId": 1, "atSeconds": 2, "outputPath": "<folder>/f.png"}'` | One frame as a PNG (a full path): look at it after a visible change |
| `ae save_project --confirm-caution` | Save; `--params '{"path": "..."}'` saves under a new name, and the new file is then the open project |
| `ae render --params '{"items": [3]}' --confirm-caution` | Start rendering (does not wait); `ae query --what render_status` follows it |
| `ae render_pause`, `ae render_stop` | For the render under way (both `--confirm-caution`) |
| `ae purge --params '{"target": "IMAGE_CACHES"}' --confirm-caution` | Free memory; `UNDO_CACHES` and `ALL_CACHES` also empty Edit > Undo |

## `apply_ops`

```json
[{"op": "comp.create", "name": "Title", "width": 1080, "height": 1920, "durationSeconds": 5, "frameRate": 25, "as": "c"},
 {"op": "layer.add_null", "compRef": "c", "name": "Rig", "as": "rig"},
 {"op": "layer.add_text", "compRef": "c", "text": "Hello", "as": "t"},
 {"op": "layer.set_parent", "layerRef": "t", "parentRef": "rig"},
 {"op": "property.set_values_at_times", "layerRef": "t", "property": ["ADBE Transform Group", "ADBE Opacity"],
  "times": [0, 0.5], "values": [0, 100]}]
```

- Ops run in order inside one undo group; each sees the project as the ops before it left it, and is read back right
  after it runs (`results[i].readBack`, `verified`).
- Handles: `"as": "name"` on an op that makes a comp, a layer or an item, then `layerRef`, `compRef`, `itemRef`, ... in
  a later op of the same request in place of the id. `layer.split` hands back the second half, `layer.precompose` the
  new comp; `layer.precompose` takes `layerRefs`, a list. The reply's `handles` gives the ids for the next request.
- Properties are addressed by a path from the layer: matchNames (best: the same in every language), display names or
  1-based indexes. `ae query --what properties` lists them.
- `--dry-run` checks every op against the project as it is. An op on something an earlier op makes is marked
  `deferred`: it is checked when it runs.
- Caution ops (`project.set`, `property.set_expression`, `project.replace_font`, the project-wide clean-ups) need
  `--confirm-caution`: ask the user first. Over MCP, these and ops that remove something run dry until `confirm: true`;
  the caution actions (`save_project`, `render`, ...) are refused until then.

## When something fails

- Refused before anything ran: the code says why (`BAD_PARAMS`, `NOT_FOUND`, `PRECONDITION_FAILED`) and the project is
  as it was.
- `TRANSACTION_FAILED` with outcome `partial`: the ops before `data.failedAt` did run. Their read-backs are in
  `data.results`; Edit > Undo takes them back in one step. Do not send the whole request again: undo first, or send
  only the ops that are missing.
- `VERIFY_FAILED`: everything ran, and at least one value reads back different. Read `data.results`.
- `WRITE_LIMIT`: the broker's runaway guard (300 writes a minute). Put more ops into one request. `ae render_stop` is
  never held back by it.
- No answer, and After Effects shows a dialog: the user has to answer it. The bridge cannot.

## Rendering

1. `rq.add` the comp, then on that item `om.apply_template`, `om.set_file`, `rq.set {"render": true}`, all in one request.
   Template names are in After Effects' language: take them from `ae query --what render_queue`.
2. `ae render` starts every QUEUED item, the user's too, so `items` must name exactly the QUEUED ones; leave one out
   with `rq.set {"render": false}`. It refuses an output file that exists.
3. Poll `ae query --what render_status`: `running`, then `done`, `stopped` or `failed`.
4. `ae render_stop` answers once After Effects has stopped, and leaves a partial file. The item ends USER_STOPPED, or
   goes back to QUEUED when it had only just started; then the next `ae render` includes it. A rendered or stopped item
   cannot be changed: `rq.duplicate` it.

## Measured behaviour worth knowing

- `ae frame` keeps the comp's transparency: white text over no background looks like a blank PNG on a white viewer.
- A line break in text reads back as `\r`.
- Making a key roving moves it in time at once (1 s became 1.084 s): read the keys again before using a time.
- `property.set_dropdown_items` replaces the Dropdown Menu Control with an effect of another matchName; find it again
  by name or index.
- Essential Graphics: `property.add_to_mogrt` and `comp.set_mogrt_control_name` build a template's controls. The user
  exports the .mogrt by hand: the API call for it made no file. Opening the panel is not offered: it once put up a
  modal error dialog.
- Playback is not offered: starting and stopping a preview over the API crashed After Effects 27.1 five
  times in 86 on a 12-layer comp. Look at frames (`ae frame`), or ask the user to press Space.
- When `project.file` reads empty on a project that was saved, After Effects is probably crashing: it puts up "you will
  have a chance to save your project" and quits once that is answered. Tell the user; do not go on working.

Not offered: opening, creating or closing projects, quitting, menu commands by id, writing preferences, XMP writes, the
Media Encoder queue, 3D materials and parametric meshes. `tests/live/ae_coverage.json` gives the
reason for each API member left out.
