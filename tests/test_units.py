"""Unit tests for the pure, host-agnostic logic (run anywhere)."""

from pathlib import Path

import pytest

from voicepipeline.archive import archive_relpath
from voicepipeline.chunker import needs_segmentation
from voicepipeline.config import Config
from voicepipeline.manifest import Manifest
from voicepipeline.note import NoteData, choose_path, render_note
from voicepipeline.structure import StructureError, parse_structured, strip_fences
from voicepipeline.util import slugify


# -- slugify -----------------------------------------------------------------

@pytest.mark.parametrize(
    "text,expected",
    [
        ("Compute Governance & AI Policy", "compute-governance-ai-policy"),
        ("  Leading/trailing --- ", "leading-trailing"),
        ("Café résumé naïve", "cafe-resume-naive"),
        ("", "untitled"),
        ("!!!", "untitled"),
    ],
)
def test_slugify(text, expected):
    assert slugify(text) == expected


def test_slugify_truncates_and_trims():
    s = slugify("a" * 100, max_length=10)
    assert len(s) <= 10
    assert not s.endswith("-")


# -- chunk decision math -----------------------------------------------------

def _cfg(**over):
    base = dict(
        single_chunk_max_seconds=480,
        single_chunk_max_bytes=20 * 1024 * 1024,
    )
    base.update(over)

    class C:
        single_chunk_max_seconds = base["single_chunk_max_seconds"]
        single_chunk_max_bytes = base["single_chunk_max_bytes"]

    return C()


def test_needs_segmentation():
    c = _cfg()
    assert needs_segmentation(120.0, 5 * 1024 * 1024, c) is False   # short + small
    assert needs_segmentation(600.0, 5 * 1024 * 1024, c) is True    # long
    assert needs_segmentation(120.0, 30 * 1024 * 1024, c) is True   # big
    assert needs_segmentation(480.0, 20 * 1024 * 1024, c) is False  # exactly at limits


# -- structure parsing -------------------------------------------------------

def test_strip_fences():
    assert strip_fences('```json\n{"a":1}\n```') == '{"a":1}'
    assert strip_fences('{"a":1}') == '{"a":1}'
    assert strip_fences('```\n{"a":1}\n```') == '{"a":1}'


def test_parse_structured_normalizes():
    raw = """```json
    {"title": "A very very very very very very very very very very long title over sixty chars",
     "slug": "", "summary": "Hi.", "tags": ["AI Policy", "Compute", "AI Policy"],
     "type": "bogus", "fragments": ["a"], "actions": []}
    ```"""
    s = parse_structured(raw)
    assert len(s.title) <= 60
    assert s.slug  # derived from title when blank
    assert s.type == "other"  # invalid type coerced
    assert all(" " not in t for t in s.tags)  # kebab-cased
    assert s.fragments == ["a"]


def test_parse_structured_missing_title():
    with pytest.raises(StructureError):
        parse_structured('{"summary": "x"}')


def test_parse_structured_bad_json():
    with pytest.raises(StructureError):
        parse_structured("not json at all")


# -- note rendering ----------------------------------------------------------

def _note(**over) -> NoteData:
    base = dict(
        title="Test Memo",
        created="2026-07-14T09:32:00-04:00",
        processed="2026-07-14T09:41:12-04:00",
        source_file='20260714 093200-1A2B3C.m4a',
        audio_archive="archive/2026/07/1a2b3c4d.m4a",
        duration_min=47.3,
        type="essay-draft",
        tags=["ai-policy", "compute-governance"],
        transcribe_model="gpt-4o-mini-transcribe",
        status="ok",
        summary="A summary.",
        fragments=["frag one", "frag two"],
        actions=["do the thing"],
        transcript="This is the verbatim transcript.",
    )
    base.update(over)
    return NoteData(**base)


def test_render_note_full():
    out = render_note(_note())
    assert out.startswith("---\n")
    assert "duration_min: 47.3" in out
    assert "tags: [ai-policy, compute-governance]" in out
    assert "status: ok" in out
    assert "## Summary" in out
    assert "## Fragments" in out
    assert "- [ ] do the thing" in out
    assert "## Transcript (verbatim)" in out
    assert "This is the verbatim transcript." in out


def test_render_note_omits_empty_sections():
    out = render_note(_note(summary="", fragments=[], actions=[]))
    assert "## Summary" not in out
    assert "## Fragments" not in out
    assert "## Actions" not in out
    assert "## Transcript (verbatim)" in out  # always present


def test_render_note_escapes_quotes_in_frontmatter():
    out = render_note(_note(source_file='weird "name".m4a'))
    assert 'source_file: "weird \\"name\\".m4a"' in out


def test_choose_path_collision(tmp_path):
    inbox = tmp_path
    p1 = choose_path(inbox, "2026-07-14", "memo")
    p1.write_text("x")
    p2 = choose_path(inbox, "2026-07-14", "memo")
    assert p2.name == "2026-07-14-memo-2.md"


# -- archive path ------------------------------------------------------------

def test_archive_relpath():
    # 2026-07-14 in America/New_York
    import datetime as dt
    from zoneinfo import ZoneInfo

    mtime = dt.datetime(2026, 7, 14, 9, 32, tzinfo=ZoneInfo("America/New_York")).timestamp()
    rel = archive_relpath("abcdef0123456789", mtime, "America/New_York")
    assert rel == Path("archive/2026/07/abcdef01.m4a")


# -- manifest ----------------------------------------------------------------

def test_manifest_terminal_and_retry(tmp_path):
    m = Manifest(tmp_path / "manifest.jsonl")
    triple = ("a.m4a", 100, "2026-07-14T09:32:00-04:00")

    assert not m.triple_is_terminal(triple)
    assert m.decide("sha1", max_attempts=5) == "process"

    # A failed attempt is non-terminal → retry, triple not terminal.
    m.append({"sha256": "sha1", "filename": "a.m4a", "size": 100,
              "mtime": "2026-07-14T09:32:00-04:00", "status": "failed"})
    assert not m.triple_is_terminal(triple)
    assert m.decide("sha1", max_attempts=5) == "process"
    assert m.failed_attempts("sha1") == 1

    # Reach the attempt ceiling → mark_permanent.
    for _ in range(4):
        m.append({"sha256": "sha1", "filename": "a.m4a", "size": 100,
                  "mtime": "2026-07-14T09:32:00-04:00", "status": "failed"})
    assert m.decide("sha1", max_attempts=5) == "mark_permanent"

    # A done record is terminal.
    m.append({"sha256": "sha2", "filename": "b.m4a", "size": 200,
              "mtime": "2026-07-14T10:00:00-04:00", "status": "done"})
    assert m.triple_is_terminal(("b.m4a", 200, "2026-07-14T10:00:00-04:00"))
    assert m.decide("sha2", max_attempts=5) == "skip"


def test_manifest_survives_torn_line(tmp_path):
    path = tmp_path / "manifest.jsonl"
    path.write_text(
        '{"sha256": "s1", "status": "done", "filename": "a", "size": 1, "mtime": "t"}\n'
        '{"sha256": "s2", "status": "fai'  # torn final line from a crash
    )
    m = Manifest(path)
    assert len(list(m.all_records())) == 1
