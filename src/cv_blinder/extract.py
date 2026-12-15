"""Stage 3 — the one stage that calls a model, and the one stage that can be wrong.

Everything downstream is a pure function of the `CV` this produces, so the whole
"model agnostic" claim rests on the JSON being schema-valid: a different provider
can extract better or worse, but it cannot change the branding, the layout, or
what gets blinded.

The schema handed to the model is generated from the pydantic models rather than
written out by hand, so the prompt and the validator can never drift apart.
"""

import json
import re
from dataclasses import replace
from functools import cache
from typing import Any

from pydantic import ValidationError

from . import llm, quality
from .llm import LLMConfig, LLMError
from .schema import CV
from .scrub import ScrubResult
from .sections import SYNONYMS

#: Keywords Anthropic's structured-output subset rejects, and that no provider
#: needs in order to produce a good CV. Dropping them keeps one schema portable.
_UNSUPPORTED = frozenset(
    {
        "title",
        "default",
        "format",
        "pattern",
        "examples",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
    }
)


def _deref(node: Any, defs: dict[str, Any]) -> Any:
    """Inline every ``$ref``.

    Provider support for ``$defs``/``$ref`` is uneven, and the CV models are not
    recursive, so inlining costs a few hundred tokens and removes the question.
    """
    if isinstance(node, list):
        return [_deref(item, defs) for item in node]
    if not isinstance(node, dict):
        return node

    if ref := node.get("$ref"):
        target = defs[ref.rsplit("/", 1)[-1]]
        merged = {**_deref(target, defs), **{k: v for k, v in node.items() if k != "$ref"}}
        return merged

    out = {key: _deref(value, defs) for key, value in node.items() if key not in _UNSUPPORTED}
    if "properties" in out or out.get("type") == "object":
        out["additionalProperties"] = False
        # Every property is required. Anthropic rejects a schema with more than
        # 24 *optional* parameters outright ("grammar compilation inefficient"),
        # and this model has 27; marking them required takes that count to zero.
        # Nothing is lost — the nullable fields still accept null, the list
        # fields still accept [] — and it is what OpenAI's strict mode wants too.
        out["required"] = sorted(out.get("properties", {}))
    return out


@cache
def cv_json_schema() -> dict[str, Any]:
    """The `CV` model as a schema every adapter can send unmodified."""
    raw = CV.model_json_schema()
    defs = raw.pop("$defs", {})
    return _deref(raw, defs)


def _catalogue() -> str:
    lines = [f"- {stype.value}: {' · '.join(phrases)}" for stype, phrases in SYNONYMS.items()]
    lines.append("- generic: any other heading — keep its exact wording in source_label")
    return "\n".join(lines)


