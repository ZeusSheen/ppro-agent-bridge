/*
 * handlers_edit: project and timeline writes (import media, place clips, interpret footage,
 * markers, remove clips). Every write goes through core.runTransaction with a labelled undo step.
 * Factory module returning {actionName: async function (params, ctx)}.
 * deps: { ppro, core, timeline, projectLib }
 */
module.exports = function (deps) {
  const ppro = deps.ppro;
  const core = deps.core;
  const timeline = deps.timeline;
  const projectLib = deps.projectLib;
  const capabilities = deps.capabilities;
  const BridgeError = core.BridgeError;
  const secs = core.secs;
  const atTime = core.atTime;    // source in/out points only
  const seqTime = core.seqTime;  // sequence positions, ends, offsets: whole frames, exact ticks
  const EPS = core.EPS;

  /* ---------- razor helpers ---------- */

  const TRACK_RE = /^([VvAa])([1-9][0-9]*)$/;  // the same labels as handlers_ops.js parseTrack
  const EXACT_S = 1e-9;     // "exactly at the cut": well under one tick of rounding through seconds
  const SOURCE_S = 1e-6;    // source continuity: out point of the left piece = in point of the right one

  /* {kind, index, label} of "V2" / "A1"; BAD_PARAMS otherwise. */
  function razorTrack(text) {
    const m = TRACK_RE.exec(String(text));
    if (!m) throw new BridgeError("BAD_PARAMS", `track "${text}" is not a track label (V1, V2, ... or A1, A2, ...)`);
    const kind = m[1].toUpperCase() === "V" ? "video" : "audio";
    const index = Number(m[2]) - 1;
    return { kind, index, label: timeline.trackLabel(kind, index) };
  }

  const clipView = (d) => ({ name: d.name, start: d.start, end: d.end, inPoint: d.inPoint, outPoint: d.outPoint });

  /* The clips of one track that touch the cut (an edge within half a frame of it, or across it), in start order. */
  async function clipsAtCut(sequence, kind, index, cut, half) {
    const label = timeline.trackLabel(kind, index);
    const track = await timeline.getTrack(sequence, kind, index);
    const out = [];
    for (const it of await timeline.clipItems(track, label)) {
      const d = timeline.requireSpan(await timeline.describeItem(it), label);
      if (d.start <= cut + half && d.end >= cut - half) out.push(clipView(d));
    }
    return out.sort((a, b) => a.start - b.start);
  }

  /* The clip strictly across the cut: no edge within half a frame of it (editing.py _clip_at, the fake's razor). */
  const across = (list, cut, half) => list.find((d) => d.start < cut - half && d.end > cut + half) || null;

  /* After a razor: `was` (the clip across the cut before) now ends exactly at the cut and a piece starts there, its
   * source continuing (left out point = right in point), the outer edges unchanged. */
  function isSplit(was, after, cut) {
    const left = after.find((d) => d.name === was.name && Math.abs(d.start - was.start) <= EXACT_S &&
      Math.abs(d.end - cut) <= EXACT_S);
    const right = after.find((d) => d.name === was.name && Math.abs(d.start - cut) <= EXACT_S &&
      Math.abs(d.end - was.end) <= EXACT_S);
    return !!(left && right && left.outPoint !== null && right.inPoint !== null &&
      Math.abs(left.outPoint - right.inPoint) <= SOURCE_S &&
      (left.inPoint === null || was.inPoint === null || Math.abs(left.inPoint - was.inPoint) <= SOURCE_S) &&
      (right.outPoint === null || was.outPoint === null || Math.abs(right.outPoint - was.outPoint) <= SOURCE_S));
  }

  return {
    /*
     * Import media files into the project root, or into a named top-level bin.
     * params: { paths: [absolute file paths], bin?: "bin name" (created if missing) }
     */
    async import_media(params, ctx) {
      const project = await core.requireProject(ctx);
      const names = async () => (await projectLib.walkProject(project)).map((e) => e.clip.name);
      const before = await names();

      // importFiles(paths, suppressUI, targetBin: ProjectItem, asNumberedStills).
      // Premiere 27.x type-checks targetBin strictly — passing `undefined` throws
      // "Illegal Parameter type" — so resolve a real bin. Root first; some builds
      // only accept the ProjectItem from getInsertionBin(), so fall back to it.
      let ok;
      if (params.bin) {
        const bin = await projectLib.resolveBin(project, params.bin, ctx);
        ctx.sideEffect();
        try {
          ok = await project.importFiles(params.paths, true, bin, false);
        } catch (e) {
          throw new BridgeError("IMPORT_FAILED", `importFiles failed: ${core.errorMessage(e)}`);
        }
      } else {
        ctx.sideEffect();
        try {
          ok = await project.importFiles(params.paths, true, await project.getRootItem(), false);
        } catch (eRoot) {
          try {
            ok = await project.importFiles(params.paths, true, await project.getInsertionBin(), false);
          } catch (eIns) {
            throw new BridgeError("IMPORT_FAILED", `importFiles failed (root bin: ${core.errorMessage(eRoot)}; ` +
              `insertion bin: ${core.errorMessage(eIns)})`);
          }
        }
      }
      if (!ok) throw new BridgeError("IMPORT_FAILED", "importFiles returned false.");

      // Report the project item names that appeared, so callers can address them in insert_clip.
      // Multiset diff: a re-imported file shows up again and signals a duplicate name.
      const pool = [...before];
      const newItems = (await names()).filter((n) => {
        const i = pool.indexOf(n);
        if (i >= 0) { pool.splice(i, 1); return false; }
        return true;
      });
      return { imported: true, count: params.paths.length, bin: params.bin || null, newItems };
    },

    /*
     * Place a clip (or a source range of it — a "sentence") on the timeline.
     * params: { itemName, binPath?, atSeconds = 0, videoTrack = 0, audioTrack = 0 (0-based, must exist),
     *           mode = "overwrite" | "insert", inSeconds?, outSeconds? (source range), undoLabel? }
     * The clip starts on the frame nearest atSeconds (exact ticks); in/out are source times.
     * With in/out given, runs three transactions: set source in/out -> place -> clear in/out.
     * Each is one undo step, labelled. The range is cleared even when placing fails, so the
     * source item is never left trimmed.
     */
    async insert_clip(params, ctx) {
      core.requireText(params, ["itemName"]);
      const hasRange = typeof params.inSeconds === "number" && typeof params.outSeconds === "number";
      if (hasRange && params.outSeconds <= params.inSeconds) {
        throw new BridgeError("BAD_PARAMS", "outSeconds must be greater than inSeconds.");
      }
      const { project, sequence } = await core.requireSequence(ctx);
      const hit = await projectLib.resolveClip(project, params.itemName, params.binPath);

      const atSeconds = params.atSeconds || 0;
      const vTrack = params.videoTrack || 0;
      const aTrack = params.audioTrack || 0;
      const mode = params.mode === "insert" ? "insert" : "overwrite";
      const label = params.undoLabel || `Agent: place ${params.itemName} @${atSeconds}s`;

      // Premiere adds a track for an index past the end; refuse instead, before any transaction.
      for (const [kind, idx] of [["video", vTrack], ["audio", aTrack]]) {
        const count = await timeline.trackCount(sequence, kind);
        if (idx < 0 || idx >= count) {
          throw new BridgeError("NOT_FOUND", `${timeline.trackLabel(kind, idx)} does not exist (sequence has ${count} ${kind} tracks).`);
        }
      }
      const frameTicks = await core.frameTicksOf(sequence);

      const step = (name, fn) => {
        try { return fn(); } catch (e) { throw core.prefixError(e, `[${name}] `); }
      };

      let rangeOk = false;
      if (hasRange) {
        step("set source in/out", () => core.runTransaction(project, label + " [1/3 set range]",
          () => hit.clip.createSetInOutPointsAction(atTime(params.inSeconds), atTime(params.outSeconds)), ctx));
        rangeOk = true;
      }

      const sequenceEditor = ppro.SequenceEditor.getEditor(sequence);
      let placeError = null;
      try {
        step("place on timeline", () => core.runTransaction(project, label + (hasRange ? " [2/3 place]" : ""), () => {
          const at = seqTime(atSeconds, frameTicks);
          return (mode === "insert")
            ? sequenceEditor.createInsertProjectItemAction(hit.item, at, vTrack, aTrack, true)
            : sequenceEditor.createOverwriteItemAction(hit.item, at, vTrack, aTrack);
        }, ctx));
      } catch (e) {
        placeError = e;
      } finally {
        if (rangeOk) {
          try {
            step("clear source in/out", () => core.runTransaction(project, label + " [3/3 clear range]",
              () => hit.clip.createClearInOutPointsAction(), ctx));
          } catch (e) {
            // The clear did not land: the source item stays trimmed (outcome by the side-effect rule).
            const msg = `${core.errorMessage(e)} (the source range is still set on "${params.itemName}")`;
            if (!placeError) throw new BridgeError(core.codeOf(e), msg);
            throw new BridgeError(core.codeOf(placeError), `${core.errorMessage(placeError)}; also ${msg}`);
          }
        }
      }
      if (placeError) {
        // Place failed. With a range, both range steps committed and cancel out: the timeline and the
        // source item are as before (only undo history entries remain).
        const opts = rangeOk ? { outcome: "not_committed" } : undefined;
        throw new BridgeError(core.codeOf(placeError),
          core.errorMessage(placeError) + (rangeOk ? " (committed: [1/3 set range], [3/3 clear range])" : ""), opts);
      }

      return {
        placed: true, itemName: params.itemName, mode,
        atSeconds, videoTrack: vTrack, audioTrack: aTrack,
        sourceRange: hasRange ? [params.inSeconds, params.outSeconds] : "whole clip",
        undoLabel: label,
      };
    },

    /*
     * Interpret footage: override the frame rate of project items (e.g. 60 -> 59.94).
     * Interpretation changes every use of the item in every sequence, so each
     * reference must name exactly one item; same-named items need a binPath.
     * params: { items: [{ name, binPath? }] (or legacy itemNames: [...]), fps, undoLabel? }
     */
    async set_fps(params, ctx) {
      const refs = Array.isArray(params.items) && params.items.length ? params.items
        : (Array.isArray(params.itemNames) ? params.itemNames.map((name) => ({ name })) : []);
      const project = await core.requireProject(ctx);
      const entries = await projectLib.walkProject(project);
      const hits = [];
      const notFound = [];
      for (const r of refs) {
        const matches = projectLib.matchClips(entries, r.name, r.binPath);
        if (!matches.length) notFound.push(r.name);
        else if (matches.length > 1) {
          throw new BridgeError("AMBIGUOUS", `${matches.length} project items are named "${r.name}" (` +
            matches.map(projectLib.itemRef).join(", ") + "). Name one with its bin path.");
        } else hits.push(matches[0]);
      }
      if (notFound.length) throw new BridgeError("NOT_FOUND", `No clip named: ${notFound.join(", ")}`);
      for (const h of hits) {
        if (projectLib.jobs.runningFor(await projectLib.clipKey(h))) {
          throw new BridgeError("TRANSCRIBE_RUNNING", `Speech-to-Text is running on "${projectLib.itemRef(h)}"; wait for it.`);
        }
      }
      const label = params.undoLabel || `Agent: interpret ${hits.length} clip(s) at ${params.fps} fps`;
      core.runTransaction(project, label, () => hits.map((h) => h.clip.createSetOverrideFrameRateAction(params.fps)), ctx);
      return { fps: params.fps, items: hits.map(projectLib.itemRef), undoLabel: label };
    },

    /*
     * Add a sequence marker (e.g. a fact-check flag the editor sees in the timeline).
     * params: { atSeconds, name, comments?, durationSeconds = 0,
     *           type = "Comment" | "Chapter" | "Segmentation" | "WebLink", colorIndex?, undoLabel? }
     */
    async add_marker(params, ctx) {
      core.requireText(params, ["name"]);
      const { project, sequence } = await core.requireSequence(ctx);
      const type = params.type || "Comment";
      const dur = typeof params.durationSeconds === "number" ? params.durationSeconds : 0;
      const frameTicks = await core.frameTicksOf(sequence);
      const atTicks = core.seqTicks(params.atSeconds, frameTicks);  // on a frame, like every sequence edge
      const markers = await ppro.Markers.getMarkers(sequence);
      const label = params.undoLabel || `Agent: marker "${params.name}" @${params.atSeconds}s`;
      core.runTransaction(project, label, () => markers.createAddMarkerAction(
        params.name, type,
        core.tickTimeFromTicks(atTicks),
        ppro.TickTime.createWithSeconds(dur),
        params.comments || ""
      ), ctx);

      let colorSet = false;
      if (typeof params.colorIndex === "number") {
        const fresh = await ppro.Markers.getMarkers(sequence);
        const mine = (fresh.getMarkers() || []).filter((m) =>
          m.getName() === params.name && Math.abs(secs(m.getStart()) - atTicks / core.TICKS_PER_SECOND) < EPS);
        const m = mine[mine.length - 1];
        if (m) {
          core.runTransaction(project, label + " [color]", () => m.createSetColorByIndexAction(params.colorIndex), ctx);
          colorSet = true;
        }
      }
      return { added: true, name: params.name, atSeconds: params.atSeconds, durationSeconds: dur, type, colorSet, undoLabel: label };
    },

    /*
     * Remove clips from the given tracks within [fromSeconds, toSeconds].
     * mode "inside" (default) only takes clips entirely inside the range;
     * "overlap" takes any clip touching it. One undo step.
     * params: { videoTracks: [], audioTracks: [], fromSeconds, toSeconds, mode?, ripple = false, dryRun?, undoLabel? }
     */
    async remove_items(params, ctx) {
      const vts = params.videoTracks || [];
      const ats = params.audioTracks || [];
      const { project, sequence } = await core.requireSequence(ctx);
      const mode = params.mode === "overlap" ? "overlap" : "inside";

      const targets = [];
      for (const [kind, list] of [["video", vts], ["audio", ats]]) {
        for (const idx of list) {
          const track = await timeline.getTrack(sequence, kind, idx);
          const label = timeline.trackLabel(kind, idx);
          for (const it of await timeline.clipItems(track, label)) {
            const d = timeline.requireSpan(await timeline.describeItem(it), label);
            const hit = mode === "inside"
              ? d.start >= params.fromSeconds - EPS && d.end <= params.toSeconds + EPS
              : timeline.overlaps(d, params.fromSeconds, params.toSeconds);
            if (hit) targets.push({ it, desc: Object.assign({ track: label }, d) });
          }
        }
      }
      const removed = targets.map((t) => t.desc);
      if (params.dryRun || !targets.length) return { dryRun: !!params.dryRun, mode, removed };

      const label = params.undoLabel || `Agent: remove ${targets.length} clip(s) ${params.fromSeconds}–${params.toSeconds}s`;
      const editor = ppro.SequenceEditor.getEditor(sequence);
      const mediaAny = (ppro.Constants && ppro.Constants.MediaType && ppro.Constants.MediaType.ANY);
      let err = null;
      // The selection only lives inside this callback — no awaits in here.
      ppro.TrackItemSelection.createEmptySelection((sel) => {
        try {
          for (const t of targets) sel.addItem(t.it, true);
          core.runTransaction(project, label, () => editor.createRemoveItemsAction(sel, !!params.ripple, mediaAny, false), ctx);
        } catch (e) { err = e; }
      });
      if (err) throw err;
      return { dryRun: false, mode, removed, undoLabel: label };
    },

    /*
     * Remove bins and/or project items from the project in one undo step; the media files on disk stay. Refused
     * before anything changes when a sequence still uses one of the items (Premiere would take those clips out of
     * the sequence too: IN_USE), when a sequence would go with them (UNSUPPORTED), or for the root bin. Every
     * sequence is read strictly: a read that fails refuses the removal instead of counting an item as unused.
     * Items are matched to clips by ProjectItem#getId (else name + media path). Read back afterwards (remaining).
     * params: { bins?: ["Bin/Sub bin"], items?: [{ name, binPath? }], dryRun?, undoLabel? }
     */
    async remove_project_items(params, ctx) {
      const project = await core.requireProject(ctx);
      const tree = await projectLib.walkTree(project);
      const clips = tree.filter((e) => e.kind === "clip");
      const targets = [];
      for (const raw of params.bins || []) {
        const p = String(raw).replace(/^\/+|\/+$/g, "");
        if (!p) throw new BridgeError("BAD_PARAMS", "The root bin cannot be removed: name a bin inside it.");
        const bin = tree.find((e) => e.kind === "bin" && e.path === p);
        if (!bin) {
          throw new BridgeError("NOT_FOUND", `No bin "${p}". Bins: ` +
            (tree.filter((e) => e.kind === "bin").map((e) => e.path).join(" | ") || "none"));
        }
        targets.push(bin);
      }
      for (const it of params.items || []) {
        const matches = projectLib.matchClips(clips, it.name, it.binPath);
        if (matches.length > 1) {
          throw new BridgeError("AMBIGUOUS", `${matches.length} project items are named "${it.name}" (` +
            matches.map((m) => m.path).join(", ") + "). Name the one to remove with its bin path.");
        }
        targets.push(matches[0] || (await projectLib.resolveClip(project, it.name, it.binPath, clips)));
      }
      const within = (e, bin) => e.binPath === bin.path || e.binPath.indexOf(bin.path + "/") === 0;
      const doomed = [];
      for (const t of targets) {
        for (const e of [t].concat(t.kind === "bin" ? tree.filter((x) => within(x, t)) : [])) {
          if (doomed.indexOf(e) < 0) doomed.push(e);
        }
      }
      // One remove action per target that is not already inside a bin being removed.
      const acts = targets.filter((t, i) => targets.indexOf(t) === i &&
        !targets.some((b) => b !== t && b.kind === "bin" && within(t, b)));

      const keyOf = async (item) => {
        let id = null;
        try { id = core.isFn(item, "getId") ? item.getId() : null; } catch (e) { id = null; }
        if (id !== null && id !== undefined && id !== "") return `id:${id}`;
        const clip = ppro.ClipProjectItem.cast(item);
        return `ref:${item.name}|${clip ? await core.tryGet(() => clip.getMediaFilePath(), "") : "bin"}`;
      };
      const items = [];
      const keys = new Map();  // key -> path, for the clips (sequences included) that would go
      for (const e of doomed) {
        const d = { ref: e.path, kind: e.kind, mediaPath: null };
        if (e.kind === "clip") {
          let isSeq;
          try { isSeq = await e.clip.isSequence(); } catch (err) { isSeq = null; }
          d.kind = isSeq === null ? "unknown" : isSeq ? "sequence" : "clip";
          if (d.kind === "clip") d.mediaPath = await core.tryGet(() => e.clip.getMediaFilePath(), null);
          keys.set(await keyOf(e.item), e.path);
        }
        items.push(d);
      }

      const inUse = [];
      if (keys.size) {
        try {
          for (const s of (await project.getSequences()) || []) {
            for (const kind of ["video", "audio"]) {
              const count = kind === "video" ? await s.getVideoTrackCount() : await s.getAudioTrackCount();
              for (let i = 0; i < count; i++) {
                const track = kind === "video" ? await s.getVideoTrack(i) : await s.getAudioTrack(i);
                for (const it of await timeline.clipItems(track, `${timeline.trackLabel(kind, i)} of "${s.name}"`)) {
                  const pi = await it.getProjectItem();
                  const ref = pi ? keys.get(await keyOf(pi)) : undefined;
                  if (ref !== undefined) {
                    inUse.push({ item: ref, sequence: s.name, track: timeline.trackLabel(kind, i),
                      start: secs(await it.getStartTime()), end: secs(await it.getEndTime()) });
                  }
                }
              }
            }
          }
        } catch (e) {
          throw new BridgeError("INTERNAL", `[read] could not read every sequence's clips, so whether the items are in ` +
            `use is unknown; nothing was removed: ${core.errorMessage(e)}`);
        }
      }
      const sequencesGoing = items.filter((d) => d.kind !== "clip" && d.kind !== "bin").map((d) => d.ref);
      const refusal = sequencesGoing.length ? "UNSUPPORTED" : inUse.length ? "IN_USE" : null;
      const out = { dryRun: !!params.dryRun, items, inUse, removed: [], remaining: [] };
      if (params.dryRun) {
        if (refusal) out.wouldRefuse = refusal;
        return out;
      }
      if (sequencesGoing.length) {
        throw new BridgeError("UNSUPPORTED", `Removing would delete the sequence(s) ${sequencesGoing.join(", ")} (or ` +
          "items the panel could not identify); nothing was removed. Move them out first.", { data: { items } });
      }
      if (inUse.length) {
        const where = inUse.slice(0, 6).map((u) => `${u.item} on ${u.sequence} ${u.track} ${u.start.toFixed(2)}s`);
        throw new BridgeError("IN_USE", `Still used in a sequence: ${where.join("; ")}` +
          (inUse.length > 6 ? ` (+${inUse.length - 6} more)` : "") + ". Premiere would take those clips out of the " +
          "sequence too; nothing was removed.", { data: { inUse } });
      }
      const label = params.undoLabel || `Agent: remove ${acts.map((t) => t.path).join(", ")} from the project`;
      core.runTransaction(project, label, () => acts.map((t) => t.folder.createRemoveItemAction(t.item)), ctx);
      const left = new Set();
      for (const e of await projectLib.walkTree(project)) left.add(await keyOf(e.item));
      for (const e of doomed) {
        (left.has(await keyOf(e.item)) ? out.remaining : out.removed).push(e.path);
      }
      out.undoLabel = label;
      return out;
    },

    /*
     * Clone the one clip under atSeconds (Premiere's SequenceEditor clone: the copy keeps the clip's
     * effects, volume and scaling) to offsetSeconds (whole frames) later, optionally trackOffset tracks up. Like an
     * overwrite edit, the copy replaces whatever is at the destination. Linked items are not cloned
     * with it: clone video and audio separately. One undo step.
     * params: { kind: "video"|"audio", track, atSeconds, offsetSeconds, trackOffset = 0, undoLabel? }
     */
    async clone_clip(params, ctx) {
      const { project, sequence } = await core.requireSequence(ctx);
      const kind = params.kind;
      const tOff = params.trackOffset || 0;
      const it = await timeline.itemAt(sequence, kind, params.track, params.atSeconds);
      const before = timeline.requireSpan(await timeline.describeItem(it), timeline.trackLabel(kind, params.track));
      await timeline.getTrack(sequence, kind, params.track + tOff);  // the destination must exist
      if (before.start + params.offsetSeconds < -EPS) {
        throw new BridgeError("BAD_PARAMS", `The copy would start at ${(before.start + params.offsetSeconds).toFixed(3)}s, before 0s.`);
      }
      const frameTicks = await core.frameTicksOf(sequence);
      const editor = ppro.SequenceEditor.getEditor(sequence);
      const label = params.undoLabel ||
        `Agent: clone ${before.name} ${timeline.trackLabel(kind, params.track)} by ${params.offsetSeconds}s`;
      // A whole-frame offset: the copy keeps the clip's position relative to the frame grid.
      core.runTransaction(project, label, () => editor.createCloneTrackItemAction(
        it, seqTime(params.offsetSeconds, frameTicks), kind === "video" ? tOff : 0, kind === "audio" ? tOff : 0, true, false), ctx);
      return {
        cloned: true, kind, track: params.track + tOff, source: before,
        start: before.start + params.offsetSeconds, end: before.end + params.offsetSeconds, undoLabel: label,
      };
    },

    /*
     * Trim or move the one clip under atSeconds: start / end (sequence seconds; head / tail trim),
     * inPoint / outPoint (source seconds; also a head / tail trim — the content stays anchored to the
     * timeline), or moveTo (absolute new start, same length; alone; refused with PRECONDITION_FAILED when the path
     * passes over or lands on another clip of the track - B1). Sequence times land on the nearest whole frame. One
     * undo step; read back afterwards.
     * params: { kind: "video"|"audio", track, atSeconds, start?, end?, inPoint?, outPoint?, moveTo?, undoLabel? }
     */
    async trim_clip(params, ctx) {
      const { project, sequence } = await core.requireSequence(ctx);
      const kind = params.kind;
      const fields = ["start", "end", "inPoint", "outPoint", "moveTo"].filter((k) => typeof params[k] === "number");
      if (!fields.length) throw new BridgeError("BAD_PARAMS", "trim_clip needs start, end, inPoint, outPoint or moveTo.");
      const it = await timeline.itemAt(sequence, kind, params.track, params.atSeconds);
      const tl = timeline.trackLabel(kind, params.track);
      const before = timeline.requireSpan(await timeline.describeItem(it), tl);
      // Measured on 27.1: SetStart / SetInPoint trim the head (start and in point move together, end
      // stays); SetEnd / SetOutPoint trim the tail; createMoveAction moves BY its time (relative), so
      // moveTo (an absolute new start) is turned into the delta from the clip's current start.
      if (fields.includes("moveTo") && fields.length > 1) {
        throw new BridgeError("BAD_PARAMS", "moveTo cannot be combined with trims in one call (the move is computed from the clip's start before the call).");
      }
      const newStart = fields.includes("moveTo") ? params.moveTo : fields.includes("start") ? params.start : before.start;
      if (newStart < -EPS) throw new BridgeError("BAD_PARAMS", `The clip would start at ${newStart.toFixed(3)}s, before 0s.`);
      const frameTicks = await core.frameTicksOf(sequence);
      if (fields.includes("moveTo")) {
        // B1 (27.1, measured 3 Nov 2026): a createMoveAction that carries a clip past another clip on its track left
        // the moved clip - and once the clip it passed - silent (-180 dB) or blank (0 opaque px) in Premiere's
        // renders, while every read looked right. So a move whose path crosses or lands on another clip of the track
        // is refused (half a frame of tolerance, so a sub-frame snap next to a neighbour still runs); clone the clip
        // to its new place instead (clone_clip renders) and remove the original.
        const half = frameTicks / core.TICKS_PER_SECOND / 2;
        const lo = Math.min(before.start, params.moveTo);
        const hi = Math.max(before.end, params.moveTo + (before.end - before.start));
        const inWay = [];
        for (const other of await timeline.clipItems(await timeline.getTrack(sequence, kind, params.track), tl)) {
          const d = timeline.requireSpan(await timeline.describeItem(other), tl);
          if (Math.abs(d.start - before.start) < EPS && Math.abs(d.end - before.end) < EPS) continue;  // the clip
          if (d.start < hi - half && d.end > lo + half) inWay.push({ name: d.name, start: d.start, end: d.end });
        }
        if (inWay.length) {
          throw new BridgeError("PRECONDITION_FAILED", `Moving "${before.name}" on ${tl} from ${before.start.toFixed(3)}s ` +
            `to ${params.moveTo.toFixed(3)}s would pass over or onto ` + inWay.map((d) =>
            `"${d.name}" (${d.start.toFixed(3)}-${d.end.toFixed(3)}s)`).join(", ") + ": Premiere 27.1 renders a clip " +
            "moved past another silent or blank (B1). Clone it there (clone_clip) and remove the original instead. " +
            "Nothing was moved.", { data: { inWay } });
        }
      }
      // start / end / moveTo land on whole frames (exact ticks); the move is the tick distance from the clip's
      // own start, so the moved clip starts exactly on its frame. inPoint / outPoint are source times (nudged):
      // they move the sequence edge by the same source delta, so callers that need the grid use start / end.
      const startTicks = fields.includes("moveTo") ? core.ticksOf(await it.getStartTime()) : null;
      if (fields.includes("moveTo") && startTicks === null) {
        throw new BridgeError("INTERNAL", `[read] ${tl} item "${before.name}" returned no start time in ticks`);
      }
      const make = {
        start: () => it.createSetStartAction(seqTime(params.start, frameTicks)),
        end: () => it.createSetEndAction(seqTime(params.end, frameTicks)),
        inPoint: () => it.createSetInPointAction(atTime(params.inPoint)),
        outPoint: () => it.createSetOutPointAction(atTime(params.outPoint)),
        moveTo: () => it.createMoveAction(core.tickTimeFromTicks(core.seqTicks(params.moveTo, frameTicks) - startTicks)),
      };
      const label = params.undoLabel || `Agent: trim ${before.name} on ${tl} (${fields.join(", ")})`;
      core.runTransaction(project, label, () => fields.map((k) => make[k]()), ctx);
      const after = await timeline.describeItem(it);
      return { trimmed: true, kind, track: params.track, fields, before, after, undoLabel: label };
    },

    /*
     * Native razor, new in Premiere 27.1 build 72 (PENDING A LIVE TEST: built from Adobe's typings,
     * @adobe/premierepro 27.1.0-beta.23, and the build-72 probe dump; run on the harness mocks only):
     *   SequenceEditor#createRazorTrackAction(mediaType, trackIndex, razorPosition, razorLinkedTrackItems, alignToMediaType)
     *   SequenceEditor#createRazorAllTracksAction(mediaType, razorPosition, alignToMediaType)
     * mediaType is Constants.MediaType.VIDEO / AUDIO for the track's kind, passed by reference (the probe lists the
     * members as objects, no values); alignToMediaType is MediaType.VIDEO: the time is already on the sequence frame
     * grid. atSeconds is snapped to that grid. Refused with BAD_PARAMS when no clip lies across that time on the
     * track, or the time is on an edit point (an edge within half a frame: nothing to cut); UNSUPPORTED when the build
     * lacks the method, the capability or the MediaType constants. ONE transaction, then read back: `tracks` (the
     * track, or with allTracks every track of that kind with a clip at the cut) and `others` (every other track with
     * a clip across the cut: linked items) list the clips touching the cut before and after; `split` says a clip that
     * crossed the time now ends exactly there and a new one starts there, its source continuing (left out point =
     * right in point). verified = every target track that had a clip across the cut was split; otherwise
     * VERIFY_FAILED (committed). Dry run: resolve and report, change nothing.
     * params: { track: "V1".."A9", atSeconds, linked = false, allTracks = false, dryRun?, undoLabel? }
     */
    async razor(params, ctx) {
      const tr = razorTrack(params.track);
      const linked = params.linked === true;
      const all = params.allTracks === true;
      if (linked && all) {
        throw new BridgeError("BAD_PARAMS", "linked does not combine with allTracks (createRazorAllTracksAction cuts " +
          "every track of one kind and takes no linked flag).");
      }
      const { project, sequence } = await core.requireSequence(ctx);
      const methodName = all ? "createRazorAllTracksAction" : "createRazorTrackAction";
      const flag = all ? "razorAllTracks" : "razor";
      const editor = ppro.SequenceEditor.getEditor(sequence);
      if (capabilities.flag(flag) === false || !core.isFn(editor, methodName)) {
        throw new BridgeError("UNSUPPORTED", `SequenceEditor#${methodName} is not available on this Premiere build ` +
          `(capability ${flag}); split_clip still splits by clone + trim.`);
      }
      const MT = ppro.Constants && ppro.Constants.MediaType;
      const mediaType = MT ? (tr.kind === "video" ? MT.VIDEO : MT.AUDIO) : undefined;
      const align = MT ? MT.VIDEO : undefined;
      if (mediaType === undefined || mediaType === null || align === undefined || align === null) {
        throw new BridgeError("UNSUPPORTED", "Constants.MediaType.VIDEO / AUDIO are not exposed on this Premiere build.");
      }
      const count = await timeline.trackCount(sequence, tr.kind);
      await timeline.getTrack(sequence, tr.kind, tr.index);  // NOT_FOUND for a track past the end
      const frameTicks = await core.frameTicksOf(sequence);
      const cutTicks = core.seqTicks(params.atSeconds, frameTicks);
      const cut = cutTicks / core.TICKS_PER_SECOND;
      const half = frameTicks / core.TICKS_PER_SECOND / 2;

      const target = await clipsAtCut(sequence, tr.kind, tr.index, cut, half);
      if (!across(target, cut, half)) {
        const edge = target[0];
        throw new BridgeError("BAD_PARAMS", edge
          ? `${cut.toFixed(3)}s is an edit point on ${tr.label} ("${edge.name}" ${edge.start.toFixed(3)}-` +
            `${edge.end.toFixed(3)}s): nothing to cut.`
          : `No clip on ${tr.label} at ${cut.toFixed(3)}s: nothing to cut.`);
      }
      const targets = all ? [...Array(count).keys()] : [tr.index];
      const tracks = [];
      for (const i of targets) {
        const before = i === tr.index ? target : await clipsAtCut(sequence, tr.kind, i, cut, half);
        if (before.length) tracks.push({ kind: tr.kind, index: i, track: timeline.trackLabel(tr.kind, i), before });
      }
      const others = [];
      for (const kind of ["video", "audio"]) {
        const n = kind === tr.kind ? count : await timeline.trackCount(sequence, kind);
        for (let i = 0; i < n; i++) {
          if (kind === tr.kind && targets.indexOf(i) >= 0) continue;
          const before = await clipsAtCut(sequence, kind, i, cut, half);
          if (across(before, cut, half)) others.push({ kind, index: i, track: timeline.trackLabel(kind, i), before });
        }
      }
      const out = {
        razored: false, dryRun: !!params.dryRun, track: tr.label, kind: tr.kind, atSeconds: params.atSeconds,
        cutSeconds: cut, linked, allTracks: all, method: methodName, tracks: [], others: [],
      };
      const entry = (t) => {
        const e = { track: t.track, crossing: !!across(t.before, cut, half), before: t.before };
        if (t.after) { e.after = t.after; e.split = e.crossing && isSplit(across(t.before, cut, half), t.after, cut); }
        return e;
      };
      if (params.dryRun) {
        out.tracks = tracks.map(entry);
        out.others = others.map(entry);
        return out;
      }

      const label = params.undoLabel || `Agent: razor ${tr.label} at ${cut.toFixed(3)}s`;
      const time = core.tickTimeFromTicks(cutTicks);
      core.runTransaction(project, label, () => (all
        ? editor.createRazorAllTracksAction(mediaType, time, align)
        : editor.createRazorTrackAction(mediaType, tr.index, time, linked, align)), ctx);
      for (const t of tracks.concat(others)) t.after = await clipsAtCut(sequence, t.kind, t.index, cut, half);
      out.razored = true;
      out.tracks = tracks.map(entry);
      out.others = others.map(entry);
      out.verified = out.tracks.every((e) => !e.crossing || e.split);
      out.undoLabel = label;
      if (!out.verified) {
        const bad = out.tracks.filter((e) => e.crossing && !e.split).map((e) => e.track);
        throw new BridgeError("VERIFY_FAILED", `The razor at ${cut.toFixed(3)}s ran ("${label}"), but the read-back ` +
          `does not show the clip split there on ${bad.join(", ")}: check the timeline (Edit > Undo takes it back).`,
          { outcome: "committed", data: out });
      }
      return out;
    },

    /*
     * Shift every clip that starts at or after fromSeconds on the given tracks by deltaSeconds (whole frames), in ONE
     * transaction (one undo step) — the sync-keeping ripple after a cut. Moving left needs the room, per track: a
     * clip that stays is in the way only when it ends after where that track's FIRST moving clip lands (an SFX that
     * ends between from + delta and a later first clip is not); a track with nothing to move is left alone (a music
     * bed under everything). The same rule as ppro_bridge/editing.py shift_items (feature "shiftItemsPrecise"; 0.5
     * refused any staying clip ending after from + delta). Moves run in an order that never overlaps (left shift:
     * earliest first; right shift: latest first).
     * params: { fromSeconds, deltaSeconds, videoTracks?, audioTracks? (default: all tracks), undoLabel? }
     */
    async shift_items(params, ctx) {
      const { project, sequence } = await core.requireSequence(ctx);
      const delta = params.deltaSeconds;
      const from = params.fromSeconds;
      const frameTicks = await core.frameTicksOf(sequence);
      const half = frameTicks / core.TICKS_PER_SECOND / 2;
      const picks = [];
      for (const kind of ["video", "audio"]) {
        const asked = kind === "video" ? params.videoTracks : params.audioTracks;
        const count = await timeline.trackCount(sequence, kind);
        const idxs = Array.isArray(asked) ? asked : [...Array(count).keys()];
        for (const idx of idxs) picks.push([kind, idx]);
      }
      const moves = [];
      const blocking = [];
      for (const [kind, idx] of picks) {
        const track = await timeline.getTrack(sequence, kind, idx);
        const tl = timeline.trackLabel(kind, idx);
        const mine = [];
        const staying = [];
        for (const it of await timeline.clipItems(track, tl)) {
          const d = timeline.requireSpan(await timeline.describeItem(it), tl);
          (d.start >= from - half ? mine : staying).push({ it, d });
        }
        if (!mine.length) continue;  // nothing moves here, so nothing here can be in the way
        const lands = mine.reduce((m, x) => Math.min(m, x.d.start), Infinity) + delta;
        for (const s of delta < 0 ? staying : []) {
          if (s.d.end > lands + half) blocking.push({ track: tl, name: s.d.name, start: s.d.start, end: s.d.end, firstLandsAt: lands });
        }
        for (const m of mine) moves.push({ it: m.it, track: tl, name: m.d.name, from: m.d.start, to: m.d.start + delta });
      }
      if (blocking.length) {
        throw new BridgeError("PRECONDITION_FAILED", `In the way of a ${delta}s shift from ${from}s: ` + blocking.map((b) =>
          `${b.track} "${b.name}" (${b.start.toFixed(3)}–${b.end.toFixed(3)}s) ends after ${b.firstLandsAt.toFixed(3)}s, ` +
          "where that track's first moving clip lands").join("; ") + ". Nothing was moved.", { data: { blocking } });
      }
      if (!moves.length) return { shifted: [], deltaSeconds: delta, undoLabel: null };
      moves.sort((a, b) => (delta < 0 ? a.from - b.from : b.from - a.from));
      const first = delta < 0 ? moves[0] : moves[moves.length - 1];
      if (first.to < -EPS) {
        throw new BridgeError("PRECONDITION_FAILED",
          `${first.track}: "${first.name}" would start at ${first.to.toFixed(3)}s, before 0s.`);
      }
      const label = params.undoLabel || `Agent: shift ${moves.length} clip(s) from ${from}s by ${delta}s`;
      // A whole-frame delta for every clip: their positions relative to each other (and to the grid) stay exact.
      core.runTransaction(project, label, () => moves.map((m) => m.it.createMoveAction(seqTime(delta, frameTicks))), ctx);
      return {
        shifted: moves.map((m) => ({ track: m.track, name: m.name, from: m.from, to: m.to })),
        deltaSeconds: delta, undoLabel: label,
      };
    },
  };
};
