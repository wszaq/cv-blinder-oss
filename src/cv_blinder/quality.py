"""Deterministic checks on an extracted CV, shared by the retry and the QA report.

Extraction is the only stage that can be wrong, and it fails in ways that are cheap
to detect and expensive to notice by eye. Two runs on the same file, minutes apart,
gave 23 roles and 1; another gave 11 roles with every job title empty. Both look like
valid documents.

These are pure functions over a `CV` or a `BlindCV` — the two share the section shape —
so `extract()` can use them to decide whether to ask the model again, and `gate()` can
use the same ones to tell a reviewer what to read. One definition, two callers, no
chance of the retry and the report disagreeing about what "incomplete" means.

Every threshold here is calibrated against the real CVs, not guessed. The numbers are
in the comments, and each one separates a run that shipped from a run that was gutted.
"""

import re

#: Month names, January first. English, and Polish with the case forms a CV uses
#: ("Marzec, 2021", "od marca 2021", "w marcu 2021"), the short forms ("sty", "lis")
#: and the spellings without diacritics. With English names only, a Polish date read
#: as a bare year and never equalled its own English translation (19.11, 2 of 8).
_MONTH_NAMES = (  # (English, Polish)
    (r"jan(?:uary)?", r"stycz(?:eń|en|nia|niu)|sty"),
    (r"feb(?:ruary)?", r"lut(?:y|ego|ym)?"),
    (r"mar(?:ch)?", r"mar(?:zec|ca|cu)"),
    (r"apr(?:il)?", r"kwie(?:cień|cien|tnia|tniu)|kwi"),
    (r"may", r"maj[au]?"),
    (r"june?", r"czerw(?:iec|ca|cu)|cze"),
    (r"july?", r"lip(?:iec|ca|cu)?"),
    (r"aug(?:ust)?", r"sierp(?:ień|ien|nia|niu)|sie"),
    (r"sep(?:t(?:ember)?)?", r"wrze(?:sień|sien|śnia|snia|śniu|sniu)|wrz"),
    (r"oct(?:ober)?", r"pa[źz](?:dziernik[au]?)?"),
    (r"nov(?:ember)?", r"listopad(?:a|zie)?|lis"),
    (r"dec(?:ember)?", r"grud(?:zień|zien|nia|niu)|gru"),
)
#: A whole word only: "now" in "planowanie" and "present" in "presentation" are not
#: dates. A digit may touch it, because PDF text can lose its spaces ("April2016").
_WHOLE_WORD = r"(?<![^\W\d_])(?:{})(?![^\W\d_])"
_MONTH = _WHOLE_WORD.format(
    "|".join(f"(?P<en{n}>{en})|(?P<pl{n}>{pl})" for n, (en, pl) in enumerate(_MONTH_NAMES, 1))
)
#: "for current and future recruitment" is a consent clause, not an end date.
_PRESENT = _WHOLE_WORD.format(r"(?P<present>present|current(?!\s+and\s+future)|now|obecnie|nadal)")

