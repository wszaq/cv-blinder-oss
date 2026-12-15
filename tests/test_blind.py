import pytest

from cv_blinder.blind import (
    REFERENCES_LINE,
    MissingHeadline,
    blind,
    display_name,
    ref_code,
)
from cv_blinder.schema import (
    CV,
    BlindCV,
    Bullet,
    BulletGroup,
    Candidate,
    LabeledPair,
    Role,
    Section,
    SectionType,
    normalise_headline,
)


def cv(*sections: Section, **candidate) -> CV:
    candidate.setdefault("first_name", "Noel")
    candidate.setdefault("last_name", "Hartley")
    candidate.setdefault("source_headline", "Digital Transformation Leader")
    return CV(candidate=Candidate(**candidate), sections=list(sections))


def section(stype: SectionType, **kwargs) -> Section:
    kwargs.setdefault("label", stype.value.upper())
    return Section(type=stype, **kwargs)


def kinds(result) -> list[str]:
    return [d.kind for d in result.dropped]


# --- identity ----------------------------------------------------------------


def test_display_name_is_first_name_plus_initial():
    assert display_name(Candidate(first_name="Noel", last_name="Hartley")) == "Noel H."


def test_display_name_survives_a_missing_surname():
    assert display_name(Candidate(first_name="Noel")) == "Noel"


def test_ref_code_is_initials():
    assert ref_code(Candidate(first_name="Hugo", last_name="Draganov")) == "HD"


def test_header_and_filename_never_carry_the_surname():
    result = blind(cv(section(SectionType.ABOUT, text="A leader.")))
    assert result.header == "Noel H. – Digital Transformation Leader"
    assert result.filename_stem == "Noel H. - Digital Transformation Leader"
    assert "Hartley" not in result.header


def _stem(headline: str) -> str:
    return BlindCV(
        display_name="Adam K.", headline=headline, ref_code="AK", sections=[]
    ).filename_stem


def test_a_pipe_in_the_headline_never_reaches_the_filename():
    # These files land in a Markdown wiki. `|` is the wikilink alias separator, so
    # `[[Adam K. - AI Specialist | Solution Architect]]` resolves to the text before
    # the pipe — a permanently broken link that cannot be escaped, only renamed. It
    # was filed twice on this candidate before the stem was sanitised.
    assert _stem("AI Specialist  |  Solution Architect  |  Technical Lead") == (
        "Adam K. - AI Specialist - Solution Architect - Technical Lead"
    )


def test_the_other_obsidian_anchors_are_stripped_too():
    # `#` and `^` are the heading and block-ref anchors; `[]` break link syntax.
    for headline in ("Head of #1", "Lead ^team", "A [Platform] Lead"):
        assert not set("|#^[]") & set(_stem(headline)), headline


def test_a_hyphen_inside_a_word_survives_sanitising():
    # Only separators collapse. "Low-code" and "AI-enabled" are how the CV says it.
    assert _stem("Low-code & AI-enabled Delivery") == ("Adam K. - Low-code & AI-enabled Delivery")


def test_a_semicolon_headline_reaches_the_stem_as_a_separator():
    # A semicolon is still no hazard to a filename or a wikilink, which is what this
    # case was originally about. It no longer survives to the stem because the headline
    # is normalised first — `;` is a separator between roles, so it collapses like any
    # other. Hugo's real headline.
    headline = "Analytical Thinker; Senior Data Architect; DB Development"
    assert _stem(headline) == (
        "Adam K. - Analytical Thinker - Senior Data Architect - DB Development"
    )


def test_a_linkedin_headline_is_normalised_for_display():
    # Three of nine slide CVs carried the subject's LinkedIn headline verbatim.
    assert (
        normalise_headline("AI Specialist  |  Solution Architect  |  Technical Lead")
        == "AI Specialist · Solution Architect · Technical Lead"
    )


def test_normalising_a_headline_leaves_punctuation_inside_a_role():
    # `/` and `&` sit *inside* a role, not between two of them.
    assert (
        normalise_headline("AI Executive | AI/ML Solution Architecture | Strategy & Implementation")
        == "AI Executive · AI/ML Solution Architecture · Strategy & Implementation"
    )


# --- headline ----------------------------------------------------------------


