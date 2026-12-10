"""Live evidence cases for the project category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

Never touched: the project that was active when the run started is never closed, saved or saved-as; every project
file a case makes lives in the run's report folder (run.out). The settings cases change PAB_TEST's own settings and
put back exactly what they read first.

  project: new items                adjustment layer, transparent video, colour matte, one request each (dry run first);
                                    each lands in the root bin under Premiere's own name (readBack.created): removed
                                    again with remove_project_items when no other item has that name (dry run
                                    first, it must list only that item), otherwise left behind and reported
  project: import sequences         a copy of the run's .prproj backup in the report folder (never the live file); the
                                    active sequence's guid imported from it (dry run first); only sequences whose guid
                                    is new are deleted afterwards (sequence.delete), new bins removed with remove_bins
                                    (dry run first); anything else new is left behind and reported
  project: import AE comps          only with an .aep in --media (skipped otherwise): every comp into a bin of the run's
                                    own (bin.create), removed with it
  project: pause growing            pause true, then false (the default; no getter reads the state)
  project: ingest setting           toggled, read back, put back as it was
  project: scratch disks            one folder type (cclLibraries or capsuleMedia, whichever reads a FOLDER_* constant)
                                    switched to the other constant, read back, put back exactly
  project: create, save as, close   create <out>/pab_live_new_<run>.prproj (it must not become active), save it as a
                                    second file in the same folder, close it, and check the active project is still the
                                    one the run started on, by guid, path and name, and its sequences are unchanged
  project reads                     open list (the active project listed, isActive), colour settings, views (one is the
                                    active project), settings (isProject true, every project row ok)
"""

import shutil
from collections import Counter
from pathlib import Path

NEW_ITEM_COVERS = ["ProjectActions#createAdjustmentLayerProjectItemAction",
                   "ProjectActions#createTransparentVideoProjectItemAction",
                   "ProjectActions#createColorMatteProjectItemAction"]
IMPORT_COVERS = ["Project#importSequences"]
AE_COVERS = ["Project#importAEComps", "Project#importAllAEComps"]
GROWING_COVERS = ["Project#pauseGrowing"]
INGEST_COVERS = ["ProjectSettings#createSetIngestSettingsAction", "IngestSettings#setIngestEnabled"]
SCRATCH_COVERS = ["ProjectSettings#createSetScratchDiskSettingsAction", "ScratchDiskSettings#setScratchDiskPath"]
FILE_COVERS = ["Project#createProject", "Project#saveAs", "Project#close", "CloseProjectOptions#setPromptIfDirty",
               "CloseProjectOptions#setSaveWorkspace", "CloseProjectOptions#setShowCancelButton",
               "CloseProjectOptions#setIsAppBeingPreparedToQuit"]
READ_COVERS = ["Project#getOpenProjects", "Project#getColorSettings", "ProjectUtils#getProjectViewIds",
               "ProjectUtils#getProjectFromViewId", "ProjectUtils#getSelectionFromViewId", "Project#isProject",
               "Project#getProject", "PRProduction#getActiveProduction", "ProjectSettings#getIngestSettings",
               "ProjectSettings#getScratchDiskSettings"]
NEW_ITEM_OPS = (("item.new_adjustment_layer", {}), ("item.new_transparent_video", {}),
                ("item.new_color_matte", {"color": [0.2, 0.4, 0.6]}))


