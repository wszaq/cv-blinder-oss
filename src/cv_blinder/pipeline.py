"""The seven stages, in order, for one CV.

Kept apart from `cli.py` so the pipeline can be tested and called as a library
without going through typer.
"""

from dataclasses import dataclass
from pathlib import Path

from .blind import blind
from .brand import DEFAULT_BRAND, Brand
from .condense import condense
from .export import to_pdf
from .extract import extract
from .certs import certifications
from .certs import missing as missing_certifications
from .gate import GateFailed, GateResult, enforce, pdf_text, qa_report
from .identity import Collision, collisions, issue, read_identities
from .ingest import ingest
from .llm import LLMConfig
from .render import render, strip_live_editor
from .schema import BlindCV, SlideContent
from .scrub import ScrubResult, scrub


@dataclass
class Outputs:
    pdf: Path | None
    html: Path
    json: Path
    qa: Path
    cv: BlindCV
    gate: GateResult
    #: Written only for a one-slide brand. Stored so an approved slide can be
    #: re-printed later without asking a model to choose the content again.
    slide: Path | None = None
    #: Other documents in the output folder printing this candidate's ref code. Not a
    #: property of this CV, which is why it cannot be found by reading it.
    collisions: tuple[Collision, ...] = ()


def run(
    source: Path,
    out_dir: Path,
    *,
    headline: str | None = None,
    name: tuple[str, str] | None = None,
    preserve_labels: bool = False,
    html_only: bool = False,
    force: bool = False,
    config: LLMConfig | None = None,
    about_style: str = "",
    already_blind: bool = False,
    brand: Brand = DEFAULT_BRAND,
    ref_codes: Path | None = None,
    keep_full_name: bool = False,
) -> Outputs:
    """ingest -> scrub -> extract -> blind -> render -> export -> gate.

    `already_blind` accepts a CV a human anonymised before it reached us and reformats
    it onto the house template. It waives only the requirement that a surname be
    findable — there is none to find. Every other stage runs unchanged, so contact
    details are still scrubbed and the exit gate still sweeps for the email or phone
    number the hand-anonymiser left behind.
    """
    scrubbed = _identify(source, name, already_blind)

    cv = blind(
        extract(scrubbed, config=config, about_style=about_style),
        headline=headline,
        preserve_labels=preserve_labels,
    )
    allowed_name = _apply_full_name(cv, scrubbed, brand, keep_full_name)

    # Outside `blind()`, which is pure and stays that way: a registry lookup is a read
    # of mutable state on disk, and the policy function's contract is that the same CV
    # always gives the same BlindCV. A re-print through `--from-json` needs no lookup —
    # the issued code is already stored in the document it reads.
    if ref_codes is not None and scrubbed.last_name:
        cv.ref_code = issue(ref_codes, f"{scrubbed.first_name} {scrubbed.last_name}", cv.ref_code)

    return _emit(
        cv,
        scrubbed,
        out_dir,
        brand=brand,
        html_only=html_only,
        force=force,
        config=config,
        allowed_name=allowed_name,
    )


def from_json(
    source: Path,
    blind_json: Path,
    out_dir: Path,
    *,
    brand: Brand = DEFAULT_BRAND,
    name: tuple[str, str] | None = None,
    already_blind: bool = False,
    html_only: bool = False,
    force: bool = False,
    config: LLMConfig | None = None,
    slide_json: Path | None = None,
    keep_full_name: bool = False,
) -> Outputs:
    """Re-print a stored stage-4 `BlindCV` — most usefully, in a different brand.

    **Extraction never re-runs here**, which is the whole reason this exists rather
    than a second full run: extraction is the only stage that can be wrong, it has
    twice lost content silently, and re-running it to change a design would risk
    shipping different facts than the set that was approved.

    `ingest` and `scrub` still run on the original CV, which is the other half of the
    point. They are deterministic and free, and they hand the gate the literal PII it
    removed the first time — so a re-print is checked exactly as hard as a fresh run.
    `from_html` cannot do this job twice over: it prints an HTML with the old brand
    already baked in, and its gate has only the untargeted sweeps to work with.

    One caveat, and it is new. A brand whose layout is a single slide has to *choose*
    what goes on it, and that choice is a model call — so a re-print into such a brand
    is not model-free, and needs a `config`. It still cannot invent: the only input is
    the approved `BlindCV`. Pass `slide_json` to reprint a slide whose selection has
    already been reviewed, and no model is called at all.
    """
    scrubbed = _identify(source, name, already_blind)
    cv = BlindCV.model_validate_json(blind_json.read_text(encoding="utf-8"))
    allowed_name = _apply_full_name(cv, scrubbed, brand, keep_full_name)
    slide = _stored_slide(slide_json)
    return _emit(
        cv,
        scrubbed,
        out_dir,
        brand=brand,
        html_only=html_only,
        force=force,
        config=config,
        slide=slide,
        allowed_name=allowed_name,
    )


def _apply_full_name(
    cv: BlindCV, scrubbed: ScrubResult, brand: Brand, keep_full_name: bool
) -> str | None:
    """Restore only the candidate name after extraction, for explicit named-CV requests."""
    if not keep_full_name:
        return None
    if brand.name != DEFAULT_BRAND.name:
        raise ValueError(f"keep_full_name is available only for {DEFAULT_BRAND.name} output")
    full_name = " ".join(part for part in (scrubbed.first_name, scrubbed.last_name) if part).strip()
    if not scrubbed.last_name or not full_name:
        raise ValueError("keep_full_name needs an identifiable full first and last name")
    cv.display_name = full_name
    return full_name