def test_flag_beats_the_source_headline():
    result = blind(cv(section(SectionType.ABOUT, text="x")), headline="Interim CDO")
    assert result.headline == "Interim CDO"


def test_source_headline_is_the_default():
    assert blind(cv(section(SectionType.ABOUT, text="x"))).headline == (
        "Digital Transformation Leader"
    )


def test_headline_options_are_the_last_resort():
    source = cv(
        section(SectionType.ABOUT, text="x"),
        source_headline=None,
        headline_options=["Data Architect"],
    )
    assert blind(source).headline == "Data Architect"


def test_a_headline_is_never_invented():
    source = cv(section(SectionType.ABOUT, text="x"), source_headline=None)
    with pytest.raises(MissingHeadline, match="--headline"):
        blind(source)


# --- the leak the samples shipped --------------------------------------------


def test_a_contact_row_is_dropped_whole_not_just_its_value():
    # The Noel sample shipped "Mobile Tel: +44 7 700 900 456" to a client. Once
    # the number is placeholdered, the surviving label must go too.
    personal = section(
        SectionType.PERSONAL,
        items=[
            "Mobile Tel: <<PHONE_1>>",
            "Email: <<EMAIL_1>>",
            "LinkedIn: <<LINKEDIN_1>>",
            "Interests: sailing, chess",
        ],
    )
    result = blind(cv(personal))
    kept = result.sections[0].items
    assert kept == ["Interests: sailing, chess"]
    assert kinds(result).count("contact") == 3


@pytest.mark.parametrize("heading", ["Contact", "Contact Details", "CONTACT", "Kontakt"])
def test_a_contact_section_is_dropped_whole(heading):
    # A LinkedIn export always has one. Dropping its rows one at a time leaves an
    # empty husk under a CONTACT heading, which is what shipped on a live run.
    contact = section(SectionType.GENERIC, label=heading.upper(), source_label=heading)
    contact.items = ["<<LINKEDIN_1>> (LinkedIn)", "<<EMAIL_1>>"]
    result = blind(cv(section(SectionType.ABOUT, text="x"), contact))
    assert [s.type for s in result.sections] == [SectionType.ABOUT]
    assert "contact" in kinds(result)


def test_a_trailing_parenthetical_label_does_not_keep_the_row_alive():
    personal = section(
        SectionType.PERSONAL, items=["<<LINKEDIN_1>> (LinkedIn)", "Interests: chess"]
    )
    assert blind(cv(personal)).sections[0].items == ["Interests: chess"]


def test_a_genuine_parenthetical_survives():
    skills = section(SectionType.SKILLS_INLINE, items=["Artificial Intelligence (AI)"])
    assert blind(cv(skills)).sections[0].items == ["Artificial Intelligence (AI)"]


def test_a_section_that_was_only_contact_data_disappears_and_is_reported():
    result = blind(cv(section(SectionType.PERSONAL, items=["Tel: <<PHONE_1>>"])))
    assert result.sections == []
    assert [d.kind for d in result.dropped] == ["contact", "section"]


def test_an_empty_section_in_is_not_reported_as_a_drop():
    result = blind(cv(section(SectionType.ABOUT, text="x"), section(SectionType.AWARDS)))
    assert kinds(result) == []


# --- drop list ---------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "Date of Birth: 12 May 1980",
        "DOB: 1980",
        "Nationality: British",
        "Marital status: married",
        "Gender: male",
    ],
)
def test_demographics_are_dropped(line):
    result = blind(cv(section(SectionType.PERSONAL, items=[line, "Interests: chess"])))
    assert result.sections[0].items == ["Interests: chess"]
    assert "demographic" in kinds(result)


@pytest.mark.parametrize(
    "line",
    [
        "Day rate: £750 per day",
        "Salary expectation: 120,000 GBP per annum",
        "Rate expectation: TBC",
    ],
)
def test_rates_are_dropped(line):
    result = blind(cv(section(SectionType.PERSONAL, items=[line, "Interests: chess"])))
    assert result.sections[0].items == ["Interests: chess"]
    assert "rate" in kinds(result)


def test_candidate_rate_is_recorded_but_never_rendered():
    result = blind(cv(section(SectionType.ABOUT, text="x"), rate_expectation="£800/day"))
    assert "rate" in kinds(result)
    assert not any("800" in s.model_dump_json() for s in result.sections)


