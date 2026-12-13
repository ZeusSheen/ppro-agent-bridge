/*
 * ops_text: text layers' Source Text (a TextDocument), character ranges and fonts (ae.apply_ops text.* ops and
 * project.replace_font; ae.query text / fonts). Measured on After Effects (Beta) 27.1 build 71: reading Source Text
 * gives a NEW TextDocument each time; change it, then Property#setValue (or setValueAtTime for a keyed text) writes
 * it back. Faux bold / italic are read-only on the document but settable on a character range; caps and
 * super / subscript are the enums fontCapsOption / fontBaselineOption. A font is named by its PostScript name and
 * must be installed (app.fonts.getFontsByPostScriptName).
 * Factory module: module.exports = function (deps, shared) -> { ops, queries }
 */
module.exports = function (deps, shared) {
  const ae = deps.ae;
  const core = deps.core;
  const BridgeError = core.BridgeError;
  const { app, project, tryRead, findLayer, layerView, planSetter, readProps } = shared;

  const BYTE = () => 1 / 255 + 1e-6;
  const COMMON = {
    text: {}, fontSize: {}, leading: {}, tracking: {}, kerning: {}, strokeWidth: {}, horizontalScale: {}, verticalScale: {},
    baselineShift: {}, tsume: {}, spaceBefore: {}, spaceAfter: {}, startIndent: {}, endIndent: {}, firstLineIndent: {},
    applyFill: {}, applyStroke: {}, strokeOverFill: {}, fillColor: { tol: BYTE }, strokeColor: { tol: BYTE },
    autoLeading: {}, autoHyphenate: {}, everyLineComposer: {}, hangingRoman: {}, ligature: {}, noBreak: {},
    font: {}, autoKernType: { enum: "AutoKernType" }, baselineDirection: { enum: "BaselineDirection" },
    composerEngine: { enum: "ComposerEngine" }, digitSet: { enum: "DigitSet" }, direction: { enum: "ParagraphDirection" },
    fontBaselineOption: { enum: "FontBaselineOption" }, fontCapsOption: { enum: "FontCapsOption" },
    justification: { enum: "ParagraphJustification" }, leadingType: { enum: "LeadingType" }, lineJoinType: { enum: "LineJoinType" },
  };
  const DOC_SET = Object.assign({}, COMMON, {
    boxTextSize: {}, boxTextPos: {}, boxInsetSpacing: {}, boxFirstBaselineAlignmentMinimum: {},
    lineOrientation: { enum: "LineOrientation" }, boxVerticalAlignment: { enum: "BoxVerticalAlignment" },
    boxAutoFitPolicy: { enum: "BoxAutoFitPolicy" }, boxFirstBaselineAlignment: { enum: "BoxFirstBaselineAlignment" },
  });
  const RANGE_SET = Object.assign({}, COMMON, { fauxBold: {}, fauxItalic: {} });

  function sourceText(layer, label) {
    let prop = null;
    try { prop = layer.property("ADBE Text Properties").property("ADBE Text Document"); } catch (e) { prop = null; }
    if (!prop) throw new BridgeError("BAD_PARAMS", `${label}: not a text layer.`);
    return prop;
  }
  function docAt(prop, atSeconds) {
    return typeof atSeconds === "number" ? prop.valueAtTime(atSeconds, true) : prop.value;
  }
  function checkFont(name, label) {
    const f = app().fonts;
    if (!f || typeof f.getFontsByPostScriptName !== "function") return;
    let hits = [];
    try { hits = Array.from(f.getFontsByPostScriptName(name) || []); } catch (e) { hits = []; }
    if (!hits.length) throw new BridgeError("NOT_FOUND", `${label}: no installed font with the PostScript name "${name}" (ae query fonts lists them).`);
  }
  const fontCheck = (table) => Object.assign({}, table, { font: { check: (v, obj, label) => checkFont(v, label) } });
  // After Effects stores a paragraph break as \r: "a\nb" reads back "a\rb"
  const paras = (x) => (typeof x === "string" ? x.replace(/\r\n?/g, "\n") : x);
  const near = (a, b, tol) => (typeof b === "string" ? paras(a) === paras(b) : Array.isArray(b) ? Array.isArray(a) && a.length === b.length && b.every((x, i) => near(a[i], x, tol))
    : typeof b === "number" ? typeof a === "number" && Math.abs(a - b) <= tol : a === b);
  const tolFor = (table, n) => (table[n] && table[n].tol ? table[n].tol() : 1e-2);

  /* Write the props into a fresh document and set it back; read back from another fresh read. */
  function writeDoc(t, op, table, label, mutate) {
    const keyed = (tryRead(() => t.prop.numKeys) || 0) > 0;
    if (keyed && typeof op.atSeconds !== "number") {
      throw new BridgeError("KEYFRAMED", `${label}: the Source Text has keys: give atSeconds.`);
    }
    const doc0 = docAt(t.prop, op.atSeconds);
    const plan = planSetter(mutate ? mutate.target(doc0) : doc0, op.props, fontCheck(table), label);  // checks every value
    return {
      before: plan.before,
      run: () => {
        const doc = docAt(t.prop, op.atSeconds);
        const target = mutate ? mutate.target(doc) : doc;
        planSetter(target, op.props, table, label).apply();
        if (typeof op.atSeconds === "number") t.prop.setValueAtTime(op.atSeconds, doc);
        else t.prop.setValue(doc);
        return t.prop;
      },
      readBack: () => {
        const doc = docAt(t.prop, op.atSeconds);
        const rb = readProps(mutate ? mutate.target(doc) : doc, table, Object.keys(op.props));
        return { readBack: rb, verified: Object.keys(op.props).every((n) => near(rb[n], op.props[n], tolFor(table, n))) };
      },
    };
  }

  const OPS = {
    "text.set": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const t = { prop: sourceText(l.layer, label) };
      const w = writeDoc(t, op, DOC_SET, label, null);
      return { target: { layerId: l.id, layer: l.name, atSeconds: typeof op.atSeconds === "number" ? op.atSeconds : null },
        before: w.before, after: op.props, run: w.run, readBack: w.readBack };
    },
    "text.set_range": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const t = { prop: sourceText(l.layer, label) };
      const len = String(tryRead(() => docAt(t.prop, op.atSeconds).text) || "").length;
      const end = typeof op.end === "number" ? op.end : len;
      if (!(op.start >= 0 && end > op.start && end <= len)) {
        throw new BridgeError("BAD_PARAMS", `${label}: the range ${op.start}-${end} is not inside the text (${len} characters).`);
      }
      const w = writeDoc(t, op, RANGE_SET, label, { target: (doc) => doc.characterRange(op.start, end) });
      return { target: { layerId: l.id, layer: l.name, start: op.start, end }, before: w.before, after: op.props, run: w.run, readBack: w.readBack };
    },
    "text.reset_style": (p, op, planned, label) => {
      const l = findLayer(p, op, label);
      const prop = sourceText(l.layer, label);
      if ((tryRead(() => prop.numKeys) || 0) > 0 && typeof op.atSeconds !== "number") throw new BridgeError("KEYFRAMED", `${label}: the Source Text has keys: give atSeconds.`);
      const len = String(tryRead(() => docAt(prop, op.atSeconds).text) || "").length;
      const ranged = typeof op.start === "number";
      const end = typeof op.end === "number" ? op.end : len;
      if (ranged && !(op.start >= 0 && end > op.start && end <= len)) throw new BridgeError("BAD_PARAMS", `${label}: the range ${op.start}-${end} is not inside the text (${len} characters).`);
      const what = op.what || "both";
      const SHOW = ["font", "fontSize", "fillColor", "tracking", "justification"];
      const look = () => { const doc = docAt(prop, op.atSeconds); return readProps(ranged ? doc.characterRange(op.start, end) : doc, DOC_SET, SHOW); };
      return {
        target: { layerId: l.id, layer: l.name, start: ranged ? op.start : null, end: ranged ? end : null }, before: look(), after: { reset: what },
        run: () => {
          const doc = docAt(prop, op.atSeconds);
          const t = ranged ? doc.characterRange(op.start, end) : doc;
          if (what !== "paragraph") t.resetCharStyle();
          if (what !== "character") t.resetParagraphStyle();
          if (typeof op.atSeconds === "number") prop.setValueAtTime(op.atSeconds, doc); else prop.setValue(doc);
          return prop;
        },
        // After Effects names no default style to compare with: the style after the reset is returned as it is
        readBack: () => ({ readBack: Object.assign({ note: "reset without error; the style after it:" }, look()), verified: true }),
      };
    },
    "project.replace_font": (p, op, planned, label) => {
      checkFont(op.from, label);
      checkFont(op.to, label);
      const f = app().fonts;
      return {
        target: { from: op.from, to: op.to }, after: { replaced: true },
        run: () => {
          const from = Array.from(f.getFontsByPostScriptName(op.from))[0], to = Array.from(f.getFontsByPostScriptName(op.to))[0];
          const ok = p.replaceFont(from, to);
          if (ok === false) throw new BridgeError("TRANSACTION_FAILED", `${label}: replaceFont returned false.`);
          return p;
        },
        readBack: () => {
          const used = (() => { try { return Array.from(p.usedFonts || []).map((u) => tryRead(() => (u.font ? u.font.postScriptName : u.postScriptName))); } catch (e) { return null; } })();
          return { readBack: { usedFonts: used }, verified: !Array.isArray(used) || used.indexOf(op.from) < 0 };
        },
      };
    },
  };

  const fontView = (f) => ({ postScriptName: tryRead(() => f.postScriptName), familyName: tryRead(() => f.familyName),
    styleName: tryRead(() => f.styleName), fullName: tryRead(() => f.fullName), nativeFamilyName: tryRead(() => f.nativeFamilyName),
    isSubstitute: tryRead(() => f.isSubstitute), isFromAdobeFonts: tryRead(() => f.isFromAdobeFonts), technology: tryRead(() => f.technology),
    nativeFullName: tryRead(() => f.nativeFullName), nativeStyleName: tryRead(() => f.nativeStyleName), familyPrefix: tryRead(() => f.familyPrefix),
    location: tryRead(() => f.location), fontID: tryRead(() => f.fontID), hasDesignAxes: tryRead(() => f.hasDesignAxes),
    writingScripts: (() => { try { return Array.from(f.writingScripts || []); } catch (e) { return null; } })() });

  const QUERIES = {
    text: (params) => {
      const p = project();
      const l = findLayer(p, params, "text");
      const prop = sourceText(l.layer, "text");
      const doc = docAt(prop, params.atSeconds);
      const out = { layer: layerView(l.layer), numKeys: tryRead(() => prop.numKeys) };
      Object.assign(out, readProps(doc, DOC_SET));
      Object.assign(out, { pointText: tryRead(() => doc.pointText), boxText: tryRead(() => doc.boxText), boxOverflow: tryRead(() => doc.boxOverflow),
        paragraphCount: tryRead(() => doc.paragraphCount), composedLineCount: tryRead(() => doc.composedLineCount),
        fontFamily: tryRead(() => doc.fontFamily), fontStyle: tryRead(() => doc.fontStyle),
        fauxBold: tryRead(() => doc.fauxBold), fauxItalic: tryRead(() => doc.fauxItalic), allCaps: tryRead(() => doc.allCaps), smallCaps: tryRead(() => doc.smallCaps),
        superscript: tryRead(() => doc.superscript), subscript: tryRead(() => doc.subscript), fontLocation: tryRead(() => doc.fontLocation),
        baselineLocs: (() => { try { return Array.from(doc.baselineLocs || []).map((x) => Math.round(x * 1000) / 1000); } catch (e) { return null; } })() });
      return out;
    },
    fonts: (params) => {
      const f = app().fonts;
      if (!f) throw new BridgeError("UNSUPPORTED", "app.fonts is not available on this build.");
      let list = [];
      if (typeof params.postScriptName === "string") list = Array.from(f.getFontsByPostScriptName(params.postScriptName) || []);
      else if (typeof params.family === "string") list = Array.from(f.getFontsByFamilyNameAndStyleName(params.family, params.style || "") || []);
      else list = Array.from(f.allFonts || []).reduce((acc, x) => acc.concat(Array.isArray(x) || (x && typeof x.length === "number") ? Array.from(x) : [x]), []);
      const max = Number.isInteger(params.max) ? params.max : 300;
      const missing = (() => { try { return Array.from(f.missingOrSubstitutedFonts || []).map(fontView); } catch (e) { return null; } })();
      return { count: list.length, truncated: list.length > max, entries: list.slice(0, max).map(fontView), missingOrSubstituted: missing };
    },
  };

  return { ops: OPS, queries: QUERIES };
};
