import pytest
from docx.oxml.parser import parse_xml

from cv_blinder.ingest import IngestError, _find_gutter, ingest


def words_at(spans: list[tuple[float, float]]) -> list[dict]:
    return [{"x0": x0, "x1": x1} for x0, x1 in spans]


def test_detects_a_sidebar_gutter():
    # A narrow sidebar (30-180) and a main column (224-580), like a LinkedIn export.
    sidebar = [(30.0, 30.0 + w) for w in (60, 90, 120, 148, 100, 80, 70, 110, 95, 130)]
    main = [(224.0, 224.0 + w) for w in (300, 340, 280, 356, 310, 290, 330, 300, 320, 270)]
    gutter = _find_gutter(words_at(sidebar + main) * 2, 612.0)
    assert gutter is not None
    assert 180 < gutter < 224


def test_right_aligned_date_column_is_not_a_second_column():
    # Body text 60-400 with a narrow dates column at 520-570. Same gutter shape,
    # but the right "column" is far too narrow to be one.
    body = [(60.0, 60.0 + w) for w in (300, 280, 340, 260, 310, 290, 330, 300, 250, 320)]
    dates = [(520.0, 570.0) for _ in range(10)]
    assert _find_gutter(words_at(body + dates), 612.0) is None


def test_single_column_page_has_no_gutter():
    body = [(60.0, 60.0 + w) for w in (300, 480, 340, 460, 510, 290, 430, 300, 250, 520)]
    assert _find_gutter(words_at(body), 612.0) is None


def test_unsupported_format_is_rejected(tmp_path):
    target = tmp_path / "cv.rtf"
    target.write_text("hello")
    with pytest.raises(IngestError, match="Unsupported format"):
        ingest(target)


def test_missing_file_is_rejected(tmp_path):
    with pytest.raises(IngestError, match="No such file"):
        ingest(tmp_path / "nope.pdf")


def test_plain_text_passes_through(tmp_path):
    target = tmp_path / "cv.txt"
    target.write_text("Jonas Hart\nSenior Partner\n")
    assert "Senior Partner" in ingest(target)


def _docx_with_text_box(path, *, body_line: str, box_lines: list[str]) -> None:
    """A .docx whose real content sits in a floating text box, as design tools export.

    The box is written the way Word writes it: a `mc:Choice` holding the modern
    `wps:txbx`, and a `mc:Fallback` holding a legacy VML copy of the same text.
    """
    import docx

    document = docx.Document()
    document.add_paragraph(body_line)

    paragraphs = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in box_lines)
    anchor = document.add_paragraph()
    anchor._p.append(
        parse_xml(
            "<mc:AlternateContent "
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
            'xmlns:v="urn:schemas-microsoft-com:vml">'
            '<mc:Choice Requires="wps"><w:r><wps:txbx><w:txbxContent>'
            f"{paragraphs}"
            "</w:txbxContent></wps:txbx></w:r></mc:Choice>"
            "<mc:Fallback><w:r><w:pict><v:textbox><w:txbxContent>"
            f"{paragraphs}"
            "</w:txbxContent></v:textbox></w:pict></w:r></mc:Fallback>"
            "</mc:AlternateContent>"
        )
    )
    document.save(str(path))


def test_docx_text_boxes_are_read(tmp_path):
    # A design-tool export keeps nothing in the body flow. Reading only that flow
    # ingested a five-page CV as 212 characters and printed a blank branded PDF.
    target = tmp_path / "cv.docx"
    _docx_with_text_box(target, body_line="2 / 2", box_lines=["WONGA", "Architect / Tech Lead"])
    text = ingest(target)
    assert "WONGA" in text
    assert "Architect / Tech Lead" in text


def test_docx_text_box_is_read_once(tmp_path):
    # mc:Fallback repeats every box as legacy VML; counting both doubles the CV.
    target = tmp_path / "cv.docx"
    _docx_with_text_box(target, body_line="2 / 2", box_lines=["WONGA"])
    assert ingest(target).count("WONGA") == 1


def test_docx_anchor_paragraph_does_not_swallow_its_text_box(tmp_path):
    # The paragraph anchoring a box contains the box's paragraphs. Folding every
    # descendant run into it printed the whole page as one unbroken line.
    target = tmp_path / "cv.docx"
    _docx_with_text_box(target, body_line="2 / 2", box_lines=["WONGA", "PWC POLSKA"])
    lines = [line for line in ingest(target).splitlines() if line.strip()]
    assert "WONGA" in lines
    assert "PWC POLSKA" in lines


def test_docx_body_paragraphs_still_read(tmp_path):
    import docx

    target = tmp_path / "cv.docx"
    document = docx.Document()
    document.add_paragraph("Jonas Hart")
    document.add_paragraph("Senior Partner")
    document.save(str(target))
    assert "Senior Partner" in ingest(target)


def test_docx_tables_still_read(tmp_path):
    import docx

    target = tmp_path / "cv.docx"
    document = docx.Document()
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "IDMK"
    table.rows[0].cells[1].text = "2014"
    document.save(str(target))
    assert "IDMK | 2014" in ingest(target)


def _two_column_pdf(media_box: str) -> bytes:
    """A hand-built two-column PDF whose MediaBox need not start at the origin."""
    lines = []
    for i in range(20):
        y = 780 - i * 30
        lines.append(f"BT /F1 9 Tf 30 {y} Td (Sidebar skill number {i} Python) Tj ET")
        lines.append(
            f"BT /F1 9 Tf 250 {y} Td (Main column experience line {i} built pipelines) Tj ET"
        )
    stream = "\n".join(lines).encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox {media_box} "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>".encode(),
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def test_two_column_pdf_with_offset_media_box(tmp_path):
    # Real CV (2026-11-09): MediaBox top at -7.83, so a (0, 0, w, h) crop fell
    # outside the page and pdfplumber raised before any text was read.
    path = tmp_path / "offset.pdf"
    path.write_bytes(_two_column_pdf("[0 -8 595 834]"))
    text = ingest(path)
    assert "Sidebar skill number 19" in text
    assert "Main column experience line 19" in text
    assert text.index("Sidebar skill number 0") < text.index("Main column experience line 0")
