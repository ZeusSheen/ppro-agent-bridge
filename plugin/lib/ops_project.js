/* ops_project.js: the project reads and ops of the whitelisted generic layer (see handlers_ops.js and ../../DEV_NOTES_0.8.md).
 *
 * Reads (read only; paths of files, never their contents): project.open_list (Project.getOpenProjects),
 * project.color_settings (Project#getColorSettings, every getter), project.views (ProjectUtils view ids, the project
 * and the Project panel selection of each view), project.settings (Project.isProject / getProject, the active
 * production and its scratch disks, the project's ingest and scratch disk settings).
 * Ops in the request's one transaction: item.new_adjustment_layer, item.new_transparent_video, item.new_color_matte
 * (ProjectActions), project.set_ingest, project.set_scratch_disks (ProjectSettings.createSet*Action).
 * Direct ops (after the transaction, not undo steps, listed under notUndoable): project.import_sequences,
 * project.import_ae_comps, project.pause_growing, project.create, project.save_as, project.close (removes).
 * Evidence: pending live (tests/live/cases/project.py).
 *
 * Measured live on 27.1 build 72 (api_smoke b72_new_items, 9 Dec 2026): ProjectActions.createAdjustmentLayer- /
 * createTransparentVideoProjectItemAction(project) and createColorMatteProjectItemAction(project, new ppro.Color)
 * build Actions; the new item is a ClipProjectItem with Premiere's own localised name ("调整图层") in the root bin:
 * no argument names it or picks its bin. Project.getOpenProjects() lists the open projects (1).
 * Documented only (Adobe's reference, our uxp_api_inventory), each argument list written once below so the live run
 * checks it in one place: importSequences(projectPath, sequenceGuids), importAEComps(aepPath, compNames, targetBin),
 * importAllAEComps(aepPath, targetBin), pauseGrowing(bool), createProject(path), saveAs(path),
 * close(CloseProjectOptions), Project.open(path, OpenProjectOptions) (only to bring an open project back to the front),
 * Project.isProject(path), Project.getProject(guid), ProjectUtils.getProjectViewIds() / getProjectFromViewId(id) /
 * getSelectionFromViewId(id), PRProduction.getActiveProduction(), ProjectSettings.getIngestSettings(project) /
 * createSetIngestSettingsAction(project, settings) / getScratchDiskSettings(project) /
 * createSetScratchDiskSettingsAction(project, settings), IngestSettings#setIngestEnabled(bool),
 * ScratchDiskSettings#setScratchDiskPath(type, value). NOT measured: the scale of ppro.Color's channels (0-1 assumed,
 * COLOR_SCALE), whether importSequences takes Guid objects or strings (Guid.fromString where it exists), whether a
 * scratch disk takes a folder path or only the two FOLDER_* constants.
 *
 * Not here: `name` / `bin` of the new items. The item exists only after the transaction commits, so renaming it
 * (ProjectItem#createSetNameAction) or moving it (FolderItem#createMoveItemAction, measured live) needs a second step
 * after the commit, which handlers_ops.js does not offer an op; both keys are refused UNSUPPORTED (nothing changed).
 * Opening a project with OpenProjectOptions belongs to the open_project command (handlers_read.js), not to an op.
 * AAFExportOptions belong to the export category.
 *
 * An op that names another open project finds it through Project.getOpenProjects (guid, path or name) and finds it
 * again by guid before it acts: objects fetched before a transaction may be invalid after it (27.1 b72).
 */
