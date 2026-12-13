"""Coverage of After Effects' UXP API by plugin_ae (0.9): every (class, member) measured on a live After Effects is
either used by the plugin's code or left out with a reason.

    python scripts/ae_coverage.py            write tests/live/ae_coverage.json and print the totals
    python scripts/ae_coverage.py --check    write nothing; exit 1 when a member is neither used nor given a reason

The denominator is tests/live/ae_denominator_27.1x71.json: the members of live instances on After Effects (Beta) 27.1
build 71, measured by the 0.9 probe (870 pairs). A member counts as used when its name appears as a whole word in
plugin_ae/lib (the shared and generated files and the dev-only smoke module excluded): a call, a property read or a
key of a setter table. tests/live/ae_live.py is what shows the ops that use them work.
"""

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DENOMINATOR = REPO / "tests" / "live" / "ae_denominator_27.1x71.json"
OUT = REPO / "tests" / "live" / "ae_coverage.json"
SKIP = {"spec.js", "core.js", "pairing.js", "smoke_ae.js", "build.js", "devport.js"}

DIALOG = "opens a dialog (the bridge runs without one)"
LIFECYCLE = "starts, quits or replaces After Effects or its open project (never from an agent)"
CALLBACK = "a callback or event: a request is answered once, so nothing is left listening"
TEAM = "Team Projects (cloud collaboration): out of scope"
INTERNAL = "internal, debug or telemetry data (no use to an edit, may identify the user)"
PREFS = "changes After Effects' own settings or preferences (the bridge reads them, never writes)"
UI = "user-interface state of After Effects itself (theme, tooltips, annotation tools, windows)"
WATCH = "watch folders and render-engine mode: a render farm set-up, not an edit"
MENU = "menu commands by id: unchecked actions with no read-back"
AME = "reaches the user's Media Encoder queue (ae.render renders in After Effects)"
EQUIV = "an equivalent the plugin uses instead"
UNMEASURED = "signature undocumented in Adobe's public UXP reference and not measured: not offered yet"
BROKEN = "measured not to work over UXP on 27.1 b71"
PLAYBACK = "crashes After Effects 27.1 b71: within 2 s of stopPlayback, 5 times in 86 on a 12-layer comp (12-13 Dec 2026); preview by hand"
MATERIAL = "3D materials and parametric meshes (new in 27.x, unmeasured): not offered yet"
FONTADMIN = "font administration (lists, defaults, sync): changes or reads the user's font setup, not a document"

