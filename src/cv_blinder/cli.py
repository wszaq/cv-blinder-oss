"""`cv-blind` — real CV in, branded blind CV out.

cv-blind "Jane Doe CV.pdf" --headline "Digital Transformation Leader"
cv-blind ./inbox --out ./blinds          # batch; keeps going past failures
cv-blind in.pdf --model openai/llama3.3  # any provider, per run
cv-blind in.pdf --html-only              # review, hand-edit, then --from-html
cv-blind blind.docx --already-blind --name "Sam T"   # reformat an anonymised CV
cv-blind in.pdf --from-json old.blind.json --brand neutral   # re-print, never re-extracts
cv-blind in.pdf --from-json b.json --from-slide-json s.json --brand <slide-brand>  # no model at all
"""

from pathlib import Path
from typing import Annotated

import typer

from .brand import BRANDS, DEFAULT_BRAND
from .brand import resolve as resolve_brand
from .gate import GateFailed
from .ingest import SUPPORTED, IngestError
from .llm import LLMConfig, LLMError
from .pipeline import Outputs, from_html, from_json, run

app = typer.Typer(add_completion=False, help=__doc__)


def _echo_result(out: Outputs) -> None:
    typer.secho(f"  ✅ {out.cv.filename_stem}", fg=typer.colors.GREEN)
    for path in (out.pdf, out.html, out.json, out.slide, out.qa):
        if path:
            typer.echo(f"     {path}")
    if out.cv.dropped:
        typer.echo(f"     {len(out.cv.dropped)} items removed by policy — see the QA report")
    if out.slide:
        typer.secho(
            "     one slide is a selection — read “Left off the slide” in the QA report",
            fg=typer.colors.YELLOW,
        )
    for clash in out.collisions:
        # Red rather than yellow, and spelled out here rather than left to the QA file:
        # a batch's ref codes are the one defect that reading each document cannot find,
        # and the 2026-08-14 set went to the staffing desk before anyone noticed.
        typer.secho(
            f"     🔴 ref code {clash.ref_code} is not unique — "
            + ("two different candidates" if clash.certain else "printed by 2 or more documents")
            + ": "
            + ", ".join(sorted(i.path.name for i in clash.identities)),
            fg=typer.colors.RED,
        )