@pytest.mark.parametrize(
    "line",
    [
        "I consent to the processing of my personal data for the purpose of this "
        "and future recruitment processes.",
        "I hereby give consent for my personal data to be processed by the recruiter.",
        "I agree to the processing of my personal data for recruitment purposes.",
        "Wyrażam zgodę na przetwarzanie moich danych osobowych dla potrzeb rekrutacji.",
        "Wyrazam zgode na przetwarzanie moich danych osobowych.",
        "Zgadzam się na przetwarzanie danych osobowych zgodnie z RODO.",
    ],
)
def test_recruitment_consent_clauses_are_dropped(line):
    result = blind(cv(section(SectionType.PERSONAL, items=[line, "Interests: chess"])))
    assert result.sections[0].items == ["Interests: chess"]
    assert "consent" in kinds(result)


def test_a_consent_clause_alone_in_a_section_takes_the_section_with_it():
    """The real shape it arrives in: an unlabelled trailing section holding one
    sentence. It used to render as a heading-less block on the finished PDF."""
    clause = (
        "I consent to the processing of my personal data for the purpose of this "
        "and future recruitment processes."
    )
    result = blind(
        cv(section(SectionType.ABOUT, text="x"), section(SectionType.GENERIC, text=clause))
    )
    assert all("consent to the processing" not in s.model_dump_json() for s in result.sections)
    assert "consent" in kinds(result)


@pytest.mark.parametrize(
    "line",
    [
        "Built multi-step patient intake forms - insurance, personal data, medical history",
        "Implemented consent management for the processing of personal data under GDPR",
        "Led the RODO programme: consent flows, DPIA, and personal data mapping",
    ],
)
def test_work_about_personal_data_is_not_mistaken_for_a_consent_clause(line):
    """A privacy consultant's achievements use the same vocabulary as the clause."""
    result = blind(cv(section(SectionType.PERSONAL, items=[line])))
    assert result.sections[0].items == [line]
    assert "consent" not in kinds(result)


def test_referee_details_go_and_the_courtesy_line_stays():
    referees = section(SectionType.REFEREES, items=["Jane Smith, CTO, jane@acme.com"])
    result = blind(cv(referees))
    assert result.sections[0].items == [REFERENCES_LINE]
    assert kinds(result) == ["referee"]


def test_interests_and_volunteering_survive():
    personal = section(
        SectionType.PERSONAL, items=["Volunteering: STEM mentor", "Interests: sailing"]
    )
    assert len(blind(cv(personal)).sections[0].items) == 2


# --- verbatim content --------------------------------------------------------


def test_about_is_carried_verbatim_including_its_typos():
    text = "I build data platforms too.I am also a mentor."
    result = blind(cv(section(SectionType.ABOUT, text=text)))
    assert result.sections[0].text == text


def test_a_placeholder_inside_a_sentence_leaves_no_gap():
    source = section(SectionType.ABOUT, text="Jonas <<NAME_1>> led the programme.")
    assert blind(cv(source)).sections[0].text == "Jonas led the programme."


def test_figures_and_employers_survive_untouched():
    role = Role(
        title="Programme Director",
        employer="London Stock Exchange – LCH",
        start="Aug 2016",
        end="Oct 2017",
        meta=[LabeledPair(label="Budget", value="£14m")],
        bullet_groups=[
            BulletGroup(label="Accomplishments", bullets=[Bullet(text="Cut run cost by 32%.")])
        ],
    )
    result = blind(cv(section(SectionType.EXPERIENCE, roles=[role])))
    kept = result.sections[0].roles[0]
    assert kept.employer == "London Stock Exchange – LCH"
    assert kept.dates == "Aug 2016 – Oct 2017"
    assert kept.meta[0].value == "£14m"
    assert kept.bullet_groups[0].bullets[0].text == "Cut run cost by 32%."


# --- LinkedIn genre ----------------------------------------------------------


def test_linkedin_duration_and_per_role_city_are_stripped():
    role = Role(title="Data Architect", employer="Protem", duration="(4 months)", location="Sofia")
    kept = blind(cv(section(SectionType.EXPERIENCE, roles=[role]))).sections[0].roles[0]
    assert kept.duration is None
    assert kept.location is None


