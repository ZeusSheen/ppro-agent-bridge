"""Live evidence cases for the events category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

Requests run one at a time in the panel, so a watch only sees what its own request does: the watch cases send
events.watch together with a harmless change (a marker after the end of the sequence, the top video track's lock, and
triggerTest's mute flip, which the op puts back itself) and put the marker and the lock back in a second request.

  events.watch (marker + lock)
                                    a dry run (nothing changes), then events.watch 5 s on project, sequence, tracks,
                                    encoder and workspace with triggerTest, marker.add after the sequence end and
                                    track.set_locked on the top video track in ONE request; every listener came off,
                                    some events arrived (their names are recorded); then marker.remove and the lock
                                    put back, read back through query markers / tracks.state
  events.watch subscribeToEvent     only when --case names it (nothing is known to undo a subscription): the same with
                                    subscribe true on tracks and the encoder (the undocumented
                                    subscribeToEvent(eventName) before each listener): every call returned, and the top
                                    video track's events still arrived; the lock put back
  transcript reads                  read only: transcript.languages (codes, every pack flag a boolean), transcript.status
                                    of the first footage item (hasTranscript a boolean)
  transcript: import, export        --media: broll_audio.mp4 imported into the run's own bin (no transcript), the fixture
                                    tests/live/fixtures/tx_fixture_en.json imported onto it, transcript.status parse
                                    (hasTranscript, as many words, exported and parsed again); the bin removed
  transcript: Speech-to-Text
                                    --media: speech_en.wav (make_media.py --speech; else broll_audio.mp4) imported into
                                    the run's own bin, transcribe_clip en-US only when transcript.languages says its
                                    pack is installed (nothing is ever downloaded), transcript.status reads the
                                    transcript; the bin removed with it (remove_bins: dry run first). UXP has no call
                                    that removes a transcript: removing the item is the cleanup.
"""

import json
import math
from pathlib import Path

WATCH_CASE = "events.watch (marker + lock)"
WATCH_COVERS = ["EventManager#addEventListener", "EventManager#removeEventListener",
                "EventManager#addGlobalEventListener", "EventManager#removeGlobalEventListener"]
SUBSCRIBE_COVERS = ["VideoTrack#subscribeToEvent"]
READ_COVERS = ["Transcript#querySupportedLanguages", "Transcript#isLanguagePackAvailable", "Transcript#hasTranscript"]
ROUND_TRIP_COVERS = ["Transcript#exportToJSON", "Transcript#importFromJSON", "Transcript#createImportTextSegmentsAction"]
STT_COVERS = ["Transcript#transcribeClipProjectItem"]
SUBSCRIBE_CASE = "events.watch subscribeToEvent"
IMPORT_CASE = "transcript: import, export"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "tx_fixture_en.json"
WATCH_SECONDS = 5
STT_LANGUAGE = "en-us"  # as transcript.languages lists it (live b72)
STT_WAIT_S = 600


