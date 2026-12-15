"""Two candidates printing as one person.

The blinding scheme is the defect, not a bug in it: `Lars B.` / `LB` is the correct
output for both Lars Becker and Lars Brandt. Nothing else in the pipeline can
see it — the PII gate passes both, both QA reports are clean, and the filenames differ
because the headlines do. The 2026-08-14 batch went to the staffing desk that way.

These tests fix the *detection*, deliberately not a resolution: the disambiguation
scheme is a staffing-desk decision, and nothing here may rename a candidate.
"""

import json

import pytest

from cv_blinder.identity import Identity, collisions, load_registry, read_identities, restated


def write(folder, stem, *, ref, name, headline="Solution Architect"):
    path = folder / f"{stem}.blind.json"
    path.write_text(
        json.dumps({"ref_code": ref, "display_name": name, "headline": headline, "sections": []}),
        encoding="utf-8",
    )
    return path


def ident(ref, name, headline="Architect", path="x.blind.json"):
    from pathlib import Path

    return Identity(ref_code=ref, display_name=name, headline=headline, path=Path(path))


# --- what counts as a collision ------------------------------------------------


def test_distinct_ref_codes_do_not_collide():
    assert collisions([ident("LB", "Lars B."), ident("AK", "Anna K.")]) == []


def test_two_candidates_sharing_a_ref_code_collide():
    found = collisions(
        [ident("LB", "Lars B.", "Solution Architect"), ident("LB", "Lars B.", "AI Executive")]
    )
    assert [c.ref_code for c in found] == ["LB"]


def test_one_candidate_in_two_brands_is_not_a_collision():
    # The standard pair: a slide and an A4 of the same person, same
    # identity, same headline, two folders. Counting files instead of candidates made
    # four of these into "collisions" on the live corpus and buried the one real finding.
    pair = [
        ident("PS", "Piotr S.", "Senior AI Executive", path="slide/ps.blind.json"),
        ident("PS", "Piotr S.", "Senior AI Executive", path="a4/ps.blind.json"),
    ]
    assert collisions(pair) == []
    assert list(restated(pair)) == ["PS"]


def test_a_unique_candidate_is_neither_a_collision_nor_restated():
    solo = [ident("NH", "Noel H.", "Chief Data Officer")]
    assert collisions(solo) == [] and restated(solo) == {}


def test_different_first_names_behind_one_code_is_a_certain_collision():
    # Anna K. and Adam K. both reduce to AK. There is no reading in which that is
    # one person, so it needs no human to confirm it.
    found = collisions([ident("AK", "Anna K."), ident("AK", "Adam K.")])
    assert found[0].certain
    assert "Adam K. and Anna K." in found[0].describe()


def test_the_same_display_name_twice_is_flagged_but_not_called_certain():
    # Two Lars B.s, or one Lars B. printed twice under two headlines. The blind
    # documents genuinely cannot tell you which, so the report must not claim to know.
    found = collisions(
        [ident("LB", "Lars B.", "Solution Architect"), ident("LB", "Lars B.", "AI Executive")]
    )
    assert found and not found[0].certain
    assert "cannot tell you which" in found[0].describe()


def test_certain_collisions_are_reported_first():
    found = collisions(
        [
            ident("LB", "Lars B.", "Solution Architect"),
            ident("LB", "Lars B.", "AI Executive"),
            ident("AK", "Anna K."),
            ident("AK", "Adam K."),
        ]
    )
    assert [c.ref_code for c in found] == ["AK", "LB"]


def test_a_collision_names_every_document_in_it():
    found = collisions(
        [
            ident("LB", "Lars B.", "Solution Architect", path="a.json"),
            ident("LB", "Lars B.", "AI Executive", path="b.json"),
            ident("LB", "Lars B.", "AI Executive", path="c.json"),
        ]
    )
    # Two candidates behind the code, but three documents to go and look at.
    assert len(found[0].identities) == 3


# --- reading a corpus off disk -------------------------------------------------


