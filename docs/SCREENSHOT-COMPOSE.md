# Screenshot compose

`screenshot-compose render` turns the pictures `device-capture shot` took into store screenshots: a background (one colour or a two-colour gradient), a device frame drawn in code (or a frame picture of your own, or none), and a caption above or below it, one set of captions per language. It writes new PNG files into a folder you name and nothing else. The capture pictures are never changed, nothing goes into a store pack, and nothing is sent anywhere.

The drawing needs macOS: a small Swift helper ([`delivery/compose_render.swift`](../delivery/compose_render.swift)) draws with Core Graphics and Core Text. It is compiled once on your Mac with `/usr/bin/xcrun swiftc` (Xcode or the Command Line Tools) into the StoreGate workspace, `tools/compose-render-<16 hex of its source's SHA-256>`, and reused. Before compiling, the command checks that the Mac's memory pressure is normal and that no other build is running, as `build` does, and stops other processes never. Line breaking, sizes, colours and every check are done in Python ([`delivery/compose.py`](../delivery/compose.py), [`delivery/compose_layout.py`](../delivery/compose_layout.py)); the helper only measures and draws what it is told.

## Use it

```bash
python3 delivery/storegate.py screenshot-compose render <release ID> --from <capture folder> --template templates/screenshot-compose.example.json --out <new folder>
```

- `--from` is the `--out` of `device-capture shot`: `NN.png` files, or one folder per language. Language folders and `--locale`, `--locale-map` and `--pick` work as in `device-capture import`: a folder is matched to one of the release's listing languages, and a language no table entry ties to one is refused, never guessed.
- `--template` is a JSON file (below). [`templates/screenshot-compose.example.json`](../templates/screenshot-compose.example.json) is a starting point.
- `--out` must be a new folder or an empty one, outside the StoreGate workspace, this repository and any store pack (`07_submission`, `02_images`). The pictures go to `<out>/<width>x<height>/<locale>/NN.png`, keeping the capture's numbers. One run is one folder, so what you look at afterwards is exactly what that run made. This differs from `device-capture shot`, which adds numbered pictures to a folder that may hold others.
- `--size 1290x2796` draws at another size. Without it each picture keeps its capture's size. For the App Store the size must be one Apple's page lists ([`data/store-screenshot-sizes.json`](../data/store-screenshot-sizes.json)) and of the same kind of device as the capture: an iPhone capture is never drawn onto an iPad canvas. For Google Play it must be inside one of the ranges ([`data/store-play-screenshot-rules.json`](../data/store-play-screenshot-rules.json)). A capture is only scaled to fit inside the frame, keeping its shape; it is never stretched or cropped, and a capture drawn larger than it was taken is warned.
- `--font <file>` uses a font file of your own (`.ttf`, `.otf`, `.ttc`, `.otc`). No font is bundled. Without it the macOS system font for the language is used (Hiragino for Japanese).

The result lists each file with its size in bytes, SHA-256, the SHA-256 of the capture it came from, the text sizes chosen, the number of lines, the contrast and the scale, plus warnings, notes and counts to check. Open every picture and look at it before you use it: the command cannot tell whether the screen it frames is the one you meant.

## The caption copy

The captions are part of the listing, in each language's listing folder:

```
listing/<platform>/<locale>/screenshot_captions.json
```

```json
{
  "version": 1,
  "captions": {
    "01": {"headline": "写真をすばやく整理", "subtitle": "アルバムを自動でまとめます"},
    "02": {"headline": "やることを\nひと目で"}
  }
}
```

- The keys are the capture's two-digit numbers. Every picture composed needs a headline; the subtitle is optional. `\n` forces a line break.
- A language whose file is missing stops the run and is named. A caption is never filled in from another language, copied from another picture or machine-translated: write it.
- `start --finish` writes an empty file of this shape in each listing language folder. It never overwrites one that exists.
- `python3 scripts/metadata-audit.py <metadata-dir> --claims-from listing/ios/ja/screenshot_captions.json` lists the counts the captions state, as for any screenshot manuscript.

