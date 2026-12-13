#!/usr/bin/env python3
"""Live test of the After Effects side (0.9): every ae.apply_ops op, query and action on a running After Effects.

  python tests/live/ae_live.py [--url ws://127.0.0.1:8017] [--out DIR] [--case NAME ...] [--keep]
                               [--write-evidence] [--render-stop]

Needs After Effects with the dev plugin_ae connected and an open project whose file name starts with PAB_TEST.

Safety: the run first saves the open project under a new name in --out (Save As, PAB_TEST_AE_live_<run>.aep) and
works only on that copy: the project you opened is not written to again. Every request carries the guard
projectPrefix PAB_TEST. Media it needs (a short clip, two stills) is made with ffmpeg in --out; renders go to --out.
PAB_AE_DIR names After Effects' folder when it is not under Program Files (for one of its presets).
At the end --out keeps the report (ae_live_report.json) and the copy; media and renders are deleted unless --keep.
The copy stays open in After Effects. Project-wide ops (remove unused footage, consolidate, reduce) run last, on the
copy. Not run: project.set_default_import_folder (it changes After Effects' default import folder).

Each case runs ops alone and in pairs within one request (create, then configure; rename, then address by the new
name; add, then key), plus refusals, and records which ops passed. --write-evidence writes
"live: tests/live/ae_live.py ..." into ppro_bridge/spec_parts_ae for every op this run verified (then run
python scripts/merge_spec_ae.py). Exit code 0 when every step passed.
"""

import argparse
import datetime
import glob
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from ppro_bridge import spec, transport  # noqa: E402

GUARD = {"projectPrefix": "PAB_TEST"}
FX = ["ADBE Effect Parade"]
POS = ["ADBE Transform Group", "ADBE Position"]
OPACITY = ["ADBE Transform Group", "ADBE Opacity"]


class Failed(Exception):
    pass


class Run:
    def __init__(self, url, out):
        self.url, self.out = url, out
        self.steps, self.passed_ops, self.failed = [], set(), 0
        self.near_limit = False

    def call(self, action, params):
        for _ in range(8):  # runs back to back reach the broker's write limit: wait for it (nothing was sent)
            r = transport.call_sync(action, params, url=self.url, guard=GUARD)
            if r.get("code") != "WRITE_LIMIT":
                break
            time.sleep(10)
        if spec.kind(action) == "write" and not params.get("dryRun"):
            self.near_limit = "runaway guard" in json.dumps(r.get("warnings") or [])
        return r

    def room(self):
        """Before steps that must follow each other at once: wait when the broker warned that its write limit is near."""
        if self.near_limit:
            time.sleep(45)
            self.near_limit = False

    def _record(self, case, label, ok, detail):
        self.steps.append({"case": case, "step": label, "ok": ok, "detail": detail})
        if not ok:
            self.failed += 1
        print(("  ok   " if ok else "  FAIL ") + label + ("" if ok else f"  -> {json.dumps(detail, ensure_ascii=False)[:400]}"))

    def ok(self, case, label, ops, dry_first=False):
        """ops must commit and every read-back must match."""
        if dry_first:
            d = self.call("ae.apply_ops", {"ops": ops, "dryRun": True})
            if not d.get("ok"):
                self._record(case, label + " (dry run)", False, d)
                raise Failed(label)
        r = self.call("ae.apply_ops", {"ops": ops})
        res = (r.get("data") or {}).get("results") or []
        good = bool(r.get("ok")) and len(res) == len(ops) and all(x.get("verified") for x in res)
        self._record(case, label, good, r if not good else None)
        if not good:
            raise Failed(label)
        self.passed_ops.update(o["op"] for o in ops)
        return res

    def refuse(self, case, label, ops, code, nothing_ran=True):
        r = self.call("ae.apply_ops", {"ops": ops})
        good = not r.get("ok") and r.get("code") == code and (not nothing_ran or "nothing ran" in (r.get("error") or "")
                                                               or r.get("outcome") in (None, "not_committed"))
        self._record(case, label, good, r if not good else None)
        return r

    def act(self, case, label, action, params, code=None):
        r = self.call(action, params)
        good = (r.get("ok") is True) if code is None else (not r.get("ok") and r.get("code") == code)
        self._record(case, label, good, r if not good else None)
        if code is None and not good:
            raise Failed(label)
        return r.get("data") or {}

    def q(self, what, **p):
        r = self.call("ae.query", dict(p, what=what))
        if not r.get("ok"):
            raise Failed(f"query {what}: {r.get('code')} {r.get('error')}")
        self.passed_ops.add(f"query:{what}")
        return r["data"]

    def layers(self, comp):
        return {l["name"]: l["id"] for l in self.act("setup", f"inspect {comp}", "ae.inspect", {"comp": comp}).get("layers", [])}

    def item_id(self, name):
        items = self.call("ae.inspect", {"maxItems": 5000})["data"]["items"]
        hit = [i["id"] for i in items if i["name"] == name]
        if len(hit) != 1:
            raise Failed(f"{len(hit)} items named {name}")
        return hit[0]


