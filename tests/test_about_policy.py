"""ABOUT is prose, and policy written for lines cannot edit inside a paragraph.

Piotr S., 2026-08-25: the finished document's ABOUT read "Based in Dubai… Senior Partner
at Northwind Analytics (Harbour AI Campus)… Head of AI Research at Orion Institute… author of a
Springer monograph." Any one of those plus the others identifies one person in a single
search, and the PII gate passed it — correctly, because it proves that no literal the
scrubber removed survives, and every one of these is a fact the policy deliberately
keeps. Employer names stay because on a body-leasing blind the credibility is the point.

Two separate defects, fixed two separate ways:

* the *mechanism* — `_DEMOGRAPHIC` is `^`-anchored against the whole paragraph and the
  verdict is all-or-nothing, so a location phrase mid-paragraph could never fire and
  adding one to the pattern would have deleted whole good ABOUTs. Policy now runs per
  sentence.
* the *judgement* — how rare a profile is, is not something a pattern can decide. So
  combinations are reported to a human, on one-slide layouts only, and never edited.
"""

from dataclasses import replace

from cv_blinder.blind import blind
from cv_blinder.brand import DEFAULT_BRAND
from cv_blinder.gate import GateResult, qa_report
from cv_blinder.quality import identifying_claims
from cv_blinder.schema import CV, BlindCV, Candidate, Section, SectionType
from cv_blinder.scrub import ScrubResult

#: A one-slide brand. `qa_report` reads only its name and layout.
SLIDE_BRAND = replace(DEFAULT_BRAND, name="slide-test", layout="slide")

TOM_R = (
    "Based in Dubai, he is a Senior Partner at Northwind Analytics (Harbour AI Campus). "
    "He served as Head of AI Research at Orion Institute. "
    "He is the author of a Springer monograph on applied AI. "
    "He has delivered enterprise AI transformation programmes for twenty years."
)


def about(text: str) -> BlindCV:
    return blind(
        CV(
            candidate=Candidate(first_name="Tom", last_name="Rogalski"),
            sections=[Section(type=SectionType.ABOUT, label="ABOUT:", text=text)],
        ),
        headline="Senior AI Executive",
    )


def about_text(cv: BlindCV) -> str:
    return next(s.text or "" for s in cv.sections if s.type is SectionType.ABOUT)


# --- policy reaches inside the paragraph ---------------------------------------


def test_a_location_sentence_is_dropped_and_the_rest_of_the_about_survives():
    cv = about(TOM_R)
    kept = about_text(cv)
    assert "Dubai" not in kept
    # The three sentences that carried no location are still there: dropping the whole
    # paragraph over one phrase was the other bad answer, not the fix.
    assert "Orion Institute" in kept and "Springer" in kept and "twenty years" in kept


def test_the_drop_is_recorded_as_a_location_with_the_sentence_that_carried_it():
    cv = about(TOM_R)
    location = [d for d in cv.dropped if d.kind == "location"]
    assert len(location) == 1
    assert "Dubai" in location[0].detail


def test_an_about_that_is_wholly_a_location_line_still_disappears():
    cv = about("Based in Dubai.")
    assert not [s for s in cv.sections if s.type is SectionType.ABOUT and s.text]


def test_prose_with_nothing_to_drop_is_untouched():
    # Verbatim carriage is the contract for ABOUT; sentence splitting must not rewrite
    # spacing or punctuation on a clean paragraph.
    clean = "He led data platforms for twenty years. He now advises boards on AI."
    assert about_text(about(clean)) == clean


def test_a_location_word_inside_an_ordinary_sentence_does_not_trigger():
    # "based in" is the phrasing; a bare city name is not, or every project sentence
    # naming a client's country would vanish.
    clean = "He delivered a programme for a Gulf client and a Warsaw insurer."
    assert about_text(about(clean)) == clean


def test_each_offending_sentence_is_recorded_separately():
    cv = about("Based in Dubai. My day rate is 900 GBP per day. He advises boards.")
    assert {d.kind for d in cv.dropped} >= {"location", "rate"}
    assert "He advises boards." in about_text(cv)


# --- the judgement is a human's ------------------------------------------------


def test_the_identifying_claims_left_in_the_tom_r_about_are_found():
    # The Northwind sentence is not here to be flagged: it opened with "Based in Dubai", so
    # the location rule took the whole sentence and the Senior Partner claim with it.
    # Asserting that is the point — the two halves of this fix compose.
    cv = about(TOM_R)
    assert "Northwind" not in about_text(cv)

    claims = identifying_claims(cv)
    assert "Head of AI Research at Orion Institute" in claims
    assert any("Springer monograph" in c for c in claims)


def test_a_named_seat_in_a_clean_sentence_is_flagged_not_removed():
    # Nothing in this sentence is droppable — an employer name is kept by policy — so
    # the document keeps it and a human is told. That is the whole shape of the rule.
    cv = about("He is a Senior Partner at Northwind Analytics. He advises boards.")
    assert "Northwind Analytics" in about_text(cv)
    assert identifying_claims(cv) == ["Senior Partner at Northwind Analytics"]


def test_one_publication_fact_is_reported_once_not_once_per_word():
    # "author of a Springer monograph" trips three patterns and is one fact; listing it
    # three times inflates a count the reviewer is being asked to weigh.
    claims = identifying_claims(about("He is the author of a Springer monograph."))
    assert len(claims) == 1


def test_an_acronym_keeps_its_dots_but_not_the_sentence_full_stop():
    claims = identifying_claims(about("He was Head of Research at Orion Institute."))
    assert claims == ["Head of Research at Orion Institute"]


def test_ordinary_prose_raises_no_claims():
    assert identifying_claims(about("He has twenty years in enterprise data.")) == []


def test_a_slide_brand_is_told_and_a_document_brand_is_not():
    # On a body-leasing blind the employer names are the credibility, so this would
    # fire on every good document. The split is the whole point of the rule.
    cv = about(TOM_R)
    for_bid = qa_report(cv, ScrubResult(text=""), GateResult(), brand=SLIDE_BRAND)
    for_desk = qa_report(cv, ScrubResult(text=""), GateResult(), brand=DEFAULT_BRAND)
    assert "narrow this candidate to one person" in for_bid
    assert "narrow this candidate to one person" not in for_desk


def test_the_flag_quotes_the_phrases_and_proposes_no_edit():
    report = qa_report(about(TOM_R), ScrubResult(text=""), GateResult(), brand=SLIDE_BRAND)
    assert "Northwind Analytics" in report
    assert "Not edited automatically" in report


def test_a_clean_about_raises_no_flag_even_on_a_slide_brand():
    cv = about("He has twenty years in enterprise data and advises boards.")
    report = qa_report(cv, ScrubResult(text=""), GateResult(), brand=SLIDE_BRAND)
    assert "narrow this candidate to one person" not in report