def test_identities_are_read_from_every_blind_json_below_a_folder(tmp_path):
    (tmp_path / "slide").mkdir()
    write(tmp_path, "one", ref="LB", name="Lars B.")
    write(tmp_path / "slide", "two", ref="AK", name="Anna K.")
    assert {i.ref_code for i in read_identities(tmp_path)} == {"LB", "AK"}


def test_several_folders_are_audited_as_one_population(tmp_path):
    # The known collisions span a bid folder and a recruitment folder, so auditing each
    # on its own is exactly the check that would miss them.
    bid, recruitment = tmp_path / "bid", tmp_path / "recruitment"
    bid.mkdir(), recruitment.mkdir()
    write(bid, "one", ref="AK", name="Anna K.")
    write(recruitment, "two", ref="AK", name="Adam K.")
    assert collisions(read_identities(bid)) == []
    assert collisions(read_identities(bid, recruitment))[0].certain


def test_a_file_that_no_longer_validates_is_still_audited(tmp_path):
    # Read with json.loads, not the pydantic model: the corpus is every document ever
    # printed, and an older file that fails today's schema is the one most worth
    # checking. Here `sections` holds a shape the current BlindCV would reject.
    path = tmp_path / "old.blind.json"
    path.write_text(json.dumps({"ref_code": "LB", "display_name": "Lars B.", "sections": 7}))
    assert [i.ref_code for i in read_identities(tmp_path)] == ["LB"]