def test_top_skills_are_deduplicated_keeping_the_fuller_form():
    skills = section(
        SectionType.SKILLS_INLINE, items=["AI", "Artificial Intelligence (AI)", "SQL", "SQL"]
    )
    assert blind(cv(skills)).sections[0].items == ["Artificial Intelligence (AI)", "SQL"]


def test_unrelated_skills_are_not_merged():
    skills = section(SectionType.SKILLS_INLINE, items=["Azure", "AWS", "Data Governance"])
    assert len(blind(cv(skills)).sections[0].items) == 3


# --- candidate-level keeps ---------------------------------------------------


def test_location_is_dropped_entirely_and_reported():
    # Staffing-desk review 2026-08-13: the desk does not want a location at all, at any
    # granularity. It is recorded as a drop so the QA report can prove it was seen.
    result = blind(
        cv(section(SectionType.ABOUT, text="x"), location_city="London", location_country="UK")
    )
    assert not hasattr(result, "location")
    assert [d.detail for d in result.dropped if d.kind == "location"] == ["London, UK"]


@pytest.mark.parametrize(
    "label",
    [
        "Location",
        "Current location",
        "Lokalizacja",
        "Based in",
        "City",
        "Miasto",
        "Miejsce zamieszkania",
        "Country of residence",
    ],
)
def test_a_labelled_location_in_a_fact_block_is_dropped(label):
    # ITligent run 2026-09-18: "Location: Poznań, Poland" in a supplier profile's fact
    # block reached the PDF while the QA report claimed the location was dropped.
    pairs = [
        LabeledPair(label=label, value="Poznań, Poland"),
        LabeledPair(label="Experience", value="12 years"),
    ]
    result = blind(cv(section(SectionType.FACT_BLOCK, pairs=pairs)))
    assert [p.label for p in result.sections[0].pairs] == ["Experience"]
    assert kinds(result) == ["location"]


def test_a_labelled_location_item_line_is_dropped():
    items = ["Location: Warsaw", "Interests: chess"]
    result = blind(cv(section(SectionType.PERSONAL, items=items)))
    assert result.sections[0].items == ["Interests: chess"]
    assert kinds(result) == ["location"]


def test_a_label_that_only_mentions_locations_survives():
    pairs = [
        LabeledPair(label="Delivery locations", value="UK, DE, PL"),
        LabeledPair(label="City & Guilds", value="Level 3"),
    ]
    result = blind(cv(section(SectionType.FACT_BLOCK, pairs=pairs)))
    assert [p.label for p in result.sections[0].pairs] == ["Delivery locations", "City & Guilds"]
    assert "location" not in kinds(result)


def test_a_location_in_both_places_is_reported_once():
    pairs = [LabeledPair(label="Location", value="Poznań, Poland")]
    result = blind(
        cv(
            section(SectionType.FACT_BLOCK, pairs=pairs),
            location_city="Poznań",
            location_country="Poland",
        )
    )
    assert result.sections == [] or not result.sections[0].pairs
    locations = [d.detail for d in result.dropped if d.kind == "location"]
    assert locations == ["Location: Poznań, Poland"]


def test_work_authorisation_is_kept():
    result = blind(
        cv(section(SectionType.ABOUT, text="x"), work_authorisation="Right to work in the UK")
    )
    assert result.work_authorisation == "Right to work in the UK"


# --- labels and order --------------------------------------------------------


def test_sections_keep_source_order():
    result = blind(
        cv(
            section(SectionType.SKILLS_INLINE, items=["Azure"]),
            section(SectionType.ABOUT, text="x"),
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO")]),
        )
    )
    assert [s.type for s in result.sections] == [
        SectionType.SKILLS_INLINE,
        SectionType.ABOUT,
        SectionType.EXPERIENCE,
    ]


def test_headings_normalise_by_default_and_can_be_preserved():
    source = section(SectionType.EXPERIENCE, source_label="Career Summary", roles=[Role(title="x")])
    assert blind(cv(source)).sections[0].label == "EXPERIENCE"
    assert blind(cv(source), preserve_labels=True).sections[0].label == "CAREER SUMMARY"


