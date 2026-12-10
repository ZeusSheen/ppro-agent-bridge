# Rendering a deliverable

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Rendering a deliverable (`list_presets`, `export_video`)

`export_video --preset "00 - Match Source - High bitrate" --output <folder>\cut.mp4`
renders the active sequence inside Premiere (no Media Encoder; the project does not
change):
- Presets are Premiere's own `.epr` files. `list_presets` reads the system presets next
  to the running Premiere (`MediaIO/systempresets`, folders named by the exporter's
  FourCCs, decoded to a format) and the user's (Documents\Adobe\Adobe Media
  Encoder\<version>\Presets). A name several formats share ("01 - Match Source":
  QuickTime, DNx MXF, XDCAM MXF) is `AMBIGUOUS` — add `--format quicktime` or pass the
  `.epr` path. Without a running Premiere only the user presets are listed (or set
  `PPRO_PRESET_DIR` to a `systempresets` folder).
- The panel hands Premiere's encoder every drive-letter path with backslashes (0.8.1). On
  27.1 b72 a preset path written with forward slashes was not read: `export.encode_item` still
  answered true and Media Encoder wrote only the audio (`<output>.aac` + `.aac.xmp`). The
  same call with backslashes rendered the full H.264 file. Media Encoder (`export.encode_item`,
  a clip or a sequence's own item) also writes `<name><uuid>.m4v` and `.aac` first and the
  `.mp4` only at the end, after a minute or more: judge the result by the final file and
  ffprobe (a video stream), not by what the folder holds midway.
- Refused before anything is sent: an output whose extension the format does not write
  (`.mp4` for H.264 / HEVC, `.mov` for QuickTime, `.wav` …), an existing file without
  `--overwrite` (`CONFIRM_REQUIRED`), a read-only one even with it (Premiere fails with
  "Unable to initialize export!"), and still-sequence presets (PNG, DPX …: use
  `export_frames`). `--dry-run` resolves all of that and renders nothing. With
  `--overwrite` Premiere 27.1 replaces the file in place, without a dialog (WAV, PNG and
  H.264 measured).
- Afterwards ffprobe compares the file with the sequence: `checks.frameSize`, `fps` and
  `duration` (one frame of slack). A mismatch is a warning, not a failure: "High Quality
  1080 HD" letterboxes a 1080×1920 sequence into 1920×1080, so render vertical cuts with
  a Match Source preset. No new file afterwards is `EXPORT_FAILED`.
- Live on 27.1: "00 - Match Source - High bitrate" (H.264) rendered 79 s of 1080×1920
  59.94 in 52.7 s, and 253 s in 79–161 s (the same sequence varies: 161 s, then 98 s). The
  "01 - Match Source" (QuickTime) preset returned false on one sequence (`EXPORT_FAILED`)
  and rendered 253 s in 230 s on another.
- **The render is a job** (ping `features` has `exportJobs`; the reply says `mode: "job"`):
  the panel starts it and answers at once, the CLI polls `export_status` every 2 s with no
  time limit and reports `renderSeconds`, `polls`, `progressSamples` and the panel's `job`
  (state, progress, which encoder events fired: `events`, `routes`, `eventKeys`). The job
  ends only when Premiere's `exportSequence` returns (`settledBy: "promise"`): the encoder
  events are not tied to one render (a frame export or the user's own export fires them
  too), so they only report progress and why a render failed. On 27.1 none fires at all
  (three renders and a frame export, 2 Nov: `events` empty), so `progress` stays null and
  the file is the only sign of life: an H.264 render writes `<name><uuid>.m4v` and `.aac`
  beside the target and the `.mp4` only at the end; those count. The panel and Premiere
  reads answer normally while it renders. The CLI stops waiting early
  only on a stall: no progress, no event and no growth of the output file
  for `--stall-seconds` (default 180) — then `EXPORT_STALLED` (outcome `unknown`,
  `data.jobId`), unless the file already holds the whole sequence (accepted with
  `doneBy: "file"` and a warning). A failed or cancelled job is `EXPORT_FAILED`; a job the
  panel forgot (it was reloaded) is `EXPORT_LOST` — look at the file before rendering
  again. One render at a time: another export while one runs is `EXPORT_RUNNING`
  (`review_cuts --render` included); do not edit the timeline while it renders.
- **Longer than your shell allows** (a 10-minute command limit, say): `--detach` starts the
  render and returns `jobId` at once; `export_video --job <id> --detach` looks once (state,
  progress); `export_video --job <id>` waits for it and checks the file (output and preset
  come from the job). After `EXPORT_STALLED`, `--job <id>` resumes the wait.
- An older panel (no `exportJobs`) renders in one request of at most 10 minutes (the
  broker's limit): a sequence longer than about 12 minutes may not finish in time (the
  dry run warns, `mode: "sync"`). On a timeout Premiere keeps rendering and the panel
  reports stuck: Reload the current panel.

**AAF and FCP XML** (`export_aaf`, `export_xml`; neither is measured live yet). For an
editor or a sound mix elsewhere (Avid, Pro Tools, Resolve):
- `export_aaf --output <folder>\cut.aaf` runs Premiere's `exportAAF` as an export job
  (same table and one-at-a-time rule as renders: `EXPORT_RUNNING`). Options are sent only
  when given (`--embed-audio`, `--audio-format wav|aiff`, `--sample-rate`,
  `--bits-per-sample 16|24`, `--handle-frames`, `--trim-sources`, `--mixdown-video` with
  `--video-mixdown-preset p.epr`, `--explode-to-mono`, `--preserve-parent-folder`,
  `--interleave-without-effects`, `--render-audio-effects`: every `AAFExportOptions` setter); the reply lists
  `optionsSet` and every option's value read back (`optionValues`).
- On 27.1 b21, when an effect or transition cannot go into the AAF, Premiere opens a
  **modal "AAF export log"** and `exportAAF` does not return until someone clicks OK. A
  job that runs 10 s without new bytes makes the reply carry `hint` / `dialogSuspected`;
  no state change and no new bytes for `--stall-seconds` is `EXPORT_STALLED` (outcome
  `unknown`) with that hint. Ask the user to click OK in Premiere (and what the log
  listed: those effects are not in the AAF), then `export_aaf --job <id>` waits again.
  Whether the panel answers other requests while the log is up is not measured.
- Afterwards the `.aaf` must be new and not empty (ffprobe cannot read AAF). An existing
  file needs `--overwrite`; whether Premiere asks before replacing it is not measured.
- `export_xml --output <folder>\cut.xml` is the no-dialog alternative: Final Cut Pro 7
  XML with Premiere's UI suppressed, synchronous, checked for `<?xml` and `<xmeml>`.
  Refused while an AAF job runs.
