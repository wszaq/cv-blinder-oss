import pytest

from cv_blinder import gate as gate_mod
from cv_blinder import quality as quality_mod
from cv_blinder.gate import GateFailed, GateResult, check, enforce, qa_report
from cv_blinder.schema import BlindCV, PIIItem, PIIKind, Role, Section, SectionType
from cv_blinder.scrub import ScrubResult


def scrubbed(**kwargs) -> ScrubResult:
    kwargs.setdefault("text", "")
    return ScrubResult(**kwargs)


def with_pdf_text(monkeypatch, text: str) -> None:
    monkeypatch.setattr(gate_mod, "pdf_text", lambda _: text)


def pdf(tmp_path):
    path = tmp_path / "out.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    return path


def blind_cv(*sections: Section, **kwargs) -> BlindCV:
    kwargs.setdefault("display_name", "Noel H.")
    kwargs.setdefault("headline", "Digital Transformation Leader")
    kwargs.setdefault("ref_code", "NH")
    return BlindCV(sections=list(sections), **kwargs)


# --- the hard gate -----------------------------------------------------------


def test_a_removed_literal_is_caught(monkeypatch, tmp_path):
    # The exact failure the sample set shipped to a client.
    with_pdf_text(monkeypatch, "Mobile Tel: +44 7 700 900 456")
    result = check(
        pdf(tmp_path),
        scrubbed(
            items=[
                PIIItem(kind=PIIKind.PHONE, value="+44 7 700 900 456", placeholder="<<PHONE_1>>")
            ]
        ),
    )
    assert not result.passed
    assert result.leaks[0].detail == "+44 7 700 900 456"


def test_the_surname_is_caught_in_a_running_header(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "NOEL HARTLEY – DIGITAL TRANSFORMATION LEADER")
    assert not check(pdf(tmp_path), scrubbed(last_name="Hartley")).passed


def test_an_explicit_full_name_is_allowed_but_only_as_the_full_name(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "NOEL HARTLEY – DIGITAL TRANSFORMATION LEADER")
    result = check(
        pdf(tmp_path),
        scrubbed(
            last_name="Hartley",
            items=[PIIItem(kind=PIIKind.NAME, value="Hartley", placeholder="<<NAME_1>>")],
        ),
        allowed_name="Noel Hartley",
    )
    assert result.passed


def test_an_explicit_full_name_allows_pdf_layout_whitespace(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "KATARZY NA\nSICIARZ – SENIOR QA ENGINEER")
    result = check(
        pdf(tmp_path),
        scrubbed(
            last_name="Stelmach",
            items=[PIIItem(kind=PIIKind.NAME, value="Stelmach", placeholder="<<NAME_1>>")],
        ),
        allowed_name="Katarzyna Stelmach",
    )
    assert result.passed


def test_a_stray_surname_still_fails_when_the_full_name_is_allowed(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "NOEL HARTLEY – ARCHITECT\nPrepared for Hartley")
    result = check(pdf(tmp_path), scrubbed(last_name="Hartley"), allowed_name="Noel Hartley")
    assert not result.passed
    assert result.leaks[0].detail == "Hartley"


def test_contact_data_still_fails_when_the_full_name_is_allowed(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "NOEL HARTLEY\nsomeone@example.com")
    result = check(pdf(tmp_path), scrubbed(last_name="Hartley"), allowed_name="Noel Hartley")
    assert not result.passed
    assert result.leaks[0].kind == "email address"


def test_a_surname_inside_a_longer_word_is_not_a_leak(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "Worked at Hosniwerke GmbH")
    assert check(pdf(tmp_path), scrubbed(last_name="Hartley")).passed


