"""Stage 4b — fitting an approved `BlindCV` onto one slide.

The model's judgement is not testable here and is not the risk. The risk is the
two things around it: that a slide quietly carries less than the document it came
from without saying so, and that the caps the layout depends on are not enforced.
"""

from dataclasses import replace

import pytest

from cv_blinder.brand import DEFAULT_BRAND
from cv_blinder.condense import _trim, experience_span
from cv_blinder.schema import (
    MAX_BACKGROUND_ROWS,
    MAX_COMPETENCIES,
    MAX_PROJECTS,
    BackgroundRow,
    BlindCV,
    LeadPara,
    Role,
    Section,
    SectionType,
    SlideContent,
    SlideFacts,
)

#: A one-slide brand. `qa_report` reads only its name and layout.
SLIDE_BRAND = replace(DEFAULT_BRAND, name="slide-test", layout="slide")


def cv(*roles: Role) -> BlindCV:
    return BlindCV(
        display_name="Noel H.",
        headline="Chief Data & AI Officer",
        ref_code="NH",
        sections=[Section(type=SectionType.EXPERIENCE, label="EXPERIENCE", roles=list(roles))],
    )


def content(**kwargs) -> SlideContent:
    kwargs.setdefault("facts", SlideFacts())
    return SlideContent(**kwargs)


# --- years of experience -------------------------------------------------------


def role(start: str, end: str = "", employer: str = "Acme") -> Role:
    # `Role.dates` is a property over start/end, not a field — passing dates= builds
    # an undated role and every span test silently reads "".
    return Role(title="Lead", employer=employer, start=start, end=end)


def test_experience_is_the_span_the_cv_states():
    assert experience_span(cv(role("2011", "2019"))) == "8+ years"


def test_experience_spans_the_whole_document_not_one_role():
    span = experience_span(cv(role("2019", "2024"), role("1998", "2004", employer="Beta")))
    assert span == "26+ years"


def test_experience_is_empty_rather_than_guessed_when_the_cv_gives_one_year():
    # "0+ years" on a staffing document is worse than a blank row.
    assert experience_span(cv(role("2019"))) == ""


def test_experience_ignores_education_years():
    # The bug this replaced: the earliest year in the document was a degree's start,
    # so a 1994-1998 BSc against a 1998 career start printed "32+ years" instead of
    # "28+ years" — four years of undergraduate study billed as experience.
    document = cv(role("1998", "2026"))
    document.sections.append(
        Section(
            type=SectionType.EDUCATION,
            label="EDUCATION",
            items=["BSc Computer Science - University of Warsaw - 1994-1998"],
        )
    )
    assert experience_span(document) == "28+ years"


def test_experience_ignores_certification_and_project_years():
    # Any section that is not employment: a certificate renewed in 1990 is not a job,
    # and a year quoted inside a role's own bullets is not the span of that role.
    document = cv(role("2011", "2019"))
    document.sections.append(
        Section(
            type=SectionType.CERTIFICATIONS,
            label="CERTIFICATIONS",
            items=["PMP, first awarded 1990"],
        )
    )
    assert experience_span(document) == "8+ years"


def test_experience_counts_org_history_dates_as_employment():
    # ORG_HISTORY is the other section whose rows are jobs, so it must count.
    document = BlindCV(
        display_name="Noel H.",
        headline="Chief Data & AI Officer",
        ref_code="NH",
        sections=[
            Section(
                type=SectionType.ORG_HISTORY,
                label="CAREER HISTORY",
                roles=[role("2001", "2015")],
            )
        ],
    )
    assert experience_span(document) == "14+ years"


def test_experience_is_empty_when_the_cv_dates_no_role():
    # Dates elsewhere in the document must not stand in for employment dates.
    document = BlindCV(
        display_name="Noel H.",
        headline="Chief Data & AI Officer",
        ref_code="NH",
        sections=[
            Section(
                type=SectionType.EDUCATION,
                label="EDUCATION",
                items=["BSc Computer Science - 1994-1998"],
            )
        ],
    )
    assert experience_span(document) == ""


def test_experience_does_not_read_the_clock():
    # Rendering has been deterministic since the first commit — same BlindCV in,
    # byte-identical HTML out. Deriving from today's date would end that, and would
    # also accrue experience to a CV whose last role ended years ago.
    document = cv(role("2011", "2019"))
    assert experience_span(document) == experience_span(document) == "8+ years"


