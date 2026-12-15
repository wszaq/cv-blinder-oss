from pathlib import Path

import pytest

from cv_blinder.schema import PIIKind
from cv_blinder.scrub import _plausible_phone, detect_name, scrub


def kinds(result) -> set[PIIKind]:
    return {i.kind for i in result.items}


def values(result, kind: PIIKind) -> list[str]:
    return [i.value for i in result.items if i.kind is kind]


def test_finds_email_phone_and_linkedin():
    text = (
        "Noel Hartley\n"
        "Mobile Tel: +44 7 700 900 456\n"
        "Email: noel.h@example.com\n"
        "LinkedIn Profile: https://www.linkedin.com/in/noel-example\n"
    )
    result = scrub(text)
    assert kinds(result) >= {PIIKind.EMAIL, PIIKind.PHONE, PIIKind.LINKEDIN}
    assert "noel.h@example.com" not in result.text
    assert "+44 7 700 900 456" not in result.text
    assert "noel-example" not in result.text


def test_a_schemeless_profile_url_is_removed():
    # Sergei B.'s Credly link, verbatim. It carries his full name in the slug and
    # URL_RE let it through because it has neither a scheme nor `www.`.
    text = "Profile: credly.com/users/sergei-bondarenko\n"
    result = scrub(text)
    assert values(result, PIIKind.URL) == ["credly.com/users/sergei-bondarenko"]
    assert "sergei-bondarenko" not in result.text


@pytest.mark.parametrize(
    "url",
    [
        "github.com/someslug",
        "gitlab.com/someslug",
        "medium.com/@someslug",
        "stackoverflow.com/users/12345/some-slug",
        "behance.net/someslug",
        "my.portfolio.dev/about",
    ],
)
def test_other_schemeless_profile_hosts_are_removed(url):
    result = scrub(f"Profile: {url}\n")
    assert values(result, PIIKind.URL) == [url]


@pytest.mark.parametrize(
    "line",
    [
        "Backend: ASP.NET/MVC, WCF, REST API",
        "Stack: VB.NET/C# and T-SQL",
        "Mobile: Xamarin.Forms/Android",
        "Delivery: CI/CD pipelines",
        "Contact us at example.com",
    ],
)
def test_dotted_technology_names_and_bare_hosts_are_not_urls(line):
    # A CV is full of dotted technology names, and a bare host identifies nobody.
    assert not scrub(line).items


def test_a_schemed_url_is_still_matched_by_the_stricter_pattern():
    text = "See https://credly.com/users/sergei-bondarenko for certificates\n"
    result = scrub(text)
    assert values(result, PIIKind.URL) == ["https://credly.com/users/sergei-bondarenko"]


def test_year_ranges_are_not_phone_numbers():
    text = "BSc Naval Architecture 1990 - 1995\nMaster of Management 1998 - 2000\n"
    result = scrub(text)
    assert PIIKind.PHONE not in kinds(result)


def test_rejoins_url_wrapped_across_lines():
    text = "www.linkedin.com/in/hugo-\nexample-10928b132 (LinkedIn)\n"
    result = scrub(text)
    assert values(result, PIIKind.LINKEDIN) == ["www.linkedin.com/in/hugo-example-10928b132"]


def test_genuine_hyphenated_word_is_not_joined():
    text = "Led cross-\nfunctional teams across EMEA.\n"
    result = scrub(text)
    assert "cross-\nfunctional" in result.text or "cross-functional" not in result.text
    assert not result.items


def test_surname_is_removed_but_given_name_survives():
    text = "Jonas Hart\nSenior Partner at Northwind Group.\nJonas Hart led the team.\n"
    result = scrub(text, name_override=("Jonas", "Hart"))
    assert "Hart" not in result.text
    assert "Jonas" in result.text


def test_detects_name_over_a_typo_in_the_filename():
    # The real sample is named "Hugo Draganv" for a document that says "Draganov".
    text = "Contact       Hugo    Draganov\nhugo.d@example.com\nSummary\n"
    first, last = detect_name(text, Path("Hugo Draganv-LI Profile.pdf"))
    assert (first, last) == ("Hugo", "Draganov")


def test_section_heading_is_not_mistaken_for_a_name():
    text = "Relational Databases\nArtificial Intelligence\nTop Skills\n"
    first, last = detect_name(text, None)
    assert (first, last) == ("", "")


def test_literals_include_the_surname_for_the_exit_gate():
    text = "Noel Hartley\nnoel.h@example.com\n"
    result = scrub(text, name_override=("Noel", "Hartley"))
    assert "Hartley" in result.literals()
    assert "noel.h@example.com" in result.literals()


@pytest.mark.parametrize(
    "value",
    [
        "8.2017 - 5.2024",
        "9.2012-10.2013",
        "2003 - 2007",
        "01.2019 – 12.2021",
    ],
)
def test_an_employment_date_range_is_not_a_phone_number(value):
    # Scrubbing these would delete the dates from the CV before the model sees
    # them — a Polish-format CV is full of them.
    assert not _plausible_phone(value)


@pytest.mark.parametrize(
    "value",
    ["600 100 200", "(+44) 7700 900123", "+44 7 700 900 456", "+48 600-100-200"],
)
def test_real_numbers_still_read_as_phones(value):
    assert _plausible_phone(value)


@pytest.mark.parametrize("last", ["W", "W.", "Ł", "K."])
def test_an_initial_is_not_treated_as_a_removable_surname(last):
    # An already-blinded CV names its candidate "Adam K."; there is nothing to remove,
    # and a one-letter pattern would redact stray initials all over the document.
    from cv_blinder.scrub import is_initial, scrub

    assert is_initial(last)
    result = scrub("Adam K. worked with W. Buffett at W Corp.", name_override=("Marek", last))
    assert result.last_name == last
    assert not [i for i in result.items if i.kind is PIIKind.NAME]
    assert "<<NAME_" not in result.text


@pytest.mark.parametrize("last", ["Wo", "Hartley", "Draganov"])
def test_a_real_surname_is_still_removed(last):
    from cv_blinder.scrub import is_initial, scrub

    assert not is_initial(last)
    result = scrub(f"Marek {last} is a lead.", name_override=("Marek", last))
    assert [i.value for i in result.items if i.kind is PIIKind.NAME] == [last]


def test_contact_data_is_still_removed_when_there_is_no_name_to_blind():
    # The load-bearing reason to run an already-anonymised CV through the tool at all:
    # whoever anonymised it by hand may have missed a phone number or an email.
    from cv_blinder.scrub import nothing_to_blind, scrub

    text = "Solution Architect\nCall 07700 900123 or mail marek@example.com\n"
    result = scrub(text, name_override=("Marek", "W"))

    assert nothing_to_blind("W") and nothing_to_blind("")
    assert "07700 900123" not in result.text
    assert "marek@example.com" not in result.text
    assert {i.kind for i in result.items} >= {PIIKind.PHONE, PIIKind.EMAIL}
