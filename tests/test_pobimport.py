import json
import time
from types import SimpleNamespace

import pytest

from poe2lab import pobimport


def test_import_waits_for_explicit_choice_and_reads_only_the_export(tmp_path, monkeypatch):
    w = pobimport.ImportWindow()
    w.job, w.root, w.stage = "demo", tmp_path, "login"
    w.deadline = time.monotonic() + 60
    w.proc = SimpleNamespace(pid=12, poll=lambda: None)
    focused = []
    monkeypatch.setattr(pobimport, "focus", focused.append)
    (tmp_path / "characters.json").write_text(json.dumps([{"name":"Example"}]))
    w._read()
    assert w.request("demo")["characters"] == [{"name":"Example"}]
    with pytest.raises(ValueError):
        w.request("other", 0)
    with pytest.raises(ValueError):
        w.request("demo", 1)
    assert w.request("demo", 0)["stage"] == "importing"
    assert (tmp_path / "choice.txt").read_text() == "1" and focused == [12]
    (tmp_path / "result.xml").write_text('<PathOfBuilding2><Build level="75"/></PathOfBuilding2>')
    w._read()
    assert pobimport.library.describe_code(w.request("demo")["code"])["level"] == 75
    assert w.characters == []


def test_stalled_import_times_out(tmp_path):
    w = pobimport.ImportWindow()
    w.root, w.stage, w.deadline = tmp_path, "importing", time.monotonic() - 1
    w._read()
    assert w.stage == "failed"
