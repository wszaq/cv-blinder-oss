import re
from pathlib import Path

import pytest

from cv_blinder.brand import BRANDS, DEFAULT_BRAND
from cv_blinder.brand import resolve as resolve_brand
from cv_blinder.export import ChromeNotFound, find_chrome, to_pdf
from cv_blinder.render import ASSETS, Block, plan_blocks, render, strip_live_editor
from cv_blinder.schema import (
    BackgroundRow,
    BlindCV,
    Bullet,
    BulletGroup,
    LabeledPair,
    LeadPara,
    Role,
    Section,
    SectionType,
    SlideContent,
    SlideFacts,
)

TEMPLATES = Path(__file__).parents[1] / "src/cv_blinder/templates"
TEMPLATE = TEMPLATES / "cv.html.j2"
SLIDE_TEMPLATE = TEMPLATES / "slide.html.j2"


def chrome_available() -> bool:
    try:
        find_chrome()
    except ChromeNotFound:
        return False
    return True


needs_chrome = pytest.mark.skipif(not chrome_available(), reason="no Chrome")


def section(stype: SectionType, label: str = "", **kwargs) -> Section:
    return Section(type=stype, label=label or stype.value.upper(), **kwargs)


def blind_cv(*sections: Section, **kwargs) -> BlindCV:
    kwargs.setdefault("display_name", "Noel H.")
    kwargs.setdefault("headline", "Digital Transformation Leader")
    kwargs.setdefault("ref_code", "NH")
    return BlindCV(sections=list(sections), **kwargs)


# --- layout planning ---------------------------------------------------------


def test_education_pairs_with_the_next_short_list():
    blocks = plan_blocks([section(SectionType.EDUCATION), section(SectionType.LANGUAGES)])
    assert [b.kind for b in blocks] == ["band"]
    assert blocks[0].left.type is SectionType.EDUCATION
    assert blocks[0].right.type is SectionType.LANGUAGES


def test_education_runs_full_width_without_a_partner():
    blocks = plan_blocks([section(SectionType.EDUCATION), section(SectionType.EXPERIENCE)])
    assert [b.kind for b in blocks] == ["section", "divider", "section"]


def test_a_rule_separates_the_front_matter_from_experience():
    blocks = plan_blocks([section(SectionType.ABOUT), section(SectionType.EXPERIENCE)])
    assert [b.kind for b in blocks] == ["section", "divider", "section"]


def test_no_leading_rule_when_experience_comes_first():
    assert [b.kind for b in plan_blocks([section(SectionType.EXPERIENCE)])] == ["section"]


def test_source_order_is_preserved():
    order = [SectionType.SKILLS_INLINE, SectionType.ABOUT, SectionType.PUBLICATIONS]
    blocks = plan_blocks([section(t) for t in order])
    assert [b.section.type for b in blocks] == order


# --- branding ----------------------------------------------------------------


def test_no_hard_coded_brand_hex_in_the_template():
    # The template must reach brand colour only through --cv-* roles.
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", TEMPLATE.read_text())


def test_the_template_names_no_brand():
    # A template that mentions one brand cannot honestly print the other. Both the
    # colour tokens and the font family are indirected, so neither name appears.
    template = TEMPLATE.read_text().lower()
    words = ["--n-", "mulish", "magenta"]
    for word in words:
        assert word not in template, f"template still names {word!r}"




def test_fonts_are_embedded_not_fetched():
    # A CDN font silently fails in headless Chrome and the PDF ships in a
    # fallback face with nothing on stderr.
    html = render(blind_cv(section(SectionType.ABOUT, text="x")))
    assert "data:font/woff2;base64," in html
    assert "fonts.googleapis.com" not in html
    assert html.count("@font-face") == 2


