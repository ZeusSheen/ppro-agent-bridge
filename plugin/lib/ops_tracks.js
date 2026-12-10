/* ops_tracks.js: the tracks reads and ops of the whitelisted generic layer (see handlers_ops.js and ../../DEV_NOTES_0.8.md).
 * Ops: track.set_locked / track.set_targeted (Actions in the request's one transaction), track.set_muted (Track#setMute,
 * a direct call: no Action exists, not an undo step), track.set_name (audio and caption tracks; video: track.rename).
 * Reads: tracks.state (every video, audio and caption track), captions.items (one caption track's items), clips.flags
 * (per clip: selected, track index, media type, adjustment layer, reversed).
 * Track labels: V1.. / A1.. / C1.. (caption tracks; shared.parseTrack knows V / A only, so this module parses its own).
 * Live 27.1 build 72 (9 Dec 2026): a track object fetched before a transaction is no longer valid after it ("The script
 * object is no longer valid."), so every read-back, every direct call and every later read fetches the track again
 * from the sequence. Getters whose sync / async form is not measured are awaited (tryGet takes both).
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const timeline = deps.timeline;
  const BridgeError = core.BridgeError;
  const secs = core.secs;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;

  const TRACK_RE = /^([VvAaCc])([1-9][0-9]*)$/;
  const KIND_OF = { V: "video", A: "audio", C: "caption" };
  const PREFIX = { video: "V", audio: "A", caption: "C" };
  const CLASS = { video: "VideoTrack", audio: "AudioTrack", caption: "CaptionTrack" };
  const MEDIA_NAMES = ["VIDEO", "AUDIO", "DATA", "ANY"];

  const labelOf = (kind, index) => PREFIX[kind] + (index + 1);
  const bool = (v) => (typeof v === "boolean" ? v : null);

  /* "C1" -> {kind: "caption", index: 0, label: "C1"}; V / A as shared.parseTrack; anything else is BAD_PARAMS. */
  function parseAnyTrack(text) {
    const m = TRACK_RE.exec(String(text));
    if (!m) throw shared.bad(`track "${text}" is not a track label (V1, V2, ..., A1, A2, ... or C1, C2, ...)`);
    const kind = KIND_OF[m[1].toUpperCase()];
    const index = Number(m[2]) - 1;
    return { kind, index, label: labelOf(kind, index) };
  }

  /* How many caption tracks the sequence has; 0 on a build without the call, read strictly otherwise. */
  async function captionCount(sequence) {
    if (!core.isFn(sequence, "getCaptionTrackCount")) return 0;
    let v;
    try {
      v = await sequence.getCaptionTrackCount();
    } catch (e) {
      throw new BridgeError("INTERNAL", `[read] the caption track count could not be read: ${core.errorMessage(e)}`);
    }
    const n = v === null || v === undefined || v === "" ? NaN : Number(v);
    if (!Number.isInteger(n) || n < 0) throw new BridgeError("INTERNAL", `[read] the caption track count came back as ${v}`);
    return n;
  }

  async function countOf(sequence, kind) {
    return kind === "caption" ? captionCount(sequence) : timeline.trackCount(sequence, kind);
  }

  const captionsReadable = (sequence) => core.isFn(sequence, "getCaptionTrack") && core.isFn(sequence, "getCaptionTrackCount");

  /* A track that must exist, fetched from the sequence now (never a copy from before a transaction). */
  async function getAnyTrack(sequence, kind, index) {
    if (kind !== "caption") return timeline.getTrack(sequence, kind, index);
    if (!captionsReadable(sequence)) {
      throw new BridgeError("UNSUPPORTED", "Sequence#getCaptionTrack / getCaptionTrackCount are not available on this Premiere build.");
    }
    const count = await captionCount(sequence);
    if (index < 0 || index >= count) {
      throw new BridgeError("NOT_FOUND", `${labelOf(kind, index)} does not exist (sequence has ${count} caption tracks).`);
    }
    let track;
    try {
      track = await sequence.getCaptionTrack(index);
    } catch (e) {
      throw new BridgeError("INTERNAL", `[read] ${labelOf(kind, index)} could not be read: ${core.errorMessage(e)}`);
    }
    if (!track) throw new BridgeError("INTERNAL", `[read] ${labelOf(kind, index)} came back empty`);
    return track;
  }

  /* A Guid (or a string) as text; null when it has none. */
  function guidText(g) {
    if (g === null || g === undefined) return null;
    const s = typeof g === "string" ? g : tryGetSync(() => g.toString());
    return typeof s === "string" && s !== "" && s.indexOf("[object") !== 0 ? s : null;
  }

  /* getMediaType() of a track or a track item: {mediaType: the Guid as text, mediaTypeName: VIDEO / AUDIO / DATA / ANY
     when it is one of Constants.MediaType, else null}. */
  async function mediaTypeOf(obj) {
    const text = guidText(await tryGet(() => obj.getMediaType()));
    const table = ppro.Constants && ppro.Constants.MediaType;
    let name = null;
    if (text !== null && table) {
      for (const k of MEDIA_NAMES) {
        if (guidText(tryGetSync(() => table[k])) === text) { name = k; break; }
      }
    }
    return { mediaType: text, mediaTypeName: name };
  }

  const readLocked = async (t) => bool(tryGetSync(() => t.locked));
  const readTargeted = async (t) => bool(await tryGet(() => t.isTargeted()));
  const readMuted = async (t) => bool(await tryGet(() => t.isMuted()));
  const readName = async (t) => tryGetSync(() => t.name);

  function trackId(t) {
    const v = tryGetSync(() => t.id);
    if (typeof v === "number" || typeof v === "string") return v;
    return guidText(v);
  }

  async function describeTrack(sequence, kind, index) {
    const label = labelOf(kind, index);
    const t = await getAnyTrack(sequence, kind, index);
    const media = await mediaTypeOf(t);
    const trackIndex = await tryGet(() => t.getIndex());
    return {
      label, kind, index,
      trackIndex: typeof trackIndex === "number" ? trackIndex : null,
      name: await readName(t),
      locked: await readLocked(t), targeted: await readTargeted(t), muted: await readMuted(t),
      id: trackId(t), mediaType: media.mediaType, mediaTypeName: media.mediaTypeName,
      clipCount: (await timeline.clipItems(t, label)).length,
    };
  }

  /* A caption item as CaptionDataClipTrackItem (getStartTime / getEndTime / getDuration). */
  function asCaption(it) {
    if (core.isFn(it, "getStartTime")) return it;
    const cls = ppro.CaptionDataClipTrackItem;
    const cast = cls && core.isFn(cls, "queryCast") ? tryGetSync(() => cls.queryCast(it)) : null;
    return cast || it;
  }

  /* ---------- ops ---------- */

  // Action ops: op -> the field it writes (also its param), the track's Action method, how the field is read.
  // A fixed table: the method name never comes from the request.
  const FLAG_SETTERS = {
    "track.set_locked": { field: "locked", method: "createSetLockedAction", read: readLocked },
    "track.set_targeted": { field: "targeted", method: "createSetTargetedAction", read: readTargeted },
  };

  function flagSetter(s) {
    return {
      needs: "sequence",
      async plan(env, op) {
        const tr = parseAnyTrack(op.track);
        const want = op[s.field];
        const track = await getAnyTrack(env.sequence, tr.kind, tr.index);
        if (!core.isFn(track, s.method)) {
          throw new BridgeError("UNSUPPORTED", `${CLASS[tr.kind]}#${s.method} is not available on this Premiere build.`);
        }
        return {
          target: { track: tr.label }, keys: [[`track:${tr.label}`, s.field]],
          before: { [s.field]: await s.read(track) }, after: { [s.field]: want },
          build: () => track[s.method](want),  // inside the transaction callback: the plan's track is still valid there
          async readBack() {
            const now = await getAnyTrack(env.sequence, tr.kind, tr.index);
            const got = await s.read(now);
            return { readBack: { [s.field]: got }, verified: got === want };
          },
        };
      },
    };
  }

  return {
    ops: {
      "track.set_locked": flagSetter(FLAG_SETTERS["track.set_locked"]),
      "track.set_targeted": flagSetter(FLAG_SETTERS["track.set_targeted"]),

      "track.set_muted": {
        needs: "sequence",
        direct: true,
        async plan(env, op) {
          const tr = parseAnyTrack(op.track);
          const track = await getAnyTrack(env.sequence, tr.kind, tr.index);
          if (!core.isFn(track, "setMute")) {
            throw new BridgeError("UNSUPPORTED", `${CLASS[tr.kind]}#setMute is not available on this Premiere build.`);
          }
          return {
            target: { track: tr.label }, keys: [[`track:${tr.label}`, "muted"]],
            before: { muted: await readMuted(track) }, after: { muted: op.muted },
            async run() {
              // after the transaction: the plan's track may be stale by now, so fetch it again
              const now = await getAnyTrack(env.sequence, tr.kind, tr.index);
              if ((await now.setMute(op.muted)) === false) {
                throw new BridgeError("TRANSACTION_FAILED", `${CLASS[tr.kind]}#setMute returned false.`);
              }
            },
            async readBack() {
              const got = await readMuted(await getAnyTrack(env.sequence, tr.kind, tr.index));
              return { readBack: { muted: got }, verified: got === op.muted };
            },
          };
        },
      },

      "track.set_name": {
        needs: "sequence",
        async plan(env, op) {
          const tr = parseAnyTrack(op.track);
          if (tr.kind === "video") {
            throw shared.bad(`track.set_name renames audio and caption tracks; ${tr.label} is a video track (track.rename renames it)`);
          }
          shared.requireName(op.name, "name");
          const track = await getAnyTrack(env.sequence, tr.kind, tr.index);
          if (!core.isFn(track, "createSetNameAction")) {
            throw new BridgeError("UNSUPPORTED", `${CLASS[tr.kind]}#createSetNameAction is not available on this Premiere build.`);
          }
          return {
            target: { track: tr.label }, keys: [[`track:${tr.label}`, "name"]],
            before: { name: await readName(track) }, after: { name: op.name },
            build: () => track.createSetNameAction(op.name),
            async readBack() {
              const got = await readName(await getAnyTrack(env.sequence, tr.kind, tr.index));
              return { readBack: { name: got }, verified: got === op.name };
            },
          };
        },
      },
    },

    queries: {
      "tracks.state": async (p, ctx) => {
        const { sequence } = await core.requireSequence(ctx);
        const tracks = [];
        for (const kind of ["video", "audio", "caption"]) {
          const n = await countOf(sequence, kind);
          for (let i = 0; i < n; i++) tracks.push(await describeTrack(sequence, kind, i));
        }
        return { what: "tracks.state", sequence: sequence.name, count: tracks.length, tracks };
      },

      "captions.items": async (p, ctx) => {
        const tr = parseAnyTrack(p.track);
        if (tr.kind !== "caption") {
          throw shared.bad(`captions.items reads caption tracks (C1, C2, ...); ${tr.label} is a ${tr.kind} track`);
        }
        const { sequence } = await core.requireSequence(ctx);
        if (!captionsReadable(sequence)) {
          throw new BridgeError("NOT_FOUND", `${tr.label}: caption tracks cannot be read on this Premiere build ` +
            "(no Sequence#getCaptionTrack).");
        }
        const track = await getAnyTrack(sequence, "caption", tr.index);
        const rows = [];
        for (const it of await timeline.clipItems(track, tr.label)) {
          const c = asCaption(it);
          rows.push({
            start: secs(await tryGet(() => c.getStartTime())),
            end: secs(await tryGet(() => c.getEndTime())),
            duration: secs(await tryGet(() => c.getDuration())),
          });
        }
        rows.sort((a, b) => (a.start || 0) - (b.start || 0));
        const entries = rows.map((r, i) => Object.assign({ index: i }, r));
        return { what: "captions.items", sequence: sequence.name, track: tr.label, count: entries.length, entries };
      },

      "clips.flags": async (p, ctx) => {
        const hasAt = typeof p.atSeconds === "number";
        const hasRange = typeof p.fromSeconds === "number";
        if (hasAt && hasRange) throw shared.bad("Give atSeconds or fromSeconds + toSeconds, not both.");
        if (hasRange && p.toSeconds < p.fromSeconds) throw shared.bad("toSeconds must not be before fromSeconds.");
        let list = null;
        if (typeof p.track === "string") {
          const tr = parseAnyTrack(p.track);
          if (tr.kind === "caption") {
            throw shared.bad(`clips.flags reads video and audio clips; ${tr.label} is a caption track (captions.items reads it)`);
          }
          list = [tr];
        }
        const { sequence } = await core.requireSequence(ctx);
        if (!list) {
          list = [];
          for (const kind of ["video", "audio"]) {
            const n = await timeline.trackCount(sequence, kind);
            for (let i = 0; i < n; i++) list.push({ kind, index: i, label: labelOf(kind, i) });
          }
        }
        const tracks = [];
        for (const t of list) {
          const track = await timeline.getTrack(sequence, t.kind, t.index);
          const clips = [];
          for (const it of await timeline.clipItems(track, t.label)) {
            const d = { name: await tryGet(() => it.getName()), start: secs(await tryGet(() => it.getStartTime())),
              end: secs(await tryGet(() => it.getEndTime())) };
            if (hasAt && !timeline.overlaps(d, p.atSeconds, p.atSeconds)) continue;
            if (hasRange && !timeline.overlaps(d, p.fromSeconds, p.toSeconds)) continue;
            const media = await mediaTypeOf(it);
            const trackIndex = await tryGet(() => it.getTrackIndex());
            clips.push(Object.assign(d, {
              selected: bool(await tryGet(() => it.getIsSelected())),
              trackIndex: typeof trackIndex === "number" ? trackIndex : null,
              mediaType: media.mediaType, mediaTypeName: media.mediaTypeName,
              adjustmentLayer: bool(await tryGet(() => it.isAdjustmentLayer())),
              speedReversed: bool(await tryGet(() => it.isSpeedReversed())),
            }));
          }
          clips.sort((a, b) => (a.start || 0) - (b.start || 0));
          tracks.push({ label: t.label, kind: t.kind, index: t.index, clips });
        }
        return { what: "clips.flags", sequence: sequence.name, tracks };
      },
    },
  };
};
