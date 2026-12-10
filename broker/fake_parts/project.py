"""The project reads and ops of the fake panel (plugin/lib/ops_project.js).

The active project is fp.STATE["project"]; the other open projects are a list of its own. State of its own in
fp.STATE, made lazily (fake_panel.reset() drops it):
  project_others        [{"name", "path", "guid", "sequences"?: [{"name", "guid"}]}]: projects open besides the
                        active one (project.create adds one; open true / project.close switch which one is active)
  project_ingest        bool (default False); project_scratch {key: value} over the defaults below
  project_growingPaused the last pause_growing value
  project_closed        [{"path", "saved"}]: projects project.close closed
Knobs (tests): project_fileCheck (default True: the panel checks files through uxp; False: UNSUPPORTED, a panel
without uxp in its ops deps), project_aeInstalled (default True), project_selection [item paths selected in the
Project panel], project_production {"name", "path"} (an active production; default none),
project_scratchPathsIgnored (a scratch disk given as a folder path commits and reads back unchanged).
Files are real (os.path): a test points paths at a temporary folder.
"""

import copy
import os
import re

fp = None  # the fake panel module, set by fake_panel.merge_parts

GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
SCRATCH = [("capture", "FOLDERTYPE_CAPTURE"), ("videoPreview", "FOLDERTYPE_VIDEO_PREVIEW"),
           ("audioPreview", "FOLDERTYPE_AUDIO_PREVIEW"), ("autoSave", "FOLDERTYPE_AUTO_SAVE"),
           ("cclLibraries", "FOLDERTYPE_CCL_LIBRARIES"), ("capsuleMedia", "FOLDERTYPE_CAPSULE_MEDIA")]
FOLDERS = {"sameAsProject": "SameAsProject", "myDocuments": "MyDocuments"}  # the FOLDER_* constants, as the mocks
AUTO_SAVE = "/fake/Adobe Premiere Pro Auto-Save"
NEW_ITEMS = {"item.new_adjustment_layer": ("adjustment layer", "Adjustment Layer", False),
             "item.new_transparent_video": ("transparent video", "Transparent Video", False),
             "item.new_color_matte": ("colour matte", "Color Matte", True)}
CLOSE_OPTIONS = ("promptIfDirty", "saveWorkspace", "showCancelButton", "isAppBeingPreparedToQuit")
ITEMS_KEY = ("project:items", "create")


# ---------------------------------------------------------------- helpers

def _norm(p):
    return re.sub(r"/+$", "", str(p or "").replace("\\", "/")).lower()


def _same(a, b):
    return _norm(a) != "" and _norm(a) == _norm(b)


def _parent(p):
    return re.sub(r"[\\/][^\\/]*$", "", re.sub(r"[\\/]+$", "", str(p)))


def _kind(p):
    return "file" if os.path.isfile(p) else "folder" if os.path.isdir(p) else None


def _need_files(what):
    if fp.STATE.get("project_fileCheck", True) is False:
        raise fp.Coded("UNSUPPORTED", f"This panel cannot check files (no file access in the ops modules), so {what}. "
                                      "Nothing was changed.")


def _need_file(p, param):
    if _kind(p) != "file":
        raise fp.Coded("NOT_FOUND", f'{param}: the file "{p}" does not exist. Nothing was changed.')


def _need_folder_for(p, param):
    if _kind(_parent(p)) != "folder":
        raise fp.Coded("NOT_FOUND", f'{param}: the folder of "{p}" does not exist. Nothing was changed.')


def _others():
    """The other open projects, to change (stored on first use)."""
    return fp.STATE.setdefault("project_others", [])


def _others_now():
    """The other open projects, to read (a read stores nothing)."""
    return fp.STATE.get("project_others") or []


def _active_view():
    proj = fp.STATE["project"]
    return {"name": fp.project_name(), "path": proj.get("path"), "guid": proj.get("guid"), "isActive": True}


def _open_list():
    """[{name, path, guid, isActive}], the active project first, as the mocks' getOpenProjects."""
    out = [_active_view()] if fp.STATE.get("project") else []
    out += [{"name": o["name"], "path": o["path"], "guid": o["guid"], "isActive": False} for o in _others_now()]
    return out