module.exports = function (deps, shared) {
  const ppro = deps.ppro;
  const core = deps.core;
  const projectLib = deps.projectLib;
  const uxp = deps.uxp || null;
  const BridgeError = core.BridgeError;
  const tryGet = core.tryGet;
  const tryGetSync = core.tryGetSync;
  const bad = shared.bad;

  const UNREADABLE = "unreadable";
  const GUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const COLOR_SCALE = 1;  // ppro.Color's channel for 100 %: 0-1 assumed, NOT measured (the one place to change it)
  const FRONT_READS_MS = [100, 200, 300, 400, 500, 500];  // re-reads of the active project after bringing one forward
  const MAX_EXTRA_GETTERS = 40;
  const ITEMS_KEY = ["project:items", "create"];  // one op that adds project items per request (the diff is its read-back)

  /* Scratch disk folder types: key -> ScratchDiskSettings constant (probe_api 27.1 b72: static getters). */
  const SCRATCH = [["capture", "FOLDERTYPE_CAPTURE"], ["videoPreview", "FOLDERTYPE_VIDEO_PREVIEW"],
    ["audioPreview", "FOLDERTYPE_AUDIO_PREVIEW"], ["autoSave", "FOLDERTYPE_AUTO_SAVE"],
    ["cclLibraries", "FOLDERTYPE_CCL_LIBRARIES"], ["capsuleMedia", "FOLDERTYPE_CAPSULE_MEDIA"]];
  // the two folder values (the constant's own spelling, "DOCUMNETS", is Adobe's)
  const SCRATCH_FOLDERS = [["sameAsProject", "FOLDER_SAME_AS_PROJECT"], ["myDocuments", "FOLDER_MY_DOCUMNETS"]];
  // ProjectColorSettings getters Adobe documents; any other getter the object has is read too (status as found)
  const COLOR_GETTERS = ["getGraphicsWhiteLuminance", "getSupportedGraphicsWhiteLuminances"];
  // CloseProjectOptions: op key -> setter (every one set, false unless asked)
  const CLOSE_OPTIONS = [["promptIfDirty", "setPromptIfDirty"], ["saveWorkspace", "setSaveWorkspace"],
    ["showCancelButton", "setShowCancelButton"], ["isAppBeingPreparedToQuit", "setIsAppBeingPreparedToQuit"]];
  // OpenProjectOptions setters, all false, when a project is brought back to the front (no dialog, no recent-list entry)
  const OPEN_QUIET = ["setShowConvertProjectDialog", "setShowLocateFileDialog", "setShowWarningDialog",
    "setShowResolveFontsDialog", "setAddToMRUList"];
  // what those setters set, as the options object's accessors read it back (probe_api b72: {get} accessors)
  const OPEN_FLAGS = ["showConvertProjectDialog", "showLocateFileDialog", "showWarningDialog", "showResolveFontsDialog",
    "addToMRUList"];
  // the new-item ops: their ProjectActions method (a fixed map: no method name comes from the request)
  const NEW_ITEMS = {
    "item.new_adjustment_layer": { method: "createAdjustmentLayerProjectItemAction", kind: "adjustment layer", color: false },
    "item.new_transparent_video": { method: "createTransparentVideoProjectItemAction", kind: "transparent video", color: false },
    "item.new_color_matte": { method: "createColorMatteProjectItemAction", kind: "colour matte", color: true },
  };

  /* ---------- values ---------- */

  const isPrimitive = (x) => x !== null && ["number", "string", "boolean"].indexOf(typeof x) >= 0;

  /* A getter's value as plain data: a primitive as is, an array item by item, a host object's value, its String()
     when it says something, else UNREADABLE. */
  function plain(v) {
    if (v === null || v === undefined) return null;
    if (isPrimitive(v)) return v;
    if (Array.isArray(v)) return v.map(plain);
    if (typeof v !== "object") return UNREADABLE;
    const value = tryGetSync(() => v.value);
    if (isPrimitive(value)) return value;
    const s = tryGetSync(() => String(v));
    return typeof s === "string" && s !== "" && s.indexOf("[object") !== 0 ? s : UNREADABLE;
  }

  const str = (v) => (v === null || v === undefined ? null : String(v));
  const projectView = (p) => (p ? { name: tryGetSync(() => p.name), path: str(tryGetSync(() => p.path)), guid: core.readGuid(p) } : null);
  const rowName = (m) => m.replace(/^get/, "").replace(/^./, (c) => c.toLowerCase());

  /* One getter as a reply row: {name, api, status (ok / absent / unreadable / threw), value, label?, error?}. */
  async function readRow(name, api, obj, method, convert, labels) {
    if (!obj || !core.isFn(obj, method)) return { name, api, status: "absent", value: null };
    try {
      const value = (convert || plain)(await obj[method]());
      if (value === UNREADABLE) return { name, api, status: UNREADABLE, value: null };
      const row = { name, api, status: "ok", value };
      const label = labels ? labels(value) : undefined;
      if (label !== undefined) row.label = label;
      return row;
    } catch (e) {
      return { name, api, status: "threw", value: null, error: core.errorMessage(e) };
    }
  }

  const sdConstant = (c) => tryGetSync(() => ppro.ScratchDiskSettings[c]);
  const hasConstant = (c) => { const x = sdConstant(c); return x !== null && x !== undefined; };
  /* The scratch folder name (sameAsProject / myDocuments) a value stands for, or undefined (a path). */
  function folderLabel(v) {
    if (v === null || v === undefined) return undefined;
    const hit = SCRATCH_FOLDERS.find(([, c]) => hasConstant(c) && String(sdConstant(c)) === String(v));
    return hit ? hit[0] : undefined;
  }

  /* A colour as asked: [r, g, b] / [r, g, b, a] in 0-1, or "#RRGGBB" / "#RRGGBBAA" -> [r, g, b, a] in 0-1. */
  function parseColor(v) {
    if (Array.isArray(v)) {
      if ((v.length !== 3 && v.length !== 4) || !v.every((x) => typeof x === "number" && x >= 0 && x <= 1)) {
        throw bad("color: give [r, g, b] or [r, g, b, a], each 0-1, or a hex colour \"#RRGGBB\"");
      }
      return v.length === 3 ? v.concat([1]) : v.slice();
    }
    const m = typeof v === "string" ? /^#?([0-9a-f]{6}|[0-9a-f]{8})$/i.exec(v.trim()) : null;
    if (!m) throw bad("color: give [r, g, b] or [r, g, b, a], each 0-1, or a hex colour \"#RRGGBB\" / \"#RRGGBBAA\"");
    const hex = m[1].length === 6 ? m[1] + "ff" : m[1];
    return [0, 2, 4, 6].map((i) => Math.round((parseInt(hex.slice(i, i + 2), 16) / 255) * 10000) / 10000);
  }

  /* A ppro.Color with those channels (inside build: synchronous). */
  function makeColor(rgba) {
    const c = new ppro.Color();
    ["red", "green", "blue", "alpha"].forEach((k, i) => { c[k] = rgba[i] * COLOR_SCALE; });
    return c;
  }

  /* ---------- files (uxp.storage.localFileSystem, when the ops deps carry uxp) ---------- */

  const normPath = (p) => String(p || "").replace(/^\\\\\?\\/, "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  const samePath = (a, b) => normPath(a) !== "" && normPath(a) === normPath(b);
  const parentOf = (p) => String(p).replace(/[\\/]+$/, "").replace(/[\\/][^\\/]*$/, "");

  function fileUrls(p) {
    const fwd = String(p).replace(/\\/g, "/");
    const url = "file:" + (fwd.charAt(0) === "/" ? fwd : "/" + fwd);
    const encoded = encodeURI(url);
    return encoded === url ? [url] : [url, encoded];
  }

  const fileSystem = () => (uxp && uxp.storage ? uxp.storage.localFileSystem : null);
  const canCheckFiles = () => core.isFn(fileSystem(), "getEntryWithUrl");

  /* "file" / "folder" / null (nothing there); undefined: this panel cannot tell. */
  async function entryKind(p) {
    if (!canCheckFiles()) return undefined;
    const lfs = fileSystem();
    for (const url of fileUrls(p)) {
      try {
        const entry = await lfs.getEntryWithUrl(url);
        if (entry) return entry.isFile === true ? "file" : "folder";
      } catch (e) { /* the next spelling; none found: nothing there */ }
    }
    return null;
  }

  function needFiles(what) {
    if (!canCheckFiles()) {
      throw new BridgeError("UNSUPPORTED", `This panel cannot check files (no file access in the ops modules), so ${what}. ` +
        "Nothing was changed.");
    }
  }

  async function needFile(p, param) {
    if ((await entryKind(p)) !== "file") throw new BridgeError("NOT_FOUND", `${param}: the file "${p}" does not exist. Nothing was changed.`);
  }

  async function needFolderFor(p, param) {
    if ((await entryKind(parentOf(p))) !== "folder") {
      throw new BridgeError("NOT_FOUND", `${param}: the folder of "${p}" does not exist. Nothing was changed.`);
    }
  }

  /* ---------- projects ---------- */

  async function activeProject() {
    const P = ppro.Project;
    return P && core.isFn(P, "getActiveProject") ? tryGet(() => P.getActiveProject()) : null;
  }

  /* The open projects now: [{project, name, path, guid, isActive}], or null where getOpenProjects is missing. */
  async function openProjects() {
    const P = ppro.Project;
    if (!P || !core.isFn(P, "getOpenProjects")) return null;
    let list;
    try {
      list = Array.from((await P.getOpenProjects()) || []);
    } catch (e) {
      throw new BridgeError("INTERNAL", `[read] Project.getOpenProjects failed: ${core.errorMessage(e)}`);
    }
    const act = await activeProject();
    const ag = act ? core.readGuid(act) : null;
    return list.map((p) => {
      const v = projectView(p);
      return Object.assign({ project: p }, v, { isActive: ag !== null && v.guid === ag });
    });
  }

  async function requireOpenList() {
    const list = await openProjects();
    if (list === null) throw new BridgeError("UNSUPPORTED", "Project.getOpenProjects is not available on this Premiere build.");
    return list;
  }

  const briefProject = (e) => (e ? { name: e.name, path: e.path, guid: e.guid, isActive: e.isActive } : null);

  /* The open project `ref` names (its guid, its path, else its name with or without .prproj); the active one when
     ref is absent. Refused: none, several, a guid this build cannot read (it could not be found again). */
  async function projectTarget(ref, param) {
    const list = await requireOpenList();
    let hit;
    if (ref === undefined || ref === null) {
      hit = list.find((e) => e.isActive);
      if (!hit) throw new BridgeError("NOT_FOUND", "No open project is the active one.");
    } else {
      shared.requireName(ref, param);
      let hits = list.filter((e) => e.guid !== null && e.guid === ref);
      if (!hits.length) hits = list.filter((e) => samePath(e.path, ref));
      if (!hits.length) hits = list.filter((e) => e.name === ref || e.name === `${ref}.prproj`);
      if (!hits.length) {
        throw new BridgeError("NOT_FOUND", `No open project "${ref}" (guid, path or name).`, { data: { open: list.map(briefProject) } });
      }
      if (hits.length > 1) {
        throw new BridgeError("AMBIGUOUS", `${hits.length} open projects match "${ref}": give its path or guid.`,
          { data: { open: hits.map(briefProject) } });
      }
      hit = hits[0];
    }
    if (!hit.guid) {
      throw new BridgeError("UNSUPPORTED", `The guid of project "${hit.name}" is unreadable on this build, so it could not ` +
        "be found again; nothing was changed.");
    }
    return hit;
  }

  async function refetchProject(guid) {
    return ((await openProjects()) || []).find((e) => e.guid === guid) || null;
  }

  async function refetchProjectOrThrow(t) {
    const e = await refetchProject(t.guid);
    if (!e) throw new BridgeError("NOT_FOUND", `Project "${t.name}" is no longer open.`);
    return e;
  }

  /* Bring an open project to the front (Project.open with every dialog off: it is open already, so nothing is read
     from disk), then read the active project for up to ~2 s. -> true when it is the active one. */
  async function bringToFront(path) {
    let options;
    if (typeof ppro.OpenProjectOptions === "function") {
      options = new ppro.OpenProjectOptions();
      for (const set of OPEN_QUIET) if (core.isFn(options, set)) options = (await options[set](false)) || options;
    }
    await ppro.Project.open(path, options);
    for (const ms of [0].concat(FRONT_READS_MS)) {
      if (ms) await core.sleep(ms);
      const now = projectView(await activeProject());
      if (now && samePath(now.path, path)) return true;
    }
    return false;
  }

  /* ---------- sequences and project items of the active project ---------- */

  async function sequenceList(project) {
    if (!core.isFn(project, "getSequences")) {
      throw new BridgeError("UNSUPPORTED", "This Premiere build cannot list the project's sequences over UXP (Project#getSequences).");
    }
    let list;
    try {
      list = (await project.getSequences()) || [];
    } catch (e) {
      throw new BridgeError("INTERNAL", `[read] could not list the project's sequences: ${core.errorMessage(e)}`);
    }
    return Array.from(list).map((s) => ({ seq: s, name: tryGetSync(() => s.name), guid: core.readGuid(s) }));
  }

  async function activeSequence(project) {
    const a = await tryGet(() => project.getActiveSequence());
    return a ? { seq: a, name: tryGetSync(() => a.name), guid: core.readGuid(a) } : null;
  }

  /* After a call that may have switched the active sequence: put `prev` back. */
  async function keepActiveSequence(project, prev) {
    const now = await activeSequence(project);
    const changed = !!prev && (!now || now.guid !== prev.guid);
    const out = { activeSequence: now ? now.name : null, activeChangedByPremiere: changed, activeRestored: null };
    if (!changed) return out;
    const back = (await sequenceList(project)).find((e) => e.guid === prev.guid);
    if (back && core.isFn(project, "setActiveSequence")) await tryGet(() => project.setActiveSequence(back.seq));
    let after = await activeSequence(project);
    for (const ms of FRONT_READS_MS.slice(0, 4)) {
      if (after && after.guid === prev.guid) break;
      await core.sleep(ms);
      after = await activeSequence(project);
    }
    out.activeRestored = !!after && after.guid === prev.guid;
    out.activeSequence = after ? after.name : null;
    return out;
  }

  /* Every bin and clip item of the project now: [{key, path, name, kind, bin}] (key: the item's id, else kind + path). */
  async function treeKeys(project) {
    const out = [];
    for (const e of await projectLib.walkTree(project)) {
      const id = core.isFn(e.item, "getId") ? await tryGet(() => e.item.getId()) : null;
      out.push({ key: id !== null && id !== "" ? `id:${id}` : `${e.kind}:${e.path}`, path: e.path, name: e.name,
        kind: e.kind, bin: e.binPath });
    }
    return out;
  }

  /* The entries of `after` that `before` did not have (a multiset difference by key). */
  function freshOnes(before, after) {
    const left = new Map();
    for (const b of before) left.set(b.key, (left.get(b.key) || 0) + 1);
    const out = [];
    for (const a of after) {
      const n = left.get(a.key) || 0;
      if (n > 0) left.set(a.key, n - 1);
      else out.push(a);
    }
    return out;
  }

  const briefItem = (e) => ({ path: e.path, name: e.name, kind: e.kind, bin: e.bin });
  const returnedView = (r) => (isPrimitive(r) ? r : r ? "object" : null);

  /* ---------- the ops ---------- */

  function newItemOp(opName) {
    const spec = NEW_ITEMS[opName];
    return {
      needs: "project",
      async plan(env, op) {
        for (const k of ["name", "bin"]) {
          if (op[k] !== undefined && op[k] !== null) {
            throw new BridgeError("UNSUPPORTED", `${k}: the new item exists only after the transaction commits, and naming ` +
              "or moving it needs a step after that, which apply_ops does not offer yet; Premiere puts it in the root bin " +
              "under its own name (readBack.created). Nothing was changed.");
          }
        }
        const PA = ppro.ProjectActions;
        if (!PA || !core.isFn(PA, spec.method)) {
          throw new BridgeError("UNSUPPORTED", `ProjectActions.${spec.method} is not available on this Premiere build.`);
        }
        const rgba = spec.color ? parseColor(op.color) : null;
        if (spec.color && typeof ppro.Color !== "function") throw new BridgeError("UNSUPPORTED", "ppro.Color is not available on this Premiere build.");
        const project = env.project;
        const before = await treeKeys(project);
        return {
          target: { kind: spec.kind }, keys: [ITEMS_KEY], before: { items: before.length },
          after: Object.assign({ created: spec.kind, bin: "" }, rgba ? { color: rgba } : {}),
          // measured (27.1 b72): (project) / (project, Color)
          build: () => (spec.color ? PA[spec.method](project, makeColor(rgba)) : PA[spec.method](project)),
          async readBack() {
            const fresh = freshOnes(before, await treeKeys(project));
            const one = fresh.length === 1 ? fresh[0] : null;
            return { readBack: { created: one ? briefItem(one) : null, newItems: fresh.map((e) => e.path) },
              verified: !!one && one.kind === "clip" };
          },
        };
      },
    };
  }

  const OPS = {
    "item.new_adjustment_layer": newItemOp("item.new_adjustment_layer"),
    "item.new_transparent_video": newItemOp("item.new_transparent_video"),
    "item.new_color_matte": newItemOp("item.new_color_matte"),

    "project.import_sequences": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const project = env.project;
        if (!core.isFn(project, "importSequences")) throw new BridgeError("UNSUPPORTED", "Project#importSequences is not available on this Premiere build.");
        needFiles("it imports nothing");
        const path = shared.requireName(op.projectPath, "projectPath");
        if (samePath(path, tryGetSync(() => project.path))) {
          throw new BridgeError("PRECONDITION_FAILED", "projectPath is the active project's own file: clone_sequence copies a " +
            "sequence within the project. Nothing was imported.");
        }
        const refs = op.sequences;
        for (const r of refs) shared.requireName(r, "sequences[]");
        if (new Set(refs).size !== refs.length) throw bad("sequences: each sequence once");
        await needFile(path, "projectPath");
        if (ppro.Project && core.isFn(ppro.Project, "isProject") && (await tryGet(() => ppro.Project.isProject(path))) === false) {
          throw new BridgeError("PRECONDITION_FAILED", `Premiere says "${path}" is not a Premiere project (Project.isProject). Nothing was imported.`);
        }
        // names are looked up only in a project that is open in this Premiere already (nothing is opened to look)
        const names = refs.filter((r) => !GUID_RE.test(r));
        let source = [];
        if (names.length) {
          const open = ((await openProjects()) || []).find((e) => samePath(e.path, path));
          if (!open) {
            throw bad(`sequences: ${names.map((n) => `"${n}"`).join(", ")} ${names.length === 1 ? "is" : "are"} not a guid; ` +
              "names are looked up only in a project open in this Premiere. Pass the sequences' guids (list_sequences in " +
              "that project).");
          }
          source = await sequenceList(open.project);
        }
        const guids = refs.map((r) => {
          if (GUID_RE.test(r)) return r;
          const hits = source.filter((e) => e.name === r);
          if (!hits.length) throw new BridgeError("NOT_FOUND", `No sequence "${r}" in ${path}.`);
          if (hits.length > 1) throw new BridgeError("AMBIGUOUS", `${hits.length} sequences are named "${r}" in ${path}: pass its guid.`);
          return hits[0].guid;
        });
        const beforeSeqs = await sequenceList(project);
        const beforeItems = await treeKeys(project);
        let returned;
        let active = null;
        return {
          target: { projectPath: path, sequences: guids }, keys: [ITEMS_KEY],
          before: { sequences: beforeSeqs.length, items: beforeItems.length }, after: { imported: guids.length },
          async run() {
            const prev = await activeSequence(project);
            const ids = guids.map((g) => (ppro.Guid && core.isFn(ppro.Guid, "fromString") ? tryGetSync(() => ppro.Guid.fromString(g)) || g : g));
            // importSequences(projectPath, sequenceGuids)
            returned = await project.importSequences(path, ids);
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", "Project#importSequences returned false.");
            active = await keepActiveSequence(project, prev);
          },
          async readBack() {
            const now = await sequenceList(project);
            const fresh = now.filter((e) => !beforeSeqs.some((b) => b.guid === e.guid)).map((e) => ({ sequence: e.name, guid: e.guid }));
            const counts = {};
            for (const e of now) counts[e.guid] = (counts[e.guid] || 0) + 1;
            const sharedGuids = Object.keys(counts).filter((g) => counts[g] > 1);
            const items = freshOnes(beforeItems, await treeKeys(project));
            const rb = Object.assign({ returned: returnedView(returned), newSequences: fresh,
              sequenceCount: { before: beforeSeqs.length, after: now.length }, sharedGuids,
              newItems: items.map((e) => e.path) }, active || {});
            return { readBack: rb, verified: fresh.length === guids.length && now.length - beforeSeqs.length === guids.length
              && !sharedGuids.length && !(active && active.activeChangedByPremiere && active.activeRestored !== true) };
          },
        };
      },
    },

    "project.import_ae_comps": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const project = env.project;
        const comps = Array.isArray(op.comps) ? op.comps : null;
        const method = comps ? "importAEComps" : "importAllAEComps";
        if (!core.isFn(project, method)) throw new BridgeError("UNSUPPORTED", `Project#${method} is not available on this Premiere build.`);
        needFiles("it imports nothing");
        const path = shared.requireName(op.aepPath, "aepPath");
        if (comps) {
          for (const c of comps) shared.requireName(c, "comps[]");
          if (new Set(comps).size !== comps.length) throw bad("comps: each composition once");
        }
        const binPath = shared.trimPath(op.bin);
        await shared.binAt(project, binPath);
        if (ppro.Utils && core.isFn(ppro.Utils, "isAEInstalled") && (await tryGet(() => ppro.Utils.isAEInstalled())) === false) {
          throw new BridgeError("PRECONDITION_FAILED", "After Effects is not installed (Utils.isAEInstalled): Dynamic Link cannot " +
            "import its compositions. Nothing was imported.");
        }
        await needFile(path, "aepPath");
        const before = await treeKeys(project);
        let returned;
        return {
          target: { aepPath: path, comps: comps || "all", bin: binPath }, keys: [ITEMS_KEY],
          before: { items: before.length }, after: { imported: comps ? comps.length : "all", bin: binPath },
          async run() {
            const folder = await shared.binAt(project, binPath);
            // importAEComps(aepPath, compNames, targetBin) / importAllAEComps(aepPath, targetBin)
            returned = comps ? await project.importAEComps(path, comps, folder) : await project.importAllAEComps(path, folder);
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", `Project#${method} returned false.`);
          },
          async readBack() {
            const fresh = freshOnes(before, await treeKeys(project));
            const inBin = fresh.filter((e) => e.kind === "clip" && e.bin === binPath);
            return { readBack: { returned: returnedView(returned), newItems: fresh.map(briefItem) },
              verified: inBin.length >= (comps ? comps.length : 1) };
          },
        };
      },
    },

    "project.pause_growing": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const project = env.project;
        if (!core.isFn(project, "pauseGrowing")) throw new BridgeError("UNSUPPORTED", "Project#pauseGrowing is not available on this Premiere build.");
        let returned;
        return {
          target: { project: tryGetSync(() => project.name) }, keys: [["project:growing", "paused"]], after: { paused: op.pause },
          // pauseGrowing(bool)
          async run() { returned = await project.pauseGrowing(op.pause); },
          async readBack() {
            return { readBack: { returned: isPrimitive(returned) ? returned : null,
              note: "no getter reads the growing-file state back: verified is the call's own answer" }, verified: returned === true };
          },
        };
      },
    },

    "project.set_ingest": {
      needs: "project",
      async plan(env, op) {
        const PS = ppro.ProjectSettings;
        for (const m of ["getIngestSettings", "createSetIngestSettingsAction"]) {
          if (!PS || !core.isFn(PS, m)) throw new BridgeError("UNSUPPORTED", `ProjectSettings.${m} is not available on this Premiere build.`);
        }
        const project = env.project;
        let s;
        try { s = await PS.getIngestSettings(project); } catch (e) {
          throw new BridgeError("INTERNAL", `[read] ProjectSettings.getIngestSettings failed: ${core.errorMessage(e)}`);
        }
        for (const m of ["getIsIngestEnabled", "setIngestEnabled"]) {
          if (!core.isFn(s, m)) throw new BridgeError("UNSUPPORTED", `IngestSettings#${m} is not available on this Premiere build.`);
        }
        const before = plain(await tryGet(() => s.getIsIngestEnabled()));
        return {
          target: { project: tryGetSync(() => project.name) }, keys: [["project:settings", "ingest"]],
          before: { enabled: before }, after: { enabled: op.enabled },
          // the setter awaited before the Action is built (setters returned Promises on b72), never on a dry run: the
          // object may be Premiere's live one (ScratchDiskSettings was, live b72)
          async prepare() { await s.setIngestEnabled(op.enabled); },
          build: () => PS.createSetIngestSettingsAction(project, s),
          async readBack() {
            const fresh = await tryGet(() => PS.getIngestSettings(project));
            const got = fresh ? plain(await tryGet(() => fresh.getIsIngestEnabled())) : null;
            return { readBack: { enabled: got }, verified: got === op.enabled };
          },
        };
      },
    },

    "project.set_scratch_disks": {
      needs: "project",
      async plan(env, op) {
        const given = SCRATCH.filter(([k]) => op[k] !== undefined && op[k] !== null);
        if (!given.length) throw bad(`give at least one of ${SCRATCH.map(([k]) => k).join(", ")}`);
        const PS = ppro.ProjectSettings;
        for (const m of ["getScratchDiskSettings", "createSetScratchDiskSettingsAction"]) {
          if (!PS || !core.isFn(PS, m)) throw new BridgeError("UNSUPPORTED", `ProjectSettings.${m} is not available on this Premiere build.`);
        }
        const missing = given.map(([, c]) => c).filter((c) => !hasConstant(c));
        // what each setter gets: a FOLDER_* constant for sameAsProject / myDocuments, else the folder path as given
        const host = {};
        for (const [k] of given) {
          const v = shared.requireName(op[k], k);
          const named = SCRATCH_FOLDERS.find(([n]) => n === v);
          if (named && !hasConstant(named[1])) missing.push(named[1]);
          host[k] = named ? sdConstant(named[1]) : v;
        }
        if (missing.length) {
          throw new BridgeError("UNSUPPORTED", `ScratchDiskSettings.${missing.join(", ScratchDiskSettings.")} ${missing.length === 1 ? "is" : "are"} ` +
            "not available on this Premiere build; nothing was changed.");
        }
        for (const [k] of given) {
          if (folderLabel(host[k]) !== undefined) continue;
          needFiles(`${k}: it cannot check that the folder exists`);
          if ((await entryKind(host[k])) !== "folder") throw new BridgeError("NOT_FOUND", `${k}: the folder "${host[k]}" does not exist. Nothing was changed.`);
        }
        const project = env.project;
        let s;
        try { s = await PS.getScratchDiskSettings(project); } catch (e) {
          throw new BridgeError("INTERNAL", `[read] ProjectSettings.getScratchDiskSettings failed: ${core.errorMessage(e)}`);
        }
        for (const m of ["getScratchDiskPath", "setScratchDiskPath"]) {
          if (!core.isFn(s, m)) throw new BridgeError("UNSUPPORTED", `ScratchDiskSettings#${m} is not available on this Premiere build.`);
        }
        const show = (v) => (folderLabel(v) !== undefined ? folderLabel(v) : v);
        const before = {};
        for (const [k, c] of given) before[k] = show(plain(await tryGet(() => s.getScratchDiskPath(sdConstant(c)))));
        const after = {};
        for (const [k] of given) after[k] = op[k];
        return {
          target: { project: tryGetSync(() => project.name) }, keys: [["project:settings", "scratchDisks"]], before, after,
          // setScratchDiskPath(type, value), awaited before the Action is built, and only when the request really runs:
          // live b72 the object getScratchDiskSettings gave was the project's own (a dry run that called the setter
          // here, in plan(), changed the setting; uxp_live_20261209_project)
          async prepare() { for (const [k, c] of given) await s.setScratchDiskPath(sdConstant(c), host[k]); },
          build: () => PS.createSetScratchDiskSettingsAction(project, s),
          async readBack() {
            const fresh = await tryGet(() => PS.getScratchDiskSettings(project));
            const values = {};
            const ignored = [];
            for (const [k, c] of given) {
              const got = fresh ? plain(await tryGet(() => fresh.getScratchDiskPath(sdConstant(c)))) : null;
              values[k] = show(got);
              const ok = folderLabel(host[k]) !== undefined ? got !== null && String(got) === String(host[k]) : samePath(got, host[k]);
              if (!ok) ignored.push(k);
            }
            return { readBack: { values, ignored }, verified: !ignored.length };
          },
        };
      },
    },

    "project.create": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const P = ppro.Project;
        for (const m of ["createProject", "getOpenProjects", "getActiveProject", "open"]) {
          if (!P || !core.isFn(P, m)) throw new BridgeError("UNSUPPORTED", `Project.${m} is not available on this Premiere build.`);
        }
        needFiles("it creates nothing");
        const path = shared.requireName(op.path, "path");
        const kind = await entryKind(path);
        if (kind !== null) {
          throw new BridgeError("PRECONDITION_FAILED", `"${path}" exists already (a ${kind}): project.create makes a new file only. ` +
            "Nothing was created.");
        }
        await needFolderFor(path, "path");
        const open = op.open === true;
        const list = await requireOpenList();
        const prev = list.find((e) => e.isActive) || null;
        const state = { ran: false, activeChangedByPremiere: null, activeRestored: null, broughtForward: null };
        return {
          target: { path, open }, keys: [[`project:file:${normPath(path)}`, "create"]],
          before: { openProjects: list.length, active: prev ? prev.name : null },
          after: { created: path, active: open ? "the new project" : prev ? prev.name : null },
          async run() {
            const was = projectView(await activeProject());
            // createProject(path)
            const made = await P.createProject(path);
            if (made === false) throw new BridgeError("TRANSACTION_FAILED", "Project.createProject returned false.");
            state.ran = true;
            const now = projectView(await activeProject());
            state.activeChangedByPremiere = !!was && !(now && now.guid === was.guid);
            if (open && !(now && samePath(now.path, path))) state.broughtForward = await bringToFront(path);
            if (!open && state.activeChangedByPremiere) state.activeRestored = await bringToFront(was.path);
          },
          async readBack() {
            const now = (await openProjects()) || [];
            const hit = now.find((e) => samePath(e.path, path)) || null;
            const act = now.find((e) => e.isActive) || null;
            const fileKind = await entryKind(path);
            const rb = Object.assign({ created: briefProject(hit), active: briefProject(act),
              fileWritten: fileKind === undefined ? null : fileKind === "file" }, state);
            const wantActive = open ? !!act && samePath(act.path, path) : !prev || (!!act && act.guid === prev.guid);
            return { readBack: rb, verified: !!hit && wantActive };
          },
        };
      },
    },

    "project.save_as": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        needFiles("it saves nothing");
        const t = await projectTarget(op.project, "project");
        if (!core.isFn(t.project, "saveAs")) throw new BridgeError("UNSUPPORTED", "Project#saveAs is not available on this Premiere build.");
        const path = shared.requireName(op.path, "path");
        if (samePath(path, t.path)) throw bad("path is the project's own file: save_project saves it there");
        const open = await requireOpenList();
        const other = open.find((e) => samePath(e.path, path));
        if (other) {
          throw new BridgeError("PRECONDITION_FAILED", `"${path}" is the file of the open project "${other.name}": never saved over. ` +
            "Nothing was saved.");
        }
        const kind = await entryKind(path);
        if (kind === "folder") throw new BridgeError("PRECONDITION_FAILED", `"${path}" is a folder. Nothing was saved.`);
        if (kind === "file" && op.overwrite !== true) {
          throw new BridgeError("PRECONDITION_FAILED", `"${path}" exists already: pass overwrite: true to replace it. Nothing was saved.`);
        }
        await needFolderFor(path, "path");
        let returned;
        return {
          target: briefProject(t), keys: [[`project:${t.guid}`, "file"]],
          before: { path: t.path, fileExists: kind === "file" }, after: { path },
          async run() {
            const now = await refetchProjectOrThrow(t);
            // saveAs(path): Premiere then works on the new file
            returned = await now.project.saveAs(path);
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", "Project#saveAs returned false.");
          },
          async readBack() {
            const again = (await refetchProject(t.guid)) || ((await openProjects()) || []).find((e) => samePath(e.path, path)) || null;
            const fileKind = await entryKind(path);
            return { readBack: { project: briefProject(again), previousPath: t.path,
              fileWritten: fileKind === undefined ? null : fileKind === "file" }, verified: !!again && samePath(again.path, path) };
          },
        };
      },
    },

    "project.close": {
      needs: "project",
      removes: true,
      direct: true,
      async plan(env, op) {
        const t = await projectTarget(op.project, "project");
        if (!core.isFn(t.project, "close")) throw new BridgeError("UNSUPPORTED", "Project#close is not available on this Premiere build.");
        if (typeof ppro.CloseProjectOptions !== "function") {
          throw new BridgeError("UNSUPPORTED", "CloseProjectOptions is not available on this Premiere build (without it Premiere " +
            "would use its own defaults, a dialog among them). Nothing was closed.");
        }
        const probe = new ppro.CloseProjectOptions();
        const noSetter = CLOSE_OPTIONS.filter(([, set]) => !core.isFn(probe, set)).map(([, set]) => `CloseProjectOptions#${set}`);
        if (noSetter.length) throw new BridgeError("UNSUPPORTED", `${noSetter.join(", ")} not available on this Premiere build. Nothing was closed.`);
        const open = await requireOpenList();
        if (open.length <= 1) {
          throw new BridgeError("PRECONDITION_FAILED", `"${t.name}" is the only open project: it is not closed. Nothing was closed.`);
        }
        if (t.isActive && op.allowActive !== true) {
          throw new BridgeError("PRECONDITION_FAILED", `"${t.name}" is the active project: pass allowActive: true to close it. ` +
            "Nothing was closed.");
        }
        if (op.save === true && !core.isFn(t.project, "save")) throw new BridgeError("UNSUPPORTED", "Project#save is not available on this Premiere build.");
        const options = {};
        for (const [k] of CLOSE_OPTIONS) options[k] = op[k] === true;
        const active = open.find((e) => e.isActive) || null;
        let returned;
        let saved = null;
        return {
          target: briefProject(t), keys: [[`project:${t.guid}`, "*"]],
          before: { open: open.length, active: active ? active.name : null },
          after: Object.assign({ closed: true, saved: op.save === true }, options),
          async run() {
            const now = await refetchProjectOrThrow(t);
            if (op.save === true) {
              saved = await now.project.save();
              if (saved === false) throw new BridgeError("TRANSACTION_FAILED", `Project#save returned false for "${t.name}"; it was not closed.`);
            }
            let o = new ppro.CloseProjectOptions();
            for (const [k, set] of CLOSE_OPTIONS) o = (await o[set](options[k])) || o;
            // close(CloseProjectOptions)
            returned = await now.project.close(o);
            if (returned === false) throw new BridgeError("TRANSACTION_FAILED", `Project#close returned false for "${t.name}".`);
          },
          async readBack() {
            const now = (await openProjects()) || [];
            const gone = !now.some((e) => e.guid === t.guid);
            const act = now.find((e) => e.isActive) || null;
            return { readBack: { closed: gone, saved: isPrimitive(saved) ? saved : null, open: now.length,
              active: briefProject(act) }, verified: gone && returned !== false };
          },
        };
      },
    },

    /* fix-live-5: open a project file that is not open yet, every OpenProjectOptions dialog and the recent-list entry
       off (Project.open(path, OpenProjectOptions)); the project that was active is brought back to the front unless
       keepActive is false. Documented only (Adobe's typings), pending live (tests/live/cases/project.py). */
    "project.open": {
      needs: "project",
      direct: true,
      async plan(env, op) {
        const P = ppro.Project;
        for (const m of ["open", "getOpenProjects", "getActiveProject"]) {
          if (!P || !core.isFn(P, m)) throw new BridgeError("UNSUPPORTED", `Project.${m} is not available on this Premiere build.`);
        }
        if (typeof ppro.OpenProjectOptions !== "function") {
          throw new BridgeError("UNSUPPORTED", "OpenProjectOptions is not available on this Premiere build (without it Premiere " +
            "would use its own defaults, dialogs among them). Nothing was opened.");
        }
        const probe = new ppro.OpenProjectOptions();
        const noSetter = OPEN_QUIET.filter((set) => !core.isFn(probe, set)).map((set) => `OpenProjectOptions#${set}`);
        if (noSetter.length) throw new BridgeError("UNSUPPORTED", `${noSetter.join(", ")} not available on this Premiere build. Nothing was opened.`);
        needFiles("it opens nothing");
        const path = shared.requireName(op.path, "path");
        if ((await entryKind(path)) !== "file") throw new BridgeError("NOT_FOUND", `path: the file "${path}" does not exist. Nothing was opened.`);
        if (core.isFn(P, "isProject") && (await tryGet(() => P.isProject(path))) === false) {
          throw bad(`path: "${path}" is not a Premiere project (Project.isProject false)`);
        }
        const list = await requireOpenList();
        if (list.some((e) => samePath(e.path, path))) {
          throw new BridgeError("PRECONDITION_FAILED", `"${path}" is open already (project.open_list). Nothing was opened.`);
        }
        const keep = op.keepActive !== false;
        const prev = list.find((e) => e.isActive) || null;
        const state = { ran: false, returned: null, options: null, activeChangedByPremiere: null, activeRestored: null };
        return {
          target: { path, keepActive: keep }, keys: [[`project:file:${normPath(path)}`, "open"]],
          before: { openProjects: list.length, active: prev ? prev.name : null },
          after: { opened: path, active: keep && prev ? prev.name : "the opened project" },
          async run() {
            let o = new ppro.OpenProjectOptions();
            for (const set of OPEN_QUIET) o = (await o[set](false)) || o;
            // what the options read back (accessors: addToMRUList, showConvertProjectDialog, ...)
            const read = {};
            for (const k of OPEN_FLAGS) {
              const v = tryGetSync(() => o[k]);
              read[k] = typeof v === "boolean" ? v : null;
            }
            state.options = read;
            // open(path, OpenProjectOptions)
            const r = await P.open(path, o);
            state.ran = true;
            state.returned = r === undefined || r === null ? null : (isPrimitive(r) ? r : "object");
            if (r === false) throw new BridgeError("TRANSACTION_FAILED", `Project.open returned false for "${path}".`);
            let hit = null;
            for (const ms of [0].concat(FRONT_READS_MS)) {
              if (ms) await core.sleep(ms);
              hit = ((await openProjects()) || []).find((e) => samePath(e.path, path)) || null;
              if (hit) break;
            }
            const now = projectView(await activeProject());
            state.activeChangedByPremiere = !!prev && !(now && now.guid === prev.guid);
            if (keep && state.activeChangedByPremiere) state.activeRestored = await bringToFront(prev.path);
          },
          async readBack() {
            const now = (await openProjects()) || [];
            const hit = now.find((e) => samePath(e.path, path)) || null;
            const act = now.find((e) => e.isActive) || null;
            const rb = Object.assign({ opened: briefProject(hit), active: briefProject(act) }, state);
            const wantActive = keep ? !prev || (!!act && act.guid === prev.guid) : !!act && samePath(act.path, path);
            return { readBack: rb, verified: !!hit && wantActive };
          },
        };
      },
    },
  };

  /* ---------- the reads ---------- */

  /* The get / is / has methods of a host object (own and prototype chain, not Object's of any realm), sorted. */
  function gettersOf(obj) {
    const names = new Set();
    let o = obj;
    const isRoot = (x) => tryGetSync(() => Object.getPrototypeOf(x)) === null;  // Object.prototype, whichever realm
    for (let depth = 0; o && !isRoot(o) && depth < 5; depth++) {
      for (const n of tryGetSync(() => Object.getOwnPropertyNames(o), []) || []) {
        if (/^(get|is|has)[A-Z]\w*$/.test(n) && core.isFn(obj, n)) names.add(n);
      }
      o = tryGetSync(() => Object.getPrototypeOf(o));
    }
    return Array.from(names).sort();
  }

  /* The Project panel selection of one view: [{name, kind, path}] (path: the item's path in the active project's tree). */
  async function selectionOf(sel, ids) {
    const items = core.isFn(sel, "getItems") ? Array.from((await sel.getItems()) || []) : [];
    const out = [];
    for (const it of items) {
      const clip = tryGetSync(() => ppro.ClipProjectItem.cast(it));
      const folder = clip ? null : tryGetSync(() => ppro.FolderItem.cast(it));
      let kind = clip ? "clip" : folder ? "bin" : "other";
      if (clip && (await tryGet(() => clip.isSequence(), false)) === true) kind = "sequence";
      const id = core.isFn(it, "getId") ? await tryGet(() => it.getId()) : null;
      const hit = ids && id !== null ? ids.get(String(id)) : null;
      out.push({ name: tryGetSync(() => it.name), kind, path: hit ? hit.path : null });
    }
    return out;
  }

  const QUERIES = {
    "project.open_list": async (p, ctx) => {
      await core.requireProject(ctx);
      const entries = (await requireOpenList()).map(briefProject);
      return { what: "project.open_list", count: entries.length, entries };
    },

    "project.color_settings": async (p, ctx) => {
      const project = await core.requireProject(ctx);
      const one = (row) => ({ what: "project.color_settings", count: 1, entries: [row] });
      if (!core.isFn(project, "getColorSettings")) {
        return one({ name: "colorSettings", api: "Project#getColorSettings", status: "absent", value: null });
      }
      let cs;
      try {
        cs = await project.getColorSettings();
      } catch (e) {
        return one({ name: "colorSettings", api: "Project#getColorSettings", status: "threw", value: null, error: core.errorMessage(e) });
      }
      const entries = [];
      for (const m of COLOR_GETTERS) entries.push(await readRow(rowName(m), `ProjectColorSettings#${m}`, cs, m));
      // any other getter the object has (Adobe documents two): read with no arguments, as found
      for (const m of gettersOf(cs).filter((n) => COLOR_GETTERS.indexOf(n) < 0).slice(0, MAX_EXTRA_GETTERS)) {
        entries.push(await readRow(rowName(m), `ProjectColorSettings#${m} (found on the object)`, cs, m));
      }
      return { what: "project.color_settings", count: entries.length, entries };
    },

    "project.views": async (p, ctx) => {
      const project = await core.requireProject(ctx);
      const U = ppro.ProjectUtils;
      if (!U || !core.isFn(U, "getProjectViewIds")) throw new BridgeError("UNSUPPORTED", "ProjectUtils.getProjectViewIds is not available on this Premiere build.");
      let ids;
      try {
        ids = Array.from((await U.getProjectViewIds()) || []);
      } catch (e) {
        throw new BridgeError("INTERNAL", `[read] ProjectUtils.getProjectViewIds failed: ${core.errorMessage(e)}`);
      }
      const activeGuid = core.readGuid(project);
      let tree = null;
      const entries = [];
      for (const id of ids) {
        const e = { viewId: str(plain(id)), status: "ok", project: null, isActive: false, selection: [], selectionCount: 0 };
        try {
          const vp = core.isFn(U, "getProjectFromViewId") ? await U.getProjectFromViewId(id) : null;
          e.project = projectView(vp);
          e.isActive = !!e.project && e.project.guid !== null && e.project.guid === activeGuid;
          if (core.isFn(U, "getSelectionFromViewId")) {
            if (e.isActive && tree === null) {
              tree = new Map();
              for (const t of await projectLib.walkTree(project)) {
                const iid = core.isFn(t.item, "getId") ? await tryGet(() => t.item.getId()) : null;
                if (iid !== null && iid !== "") tree.set(String(iid), t);
              }
            }
            const sel = await U.getSelectionFromViewId(id);
            e.selection = sel ? await selectionOf(sel, e.isActive ? tree : null) : [];
            e.selectionCount = e.selection.length;
          } else {
            e.status = "absent";
          }
        } catch (err) {
          Object.assign(e, { status: "threw", error: core.errorMessage(err) });
        }
        entries.push(e);
      }
      // fix-live-5: the active project's Project panel selection through ProjectUtils.getSelection(project)
      // (ProjectItemSelection#getItems), next to each view's getSelectionFromViewId
      const out = { what: "project.views", count: entries.length, entries };
      if (core.isFn(U, "getSelection")) {
        try {
          if (tree === null) {
            tree = new Map();
            for (const t of await projectLib.walkTree(project)) {
              const iid = core.isFn(t.item, "getId") ? await tryGet(() => t.item.getId()) : null;
              if (iid !== null && iid !== "") tree.set(String(iid), t);
            }
          }
          const sel = await U.getSelection(project);
          const items = sel ? await selectionOf(sel, tree) : [];
          out.selection = { status: "ok", api: "ProjectUtils.getSelection -> ProjectItemSelection#getItems", items, count: items.length };
        } catch (err) {
          out.selection = { status: "threw", api: "ProjectUtils.getSelection", error: core.errorMessage(err) };
        }
      } else {
        out.selection = { status: "absent", api: "ProjectUtils.getSelection" };
      }
      return out;
    },

    "project.settings": async (p, ctx) => {
      const project = await core.requireProject(ctx);
      const P = ppro.Project;
      const path = str(tryGetSync(() => project.path));
      const entries = [];
      entries.push(await readRow("isProject", "Project.isProject (the active project's path)", { get: () => P.isProject(path) },
        P && core.isFn(P, "isProject") ? "get" : "none"));
      entries.push(await readRow("getProject", "Project.getProject (the active project's guid)",
        { get: () => P.getProject(tryGetSync(() => project.guid)) }, P && core.isFn(P, "getProject") ? "get" : "none", projectView));
      // fix-live-5: Project#getInsertionBin (the bin imports land in) and Project#getSequence(guid) of the active sequence
      entries.push(await readRow("insertionBin", "Project#getInsertionBin", project,
        core.isFn(project, "getInsertionBin") ? "getInsertionBin" : "none",
        (v) => (v ? { name: str(tryGetSync(() => v.name)), isRoot: null } : null)));
      const activeSeq = await tryGet(() => project.getActiveSequence());
      entries.push(await readRow("getSequence", "Project#getSequence (the active sequence's guid)",
        { get: () => project.getSequence(tryGetSync(() => activeSeq.guid)) },
        activeSeq && core.isFn(project, "getSequence") ? "get" : "none",
        (v) => (v ? { name: str(tryGetSync(() => v.name)), guid: core.readGuid(v), sameAsActive: core.readGuid(v) === core.readGuid(activeSeq) } : null)));
      const PR = ppro.PRProduction;
      const prodRow = await readRow("production", "PRProduction.getActiveProduction", { get: () => PR.getActiveProduction() },
        PR && core.isFn(PR, "getActiveProduction") ? "get" : "none", (v) => (v ? Object.assign({ found: true }, projectView(v)) : null));
      entries.push(prodRow);
      const scratchRows = async (prefix, api, getSettings) => {
        let s = null;
        let err = null;
        try { s = await getSettings(); } catch (e) { err = core.errorMessage(e); }
        for (const [name, constant] of SCRATCH) {
          const rowApi = `${api} -> ScratchDiskSettings#getScratchDiskPath(${constant})`;
          if (!hasConstant(constant)) { entries.push({ name: `${prefix}.${name}`, api: rowApi, status: "absent", value: null }); continue; }
          if (err !== null) { entries.push({ name: `${prefix}.${name}`, api: rowApi, status: "threw", value: null, error: err }); continue; }
          const type = sdConstant(constant);
          entries.push(await readRow(`${prefix}.${name}`, rowApi, { get: () => s.getScratchDiskPath(type) },
            s && core.isFn(s, "getScratchDiskPath") ? "get" : "none", plain, folderLabel));
        }
      };
      if (prodRow.status === "ok" && prodRow.value !== null) {
        const prod = await tryGet(() => PR.getActiveProduction());
        await scratchRows("production.scratch", "PRProduction#getScratchDiskSettings", () => prod.getScratchDiskSettings());
      }
      const PS = ppro.ProjectSettings;
      if (PS && core.isFn(PS, "getScratchDiskSettings")) {
        await scratchRows("project.scratch", "ProjectSettings.getScratchDiskSettings", () => PS.getScratchDiskSettings(project));
      } else {
        for (const [name] of SCRATCH) entries.push({ name: `project.scratch.${name}`, api: "ProjectSettings.getScratchDiskSettings", status: "absent", value: null });
      }
      let ingest = null;
      let ingestError = null;
      if (PS && core.isFn(PS, "getIngestSettings")) {
        try { ingest = await PS.getIngestSettings(project); } catch (e) { ingestError = core.errorMessage(e); }
      }
      const row = await readRow("project.ingestEnabled", "ProjectSettings.getIngestSettings -> IngestSettings#getIsIngestEnabled", ingest, "getIsIngestEnabled");
      if (ingestError !== null) Object.assign(row, { status: "threw", error: ingestError });
      entries.push(row);
      return { what: "project.settings", count: entries.length, entries };
    },
  };

  return { ops: OPS, queries: QUERIES };
};
