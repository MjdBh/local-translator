# Book Translator (English PDF -> Persian PDF, fully local)

Five agents run in order. The **orchestrator** (`./book`) runs one stage, then stops so you can check and fix the files. Run it again to go on.

| # | Agent | Model | Output you can edit |
|---|---|---|---|
| 1 | Reader (extract) | none | `01_extract/chapters/NN.en.md`, `01_extract/book.json` |
| 2 | Terminologist (glossary) | gemma4:26b | `02_glossary/glossary.csv`, `02_glossary/style.md` |
| 3 | Translator | translategemma:27b (falls back to gemma4:26b) | `03_translate/NN.fa.md` |
| 4 | Editor | gemma4:26b (fast MoE) + Persian typography rules | `04_edit/NN.fa.md`, `04_edit/NN.fa.report.md` |
| 5 | Typesetter | headless Chrome + Vazirmatn font | `05_typeset/<book>.fa.pdf` |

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
