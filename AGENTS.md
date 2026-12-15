# Agent instructions: cv-blinder

cv-blinder turns a real CV (PDF, DOCX, TXT or Markdown) into a blind CV. It removes
contact data before any model sees the text, and a gate deletes any PDF that still
holds a removed value. `README.md` has the design. `CLAUDE.md` and
`.github/copilot-instructions.md` point here; edit only this file.

## Hard rules

1. **Never commit candidate data.** Keep source CVs and every output outside this
   repo. Do not write CVs, `.blind.json`, `.slide.json`, PDF or HTML output into it.
   Use only fictional text in tests and examples.
2. **Never write an API key into a file.** Set it as an environment variable.
3. **Never use `--force`** to get past the gate. A gate failure means the PDF holds
   something that must not ship. Show the error to the user and stop.

## Install

1. Install [`uv`](https://docs.astral.sh/uv/).
2. Install Google Chrome, Microsoft Edge or Chromium. The PDF is printed with it.
3. Optional: install Poppler (`pdftotext`). Without it the gate reads the PDF with
   `pdfplumber`.
4. In the repo folder run `uv sync`. `uv` downloads Python 3.14 if it is missing.

## Run

```sh
uv run cv-blind --help
uv run cv-blind examples/jane-doe-cv.txt \
  --model fake/examples/jane-doe-cv.extracted.json --out /path/outside/repo
```

The `fake` provider replays a recorded JSON reply, so that command needs no key and no
network. For a real run set `LLM_PROVIDER`, `LLM_MODEL` and an API key (see
`README.md`, Configuration).

## Verify

`uv run pytest -q` must end with `passed` and no `failed`. Tests that need Chrome skip
when it is missing.
