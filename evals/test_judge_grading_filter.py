import pandas as pd

from evals.run_judge_job import (
    CORRECTION_PREFIX,
    behavior_metrics,
    episode_around_final,
    expected_tools,
    gradable_turn_timestamps,
    summarize_turn,
    tool_selection_accuracy,
)


def _frame(rows: list[tuple]) -> pd.DataFrame:
    return pd.DataFrame(
        rows,
        columns=["Timestamp", "NodeExecuted", "ToolName", "Content"],
    )


def test_skips_draft_before_output_retry():
    frame = _frame(
        [
            (1, "user_question", "dispatcher", "Find trucks"),
            (2, "reasoner_final", "LLM Text Synthesis", "draft answer"),
            (3, "output_guard", "retry", "temperature mismatch"),
            (4, "user_question", "dispatcher", CORRECTION_PREFIX),
            (5, "reasoner_final", "LLM Text Synthesis", "fixed answer"),
        ]
    )
    gradable = gradable_turn_timestamps(frame)
    assert 2 not in gradable
    assert 5 in gradable


def test_skips_final_when_output_blocked():
    frame = _frame(
        [
            (1, "user_question", "dispatcher", "Find trucks"),
            (2, "reasoner_final", "LLM Text Synthesis", "bad answer"),
            (3, "output_guard", "retry", "issues"),
            (4, "user_question", "dispatcher", CORRECTION_PREFIX),
            (5, "reasoner_final", "LLM Text Synthesis", "still bad"),
            (6, "output_guard", "blocked", "withheld"),
        ]
    )
    gradable = gradable_turn_timestamps(frame)
    assert gradable == set()


def test_keeps_clean_user_facing_final():
    frame = _frame(
        [
            (1, "user_question", "dispatcher", "Port congestion?"),
            (2, "reasoner_final", "LLM Text Synthesis", "ok"),
            (3, "response_meta", "turn", "{}"),
        ]
    )
    gradable = gradable_turn_timestamps(frame)
    assert gradable == {2}


def test_rule_book_only_expects_sop():
    required, forbidden = expected_tools(
        "Use the company rule book only. What is the fresh perishables rule?"
    )
    assert required == {"search_compliance_sop"}
    assert "fetch_corridor_conditions" in forbidden
    weather_only = [{"node": "tools", "tool": "fetch_corridor_conditions", "content": "ok"}]
    assert tool_selection_accuracy(
        "Use the company rule book only. What is the fresh perishables rule?",
        weather_only,
        cache_hit=False,
    ) == 1


def test_retry_episode_sets_first_pass_false_and_counts_all_calls():
    episode = [
        {"node": "user_question", "tool": "dispatcher", "content": "Port congestion > 7 and weather"},
        {"node": "tools", "tool": "query_telemetry_db", "content": "rows"},
        {"node": "reasoner_final", "tool": "LLM Text Synthesis", "content": "draft"},
        {"node": "output_guard", "tool": "retry", "content": "issues"},
        {"node": "user_question", "tool": "dispatcher", "content": CORRECTION_PREFIX},
        {"node": "tools", "tool": "query_telemetry_db", "content": "rows"},
        {"node": "tools", "tool": "fetch_corridor_conditions", "content": "wx"},
        {"node": "tools", "tool": "search_compliance_sop", "content": "sop"},
        {"node": "reasoner_final", "tool": "LLM Text Synthesis", "content": "ok"},
    ]
    metrics = behavior_metrics(episode, cache_hit=False)
    assert metrics["first_pass_success"] is False
    assert metrics["tool_call_count"] == 4
    assert metrics["tool_selection_accuracy"] == 2


def test_retry_episode_keeps_first_tools_and_is_not_blocked():
    episode = [
        {"node": "user_question", "tool": "dispatcher", "content": "Find the hottest truck", "timestamp": 1},
        {"node": "tools", "tool": "query_telemetry_db", "content": "COLUMNS: Current_Temperature_C\n(40.0,)", "timestamp": 2},
        {"node": "usage", "tool": "gemini", "content": '{"input_tokens": 100, "output_tokens": 50}', "timestamp": 3},
        {"node": "reasoner_final", "tool": "LLM Text Synthesis", "content": "draft", "timestamp": 4},
        {"node": "output_guard", "tool": "retry", "content": "issues", "timestamp": 5},
        {"node": "user_question", "tool": "dispatcher", "content": CORRECTION_PREFIX + " fix it", "timestamp": 6},
        {"node": "usage", "tool": "gemini", "content": '{"input_tokens": 20, "output_tokens": 10}', "timestamp": 7},
        {"node": "reasoner_final", "tool": "LLM Text Synthesis", "content": "final answer", "timestamp": 8},
        {"node": "response_meta", "tool": "turn", "content": '{"response_ms": 1200}', "timestamp": 9},
    ]
    summary = summarize_turn(episode, episode[7])
    assert summary["output_blocked"] is False
    assert "query_telemetry_db" in summary["tool_trace"]
    assert summary["input_tokens"] == 120
    assert summary["output_tokens"] == 60
    assert summary["response_ms"] == 1200
    assert summary["response"] == "final answer"
    assert summary["user_question"] == "Find the hottest truck"
    assert summary["audited_at"] == 8


def test_blocked_guard_marks_output_blocked():
    episode = [
        {"node": "output_guard", "tool": "blocked", "content": "withheld"},
    ]
    summary = summarize_turn(episode, {"content": "bad", "timestamp": 1})
    assert summary["output_blocked"] is True


def test_next_question_does_not_inherit_a_previous_block():
    items = [
        {"node": "reasoner_final", "tool": "LLM Text Synthesis", "content": "prev", "timestamp": 1},
        {"node": "output_guard", "tool": "blocked", "content": "withheld", "timestamp": 2},
        {"node": "user_question", "tool": "dispatcher", "content": "Next question", "timestamp": 3},
        {"node": "tools", "tool": "search_compliance_sop", "content": "sop", "timestamp": 4},
        {"node": "reasoner_final", "tool": "LLM Text Synthesis", "content": "ok", "timestamp": 5},
    ]
    episode = episode_around_final(items, 4)
    assert [item["timestamp"] for item in episode] == [3, 4, 5]
    summary = summarize_turn(episode, items[4])
    assert summary["output_blocked"] is False
    assert "search_compliance_sop" in summary["tool_trace"]


def test_clean_first_pass_is_success():
    episode = [
        {"node": "user_question", "tool": "dispatcher", "content": "Check weather at the hottest truck and the SOP"},
        {"node": "tools", "tool": "query_telemetry_db", "content": "rows"},
        {"node": "tools", "tool": "fetch_corridor_conditions", "content": "wx"},
        {"node": "tools", "tool": "search_compliance_sop", "content": "sop"},
        {"node": "reasoner_final", "tool": "LLM Text Synthesis", "content": "ok"},
    ]
    metrics = behavior_metrics(episode, cache_hit=False)
    assert metrics["first_pass_success"] is True
    assert metrics["tool_call_count"] == 3
    assert metrics["tool_selection_accuracy"] == 5