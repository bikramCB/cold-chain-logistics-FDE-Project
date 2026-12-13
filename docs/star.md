# STAR: cold-chain dispatch console

Use this when you need to describe the project as a situation, a task, an action, and a result. The numbers are from `FDE_VIEWS.AgentAuditLog`, priced at $1.65 per million input tokens and $9.90 per million output tokens. They are not the sum of `eval.judge_scores.cost_usd`.

## Situation

A night-shift dispatcher has to decide what to do with a live cold-chain truck: the cargo temperature, the weather at that truck, and the company rule for the next hour. The fleet is in SQL Server. The rule book is a short SOP. An answer that invents a truck, a city, a temperature, or an escalation tier sends freight to the wrong place.

## Task

Answer one dispatcher question from those sources only. Show the draft when it matches the tool rows. When it does not, check once more, and if it still does not match, show a fallback sentence instead of the draft. Record the tokens, the wait, and the tool time so the session cost is a sum you can recompute.

## Action

The Streamlit console on VM `fde-ai-cold-chain-logistics` lets the model call three tools: the active-fleet query, the weather lookup, and the SOP search. `check_answer` compares the draft with those rows before the screen updates. A failed check writes `output_guard` / `retry` and runs the draft again. A second failure writes `output_guard` / `blocked` and shows the fallback sentence.

Each question, tool result, token count, and wait is written to `AgentAuditLog` as the turn happens. A nightly Cloud Run job scores the answer the dispatcher was shown and appends a row to BigQuery. The chat does not wait for that score, and that score is not the session cost.

## Result

On 13 Dec 2026, session `15ed7736-2f01-451d-abf1-3c20396d94ce` ran from 10:25 to 10:42 UTC. Seven questions, 28 Gemini calls.

| | |
| --- | --- |
| Input tokens | 124,697 |
| Output tokens | 18,385 |
| Model cost | $0.387762 |
| Dispatcher wait | 682.5 s across 8 waits |
| Tool time | 68.4 s |

Five answers were shown on the first try: the hottest truck, the High Risk escalation, the fresh-perishables rule, Tier 1 versus Tier 2, and frozen seafood versus insulin. The port-congestion question was retried and then withheld. The Seattle question stored a 223.5 s wait with no final answer, and the same question asked again was shown in 29.5 s.

The day before, the comparable session `6fd4acbd-e4d4-4185-accc-6a602411ce20` cost $0.494101 and 269.1 s of wait. This run cost $0.387762. The full wait list is in [instrutions.md](instrutions.md) under "What one session cost on 13 Dec 2026".