## What stops a run, and what only warns

Nothing is written unless every picture passes every check. When one stops, the reason names the language and the picture.

| Check | Stops | Warns or notes | Where the rule comes from |
|---|---|---|---|
| Wording | A finding `scripts/metadata-audit.py` marks high on any caption: a ranking or price word, another platform (App Store), placeholder text, profanity. A price, a discount or "free" (StoreGate's pattern) | Emoji, ALL CAPS, future promises (medium in the audit). The words Google Play's page asks to avoid in screenshots (Best, #1, Top, New, Discount, Sale, Million Downloads, the calls to action, and StoreGate's Japanese list). Counts, to check against the app | The audit's own rules, run through the same function (`text_findings`), so they live in one place. Apple 2.3.7, 2.3.10, 2.3.14; Google Play's preview assets page and Metadata policy ([`data/store-screenshot-composition.json`](../data/store-screenshot-composition.json)) |
| Fit | A caption that does not fit the width, the template's line count or its height share at the smallest size the template allows. A word (or a run of Thai, Lao, Khmer or Burmese, which need a dictionary to break) wider than a line | | The text is never cut short and never gets an ellipsis. The headline and subtitle shrink together, in whole pixels, to their `min_size` |
| Characters | A character no font can draw (tofu) | With `--font`, characters the file lacks that another font drew | |
| Contrast | Text below WCAG 2.1's 4.5:1, or 3:1 for large text, against every part of the background behind it (a gradient is sampled along its line) | | StoreGate's own readability criterion, not a store rule |
| Text size | A template whose `min_size` is under StoreGate's floor: 0.045 of the picture's shorter side for the headline, 0.032 for the subtitle | | StoreGate's own criterion. "Large text" is 0.042 of the shorter side, or 0.033 when bold: StoreGate's reading of WCAG's 18 pt and 14 pt bold on a 430 pt wide phone screen |
| Google Play text share | Captions covering more than 20% of the picture (the sum of each line's width times its height) | | Google Play's preview assets page |
| Size and file | An output size the store does not list or that is out of range; a capture of another kind of device (App Store); a PNG over 8 MiB | A capture drawn larger than it was taken | Apple's screenshot specifications and Google Play's ranges, as `device-capture import` reads them |
| Frame | | A frame on Google Play pictures: Google's page lists device imagery among the things to avoid. The generated frame on App Store pictures: Apple's marketing guidelines ask that a generic device carry no details unique to Apple (the generated frame draws a rounded slab and the screen, no notch, island or buttons); the page does not say whether this covers App Store screenshots. A frame picture of your own: whether you may use it is yours to confirm | Apple's marketing guidelines; Google Play's preview assets page |

Right-to-left languages (Arabic, Hebrew, Persian, Urdu and a few more) are set with a right-to-left base direction, and `"align": "start"` puts them on the right. Japanese and Chinese break between characters with the usual line-start and line-end rules (`。、」ー` and small kana never start a line, `「（` never end one, `……` and `——` stay together); the sets are StoreGate's reading of the classes JIS X 4051 lists. Latin and other spaced scripts break only at spaces.

## The template

Every value is optional except `version`; what is left out takes the default shown in [`templates/screenshot-compose.example.json`](../templates/screenshot-compose.example.json). Lengths are shares of the picture's shorter side, so one template fits every size. An unknown key is refused, so a misspelt one never passes silently.

- `background`: `{"type": "solid", "color": "#RRGGBB"}`, or `{"type": "gradient", "colors": ["#RRGGBB", "#RRGGBB"], "angle": 180}` with the angle read as CSS reads it (0 towards the top, 90 towards the right, 180 towards the bottom).
- `margin` (around the picture), `spacing` (between the caption and the device).
- `caption`: `position` (`top` or `bottom`), `align` (`center` or `start`), `color` (opaque), `line_spacing`, `gap` (between headline and subtitle), `max_height` (share of the picture's height), and for `headline` and `subtitle` each: `weight` (`bold` or `regular`), `size`, `min_size`, `max_lines`. `"caption": null` draws no text and needs no copy.
- `frame`:
  - `{"type": "generated", "color", "bezel", "radius", "screen_radius", "shadow": {"color": "#RRGGBBAA", "blur", "offset"}}` draws a plain rounded device.
  - `{"type": "image", "path": "frame.png", "screen": [x, y, width, height], "screen_radius"}` takes your own PNG (a path relative to the template), whose screen area is transparent, and the screen's place in it in pixels. The screen must have the capture's shape (within 1%); the frame picture is drawn over the capture.
  - `{"type": "none", "radius", "shadow"}` draws the capture with rounded corners only.

## The same input gives the same picture

The PNG is written by `compose.py`, not by the helper: 8-bit RGB (colour type 2, no alpha), an sRGB chunk, and nothing that changes from run to run (no time, no text chunk). The capture and the frame picture are copied into a private temporary folder before drawing, so the helper draws exactly the bytes whose SHA-256 the result reports. Two runs with the same inputs on the same Mac give byte-identical files.

## Checks only a real Mac can answer

The unit tests ([`delivery/test_compose.py`](../delivery/test_compose.py)) replace the helper with a fake one, so the following were checked on a real Mac.

| Question | How it was checked | Result |
|---|---|---|
| The helper compiles and its two modes work | `xcrun swiftc -O` on macOS 27.2 with Swift 6.4.2, then `measure` and `render` by hand | Checked on 2026-12-13. Compiled in about 6 seconds on an idle Mac (77 seconds for the whole first run, compile included, at a load average near 100). A 4×3 gradient with a 1×1 green square at the top left came back as 36 bytes with the green pixel first: rows are top first and the colours are right. |
| Japanese is drawn in Hiragino and the line-breaking rules hold | `render` on a 1290×2796 synthetic capture with `写真を「すばやく」整理。ワンタップで共有できる` and a two-sentence subtitle | Checked on 2026-12-13 by looking at the picture. The fonts used were `.HiraKakuInterface-W6` and `-W4` with `.SFNS` for Latin. `。` stayed at the end of the first line, `、` and `っ` did not start a line, and the lines came out of similar length. |
| English breaks at spaces and Arabic is drawn right to left | The same run in `en-US` and `ar-SA` | Checked on 2026-12-13 by looking at the pictures. English broke between words only; Arabic was set in `.SFArabic` and read right to left, centred. |
| The output is what the store takes, and the same input gives the same bytes | `inspect_png` on the six pictures, then a second run into another folder | Checked on 2026-12-13: 1290×2796, colour type 2, no alpha, 198 to 265 KB each; all six byte-identical between the two runs; the capture unchanged. |
| The stops hold on real fonts | One picture each with U+0378, a pale caption colour, `--font /System/Library/Fonts/Supplemental/Arial.ttf` with Japanese text, and a 45-letter word | Checked on 2026-12-13: U+0378 stopped and was named; the pale colour stopped at 1.55:1 against the 3:1 needed; Arial drew, with the Japanese characters reported as drawn by another font; the long word stopped. Nothing was written for the three stops. |

Not checked on a real Mac: a frame picture of your own, a Google Play run on a real emulator capture, an iPad capture, Thai or other scripts without spaces, and how a picture looks once uploaded to a store.

## Not covered yet

- Putting composed pictures into the store pack, with a record of where each came from, and seeing them go stale when the capture, the copy or the template changes.
- Several sizes in one run, and a contact sheet to look at all of them at once.
- The Google Play feature graphic.
- Reading the text inside a capture (an address, "test", "lorem ipsum") before it is framed.
