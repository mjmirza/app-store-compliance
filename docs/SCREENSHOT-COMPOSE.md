# Screenshot compose

`screenshot-compose render` turns the pictures `device-capture shot` took into store screenshots: a background (one colour or a two-colour gradient), a device frame drawn in code (or a frame picture of your own, or none), and a caption above or below it, one set of captions per language. It writes new PNG files into a folder you name and nothing else. The capture pictures are never changed, nothing goes into a store pack, and nothing is sent anywhere.

The drawing needs macOS: a small Swift helper ([`delivery/compose_render.swift`](../delivery/compose_render.swift)) draws with Core Graphics and Core Text. It is compiled once on your Mac with `/usr/bin/xcrun swiftc` (Xcode or the Command Line Tools) into the Launch Tower workspace, `tools/compose-render-<16 hex of its source's SHA-256>`, and reused. Before compiling, the command checks that the Mac's memory pressure is normal and that no other build is running, as `build` does, and stops other processes never. Line breaking, sizes, colours and every check are done in Python ([`delivery/compose.py`](../delivery/compose.py), [`delivery/compose_layout.py`](../delivery/compose_layout.py)); the helper only reports the word boundaries the system finds, where a capture holds text of the kinds below and the pixels of the parts of a capture the frame hides, measures and draws what it is told.

## Use it

```bash
python3 delivery/launchtower.py screenshot-compose render <release ID> --from <capture folder> --template templates/screenshot-compose.example.json --out <new folder>
```

- `--from` is the `--out` of `device-capture shot`: `NN.png` files, or one folder per language. Language folders and `--locale`, `--locale-map` and `--pick` work as in `device-capture import`: a folder is matched to one of the release's listing languages, and a language no table entry ties to one is refused, never guessed.
- `--template` is a JSON file (below). [`templates/screenshot-compose.example.json`](../templates/screenshot-compose.example.json) is a starting point.
- `--out` must be a new folder or an empty one, outside the Launch Tower workspace, this repository and any store pack (`07_submission`, `02_images`). The pictures go to `<out>/<width>x<height>/<locale>/NN.png`, keeping the capture's numbers. One run is one folder, so what you look at afterwards is exactly what that run made. This differs from `device-capture shot`, which adds numbered pictures to a folder that may hold others.
- `--from` can be given more than once, one capture folder each, for example the iPhone pictures and the iPad pictures. A folder may start with the pack folder its pictures are for: `--from iphone=<folder>`, `--from ipad=<folder>`, `--from phone=<folder>`, `--from tablet-7=<folder>` (the folders of `device-capture import --slot`). The sizes then go only to that kind of device, the folder is written in the record, and the import puts the pictures there without asking again. For the App Store, `iphone=` stands for the iPhone captures: each output size goes to the folder Launch Tower's convention gives it (`iphone` for the large Dynamic Island sizes, `iphone-medium` for the medium ones), and a size the convention does not place stays in the folder named. For Google Play this is the way to say which pictures are tablet pictures: a pixel size cannot. With several folders, `--locale` names the language of the folders without language folders and `--locale-map` maps the language folders of the others.
- `--size 1290x2796` draws at another size. Without it each picture keeps its capture's size. `--size` can be given more than once: each size is drawn from every capture of its kind of device (an iPhone size from the iPhone captures, an iPad size from the iPad ones; for Google Play, from the folders named for a pack folder whose range holds it, or from every capture when no folder is named). A size no capture takes, a capture no size fits, and two captures that would give the same output file each stop the run. For the App Store the size must be one Apple's page lists ([`data/store-screenshot-sizes.json`](../data/store-screenshot-sizes.json)) and of the same kind of device as the capture: an iPhone capture is never drawn onto an iPad canvas. For Google Play it must be inside one of the ranges ([`data/store-play-screenshot-rules.json`](../data/store-play-screenshot-rules.json)). A capture is only scaled to fit inside the frame, keeping its shape; it is never stretched or cropped, and a capture drawn larger than it was taken is warned.
- `--font <file>` uses a font file of your own (`.ttf`, `.otf`, `.ttc`, `.otc`). No font is bundled. Without it the macOS system font for the language is used (Hiragino for Japanese).

Beside the pictures the run writes:

