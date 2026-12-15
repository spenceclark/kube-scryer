"""What an answer cost, and which question it belongs to."""

import sqlite3
from pathlib import Path

import pytest
from kubescryer.pricing import estimated_cost
from kubescryer.storage import Message, Run, Store, Usage

USAGE = Usage(
    requests=4,
    input_tokens=51_224,
    cache_read_tokens=47_636,
    cache_write_tokens=3_580,
    output_tokens=1_094,
)


def run(model: str, usage: Usage | None) -> Run:
    return Run(
        id="r", thread_id="t", status="complete", started_at=1_797_000_000, model=model, usage=usage
    )


def test_cached_tokens_are_priced_once_and_at_their_own_rate() -> None:
    # 8 x $2 + 47,636 x $0.20 + 3,580 x $2.50 + 1,094 x $10, per million
    assert estimated_cost(run("anthropic:claude-sonnet-5", USAGE)) == pytest.approx(0.0294332)


def test_an_unknown_price_is_not_zero() -> None:
    assert estimated_cost(run("anthropic:claude-unheard-of", USAGE)) is None
    assert estimated_cost(run("anthropic:claude-sonnet-5", None)) is None


def test_older_database_learns_which_question_each_run_answered(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    store = Store(path)
    thread = store.create_thread("T", "demo", "shop")
    messages: list[Message] = []
    for question in ("q1", "q2"):
        done = store.start_run(thread.id, "m")
        done.status, done.finished_at = "complete", done.started_at + 1
        messages += [
            {"id": question, "role": "user", "content": "?"},
            {"id": f"answer-{question}", "role": "assistant", "content": "!"},
        ]
        store.save_turn(done, messages, None)
        if question == "q1":  # the process died here, so this run stored no question
            store.start_run(thread.id, "m")
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE runs DROP COLUMN question_id")
    db.commit()
    db.close()

    assert [r.question_id for r in Store(path).list_runs()] == ["q1", None, "q2"]
    assert [r.question_id for r in Store(path).list_runs()] == ["q1", None, "q2"]