def test_a_removed_name_literal_inside_a_longer_word_is_not_a_leak(monkeypatch, tmp_path):
    # A three-letter surname is a substring of ordinary English. "Lis" sits inside
    # "Polish" and "English", so the language section of his own blind CV failed the
    # gate and the PDF was deleted — on a document carrying no name at all.
    with_pdf_text(monkeypatch, "LANGUAGES\nPolish: Native\nEnglish: C1")
    result = check(
        pdf(tmp_path),
        scrubbed(items=[PIIItem(kind=PIIKind.NAME, value="Lis", placeholder="<<NAME_1>>")]),
    )
    assert result.passed


def test_a_removed_name_literal_standing_alone_is_still_caught(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "Jan Lis — Senior Mobile Engineer")
    result = check(
        pdf(tmp_path),
        scrubbed(items=[PIIItem(kind=PIIKind.NAME, value="Lis", placeholder="<<NAME_1>>")]),
    )
    assert not result.passed
    assert result.leaks[0].detail == "Lis"


def test_a_removed_contact_literal_still_matches_as_a_substring(monkeypatch, tmp_path):
    # Only names gained the word boundary; a URL or address can arrive re-wrapped
    # and must still be caught wherever it lands.
    with_pdf_text(monkeypatch, "see linkedin.com/in/noel-example/detail for more")
    result = check(
        pdf(tmp_path),
        scrubbed(
            items=[
                PIIItem(
                    kind=PIIKind.LINKEDIN,
                    value="linkedin.com/in/noel-example",
                    placeholder="<<LINKEDIN_1>>",
                )
            ]
        ),
    )
    assert not result.passed


def test_an_email_the_scrubber_never_saw_is_still_caught(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "reach me at someone@example.com")
    result = check(pdf(tmp_path), scrubbed())
    assert not result.passed
    assert result.leaks[0].kind == "email address"


def test_a_schemeless_profile_url_the_scrubber_never_saw_is_caught(monkeypatch, tmp_path):
    # The `from_html` case: a hand edit pasted the link back in, and the gate is
    # handed an empty ScrubResult, so the sweep is the only check left.
    with_pdf_text(monkeypatch, "Profile: credly.com/users/sergei-bondarenko")
    result = check(pdf(tmp_path), scrubbed())
    assert not result.passed
    assert result.leaks[0].kind == "profile URL"


def test_a_schemed_url_the_scrubber_never_saw_is_caught(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "See https://illumifiadvisory.co.uk/team for details")
    result = check(pdf(tmp_path), scrubbed())
    assert not result.passed
    assert result.leaks[0].kind == "URL"


def test_one_link_is_not_reported_by_both_url_sweeps(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "https://credly.com/users/sergei-bondarenko")
    result = check(pdf(tmp_path), scrubbed())
    assert [f.kind for f in result.leaks] == ["URL"]


def test_a_bare_host_without_a_path_does_not_fail_the_gate(monkeypatch, tmp_path):
    # Every rendered blind carries house branding; a host identifies nobody, and
    # failing on one would delete every document the tool produces.
    with_pdf_text(monkeypatch, "Example Co – example.com")
    assert check(pdf(tmp_path), scrubbed()).passed


def test_a_surviving_placeholder_is_a_leak(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "Contact: <<EMAIL_1>>")
    assert not check(pdf(tmp_path), scrubbed()).passed


def test_a_date_range_is_not_mistaken_for_a_phone_number(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "Aug 2016 – Oct 2017 and 2003 - 2007")
    assert check(pdf(tmp_path), scrubbed()).passed


def test_a_clean_pdf_passes(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "NOEL H. – DIGITAL TRANSFORMATION LEADER\nProgramme Director")
    assert check(pdf(tmp_path), scrubbed(last_name="Hartley")).passed


# --- enforcement -------------------------------------------------------------


def test_a_failing_pdf_is_deleted_not_left_lying_around(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "someone@example.com")
    path = pdf(tmp_path)
    with pytest.raises(GateFailed, match="deleted"):
        enforce(path, scrubbed())
    assert not path.exists()


def test_force_keeps_the_file_and_still_reports(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "someone@example.com")
    path = pdf(tmp_path)
    result = enforce(path, scrubbed(), force=True)
    assert path.exists()
    assert not result.passed