def test_latin_ext_is_embedded_so_polish_diacritics_render():
    # Without the latin-ext subset, Ł ą ę ż ś ć fall back to another face and a
    # Polish name prints as "PRZEMYS AW".
    html = render(blind_cv(section(SectionType.ABOUT, text="Zarządzanie, Wrocław, Przemysław")))
    assert "U+0100-02BA" in html, "latin-ext unicode-range missing"
    assert "U+0000-00FF" in html, "latin unicode-range missing"
    assert (ASSETS / "fonts" / "mulish-latin-ext.woff2").exists()


def test_the_page_is_a4_portrait():
    assert "size: A4 portrait" in render(blind_cv(section(SectionType.ABOUT, text="x")))


def test_the_logo_is_embedded():
    assert "data:image/svg+xml;base64," in render(blind_cv(section(SectionType.ABOUT, text="x")))




# --- brands ------------------------------------------------------------------


def test_every_role_the_template_uses_is_defined_by_every_brand():
    # The bug this exists to catch: a new --cv-* role added to a template and wired
    # into one brand's theme only. StrictUndefined cannot see it, because a missing
    # CSS variable is not an error — it just renders as nothing.
    #
    # Each brand is checked against the template *it* prints, not against both: the
    # slide has furniture the A4 document has no use for, and demanding that a
    # document brand define a photo-tile colour it never draws would be inventing a
    # requirement rather than catching a bug.
    for brand in BRANDS.values():
        template = SLIDE_TEMPLATE if brand.layout == "slide" else TEMPLATE
        used = set(re.findall(r"var\((--cv-[a-z0-9-]+)\)", template.read_text()))
        assert used, f"no --cv-* roles found in {template.name}; the scrape is broken"
        defined = set(re.findall(r"(--cv-[a-z0-9-]+)\s*:", brand.theme.read_text()))
        assert not used - defined, f"{brand.name} does not define {sorted(used - defined)}"




def test_an_unknown_brand_is_refused_by_name():
    with pytest.raises(ValueError, match="Unknown brand"):
        resolve_brand("deloitte")




def test_the_qa_report_names_the_brand_it_printed_in():
    # A report that named one fixed brand would be a false statement on a document
    # in any other — and this report is what a reviewer trusts.
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.scrub import ScrubResult

    cv = blind_cv(section(SectionType.ABOUT, text="x"))
    report = qa_report(cv, ScrubResult(text=""), GateResult(), brand=DEFAULT_BRAND)
    assert DEFAULT_BRAND.name in report


# --- content -----------------------------------------------------------------


def test_the_header_puts_the_name_and_the_role_on_separate_lines():
    html = render(blind_cv(section(SectionType.ABOUT, text="x")))
    assert "<h1>Noel H.</h1>" in html
    assert '<p class="headline">Digital Transformation Leader</p>' in html
    # The name must reach the page blinded, never as "Noel Hartley".
    assert "Noel H. – Digital Transformation Leader" not in html


def test_every_section_type_reaches_a_renderer():
    sections = [
        section(SectionType.SKILLS_INLINE, items=["Azure", "Data Governance"]),
        section(SectionType.FACT_BLOCK, pairs=[LabeledPair(label="Budget", value="£14m")]),
        section(SectionType.ABOUT, text="A leader."),
        section(SectionType.EDUCATION, items=["BSc Maths"]),
        section(SectionType.LANGUAGES, items=["English"]),
        section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme", start="2020")]),
        section(SectionType.PUBLICATIONS, items=["A paper"]),
        section(SectionType.GENERIC, label="SECURITY CLEARANCE", items=["SC cleared"]),
    ]
    html = render(blind_cv(*sections))
    for needle in [
        "Azure | Data Governance",
        "Budget:",
        "A leader.",
        "BSc Maths",
        "English",
        "CTO, Acme, 2020",
        "A paper",
        "SECURITY CLEARANCE",
    ]:
        assert needle in html, needle


def test_bullets_and_their_group_labels_render():
    role = Role(
        title="Director",
        bullet_groups=[
            BulletGroup(
                label="Accomplishments",
                bullets=[Bullet(text="Cut cost 32%.", children=["In year one."])],
            )
        ],
    )
    html = render(blind_cv(section(SectionType.EXPERIENCE, roles=[role])))
    assert "Accomplishments" in html
    assert "Cut cost 32%." in html
    assert "In year one." in html


