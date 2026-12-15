import json

import pytest

from cv_blinder import extract as extract_mod
from cv_blinder.extract import build_prompt, cv_json_schema, extract
from cv_blinder.llm import LLMConfig, LLMError
from cv_blinder.schema import SectionType
from cv_blinder.scrub import ScrubResult

MINIMAL = {
    "candidate": {"first_name": "Noel"},
    "genre": "cv",
    "sections": [{"type": "about", "label": "ABOUT:", "text": "A leader."}],
}


def fake_config(tmp_path, payload) -> LLMConfig:
    fixture = tmp_path / "cv.json"
    fixture.write_text(json.dumps(payload))
    return LLMConfig(provider="fake", model=str(fixture))


# --- the schema handed to the model -----------------------------------------


def walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


def test_schema_has_no_refs_left():
    # Provider support for $defs/$ref is uneven; the models are not recursive,
    # so everything is inlined.
    assert "$defs" not in cv_json_schema()
    assert not [n for n in walk(cv_json_schema()) if "$ref" in n]


def test_every_object_forbids_extra_properties():
    objects = [n for n in walk(cv_json_schema()) if "properties" in n]
    assert objects
    assert all(n.get("additionalProperties") is False for n in objects)


def test_no_property_is_optional():
    # Anthropic rejects a schema with more than 24 optional parameters, and this
    # one has 27 properties. Live 400: "grammar compilation inefficient".
    for node in walk(cv_json_schema()):
        if "properties" in node:
            assert set(node["required"]) == set(node["properties"]), node.get("description", node)


def test_schema_carries_no_unsupported_keywords():
    # Anthropic's structured-output subset rejects these outright.
    banned = {"minLength", "maxLength", "minimum", "maximum", "pattern", "format", "default"}
    assert not [n for n in walk(cv_json_schema()) if banned & n.keys()]


def test_section_type_enum_reaches_the_model():
    enums = [n["enum"] for n in walk(cv_json_schema()) if "enum" in n]
    assert any(SectionType.GENERIC.value in values for values in enums)


# --- the prompt --------------------------------------------------------------


def test_prompt_carries_the_catalogue_and_the_text():
    prompt = build_prompt("CAREER SUMMARY\nSomething.")
    assert "career summary" in prompt  # synonym table, generated not hand-written
    assert "CAREER SUMMARY\nSomething." in prompt
    assert '"skills_inline"' in prompt or "skills_inline" in prompt


def test_prompt_forbids_reconstructing_placeholders():
    assert "<<EMAIL_1>>" in build_prompt("x")


# --- extraction --------------------------------------------------------------


def test_extract_returns_a_validated_cv(tmp_path):
    cv = extract(ScrubResult(text="..."), config=fake_config(tmp_path, MINIMAL))
    assert cv.sections[0].type is SectionType.ABOUT
    assert cv.genre == "cv"


def test_scrubbed_name_beats_the_models_guess(tmp_path):
    payload = {**MINIMAL, "candidate": {"first_name": "Nadir", "last_name": "Hartley"}}
    scrubbed = ScrubResult(text="...", first_name="Noel", last_name="Hartley")
    cv = extract(scrubbed, config=fake_config(tmp_path, payload))
    assert cv.candidate.first_name == "Noel"


def test_last_name_is_taken_from_the_scrubber_only(tmp_path):
    # The model never saw the surname, so anything it offers is a hallucination.
    payload = {**MINIMAL, "candidate": {"first_name": "Noel", "last_name": "Invented"}}
    cv = extract(ScrubResult(text="..."), config=fake_config(tmp_path, MINIMAL | payload))
    assert cv.candidate.last_name == ""


def test_unknown_heading_survives_as_generic(tmp_path):
    payload = {
        "candidate": {"first_name": "Hugo"},
        "sections": [
            {"type": "generic", "label": "SECURITY CLEARANCE", "source_label": "Security Clearance"}
        ],
    }
    cv = extract(ScrubResult(text="..."), config=fake_config(tmp_path, payload))
    assert cv.sections[0].type is SectionType.GENERIC
    assert cv.sections[0].source_label == "Security Clearance"


def role_payload(**role) -> dict:
    return {
        "candidate": {"first_name": "Przemysław"},
        "sections": [{"type": "experience", "label": "EXPERIENCE", "roles": [role]}],
    }


