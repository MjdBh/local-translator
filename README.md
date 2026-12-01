# Book Translator (English PDF -> Persian PDF, fully local)

Five agents run in order. The **orchestrator** (`./book`) runs one stage, then stops so you can check and fix the files. Run it again to go on.

| # | Agent | Model | Output you can edit |
|---|---|---|---|
| 1 | Reader (extract) | none | `01_extract/chapters/NN.en.md`, `01_extract/book.json` |
| 2 | Terminologist (glossary) | gemma4:31b | `02_glossary/glossary.csv`, `02_glossary/style.md` |
| 3 | Translator | translategemma:27b (falls back to gemma4:31b) | `03_translate/NN.fa.md` |
| 4 | Editor | gemma4:31b + Persian typography rules | `04_edit/NN.fa.md`, `04_edit/NN.fa.report.md` |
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