def make_media(out):
    clip, still, still2 = out / "pab_live_clip.mp4", out / "pab_live_still.png", out / "pab_live_still2.png"
    ff = ["ffmpeg", "-v", "error", "-y"]
    subprocess.run(ff + ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=2", "-f", "lavfi", "-i",
                         "sine=frequency=440:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                         str(clip)], check=True)
    subprocess.run(ff + ["-f", "lavfi", "-i", "color=c=orange:size=320x180", "-frames:v", "1", str(still)], check=True)
    subprocess.run(ff + ["-f", "lavfi", "-i", "color=c=teal:size=320x180", "-frames:v", "1", str(still2)], check=True)
    return clip, still, still2


def find_preset():
    """One of After Effects' own animation presets: PAB_AE_DIR (its folder, when it is not under Program Files)."""
    app = os.environ.get("PAB_AE_DIR") or os.path.join(os.environ.get("ProgramFiles", ""), "Adobe", "Adobe After Effects (Beta)")
    for root in [os.path.join(app, "Support Files", "Presets")]:
        hits = sorted(glob.glob(os.path.join(root, "**", "*.ffx"), recursive=True))
        if hits:
            return hits[0]
    return None


# ---------------------------------------------------------------- cases

def case_comps(R, ctx):
    c = "comps"
    R.ok(c, "comp.create", [{"op": "comp.create", "name": "PAB L main", "width": 1080, "height": 1920, "durationSeconds": 5, "frameRate": 30},
                           {"op": "comp.create", "name": "PAB L second", "width": 640, "height": 360, "durationSeconds": 2, "frameRate": 25}])
    ctx["main"] = R.item_id("PAB L main")
    ctx["second"] = R.item_id("PAB L second")
    R.ok(c, "comp.set x2 in one request", [{"op": "comp.set", "itemId": ctx["main"], "props": {"bgColor": [0.05, 0.1, 0.2], "workAreaStart": 0, "workAreaDuration": 4}},
                                          {"op": "comp.set", "itemId": ctx["main"], "props": {"comment": "PAB live", "motionBlur": True}}])
    R.ok(c, "comp.duplicate, then set the copy by its new name's id later", [{"op": "comp.duplicate", "itemId": ctx["second"], "name": "PAB L second copy"}])
    ctx["copy"] = R.item_id("PAB L second copy")
    R.q("comp", itemId=ctx["main"])
    R.refuse(c, "comp.create with a taken name", [{"op": "comp.create", "name": "PAB L main", "width": 10, "height": 10, "durationSeconds": 1, "frameRate": 25}], "PRECONDITION_FAILED")
    R.refuse(c, "comp.set out of range", [{"op": "comp.set", "itemId": ctx["main"], "props": {"width": 0}}], "BAD_PARAMS")


def case_project(R, ctx):
    c = "project"
    R.ok(c, "item.create_folder x2 (nested by the new folder's name: separate request)", [{"op": "item.create_folder", "name": "PAB L folder"}])
    ctx["folder"] = R.item_id("PAB L folder")
    R.ok(c, "item.create_folder inside", [{"op": "item.create_folder", "name": "PAB L sub", "parentFolderId": ctx["folder"]}])
    R.ok(c, "item.import_file x3", [{"op": "item.import_file", "path": str(ctx["clip"]), "folderId": ctx["folder"]},
                                    {"op": "item.import_file", "path": str(ctx["still"])},
                                    {"op": "item.import_file", "path": str(ctx["still2"])}])
    ctx["clipId"] = R.item_id(ctx["clip"].name)
    ctx["stillId"] = R.item_id(ctx["still"].name)
    ctx["still2Id"] = R.item_id(ctx["still2"].name)
    R.ok(c, "item.set + item.move_to_folder", [{"op": "item.set", "itemId": ctx["stillId"], "props": {"comment": "PAB still", "label": 3}},
                                               {"op": "item.move_to_folder", "itemId": ctx["stillId"], "folderId": ctx["folder"]}])
    R.ok(c, "footage.set + source.set + source.guess", [{"op": "footage.set", "itemId": ctx["clipId"], "props": {"comment": "PAB clip"}},
                                                        {"op": "source.set", "itemId": ctx["clipId"], "props": {"loop": 2, "conformFrameRate": 30}},
                                                        {"op": "source.guess", "itemId": ctx["clipId"], "what": "alpha"}])
    R.ok(c, "footage.set_proxy, then none", [{"op": "footage.set_proxy", "itemId": ctx["clipId"], "path": str(ctx["still"])},
                                             {"op": "footage.set_proxy", "itemId": ctx["clipId"], "none": True}])
    R.ok(c, "proxies: a solid on a comp, a placeholder on footage, then none", [
        {"op": "footage.set_proxy", "itemId": ctx["copy"], "solid": {"color": [0, 1, 0], "name": "PAB L proxy solid", "width": 64, "height": 36}},
        {"op": "footage.set_proxy", "itemId": ctx["clipId"], "placeholder": {"name": "PAB L proxy ph", "width": 64, "height": 36, "frameRate": 25, "durationSeconds": 2}},
        {"op": "footage.set_proxy", "itemId": ctx["copy"], "none": True},
        {"op": "footage.set_proxy", "itemId": ctx["clipId"], "none": True}])
    R.ok(c, "the active tool, then back", [{"op": "project.set", "props": {"toolType": "Tool_Rect"}}, {"op": "project.set", "props": {"toolType": "Tool_Arrow"}}])
    xmp = R.q("project").get("xmpPacket")
    R._record(c, "the project's XMP packet reads", isinstance(xmp, str) and "x:xmpmeta" in xmp, (xmp or "")[:200])
    R.ok(c, "item.import_placeholder", [{"op": "item.import_placeholder", "name": "PAB L placeholder", "width": 320, "height": 180, "frameRate": 25, "durationSeconds": 2}])
    ph = R.item_id("PAB L placeholder")
    R.ok(c, "footage.replace (placeholder -> still2)", [{"op": "footage.replace", "itemId": ph, "path": str(ctx["still2"])}])
    R.ok(c, "footage.replace_with_solid, then with a placeholder", [
        {"op": "footage.replace_with_solid", "itemId": ctx["still2Id"], "color": [1, 0, 0], "name": "PAB L solid", "width": 100, "height": 100},
        {"op": "footage.replace_with_placeholder", "itemId": ctx["still2Id"], "name": "PAB L ph2", "width": 100, "height": 100, "frameRate": 25, "durationSeconds": 1}])
    R.q("item", itemId=ctx["clipId"])
    ci = R.q("can_import", path=str(ctx["clip"]))
    R._record(c, "can_import: a clip is footage, not a project", ci["importAs"].get("FOOTAGE") is True and ci["importAs"].get("PROJECT") is False, ci)
    R.q("footage", itemId=ctx["clipId"])
    R.q("project")
    R.refuse(c, "source.set alphaMode on footage without alpha", [{"op": "source.set", "itemId": ctx["clipId"], "props": {"alphaMode": "STRAIGHT"}}], "BAD_PARAMS")
    R.refuse(c, "item.move_to_folder into a missing folder", [{"op": "item.move_to_folder", "itemId": ctx["stillId"], "folderId": 999999}], "NOT_FOUND")
    R.ok(c, "project.set time display, then back", [{"op": "project.set", "props": {"timeDisplayType": "FRAMES"}},
                                                    {"op": "project.set", "props": {"timeDisplayType": "TIMECODE"}}])


def case_layers(R, ctx):
    c, M = "layers", "PAB L main"
    R.ok(c, "every layer kind in one request", [
        {"op": "layer.add_solid", "comp": M, "name": "PAB L solid", "color": [0.2, 0.4, 0.8]},
        {"op": "layer.add_text", "comp": M, "text": "PAB L text"},
        {"op": "layer.add_null", "comp": M, "name": "PAB L null"},
        {"op": "layer.add_shape", "comp": M, "name": "PAB L shape"},
        {"op": "layer.add_camera", "comp": M, "name": "PAB L camera", "centerPoint": [540, 960]},
        {"op": "layer.add_light", "comp": M, "name": "PAB L light", "centerPoint": [540, 960]},
        {"op": "layer.add_box_text", "comp": M, "size": [800, 300], "text": "PAB L box", "name": "PAB L box"},
        {"op": "layer.add_vertical_text", "comp": M, "text": "竖排", "name": "PAB L vtext"},
        {"op": "layer.add_vertical_box_text", "comp": M, "size": [200, 600], "text": "竖排段落", "name": "PAB L vbox"},
        {"op": "layer.add_item", "comp": M, "itemId": ctx["clipId"], "name": "PAB L clip"},
        {"op": "layer.add_item", "comp": M, "itemId": ctx["second"], "name": "PAB L nested"}], dry_first=True)
    L = R.layers(M)
    ctx["L"] = L
    R.ok(c, "rename, then address by the new name", [{"op": "layer.set", "layerId": L["PAB L null"], "props": {"name": "PAB L null 2"}},
                                                     {"op": "layer.set", "comp": M, "layerName": "PAB L null 2", "props": {"shy": True, "label": 4}}])
    R.ok(c, "layer.set many fields", [{"op": "layer.set", "layerId": L["PAB L solid"], "props": {"blendingMode": "SCREEN", "threeDLayer": True, "quality": "BEST", "comment": "x"}},
                                      {"op": "layer.set", "layerId": L["PAB L solid"], "props": {"threeDLayer": False, "inPoint": 0.5, "outPoint": 4}}])
    R.ok(c, "move to top, then after another", [{"op": "layer.move", "layerId": L["PAB L solid"], "to": "top"},
                                                {"op": "layer.move", "layerId": L["PAB L solid"], "after": L["PAB L text"]}])
    R.ok(c, "duplicate, then set the copy by its new name", [{"op": "layer.duplicate", "layerId": L["PAB L shape"], "name": "PAB L shape 2"},
                                                             {"op": "layer.set", "comp": M, "layerName": "PAB L shape 2", "props": {"label": 2}}])
    R.ok(c, "split", [{"op": "layer.split", "layerId": L["PAB L clip"], "atSeconds": 1}])
    R.ok(c, "set_parent, then clear", [{"op": "layer.set_parent", "layerId": L["PAB L text"], "parentId": L["PAB L null"]},
                                       {"op": "layer.set_parent", "layerId": L["PAB L box"], "parentId": L["PAB L null"]}])
    R.ok(c, "clear parents", [{"op": "layer.set_parent", "layerId": L["PAB L text"], "parentId": 0},
                              {"op": "layer.set_parent", "layerId": L["PAB L box"], "parentId": 0}])
    R.ok(c, "set_track_matte, then clear", [{"op": "layer.set_track_matte", "layerId": L["PAB L solid"], "matteId": L["PAB L text"], "type": "ALPHA"}])
    R.ok(c, "clear the matte", [{"op": "layer.set_track_matte", "layerId": L["PAB L solid"], "matteId": 0}])
    R.ok(c, "copy_to_comp", [{"op": "layer.copy_to_comp", "layerId": L["PAB L vtext"], "toCompId": ctx["copy"]}])
    R.ok(c, "replace_source", [{"op": "layer.replace_source", "layerId": L["PAB L nested"], "itemId": ctx["copy"]}])
    if ctx["preset"]:
        R.ok(c, "apply_preset", [{"op": "layer.apply_preset", "layerId": L["PAB L vbox"], "path": ctx["preset"]}])
    R.ok(c, "precompose two layers", [{"op": "layer.precompose", "layerIds": [L["PAB L light"], L["PAB L camera"]], "name": "PAB L pre"}])
    R.ok(c, "duplicate + remove the copy", [{"op": "layer.duplicate", "layerId": L["PAB L box"], "name": "PAB L box tmp"},
                                            {"op": "layer.remove", "comp": M, "layerName": "PAB L box tmp"}])
    hres = R.ok(c, "handles: a comp, a null and a text made and wired in one request", [
        {"op": "comp.create", "name": "PAB L handles", "width": 640, "height": 360, "durationSeconds": 2, "frameRate": 25, "as": "hc"},
        {"op": "layer.add_null", "compRef": "hc", "as": "hn"},
        {"op": "layer.add_text", "compRef": "hc", "text": "PAB handle", "as": "ht"},
        {"op": "layer.set_parent", "layerRef": "ht", "parentRef": "hn"},
        {"op": "layer.set", "layerRef": "ht", "props": {"label": 5}},
        {"op": "layer.copy_to_comp", "layerRef": "hn", "toCompRef": "hc"}])
    R._record(c, "the handles' ids are the made objects'", hres[3]["target"].get("layerId") == hres[2]["handle"]["id"], [x.get("handle") for x in hres])
    mres = R.ok(c, "handles: folder, imports, duplicates, split and precompose in one request", [
        {"op": "item.create_folder", "name": "PAB L hfolder", "as": "f"},
        {"op": "item.create_folder", "name": "PAB L hsub", "parentFolderRef": "f", "as": "sub"},
        {"op": "item.import_placeholder", "name": "PAB L hph", "width": 320, "height": 180, "frameRate": 25, "durationSeconds": 2, "as": "ph"},
        {"op": "item.import_file", "path": str(ctx["still2"]), "folderRef": "f", "as": "still"},
        {"op": "item.move_to_folder", "itemRef": "ph", "folderRef": "sub"},
        {"op": "comp.create", "name": "PAB L hc2", "width": 640, "height": 360, "durationSeconds": 2, "frameRate": 25, "as": "c"},
        {"op": "layer.add_item", "compRef": "c", "itemRef": "ph", "as": "a"},
        {"op": "layer.duplicate", "layerRef": "a", "name": "PAB L hdup", "as": "d"},
        {"op": "layer.split", "layerRef": "d", "atSeconds": 1, "as": "half"},
        {"op": "layer.set", "layerRef": "half", "props": {"label": 7}},
        {"op": "layer.precompose", "layerRefs": ["d", "half"], "name": "PAB L hpre", "as": "pre"},
        {"op": "layer.add_item", "compRef": "pre", "itemRef": "still"},
        {"op": "comp.duplicate", "itemRef": "pre", "name": "PAB L hpre2", "as": "pre2"},
        {"op": "item.move_to_folder", "itemRef": "pre2", "folderRef": "f"},
        {"op": "layer.add_item", "compRef": "c", "itemRef": "pre2"}])
    ids = [x["handle"]["id"] for x in mres if x.get("handle")]
    R._record(c, "ten handles, ten different objects", len(ids) == 10 and len(set(ids)) == 10, [x.get("handle") for x in mres])
    R._record(c, "the split's handle is the second half", abs((mres[8]["readBack"]["second"].get("inPoint") or 0) - 1) < 1e-3
              and mres[8]["readBack"]["second"].get("id") == mres[8]["handle"]["id"], mres[8])
    R.refuse(c, "a list with a handle no earlier op made", [{"op": "layer.precompose", "layerRefs": ["nope"], "name": "PAB L never"}], "BAD_PARAMS")
    R.refuse(c, "a handle no earlier op made", [{"op": "layer.set", "layerRef": "nope", "props": {"label": 1}}], "BAD_PARAMS")
    R.refuse(c, '"as" on an op that makes nothing', [{"op": "layer.set", "layerId": L["PAB L text"], "props": {"label": 1}, "as": "x"}], "BAD_PARAMS")
    R.q("layer", layerId=L["PAB L text"])
    g = R.q("layer_geometry", layerId=L["PAB L text"], atSeconds=1, point=[540, 960])
    R._record(c, "layer_geometry gives a source rectangle", isinstance(g.get("sourceRect"), dict) and g["sourceRect"]["width"] > 0, g)
    pt = g.get("point") or {}
    R._record(c, "a comp point to source and back", bool(pt.get("backToComp")) and all(abs(a - b) < 0.01 for a, b in zip(pt["backToComp"], [540, 960])), pt)
    R.refuse(c, "parent to itself", [{"op": "layer.set_parent", "layerId": L["PAB L text"], "parentId": L["PAB L text"]}], "BAD_PARAMS")
    R.refuse(c, "an unknown layer id", [{"op": "layer.set", "layerId": 999999, "props": {"label": 1}}], "NOT_FOUND")
    R.refuse(c, "an unknown blending mode", [{"op": "layer.set", "layerId": L["PAB L solid"], "props": {"blendingMode": "SPARKLE"}}], "BAD_PARAMS")


def case_properties(R, ctx):
    c, L = "properties", ctx["L"]
    t = L["PAB L text"]
    R.ok(c, "set_value", [{"op": "property.set_value", "layerId": t, "property": OPACITY, "value": 70}])
    R.ok(c, "keys: add, set at times, then change a key made in the request", [
        {"op": "property.set_value_at_time", "layerId": t, "property": POS, "atSeconds": 0, "value": [100, 200]},
        {"op": "property.set_values_at_times", "layerId": t, "property": POS, "times": [1, 2], "values": [[300, 400], [500, 600]]},
        {"op": "property.add_key", "layerId": t, "property": POS, "atSeconds": 3},
        {"op": "property.set_key", "layerId": t, "property": POS, "atSeconds": 3, "value": [700, 800], "inType": "BEZIER", "outType": "HOLD"},
        {"op": "property.set_key", "layerId": t, "property": POS, "atSeconds": 1, "outEase": [{"speed": 0, "influence": 75}], "inEase": [{"speed": 0, "influence": 75}], "label": 2}])
    R.ok(c, "remove_key", [{"op": "property.remove_key", "layerId": t, "property": POS, "atSeconds": 2}])
    R.ok(c, "split Position into X / Y with its keys, then key X, then join", [
        {"op": "property.separate_dimensions", "layerId": t, "property": POS, "separated": True},
        {"op": "property.set_value_at_time", "layerId": t, "property": ["ADBE Transform Group", "ADBE Position_0"], "atSeconds": 1, "value": 333},
        {"op": "property.separate_dimensions", "layerId": t, "property": POS, "separated": False}])
    rov = R.ok(c, "a roving key (After Effects retimes it at once)", [{"op": "property.set_key", "layerId": t, "property": POS, "atSeconds": 1, "roving": True}])
    moved = rov[0]["readBack"]["key"]["time"]
    R.refuse(c, "split with a roving key", [{"op": "property.separate_dimensions", "layerId": t, "property": POS, "separated": True}], "BAD_PARAMS")
    R.ok(c, f"roving off, at the key's new time ({moved} s)", [{"op": "property.set_key", "layerId": t, "property": POS, "atSeconds": moved, "roving": False}])
    R.refuse(c, "split a property that has no dimensions", [{"op": "property.separate_dimensions", "layerId": t, "property": OPACITY, "separated": True}], "BAD_PARAMS")
    R.ok(c, "set_expression, then clear", [{"op": "property.set_expression", "layerId": t, "property": OPACITY, "expression": "50 + 10 * Math.sin(time)"},
                                           {"op": "property.set_expression", "layerId": t, "property": OPACITY, "expression": ""}])
    R.ok(c, "comp template name, then two Essential Graphics controls", [
        {"op": "comp.set", "itemId": ctx["main"], "props": {"motionGraphicsTemplateName": "PAB L template"}},
        {"op": "property.add_to_mogrt", "layerId": t, "property": ["ADBE Text Properties", "ADBE Text Document"], "name": "Title"},
        {"op": "property.add_to_mogrt", "layerId": t, "property": OPACITY}])
    R.ok(c, "a Dropdown Menu Control with three items", [
        {"op": "property.add", "layerId": t, "group": FX, "matchName": "ADBE Dropdown Control", "name": "PAB dd"},
        {"op": "property.set_dropdown_items", "layerId": t, "property": FX + ["PAB dd", 1], "items": ["Small", "Medium", "Large"]}])
    R.ok(c, "rename an Essential Graphics control", [{"op": "comp.set_mogrt_control_name", "compId": ctx["main"], "index": 1, "name": "PAB Title"}])
    mc = R.q("mogrt_controls", compId=ctx["main"])
    R._record(c, "mogrt_controls lists the renamed control", mc.get("count", 0) >= 2 and mc["controls"][0]["name"] == "PAB Title", mc)
    R.refuse(c, "dropdown items on a property that is no menu", [{"op": "property.set_dropdown_items", "layerId": t, "property": OPACITY, "items": ["a"]}], "BAD_PARAMS")
    R.ok(c, "set_attr", [{"op": "property.set_attr", "layerId": t, "property": ["ADBE Transform Group"], "props": {"selected": False}}])
    R.q("properties", layerId=t, property=["ADBE Transform Group"], maxDepth=1)
    R.q("property", layerId=t, property=POS)
    R.refuse(c, "a value out of range", [{"op": "property.set_value", "layerId": t, "property": OPACITY, "value": 500}], "BAD_PARAMS")
    R.refuse(c, "set_value on a keyed property", [{"op": "property.set_value", "layerId": t, "property": POS, "value": [1, 1]}], "KEYFRAMED")
    R.refuse(c, "a bad expression", [{"op": "property.set_expression", "layerId": t, "property": OPACITY, "expression": "this is not js("}], "TRANSACTION_FAILED")
    if not R.dev:
        return
    # the dev-only measurement behind property.separate_dimensions, on a fresh null
    R.ok(c, "a null for the dimensions measurement", [{"op": "layer.add_null", "comp": "PAB L main", "name": "PAB L dims"}])
    lid = R.layers("PAB L main")["PAB L dims"]
    d = R.act(c, "smoke dimensions_separated", "ae.smoke", {"case": "dimensions_separated", "layerId": lid})
    ctx["dims"] = d.get("result")


def case_text(R, ctx):
    c, L = "text", ctx["L"]
    t = L["PAB L box"]
    R.ok(c, "text.set, then a range of the new text", [
        {"op": "text.set", "layerId": t, "props": {"text": "Video Agent Bridge\nfor After Effects", "fontSize": 72, "font": "Arial-BoldMT", "fillColor": [1, 0.8, 0], "justification": "CENTER_JUSTIFY"}},
        {"op": "text.set_range", "layerId": t, "start": 0, "end": 5, "props": {"fillColor": [0.3, 0.7, 1], "fauxItalic": True}}])
    R.q("text", layerId=t)
    R.ok(c, "reset the first word's character style", [{"op": "text.reset_style", "layerId": t, "what": "character", "start": 0, "end": 5}])
    R.q("fonts", family="Arial", style="Bold")
    R.ok(c, "project.replace_font and back", [{"op": "project.replace_font", "from": "Arial-BoldMT", "to": "ArialMT"},
                                              {"op": "project.replace_font", "from": "ArialMT", "to": "Arial-BoldMT"}])
    R.refuse(c, "a font that is not installed", [{"op": "text.set", "layerId": t, "props": {"font": "NoSuchFont-Regular"}}], "NOT_FOUND")
    R.refuse(c, "text.set on a solid", [{"op": "text.set", "layerId": L["PAB L solid"], "props": {"text": "x"}}], "BAD_PARAMS")


def case_effects(R, ctx):
    c, L = "effects", ctx["L"]
    t, s, sh = L["PAB L text"], L["PAB L solid"], L["PAB L shape"]
    R.q("effects", contains="gaussian")
    R.ok(c, "two effects, configure one, duplicate, move", [
        {"op": "property.add", "layerId": t, "group": FX, "matchName": "ADBE Gaussian Blur 2", "name": "PAB blur"},
        {"op": "property.add", "layerId": t, "group": FX, "matchName": "ADBE Fill", "name": "PAB fill"},
        {"op": "property.set_value", "layerId": t, "property": FX + ["PAB blur", 1], "value": 4},
        {"op": "property.duplicate", "layerId": t, "property": FX + ["PAB blur"]},
        {"op": "property.move_to", "layerId": t, "property": FX + ["PAB fill"], "index": 1}])
    R.ok(c, "remove all three as index 1", [{"op": "property.remove", "layerId": t, "property": FX + [1]} for _ in range(3)])
    R.ok(c, "masks: add two, set one, remove one", [
        {"op": "mask.add", "layerId": s, "vertices": [[100, 100], [900, 100], [900, 900], [100, 900]], "name": "PAB m1"},
        {"op": "mask.add", "layerId": s, "vertices": [[0, 0], [50, 0], [50, 50]], "name": "PAB m2", "mode": "SUBTRACT"},
        {"op": "mask.set", "layerId": s, "mask": "PAB m1", "props": {"inverted": True, "maskFeatherFalloff": "FFO_SMOOTH"}},
        {"op": "property.remove", "layerId": s, "property": ["ADBE Mask Parade", "PAB m2"]}])
    R.ok(c, "mask path key", [{"op": "shape.set_path", "layerId": s, "property": ["ADBE Mask Parade", "PAB m1", "ADBE Mask Shape"],
                               "vertices": [[200, 200], [800, 200], [800, 800], [200, 800]], "atSeconds": 1}])
    R.q("masks", layerId=s)
    R.ok(c, "shape layer: group, path, then the path's vertices", [
        {"op": "property.add", "layerId": sh, "group": ["ADBE Root Vectors Group"], "matchName": "ADBE Vector Group", "name": "PAB g"},
        {"op": "property.add", "layerId": sh, "group": ["ADBE Root Vectors Group", "PAB g", "ADBE Vectors Group"], "matchName": "ADBE Vector Shape - Group", "name": "PAB p"},
        {"op": "property.add", "layerId": sh, "group": ["ADBE Root Vectors Group", "PAB g", "ADBE Vectors Group"], "matchName": "ADBE Vector Graphic - Fill"},
        {"op": "shape.set_path", "layerId": sh, "property": ["ADBE Root Vectors Group", "PAB g", "ADBE Vectors Group", "PAB p", "ADBE Vector Shape"],
         "vertices": [[0, 0], [200, 0], [100, 150]]}])
    R.refuse(c, "an unknown effect", [{"op": "property.add", "layerId": t, "group": FX, "matchName": "ADBE No Such Effect"}], "BAD_PARAMS")
    R.refuse(c, "an unkeyed write to a keyed path", [{"op": "shape.set_path", "layerId": s, "property": ["ADBE Mask Parade", "PAB m1", "ADBE Mask Shape"],
                                                      "vertices": [[0, 0], [1, 1], [1, 0]]}], "KEYFRAMED")


def case_markers(R, ctx):
    c, M, L = "markers", "PAB L main", ctx["L"]
    R.ok(c, "comp marker add, set, then a layer marker", [
        {"op": "marker.add", "comp": M, "atSeconds": 1, "comment": "PAB hook", "duration": 0.5, "label": 3, "chapter": "Intro"},
        {"op": "marker.set", "comp": M, "atSeconds": 1, "props": {"comment": "PAB hook 2"}, "params": {"cue": "a"}},
        {"op": "marker.add", "layerId": L["PAB L text"], "atSeconds": 0.5, "comment": "PAB layer"}])
    R.q("markers", comp=M)
    R.ok(c, "marker.remove x2", [{"op": "marker.remove", "comp": M, "atSeconds": 1}, {"op": "marker.remove", "layerId": L["PAB L text"], "atSeconds": 0.5}])
    R.ok(c, "guides: add two, move, remove", [{"op": "guide.add", "comp": M, "orientation": "HORIZONTAL", "position": 269},
                                             {"op": "guide.add", "comp": M, "orientation": "VERTICAL", "position": 540},
                                             {"op": "guide.set", "comp": M, "index": 0, "position": 300},
                                             {"op": "guide.remove", "comp": M, "index": 1}])
    R.q("guides", comp=M)
    R.refuse(c, "a second marker at the same time", [{"op": "marker.add", "comp": M, "atSeconds": 2, "comment": "a"},
                                                     {"op": "marker.add", "comp": M, "atSeconds": 2, "comment": "b"}], "TRANSACTION_FAILED", nothing_ran=False)


def case_render(R, ctx):
    c = "render"
    out = ctx["out"]
    rq = R.q("render_queue")
    n = rq["count"]
    # template names follow After Effects' language: pick them from a probe item's lists
    R.ok(c, "a probe item for the template lists", [{"op": "rq.add", "compId": ctx["second"]}])
    probe_item = R.q("render_queue")["entries"][-1]
    pick = lambda names, *wants: next((x for w in wants for x in names if w(x)), None)  # noqa: E731
    ctx["tpl_best"] = pick(probe_item["templates"], lambda x: x in ("Best Settings", "最佳设置"))
    oms = probe_item["outputModules"][0]["templates"]
    ctx["tpl_h264"] = pick(oms, lambda x: "H.264" in x and "5 Mbps" in x, lambda x: "H.264" in x)
    ctx["tpl_lossless"] = pick(oms, lambda x: x in ("Lossless", "无损"))
    R.ok(c, "remove the probe item", [{"op": "rq.remove", "rqIndex": n + 1}])
    if not (ctx["tpl_best"] and ctx["tpl_h264"]):
        raise Failed(f"templates not found: {probe_item['templates']} / {oms}")
    mp4 = out / "pab_live_render.mp4"
    ctx["files"].append(mp4)
    R.ok(c, "queue, configure, file, settings in one request", [
        {"op": "rq.add", "compId": ctx["second"]},
        {"op": "rq.apply_template", "rqIndex": n + 1, "template": ctx["tpl_best"]},
        {"op": "om.apply_template", "rqIndex": n + 1, "omIndex": 1, "template": ctx["tpl_h264"]},
        {"op": "om.set_file", "rqIndex": n + 1, "omIndex": 1, "path": str(mp4)},
        {"op": "rq.set_settings", "rqIndex": n + 1, "settings": {"Resolution": "Half"}},
        {"op": "rq.set", "rqIndex": n + 1, "props": {"timeSpanStart": 0, "timeSpanDuration": 1, "comment": "PAB live", "render": True}}])
    R.ok(c, "output modules: add two, set, remove two", [
        {"op": "om.add", "rqIndex": n + 1}, {"op": "om.add", "rqIndex": n + 1},
        {"op": "om.set", "rqIndex": n + 1, "omIndex": 2, "props": {"postRenderAction": "NONE"}},
        {"op": "om.set_settings", "rqIndex": n + 1, "omIndex": 2, "settings": {"Output Audio": "Off"}},
        {"op": "om.remove", "rqIndex": n + 1, "omIndex": 3}, {"op": "om.remove", "rqIndex": n + 1, "omIndex": 2}])
    R.ok(c, "rq.duplicate + rq.remove the copy", [{"op": "rq.duplicate", "rqIndex": n + 1}, {"op": "rq.remove", "rqIndex": n + 2}])
    R.q("rq_settings", rqIndex=n + 1)
    queued = [e["index"] for e in R.q("render_queue")["entries"] if e["status"] == "QUEUED"]
    R.act(c, "ae.render refuses a wrong item list", "ae.render", {"items": [i + 100 for i in queued]}, code="PRECONDITION_FAILED")
    mp4.write_bytes(b"x")
    R.act(c, "ae.render refuses an existing output file", "ae.render", {"items": queued}, code="PRECONDITION_FAILED")
    mp4.unlink()
    R.act(c, "ae.render_stop refuses when idle", "ae.render_stop", {}, code="PRECONDITION_FAILED")
    R.act(c, "ae.render", "ae.render", {"items": queued})
    for _ in range(240):
        st = R.q("render_status")
        if st["jobs"] and st["jobs"][-1]["state"] != "running":
            break
        time.sleep(0.5)
    job = st["jobs"][-1]
    R._record(c, "render job done", job["state"] == "done", job)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,duration", "-of", "json", str(mp4)],
                           capture_output=True, text=True)
    streams = json.loads(probe.stdout or "{}").get("streams", [])
    v = [s for s in streams if s.get("width")]
    R._record(c, "render file: h264 320x180 (half of 640x360), 1 s", bool(v) and v[0]["codec_name"] == "h264" and (v[0]["width"], v[0]["height"]) == (320, 180)
              and abs(float(v[0].get("duration", 0)) - 1.0) < 0.05, streams)
    R.passed_ops.update({"action:ae.render"})
    R.refuse(c, "rq.set on a rendered item", [{"op": "rq.set", "rqIndex": n + 1, "props": {"render": True}}], "PRECONDITION_FAILED")
    R.refuse(c, "om.set_file on a rendered item", [{"op": "om.set_file", "rqIndex": n + 1, "omIndex": 1, "path": str(out / "x.mp4")}], "PRECONDITION_FAILED")
    if ctx["render_stop"]:
        avi = out / "pab_live_long.avi"
        ctx["files"] += [avi, out / "pab_live_long_1.avi"]
        R.ok(c, "a long lossless render queued", [{"op": "rq.add", "compId": ctx["main"]}, {"op": "om.apply_template", "rqIndex": n + 2, "omIndex": 1, "template": ctx["tpl_lossless"]},
                                                  {"op": "om.set_file", "rqIndex": n + 2, "omIndex": 1, "path": str(avi)}, {"op": "rq.set", "rqIndex": n + 2, "props": {"render": True}}])
        R.room()
        R.act(c, "ae.render (long)", "ae.render", {"items": [n + 2]})
        try:
            time.sleep(0.5)
            R.act(c, "ae.render_pause", "ae.render_pause", {"pause": True})
            R.act(c, "ae.render_pause resume", "ae.render_pause", {"pause": False})
            ended = R.act(c, "ae.render_stop", "ae.render_stop", {})
            R._record(c, "ae.render_stop answers once the queue has stopped", ended.get("stopped") is True and ended.get("rendering") is False, ended)
        except Failed:
            R.call("ae.render_stop", {})  # never leave the long render running
            raise
        time.sleep(1)
        st = R.q("render_status")
        R._record(c, "stopped job settles as stopped", st["jobs"][-1]["state"] == "stopped", st["jobs"][-1])
        R.passed_ops.update({"action:ae.render_stop", "action:ae.render_pause"})