def test_candidate_text_is_escaped_not_executed():
    # Section text comes from a PDF via a model; it is not trusted markup.
    html = render(blind_cv(section(SectionType.ABOUT, text="<script>alert(1)</script>")))
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_work_status_renders_when_present():
    html = render(
        blind_cv(
            section(SectionType.ABOUT, text="x"),
            work_authorisation="Right to work in the UK",
        )
    )
    assert "Right to work in the UK" in html


def test_the_facts_line_is_absent_when_there_is_nothing_to_say():
    assert 'class="facts"' not in render(blind_cv(section(SectionType.ABOUT, text="x")))


def test_render_is_deterministic():
    cv = blind_cv(section(SectionType.ABOUT, text="x"))
    assert render(cv) == render(cv)


# --- the live editor ---------------------------------------------------------


def test_the_review_html_ships_the_live_editor():
    assert "live-editor:start" in render(blind_cv(section(SectionType.ABOUT, text="x")))


def test_stripping_the_editor_removes_its_landscape_print_rule():
    # The editor injects `@page { size: landscape }` at print time, which would
    # override A4 portrait in the PDF.
    stripped = strip_live_editor(render(blind_cv(section(SectionType.ABOUT, text="x"))))
    assert "size: landscape" not in stripped and "size:landscape" not in stripped
    assert "live-editor" not in stripped
    assert "size: A4 portrait" in stripped


def test_stripping_is_idempotent_and_safe_on_plain_html():
    assert strip_live_editor("<p>hi</p>") == "<p>hi</p>"
    once = strip_live_editor(render(blind_cv(section(SectionType.ABOUT, text="x"))))
    assert strip_live_editor(once) == once


def test_block_is_hashable_for_reuse():
    assert Block(kind="divider") == Block(kind="divider")


# --- the desk layout (staffing-desk review, 2026-08-13) ------------------------------


def body_of(html: str) -> str:
    """The rendered document, without the base64 font blobs.

    Ordering assertions cannot run against the whole file: a woff2 data URI is
    megabytes of arbitrary base64 and contains almost any short string you look
    for, so `html.index("CTO")` lands in a font, not in the CV.
    """
    return html[html.index("<tbody>") : html.index("</tbody>")]


def test_the_green_rule_sits_under_the_header_and_skills_come_next():
    html = render(
        blind_cv(
            section(SectionType.SKILLS_INLINE, items=["Azure"]),
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme")]),
        )
    )
    assert html.index('<hr class="rule">') < html.index("<tbody>")
    body = body_of(html)
    assert body.index("Azure") < body.index("CTO")


def test_education_and_languages_print_as_two_columns():
    html = render(
        blind_cv(
            section(SectionType.EDUCATION, items=["BSc Maths"]),
            section(SectionType.LANGUAGES, items=["English"]),
        )
    )
    body = body_of(html)
    band = body[body.index('<table class="band">') : body.index("</table>")]
    assert "BSc Maths" in band
    assert "English" in band


def test_the_document_returns_to_one_column_after_the_band():
    html = render(
        blind_cv(
            section(SectionType.EDUCATION, items=["BSc Maths"]),
            section(SectionType.LANGUAGES, items=["English"]),
            section(SectionType.ABOUT, text="A leader."),
        )
    )
    body = body_of(html)
    assert body.index("</table>") < body.index("A leader.")


def test_no_location_reaches_the_page():
    # `BlindCV` has no location field at all, so this is belt-and-braces against
    # someone reintroducing one in the template.
    html = render(blind_cv(section(SectionType.ABOUT, text="x")))
    assert "Location:" not in html


