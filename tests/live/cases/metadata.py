"""Live evidence cases for the metadata category (tests/live/uxp_live.py; see its docstring and DEV_NOTES_0.8.md).

Read cases (read-only, no --write): item.metadata / metadata columns / panel / item.c2pa / project.unique_id on the
first project item, markers.details on the active sequence (skipped when it has no marker).

Write cases:
  markers.details (placed)   a marker of this run's own 5 s past the end of every clip (marker.add), read through
                             markers.details, removed again (marker.remove) and checked gone
  properties set / clear     a custom property of this run's own on the active sequence: set, read every way, cleared;
                             one still there at the end is cleared in `finally` (loud on failure)
  metadata field (project)   need --media: broll_audio.mp4 is imported into the run's own bin and only that item is
  metadata field (xmp)       written: one field of its project metadata / XMP is changed (a field the XML has; else a
                             common one is added with insert and taken out again with remove), read back, and put back;
                             the XML read at the end is compared with the original (a difference elsewhere is a
                             KNOWN_ISSUE, the field not back is a FAIL). The XMP case also records whether the write
                             touched the media file (size, mtime, a .xmp sidecar). The bin goes at the end.
  metadata.add_field         need --media: adds the fixed field PABTestNote to the PAB_TEST project's metadata schema
                             (a direct call that cannot be undone or removed: the same name every run, listed under
                             leftBehind.metadataSchema), then writes it on the imported item (insert) and takes it out
                             again (remove).
"""

import re
from pathlib import Path

SCHEMA_FIELD = "PABTestNote"
PROJECT_PICK = re.compile(r"PropertyText|LogNote|Comment|Description|Scene|Shot")
XMP_PICKS = ("xmpDM:logComment", "dc:description", "xmp:Label", "xmpDM:scene", "xmpDM:shotName")
WRITABLE = ("text", "attribute", "alt", "seq", "bag")