def test_a_clean_pdf_survives_enforcement(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "all clear")
    path = pdf(tmp_path)
    assert enforce(path, scrubbed()).passed
    assert path.exists()


# --- the QA report -----------------------------------------------------------


def test_report_flags_a_duplicated_role_heading():
    # The mapping bug in the sample set: one heading twice, the second over
    # another employer's content.
    roles = [
        Role(title="Programme Director", employer="London Stock Exchange – LCH"),
        Role(title="Programme Director", employer="London Stock Exchange – LCH"),
    ]
    report = qa_report(
        blind_cv(Section(type=SectionType.EXPERIENCE, label="EXPERIENCE", roles=roles)),
        scrubbed(),
        GateResult(),
    )
    assert "appears 2×" in report
    assert "London Stock Exchange" in report


def test_report_flags_third_person_about_without_rewriting_it():
    text = "Throughout his career, he has demonstrated exceptional people management."
    about = Section(type=SectionType.ABOUT, label="ABOUT:", text=text)
    report = qa_report(blind_cv(about), scrubbed(), GateResult())
    assert "third person" in report
    assert "verbatim" in report


def test_first_person_about_is_not_flagged():
    about = Section(
        type=SectionType.ABOUT, label="ABOUT:", text="I love projects where I can help."
    )
    assert "third person" not in qa_report(blind_cv(about), scrubbed(), GateResult())


def test_report_surfaces_an_unrecognised_section():
    generic = Section(
        type=SectionType.GENERIC, label="SECURITY CLEARANCE", source_label="Clearance"
    )
    report = qa_report(blind_cv(generic), scrubbed(), GateResult())
    assert "Unrecognised heading" in report
    assert "Clearance" in report


def test_report_lists_every_section_rendered():
    sections = [
        Section(type=SectionType.ABOUT, label="ABOUT:", text="I lead."),
        Section(type=SectionType.EXPERIENCE, label="EXPERIENCE", roles=[Role(title="CTO")]),
    ]
    report = qa_report(blind_cv(*sections), scrubbed(), GateResult())
    assert "`about`" in report and "`experience`" in report


def test_report_records_a_gate_failure_loudly():
    result = GateResult()
    result.leaks.append(gate_mod.Finding(kind="phone", detail="+44 7700 900123"))
    report = qa_report(blind_cv(), scrubbed(), result)
    assert "❌" in report and "+44 7700 900123" in report


def test_report_notes_a_missing_about_and_experience():
    report = qa_report(blind_cv(), scrubbed(), GateResult())
    assert "No ABOUT section" in report
    assert "No EXPERIENCE section" in report


def test_a_pipe_in_dropped_content_does_not_break_the_table():
    from cv_blinder.schema import DroppedItem

    cv = blind_cv(Section(type=SectionType.ABOUT, label="ABOUT:", text="x"))
    cv.dropped.append(DroppedItem(kind="contact", detail="Tel | Mobile", reason="contact line"))
    assert "Tel \\| Mobile" in qa_report(cv, scrubbed(), GateResult())


# --- completeness: the silent under-extraction that shipped ------------------

SOURCE_WITH_FIVE_JOBS = """
Senior Partner, Northwind Group, Mar 2025 – Present
Programme Director, KNG Partnership, Jun 2024 - Feb 2025
Director, SUSE, May 2022 – Oct 2023
Cloud Computing Program Director, Deutsche Bank, Jan 2009 - Jul 2010
Managing Director, Vermilion Systems Ltd, Jun 1998 – Nov 2001
"""


def job(title: str, employer: str, start: str, end: str) -> Role:
    return Role(title=title, employer=employer, start=start, end=end)