def test_a_title_labelled_meta_row_becomes_the_title(tmp_path):
    # Observed live on a Polish CV: the model files "Stanowisko: Staffing Manager"
    # as a meta row no matter how explicitly the prompt forbids it.
    payload = role_payload(
        employer="Acme", meta=[{"label": "Stanowisko", "value": "Staffing Manager"}]
    )
    cv = extract(ScrubResult(text="..."), config=fake_config(tmp_path, payload))
    role = cv.sections[0].roles[0]
    assert role.title == "Staffing Manager"
    assert role.meta == []


@pytest.mark.parametrize("label", ["Position", "Role", "Tytuł", "Funkcja", "stanowisko:"])
def test_the_other_title_labels_are_promoted_too(tmp_path, label):
    payload = role_payload(meta=[{"label": label, "value": "AI Consultant"}])
    cv = extract(ScrubResult(text="..."), config=fake_config(tmp_path, payload))
    role = cv.sections[0].roles[0]
    assert role.title == "AI Consultant"


def test_a_real_meta_row_is_left_alone(tmp_path):
    payload = role_payload(title="Director", meta=[{"label": "Team Size", "value": "17"}])
    cv = extract(ScrubResult(text="..."), config=fake_config(tmp_path, payload))
    role = cv.sections[0].roles[0]
    assert role.title == "Director"
    assert role.meta[0].label == "Team Size"


def test_an_existing_title_is_never_overwritten(tmp_path):
    payload = role_payload(title="Director", meta=[{"label": "Stanowisko", "value": "Something"}])
    cv = extract(ScrubResult(text="..."), config=fake_config(tmp_path, payload))
    role = cv.sections[0].roles[0]
    assert role.title == "Director"
    assert len(role.meta) == 1


def test_a_parenthetical_is_never_a_job_title(tmp_path):
    # Live, and it shipped: the model duplicated the company's own domain into `title`, so
    # the document printed a web address in the line a staffing desk reads first. Valid
    # JSON, nothing missing, and wrong.
    payload = role_payload(
        title="(omniviser.ai)",
        employer="Head of Development — OMNIVISER",
        employer_note="(omniviser.ai)",
    )
    cv = extract(ScrubResult(text="..."), config=fake_config(tmp_path, payload))
    assert cv.sections[0].roles[0].title == ""


def test_schema_violation_earns_one_repair_round_trip(monkeypatch):
    replies = [{"genre": "cv"}, MINIMAL]  # first is missing `candidate`
    prompts = []

    def complete(prompt, schema, config=None):
        prompts.append(prompt)
        return replies[len(prompts) - 1]

    monkeypatch.setattr(extract_mod.llm, "complete", complete)
    cv = extract(ScrubResult(text="..."))
    assert cv.candidate.first_name == "Noel"
    assert "did not match the schema" in prompts[1]
    assert "candidate" in prompts[1]


def test_two_bad_replies_fail_loudly(monkeypatch):
    monkeypatch.setattr(extract_mod.llm, "complete", lambda *a, **k: {"genre": "cv"})
    with pytest.raises(LLMError, match="did not match the schema"):
        extract(ScrubResult(text="..."))


# --- the skills aliases the desk named (staffing-desk review, 2026-08-13) -------------


@pytest.mark.parametrize(
    "alias",
    ["skills", "top skills", "experience areas", "areas of expertise", "main skills"],
)
def test_the_catalogue_offers_the_skills_headings_the_desk_sees(alias):
    # The model never calls `classify()`; it reads the catalogue out of the prompt.
    # These are the wordings the staffing desk says candidates actually use, so an
    # alias missing here is an alias that lands in a generic section.
    prompt = build_prompt("CV TEXT")
    catalogue = prompt.split("SECTION TYPES", 1)[1].split("SCHEMA", 1)[0]
    line = next(ln for ln in catalogue.splitlines() if ln.startswith("- skills_inline:"))
    assert alias in line


def test_the_prompt_binds_a_generated_about_to_the_source():
    prompt = build_prompt("CV TEXT")
    assert "generated_about" in prompt
    assert "every clause traces to a line" in prompt


def test_house_voice_examples_reach_the_prompt_only_when_supplied():
    assert "HOUSE VOICE" not in build_prompt("CV TEXT")
    with_style = build_prompt("CV TEXT", "A pragmatic delivery lead.")
    assert "HOUSE VOICE" in with_style
    assert "A pragmatic delivery lead." in with_style
    assert "Never borrow their facts." in with_style


