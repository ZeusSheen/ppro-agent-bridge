"""Live evidence cases for the items category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

The write cases touch only an item they import themselves: setup() imports --media's B-roll (broll_audio.mp4,
tests/live/make_media.py) into the run's own bin (run.bin, PAB_SMOKE_<run id>), nothing is placed on the timeline;
each case puts back what it can (labels, interpretation, pixel aspect) and teardown() removes the bin with everything
in it (remove_bins: dry run first, refuses a bin that held items before the run) and compares the timeline and the
project items with what they were before. Without --media they are skipped. The read cases only read.

  item.set_color_label              the imported clip and the run's bin relabelled in one request (dry run first), read
                                    back through item.info, then put back
  item.set_interpretation           alpha usage, field type, ignore / invert alpha, pixel aspect ratio, remove pulldown
                                    and frame rate changed in one op, read back key by key, put back
  item.set_interpretation (VR)      VR conform / layout / horizontal / vertical view, the same way (a case of its own:
                                    Premiere may keep VR values of footage that is not VR)
  item.set_pixel_aspect_override    2:1 (or 1:1), read back as the interpretation's pixel aspect ratio, put back
  item.set_offline                  the imported clip taken offline (dry run first); removed with the bin
  item proxy (attach / detach)      only when the panel can check files (asked first with a dry run of
                                    item.attach_proxy on an item that does not exist: UNSUPPORTED means it cannot, the
                                    case is then one SKIP and claims nothing; today's main.js gives the ops no uxp):
                                    a copy of the B-roll in the report folder attached to the imported clip as its
                                    proxy, detached again, a second detach refused; the copy is deleted at the end
  bin.create_smart                  a smart bin inside the run's bin; a second one of that name refused (dry run)
  item reads: info, path, storage   read only: item.info of the project's first footage item and first bin (every
                                    covered getter must read "ok"), items.matching_path of that item's file name,
                                    project.storage
  item.info (sequence item)         read only: item.info of the active sequence's project item (isSequence, getSequence)
"""

import shutil
import time
from fractions import Fraction
from pathlib import Path

LUT_FREE_KEYS = ("alphaUsage", "fieldType", "ignoreAlpha", "invertAlpha", "pixelAspectRatio", "removePullDown",
                 "frameRate")
VR_KEYS = ("vrConform", "vrLayout", "vrHorzView", "vrVertView")
SETTER = {"alphaUsage": "AlphaUsage", "fieldType": "FieldType", "ignoreAlpha": "IgnoreAlpha", "invertAlpha": "InvertAlpha",
          "pixelAspectRatio": "PixelAspectRatio", "removePullDown": "RemovePullDown", "frameRate": "FrameRate",
          "vrConform": "VrConform", "vrLayout": "VrLayout", "vrHorzView": "VrHorzView", "vrVertView": "VrVertView"}

COLOR_COVERS = ["ClipProjectItem#createSetColorLabelAction", "ClipProjectItem#getColorLabelIndex",
                "FolderItem#createSetColorLabelAction", "FolderItem#getColorLabelIndex", "ProjectItem#getColorLabelIndex"]
INTERP_COVERS = (["ClipProjectItem#getFootageInterpretation", "ClipProjectItem#createSetFootageInterpretationAction"]
                 + [f"FootageInterpretation#{p}{SETTER[k]}" for k in LUT_FREE_KEYS for p in ("set", "get")])
VR_COVERS = (["ClipProjectItem#getFootageInterpretation", "ClipProjectItem#createSetFootageInterpretationAction"]
             + [f"FootageInterpretation#{p}{SETTER[k]}" for k in VR_KEYS for p in ("set", "get")])
PAR_COVERS = ["ClipProjectItem#createSetOverridePixelAspectRatioAction", "FootageInterpretation#getPixelAspectRatio"]
OFFLINE_COVERS = ["ClipProjectItem#createSetOfflineAction", "ClipProjectItem#isOffline"]
PROXY_COVERS = ["ClipProjectItem#attachProxy", "ClipProjectItem#createDetachProxyAction", "ClipProjectItem#hasProxy",
                "ClipProjectItem#getProxyPath", "ClipProjectItem#canProxy"]
SMART_COVERS = ["FolderItem#createSmartBinAction"]
# item.info rows a read case checks, by the method each reads
CLIP_ROWS = {"id": "ProjectItem#getId", "parent": "ProjectItem#getParent", "parentBin": "ProjectItem#getParentBin",
             "projectItem.project": "ProjectItem#getProject", "projectItem.colorLabel": "ProjectItem#getColorLabelIndex",
             "colorLabel": "ClipProjectItem#getColorLabelIndex", "project": "ClipProjectItem#getProject",
             "contentType": "ClipProjectItem#getContentType", "isStill": "ClipProjectItem#isStill",
             "isMulticam": "ClipProjectItem#isMulticamClip", "isMerged": "ClipProjectItem#isMergedClip",
             "videoFrameRect": "ClipProjectItem#getVideoFrameRect",
             "audioChannelCount": "ClipProjectItem#getAudioChannelCount",
             "audioChannelType": "ClipProjectItem#getAudioChannelType", "canProxy": "ClipProjectItem#canProxy",
             "hasProxy": "ClipProjectItem#hasProxy", "proxyPath": "ClipProjectItem#getProxyPath",
             "embeddedLutId": "ClipProjectItem#getEmbeddedLUTID",
             "originatingProjectPath": "ClipProjectItem#getOriginatingProjectPath",
             **{f"interpretation.{k}": f"FootageInterpretation#get{SETTER[k]}" for k in LUT_FREE_KEYS + VR_KEYS},
             "interpretation.inputLutId": "FootageInterpretation#getInputLUTID"}
