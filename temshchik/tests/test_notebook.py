import pytest

from notebook import Notebook


@pytest.fixture
def nb(tmp_path):
    return Notebook(str(tmp_path / "t.db"))


def test_add_and_numbering_per_user(nb):
    assert nb.add(1, "идея А").n == 1
    assert nb.add(1, "идея Б").n == 2
    assert nb.add(2, "чужая идея").n == 1


def test_empty_idea_rejected(nb):
    with pytest.raises(ValueError):
        nb.add(1, "   ")


def test_pin_unpin_and_sections(nb):
    nb.add(1, "первая")
    nb.add(1, "вторая")
    nb.add(1, "третья")
    assert nb.set_pinned(1, 2, True)
    assert [i.n for i in nb.pinned(1)] == [2]
    assert [i.n for i in nb.log(1)] == [3, 1]  # новые сверху
    assert nb.set_pinned(1, 2, False)
    assert nb.pinned(1) == []
    assert not nb.set_pinned(1, 99, True)


def test_users_are_isolated(nb):
    nb.add(1, "моя")
    assert nb.get(2, 1) is None
    assert not nb.delete(2, 1)
    assert nb.delete(1, 1)
    assert nb.get(1, 1) is None


def test_numbers_not_reused_after_delete_of_older(nb):
    nb.add(1, "a")
    nb.add(1, "b")
    nb.delete(1, 1)
    assert nb.add(1, "c").n == 3


def test_render_pinned_on_top(nb):
    nb.add(1, "в журнале")
    nb.add(1, "закреплённая", pinned=True, source="auto")
    text = nb.render(1)
    assert text.index("ТЕКУЩИЕ ИДЕИ") < text.index("закреплённая") < text.index("ЖУРНАЛ НОВЫХ ИДЕЙ") < text.index("в журнале")


def test_render_empty(nb):
    text = nb.render(5)
    assert "/pin" in text and "/add" in text


def test_persistence(tmp_path):
    path = str(tmp_path / "p.db")
    Notebook(path).add(1, "останется", pinned=True)
    assert Notebook(path).pinned(1)[0].text == "останется"


def test_state_country_and_pinned_message(nb):
    assert nb.get_state(1)["country"] == "both"
    nb.set_country(1, "ua")
    nb.set_pinned_message(1, 100, 55)
    st = nb.get_state(1)
    assert st == {"chat_id": 100, "pinned_message_id": 55, "country": "ua"}
    nb.set_country(1, "us")
    assert nb.get_state(1)["pinned_message_id"] == 55
    with pytest.raises(ValueError):
        nb.set_country(1, "xx")