# --- the retry (built after two silent losses in one day) ---------------------

RICH_SOURCE = """
GLOBAL SHARED SERVICES ORGANIZATION (ANONYMIZED)  |  Oct 2022 – Present
Technical Lead  |  May 2024 – Present
Automation Lead  |  Oct 2022 – May 2024
TECHNOLOGY SERVICES COMPANY (ANONYMIZED)  |  Oct 2019 – Sep 2020
RPA Developer  |  Oct 2019 – Sep 2020
INTERNATIONAL FINANCIAL INSTITUTION (ANONYMIZED)  |  Jan 2018 – Sep 2019
Senior Blue Prism Developer  |  Oct 2018 – Sep 2019
"""


def payload(*roles: dict) -> dict:
    return {
        "candidate": {"first_name": "Marek", "source_headline": "Solution Architect"},
        "genre": "cv",
        "sections": [
            {"type": "experience", "label": "EXPERIENCE", "roles": list(roles)},
        ],
    }


def role(title: str, employer: str, start: str, end: str) -> dict:
    return {"title": title, "employer": employer, "start": start, "end": end}


#: Covers every date the source states, including the ones that appear only on an
#: employer heading — which is what a complete extraction of this shape looks like.
COMPLETE = payload(
    role("Technical Lead", "Global Shared Services", "May 2024", "Present"),
    role("Automation Lead", "Global Shared Services", "Oct 2022", "May 2024"),
    role("RPA Developer", "Technology Services", "Oct 2019", "Sep 2020"),
    role("Senior Blue Prism Dev", "International Financial Institution", "Oct 2018", "Sep 2019"),
    role("RPA Developer", "International Financial Institution", "Jan 2018", "Sep 2018"),
)
#: The Marek failure: employers and dates intact, every job title gone.
UNTITLED = payload(
    role("", "Global Shared Services", "May 2024", "Present"),
    role("", "Global Shared Services", "Oct 2022", "May 2024"),
    role("", "Technology Services", "Oct 2019", "Sep 2020"),
    role("", "International Financial Institution", "Oct 2018", "Sep 2019"),
)
#: The Jonas failure: one role out of a whole career.
GUTTED = payload(role("Technical Lead", "Global Shared Services", "May 2024", "Present"))


def replies(monkeypatch, *payloads) -> list[str]:
    """Serve one payload per call and record the prompts, so a test can assert both
    how many times the model was asked and what it was told."""
    seen: list[str] = []
    queue = list(payloads)

    def fake_complete(prompt, schema, config=None):
        seen.append(prompt)
        return queue.pop(0) if queue else payloads[-1]

    monkeypatch.setattr(extract_mod.llm, "complete", fake_complete)
    return seen


def scrubbed(text: str) -> ScrubResult:
    return ScrubResult(text=text, first_name="Marek", last_name="W")


#: Same dates, same (missing) titles as UNTITLED — differing only in the meta rows.
#: This is the 2026-08-28 pair: two runs of one CV where every existing check agreed
#: and the documents differed by `Contracted via:` and `Employment type:` rows.
UNTITLED_WITH_META = payload(
    role("", "Global Shared Services", "May 2024", "Present")
    | {"meta": [{"label": "Contracted via", "value": "Rumble Fish"}]},
    role("", "Global Shared Services", "Oct 2022", "May 2024")
    | {"meta": [{"label": "Employment type", "value": "Part-time (concurrent)"}]},
    role("", "Technology Services", "Oct 2019", "Sep 2020"),
    role("", "International Financial Institution", "Oct 2018", "Sep 2019"),
)


def test_role_detail_counts_the_facts_no_other_check_can_see():
    from cv_blinder.quality import role_detail

    lean = extract_mod.CV.model_validate(UNTITLED)
    rich = extract_mod.CV.model_validate(UNTITLED_WITH_META)
    assert role_detail(lean) == 0
    assert role_detail(rich) == 2