def test_an_unrecognised_section_keeps_its_own_heading():
    # The failure that lost Hugo's Certifications: no bucket, so no output.
    source = section(
        SectionType.GENERIC, source_label="Security Clearance", items=["SC cleared, 2024"]
    )
    result = blind(cv(source))
    assert result.sections[0].label == "SECURITY CLEARANCE"
    assert result.sections[0].items == ["SC cleared, 2024"]


def test_blind_does_not_mutate_its_input():
    source = cv(section(SectionType.PERSONAL, items=["Tel: <<PHONE_1>>", "Interests: chess"]))
    blind(source)
    assert source.sections[0].items == ["Tel: <<PHONE_1>>", "Interests: chess"]


# --- document order (staffing-desk review, 2026-08-13) --------------------------------


def types(result) -> list[SectionType]:
    return [s.type for s in result.sections]


def test_the_desk_order_overrides_the_source_order():
    # Source deliberately scrambled: About first, Skills buried, Education last.
    result = blind(
        cv(
            section(SectionType.ABOUT, text="A leader."),
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme")]),
            section(SectionType.PERSONAL, items=["Chess"]),
            section(SectionType.LANGUAGES, items=["English"]),
            section(SectionType.SKILLS_INLINE, items=["Azure"]),
            section(SectionType.EDUCATION, items=["BSc"]),
        )
    )
    assert types(result) == [
        SectionType.SKILLS_INLINE,
        SectionType.EDUCATION,
        SectionType.LANGUAGES,
        SectionType.ABOUT,
        SectionType.PERSONAL,
        SectionType.EXPERIENCE,
    ]


def test_skills_open_the_document():
    result = blind(
        cv(
            section(SectionType.ABOUT, text="A leader."),
            section(SectionType.SKILLS_DETAILED, pairs=[LabeledPair(label="Cloud", value="Azure")]),
        )
    )
    assert types(result)[0] is SectionType.SKILLS_DETAILED


def test_sections_the_review_did_not_name_trail_experience_in_source_order():
    result = blind(
        cv(
            section(SectionType.PUBLICATIONS, items=["A paper"]),
            section(SectionType.CERTIFICATIONS, items=["AWS SA"]),
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme")]),
        )
    )
    assert types(result) == [
        SectionType.EXPERIENCE,
        SectionType.PUBLICATIONS,
        SectionType.CERTIFICATIONS,
    ]


def test_a_fact_block_stays_above_the_fold():
    # "At a glance" introduces a career; it reads as nonsense printed after one.
    result = blind(
        cv(
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme")]),
            section(SectionType.FACT_BLOCK, pairs=[LabeledPair(label="Budget", value="14m")]),
            section(SectionType.SKILLS_INLINE, items=["Azure"]),
        )
    )
    assert types(result) == [
        SectionType.SKILLS_INLINE,
        SectionType.FACT_BLOCK,
        SectionType.EXPERIENCE,
    ]


def test_references_sink_to_the_bottom():
    result = blind(
        cv(
            section(SectionType.REFEREES, items=["Jane Doe, 07700 900000"]),
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme")]),
            section(SectionType.PUBLICATIONS, items=["A paper"]),
        )
    )
    assert types(result)[-1] is SectionType.REFEREES


def test_education_and_languages_land_adjacent_so_the_band_can_form():
    # The two-column band is planned in `render`, but only ever fires if the policy
    # puts these two next to each other. This is the half that lives here.
    result = blind(
        cv(
            section(SectionType.EDUCATION, items=["BSc"]),
            section(SectionType.ABOUT, text="A leader."),
            section(SectionType.LANGUAGES, items=["English"]),
        )
    )
    pair = types(result)[:2]
    assert pair == [SectionType.EDUCATION, SectionType.LANGUAGES]


# --- generated ABOUT ----------------------------------------------------------


def cv_with_generated_about(*sections: Section, generated: str) -> CV:
    source = cv(*sections)
    return source.model_copy(update={"generated_about": generated})


def test_a_missing_about_is_filled_from_the_generated_one():
    result = blind(
        cv_with_generated_about(
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme")]),
            generated="Ten years leading data platforms.",
        )
    )
    about = next(s for s in result.sections if s.type is SectionType.ABOUT)
    assert about.text == "Ten years leading data platforms."
    assert result.about_generated is True


