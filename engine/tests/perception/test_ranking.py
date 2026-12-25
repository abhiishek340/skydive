"""T7.1: element tables ranked and trimmed by the request (#127)."""

from __future__ import annotations

import asyncio

from test_elements import client, payload
from test_server import send, until

from skydive.perception.elements import parse_table
from skydive.perception.ranking import Request, rank, rank_texts, score


def row(n, role="AXButton", y=None, **names):
    return dict(n=n, role=role, x=10 + (n % 7) * 60, y=y if y is not None else 10 + n * 6, w=50, h=20, **names)


def big_table(n=120, extra=()):
    """A mail-client-like table: many similar rows, the useful one deep in it."""
    rows = [row(i, title=f"Message {i}") for i in range(1, n + 1)]
    for e in extra:
        rows = [r for r in rows if r["n"] != e["n"]] + [e]
    return parse_table(dict(table="t", frame_seq=1, frame=[1280, 1000], elements=rows)).elements


def test_under_the_budget_nothing_changes():
    els = {1: row(1, title="B"), 2: row(2, title="A")}
    r = rank(els, Request.of("press A"), budget=5)
    assert r.shown == [1, 2] and r.dropped == 0


def test_over_the_budget_the_matching_row_is_kept_with_its_number():
    els = big_table(extra=[row(97, title="Archive")])
    r = rank(els, rank_texts("archive this email"), budget=40)
    assert len(r.shown) == 40 and r.dropped == len(els) - 40
    assert r.shown[0] == 97  # best score first, number unchanged


def test_near_words_and_accents_match():
    assert score(row(1, title="Archived"), Request.of("archive it")) > 0
    assert score(row(1, title="Archivér"), Request.of("archiver")) > 0
    assert score(row(1, title="Arhive"), Request.of("archive")) > 0  # a typo in the app's label
    assert score(row(1, title="Inbox"), Request.of("archive")) == 0


def test_related_words_match_but_less_than_the_same_word():
    """P-13: a row the request names with another common word still scores,
    below a row that carries the request's own word."""
    remove = Request.of("remove this message")
    assert score(row(1, title="Delete"), remove) > 0
    assert score(row(1, title="Trash"), Request.of("put it in the bin")) > 0
    assert score(row(1, title="Deleted Items"), Request.of("erase it")) > 0  # an inflected label
    assert score(row(1, title="Reply"), Request.of("answer the sender")) > 0
    assert score(row(1, title="Delete"), remove) < score(row(2, title="Remove"), remove)
    assert score(row(1, title="Inbox"), remove) == 0
    assert score(row(1, title="Delete"), Request.of("archive it")) == 0


def test_a_named_kind_of_control_matches_the_clients_role_names():
    req = Request.of("type in the subject field")
    field = row(1, role="AXTextField", title="Subject")
    label = row(2, role="AXStaticText", title="Subject")
    assert score(field, req) > score(label, req)


def test_a_related_word_keeps_its_row_at_a_small_budget():
    els = big_table(extra=[row(97, title="Trash")])
    assert 97 not in rank(els, Request.of("nothing matches"), budget=10).shown
    assert 97 in rank(els, rank_texts("put it in the bin"), budget=10).shown


def test_stop_words_score_nothing():
    assert score(row(1, title="The"), Request.of("open the mail")) == 0


def test_focused_dialog_quoted_and_recent_rows_always_stay():
    focus = row(110, role="AXTextField", title="To")
    dialog = row(111, title="OK", dialog="Discard draft?")
    quoted = row(112, title="Weekly report")
    recent = row(113, title="Flag")
    els = big_table(extra=[focus, dialog, quoted, recent])
    r = rank(
        els,
        rank_texts('open "weekly report"'),
        budget=10,
        focus={"role": "AXTextField", "title": "To"},
        recent=[("AXButton", "Flag")],
    )
    assert {110, 111, 112, 113} <= set(r.shown) and len(r.shown) == 10


def test_the_newest_note_counts_too():
    els = big_table(extra=[row(90, title="Reply")])
    r = rank(els, rank_texts("deal with this mail", ["opened the mail", "now reply"]), budget=5)
    assert 90 in r.shown


def test_disabled_rows_score_less():
    req = Request.of("send")
    assert score(row(1, title="Send", enabled=False), req) < score(row(2, title="Send"), req)


def test_ties_keep_reading_order():
    els = {n: row(n, title=f"Item {n}", y=500 - n * 10) for n in range(1, 11)}
    r = rank(els, Request.of("nothing matches"), budget=3)
    assert r.shown == [10, 9, 8]  # top of the screen first


def test_zero_budget_shows_every_row():
    els = big_table()
    assert rank(els, Request.of("x"), budget=0).dropped == 0


def test_prompt_lines_follow_the_ranked_order_and_parser_keeps_every_row():
    t = parse_table(
        dict(
            table="t",
            frame_seq=1,
            frame=[1280, 1000],
            elements=[row(i, title=f"Message {i}") for i in range(1, 60)] + [row(60, title="Archive")],
        )
    )
    r = rank(t.elements, rank_texts("archive"), budget=5)
    lines = t.lines(order=r.shown)
    assert len(lines) == 5 and lines[0].startswith('#60 button "Archive"')
    assert t.get(3) is not None  # hidden from the prompt, still in the table


