# Book Translator (English PDF -> Persian PDF, fully local)

Five agents run in order. The **orchestrator** (`./book`) runs one stage, then stops so you can check and fix the files. Run it again to go on.

| # | Agent | Model | Output you can edit |
|---|---|---|---|
| 1 | Reader (extract) | none | `01_extract/chapters/NN.en.md`, `01_extract/book.json` |
| 2 | Terminologist (glossary) | gemma4:26b | `02_glossary/glossary.csv`, `02_glossary/style.md` |
| 3 | Translator | translategemma:27b (falls back to gemma4:26b) | `03_translate/NN.fa.md` |
| 4 | Editor | gemma4:26b (fast MoE) + Persian typography rules | `04_edit/NN.fa.md`, `04_edit/NN.fa.report.md` |
| 5 | Typesetter | headless Chrome + Vazirmatn font, 2 passes + overlay | `05_typeset/book.pdf`, `qa_report.json`, `review.json` |

## Use

```sh
cd ~/.kiro/crew/workspace/book-translator
./book check                          # Ollama models + Chrome present?
./book start ~/Books/mybook.pdf --name mybook   # stage 1, then pause
./book run mybook                     # next stage, then pause
./book run mybook --auto              # everything left, no pauses
./book status mybook
```

Fix and redo:

```sh
./book run mybook --from edit         # after changing glossary.csv or drafts
./book stage translate mybook --only 03 --force   # one chapter again
```

Translate and edit show live bars: whole stage (with ETA and speed), current chapter, the step running now, and counters (model calls, cached, retries, fixes). From a second terminal:

```sh
./book status mybook --watch
```

Each stage skips chapters whose files are newer than their inputs. The translator caches each paragraph, so a stop (Ctrl-C) resumes where it left off.

## Persian quality checks (edit stage)

- **Style rules** (`bookfa/rules.py`): 12 rules against machine Persian (plain verbs, no calqued «یک» or «توسط», no filler, no em dash, keep every number and hedge) plus book rules (names by sound, units stay, one register per speaker). They are in the gemma4 editor prompt and in the gemma4 retry translator prompt.
- **Linter** (`bookfa/vendor/persian_lint.py`, MIT, copied unchanged): fixes Arabic letters, digits, punctuation, half-spaces. It also flags, but never changes, phrases such as «به عنوان», «توسط», «میباشد». Flags go to the end of each `04_edit/NN.fa.report.md`. Run it on any time: `./book lint mybook` writes `lint.md`.
- **Back-translation check** (off by default, `"backtranslate_every": 6` turns it on): for every 6th edit window, gemma4 translates the edited Persian back to English without seeing the original, then compares with the original. Number, name, unit, negation or hedge changes land in "Needs your review". Set `"backtranslate_every": 0` in `config.json` to turn it off, `1` to check every window. It adds about 15 to 20% to edit time (estimate).
- **Style brief** now also records narration register, dialogue register and «شما / تو» default.

