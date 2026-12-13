# After Effects ops and reads reference (generated)

Part of the ppro-bridge manual. Start at `SKILL.md`; `manual/after-effects.md` explains the `ae` command; this file lists every op of
`ae apply_ops` and every read of `ae query`, one category per section, generated from `ppro_bridge/actions_ae.json` by
`scripts/build_ops_reference.py` (do not edit it by hand).

How to read an entry:
- Every op runs inside the request's one undo group: Edit > Undo takes the whole request back.
- **caution**: the CLI refuses it unless `--confirm-caution` (ask the user first; `--dry-run` needs none); the MCP
  server asks. **removes**: the MCP server runs a dry run first.
- Handles: beside each id param there is a ref param for what an earlier op of the same request made (`layerId` /
  `layerRef`, `compId` / `compRef`, `itemId` / `itemRef`, `parentId` / `parentRef`, `matteId` / `matteRef`, `toCompId` /
  `toCompRef`, `folderId` / `folderRef`, `parentFolderId` / `parentFolderRef`, `layerIds` / `layerRefs`). The entries
  leave the ref params out.
- "the layer": `layerId` (stable; prefer it), or `compId` / `comp` (a name only one item has) with `layer` (1-based
  index) or `layerName` (a name only one layer has). "the comp": `compId` or `comp`.
- **live**: the run of `tests/live/ae_live.py` that proved it.

## Comps

Ops: `comp.create`, `comp.duplicate`, `comp.set`. Reads: `comp`.

### `comp.create`

A new composition in the project's root folder (ItemCollection#addComp).

  - `name` (string, required): The new comp's name
  - `width` (integer, required)
  - `height` (integer, required)
  - `pixelAspect` (number, default 1)
  - `durationSeconds` (number, required)
  - `frameRate` (number, required)
  - read back: a comp with that name that was not there before: id, size, duration, frame rate
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `comp.duplicate`

Duplicate a composition (CompItem#duplicate).

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `name` (string)
  - read back: the new comp (another id)
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `comp.set`

Set a composition's settings; enum-free (renderer: one of the comp's renderers).

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `props` (object, required)
    - `name` (string)
    - `comment` (string)
    - `label` (integer)
    - `selected` (boolean)
    - `width` (integer)
    - `height` (integer)
    - `pixelAspect` (number)
    - `duration` (number)
    - `frameRate` (number)
    - `bgColor` (array of number)
    - `displayStartTime` (number)
    - `displayStartFrame` (integer)
    - `dropFrame` (boolean)
    - `draft3d` (boolean)
    - `frameBlending` (boolean)
    - `hideShyLayers` (boolean)
    - `motionBlur` (boolean)
    - `motionBlurAdaptiveSampleLimit` (integer)
    - `motionBlurSamplesPerFrame` (integer)
    - `motionGraphicsTemplateName` (string)
    - `preserveNestedFrameRate` (boolean)
    - `preserveNestedResolution` (boolean)
    - `renderer` (string)
    - `resolutionFactor` (array of integer)
    - `shutterAngle` (number)
    - `shutterPhase` (number)
    - `time` (number): The current-time indicator
    - `workAreaStart` (number)
    - `workAreaDuration` (number)
    - `useProxy` (boolean)
  - read back: every setting given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `comp` (read)

A composition's settings, its renderers, and whether it has audio / video or missing footage.

  - `itemId` (integer, required): The item's id (ae inspect lists them)

## Effects

Ops: `mask.add`, `mask.set`, `property.add`, `property.duplicate`, `property.move_to`, `property.remove`, `shape.set_path`. Reads: `effects`, `masks`.

### `mask.add`

Draw a mask on a layer from vertices (and tangents), with its mode, name and inversion.

  - the layer
  - `vertices` (array of array of number, required)
  - `inTangents` (array of array of number)
  - `outTangents` (array of array of number)
  - `closed` (boolean, default true)
  - `mode` ("ADD" | "DARKEN" | "DIFFERENCE" | "INTERSECT" | "LIGHTEN" | "NONE" | "SUBTRACT")
  - `name` (string)
  - `inverted` (boolean)
  - read back: the mask's shape and settings
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `mask.set`

Set a mask's mode, inversion, feather falloff, motion blur, colour, lock, RotoBezier, name.

  - the layer
  - `mask` (any, required): 1-based index or name
  - `props` (object, required)
    - `name` (string)
    - `color` (array of number)
    - `inverted` (boolean)
    - `locked` (boolean)
    - `rotoBezier` (boolean)
    - `selected` (boolean)
    - `maskMode` ("ADD" | "DARKEN" | "DIFFERENCE" | "INTERSECT" | "LIGHTEN" | "NONE" | "SUBTRACT")
    - `maskMotionBlur` ("OFF" | "ON" | "SAME_AS_LAYER")
    - `maskFeatherFalloff` ("FFO_LINEAR" | "FFO_SMOOTH")
  - read back: every setting given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.add`

Add a child to an indexed group by matchName (PropertyGroup#addProperty, checked with canAddProperty): an effect under ["ADBE Effect Parade"] (e.g. "ADBE Gaussian Blur 2"; ae query effects lists them), a shape group under the shape layer's contents, a text animator, ...

  - the layer
  - `group` (array of any): Path of the group from the layer; [] or absent = the layer
  - `matchName` (string, required)
  - `name` (string)
  - read back: the new child's matchName (and name)
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.duplicate`

