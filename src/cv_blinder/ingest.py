"""Stage 1 — source document to text.

Backends: pdfplumber for PDF, python-docx for DOCX. The contract: a PDF with no
text layer **fails loudly** rather than handing an empty string downstream. A
silently empty CV would sail through every later stage and produce a blank,
branded PDF.
"""

from pathlib import Path

SUPPORTED = {".pdf", ".docx", ".txt", ".md"}

#: Below this many characters we assume the PDF is a scan, not a document.
_MIN_CHARS = 200


class IngestError(RuntimeError):
    pass


class NoTextLayer(IngestError):
    """A PDF that is images all the way down."""


def ingest(path: Path) -> str:
    """Return the document's text. Raises `IngestError` rather than returning junk."""
    if not path.exists():
        raise IngestError(f"No such file: {path}")

    suffix = path.suffix.lower()
    if suffix not in SUPPORTED:
        raise IngestError(f"Unsupported format {suffix!r}. Supported: {sorted(SUPPORTED)}")

    match suffix:
        case ".pdf":
            return _read_pdf(path)
        case ".docx":
            return _read_docx(path)
        case _:
            return path.read_text(encoding="utf-8")


#: A gutter must be at least this wide (points) to count as a column break.
_MIN_GUTTER = 24.0
#: Each column's content must span at least this share of the page width. This is
#: what separates a real sidebar (~24% wide) from a right-aligned dates column
#: (~10%), which shares the same gutter shape but is not a second column.
_MIN_COLUMN_WIDTH = 0.15
#: ...and hold at least this many words.
_MIN_COLUMN_WORDS = 8


def _find_gutter(words: list[dict], page_width: float) -> float | None:
    """Return the x of a vertical gutter splitting the page into two columns.

    A LinkedIn profile export is a sidebar plus a main column. Extracting it as
    one flow interleaves the two — "Top Skills" lands between "Summary" and its
    own paragraph — which is unusable input for the extractor. So find the empty
    vertical band and read each column separately.
    """
    if len(words) < 30:
        return None

    spans = sorted((float(w["x0"]), float(w["x1"])) for w in words)
    # Sweep for the widest gap between the running right edge and the next left edge.
    best_gap = 0.0
    best_x = None
    running_right = spans[0][1]
    for x0, x1 in spans[1:]:
        gap = x0 - running_right
        # Only consider gutters in the middle band of the page; margins don't count.
        midpoint = running_right + gap / 2
        if gap > best_gap and 0.12 * page_width < midpoint < 0.65 * page_width:
            best_gap = gap
            best_x = midpoint
        running_right = max(running_right, x1)

    if best_x is None or best_gap < _MIN_GUTTER:
        return None

    left = [w for w in words if float(w["x1"]) <= best_x]
    right = [w for w in words if float(w["x1"]) > best_x]
    if min(len(left), len(right)) < _MIN_COLUMN_WORDS:
        return None

    for column in (left, right):
        extent = max(float(w["x1"]) for w in column) - min(float(w["x0"]) for w in column)
        if extent < _MIN_COLUMN_WIDTH * page_width:
            return None
    return best_x


def _read_pdf(path: Path) -> str:
    import pdfplumber

    pages: list[str] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            words = page.extract_words() or []
            gutter = _find_gutter(words, float(page.width))

            if gutter is None:
                # layout=True preserves horizontal position, which keeps tabular
                # date columns and indentation legible.
                pages.append(page.extract_text(layout=True) or "")
                continue

            # Sidebar first, then the main column, so the document reads linearly.
            # Crop against the page's own bbox: a MediaBox that does not start at
            # the origin (top = -7.8 on a real CV) makes a (0, 0, w, h) box fall
            # outside the page and pdfplumber raises.
            left, top, right, bottom = (float(v) for v in page.bbox)
            chunks = []
            for x0, x1 in ((left, gutter), (gutter, right)):
                crop = page.crop((x0, top, x1, bottom))
                text = (crop.extract_text(layout=True) or "").strip()
                if text:
                    chunks.append(text)
            pages.append("\n\n".join(chunks))

    body = "\n\n".join(pages).strip()
    if len(body) < _MIN_CHARS:
        raise NoTextLayer(
            f"{path.name} has no usable text layer ({len(body)} chars extracted). "
            "It is probably a scan. Re-export it as a text PDF, or run it through "
            "OCR first (macOS: Preview > Export as PDF after Live Text, or "
            "`ocrmypdf in.pdf out.pdf`)."
        )
    return body


def _read_docx(path: Path) -> str:
    import docx

    document = docx.Document(str(path))
    parts: list[str] = []
    _collect_blocks(document.element.body, parts)

    body = "\n".join(parts).strip()
    if not body:
        raise IngestError(f"{path.name} contained no extractable text.")
    return body


#: WordprocessingML, and the markup-compatibility namespace that wraps text boxes.
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"


def _collect_blocks(element, parts: list[str]) -> None:
    """Paragraphs, table rows and **text boxes**, in document order.

    `document.paragraphs` walks the body flow only. A CV exported from a design
    tool (Canva and friends) puts every single line in a floating text box
    instead, so the body flow is empty and the whole career is invisible. One
    real five-page CV ingested as 212 characters and printed a blank, branded
    PDF with the PII gate green — nothing had been extracted, so nothing could
    leak, and the date-shortfall check compared an empty source against an empty
    document and found them equal.

    `mc:Fallback` carries a legacy VML copy of every text box, so a walk that
    takes both reads the entire document twice.
    """
    for child in element:
        tag = child.tag
        if tag == _MC + "Fallback":
            continue
        if tag == _W + "tbl":
            parts.extend(_table_rows(child))
            continue
        if tag == _W + "p":
            text = _paragraph_text(child)
            if text:
                parts.append(text)
            _collect_blocks(child, parts)  # text boxes anchored in this paragraph
            continue
        _collect_blocks(child, parts)


def _paragraph_text(paragraph) -> str:
    """This paragraph's own runs, not those of paragraphs nested inside it.

    A paragraph that anchors a text box contains the box's paragraphs. Taking
    every descendant run would fold a whole page into one line and then repeat
    each line again on its own.
    """
    chunks: list[str] = []

    def collect(element) -> None:
        for child in element:
            if child.tag == _MC + "Fallback" or child.tag == _W + "p":
                continue
            if child.tag == _W + "t":
                chunks.append(child.text or "")
            elif child.tag == _W + "tab":
                chunks.append("\t")
            else:
                collect(child)

    collect(paragraph)
    return "".join(chunks).strip()


def _table_rows(table) -> list[str]:
    rows: list[str] = []
    for row in table.findall(_W + "tr"):
        cells: list[str] = []
        for cell in row.findall(_W + "tc"):
            texts = [_paragraph_text(p) for p in cell.iter(_W + "p")]
            cells.append(" ".join(t for t in texts if t).strip())
        if any(cells):
            rows.append(" | ".join(cells))
    return rows