def _stored_slide(slide_json: Path | None) -> SlideContent | None:
    """An already-reviewed selection, refused if there is nothing on it.

    `condense()` rejects an empty slide when it generates one, but this path never
    calls it — that is the point of `--from-slide-json`. The empty `.slide.json` the
    2026-08-25 run wrote to disk is exactly the kind of file a reprint reaches for, so
    the check has to sit on the load as well as on the generation.
    """
    if slide_json is None:
        return None
    slide = SlideContent.model_validate_json(slide_json.read_text(encoding="utf-8"))
    if slide.is_empty():
        raise ValueError(
            f"{slide_json.name} holds an empty slide — no competencies, no background "
            "rows and no projects. Re-print without --from-slide-json to choose again."
        )
    return slide


def _identify(source: Path, name: tuple[str, str] | None, already_blind: bool) -> ScrubResult:
    scrubbed = scrub(ingest(source), source, name_override=name)
    if not scrubbed.last_name and not already_blind:
        raise ValueError(
            f"Could not identify the candidate's name in {source.name}. "
            'Pass --name "Firstname Lastname" — guessing would blind the wrong word. '
            "If this CV was already anonymised by hand and you want it reformatted onto "
            'the house template, pass --already-blind (with --name "Sam T" for '
            "the header)."
        )
    return scrubbed


def _emit(
    cv: BlindCV,
    scrubbed: ScrubResult,
    out_dir: Path,
    *,
    brand: Brand,
    html_only: bool,
    force: bool,
    config: LLMConfig | None = None,
    slide: SlideContent | None = None,
    allowed_name: str | None = None,
) -> Outputs:
    """Stages 5-7, shared by a full run and a re-print.

    Stage 4b sits at the front of this for a one-slide brand: that page is a fixed
    frame, so what goes on it has to be chosen before it can be rendered. The chosen
    content is written out beside the document, because the next re-print should not
    have to make the choice again — same reasoning as storing the `BlindCV`.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = cv.filename_stem
    html_path = out_dir / f"{stem}.html"
    json_path = out_dir / f"{stem}.blind.json"
    qa_path = out_dir / f"{stem}.qa.md"

    if brand.layout == "slide" and slide is None:
        slide = condense(cv, config=config)

    slide_path = None
    if slide is not None:
        slide_path = out_dir / f"{stem}.slide.json"
        slide_path.write_text(slide.model_dump_json(indent=2), encoding="utf-8")

    html = render(cv, brand=brand, slide=slide)
    html_path.write_text(html, encoding="utf-8")
    json_path.write_text(cv.model_dump_json(indent=2), encoding="utf-8")

    # After the write, so this document is part of the comparison rather than checked
    # against a folder it is not yet in. The scope is the output folder: that is the
    # set a reviewer hands over, and it is where the 2026-08-14 batch collided.
    clashes = tuple(c for c in collisions(read_identities(out_dir)) if c.ref_code == cv.ref_code)

    pages = 0
    if html_only:
        gate = GateResult()
        pdf_path = None
    else:
        pdf_path = to_pdf(html, out_dir / f"{stem}.pdf")
        gate = enforce(pdf_path, scrubbed, force=force, allowed_name=allowed_name)
        if slide is not None and not force:
            pages = slide_gate(cv, pdf_path)

    qa_path.write_text(
        qa_report(cv, scrubbed, gate, brand=brand, slide=slide, collisions=clashes, pages=pages),
        encoding="utf-8",
    )
    return Outputs(
        pdf=pdf_path,
        html=html_path,
        json=json_path,
        qa=qa_path,
        cv=cv,
        gate=gate,
        slide=slide_path,
        collisions=clashes,
    )


#: A slide-layout CV may run to at most two pages (house rule, 2026-12-15).
MAX_SLIDE_PAGES = 2


def slide_gate(cv: BlindCV, pdf_path: Path) -> int:
    """Fail a slide PDF that lost a certification or runs past MAX_SLIDE_PAGES.

    A certification the CV holds must reach the page (staffing desk rule, 2026-12-14).
    Same treatment as a leak: the PDF is deleted, so nobody sends it by mistake.
    Returns the page count.
    """
    text = pdf_text(pdf_path, layout=False)
    pages = text.rstrip("\f").count("\f") + 1
    problems = [
        f"  - certification missing: {name}"
        for name in missing_certifications(certifications(cv), text, pdf_text(pdf_path))
    ]
    if pages > MAX_SLIDE_PAGES:
        problems.append(f"  - {pages} pages, where at most {MAX_SLIDE_PAGES} are accepted")
    if problems:
        pdf_path.unlink(missing_ok=True)
        raise GateFailed("The slide PDF failed its checks and has been deleted:\n" + "\n".join(problems))
    return pages


def from_html(html_path: Path, out_dir: Path, *, force: bool = False) -> Path:
    """Print a reviewed (possibly hand-edited) HTML file.

    The original run's scrub literals are gone, so the gate runs on its
    untargeted sweep alone — weaker than a full run, but a hand edit is exactly
    where a phone number gets pasted back in, so it is not skipped.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    html = strip_live_editor(html_path.read_text(encoding="utf-8"))
    pdf_path = to_pdf(html, out_dir / f"{html_path.stem}.pdf")
    enforce(pdf_path, ScrubResult(text=""), force=force)
    return pdf_path
