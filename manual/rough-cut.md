# Rough cuts and listening to the edit

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Raw shoot footage: take selection (common case)

Talking-head raw footage (interviews, pieces-to-camera) contains direction
chatter and retakes. In the digest, expect and classify:
- **Direction/setup**: crew talk that is not part of the piece — framing and
  positioning instructions, readiness checks, count-ins, prompt/notes handling.
- **False starts / broken takes**: a passage that stops abruptly, followed by
  direction, followed by the SAME passage again.
- **Clean takes**: the repeated passage's complete, uninterrupted version —
  usually the LAST occurrence.

Rules: cut all direction chatter; for repeated passages keep exactly one take,
preferring the last complete one (earlier takes exist because they failed);
when unsure which take is cleaner, export a frame from each and compare, or ask.

## Transcript-driven rough cut: standard workflow

1. Obtain digest (Whisper-first, manual/transcripts.md). Read ALL sentences before deciding.
2. Make every content decision in text first: classify takes, pick sentences,
   order them, compute total runtime against the user's target.
3. Merge digest lines that are one spoken sentence split across rows (contiguous
   timestamps, text flows on) — cut at real sentence boundaries, not row breaks.
4. Place cuts one sentence-run at a time: `insert_clip --in <start> --out <end>
   --at <running position> --label "<short intent>"`. Leave breathing room: start
   ~0.25 s before the first word and end ~0.35 s after the last one, inside the
   source pause — never cut at the middle of a pause, and never into the next word
   (`review.pad_cut_points` computes these ranges from word timings; a short pause
   is shared, 60 % to the outgoing tail). Treat timestamps as ±0.2 s.
   To change an edit that already exists (and keep the editor's volume, scaling,
   effects), use `cut_range` / `extend_cut` instead of re-placing ranges — see
   "Cutting without a razor" (manual/cutting.md).
5. Listen: `review_cuts` (and `--render` once the mix matters). Fix every `SLIVER`
   in the lint, then the `CLIPPED`/`TIGHT_*` cuts the source allows (below). Then
   look sparsely: `export_frame --at` at 1–3 cut points (mid-grimace faces,
   clipped gestures), not every frame.
6. Report: chosen sentences with timecodes, skipped material and why, total
   runtime, what the listening report still flags, undo labels used.

## Listening to the edit (`review_cuts`, `lint_timeline`)

UXP cannot play or meter audio, so the bridge listens offline. `review_cuts`
builds the dialogue track (default `A1`; `--track` repeats) as a WAV and measures
every cut on it:
- **Shadow mix** (default): rebuilt from the source files with ffmpeg — fast, needs
  only ffmpeg, but clip/track volume, keyframes, audio effects and other tracks
  are NOT applied (the report's `notes` say so). It needs every clip's media file:
  items Premiere generates (Enhance Speech results, nested sequences) have no
  media path, so `review_cuts` and `export_audio` refuse with `NO_MEDIA` (listing
  the clips in `data.clips`) rather than measure silence — run them with `--render`.
- **`--render`**: Premiere renders its own mix (all tracks, volume applied) through
  `export_sequence` with Premiere's "Waveform Audio 48kHz 16-bit" preset, found
  next to the running Premiere (`--preset` or `PPRO_WAV_PRESET` override it), and the
  report adds `loudness` (integrated LUFS, LRA, true peak). A minute renders in a
  second or two. Cuts past the end of a short render are marked `unheard`.

Flags per cut (`details` says what was measured and what to do):
`TIGHT_OUT` (less than `--post-roll`, default 0.35 s, of quiet after the outgoing
words), `TIGHT_IN` (less than `--pre-roll`, 0.25 s, before the incoming words),
`CLIPPED` (speech within 30 ms of the cut: a word cut off), `LEVEL_JUMP` (room tone
jumps > 6 dB; `levelJumpUncertain` when a side has no real pause to measure),
`CLICK` (a waveform step at the cut). With `--words tr.json` — a transcript of the
report's own WAV (`transcribe.py` on it), so times are sequence seconds — it adds
`CUT_IN_WORD` and `LOW_CONF_WORD`. Program head/tail get only CLIPPED/CLICK.
`lint` (also standalone: `lint_timeline`) lists `SLIVER` (a piece shorter than
`--sliver`, 0.5 s — the "weird cut" an editor spots at once), `CUTS_TOO_CLOSE`,
`GAP`, `OVERLAP`, `AV_CUT_MISMATCH` (V1 and A1 cut a few frames apart),
`PAST_END` and `OFF_GRID` (clip edges a few µs off the frame grid: past a boundary,
the picture cuts a frame after the sound; older panels wrote them — Reload the panel,
then `snap_edges` puts every edge back on its frame). Sequence times the bridge
writes land on whole frames. Exit code 1 unless `clean` (no flags and no error-severity lint;
warnings such as a short caption gap are listed but do not count). Breaths count as
sound; picture is not heard — look at faces with `export_frames`.

**Fixing what it flags** (lessons from a real re-cut):
- Whisper word times drift by up to half a second, and the first word after a
  silence is smeared back into it. Decide where a pause really is from the audio
  energy (what `review_cuts` measures), and use the words only to know what is said.
- To know whether a flagged cut actually clips a word, transcribe the report's WAV
  (`transcribe.py review_shadow.wav`) and read the words around the cut: a fragment
  you can hear shows up as a stray word ("And" from a 19-frame sliver); a breath or
  a word ending does not.
- `TIGHT_*` with a real pause in the source → `extend_cut` into it. With no pause
  (the speaker runs sentences together) there is nothing to extend: leave it, or
  choose a different sentence boundary — say so in the report rather than padding.
- A pause you add exposes the edges next to it: a word that ended a few ms early,
  or an incoming clip that starts inside a soft word, was masked by the next word
  and is audible once silence follows. After every `extend_cut`, listen to both
  sides again (and read the mix transcript: a stray "And" is half a word).
- Outgoing words often end in a soft decay (an "l", a nasal) that runs past the
  frame where you can cut. Extend to the frame just before the next sound, then
  fade the last 2 frames: `set_params --track A1 --at <s>` with two Level keyframes
  (`timeBase: "sequence"`, clip end − 2 frames at the current level, clip end at 0).
  That removes the CLICK without cutting the word. The same fade softens the onset
  of a next word that runs on with no gap (end the clip at the original cut, fade
  2 frames) — trimming into run-on speech cuts the previous word instead.
- A fragment next to an SFX hit or a graphic beat: trim it on the dialogue only
  (`cut_range --track A1 --no-ripple`) so picture, SFX and graphics keep their
  timing; the pause it leaves is a lint warning, not an error, when music or SFX
  play under it.
