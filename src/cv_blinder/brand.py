"""Which design system a document is printed in.

The template asks for semantic roles — heading colour, rule colour, spacing step —
never for a brand's own token names. Each brand therefore ships two stylesheets:

- `tokens`: its design system's `:root` block, **vendored verbatim**. Never edited
  here, so the hexes cannot drift from the source of truth.
- `theme`: the editorial part — which native token fills which of this document's
  roles. Short, hand-written, and the only place a judgement call lives.

That split is what makes "add a brand" a mapping exercise rather than a template fork.

A brand is never mixed with another on one surface: each brand's output carries only
its own colours, fonts and mark, and `tests/test_render.py` asserts it rather than
trusting review.

A brand is registered only when its three asset files exist, so a tree that ships a
subset of the brands still imports and runs. The default is the first available entry
of `_DEFAULTS`.
"""

from dataclasses import dataclass
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"

#: Google's own `unicode-range` split for Mulish. **latin-ext is not optional**:
#: without it every Polish diacritic (Ł ą ę ż ś ć ń) falls back to another face,
#: which in a PDF comes out as displaced or missing glyphs — "PRZEMYSŁAW" printed
#: as "PRZEMYS AW". One variable file per subset covers weights 200–1000, so this
#: is both fuller coverage and fewer bytes than a static face per weight.
MULISH_SUBSETS = (
    (
        "latin",
        "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, "
        "U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, "
        "U+FEFF, U+FFFD",
    ),
    (
        "latin-ext",
        "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, "
        "U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C0, "
        "U+2113, U+2C60-2C7F, U+A720-A7FF",
    ),
)
FONT_WEIGHT_RANGE = "200 1000"


@dataclass(frozen=True)
class Brand:
    """One design system's contribution to a rendered document."""

    name: str
    tokens: Path
    theme: Path
    logo: Path
    #: `(family, ((subset, unicode_range), ...), "filename-{subset}.woff2")`, or
    #: `None` to embed no font at all and let `--cv-font-sans` resolve to a system
    #: face. Use `None` for a licensed face that cannot be bundled. It also sidesteps
    #: the trap below, since nothing is fetched.
    font: tuple[str, tuple[tuple[str, str], ...], str] | None
    #: The design-system file this brand's `tokens` was copied from. Only the drift
    #: test reads it; a machine without the file skips that test.
    upstream: Path | None = None
    #: `"document"` — multi-page A4 portrait. `"slide"` — one 16:9 landscape page
    #: per candidate.
    #:
    #: This sits on the brand rather than on a flag because it is not a preference:
    #: a design system that specifies a one-slide CV cannot honestly be printed on an
    #: A4 portrait page. A brand that changes its mind gets a flag; one whose design
    #: system specifies the page does not.
    layout: str = "document"

    @property
    def font_faces(self) -> list[dict[str, str]]:
        """The `@font-face` rules to inline, base64 and all. Empty is a valid answer.

        Headless Chrome silently ignores a webfont it has to fetch, so a CDN
        `@import` produces a PDF in a fallback face with no error anywhere. Every
        face that is named here is therefore embedded, or not named at all.
        """
        if self.font is None:
            return []
        family, subsets, pattern = self.font
        return [
            {
                "family": family,
                "weight": FONT_WEIGHT_RANGE,
                "unicode_range": unicode_range,
                "path": str(ASSETS / "fonts" / pattern.format(subset=subset)),
            }
            for subset, unicode_range in subsets
        ]


NEUTRAL = Brand(
    name="neutral",
    tokens=ASSETS / "neutral-tokens.css",
    theme=ASSETS / "neutral-theme.css",
    logo=ASSETS / "neutral-mark.svg",
    font=("Mulish", MULISH_SUBSETS, "mulish-{subset}.woff2"),
)

_ALL: tuple[Brand, ...] = (NEUTRAL,)
_DEFAULTS: tuple[Brand, ...] = (NEUTRAL,)



def _available(brand: Brand) -> bool:
    return all(path.is_file() for path in (brand.tokens, brand.theme, brand.logo))


BRANDS = {brand.name: brand for brand in _ALL if _available(brand)}
DEFAULT_BRAND = next(brand for brand in _DEFAULTS if brand.name in BRANDS)


def resolve(name: str) -> Brand:
    try:
        return BRANDS[name]
    except KeyError:
        available = ", ".join(sorted(BRANDS))
        raise ValueError(f"Unknown brand {name!r}. Available: {available}.") from None