def test_a_gutted_extraction_is_flagged():
    # The 12.08 Jonas CV: 23 dated jobs in a four-page source, one role extracted,
    # one page printed, and nothing anywhere said so.
    cv = blind_cv(
        section := Section(
            type=SectionType.EXPERIENCE,
            label="EXPERIENCE",
            roles=[job("Senior Partner", "Northwind Group", "Mar 2025", "Present")],
        )
    )
    assert section.roles  # guard: the fixture must not be empty for the right reason
    report = qa_report(cv, scrubbed(text=SOURCE_WITH_FIVE_JOBS), GateResult())
    assert "Dated content is missing" in report
    assert "distinct dates" in report
    assert "only 2 reached" in report


def test_a_complete_extraction_is_not_flagged():
    cv = blind_cv(
        Section(
            type=SectionType.EXPERIENCE,
            label="EXPERIENCE",
            roles=[
                job("Senior Partner", "Northwind Group", "Mar 2025", "Present"),
                job("Programme Director", "KNG Partnership", "Jun 2024", "Feb 2025"),
                job("Director", "SUSE", "May 2022", "Oct 2023"),
                job("Cloud Computing Program Director", "Deutsche Bank", "Jan 2009", "Jul 2010"),
                job("Managing Director", "Vermilion Systems Ltd", "Jun 1998", "Nov 2001"),
            ],
        )
    )
    report = qa_report(cv, scrubbed(text=SOURCE_WITH_FIVE_JOBS), GateResult())
    assert "Dated content is missing" not in report


def test_dates_carried_outside_roles_still_count():
    # Noel's org-history table carries its dates as plain list items, not roles.
    # Counting roles alone would flag him at 7 of 21; counting dated content does not.
    cv = blind_cv(
        Section(
            type=SectionType.ORG_HISTORY,
            label="ORGANISATION HISTORY",
            items=[
                "Northwind Group — Senior Partner — Mar 2025 – Present",
                "KNG Partnership — Programme Director — Jun 2024 - Feb 2025",
                "SUSE — Director — May 2022 – Oct 2023",
                "Deutsche Bank — Program Director — Jan 2009 - Jul 2010",
                "Vermilion Systems Ltd — Managing Director — Jun 1998 – Nov 2001",
            ],
        )
    )
    report = qa_report(cv, scrubbed(text=SOURCE_WITH_FIVE_JOBS), GateResult())
    assert "Dated content is missing" not in report


def test_a_source_with_almost_no_dates_is_not_judged():
    # Four dates is too little signal; flagging on it would be noise.
    cv = blind_cv(Section(type=SectionType.ABOUT, label="ABOUT:", text="A leader."))
    report = qa_report(cv, scrubbed(text="2019 – 2020 and 2021 - 2022"), GateResult())
    assert "Dated content is missing" not in report


def test_completeness_never_blocks_the_run(monkeypatch, tmp_path):
    # The hard gate is PII only. Losing content is a reviewer's problem, not a leak.
    with_pdf_text(monkeypatch, "clean")
    result = enforce(pdf(tmp_path), scrubbed(text=SOURCE_WITH_FIVE_JOBS))
    assert result.passed


@pytest.mark.parametrize(
    "line,count",
    [
        ("Aug 2016 – Oct 2017", 2),
        ("Sept 2021 - Present", 2),
        ("9.2022 – obecnie", 2),
        ("2010 — 2011", 2),
        ("Aug 16 - Oct 17", 2),
        ("Jan 2009 to Jul 2010", 2),
    ],
)
def test_the_date_shapes_a_cv_actually_uses(line, count):
    assert len(quality_mod.DATE_POINT.findall(line)) == count, line