# --- the caps the layout depends on --------------------------------------------


@pytest.mark.parametrize(
    "field, cap, make",
    [
        ("competencies", MAX_COMPETENCIES, lambda i: LeadPara(lead=f"C{i}", text="x")),
        ("projects", MAX_PROJECTS, lambda i: LeadPara(lead=f"P{i}", text="x")),
        (
            "background",
            MAX_BACKGROUND_ROWS,
            lambda i: BackgroundRow(dates="2020", employer=f"E{i}", level="Lead"),
        ),
    ],
)
def test_overflow_is_trimmed_to_the_box_it_has_to_fit(field, cap, make):
    slide = content(**{field: [make(i) for i in range(cap + 3)]})
    _trim(slide)
    assert len(getattr(slide, field)) == cap


def test_a_trim_is_recorded_rather_than_performed_silently():
    # Trimming is a content loss like any other, so it lands in the same ledger a
    # reviewer already reads — not in a log nobody opens.
    slide = content(
        competencies=[LeadPara(lead=f"C{i}", text="x") for i in range(MAX_COMPETENCIES + 2)]
    )
    _trim(slide)
    assert any("trimmed to fit" in item for item in slide.omitted)
    assert any(str(MAX_COMPETENCIES) in item for item in slide.omitted)


def test_nothing_is_recorded_when_nothing_overflowed():
    slide = content(competencies=[LeadPara(lead="C", text="x")])
    _trim(slide)
    assert slide.omitted == []


# --- the honesty ledger reaches the reviewer -----------------------------------


def test_the_qa_report_prints_what_the_slide_left_off():
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.scrub import ScrubResult

    slide = content(omitted=["Deutsche Bank, 2004-2009, five roles"])
    report = qa_report(cv(), ScrubResult(text=""), GateResult(), brand=SLIDE_BRAND, slide=slide)
    assert "Left off the slide" in report
    assert "Deutsche Bank, 2004-2009, five roles" in report


def test_the_qa_report_says_so_when_the_whole_cv_fitted():
    # An absent section reads as an absent check. "Nothing was left off" has to be
    # stated, not inferred from a missing heading.
    #
    # The slide has to carry content for that sentence to be true. This test used to
    # pass an entirely empty `content()`, which is how the 2026-08-25 blank slide got
    # the success wording: the fixture asserted the bug.
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.scrub import ScrubResult

    slide = content(competencies=[LeadPara(lead="Data Strategy", text="Led the programme.")])
    report = qa_report(cv(), ScrubResult(text=""), GateResult(), brand=SLIDE_BRAND, slide=slide)
    assert "Left off the slide" in report
    assert "Nothing — the whole CV fitted." in report


def test_the_qa_report_asks_for_the_bid_context_the_cv_cannot_supply():
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.scrub import ScrubResult

    report = qa_report(cv(), ScrubResult(text=""), GateResult(), brand=SLIDE_BRAND, slide=content())
    assert "Fill before this goes in a bid" in report
    for asked in ("Level", "Capability tags", "Certification badges"):
        assert asked in report


def test_an_entry_too_long_for_its_box_is_flagged_not_clipped():
    # The slide does not clip, on purpose: text running over is recoverable, text
    # silently gone is the failure this project exists to prevent.
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.scrub import ScrubResult

    slide = content(competencies=[LeadPara(lead="Data Strategy", text="x" * 400)])
    report = qa_report(cv(), ScrubResult(text=""), GateResult(), brand=SLIDE_BRAND, slide=slide)
    assert "may overrun their box" in report
    assert "Data Strategy" in report


def test_the_document_layout_never_grows_a_slide_section():
    # The A4 report is unchanged for the brand that still prints one.
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.scrub import ScrubResult

    report = qa_report(cv(), ScrubResult(text=""), GateResult(), brand=DEFAULT_BRAND)
    assert "Left off the slide" not in report
    assert "Fill before this goes in a bid" not in report


# --- an empty slide is a failure, not a success --------------------------------
#
# 2026-08-25, Piotr S.: `condense()` returned competencies/background/projects all
# empty. Empty arrays satisfy the schema, so it validated, rendered and exported —
# a 232-byte `.slide.json` and a 405-character PDF. `omitted` was empty too, so the
# QA report's honesty ledger printed "Nothing — the whole CV fitted", the same
# sentence a complete slide produces. The failure was indistinguishable from the
# best possible outcome in the one artifact meant to catch it. A reviewer spotted the
# blank page; every automated check had passed it.