def register(case, u):
    """case: uxp_live.case (decorator: name, covers=["Class#method"], write=bool, doc=...); u: the uxp_live module
    (u.LiveRun's helpers through the `run` argument each case receives: run.query, run.apply, run.rpc, run.ops,
    run.record / run.check / run.error, run.can_write, run.label; u._top_video_track(run), u._track_name(run, label))."""

    # ------------------------------------------------------------------ helpers

    def apply(run, name, ops, *, direct=False):
        """apply_ops; the reply, or None (recorded). Checks the panel's own verified."""
        try:
            got = run.apply(ops, name)
        except Exception as e:  # noqa: BLE001 - VERIFY_FAILED and the rest are recorded
            run.error(name, e, write=True)
            return None
        rbs = [r.get("readBack") for r in got.get("results") or []]
        run.check(f"{name}: verified by the panel", got.get("verified") is True
                  and (not direct or got.get("notUndoable") == [o["op"] for o in ops]), f"readBack {rbs}")
        return got

    def dry(run, name, ops, look):
        """A dry run must change nothing: look() reads the same afterwards."""
        try:
            before = look()
            reply = run.ops.apply_ops(run.rpc, ops=ops, dry_run=True)
            now = look()
            same = now == before
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: dry run", e)
            return False
        return run.check(f"{name}: dry run changes nothing", reply.get("dryRun") is True and same,
                         f"planned {[r.get('after') for r in reply.get('results') or []]}; read before {before}, "
                         f"after {now}")

    def items(run):
        return run.ops.list_project_items(run.rpc).get("items") or []

    def item_keys(run):
        return sorted((i.get("bin") or "", i.get("name"), i.get("mediaPath") or "") for i in items(run))

    def sequences(run):
        return run.ops.list_sequences(run.rpc).get("sequences") or []

    def rows(run, what):
        return {e["name"]: e for e in run.query(what).get("entries") or []}

    def active_project(run):
        lst = run.query("project.open_list").get("entries") or []
        return next((e for e in lst if e.get("isActive")), None), lst

    def remove_root_item(run, name, label):
        """Remove the root-bin item `name` when it is the only item of that name in any bin (dry run first)."""
        same = [i for i in items(run) if i.get("name") == name]
        if len(same) != 1 or same[0].get("bin"):
            run.left.setdefault("projectItems", []).append(f"{name} (root bin; {len(same)} items share the name)")
            return run.record("SKIP", f"{label}: remove", f"{len(same)} items are named {name!r}: left in the project")
        try:
            dry_run = run.ops.remove_project_items(run.rpc, item=name, dry_run=True)
            listed = [i.get("ref") for i in dry_run.get("items") or []]
            if listed != [name] or dry_run.get("wouldRefuse"):
                run.left.setdefault("projectItems", []).append(name)
                return run.record("FAIL", f"{label}: remove", f"the dry run lists {listed} ({dry_run.get('wouldRefuse')})")
            run.ops.remove_project_items(run.rpc, item=name, label=f"{run.label}: remove {label}")
        except Exception as e:  # noqa: BLE001
            run.left.setdefault("projectItems", []).append(name)
            return run.error(f"{label}: remove", e, write=True)
        return run.check(f"{label}: removed", not any(not i.get("bin") and i.get("name") == name for i in items(run)), name)

    # ------------------------------------------------------------------ new items

    @case("project: new items (adjustment layer, transparent video, colour matte)", write=True, covers=NEW_ITEM_COVERS,
          doc="Each new-item op in a request of its own (dry run first: the project items read the same), read back "
              "as one new clip item in the root bin; removed again with remove_project_items when its name is unique "
              "in the project (dry run first), otherwise left behind and reported. The project items are compared "
              "with what they were before.")
    def case_new_items(run):
        before = item_keys(run)
        for op_name, extra in NEW_ITEM_OPS:
            name = op_name
            op = dict({"op": op_name}, **extra)
            if not dry(run, name, [op], lambda: item_keys(run)):
                continue
            got = apply(run, name, [op])
            created = (((got or {}).get("results") or [{}])[0].get("readBack") or {}).get("created")
            if not created:
                continue
            run.check(f"{name}: in the root bin", created.get("bin") == "", f"{created}")
            remove_root_item(run, created.get("name"), name)
        run.check("new items: project items as before", item_keys(run) == before, "")

    # ------------------------------------------------------------------ imports

    @case("project: import sequences from a copy", write=True, covers=IMPORT_COVERS,
          doc="Copy the run's .prproj backup into the report folder (never the live file) and import the active "
              "sequence's guid from that copy (dry run first). Read back: one sequence with a new guid. Afterwards only "
              "sequences whose guid is new are deleted (sequence.delete), new bins are removed (remove_bins, dry run "
              "first); the sequences and project items are compared with what they were before.")
    def case_import_sequences(run):
        name = "import sequences"
        backup = run.report.get("backup")
        if not backup or not Path(backup).is_file():
            return run.record("SKIP", f"{name}: source", "no .prproj backup of this run (fake panel, or no saved file)")
        src = run.out / f"pab_live_import_source_{run.run_id}.prproj"
        try:
            shutil.copy2(backup, src)
        except OSError as e:
            return run.record("FAIL", f"{name}: copy the backup", f"{e}")
        guid = run.seq.get("guid")
        if not guid:
            return run.record("SKIP", f"{name}: guid", "the active sequence's guid is unreadable")
        seqs0 = sequences(run)
        bins0 = {e.get("path") for e in run.query("bins").get("entries") or [] if e.get("kind") == "bin"}
        items0 = item_keys(run)
        run.before_items = items(run)
        op = {"op": "project.import_sequences", "projectPath": str(src), "sequences": [guid]}
        try:
            if not dry(run, name, [op], lambda: [s.get("guid") for s in sequences(run)]):
                return
            got = apply(run, name, [op], direct=True)
            rb = (((got or {}).get("results") or [{}])[0].get("readBack") or {})
            if rb.get("newItems"):
                run.record("SKIP", f"{name}: new project items (by id)", f"{rb.get('newItems')}")
            if rb:
                run.record("PASS" if not rb.get("sharedGuids") else "KNOWN_ISSUE", f"{name}: guids",
                           f"new {rb.get('newSequences')}, shared {rb.get('sharedGuids')}, count {rb.get('sequenceCount')}")
        finally:
            old = {s.get("guid") for s in seqs0}
            for s in [s for s in sequences(run) if s.get("guid") not in old]:
                if [x.get("guid") for x in sequences(run)].count(s.get("guid")) != 1:
                    run.left.setdefault("sequences", []).append(s.get("name"))
                    continue
                apply(run, f"{name}: delete {s.get('name')}", [{"op": "sequence.delete", "sequence": s.get("guid")}],
                      direct=True)
            new_bins = sorted(b for b in {e.get("path") for e in run.query("bins").get("entries") or []
                                          if e.get("kind") == "bin"} - bins0 if "/" not in b)
            if new_bins:
                run.remove_bins(new_bins, name=f"{name}: remove new bins")
            same_seqs = sorted(s.get("guid") for s in sequences(run)) == sorted(s.get("guid") for s in seqs0)
            left = sorted((Counter(item_keys(run)) - Counter(items0)).elements())  # a same-named copy counts too
            if left:
                run.left.setdefault("projectItems", []).extend(f"{k[0]}/{k[1]}" for k in left)
            run.check(f"{name}: sequences and items as before", same_seqs and not left,
                      f"sequences {'same' if same_seqs else 'differ'}; new items left: {left}")
            try:
                src.unlink()
            except OSError:
                pass

    @case("project: import AE comps", write=True, covers=AE_COVERS,
          doc="Only with an .aep in --media (skipped otherwise): a bin of the run's own (bin.create), every comp of the "
              "first .aep imported into it (importAllAEComps), read back as new items in that bin; the bin removed.")
    def case_ae(run):
        name = "import AE comps"
        media = getattr(run.args, "media", None)
        aeps = sorted(Path(media).expanduser().glob("*.aep")) if media else []
        if not aeps:
            return run.record("SKIP", f"{name}: media", "needs an .aep in --media")
        bin_name = f"{run.bin}_ae"
        run.before_items = items(run)
        try:
            if not apply(run, f"{name}: bin", [{"op": "bin.create", "name": bin_name}]):
                return
            op = {"op": "project.import_ae_comps", "aepPath": str(aeps[0].resolve()), "bin": bin_name}
            if dry(run, name, [op], lambda: item_keys(run)):
                apply(run, name, [op], direct=True)
        finally:
            run.remove_bins([bin_name], name=f"{name}: remove the bin")

    @case("project: pause growing", write=True, covers=GROWING_COVERS,
          doc="pause_growing true, then false (the default state; no getter reads it back: the call's own answer).")
    def case_growing(run):
        if apply(run, "pause growing", [{"op": "project.pause_growing", "pause": True}], direct=True):
            apply(run, "resume growing", [{"op": "project.pause_growing", "pause": False}], direct=True)

    # ------------------------------------------------------------------ settings

    @case("project: ingest setting (restored)", write=True, covers=INGEST_COVERS,
          doc="Read project.ingestEnabled, set the opposite (dry run first), read it back, put back the value read first.")
    def case_ingest(run):
        name = "ingest"
        was = (rows(run, "project.settings").get("project.ingestEnabled") or {}).get("value")
        if not isinstance(was, bool):
            return run.record("FAIL", f"{name}: read", f"project.ingestEnabled reads {was!r}")
        look = lambda: rows(run, "project.settings").get("project.ingestEnabled")  # noqa: E731
        try:
            if dry(run, name, [{"op": "project.set_ingest", "enabled": not was}], look):
                if apply(run, name, [{"op": "project.set_ingest", "enabled": not was}]):
                    run.check(f"{name}: reads {not was}", look().get("value") is (not was), "")
        finally:
            apply(run, f"{name} back", [{"op": "project.set_ingest", "enabled": was}])
            run.check(f"{name}: restored", look().get("value") is was, f"{was}")

    @case("project: scratch disks (restored)", write=True, covers=SCRATCH_COVERS,
          doc="The first of cclLibraries / capsuleMedia that reads a FOLDER_* constant is switched to the other "
              "constant (dry run first), read back, and put back exactly; skipped when both read a folder path.")
    def case_scratch(run):
        name = "scratch disks"
        now = rows(run, "project.settings")
        key = next((k for k in ("cclLibraries", "capsuleMedia")
                    if (now.get(f"project.scratch.{k}") or {}).get("label") in ("sameAsProject", "myDocuments")), None)
        if not key:
            return run.record("SKIP", f"{name}: pick", "neither cclLibraries nor capsuleMedia reads a FOLDER_* constant")
        was = now[f"project.scratch.{key}"]["label"]
        other = "myDocuments" if was == "sameAsProject" else "sameAsProject"
        look = lambda: rows(run, "project.settings").get(f"project.scratch.{key}")  # noqa: E731
        try:
            if dry(run, name, [{"op": "project.set_scratch_disks", key: other}], look):
                if apply(run, name, [{"op": "project.set_scratch_disks", key: other}]):
                    run.check(f"{name}: {key} reads {other}", look().get("label") == other, f"{look()}")
        finally:
            apply(run, f"{name} back", [{"op": "project.set_scratch_disks", key: was}])
            run.check(f"{name}: restored", look() == now[f"project.scratch.{key}"], f"{key} {was}")

    # ------------------------------------------------------------------ project files

    @case("project: create, save as, close (own files)", write=True, covers=FILE_COVERS,
          doc="project.create <out>/pab_live_new_<run>.prproj (the run's project must stay active: dry run first), "
              "save it as <out>/pab_live_saved_<run>.prproj, close it (dry run first; never the run's project), then "
              "check the active project is the one the run started on (guid, path, name) and its sequences unchanged.")
    def case_files(run):
        name = "project files"
        start, _ = active_project(run)
        if not start:
            return run.record("FAIL", f"{name}: active project", "project.open_list lists no active project")
        seqs0 = sorted(s.get("guid") for s in sequences(run))
        new = run.out / f"pab_live_new_{run.run_id}.prproj"
        saved = run.out / f"pab_live_saved_{run.run_id}.prproj"
        created = None
        try:
            create = {"op": "project.create", "path": str(new)}
            if not dry(run, f"{name}: create", [create], lambda: active_project(run)[1]):
                return
            got = apply(run, f"{name}: create", [create], direct=True)
            rb = (((got or {}).get("results") or [{}])[0].get("readBack") or {})
            created = (rb.get("created") or {}).get("guid")
            if not created:
                return
            run.check(f"{name}: the run's project stays active", (rb.get("active") or {}).get("guid") == start["guid"],
                      f"active {rb.get('active')}, Premiere switched: {rb.get('activeChangedByPremiere')}")
            apply(run, f"{name}: save as", [{"op": "project.save_as", "project": created, "path": str(saved)}], direct=True)
            run.expect_error(f"{name}: saving over the run's project is refused",
                             lambda: run.ops.apply_ops(run.rpc, ops=[{"op": "project.save_as", "project": created,
                                                                     "path": start["path"], "overwrite": True}],
                                                       dry_run=True), "PRECONDITION_FAILED")
            run.expect_error(f"{name}: closing the active project is refused",
                             lambda: run.ops.apply_ops(run.rpc, ops=[{"op": "project.close", "project": start["guid"]}],
                                                       dry_run=True), "PRECONDITION_FAILED")
        finally:
            if created:
                close = {"op": "project.close", "project": created}
                if dry(run, f"{name}: close", [close], lambda: active_project(run)[1]):
                    apply(run, f"{name}: close", [close], direct=True)
                if any(e.get("guid") == created for e in active_project(run)[1]):
                    run.left.setdefault("openProjects", []).append(str(saved))
            now, _ = active_project(run)
            run.check(f"{name}: the run's project is active and unchanged", bool(now) and
                      (now["guid"], now["path"], now["name"]) == (start["guid"], start["path"], start["name"])
                      and sorted(s.get("guid") for s in sequences(run)) == seqs0, f"{now}")
            for p in (new, saved):
                try:
                    if p.exists():
                        p.unlink()
                except OSError as e:
                    run.record("SKIP", f"{name}: delete {p.name}", f"stays: {e}")

    # ------------------------------------------------------------------ reads

    @case("project reads: open list, colour, views, settings", covers=READ_COVERS,
          doc="Read only: project.open_list lists the active project (isActive); project.color_settings rows ok; "
              "project.views has a view of the active project; project.settings: isProject true, getProject the "
              "active project, production read (null is fine), every project.* row ok.")
    def case_reads(run):
        name = "project reads"
        try:
            act, lst = active_project(run)
            run.check(f"{name}: open list", bool(act) and act.get("guid") == str(run.project.get("guid") or act.get("guid")),
                      f"{len(lst)} open; active {act}")
            colour = list(rows(run, "project.color_settings").values())
            bad = {e["name"]: e["status"] for e in colour if e["status"] != "ok" and "found on" not in e["api"]}
            run.check(f"{name}: colour settings", bool(colour) and not bad,
                      "; ".join(f"{e['name']}={e.get('value')}" for e in colour) + (f"; not ok {bad}" if bad else ""))
            views = run.query("project.views").get("entries") or []
            run.check(f"{name}: views", any(v.get("isActive") and v.get("status") == "ok" for v in views),
                      "; ".join(f"{v.get('viewId')}: {(v.get('project') or {}).get('name')} ({v.get('selectionCount')} "
                                f"selected, {v.get('status')})" for v in views))
            s = rows(run, "project.settings")
            # insertionBin / getSequence are judged by their own case (fix-live-5)
            bad = {k: v["status"] for k, v in s.items() if v["status"] != "ok" and k not in ("insertionBin", "getSequence")}
            got = (s.get("getProject") or {}).get("value") or {}
            run.check(f"{name}: settings", (s.get("isProject") or {}).get("value") is True and not bad
                      and bool(act) and got.get("guid") == act.get("guid"),
                      f"production {(s.get('production') or {}).get('value')}" + (f"; not ok {bad}" if bad else ""))
        except Exception as e:  # noqa: BLE001
            run.error(name, e)

    # ------------------------------------------------------------------ fix-live-5: insertion bin, sequence by guid,
    # the Project panel selection, open / save / close of a project of the run's own

    @case("project reads: insertion bin, sequence by guid", covers=["Project#getInsertionBin", "Project#getSequence"],
          doc="Read only: project.settings rows insertionBin (Project#getInsertionBin: a bin with a name) and getSequence "
              "(Project#getSequence on the active sequence's guid: the active sequence itself).")
    def case_insertion_bin(run):
        name = "project reads: insertion bin, sequence by guid"
        try:
            s = rows(run, "project.settings")
        except Exception as e:  # noqa: BLE001
            return run.error(name, e)
        ib, gs = s.get("insertionBin") or {}, s.get("getSequence") or {}
        run.check(f"{name}: insertionBin", ib.get("status") == "ok" and isinstance((ib.get("value") or {}).get("name"), str),
                  f"{ib}")
        run.check(f"{name}: getSequence", gs.get("status") == "ok" and (gs.get("value") or {}).get("sameAsActive") is True
                  and (gs.get("value") or {}).get("name") == run.seq.get("name"), f"{gs}")

    @case("project reads: Project panel selection", covers=["ProjectUtils#getSelection", "ProjectItemSelection#getItems"],
          doc="Read only: project.views' selection (ProjectUtils.getSelection(project) -> ProjectItemSelection#getItems) "
              "lists named items, the same names as the active view's getSelectionFromViewId. Nothing can select a "
              "project item over UXP (checked 10 Dec on 27.1 b72 / typings beta.23: ProjectItemSelection has only "
              "getItems, ProjectUtils only getters, and the bridge's select_items is the timeline's TrackItemSelection, "
              "the Sequence#setSelection family that crashed b72): with nothing selected in the Project panel the case "
              "is skipped (select an item there by hand and run it again).")
    def case_selection(run):
        name = "project reads: Project panel selection"
        try:
            got = run.query("project.views")
        except Exception as e:  # noqa: BLE001
            return run.error(name, e)
        sel = got.get("selection") or {}
        if sel.get("status") != "ok":
            return run.record("FAIL", name, f"{sel}")
        names = sorted(i.get("name") or "" for i in sel.get("items") or [])
        if not names:
            return run.record("SKIP", f"{name}: not judged", "nothing is selected in the Project panel (UXP has no call "
                                                             "that selects a project item: ProjectItemSelection has only "
                                                             "getItems, ProjectUtils only getters): select one there by "
                                                             "hand and run the case again")
        view = next((v for v in got.get("entries") or [] if v.get("isActive")), {})
        by_view = sorted(i.get("name") or "" for i in view.get("selection") or [])
        run.check(name, all(names) and names == by_view, f"getSelection {names}; the active view {by_view}")

    @case("project: open, save, close", write=True,
          covers=["Project#open", "Project#save", "OpenProjectOptions#setShowConvertProjectDialog",
                  "OpenProjectOptions#setShowLocateFileDialog", "OpenProjectOptions#setShowWarningDialog",
                  "OpenProjectOptions#setShowResolveFontsDialog", "OpenProjectOptions#setAddToMRUList"],
          doc="project.create <out>/pab_live_open_<run>.prproj (the run's project stays active), project.close with "
              "save (Project#save: saved true), then project.open of that file (dry run first; every dialog off and no "
              "recent-list entry: the options read back false; the run's project brought back to the front), "
              "project.close again; the run's project active and unchanged; the file deleted. Never the run's project.")
    def case_open(run):
        name = "project open"
        start, _ = active_project(run)
        if not start:
            return run.record("FAIL", f"{name}: active project", "project.open_list lists no active project")
        seqs0 = sorted(s.get("guid") for s in sequences(run))
        path = run.out / f"pab_live_open_{run.run_id}.prproj"
        opened = None
        try:
            got = apply(run, f"{name}: create", [{"op": "project.create", "path": str(path)}], direct=True)
            created = (((got or {}).get("results") or [{}])[0].get("readBack") or {}).get("created") or {}
            if not created.get("guid"):
                return
            got = apply(run, f"{name}: close with save", [{"op": "project.close", "project": created["guid"], "save": True}],
                        direct=True)
            rb = (((got or {}).get("results") or [{}])[0].get("readBack") or {})
            run.check(f"{name}: Project#save before the close", rb.get("saved") is True and rb.get("closed") is True
                      and path.is_file(), f"saved {rb.get('saved')}, closed {rb.get('closed')}, file {path.is_file()}")
            if not path.is_file():
                return
            op = [{"op": "project.open", "path": str(path)}]
            if not dry(run, f"{name}: open", op, lambda: active_project(run)[1]):
                return
            got = apply(run, f"{name}: open", op, direct=True)
            rb = (((got or {}).get("results") or [{}])[0].get("readBack") or {})
            opened = (rb.get("opened") or {}).get("guid")
            opts = rb.get("options") or {}
            run.check(f"{name}: opened, the run's project active again", bool(opened)
                      and (rb.get("active") or {}).get("guid") == start["guid"],
                      f"opened {rb.get('opened')}, active {rb.get('active')}, switched {rb.get('activeChangedByPremiere')}, "
                      f"restored {rb.get('activeRestored')}, returned {rb.get('returned')!r}")
            run.check(f"{name}: every option read back false", bool(opts) and all(v is False for v in opts.values()),
                      f"{opts}")
        finally:
            if opened:
                close = {"op": "project.close", "project": opened}
                if dry(run, f"{name}: close", [close], lambda: active_project(run)[1]):
                    apply(run, f"{name}: close", [close], direct=True)
                if any(e.get("guid") == opened for e in active_project(run)[1]):
                    run.left.setdefault("openProjects", []).append(str(path))
            now, _ = active_project(run)
            run.check(f"{name}: the run's project is active and unchanged", bool(now) and
                      (now["guid"], now["path"], now["name"]) == (start["guid"], start["path"], start["name"])
                      and sorted(s.get("guid") for s in sequences(run)) == seqs0, f"{now}")
            try:
                if path.exists():
                    path.unlink()
            except OSError as e:
                run.record("SKIP", f"{name}: delete {path.name}", f"stays: {e}")