def test_the_candidates_own_about_always_wins():
    result = blind(
        cv_with_generated_about(
            section(SectionType.ABOUT, text="I lead data teams."),
            generated="Ten years leading data platforms.",
        )
    )
    about = next(s for s in result.sections if s.type is SectionType.ABOUT)
    assert about.text == "I lead data teams."
    assert result.about_generated is False


def test_no_about_is_invented_when_the_model_offered_none():
    result = blind(
        cv_with_generated_about(
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme")]),
            generated="   ",
        )
    )
    assert not any(s.type is SectionType.ABOUT for s in result.sections)
    assert result.about_generated is False


def test_a_generated_about_sits_where_the_desk_wants_about():
    result = blind(
        cv_with_generated_about(
            section(SectionType.SKILLS_INLINE, items=["Azure"]),
            section(SectionType.EXPERIENCE, roles=[Role(title="CTO", employer="Acme")]),
            generated="Ten years leading data platforms.",
        )
    )
    assert types(result) == [
        SectionType.SKILLS_INLINE,
        SectionType.ABOUT,
        SectionType.EXPERIENCE,
    ]


def test_two_sections_that_normalise_to_one_heading_keep_their_own():
    # Marek's CV has both "AI & Architecture Highlights" and "Core Technologies";
    # both are skills_detailed, so both became KEY SKILLS and the page printed the
    # same heading twice in a row.
    result = blind(
        cv(
            Section(
                type=SectionType.SKILLS_DETAILED,
                label="",
                source_label="AI & Architecture Highlights",
                pairs=[LabeledPair(label="AI", value="agents")],
            ),
            Section(
                type=SectionType.SKILLS_DETAILED,
                label="",
                source_label="Core Technologies",
                pairs=[LabeledPair(label="Cloud", value="Azure")],
            ),
        )
    )
    assert [s.label for s in result.sections] == [
        "AI & ARCHITECTURE HIGHLIGHTS",
        "CORE TECHNOLOGIES",
    ]


def test_a_lone_section_still_normalises_to_the_house_label():
    result = blind(
        cv(
            Section(
                type=SectionType.SKILLS_DETAILED,
                label="",
                source_label="Core Technologies",
                pairs=[LabeledPair(label="Cloud", value="Azure")],
            )
        )
    )
    assert [s.label for s in result.sections] == ["KEY SKILLS"]


# --- closing the placeholder gap without eating a leading dot -----------------


def test_placeholder_gap_is_closed():
    from cv_blinder.blind import _strip_placeholders

    assert _strip_placeholders("Reach me at  <<EMAIL_1>> .") == "Reach me at."


def test_space_before_real_punctuation_is_closed():
    from cv_blinder.blind import _strip_placeholders

    assert _strip_placeholders("London , then Berlin .") == "London, then Berlin."


def test_a_dot_that_starts_a_word_keeps_its_space():
    # "Guided .NET/React" -> "Guided.NET/React" parses as a hostname, and the exit
    # gate then refuses the whole document as an unreviewed profile URL.
    from cv_blinder.blind import _strip_placeholders

    assert _strip_placeholders("Guided .NET/React work") == "Guided .NET/React work"
    assert _strip_placeholders("Migrated to .NET Core") == "Migrated to .NET Core"


# --- sentence splitting around legal abbreviations ---------------------------


def test_a_legal_citation_does_not_start_a_new_sentence():
    # "zgodnie z art. 6 ust. 1 lit. a ..." split at every abbreviation. The consent
    # policy matched the declaration and dropped it, and the citation tail printed
    # on its own under a GDPR CONSENT heading on a client-facing CV.
    from cv_blinder.blind import _SENTENCE

    consent = (
        "Wyrazam zgode na przetwarzanie moich danych osobowych dla celow "
        "zwiazanych z procesami rekrutacji, zgodnie z art. 6 ust. 1 lit. a "
        "Rozporzadzenia Parlamentu Europejskiego i Rady (UE) 2016/679."
    )
    assert _SENTENCE.split(consent) == [consent]


def test_ordinary_prose_still_splits_into_sentences():
    from cv_blinder.blind import _SENTENCE

    prose = "Led delivery end to end. Improved reliability. Mentored two engineers."
    assert len(_SENTENCE.split(prose)) == 3
