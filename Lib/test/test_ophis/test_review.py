import json

from ophis.heal import review
from ophis.heal.review import backup_chain, diff_timeline, find_healed_files, keep, revert
from ophis.heal.source_edit import rotate_backups


def _versioned_file(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("v1\n"); rotate_backups(f)   # .brk = v1
    f.write_text("v2\n"); rotate_backups(f)   # .brk = v2, .brk.1 = v1
    f.write_text("v3\n")                        # current
    return f


def test_backup_chain_lists_newest_prior_first(tmp_path):
    f = _versioned_file(tmp_path)
    names = [b.name for b in backup_chain(f)]
    assert names == ["m.py.brk", "m.py.brk.1"]


def test_find_healed_files_finds_files_with_a_backup(tmp_path):
    f = _versioned_file(tmp_path)
    assert find_healed_files(tmp_path) == [f]


def test_diff_timeline_has_one_diff_per_heal(tmp_path):
    f = _versioned_file(tmp_path)
    diffs = diff_timeline(f)
    assert len(diffs) == 2                       # current<-.brk, .brk<-.brk.1
    assert "+v3" in diffs[0] and "-v2" in diffs[0]
    assert "+v2" in diffs[1] and "-v1" in diffs[1]


def test_keep_removes_the_backup_chain(tmp_path):
    f = _versioned_file(tmp_path)
    keep(f)
    assert backup_chain(f) == []
    assert f.read_text() == "v3\n"               # file itself is untouched


def test_revert_undoes_latest_and_shifts_chain_up(tmp_path):
    f = _versioned_file(tmp_path)
    revert(f)                                     # undo v3 -> v2
    assert f.read_text() == "v2\n"
    assert [b.name for b in backup_chain(f)] == ["m.py.brk"]  # .brk.1 shifted to .brk
    revert(f)                                     # undo v2 -> v1
    assert f.read_text() == "v1\n"
    assert backup_chain(f) == []


def test_proposals_command_prints_each_proposed_diff(tmp_path, capsys):
    log = tmp_path / ".ophis" / "heals.jsonl"
    log.parent.mkdir()
    log.write_text(json.dumps({"status": "proposed", "qualname": "f", "module": "m",
                               "exc_type": "KeyError", "exc_message": "'x'", "diff": "+new\n-old\n"}) + "\n"
                   + json.dumps({"status": "applied", "qualname": "g", "module": "m", "diff": "+applied\n"}) + "\n")
    review.main(["proposals", "--root", str(tmp_path)])
    out = capsys.readouterr().out
    assert "f" in out and "+new" in out
    assert "+applied" not in out
