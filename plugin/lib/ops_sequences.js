/* ops_sequences.js: the sequences reads and ops of the whitelisted generic layer (see handlers_ops.js and ../../DEV_NOTES_0.8.md).
 *
 * Reads: sequence.settings (every SequenceSettings getter, field by field), workarea.
 * Ops in the request's transaction: sequence.set_frame_size, sequence.set_settings, sequence.set_zero_point.
 * Direct ops (not undo steps; run after the transaction, listed under notUndoable): workarea.set, sequence.create,
 * sequence.create_from_media, sequence.open, sequence.close, sequence.delete (removes), sequence.subsequence,
 * scene.detect_edits.
 *
 * Measured on Premiere 27.1 build 72 (9 Dec 2026), what this file is built on:
 *  - the SequenceSettings getters return host objects that JSON.stringify to {}: every value is read field by field
 *    (plainOf); a value with no readable field is "unreadable", never {};
 *  - frame size: a NEW ppro.RectF, setVideoFrameRect, createSetSettingsAction in one transaction changed a clone;
 *    editing the RectF getVideoFrameRect returned did nothing;
 *  - objects fetched before a transaction may be invalid after it ("The script object is no longer valid."): every
 *    read-back fetches the sequence again by guid (Project#getSequences) and its settings again;
 *  - Project#deleteSequence works (no dialog, not an undo step); Project#setActiveSequence works;
 *    WorkAreaUtils.setWorkAreaInOutPoints is a direct call (api_smoke sequence_points, no transaction); workarea.set with
 *    one end only calls setWorkAreaInPoint / setWorkAreaOutPoint (documented, pending live).
 * The other calls are documented only (Adobe's reference, our uxp_api_inventory): createSequence(name),
 * createSequenceWithPresetPath(name, path), createSequenceFromMedia(name, items, bin), openSequence(seq),
 * closeSequence(seq), Sequence#createSubsequence(ignoreTrackTargeting), createSetZeroPointAction(TickTime),
 * SequenceUtils.performSceneEditDetectionOnSelection(SequenceOperation, TrackItemSelection) (Promise<boolean>; live b72
 * it returned true with CREATEMARKER but no sequence marker within 20 s, so the op also counts the markers of the
 * selected clips' project items, before and after), and the settings setters.
 * Each such argument list is written once, below, so the live run (tests/live/cases/sequences.py) checks it in one
 * place.
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const timeline = deps.timeline;
  const projectLib = deps.projectLib;
  const BridgeError = core.BridgeError;
  const secs = core.secs;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;
  const TPS = core.TICKS_PER_SECOND;
  const bad = shared.bad;
  const near = shared.near;
  const round3 = shared.round3;

  const UNREADABLE = "unreadable";
  const RESTORE_READS_MS = [100, 200, 300, 400];  // re-reads of the active sequence after switching it back
  const KNOWN_FIELDS = ["width", "height", "value", "ticksPerFrame", "type", "seconds", "ticks", "numerator",
    "denominator", "ratio", "name", "x", "y"];

  // Constant values as probe_api read them on 27.1 b72 (Constants.*): the fallback where a build lacks the constant.
  const FIELD_TYPES = { PROGRESSIVE: 0, UPPER_FIRST: 1, LOWER_FIRST: 2 };
  const VIDEO_DISPLAY = { FPS_23_976: 110, FPS_25: 101, FPS_29_97: 102, FPS_29_97_NON_DROP: 103, FRAMES: 109,
    FEET_FRAME_16mm: 111, FEET_FRAME_35mm: 112 };
  const AUDIO_DISPLAY = { SAMPLE_RATE: 200, MILLISECONDS: 201 };
  const AUDIO_CHANNELS = { MONO: 0, STEREO: 1, SURROUND_51: 2, MULTI: 3, FOUR_CHANNEL: 4, EIGHT_CHANNEL: 5 };
  const PIXEL_ASPECT = { SQUARE: "1:1", DVNTSC: "10:11", DVNTSCWide: "40:33", DVPAL: "768:702", DVPALWide: "1024:702",
    Anamorphic: "2:1", DVCProHD: "3:2", HDAnamorphic1080: "1920:1440" };
  const SCENE_OPERATIONS = { markers: ["CREATEMARKER", "CreateMarkers"], cuts: ["APPLYCUT", "ApplyCuts"],
    subclips: ["CREATESUBCLIP", "CreateSubclips"] };

  /* SequenceSettings, read by sequence.settings (in this order) and written by set_settings (keys with a setter).
     kind: how a value is made and compared (see settingValue / settingMatches); labels: enum names for the reply. */
  const SETTINGS = [
    { key: "frameSize", get: "getVideoFrameRect", set: null, kind: "rect" },
    { key: "previewFrameSize", get: "getPreviewFrameRect", set: "setPreviewFrameRect", kind: "rect" },
    { key: "frameRate", get: "getVideoFrameRate", set: "setVideoFrameRate", kind: "rate" },
    { key: "pixelAspect", get: "getVideoPixelAspectRatio", set: "setVideoPixelAspectRatio", kind: "par" },
    { key: "fieldType", get: "getVideoFieldType", set: "setVideoFieldType", kind: "enum", group: "VideoFieldType",
      table: FIELD_TYPES },
    { key: "videoDisplayFormat", display: true, get: "getVideoDisplayFormat", set: "setVideoDisplayFormat", kind: "enum",
      group: "VideoDisplayFormatType", table: VIDEO_DISPLAY },
    { key: "audioSampleRate", get: "getAudioSampleRate", set: "setAudioSampleRate", kind: "rate" },
    { key: "audioDisplayFormat", display: true, get: "getAudioDisplayFormat", set: "setAudioDisplayFormat", kind: "enum",
      group: "AudioDisplayFormatType", table: AUDIO_DISPLAY },
    { key: "audioChannelType", get: "getAudioChannelType", set: null, kind: "enum", group: "AudioChannelType",
      table: AUDIO_CHANNELS },
    { key: "audioChannelCount", get: "getAudioChannelCount", set: null, kind: "plain" },
    { key: "editingMode", get: "getEditingMode", set: "setEditingMode", kind: "plain" },
    { key: "maxRenderQuality", get: "getMaxRenderQuality", set: "setMaxRenderQuality", kind: "boolean" },
    { key: "maximumBitDepth", get: "getMaximumBitDepth", set: "setMaximumBitDepth", kind: "boolean" },
    { key: "compositeInLinearColor", get: "getCompositeInLinearColor", set: "setCompositeInLinearColor", kind: "boolean" },
    { key: "previewCodec", get: "getPreviewCodec", set: "setPreviewCodec", kind: "plain" },
    { key: "previewFileFormat", get: "getPreviewFileFormat", set: "setPreviewFileFormat", kind: "plain" },
  ];
  const SETTABLE = SETTINGS.filter((s) => s.set);
  /* The order set_settings calls the setters in: SETTINGS order, except previewFileFormat before previewCodec. */
  const setOrder = (given) => given.filter((s) => s.key === "previewFileFormat")
    .concat(given.filter((s) => s.key !== "previewFileFormat"));

  /* ---------- reading host objects ---------- */

  const isPrimitive = (x) => x !== null && ["number", "string", "boolean"].indexOf(typeof x) >= 0;

  /* A host value as plain data: a primitive as is; an object's known fields and its properties / accessors (own and
     up to three prototypes deep) that hold primitives; else its String() or valueOf() when they say something; else
     UNREADABLE. */
  function plainOf(v) {
    if (v === null || v === undefined) return null;
    if (isPrimitive(v)) return v;
    if (typeof v !== "object") return UNREADABLE;
    const out = {};
    const take = (k) => {
      if (Object.prototype.hasOwnProperty.call(out, k)) return;
      const x = tryGetSync(() => v[k]);
      if (isPrimitive(x)) out[k] = x;
    };
    for (const k of KNOWN_FIELDS) take(k);
    let o = v;
    for (let depth = 0; o && o !== Object.prototype && depth < 4; depth++) {
      for (const k of tryGetSync(() => Object.getOwnPropertyNames(o), []) || []) {
        if (k !== "constructor" && k[0] !== "_") take(k);  // "_x": private by convention, not a setting
      }
      o = tryGetSync(() => Object.getPrototypeOf(o));
    }
    if (Object.keys(out).length) return out;
    const s = tryGetSync(() => String(v));
    if (typeof s === "string" && s !== "" && s.indexOf("[object") !== 0) return s;
    const n = tryGetSync(() => v.valueOf());
    return isPrimitive(n) ? n : UNREADABLE;
  }

  /* One comparable value of a plain value: itself, or its value / type / ratio / name field; "n:d" from a fraction. */
  function scalarOf(p) {
    if (isPrimitive(p)) return p;
    if (!core.isPlainObject(p)) return null;
    if (typeof p.numerator === "number" && typeof p.denominator === "number") return `${p.numerator}:${p.denominator}`;
    for (const k of ["value", "type", "ratio", "name"]) if (isPrimitive(p[k])) return p[k];
    return null;
  }

  const sizeOf = (p) => (core.isPlainObject(p) && typeof p.width === "number" && typeof p.height === "number"
    ? { width: p.width, height: p.height } : null);

  /* A frame rate or a sample rate as a number: the plain number, its value, or TPS / ticksPerFrame. */
  function rateOf(p) {
    if (typeof p === "number") return p;
    if (!core.isPlainObject(p)) return null;
    if (typeof p.value === "number") return p.value;
    if (typeof p.ticksPerFrame === "number" && p.ticksPerFrame > 0) return TPS / p.ticksPerFrame;
    return null;
  }

  function labelOf(s, value) {
    const pool = s.kind === "par" ? PIXEL_ASPECT : s.table;
    if (!pool) return undefined;
    const x = scalarOf(value);
    if (x === null) return undefined;
    const hit = Object.keys(pool).find((name) => String(constantOf(s, name)) === String(x) || String(pool[name]) === String(x));
    return hit;
  }

  /* The host value an enum / pixel aspect name stands for: the build's own constant, else the probed value. */
  function constantOf(s, name) {
    if (s.kind === "par") {
      const own = tryGetSync(() => ppro.SequenceSettings[`PAR_${name}`]);
      if (own !== null) return own;
      const c = tryGetSync(() => ppro.Constants.PixelAspectRatio[name]);
      return c !== null ? c : PIXEL_ASPECT[name];
    }
    const c = tryGetSync(() => ppro.Constants[s.group][name]);
    return c !== null ? c : s.table[name];
  }

  /* One getter of `obj` as a reply row: {name, api, status, value, label?, error?}. method is from a fixed table. */
  async function readRow(name, api, obj, method, convert) {
    if (!obj || !core.isFn(obj, method)) return { name, api, status: "absent", value: null };
    try {
      const raw = await obj[method]();
      const value = convert ? convert(raw) : plainOf(raw);
      if (value === UNREADABLE) return { name, api, status: UNREADABLE, value: null };
      return { name, api, status: "ok", value };
    } catch (e) {
      return { name, api, status: "threw", value: null, error: core.errorMessage(e) };
    }
  }

  async function settingsRow(settings, s) {
    const row = await readRow(s.key, `SequenceSettings#${s.get}`, settings, s.get);
    if (row.status === "ok") {
      const label = labelOf(s, row.value);
      if (label !== undefined) row.label = label;
    }
    return row;
  }

  /* Sequence#getFrameSize as {width, height}, or null. */
  async function frameSizeOf(seq) {
    const size = await tryGet(() => seq.getFrameSize());
    return size ? sizeOf({ width: tryGetSync(() => size.width), height: tryGetSync(() => size.height) }) : null;
  }

  async function settingsOf(seq) {
    if (!core.isFn(seq, "getSettings")) {
      throw new BridgeError("UNSUPPORTED", "Sequence#getSettings is not available on this Premiere build.");
    }
    const s = await seq.getSettings();
    if (!s) throw new BridgeError("INTERNAL", "[read] Sequence#getSettings returned nothing");
    return s;
  }

  /* ---------- sequences ---------- */

  /* Every sequence of the project, fetched now and read strictly: [{seq, name, guid}]. */
  async function sequenceList(project) {
    if (!core.isFn(project, "getSequences")) {
      throw new BridgeError("UNSUPPORTED", "This Premiere build cannot list the project's sequences over UXP (Project#getSequences).");
    }
    let list;
    try {
      list = (await project.getSequences()) || [];
    } catch (e) {
      throw new BridgeError("INTERNAL", `[read] could not list the project's sequences: ${core.errorMessage(e)}`);
    }
    return list.map((s) => ({ seq: s, name: tryGetSync(() => s.name), guid: core.readGuid(s) }));
  }

  async function activeEntry(project) {
    const a = await tryGet(() => project.getActiveSequence());
    return a ? { seq: a, name: tryGetSync(() => a.name), guid: core.readGuid(a) } : null;
  }

  const briefSeq = (e) => ({ sequence: e.name, guid: e.guid });
  const seqKey = (guid) => `sequence:${guid}`;

  /* The sequence `ref` names (a guid, else an exact name), or the active one when ref is absent:
     {seq, name, guid, active}. Refused: no such sequence, a name several share, a guid this build cannot read. */
  async function sequenceTarget(project, ref) {
    const act = await activeEntry(project);
    let hit;
    if (ref === undefined || ref === null) {
      if (!act) throw new BridgeError("NO_SEQUENCE", "Project has no active sequence: name one with `sequence`.");
      hit = act;
    } else {
      shared.requireName(ref, "sequence");
      const all = await sequenceList(project);
      let hits = all.filter((e) => e.guid !== null && e.guid === ref);
      if (!hits.length) hits = all.filter((e) => e.name === ref);
      if (!hits.length) {
        throw new BridgeError("NOT_FOUND", `No sequence with guid or name "${ref}" in this project.`,
          { data: { sequences: all.map(briefSeq) } });
      }
      if (hits.length > 1) {
        throw new BridgeError("AMBIGUOUS", `${hits.length} sequences are named "${ref}": pass its guid (list_sequences).`,
          { data: { sequences: hits.map(briefSeq) } });
      }
      hit = hits[0];
    }
    if (!hit.guid) {
      throw new BridgeError("UNSUPPORTED", `The guid of sequence "${hit.name}" is unreadable on this build, so it could ` +
        "not be found again to read the change back; nothing was changed.");
    }
    return Object.assign(hit, { active: !!act && act.guid === hit.guid });
  }

  /* The sequence again, as a fresh object (one fetched before a transaction may be invalid after it), or null. */
  async function refetch(project, guid) {
    return (await sequenceList(project)).find((e) => e.guid === guid) || null;
  }

  async function refetchOrThrow(project, t) {
    const e = await refetch(project, t.guid);
    if (!e) throw new BridgeError("NOT_FOUND", `Sequence "${t.name}" (${t.guid}) is no longer in the project.`);
    return e;
  }

  /* Ticks per frame of a sequence and half a frame in seconds (the tolerance of a time read back). */
  async function gridOf(seq) {
    const frameTicks = await core.frameTicksOf(seq);
    return { frameTicks, half: frameTicks / TPS / 2 };
  }

  /* After a call that may have made a new sequence active: put `prev` back. -> {activeChangedByPremiere,
     activeRestored (null when nothing changed), active (the name now)} */
  async function keepActive(project, prev) {
    const now = await activeEntry(project);
    const changed = !!prev && (!now || now.guid !== prev.guid);
    const out = { activeChangedByPremiere: changed, activeRestored: null, active: now ? now.name : null };
    if (!prev && now) out.note = `there was no active sequence; "${now.name}" is active now`;
    if (!changed) return out;
    const back = await refetch(project, prev.guid);
    if (back && core.isFn(project, "setActiveSequence")) await tryGet(() => project.setActiveSequence(back.seq));
    // read again for about a second: a quick second switch landed late on 27.1 (6 Nov 2026, set_active_sequence).
    // A switch Premiere makes later than that, after createSequence has returned, cannot be seen here.
    let after = await activeEntry(project);
    for (const ms of RESTORE_READS_MS) {
      if (after && after.guid === prev.guid) break;
      await core.sleep(ms);
      after = await activeEntry(project);
    }
    out.activeRestored = !!after && after.guid === prev.guid;
    out.active = after ? after.name : null;
    return out;
  }

  /* Run a Project / Sequence call that makes sequences: the list before and after, the new ones, and the active
     sequence put back if Premiere switched to a new one. -> {returned, fresh: [{name, guid}], ...keepActive} */
  async function making(project, call) {
    const before = await sequenceList(project);
    const prev = await activeEntry(project);
    const returned = await call();
    const after = await sequenceList(project);
    const fresh = after.filter((e) => !before.some((b) => b.guid === e.guid)).map(briefSeq);
    const kind = isPrimitive(returned) ? returned : returned ? "object" : null;
    return Object.assign({ returned: kind, fresh }, await keepActive(project, prev));
  }

  /* A new sequence's read-back: exactly one new sequence (named `name` when given), the active sequence kept. */
  function madeBack(m, name) {
    if (!m) return { readBack: { ran: false }, verified: false };
    const one = m.fresh.length === 1 && (name === undefined || m.fresh[0].sequence === name);
    const rb = { created: m.fresh.length === 1 ? { name: m.fresh[0].sequence, guid: m.fresh[0].guid } : null,
      newSequences: m.fresh, returned: m.returned, active: m.active, activeChangedByPremiere: m.activeChangedByPremiere,
      activeRestored: m.activeRestored };
    if (m.activeChangedByPremiere) {
      rb.note = m.activeRestored ? "Premiere switched the active sequence; the previous one was made active again"
        : "Premiere switched the active sequence and the previous one could not be made active again";
    } else if (m.note) {
      rb.note = m.note;
    }
    return { readBack: rb, verified: one && !(m.activeChangedByPremiere && m.activeRestored !== true) };
  }

  async function refuseTakenName(project, name) {
    shared.requireName(name, "name");
    const all = await sequenceList(project);
    if (all.some((e) => e.name === name)) {
      throw new BridgeError("PRECONDITION_FAILED", `A sequence named "${name}" already exists; nothing was created.`);
    }
  }

  /* ---------- settings values ---------- */

  /* Check a set_settings value (plan time). */
  function checkSetting(s, v) {
    const where = `${s.key}`;
    if (s.kind === "rate" && !(typeof v === "number" && v > 0)) throw bad(`${where} must be a positive number`);
    if (s.kind === "boolean" && typeof v !== "boolean") throw bad(`${where} must be true or false`);
    if (s.kind === "plain" && !(typeof v === "string" || (typeof v === "number" && Number.isFinite(v)))) {
      throw bad(`${where} must be a string or a number (as sequence.settings reads it)`);
    }
    if (s.kind === "rect" && !sizeOf(v)) throw bad(`${where} must be {width, height}`);
  }

  /* The host value a setter gets (build time: may create host objects). */
  function settingValue(s, v) {
    if (s.kind === "rate") return ppro.FrameRate.createWithValue(v);
    // display formats take a TimeDisplay object with its type set; a number or a constant is "Illegal Parameter type"
    // (live 27.1 b72, b72_settings_types)
    if (s.display) { const o = new ppro.TimeDisplay(); o.type = Number(constantOf(s, v)); return o; }
    if (s.kind === "par" || s.kind === "enum") return constantOf(s, v);
    if (s.kind === "rect") { const r = new ppro.RectF(); r.width = v.width; r.height = v.height; return r; }
    return v;
  }

  function settingMatches(s, got, want) {
    if (s.kind === "rate") { const n = rateOf(got); return n !== null && Math.abs(n - want) <= 1e-3 * Math.max(1, want / 100); }
    if (s.kind === "rect") { const g = sizeOf(got); return !!g && g.width === want.width && g.height === want.height; }
    const x = scalarOf(got);
    if (x === null) return false;
    if (s.kind === "boolean") return x === want || (typeof x === "number" && x === (want ? 1 : 0));
    if (s.kind === "par" || s.kind === "enum") {
      const c = constantOf(s, want);
      return String(x) === String(c) || String(x) === String(want) || (s.kind === "par" && String(x) === PIXEL_ASPECT[want]);
    }
    return String(x) === String(want);
  }

  /* ---------- the sequence.settings reply ---------- */

  async function describeSettings(t) {
    const seq = t.seq;
    const tb = await tryGet(() => seq.getTimebase());
    const n = Number(tb);
    const settings = core.isFn(seq, "getSettings") ? await tryGet(() => seq.getSettings()) : null;
    const entries = [];
    for (const s of SETTINGS) entries.push(await settingsRow(settings, s));
    entries.push(await readRow("zeroPoint", "Sequence#getZeroPoint", seq, "getZeroPoint", (v) => {
      const x = secs(v);
      return x === null ? plainOf(v) : x;
    }));
    entries.push(await readRow("videoTimeDisplayFormat", "Sequence#getSequenceVideoTimeDisplayFormat", seq,
      "getSequenceVideoTimeDisplayFormat"));
    entries.push(await readRow("audioTimeDisplayFormat", "Sequence#getSequenceAudioTimeDisplayFormat", seq,
      "getSequenceAudioTimeDisplayFormat"));
    entries.push(await readRow("doneAnalyzingForVideoEffects", "Sequence#isDoneAnalyzingForVideoEffects", seq,
      "isDoneAnalyzingForVideoEffects"));
    return {
      sequence: t.name, guid: t.guid, frameSize: await frameSizeOf(seq),
      timebase: tb === null ? null : String(tb), fps: n > 0 ? round3(TPS / n) : null,
      count: entries.length, entries,
    };
  }

  /* ---------- scene edit detection ---------- */

  async function countClips(seq) {
    let n = 0;
    for (const kind of ["video", "audio"]) {
      const count = await timeline.trackCount(seq, kind);
      for (let i = 0; i < count; i++) {
        n += (await timeline.clipItems(await timeline.getTrack(seq, kind, i), timeline.trackLabel(kind, i))).length;
      }
    }
    return n;
  }

  async function sceneCounts(project, seq) {
    return {
      markers: await tryGet(async () => (await shared.readMarkers(seq)).list.length),
      clips: await tryGet(() => countClips(seq)),
      projectItems: await tryGet(async () => (await projectLib.walkProject(project)).length),
    };
  }

  function sceneOperation(name) {
    const [constant, text] = SCENE_OPERATIONS[name];
    const c = tryGetSync(() => ppro.Constants.SequenceOperation[constant]);
    if (c !== null) return c;
    const own = tryGetSync(() => ppro.SequenceUtils[`SEQUENCE_OPERATION_${constant}`]);
    return own !== null ? own : text;
  }

  /* The project items behind track items, once each: [{ref, entry}] (entry: a walkProject entry, matched by getId,
     else by name and media path; a track item whose project item is not found is left out). */
  async function itemRefsOf(project, items) {
    const all = await projectLib.walkProject(project);
    const out = [];
    for (const it of items) {
      const pi = await tryGet(() => it.getProjectItem());
      if (!pi) continue;
      const id = core.isFn(pi, "getId") ? await tryGet(() => pi.getId()) : null;
      let hit = id !== null && id !== undefined && id !== "" ? all.find((e) => tryGetSync(() => e.item.getId()) === id) : null;
      if (!hit) {
        const clip = tryGetSync(() => ppro.ClipProjectItem.cast(pi)) || pi;
        const media = await tryGet(() => clip.getMediaFilePath());
        const same = [];
        for (const e of all) {
          if (e.clip.name === tryGetSync(() => pi.name) && (await tryGet(() => e.clip.getMediaFilePath())) === media) same.push(e);
        }
        hit = same.length === 1 ? same[0] : null;
      }
      if (!hit) continue;
      const ref = projectLib.itemRef(hit);
      if (!out.some((x) => x.ref === ref)) out.push({ ref, entry: hit });
    }
    return out;
  }

  /* How many markers a project item has (Markers.getMarkers(ClipProjectItem)), or null when it cannot be read. */
  async function itemMarkerCount(entry) {
    const obj = await tryGet(() => ppro.Markers.getMarkers(entry.clip || entry.item));
    const list = obj ? tryGetSync(() => obj.getMarkers(), null) : null;
    return Array.isArray(list) ? list.length : null;
  }

  /* {ref: count} for the refs given, each item found again by its ref now (objects may be stale after the call). */
  async function itemMarkerCounts(project, refs) {
    const out = {};
    const all = refs.length ? await tryGet(() => projectLib.walkProject(project), []) : [];
    for (const ref of refs) {
      const e = (all || []).find((x) => projectLib.itemRef(x) === ref);
      out[ref] = e ? await itemMarkerCount(e) : null;
    }
    return out;
  }

  /* Where new markers are: "sequence" and / or "item <ref>", comparing two scene-count reads. */
  function newMarkersWhere(before, after) {
    const where = [];
    if (typeof before.markers === "number" && typeof after.markers === "number" && after.markers > before.markers) where.push("sequence");
    for (const ref of Object.keys(before.itemMarkers || {})) {
      const a = (after.itemMarkers || {})[ref];
      const b = before.itemMarkers[ref];
      if (typeof a === "number" && typeof b === "number" && a > b) where.push(`item ${ref}`);
    }
    return where;
  }

  async function selectedItems(seq) {
    const sel = core.isFn(seq, "getSelection") ? await seq.getSelection() : null;
    const items = sel ? ((await tryGet(() => sel.getTrackItems(), [])) || []) : [];
    return { sel, items };
  }

  /* ---------- item refs ---------- */

  /* "bin/sub/name" -> {name, binPath}; a plain "name" is looked for anywhere (resolveClip's rules). */
  function parseRef(ref) {
    shared.requireName(ref, "items[]");
    const parts = ref.split("/");
    const name = parts.pop();
    return { name, binPath: ref.indexOf("/") >= 0 ? shared.trimPath(parts.join("/")) : undefined };
  }

  /* The bin path a sequence named `name` sits in (project tree), or null. */
  async function binOfSequence(project, name) {
    const tree = await projectLib.walkTree(project);
    for (const e of tree) {
      if (e.kind !== "clip" || e.name !== name) continue;
      if (await tryGet(() => e.clip.isSequence(), false)) return e.binPath;
    }
    return null;
  }

  return {
    ops: {
      "sequence.set_frame_size": {
        needs: "project",
        async plan(env, op) {
          for (const k of ["width", "height"]) {
            if (!(op[k] > 0) || op[k] % 2 !== 0) throw bad(`${k} must be a positive even number of pixels (${op[k]} given)`);
          }
          const t = await sequenceTarget(env.project, op.sequence);
          if (!core.isFn(t.seq, "createSetSettingsAction") || typeof ppro.RectF !== "function") {
            throw new BridgeError("UNSUPPORTED", "Sequence#createSetSettingsAction or ppro.RectF is not available on this Premiere build.");
          }
          const settings = await settingsOf(t.seq);
          if (!core.isFn(settings, "setVideoFrameRect")) {
            throw new BridgeError("UNSUPPORTED", "SequenceSettings#setVideoFrameRect is not available on this Premiere build.");
          }
          const want = { width: op.width, height: op.height };
          return {
            target: briefSeq(t), keys: [[seqKey(t.guid), "settings"]],
            before: { frameSize: await frameSizeOf(t.seq) }, after: { frameSize: want },
            build: () => {
              // a NEW RectF: editing the one getVideoFrameRect returns did not apply (27.1 b72)
              const r = new ppro.RectF();
              r.width = want.width;
              r.height = want.height;
              settings.setVideoFrameRect(r);
              return t.seq.createSetSettingsAction(settings);
            },
            async readBack() {
              // 27.1 b72: once, on a copy made a moment before, getFrameSize still gave the old size right after the
              // commit (the same request on a fresh copy read back fine): read again a few times before calling it failed
              let got = null;
              for (let attempt = 0; attempt < 5; attempt++) {
                if (attempt) await new Promise((resolve) => setTimeout(resolve, 200));
                const now = await refetch(env.project, t.guid);
                if (!now) return { readBack: { found: false }, verified: false };
                got = await frameSizeOf(now.seq);
                if (got && got.width === want.width && got.height === want.height) {
                  return { readBack: { frameSize: got, reads: attempt + 1 }, verified: true };
                }
              }
              return { readBack: { frameSize: got, reads: 5 }, verified: false };
            },
          };
        },
      },

      "sequence.set_settings": {
        needs: "project",
        async plan(env, op) {
          const given = SETTABLE.filter((s) => op[s.key] !== undefined && op[s.key] !== null);
          if (!given.length) throw bad(`give at least one of ${SETTABLE.map((s) => s.key).join(", ")}`);
          for (const s of given) checkSetting(s, op[s.key]);
          const t = await sequenceTarget(env.project, op.sequence);
          if (!core.isFn(t.seq, "createSetSettingsAction")) {
            throw new BridgeError("UNSUPPORTED", "Sequence#createSetSettingsAction is not available on this Premiere build.");
          }
          const settings = await settingsOf(t.seq);
          const missing = given.filter((s) => !core.isFn(settings, s.set)).map((s) => `SequenceSettings#${s.set}`);
          if (given.some((s) => s.kind === "rate") && !core.isFn(ppro.FrameRate, "createWithValue")) missing.push("FrameRate.createWithValue");
          if (given.some((s) => s.kind === "rect") && typeof ppro.RectF !== "function") missing.push("ppro.RectF");
          if (missing.length) {
            throw new BridgeError("UNSUPPORTED", `${missing.join(", ")} ${missing.length === 1 ? "is" : "are"} not available on this Premiere build; nothing was changed.`);
          }
          const before = {};
          for (const s of given) before[s.key] = (await settingsRow(settings, s)).value;
          const after = {};
          for (const s of given) after[s.key] = op[s.key];
          // the setters return Promises (live 27.1 b72): set (and await) them here, on this request's own copy of the
          // settings, before the Action is built; a setter not awaited before createSetSettingsAction was lost.
          // previewFileFormat before previewCodec (fix-live-7): a codec belongs to a preview file format, and live b72
          // (uxp_live_20261210_full2) "MPEG I-Frame" asked alone while the format was QuickTime read back unchanged;
          // in SETTINGS order the codec would be set first and the format after it
          for (const s of setOrder(given)) await settings[s.set](settingValue(s, op[s.key]));
          return {
            target: briefSeq(t), keys: [[seqKey(t.guid), "settings"]], before, after,
            build: () => t.seq.createSetSettingsAction(settings),
            async readBack() {
              const now = await refetch(env.project, t.guid);
              if (!now) return { readBack: { found: false }, verified: false };
              const fresh = await tryGet(() => now.seq.getSettings());
              const values = {};
              const ignored = [];
              const unreadable = [];
              for (const s of given) {
                const row = await settingsRow(fresh, s);
                values[s.key] = row.value;
                if (row.status !== "ok") unreadable.push(s.key);
                else if (!settingMatches(s, row.value, op[s.key])) ignored.push(s.key);
              }
              return { readBack: { values, ignored, unreadable }, verified: !ignored.length && !unreadable.length };
            },
          };
        },
      },

      "sequence.set_zero_point": {
        needs: "project",
        async plan(env, op) {
          const t = await sequenceTarget(env.project, op.sequence);
          if (!core.isFn(t.seq, "createSetZeroPointAction")) {
            throw new BridgeError("UNSUPPORTED", "Sequence#createSetZeroPointAction is not available on this Premiere build.");
          }
          const grid = await gridOf(t.seq);
          const ticks = core.seqTicks(op.seconds, grid.frameTicks);
          const want = ticks / TPS;
          return {
            target: briefSeq(t), keys: [[seqKey(t.guid), "zeroPoint"]],
            before: { zeroPointSeconds: secs(await tryGet(() => t.seq.getZeroPoint())) }, after: { zeroPointSeconds: want },
            build: () => t.seq.createSetZeroPointAction(core.tickTimeFromTicks(ticks)),
            async readBack() {
              const now = await refetch(env.project, t.guid);
              if (!now) return { readBack: { found: false }, verified: false };
              const got = secs(await tryGet(() => now.seq.getZeroPoint()));
              return { readBack: { zeroPointSeconds: got }, verified: near(got, want, grid.half) };
            },
          };
        },
      },

      "workarea.set": {
        needs: "project",
        direct: true,
        async plan(env, op) {
          const W = ppro.WorkAreaUtils;
          const hasIn = typeof op.inSeconds === "number";
          const hasOut = typeof op.outSeconds === "number";
          // both: setWorkAreaInOutPoints(seq, in, out); one: setWorkAreaInPoint(seq, in) / setWorkAreaOutPoint(seq, out)
          const method = hasIn && hasOut ? "setWorkAreaInOutPoints" : hasIn ? "setWorkAreaInPoint" : "setWorkAreaOutPoint";
          if (!W || !core.isFn(W, method) || !core.isFn(W, "getWorkAreaInPoint")) {
            throw new BridgeError("UNSUPPORTED", `WorkAreaUtils.${method} is not available on this Premiere build.`);
          }
          const t = await sequenceTarget(env.project, op.sequence);
          const grid = await gridOf(t.seq);
          const read = async (seq) => ({ inPoint: secs(await tryGet(() => W.getWorkAreaInPoint(seq))),
            outPoint: secs(await tryGet(() => W.getWorkAreaOutPoint(seq))) });
          const before = await read(t.seq);
          const inT = hasIn ? core.seqTicks(op.inSeconds, grid.frameTicks) : null;
          const outT = hasOut ? core.seqTicks(op.outSeconds, grid.frameTicks) : null;
          const inNow = inT !== null ? inT / TPS : before.inPoint;
          const outNow = outT !== null ? outT / TPS : before.outPoint;
          if (typeof inNow === "number" && typeof outNow === "number" && outNow <= inNow) {
            throw bad(hasIn && hasOut ? "outSeconds must be after inSeconds (on the frame grid)"
              : `the work area would end before it starts (in ${round3(inNow)} s, out ${round3(outNow)} s, on the frame grid)`);
          }
          const want = { inPoint: inNow, outPoint: outNow };
          return {
            target: briefSeq(t), keys: [[seqKey(t.guid), "workArea"]], before, after: Object.assign({ method }, want),
            async run() {
              const now = await refetchOrThrow(env.project, t);
              const T = core.tickTimeFromTicks;
              const ok = method === "setWorkAreaInOutPoints" ? await W.setWorkAreaInOutPoints(now.seq, T(inT), T(outT))
                : method === "setWorkAreaInPoint" ? await W.setWorkAreaInPoint(now.seq, T(inT))
                  : await W.setWorkAreaOutPoint(now.seq, T(outT));
              if (ok === false) throw new BridgeError("TRANSACTION_FAILED", `WorkAreaUtils.${method} returned false.`);
            },
            async readBack() {
              const now = await refetch(env.project, t.guid);
              if (!now) return { readBack: { found: false }, verified: false };
              const got = Object.assign({ method }, await read(now.seq));
              return { readBack: got, verified: near(got.inPoint, want.inPoint, grid.half) && near(got.outPoint, want.outPoint, grid.half) };
            },
          };
        },
      },

      "sequence.create": {
        needs: "project",
        direct: true,
        async plan(env, op) {
          const project = env.project;
          const method = op.presetPath ? "createSequenceWithPresetPath" : "createSequence";
          if (!core.isFn(project, method)) throw new BridgeError("UNSUPPORTED", `Project#${method} is not available on this Premiere build.`);
          await refuseTakenName(project, op.name);
          let made = null;
          return {
            target: { sequence: op.name, presetPath: op.presetPath || null }, keys: [[`sequence:new:${op.name}`, "create"]],
            after: { created: op.name },
            async run() {
              // createSequence(name) (its presetPath argument is deprecated) / createSequenceWithPresetPath(name, path)
              made = await making(project, () => (op.presetPath ? project.createSequenceWithPresetPath(op.name, op.presetPath)
                : project.createSequence(op.name)));
            },
            async readBack() {
              const r = madeBack(made, op.name);
              r.readBack.method = method;
              return r;
            },
          };
        },
      },

      "sequence.create_from_media": {
        needs: "project",
        direct: true,
        async plan(env, op) {
          const project = env.project;
          if (!core.isFn(project, "createSequenceFromMedia")) {
            throw new BridgeError("UNSUPPORTED", "Project#createSequenceFromMedia is not available on this Premiere build.");
          }
          await refuseTakenName(project, op.name);
          const all = await projectLib.walkProject(project);
          const entries = [];
          for (const ref of op.items) {
            const r = parseRef(ref);
            entries.push(await projectLib.resolveClip(project, r.name, r.binPath, all));
          }
          const binPath = typeof op.bin === "string" ? shared.trimPath(op.bin) : null;
          const folder = binPath === null ? null : await shared.binAt(project, binPath);
          let made = null;
          return {
            target: { sequence: op.name, items: entries.map(projectLib.itemRef), bin: binPath },
            keys: [[`sequence:new:${op.name}`, "create"]],
            after: { created: op.name, bin: binPath },
            async run() {
              const items = entries.map((e) => e.item);
              // createSequenceFromMedia(name, clipProjectItems, targetBin?)
              made = await making(project, () => (folder ? project.createSequenceFromMedia(op.name, items, folder)
                : project.createSequenceFromMedia(op.name, items)));
            },
            async readBack() {
              const r = madeBack(made, op.name);
              if (made && made.fresh.length === 1) {
                const at = await tryGet(() => binOfSequence(project, op.name));
                r.readBack.bin = at;
                if (binPath !== null && at !== binPath) r.verified = false;
              }
              return r;
            },
          };
        },
      },

      "sequence.open": {
        needs: "project",
        direct: true,
        async plan(env, op) {
          const project = env.project;
          if (!core.isFn(project, "openSequence")) throw new BridgeError("UNSUPPORTED", "Project#openSequence is not available on this Premiere build.");
          const t = await sequenceTarget(project, op.sequence);
          let returned;
          return {
            target: briefSeq(t), keys: [[seqKey(t.guid), "open"]], before: { active: t.active }, after: { active: true },
            async run() {
              const now = await refetchOrThrow(project, t);
              returned = await project.openSequence(now.seq);
            },
            async readBack() {
              const act = await activeEntry(project);
              const rb = { returned: isPrimitive(returned) ? returned : null, active: act ? act.name : null,
                activeGuid: act ? act.guid : null };
              return { readBack: rb, verified: returned !== false && !!act && act.guid === t.guid };
            },
          };
        },
      },

      "sequence.close": {
        needs: "project",
        direct: true,
        async plan(env, op) {
          const project = env.project;
          if (!core.isFn(project, "closeSequence")) throw new BridgeError("UNSUPPORTED", "Project#closeSequence is not available on this Premiere build.");
          const t = await sequenceTarget(project, op.sequence);
          let returned;
          return {
            target: briefSeq(t), keys: [[seqKey(t.guid), "open"]], before: { active: t.active }, after: { open: false },
            async run() {
              const now = await refetchOrThrow(project, t);
              returned = await project.closeSequence(now.seq);
            },
            async readBack() {
              const still = await refetch(project, t.guid);
              const act = await activeEntry(project);
              const rb = { returned: isPrimitive(returned) ? returned : null, inProject: !!still,
                active: act ? act.name : null, activeGuid: act ? act.guid : null };
              return { readBack: rb, verified: returned !== false && !!still && !(act && act.guid === t.guid) };
            },
          };
        },
      },

      "sequence.delete": {
        needs: "project",
        removes: true,
        direct: true,
        async plan(env, op) {
          const project = env.project;
          if (!core.isFn(project, "deleteSequence")) throw new BridgeError("UNSUPPORTED", "Project#deleteSequence is not available on this Premiere build.");
          const t = await sequenceTarget(project, op.sequence);
          if (t.active) {
            throw new BridgeError("PRECONDITION_FAILED", `"${t.name}" is the active sequence; make another one active first ` +
              "(set_active_sequence). Nothing was deleted.");
          }
          return {
            target: briefSeq(t), keys: [[seqKey(t.guid), "*"]], before: { sequence: t.name, guid: t.guid }, after: { deleted: true },
            async run() {
              const now = await refetchOrThrow(project, t);
              const act = await activeEntry(project);
              if (act && act.guid === t.guid) {
                throw new BridgeError("PRECONDITION_FAILED", `"${t.name}" became the active sequence; it was not deleted.`);
              }
              if ((await project.deleteSequence(now.seq)) === false) {
                throw new BridgeError("TRANSACTION_FAILED", `Project#deleteSequence returned false for "${t.name}".`);
              }
            },
            async readBack() {
              const left = await sequenceList(project);
              const gone = !left.some((e) => e.guid === t.guid);
              return { readBack: { deleted: gone, sequenceCount: left.length }, verified: gone };
            },
          };
        },
      },

      "sequence.subsequence": {
        needs: "project",
        direct: true,
        async plan(env, op) {
          const project = env.project;
          const t = await sequenceTarget(project, op.sequence);
          if (!core.isFn(t.seq, "createSubsequence")) {
            throw new BridgeError("UNSUPPORTED", "Sequence#createSubsequence is not available on this Premiere build.");
          }
          const grid = await gridOf(t.seq);
          const points = async (seq) => ({ inPoint: shared.unsetPoint(await tryGet(() => seq.getInPoint())),
            outPoint: shared.unsetPoint(await tryGet(() => seq.getOutPoint())) });
          const expect = typeof op.fromSeconds === "number"
            ? { inPoint: core.seqTicks(op.fromSeconds, grid.frameTicks) / TPS, outPoint: core.seqTicks(op.toSeconds, grid.frameTicks) / TPS }
            : null;
          if (expect && expect.outPoint <= expect.inPoint) throw bad("toSeconds must be after fromSeconds (on the frame grid)");
          let made = null;
          let range = null;
          return {
            target: briefSeq(t), keys: [[seqKey(t.guid), "subsequence"]], before: await points(t.seq),
            after: Object.assign({ subsequence: true }, expect ? { range: expect } : {}),
            async run() {
              const now = await refetchOrThrow(project, t);
              range = await points(now.seq);
              if (range.inPoint === null || range.outPoint === null || range.outPoint <= range.inPoint) {
                throw new BridgeError("PRECONDITION_FAILED", `"${t.name}" has no in and out point: set them first ` +
                  "(sequence.set_in_out before this op, in the same request). No subsequence was made.", { data: range });
              }
              if (expect && !(near(range.inPoint, expect.inPoint, grid.half) && near(range.outPoint, expect.outPoint, grid.half))) {
                throw new BridgeError("PRECONDITION_FAILED", `"${t.name}" runs from ${round3(range.inPoint)}s to ` +
                  `${round3(range.outPoint)}s (in / out), not ${round3(expect.inPoint)}-${round3(expect.outPoint)}s: set them ` +
                  "first (sequence.set_in_out before this op). No subsequence was made.", { data: range });
              }
              // createSubsequence(ignoreTrackTargeting)
              made = await making(project, () => now.seq.createSubsequence(op.ignoreTrackTargeting === true));
            },
            async readBack() {
              const r = madeBack(made);
              r.readBack.range = range;
              return r;
            },
          };
        },
      },

      "scene.detect_edits": {
        needs: "sequence",
        direct: true,
        async plan(env, op) {
          const U = ppro.SequenceUtils;
          if (!U || !core.isFn(U, "performSceneEditDetectionOnSelection")) {
            throw new BridgeError("UNSUPPORTED", "SequenceUtils.performSceneEditDetectionOnSelection is not available on this Premiere build.");
          }
          const name = op.operation || "markers";
          const operation = sceneOperation(name);
          const seq = env.sequence;
          const guid = core.readGuid(seq);
          const { items } = await selectedItems(seq);
          if (!items.length) {
            throw new BridgeError("PRECONDITION_FAILED", `Nothing is selected in the Timeline of "${seq.name}": select the ` +
              "clips first (select_items). Nothing was changed.");
          }
          const before = await sceneCounts(env.project, seq);
          // markers may land on the clips' project items, not the sequence (live b72: none on the sequence in 20 s)
          const refs = (await itemRefsOf(env.project, items)).map((x) => x.ref);
          before.itemMarkers = await itemMarkerCounts(env.project, refs);
          let returned;
          const call = { selection: "Sequence#getSelection (the Timeline selection, e.g. made by select_items)",
            passed: null, promise: null, resolvedMs: null, resolved: null };
          return {
            target: { sequence: seq.name, guid, selected: items.length }, keys: [[seqKey(guid), "sceneDetection"]],
            before, after: { operation: name },
            async run() {
              const act = await activeEntry(env.project);
              if (!act || act.guid !== guid) {
                throw new BridgeError("PRECONDITION_FAILED", `"${seq.name}" is no longer the active sequence; scene edit ` +
                  "detection was not run.");
              }
              const { sel, items: now } = await selectedItems(act.seq);
              if (!now.length) throw new BridgeError("PRECONDITION_FAILED", "The Timeline selection is empty now; scene edit detection was not run.");
              // performSceneEditDetectionOnSelection(SequenceOperation, TrackItemSelection): Promise<boolean> (Adobe's
              // reference); what it resolves to and when is recorded (live b72: true, and nothing appeared in 20 s)
              call.passed = now.length;
              const t0 = Date.now();
              const p = U.performSceneEditDetectionOnSelection(operation, sel);
              call.promise = !!p && typeof p.then === "function";
              returned = call.promise ? await p : p;
              call.resolvedMs = Date.now() - t0;
              call.resolved = isPrimitive(returned) || returned === null || returned === undefined ? (returned === undefined ? "undefined" : returned)
                : tryGetSync(() => Object.prototype.toString.call(returned));
            },
            async readBack() {
              const act = await activeEntry(env.project);
              const after = act ? await sceneCounts(env.project, act.seq) : null;
              if (after) after.itemMarkers = await itemMarkerCounts(env.project, refs);
              // the call returns before the detection is done (Promise<boolean>): newMarkersOn may still be empty;
              // poll query markers / markers.details {item} for the items in itemMarkers
              return { readBack: { returned: isPrimitive(returned) ? returned : null, operation: name, before, after,
                newMarkersOn: after ? newMarkersWhere(before, after) : [], call }, verified: returned === true };
            },
          };
        },
      },
    },

    queries: {
      "sequence.settings": async (p, ctx) => {
        const project = await core.requireProject(ctx);
        const t = await sequenceTarget(project, p.sequence);
        return Object.assign({ what: "sequence.settings" }, await describeSettings(t));
      },

      "workarea": async (p, ctx) => {
        const project = await core.requireProject(ctx);
        const t = await sequenceTarget(project, p.sequence);
        const W = ppro.WorkAreaUtils;
        if (!W || !core.isFn(W, "getWorkAreaInPoint") || !core.isFn(W, "getWorkAreaOutPoint")) {
          throw new BridgeError("UNSUPPORTED", "WorkAreaUtils is not available on this Premiere build.");
        }
        return {
          what: "workarea", sequence: t.name, guid: t.guid,
          inPoint: secs(await tryGet(() => W.getWorkAreaInPoint(t.seq))),
          outPoint: secs(await tryGet(() => W.getWorkAreaOutPoint(t.seq))),
        };
      },
    },
  };
};