def test_the_footer_repeats_the_logo_on_every_printed_page():
    # The tfoot repeats on each page and reserves the strip in the flow, so content
    # cannot run under it. The rule sits above the logo, the order the desk asked for.
    html = render(blind_cv(section(SectionType.ABOUT, text="x")))
    assert ".page tfoot { display: table-footer-group; }" in html
    footer = html[html.index("<tfoot>") : html.index("</tfoot>")]
    assert footer.index('<hr class="rule">') < footer.index("<img")


def test_the_printed_footer_is_pinned_to_the_page_edge():
    # A tfoot on its own is laid directly under the content, so a half-empty last
    # page floats the logo up the sheet. The painted copy is therefore fixed.
    html = render(blind_cv(section(SectionType.ABOUT, text="x")))
    assert '<div class="footer footer-pinned">' in html
    printed = html[html.index("@media print") :]
    assert "position: fixed;" in printed
    assert "bottom: 0;" in printed
    assert ".footer { visibility: hidden; }" in printed


def test_the_pinned_footer_is_print_only():
    # On screen the in-flow footer is the footer; the pinned copy would otherwise
    # hover over the review HTML and the document would show two of them.
    html = render(blind_cv(section(SectionType.ABOUT, text="x")))
    assert ".footer-pinned { display: none; }" in html
    # Scoping matters: hide the spacer outside @media print and the review HTML
    # loses its footer altogether.
    assert html.index(".footer-pinned { display: none; }") < html.index("@media print")


def test_both_footers_come_from_one_definition():
    # The tfoot reserves the strip and the pinned layer paints it; if the two ever
    # drift apart, the reserved height stops matching the painted one.
    html = render(blind_cv(section(SectionType.ABOUT, text="x")))
    assert html.count('<div class="footer-inner">') == 2
    assert html.count('<span class="ref">NH</span>') == 2


@needs_chrome
@pytest.mark.slow
def test_the_footer_prints_at_one_height_on_every_page(tmp_path):
    """The desk asked for the footer in a fixed place on every page, whatever that
    page holds. Only a real print proves it: with the tfoot alone the drift measured
    328pt — the middle of an A4 — and no assertion on the HTML can see it."""
    import pdfplumber

    pdf = to_pdf(render(_cv_with_a_short_last_page()), tmp_path / "cv.pdf")

    with pdfplumber.open(pdf) as doc:
        assert len(doc.pages) > 1, "the fixture has to span pages or this proves nothing"
        tops = []
        for page in doc.pages:
            words = page.extract_words()
            footer = [w for w in words if w["text"].strip() == "NH"]
            assert footer, f"no footer on page {page.page_number}"
            assert len(footer) == 1, f"footer drawn twice on page {page.page_number}"
            top = footer[0]["top"]
            body = [w for w in words if w["text"].strip() != "NH"]
            assert max(w["bottom"] for w in body) < top, (
                f"content runs under the footer on page {page.page_number}"
            )
            tops.append(top)

        # The last page must be well short of the footer, or the test has stopped
        # exercising the case it exists for: drift only shows when the tfoot has
        # room to float up into.
        last = doc.pages[-1]
        last_body = [w for w in last.extract_words() if w["text"].strip() != "NH"]
        assert tops[-1] - max(w["bottom"] for w in last_body) > 100, (
            "fixture no longer leaves a short last page"
        )

    assert max(tops) - min(tops) < 1.0, f"the footer drifts between pages: {tops}"


def _cv_with_a_short_last_page() -> BlindCV:
    roles = [
        Role(
            title=f"Programme Director {n}",
            employer=f"Employer {n}",
            start="Aug 2016",
            end="Oct 2017",
            summary="Led the clearing data programme across three regions.",
            bullet_groups=[
                BulletGroup(
                    bullets=[
                        Bullet(text=f"Delivered outcome {b} against a fixed budget and scope.")
                        for b in range(3)
                    ]
                )
            ],
        )
        for n in range(7)
    ]
    return blind_cv(
        section(SectionType.SKILLS_INLINE, items=["Azure"]),
        section(SectionType.EXPERIENCE, roles=roles),
    )
