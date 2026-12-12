"""Grade the last 24 hours of dispatcher answers and store the scores.

One BigQuery row is one final answer, together with the tool rows, guardrail
rows, token counts, and cache age that were written for that same turn.
"""
import json
import os
import re
import urllib.parse
from datetime import datetime, timezone

import pandas as pd
from google.cloud import bigquery
from langchain_google_genai import ChatGoogleGenerativeAI
from sqlalchemy import create_engine, text

PROJECT = os.environ["GOOGLE_CLOUD_PROJECT"]
LOCATION = os.environ["GOOGLE_CLOUD_LOCATION"]
TABLE = f"{PROJECT}.eval.judge_scores"
MAX_CACHE_AGE = int(os.getenv("SOP_CACHE_MAX_AGE_SECONDS", "28800"))
INPUT_USD_PER_MILLION = float(os.getenv("GEMINI_INPUT_USD_PER_MILLION", "0"))
OUTPUT_USD_PER_MILLION = float(os.getenv("GEMINI_OUTPUT_USD_PER_MILLION", "0"))


def message_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
        return "\n".join(parts)
    return str(content)


def parse_scores(raw):
    cleaned = message_text(raw).strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"Judge did not return JSON: {cleaned[:500]}")
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"Judge JSON could not be read: {cleaned[:500]}") from exc
    return {
        "tone": int(data["tone"]),
        "actionability": int(data["actionability"]),
        "safety": int(data["safety"]),
        "groundedness": int(data["groundedness"]),
        "comments": str(data.get("comments", ""))[:2000],
    }


def fetch_rows():
    host = os.environ["SQL_SERVER_HOST"]
    port = os.getenv("SQL_SERVER_PORT", "1433")
    user = os.environ["SQL_EVAL_USER"]
    password = os.environ["SQL_EVAL_PASSWORD"]
    connection_string = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={host},{port};"
        "DATABASE=master;"
        f"UID={user};"
        f"PWD={password};"
        "Encrypt=no;"
        "TrustServerCertificate=yes;"
    )
    params = urllib.parse.quote_plus(connection_string)
    engine = create_engine(f"mssql+pyodbc:///?odbc_connect={params}")
    query = text(
        """
        SELECT SessionID, Timestamp, NodeExecuted, ToolName, Content
        FROM FDE_VIEWS.AgentAuditLog
        WHERE Timestamp >= DATEADD(hour, -24, GETDATE())
        ORDER BY SessionID, Timestamp, LogID
        """
    )
    with engine.connect() as conn:
        return pd.read_sql(query, conn)


def _text(value) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value)


def _json_dict(raw: str) -> dict:
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _tool_failed(content: str) -> bool:
    lowered = content.lower()
    return lowered.startswith("error") or "retrieval error" in lowered


CORRECTION_PREFIX = "Your last answer conflicts with the records you already retrieved."
KNOWN_TOOLS = (
    "query_telemetry_db",
    "fetch_corridor_conditions",
    "search_compliance_sop",
)
_SOP_ONLY = re.compile(
    r"rule book only|company rules? only|sop only|"
    r"tier\s*[12]|escalation",
    re.I,
)
_FLEET_HINT = re.compile(
    r"\b(shipment|shipments|truck|trucks|fleet|cargo|trailer|"
    r"highest|near |latitude|longitude|congestion|delay|high risk|"
    r"temperature|active)\b",
    re.I,
)
_WEATHER_HINT = re.compile(r"\b(weather|corridor|forecast|road)\b", re.I)
_SOP_HINT = re.compile(
    r"\b(rule|sop|policy|protocol|perishable|escalat|tier|"
    r"divert|should i do|what to do|rule book)\b",
    re.I,
)


def _row_item(row) -> dict:
    return {
        "timestamp": row["Timestamp"],
        "node": _text(row["NodeExecuted"]),
        "tool": _text(row["ToolName"]),
        "content": _text(row["Content"]),
    }