PROMPT = """\
Convert one CV into structured JSON.

You are the only non-deterministic step in this pipeline. Everything after you is
a pure function of your output, so the JSON you return decides the finished
document.

RULES

1. Preserve everything. Every section of the source must appear in `sections`. A
   heading you do not recognise is not a reason to drop it — give it type
   "generic" and put its exact wording in `source_label`. Silently losing a
   section is the single worst thing you can do here.
2. Never invent. If the source does not say it, leave the field empty or null.
   Do not infer employers, dates, figures, or qualifications.
3. Contact details were removed before you saw this text and replaced with
   placeholders like <<EMAIL_1>> or <<NAME_1>>. Copy any you encounter through
   verbatim. Never guess at what one stood for and never write a real email,
   phone number, or URL of your own.
4. Keep `sections` in the order the source presents them.
5. ABOUT / summary text is carried across character for character. Do not fix
   grammar, do not convert third person to first person, do not shorten it.
6. Roles normalise to role-first: `title` is the job title, `employer` the
   company. Dates go in `start` and `end` exactly as written ("Aug 2016",
   "Present", "9.2022", "obecnie"). A per-role city goes in `location`; a
   LinkedIn-style "(4 months)" goes in `duration` — both are captured so a later
   stage can drop them.
   **`title` must be filled whenever the entry names a job.** Some CVs give the
   title on its own labelled row — "Stanowisko: Staffing Manager", "Position:",
   "Role:" — under a company heading. That value is the `title`. It is not a
   `meta` row and it is not an `employer_note`.
7. Keep bullets as bullets. When the source labels a run of them
   ("Accomplishments", "Key accountabilities"), that label is the
   `bullet_groups[].label`.
8. Label/value rows — "Organisations:", "Annual Revenues:", "Team Size:" — are
   `pairs`, not prose. Rows attached to a single role go in that role's `meta`.
   The one exception is the row naming the job itself ("Stanowisko:",
   "Position:", "Role:"): rule 6 wins, and its value becomes `title`.
9. `candidate.first_name` comes from the document. Leave `last_name` empty; it
   has already been removed. `source_headline` is the candidate's own title line
   verbatim if there is one. `headline_options` is two or three short role
   headlines, `source_headline` first when it exists.
10. Rate or salary expectations and demographic details (date of birth,
    nationality, marital status, gender) are captured, not dropped — a later
    stage removes them and has to be able to report what it removed.
11. `genre` is "linkedin_export" when the text shows a Contact / Top Skills
    sidebar and company-first role entries, otherwise "cv".
12. `generated_about` is the one field where you write rather than transcribe, and
    rule 2 still binds. Leave it "" when the CV has any about / summary / profile /
    objective section of its own — that one is used verbatim. Only when there is
    none, write 2-4 third-person sentences in which **every clause traces to a line
    already in this CV**: years of experience only if the dates say so, a domain
    only if the roles name it, a seniority only if a title carries it. No employer,
    figure, qualification or claim that is not already above. Prefer a short, plain
    paragraph to a flattering one; write nothing you could not point at.
13. **Every certification also goes in one `certifications` section**, one item each,
    as the CV names it: certificates and exams held, including language certificates
    (CAE, Zertifikat Deutsch). This applies even when the CV lists a certification
    under training, skills, languages, personal data or a combined heading. Keep it in
    its original place as well. Courses without a certificate are not certifications.

{style}
SECTION TYPES

{catalogue}

SCHEMA

{schema}

CV TEXT

{text}

Return the JSON object only — no prose, no code fences.
"""


def build_prompt(text: str, about_style: str = "") -> str:
    return PROMPT.format(
        catalogue=_catalogue(),
        schema=json.dumps(cv_json_schema(), indent=2),
        style=_style_block(about_style),
        text=text,
    )


def _style_block(about_style: str) -> str:
    """Approved ABOUT paragraphs, fed back in as the house voice.

    The review asked for generated ABOUTs to follow the desk's corrections rather
    than the model's instincts. The mechanism is deliberately a plain file the
    reviewer appends a corrected paragraph to: nothing learns on its own here, and
    a file someone edited on purpose is the only training signal worth having.
    """
    if not about_style.strip():
        return ""
    return (
        "HOUSE VOICE FOR `generated_about`\n\n"
        "Approved paragraphs from previous CVs. Match their register, length and\n"
        "sentence shape. Never borrow their facts.\n\n"
        f"{about_style.strip()}\n\n"
    )


#: Largest reply we ask for. 120k passed on the 46-page CV of 2026-11-10.
MAX_REPLY_TOKENS = 120_000
#: Reply tokens per source character: the JSON restates the CV and thinking shares
#: the same budget. 143k chars needed more than 48k and passed at 120k.
_TOKENS_PER_CHAR = 0.8
#: Seconds per reply token, slow enough for that 25-minute run to fit.
_SECONDS_PER_TOKEN = 0.025


