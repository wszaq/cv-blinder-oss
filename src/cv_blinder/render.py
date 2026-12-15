"""Stage 5 — `BlindCV` -> one self-contained HTML file.

Deterministic: no model, no network, no clock. The same `BlindCV` always renders
byte-identical HTML, which is what makes the golden tests meaningful.

Self-contained matters twice over. Headless Chrome silently ignores a webfont it
has to fetch, so a CDN `@import` produces a PDF in a fallback face with no error
anywhere — the fonts are therefore base64 data URIs. And the HTML is a reviewable
deliverable in its own right, which it cannot be if it only renders on this
machine.
"""

import base64
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

from .brand import ASSETS, DEFAULT_BRAND, Brand
from .certs import certifications, paragraph, placement
from .schema import BAND_PARTNERS, BlindCV, Section, SectionType, SlideContent

TEMPLATES = Path(__file__).parent / "templates"

#: Everything between these survives in the review HTML and is removed before
#: printing — the live editor injects `@page { size: landscape }` at print time,
#: which would silently override the A4 portrait page.
EDITOR_START = "<!--live-editor:start-->"
EDITOR_END = "<!--live-editor:end-->"


@dataclass(frozen=True)
class Block:
    """A row of the document: one section, a two-column band, or a rule."""

    kind: str
    section: Section | None = None
    left: Section | None = None
    right: Section | None = None


def plan_blocks(sections: list[Section]) -> list[Block]:
    """Group sections into rows.

    Two rules, both read off the samples: EDUCATION pairs with the next short
    list section beside it, and a green rule separates the front matter from
    EXPERIENCE. Everything else is its own full-width row, in source order.
    """
    blocks: list[Block] = []
    index = 0
    ruled = False

    while index < len(sections):
        section = sections[index]

        if not ruled and section.type is SectionType.EXPERIENCE and blocks:
            blocks.append(Block(kind="divider"))
            ruled = True

        partner = sections[index + 1] if index + 1 < len(sections) else None
        if section.type is SectionType.EDUCATION and partner and partner.type in BAND_PARTNERS:
            blocks.append(Block(kind="band", left=section, right=partner))
            index += 2
            continue

        blocks.append(Block(kind="section", section=section))
        index += 1

    return blocks


@cache
def _data_uri(path: Path, mime: str) -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


@cache
def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def _live_editor() -> str:
    script = (ASSETS / "live-editor.js").read_text(encoding="utf-8")
    return f"{EDITOR_START}\n<script>\n{script}\n</script>\n{EDITOR_END}"


def strip_live_editor(html: str) -> str:
    """Remove the editor before printing.

    Also applied to hand-edited HTML coming back in through `--from-html`, so a
    reviewed file prints on the same page geometry as a fresh one.
    """
    while (start := html.find(EDITOR_START)) != -1:
        end = html.find(EDITOR_END, start)
        if end == -1:
            return html[:start]
        html = html[:start] + html[end + len(EDITOR_END) :]
    return html


def render(
    cv: BlindCV,
    *,
    brand: Brand = DEFAULT_BRAND,
    slide: SlideContent | None = None,
    live_editor: bool = True,
) -> str:
    """Autoescaping is on — candidate text is untrusted input from a PDF — so the
    two blocks that are deliberately markup, the token stylesheet and the editor
    script, are marked safe explicitly.

    The brand contributes two stylesheets in order: its vendored design-system tokens,
    then the mapping of those onto this document's `--cv-*` roles. The template reads
    only the roles, so it never has to know which system it is printing in.

    It does decide the *page*, though. A brand whose design system specifies a
    one-slide CV gets `slide.html.j2` and needs the condensed content to fill it;
    everything else gets the multi-page A4 document. Both stay deterministic: same
    inputs in, byte-identical HTML out.
    """
    common = {
        "cv": cv,
        "tokens": Markup(
            "\n".join(path.read_text(encoding="utf-8") for path in (brand.tokens, brand.theme))
        ),
        "fonts": [
            {**face, "data_uri": _data_uri(Path(face["path"]), "font/woff2")}
            for face in brand.font_faces
        ],
        "logo": _data_uri(brand.logo, "image/svg+xml"),
        "live_editor": Markup(_live_editor()) if live_editor else "",
    }

    if brand.layout == "slide":
        if slide is None:
            raise ValueError(
                f"The {brand.name} layout is a single slide, which needs the condensed "
                "content. Call condense() first and pass slide=…"
            )
        # The breadcrumb names the deck section this CV sits in ("07. Project Team
        # CVs"). That is the bid's numbering, not ours, so it stays empty until a
        # human puts the slide in a deck.
        template = _environment().get_template("slide.html.j2")
        found = certifications(cv)
        return template.render(
            slide=slide,
            eyebrow="",
            certs=paragraph(found),
            cert_at=placement(slide, found),
            **common,
        )

    return (
        _environment().get_template("cv.html.j2").render(blocks=plan_blocks(cv.sections), **common)
    )
