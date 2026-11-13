from ophis.harness.memory import Memory


def test_add_then_recall_returns_texts_most_recent_first():
    m = Memory()
    m.add("heal:foo", "fixed a NameError in foo")
    m.add("heal:bar", "fixed a TypeError in bar")
    assert m.recall() == ["fixed a TypeError in bar", "fixed a NameError in foo"]


def test_recall_filters_by_substring():
    m = Memory()
    m.add("heal:foo", "NameError in foo")
    m.add("heal:bar", "TypeError in bar")
    assert m.recall("foo") == ["NameError in foo"]


def test_recall_respects_limit():
    m = Memory()
    for i in range(5):
        m.add(f"k{i}", f"note {i}")
    assert len(m.recall(limit=2)) == 2


def test_memory_is_bounded_to_max_notes():
    m = Memory(max_notes=3)
    for i in range(5):
        m.add(f"k{i}", f"note {i}")
    assert m.recall(limit=100) == ["note 4", "note 3", "note 2"]