def replies(monkeypatch, *payloads) -> list[str]:
    """Serve `payloads` in order, and record the prompt each one answered."""
    import cv_blinder.condense as condense_mod

    seen: list[str] = []
    queue = list(payloads)

    def fake_complete(prompt, schema, config=None):
        seen.append(prompt)
        return queue.pop(0) if queue else payloads[-1]

    monkeypatch.setattr(condense_mod.llm, "complete", fake_complete)
    return seen


EMPTY_REPLY = {"facts": {}, "competencies": [], "background": [], "projects": [], "omitted": []}

FULL_REPLY = {
    "facts": {"education": "MSc Computer Science, PW", "languages": "Polish, English"},
    "competencies": [{"lead": "Data Strategy", "text": "Set the group data agenda."}],
    "background": [{"dates": "2019 – 2024", "employer": "Acme", "level": "Head of Data"}],
    "projects": [{"lead": "Acme", "text": "Delivered the lakehouse migration."}],
    "omitted": ["PUBLICATIONS section"],
}


def test_an_empty_slide_is_recognised_whatever_the_facts_column_holds():
    # Education and languages survive a collapse that took the three content boxes,
    # so `facts` cannot be part of the test — a slide holding only those is empty in
    # every sense a reviewer means.
    assert content().is_empty()
    assert content(facts=SlideFacts(education="MSc", languages="Polish")).is_empty()
    assert not content(projects=[LeadPara(lead="Acme", text="x")]).is_empty()
    assert not content(background=[BackgroundRow(dates="2019 – 2024", employer="Acme")]).is_empty()


def test_an_empty_reply_is_asked_again_rather_than_returned(monkeypatch):
    from cv_blinder.condense import condense

    seen = replies(monkeypatch, EMPTY_REPLY, FULL_REPLY)
    slide = condense(cv(role("2019", "2024")))

    assert not slide.is_empty()
    assert [c.lead for c in slide.competencies] == ["Data Strategy"]
    assert len(seen) == 2, "an empty reply has to earn the repair round-trip a bad schema gets"
    assert "empty slide" in seen[1], "the second ask has to say what was wrong with the first"


def test_two_empty_replies_are_refused_rather_than_shipped(monkeypatch):
    # Refusing costs a re-run. Returning costs a blank page that reads as a success.
    from cv_blinder.condense import condense
    from cv_blinder.llm import LLMError

    replies(monkeypatch, EMPTY_REPLY, EMPTY_REPLY)
    with pytest.raises(LLMError, match="empty slide"):
        condense(cv(role("2019", "2024")))


def test_a_slide_with_content_still_costs_exactly_one_call(monkeypatch):
    # The guard must not fire on good work: one reply, one call, no repair.
    from cv_blinder.condense import condense

    seen = replies(monkeypatch, FULL_REPLY)
    condense(cv(role("2019", "2024")))
    assert len(seen) == 1


def test_the_qa_report_refuses_to_call_an_empty_slide_a_success():
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.scrub import ScrubResult

    report = qa_report(cv(), ScrubResult(text=""), GateResult(), brand=SLIDE_BRAND, slide=content())
    assert "Nothing — the whole CV fitted." not in report
    assert "Nothing is on the slide" in report
    assert "Do not send it" in report


def test_a_stored_empty_slide_is_refused_on_reprint(tmp_path):
    # `--from-slide-json` never calls `condense()` — that is the point of it — so the
    # empty `.slide.json` the 25.08 run left on disk would reprint blank without this.
    import json

    from cv_blinder.pipeline import _stored_slide

    path = tmp_path / "tom-r.slide.json"
    path.write_text(json.dumps(EMPTY_REPLY), encoding="utf-8")
    with pytest.raises(ValueError, match="empty slide"):
        _stored_slide(path)


def test_a_stored_slide_with_content_reprints(tmp_path):
    import json

    from cv_blinder.pipeline import _stored_slide

    path = tmp_path / "tom-r.slide.json"
    path.write_text(json.dumps(FULL_REPLY), encoding="utf-8")
    assert _stored_slide(path).projects[0].lead == "Acme"
    assert _stored_slide(None) is None
