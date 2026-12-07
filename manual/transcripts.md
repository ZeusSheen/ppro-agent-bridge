# Transcripts

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Getting a transcript (Whisper-first)

Preferred path — run local Whisper yourself; do not wait for Premiere:
1. Find the source file path: from the user, or from `export_otio` (each clip
   records its media path), or `get_project` context.
2. `python transcribe.py "<path>" --output tr.json --language en` (use `zh` for
   Chinese; omit `--language` to auto-detect). First run downloads model weights.
   No words at all → `NO_SPEECH`, and nothing is written.
3. Whisper confidence values are REAL — `--min-conf 0.8` on the digest is a
   valid quality filter.

Premiere-native transcripts (via `export_transcript`) are also fine when they
already exist, but their confidence field is placeholder 1.0 — judge quality
from the text. A clip without a transcript, or with only Premiere's empty
placeholder, is refused with `NO_TRANSCRIPT`.

**Premiere Speech-to-Text** (`transcribe_clip`, Premiere 26.5+): use it when the
user wants Premiere's own transcript in the project (Text panel, captions).
- `python ppro.py transcribe_clip --item "interview.mp4" --language en-US --output tr.json`
  starts the job, polls every 5 s for up to `--wait` seconds (default 600) and
  exports the result. `--wait 0` returns the `jobId` at once: poll
  `list_transcripts --jobs` (`hasTranscript` is the truth), then `export_transcript`.
- `--language` takes Premiere's language codes (`en-US`, case-insensitive) — not
  the lowercase codes inside transcript JSON (`en-us`). Unknown → `BAD_PARAMS`.
  `LANGUAGE_UNAVAILABLE`: the language pack is not installed — ask the user to
  install it in Premiere (the bridge never triggers that prompt).
- Refused: sequences, clips that already have a transcript with words
  (`TRANSCRIPT_EXISTS`), clips with a job running (`TRANSCRIBE_RUNNING`, which also
  blocks `set_fps`, `relink` and `import_transcript` on that clip).
- `TRANSCRIBE_TIMEOUT`: the job may still finish — poll `list_transcripts --jobs`.
  `TRANSCRIBE_LOST`: the panel was reloaded and forgot its jobs; check
  `hasTranscript` in `list_transcripts`. `TRANSCRIBE_FAILED`: Premiere refused or
  failed the job.
- Whisper stays the default: real confidences, no project change, works without Premiere.

**Attaching a transcript** (`import_transcript`): the file is checked against the
transcript schema first (`TRANSCRIPT_INVALID`, nothing sent). The panel imports
it, reads it back and reports `wordsIn` / `wordsOut`. A clip that already has words
is refused (`TRANSCRIPT_EXISTS`) unless `--replace` — use that only when the user
agrees. Import works on 27.1 (verified live); some older builds (26.x) import an
empty shell: the clip ends up without words and the reply is
`TRANSCRIPT_NOT_IMPORTED` (outcome `committed`). That is a Premiere bug, not the
file: tell the user and offer the manual route — import the JSON in Premiere's Text
panel (Transcript tab). The digest never needs the import.

**Captions on a cut someone else finished.** Transcribe the timeline's own audio (`export_audio --render`, then
`transcribe.py`): times are sequence seconds, and what the editor cut is gone. A line that starts at a cut changes on
the cut (Whisper put such starts up to 0.6 s early); elsewhere take the start from the audio's energy after the pause.
