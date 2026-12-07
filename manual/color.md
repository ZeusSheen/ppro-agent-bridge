# Matching skin tone and softening skin

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Matching skin tone and softening skin (Lumetri over `set_params`)

For footage from two shoots cut together, or a speaker who should look fresher: a measured grade written as Lumetri
sliders. Premiere's Color Match button is UI only, and matching the whole picture to the reference would also recolour
shirts and streets; match the FACE, part of the way. Done live on 27.1 build 49 (17 Nov 2026).

- **What UXP takes.** `set_params` with `"matchName": "AE.ADBE Lumetri"` adds Lumetri Color when the clip has none.
  Names are in Premiere's UI language, so address by index (130 params on 27.1): 14 temperature, 15 tint,
  16 saturation, 19 exposure, 20 contrast, 21 highlights, 22 shadows, 23 whites, 24 blacks, 42 vibrance, 41 Creative
  sharpen; HSL Secondary: 88 show mask, 95 denoise, 96 blur, 101-105 its own temperature, tint, contrast, sharpen and
  saturation. Not settable: the HSL key's colour pickers 84-86 (`Illegal Parameter type`), the Look and LUT assets
  (128, 129), the curves.
- **Measure.** `export_frames` one frame per piece before anything changes. No face detector is needed: the face is the
  largest skin-coloured blob in the upper part of the frame (Cb 85-128, Cr 134-175, R > G); give it a box where the
  background is skin-coloured too (a warm wall), and drop the brightest 8 % and darkest 15 % (shine, eye sockets). Take
  the Lab mean and keep that pixel set: a graded frame is measured on the SAME pixels, because a strong grade pushes the
  face out of the skin test.
- **Target.** Group the clips by source clip AND by light (the same clip in the sun and under an awning are two
  groups). Aim each group at the reference's hue only part of the way: the reference's light (a golden-hour backlight)
  is not in the new footage, and a global temperature shift colours everything. Example: reference skin hue 60°, new
  footage 21-48° → all groups to 47-54°, the shaded ones lifted about 7 L.
- **Fit on Premiere's own frames**, one calibration clip per group: fixed contrast -5, highlights -10, shadows +10
  (softer eye bags), then temperature, tint and exposure from a finite-difference Jacobian (probe steps 20, 15 and
  0.4; three or four frames per measurement) and a damped update. Each of four groups landed within 0.6 dE after ONE
  update: 5 renders a group. Shaded clip: temperature +27, tint -12, exposure +0.56; the same clip in the sun: +11.5,
  -9.4, +0.16.
- **Apply on the clips themselves**, never on an adjustment layer: that would recolour titles and captions above the
  footage. A cut-out copy of a clip on an upper track gets the same values as the clip under it, or the person shows
  against the background. Do every version of the sequence. Clips whose project item is an Enhance Speech result
  report an empty `mediaPath`: pick them by clip name.
- **Softening.** The HSL key cannot be set, and with no key the HSL Secondary sliders act on the whole picture.
  Denoise (95) is edge-preserving: 70 smooths pores, fine lines and red blotches and leaves eyes and hair; 100 starts
  to look waxy. HSL sharpen (104) at -30 softens a little more. Creative sharpen (41) at -100 is a plain blur: do not
  use it. For skin only, the user picks the key with the eyedropper in Premiere and pastes the effect onto the other
  clips; the slider values stay.
- **Show it.** Before / grade / grade + softening, the face cropped 1:1, one column per group. Say that every probe
  and every clip is an undo step (some 60 for 11 clips in two sequences), and that it is a correction of light and
  texture: lines get shallower, they do not go.