def _target(ref, param):
    every = _open_list()
    if ref is None:
        hits = [e for e in every if e["isActive"]]
        if not hits:
            raise fp.Coded("NOT_FOUND", "No open project is the active one.")
        return hits[0]
    fp._ops_name(ref, param)
    hits = [e for e in every if e["guid"] == ref] or [e for e in every if _same(e["path"], ref)] or \
        [e for e in every if e["name"] in (ref, f"{ref}.prproj")]
    if not hits:
        raise fp.Coded("NOT_FOUND", f'No open project "{ref}" (guid, path or name).', data={"open": every})
    if len(hits) > 1:
        raise fp.Coded("AMBIGUOUS", f'{len(hits)} open projects match "{ref}": give its path or guid.', data={"open": hits})
    return hits[0]


def _find_open(guid):
    return next((e for e in _open_list() if e["guid"] == guid), None)


def _activate(guid):
    """Make the open project with that guid the active one (the fake's open_project way: only the project record)."""
    cur = fp.STATE["project"]
    if cur.get("guid") == guid:
        return
    others = _others()
    new = next(o for o in others if o["guid"] == guid)
    others.remove(new)
    others.append({"name": fp.project_name(), "path": cur.get("path"), "guid": cur.get("guid")})
    fp.STATE["project"] = {"guid": new["guid"], "path": new["path"], "name": new["name"]}


def _tree_count():
    return len(fp.STATE["items"]) + len(fp.all_bins())


def _brief_item(i):
    return {"path": fp._join_bin(i["bin"], i["name"]), "name": i["name"], "kind": "clip", "bin": i["bin"]}


def _parse_color(v):
    msg = 'color: give [r, g, b] or [r, g, b, a], each 0-1, or a hex colour "#RRGGBB"'
    if isinstance(v, list):
        if len(v) not in (3, 4) or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 1 for x in v):
            raise fp.Coded("BAD_PARAMS", msg)
        return list(v) + ([1] if len(v) == 3 else [])
    m = re.fullmatch(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{8})", v.strip()) if isinstance(v, str) else None
    if not m:
        raise fp.Coded("BAD_PARAMS", msg + ' / "#RRGGBBAA"')
    h = m.group(1) + ("ff" if len(m.group(1)) == 6 else "")
    return [round(int(h[i:i + 2], 16) / 255, 4) for i in (0, 2, 4, 6)]


def _scratch():
    s = {k: FOLDERS["sameAsProject"] for k, _ in SCRATCH}
    s["autoSave"] = AUTO_SAVE
    s.update(fp.STATE.get("project_scratch") or {})
    return s


def _show(v):
    return next((n for n, c in FOLDERS.items() if c == v), v)


# ---------------------------------------------------------------- ops

def _new_item_op(op_name):
    kind, default_name, has_color = NEW_ITEMS[op_name]

    def plan(env, op):
        for k in ("name", "bin"):
            if op.get(k) is not None:
                raise fp.Coded("UNSUPPORTED", f"{k}: the new item exists only after the transaction commits, and naming or "
                                              "moving it needs a step after that, which apply_ops does not offer yet; "
                                              "Premiere puts it in the root bin under its own name (readBack.created). "
                                              "Nothing was changed.")
        rgba = _parse_color(op.get("color")) if has_color else None
        before = list(fp.STATE["items"])
        count = _tree_count()

        def apply():
            fp.STATE["items"].append({"name": default_name, "bin": "", "mediaPath": "", "hasTranscript": False,
                                      "duration": 5.0, "synthetic": kind})

        def read_back():
            fresh = [i for i in fp.STATE["items"] if not any(i is b for b in before)]
            one = fresh[0] if len(fresh) == 1 else None
            return {"created": _brief_item(one) if one else None,
                    "newItems": [_brief_item(i)["path"] for i in fresh]}, one is not None

        after = {"created": kind, "bin": ""}
        if rgba:
            after["color"] = rgba
        return {"target": {"kind": kind}, "keys": [ITEMS_KEY], "before": {"items": count}, "after": after,
                "apply": apply, "read_back": read_back}

    return plan