def case_viewer(R, ctx):
    c = "viewer"
    R.ok(c, "open, activate, options", [{"op": "viewer.open", "compId": ctx["main"]}, {"op": "viewer.activate"},
                                        {"op": "view.set_options", "props": {"zoom": 0.25, "channels": "CHANNEL_ALPHA", "rulers": True}},
                                        {"op": "view.set_options", "props": {"zoom": 0.5, "channels": "CHANNEL_RGB", "rulers": False}},
                                        {"op": "viewer.set", "props": {"activeViewIndex": 0}}])
    R.ok(c, "open a layer and a footage viewer, back to the comp", [{"op": "viewer.open", "layerId": ctx["L"]["PAB L solid"]},
                                                                    {"op": "viewer.open", "itemId": ctx["clipId"]},
                                                                    {"op": "viewer.open", "comp": "PAB L main"}])
    R.q("viewer")
    R.q("selection")
    R.q("app")
    pref = R.q("preference", section="Main Pref Section v2", key="Pref_SCRIPTING_FILE_NETWORK_SECURITY", **{"as": "long"})
    R._record(c, "a preference reads", pref.get("exists") is True, pref)
    R.q("setting", section="PAB none", key="PAB none")
    R.act(c, "ae.purge IMAGE_CACHES", "ae.purge", {"target": "IMAGE_CACHES"})
    R.passed_ops.add("action:ae.purge")
    R.refuse(c, "a view that is not there", [{"op": "view.set_options", "view": 7, "props": {"zoom": 1}}], "NOT_FOUND")
    png = ctx["out"] / "pab_live_frame.png"
    ctx["files"].append(png)
    R.act(c, "ae.frame", "ae.frame", {"compId": ctx["main"], "atSeconds": 1, "outputPath": str(png)})