#: A single date: "Aug 2016", "Marzec, 2021", "9.2022", "2010", "Present", "obecnie".
#: A day in front ("z dnia 27 kwietnia 2016") is matched only so that `dates_in` can
#: drop it: that is a consent clause or a birth date, which the blind removes, not a
#: span on a CV. A dated talk ("20 April 2017") goes too. That is the price: a
#: collapse loses roles, and a role carries month and year, not a day. The day can end
#: the line above the month, because a consent clause wraps anywhere (one shipped CV,
#: 19.11). A day is a whole number, so "Auth0" above "March 2021" is an employer. But
#: "Channel 4" above "March 2021" reads as a day; no shipped document had that (0 of 45).
#: A day glued to the word before it counts only when the month follows with no space:
#: "Actof10May2018" is a PDF that lost its spaces.
#:
#: The legal citations of a consent clause are matched to be dropped too: an act number
#: ("(UE) 2016/679", not "2015/2016"), a gazette reference up to its year or date ("Dz. U.
#: z 2018", "Dziennik Ustaw z 2018", "Dz. Urz. UE L 119 z 04.05.2016", "Journal of Laws
#: 2018", "OJ L 119, 4.5.2016") and an act date ("z dnia 29.08.1997"). The span after
#: "Dz. U" stops at a parenthesis, so it cannot reach past the citation. The blind
#: removes the clause, so its years read as lost content: 3 shipped CVs were flagged
#: with nothing lost (19.11). They are found by shape, not by finding the clause,
#: because the clause has no reliable end, and in a PDF that lost its spaces its
#: declaration cannot be found.
_CITATION = (
    r"\b(?:19|20)\d{2}/(?!(?:19|20)\d{2}\b)\d{3,}"
    r"|\bdz(?:iennik\w*)?\.?\s*u[^()]{0,30}?(?:\d{1,2}[./]\d{1,2}[./])?(?:19|20)\d{2}"
    r"|\bjournal\s+of\s+laws\s*(?:of\s+)?(?:19|20)\d{2}"
    r"|\boj\s+l\s*[\d/]+,?\s*\d{1,2}[./]\d{1,2}[./](?:19|20)\d{2}"
    r"|\bz\s+dnia\s+\d{1,2}[./]\d{1,2}[./](?:19|20)\d{2}"
)
DATE_POINT = re.compile(
    rf"(?P<citation>{_CITATION})"
    rf"|(?:(?<!\w)(?P<day>\d{{1,2}})\.?\s*|(?<=[^\W\d_])(?P<glued_day>\d{{1,2}}))?"
    rf"{_MONTH}\.?,?\s*'?(?P<year>\d{{2,4}})"
    r"|(?P<month_number>\d{1,2})[./](?P<month_year>\d{4})"
    r"|\b(?P<bare_year>(?:19|20)\d{2})\b"
    rf"|{_PRESENT}",
    re.I,
)

#: Below this share of the source's distinct dates, content was lost. Good runs score
#: 45/45, 43/43, 28/28, 22/22, 14/14; the gutted Jonas run scored 1/45.
RETENTION_FLOOR = 0.9

#: Fewer distinct dates than this in the source is too little signal to judge.
MIN_DATE_POINTS = 6

#: An untitled role is normal — "Career Break, Jan 2021 – Apr 2022" has no job title,
#: and Jonas's complete CV carries exactly one at 4%. A CV where *most* roles have no
#: title is a different animal: the run that dropped them all scored 100%. So the test
#: is the share, and at least two, which keeps a one-role CV on a career break quiet.
UNTITLED_SHARE = 0.5
MIN_UNTITLED = 2


def dates_in(text: str) -> set[str]:
    """Distinct dates, each in one spelling: "Marzec, 2021", "March 2021" and "3.2021"
    are all "2021-03", and "obecnie" is "present". So a translated CV keeps the dates
    of its source."""
    return {date for m in DATE_POINT.finditer(text) if (date := _one_spelling(m))}


def _one_spelling(m: re.Match) -> str | None:
    if m["citation"] or m["day"] or m["glued_day"]:
        return None
    if m["present"]:
        return "present"
    if m["bare_year"]:
        return m["bare_year"]
    if m["month_number"]:
        return f"{m['month_year']}-{int(m['month_number']):02d}"
    month = next(n for n in range(1, 13) if m[f"en{n}"] or m[f"pl{n}"])
    if m[f"pl{month}"] and len(m["year"]) < 4:
        return None  # "sie 15" is "się 15" without diacritics; Polish CVs write 4 digits
    return f"{m['year']}-{month:02d}"