def _op_import_sequences(env, op):
    _need_files("it imports nothing")
    path = fp._ops_name(op["projectPath"], "projectPath")
    if _same(path, fp.STATE["project"].get("path")):
        raise fp.Coded("PRECONDITION_FAILED", "projectPath is the active project's own file: clone_sequence copies a "
                                              "sequence within the project. Nothing was imported.")
    refs = op["sequences"]
    for r in refs:
        fp._ops_name(r, "sequences[]")
    if len(set(refs)) != len(refs):
        raise fp.Coded("BAD_PARAMS", "sequences: each sequence once")
    _need_file(path, "projectPath")
    names = [r for r in refs if not GUID_RE.match(r)]
    source = []
    if names:
        src = next((o for o in _others_now() if _same(o["path"], path)), None)
        if not src:
            listed = ", ".join(f'"{n}"' for n in names)
            raise fp.Coded("BAD_PARAMS", f"sequences: {listed} {'is' if len(names) == 1 else 'are'} not a guid; names "
                                         "are looked up only in a project open in this Premiere. Pass the sequences' "
                                         "guids (list_sequences in that project).")
        source = src.get("sequences") or []
    guids = []
    for r in refs:
        if GUID_RE.match(r):
            guids.append(r)
            continue
        hits = [s for s in source if s["name"] == r]
        if not hits:
            raise fp.Coded("NOT_FOUND", f'No sequence "{r}" in {path}.')
        if len(hits) > 1:
            raise fp.Coded("AMBIGUOUS", f'{len(hits)} sequences are named "{r}" in {path}: pass its guid.')
        guids.append(hits[0]["guid"])
    before = list(fp._sequences())
    count = _tree_count()

    def apply():
        for n, _ in enumerate(guids, 1):
            fp.STATE.setdefault("otherSequences", []).append(
                {"name": f"Imported sequence {n}", "guid": fp._next_guid("fake-sequence"), "props": {}, "bin": ""})

    def read_back():
        now = fp._sequences()
        fresh = [{"sequence": s["name"], "guid": s["guid"]} for s in now if not any(s is b for b in before)]
        seq = fp.STATE.get("sequence")
        return {"returned": True, "newSequences": fresh, "sequenceCount": {"before": len(before), "after": len(now)},
                "sharedGuids": [], "newItems": [], "activeSequence": seq["name"] if seq else None,
                "activeChangedByPremiere": False, "activeRestored": None}, \
            len(fresh) == len(guids) and len(now) - len(before) == len(guids)

    return {"target": {"projectPath": path, "sequences": guids}, "keys": [ITEMS_KEY],
            "before": {"sequences": len(before), "items": count}, "after": {"imported": len(guids)},
            "apply": apply, "read_back": read_back}


def _op_import_ae_comps(env, op):
    comps = op.get("comps") if isinstance(op.get("comps"), list) else None
    _need_files("it imports nothing")
    path = fp._ops_name(op["aepPath"], "aepPath")
    if comps:
        for c in comps:
            fp._ops_name(c, "comps[]")
        if len(set(comps)) != len(comps):
            raise fp.Coded("BAD_PARAMS", "comps: each composition once")
    bin_path = fp._bin_path(op.get("bin"))
    fp._ops_require_bin(bin_path)
    if fp.STATE.get("project_aeInstalled", True) is False:
        raise fp.Coded("PRECONDITION_FAILED", "After Effects is not installed (Utils.isAEInstalled): Dynamic Link cannot "
                                              "import its compositions. Nothing was imported.")
    _need_file(path, "aepPath")
    before = list(fp.STATE["items"])
    count = _tree_count()

    def apply():
        for name in comps or ["Comp 1"]:
            fp.STATE["items"].append({"name": name, "bin": bin_path, "mediaPath": path, "hasTranscript": False,
                                      "duration": 10.0})

    def read_back():
        fresh = [i for i in fp.STATE["items"] if not any(i is b for b in before)]
        in_bin = [i for i in fresh if i["bin"] == bin_path]
        return {"returned": True, "newItems": [_brief_item(i) for i in fresh]}, len(in_bin) >= (len(comps) if comps else 1)

    return {"target": {"aepPath": path, "comps": comps or "all", "bin": bin_path}, "keys": [ITEMS_KEY],
            "before": {"items": count}, "after": {"imported": len(comps) if comps else "all", "bin": bin_path},
            "apply": apply, "read_back": read_back}


def _op_pause_growing(env, op):
    def apply():
        fp.STATE["project_growingPaused"] = op["pause"]

    def read_back():
        return {"returned": True, "note": "no getter reads the growing-file state back: verified is the call's own "
                                          "answer"}, True

    return {"target": {"project": fp.project_name()}, "keys": [("project:growing", "paused")],
            "after": {"paused": op["pause"]}, "apply": apply, "read_back": read_back}


def _op_set_ingest(env, op):
    before = bool(fp.STATE.get("project_ingest", False))

    def apply():
        fp.STATE["project_ingest"] = op["enabled"]

    def read_back():
        got = bool(fp.STATE.get("project_ingest", False))
        return {"enabled": got}, got is op["enabled"]

    return {"target": {"project": fp.project_name()}, "keys": [("project:settings", "ingest")],
            "before": {"enabled": before}, "after": {"enabled": op["enabled"]}, "apply": apply, "read_back": read_back}