REASONS = {
    # Application
    "Application.newProject": LIFECYCLE, "Application.openFast": LIFECYCLE, "Application.openTemplate": LIFECYCLE,
    "Application.exitAfterLaunchAndEval": LIFECYCLE, "Application.exitCode": LIFECYCLE, "Application.setSavePreferencesOnQuit": LIFECYCLE,
    "Application.saveProjectOnCrash": PREFS, "Application.setExtensionPersistent": LIFECYCLE,
    "Application.addEventListener": CALLBACK, "Application.removeEventListener": CALLBACK, "Application.dispatchEvent": CALLBACK,
    "Application.cancelTask": CALLBACK, "Application.cancelTimeout": CALLBACK,
    "Application.newTeamProject": TEAM, "Application.openTeamProject": TEAM,
    "Application.getDebugDatabase": INTERNAL, "Application.setDebugDatabase": INTERNAL, "Application.hasDebugDatabaseValue": INTERNAL,
    "Application.removeDebugDatabaseEntry": INTERNAL, "Application.ccUserGuid": INTERNAL, "Application.getCCXUserJSONData": INTERNAL,
    "Application.isAnalyticsEnabled": INTERNAL, "Application.isStagingEnvironment": INTERNAL, "Application.internalEffects": INTERNAL,
    "Application.objectToJSON": INTERNAL, "Application.getenv": INTERNAL, "Application.log": INTERNAL,
    "Application.isBetaFeatureEnabled": INTERNAL,
    "Application.disableRendering": PREFS, "Application.disableScriptingProgressDialog": PREFS, "Application.reportErrorOnMissingFrame": PREFS,
    "Application.setMemoryUsageLimits": PREFS, "Application.setMultiFrameRenderingConfig": PREFS,
    "Application.annotationHasContent": UI, "Application.annotationToolEnabled": UI, "Application.annotationToolSelected": UI,
    "Application.setAnnotationBrush": UI, "Application.areToolTipsEnabled": UI, "Application.getAllowedAppThemes": UI,
    "Application.getAppTheme": UI, "Application.getUseReducedContrast": UI, "Application.themeColor": UI,
    "Application.watchFolder": WATCH, "Application.endWatchFolder": WATCH, "Application.pauseWatchFolder": WATCH,
    "Application.isWatchFolder": WATCH, "Application.isRenderEngine": WATCH,
    "Application.executeCommand": MENU, "Application.findMenuCommandId": MENU,
    "Application.injectPresetAnimation": UNMEASURED, "Application.parseSwatchFile": UNMEASURED,
    # Project
    "Project.importFileWithDialog": DIALOG, "Project.saveWithDialog": DIALOG, "Project.showWindow": UI,
    "Project.closeTeamProject": TEAM, "Project.convertTeamProjectToProject": TEAM, "Project.isAnyTeamProjectOpen": TEAM,
    "Project.isLoggedInToTeamProject": TEAM, "Project.isResolveCommandEnabled": TEAM, "Project.isShareCommandEnabled": TEAM,
    "Project.isSyncCommandEnabled": TEAM, "Project.isTeamProjectEnabled": TEAM, "Project.isTeamProjectOpen": TEAM,
    "Project.listTeamProjects": TEAM, "Project.newTeamProject": TEAM, "Project.openTeamProject": TEAM, "Project.resolveConflict": TEAM,
    "Project.shareTeamProject": TEAM, "Project.syncTeamProject": TEAM,
    "Project.telemetryGuid": INTERNAL, "Project.serializeToXML": UNMEASURED, "Project.placeAsset": UNMEASURED,
    "Project.createComp": EQUIV + " (ItemCollection#addComp)",
    "Project.generatedContentPath": PREFS, "Project.stockScratchDiskPath": PREFS,
    "Project.generatedContentUsedFallback": UNMEASURED, "Project.queryGeneratedContentLocationNoDialog": UNMEASURED,
    # comps, footage, layers
    "CompItem.exportAsMotionGraphicsTemplate": BROKEN + " (an empty folder, then false or Timeout: export templates by hand)",
    "CompItem.renderFrame": UNMEASURED, "CompItem.saveDraftFrameToPng": UNMEASURED + " (ae.frame uses saveFrameToPng)",
    "CompItem.openInEssentialGraphics": "withdrawn as a precaution: it opened a modal error dialog on 12 Dec, after seven "
                                        "runs that passed, and the crash a playback stop had left behind happened under it",
    "CompItem.ramPreviewTest": UNMEASURED, "CompItem.savePreset": UNMEASURED, "Layer.savePreset": UNMEASURED,
    "CompItem.counters": UNMEASURED, "CompItem.genAIFootagePathsInWorkArea": UNMEASURED,
    "CompItem.isMediaReplacementCompatible": UNMEASURED, "FootageItem.isMediaReplacementCompatible": UNMEASURED,
    "CompItem.dynamicLinkGUID": INTERNAL, "FootageItem.dynamicLinkGUID": INTERNAL, "FolderItem.dynamicLinkGUID": INTERNAL,
    "CompItem.getRenderGUID": INTERNAL, "FootageItem.getRenderGUID": INTERNAL, "Layer.getRenderGUID": INTERNAL,
    "CompItem.frameTime": EQUIV + " (frameDuration)", "FootageItem.frameTime": EQUIV + " (frameDuration)",
    "Layer.doSceneEditDetection": UNMEASURED, "Layer.lightSource": UNMEASURED,
    "AVLayer.calculateTransformFromPoints": UNMEASURED, "AVLayer.isMaterialSource": MATERIAL,
    "LayerCollection.addParametricMesh": MATERIAL, "LayerCollection.byIndex": EQUIV + " (CompItem#layer)",
    "LayerCollection.relativeTo": UNMEASURED,
    "ItemCollection.private_itemAtIndex": INTERNAL,
    # properties
    "Property.LayerInputStageType": UNMEASURED, "Property.getInputStageCycleSafeLimit": UNMEASURED,
    "Property.inputLayerAndStage": UNMEASURED, "Property.layerInputStage": UNMEASURED,
    "Property.setInputLayerAndStage": UNMEASURED, "Property.setLayerInputStage": UNMEASURED,
    "Property.alternateSource": UNMEASURED + " (Essential Graphics media replacement)",
    "Property.canSetAlternateSource": UNMEASURED + " (Essential Graphics media replacement)",
    "Property.setAlternateSource": UNMEASURED + " (Essential Graphics media replacement)",
    "Property.essentialPropertySource": UNMEASURED, "Property.mediaReplacementScaleMode": UNMEASURED,
    "Property.nearestKeyIndex": EQUIV + " (keys are addressed by time, half a frame either way)",
    "PropertyGroup.addVariableFontAxis": UNMEASURED,
    "Shape.featherInterps": UNMEASURED + " (mask feather points)", "Shape.featherRadii": UNMEASURED + " (mask feather points)",
    "Shape.featherRelCornerAngles": UNMEASURED + " (mask feather points)", "Shape.featherRelSegLocs": UNMEASURED + " (mask feather points)",
    "Shape.featherSegLocs": UNMEASURED + " (mask feather points)", "Shape.featherTensions": UNMEASURED + " (mask feather points)",
    "Shape.featherTypes": UNMEASURED + " (mask feather points)",
    # text and fonts
    "TextDocument.composedLineCharacterIndexesAt": UNMEASURED, "TextDocument.composedLineRange": UNMEASURED,
    "TextDocument.paragraphCharacterIndexesAt": UNMEASURED, "TextDocument.paragraphRange": UNMEASURED,
    "TextDocument.fontObject": EQUIV + " (fonts by PostScript name)", "CharacterRange.fontObject": EQUIV + " (fonts by PostScript name)",
    "CharacterRange.fontLocation": UNMEASURED, "CharacterRange.superscript": UNMEASURED, "CharacterRange.pasteFrom": UNMEASURED,
    "CharacterRange.characterStart": EQUIV + " (ranges are given as start / end)", "CharacterRange.characterEnd": EQUIV + " (ranges are given as start / end)",
    "CharacterRange.isRangeValid": EQUIV + " (the range is checked against the text's length)",
    "ComposedLineRange.characterStart": UNMEASURED, "ComposedLineRange.characterEnd": UNMEASURED, "ComposedLineRange.isRangeValid": UNMEASURED,
    "ParagraphRange.characterStart": UNMEASURED, "ParagraphRange.characterEnd": UNMEASURED, "ParagraphRange.isRangeValid": UNMEASURED,
    "Font.designAxesData": UNMEASURED + " (variable fonts)", "Font.designVector": UNMEASURED + " (variable fonts)",
    "Font.designVectorIsDefault": UNMEASURED + " (variable fonts)", "Font.postScriptNameForDesignVector": UNMEASURED + " (variable fonts)",
    "Font.hasGlyphsFor": UNMEASURED, "Font.hasSameDict": UNMEASURED, "Font.otherFontsWithSameDict": UNMEASURED,
    "Fonts.favoriteFontFamilyList": FONTADMIN, "Fonts.mruFontFamilyList": FONTADMIN, "Fonts.fontServerRevision": FONTADMIN,
    "Fonts.fontsDuplicateByPostScriptName": FONTADMIN, "Fonts.fontsWithDefaultDesignAxes": FONTADMIN,
    "Fonts.freezeSyncSubstitutedFonts": FONTADMIN, "Fonts.getCTScriptForString": FONTADMIN, "Fonts.getDefaultFontForCTScript": FONTADMIN,
    "Fonts.setDefaultFontForCTScript": FONTADMIN, "Fonts.substitutedFontReplacementMatchPolicy": FONTADMIN,
    "Fonts.pollForAndPushNonSystemFontFoldersChanges": FONTADMIN, "Fonts.getFontByID": EQUIV + " (fonts by PostScript name)",
    # import
    "ImportOptions.rangeStart": UNMEASURED + " (part of an image sequence)", "ImportOptions.rangeEnd": UNMEASURED + " (part of an image sequence)",
    # render queue
    "RenderQueue.queueInAME": AME, "RenderQueue.showWindow": UI,
    "RenderQueueItem.onComplete": CALLBACK, "RenderQueueItem.onReorder": CALLBACK, "RenderQueueItem.onStatus": CALLBACK,
    "RenderQueueItem.saveAsTemplate": PREFS + " (the template list)", "OutputModule.saveAsTemplate": PREFS + " (the template list)",
    "RenderQueueItem.setSetting": EQUIV + " (setSettings)", "OutputModule.setSetting": EQUIV + " (setSettings)",
    "OutputModule.normalizeSettings": UNMEASURED,
    "RQItemCollection.getByIndex": EQUIV + " (RenderQueue#item)", "OMCollection.getByIndex": EQUIV + " (RenderQueueItem#outputModule)",
    "DeferredCall.onComplete": CALLBACK + " (render_status reads the queue)", "DeferredCall.onError": CALLBACK + " (render_status reads the queue)",
    # viewer, preferences
    "View.saveBlittedImageToPng": UNMEASURED + " (needs 4 arguments; ae.frame renders frames)", "View.onSync": CALLBACK,
    "View.startPlayback": PLAYBACK, "View.stopPlayback": PLAYBACK, "PreviewOptions.altMode": UNMEASURED,
    "PreviewOptions.playMode": PLAYBACK, "PreviewOptions.loopMode": PLAYBACK, "PreviewOptions.fullScreen": PLAYBACK,
    "Preferences.savePrefAsBool": PREFS, "Preferences.savePrefAsFloat": PREFS, "Preferences.savePrefAsLong": PREFS,
    "Preferences.savePrefAsString": PREFS, "Preferences.deletePref": PREFS, "Preferences.saveToDisk": PREFS, "Settings.saveSetting": PREFS,
}
for cls in ("ParametricMeshLayer", "ShapeLayer", "TextLayer", "ThreeDModelLayer"):
    for m in ("addAllMaterialOverrides", "canAddOrRemoveMaterialOverride", "getAvailableMaterialSources", "materialAssignment",
              "materialAssignmentCount"):
        REASONS.setdefault(f"{cls}.{m}", MATERIAL)
