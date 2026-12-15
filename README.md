# cv-blinder

## Overview

Turn a real CV into a blind CV. cv-blinder removes contact details and the surname before
any model sees the text. It prints a branded, self-contained A4 document and deletes the
PDF if any removed value is still in it.

The model is called once to read the CV into a fixed JSON schema. Everything after that
is deterministic code: the blinding policy, the HTML, the PDF and the gate. You can
change the model provider and the output keeps the same policy and layout.

## What it does

```
ingest -> scrub -> extract (LLM) -> blind -> render -> export -> gate
 text      PII       JSON           policy    HTML      PDF      pass / fail + QA report
```

| Stage | Module | What it does |
|---|---|---|
| 1 | `ingest.py` | PDF, DOCX, TXT or Markdown to text. A PDF with no text layer fails loudly. |
| 2 | `scrub.py` | Email, phone, URL, LinkedIn, street address and surname become placeholders. The literals are kept for the gate. |
| 3 | `extract.py` | Scrubbed text to a validated `CV` object. The only model call. It re-asks at most twice, only on measured evidence (schema failure or missing content). |
| 4 | `blind.py` | Pure policy: what is dropped, what is kept, the document order. |
| 5 | `render.py` | Jinja2 to one self-contained HTML file, with the fonts embedded. |
| 6 | `export.py` | Headless Chrome, Edge or Chromium prints the PDF. |
| 7 | `gate.py` | Hard PII gate, then a non-blocking QA report. |

Each CV produces four files: the PDF, the HTML it was printed from, a `.blind.json`
(the stored result, so you can re-print without a model call) and a `.qa.md` review
checklist.

## Quick start

You need [`uv`](https://docs.astral.sh/uv/) and Chrome, Edge or Chromium. The project needs Python 3.14 or later; `uv` downloads it if it is missing.

```sh
uv sync
uv run pytest -q
uv run cv-blind examples/jane-doe-cv.txt \
  --model fake/examples/jane-doe-cv.extracted.json --out ./out
```

The `fake` provider replays the recorded reply in `examples/`, so this run needs no API
key and no network. `examples/jane-doe-cv.txt` is a fictional CV.

## Usage

```sh
uv run cv-blind "Jane Doe CV.pdf" --headline "Head of Data Platforms"
uv run cv-blind ./inbox --out ./blinds            # a folder; continues past failures
uv run cv-blind in.pdf --model openai/my-model    # provider and model for one run
uv run cv-blind in.pdf --html-only                # stop before the PDF, to review
uv run cv-blind edited.html --from-html           # print a reviewed HTML file
uv run cv-blind in.pdf --from-json old.blind.json # re-print, no model call
uv run cv-blind in.pdf --keep-full-name           # keep the candidate's full name
uv run cv-blind blind.docx --already-blind --name "Sam T"
uv run cv-blind --help
```

- `--already-blind` reformats a CV that a person anonymised by hand. It waives only the
  need to find a surname. Contact data is still scrubbed and the gate still runs.
- `--keep-full-name` restores only the name. All other personal data is still removed.
- `--ref-codes FILE` keeps a registry of issued ref codes, so two candidates with the
  same initials get distinct codes. The file holds real names. Keep it outside the repo.
- `--force` keeps a PDF that failed the gate. Do not use it to get past a failure.

Exit codes: `0` every CV was printed; `1` at least one CV failed (the run continues
through a folder and lists the failures at the end); `2` invalid arguments.

## Configuration

Set these environment variables. Do not write a key into a file in the repo.

| Variable | Meaning |
|---|---|
| `LLM_PROVIDER` | `anthropic` (default), `openai`, `google` or `fake`. |
| `LLM_MODEL` | The provider's model id. Only `anthropic` has a default. `--model provider/model` overrides it for one run. |
| `LLM_API_KEY` | API key. If it is not set, the provider's own variable is used: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `GOOGLE_API_KEY`. |
| `LLM_BASE_URL` | A custom endpoint, for example Ollama, vLLM or a gateway. A key is then optional. |
| `LLM_MAX_TOKENS` | Output token limit. Default 16000. |
| `LLM_TIMEOUT` | Request timeout in seconds. Default 600. |

With provider `fake`, the model id is the path to a recorded JSON reply.

## Privacy model and gates

- The scrubber runs on your machine, before the model call. The model receives the CV
  text with contact details and the surname replaced by placeholders. It still receives
  the rest of the CV, including the first name, employers, roles and education. Use a
  provider and a data agreement that suit that content.
- Because the exact removed literals are known, the gate checks the finished PDF against
  them. It also sweeps for email, phone, URL and LinkedIn patterns and for unresolved
  placeholders. On any hit the PDF is deleted and the run fails.
- The QA report is advisory. It lists what the policy dropped, content that may be
  missing (a date-based completeness check and a check for untitled roles), possible
  ref code collisions, and anything a reviewer should read.
- The gate is a safety net, not a guarantee. Read the PDF before it goes out.
- Location, demographic rows, rate and salary lines are dropped by policy. Employer
  names are kept.

## Adding your own brand

A brand is three files in `src/cv_blinder/assets/` and one entry in
`src/cv_blinder/brand.py`:

- `<name>-tokens.css`: a `:root` block with the design system's own values.
- `<name>-theme.css`: a `:root` block that maps those values to the roles the template
  uses, all named `--cv-*` (see `neutral-theme.css` for the full list).
- `<name>-mark.svg`: the mark printed in the footer.

Then add a `Brand(...)` to `_ALL` in `brand.py`. The built-in `neutral` brand is the
template to copy. To embed a font, list its `@font-face` subsets in `Brand.font`. Embed
it: headless Chrome ignores a web font that it has to fetch, and the PDF silently falls
back to another face. The bundled Mulish font includes the latin-ext subset, which keeps
Polish and other Central European diacritics in one face.

`tests/test_render.py` checks that every `--cv-*` role the template uses is defined by
every registered brand.

## Layout

```
src/cv_blinder/        the pipeline, one module per stage
  assets/              neutral brand files, fonts/, live-editor.js
  templates/           cv.html.j2 and section.html.j2
  llm/                 provider adapters: anthropic, openai, google, fake
examples/              a fictional CV and a recorded model reply
scripts/audit_identities.py   find ref code collisions in a folder of finished CVs
tests/                 pytest suite
```

`brand.layout` can be `"document"` (multi-page A4, the only layout this repository ships
a template for) or `"slide"` (one 16:9 page per candidate). The slide pipeline code
(`condense.py`, the `SlideContent` schema) is present, but no slide template is shipped:
a brand that sets `layout="slide"` has to supply `templates/slide.html.j2`.

## Tests

```sh
uv run pytest -q
```

Tests that need Chrome skip when no browser is installed. The tests use fictional data.
The tests do not call a model provider; the `fake` provider replays recorded replies.

## Status

Early release. The PDF gate and the blinding policy
have test coverage. Extraction quality depends on the model you choose. The CV text
heuristics (name, phone and date detection) were tuned on English and Polish CVs. Expect
to review each output.

## License

[MIT](LICENSE). Third-party packages and the bundled Mulish font (SIL OFL 1.1) are listed
in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
