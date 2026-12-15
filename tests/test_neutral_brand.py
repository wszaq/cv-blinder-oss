"""The neutral brand: hand-written assets, bundled OFL font, no network, one fictional CV.

These run in every tree that ships the neutral brand, which is every tree.
"""

import re
from pathlib import Path

import pdfplumber
import pytest

from cv_blinder.brand import BRANDS, DEFAULT_BRAND, resolve
from cv_blinder.export import ChromeNotFound, find_chrome, to_pdf
from cv_blinder.llm import LLMConfig
from cv_blinder.pipeline import run
from cv_blinder.render import render
from cv_blinder.schema import BlindCV, Section, SectionType

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
NEUTRAL = resolve("neutral")


def chrome_available() -> bool:
    try:
        find_chrome()
    except ChromeNotFound:
        return False
    return True


needs_chrome = pytest.mark.skipif(not chrome_available(), reason="no Chrome")


def polish_cv() -> BlindCV:
    about = Section(
        type=SectionType.ABOUT, label="ABOUT:", text="Zarządzanie danymi, Wrocław, Przemysław."
    )
    return BlindCV(
        sections=[about], display_name="Zofia Ł.", headline="Kierownik Zespołu", ref_code="ZŁ"
    )


def test_the_neutral_brand_is_registered_with_an_a4_document_layout():
    assert "neutral" in BRANDS
    assert NEUTRAL.layout == "document"
    assert DEFAULT_BRAND.name in BRANDS


def test_every_asset_of_the_neutral_brand_exists():
    for path in (NEUTRAL.tokens, NEUTRAL.theme, NEUTRAL.logo):
        assert path.is_file(), path


def test_the_neutral_brand_renders_a_self_contained_a4_page():
    html = render(polish_cv(), brand=NEUTRAL)
    assert "size: A4 portrait" in html
    assert "--n-accent:" in html
    assert "data:image/svg+xml;base64," in html


def test_the_neutral_html_fetches_nothing_from_the_network():
    html = render(polish_cv(), brand=NEUTRAL, live_editor=False)
    assert not re.search(r"https?://(?!www\.w3\.org/)", html)
    assert "@import" not in html
    assert "<link" not in html
    assert not re.search(r"url\(\s*['\"]?(?!data:)", html)


def test_the_neutral_brand_embeds_the_latin_ext_font_for_polish_diacritics():
    html = render(polish_cv(), brand=NEUTRAL)
    assert html.count("data:font/woff2;base64,") == 2
    assert "U+0100-02BA" in html, "latin-ext unicode-range missing"
    assert "Mulish" in html


@needs_chrome
def test_polish_text_prints_in_the_embedded_face(tmp_path):
    pdf = to_pdf(render(polish_cv(), brand=NEUTRAL), tmp_path / "neutral.pdf")
    with pdfplumber.open(pdf) as doc:
        chars = [c for page in doc.pages for c in page.chars if c["text"].strip()]
        text = "".join(page.extract_text() for page in doc.pages)
    assert "Przemysław" in text and "Wrocław" in text
    assert {c["fontname"].split("+")[-1].split("-")[0] for c in chars} == {"Mulish"}


@needs_chrome
def test_a_fictional_cv_goes_from_text_to_a_gated_pdf(tmp_path):
    config = LLMConfig(provider="fake", model=str(EXAMPLES / "jane-doe-cv.extracted.json"))
    out = run(EXAMPLES / "jane-doe-cv.txt", tmp_path, config=config, brand=NEUTRAL)
    assert out.pdf is not None and out.pdf.exists()
    assert out.gate.passed
    with pdfplumber.open(out.pdf) as doc:
        text = "".join(page.extract_text() for page in doc.pages)
    assert "Wrocławska" in text
    for removed in ("jane.doe@example.com", "+44 20 7946 0000", "Doe"):
        assert removed not in text