def test_the_richer_extraction_wins_a_tie_on_dates_and_titles(monkeypatch):
    """The retry must never *downgrade* a CV.

    Both attempts here carry the same dates and the same empty titles, so the first two
    score fields tie and the winner used to be whichever the comparison saw first — the
    poorer one. Live on 2026-08-28 two runs of one CV differed by four meta rows with
    every check green, which is the failure this pins.
    """
    replies(monkeypatch, UNTITLED, UNTITLED_WITH_META)
    cv = extract(scrubbed(RICH_SOURCE))
    meta = [f"{p.label}: {p.value}" for s in cv.sections for r in s.roles for p in r.meta]
    assert "Contracted via: Rumble Fish" in meta
    assert "Employment type: Part-time (concurrent)" in meta


def test_a_clean_extraction_costs_exactly_one_call(monkeypatch):
    # The retry must not become a tax on every CV.
    seen = replies(monkeypatch, COMPLETE)
    cv = extract(scrubbed(RICH_SOURCE))
    assert len(seen) == 1
    assert [r.title for s in cv.sections for r in s.roles][0] == "Technical Lead"


SHORT_NESTED = """
GLOBAL SHARED SERVICES ORGANIZATION (ANONYMIZED)  |  Oct 2022 – Present
Technical Lead  |  May 2024 – Present
Automation Lead  |  Oct 2022 – May 2024
"""


def test_dropped_titles_are_recovered_from_the_source_without_asking_again(monkeypatch):
    # Cheaper and surer than a retry: the title is on the line the dates came from.
    seen = replies(
        monkeypatch,
        payload(
            role("", "Global Shared Services", "May 2024", "Present"),
            role("", "Global Shared Services", "Oct 2022", "May 2024"),
        ),
    )
    cv = extract(scrubbed(SHORT_NESTED))
    assert len(seen) == 1, "no model call is needed to read a line of the source"
    assert [r.title for s in cv.sections for r in s.roles] == [
        "Technical Lead",
        "Automation Lead",
    ]


#: The other common layout, one field per line. Note the first role states only its
#: start date, so a rule needing both dates on the line finds nothing at all.
SHORT_STACKED = """
PROFESSIONAL EXPERIENCE
Omniviser
SOLUTION ARCHITECT
since May 2025
GSK Services
PRINCIPAL ENGINEER (PREVIOUSLY: SENIOR TECH ENGINEER)
Jun 2020 - May 2025
"""


def test_a_title_stacked_above_its_dates_is_recovered(monkeypatch):
    # Live on Becker's CV: reading only the date line recovered nothing, and printed
    # a seven-job career as seven unnamed jobs.
    seen = replies(
        monkeypatch,
        payload(
            role("", "Omniviser", "May 2025", "Present"),
            role("", "GSK Services", "Jun 2020", "May 2025"),
        ),
    )
    cv = extract(scrubbed(SHORT_STACKED))
    assert len(seen) == 1, "the title is one line above the dates, not in another ask"
    assert [r.title for s in cv.sections for r in s.roles] == [
        "SOLUTION ARCHITECT",
        "PRINCIPAL ENGINEER (PREVIOUSLY: SENIOR TECH ENGINEER)",
    ]


#: The hazard the stack rule exists for, both live in this batch: the line above the
#: dates is a whole entry heading carrying the employer, and on the second role that
#: heading wraps, so its last line is nothing but a city.
STACK_LOOKALIKE = """
PROFESSIONAL EXPERIENCE
Head of Development — OMNIVISER (omniviser.ai)
2024 – Present
Python Developer & Product Owner — Asset Well /
Imbrace,
Malta
2018 – 2019
"""


def test_a_heading_is_split_on_its_employer_and_a_wrapped_fragment_is_left_alone(monkeypatch):
    # Both lines sit exactly where "SOLUTION ARCHITECT" sits. The first is a title *and*
    # the employer, so the employer says where to cut it; nothing corroborates "Malta",
    # so it stays absent and the QA report says so.
    replies(
        monkeypatch,
        payload(
            role("", "OMNIVISER", "2024", "Present"),
            role("", "Asset Well / Imbrace", "2018", "2019"),
        ),
    )
    cv = extract(scrubbed(STACK_LOOKALIKE))
    assert [r.title for s in cv.sections for r in s.roles] == ["Head of Development", ""]


#: The third way a title goes missing: the whole entry heading arrives under `employer`.
#: The doubled spaces are real — a PDF text layer sets every word separately, and the
#: model's JSON does not, so the two only match once whitespace is collapsed.
GLUED_HEADING = """
PROFESSIONAL  EXPERIENCE
Head  of  Development  —  OMNIVISER  (omniviser.ai)
2024  –  Present
"""


