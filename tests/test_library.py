"""The UI's build list: adding from a PoB code, favourites first, removal to the trash, hiding PoB-saved builds."""
from pathlib import Path

import pytest

from poe2lab import library

ROOT = Path(__file__).resolve().parents[1]
CODE = (ROOT / "tests" / "fixtures" / "titan.txt").read_text(encoding="utf-8").strip()


@pytest.fixture
def lib(tmp_path, monkeypatch):
    builds, pob = tmp_path / "builds", tmp_path / "pob"
    builds.mkdir()
    pob.mkdir()
    (pob / "Saved in PoB.xml").write_text("<PathOfBuilding2/>", encoding="utf-8")
    monkeypatch.setattr(library, "PROJECT_BUILDS", builds)
    monkeypatch.setattr(library, "TRASH", builds / ".trash")
    monkeypatch.setattr(library, "list_pob_builds", lambda: sorted(pob.glob("*.xml")))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    return builds


def test_add_names_from_the_code_and_refuses_duplicates(lib):
    name = library.add("", CODE)
    assert name == "Titan 95" and (lib / "Titan 95.txt").read_text(encoding="utf-8").strip() == CODE
    assert library.add("", CODE) == "Titan 95 (2)"
    with pytest.raises(library.LibraryError):
        library.add("titan 95", CODE)  # names are case-insensitive, like Windows file names
    with pytest.raises(library.LibraryError):
        library.add("../escape", CODE)
    with pytest.raises(library.LibraryError):
        library.add("x", "not a pob code")


def test_favourites_come_first(lib):
    library.add("a", CODE)
    library.add("b", CODE)
    library.set_favorite("b", True)
    assert [e["name"] for e in library.entries()] == ["b", "Saved in PoB", "a"]
    assert library.entries()[0]["favorite"]


def test_remove_moves_code_builds_to_trash_and_hides_pob_builds(lib):
    library.add("gone", CODE)
    (lib / "gone.profile.json").write_text("{}", encoding="utf-8")
    assert library.remove("gone") == "trashed"
    assert not (lib / "gone.txt").exists()
    assert sorted(p.name.split(" ", 1)[1] for p in (lib / ".trash").iterdir()) == ["gone.profile.json", "gone.txt"]

    assert library.remove("Saved in PoB") == "hidden"
    assert [e["name"] for e in library.entries()] == [] and library.hidden_count() == 1
    library.unhide_all()
    assert [e["name"] for e in library.entries()] == ["Saved in PoB"]


def test_a_builds_min_stage_lives_beside_it(lib):
    name = library.add("", CODE)
    info = library.set_min(name, CODE)
    assert info["class"] and library.min_path(name).exists()
    # not a build of the list of its own, and the build says it has one
    listed = [b for b in library.entries() if b["kind"] == "code"]
    assert [b["name"] for b in listed] == [name] and listed[0]["hasMin"]
    library.set_min(name, CODE)  # replaced: the previous one to the bin
    assert any(p.name.endswith(".min.txt") for p in (library.PROJECT_BUILDS / ".trash").iterdir())
    library.clear_min(name)
    assert not library.min_path(name).exists()
    with pytest.raises(library.LibraryError):
        library.clear_min(name)


def test_pob_link_uses_local_save_only_and_keeps_last_good_copy(lib, tmp_path):
    from poe2lab.engine.pobcode import decode_pob_code
    source = tmp_path / "pob" / "Saved in PoB.xml"
    xml = decode_pob_code(CODE)
    source.write_text(xml, encoding="utf-8")
    choice, = library.pob_choices()
    with pytest.raises(library.LibraryError):
        library.link_pob("guide", str(source))
    library.link_pob("guide", choice["id"])
    assert not library.linked_pob("guide")["changed"]
    old = library.main_path("guide").read_bytes()
    source.write_text("<PathOfBuilding2>", encoding="utf-8")
    assert library.linked_pob("guide")["changed"]
    with pytest.raises(library.LibraryError):
        library.link_pob("guide", choice["id"])
    assert library.main_path("guide").read_bytes() == old
    source.unlink()
    assert library.linked_pob("guide")["missing"]
    source.write_text(xml.replace('level="95"', 'level="94"', 1), encoding="utf-8")
    library.link_pob("guide", choice["id"])
    assert library.describe_file(library.main_path("guide"))["level"] == 94
    library.set_main("guide", CODE)
    assert library.linked_pob("guide") is None
    assert library.describe_file(source)["level"] == 94