@pytest.mark.parametrize(
    "line,dates",
    [
        ("Marzec, 2021 – obecnie", {"2021-03", "present"}),
        ("March 2021 – Present", {"2021-03", "present"}),
        ("03.2021 – now", {"2021-03", "present"}),
        ("od marca 2021 do września 2022", {"2021-03", "2022-09"}),
        ("w marcu 2021, w lipcu 2022", {"2021-03", "2022-07"}),
        ("Październik 2019 – Grudzień 2020", {"2019-10", "2020-12"}),
        ("pazdziernik 2019 - grudzien 2020", {"2019-10", "2020-12"}),
        ("sty. 2020 - lis 2021", {"2020-01", "2021-11"}),
        ("Aug. 2016 – Sept 2017", {"2016-08", "2017-09"}),
        ("April2016 – May2018", {"2016-04", "2018-05"}),  # PDF text with its spaces lost
        ("2010 — 2011", {"2010", "2011"}),
        # An employer that ends in a digit is not a day. The document puts the employer
        # on the line above the dates.
        ("Auth0\nMarch 2021 – Present", {"2021-03", "present"}),
        ("Web3 March 2021", {"2021-03"}),
        ("rok akademicki 2015/2016", {"2015", "2016"}),  # not an act number
        ("od dnia 01.03.2019", {"2019-03"}),  # a start date, not an act date
        ("2019 – Current", {"2019", "present"}),
    ],
)
def test_one_date_has_one_spelling_in_either_language(line, dates):
    # An English re-print of a Polish CV must read "Marzec, 2021" as "March 2021".
    assert quality_mod.dates_in(line) == dates


MONTH_FORMS = {
    1: "Jan January sty styczeń styczen stycznia styczniu",
    2: "Feb February lut luty lutego lutym",
    3: "Mar March marzec marca marcu",
    4: "Apr April kwi kwiecień kwiecien kwietnia kwietniu",
    5: "May maj maja maju",
    6: "Jun June cze czerwiec czerwca czerwcu",
    7: "Jul July lip lipiec lipca lipcu",
    8: "Aug August sie sierpień sierpien sierpnia sierpniu",
    9: "Sep Sept September wrz wrzesień wrzesien września wrzesnia wrześniu wrzesniu",
    10: "Oct October paź paz październik pazdziernik października pazdziernika październiku",
    11: "Nov November lis listopad listopada listopadzie",
    12: "Dec December gru grudzień grudzien grudnia grudniu",
}


@pytest.mark.parametrize(
    "number,form", [(n, form) for n, forms in MONTH_FORMS.items() for form in forms.split()]
)
def test_every_month_form_is_read(number, form):
    assert quality_mod.dates_in(f"{form} 2021") == {f"2021-{number:02d}"}
    assert quality_mod.dates_in(f"{form.upper()}, 2021") == {f"2021-{number:02d}"}


@pytest.mark.parametrize(
    "text",
    [
        "Planowanie sprintów i nowe funkcje",  # "now" inside a word
        "Presentation skills; currently represents the team",
        "Zgoda na przetwarzanie danych, rozporządzenie z dnia 27 kwietnia 2016 r.",
        "Data Protection Act of 10 May 2018",
        "Rady (UE) z dnia 27\nkwietnia 2016 r.",  # the clause wraps between day and month
        "Stan na 8 października 2026",  # a document's own date
        "kierował sie 15 zasadami",  # "się" without diacritics, and a number
        # The legal citations of a consent clause
        "(Dz. Ustaw z 2018, poz. 1000) oraz Rozporządzenia (UE) 2016/679",
        "Journal of Laws of 2019, item 1781; Regulation (EU) 2016/679",
        "zgodnie z ustawą z dnia 29.08.1997 roku (Dz. U. z 2002 r. Nr 101, poz. 926)",
        "tekst jednolity: Dz.U.2016 poz. 922",
        "DataProtectionActof10May2018(JournalofLaws2018,item1000)",  # PDF text without spaces
        "Dziennik Ustaw z 2018 r. poz. 1000",
        "(Dz. Urz. UE L 119 z 04.05.2016, str. 1)",
        "Dz. U. UE. L. z 2016 r. Nr 119, str. 1",
        "(OJ L 119, 4.5.2016, p. 1)",
        "for current and future recruitment processes",  # a consent clause, not an end date
    ],
)
def test_words_and_calendar_dates_are_not_cv_dates(text):
    # A date with a day, or a legal citation, is a consent clause or a birth date, not
    # a span on a CV. The blind drops the clause, so counting its date reads as loss.
    assert quality_mod.dates_in(text) == set()