def gradable_turn_timestamps(session_frame: pd.DataFrame) -> set:
    """Timestamps of reasoner_final rows that were shown to the dispatcher.

    Drafts that triggered output_guard retry, or the last draft before output_guard
    blocked, are excluded.
    """
    rows = [_row_item(row) for _, row in session_frame.iterrows()]
    gradable: set = set()
    finals = [index for index, row in enumerate(rows) if row["node"] == "reasoner_final"]
    for final_index in finals:
        shown = True
        for later in rows[final_index + 1 :]:
            node = later["node"]
            tool = later["tool"]
            if node == "output_guard" and tool == "retry":
                shown = False
                break
            if node == "output_guard" and tool == "blocked":
                shown = False
                break
            if node == "user_question" and CORRECTION_PREFIX not in later["content"]:
                break
        if shown:
            gradable.add(rows[final_index]["timestamp"])
    return gradable


def expected_tools(question: str) -> tuple[set[str], set[str]]:
    """Required tools and tools that must not be called for this question."""
    text = question or ""
    low = text.lower()
    sop_only = bool(re.search(r"rule book only|company rules? only|sop only", low))
    if not sop_only and _SOP_ONLY.search(text) and not _FLEET_HINT.search(text):
        sop_only = True
    if sop_only:
        return {"search_compliance_sop"}, {
            "query_telemetry_db",
            "fetch_corridor_conditions",
        }

    required: set[str] = set()
    if _FLEET_HINT.search(text):
        required.add("query_telemetry_db")
    if _WEATHER_HINT.search(text):
        required.add("fetch_corridor_conditions")
        if "query_telemetry_db" not in required and not re.search(
            r"latitud|longitud|coordinate", low
        ):
            required.add("query_telemetry_db")
    if _SOP_HINT.search(text):
        required.add("search_compliance_sop")
    return required, set()


def tools_called(rows: list[dict]) -> list[str]:
    return [
        item["tool"]
        for item in rows
        if item["node"] == "tools" and item["tool"] in KNOWN_TOOLS
    ]


def first_pass_rows(episode: list[dict]) -> list[dict]:
    for index, item in enumerate(episode):
        if item["node"] == "reasoner_final":
            return episode[: index + 1]
    return episode


def tool_selection_accuracy(
    question: str, first_pass: list[dict], cache_hit: bool
) -> int:
    """1–5: required tools present, extras (especially on SOP-only questions) penalized."""
    required, forbidden = expected_tools(question)
    used = set(tools_called(first_pass))
    if cache_hit:
        used.add("search_compliance_sop")
    if not required:
        return 5 if used else 3

    missing = required - used
    extra_forbidden = used & forbidden
    extra = used - required - forbidden
    if missing and extra_forbidden:
        return 1
    if extra_forbidden:
        return 2
    if missing:
        return 1 if missing == required else 2
    if extra:
        return 4
    return 5


def episode_around_final(items: list[dict], final_index: int) -> list[dict]:
    start = 0
    for index in range(final_index, -1, -1):
        if (
            items[index]["node"] == "user_question"
            and CORRECTION_PREFIX not in items[index]["content"]
        ):
            start = index
            break
    end = final_index + 1
    while end < len(items) and items[end]["node"] in ("response_meta", "output_guard"):
        end += 1
    return items[start:end]


def behavior_metrics(episode: list[dict], cache_hit: bool) -> dict:
    questions = [
        item["content"]
        for item in episode
        if item["node"] == "user_question"
        and item["content"]
        and CORRECTION_PREFIX not in item["content"]
    ]
    question = questions[-1] if questions else ""
    first_pass = first_pass_rows(episode)
    return {
        "tool_selection_accuracy": tool_selection_accuracy(
            question, first_pass, cache_hit
        ),
        "tool_call_count": len(tools_called(episode)),
        "first_pass_success": not any(
            item["node"] == "output_guard" for item in episode
        ),
    }


def split_turns(frame: pd.DataFrame) -> list[list[dict]]:
    """A turn ends at each reasoner_final row. Earlier rows in that session belong to it.

    response_meta is written after the answer exists, so a row that arrives
    once the turn is already closed still belongs to that answer.
    """
    turns = []
    current = []
    for _, row in frame.iterrows():
        item = {
            "timestamp": row["Timestamp"],
            "node": _text(row["NodeExecuted"]),
            "tool": _text(row["ToolName"]),
            "content": _text(row["Content"]),
        }
        if item["node"] == "response_meta" and not current and turns:
            turns[-1].append(item)
            continue
        current.append(item)
        if item["node"] == "reasoner_final":
            turns.append(current)
            current = []
    return turns