Ideas come from [persianskills](https://github.com/a-ahandani/persianskills) (MIT); the linter is from its `persian-translation` skill, see `bookfa/vendor/NOTICE.txt`.

## Edit speed

The editor returns only small replacements (`old` -> `new`) instead of rewriting every paragraph, because writing text is the slow part (about 11 tokens/s on the dense gemma4:31b I first used). A replacement that does not match the text is listed in the report instead of costing another call. Windows run `parallel` at a time. The edit model is `models.editor` (default `gemma4:26b`, a mixture-of-experts model with about 4B active parameters per token; install with `ollama pull gemma4:26b`).

## Polish (stage 5)

The editor only fixes what the model notices, so many rule breaks survived (for example 296 em dashes, 220 «به عنوان», 124 «توسط» in Protocols). Polish finds every break by code (`bookfa/style_fix.py`), sends only those paragraphs to the model with the exact phrases to fix, and applies the small replacements. A replacement is rejected if it does not touch a flagged phrase, changes a number, or removes or adds too many words. Any em dash left is then fixed by code. It works on the current `04_edit` files, so hand edits stay; the old files are kept in `04_edit/before_polish/`. Report: `04_edit/polish_report.md`.

```sh
./book run mybook --from polish      # polish, then a new PDF
```

## Structure (Reader)

The Reader reads the font size and weight of every line in the PDF (`bookfa/headings.py`). Lines larger than the body text, or whole bold lines, are headings. Lines of one heading that the PDF wrapped are joined. Sizes, largest first, give levels: chapter (from the PDF bookmarks), section (`##`), sub-section (`###`). Short bold ALL-CAPS lines such as "SLEEP PROTOCOL" or lines ending in ":" are labels, printed as small lines above a title. The result is saved in `01_extract/headings.json`.

A book that was extracted before this change keeps its paragraph files (so translations stay aligned). The typesetter still uses `headings.json` for levels and joins split headings. Headings that the old Reader glued into a body paragraph stay as they are; re-extract (`./book stage extract <book> --force`) only for a new book.

## Typesetting (spec)

- Trim `vaziri` 170x240 mm (or `roqe` 145x215 mm) in `config.json` -> `typeset.trim`. Mirrored margins: inner 22, outer 18, top 22, bottom 24 mm.
- Front matter: cover, half title, title page, copyright page (from `publisher`, `year`, `isbn`, `translator_fa` in `01_extract/book.json`; empty fields are left out), front sections (Disclaimer, Dedication...), contents (2 levels, dotted leaders, Persian digits).
- Chapters open on odd (right-hand) pages. Blank pages are added where needed and have no header or number. The page count is padded to a multiple of 4.
- Running headers: book title on even pages, chapter title on odd pages, none on chapter-start pages. Page numbers in Persian digits at the outer bottom corner. Body pages are numbered from 1.
- Body: 11.5 pt Vazirmatn, leading 1.55, justified, first-line indent 6 mm (none after headings, labels, lists, quotes), widows/orphans 2, headings kept with the next line.
- Normalization: the linter's fixes, a non-breaking space between a number and its unit (۲۰ میلی‌گرم), English runs isolated as LTR so punctuation stays on the right side.
- How: pass 1 measures where every heading lands (PDF bookmarks), pass 2 adds the blank pages and the contents numbers, then headers and numbers are printed as an overlay PDF and merged (Chrome cannot reset the page counter or hide a header on the first page of a chapter).
- `qa_report.json`: fonts embedded, trim size, chapters on odd pages, clean blank pages, contents numbers = real pages, no heading alone at the bottom of a page, page count, no Arabic ي/ك, no Latin digits in Persian text, text unchanged. Any error stops the build.
- `review.json` (nothing is changed): nested or dense parentheses, long asides, repeated English terms in parentheses, short lists, mixed list punctuation, long headings, level jumps, unclear half-spaces.
- Test one part: `./book stage typeset mybook --only 03,04`.

## Book style (from a professional Persian book)

- Header: page number at the outer edge, a bar, then the book title (even pages) or the chapter title (odd pages). No footer. Blank pages stay empty.
- Chapter opener: «فصل ۱» in digits, title right-aligned, a thin rule, text starts on the same page.
- Boxes: labels such as WHAT TO DO, KEY POINT, CAUTION open a shaded box (when the section is up to `box_max_chars`). Labels such as HOW IT WORKS and COMMON QUESTIONS become a dark band. Lists: `typeset.box_labels`, `typeset.band_labels`.
- Bold lead-ins: a short phrase before «:» is bold; questions under COMMON QUESTIONS are bold.
- Pictures: taken from the source PDF (`01_extract/images/`), placed before the paragraph that follows them, in a thin frame; a short line right under the picture becomes the bold caption. Covers, full-page art, icons and repeated ornaments are skipped.
- Lists: «۱-» and «-» marks.

## Always cleaned (every book)

- Endnote numbers glued into the text ("…عملکرد ما.۱۲ ما…") are removed: the Reader drops them from the English before translation, and the typesetter removes them from older translations (it uses the English to know which numbers are notes; real numbers like ۲۴.۵ or CO2 stay).
- Spaced en dashes used as sentence dashes ( – ) are fixed like em dashes; ranges such as ۱۰–۲۰ stay.
- Headings the PDF split over two lines: the Reader joins them before translation. For an older translation, polish translates the whole title once (`04_edit/heading_fixes.json`) and the typesetter uses it.

## Audio book (tiny-ava)

```sh
./book audio mybook                 # voice mana (studio human); --voice parisa, --speed 1.1, --only 04,05
```

Persian speech, fully offline on the CPU, with [tiny-ava](https://github.com/mallahyari/tiny-ava) v2 (the browser worker is ported to Python in `bookfa/tts.py`). It reads the same cleaned text as the PDF; numbers are said as Persian words (۲۴.۵ -> بیست و چهار ممیز پنج, ۱۰٪ -> ده درصد). Output in `07_audio/`: one MP3 per chapter and one `.m4b` audiobook with chapter marks. The models (46 MB) are downloaded once to `models/tiny-ava/`. Speed here: about 40 minutes of audio per minute of work. Terms such as «پروتکل» and the glossary words always use the pronunciation they get when read alone (the model sometimes reads «پروتکل» as porotakel inside a sentence). To set a pronunciation yourself, add `word<TAB>pronunciation` to `data/pronunciations.tsv` (all books) or `books/<book>/pronunciations.tsv`. Only one audio run per book at a time (lock file); a chapter's MP3 appears only when it is complete. Credit: "Powered by tiny-ava (Mehdi Allahyari / OncillaAI)" — model weights CC BY 4.0.

## Rules for hand edits

- One paragraph per block, blank line between blocks. `NN.fa.md` must keep the same number of paragraphs as `NN.en.md`.
- `#` = chapter title, `##` = sub-heading.
- In `book.json`: `"skip": true` leaves a section out. Set `title_fa`, `author_fa` and `translator_fa` for the cover.
- The glossary CSV opens in Excel. Your rows win when the glossary is rebuilt.

## Settings

Glossary and translate send `parallel` model calls at once (default 3). The translator saves bad paragraphs and retries them all with gemma4 at the end, so the two models do not swap in and out mid-run. Ollama must allow 3 calls at once; set this once, then quit and reopen Ollama:

```sh
launchctl setenv OLLAMA_NUM_PARALLEL 3
```

Create `config.json` to change models, parallel calls or page size, for example:

```json
{ "models": { "translator": "translategemma:12b" }, "page": { "width": "17cm", "height": "24cm" } }
```