def test_an_entry_heading_filed_as_the_employer_is_split(monkeypatch):
    # Live on Zawiński's CV, on all six roles: valid JSON describing six companies that
    # nobody holds a job at.
    replies(monkeypatch, payload(role("", "Head of Development — OMNIVISER", "2024", "Present")))
    cv = extract(scrubbed(GLUED_HEADING))
    recovered = [r for s in cv.sections for r in s.roles][0]
    assert (recovered.title, recovered.employer) == ("Head of Development", "OMNIVISER")


def test_a_dashed_employer_beside_its_own_dates_is_never_split(monkeypatch):
    # "London Stock Exchange – LCH" is one company. Cutting it would invent a title *and*
    # corrupt the employer, so the source has to show the heading on its own line first.
    replies(monkeypatch, payload(role("", "London Stock Exchange – LCH", "Aug 2016", "Oct 2017")))
    cv = extract(scrubbed("Programme Director, London Stock Exchange – LCH, Aug 2016 – Oct 2017\n"))
    assert [r.employer for s in cv.sections for r in s.roles] == ["London Stock Exchange – LCH"]


def test_the_word_in_front_of_a_date_is_not_taken_for_a_title(monkeypatch):
    # "since May 2025" puts a preposition exactly where "Technical Lead  |  May 2024"
    # puts a title. Nothing else names this job, so it stays unnamed and the QA report
    # says so — filing it as "since" would be worse.
    replies(monkeypatch, payload(role("", "Omniviser", "May 2025", "Present")))
    cv = extract(scrubbed("Omniviser\nsince May 2025\n"))
    assert [r.title for s in cv.sections for r in s.roles] == [""]


def test_titles_that_cannot_be_recovered_are_asked_again(monkeypatch):
    # Nothing in the source names these jobs, so the deterministic pass cannot help
    # and the model gets a second try.
    bare = "\n".join(f"Role {n} | 20{n:02d} - 20{n + 1:02d}" for n in range(10, 18))
    seen = replies(monkeypatch, UNTITLED, COMPLETE)
    extract(scrubbed(bare))
    assert len(seen) == 2


def test_a_gutted_extraction_is_asked_again_and_recovered(monkeypatch):
    seen = replies(monkeypatch, GUTTED, COMPLETE)
    cv = extract(scrubbed(RICH_SOURCE))
    assert len(seen) == 2
    assert sum(len(s.roles) for s in cv.sections) == 5


def test_the_complaint_names_what_went_missing(monkeypatch):
    seen = replies(monkeypatch, GUTTED, COMPLETE)
    extract(scrubbed(RICH_SOURCE))
    assert "valid JSON but lost content" in seen[1]
    assert "distinct dates reached the document" in seen[1]
    assert "Invent nothing" in seen[1]


def test_the_first_answer_is_kept_when_the_retry_is_no_better(monkeypatch):
    # Asking twice must never make the document worse than asking once.
    partial = payload(*COMPLETE["sections"][0]["roles"][:3])
    seen = replies(monkeypatch, partial, GUTTED)
    cv = extract(scrubbed(RICH_SOURCE))
    assert len(seen) == 2
    assert sum(len(s.roles) for s in cv.sections) == 3


def test_it_asks_only_once_more_even_if_the_retry_also_fails(monkeypatch):
    seen = replies(monkeypatch, GUTTED, GUTTED)
    cv = extract(scrubbed(RICH_SOURCE))
    assert len(seen) == 2, "one retry, not a loop"
    # And the reviewer still gets told, because the QA report runs the same check.
    from cv_blinder.quality import lost_dates

    assert lost_dates(cv, RICH_SOURCE)


# --- reading a dropped title off its own source line -------------------------

NESTED_SOURCE = """
GLOBAL SHARED SERVICES ORGANIZATION (ANONYMIZED)  |  Oct 2022 – Present
Technical Lead  |  May 2024 – Present  •  PROMOTED / EXPANDED RESPONSIBILITY
Automation Lead  |  Oct 2022 – May 2024
"""


def test_a_dropped_title_is_read_off_the_source_line(monkeypatch):
    replies(monkeypatch, payload(role("", "Global Shared Services", "May 2024", "Present")))
    cv = extract(ScrubResult(text=NESTED_SOURCE, first_name="Marek", last_name="W"))
    assert cv.sections[0].roles[0].title == "Technical Lead"