def _sized(config: LLMConfig | None, text: str) -> LLMConfig | None:
    """Raise the reply budget and timeout to fit a long CV; never lower them."""
    if config is None:
        return None
    tokens = min(MAX_REPLY_TOKENS, int(len(text) * _TOKENS_PER_CHAR))
    tokens = max(config.max_tokens, tokens)
    timeout = max(config.timeout, tokens * _SECONDS_PER_TOKEN)
    return replace(config, max_tokens=tokens, timeout=timeout)


def extract(scrubbed: ScrubResult, *, config: LLMConfig | None = None, about_style: str = "") -> CV:
    """Scrubbed text -> validated `CV`.

    Two kinds of re-ask, both driven by evidence rather than hope.

    A schema violation gets one repair round-trip, for the same reason the router
    retries unparseable JSON: models miss a required field far more often than they
    produce something unusable, and re-asking with the validator's own complaint fixes
    most of it.

    A reply that is schema-valid but demonstrably incomplete gets one more attempt, and
    the better of the two is kept. This is not defensive padding: two runs on the same
    file minutes apart returned 23 roles and 1, and another returned 11 roles with every
    job title empty. `quality.defects` measures the gap against the source, so the retry
    fires on proof and the complaint sent with it names what went missing.

    The model is therefore called once on a clean CV, and at most twice more when its
    own output shows it went wrong.
    """
    config = _sized(config, scrubbed.text)
    prompt = build_prompt(scrubbed.text, about_style)
    first = _attempt(prompt, scrubbed, config)

    faults = quality.defects(first, scrubbed.text)
    if not faults:
        return first

    # Schema-valid and still wrong. Same move as the schema repair above — hand the
    # model its own failure and ask again — because the failure is measurable: dates
    # and job titles that are in the source and not in the reply.
    second = _attempt(f"{prompt}\n\n---\n{_complaint(faults)}", scrubbed, config)
    return max((first, second), key=lambda cv: quality.score(cv, scrubbed.text))


def _complaint(faults: list[str]) -> str:
    listed = "\n".join(f"  - {fault}" for fault in faults)
    return (
        "Your previous reply was valid JSON but lost content from the CV:\n"
        f"{listed}\n"
        "Read the document again and return every role it contains, each with its own "
        "`title` and its own `start`/`end` dates. A job title sits beside the dates on "
        "the role's own line; an employer heading above a run of roles is the employer, "
        "not one of them. Invent nothing — rule 2 still holds.\n"
        "Return the corrected JSON object only."
    )


def _attempt(prompt: str, scrubbed: ScrubResult, config: LLMConfig | None) -> CV:
    """One model call, validated, with a single schema-repair round-trip."""
    schema = cv_json_schema()
    try:
        cv = CV.model_validate(llm.complete(prompt, schema, config))
    except ValidationError as first:
        repair = (
            f"{prompt}\n\n---\nYour previous reply did not match the schema:\n"
            f"{_readable(first)}\nReturn the corrected JSON object only."
        )
        try:
            cv = CV.model_validate(llm.complete(repair, schema, config))
        except ValidationError as second:
            raise LLMError(f"Extraction did not match the schema:\n{_readable(second)}") from second

    # The model never saw the surname, and its guess at the given name is weaker
    # than the scrubber's cross-checked one.
    cv.candidate.first_name = scrubbed.first_name or cv.candidate.first_name
    cv.candidate.last_name = scrubbed.last_name
    _promote_titles(cv)
    _clear_non_titles(cv)
    _recover_titles(cv, scrubbed.text)
    return cv


def _clear_non_titles(cv: CV) -> None:
    """Empty a `title` that cannot be a job title, so recovery gets a chance at the slot.

    Seen live, and it shipped: `title='(omniviser.ai)'` beside
    `employer='Head of Development — OMNIVISER'` and the same parenthetical already in
    `employer_note`. The model duplicated the company's domain into the title, and the
    document printed a web address where the job belongs — valid JSON, nothing missing,
    and wrong in the one line a staffing desk reads first. A wholly parenthesised string
    is never a job title.
    """
    for section in cv.sections:
        for role in section.roles:
            title = role.title.strip()
            if title.startswith("(") and title.endswith(")"):
                role.title = ""