for m in ("parametricBevelOptions", "parametricMeshOptions", "parametricMeshType"):
    REASONS[f"ParametricMeshLayer.{m}"] = MATERIAL


def build():
    den = json.loads(DENOMINATOR.read_text(encoding="utf-8"))
    src = "".join(p.read_text(encoding="utf-8") for p in sorted((REPO / "plugin_ae" / "lib").glob("*.js")) if p.name not in SKIP)
    rows, open_ = [], []
    for r in den:
        key = f"{r['class']}.{r['member']}"
        # a reason wins over the name test: a name another class uses (TextDocument.fontLocation) is not a use of
        # CharacterRange.fontLocation
        if key in REASONS:
            rows.append(dict(r, status="excluded", reason=REASONS[key]))
        elif re.search(r"\b" + re.escape(r["member"]) + r"\b", src):
            rows.append(dict(r, status="used"))
        else:
            rows.append(dict(r, status="open"))
            open_.append(key)
    known = {f"{x['class']}.{x['member']}" for x in rows}
    stale = sorted(k for k in REASONS if k not in known)  # a reason for a member the denominator does not have
    by = {}
    for x in rows:
        c = by.setdefault(x["class"], {"used": 0, "excluded": 0, "open": 0})
        c[x["status"]] += 1
    reasons = {}
    for x in rows:
        if x["status"] == "excluded":
            reasons[x["reason"].split(" (")[0]] = reasons.get(x["reason"].split(" (")[0], 0) + 1
    total = {s: sum(1 for x in rows if x["status"] == s) for s in ("used", "excluded", "open")}
    doc = {"denominator": DENOMINATOR.name, "pairs": len(rows), "total": total, "excludedBecause": reasons,
           "byClass": by, "members": rows}
    return doc, open_, stale


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    doc, open_, stale = build()
    text = json.dumps(doc, indent=1, ensure_ascii=False) + "\n"
    if "--check" in argv:
        bad = False
        if open_:
            print("ae_coverage: neither used nor given a reason: " + ", ".join(open_))
            bad = True
        if stale:
            print("ae_coverage: reasons for members the denominator does not have: " + ", ".join(stale))
            bad = True
        if OUT.exists() and OUT.read_text(encoding="utf-8") != text:
            print("ae_coverage: tests/live/ae_coverage.json is out of step: run python scripts/ae_coverage.py")
            bad = True
        return 1 if bad else 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    t = doc["total"]
    print(f"ae_coverage: {doc['pairs']} pairs: {t['used']} named in plugin_ae's code (an upper bound: a name match, and a "
          f"settable member may only be read), {t['excluded']} left out with a reason, {t['open']} open")
    for k, v in sorted(doc["excludedBecause"].items(), key=lambda x: -x[1]):
        print(f"  {v:4d}  {k}")
    if open_:
        print("open: " + ", ".join(open_))
    return 1 if open_ else 0


if __name__ == "__main__":
    sys.exit(main())
