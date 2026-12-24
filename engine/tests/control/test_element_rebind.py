"""Seen live on amazon.com: the client sends a new element table about four
times a second and keeps only its last few, so `press #13` written against a
table from two seconds earlier failed as stale_target eight times in a row.
The brain now sends an element line against the newest table when the same
element is listed there."""

import skydive.policy  # noqa: F401  (loads before perception: a known import cycle)
from skydive.perception.elements import REBIND_PX, ElementStore, parse_table

W, H = 1280, 800
SEARCH = dict(n=13, role="AXTextField", title="Search Amazon", x=400, y=20, w=300, h=30)


def table(tid, *els, seq=1, size=(W, H), **kw):
    return parse_table(dict(table=tid, frame_seq=seq, frame=list(size), elements=[dict(e) for e in els], **kw))


def store_with(*tables):
    s = ElementStore()
    for t in tables:
        s.put(t)
    return s


def test_the_same_element_in_the_newest_table_is_sent_there():
    moved = dict(SEARCH, n=17, x=SEARCH["x"] + REBIND_PX)
    s = store_with(
        table("e1", SEARCH), table("e9", dict(n=2, role="AXLink", title="Cart", x=1100, y=20, w=60, h=30), moved, seq=9)
    )
    assert s.current_ref("e1", 13, SEARCH) == ("e9", 17)


def test_an_element_that_moved_or_changed_stays_on_its_own_table():
    for changed in (
        dict(SEARCH, x=SEARCH["x"] + REBIND_PX + 1),  # moved too far
        dict(SEARCH, title="Search Prime"),  # another name
        dict(SEARCH, role="AXButton"),  # another role
    ):
        s = store_with(table("e1", SEARCH), table("e9", dict(changed, n=17), seq=9))
        assert s.current_ref("e1", 13, SEARCH) == ("e1", 13), changed


def test_two_matches_are_ambiguous():
    twin = dict(SEARCH, n=18, y=SEARCH["y"] + 1)
    s = store_with(table("e1", SEARCH), table("e9", dict(SEARCH, n=17), twin, seq=9))
    assert s.current_ref("e1", 13, SEARCH) == ("e1", 13)


def test_another_apps_table_is_never_used():
    s = store_with(
        table("e1", SEARCH, app="Google Chrome", pid=10),
        table("e9", dict(SEARCH, n=17), seq=9, app="Safari", pid=11),
    )
    assert s.current_ref("e1", 13, SEARCH) == ("e1", 13)


def test_the_newest_table_needs_no_change():
    s = store_with(table("e1", SEARCH))
    assert s.current_ref("e1", 13, SEARCH) == ("e1", 13)