def test_planner_prompt_carries_the_budget_and_logs_what_it_dropped(monkeypatch):
    from skydive.models.providers.fake import FakeProvider

    planner = FakeProvider(script=['done "seen"\n'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    from test_elements import H, W

    els = [dict(n=i, role="AXButton", title=f"Row {i}", x=2, y=i, w=10, h=1) for i in range(1, 90)]
    els.append(dict(n=90, role="AXButton", title="Archive", x=40, y=50, w=20, h=10))

    async def run():
        async with client(decider="fake") as (ws, s):
            s.cfg.element_budget = 12
            await send(ws, "ax.elements", **payload(*els, size=(W, H)))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="archive this")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
            await until(ws, "task.updated", state="done")
            ctx = planner.calls[0]["messages"][1].content
            listed = [ln for ln in ctx.splitlines() if ln.startswith("#") and " @" in ln]
            assert len(listed) == 12 and listed[0].startswith('#90 button "Archive"')
            assert "more not listed" in ctx

    asyncio.run(run())


def test_a_negative_budget_is_refused(tmp_path):
    import pytest

    from skydive.system.config import load_config

    p = tmp_path / "c.toml"
    p.write_text("element_budget = -1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="element_budget"):
        load_config(p)


def test_the_fast_near_word_check_answers_like_the_plain_one():
    # _near skips building a SequenceMatcher when the lengths or the letters
    # in common already keep ratio() under 0.8: the answers must not change.
    import random
    from difflib import SequenceMatcher

    from skydive.perception import ranking

    def plain(a, b):
        if min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)):
            return True
        return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.8

    rng = random.Random(7)
    vocab = sorted(ranking._RELATED_INDEX) + ["archived", "arhive", "serach", "setings", "quarterly", "deleted"]
    pairs = [(rng.choice(vocab), rng.choice(vocab)) for _ in range(4000)]
    # Misspellings: a letter dropped, doubled or swapped.
    for w in vocab:
        i = rng.randrange(len(w))
        pairs += [
            (w, w[:i] + w[i + 1 :]),
            (w, w[:i] + w[i] + w[i:]),
            (w, w[:i] + w[i + 1 : i + 2] + w[i : i + 1] + w[i + 2 :]),
        ]
    assert any(plain(a, b) and a != b for a, b in pairs)
    for a, b in pairs:
        assert ranking._near(a, b) == plain(a, b), (a, b)


def test_scores_shared_across_rows_equal_scores_worked_out_alone():
    els = big_table(
        extra=[row(5, title="Delete"), row(6, title="Archived mail"), row(7, title="Setings"), row(8, title="Trash")]
    )
    req = rank_texts("remove the archive settings from the bin", ["moved to trash"])
    pairs: dict = {}
    for el in els.values():
        assert score(el, req, pairs) == score(el, req)
    assert score(els[5], req) > 0 and score(els[6], req) > 0 and score(els[7], req) > 0


def test_the_planner_skips_request_words_under_the_budget(monkeypatch):
    from skydive.agent import planner as planner_mod

    def boom(*_a, **_k):
        raise AssertionError("ranked under the budget")

    monkeypatch.setattr(planner_mod, "rank_texts", boom)
    table = parse_table(
        dict(table="t", frame_seq=1, frame=[1280, 1000], elements=[row(1, title="B"), row(2, title="A")])
    )

    class Fake:
        cfg = type("C", (), {"element_budget": 80})()
        task = "press A"
        recent_elements = ()

        def client_focus(self):
            return None

    r = planner_mod.Planner._rank(Fake(), table, [])
    assert r.shown == [1, 2] and r.dropped == 0


def test_a_request_about_prices_keeps_the_rows_that_show_amounts():
    # Seen live on books.toscrape: "which Travel book is the cheapest" over an
    # 80-row budget dropped the price rows ("£23.21" has no words to match),
    # so the model scrolled and zoomed for 13 turns to read them.
    prices = [row(100 + i, role="AXStaticText", value=f"£{20 + i}.99") for i in range(11)]  # deep in reading order
    els = big_table(extra=prices)
    r = rank(els, rank_texts("tell me which book is the cheapest and its price"), budget=40)
    assert all(p["n"] in r.shown for p in prices), r.shown
    # Not when the request is about something else.
    r = rank(els, rank_texts("open the travel category"), budget=40)
    assert not any(p["n"] in r.shown for p in prices)


def test_amounts_in_other_currencies_and_words_count_too():
    req = Request.of("what is the cheapest fare")
    for text in ("$89", "€ 12,50", "¥1,200", "From 89 US dollars", "₹499"):
        assert score(row(1, role="AXStaticText", value=text), req) > 0, text
    assert score(row(1, role="AXStaticText", value="4.5 out of 5"), req) == 0