BIN_ROWS = {"colorLabel": "FolderItem#getColorLabelIndex", "project": "FolderItem#getProject"}
READ_COVERS = (sorted(set(CLIP_ROWS.values()) | set(BIN_ROWS.values()))
               + ["ClipProjectItem#findItemsMatchingMediaPath", "ProjectSettings#getScratchDiskSettings",
                  "ScratchDiskSettings#getScratchDiskPath", "ProjectSettings#getIngestSettings",
                  "IngestSettings#getIsIngestEnabled"])
SEQUENCE_COVERS = ["ClipProjectItem#getSequence"]
LABEL_TRIES = 4      # item.info asked again for a label row that does not read an int yet
LABEL_WAIT_S = 0.5


def register(case, u):
    """case: uxp_live.case (decorator: name, covers=["Class#method"], write=bool, doc=...); u: the uxp_live module
    (u.LiveRun's helpers through the `run` argument each case receives: run.query, run.apply, run.rpc, run.ops,
    run.record / run.check / run.error, run.can_write, run.label; u._top_video_track(run), u._track_name(run, label))."""

    # ------------------------------------------------------------------ helpers

    def setup(run, name):
        """Import --media's B-roll into this run's bin (nothing placed). Its item path, or None (recorded why)."""
        run.items_setup = False
        media = getattr(run.args, "media", None)
        if not media:
            run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA} (tests/live/make_media.py)")
            return None
        path = (Path(media).expanduser() / u.RAZOR_MEDIA).resolve()
        if not path.is_file():
            run.record("FAIL", f"{name}: media", f"{path} not found")
            return None
        run.files, run.items, run.placements = {"broll": path}, {}, []
        run.before_timeline = run.timeline()
        run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
        run.items_setup = True
        if not run.import_media():
            return None
        return run.ref("broll")

    def teardown(run):
        if not getattr(run, "items_setup", False):
            return
        run.items_setup = False
        run.remove_bins([run.bin])
        run.compare_after()

    def info(run, item):
        """item.info as {row name: row}."""
        return {e["name"]: e for e in run.query("item.info", item=item).get("entries") or []}

    def value(rows, name):
        r = rows.get(name) or {}
        return r.get("label", r.get("value")) if r.get("status") == "ok" else None

    def apply(run, name, ops, *, direct=False):
        """apply_ops; the reply, or None (recorded). Checks the panel's own verified."""
        try:
            got = run.apply(ops, name)
        except Exception as e:  # noqa: BLE001 - VERIFY_FAILED and the rest are recorded; the teardown still runs
            run.error(name, e, write=True)
            return None
        rbs = [r.get("readBack") for r in got.get("results") or []]
        run.check(f"{name}: verified by the panel", got.get("verified") is True
                  and (not direct or got.get("notUndoable") == [o["op"] for o in ops]), f"readBack {rbs}")
        return got

    def dry_run(run, name, ops, item, rows_before):
        """A dry run must change nothing: item.info reads the same afterwards. True when it passed."""
        try:
            dry = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
            same = info(run, item) == rows_before
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: dry run", e)
            return False
        return run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and same,
                         f"after {[r.get('after') for r in dry.get('results') or []]}")

    def near(a, b, tol=1e-3):
        return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= tol * max(1, abs(b))

    # ------------------------------------------------------------------ colour labels

    @case("item.set_color_label", write=True, covers=COLOR_COVERS,
          doc="Import a test clip into the run's bin (--media); relabel the clip and the bin in one apply_ops request "
              "(dry run first), read both back through item.info (the item's own class and ProjectItem), put both "
              "back; remove the bin.")
    def case_color_label(run):
        name = "item.set_color_label"
        try:
            ref = setup(run, name)
            if not ref:
                return
            clip, folder = info(run, ref), info(run, run.bin)
            was = {ref: value(clip, "colorLabel"), run.bin: value(folder, "colorLabel")}
            if not isinstance(was[ref], int):
                run.record("FAIL", f"{name}: read the labels", f"item.info colorLabel: {was}")
                return
            if not isinstance(was[run.bin], int):
                # live b72 (10 Dec 2026): a new bin's label cannot be read until one is set ("Failed to get color label
                # property"); the set and the reads after it work. The run's bin is removed at the end anyway.
                run.record("PASS", f"{name}: {run.bin} has no label yet", "its getter throws until one is set")
            new = {k: (v + 5) % 16 if isinstance(v, int) else 10 for k, v in was.items()}
            ops = [{"op": "item.set_color_label", "item": k, "index": v} for k, v in new.items()]
            if not dry_run(run, name, ops, ref, clip):
                return
            if not apply(run, name, ops):
                return
            for item, want in new.items():
                rows = info(run, item)
                run.check(f"{name}: {item} reads {want}", value(rows, "colorLabel") == want
                          and value(rows, "projectItem.colorLabel") == want,
                          f"colorLabel {value(rows, 'colorLabel')}, ProjectItem {value(rows, 'projectItem.colorLabel')}")
            back = {k: v for k, v in was.items() if isinstance(v, int)}
            if apply(run, f"{name} back", [{"op": "item.set_color_label", "item": k, "index": v} for k, v in back.items()]):
                run.check(f"{name}: put back", all(value(info(run, k), "colorLabel") == v for k, v in back.items()), f"{back}")
        finally:
            teardown(run)

    # ------------------------------------------------------------------ interpretation

    def other(key, rows):
        """A value for `key` that differs from what the item reads now (None when it cannot be read)."""
        now = value(rows, f"interpretation.{key}")
        if now is None:
            return None
        if key == "alphaUsage":
            return "ignore" if now != "ignore" else "none"
        if key == "fieldType":
            return "upperFirst" if now != "upperFirst" else "progressive"
        if isinstance(now, bool):
            return not now
        if key == "pixelAspectRatio":
            return 2 if not near(now, 2) else 1
        if key == "frameRate":
            return 25 if not near(now, 25) else 30
        if key == "vrConform":  # a number on 27.1 b72 (reads 0; a boolean was "Illegal Parameter type")
            return 0 if now else 1
        if key == "vrLayout":
            return 1 if now != 1 else 2
        if key in ("vrHorzView", "vrVertView"):
            return 180 if not near(now, 180) else 90
        return None

    def interpretation_case(run, name, keys):
        try:
            ref = setup(run, name)
            if not ref:
                return
            rows = info(run, ref)
            was = {k: value(rows, f"interpretation.{k}") for k in keys}
            want = {k: other(k, rows) for k in keys}
            # alpha usage "ignore" forces ignore-alpha on (live b72: asking for both "ignore" and ignoreAlpha false
            # read back ignoreAlpha true): keep the request consistent
            if want.get("alphaUsage") == "ignore" and "ignoreAlpha" in want:
                want["ignoreAlpha"] = True
            unread = [k for k in keys if was[k] is None or want[k] is None
                      or (k in ("alphaUsage", "fieldType") and not isinstance(was[k], str))]  # no constant name: no way back
            if unread:
                run.record("FAIL", f"{name}: read the interpretation", f"unreadable: {unread} ({was})")
                return
            op = dict({"op": "item.set_interpretation", "item": ref}, **want)
            if not dry_run(run, name, [op], ref, rows):
                return
            got = apply(run, name, [op])
            if not got:
                return
            now = info(run, ref)
            for k in keys:
                g = value(now, f"interpretation.{k}")
                run.check(f"{name}: {k} reads back", g == want[k] or near(g, want[k]), f"{was[k]} -> {g} (asked {want[k]})")
            back = dict({"op": "item.set_interpretation", "item": ref}, **was)
            if apply(run, f"{name} back", [back]):
                now = info(run, ref)
                off = {k: value(now, f"interpretation.{k}") for k in keys
                       if not (value(now, f"interpretation.{k}") == was[k] or near(value(now, f"interpretation.{k}"), was[k]))}
                run.check(f"{name}: put back", not off, f"still off: {off}" if off else f"{was}")
        finally:
            teardown(run)

    @case("item.set_interpretation", write=True, covers=INTERP_COVERS,
          doc="Import a test clip (--media); change alpha usage, field type, ignore / invert alpha, pixel aspect ratio, "
              "remove pulldown and frame rate in one item.set_interpretation (dry run first), read each back through "
              "item.info, put them back; remove the bin. The input LUT key is left to set_input_lut's own case.")
    def case_interpretation(run):
        interpretation_case(run, "item.set_interpretation", LUT_FREE_KEYS)

    @case("item.set_interpretation (VR)", write=True, covers=VR_COVERS,
          doc="The same with VR conform / layout / horizontal / vertical view (a case of its own: Premiere may keep "
              "these on footage that is not VR).")
    def case_interpretation_vr(run):
        interpretation_case(run, "item.set_interpretation (VR)", VR_KEYS)

    @case("item.set_pixel_aspect_override", write=True, covers=PAR_COVERS,
          doc="Import a test clip (--media); override its pixel aspect ratio to 2:1 (1:1 if it is 2), read it back as "
              "the interpretation's pixel aspect ratio, put the old ratio back; remove the bin.")
    def case_pixel_aspect(run):
        name = "item.set_pixel_aspect_override"
        try:
            ref = setup(run, name)
            if not ref:
                return
            rows = info(run, ref)
            was = value(rows, "interpretation.pixelAspectRatio")
            if not isinstance(was, (int, float)) or was <= 0:
                run.record("FAIL", f"{name}: read the pixel aspect ratio", f"{rows.get('interpretation.pixelAspectRatio')}")
                return
            num, den = (1, 1) if near(was, 2) else (2, 1)
            op = {"op": "item.set_pixel_aspect_override", "item": ref, "numerator": num, "denominator": den}
            if not dry_run(run, name, [op], ref, rows) or not apply(run, name, [op]):
                return
            got = value(info(run, ref), "interpretation.pixelAspectRatio")
            run.check(f"{name}: reads {num}:{den}", near(got, num / den), f"{was} -> {got}")
            f = Fraction(was).limit_denominator(10000)
            if apply(run, f"{name} back", [dict(op, numerator=f.numerator, denominator=f.denominator)]):
                got = value(info(run, ref), "interpretation.pixelAspectRatio")
                run.check(f"{name}: put back", near(got, was), f"{f.numerator}:{f.denominator} reads {got}")
        finally:
            teardown(run)

    @case("item.set_offline", write=True, covers=OFFLINE_COVERS,
          doc="Import a test clip (--media, nothing placed); take it offline through item.set_offline (dry run first: "
              "still online), read isOffline back; a second request is refused (already offline); remove the bin "
              "with the item.")
    def case_offline(run):
        name = "item.set_offline"
        try:
            ref = setup(run, name)
            if not ref:
                return
            rows = info(run, ref)
            if value(rows, "offline") is not False:
                run.record("FAIL", f"{name}: before", f"offline reads {rows.get('offline')}")
                return
            op = {"op": "item.set_offline", "item": ref}
            if not dry_run(run, name, [op], ref, rows) or not apply(run, name, [op]):
                return
            run.check(f"{name}: reads offline", value(info(run, ref), "offline") is True, "")
            run.expect_error(f"{name}: a second time is refused",
                             lambda: run.ops.apply_ops(run.rpc, ops=[op], dry_run=True), "PRECONDITION_FAILED")
        finally:
            teardown(run)

    # ------------------------------------------------------------------ proxies

    @case("item proxy (attach / detach)", write=True, covers=PROXY_COVERS,
          doc="Only when the panel can check files (asked first: a dry run of item.attach_proxy on an item that does "
              "not exist, UNSUPPORTED = it cannot, then one SKIP): import a test clip (--media), attach a copy of the "
              "B-roll in the report folder as its proxy (direct, notUndoable; dry run first), read hasProxy / proxy "
              "path, detach it (item.detach_proxy), read it back, a second detach refused; remove the bin, delete "
              "the copy.")
    def case_proxy(run):
        name = "item proxy"
        copy_path = None
        try:
            if not getattr(run.args, "media", None):
                run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA} (tests/live/make_media.py)")
                return
            src = (Path(run.args.media).expanduser() / u.RAZOR_MEDIA).resolve()
            copy_path = run.out / f"proxy_{run.run_id}{src.suffix}"
            try:
                shutil.copy2(src, copy_path)
            except OSError as e:
                run.record("FAIL", f"{name}: make the proxy file", f"could not copy {src}: {e}")
                copy_path = None
                return
            # Ask first, before anything is imported (setup's own steps pass, and a case with a PASS claims its
            # covers): the panel refuses an attach it cannot check before it looks the item up, so a dry run on an item
            # that does not exist answers UNSUPPORTED (no file access) or NOT_FOUND (it can attach).
            probe = {"op": "item.attach_proxy", "item": f"{run.label} no such item", "proxyPath": str(copy_path)}
            try:
                run.ops.apply_ops(run.rpc, ops=[probe], dry_run=True)
                run.record("FAIL", f"{name}: attach probe", "a dry run on an item that does not exist was not refused")
                return
            except run.BridgeError as e:
                if e.code == "UNSUPPORTED":
                    run.record("SKIP", f"{name}: attach", f"the panel cannot attach on this setup: {e}")
                    return
                if e.code != "NOT_FOUND":
                    run.error(f"{name}: attach probe", e)
                    return
            ref = setup(run, name)
            if not ref:
                return
            attach = dict(probe, item=ref)
            rows = info(run, ref)
            try:
                run.ops.apply_ops(run.rpc, ops=[attach], dry_run=True)
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: attach dry run", e)
                return
            run.check(f"{name}: attach dry run changes nothing", info(run, ref) == rows and value(rows, "hasProxy") is False,
                      f"hasProxy {value(rows, 'hasProxy')}, canProxy {value(rows, 'canProxy')}")
            if not apply(run, f"{name}: attach", [attach], direct=True):
                return
            now = info(run, ref)
            run.check(f"{name}: attached", value(now, "hasProxy") is True
                      and Path(str(value(now, "proxyPath"))).resolve() == copy_path.resolve(),
                      f"hasProxy {value(now, 'hasProxy')}, proxyPath {value(now, 'proxyPath')}")
            detach = {"op": "item.detach_proxy", "item": ref}
            if not apply(run, f"{name}: detach", [detach]):
                return
            run.check(f"{name}: detached", value(info(run, ref), "hasProxy") is False, "")
            run.expect_error(f"{name}: a second detach is refused",
                             lambda: run.ops.apply_ops(run.rpc, ops=[detach], dry_run=True), "PRECONDITION_FAILED")
        finally:
            teardown(run)
            if copy_path is not None:
                try:
                    copy_path.unlink()
                except OSError as e:
                    run.record("SKIP", f"{name}: delete the proxy copy", f"{copy_path} stays: {e}")

    # ------------------------------------------------------------------ smart bins

    @case("bin.create_smart", write=True, covers=SMART_COVERS,
          doc="Import a test clip into the run's bin (--media); create a smart bin inside that bin (dry run first: no "
              "such item), read it back, a second one of that name refused (dry run); remove the bin with both.")
    def case_smart_bin(run):
        name = "bin.create_smart"
        try:
            ref = setup(run, name)
            if not ref:
                return
            op = {"op": "bin.create_smart", "name": f"{run.label} smart", "query": Path(u.RAZOR_MEDIA).stem,
                  "parent": run.bin}
            before = info(run, run.bin)
            if not dry_run(run, name, [op], run.bin, before):
                return
            got = apply(run, name, [op])
            if not got:
                return
            rb = (got.get("results") or [{}])[0].get("readBack") or {}
            run.check(f"{name}: one item of that name in {run.bin}", rb.get("found") is True, f"readBack {rb}")
            run.expect_error(f"{name}: the same name again is refused",
                             lambda: run.ops.apply_ops(run.rpc, ops=[op], dry_run=True), "PRECONDITION_FAILED")
        finally:
            teardown(run)

    # ------------------------------------------------------------------ reads

    @case("item reads: info, path, storage", covers=READ_COVERS,
          doc="Read only: item.info of the project's first footage item (every covered getter must read status ok) "
              "and of the first bin; items.matching_path of that item's file name must list it; project.storage "
              "(every row ok).")
    def case_reads(run):
        name = "item reads"
        listed = run.ops.list_project_items(run.rpc).get("items") or []

        def path_of(i):
            return f"{i['bin']}/{i['name']}" if i.get("bin") else i["name"]

        paths = [path_of(i) for i in listed]
        items = [i for i in listed if i.get("mediaPath") and paths.count(path_of(i)) == 1]  # item.info needs a unique path
        if not items:
            run.record("SKIP", f"{name}: item.info", "the project has no footage item with a path of its own")
            return
        first = items[0]
        ref = path_of(first)
        try:
            rows = info(run, ref)
        except Exception as e:  # noqa: BLE001 - e.g. AMBIGUOUS: two items share that path
            run.error(f"{name}: item.info {ref}", e)
            return
        bad = {k: rows.get(k, {}).get("status", "missing") for k in CLIP_ROWS if (rows.get(k) or {}).get("status") != "ok"}
        run.check(f"{name}: item.info of a clip", not bad, f"{ref}: {len(rows)} rows" + (f"; not ok: {bad}" if bad else ""))
        entries = run.query("bins").get("entries") or []
        every = [e.get("path") for e in entries]
        bins = [e for e in entries if e.get("kind") == "bin" and every.count(e.get("path")) == 1]
        if bins:
            try:
                brows = info(run, bins[0]["path"])
                bad = {k: brows.get(k, {}).get("status", "missing") for k in BIN_ROWS
                       if (brows.get(k) or {}).get("status") != "ok"}
                run.check(f"{name}: item.info of a bin", not bad, f"{bins[0]['path']}" + (f"; not ok: {bad}" if bad else ""))
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: item.info of a bin", e)
        else:
            run.record("FAIL", f"{name}: item.info of a bin", "the project has no bin with a path of its own: FolderItem "
                                                               "getters unproven")
        file_name = Path(str(first["mediaPath"]).replace("\\", "/")).name
        try:
            got = run.query("items.matching_path", path=file_name)
            run.check(f"{name}: items.matching_path", any(e.get("path") == ref for e in got.get("entries") or []),
                      f"{file_name}: {[e.get('path') for e in got.get('entries') or []]}")
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: items.matching_path", e)
        try:
            storage = run.query("project.storage").get("entries") or []
            bad = {e["name"]: e.get("status") for e in storage if e.get("status") != "ok"}
            run.check(f"{name}: project.storage", bool(storage) and not bad,
                      "; ".join(f"{e['name']}={e.get('label', e.get('value'))}" for e in storage)
                      + (f"; not ok: {bad}" if bad else ""))
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: project.storage", e)

    @case("item.info (sequence item)", covers=SEQUENCE_COVERS,
          doc="Read only: item.info of the active sequence's project item (by name): isSequence true and the sequence "
              "row names that sequence. Skipped when its name is not unique in the project.")
    def case_sequence_item(run):
        name = "item.info (sequence item)"
        seq = run.seq.get("name")
        try:
            rows = info(run, seq)
        except run.BridgeError as e:
            run.record("SKIP", name, f"{seq!r}: {e.code}")
            return
        s = (rows.get("sequence") or {}).get("value") or {}
        run.check(name, value(rows, "isSequence") is True and s.get("name") == seq,
                  f"isSequence {value(rows, 'isSequence')}, sequence {s}")

    # ------------------------------------------------------------------ fix-live-5: label via ProjectItem, rename,
    # move, in / out, refresh, scale to frame size, the input LUT through the interpretation

    def apply_checked(run, name, ops, method=None, direct=False):
        """apply (verified checked); with method: every result's readBack.method is it. The reply or None."""
        got = apply(run, name, ops, direct=direct)
        if got and method:
            methods = [(r.get("readBack") or {}).get("method") for r in got.get("results") or []]
            run.check(f"{name}: built with {method}", all(m == method for m in methods), f"{methods}")
        return got

    def paths(run):
        return sorted(e.get("path") for e in run.query("bins").get("entries") or [])

    LABEL_ROWS = ("colorLabel", "projectItem.colorLabel")

    def label_rows(run, item, want=None, tries=LABEL_TRIES):
        """item.info of `item` until both label rows (the item's own class and ProjectItem) read an int (and `want`
        when given), asked again LABEL_WAIT_S apart: full2 (10 Dec, b72) read the run's bin as None when item.info on it
        was the first call after the import, while the same bin read fine in item.set_color_label, which read the clip
        first (the cause is not confirmed: an object not yet readable right after the import's transaction is a
        guess). (rows, {row: value}, reads, a detail naming each row's status and error)."""
        rows, got = {}, {}
        for attempt in range(1, tries + 1):
            rows = info(run, item)
            got = {k: value(rows, k) for k in LABEL_ROWS}
            if all(isinstance(v, int) for v in got.values()) and (want is None or all(v == want for v in got.values())):
                break
            if attempt < tries:
                time.sleep(LABEL_WAIT_S)
        detail = "; ".join(f"{k} {(rows.get(k) or {}).get('api')}: {(rows.get(k) or {}).get('status')} "
                           f"{got.get(k)!r}" + (f" ({(rows.get(k) or {}).get('error')})" if (rows.get(k) or {}).get('error') else "")
                           for k in LABEL_ROWS)
        return rows, got, attempt, f"{detail}; {attempt} read(s)"

    @case("item.set_color_label via ProjectItem", write=True, covers=["ProjectItem#createSetColorLabelAction"],
          doc="Import a test clip into the run's bin (--media); relabel the run's bin through item.set_color_label via "
              "projectItem (the raw ProjectItem's createSetColorLabelAction: readBack.method says so; dry run first), "
              "read back through item.info (FolderItem and ProjectItem getters), put back; remove the bin.")
    def case_label_project_item(run):
        name = "label via ProjectItem"
        try:
            if not setup(run, name):
                return
            rows, got, _, detail = label_rows(run, run.bin)
            was = got["colorLabel"]
            if was is None and got["projectItem.colorLabel"] is None and "Failed to get color label" in str(detail):
                # a new bin's label cannot be read until one is set (live b72, 10 Dec 2026): set one first
                run.record("PASS", f"{name}: {run.bin} has no label yet", "its getter throws until one is set")
                if not apply(run, f"{name}: first label", [{"op": "item.set_color_label", "item": run.bin, "index": 7}]):
                    return
                rows, got, _, detail = label_rows(run, run.bin)
                was = got["colorLabel"]
            if not (isinstance(was, int) and got["projectItem.colorLabel"] == was):
                return run.record("FAIL", f"{name}: read the label", f"item.info of {run.bin}: {detail}")
            rows = info(run, run.bin)  # the dry run compares against a read that just succeeded
            want = (was + 3) % 16
            ops = [{"op": "item.set_color_label", "item": run.bin, "index": want, "via": "projectItem"}]
            try:
                dry = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and info(run, run.bin) == rows,
                          f"after {[r.get('after') for r in dry.get('results') or []]}")
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: dry run", e)
            if not apply_checked(run, name, ops, "ProjectItem#createSetColorLabelAction"):
                return
            _, now, _, detail = label_rows(run, run.bin, want)
            run.check(f"{name}: {run.bin} reads {want}", all(v == want for v in now.values()), detail)
            apply(run, f"{name} back", [{"op": "item.set_color_label", "item": run.bin, "index": was}])
        finally:
            teardown(run)

    @case("items: rename, move (own bin)", write=True,
          covers=["ClipProjectItem#createSetNameAction", "FolderItem#createSetNameAction", "FolderItem#createMoveItemAction"],
          doc="Import a test clip into the run's bin (--media) and make a bin inside it (bin.create); a dry run of "
              "item.rename on both (nothing changes), then both renamed in one request (ClipProjectItem / FolderItem "
              "createSetNameAction, readBack.method), read back with query bins; the clip moved into the renamed bin "
              "(item.move: FolderItem#createMoveItemAction), read back; the run's bin removed with everything in it.")
    def case_rename_move(run):
        name = "items: rename, move"
        try:
            ref = setup(run, name)
            if not ref:
                return
            inner = f"{run.bin}/inner"
            if not apply(run, f"{name}: make {inner}", [{"op": "bin.create", "name": "inner", "parent": run.bin}]):
                return
            clip_to, bin_to = f"{run.bin}/renamed.mp4", f"{run.bin}/inner renamed"
            ops = [{"op": "item.rename", "item": ref, "name": "renamed.mp4"},
                   {"op": "item.rename", "item": inner, "name": "inner renamed"}]
            before = paths(run)
            try:
                dry = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and paths(run) == before,
                          f"after {[r.get('after') for r in dry.get('results') or []]}")
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: dry run", e)
            got = apply(run, f"{name}: rename", ops)
            if not got:
                return
            methods = [(r.get("readBack") or {}).get("method") for r in got.get("results") or []]
            run.check(f"{name}: renamed with ClipProjectItem / FolderItem createSetNameAction",
                      methods == ["ClipProjectItem#createSetNameAction", "FolderItem#createSetNameAction"], f"{methods}")
            now = paths(run)
            run.check(f"{name}: query bins lists the new names", clip_to in now and bin_to in now and ref not in now
                      and inner not in now, f"{[p for p in now if p.startswith(run.bin)]}")
            if not apply(run, f"{name}: move", [{"op": "item.move", "item": clip_to, "bin": bin_to}]):
                return
            now = paths(run)
            run.check(f"{name}: the clip is in {bin_to}", f"{bin_to}/renamed.mp4" in now and clip_to not in now,
                      f"{[p for p in now if p.startswith(run.bin)]}")
        finally:
            teardown(run)

    @case("items: in/out, refresh (own)", write=True,
          covers=["ClipProjectItem#createSetInPointAction", "ClipProjectItem#createSetOutPointAction",
                  "ClipProjectItem#refreshMedia", "ClipProjectItem#getComponentChain"],
          doc="Import a test clip into the run's bin (--media); item.set_in_out 1-3 s (dry run first: the item's "
              "in / out read the same), read back (getInPoint / getOutPoint, one frame); then the in point alone to "
              "0.5 s (the out point kept); item.refresh_media (a direct call: returned true, the media path the same); "
              "item.info's componentChain.video (getComponentChain(VIDEO): a count); remove the bin.")
    def case_in_out_refresh(run):
        name = "items: in/out, refresh"
        try:
            ref = setup(run, name)
            if not ref:
                return
            op = {"op": "item.set_in_out", "item": ref, "inSeconds": 1.0, "outSeconds": 3.0}
            try:
                dry = run.ops.apply_ops(run.rpc, ops=[op], dry_run=True)
                before = (dry.get("results") or [{}])[0].get("before") or {}
                again = (run.ops.apply_ops(run.rpc, ops=[op], dry_run=True).get("results") or [{}])[0].get("before")
                run.check(f"{name}: dry run changes nothing", dry.get("dryRun") is True and again == before, f"{before}")
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: dry run", e)
            got = apply(run, f"{name}: 1-3 s", [op])
            if got:
                rb = got["results"][0].get("readBack") or {}
                run.check(f"{name}: reads 1-3 s", near(rb.get("inPoint"), 1.0, 0.02) and near(rb.get("outPoint"), 3.0, 0.02),
                          f"{rb}")
            got = apply(run, f"{name}: in point alone", [{"op": "item.set_in_out", "item": ref, "inSeconds": 0.5}])
            if got:
                rb = got["results"][0].get("readBack") or {}
                run.check(f"{name}: reads 0.5-3 s (the out point kept)", near(rb.get("inPoint"), 0.5, 0.04)
                          and near(rb.get("outPoint"), 3.0, 0.02), f"{rb}")
            got = apply(run, f"{name}: refresh", [{"op": "item.refresh_media", "item": ref}], direct=True)
            if got:
                rb = got["results"][0].get("readBack") or {}
                run.check(f"{name}: refreshMedia returned true", rb.get("returned") is True and rb.get("offline") is False,
                          f"{rb}")
            rows = info(run, ref)
            chain = rows.get("componentChain.video") or {}
            run.check(f"{name}: item.info componentChain.video", chain.get("status") == "ok"
                      and isinstance((chain.get("value") or {}).get("count"), int), f"{chain}")
        finally:
            teardown(run)

    def motion_scale(run, at):
        comp = run.component(run.inspect_clip(at), "AE.ADBE Motion")
        p = run.param(comp, 1)
        v = (p or {}).get("value")
        return v.get("value") if isinstance(v, dict) else v

    @case("items: scale to frame (own)", write=True, covers=["ClipProjectItem#createSetScaleToFrameSizeAction"],
          doc="--media: broll_wide.mp4 when there (a size other than the sequence's: make_media.py --size 1920x1080), "
              "else broll_audio.mp4, imported into the run's bin and placed whole after the sequence end; its Motion "
              "scale read; item.set_scale_to_frame (dry run first), placed again after the first; that instance's "
              "Motion scale must be the fitted one (min of the frame ratios x 100, within 1) and differ from the first. "
              "Not judged (SKIP) when the media's frame is the sequence's. Placed clips and the bin removed.")
    def case_scale_to_frame(run):
        name = "items: scale to frame"
        run.razor_region = False
        try:
            media = getattr(run.args, "media", None)
            if not media:
                return run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA}")
            folder = Path(media).expanduser()
            path = next((folder / n for n in ("broll_wide.mp4", u.RAZOR_MEDIA) if (folder / n).is_file()), None)
            if not path:
                return run.record("FAIL", f"{name}: media", f"no broll_wide.mp4 or {u.RAZOR_MEDIA} in {folder}")
            run.files, run.items, run.placements = {"broll": path.resolve()}, {}, []
            run.before_timeline = run.timeline()
            run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
            if not run.plan_region():
                return
            run.razor_region = True
            if not run.import_media():
                return
            ref = run.ref("broll")
            frame = (info(run, ref).get("videoFrameRect") or {}).get("value") or {}
            seq = run.query("sequence.settings").get("frameSize") or {}
            if not frame.get("width") or not seq.get("width"):
                return run.record("FAIL", f"{name}: sizes", f"media {frame}, sequence {seq}")
            if (frame["width"], frame["height"]) == (seq["width"], seq["height"]):
                return run.record("SKIP", f"{name}: not judged", f"{path.name} is {frame['width']}x{frame['height']}, the "
                                                                 "sequence's size: put a broll_wide.mp4 of another size "
                                                                 "in --media (make_media.py --size 1920x1080)")
            first = run.insert(f"{name}: place before", "broll", run.region_start)
            if not first:
                return
            s1 = motion_scale(run, (first["start"] + first["end"]) / 2)
            op = [{"op": "item.set_scale_to_frame", "item": ref}]
            try:
                dry = run.ops.apply_ops(run.rpc, ops=op, dry_run=True)
                run.check(f"{name}: dry run", dry.get("dryRun") is True, f"{dry['results'][0].get('after')}")
            except Exception as e:  # noqa: BLE001
                return run.error(f"{name}: dry run", e)
            if not apply(run, name, op):
                return
            second = run.insert(f"{name}: place after", "broll", run.snap(first["end"] + 1.0))
            if not second:
                return
            s2 = motion_scale(run, (second["start"] + second["end"]) / 2)
            fit = min(seq["width"] / frame["width"], seq["height"] / frame["height"]) * 100
            run.check(f"{name}: the instance placed after is fitted to the frame",
                      isinstance(s1, (int, float)) and isinstance(s2, (int, float)) and abs(s2 - fit) <= 1.0
                      and abs(s2 - s1) > 1.0,
                      f"media {frame['width']}x{frame['height']}, sequence {seq['width']}x{seq['height']}: Motion scale "
                      f"{s1} before, {s2} after (fitted {fit:.2f})")
        finally:
            u._razor_teardown(run)

    def same_lut(a, b):
        return str(a or "").strip("{}").lower() == str(b or "").strip("{}").lower()

    @case("item.set_interpretation (input LUT)", write=True,
          covers=["FootageInterpretation#setInputLUTID", "FootageInterpretation#getInputLUTID"],
          doc="Import a test clip into the run's bin (--media); item.set_interpretation inputLutId to a LUT the bridge "
              "finds (uxp_live._live_lut: PAB_LIVE_LUT, an item's input LUT, the saved project file, a footage item's "
              "embedded LUT; skipped without one; dry run first), read back by the panel and through item.info "
              "(interpretation.inputLutId and the item's own inputLutId); then cleared with inputLutId \"\" (PASS, or "
              "KNOWN_ISSUE when Premiere keeps it: the item goes with the bin anyway); the bin removed.")
    def case_interp_lut(run):
        name = "item.set_interpretation (input LUT)"
        lut, where = u._live_lut(run)
        if not lut:
            return run.record("SKIP", name, u.LUT_SKIP)
        try:
            ref = setup(run, name)
            if not ref:
                return
            rows = info(run, ref)
            if same_lut(value(rows, "interpretation.inputLutId"), lut):
                return run.record("SKIP", f"{name}: not judged", f"the imported clip already has {lut}")
            ops = [{"op": "item.set_interpretation", "item": ref, "inputLutId": lut}]
            if not dry_run(run, name, ops, ref, rows):
                return
            if not apply(run, name, ops):
                return
            now = info(run, ref)
            fi, own = value(now, "interpretation.inputLutId"), value(now, "inputLutId")
            run.check(f"{name}: item.info reads it", same_lut(fi, lut) and same_lut(own, lut),
                      f"{where}: {lut} -> interpretation {fi}, ClipProjectItem {own}")
            try:
                got = run.apply([{"op": "item.set_interpretation", "item": ref, "inputLutId": ""}], f"{name} clear")
                cleared = got.get("verified") is True
                detail = f"readBack {[r.get('readBack') for r in got.get('results') or []]}"
            except Exception as e:  # noqa: BLE001 - the item goes with the bin anyway
                cleared, detail = False, f"{getattr(e, 'code', None) or type(e).__name__}: {e}"
            after = info(run, ref)
            left = (value(after, "interpretation.inputLutId"), value(after, "inputLutId"))
            run.record("PASS" if cleared and not any(left) else "KNOWN_ISSUE", f"{name}: cleared with \"\"",
                       f"{detail}; item.info now interpretation {left[0]}, ClipProjectItem {left[1]}")
        finally:
            teardown(run)