#: Polish month names, "planowanie" and a consent clause: the three false losses.
SOURCE_PL = """
Starszy programista, Firma A, Marzec, 2021 – obecnie
Planowanie sprintów i przeglądy kodu.
Programista, Firma B, Wrzesień, 2018 – Luty, 2021
Młodszy programista, Firma C, Lipiec, 2016 – Sierpień, 2018
Stażysta, Firma D, Styczeń, 2014 – Czerwiec, 2016
Politechnika, 2010 – 2014
Wyrażam zgodę na przetwarzanie danych zgodnie z ustawą z dnia 10 maja 2018 r. (Dz. U.
z 2018 r. poz. 1000) oraz rozporządzeniem (UE) 2016/679 z dnia 27 kwietnia 2016 r.
"""


def test_a_polish_cv_printed_in_english_is_not_read_as_loss():
    # 19.11: an English re-print of a Polish CV said 2 of 8 dates were missing, with
    # every date present. "Marzec, 2021" read as a bare year, "planowanie" as "now",
    # and "obecnie" never equalled "Present".
    cv = blind_cv(
        Section(
            type=SectionType.EXPERIENCE,
            label="EXPERIENCE",
            roles=[
                job("Senior Developer", "Company A", "March 2021", "Present"),
                job("Developer", "Company B", "September 2018", "February 2021"),
                job("Junior Developer", "Company C", "July 2016", "August 2018"),
                job("Intern", "Company D", "January 2014", "June 2016"),
            ],
        ),
        Section(type=SectionType.EDUCATION, label="EDUCATION", items=["University, 2010 – 2014"]),
    )
    report = qa_report(cv, scrubbed(text=SOURCE_PL), GateResult())
    assert "Dated content is missing" not in report


CONSENT_EN = """
I agree to the processing of personal data provided in this document for realising the
recruitment process pursuant to the Personal Data Protection Act of 10 May 2018 (Journal of
Laws 2018, item 1000) and in agreement with Regulation (EU) 2016/679 of the European
Parliament and of the Council of 27 April 2016.
"""


def test_a_consent_clause_is_not_read_as_loss():
    # 19.11: three shipped CVs were flagged with nothing lost. The blind drops the
    # consent clause, and the check counted its citation years as CV dates.
    cv = blind_cv(
        Section(
            type=SectionType.EXPERIENCE,
            label="EXPERIENCE",
            roles=[
                job("Senior Partner", "Northwind Group", "Mar 2025", "Present"),
                job("Programme Director", "KNG Partnership", "Jun 2024", "Feb 2025"),
                job("Director", "SUSE", "May 2022", "Oct 2023"),
                job("Cloud Computing Program Director", "Deutsche Bank", "Jan 2009", "Jul 2010"),
                job("Managing Director", "Vermilion Systems Ltd", "Jun 1998", "Nov 2001"),
            ],
        )
    )
    report = qa_report(cv, scrubbed(text=SOURCE_WITH_FIVE_JOBS + CONSENT_EN), GateResult())
    assert "Dated content is missing" not in report


def test_an_employer_umbrella_over_nested_roles_is_not_read_as_loss():
    """The layout a staffing desk's own reference CV uses, and the one that misfired.

    The source states the employer's span *and* each job beneath it; the document
    states only the jobs. Nothing is lost, and the check must not say otherwise.
    """
    source = """
    GLOBAL SHARED SERVICES ORGANIZATION (ANONYMIZED)  |  Oct 2022 – Present
    Technical Lead  |  May 2024 – Present
    Automation Lead  |  Oct 2022 – May 2024
    TECHNOLOGY SERVICES COMPANY (ANONYMIZED)  |  Oct 2019 – Sep 2020
    RPA Developer  |  Oct 2019 – Sep 2020
    """
    cv = blind_cv(
        Section(
            type=SectionType.EXPERIENCE,
            label="EXPERIENCE",
            roles=[
                job("Technical Lead", "Global Shared Services", "May 2024", "Present"),
                job("Automation Lead", "Global Shared Services", "Oct 2022", "May 2024"),
                job("RPA Developer", "Technology Services", "Oct 2019", "Sep 2020"),
            ],
        )
    )
    assert "Dated content is missing" not in qa_report(cv, scrubbed(text=source), GateResult())