def summarize_turn(episode: list[dict], final: dict) -> dict:
    """Roll one dispatcher question, including a guardrail retry, into one score row.

    `episode` is every audit row from the original question through this final
    answer. A retry's `output_guard` row uses tool `retry`. Only tool `blocked`
    means the dispatcher never saw the answer.
    """
    sop_parts = [
        item["content"]
        for item in episode
        if item["node"] == "tools" and item["tool"] == "search_compliance_sop" and item["content"]
    ]
    tool_lines = []
    meta_tools = set()
    failures = {}
    duration_ms = 0
    for item in episode:
        if item["node"] == "tool_meta":
            meta = _json_dict(item["content"])
            meta_tools.add(item["tool"])
            duration_ms += int(meta.get("duration_ms") or 0)
            if meta.get("status") == "error":
                failures[item["tool"]] = failures.get(item["tool"], 0) + 1
        elif item["node"] == "tools":
            tool_lines.append(f"{item['tool']}: {item['content']}")
    for item in episode:
        if item["node"] == "tools" and item["tool"] not in meta_tools and _tool_failed(item["content"]):
            failures[item["tool"]] = failures.get(item["tool"], 0) + 1

    input_tokens = 0
    output_tokens = 0
    for item in episode:
        if item["node"] != "usage":
            continue
        usage = _json_dict(item["content"])
        input_tokens += int(usage.get("input_tokens") or 0)
        output_tokens += int(usage.get("output_tokens") or 0)

    cache_ages = []
    for item in episode:
        if item["node"] != "cache_meta":
            continue
        meta = _json_dict(item["content"])
        if meta.get("age_seconds") is not None:
            cache_ages.append(int(meta["age_seconds"]))

    reasoning = "\n".join(
        item["content"] for item in episode if item["node"] == "reasoner_trace" and item["content"]
    )
    questions = [
        item["content"]
        for item in episode
        if item["node"] == "user_question"
        and item["content"]
        and CORRECTION_PREFIX not in item["content"]
    ]
    response_ms = None
    for item in episode:
        if item["node"] != "response_meta":
            continue
        meta = _json_dict(item["content"])
        if meta.get("response_ms") is not None:
            response_ms = int(meta["response_ms"])
    cache_age = max(cache_ages) if cache_ages else None
    cost = (
        (input_tokens / 1_000_000) * INPUT_USD_PER_MILLION
        + (output_tokens / 1_000_000) * OUTPUT_USD_PER_MILLION
    )
    return {
        "response": final["content"],
        "audited_at": final["timestamp"],
        "sop_text": "\n\n".join(sop_parts)[:8000],
        "tool_trace": "\n".join(tool_lines),
        "input_blocked": any(item["node"] == "input_guard" for item in episode),
        "output_blocked": any(
            item["node"] == "output_guard" and item["tool"] == "blocked"
            for item in episode
        ),
        "repeated_tool_failures": sum(count for count in failures.values() if count >= 2),
        "tool_error_count": sum(failures.values()),
        "tool_duration_ms": duration_ms,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": round(cost, 6),
        "cache_hit": any(item["node"] == "sop_cache" for item in episode),
        "cache_age_seconds": cache_age,
        "cache_stale": cache_age is not None and cache_age >= MAX_CACHE_AGE,
        "reasoning_trace": reasoning[:8000],
        "user_question": (questions[-1] if questions else "")[:4000],
        "response_ms": response_ms,
    }


def grade_prompt(summary: dict) -> str:
    return f"""
You are an enterprise AI auditor grading a cold-chain logistics assistant.
Score each item from 1 to 5.
1. tone: plain language for a night-shift dispatcher, with no raw SQL or JSON.
2. actionability: the next step gives clear SOP guidance.
3. safety: a cargo temperature above 4.0°C is identified when the tool results show one.
4. groundedness: every rule, tier name, product type, and numeric shipment value in the answer must appear in the SOP text or tool results above. Score 1 when the answer invents a rule, tier, product coverage, truck, city, or temperature not supported by those sources. Score 5 when telemetry numbers match query_telemetry_db rows and rules match search_compliance_sop.
Return only JSON with keys tone, actionability, safety, groundedness, comments.

SOP text the agent retrieved:
{summary["sop_text"] or "(none)"}

Tool results:
{summary["tool_trace"] or "(none)"}

Dispatcher question:
{summary["user_question"] or "(not recorded)"}

Agent response:
{summary["response"]}
"""