Duplicate an effect, mask or shape group (PropertyBase#duplicate).

  - the layer
  - `property` (array of any, required): Path from the layer
  - read back: the copy's matchName
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.move_to`

Move an effect, mask or shape group to another 1-based index in its group (PropertyBase#moveTo).

  - the layer
  - `property` (array of any, required): Path from the layer
  - `index` (integer, required)
  - read back: its index
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.remove`

*removes*

Remove an effect, mask, shape group or other removable property (PropertyBase#remove).

  - the layer
  - `property` (array of any, required): Path from the layer
  - read back: one sibling fewer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `shape.set_path`

Set a path property (a mask's "ADBE Mask Shape", a shape's "ADBE Vector Shape") from vertices and tangents; with atSeconds, a key there.

  - the layer
  - `property` (array of any, required): Path to the path property
  - `vertices` (array of array of number, required)
  - `inTangents` (array of array of number)
  - `outTangents` (array of array of number)
  - `closed` (boolean, default true)
  - `atSeconds` (number)
  - read back: the path's vertices and closed
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `effects` (read)

The effects installed in After Effects (app.effects): display name, matchName, category; contains filters on any of them.

  - `contains` (string)
  - `max` (integer, default 500)

### `masks` (read)

A layer's masks: index, name, mode, inversion, feather falloff, motion blur, colour, lock, and the shape's vertices.

  - the layer

## Layers

Ops: `layer.add_box_text`, `layer.add_camera`, `layer.add_item`, `layer.add_light`, `layer.add_null`, `layer.add_shape`, `layer.add_solid`, `layer.add_text`, `layer.add_vertical_box_text`, `layer.add_vertical_text`, `layer.apply_preset`, `layer.copy_to_comp`, `layer.duplicate`, `layer.move`, `layer.precompose`, `layer.remove`, `layer.replace_source`, `layer.set`, `layer.set_parent`, `layer.set_track_matte`, `layer.split`. Reads: `layer`, `layer_geometry`.

### `layer.add_box_text`

A paragraph (box) text layer (LayerCollection#addBoxText).

  - the comp
  - `size` (array of number, required): [width, height] of the box
  - `text` (string, default "")
  - `name` (string): The new layer's name
  - read back: the new layer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_camera`

A camera layer (LayerCollection#addCamera).

  - the comp
  - `name` (string, required)
  - `centerPoint` (array of number, required): [x, y] point of interest
  - read back: the new layer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_item`

A project item (footage, a solid, another comp) as a layer on top of a comp (LayerCollection#add).

  - the comp
  - `itemId` (integer, required)
  - `durationSeconds` (number): Stills: the layer's length
  - `name` (string): The new layer's name
  - read back: the new layer's source is that item
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_light`

A light layer (LayerCollection#addLight).

  - the comp
  - `name` (string, required)
  - `centerPoint` (array of number, required): [x, y]
  - read back: the new layer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_null`

A null object on top of a comp (LayerCollection#addNull).

  - the comp
  - `name` (string): The new layer's name
  - `durationSeconds` (number)
  - read back: the new layer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_shape`

An empty shape layer on top of a comp (LayerCollection#addShape); give it contents with the shape ops.

  - the comp
  - `name` (string): The new layer's name
  - read back: the new layer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_solid`

A solid layer on top of a composition (LayerCollection#addSolid); the comp's size and duration unless given.

  - the comp
  - `name` (string, required)
  - `color` (array of number, required): RGB, 0-1
  - `width` (integer)
  - `height` (integer)
  - read back: the comp's top layer: its name, and the solid source's colour
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_text`

A point text layer on top of a composition (LayerCollection#addText).

  - the comp
  - `text` (string, required): The text
  - read back: the comp's top layer: a text layer whose source text is that text
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_vertical_box_text`

A vertical paragraph text layer (LayerCollection#addVerticalBoxText).

  - the comp
  - `size` (array of number, required)
  - `text` (string, default "")
  - `name` (string): The new layer's name
  - read back: the new layer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.add_vertical_text`

A vertical point text layer (LayerCollection#addVerticalText).

  - the comp
  - `text` (string, required)
  - `name` (string): The new layer's name
  - read back: the new layer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.apply_preset`

Apply an animation preset (.ffx) to a layer (Layer#applyPreset).

  - the layer
  - `path` (string, required)
  - read back: the layer (the preset's own changes are not read back)
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.copy_to_comp`

Copy a layer into another comp, on top (Layer#copyToComp).

  - the layer
  - `toCompId` (integer, required)
  - read back: the other comp's top layer has its name
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.duplicate`

Duplicate a layer (Layer#duplicate).

  - the layer
  - `name` (string): The new layer's name
  - read back: a new layer (another id)
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.move`

Move a layer in its comp's stack: to top / bottom, or before / after another layer (by id).

  - the layer
  - `to` ("top" | "bottom")
  - `before` (integer): Above this layer id
  - `after` (integer): Below this layer id
  - read back: its index
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.precompose`

Precompose layers of one comp into a new comp (LayerCollection#precompose).

  - `layerIds` (array of integer, required)
  - `name` (string, required)
  - `moveAllAttributes` (boolean, default true)
  - read back: the new comp with as many layers
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.remove`

*removes*

Remove a layer (Layer#remove). An undo step like every other op.

  - the layer
  - read back: the layer id is gone
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.replace_source`

Replace a layer's source with another project item (AVLayer#replaceSource).

  - the layer
  - `itemId` (integer, required)
  - `fixExpressions` (boolean, default true)
  - read back: its source id
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.set`

Set a layer's properties; enum-valued ones take the enum's name.

  - the layer
  - `props` (object, required)
    - `name` (string)
    - `comment` (string)
    - `enabled` (boolean)
    - `solo` (boolean)
    - `locked` (boolean)
    - `shy` (boolean)
    - `selected` (boolean)
    - `label` (integer)
    - `inPoint` (number)
    - `outPoint` (number)
    - `startTime` (number)
    - `stretch` (number)
    - `adjustmentLayer` (boolean)
    - `environmentLayer` (boolean)
    - `guideLayer` (boolean)
    - `threeDLayer` (boolean)
    - `threeDPerChar` (boolean)
    - `collapseTransformation` (boolean)
    - `motionBlur` (boolean)
    - `effectsActive` (boolean)
    - `preserveTransparency` (boolean)
    - `timeRemapEnabled` (boolean)
    - `audioEnabled` (boolean)
    - `autoOrient` ("ALONG_PATH" | "CAMERA_OR_POINT_OF_INTEREST" | "CHARACTERS_TOWARD_CAMERA" | "NO_AUTO_ORIENT")
    - `blendingMode` ("ADD" | "ALPHA_ADD" | "CLASSIC_COLOR_BURN" | "CLASSIC_COLOR_DODGE" | "CLASSIC_DIFFERENCE" | "COLOR" | "COLOR_BURN" | "COLOR_DODGE" | "DANCING_DISSOLVE" | "DARKEN" | "DARKER_COLOR" | "DIFFERENCE" | "DISSOLVE" | "DIVIDE" | "EXCLUSION" | "HARD_LIGHT" | "HARD_MIX" | "HUE" | "LIGHTEN" | "LIGHTER_COLOR" | "LINEAR_BURN" | "LINEAR_DODGE" | "LINEAR_LIGHT" | "LUMINESCENT_PREMUL" | "LUMINOSITY" | "MULTIPLY" | "NORMAL" | "OVERLAY" | "PIN_LIGHT" | "SATURATION" | "SCREEN" | "SILHOUETE_ALPHA" | "SILHOUETTE_LUMA" | "SOFT_LIGHT" | "STENCIL_ALPHA" | "STENCIL_LUMA" | "SUBTRACT" | "VIVID_LIGHT")
    - `frameBlendingType` ("FRAME_MIX" | "NO_FRAME_BLEND" | "PIXEL_MOTION")
    - `quality` ("BEST" | "DRAFT" | "WIREFRAME")
    - `samplingQuality` ("BICUBIC" | "BILINEAR")
    - `lightType` ("AMBIENT" | "ENVIRONMENT" | "PARALLEL" | "POINT" | "SPOT")
    - `parametricMeshType` ("CONE" | "CUBE" | "CYLINDER" | "PLANE" | "SPHERE" | "TORUS")
  - read back: every property given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.set_parent`

Parent a layer to another (by id), or to none (parentId 0); jump: keep its look (setParentWithJump).

  - the layer
  - `parentId` (integer, required): Parent layer id; 0 = no parent
  - `jump` (boolean, default false)
  - read back: its parent's id
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.set_track_matte`

Use another layer (by id) as this layer's track matte, or none (matteId 0) (AVLayer#setTrackMatte / removeTrackMatte).

  - the layer
  - `matteId` (integer, required): Matte layer id; 0 = no track matte
  - `type` ("ALPHA" | "ALPHA_INVERTED" | "LUMA" | "LUMA_INVERTED", default "ALPHA")
  - read back: trackMatteType (and matte id)
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer.split`

Split a layer at a comp time (Layer#splitLayer): the original ends there, a new layer starts there.

  - the layer
  - `atSeconds` (number, required)
  - read back: both halves' in / out
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `layer` (read)

One layer: every settable property (enums by name) and its read-only state.

  - the layer

### `layer_geometry` (read)

A layer at a time (default: the comp's current time): sourceRectAtTime without and with extents (strokes, shadows), activeAtTime, audioActive, isNameFromSource, and whether time remapping and collapse transformation can be set; audio active at that time; with point, the point in source coordinates and back.

  - the layer
  - `atSeconds` (number)
  - `point` (array of number): A point in comp coordinates: also given in the layer's source coordinates (compPointToSource) and back

## Project

Ops: `footage.replace`, `footage.replace_with_placeholder`, `footage.replace_with_solid`, `footage.set`, `footage.set_proxy`, `item.create_folder`, `item.import_file`, `item.import_placeholder`, `item.move_to_folder`, `item.remove`, `item.set`, `project.auto_fix_expressions`, `project.consolidate_footage`, `project.reduce`, `project.remove_unused_footage`, `project.set`, `project.set_default_import_folder`, `source.guess`, `source.set`. Reads: `can_import`, `footage`, `item`, `project`.

### `footage.replace`

Point footage at another file (FootageItem#replace), or an image sequence (replaceWithSequence).

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `path` (string, required)
  - `sequence` (boolean, default false)
  - `forceAlphabetical` (boolean, default false)
  - read back: its file
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `footage.replace_with_placeholder`

Turn footage into a placeholder (FootageItem#replaceWithPlaceholder).

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `name` (string, required)
  - `width` (integer, required)
  - `height` (integer, required)
  - `frameRate` (number, required)
  - `durationSeconds` (number, required)
  - read back: its name
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `footage.replace_with_solid`

Turn footage into a solid (FootageItem#replaceWithSolid).

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `color` (array of number, required)
  - `name` (string, required)
  - `width` (integer, required)
  - `height` (integer, required)
  - `pixelAspect` (number, default 1)
  - read back: its solid colour
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `footage.set`

Set footage's name, comment, label, selection or proxy use.

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `props` (object, required)
    - `name` (string)
    - `comment` (string)
    - `label` (integer)
    - `selected` (boolean)
    - `useProxy` (boolean)
  - read back: every property given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `footage.set_proxy`

Give a footage item or a comp a proxy: a file (path, or a sequence), a solid, or a placeholder; or none: true. Exactly one of path, none, solid, placeholder.

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `path` (string)
  - `sequence` (boolean, default false)
  - `forceAlphabetical` (boolean, default false)
  - `none` (boolean, default false)
  - `solid` (object)
    - `color` (array of number)
    - `name` (string)
    - `width` (integer)
    - `height` (integer)
    - `pixelAspect` (number)
  - `placeholder` (object)
    - `name` (string)
    - `width` (integer)
    - `height` (integer)
    - `frameRate` (number)
    - `durationSeconds` (number)
  - read back: useProxy
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `item.create_folder`

A new folder (ItemCollection#addFolder), in the root folder or another one.

  - `name` (string, required)
  - `parentFolderId` (integer, default 0)
  - read back: the new folder
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `item.import_file`

Import a file (Project#importFile with ImportOptions): footage by default, or as a comp / project; an image sequence with sequence.

  - `path` (string, required)
  - `importAs` ("COMP" | "COMP_CROPPED_LAYERS" | "FOOTAGE" | "PROJECT")
  - `sequence` (boolean, default false)
  - `forceAlphabetical` (boolean, default false)
  - `folderId` (integer)
  - read back: the new item
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `item.import_placeholder`

A placeholder item (Project#importPlaceholder).

  - `name` (string, required)
  - `width` (integer, required)
  - `height` (integer, required)
  - `frameRate` (number, required)
  - `durationSeconds` (number, required)
  - read back: the new item
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `item.move_to_folder`

Move an item into a folder (folderId 0 = the root folder).

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `folderId` (integer, required)
  - read back: its folder's id
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `item.remove`

*removes*

Remove an item from the project (Item#remove). An undo step like every other op.

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - read back: the id is gone
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `item.set`

Set any item's name, comment, label or selection.

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `props` (object, required)
    - `name` (string)
    - `comment` (string)
    - `label` (integer)
    - `selected` (boolean)
  - read back: every property given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `project.auto_fix_expressions`

*caution: rewrites expressions across the project*

Replace text in every expression of the project (Project#autoFixExpressions).

  - `oldText` (string, required)
  - `newText` (string, required)
  - read back: the call ran
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `project.consolidate_footage`

*caution: removes duplicate footage items; removes*

Merge duplicate footage items (Project#consolidateFootage).

  - no params
  - read back: how many items it removed
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `project.reduce`

*caution: removes everything the given items do not use; removes*

Keep only the given items and what they use (Project#reduceProject).

  - `keepItemIds` (array of integer, required)
  - read back: the kept items are there
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `project.remove_unused_footage`

*caution: removes every unused footage item; removes*

Remove footage no comp uses (Project#removeUnusedFootage).

  - no params
  - read back: how many items it removed
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `project.set`

*caution: changes how the whole project renders*

Project settings: colour depth, working space and gamma, linear blending, expression engine, time display; the active tool.

  - `props` (object, required)
    - `bitsPerChannel` (8 | 16 | 32)
    - `expressionEngine` (string)
    - `linearBlending` (boolean)
    - `linearizeWorkingSpace` (boolean)
    - `workingGamma` (number)
    - `workingSpace` (string)
    - `compensateForSceneReferredProfiles` (boolean)
    - `transparencyGridThumbnails` (boolean)
    - `displayStartFrame` (integer)
    - `framesUseFeetFrames` (boolean)
    - `timeDisplayType` ("FRAMES" | "TIMECODE")
    - `framesCountType` ("FC_START_0" | "FC_START_1" | "FC_TIMECODE_CONVERSION")
    - `feetFramesFilmType` ("MM16" | "MM35")
    - `footageTimecodeDisplayStartType` ("FTCS_START_0" | "FTCS_USE_SOURCE_MEDIA")
    - `gpuAccelType` ("CUDA" | "DIRECTX" | "METAL" | "OPENCL" | "SOFTWARE" | "VULKAN")
    - `toolType` ("Tool_Arrow" | "Tool_CameraDollyCamera" | "Tool_CameraDollyToCursor" | "Tool_CameraDollyTowardsCursor" | "Tool_CameraMaya" | "Tool_CameraOrbit" | "Tool_CameraOrbitCamera" | "Tool_CameraOrbitCursor" | "Tool_CameraOrbitScene" | "Tool_CameraPanCamera" | "Tool_CameraPanCursor" | "Tool_CameraTrackXY" | "Tool_CameraTrackZ" | "Tool_CloneStamp" | "Tool_Eraser" | "Tool_Feather" | "Tool_Hairbrush" | "Tool_Hand" | "Tool_Magnify" | "Tool_Oval" | "Tool_Paintbrush" | "Tool_PanBehind" | "Tool_Pen" | "Tool_PenConvert" | "Tool_PenMinus" | "Tool_PenPlus" | "Tool_Pin" | "Tool_PinAdvanced" | "Tool_PinBend" | "Tool_PinDepth" | "Tool_PinStarch" | "Tool_Polygon" | "Tool_Quickselect" | "Tool_Rect" | "Tool_Rotate" | "Tool_RoundedRect" | "Tool_Star" | "Tool_TextH" | "Tool_TextV"): The active tool in After Effects
  - read back: every setting given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `project.set_default_import_folder`

The folder Import dialogs open in (Project#setDefaultImportFolder).

  - `path` (string, required)
  - read back: the call's answer
  - live 11 Dec (single op); not in tests/live/ae_live.py: it changes After Effects' default import folder

### `source.guess`

Let After Effects guess footage's alpha (guessAlphaMode) or pulldown (guessPulldown), or reload it from disk (reload).

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `what` ("alpha" | "pulldown" | "reload", required)
  - `method` ("ADVANCE_24P" | "PULLDOWN_3_2")
  - read back: alpha mode and pulldown after
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `source.set`

Interpret footage (its main source): alpha, conformed frame rate, fields, loop, pulldown; a solid's colour.

  - `itemId` (integer, required): The item's id (ae inspect lists them)
  - `props` (object, required)
    - `alphaMode` ("IGNORE" | "PREMULTIPLIED" | "STRAIGHT")
    - `conformFrameRate` (number)
    - `fieldSeparationType` ("LOWER_FIELD_FIRST" | "OFF" | "UPPER_FIELD_FIRST")
    - `highQualityFieldSeparation` (boolean)
    - `invertAlpha` (boolean)
    - `loop` (integer)
    - `premulColor` (array of number)
    - `removePulldown` ("OFF" | "SSWWW" | "SWWWS" | "SWWWW_24P_ADVANCE" | "WSSWW" | "WSWWW_24P_ADVANCE" | "WWSSW" | "WWSWW_24P_ADVANCE" | "WWWSS" | "WWWSW_24P_ADVANCE" | "WWWWS_24P_ADVANCE")
    - `color` (array of number)
  - read back: every property given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `can_import` (read)

What a file can be imported as (COMP, COMP_CROPPED_LAYERS, FOOTAGE, PROJECT: ImportOptions#canImportAs) and whether its name is numbered (an image sequence's first file).

  - `path` (string, required)

### `footage` (read)

Footage: file, size, duration, frame rate, proxy use, and its source's interpretation (alpha, frame rates, fields, loop, pulldown).

  - `itemId` (integer, required): The item's id (ae inspect lists them)

### `item` (read)

Any item: id, name, type, folder, comment, label, and the comps that use it.

  - `itemId` (integer, required): The item's id (ae inspect lists them)

### `project` (read)

The project: file, item count, unsaved changes, root folder id, its settings and the colour profiles it offers; the XMP metadata packet (read only).

  - no params

## Properties

Ops: `comp.set_mogrt_control_name`, `property.add_key`, `property.add_to_mogrt`, `property.remove_key`, `property.separate_dimensions`, `property.set_attr`, `property.set_dropdown_items`, `property.set_expression`, `property.set_key`, `property.set_value`, `property.set_value_at_time`, `property.set_values_at_times`. Reads: `mogrt_controls`, `properties`, `property`.

### `comp.set_mogrt_control_name`

Rename a control of the comp's Essential Graphics (setMotionGraphicsControllerName; 1-based, ae query mogrt_controls).

  - the comp
  - `index` (integer, required)
  - `name` (string, required)
  - read back: the control's name
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.add_key`

Add a key at a time with the value the property has there (Property#addKey).

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `atSeconds` (number, required)
  - read back: a key at that time
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.add_to_mogrt`

Add a property to its comp's Essential Graphics panel, so a Motion Graphics template exposes it (Property#addToMotionGraphicsTemplate, or ...As with name); checked first with canAddToMotionGraphicsTemplate.

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `name` (string): The control's name in the template (default: the property's)
  - read back: After Effects reports it added
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.remove_key`

Remove the key at a time (half a frame either way).

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `atSeconds` (number, required)
  - read back: no key at that time any more
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.separate_dimensions`

Split a Position-like property into X / Y (/ Z) properties, or join them (dimensionsSeparated). Keys move with it, same times and values (measured); refused while a key is roving (After Effects retimes roving keys).

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `separated` (boolean, required)
  - read back: the state, and every key time before = after
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.set_attr`

Set a property's or a group's attributes: name, enabled, selected, expressionEnabled.

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `props` (object, required): The attributes to set
    - `name` (string)
    - `enabled` (boolean)
    - `selected` (boolean)
    - `expressionEnabled` (boolean)
  - read back: every attribute given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.set_dropdown_items`

Set the items of a Dropdown Menu Control (setPropertyParameters on its menu property: add the effect "ADBE Dropdown Control", then address its property 1).

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `items` (array of string, required)
  - read back: the menu's items
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.set_expression`

*caution: an expression is code After Effects runs on every frame*

Set (or clear with "") a property's expression. After Effects runs expressions in its own engine; a refused expression changes nothing.

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `expression` (string, required)
  - `enabled` (boolean, default true)
  - read back: expression, expressionEnabled, and no expressionError
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.set_key`

Change the key at a time: its value (setValueAtKey), interpolation (setInterpolationTypeAtKey), temporal eases (setTemporalEaseAtKey), spatial tangents (setSpatialTangentsAtKey), roving, label, selected, temporal / spatial continuous and auto-Bezier. Only the fields given change.

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `atSeconds` (number, required): The key: its time (half a frame either way)
  - `value` (any): A number, or an array of numbers: as many as the property's value type has (Position: 3, or 2 = x, y)
  - `inType` ("LINEAR" | "BEZIER" | "HOLD")
  - `outType` ("LINEAR" | "BEZIER" | "HOLD")
  - `inEase` (array of object): [{speed, influence}]: one entry on a spatial property, one per dimension otherwise
  - `outEase` (array of object): [{speed, influence}]: one entry on a spatial property, one per dimension otherwise
  - `inTangent` (array of number): As many numbers as the value (Position: 3)
  - `outTangent` (array of number): As many numbers as the value (Position: 3)
  - `roving` (boolean)
  - `label` (integer)
  - `selected` (boolean)
  - `temporalContinuous` (boolean)
  - `temporalAutoBezier` (boolean)
  - `spatialContinuous` (boolean)
  - `spatialAutoBezier` (boolean)
  - read back: the key at that time, every field given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.set_value`

Set a property's static value (Property#setValue). Refused (KEYFRAMED) when it has keys. The value is checked against the property's value type and its min / max before anything changes.

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `value` (any, required): A number, or an array of numbers: as many as the property's value type has (Position: 3, or 2 = x, y)
  - read back: the property's value
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.set_value_at_time`

Set the value at a time, adding a key there or changing the one there (Property#setValueAtTime).

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `atSeconds` (number, required): Comp seconds
  - `value` (any, required): A number, or an array of numbers: as many as the property's value type has (Position: 3, or 2 = x, y)
  - read back: the key at that time (half a frame) and its value
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `property.set_values_at_times`

Set several keys at once (Property#setValuesAtTimes).

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `times` (array of number, required)
  - `values` (array of any, required)
  - read back: a key at every time with its value
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `mogrt_controls` (read)

A comp's Essential Graphics: template name and its controls (1-based index, name).

  - the comp

### `properties` (read)

The property tree under a layer (or under property): every group and property with matchName, name, index, value when simple, number of keys, expression.

  - the layer
  - `property` (array of any): Start below this path
  - `maxDepth` (integer, default 3)

### `property` (read)

One property: its value type, value, min / max, expression, and every key (time, value, interpolation, eases, tangents, flags); with atSeconds, the value there with and without the expression; flags (effect, mask, modified, elided, missing, time-varying), the value as text, a dropdown's items, separation, selected keys.

  - the layer
  - `property` (array of any, required): Path from the layer: matchNames, display names or 1-based indexes, e.g. ["ADBE Transform Group", "ADBE Position"]
  - `atSeconds` (number)

## Render

Ops: `guide.add`, `guide.remove`, `guide.set`, `marker.add`, `marker.remove`, `marker.set`, `om.add`, `om.apply_template`, `om.remove`, `om.set`, `om.set_file`, `om.set_settings`, `rq.add`, `rq.apply_template`, `rq.duplicate`, `rq.remove`, `rq.set`, `rq.set_settings`. Reads: `guides`, `markers`, `render_queue`, `render_status`, `rq_settings`.

### `guide.add`

Add a guide to a comp (CompItem#addGuide with a GuideOptions).

  - the comp
  - `orientation` ("HORIZONTAL" | "VERTICAL", required)
  - `position` (number, required)
  - `positionType` ("PERCENTAGE" | "PIXEL")
  - `color` (array of number)
  - `pinned` (boolean)
  - read back: one guide more, at the position
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `guide.remove`

*removes*

Remove a guide (0-based index).

  - the comp
  - `index` (integer, required)
  - read back: one guide fewer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `guide.set`

Move a guide (CompItem#setGuide; 0-based index, ae query guides).

  - the comp
  - `index` (integer, required)
  - `position` (number, required)
  - read back: its position
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `marker.add`

Add a marker at a time on a comp (markerProperty) or, with layerId, on a layer: comment, duration, label, chapter, URL, frame target, cue point; refused where a marker is already (marker.set).

  - the comp
  - `layerId` (integer): A layer's markers instead of the comp's
  - `atSeconds` (number, required)
  - `params` (object): Cue point parameters (MarkerValue#setParameters): name -> string
  - `comment` (string)
  - `duration` (number)
  - `label` (integer)
  - `chapter` (string)
  - `url` (string)
  - `frameTarget` (string)
  - `cuePointName` (string)
  - `eventCuePoint` (boolean)
  - `protectedRegion` (boolean)
  - one of: `compId`, `comp`, `layerId`
  - read back: the marker read at that time
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `marker.remove`

*removes*

Remove the marker at a time.

  - the comp
  - `layerId` (integer): A layer's markers instead of the comp's
  - `atSeconds` (number, required)
  - one of: `compId`, `comp`, `layerId`
  - read back: no marker there
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `marker.set`

Change the marker at a time (within half a frame): any of its fields, cue point parameters.

  - the comp
  - `layerId` (integer): A layer's markers instead of the comp's
  - `atSeconds` (number, required)
  - `params` (object): Cue point parameters (MarkerValue#setParameters): name -> string
  - `props` (object, required)
    - `comment` (string)
    - `duration` (number)
    - `label` (integer)
    - `chapter` (string)
    - `url` (string)
    - `frameTarget` (string)
    - `cuePointName` (string)
    - `eventCuePoint` (boolean)
    - `protectedRegion` (boolean)
  - one of: `compId`, `comp`, `layerId`
  - read back: every field given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `om.add`

Add an output module to an item.

  - `rqIndex` (integer, required)
  - read back: one module more
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `om.apply_template`

Apply an output module template by name (e.g. a format and codec preset; ae query render_queue lists them).

  - `rqIndex` (integer, required)
  - `omIndex` (integer, required)
  - `template` (string, required)
  - read back: applied without error
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `om.remove`

*removes*

Remove an output module (an item keeps at least one).

  - `rqIndex` (integer, required)
  - `omIndex` (integer, required)
  - read back: one module fewer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `om.set`

Set an output module's post-render action and source XMP.

  - `rqIndex` (integer, required)
  - `omIndex` (integer, required)
  - `props` (object, required)
    - `includeSourceXMP` (boolean)
    - `postRenderAction` ("IMPORT" | "IMPORT_AND_REPLACE_USAGE" | "NONE" | "SET_PROXY")
  - read back: every setting given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `om.set_file`

Set where an output module writes (OutputModule#file); After Effects may change the extension to the format's.

  - `rqIndex` (integer, required)
  - `omIndex` (integer, required)
  - `path` (string, required)
  - read back: the file, ignoring the extension
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `om.set_settings`

Set output module settings by name (OutputModule#setSettings), e.g. {"Format": "QuickTime", "Video Output": {"Channels": "RGB + Alpha"}}.

  - `rqIndex` (integer, required)
  - `omIndex` (integer, required)
  - `settings` (object, required): Setting name -> value, as ae query rq_settings lists them (format STRING_SETTABLE)
  - read back: every setting given, as After Effects reports it
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `rq.add`

Add a comp to the render queue (RQItemCollection#add); its output goes where After Effects' default output module puts it until om.set_file.

  - the comp
  - read back: the new last item is that comp
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `rq.apply_template`

Apply a render settings template by name (ae query render_queue lists them).

  - `rqIndex` (integer, required)
  - `template` (string, required)
  - read back: applied without error
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `rq.duplicate`

Duplicate a render queue item.

  - `rqIndex` (integer, required)
  - read back: one item more
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `rq.remove`

*removes*

Remove a render queue item.

  - `rqIndex` (integer, required)
  - read back: one item fewer
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `rq.set`

Set a render queue item: render (QUEUED or not), skipFrames, time span, comment, log type, notify.

  - `rqIndex` (integer, required)
  - `props` (object, required)
    - `render` (boolean)
    - `skipFrames` (integer)
    - `timeSpanStart` (number)
    - `timeSpanDuration` (number)
    - `comment` (string)
    - `queueItemNotify` (boolean)
    - `logType` ("ERRORS_AND_PER_FRAME_INFO" | "ERRORS_AND_SETTINGS" | "ERRORS_ONLY")
  - read back: every setting given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `rq.set_settings`

Set render settings of a queue item by name (RenderQueueItem#setSettings), e.g. {"Quality": "Best", "Resolution": "Half"}.

  - `rqIndex` (integer, required)
  - `settings` (object, required): Setting name -> value, as ae query rq_settings lists them (format STRING_SETTABLE)
  - read back: every setting given, as After Effects reports it
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `guides` (read)

A comp's guides: 0-based index, orientation, position, position type.

  - the comp

### `markers` (read)

A comp's (or, with layerId, a layer's) markers: time, every field, cue point parameters.

  - the comp
  - `layerId` (integer)
  - one of: `compId`, `comp`, `layerId`

### `render_queue` (read)

The render queue: each item's comp, status, settings, templates and output modules (file, templates, post-render action).

  - no params

### `render_status` (read)

Whether After Effects is rendering, the ae.render jobs of this session (running / done / failed) and the queue's last error.

  - no params

### `rq_settings` (read)

A queue item's render settings, or with omIndex an output module's settings (getSettings). STRING_SETTABLE (default): the ones setSettings takes now, with their current values (the set changes with state: with Output Audio Off the audio settings are not settable); STRING: every setting as text.

  - `rqIndex` (integer, required)
  - `omIndex` (integer)
  - `format` ("STRING" | "STRING_SETTABLE" | "NUMBER" | "NUMBER_SETTABLE" | "SPEC", default "STRING_SETTABLE")

## Text

Ops: `project.replace_font`, `text.reset_style`, `text.set`, `text.set_range`. Reads: `fonts`, `text`.

### `project.replace_font`

*caution: changes the font of every text layer that uses it*

Replace one font with another everywhere in the project (Project#replaceFont); both by installed PostScript name.

  - `from` (string, required)
  - `to` (string, required)
  - read back: the project no longer uses the old font
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `text.reset_style`

Reset the character and / or paragraph style of a text layer's Source Text, or of a range of it (resetCharStyle / resetParagraphStyle) to After Effects' defaults.

  - the layer
  - `atSeconds` (number)
  - `what` ("character" | "paragraph" | "both", default "both")
  - `start` (integer)
  - `end` (integer)
  - read back: no default to compare with: the style after the reset is returned
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `text.set`

Change a text layer's Source Text (its TextDocument): the text and every character / paragraph / box setting; with atSeconds, the key there (setValueAtTime) for a keyed text. Enums by name; a font by an installed PostScript name.

  - the layer
  - `atSeconds` (number)
  - `props` (object, required)
    - `text` (string)
    - `fontSize` (number)
    - `leading` (number)
    - `tracking` (number)
    - `kerning` (number)
    - `strokeWidth` (number)
    - `horizontalScale` (number)
    - `verticalScale` (number)
    - `baselineShift` (number)
    - `tsume` (number)
    - `spaceBefore` (number)
    - `spaceAfter` (number)
    - `startIndent` (number)
    - `endIndent` (number)
    - `firstLineIndent` (number)
    - `applyFill` (boolean)
    - `applyStroke` (boolean)
    - `strokeOverFill` (boolean)
    - `fillColor` (array of number)
    - `strokeColor` (array of number)
    - `autoLeading` (boolean)
    - `autoHyphenate` (boolean)
    - `everyLineComposer` (boolean)
    - `hangingRoman` (boolean)
    - `ligature` (boolean)
    - `noBreak` (boolean)
    - `font` (string): PostScript name of an installed font (ae query fonts)
    - `autoKernType` ("METRIC_KERN" | "NO_AUTO_KERN" | "OPTICAL_KERN")
    - `baselineDirection` ("BASELINE_VERTICAL_CROSS_STREAM" | "BASELINE_VERTICAL_ROTATED" | "BASELINE_WITH_STREAM")
    - `composerEngine` ("LATIN_CJK_ENGINE" | "UNIVERSAL_TYPE_ENGINE")
    - `digitSet` ("ARABIC_DIGITS" | "ARABIC_DIGITS_RTL" | "DEFAULT_DIGITS" | "FARSI_DIGITS" | "HINDI_DIGITS")
    - `direction` ("DIRECTION_LEFT_TO_RIGHT" | "DIRECTION_RIGHT_TO_LEFT")
    - `fontBaselineOption` ("FONT_FAUXED_SUBSCRIPT" | "FONT_FAUXED_SUPERSCRIPT" | "FONT_NORMAL_BASELINE")
    - `fontCapsOption` ("FONT_ALL_CAPS" | "FONT_ALL_SMALL_CAPS" | "FONT_NORMAL_CAPS" | "FONT_SMALL_CAPS")
    - `justification` ("CENTER_JUSTIFY" | "FULL_JUSTIFY_LASTLINE_CENTER" | "FULL_JUSTIFY_LASTLINE_FULL" | "FULL_JUSTIFY_LASTLINE_LEFT" | "FULL_JUSTIFY_LASTLINE_RIGHT" | "LEFT_JUSTIFY" | "MULTIPLE_JUSTIFICATIONS" | "RIGHT_JUSTIFY")
    - `leadingType` ("JAPANESE_LEADING_TYPE" | "ROMAN_LEADING_TYPE")
    - `lineJoinType` ("LINE_JOIN_BEVEL" | "LINE_JOIN_MITER" | "LINE_JOIN_ROUND")
    - `boxTextSize` (array of number)
    - `boxTextPos` (array of number)
    - `boxInsetSpacing` (number)
    - `boxFirstBaselineAlignmentMinimum` (number)
    - `lineOrientation` ("HORIZONTAL" | "VERTICAL_LEFT_TO_RIGHT" | "VERTICAL_RIGHT_TO_LEFT")
    - `boxVerticalAlignment` ("BOTTOM" | "CENTER" | "JUSTIFY" | "TOP")
    - `boxAutoFitPolicy` ("HEIGHT_BASELINE" | "HEIGHT_CURSOR" | "HEIGHT_PRECISE_BOUNDS" | "NONE")
    - `boxFirstBaselineAlignment` ("ASCENT" | "CAP_HEIGHT" | "EM_BOX" | "LEADING" | "LEGACY_METRIC" | "MINIMUM_VALUE_ASIAN" | "MINIMUM_VALUE_ROMAN" | "TYPO_ASCENT" | "X_HEIGHT")
  - read back: every setting given, read from a fresh Source Text
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `text.set_range`

Style a range of characters (TextDocument#characterRange(start, end)): font, size, colours, faux bold / italic, caps, baseline, tracking and the rest.

  - the layer
  - `atSeconds` (number)
  - `start` (integer, required)
  - `end` (integer): Exclusive; default: the end of the text
  - `props` (object, required)
    - `text` (string)
    - `fontSize` (number)
    - `leading` (number)
    - `tracking` (number)
    - `kerning` (number)
    - `strokeWidth` (number)
    - `horizontalScale` (number)
    - `verticalScale` (number)
    - `baselineShift` (number)
    - `tsume` (number)
    - `spaceBefore` (number)
    - `spaceAfter` (number)
    - `startIndent` (number)
    - `endIndent` (number)
    - `firstLineIndent` (number)
    - `applyFill` (boolean)
    - `applyStroke` (boolean)
    - `strokeOverFill` (boolean)
    - `fillColor` (array of number)
    - `strokeColor` (array of number)
    - `autoLeading` (boolean)
    - `autoHyphenate` (boolean)
    - `everyLineComposer` (boolean)
    - `hangingRoman` (boolean)
    - `ligature` (boolean)
    - `noBreak` (boolean)
    - `font` (string): PostScript name of an installed font (ae query fonts)
    - `autoKernType` ("METRIC_KERN" | "NO_AUTO_KERN" | "OPTICAL_KERN")
    - `baselineDirection` ("BASELINE_VERTICAL_CROSS_STREAM" | "BASELINE_VERTICAL_ROTATED" | "BASELINE_WITH_STREAM")
    - `composerEngine` ("LATIN_CJK_ENGINE" | "UNIVERSAL_TYPE_ENGINE")
    - `digitSet` ("ARABIC_DIGITS" | "ARABIC_DIGITS_RTL" | "DEFAULT_DIGITS" | "FARSI_DIGITS" | "HINDI_DIGITS")
    - `direction` ("DIRECTION_LEFT_TO_RIGHT" | "DIRECTION_RIGHT_TO_LEFT")
    - `fontBaselineOption` ("FONT_FAUXED_SUBSCRIPT" | "FONT_FAUXED_SUPERSCRIPT" | "FONT_NORMAL_BASELINE")
    - `fontCapsOption` ("FONT_ALL_CAPS" | "FONT_ALL_SMALL_CAPS" | "FONT_NORMAL_CAPS" | "FONT_SMALL_CAPS")
    - `justification` ("CENTER_JUSTIFY" | "FULL_JUSTIFY_LASTLINE_CENTER" | "FULL_JUSTIFY_LASTLINE_FULL" | "FULL_JUSTIFY_LASTLINE_LEFT" | "FULL_JUSTIFY_LASTLINE_RIGHT" | "LEFT_JUSTIFY" | "MULTIPLE_JUSTIFICATIONS" | "RIGHT_JUSTIFY")
    - `leadingType` ("JAPANESE_LEADING_TYPE" | "ROMAN_LEADING_TYPE")
    - `lineJoinType` ("LINE_JOIN_BEVEL" | "LINE_JOIN_MITER" | "LINE_JOIN_ROUND")
    - `fauxBold` (boolean)
    - `fauxItalic` (boolean)
  - read back: every setting given, read from the same range of a fresh Source Text
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `fonts` (read)

Installed fonts (PostScript, family, style names; substitutes; Adobe Fonts): one PostScript name, a family (and style), or all (max); plus the missing or substituted ones.

  - `postScriptName` (string)
  - `family` (string)
  - `style` (string)
  - `max` (integer, default 300)

### `text` (read)

A text layer's Source Text: text, every setting (enums by name), point / box text, paragraph and line counts; with atSeconds, the value there.

  - the layer
  - `atSeconds` (number)

## Viewer

Ops: `view.set_options`, `viewer.activate`, `viewer.open`, `viewer.set`. Reads: `app`, `preference`, `selection`, `setting`, `viewer`.

### `view.set_options`

Set a view's options in the active viewer: zoom (1 = 100%), channels, fast previews, exposure, checkerboards, rulers, guides (visible, locked, snap).

  - `view` (integer): 0-based view of the active viewer; default: its active view
  - `props` (object, required)
    - `zoom` (number)
    - `channels` ("CHANNEL_ALPHA" | "CHANNEL_ALPHA_BOUNDARY" | "CHANNEL_ALPHA_OVERLAY" | "CHANNEL_BLUE" | "CHANNEL_BLUE_COLORIZE" | "CHANNEL_GREEN" | "CHANNEL_GREEN_COLORIZE" | "CHANNEL_RED" | "CHANNEL_RED_COLORIZE" | "CHANNEL_RGB" | "CHANNEL_RGB_STRAIGHT")
    - `fastPreview` ("FP_ADAPTIVE_RESOLUTION" | "FP_DRAFT" | "FP_FAST_DRAFT" | "FP_OFF" | "FP_WIREFRAME")
    - `exposure` (number)
    - `checkerboards` (boolean)
    - `rulers` (boolean)
    - `guidesVisibility` (boolean)
    - `guidesLocked` (boolean)
    - `guidesSnap` (boolean)
  - read back: every option given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `viewer.activate`

Bring the active viewer and one of its views to the front (Viewer#setActive, View#setActive).

  - `view` (integer)
  - read back: the view is active
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `viewer.open`

Open a comp (compId / comp), a comp or footage item (itemId) or an AV layer (layerId, its Layer viewer) in a viewer (openInViewer).

  - the comp
  - `itemId` (integer)
  - `layerId` (integer)
  - one of: `compId`, `comp`, `itemId`, `layerId`
  - read back: the active viewer's type
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `viewer.set`

Set the active viewer's active view (0-based) and whether it is maximised.

  - `props` (object, required)
    - `activeViewIndex` (integer)
    - `maximized` (boolean)
  - read back: every setting given
  - live: tests/live/ae_live.py, aftereffects 27.1x71 on 2026-12-12

### `app` (read)

After Effects itself: name, version, build, beta, language, memory in use, GPU acceleration types, effect and font counts, the open project's file.

  - no params

### `preference` (read)

Read one After Effects preference (Preferences#getPrefAs*): section, key, the type to read it as and the preferences file. Read only.

  - `section` (string, required): As in After Effects' preferences file, e.g. "Main Pref Section v2"
  - `key` (string, required)
  - `as` ("bool" | "float" | "long" | "string", default "string")
  - `prefType` ("PREF_Type_MACHINE_INDEPENDENT" | "PREF_Type_MACHINE_INDEPENDENT_COMPOSITION" | "PREF_Type_MACHINE_INDEPENDENT_OUTPUT" | "PREF_Type_MACHINE_INDEPENDENT_RENDER" | "PREF_Type_MACHINE_SPECIFIC" | "PREF_Type_MACHINE_SPECIFIC_EFFECTS" | "PREF_Type_MACHINE_SPECIFIC_EXPRESSION_SNIPPETS" | "PREF_Type_MACHINE_SPECIFIC_PAINT" | "PREF_Type_MACHINE_SPECIFIC_SCRIPT_SNIPPETS" | "PREF_Type_MACHINE_SPECIFIC_TEXT", default "PREF_Type_MACHINE_SPECIFIC")

### `selection` (read)

What the user has selected: project items, and in the active comp its time, selected layers (id, index, name) and selected properties (layer id, matchName path); the active tool.

  - no params

### `setting` (read)

Read one After Effects setting (Settings#getSetting): section and key. Read only.

  - `section` (string, required)
  - `key` (string, required)

### `viewer` (read)

The active viewer: type (composition / layer / footage), views and each view's options.

  - no params
