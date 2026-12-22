"""Voice fails closed on incomplete decisions (T9.1).

A partial transcript could start a task when the decider answered only "is
the request complete?", and the final transcript then skipped the check for
whether the speaker was addressing SkyDive. Based on upstream PR #445 by
@Theskr142 (its cases, written for SkyDive's pipeline).
"""

import asyncio
from types import SimpleNamespace

import pytest

from skydive.models.deciders.base import Answer
from skydive.voice import VoicePipeline
from skydive.voice.voice import answered_probability

RATE = 16_000
SPEECH = b"\x40\x1f" * 1440
SILENCE = bytes(RATE)
PARTIAL = "open my notes app"
FINAL = "open my notes app is what she said"


def run(partial_answers, final_answers):
    """Speak, let one partial be judged, then end the utterance. Returns the
    texts that started a task, the final callbacks and the pipeline."""

    async def go():
        judged = asyncio.Event()
        transcripts = iter([PARTIAL, FINAL])
        intents, finals = [], []

        async def transcribe(pcm, rate):
            return next(transcripts, FINAL)

        async def decide(questions, *, text):
            answers = partial_answers(questions) if text == PARTIAL else final_answers(questions)
            if text == PARTIAL:
                judged.set()
            return answers

        async def chunks():
            yield SPEECH, RATE
            yield SPEECH, RATE
            await judged.wait()
            await asyncio.sleep(0.01)  # let the partial's decision land
            yield SILENCE, RATE

        pipe = VoicePipeline(
            SimpleNamespace(transcribe=transcribe),
            SimpleNamespace(decide=decide),
            partial_every_s=0,
            on_intent=intents.append,
            on_final=finals.append,
        )
        await pipe.run(chunks())
        return intents, finals, pipe

    return asyncio.run(asyncio.wait_for(go(), 3))


def both(p_addressed, p_complete):
    def answers(questions):
        values = {"addressed_to_agent": p_addressed, "intent_complete": p_complete}
        return [Answer(q.name, q.kind, probability=values[q.name]) for q in questions]

    return answers


def only(name, p):
    return lambda questions: [Answer(name, "predicate", probability=p)]


def test_valid_answers_start_early():
    intents, finals, _ = run(both(0.95, 0.95), both(0.95, None))
    assert intents == [PARTIAL]  # started on the partial
    assert finals == [FINAL]


def test_valid_answers_in_reverse_order_still_start_early():
    def reverse(questions):
        return list(reversed(both(0.95, 0.95)(questions)))

    intents, _, _ = run(reverse, both(0.95, None))
    assert intents == [PARTIAL]


@pytest.mark.parametrize(
    "partial",
    [
        only("intent_complete", 0.95),  # no answer about who was addressed
        only("addressed_to_agent", 0.95),  # no answer about completeness
        both(0.95, 1.1),  # out of range
        both(0.95, float("nan")),
        both(0.95, True),  # not a number
        lambda qs: both(0.95, 0.95)(qs) * 2,  # duplicated answers
        lambda qs: [Answer(q.name, "score", score=4.0, probability=0.95) for q in qs],  # wrong kind
        lambda qs: None,  # no list at all
    ],
    ids=["no-addressed", "no-complete", "over-1", "nan", "bool", "duplicated", "wrong-kind", "none"],
)
def test_an_incomplete_partial_starts_nothing_and_the_final_is_judged_afresh(partial):
    # The final says the speaker was talking to someone else: nothing starts.
    intents, finals, pipe = run(partial, both(0.05, None))
    assert intents == [] and finals == []
    assert any(e.kind == "ignored" and e.text == FINAL for e in pipe.events)


def test_after_an_incomplete_partial_a_valid_final_still_starts():
    intents, finals, _ = run(only("intent_complete", 0.95), both(0.95, None))
    assert intents == [FINAL] and finals == [FINAL]


def test_a_final_without_a_valid_answer_fails_closed():
    intents, finals, pipe = run(both(0.2, 0.2), lambda qs: [Answer("addressed_to_agent", "predicate", probability=2)])
    assert intents == [] and finals == []
    assert pipe.had_final_decision_failure


@pytest.mark.parametrize(
    "answers, p",
    [
        ([Answer("a", "predicate", probability=0.4)], 0.4),
        ([Answer("a", "predicate", probability=0)], 0.0),
        ([Answer("b", "predicate", probability=0.4)], None),
        ([Answer("a", "predicate", probability=None)], None),
        ([Answer("a", "predicate", probability=-0.1)], None),
        ("not a list", None),
    ],
)
def test_answered_probability(answers, p):
    assert answered_probability(answers, "a") == p