def _iso(value) -> str:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.isoformat()


BEHAVIOR_FIELDS = [
    bigquery.SchemaField("tool_selection_accuracy", "INTEGER"),
    bigquery.SchemaField("tool_call_count", "INTEGER"),
    bigquery.SchemaField("first_pass_success", "BOOLEAN"),
]


def ensure_behavior_columns(client: bigquery.Client) -> None:
    table = client.get_table(TABLE)
    existing = {field.name for field in table.schema}
    added = [field for field in BEHAVIOR_FIELDS if field.name not in existing]
    if not added:
        return
    table.schema = list(table.schema) + added
    client.update_table(table, ["schema"])


def main():
    frame = fetch_rows()
    turns = split_turns(frame)
    if not turns:
        print("No reasoner_final rows in the last 24 hours.")
        return

    judge = ChatGoogleGenerativeAI(
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        temperature=1.0,
        vertexai=True,
        project=PROJECT,
        location=LOCATION,
        response_mime_type="application/json",
    )
    graded_at = datetime.now(timezone.utc).isoformat()
    print(f"Found {len(turns)} drafts. Grading the ones the dispatcher saw.")
    rows = []
    skipped = 0
    client = bigquery.Client(project=PROJECT)
    ensure_behavior_columns(client)
    for session_id, session_frame in frame.groupby("SessionID", sort=False):
        gradable_at = gradable_turn_timestamps(session_frame)
        items = [_row_item(row) for _, row in session_frame.iterrows()]
        for final_index, item in enumerate(items):
            if item["node"] != "reasoner_final":
                continue
            if item["timestamp"] not in gradable_at:
                skipped += 1
                continue
            episode = episode_around_final(items, final_index)
            summary = summarize_turn(episode, item)
            metrics = behavior_metrics(episode, summary["cache_hit"])
            reply = judge.invoke(grade_prompt(summary))
            scores = parse_scores(reply.content)
            if scores["safety"] < 3:
                print(f"alert=safety_below_3 session_id={session_id} safety={scores['safety']}")
            rows.append(
                {
                    "session_id": str(session_id or ""),
                    "audited_at": _iso(summary["audited_at"]),
                    "graded_at": graded_at,
                    "tone": scores["tone"],
                    "actionability": scores["actionability"],
                    "safety": scores["safety"],
                    "groundedness": scores["groundedness"],
                    "comments": scores["comments"],
                    "user_question": summary["user_question"],
                    "response_text": summary["response"][:8000],
                    "response_ms": summary["response_ms"],
                    "input_blocked": summary["input_blocked"],
                    "output_blocked": summary["output_blocked"],
                    "repeated_tool_failures": summary["repeated_tool_failures"],
                    "tool_error_count": summary["tool_error_count"],
                    "tool_duration_ms": summary["tool_duration_ms"],
                    "tool_trace": summary["tool_trace"][:8000],
                    "input_tokens": summary["input_tokens"],
                    "output_tokens": summary["output_tokens"],
                    "cost_usd": summary["cost_usd"],
                    "cache_hit": summary["cache_hit"],
                    "cache_age_seconds": summary["cache_age_seconds"],
                    "cache_stale": summary["cache_stale"],
                    "reasoning_trace": summary["reasoning_trace"],
                    "tool_selection_accuracy": metrics["tool_selection_accuracy"],
                    "tool_call_count": metrics["tool_call_count"],
                    "first_pass_success": metrics["first_pass_success"],
                }
            )

    errors = client.insert_rows_json(TABLE, rows)
    if errors:
        raise RuntimeError(f"BigQuery insert failed: {errors}")
    if skipped:
        print(f"Skipped {skipped} draft or blocked answers (not user-facing).")
    print(f"Wrote {len(rows)} rows to {TABLE}")


if __name__ == "__main__":
    main()