@app.command()
def main(
    source: Annotated[Path, typer.Argument(help="A CV file, or a folder of them.")],
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output folder.")] = None,
    headline: Annotated[
        str | None,
        typer.Option(help="Document headline. Defaults to the candidate's own title line."),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(help='Candidate name, when detection fails: --name "Jane Doe".'),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option(help="Provider and model for this run, e.g. anthropic/claude-opus-5."),
    ] = None,
    preserve_labels: Annotated[
        bool, typer.Option(help="Keep each source's own section headings instead of normalising.")
    ] = False,
    html_only: Annotated[
        bool, typer.Option("--html-only", help="Stop before the PDF, for review or hand-editing.")
    ] = False,
    from_html_file: Annotated[
        bool, typer.Option("--from-html", help="Treat the source as reviewed HTML and print it.")
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Keep the PDF even if the PII gate fails. Last resort.")
    ] = False,
    about_style: Annotated[
        Path | None,
        typer.Option(help="File of approved ABOUT paragraphs, used as the house voice."),
    ] = None,
    already_blind: Annotated[
        bool,
        typer.Option(
            "--already-blind",
            help="Source was anonymised by hand: reformat it onto the house template.",
        ),
    ] = False,
    keep_full_name: Annotated[
        bool,
        typer.Option(
            "--keep-full-name",
            help="Keep the candidate's full name. Default-brand output only; other PII is removed.",
        ),
    ] = False,
    brand: Annotated[
        str,
        typer.Option(help=f"Design system to print in: {', '.join(sorted(BRANDS))}."),
    ] = DEFAULT_BRAND.name,
    ref_codes: Annotated[
        Path | None,
        typer.Option(
            "--ref-codes",
            help=(
                "Registry of issued ref codes (JSON). Gives the second Jan K. a "
                "distinct code and keeps it forever. Holds real names: keep it outside the repo."
            ),
        ),
    ] = None,
    from_json_file: Annotated[
        Path | None,
        typer.Option(
            "--from-json",
            help="Re-print this stored .blind.json instead of extracting. Never re-extracts.",
        ),
    ] = None,
    from_slide_file: Annotated[
        Path | None,
        typer.Option(
            "--from-slide-json",
            help="Reuse this reviewed .slide.json selection instead of choosing again.",
        ),
    ] = None,
) -> None:
    out_dir = out or (source.parent if source.is_file() else source) / "blinds"
    style = about_style.read_text(encoding="utf-8") if about_style else ""
    try:
        printing_in = resolve_brand(brand)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None

    if keep_full_name and printing_in.name != DEFAULT_BRAND.name:
        raise typer.BadParameter(
            f"--keep-full-name is available only for {DEFAULT_BRAND.name} output."
        )
    if keep_full_name and from_html_file:
        raise typer.BadParameter("--keep-full-name needs the source CV, not --from-html.")

    if from_html_file:
        typer.echo(from_html(source, out_dir, force=force))
        return

    parsed_name = _parse_name(name)

    if from_slide_file and not from_json_file:
        raise typer.BadParameter(
            "--from-slide-json reuses a selection made from a stored .blind.json, so it "
            "goes with --from-json. A fresh extraction produces a different document."
        )

    # Deliberately before LLMConfig.from_env: a re-print re-extracts nothing, so it
    # must not require an API key to be in the environment — unless the brand prints
    # a single slide, where the content still has to be chosen to fit it.
    if from_json_file:
        if not source.is_file():
            raise typer.BadParameter("--from-json re-prints one CV, so source must be a file.")
        chooses = printing_in.layout == "slide" and from_slide_file is None
        config = LLMConfig.from_env(model) if chooses else None
        how = f"{config.provider}/{config.model}, fitting one slide" if config else "no model call"
        typer.echo(f"{printing_in.name} ← {from_json_file.name} ({how}) → {out_dir}")
        _echo_result(
            from_json(
                source,
                from_json_file,
                out_dir,
                brand=printing_in,
                name=parsed_name,
                already_blind=already_blind,
                html_only=html_only,
                force=force,
                config=config,
                slide_json=from_slide_file,
                keep_full_name=keep_full_name,
            )
        )
        return

    config = LLMConfig.from_env(model)
    typer.echo(f"{config.provider}/{config.model} · {printing_in.name} → {out_dir}")

    sources = _collect(source)
    if not sources:
        raise typer.BadParameter(
            f"No CVs in {source} (looking for {', '.join(sorted(SUPPORTED))})."
        )

    failures: list[tuple[Path, str]] = []
    for path in sources:
        typer.echo(f"\n{path.name}")
        try:
            _echo_result(
                run(
                    path,
                    out_dir,
                    headline=headline,
                    name=parsed_name,
                    preserve_labels=preserve_labels,
                    html_only=html_only,
                    force=force,
                    config=config,
                    about_style=style,
                    already_blind=already_blind,
                    brand=printing_in,
                    ref_codes=ref_codes,
                    keep_full_name=keep_full_name,
                )
            )
        # A batch must not stop because one CV is a scan or one model call fell
        # over; the summary at the end says exactly which ones need another look.
        except (IngestError, LLMError, GateFailed, ValueError) as exc:
            typer.secho(f"  ❌ {exc}", fg=typer.colors.RED)
            failures.append((path, str(exc).splitlines()[0]))

    if failures:
        typer.echo(f"\n{len(failures)} of {len(sources)} failed:")
        for path, reason in failures:
            typer.echo(f"  {path.name}: {reason}")
        raise typer.Exit(1)


def _parse_name(raw: str | None) -> tuple[str, str] | None:
    if not raw:
        return None
    parts = raw.split()
    if len(parts) < 2:
        raise typer.BadParameter('--name needs a first and last name: --name "Noel Hartley"')
    return parts[0], parts[-1]


def _collect(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    if not source.is_dir():
        raise typer.BadParameter(f"{source} does not exist.")
    return sorted(
        p for p in source.iterdir() if p.suffix.lower() in SUPPORTED and not p.name.startswith(".")
    )