#: Separators a CV puts between a job title and its dates on one line.
_TITLE_TAIL = re.compile(r"[\s|•·—–\-,:]+$")

#: Words a CV writes in front of a date. They sit exactly where a title would and are
#: not one: "since May 2025" would otherwise file the job as "since".
_DATE_LEAD = frozenset({"since", "from", "to", "od", "do"})


def _recover_titles(cv: CV, source_text: str) -> None:
    """Read a dropped job title off the source, around the line carrying its dates.

    The layout is an employer heading over a run of nested jobs, each written
    ``Technical Lead  |  May 2024 – Present``. Extraction takes the employer, the dates
    and the trailing notes, and leaves `title` empty — on one CV it did that to all 11
    roles, twice in a row, and asking again with the failure quoted back did not help.
    Same lesson as `_promote_titles`: when a model will not be talked into a structural
    fact, take it deterministically.

    Two layouts put the title in two places, and the second one is the more common:

    - beside the dates — ``Technical Lead  |  May 2024 – Present``;
    - stacked above them, one field per line — ``Omniviser`` / ``SOLUTION ARCHITECT`` /
      ``since May 2025``. Reading only the date line recovered nothing here and printed
      a seven-job career as seven unnamed jobs.

    The date line is found by *its dates being a subset of the role's own*, which is what
    tells the employer's span apart from the jobs beneath it — "Oct 2022 – Present" over
    "Oct 2022 – May 2024" — and, unlike requiring both dates on the line, still finds a
    line that states only the start ("since May 2025"). Ambiguity is always left alone:
    a wrong title is worse than an absent one, and the QA report flags what stays absent.
    """
    lines = source_text.splitlines()
    for section in cv.sections:
        for role in section.roles:
            if role.title.strip() or not (role.start.strip() and role.end.strip()):
                continue
            own = quality.dates_in(role.start) | quality.dates_in(role.end)
            matches = [
                i
                for i, line in enumerate(lines)
                if line.strip() and role.start in line and quality.dates_in(line) <= own
            ]
            if len(matches) != 1:
                continue
            line = lines[matches[0]]
            candidate = _TITLE_TAIL.sub("", line[: line.index(role.start)]).strip()
            if candidate.casefold() in _DATE_LEAD:
                candidate = ""
            if not candidate:
                candidate = _stacked_title(lines, matches[0], role.employer)
            if not candidate:
                split = _split_entry_heading(lines, matches[0], role.employer)
                if split:
                    candidate, role.employer = split
            if _plausible_title(candidate, role.employer):
                role.title = candidate


def _above(lines: list[str], index: int) -> tuple[int, str] | None:
    """The nearest non-blank line before `index`, with its own index."""
    for i in range(index - 1, -1, -1):
        if lines[i].strip():
            return i, lines[i].strip()
    return None


def _stacked_title(lines: list[str], index: int, employer: str) -> str:
    """The title out of an employer / title / dates stack, or "" if it is not one.

    The line above a date line is only sometimes a bare job title. It is also, on real
    CVs in this batch, a whole entry heading that repeats the employer — ``Head of
    Development — OMNIVISER (omniviser.ai)`` — or the last line of a wrapped one, which
    can be as bare as ``Malta``. Taking either would file a wrong title, which is worse
    than leaving it absent.

    Requiring the *employer* to sit directly above the candidate is what separates them:
    the whole three-line stack gets read, not just the one line that is convenient.
    """
    above = _above(lines, index)
    if not above or not employer.strip():
        return ""
    beside = _title_before_employer(above[1], employer)
    if beside:
        return beside
    over = _above(lines, above[0])
    if not over or _flat(employer) not in _flat(over[1]):
        return ""
    return above[1]