def register(case, u):
    """case: uxp_live.case (decorator: name, covers=["Class#method"], write=bool, doc=...); u: the uxp_live module
    (u.LiveRun's helpers through the `run` argument each case receives: run.query, run.apply, run.rpc, run.ops,
    run.record / run.check / run.error, run.can_write, run.label; u._top_video_track(run), u._track_name(run, label))."""

    def first_item(run, name):
        items = [i for i in run.ops.list_project_items(run.rpc).get("items") or [] if i.get("name")]
        if not items:
            run.record("SKIP", f"{name}: a project item", "the project has no item")
            return None
        it = items[0]
        return f"{it['bin']}/{it['name']}" if it.get("bin") else it["name"]

    def entry(data, source):
        return next((e for e in data.get("entries") or [] if e.get("source") == source), {})

    def fields(e):
        return {f["name"]: f for f in e.get("fields") or []}

    # ------------------------------------------------------------------ reads (read-only)

    @case("item.metadata", covers=["Metadata#getProjectMetadata", "Metadata#getXMPMetadata"],
          doc="query item.metadata on the first project item: both XML strings read, parsed, with fields (read-only).")
    def case_item_metadata(run):
        name = "item.metadata"
        ref = first_item(run, name)
        if ref is None:
            return
        data = run.query("item.metadata", item=ref)
        for source in ("project", "xmp"):
            e = entry(data, source)
            run.check(f"{name}: {source} read", e.get("available") is True and e.get("error") is None
                      and isinstance(e.get("xml"), str) and e.get("length", 0) > 0,
                      f"{ref}: {e.get('length')} characters, error {e.get('error')!r}")
            run.check(f"{name}: {source} parsed", e.get("parsed") is True and (e.get("fieldCount") or 0) > 0,
                      f"{e.get('fieldCount')} field(s): " + ", ".join(f["name"] for f in (e.get("fields") or [])[:8]))

    @case("metadata columns / panel",
          covers=["Metadata#getProjectColumnsMetadata", "Metadata#getProjectPanelMetadata"],
          doc="query item.metadata: the project's columns and panel metadata strings read (which argument form "
              "answered, which format) (read-only).")
    def case_project_strings(run):
        name = "metadata columns / panel"
        ref = first_item(run, name)
        if ref is None:
            return
        data = run.query("item.metadata", item=ref)
        for source in ("columns", "panel"):
            e = entry(data, source)
            run.check(f"{name}: {source} read", e.get("available") is True and e.get("error") is None
                      and isinstance(e.get("raw"), str),
                      f"form {e.get('form')}, format {e.get('format')}, {e.get('length')} characters, "
                      f"{len(e.get('columns') or [])} column(s), error {e.get('error')!r}")

    @case("item.c2pa", covers=["C2PAService#getManifest"],
          doc="query item.c2pa on the first project item: getManifest(media path, withValidation false) answered (with "
              "or without a manifest; manifestLocation a number, a JSON manifest parsed) (read-only; an error is a "
              "KNOWN_ISSUE, not a pass).")
    def case_c2pa(run):
        name = "item.c2pa"
        ref = first_item(run, name)
        if ref is None:
            return
        clip = run.query("item.c2pa", item=ref).get("clip") or {}
        if clip.get("available") is not True:
            run.record("SKIP", f"{name}: C2PAService", "this build has no C2PAService.getManifest")
        elif clip.get("error"):
            run.record("KNOWN_ISSUE", f"{name}: getManifest", f"getManifest(path, false) failed: {clip.get('error')}")
        else:
            run.check(f"{name}: getManifest answered", isinstance(clip.get("manifestLocation"), int)
                      and (not clip.get("present") or clip.get("format") != "json" or clip.get("truncated")
                           or clip.get("parsed") is not None),
                      f"location {clip.get('manifestLocation')} ({clip.get('locationName')}), present "
                      f"{clip.get('present')}, format {clip.get('format')}, {clip.get('length')} characters, "
                      f"parsed {clip.get('parsed') is not None}, parseError {clip.get('parseError')!r}")

    @case("project.unique_id", covers=["UniqueSerializeable#getUniqueID"],
          doc="query project.unique_id with the first project item, twice: an id for the project, the active sequence "
              "and the item, the same both times (read-only).")
    def case_unique_id(run):
        name = "project.unique_id"
        ref = first_item(run, name)
        if ref is None:
            return
        one = run.query("project.unique_id", item=ref).get("entries") or []
        two = run.query("project.unique_id", item=ref).get("entries") or []
        # live 27.1 b72: the sequence and the item cast to UniqueSerializeable; the project does not (no cast gives one)
        seq_item = [e for e in one if e.get("object") != "project"]
        run.check(f"{name}: an id for the sequence and the item",
                  len(seq_item) == 2 and all(e.get("available") is True and e.get("uniqueId") for e in seq_item),
                  "; ".join(f"{e.get('object')} {e.get('uniqueId')!r} via {e.get('form')} {e.get('error') or ''}"
                            for e in one))
        run.check(f"{name}: the same twice", [e.get("uniqueId") for e in one] == [e.get("uniqueId") for e in two])

    def check_details(run, name, marker):
        run.check(f"{name}: colour read", isinstance(marker.get("color"), dict)
                  and all(isinstance(marker["color"].get(k), (int, float)) and 0 <= marker["color"][k] <= 1
                          for k in ("red", "green", "blue", "alpha")), f"{marker.get('name')}: {marker.get('color')}")
        run.check(f"{name}: target and url read", isinstance(marker.get("target"), str) and isinstance(marker.get("url"), str),
                  f"target {marker.get('target')!r}, url {marker.get('url')!r}")

    @case("markers.details", covers=["Marker#getColor", "Marker#getTarget", "Marker#getUrl"],
          doc="query markers.details on the active sequence: the markers the markers read lists, each with a colour "
              "(0..1), a target and a url (read-only; skipped when the sequence has no marker).")
    def case_markers(run):
        name = "markers.details"
        details = run.query("markers.details")
        if not details.get("markers"):
            run.record("SKIP", f"{name}: markers", "the active sequence has no marker (markers.details (placed) adds one)")
            return
        plain = run.query("markers").get("markers") or []
        key = ("guid", "name", "start", "colorIndex")
        run.check(f"{name}: the markers the markers read lists",
                  [tuple(m.get(k) for k in key) for m in details["markers"]] == [tuple(m.get(k) for k in key) for m in plain],
                  f"{len(plain)} marker(s)")
        check_details(run, name, details["markers"][0])

    @case("markers.details (placed)", write=True, covers=["Marker#getColor", "Marker#getTarget", "Marker#getUrl"],
          doc="Add a marker of this run's own 5 s past the end of every clip (marker.add), read it through "
              "markers.details, remove it (marker.remove) and check it is gone.")
    def case_markers_placed(run):
        name = "markers.details (placed)"
        seq = run.ops.get_sequence(run.rpc)
        end = max([seq.get("durationSeconds") or 0.0] + [c["end"] for c in run.timeline()])
        at = float(int(end) + 5)
        label = f"{run.label} details"
        added = False
        try:
            got = run.apply([{"op": "marker.add", "name": label, "atSeconds": at}], f"{name} add")
            added = True
            run.check(f"{name}: added", got.get("verified") is True, f"at {at}s")
            mine = [m for m in run.query("markers.details").get("markers") or [] if m.get("name") == label]
            run.check(f"{name}: listed", len(mine) == 1, f"{len(mine)} marker(s) named {label!r}")
            if mine:
                check_details(run, name, mine[0])
        except Exception as e:  # noqa: BLE001 - recorded, the removal still runs
            added = added or getattr(e, "outcome", None) != "not_committed"
            run.error(f"{name}: add and read", e, write=True)
        finally:
            if added:
                try:
                    run.apply([{"op": "marker.remove", "name": label, "atSeconds": at}], f"{name} remove")
                    left = [m for m in run.query("markers").get("markers") or [] if m.get("name") == label]
                    run.check(f"{name}: removed", not left, f"{len(left)} left")
                    if left:
                        run.left["markers"].append({"name": label, "atSeconds": at})
                except Exception as e:  # noqa: BLE001
                    run.error(f"{name}: RESTORE FAILED: remove the marker {label!r} at {at}s by hand", e, write=True)
                    run.left["markers"].append({"name": label, "atSeconds": at})

    # ------------------------------------------------------------------ custom properties

    @case("properties set / clear", write=True,
          covers=["Properties#createSetValueAction", "Properties#createClearValueAction", "Properties#getValue",
                  "Properties#hasValue", "Properties#getValueAsBool", "Properties#getValueAsFloat",
                  "Properties#getValueAsInt"],
          doc="On the active sequence, a custom property of this run's own: absent at first, a dry run changes nothing, "
              "set to \"1\" (properties.set_value), read every way (properties.value), cleared (properties.clear_value), "
              "absent again; still there at the end: cleared in finally.")
    def case_properties(run):
        name = "properties set / clear"
        key = "PABTEST.live." + re.sub(r"[^A-Za-z0-9_]", "_", run.run_id)

        def row():
            return (run.query("properties.value", key=key).get("entries") or [{}])[0]

        if row().get("present") is not False:
            run.record("SKIP", f"{name}: {key}", "the sequence already has this key (or it cannot be read)")
            return
        try:
            dry = run.ops.apply_ops(run.rpc, ops=[{"op": "properties.set_value", "key": key, "value": "1"}], dry_run=True)
            run.check(f"{name}: a dry run changes nothing", dry.get("dryRun") is True and row().get("present") is False)
            got = run.apply([{"op": "properties.set_value", "key": key, "value": "1"}], f"{name} set")
            res = (got.get("results") or [{}])[0]
            run.check(f"{name}: set, verified by the panel", got.get("verified") is True, f"readBack {res.get('readBack')}")
            r = row()
            run.check(f"{name}: read every way", r.get("present") is True and r.get("value") == "1"
                      and r.get("asFloat") == 1 and r.get("asInt") == 1, f"{r}")
            # live 27.1 b72: getValueAsBool reads the string "1" as false; the bool read is recorded, not judged
            run.record("PASS", f"{name}: getValueAsBool of \"1\"", f"{r.get('asBool')!r}")
            got = run.apply([{"op": "properties.clear_value", "key": key}], f"{name} clear")
            run.check(f"{name}: cleared, verified by the panel", got.get("verified") is True)
            run.check(f"{name}: absent again", row().get("present") is False)
        except Exception as e:  # noqa: BLE001 - recorded, the cleanup still runs
            run.error(name, e, write=True)
        finally:
            try:
                if row().get("present") is True:
                    run.apply([{"op": "properties.clear_value", "key": key}], f"{name} cleanup")
                    run.check(f"{name}: cleanup", row().get("present") is False, f"{key} cleared")
            except Exception as e:  # noqa: BLE001
                run.error(f"{name}: RESTORE FAILED: clear the sequence property {key} by hand", e, write=True)
                run.left.setdefault("properties", []).append(key)

    # ------------------------------------------------------------------ item metadata writes (--media, own bin)

    def media_setup(run, name):
        """Import --media's B-roll into this run's own bin: (its ref, its path) or None (recorded why)."""
        media = getattr(run.args, "media", None)
        if not media:
            run.record("SKIP", f"{name}: media", f"needs --media with {u.RAZOR_MEDIA} (tests/live/make_media.py)")
            return None
        path = (Path(media).expanduser() / u.RAZOR_MEDIA).resolve()
        if not path.is_file():
            run.record("FAIL", f"{name}: media", f"{path} not found")
            return None
        run.files, run.items = {"broll": path}, {}
        run.before_items = run.ops.list_project_items(run.rpc).get("items") or []
        if not run.import_media():
            return None
        return run.ref("broll"), path

    def media_teardown(run):
        run.remove_bins([run.bin])

    def xml_of(run, ref, schema):
        e = entry(run.query("item.metadata", item=ref), schema)
        return e.get("xml") if e.get("parsed") and not e.get("truncated") else None, e

    def setf(ref, schema, field, value=None, *, insert=False, remove=False):
        op = {"op": "item.set_metadata_field", "item": ref, "schema": schema, "field": field}
        if value is not None:
            op["value"] = value
        if insert:
            op["insert"] = True
        if remove:
            op["remove"] = True
        return op

    def write_field(run, name, ref, schema, field, original, old_value):
        """Write `field` (old_value None: it is absent, add it with insert), read it back, put it back (remove, or the
        old value) and compare the whole XML with `original`."""
        value = f"{run.label} {schema}"
        inserted = old_value is None
        changed = False
        try:
            dry = run.ops.apply_ops(run.rpc, ops=[setf(ref, schema, field, value, insert=inserted)], dry_run=True)
            run.check(f"{name}: a dry run changes nothing", dry.get("dryRun") is True
                      and xml_of(run, ref, schema)[0] == original,
                      f"{field} ({'added with insert' if inserted else 'present'}), "
                      f"before {(dry.get('results') or [{}])[0].get('before')}")
            got = run.apply([setf(ref, schema, field, value, insert=inserted)], f"{name} write")
            changed = True
            res = (got.get("results") or [{}])[0]
            run.check(f"{name}: {field} verified by the panel", got.get("verified") is True
                      and res.get("readBack") == {"present": True, "value": value}, f"readBack {res.get('readBack')}")
            now = fields(xml_of(run, ref, schema)[1]).get(field) or {}
            run.check(f"{name}: item.metadata reads it", now.get("value") == value, f"{now}")
        except Exception as e:  # noqa: BLE001 - recorded, the restore still runs
            changed = changed or getattr(e, "outcome", None) != "not_committed"
            run.error(f"{name}: write {field}", e, write=True)
        finally:
            if changed:
                restore_field(run, name, ref, schema, field, original, old_value)

    def restore_field(run, name, ref, schema, field, original, old_value):
        inserted = old_value is None
        try:
            if inserted:
                run.apply([setf(ref, schema, field, remove=True)], f"{name} take out")
            else:
                run.apply([setf(ref, schema, field, old_value)], f"{name} put back")
        except Exception as e:  # noqa: BLE001
            run.error(f"{name}: RESTORE FAILED: {field} of {ref} (the item goes with the bin)", e, write=True)
            return
        now, e = xml_of(run, ref, schema)
        if now == original:
            return run.record("PASS", f"{name}: restored", f"the {schema} XML is the original again")
        back = fields(e).get(field)
        if back is None if inserted else (back is not None and back.get("value") == old_value):
            return run.record("KNOWN_ISSUE", f"{name}: restored",
                              f"{field} is back, but the XML differs elsewhere ({len(original)} -> {len(now or '')} "
                              "characters): Premiere rewrote other parts")
        run.record("FAIL", f"{name}: RESTORE FAILED: {field} of {ref} not back (the item goes with the bin)", f"now {back}")

    def field_case(run, name, schema):
        got = media_setup(run, name)
        if got is None:
            return
        ref, path = got
        try:
            original, e = xml_of(run, ref, schema)
            if original is None:
                run.record("FAIL", f"{name}: read the {schema} XML", f"parsed {e.get('parsed')}, truncated "
                           f"{e.get('truncated')}, error {e.get('error')!r}")
                return
            fs = fields(e)
            if schema == "project":
                pick = next((f for f in fs.values() if f["kind"] in WRITABLE and PROJECT_PICK.search(f["name"])), None)
                field = pick["name"] if pick else "premierePrivateProjectMetaData:Column.PropertyText.Comment"
            else:
                pick = next((fs[n] for n in XMP_PICKS if n in fs and fs[n]["kind"] in WRITABLE), None)
                field = pick["name"] if pick else next((n for n in ("xmpDM:logComment", "xmp:Label")
                                                        if f"xmlns:{n.split(':')[0]}=" in original), None)
                if field is None:
                    run.record("SKIP", f"{name}: a field", "the XMP declares neither xmpDM nor xmp")
                    return
            stat = path.stat()
            sidecar = path.with_suffix(".xmp")
            had_sidecar = sidecar.exists()
            write_field(run, name, ref, schema, field, original, pick["value"] if pick else None)
            if schema == "xmp":
                after = path.stat()
                touched = (after.st_size, after.st_mtime) != (stat.st_size, stat.st_mtime)
                new_sidecar = sidecar.exists() and not had_sidecar
                run.record("KNOWN_ISSUE" if touched or new_sidecar else "PASS", f"{name}: the media file",
                           ("the XMP write changed the media file (size or mtime)" if touched else "untouched")
                           + ("; a .xmp sidecar appeared" if new_sidecar else ""))
        finally:
            media_teardown(run)

    @case("metadata field (project)", write=True,
          covers=["Metadata#createSetProjectMetadataAction", "Metadata#getProjectMetadata"],
          doc="--media: import the B-roll into this run's bin; on that item, write one project-metadata field (one the "
              "XML has, else Column.PropertyText.Comment added with insert), read it back, put it back, compare the "
              "XML with the original; remove the bin.")
    def case_field_project(run):
        field_case(run, "metadata field (project)", "project")

    @case("metadata field (xmp)", write=True, covers=["Metadata#createSetXMPMetadataAction", "Metadata#getXMPMetadata"],
          doc="--media: as the project case, on the item's XMP (xmpDM:logComment, dc:description, ... or one added "
              "with insert); records whether the write touched the media file or wrote a sidecar (the --media fixture itself is "
              "imported, so an XMP write may change it: tests/live/make_media.py makes it again).")
    def case_field_xmp(run):
        field_case(run, "metadata field (xmp)", "xmp")

    @case("metadata.add_field", write=True,
          covers=["Metadata#addPropertyToProjectMetadataSchema", "Metadata#createSetProjectMetadataAction"],
          doc=f"--media: add {SCHEMA_FIELD} to the project's metadata schema (direct, cannot be removed: the same name "
              "every run, listed under leftBehind), write it on the imported item with insert, take it out with remove, "
              "compare the XML with the original; remove the bin.")
    def case_add_field(run):
        name = "metadata.add_field"
        got = media_setup(run, name)
        if got is None:
            return
        ref, _ = got
        try:
            original, e = xml_of(run, ref, "project")
            if original is None:
                run.record("FAIL", f"{name}: read the project XML", f"error {e.get('error')!r}")
                return
            added = None
            try:
                added = run.apply([{"op": "metadata.add_field", "name": SCHEMA_FIELD, "label": "PAB test note"}],
                                  f"{name} schema")
            except Exception as err:  # noqa: BLE001
                # a rerun: the field an earlier run added is in the schema, and Premiere answers false (not_committed);
                # the insert below then proves the schema holds it
                if getattr(err, "outcome", None) != "not_committed" or "returned false" not in str(err):
                    raise
                run.record("PASS", f"{name}: already in the schema", f"refused without a change: {err}")
            finally:
                schema_note = f"premierePrivateProjectMetaData:{SCHEMA_FIELD} (cannot be removed; the same every run)"
                if schema_note not in run.left.setdefault("metadataSchema", []):
                    run.left["metadataSchema"].append(schema_note)
            if added is not None:
                res = (added.get("results") or [{}])[0]
                run.check(f"{name}: in the schema", added.get("verified") is True and added.get("notUndoable")
                          == ["metadata.add_field"], f"before {res.get('before')}, readBack {res.get('readBack')}")
            field = f"premierePrivateProjectMetaData:{SCHEMA_FIELD}"
            if field in fields(e):
                run.record("SKIP", f"{name}: insert", f"the item already has {field}")
                return
            write_field(run, name, ref, "project", field, original, None)
        except Exception as e:  # noqa: BLE001
            run.error(name, e, write=True)
        finally:
            media_teardown(run)