def _op_set_scratch_disks(env, op):
    given = [k for k, _ in SCRATCH if op.get(k) is not None]
    if not given:
        raise fp.Coded("BAD_PARAMS", "give at least one of " + ", ".join(k for k, _ in SCRATCH))
    host = {}
    for k in given:
        v = fp._ops_name(op[k], k)
        host[k] = FOLDERS.get(v, v)
    for k in given:
        if op[k] in FOLDERS:
            continue
        _need_files(f"{k}: it cannot check that the folder exists")
        if _kind(host[k]) != "folder":
            raise fp.Coded("NOT_FOUND", f'{k}: the folder "{host[k]}" does not exist. Nothing was changed.')
    now = _scratch()
    before = {k: _show(now[k]) for k in given}

    def apply():
        stored = fp.STATE.setdefault("project_scratch", {})
        for k in given:
            if op[k] not in FOLDERS and fp.STATE.get("project_scratchPathsIgnored"):
                continue
            stored[k] = host[k]

    def read_back():
        got = _scratch()
        values = {k: _show(got[k]) for k in given}
        ignored = [k for k in given if not (got[k] == host[k] if op[k] in FOLDERS else _same(got[k], host[k]))]
        return {"values": values, "ignored": ignored}, not ignored

    return {"target": {"project": fp.project_name()}, "keys": [("project:settings", "scratchDisks")],
            "before": before, "after": {k: op[k] for k in given}, "apply": apply, "read_back": read_back}


def _op_create(env, op):
    _need_files("it creates nothing")
    path = fp._ops_name(op["path"], "path")
    kind = _kind(path)
    if kind is not None:
        raise fp.Coded("PRECONDITION_FAILED", f'"{path}" exists already (a {kind}): project.create makes a new file only. '
                                              "Nothing was created.")
    _need_folder_for(path, "path")
    want_open = op.get("open") is True
    every = _open_list()
    prev = next((e for e in every if e["isActive"]), None)
    state = {"ran": False, "activeChangedByPremiere": None, "activeRestored": None, "broughtForward": None}

    def apply():
        used = {e["guid"] for e in _open_list()}
        guid = next(g for g in (f"fake-project-new-{n}" for n in range(1, 10000)) if g not in used)
        _others().append({"name": os.path.basename(path.replace("\\", "/")), "path": path, "guid": guid})
        state.update(ran=True, activeChangedByPremiere=False)
        if want_open:
            _activate(guid)
            state["broughtForward"] = True

    def read_back():
        now = _open_list()
        hit = next((e for e in now if _same(e["path"], path)), None)
        act = next((e for e in now if e["isActive"]), None)
        rb = dict({"created": hit, "active": act, "fileWritten": os.path.isfile(path)}, **state)
        ok_active = (act is not None and _same(act["path"], path)) if want_open else \
            (prev is None or (act is not None and act["guid"] == prev["guid"]))
        return rb, hit is not None and ok_active

    return {"target": {"path": path, "open": want_open}, "keys": [(f"project:file:{_norm(path)}", "create")],
            "before": {"openProjects": len(every), "active": prev["name"] if prev else None},
            "after": {"created": path, "active": "the new project" if want_open else (prev["name"] if prev else None)},
            "apply": apply, "read_back": read_back}


def _op_save_as(env, op):
    _need_files("it saves nothing")
    t = _target(op.get("project"), "project")
    path = fp._ops_name(op["path"], "path")
    if _same(path, t["path"]):
        raise fp.Coded("BAD_PARAMS", "path is the project's own file: save_project saves it there")
    other = next((e for e in _open_list() if _same(e["path"], path)), None)
    if other:
        raise fp.Coded("PRECONDITION_FAILED", f'"{path}" is the file of the open project "{other["name"]}": never saved '
                                              "over. Nothing was saved.")
    kind = _kind(path)
    if kind == "folder":
        raise fp.Coded("PRECONDITION_FAILED", f'"{path}" is a folder. Nothing was saved.')
    if kind == "file" and op.get("overwrite") is not True:
        raise fp.Coded("PRECONDITION_FAILED", f'"{path}" exists already: pass overwrite: true to replace it. Nothing was '
                                              "saved.")
    _need_folder_for(path, "path")

    def apply():
        name = os.path.basename(path.replace("\\", "/"))
        if t["isActive"]:
            fp.STATE["project"].update(path=path, name=name)
        else:
            rec = next(o for o in _others() if o["guid"] == t["guid"])
            rec.update(path=path, name=name)

    def read_back():
        again = _find_open(t["guid"])
        return {"project": again, "previousPath": t["path"], "fileWritten": os.path.isfile(path)}, \
            again is not None and _same(again["path"], path)

    return {"target": dict(t), "keys": [(f"project:{t['guid']}", "file")],
            "before": {"path": t["path"], "fileExists": kind == "file"}, "after": {"path": path},
            "apply": apply, "read_back": read_back}