- `NN.compose.json` beside each picture: what it was drawn from (the capture's path and SHA-256, the template's, that picture's caption entry's, the frame picture's and the font's when used, and the helper's version) and what was measured.
- `compose-sheet.json`: every picture of the run with its record's hash, the warnings and the notes.
- `contact-sheet.html`: one page with every picture by language and size, its caption as text and its source. It loads nothing from elsewhere. Look at this page before the import.

The result lists each file with its size in bytes, SHA-256, the SHA-256 of the capture it came from, the text sizes chosen, the number of lines, the contrast and the scale, plus warnings, notes and counts to check. Open every picture and look at it before you use it: the command cannot tell whether the screen it frames is the one you meant.

## Into the store pack

```bash
python3 delivery/launchtower.py device-capture import <release ID> --from <the render --out folder>
```

`device-capture import` takes a `render` folder only as its sheet says. Every picture must be listed in `compose-sheet.json`, unchanged, with its record beside it, and the sheet must be for this release; a picture added to the folder, a changed picture or record, `--locale` or `--locale-map` stops the plan. Each picture goes to the language it was drawn for and to the pack folder named with `--from` (or to the one `--slot` names, or, for the App Store, to the one its size decides, as for a capture). The plan shows `contact-sheet.html` as the page to look at, and its value covers the sheet too, so one `--reviewed` value takes every picture on the page.

The image manifest keeps each picture's record as `composed`. `resume` reads it: when the capture, that picture's caption or the template changed after the import, the screenshots check turns `stale` and names the picture and what changed; when one of them is gone, it says the change cannot be checked. Editing another picture's caption leaves the others current.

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
| Wording | A finding `scripts/metadata-audit.py` marks high on any caption: a ranking or price word, another platform (App Store), placeholder text, profanity. A price, a discount or "free" (Launch Tower's pattern) | Emoji, ALL CAPS, future promises (medium in the audit). The words Google Play's page asks to avoid in screenshots (Best, #1, Top, New, Discount, Sale, Million Downloads, the calls to action, and Launch Tower's Japanese list). Counts, to check against the app | The audit's own rules, run through the same function (`text_findings`), so they live in one place. Apple 2.3.7, 2.3.10, 2.3.14; Google Play's preview assets page and Metadata policy ([`data/store-screenshot-composition.json`](../data/store-screenshot-composition.json)) |
| Fit | A caption that does not fit the width, the template's line count or its height share at the smallest size the template allows. A word of a spaced script (Latin and the like) wider than a line | | The text is never cut short and never gets an ellipsis. The headline and subtitle shrink together, in whole pixels, to their `min_size`. A Japanese phrase or a Chinese, Thai, Lao, Khmer or Burmese word wider than a line is broken between its characters instead (below) |
| Characters | A character no font can draw (tofu) | With `--font`, characters the file lacks that another font drew | |
| Contrast | Text below WCAG 2.1's 4.5:1, or 3:1 for large text, against every part of the background behind it (a gradient is sampled along its line) | | Launch Tower's own readability criterion, not a store rule |
| Text size | A template whose `min_size` is under Launch Tower's floor: 0.045 of the picture's shorter side for the headline, 0.032 for the subtitle | | Launch Tower's own criterion. "Large text" is 0.042 of the shorter side, or 0.033 when bold: Launch Tower's reading of WCAG's 18 pt and 14 pt bold on a 430 pt wide phone screen |
| Google Play text share | Captions covering more than 20% of the picture (the sum of each line's width times its height) | | Google Play's preview assets page |
| The app in use | | The app's screen covering less than 35% of the picture. A capture that is nearly one colour (the same colour over 99% of it, the `device-capture shot` check), which may be a launch screen or a screen shot before the app drew | Apple 2.3.3 asks screenshots to show the app in use. 35% is Launch Tower's own guide, not a store number |
| Size and file | An output size the store does not list or that is out of range; a capture of another kind of device (App Store); a PNG over 8 MiB | A capture drawn larger than it was taken | Apple's screenshot specifications and Google Play's ranges, as `device-capture import` reads them |
| Text in the capture | | An email address, a phone number, or placeholder words (test, debug, lorem ipsum and similar, below) read in a capture, named by kind and by place in the capture's pixels. The text itself is never shown, written or logged. A capture whose text could not be read is noted | Apple 2.1(a) asks for placeholder text to be scrubbed before submission, and 2.3.9 for fictional account information instead of a real person's data ([`data/store-screenshot-composition.json`](../data/store-screenshot-composition.json)). What is looked for is Launch Tower's own: neither page lists words or patterns, and no Google Play page was read for this |
| Hidden by the frame | | Content of the capture that the screen's rounded corners or a frame picture hide (below): the picture, the place (a corner or an edge), the box in the capture's pixels and how many pixels differ from that place's background. What the content is, is never said. When the hidden parts could not be read, a note says they were not checked | Launch Tower's own check and thresholds, not a store rule |
| Frame | | A frame on Google Play pictures: Google's page lists device imagery among the things to avoid. The generated frame on App Store pictures: Apple's marketing guidelines ask that a generic device carry no details unique to Apple (the generated frame draws a rounded slab and the screen, no notch, island or buttons); the page does not say whether this covers App Store screenshots. A frame picture of your own: whether you may use it is yours to confirm | Apple's marketing guidelines; Google Play's preview assets page |

Right-to-left languages (Arabic, Hebrew, Persian, Urdu and a few more) are set with a right-to-left base direction, and `"align": "start"` puts them on the right. Latin and other spaced scripts break only at spaces.

Japanese, Chinese, Thai, Lao, Khmer and Burmese write words without spaces, so the helper asks macOS where the words are: Core Foundation's `CFStringTokenizer` (word boundaries, with the caption's language), a system framework, so nothing is added to Launch Tower. Python then decides:

- Thai, Lao, Khmer, Burmese and Chinese break between words.
- Japanese breaks between phrases (文節). The tokenizer gives words and no part of speech (`小さな|タイマー|で|集中|できる`, `表示|さ|れ|ます`), so Launch Tower joins them by its own rules ([`delivery/compose_layout.py`](../delivery/compose_layout.py), `japanese_phrases`): particles, auxiliary verbs and inflections stay with the word before them, する and できる with a noun in kanji or katakana before them, いる with the て form, お and ご with the word after them, a number with its counter, and a run of katakana or of kanji words together. `小さなタイマーで集中できる` therefore breaks as `小さな / タイマーで / 集中できる`, never `小 / さな`. The rules are an approximation, not a dictionary of phrases: a compound the tokenizer splits oddly (`お気に / 入りを`) can still break inside it, so put a `\n` where a break must go.
- A phrase or word wider than a whole line is broken between its characters only then: one at a time for Japanese and Chinese, and for Thai, Lao, Khmer and Burmese by character with its marks (a vowel or tone mark never starts a line, a Thai or Lao vowel written before its consonant never ends one, and a Khmer or Burmese stacked consonant stays with its sign).
- The line-start and line-end rules hold everywhere, between phrases and inside a broken one: `。、」ー` and small kana never start a line, `「（` never end one, `……` and `——` stay together. The sets are Launch Tower's reading of the classes JIS X 4051 lists.
- When the lines are balanced to similar lengths, the width never goes below a phrase that fits, so balancing never breaks a phrase.
- A line break written into the caption (`\n`) is always kept.

The boundaries come from the macOS on which the picture is drawn. They are the same for the same input on the same Mac; another macOS version may find other words.

## Text inside a capture

Before a capture is framed, the helper reads its text with Apple's Vision framework (`VNRecognizeTextRequest` at the accurate level, without language correction, in the picture's listing language and English), a system framework, so nothing is added to Launch Tower. Each capture is read once per run, whatever the number of sizes drawn from it.

- What is looked for ([`delivery/compose.py`](../delivery/compose.py), `SCAN_RULES`): an email address; a phone number, as a run of digit groups or what Foundation's `NSDataDetector` takes for one, with at least 9 digits so that a time (9:41), a date (2026-12-14) or a price does not count; and placeholder words: test, testing, tester, tests, debug, debugging, lorem ipsum, dolor sit amet, placeholder, dummy, todo, fixme (whole words, any case: `Latest` is not `test`), テスト, デバッグ and ダミー.
- What comes back: the helper returns only the kind of each match and its box in the capture's pixels, from the top left. The text it read never leaves the helper: it is not returned, written to a file, printed or put in an error message, and `compose_helper.py` refuses an answer that carries anything else. The warning names the capture, the kind and the box; the picture's record (`NN.compose.json`, under `checks.text_in_capture`) keeps the same kinds and boxes, and the result counts them in `text_scan`.
- What it means: a warning, never a stop. A match is a place to look, not a finding that the data is real; reading misses text (small, faint or stylised type) and finds some that is not there. Look at each place in `contact-sheet.html`; if it is a real person's address or number, or placeholder text, take the capture again with fictional data (Apple 2.3.9). Nothing is cut out or blurred for you.
- If Vision cannot read a capture, the run goes on and a note says the text was not checked.
- The same capture gives the same findings on the same Mac. Another macOS version may read text differently.

## What the frame hides

The screen's rounded corners, and a frame picture of your own, cover part of the capture. Before the pictures are written, the run looks at what they cover, so that a clock, a battery or a corner handle cut by the frame is warned.

- Where: a pixel of the capture is hidden when its centre lies more than half an output pixel outside the screen's corner arc, or under a pixel of the frame picture that is at least half opaque (alpha 128 or more). The hidden pixels are grouped into nine places, the four corners, the four edges and the middle, by thirds of the capture.
- What: in each place the most common colour is taken for its background, and a pixel counts when one of its channels differs from that colour by more than 48. A place with 4 such pixels or more is a finding. The thresholds are Launch Tower's own.
- What comes back: the helper returns the pixels of the hidden places only (mode `pixels`; helper protocol 4), never the whole capture, and Python judges them. The warning names the picture, the capture it came from, the places, each with its box in the capture's pixels from the top left and the number of pixels found, and the template keys to change: `frame.screen_radius` or `frame.tablet.screen_radius` for the generated frame, `frame.radius` or `frame.tablet.radius` for `none`, and the frame picture's transparency, `frame.screen` or `frame.screen_radius` for your own. The colours and what the content is are never said. The picture's record keeps the same places under `checks.hidden_content`, each written item carries `hidden_content`, and the result counts them in `hidden_check` (`checked` or `unchecked`, the pictures looked at and the findings).
- What it means: a warning, never a stop. A photo, a map or a pattern that runs into the corner is found as well, and may be fine to cut. Look at each place in `contact-sheet.html` before the import.
- If the hidden parts cannot be read, the run goes on and a note says they were not checked.

## The template

Every value is optional except `version`; what is left out takes the default shown in [`templates/screenshot-compose.example.json`](../templates/screenshot-compose.example.json). Lengths are shares of the picture's shorter side, so one template fits every size. An unknown key is refused, so a misspelt one never passes silently.

- `background`: `{"type": "solid", "color": "#RRGGBB"}`, or `{"type": "gradient", "colors": ["#RRGGBB", "#RRGGBB"], "angle": 180}` with the angle read as CSS reads it (0 towards the top, 90 towards the right, 180 towards the bottom).
- `margin` (around the picture), `spacing` (between the caption and the device).
- `caption`: `position` (`top` or `bottom`), `align` (`center` or `start`), `color` (opaque), `line_spacing`, `gap` (between headline and subtitle), `max_height` (share of the picture's height), and for `headline` and `subtitle` each: `weight` (`bold` or `regular`), `size`, `min_size`, `max_lines`. `"caption": null` draws no text and needs no copy.
- `frame`:
  - `{"type": "generated", "color", "bezel", "radius", "screen_radius", "shadow": {"color": "#RRGGBBAA", "blur", "offset"}, "tablet": {"bezel", "radius", "screen_radius"}}` draws a plain rounded device.
  - `{"type": "image", "path": "frame.png", "screen": [x, y, width, height], "screen_radius"}` takes your own PNG (a path relative to the template), whose screen area is transparent, and the screen's place in it in pixels. The screen must have the capture's shape (within 1%); the frame picture is drawn over the capture.
  - `{"type": "none", "radius", "shadow", "tablet": {"radius"}}` draws the capture with rounded corners only.
  - `tablet` holds the values tablet pictures are drawn with: iPad captures, and for Google Play the captures of a folder named `tablet-7=` or `tablet-10=` with `--from` (a pixel size cannot tell a Google Play tablet capture from a phone one). A share of the shorter side that suits a phone is too round for a tablet: the example's phone values make an iPad's screen corner about twice as many of the capture's pixels round as an iPhone's, and cut the time and the battery of a 13-inch iPad. Without `tablet` the generated frame draws tablets with `radius` 0.035 and `screen_radius` 0.013 and the `none` frame with `radius` 0.013, Launch Tower's own values that keep the status bar of an iPad Pro 13-inch whole; a key left out of a `tablet` you write takes the frame's own value, so `"tablet": {}` draws tablets like phones. A frame picture of your own has no `tablet`: its screen is where you drew it. The result and each record say which values a picture took (`device`: `phone` or `tablet`).

## The same input gives the same picture

The PNG is written by `compose.py`, not by the helper: 8-bit RGB (colour type 2, no alpha), an sRGB chunk, and nothing that changes from run to run (no time, no text chunk). The capture and the frame picture are copied into a private temporary folder before drawing, so the helper draws exactly the bytes whose SHA-256 the result reports. Two runs with the same inputs on the same Mac give byte-identical files.

## The Google Play feature graphic

```bash
python3 delivery/launchtower.py screenshot-compose feature <release ID> --template templates/feature-graphic.example.json --out <new folder> [--icon <square PNG>]
```

For a Google Play release, `feature` draws the 1024×500 feature graphic for each listing language (or the ones named with `--locale`, more than once) from:

- the app name in the listing, `listing/android/<locale>/name.txt`;
- the catchphrase the person writes in the same caption file, beside the screenshot captions:

  ```json
  {
    "version": 1,
    "captions": {"01": {"headline": "..."}},
    "feature": {"catchphrase": "..."}
  }
  ```

  `"catchphrase": null` draws the name alone. A missing `feature` entry or an empty catchphrase stops the run and names the file; it is never filled in from another language;
- the app icon with `--icon`, optional: a square PNG, drawn with rounded corners beside the text (on the right for a right-to-left language). Google's page advises against prominent branding like the icon, because the icon is shown beside the graphic, so the result repeats that advice when an icon is used.

The size and the format (1024×500, JPEG or 24-bit PNG without alpha) are read from `PLAY-FEATURE-GRAPHIC` in [`data/store-screenshot-composition.json`](../data/store-screenshot-composition.json), taken from Play Console Help; the graphic is not drawn without that entry. The name and the catchphrase go through the same checks as a caption: the listing audit's wording rules, the price pattern (a stop), Google's words to avoid for a feature graphic, Free among them (`PLAY-FEATURE-AVOID-TERMS`, a warning), font coverage, and fitting without cutting.

These values are Launch Tower's own, because a phone shows the graphic about a third of its width and Google's page gives no figures for them:

| | Launch Tower's value |
|---|---|
| Smallest text | 9% of the height for the name and 6% (30 px) for the catchphrase in the example template; a template under 8% and 6% is refused |
| Contrast | 4.5:1 for every line. At the size a phone shows it, no line is WCAG's large text |
| Margin | 12% of the height around the text in the example template (the page names cutoff zones but gives no figures) |
| Background colour warned | Each colour with all channels at 240 or more (near white), or all at 72 or less within 16 of each other (black or dark grey), after Google's advice to avoid colours that blend into the store |

The template ([`templates/feature-graphic.example.json`](../templates/feature-graphic.example.json)) has `"kind": "feature"` and its own keys: `background`, `color`, `align` (`center`, or `start` beside the icon), `margin`, `line_spacing`, `gap`, `icon` (`size`, `radius`, `gap`), `name` and `catchphrase` (`weight`, `size`, `min_size`, `max_lines`). Sizes are shares of the height.

The output is `<out>/1024x500/<locale>/01.png` with its record, `compose-sheet.json` and `contact-sheet.html`, as for `render`. `device-capture import <ID> --from <that folder>` puts each language's graphic into the pack's `02_images/screenshots/google-play/feature/<locale>/shot-01.png`. A language that already has one is refused; once the name, the catchphrase, the icon or the template changed, `--replace-stale` replaces it (see [Replacing a picture that went stale](#replacing-a-picture-that-went-stale)). The record keeps the hashes of the template, the icon, the font, the name and the catchphrase, so `resume` turns the screenshots check `stale` when one of them changes.

## Replacing a picture that went stale

`resume` turns the screenshots check `stale` and names the picture when its capture, caption, template, frame picture or font (for the feature graphic: the name, the catchphrase or the icon) changed after the import. Compose again into a new folder, then replace the old pictures with the new ones, in the same two calls as an import:

```bash
python3 delivery/launchtower.py device-capture import <ID> --from <the new render or feature folder> --replace-stale
python3 delivery/launchtower.py device-capture import <ID> --from <the new render or feature folder> --replace-stale --reviewed <value>
```

- **Which pictures.** A new picture replaces the one in the pack drawn for the same language, pack folder, capture number and size, and only when that one is stale. The pack's record says which one: the capture number is the caption's number, or the capture's file name (the feature graphic has one per language). A picture whose inputs did not change, or can no longer be read, is not touched, and a new picture with no stale counterpart is not added; both are listed in `skipped` with the reason, and stale pictures left without a replacement are named in `notes`. Two pictures of the pack with the same language, folder, number and size are refused, because which to replace cannot be told.
- **The plan writes nothing.** Each item has `replaces` (the old file, its hash, what changed, and the name it will be kept under), and `review.replaces` lists the old files to open beside the contact sheet. The value also covers each old picture's hash, so an old picture that changed after the plan gives another value.
- **Nothing is deleted.** The old file is kept beside itself as `shot-NN.png.<12 hex digits of its hash>.bak`, the way the manifest is kept (`image-manifest.json.<hash>.bak`); a copy already there with the same bytes is reused, and one with other bytes stops the plan. The new picture takes the old one's name and order, and its manifest entry takes the old entry's place, so the order of the listing stays as it was. The pack's check reads only the files the manifest lists, so a `.bak` file is not sent anywhere.
- **The undo.** If a step fails or the pack's check does not accept the new pictures, every new file is removed, each old picture is put back on its name, the copies made by this run are removed (one that was there before stays) and the old manifest is restored, as for an import. An old picture that could not be put back is named with the copy it is kept in.
- `--replace-stale` takes only a folder `screenshot-compose` wrote; a folder of captures is refused, because the record is what ties a new picture to an old one. Pictures that are not stale but would look different (for example after a change to the helper's line breaking) are not replaced: that is not a change the record follows.

## Pictures made in tiger_screen_shot

Pictures drawn in tiger_screen_shot and put into the pack by its `taiga/render_to_pack.py` carry, in each manifest entry, an `osg` object: the board number, the base language, the editor's language and `texts`, the text elements on that picture in that language as the project declares them (`id`, `text`, `fontFamily`, and `inherited` for a language other than the base one). `resume` reads it in the screenshots check ([`delivery/osg_texts.py`](../delivery/osg_texts.py)) and lists what it found under `osg_texts`:

- **Stops.** Wording the listing audit marks critical or high, and a price, through the same function captions go through here (`compose.text_checks`). The screenshots check is `blocked` until the text is changed in tiger_screen_shot and the pictures are put in again.
- **Warnings.** The rest of those rules (emoji, ALL CAPS, words Google asks to avoid), counts to check against the app, text a language shows from the base language because it has none of its own (`inherited`; text with no letter, such as a version number, is left out), text a language left empty while the base language has some, and an element the base language shows that a language hides. A name that is not translated on purpose, such as the app name, is warned too: look and keep it.
- **Not looked at.** The pixels. Whether the text was drawn whole, inside its box and in a font that has its characters is not known from `osg`: the declared font may be swapped by language when the picture is drawn. Open the pictures. An entry whose `osg` cannot be read is counted and not checked.

## In the Mac app

The release screen of the Mac app shows the four steps under 掲載画像 for iOS and Google Play releases: 撮影 (`device-capture shot`), 加工 (`screenshot-compose render`), 目視 (the person, at `contact-sheet.html`) and 取り込み (`device-capture import`, with `--replace-stale` when the pack's pictures went stale). The right-hand 現在地 panel shows the same four under 積み込み when the next step is the screenshots. Where the release stands is read only from the pack's `screenshots` check: `pending` starts at 撮影, `stale` at 加工, `pass` is done, and anything else marks no step, because the capture and render folders are not known to the ledger. The commands are shown for copying, with `<…>` to fill in, and are never run from the screen: composing needs a template and a new folder, and the import needs the person's `--reviewed` after looking ([`desktop/Sources/DeliveryCommandText.swift`](../desktop/Sources/DeliveryCommandText.swift), `ScreenshotRoute`).

## Checks only a real Mac can answer

The unit tests ([`delivery/test_compose.py`](../delivery/test_compose.py)) replace the helper with a fake one, so the following were checked on a real Mac.

| Question | How it was checked | Result |
|---|---|---|
| The helper compiles and its two modes work | `xcrun swiftc -O` on macOS 27.2 with Swift 6.4.2, then `measure` and `render` by hand | Checked on 2026-12-13. Compiled in about 6 seconds on an idle Mac (77 seconds for the whole first run, compile included, at a load average near 100). A 4×3 gradient with a 1×1 green square at the top left came back as 36 bytes with the green pixel first: rows are top first and the colours are right. |
| Japanese is drawn in Hiragino and the line-breaking rules hold | `render` on a 1290×2796 synthetic capture with `写真を「すばやく」整理。ワンタップで共有できる` and a two-sentence subtitle | Checked on 2026-12-13 by looking at the picture. The fonts used were `.HiraKakuInterface-W6` and `-W4` with `.SFNS` for Latin. `。` stayed at the end of the first line, `、` and `っ` did not start a line, and the lines came out of similar length. |
| English breaks at spaces and Arabic is drawn right to left | The same run in `en-US` and `ar-SA` | Checked on 2026-12-13 by looking at the pictures. English broke between words only; Arabic was set in `.SFArabic` and read right to left, centred. |
| The output is what the store takes, and the same input gives the same bytes | `inspect_png` on the six pictures, then a second run into another folder | Checked on 2026-12-13: 1290×2796, colour type 2, no alpha, 198 to 265 KB each; all six byte-identical between the two runs; the capture unchanged. |
| The stops hold on real fonts | One picture each with U+0378, a pale caption colour, `--font /System/Library/Fonts/Supplemental/Arial.ttf` with Japanese text, and a 45-letter word | Checked on 2026-12-13: U+0378 stopped and was named; the pale colour stopped at 1.55:1 against the 3:1 needed; Arial drew, with the Japanese characters reported as drawn by another font; the long word stopped. Nothing was written for the three stops. |
| Several folders and sizes in one run, the contact sheet, the import and `stale` | `render` with `--from iphone=<the captures in ja, en-US and ar-SA>`, `--from ipad=<a synthetic 2064×2752 picture>` and `--size 1290x2796 --size 1206x2622 --size 2064x2752`, then `device-capture import` into an empty pack, then one subtitle changed | Checked on 2026-12-14: 13 pictures in about 8 seconds, each at its size, colour type 2, no alpha, at most 343 KB, its hash as the sheet says. The iPhone captures went to both iPhone sizes and the iPad picture only to the iPad size; 1290×2796 went to `iphone`, 1206×2622 to `iphone-medium` and 2064×2752 to `ipad`. `contact-sheet.html` listed all 13 and loaded nothing from elsewhere. One `--reviewed` value took all 13; changing the `ja` subtitle of picture 02 turned exactly its two pictures `stale` (captions) and left 11 current. A Japanese subtitle broke inside a word (`小` / `さな`), as line-breaking then knew no word boundaries; the row on phrases below checks the fix. |
| The feature graphic | `feature` for `ja-JP`, `en-US` and `ar` with a synthetic 512×512 icon with transparent corners and the example template, then `device-capture import` into an empty pack, then one name changed; then one run each with U+0378 and with 無料 in the catchphrase | Checked on 2026-12-14 by looking at the pictures: 1024×500, colour type 2, no alpha, 259 to 276 KB; the icon on the left and the text beside it for Japanese and English, the icon on the right and the text right-aligned for Arabic; contrast 5.72 to 6.37:1. The import put one graphic per language into `feature/<locale>/shot-01.png`, and changing the English name turned only that one `stale` (name). U+0378 and 無料 each stopped the run and nothing was written. The Japanese catchphrase broke inside a word (`まとめ` / `て`), as captions then did. |
| Japanese breaks between phrases, and Thai, Lao, Khmer and Burmese between words | `render` at 1290×2796 in `ja`, `th`, `ar-SA`, `en-US` and `zh-Hans`, and at 1080×1920 for Google Play in `lo-LA`, `km-KH`, `my-MM` and `th`; a second run of the same input into another folder; a run with `"align": "start"`, a two-line Arabic caption and a 31-letter katakana word; `feature` in `ja-JP` and `th` | Checked on 2026-12-14 on macOS 27.2.1 by looking at the pictures. `小さなタイマーで / 集中できる`, `アルバムを自動でまとめて、 / だれでもすぐに始められます`, `写真を「すばやく」整理。 / ワンタップで共有できる`; the feature catchphrase `毎日の記録をひとつにまとめて、 / いつでもすぐに見返せるノート`. Thai `จัดระเบียบรูปภาพ / ของคุณอย่างรวดเร็ว`, Khmer `រៀបចំរូបថតរបស់ / អ្នកយ៉ាងរហ័ស` and Burmese `သင့်ဓာတ်ပုံများ / ကို အမြန်စီစဉ်ပါ` broke between words, Chinese `快速整理你的 / 照片，一目了然` kept `照片` whole. Arabic stayed right to left on both lines, right-aligned. The katakana word, wider than a line, broke between characters with no `ー`, `ィ`, `ッ` or `ャ` at a line start. All 14 files of the two runs were byte-identical. |
| Text in a capture is found by kind and place, never quoted | A 1179×2556 capture drawn with the helper holding dummy lines (an `example.com` address, `03-1234-5678`, `+1 (555) 010-0199`, `TEST MODE`, `Lorem ipsum dolor sit amet`, `テスト用のデータです`, `Debug menu`, `9:41`, a date, a price in yen, `Latest updates`), read by `scan` three times | Checked on 2026-12-14 on macOS 27.2.1: 13 lines read; one address, two phone numbers and five placeholder places found, each with a box on its line; the time, the date, the price and `Latest updates` were not taken; the three answers were byte-identical, and none carried text. The first call after compiling took about 18 seconds (Vision loading its models), the next ones under a second. Then `render` of a 1290×2796 capture with dummy lines (an `example.com` address, `03-1234-5678`, `TEST MODE`, `Lorem ipsum dolor sit amet`, a date with a price in yen, `Latest updates`) and a capture with no text: one warning named the first capture with five places (one address, one number, three placeholder places), each on its line, and the other capture none; the result counted `text_scan` as 2 captures and 5 findings; none of the dummy text appeared in any file written; two runs were byte-identical. |
| Replacing a picture that went stale | `device-capture import` of six pictures drawn at 1290×2796 (`ja` 01 and 02, `th`, `ar-SA`, `en-US`, `zh-Hans`) into an empty pack, then the `ja` headline of picture 02 changed, `render` again into a new folder and `device-capture import --replace-stale` | Checked on 2026-12-14 on macOS 27.2.1. The pack's record, as `resume` reads it, turned exactly `ja/shot-02.png` `stale` (captions). The plan replaced that one and listed the other five in `skipped` as not stale; with its value the import wrote the new `shot-02.png` and kept the old one as `shot-02.png.<hash>.bak` with the same bytes as before, and the only other files that changed were the manifest and its own `.bak`. The pack's check found no problem and all six were current afterwards. The new picture, looked at, read `写真をすぐに整理して、 / 家族と共有できる`. |
| A real simulator and a real emulator capture, through to the pack | `device-capture shot --clean-status-bar` of the Settings app on an iPad Pro 13-inch (M5) simulator (iOS 27.2) and on an Android 15 emulator (API 35, 1080×2400), both booted for this check and shut down after it; `render` with the example template (for Google Play with `frame.type` `none`) and a `ja`/`ja-JP` caption; `device-capture import` into an empty pack | Checked on 2026-12-14 on macOS 27.2.1. The iPad picture went to `apple/ipad` at 2064×2752 and the Google Play one to `google-play/phone` at 1080×2400, each RGB without alpha (the Android capture had an alpha channel), and the copy in the pack had the same bytes as the rendered picture. `text_scan` read every capture and found nothing; the pack's record held each picture as current. Looked at: the headline broke as `小さなタイマーで / 集中できる` on both. On the iPad, the example template's screen corner (`screen_radius` 0.065) cut the status bar's time at the top left and the battery at the top right; the iPad's own corners are smaller than the iPhone's the example was made for, so lower `screen_radius` for iPad pictures, and look at the corners. At the time no check found this; the next row checks the fix. |
| Tablet values and what the frame hides | Captures of the Settings app (`device-capture shot --clean-status-bar`, which sets the time to 9:41 and a full battery) and of the Calendar app on an iPad Pro 13-inch (M5) simulator at 2064×2752 and an iPhone 16 Plus simulator at 1290×2796 (iOS 27.2), both booted for this check, shut down and deleted after it; `render` with `--size 2064x2752 --size 1290x2796` and the example template before and after `frame.tablet`, and once with `"tablet": {}` | Checked on 2026-12-14 on macOS 27.2.1 by looking at the pictures. Before: the iPad's screen corner, about 203 of the capture's pixels round, cut 9:41 to 41, cut the battery and the window handle at the lower right; the iPhone's, about 106 pixels round, reached no part of the status bar. After: the iPad's time, battery and handle whole, its frame and screen corners following each other; both iPhone pictures byte-identical to before. With `"tablet": {}` the iPad pictures were byte-identical to before and the check warned on both: the top left (53×21 pixels at x=51, y=22), the top right and the lower right of the first, and the same places on the second; the iPhone pictures and every picture of the example template gave no finding. The run took about 4 seconds once the helper was compiled. |

Not checked on a real Mac: a frame picture of your own, and how a picture looks once uploaded to a store.

## Not covered yet

- Replacing a picture that is not stale, or one the pack does not hold as a composed picture (a plain capture). Take it out of the pack and the manifest by hand.
- Telling whether what the frame hides matters. A photo or a pattern that runs into a corner is warned like a clock, and a mark within 48 of its background or smaller than 4 pixels is not found.
- Telling whether the framed screen is the one meant. The checks see only the size of the screen in the picture, a capture that is nearly one colour, and the kinds of text above.
- Telling whether an address or a number in a capture belongs to a real person, and finding names, faces or other personal data. Only the kinds above are looked for.