def case_project_wide(R, ctx):
    c = "project_wide"
    R.ok(c, "auto_fix_expressions", [{"op": "project.auto_fix_expressions", "oldText": "PAB old", "newText": "PAB new"}])
    R.ok(c, "remove_unused_footage", [{"op": "project.remove_unused_footage"}])
    R.ok(c, "consolidate_footage", [{"op": "project.consolidate_footage"}])
    R.ok(c, "item.remove (a folder made here)", [{"op": "item.create_folder", "name": "PAB L gone"}])
    R.ok(c, "item.remove", [{"op": "item.remove", "itemId": R.item_id("PAB L gone")}])
    R.ok(c, "reduce to the main comp", [{"op": "project.reduce", "keepItemIds": [ctx["main"]]}])


CASES = [("comps", case_comps), ("project", case_project), ("layers", case_layers), ("properties", case_properties),
         ("text", case_text), ("effects", case_effects), ("markers", case_markers), ("render", case_render),
         ("viewer", case_viewer), ("project_wide", case_project_wide)]


def write_evidence(passed, stamp):
    parts = REPO / "ppro_bridge" / "spec_parts_ae"
    n = 0
    for f in sorted(parts.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        changed = False
        for op, v in (d.get("apply_ops") or {}).items():
            if op in passed:
                ev = f"live: tests/live/ae_live.py, {stamp}"
                if v.get("evidence") != ev:
                    v["evidence"], changed, n = ev, True, n + 1
        if changed:
            f.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="ws://127.0.0.1:8017")
    ap.add_argument("--out", default=None)
    ap.add_argument("--case", action="append")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--write-evidence", action="store_true")
    ap.add_argument("--render-stop", action="store_true", help="also render a long lossless file, pause, resume and stop it")
    a = ap.parse_args()
    run_id = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = Path(a.out or (Path.cwd() / f"ae_live_{run_id}")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    R = Run(a.url, out)
    ping = R.call("ae.ping", {})
    if not ping.get("ok"):
        print("ae.ping failed:", ping.get("code"), ping.get("error"))
        return 2
    proj = (ping["data"].get("project") or {}).get("file") or ""
    if not Path(proj).name.startswith("PAB_TEST"):
        print(f"Refusing: the open project is {proj or '(unsaved)'}; open a PAB_TEST* project.")
        return 2
    host = ping["data"].get("hostInfo") or {}
    R.dev = bool((ping["data"].get("build") or {}).get("dev"))  # ae.smoke is in development builds only
    copy = out / f"PAB_TEST_AE_live_{run_id}.aep"
    R.act("setup", "Save As a copy to work on", "ae.save_project", {"path": str(copy)})
    print(f"Working on {copy} (the project you opened is not written to again)")
    # what an earlier run left in the project (when the open project is an earlier run's copy): removed from this copy
    left = [i for i in R.call("ae.inspect", {"maxItems": 5000})["data"]["items"]
            if (i["name"].startswith("PAB L ") or i["name"].startswith("pab_live_")) and not str(i.get("folder", "")).startswith("PAB L ")]
    if left:
        R.act("setup", f"remove {len(left)} items an earlier run left", "ae.apply_ops", {"ops": [{"op": "item.remove", "itemId": i["id"]} for i in left]})
    ctx = {"out": out, "files": [], "preset": find_preset(), "render_stop": a.render_stop}
    ctx["clip"], ctx["still"], ctx["still2"] = make_media(out)
    ctx["files"] += [ctx["clip"], ctx["still"], ctx["still2"]]
    wanted = set(a.case or [n for n, _ in CASES])
    for name, fn in CASES:
        if name not in wanted:
            continue
        print(f"[{name}]")
        try:
            fn(R, ctx)
        except Failed as e:
            print(f"  stopped: {e}")
            if name in ("comps", "project", "layers"):
                print("  (later cases need this one: stopping)")
                break
        except Exception:  # noqa: BLE001
            R._record(name, "crashed", False, traceback.format_exc())
            break
    spec = json.loads((REPO / "ppro_bridge" / "actions_ae.json").read_text(encoding="utf-8"))
    acts = {x["name"]: x for x in spec["actions"]}
    all_ops = set(acts["ae.apply_ops"]["params"]["ops"]["items"]["variants"])
    all_q = {f"query:{q}" for q in acts["ae.query"]["variants"]}
    missing = sorted((all_ops | all_q) - R.passed_ops)
    report = {"run": run_id, "host": host, "copy": str(copy), "steps": R.steps, "failed": R.failed,
              "passedOps": sorted(R.passed_ops), "notExercised": missing, "dimensionsSeparated": ctx.get("dims")}
    (out / "ae_live_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\n{len(R.steps) - R.failed}/{len(R.steps)} steps passed; ops and queries not exercised: {missing or 'none'}")
    if a.write_evidence and not R.failed:
        stamp = f"{host.get('name', 'aftereffects')} {host.get('version', '')} on {datetime.date.today().isoformat()}"
        print(f"evidence written for {write_evidence(R.passed_ops, stamp)} ops (run python scripts/merge_spec_ae.py)")
    if not a.keep:
        for f in ctx["files"]:
            try:
                Path(f).unlink()
            except FileNotFoundError:
                pass
            except PermissionError:  # After Effects still reads it (footage in the open copy)
                print(f"left in place (After Effects has it open): {f}")
    print(f"report: {out / 'ae_live_report.json'}")
    return 0 if not R.failed else 1


if __name__ == "__main__":
    sys.exit(main())