#: Separators a CV puts between a job title and its employer on one heading line.
_TITLE_EMPLOYER = re.compile(r"\s+[—–|@]\s+|\s+-\s+")


def _flat(text: str) -> str:
    """Casefolded with runs of whitespace collapsed.

    A PDF text layer sets every word separately, so the same heading reads
    ``Head  of  Development`` in the source and ``Head of Development`` in the model's
    JSON. Comparing them literally finds nothing.
    """
    return re.sub(r"\s+", " ", text).strip().casefold()


def _title_before_employer(line: str, employer: str) -> str:
    """The title out of a ``Head of Development — OMNIVISER (omniviser.ai)`` heading.

    Split only where the employer is demonstrably on the right of it, which is what
    makes this evidence rather than a guess about what a dash means.
    """
    for separator in _TITLE_EMPLOYER.finditer(line):
        left = line[: separator.start()].strip()
        if left and _flat(employer) in _flat(line[separator.end() :]):
            return left
    return ""


def _split_entry_heading(lines: list[str], index: int, employer: str) -> tuple[str, str] | None:
    """Split a ``Head of Development — OMNIVISER`` that arrived whole as the *employer*.

    A third way the title goes missing, and the one that looks least like a bug: the model
    files the entry heading intact under `employer` and leaves `title` empty, so the role
    is structurally valid and reads as a company nobody has a job at. Same lesson as
    `_promote_titles` — the field description says "the company name only, never the job
    title" and it is ignored anyway, so take it deterministically.

    Splitting an employer on a dash is unsafe in general: "London Stock Exchange – LCH" is
    one company, and cutting it would corrupt the employer as well as invent a title. So it
    is done only where the *source* shows that same string as the heading line directly
    above this role's dates — the layout that causes the failure. A dashed employer written
    inline with its dates never matches, and neither does one whose title the model got
    right, because this only runs on an empty title.
    """
    above = _above(lines, index)
    if not above or not employer.strip() or _flat(employer) not in _flat(above[1]):
        return None
    separator = _TITLE_EMPLOYER.search(employer)
    if not separator:
        return None
    title = employer[: separator.start()].strip()
    company = employer[separator.end() :].strip()
    if not company or not _plausible_title(title, company):
        return None
    return title, company


def _plausible_title(candidate: str, employer: str) -> bool:
    """Whether a recovered string is a job title rather than the neighbouring furniture.

    The employer itself, a second date line, and the tail of a sentence all sit one line
    above a date at some point in some CV, so each is rejected by name.
    """
    return bool(
        candidate
        and len(candidate) <= 80
        and re.search(r"[^\W\d_]", candidate)
        and not candidate.endswith((".", ":"))
        and not (candidate.startswith("(") and candidate.endswith(")"))
        and not quality.dates_in(candidate)
        and candidate.casefold() != employer.strip().casefold()
    )


#: Labels a CV uses to name the job on its own row, under a company heading.
_TITLE_LABEL = re.compile(r"^(stanowisko|position|role|job title|tytu[łl]|funkcja)$", re.I)


def _promote_titles(cv: CV) -> None:
    """Move a title-labelled row into `title` where the model left `title` empty.

    Deterministic on purpose. Three rounds of increasingly explicit prompting
    could not stop a model filing "Stanowisko: Staffing Manager" as a `meta` row
    on a Polish CV — it is a label/value row and it reads like one. A structural
    invariant belongs in code, where it cannot be talked out of.
    """
    for section in cv.sections:
        for role in section.roles:
            if role.title.strip():
                continue
            match = next((p for p in role.meta if _TITLE_LABEL.match(p.label.strip(" :"))), None)
            if match and match.value.strip():
                role.title = match.value.strip()
                role.meta = [p for p in role.meta if p is not match]


def _readable(error: ValidationError) -> str:
    return "\n".join(
        f"  {'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()[:20]
    )