def test_unreadable_and_codeless_files_are_skipped_rather_than_fatal(tmp_path):
    (tmp_path / "broken.blind.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "codeless.blind.json").write_text(json.dumps({"display_name": "X"}))
    write(tmp_path, "good", ref="LB", name="Lars B.")
    assert [i.ref_code for i in read_identities(tmp_path)] == ["LB"]


# --- the finding reaches a reviewer --------------------------------------------


def test_the_qa_report_names_a_collision_on_this_candidate():
    from cv_blinder.brand import DEFAULT_BRAND
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.schema import BlindCV
    from cv_blinder.scrub import ScrubResult

    cv = BlindCV(display_name="Lars B.", headline="Solution Architect", ref_code="LB")
    found = collisions(
        [ident("LB", "Lars B.", "Solution Architect"), ident("LB", "Lars B.", "AI Executive")]
    )
    report = qa_report(
        cv, ScrubResult(text=""), GateResult(), brand=DEFAULT_BRAND, collisions=tuple(found)
    )
    assert "This ref code is not unique" in report
    assert "does not rename anyone" in report


def test_the_qa_report_is_silent_when_the_ref_code_is_unique():
    from cv_blinder.brand import DEFAULT_BRAND
    from cv_blinder.gate import GateResult, qa_report
    from cv_blinder.schema import BlindCV
    from cv_blinder.scrub import ScrubResult

    cv = BlindCV(display_name="Noel H.", headline="Chief Data Officer", ref_code="NH")
    report = qa_report(cv, ScrubResult(text=""), GateResult(), brand=DEFAULT_BRAND)
    assert "not unique" not in report


def test_a_run_reports_the_collision_it_walks_into(tmp_path, monkeypatch):
    # The end-to-end shape of the 2026-08-14 defect: a second candidate printed into a
    # folder that already holds someone reducing to the same code.
    from cv_blinder.brand import DEFAULT_BRAND
    from cv_blinder.pipeline import _emit
    from cv_blinder.schema import BlindCV
    from cv_blinder.scrub import ScrubResult

    write(tmp_path, "Lars B. - AI Executive", ref="LB", name="Lars B.", headline="AI Executive")
    cv = BlindCV(display_name="Lars B.", headline="Solution Architect", ref_code="LB")
    out = _emit(cv, ScrubResult(text=""), tmp_path, brand=DEFAULT_BRAND, html_only=True, force=False)

    assert [c.ref_code for c in out.collisions] == ["LB"]
    assert "This ref code is not unique" in out.qa.read_text(encoding="utf-8")


def test_a_reprint_over_itself_is_not_a_collision(tmp_path):
    # Re-printing the same candidate to the same stem overwrites one file. A run must
    # not report a candidate as colliding with themselves.
    from cv_blinder.brand import DEFAULT_BRAND
    from cv_blinder.pipeline import _emit
    from cv_blinder.schema import BlindCV
    from cv_blinder.scrub import ScrubResult

    cv = BlindCV(display_name="Noel H.", headline="Chief Data Officer", ref_code="NH")
    for _ in range(2):
        out = _emit(
            cv, ScrubResult(text=""), tmp_path, brand=DEFAULT_BRAND, html_only=True, force=False
        )
    assert out.collisions == ()


@pytest.mark.parametrize("certain", [True, False])
def test_no_description_ever_proposes_a_new_ref_code(certain):
    # The scheme is the desk's call. A report that suggests "LB2" invites someone to apply
    # it, and the desk reads these codes.
    pair = (
        [ident("AK", "Anna K."), ident("AK", "Adam K.")]
        if certain
        else [ident("LB", "Lars B.", "Solution Architect"), ident("LB", "Lars B.", "AI Exec")]
    )
    text = collisions(pair)[0].describe()
    assert "LB2" not in text and "AK2" not in text


# --- superseded copies are archive, not circulation ----------------------------


def test_superseded_copies_are_skipped_by_default(tmp_path):
    # The convention since 2026-08-25: a replaced blind CV moves to _superseded/
    # rather than being deleted. Six of the first seven findings against the live
    # corpus were archived copies, which is how a real check becomes a red one nobody
    # reads.
    (tmp_path / "slide").mkdir()
    (tmp_path / "_superseded" / "old").mkdir(parents=True)
    write(tmp_path / "slide", "live", ref="NH", name="Noel H.", headline="Chief Data Officer")
    write(tmp_path / "_superseded" / "old", "stale", ref="NH", name="Noel H.", headline="Older")

    assert [i.path.parent.name for i in read_identities(tmp_path)] == ["slide"]
    assert collisions(read_identities(tmp_path)) == []
    assert collisions(read_identities(tmp_path, include_superseded=True))[0].ref_code == "NH"


def test_walking_a_superseded_folder_directly_still_audits_it(tmp_path):
    # The skip is relative to the root being walked, so pointing the audit at the
    # archive on purpose is not silently a no-op.
    archive = tmp_path / "_superseded"
    archive.mkdir()
    write(archive, "stale", ref="NH", name="Noel H.")
    assert len(read_identities(archive)) == 1


# --- a code is issued once and stays issued ------------------------------------


def test_the_first_candidate_gets_the_plain_initials(tmp_path):
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    assert issue(registry, "Lars Becker", "LB") == "LB"


def test_the_second_candidate_behind_a_code_gets_a_suffix(tmp_path):
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    assert issue(registry, "Lars Becker", "LB") == "LB"
    assert issue(registry, "Lars Brandt", "LB") == "LB2"
    assert issue(registry, "Lars Bauer", "LB") == "LB3"


def test_a_known_candidate_reads_back_the_same_code(tmp_path):
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    issue(registry, "Lars Becker", "LB")
    issue(registry, "Lars Brandt", "LB")
    # Re-running either candidate must not allocate again, in either order.
    assert issue(registry, "Lars Brandt", "LB") == "LB2"
    assert issue(registry, "Lars Becker", "LB") == "LB"
    assert len(load_registry(registry)) == 2


def test_a_later_arrival_never_renumbers_an_issued_code(tmp_path):
    # The reason this is a registry and not a sort. Deriving the suffix from whoever is
    # in the folder would give Bauer "LB" on alphabetical order and shift both Larss
    # already sent — codes moving under documents someone holds.
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    issue(registry, "Lars Becker", "LB")
    issue(registry, "Lars Brandt", "LB")
    assert issue(registry, "Lars Bauer", "LB") == "LB3"
    assert issue(registry, "Lars Becker", "LB") == "LB"


def test_a_name_matches_regardless_of_case_and_spacing(tmp_path):
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    issue(registry, "Lars Becker", "LB")
    assert issue(registry, "  lars   BECKER ", "LB") == "LB"


def test_distinct_base_codes_do_not_interfere(tmp_path):
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    issue(registry, "Lars Becker", "LB")
    assert issue(registry, "Marcin Wexler", "AK") == "AK"
    assert issue(registry, "Marek Wynn", "AK") == "AK2"
    assert issue(registry, "Lars Brandt", "LB") == "LB2"


def test_the_registry_is_append_only_and_readable(tmp_path):
    import json as _json

    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    issue(registry, "Lars Becker", "LB")
    issue(registry, "Paweł Gąsior", "PG")
    data = _json.loads(registry.read_text(encoding="utf-8"))
    assert [r["code"] for r in data["issued"]] == ["LB", "PG"]
    # Written unescaped, because a human reads this file to answer "who is LB2?".
    assert "Paweł Gąsior" in registry.read_text(encoding="utf-8")


def test_an_absent_registry_reads_as_empty(tmp_path):
    assert load_registry(tmp_path / "nothing.json") == []


def test_a_run_without_a_registry_keeps_the_plain_initials(tmp_path, monkeypatch):
    # Opt-in: every existing invocation behaves exactly as before, and the detector
    # still fires. Nothing silently starts writing candidate names to disk.
    from cv_blinder import pipeline as pipeline_mod

    seen = _run_with_registry(monkeypatch, pipeline_mod, tmp_path, ref_codes=None)
    assert seen.ref_code == "LB"


def test_a_run_with_a_registry_takes_the_issued_code(tmp_path, monkeypatch):
    from cv_blinder import pipeline as pipeline_mod
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    issue(registry, "Someone Else", "LB")  # the code is already spoken for
    seen = _run_with_registry(monkeypatch, pipeline_mod, tmp_path, ref_codes=registry)
    assert seen.ref_code == "LB2"


def _run_with_registry(monkeypatch, pipeline_mod, tmp_path, *, ref_codes):
    """Drive `run()` past ingest/extract so only the registry step is under test."""
    from cv_blinder.schema import CV, Candidate
    from cv_blinder.scrub import ScrubResult

    source = tmp_path / "Lars Becker CV.txt"
    source.write_text("Lars Becker\nSolution Architect\n", encoding="utf-8")

    monkeypatch.setattr(
        pipeline_mod,
        "_identify",
        lambda *a, **k: ScrubResult(text="...", first_name="Lars", last_name="Becker"),
    )
    monkeypatch.setattr(
        pipeline_mod,
        "extract",
        lambda *a, **k: CV(candidate=Candidate(first_name="Lars", last_name="Becker")),
    )
    return pipeline_mod.run(
        source,
        tmp_path / "out",
        headline="Solution Architect",
        html_only=True,
        ref_codes=ref_codes,
    ).cv


def test_a_candidate_matches_across_transliterations_of_their_own_name(tmp_path):
    # A filename is transliterated and the document is not, so the same person arrives
    # as "pawel_gasior_cv" and as "GĄSIOR". Keying on the literal string would issue a
    # second code on whichever run read the other spelling — the exact failure the
    # registry exists to prevent.
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    assert issue(registry, "Paweł Gąsior", "PG") == "PG"
    assert issue(registry, "Pawel Gasior", "PG") == "PG"
    assert issue(registry, "Marcin Bałdyga", "MB") == "MB"
    assert issue(registry, "Marcin Baldyga", "MB") == "MB"
    assert len(load_registry(registry)) == 2


def test_the_stored_name_keeps_its_real_spelling(tmp_path):
    # Folding is for matching only; a human reads this file to answer "who is LB2?".
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    issue(registry, "Paweł Gąsior", "PG")
    assert load_registry(registry)[0]["name"] == "Paweł Gąsior"


def test_folding_does_not_merge_two_different_people(tmp_path):
    from cv_blinder.identity import issue

    registry = tmp_path / "REF-CODES.json"
    assert issue(registry, "Lars Becker", "LB") == "LB"
    assert issue(registry, "Lars Brandt", "LB") == "LB2"