def _op_close(env, op):
    t = _target(op["project"], "project")
    every = _open_list()
    if len(every) <= 1:
        raise fp.Coded("PRECONDITION_FAILED", f'"{t["name"]}" is the only open project: it is not closed. Nothing was '
                                              "closed.")
    if t["isActive"] and op.get("allowActive") is not True:
        raise fp.Coded("PRECONDITION_FAILED", f'"{t["name"]}" is the active project: pass allowActive: true to close it. '
                                              "Nothing was closed.")
    options = {k: op.get(k) is True for k in CLOSE_OPTIONS}
    active = next((e for e in every if e["isActive"]), None)
    saved = {"v": None}

    def apply():
        if op.get("save") is True:
            saved["v"] = True
            # Project#save writes the file: a project made by project.create (in a folder that exists) gets a stand-in
            if t["path"] and _kind(_parent(t["path"])) == "folder" and _kind(t["path"]) is None:
                with open(t["path"], "w", encoding="utf-8") as f:
                    f.write("fake panel: a project saved by project.close")
        fp.STATE.setdefault("project_closed", []).append({"path": t["path"], "saved": op.get("save") is True})
        if t["isActive"]:
            _activate(_others()[0]["guid"])
        fp.STATE["project_others"] = [o for o in _others() if o["guid"] != t["guid"]]

    def read_back():
        now = _open_list()
        gone = not any(e["guid"] == t["guid"] for e in now)
        act = next((e for e in now if e["isActive"]), None)
        return {"closed": gone, "saved": saved["v"], "open": len(now), "active": act}, gone

    return {"target": dict(t), "keys": [(f"project:{t['guid']}", "*")],
            "before": {"open": len(every), "active": active["name"] if active else None},
            "after": dict({"closed": True, "saved": op.get("save") is True}, **options),
            "apply": apply, "read_back": read_back}


OPEN_FLAGS = ("showConvertProjectDialog", "showLocateFileDialog", "showWarningDialog", "showResolveFontsDialog",
              "addToMRUList")


def _op_open(env, op):
    _need_files("it opens nothing")
    path = fp._ops_name(op["path"], "path")
    if _kind(path) != "file":
        raise fp.Coded("NOT_FOUND", f'path: the file "{path}" does not exist. Nothing was opened.')
    if not path.lower().endswith(".prproj"):
        raise fp.Coded("BAD_PARAMS", f'path: "{path}" is not a Premiere project (Project.isProject false)')
    every = _open_list()
    if any(_same(e["path"], path) for e in every):
        raise fp.Coded("PRECONDITION_FAILED", f'"{path}" is open already (project.open_list). Nothing was opened.')
    keep = op.get("keepActive") is not False
    prev = next((e for e in every if e["isActive"]), None)
    state = {"ran": False, "returned": None, "options": None, "activeChangedByPremiere": None, "activeRestored": None}

    def apply():
        used = {e["guid"] for e in _open_list()}
        guid = next(g for g in (f"fake-project-opened-{n}" for n in range(1, 10000)) if g not in used)
        _others().append({"name": os.path.basename(path.replace("\\", "/")), "path": path, "guid": guid})
        state.update(ran=True, returned="object", options={k: False for k in OPEN_FLAGS}, activeChangedByPremiere=False)
        if not keep:
            _activate(guid)

    def read_back():
        now = _open_list()
        hit = next((e for e in now if _same(e["path"], path)), None)
        act = next((e for e in now if e["isActive"]), None)
        want = (prev is None or (act is not None and act["guid"] == prev["guid"])) if keep else             (act is not None and _same(act["path"], path))
        return dict({"opened": hit, "active": act}, **state), hit is not None and want

    return {"target": {"path": path, "keepActive": keep}, "keys": [(f"project:file:{_norm(path)}", "open")],
            "before": {"openProjects": len(every), "active": prev["name"] if prev else None},
            "after": {"opened": path, "active": prev["name"] if keep and prev else "the opened project"},
            "apply": apply, "read_back": read_back}