def content_text(cv) -> str:
    """Every string a reader would see, flattened.

    Roles contribute `dates` rather than `start`/`end`: two fields holding two ends of
    one range are not a range, and reading them apart would count as loss.
    """
    out: list[str] = []
    for section in cv.sections:
        out += [section.label or "", section.source_label or "", section.text or "", *section.items]
        out += [f"{p.label}: {p.value}" for p in section.pairs]
        for role in section.roles:
            out += [role.title, role.employer, role.dates, role.summary or "", role.blurb or ""]
            out += [f"{p.label}: {p.value}" for p in role.meta]
            for group in role.bullet_groups:
                out += [b.text for b in group.bullets]
                out += [child for b in group.bullets for child in b.children]
    return "\n".join(out)


def completeness(cv, source_text: str) -> tuple[int, int]:
    """Distinct dates in the source, and how many of them reached the document.

    Distinct dates, not ranges and not occurrence counts, because a CV states the same
    span more than once and the finished document does not. The common layout groups
    roles under an employer — ``GLOBAL SHARED SERVICES (ANONYMIZED) | Oct 2022 –
    Present`` with two dated jobs nested beneath it — so the source carries that span
    twice while the output carries only the jobs. Counting occurrences reads the
    difference as loss and flagged a CV that lost nothing, at 72%. Distinct dates score
    that same CV 28/28.

    The cost is that a job listed twice and dropped once is invisible here. This is a
    smoke alarm for a collapse, not an audit.
    """
    source = dates_in(source_text)
    return len(source), len(source & dates_in(content_text(cv)))


def untitled_roles(cv) -> tuple[int, int]:
    """Roles with no job title, and roles in total."""
    roles = [r for s in cv.sections for r in s.roles]
    return sum(1 for r in roles if not r.title.strip()), len(roles)


def role_detail(cv) -> int:
    """Facts hanging off a role: meta rows, bullets and their children.

    This is the blind spot the other two checks leave. `completeness` counts distinct
    dates and a meta row carries none; `untitled_roles` counts titles and a meta row is
    not one. So `Contracted via: Rumble Fish` and `Employment type: Part-time
    (concurrent)` can vanish between two runs of the same CV with every existing check
    green — measured 2026-08-28, 10 meta rows against 6, same 7 roles, same 16 dates,
    token retention .954 against .949 and character count within 2%. Nothing else
    separated the two documents.

    Both rows matter to the reader: `Contracted via` is the subcontractor provenance a
    staffing desk reads, and `Employment type` is what stops two overlapping date ranges
    looking like a fabrication.

    There is deliberately no threshold on this number and it is not in `defects()`. Meta
    rows are derived by the model from an employer line rather than copied from a literal,
    so the source offers no ground truth to compare against, and the 14 shipped CVs carry
    too few of them to calibrate a floor that would not fire on good work. It is used for
    the one comparison that *is* sound — the same CV extracted twice, in `score` — and
    reported in the QA header so the number survives in the archived `.qa.md`.
    """
    return sum(
        len(role.meta)
        + sum(
            len(group.bullets) + sum(len(b.children) for b in group.bullets)
            for group in role.bullet_groups
        )
        for section in cv.sections
        for role in section.roles
    )


def lost_dates(cv, source_text: str) -> str | None:
    total, kept = completeness(cv, source_text)
    if total >= MIN_DATE_POINTS and kept < total * RETENTION_FLOOR:
        return f"only {kept} of the source's {total} distinct dates reached the document"
    return None


def lost_titles(cv) -> str | None:
    untitled, total = untitled_roles(cv)
    if untitled >= MIN_UNTITLED and untitled > total * UNTITLED_SHARE:
        return f"{untitled} of {total} roles have no job title"
    return None


def defects(cv, source_text: str) -> list[str]:
    """What is demonstrably wrong with this extraction, in plain words.

    Used two ways: as the condition for asking the model again, and as the text of the
    complaint sent with that second ask.
    """
    return [d for d in (lost_dates(cv, source_text), lost_titles(cv)) if d]