# --- an already-blinded CV coming back through --------------------------------


def test_an_initial_surname_is_not_hunted_as_a_leak(monkeypatch, tmp_path):
    # The header the tool correctly produces contains the initial, so searching for
    # it fails the gate on its own output. This is what happened on the Marek CV.
    with_pdf_text(monkeypatch, "ADAM K.\nAI SOLUTION ARCHITECT")
    result = check(pdf(tmp_path), scrubbed(last_name="W"))
    assert result.passed


def test_a_real_surname_is_still_hunted(monkeypatch, tmp_path):
    with_pdf_text(monkeypatch, "NOEL H.\nsomewhere later: Hartley")
    result = check(pdf(tmp_path), scrubbed(last_name="Hartley"))
    assert not result.passed
    assert result.leaks[0].detail == "Hartley"


def test_the_report_says_the_run_only_reformatted():
    cv = blind_cv(Section(type=SectionType.ABOUT, label="ABOUT:", text="A leader."))
    report = qa_report(cv, scrubbed(last_name="W"), GateResult())
    assert "reformatted an already-anonymised CV" in report
    # Deliberately not a brand's name: the same flag is written on a document in
    # any brand, where naming one would be false.
    assert "house template" in report


def test_the_report_stays_quiet_on_a_real_blinding_run():
    cv = blind_cv(Section(type=SectionType.ABOUT, label="ABOUT:", text="A leader."))
    report = qa_report(cv, scrubbed(last_name="Hartley"), GateResult())
    assert "already anonymised" not in report


def test_roles_stripped_of_their_titles_are_flagged():
    # Dates and employers survived, titles did not. The completeness check cannot see
    # this, because every date still reached the document.
    cv = blind_cv(
        Section(
            type=SectionType.EXPERIENCE,
            label="EXPERIENCE",
            roles=[
                job("", "Global Shared Services", "May 2024", "Present"),
                job("", "Global Shared Services", "Oct 2022", "May 2024"),
                job("RPA Developer", "Technology Services", "Oct 2019", "Sep 2020"),
            ],
        )
    )
    report = qa_report(cv, scrubbed(), GateResult())
    assert "2 of 3 roles have no job title" in report


def test_fully_titled_roles_are_not_flagged():
    cv = blind_cv(
        Section(
            type=SectionType.EXPERIENCE,
            label="EXPERIENCE",
            roles=[job("Technical Lead", "Global Shared Services", "May 2024", "Present")],
        )
    )
    assert "no job title" not in qa_report(cv, scrubbed(), GateResult())


def test_a_run_with_no_name_at_all_says_so(monkeypatch):
    # An already-anonymised CV carries no surname to detect, and --already-blind lets
    # it through. The report must still say the name went unchecked.
    cv = blind_cv(Section(type=SectionType.ABOUT, label="ABOUT:", text="A leader."))
    report = qa_report(cv, scrubbed(last_name=""), GateResult())
    assert "already-anonymised CV" in report
    assert "took that on trust" in report


def test_the_report_does_not_claim_contact_data_was_left_alone():
    # It is not true: scrub and the gate both run regardless of the name.
    cv = blind_cv(Section(type=SectionType.ABOUT, label="ABOUT:", text="A leader."))
    report = qa_report(cv, scrubbed(last_name="W"), GateResult())
    assert "Contact details were still scrubbed" in report