# ---------------------------------------------------------------- reads

def _row(name, api, value, label=None):
    r = {"name": name, "api": api, "status": "ok", "value": value}
    if label is not None:
        r["label"] = label
    return r


def _q_open_list(p):
    fp.require_project()
    entries = _open_list()
    return {"what": "project.open_list", "count": len(entries), "entries": entries}


def _q_color_settings(p):
    fp.require_project()
    entries = [_row("graphicsWhiteLuminance", "ProjectColorSettings#getGraphicsWhiteLuminance", 100),
               _row("supportedGraphicsWhiteLuminances", "ProjectColorSettings#getSupportedGraphicsWhiteLuminances",
                    [100, 203, 300])]
    return {"what": "project.color_settings", "count": len(entries), "entries": entries}


def _q_views(p):
    fp.require_project()
    view = _active_view()
    by_path = {fp._join_bin(i["bin"], i["name"]): i for i in fp.STATE["items"]}
    selection = [{"name": by_path[x]["name"], "kind": "clip", "path": x}
                 for x in fp.STATE.get("project_selection") or [] if x in by_path]
    entries = [{"viewId": "fake-view-1", "status": "ok",
                "project": {"name": view["name"], "path": view["path"], "guid": view["guid"]}, "isActive": True,
                "selection": selection, "selectionCount": len(selection)}]
    return {"what": "project.views", "count": len(entries), "entries": entries,
            "selection": {"status": "ok", "api": "ProjectUtils.getSelection -> ProjectItemSelection#getItems",
                          "items": copy.deepcopy(selection), "count": len(selection)}}


def _scratch_rows(prefix, api, values):
    out = []
    for name, constant in SCRATCH:
        v = values[name]
        label = next((n for n, c in FOLDERS.items() if c == v), None)
        out.append(_row(f"{prefix}.{name}", f"{api} -> ScratchDiskSettings#getScratchDiskPath({constant})", v, label))
    return out


def _q_settings(p):
    fp.require_project()
    view = _active_view()
    prod = fp.STATE.get("project_production")
    entries = [_row("isProject", "Project.isProject (the active project's path)", True),
               _row("getProject", "Project.getProject (the active project's guid)",
                    {"name": view["name"], "path": view["path"], "guid": view["guid"]}),
               _row("insertionBin", "Project#getInsertionBin", {"name": "", "isRoot": None}),  # the root bin (mocks: "")
               _row("getSequence", "Project#getSequence (the active sequence's guid)",
                    {"name": fp.STATE["sequence"]["name"], "guid": fp.STATE["sequence"].get("guid"), "sameAsActive": True}
                    if fp.STATE.get("sequence") else None),
               _row("production", "PRProduction.getActiveProduction",
                    dict({"found": True}, name=prod.get("name"), path=prod.get("path"), guid=None) if prod else None)]
    if prod:
        defaults = {k: FOLDERS["sameAsProject"] for k, _ in SCRATCH}
        entries += _scratch_rows("production.scratch", "PRProduction#getScratchDiskSettings", defaults)
    entries += _scratch_rows("project.scratch", "ProjectSettings.getScratchDiskSettings", _scratch())
    entries.append(_row("project.ingestEnabled", "ProjectSettings.getIngestSettings -> IngestSettings#getIsIngestEnabled",
                        bool(fp.STATE.get("project_ingest", False))))
    return {"what": "project.settings", "count": len(entries), "entries": copy.deepcopy(entries)}


OPS = {
    "item.new_adjustment_layer": ("project", _new_item_op("item.new_adjustment_layer"), False),
    "item.new_transparent_video": ("project", _new_item_op("item.new_transparent_video"), False),
    "item.new_color_matte": ("project", _new_item_op("item.new_color_matte"), False),
    "project.import_sequences": ("project", _op_import_sequences, True),
    "project.import_ae_comps": ("project", _op_import_ae_comps, True),
    "project.pause_growing": ("project", _op_pause_growing, True),
    "project.set_ingest": ("project", _op_set_ingest, False),
    "project.set_scratch_disks": ("project", _op_set_scratch_disks, False),
    "project.create": ("project", _op_create, True),
    "project.save_as": ("project", _op_save_as, True),
    "project.close": ("project", _op_close, True),
    "project.open": ("project", _op_open, True),
}
QUERIES = {
    "project.open_list": _q_open_list,
    "project.color_settings": _q_color_settings,
    "project.views": _q_views,
    "project.settings": _q_settings,
}