def score(cv, source_text: str) -> tuple[int, int, int]:
    """How much of the source this extraction recovered. Higher is better.

    Only ever used to choose between two attempts at the same CV. It measures recovered
    content and cannot detect the opposite failure — a model inventing roles to score
    well — which is held off by the prompt's own "never invent" rule and by the fact
    that dropping content, not adding it, is what actually happens.

    `role_detail` breaks the tie the first two fields leave. Two attempts that agree on
    dates and titles can still differ by every meta row on the CV, and without this the
    winner of that tie was whichever the comparison happened to see first — so a retry
    could quietly *replace* a rich extraction with a poorer one.
    """
    _, kept = completeness(cv, source_text)
    untitled, total = untitled_roles(cv)
    return kept, total - untitled, role_detail(cv)


#: A named organisation behind a singular senior role. "Senior Partner at Northwind
#: Technologies", "Head of AI Research at Orion Institute" — each is held by one person at a
#: time, so the pair identifies rather than describes.
#:
#: The optional tail matters. "Head **of** AGI Research **at** Orion Institute" satisfies the
#: connector on the title's own "of" and would otherwise stop before the employer, which
#: is the half that names someone.
_SINGULAR_ROLE = re.compile(
    r"\b(?:Senior Partner|Partner|Managing Director|Head|Chief [A-Z]\w+ Officer|C[EIOFT]O|"
    r"Founder|Co-?founder|Professor|Chair)\b[^.,;]{0,40}?\b(?:of|at)\s+"
    r"(?:the\s+)?[A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,3}"
    r"(?:\s+(?:at|for)\s+(?:the\s+)?[A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,3})?"
)

#: A publication or patent claim. One monograph with a named publisher is a search away
#: from a name, and unlike an employer it is not the credibility a staffing desk buys.
_PUBLICATION = re.compile(
    r"\b(?:author(?:ed|ship)?|co-author(?:ed)?|monograph|textbook|dissertation|"
    r"Springer|Elsevier|Wiley|IEEE|O'Reilly|patent(?:ed|s)?)\b",
    re.I,
)

#: Sentence split, matching `blind._SENTENCE`. A publication claim is reported once per
#: sentence rather than once per trigger word: "author of a Springer monograph" is one
#: fact and listing it three times inflates a count a reviewer is meant to weigh.
_PROSE_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def identifying_claims(cv) -> list[str]:
    """Phrases in ABOUT that narrow the candidate to one person.

    The PII gate cannot see these and is right not to: it proves that no literal the
    scrubber removed survived, and every one of these is a fact the policy deliberately
    *keeps*. Employer names are kept because on a body-leasing blind the credibility is
    the point (owner, 2026-08-28). The failure is combinatorial — a city, a named
    employer and a role only one person holds are individually fine and jointly a name.

    So this reports and never edits. Which combinations are too narrow depends on how
    rare the profile is, and a regex cannot know that; a reviewer holding the source
    can. Piotr S.'s ABOUT carried four of these at once and read as fully blinded.
    """
    sentences = [
        part
        for section in cv.sections
        if section.type.value == "about"
        for part in _PROSE_SENTENCE.split(section.text or "")
    ]

    found: list[str] = []
    for sentence in sentences:
        # Per sentence, not over the whole paragraph. The organisation charset allows a
        # dot so an acronym survives, which also lets it swallow a full stop and run on
        # into the next sentence — "Senior Partner at Northwind Analytics. He". A
        # boundary the splitter already knows about is a better fix than a subtler
        # charset.
        found += [m.group(0).strip(" .,;:") for m in _SINGULAR_ROLE.finditer(sentence)]
        if _PUBLICATION.search(sentence):
            # Once per sentence: "author of a Springer monograph" trips three patterns
            # and is one fact, and three entries inflate a count meant to be weighed.
            found.append(_shorten(sentence))
    return sorted(dict.fromkeys(found))


def _shorten(sentence: str, limit: int = 70) -> str:
    text = " ".join(sentence.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
