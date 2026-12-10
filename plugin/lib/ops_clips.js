/* ops_clips.js: the clips reads and ops of the whitelisted generic layer (see handlers_ops.js and ../../DEV_NOTES_0.8.md).
 *
 * Ops: clip.set_speed (in the request's one transaction), selection.set / selection.clear / selection.remove (direct
 * calls after it, not undo steps). Reads: clip.speed, clip.info (the track item's own getters; selectionTest: a detached
 * TrackItemSelection inside its createEmptySelection callback, never set on the sequence), selection. Evidence: pending live (tests/live/cases/clips.py).
 *
 * Measured live on Premiere 27.1 build 72 (9 Dec 2026, api_smoke b72_clip_speed / b72_signatures):
 *  - new ClipSpeedOptions(): every getter null until set; setters return the options; setSpeed takes a playback
 *    multiplier (2 = 200 %), more than 100 throws. ClipSpeed.AUDIO_TIMESCALER_MODE_OMEGA 0 / RADIUS 1 / LEGACY 2.
 *  - ClipSpeed.createSetClipSpeedAction(selection, options) builds only with a TrackItemSelection made by
 *    TrackItemSelection.createWithTrackItems([items]) inside the same lockedAccess, just before (one made earlier is
 *    "no longer valid"; a bare track item is "Invalid parameter."). Only the variant with every setter called built.
 *  - Applied: speed 2 read back 1.9944 (Premiere keeps the length on whole frames), the end moved in (ripple off), the
 *    reverse flag took; only the items in the selection changed (the linked audio stayed 1x). One Action per clip:
 *    a selection holding the video clip and its linked audio built but changed neither (uxp_live, 9 Dec).
 *  - A slower speed does NOT lengthen the clip, with ripple off, even with ClipSpeedOptions#setDuration (uxp_live
 *    clips2, 9 Dec: 1x after 2x read speed 1, end and out point unchanged, 67.0 instead of 69.99). So when the clip
 *    must grow, each clip also gets a createSetEndAction (end = start + the new length; trim_clip's tail trim) after
 *    the speed Actions, in the same transaction, and only when nothing lies in that room on its track (otherwise no
 *    clip of the op is lengthened and the read-back names the clip in the way). PENDING LIVE: whether an end trim
 *    built before the speed Action applies against the slowed clip.
 *  - At 2x getInPoint / getOutPoint read 0 / 3.003 for a clip playing source 0-5.989 (clips2): in / out on a clip that
 *    is not at 1x are not source seconds, which is why the end (a sequence time) is trimmed, not the out point.
 *  - Track items fetched before a transaction may be invalid after it: every read-back and direct call fetches again.
 *
 * selection.set / selection.remove / selection.clear are OFF (UNSUPPORTED) unless the dev-only flag
 * state.devFlags.riskySelection is on (set only through api_smoke case dev_flags, a dev build's devOnly action; it
 * is gone when the panel reloads). selection.set made Premiere 27.1 b72 quit on 9 Dec (uxp_live_20261209_clips: the
 * panel disconnected mid-request, the Premiere process was gone). Before that, api_smoke b72_signatures round 3
 * (4afcae1, smoke.js selectItems) had called Sequence#setSelection without trouble, and select_items does the same
 * live (scene case, 9 Dec 16:08). What round 3 did, and how this file differs:
 *   round 3 / select_items: TrackItemSelection.createEmptySelection(callback); inside the callback sel.addItem(clip,
 *     true) and seq.setSelection(sel), so the selection is used only inside the callback that made it; no
 *     lockedAccess, no executeTransaction around it; ONE item, a video clip; the restore was clearSelection (nothing
 *     was selected before); the only reads were getSelection().getTrackItems().length.
 *   this file: (1) TrackItemSelection.createWithTrackItems(items) and setSelection(sel) OUTSIDE any callback (a
 *     detached selection, never passed to setSelection live before); (2) a video clip AND its linked audio in one
 *     selection (live case "selection set / remove / clear"); (3) its plan and read-back (readSelection) call
 *     getTrackIndex / getMediaType / getIsSelected on selected items and on every clip, never run live with a
 *     non-empty selection; (4) it ran as a direct op of apply_ops (after an empty transaction list, no lock), right
 *     after a clip.set_speed request whose clips the runner had removed. Any of (1)-(3) may be what crashed;
 *     api_smoke b72_selection (--b72-risky) tries round 3's form alone, one step per request.
 * Since 9 Dec evening (forum / docs research): (1) is gone. selection.set and selection.remove set the selection only
 *   in Adobe's documented form, round 3's: createEmptySelection(callback), addItem each item and setSelection(sel)
 *   inside the callback, no await in it, the items fetched just before (setSelectionTo); remove sets what stays (or
 *   clears). (2) and (3) remain, so the flag stays until a live run clears them.
 * The read `selection` stays on (it ran live with an empty selection); with a non-empty one it reaches (3) too.
 * TrackItemSelection#removeItem on a detached selection returned true live b72 (10 Dec, selectionTest); on a set one
 * it is NOT measured. UXP lists no linked items: `linked` takes the clips on
 * the other kind's tracks with the same project item, start and end.
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const timeline = deps.timeline;
  const BridgeError = core.BridgeError;
  const tryGet = core.tryGet;
  const TPS = core.TICKS_PER_SECOND;
  const SPEED_TOL = 0.01;    // a speed read back within 1 % of the one asked (or within a frame of its length)
  const SAME_S = 1e-6;       // the same clip edge, read twice

  /* ---------- clips ---------- */

  /* The active sequence fetched again (the request's own object when the guid says another one is active now). */
  async function freshSeq(env) {
    const s = await tryGet(() => env.project.getActiveSequence());
    if (!s) return env.sequence;
    const was = core.readGuid(env.sequence);
    return was === null || core.readGuid(s) === was ? s : env.sequence;
  }

  /* The clip a {track, atSeconds} reference means: {tr, it, d} (BAD_PARAMS / NOT_FOUND / AMBIGUOUS as clip ops). */
  async function clipRef(seq, ref) {
    const tr = shared.parseTrack(ref.track);
    const it = await timeline.itemAt(seq, tr.kind, tr.index, ref.atSeconds);
    const d = timeline.requireSpan(await timeline.describeItem(it), tr.label);
    return { tr, it, d };
  }

  /* The clip that starts at d.start on the same track, fetched again (no op here moves a clip's start). */
  function clipAgain(env, seq, c) {
    const at = c.d.start + Math.min(env.half / 2, (c.d.end - c.d.start) / 4);
    return timeline.itemAt(seq, c.tr.kind, c.tr.index, at);
  }

  async function speedView(label, it) {
    const d = await timeline.describeItem(it);
    const speed = await tryGet(() => it.getSpeed());
    const reversed = core.isFn(it, "isSpeedReversed") ? await tryGet(() => it.isSpeedReversed()) : null;
    return {
      track: label, name: d.name, start: d.start, end: d.end,
      duration: d.start !== null && d.end !== null ? d.end - d.start : null,
      inPoint: d.inPoint, outPoint: d.outPoint,
      speed: typeof speed === "number" ? speed : null,
      reversed: typeof reversed === "boolean" ? reversed : null,
    };
  }

  /* The clips taken as linked to c (UXP lists none): on the other kind's tracks, the same project item (name and
     media path), the same start within half a frame and the same end within a frame (after a speed change Premiere
     puts the end on whole frames: live b72, 8.3 ms from the exact half). */
  async function linkedOf(seq, c, half) {
    if (!c.d.projectItem) return [];
    const kind = c.tr.kind === "video" ? "audio" : "video";
    const out = [];
    const n = await timeline.trackCount(seq, kind);
    for (let i = 0; i < n; i++) {
      const label = timeline.trackLabel(kind, i);
      for (const it of await timeline.clipItems(await timeline.getTrack(seq, kind, i), label)) {
        const d = await timeline.describeItem(it);
        if (d.start === null || d.end === null) continue;
        if (d.projectItem === c.d.projectItem && d.mediaPath === c.d.mediaPath &&
            Math.abs(d.start - c.d.start) <= half && Math.abs(d.end - c.d.end) <= 2 * half) {
          out.push({ tr: { kind, index: i, label }, it, d });
        }
      }
    }
    return out;
  }

  const brief = (c) => ({ track: c.tr.label, name: c.d.name, start: c.d.start, end: c.d.end });

  /* The clips on x's track, x itself left out, that lie in the room (from, to) after x: what keeps its end from moving
     out to `to`. -> [{track, name, start, end}] */
  async function inTheWay(seq, x, from, to, half) {
    const out = [];
    for (const it of await timeline.clipItems(await timeline.getTrack(seq, x.tr.kind, x.tr.index), x.tr.label)) {
      const d = await timeline.describeItem(it);
      if (d.start === null || d.end === null) continue;
      if (Math.abs(d.start - x.d.start) <= SAME_S && Math.abs(d.end - x.d.end) <= SAME_S) continue;  // x itself
      if (d.start < to - half && d.end > from + half) out.push({ track: x.tr.label, name: d.name, start: d.start, end: d.end });
    }
    return out;
  }

  /* ---------- the selection ---------- */

  const TIS = () => ppro.TrackItemSelection;

  /* The timeline selection's track items, read strictly (a failed read is an error, never "nothing selected"). */
  async function selectedItems(seq) {
    try {
      const sel = await seq.getSelection();
      const list = sel ? await sel.getTrackItems() : [];
      return Array.isArray(list) ? list : list ? Array.from(list) : [];
    } catch (e) {
      throw new BridgeError("INTERNAL", `[read] the timeline selection could not be read: ${core.errorMessage(e)}`);
    }
  }

  /* "video" / "audio" of a track item: getMediaType against Constants.MediaType, else the video-only method. */
  async function itemKind(it) {
    const MT = ppro.Constants && ppro.Constants.MediaType;
    if (MT && core.isFn(it, "getMediaType")) {
      const mt = await tryGet(() => it.getMediaType());
      if (mt !== null && mt === MT.VIDEO) return "video";
      if (mt !== null && mt === MT.AUDIO) return "audio";
    }
    return core.isFn(it, "createAddVideoTransitionAction") ? "video" : "audio";
  }

  /* A selected item's track label (getTrackIndex + its kind), or null. */
  async function labelOf(it) {
    const index = core.isFn(it, "getTrackIndex") ? await tryGet(() => it.getTrackIndex()) : null;
    return Number.isInteger(index) && index >= 0 ? timeline.trackLabel(await itemKind(it), index) : null;
  }

  /*
   * The selection: entries [{track, name, start, end, inSelection, isSelected}] in track then start order, from
   * Sequence#getSelection, each matched to its clip on the timeline, plus every clip whose getIsSelected() is true but
   * that the selection does not list (inSelection false). isSelected is null where the build has no getIsSelected.
   * withItems: each entry of the selection also carries the selected item itself (entry.it, not enumerable).
   */
  async function readSelection(seq, withItems) {
    const items = await selectedItems(seq);
    const sel = [];
    for (const it of items) {
      const d = await timeline.describeItem(it);
      sel.push({ track: await labelOf(it), name: d.name, start: d.start, end: d.end, it });
    }
    const all = [];
    for (const kind of ["video", "audio"]) {
      const n = await timeline.trackCount(seq, kind);
      for (let i = 0; i < n; i++) {
        const label = timeline.trackLabel(kind, i);
        for (const it of await timeline.clipItems(await timeline.getTrack(seq, kind, i), label)) {
          const d = await timeline.describeItem(it);
          const isSel = core.isFn(it, "getIsSelected") ? await tryGet(() => it.getIsSelected()) : null;
          all.push({ label, d, isSelected: typeof isSel === "boolean" ? isSel : null, used: false });
        }
      }
    }
    const same = (a, s) => a.d.name === s.name && shared.near(a.d.start, s.start, SAME_S) && shared.near(a.d.end, s.end, SAME_S);
    for (const s of sel) {
      let hits = all.filter((a) => !a.used && same(a, s) && (s.track === null || a.label === s.track));
      if (!hits.length && s.track !== null) {  // the label from getTrackIndex / getMediaType (unmeasured) fits no clip
        s.track = null;
        hits = all.filter((a) => !a.used && same(a, s));
      }
      if (hits.length > 1 && s.track === null) {
        hits = hits.filter((a) => a.isSelected !== false).concat(hits.filter((a) => a.isSelected === false));
      }
      if (hits.length) {
        hits[0].used = true;
        s.track = s.track || hits[0].label;
        s.isSelected = hits[0].isSelected;
      } else {
        s.isSelected = null;
      }
    }
    const entries = sel.map((s) => {
      const e = { track: s.track, name: s.name, start: s.start, end: s.end, inSelection: true, isSelected: s.isSelected };
      if (withItems) Object.defineProperty(e, "it", { value: s.it, enumerable: false });
      return e;
    });
    for (const a of all) {
      if (!a.used && a.isSelected === true) {
        entries.push({ track: a.label, name: a.d.name, start: a.d.start, end: a.d.end, inSelection: false, isSelected: true });
      }
    }
    const order = (e) => (e.track ? (e.track[0] === "V" ? 0 : 1e6) + Number(e.track.slice(1)) * 1e3 : 2e6);
    entries.sort((a, b) => order(a) - order(b) || (a.start || 0) - (b.start || 0));
    return { count: items.length, entries };
  }

  const entryKey = (e) => `${e.track}@${core.fixed6(e.start)}`;
  const spanKey = (e) => `${e.name}|${core.fixed6(e.start)}|${core.fixed6(e.end)}`;

  /* Set the timeline selection to `items` (fetched just before; no await in between) the way Adobe's reference
     documents it: TrackItemSelection.createEmptySelection(callback), and inside that callback addItem for each item
     and sequence.setSelection(sel) (the selection is valid only inside the callback; setSelection returns a boolean
     synchronously since 26.3). Never a createWithTrackItems selection passed to setSelection outside a callback: that
     form was in the request that crashed b72. -> {method, returned} */
  function setSelectionTo(seq, items) {
    if (!core.isFn(TIS(), "createEmptySelection")) {
      throw new BridgeError("UNSUPPORTED", "TrackItemSelection.createEmptySelection is not available on this Premiere build.");
    }
    let out = null;
    let err = null;
    TIS().createEmptySelection((sel) => {
      try {
        for (const it of items) sel.addItem(it, true);
        out = { method: "createEmptySelection", returned: seq.setSelection(sel) };
      } catch (e) { err = e; }
    });
    if (out) return out;
    throw err || new BridgeError("INTERNAL", "TrackItemSelection.createEmptySelection did not run its callback.");
  }

  async function settle(r, what) {
    const v = r && typeof r.then === "function" ? await r : r;
    if (v === false) throw new BridgeError("TRANSACTION_FAILED", `${what} returned false.`);
    return v;
  }

  /* The dev-only switch for the selection ops (see the header): main.js's state.devFlags, set by api_smoke dev_flags. */
  const SELECTION_OFF = "selection.set / selection.remove / selection.clear crashed Premiere 27.1 b72 on 9 Dec; " +
    "disabled until a live experiment clears it (api_smoke b72_selection, --b72-risky). select_items still selects " +
    "clips (the form measured live).";
  function selectionOpsOn() {
    const flags = deps.state && deps.state.devFlags;
    if (!flags || flags.riskySelection !== true) throw new BridgeError("UNSUPPORTED", SELECTION_OFF);
  }

  function needSelection(seq, fns) {
    for (const fn of fns) {
      if (!core.isFn(seq, fn)) throw new BridgeError("UNSUPPORTED", `Sequence#${fn} is not available on this Premiere build.`);
    }
    if (fns.indexOf("setSelection") >= 0 && !core.isFn(TIS(), "createEmptySelection")) {
      throw new BridgeError("UNSUPPORTED", "TrackItemSelection.createEmptySelection is not available on this Premiere build.");
    }
  }

  /* The clips of a selection op: resolved now, each once. */
  async function selectionTargets(env, clips) {
    const out = [];
    const seen = new Set();
    for (let i = 0; i < clips.length; i++) {
      let c;
      try {
        c = await clipRef(env.sequence, clips[i]);
      } catch (e) {
        throw core.prefixError(e, `clips[${i}]: `);
      }
      const k = entryKey(brief(c));
      if (seen.has(k)) throw shared.bad(`clips[${i}]: ${c.tr.label} "${c.d.name}" at ${c.d.start}s is listed twice`);
      seen.add(k);
      out.push(c);
    }
    return out;
  }

  /* What is wrong with a selection read back, against the clips that must be in it (`want`) and those that must not
     (`gone`); a clip with the same name and span as a wanted one (its linked partner) may come along. */
  function selectionProblems(now, want, gone) {
    const problems = [];
    const inSel = now.entries.filter((e) => e.inSelection);
    const keys = new Set(inSel.map(entryKey));
    for (const w of want) {
      if (!keys.has(entryKey(w))) problems.push(`${w.track} "${w.name}" at ${w.start}s is not in the selection`);
    }
    const wantKeys = new Set(want.map(entryKey));
    const goneKeys = new Set(gone.map(entryKey));
    const partners = new Set(want.map(spanKey));
    for (const e of inSel) {
      if (wantKeys.has(entryKey(e))) {
        if (e.isSelected === false) problems.push(`${e.track} "${e.name}" at ${e.start}s: getIsSelected() is false`);
        continue;
      }
      if (goneKeys.has(entryKey(e)) || !partners.has(spanKey(e))) {
        problems.push(`${e.track || "?"} "${e.name}" at ${e.start}s is in the selection`);
      }
    }
    for (const e of now.entries.filter((x) => !x.inSelection)) {
      if (!partners.has(spanKey(e))) problems.push(`${e.track} "${e.name}" at ${e.start}s reads getIsSelected() true outside the selection`);
    }
    return problems;
  }

  function withProblems(readBack, problems) {
    if (problems.length) readBack.problems = problems;
    return { readBack, verified: problems.length === 0 };
  }

  /* ---------- clip.set_speed ---------- */

  function speedOf(op) {
    const hasSpeed = typeof op.speed === "number";
    const hasPercent = typeof op.percent === "number";
    if (hasSpeed && hasPercent) throw shared.bad("give speed (a multiplier: 2 = 200 %) or percent, not both");
    const s = hasSpeed ? op.speed : op.percent / 100;
    if (!(Number.isFinite(s) && s > 0 && s <= 100)) {
      throw shared.bad(hasSpeed
        ? `speed ${op.speed} is out of range: more than 0 and at most 100 (a playback multiplier: 2 = 200 %)`
        : `percent ${op.percent} is out of range: more than 0 and at most 10000`);
    }
    return s;
  }

  /* What the options a speed Action was built with read back, getter by getter (ClipSpeedOptions#getSpeed ...): called
     in build(), right after the setters (synchronously; a getter that answers with a Promise is awaited in readBack). */
  const OPTION_GETTERS = [["speed", "getSpeed"], ["duration", "getDuration"], ["reverse", "getReverseSpeed"],
    ["maintainPitch", "getMaintainAudioPitch"], ["ripple", "getRippleEdit"], ["audioTimeScalerMode", "getAudioTimeScalerMode"]];

  function optionReads(o) {
    const raw = {};
    for (const [key, getter] of OPTION_GETTERS) {
      if (!core.isFn(o, getter)) { raw[key] = { absent: true }; continue; }
      try { raw[key] = { value: o[getter]() }; } catch (e) { raw[key] = { error: core.errorMessage(e) }; }
    }
    return raw;
  }

  /* optionReads -> {key: plain value | {absent} | {error}}; a duration as seconds. */
  async function optionValues(raw) {
    const out = {};
    for (const [key] of OPTION_GETTERS) {
      const r = raw[key];
      if (!r || !("value" in r)) { out[key] = r || null; continue; }
      let v;
      try { v = await r.value; } catch (e) { out[key] = { error: core.errorMessage(e) }; continue; }
      out[key] = key === "duration" ? core.secs(v) : (v === undefined ? null : v);
    }
    return out;
  }

  /* Every setter, in the order of the one variant that built live; a setter that returns the options hands them on. */
  function speedOptions(s, durTicks, reverse, pitch, ripple) {
    let o = new ppro.ClipSpeedOptions();
    const set = (name, value) => {
      const r = o[name](value);
      if (r && typeof r === "object" && typeof r.then !== "function") o = r;
    };
    set("setSpeed", s);
    if (durTicks !== null) set("setDuration", core.tickTimeFromTicks(durTicks));
    set("setReverseSpeed", reverse);
    set("setMaintainAudioPitch", pitch);
    set("setRippleEdit", ripple);
    const omega = ppro.ClipSpeed.AUDIO_TIMESCALER_MODE_OMEGA;
    set("setAudioTimeScalerMode", typeof omega === "number" ? omega : 0);
    return o;
  }

  const OPS = {
    "clip.set_speed": {
      needs: "sequence",
      async plan(env, op) {
        const s = speedOf(op);
        const c = await clipRef(env.sequence, op);
        if (!ppro.ClipSpeed || !core.isFn(ppro.ClipSpeed, "createSetClipSpeedAction") ||
            typeof ppro.ClipSpeedOptions !== "function" || !core.isFn(TIS(), "createWithTrackItems")) {
          throw new BridgeError("UNSUPPORTED", "clip.set_speed needs ClipSpeed.createSetClipSpeedAction, ClipSpeedOptions and " +
            "TrackItemSelection.createWithTrackItems (Premiere 27.1 build 72 or later).");
        }
        const frame = env.frameTicks / TPS;
        let durTicks = null;
        if (typeof op.duration === "number") {
          durTicks = core.seqTicks(op.duration, env.frameTicks);
          if (!(op.duration > 0) || durTicks < env.frameTicks) {
            throw shared.bad(`duration ${op.duration} must be at least one frame (${frame.toFixed(6)} s)`);
          }
        }
        const items = [c].concat(op.linked === false ? [] : await linkedOf(env.sequence, c, env.half));
        const before = [];
        for (const x of items) before.push(await speedView(x.tr.label, x.it));
        const head = before[0];
        if (head.speed === null) throw new BridgeError("INTERNAL", `[read] ${c.tr.label} "${c.d.name}": getSpeed() could not be read`);
        const reverse = typeof op.reverse === "boolean" ? op.reverse : head.reversed === true;
        const pitch = typeof op.maintainPitch === "boolean" ? op.maintainPitch : true;
        const ripple = op.ripple === true;
        // The media a clip plays: its length x its speed. When the new speed needs a longer clip, the length it needs:
        // that media length / the new speed (on whole frames), passed to setDuration as well (live b72 that alone did
        // not lengthen the clip: see the end trims below).
        const natural = (v) => (v.end - v.start) * Math.abs(v.speed || 1);
        const grows = durTicks === null && natural(head) / s > head.end - head.start + env.half;
        if (grows) durTicks = Math.max(env.frameTicks, core.seqTicks(natural(head) / s, env.frameTicks));
        const len = (v) => (durTicks !== null ? durTicks / TPS : natural(v) / s);
        const want = before.map((v) => ({ track: v.track, start: v.start, end: v.start + len(v) }));
        // A clip that must grow gets an end trim after the speed Actions (end = start + new length), only when the
        // room after it on its track is free for every such clip of the op (else none is trimmed: the linked clips
        // keep one length) and the read-back names the clip in the way.
        const longer = want.map((w, i) => w.end > before[i].end + env.half);
        const blockers = [];
        for (let i = 0; i < items.length; i++) {
          if (!longer[i]) continue;
          if (!core.isFn(items[i].it, "createSetEndAction")) {
            throw new BridgeError("UNSUPPORTED", `${items[i].tr.label} "${items[i].d.name}": TrackItem#createSetEndAction ` +
              "is not available on this Premiere build, so a slower speed cannot lengthen the clip; nothing was changed.");
          }
          for (const b of await inTheWay(env.sequence, items[i], before[i].end, want[i].end, env.half)) blockers.push(b);
        }
        const ends = blockers.length ? items.map(() => null)
          : want.map((w, i) => (longer[i] ? core.seqTicks(w.end, env.frameTicks) : null));
        const after = { speed: s, reversed: reverse, maintainPitch: pitch, ripple, items: want };
        if (durTicks !== null) after.duration = durTicks / TPS;
        if (grows) after.durationFromSpeed = true;
        const trims = items.map((x, i) => (ends[i] === null ? null : { track: x.tr.label, end: ends[i] / TPS })).filter(Boolean);
        if (trims.length) after.endTrims = trims;
        if (blockers.length) after.inTheWay = blockers;
        const blockText = blockers.map((b) => `${b.track} "${b.name}" (${shared.round3(b.start)}-${shared.round3(b.end)}s)`).join(", ");
        const optionRaw = [];  // what each Action's options read back right after they were built (readBack.options)
        return {
          target: Object.assign(brief(c), { linked: items.slice(1).map(brief) }),
          keys: items.map((x) => [`clip:${x.tr.label}@${x.d.start}`, "speed"]),
          before: { items: before }, after,
          // the selection is made here, in the transaction's own lockedAccess, just before the Action (live b72).
          // One Action per clip, each with a one-item selection: a video clip alone applied live (b72), a selection
          // holding the video clip and its linked audio built but changed neither (9 Dec 2026). Then the end trims.
          build: () => {
            const actions = items.map((x) => {
              const o = speedOptions(s, durTicks, reverse, pitch, ripple);
              optionRaw.push(optionReads(o));
              return ppro.ClipSpeed.createSetClipSpeedAction(TIS().createWithTrackItems([x.it]), o);
            });
            items.forEach((x, i) => {
              if (ends[i] !== null) actions.push(x.it.createSetEndAction(core.tickTimeFromTicks(ends[i])));
            });
            return actions;
          },
          async readBack() {
            const seq = await freshSeq(env);
            const got = [];
            const problems = [];
            for (let i = 0; i < items.length; i++) {
              const v = await speedView(items[i].tr.label, await clipAgain(env, seq, items[i]));
              got.push({ track: v.track, name: v.name, start: v.start, end: v.end, speed: v.speed, reversed: v.reversed,
                         inPoint: v.inPoint, outPoint: v.outPoint });
              const b = before[i];
              const where = `${v.track} "${v.name}"`;
              const speedOk = typeof v.speed === "number" && v.speed !== 0 &&
                (Math.abs(Math.abs(v.speed) - s) <= SPEED_TOL * s || Math.abs(natural(b) / Math.abs(v.speed) - natural(b) / s) <= frame);
              if (!speedOk) problems.push(`${where}: speed reads ${v.speed}, asked ${s}`);
              if (v.reversed !== reverse) problems.push(`${where}: reversed reads ${v.reversed}, asked ${reverse}`);
              if (!shared.near(v.start, b.start, env.half)) problems.push(`${where}: the start moved from ${b.start}s to ${v.start}s`);
              if (!shared.near(v.end, want[i].end, frame)) {
                const grew = v.end - v.start > b.end - b.start + env.half;
                let why = "";
                if (longer[i] && !grew) {
                  why = blockers.length
                    ? ` (the length did not grow: ${blockText} ${blockers.length === 1 ? "is" : "are"} in the way, so no clip ` +
                      "of this op was lengthened; make room or give a shorter duration)"
                    : " (the length did not grow: the end trim after the speed change did not take)";
                }
                problems.push(`${where}: ends at ${shared.round3(v.end)}s, wanted ${shared.round3(want[i].end)}s${why}`);
              }
            }
            const readBack = { items: got };
            if (blockers.length) readBack.inTheWay = blockers;
            // the options as their getters read them: reported, not judged here (the live case compares them with
            // `asked`); the clip's own read-back above is what verified means
            readBack.options = [];
            for (const raw of optionRaw) readBack.options.push(await optionValues(raw));
            readBack.optionsAsked = { speed: s, duration: durTicks !== null ? durTicks / TPS : null, reverse,
              maintainPitch: pitch, ripple, audioTimeScalerMode: typeof ppro.ClipSpeed.AUDIO_TIMESCALER_MODE_OMEGA === "number"
                ? ppro.ClipSpeed.AUDIO_TIMESCALER_MODE_OMEGA : 0 };
            return withProblems(readBack, problems);
          },
        };
      },
    },

    "selection.set": {
      needs: "sequence",
      direct: true,
      async plan(env, op) {
        selectionOpsOn();  // before any read: a dry run is refused too
        needSelection(env.sequence, ["getSelection", "setSelection"]);
        const targets = await selectionTargets(env, op.clips);
        const was = await readSelection(env.sequence);
        const want = targets.map(brief);
        let used = null;
        return {
          target: { clips: want }, keys: [["selection", "items"]],
          before: { count: was.count, entries: was.entries }, after: { clips: want },
          async run() {
            const seq = await freshSeq(env);
            const items = [];
            for (const t of targets) items.push(await clipAgain(env, seq, t));
            const r = setSelectionTo(seq, items);
            used = r.method;
            await settle(r.returned, "Sequence#setSelection");
          },
          async readBack() {
            const now = await readSelection(await freshSeq(env));
            return withProblems({ method: used, count: now.count, entries: now.entries }, selectionProblems(now, want, []));
          },
        };
      },
    },

    "selection.clear": {
      needs: "sequence",
      direct: true,
      async plan(env) {
        selectionOpsOn();  // before any read: a dry run is refused too
        needSelection(env.sequence, ["getSelection", "clearSelection"]);
        const was = await readSelection(env.sequence);
        return {
          target: { selection: "timeline" }, keys: [["selection", "items"]],
          before: { count: was.count, entries: was.entries }, after: { count: 0 },
          async run() {
            await settle((await freshSeq(env)).clearSelection(), "Sequence#clearSelection");
          },
          async readBack() {
            const now = await readSelection(await freshSeq(env));
            const problems = selectionProblems(now, [], now.entries);
            if (now.count !== 0 && !problems.length) problems.push(`${now.count} item(s) are still selected`);
            return withProblems({ count: now.count, entries: now.entries }, problems);
          },
        };
      },
    },

    "selection.remove": {
      needs: "sequence",
      direct: true,
      async plan(env, op) {
        selectionOpsOn();  // before any read: a dry run is refused too
        needSelection(env.sequence, ["getSelection", "setSelection", "clearSelection"]);
        const targets = await selectionTargets(env, op.clips);
        const was = await readSelection(env.sequence);
        const gone = targets.map(brief);
        const inSel = was.entries.filter((e) => e.inSelection);
        for (const g of gone) {
          if (!inSel.some((e) => entryKey(e) === entryKey(g))) {
            throw new BridgeError("PRECONDITION_FAILED", `${g.track} "${g.name}" at ${g.start}s is not in the selection ` +
              `(${inSel.length} clip(s) selected); nothing was changed.`, { data: { selection: was.entries } });
          }
        }
        const goneKeys = new Set(gone.map(entryKey));
        const keep = inSel.filter((e) => !goneKeys.has(entryKey(e)))
          .map((e) => ({ track: e.track, name: e.name, start: e.start, end: e.end }));
        let used = null;
        return {
          target: { clips: gone }, keys: [["selection", "items"]],
          before: { count: was.count, entries: was.entries }, after: { clips: keep },
          async run() {
            const seq = await freshSeq(env);
            const current = (await readSelection(seq, true)).entries.filter((e) => e.inSelection);
            const stay = current.filter((e) => !goneKeys.has(entryKey(e))).map((e) => e.it);
            // the selection set to what stays, in createEmptySelection's callback (Adobe's documented form), or
            // cleared; no detached createWithTrackItems selection with removeItem (see setSelectionTo)
            if (!stay.length) {
              used = "clearSelection";
              await settle(seq.clearSelection(), "Sequence#clearSelection");
              return;
            }
            const r = setSelectionTo(seq, stay);
            used = r.method;
            await settle(r.returned, "Sequence#setSelection");
          },
          async readBack() {
            const now = await readSelection(await freshSeq(env));
            return withProblems({ method: used, count: now.count, entries: now.entries }, selectionProblems(now, keep, gone));
          },
        };
      },
    },
  };

  /* ---------- reads ---------- */

  /* One getter of a track item as a row {name, api, status: ok | absent | threw, value}. */
  async function itemRow(name, api, obj, method, view) {
    if (!core.isFn(obj, method)) return { name, api, status: "absent", value: null };
    try {
      const v = await obj[method]();
      return { name, api, status: "ok", value: view ? view(v) : (v === undefined ? null : v) };
    } catch (e) {
      return { name, api, status: "threw", value: null, error: core.errorMessage(e) };
    }
  }

  /* A detached TrackItemSelection, used only inside the createEmptySelection callback that made it (Adobe's documented
     form; no await in it, never passed to setSelection, so the Timeline selection is not touched): addItem(clip), read,
     removeItem(clip), read. Each read asks both readers, inside the callback: getTrackItems (documented, live-verified
     on the Timeline selection) and getItems (undocumented on TrackItemSelection). A list is counted at once; a Promise
     gets its handlers attached there and its answer is waited for after the callback. Live b72 (10 Dec, fix-live-5's
     form: getItems only, both answers awaited after the callback): after addItem 1, after removeItem the Promise
     rejected "The script object is no longer valid." So every read is reported on its own (reads), and
     itemsAfterAdd / itemsAfterRemove take getTrackItems' count, else getItems' (itemsVia names the reader). */
  async function selectionTest(it) {
    const T = TIS();
    if (!T || !core.isFn(T, "createEmptySelection")) return { status: "absent", api: "TrackItemSelection.createEmptySelection" };
    const countOf = (v) => (v === null || v === undefined ? null : Array.from(v).length);
    const pending = [];
    // one reader's answer, taken inside the callback: {count} | {error} | {absent}; a Promise's settles later
    const take = (sel, method) => {
      if (!core.isFn(sel, method)) return { absent: true };
      const r = {};
      try {
        const v = sel[method]();
        if (v && typeof v.then === "function") {
          pending.push(v.then((x) => {
            try { r.count = countOf(x); } catch (e) { r.error = core.errorMessage(e); }
          }, (e) => { r.error = core.errorMessage(e); }));
        } else {
          r.count = countOf(v);
        }
      } catch (e) {
        r.error = core.errorMessage(e);
      }
      return r;
    };
    const readers = (sel) => ({ getTrackItems: take(sel, "getTrackItems"), getItems: take(sel, "getItems") });
    let raw = null;
    let err = null;
    let returned;
    try {
      returned = T.createEmptySelection((sel) => {
        try {
          const r = { hasRemoveItem: core.isFn(sel, "removeItem") };
          r.added = sel.addItem(it, true);
          r.afterAdd = readers(sel);
          r.removed = r.hasRemoveItem ? sel.removeItem(it) : null;
          r.afterRemove = readers(sel);
          raw = r;
        } catch (e) {
          err = core.errorMessage(e);
        }
      });
    } catch (e) {
      err = core.errorMessage(e);
    }
    await Promise.all(pending);
    const out = { status: err === null && raw ? "ok" : "threw", api: "TrackItemSelection#addItem / #getTrackItems / #getItems / #removeItem",
      returned: ["boolean", "number", "string"].indexOf(typeof returned) >= 0 ? returned : null };
    if (err !== null) out.error = err;
    if (!raw) { if (err === null) out.error = "the createEmptySelection callback did not run"; return out; }
    const view = (r) => (r.absent ? "absent" : r.error !== undefined ? { error: r.error } : r.count === undefined ? null : r.count);
    const reads = {};
    for (const step of ["afterAdd", "afterRemove"]) {
      reads[step] = { getTrackItems: view(raw[step].getTrackItems), getItems: view(raw[step].getItems) };
    }
    const via = ["getTrackItems", "getItems"].find((m) => typeof reads.afterAdd[m] === "number" && typeof reads.afterRemove[m] === "number")
      || ["getTrackItems", "getItems"].find((m) => reads.afterAdd[m] !== "absent") || "getTrackItems";
    Object.assign(out, { added: typeof raw.added === "boolean" ? raw.added : null,
      itemsAfterAdd: reads.afterAdd[via],
      removed: raw.hasRemoveItem ? (typeof raw.removed === "boolean" ? raw.removed : null) : "absent",
      itemsAfterRemove: reads.afterRemove[via], itemsVia: via, reads });
    return out;
  }

  const QUERIES = {
    "clip.speed": async (p, ctx) => {
      const { sequence } = await core.requireSequence(ctx);
      const c = await clipRef(sequence, p);
      const half = (await core.frameTicksOf(sequence)) / TPS / 2;
      const clip = await speedView(c.tr.label, c.it);
      clip.linked = [];
      for (const x of await linkedOf(sequence, c, half)) clip.linked.push(await speedView(x.tr.label, x.it));
      return { what: "clip.speed", sequence: sequence.name, track: c.tr.label, clip };
    },

    "clip.info": async (p, ctx) => {
      const { sequence } = await core.requireSequence(ctx);
      const c = await clipRef(sequence, p);
      const kind = c.tr.kind === "video" ? "VideoClipTrackItem" : "AudioClipTrackItem";
      const entries = [
        await itemRow("name", `${kind}#getName`, c.it, "getName"),
        await itemRow("duration", `${kind}#getDuration`, c.it, "getDuration", core.secs),
        await itemRow("matchName", `${kind}#getMatchName`, c.it, "getMatchName"),
        await itemRow("type", `${kind}#getType`, c.it, "getType"),
        await itemRow("disabled", `${kind}#isDisabled`, c.it, "isDisabled"),
        await itemRow("mediaType", `${kind}#getMediaType`, c.it, "getMediaType", (v) => (typeof v === "number" ? v : core.tryGetSync(() => String(v)))),
      ];
      const out = { what: "clip.info", sequence: sequence.name, track: c.tr.label, clip: brief(c), count: entries.length, entries };
      if (p.selectionTest === true) out.selectionTest = await selectionTest(c.it);
      return out;
    },

    selection: async (p, ctx) => {
      const { sequence } = await core.requireSequence(ctx);
      needSelection(sequence, ["getSelection"]);
      const now = await readSelection(sequence);
      return { what: "selection", sequence: sequence.name, count: now.count, entries: now.entries };
    },
  };

  return { ops: OPS, queries: QUERIES };
};
