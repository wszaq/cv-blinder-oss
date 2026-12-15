"""Stage 2 — pull identifying data out before anything reaches a model.

Two jobs, and the second is the one people miss:

1. The candidate's contact details never leave the machine.
2. The exit gate gets **ground truth**. Because we know the exact literals we
   removed, `gate.py` can assert those strings are absent from the rendered PDF
   instead of sweeping it with regexes and hoping. That is the difference between
   catching the leak in the Noel sample and shipping it.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from .schema import PIIItem, PIIKind

EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")

LINKEDIN_RE = re.compile(
    r"\b(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/(?:in|pub)/[\w%-]+/?", re.I
)

URL_RE = re.compile(r"\b(?:https?://|www\.)[\w.-]+\.[a-z]{2,}(?:/[^\s,;)]*)?", re.I)

#: Hosts a bare profile link actually uses. Kept short and explicit rather than
#: "any two letters": a CV is full of dotted technology names, and an open TLD
#: turns `Xamarin.Forms/...` into a URL.
_BARE_URL_TLD = "com|org|net|io|dev|me|co|pl|uk|de|eu|ai"

#: A profile URL written without a scheme and without `www.` —
#: ``credly.com/users/sergei-bondarenko``, ``github.com/<slug>``, ``medium.com/@<slug>``.
#: `URL_RE` requires one or the other, so this shape walked through scrub untouched
#: and reached the blind CV with the candidate's full name in the slug (Sergei B.,
#: 2026-09-15); only the extraction step catching it by eye kept it off the document.
#: It is the same shape `_WRAPPED_URL` has always accepted on its second branch.
#:
#: A path is mandatory. A bare host identifies nobody — `example.com` in a footer
#: is not PII — and requiring it keeps ordinary prose out. The `.net` technology names
#: are excluded because `ASP.NET/MVC` is otherwise a textbook host-plus-path.
BARE_URL_RE = re.compile(
    rf"(?<![\w@/.])(?!(?:asp|vb|ado)\.net\b)(?:[\w-]+\.)+(?:{_BARE_URL_TLD})/[^\s,;)]+",
    re.I,
)

#: Deliberately permissive on separators, then validated on digit count so that
#: dates, money and version strings don't get eaten.
PHONE_RE = re.compile(r"(?<![\w.])\(?\+?\d[\d\s().\-/]{7,}\d(?![\w])")

#: A URL broken across lines by the PDF's own wrapping, e.g.
#: ``www.linkedin.com/in/hugo-\nexample-10928b132``. Joining only when the
#: prefix is already URL-shaped keeps genuinely hyphenated words ("cross-\nfunctional")
#: intact.
_WRAPPED_URL = re.compile(
    r"((?:https?://|www\.)[\w./%-]*[\w%]|[\w-]+\.(?:com|org|net|io|co\.uk|pl)/[\w./%-]*[\w%])"
    r"-[ \t]*\n[ \t]*([\w%-]+)",
    re.I,
)

#: "12 Example Street", "Flat 3, 44 High Rd" — light-touch, first line of an address.
ADDRESS_RE = re.compile(
    r"\b\d{1,4}[a-z]?[ ,]+(?:[A-Z][\w'-]+[ ,]+){0,3}"
    r"(?:Street|St\.?|Road|Rd\.?|Avenue|Ave\.?|Lane|Ln\.?|Drive|Dr\.?|Close|Court|Ct\.?"
    r"|Way|Place|Pl\.?|Terrace|Boulevard|Blvd\.?|ul\.|ulica|aleja|al\.)\b",
    re.I,
)

#: A phone number must have this many digits to count. Below it we are looking at
#: a date range or a reference number.
_MIN_PHONE_DIGITS = 9
_MAX_PHONE_DIGITS = 15

#: Years and year ranges that PHONE_RE would otherwise grab.
_YEARISH = re.compile(r"^[\d\s\-–/.()]{4,}$")


@dataclass
class ScrubResult:
    text: str
    items: list[PIIItem] = field(default_factory=list)
    #: Real name, held back from the model but needed to build "Noel H.".
    first_name: str = ""
    last_name: str = ""

    def literals(self) -> list[str]:
        """Every string the rendered PDF must not contain."""
        out = [i.value for i in self.items]
        if self.last_name:
            out.append(self.last_name)
        return out


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _plausible_phone(value: str) -> bool:
    digits = _digits(value)
    if not (_MIN_PHONE_DIGITS <= len(digits) <= _MAX_PHONE_DIGITS):
        return False

    # Employment date ranges are the main false positive, and they are the
    # expensive one: scrubbing "8.2017 - 5.2024" as a phone number deletes the
    # dates from the CV before the model ever sees them. Any four-digit group
    # that reads as a year settles it — real numbers do not carry one
    # ("+44 7 700 900 456", "(+44) 7700 900123", "600 100 200" all pass).
    groups = [g for g in re.split(r"\D+", value.strip()) if g]
    return not any(len(g) == 4 and 1900 <= int(g) <= 2099 for g in groups)


#: Words that look like names positionally but never are. A LinkedIn export's
#: sidebar puts "Contact" on the same visual line as the candidate's name.
_NOT_NAME_WORDS = frozenset(
    {
        "contact",
        "curriculum",
        "vitae",
        "resume",
        "resumé",
        "profile",
        "summary",
        "about",
        "skills",
        "experience",
        "education",
        "languages",
        "certifications",
        "top",
        "page",
        "mobile",
        "email",
        "phone",
        "tel",
        "address",
        "linkedin",
        "interim",
        "confidential",
    }
)

_NAME_WORD = re.compile(r"[A-Z][a-zà-ÿA-ZÀ-Ÿ'’-]+")


def _name_fragments(line: str) -> list[str]:
    """Split a line into column-ish fragments.

    `pdfplumber`'s ``layout=True`` keeps columns on one physical line separated by
    runs of spaces, so "Contact          Hugo Draganov" must be split before
    either half can be read as a name.
    """
    return [frag.strip() for frag in re.split(r"\s{2,}|\t|\|", line) if frag.strip()]


def _as_name(fragment: str) -> tuple[str, str] | None:
    parts = fragment.split()
    if not (2 <= len(parts) <= 4):
        return None
    if any(ch.isdigit() for ch in fragment) or "@" in fragment:
        return None
    if not all(_NAME_WORD.fullmatch(p) for p in parts):
        return None
    if any(p.lower() in _NOT_NAME_WORDS for p in parts):
        return None
    return parts[0], parts[-1]


def _line_candidates(line: str) -> list[tuple[str, str]]:
    """Names readable from one physical line.

    Two readings are needed because ``layout=True`` pads with spaces both *between*
    columns and *within* a heading — one sample renders as
    ``"Contact       Hugo    Draganov"``, where the name itself is split by the
    same separator that divides the columns. So try each fragment on its own, and
    also try the run of single-word fragments joined back together.
    """
    fragments = _name_fragments(line)
    found: list[tuple[str, str]] = []

    for fragment in fragments:
        if (name := _as_name(fragment)) is not None:
            found.append(name)

    # Join consecutive single-word fragments, skipping obvious non-name tokens.
    run: list[str] = []
    for fragment in [*fragments, ""]:
        single = len(fragment.split()) == 1 and bool(_NAME_WORD.fullmatch(fragment))
        if single and fragment.lower() not in _NOT_NAME_WORDS:
            run.append(fragment)
            continue
        if len(run) >= 2 and (name := _as_name(" ".join(run))) is not None:
            found.append(name)
        run = []

    return found


def detect_name(text: str, source_path: Path | None = None) -> tuple[str, str]:
    """Best-effort candidate name, cross-checked across three independent signals.

    Returns ``("", "")`` when unsure — the caller then demands ``--name`` rather
    than guessing, because a wrong name means a wrong blinding.
    """
    # Scan generously: once a two-column page is linearised the sidebar comes
    # first, so the candidate's own name can sit a dozen lines down.
    from_text: list[tuple[str, str]] = []
    for line in text.splitlines()[:40]:
        from_text.extend(_line_candidates(line))

    from_filename: tuple[str, str] | None = None
    if source_path:
        stem = re.split(r"\bCV\b|\bResume\b|\bProfile\b|[-_]", source_path.stem, flags=re.I)[0]
        parts = [p for p in re.split(r"[\s.]+", stem) if p.isalpha()]
        if len(parts) >= 2:
            from_filename = (parts[0].capitalize(), parts[1].capitalize())

    # An email local part like "noel.hartley" or "jonas_hale" corroborates a surname.
    email_tokens: set[str] = set()
    for match in EMAIL_RE.finditer(text):
        local = match.group(0).split("@", 1)[0].lower()
        email_tokens.update(t for t in re.split(r"[._-]+", local) if len(t) > 2)

    def score(name: tuple[str, str]) -> int:
        first, last = name
        points = 0
        if from_filename:
            if first.lower() == from_filename[0].lower():
                points += 2
            if last.lower() == from_filename[1].lower():
                points += 2
        if first.lower() in email_tokens:
            points += 1
        if last.lower() in email_tokens:
            points += 1
        return points

    # A heading like "Relational Databases" is indistinguishable from a name by
    # shape alone, so a text candidate must be corroborated by the filename or the
    # email local part before we trust it. The document body is authoritative when
    # corroborated; the filename is only a fallback, because filenames carry typos
    # — one sample is named "Hugo Draganv" for a document that says "Draganov".
    if from_text:
        best = max(from_text, key=score)
        if score(best) >= 1:
            return best
    if from_filename:
        return from_filename

    # Deliberately give up rather than guess. "Relational Databases" is
    # indistinguishable from a name by shape, and blinding the wrong token would
    # both leak the real surname and put nonsense in the page header. The CLI
    # turns this into a request for --name.
    return "", ""


#: "W", "W." — a surname that is already an initial.
_INITIAL = re.compile(r"^[^\W\d_]\.?$", re.UNICODE)


def nothing_to_blind(last_name: str) -> bool:
    """Was there no candidate name for this run to remove?

    True both when the source never had one and when the operator supplied an initial
    — the two ways an already-anonymised CV arrives. It does **not** mean the run did
    nothing: contact details are still scrubbed and the exit gate still sweeps, which
    is what catches the phone number a hand-anonymiser missed.
    """
    return not last_name.strip() or is_initial(last_name)


def is_initial(last_name: str) -> bool:
    """Is this surname already blinded?

    An already-anonymised CV names its candidate "Adam K.", and running one back
    through the tool is a reformatting job, not a blinding job. Treating that "W" as
    a surname to remove is incoherent twice over: there is nothing in the document to
    remove, and `display_name` is built *from* the surname's first letter, so the
    header the tool correctly produces — ADAM K. — contains the very literal the exit
    gate then hunts for. The gate failed its own output on exactly this input.
    """
    return bool(_INITIAL.match(last_name.strip()))


def scrub(
    text: str,
    source_path: Path | None = None,
    *,
    name_override: tuple[str, str] | None = None,
) -> ScrubResult:
    """Replace identifying data with placeholders and record what was removed."""
    items: list[PIIItem] = []
    counters: dict[PIIKind, int] = {}

    def placeholder_for(kind: PIIKind) -> str:
        counters[kind] = counters.get(kind, 0) + 1
        return f"<<{kind.value.upper()}_{counters[kind]}>>"

    def substitute(pattern: re.Pattern[str], kind: PIIKind, body: str) -> str:
        seen: dict[str, str] = {}

        def repl(match: re.Match[str]) -> str:
            value = match.group(0).strip()
            if kind is PIIKind.PHONE and not _plausible_phone(value):
                return match.group(0)
            if value in seen:
                return seen[value]
            token = placeholder_for(kind)
            seen[value] = token
            items.append(PIIItem(kind=kind, value=value, placeholder=token))
            return token

        return pattern.sub(repl, body)

    # Rejoin URLs the PDF wrapped mid-token, so a LinkedIn slug is captured whole
    # rather than truncated at the line break.
    body = _WRAPPED_URL.sub(lambda m: f"{m.group(1)}-{m.group(2)}", text)

    # Order matters: LinkedIn URLs before generic URLs, emails before phones
    # (an email can contain digit runs).
    body = substitute(EMAIL_RE, PIIKind.EMAIL, body)
    body = substitute(LINKEDIN_RE, PIIKind.LINKEDIN, body)
    body = substitute(URL_RE, PIIKind.URL, body)
    # After URL_RE, so a link that does carry a scheme is matched by the stricter
    # pattern first and this one only ever sees what that leaves behind.
    body = substitute(BARE_URL_RE, PIIKind.URL, body)
    body = substitute(ADDRESS_RE, PIIKind.ADDRESS, body)
    body = substitute(PHONE_RE, PIIKind.PHONE, body)

    first, last = name_override or detect_name(text, source_path)
    if last and not is_initial(last):
        # Surname only. The given name stays: the blind CV shows it anyway
        # ("Jonas H."), and third-person ABOUT paragraphs read as the candidate
        # wrote them — "Throughout his career, Jonas has..." — which matters
        # because ABOUT is carried across verbatim.
        pattern = re.compile(rf"(?<![\w]){re.escape(last)}(?![\w])")
        if pattern.search(body):
            token = placeholder_for(PIIKind.NAME)
            body = pattern.sub(token, body)
            items.append(PIIItem(kind=PIIKind.NAME, value=last, placeholder=token))

    return ScrubResult(text=body, items=items, first_name=first, last_name=last)