def register(case, u):
    """case: uxp_live.case (decorator); u: the uxp_live module (see tests/live/cases/effects.py)."""

    def tracks(run):
        return {t["label"]: t for t in run.query("tracks.state").get("tracks") or []}

    def markers(run):
        return run.query("markers").get("markers") or []

    def watch_op(**kw):
        return dict({"op": "events.watch", "seconds": WATCH_SECONDS}, **kw)

    def scratch(run):
        """The top video track and a marker time five seconds past the end of every clip."""
        seq = run.ops.get_sequence(run.rpc)
        end = max([seq.get("durationSeconds") or 0.0] + [c["end"] for c in run.timeline()])
        return u._top_video_track(run), run.snap(math.ceil(end) + 5.0)

    def watch_reply(run, name, got):
        """The events.watch result's read-back, with the checks every watch shares; None when it is missing."""
        res = next((r for r in got.get("results") or [] if r.get("op") == "events.watch"), None)
        if not res:
            run.record("FAIL", f"{name}: the watch", "no events.watch result in the reply")
            return None
        rb = res.get("readBack") or {}
        lis = rb.get("listeners") or {}
        run.check(f"{name}: every listener came off", res.get("verified") is True and lis.get("added", 0) > 0
                  and lis.get("removed") == lis.get("added") and not lis.get("removeFailed"),
                  f"{lis}; add errors {rb.get('addErrors')}; remove errors {rb.get('removeErrors')}")
        return rb

    def restore(run, name, ops, check):
        try:
            run.apply(ops, f"{name} put back")
            check()
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: PUT BACK FAILED ({ops})", e, write=True)
            run.left.setdefault("events", []).append(ops)

    @case(WATCH_CASE, write=True, covers=WATCH_COVERS,
          doc="A dry run, then ONE request: events.watch 5 s (project, sequence, tracks, encoder, workspace; triggerTest "
              "flips the top video track's mute and back), marker.add after the end of the sequence, track.set_locked "
              "on the top video track. Every listener came off, some events arrived (names recorded). Then "
              "marker.remove and the lock put back, read back.")
    def case_watch(run):
        name = "events.watch"
        label, at = scratch(run)
        before_lock = bool((tracks(run).get(label) or {}).get("locked"))
        before_markers = sorted(m.get("guid") for m in markers(run))
        title = f"{run.label} events"
        ops = [watch_op(targets=["project", "sequence", "tracks", "encoder", "workspace"], triggerTest=True),
               {"op": "marker.add", "name": title, "atSeconds": at},
               {"op": "track.set_locked", "track": label, "locked": not before_lock}]
        try:
            dry = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
            same = sorted(m.get("guid") for m in markers(run)) == before_markers and \
                bool((tracks(run).get(label) or {}).get("locked")) == before_lock
            listening = (dry.get("results") or [{}])[0].get("after", {}).get("listening") or []
            run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and same and bool(listening),
                      f"would listen to {sum(len(x.get('events') or []) for x in listening)} event name(s) on "
                      f"{len(listening)} target(s)")
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: dry run", e)
        try:
            got = run.apply(ops, name)
            rb = watch_reply(run, name, got)
            if rb is None:
                return
            names = rb.get("eventNames") or {}
            run.check(f"{name}: some events arrived", rb.get("count", 0) > 0,
                      f"{rb.get('count')} event(s) in {rb.get('seconds')} s: {names}; trigger {rb.get('trigger')}")
            lock_seen = any(e.get("target") == label and "Lock" in str(e.get("event")) for e in rb.get("events") or [])
            run.record("PASS" if lock_seen else "KNOWN_ISSUE", f"{name}: a lock event on {label}",
                       "arrived" if lock_seen else f"none on {label}; targets that fired: "
                       f"{sorted({e.get('target') for e in rb.get('events') or []})}")
            run.record("PASS" if names else "SKIP", f"{name}: event names that fired",
                       ", ".join(f"{k} x{v}" for k, v in sorted(names.items())) or "none")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            now = [m for m in markers(run) if m.get("name") == title]
            back = [{"op": "marker.remove", "guid": m["guid"]} for m in now[:1]]
            back.append({"op": "track.set_locked", "track": label, "locked": before_lock})
            restore(run, name, back, lambda: run.check(
                f"{name}: marker and lock put back",
                sorted(m.get("guid") for m in markers(run)) == before_markers
                and bool((tracks(run).get(label) or {}).get("locked")) == before_lock,
                f"{label} locked {before_lock}; {len(before_markers)} marker(s)"))

    @case(SUBSCRIBE_CASE, write=True, covers=SUBSCRIBE_COVERS,
          doc="Only when --case names it (29 calls of an undocumented method with a guessed argument, and nothing is "
              "known to undo a subscription): events.watch 5 s on tracks and the encoder with subscribe true (the undocumented "
              "subscribeToEvent(eventName) called on each before its listener) and track.set_locked on the top video "
              "track in one request: every call returned, the track's events still arrived; the lock put back. What "
              "subscribeToEvent adds is not shown: the listeners alone may deliver the same events.")
    def case_subscribe(run):
        name = "events.watch subscribe"
        if SUBSCRIBE_CASE not in (run.args.case or []):
            return run.record("SKIP", name, f"only with --case {SUBSCRIBE_CASE!r}: subscribeToEvent is undocumented")
        label, _ = scratch(run)
        before_lock = bool((tracks(run).get(label) or {}).get("locked"))
        ops = [watch_op(targets=["tracks", "encoder"], subscribe=True),
               {"op": "track.set_locked", "track": label, "locked": not before_lock}]
        try:
            got = run.apply(ops, name)
            rb = watch_reply(run, name, got)
            if rb is None:
                return
            sub = rb.get("subscribe") or {}
            run.check(f"{name}: every subscribeToEvent call returned", sub.get("calls", 0) > 0
                      and sub.get("ok") == sub.get("calls") and not sub.get("errors"),
                      f"{sub.get('ok')} of {sub.get('calls')}, returned {sub.get('returned')!r}; errors {sub.get('errors')}")
            here = [e for e in rb.get("events") or [] if e.get("target") == label]
            run.check(f"{name}: {label}'s events arrived", bool(here), f"{[e.get('event') for e in here]}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            restore(run, name, [{"op": "track.set_locked", "track": label, "locked": before_lock}], lambda: run.check(
                f"{name}: lock put back", bool((tracks(run).get(label) or {}).get("locked")) == before_lock,
                f"{label} locked {before_lock}"))

    # ------------------------------------------------------------------ transcripts

    def item_ref(i):
        return f"{i['bin']}/{i['name']}" if i.get("bin") else i["name"]

    def status(run, item, parse=False):
        return (run.query("transcript.status", item=item, parse=parse).get("entries") or [{}])[0]

    @case("transcript reads", covers=READ_COVERS,
          doc="Read only: transcript.languages (a language code each, every packAvailable a boolean); transcript.status "
              "of the first footage item of the project (hasTranscript a boolean).")
    def case_reads(run):
        name = "transcript reads"
        langs = run.query("transcript.languages").get("entries") or []
        run.check(f"{name}: transcript.languages", bool(langs) and all(isinstance(e.get("languageCode"), str)
                                                                         and isinstance(e.get("packAvailable"), bool)
                                                                         for e in langs),
                  f"{len(langs)}: " + ", ".join(f"{e.get('languageCode')}{'' if e.get('packAvailable') else ' (no pack)'}"
                                                for e in langs[:30]))
        items = [i for i in run.ops.list_project_items(run.rpc).get("items") or [] if i.get("mediaPath")]
        if not items:
            return run.record("SKIP", f"{name}: transcript.status", "no footage item in the project")
        try:
            st = status(run, item_ref(items[0]))
        except Exception as e:  # noqa: BLE001
            return run.error(f"{name}: transcript.status", e)
        run.check(f"{name}: transcript.status", isinstance(st.get("hasTranscript"), bool), f"{st}")

    @case(IMPORT_CASE, write=True, covers=ROUND_TRIP_COVERS,
          doc="--media: broll_audio.mp4 imported into the run's own bin (no transcript: transcript.status says so), "
              "import_transcript of the fixture tests/live/fixtures/tx_fixture_en.json onto it, transcript.status parse "
              "(hasTranscript now, as many words as the fixture, exported and parsed again); the bin removed with it "
              "(dry run first). No item of the user's is touched.")
    def case_import(run):
        name = "transcript import"
        media = getattr(run.args, "media", None)
        path = (Path(media).expanduser() / u.RAZOR_MEDIA) if media else None
        if not path or not path.is_file():
            return run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA} (tests/live/make_media.py)")
        words_in = sum(1 for seg in json.loads(FIXTURE.read_text(encoding="utf-8")).get("segments") or []
                       for w in seg.get("words") or [] if w.get("type", "word") == "word")
        run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
        imported = False
        try:
            run.ops.import_media(run.rpc, path=[str(path.resolve())], bin=run.bin)
            imported = True
            ref = f"{run.bin}/{path.name}"
            before = status(run, ref)
            run.check(f"{name}: no transcript before", before.get("hasTranscript") is False, f"{before}")
            got = run.ops.import_transcript(run.rpc, item=ref, file=str(FIXTURE))
            after = status(run, ref, parse=True)
            run.check(f"{name}: import_transcript", got.get("imported") is True and after.get("hasTranscript") is True
                      and after.get("words") == words_in and got.get("wordsOut") == words_in,
                      f"wordsIn {got.get('wordsIn')}, wordsOut {got.get('wordsOut')}, method {got.get('method')}; "
                      f"status {after.get('words')} words, {after.get('segments')} segments")
            run.check(f"{name}: exported and parsed again", after.get("parsed") is True and after.get("jsonBytes", 0) > 0,
                      f"{after.get('jsonBytes')} bytes, language {after.get('language')}")
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if imported:
                run.remove_bins([run.bin], name=f"{name}: remove the run's bin")

    @case("transcript: Speech-to-Text", write=True, covers=STT_COVERS,
          doc="--media: speech_en.wav (else broll_audio.mp4) imported into the run's own bin; transcribe_clip en-US only "
              "when transcript.languages says its pack is installed (never downloaded); transcript.status reads a "
              "transcript; the bin removed (dry run first), which removes the transcript with the item.")
    def case_stt(run):
        name = "transcript: Speech-to-Text"
        media = getattr(run.args, "media", None)
        if not media:
            return run.record("SKIP", f"{name}: media", "needs --media with speech_en.wav or broll_audio.mp4")
        folder = Path(media).expanduser()
        path = next((folder / n for n in ("speech_en.wav", u.RAZOR_MEDIA) if (folder / n).is_file()), None)
        if not path:
            return run.record("SKIP", f"{name}: media", f"no speech_en.wav or {u.RAZOR_MEDIA} in {folder}")
        # Premiere lists its codes in lower case ("en-us", live b72): compared case-insensitively
        langs = {str(e.get("languageCode") or "").lower(): e.get("packAvailable")
                 for e in run.query("transcript.languages").get("entries") or []}
        if langs.get(STT_LANGUAGE.lower()) is not True:
            return run.record("SKIP", f"{name}: language pack", f"{STT_LANGUAGE}: packAvailable "
                                                                 f"{langs.get(STT_LANGUAGE.lower())!r} (never downloaded here)")
        run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
        imported = False
        try:
            run.ops.import_media(run.rpc, path=[str(path.resolve())], bin=run.bin)
            imported = True
            ref = f"{run.bin}/{path.name}"
            got = run.ops.transcribe_clip(run.rpc, item=ref, language=STT_LANGUAGE, wait=STT_WAIT_S, poll=5)
            st = status(run, ref)
            run.check(name, st.get("hasTranscript") is True and isinstance(st.get("words"), int),
                      f"{path.name}: {st.get('words')} words, language {st.get('language')}; job {got.get('state')}"
                      + ("" if path.name == "speech_en.wav" else " (a tone: no words expected)"))
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            if imported:
                run.remove_bins([run.bin], name=f"{name}: remove the run's bin")

    # ------------------------------------------------------------------ fix-live-5: the TextSegments class's own forms

    def segments_case(run, name, key):
        """--media's B-roll imported into the run's bin, the fixture transcript imported onto it, transcript.status
        parse: the entry's textSegments[key] (callback / export), or None (recorded why). The bin removed after."""
        media = getattr(run.args, "media", None)
        path = (Path(media).expanduser() / u.RAZOR_MEDIA) if media else None
        if not path or not path.is_file():
            run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA} (tests/live/make_media.py)")
            return None, None
        run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
        imported = False
        try:
            run.ops.import_media(run.rpc, path=[str(path.resolve())], bin=run.bin)
            imported = True
            ref = f"{run.bin}/{path.name}"
            run.ops.import_transcript(run.rpc, item=ref, file=str(FIXTURE))
            st = status(run, ref, parse=True)
            if st.get("hasTranscript") is not True:
                run.record("FAIL", f"{name}: the fixture transcript", f"{st}")
                return None, None
            return (st.get("textSegments") or {}).get(key) or {}, st
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
            return None, None
        finally:
            if imported:
                run.remove_bins([run.bin], name=f"{name}: remove the run's bin")

    @case("transcript: TextSegments callback form", write=True, risky=True,  # crashed Premiere 27.1 b72 (10 Dec 2026)
          covers=["TextSegments#importFromJSON"],
          doc="--media: broll_audio.mp4 in the run's own bin with the fixture transcript imported onto it; "
              "transcript.status parse hands the exported JSON to TextSegments.importFromJSON(json, callback) (Adobe's "
              "typed form): the callback ran with a TextSegments object. Nothing is attached; the bin removed.")
    def case_segments_callback(run):
        name = "TextSegments callback"
        got, _ = segments_case(run, name, "callback")
        if got is not None:
            run.check(name, got.get("status") == "ok" and got.get("isObject") is True, f"{got}")

    @case("transcript: TextSegments.exportToJSON", write=True, risky=True,  # crashed Premiere 27.1 b72 (10 Dec 2026)
          covers=["TextSegments#exportToJSON"],
          doc="--media: as the callback case; TextSegments.exportToJSON(textSegments) (in build 72, not in Adobe's "
              "typings: the argument is a guess) on the TextSegments the callback gave: JSON text with as many words as "
              "the transcript. A wrong guess fails here and claims nothing.")
    def case_segments_export(run):
        name = "TextSegments.exportToJSON"
        got, st = segments_case(run, name, "export")
        if got is not None:
            run.check(name, got.get("status") == "ok" and got.get("words") == (st or {}).get("words"),
                      f"{got}; the transcript has {(st or {}).get('words')} words")
