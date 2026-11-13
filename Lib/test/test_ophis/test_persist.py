import json
from dataclasses import dataclass

from ophis.heal.persist import persist_heals, persist_source_fix, persisting

_ORIGINAL_FN = "def price(x):\n    return x * rate\n"
_FIX = "def price(x):\n    rate = 0.1\n    return x * rate\n"


@dataclass
class _Frame:
    qualname: str
    module: str
    filename: str
    lineno: int
    source: str


@dataclass
class _Event:
    frame: _Frame
    exc_type: str = "NameError"
    exc_message: str = "name 'rate' is not defined"


@dataclass
class _Record:
    module: str
    qualname: str
    new_source: str
    applied: bool = True
    patch_id: int = 1
    old_code: object = None


class _Store:
    def __init__(self, records):
        self._records = records

    def history(self, qualname=None):
        return list(self._records)


@dataclass
class _Report:
    healed: bool
    events: list
    store: object


def _report(filename, new_source=_FIX, healed=True):
    frame = _Frame("price", "buggy", str(filename), 1, _ORIGINAL_FN)
    return _Report(healed=healed, events=[_Event(frame)],
                   store=_Store([_Record("buggy", "price", new_source)]))


def test_off_by_default_is_ephemeral(tmp_path):
    f = tmp_path / "buggy.py"
    f.write_text(_ORIGINAL_FN)
    result = persist_heals(_report(f), root=tmp_path, enabled=False)
    assert f.read_text() == _ORIGINAL_FN  # source untouched
    assert result.persisted == []


def test_full_healing_writes_fix_backup_and_log(tmp_path):
    f = tmp_path / "buggy.py"
    f.write_text(_ORIGINAL_FN)
    result = persist_heals(_report(f), root=tmp_path, enabled=True)
    assert result.persisted == ["price"]
    text = f.read_text()
    assert "rate = 0.1" in text and "ophis-heal" in text
    assert (tmp_path / "buggy.py.brk").read_text() == _ORIGINAL_FN
    log = (tmp_path / ".ophis" / "heals.jsonl").read_text()
    assert '"status": "applied"' in log and "price" in log


def test_persisting_context_manager_enables_full_healing(tmp_path):
    f = tmp_path / "buggy.py"
    f.write_text(_ORIGINAL_FN)
    # no enabled= argument, so it reads the flag; the context manager turns it on
    with persisting():
        result = persist_heals(_report(f), root=tmp_path)
    assert result.persisted == ["price"]
    assert "rate = 0.1" in f.read_text()


def test_not_healed_persists_nothing(tmp_path):
    f = tmp_path / "buggy.py"
    f.write_text(_ORIGINAL_FN)
    result = persist_heals(_report(f, healed=False), root=tmp_path, enabled=True)
    assert f.read_text() == _ORIGINAL_FN and result.persisted == []


def test_file_outside_root_is_skipped(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    f = tmp_path / "buggy.py"  # outside root/app
    f.write_text(_ORIGINAL_FN)
    result = persist_heals(_report(f), root=root, enabled=True)
    assert result.skipped == ["price"]
    assert f.read_text() == _ORIGINAL_FN


def test_large_rewrite_is_held_not_written(tmp_path):
    f = tmp_path / "buggy.py"
    f.write_text(_ORIGINAL_FN)
    big_fix = "def price(x):\n" + "".join(f"    a{i} = {i}\n" for i in range(60)) + "    return x\n"
    result = persist_heals(_report(f, new_source=big_fix), root=tmp_path, enabled=True, max_diff_lines=40)
    assert result.held == ["price"]
    assert f.read_text() == _ORIGINAL_FN  # held, not written


def test_persist_source_fix_writes_backup_and_log(tmp_path):
    f = tmp_path / "buggy.py"
    f.write_text(_ORIGINAL_FN)
    fix = "def price(x):\n    rate = 0.1\n    return x * rate\n"
    status = persist_source_fix(str(f), "price", fix, orig_source=_ORIGINAL_FN,
                                root=tmp_path, enabled=True)
    assert status == "applied"
    text = f.read_text()
    assert "rate = 0.1" in text and "ophis-heal" in text
    assert (tmp_path / "buggy.py.brk").read_text() == _ORIGINAL_FN
    assert '"status": "applied"' in (tmp_path / ".ophis" / "heals.jsonl").read_text()


def test_persist_source_fix_off_by_default(tmp_path):
    f = tmp_path / "buggy.py"
    f.write_text(_ORIGINAL_FN)
    assert persist_source_fix(str(f), "price", "def price(x):\n    return 1\n",
                              orig_source=_ORIGINAL_FN, root=tmp_path, enabled=False) == "off"
    assert f.read_text() == _ORIGINAL_FN


def test_persist_source_fix_holds_large_rewrite(tmp_path):
    f = tmp_path / "buggy.py"
    f.write_text(_ORIGINAL_FN)
    big = "def price(x):\n" + "".join(f"    a{i} = {i}\n" for i in range(60)) + "    return x\n"
    assert persist_source_fix(str(f), "price", big, orig_source=_ORIGINAL_FN,
                              root=tmp_path, enabled=True, max_diff_lines=40) == "held"
    assert f.read_text() == _ORIGINAL_FN


def test_persist_source_fix_propose_logs_a_diff_and_leaves_the_file_alone(tmp_path):
    src = tmp_path / "m.py"
    src.write_text("def f(x):\n    return x\n")
    status = persist_source_fix(src, "f", "def f(x):\n    return x + 1\n", orig_source=src.read_text(),
                                root=tmp_path, enabled=True, mode="propose")
    assert status == "proposed"
    assert src.read_text() == "def f(x):\n    return x\n"
    assert not (tmp_path / "m.py.brk").exists()
    entry = json.loads((tmp_path / ".ophis" / "heals.jsonl").read_text().splitlines()[-1])
    assert entry["status"] == "proposed" and "+    return x + 1" in entry["diff"]