def test_a_title_with_a_date_word_inside_is_recovered(monkeypatch):
    # "now" inside "Snowflake" read as a date, so the title line had a date the role
    # did not own, and the title stayed empty.
    source = "Snowflake Data Engineer  |  May 2024 – Present\n"
    replies(monkeypatch, payload(role("", "Acme", "May 2024", "Present")))
    cv = extract(ScrubResult(text=source, first_name="Marek", last_name="W"))
    assert cv.sections[0].roles[0].title == "Snowflake Data Engineer"


def test_the_employers_own_span_is_not_mistaken_for_a_job(monkeypatch):
    # "Oct 2022 – Present" is the employer heading; "Oct 2022 – May 2024" is the job.
    # Matching on both dates is what keeps them apart.
    replies(monkeypatch, payload(role("", "Global Shared Services", "Oct 2022", "May 2024")))
    cv = extract(ScrubResult(text=NESTED_SOURCE, first_name="Marek", last_name="W"))
    assert cv.sections[0].roles[0].title == "Automation Lead"


def test_an_ambiguous_line_is_left_alone(monkeypatch):
    source = "Consultant | 2019 – 2020\nAdvisor | 2019 – 2020\n"
    replies(monkeypatch, payload(role("", "Acme", "2019", "2020")))
    cv = extract(ScrubResult(text=source, first_name="Marek", last_name="W"))
    assert cv.sections[0].roles[0].title == "", "a wrong title is worse than an absent one"


def test_a_bare_date_line_yields_no_title(monkeypatch):
    replies(monkeypatch, payload(role("", "Acme", "Jan 2018", "Sep 2018")))
    cv = extract(ScrubResult(text="Jan 2018 – Sep 2018\n", first_name="Marek", last_name="W"))
    assert cv.sections[0].roles[0].title == ""


def test_a_title_the_model_did_supply_is_never_overwritten(monkeypatch):
    replies(
        monkeypatch, payload(role("Tech Lead", "Global Shared Services", "May 2024", "Present"))
    )
    cv = extract(ScrubResult(text=NESTED_SOURCE, first_name="Marek", last_name="W"))
    assert cv.sections[0].roles[0].title == "Tech Lead"


# --- the reply budget grows with the CV ---------------------------------------


def _budget_seen(monkeypatch, tmp_path, text, config):
    seen = []

    def complete(prompt, schema, cfg):
        seen.append(cfg)
        return MINIMAL

    monkeypatch.setattr(extract_mod.llm, "complete", complete)
    extract(ScrubResult(text=text, first_name="Noel"), config=config)
    return seen[0]


def test_short_cv_keeps_the_configured_budget(monkeypatch, tmp_path):
    config = fake_config(tmp_path, MINIMAL)
    seen = _budget_seen(monkeypatch, tmp_path, "Engineer 2020-2024\n" * 200, config)
    assert (seen.max_tokens, seen.timeout) == (config.max_tokens, config.timeout)


def test_long_cv_raises_max_tokens_and_timeout(monkeypatch, tmp_path):
    # Real case 2026-11-10: a 46-page CV (143 654 chars) hit max_tokens at 16k and
    # again at 48k; it passed at 120k with a 4800 s timeout.
    config = fake_config(tmp_path, MINIMAL)
    seen = _budget_seen(monkeypatch, tmp_path, "x" * 143_654, config)
    assert 100_000 <= seen.max_tokens <= extract_mod.MAX_REPLY_TOKENS
    assert seen.timeout >= 2_400


def test_budget_is_capped_and_never_lowers_an_explicit_setting(monkeypatch, tmp_path):
    model = str(tmp_path / "cv.json")
    big = LLMConfig(provider="fake", model=model, max_tokens=128_000, timeout=9_000)
    (tmp_path / "cv.json").write_text(json.dumps(MINIMAL))
    assert _budget_seen(monkeypatch, tmp_path, "x" * 1_000_000, big).max_tokens == 128_000
    huge = _budget_seen(monkeypatch, tmp_path, "x" * 1_000_000, fake_config(tmp_path, MINIMAL))
    assert huge.max_tokens == extract_mod.MAX_REPLY_TOKENS
    assert _budget_seen(monkeypatch, tmp_path, "x", big).timeout == 9_000
