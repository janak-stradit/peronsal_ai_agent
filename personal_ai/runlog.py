"""Agent run bookkeeping: core.agent_runs, core.audit_log (append-only), core.cost_ledger, budgets."""
from __future__ import annotations

from typing import Any, Iterable

from .db import as_json, execute, query_one
from .llm import CallRecord


class BudgetExceeded(RuntimeError):
    pass


def month_spend(conn, agent: str | None = None) -> float:
    sql = ("SELECT coalesce(sum(cost_usd), 0) AS s FROM core.cost_ledger "
           "WHERE occurred_at >= date_trunc('month', now())")
    params: tuple = ()
    if agent:
        sql += " AND agent = %s"
        params = (agent,)
    return float(query_one(conn, sql, params)["s"])


def check_budget(conn, agent: str) -> None:
    for name, spent in ((agent, month_spend(conn, agent)), ("*", month_spend(conn))):
        row = query_one(conn, "SELECT monthly_cap_usd FROM core.budgets WHERE agent = %s", (name,))
        if row and spent >= float(row["monthly_cap_usd"]):
            raise BudgetExceeded(f"Monthly cap reached for {name!r}: ${spent:.2f} of ${row['monthly_cap_usd']}")


def start_run(conn, *, agent: str, capability: str, trigger: str, input: dict) -> Any:
    row = query_one(conn, """
        INSERT INTO core.agent_runs (agent, capability, trigger, input)
        VALUES (%s, %s, %s, %s::jsonb) RETURNING id""", (agent, capability, trigger, as_json(input)))
    audit(conn, actor=agent, run_id=row["id"], action="run_started", target=capability, details=input)
    return row["id"]


def finish_run(conn, run_id, *, status: str, output_ref: str | None = None, error: str | None = None) -> None:
    execute(conn, """
        UPDATE core.agent_runs SET status = %s, output_ref = %s, error = %s, finished_at = now()
        WHERE id = %s""", (status, output_ref, error, run_id))
    audit(conn, actor="system", run_id=run_id, action=f"run_{status}", target=output_ref,
          details={"error": error} if error else None)


def audit(conn, *, actor: str, action: str, run_id=None, target: str | None = None,
          details: dict | None = None) -> None:
    execute(conn, """
        INSERT INTO core.audit_log (actor, run_id, action, target, details)
        VALUES (%s, %s, %s, %s, %s::jsonb)""",
            (actor, run_id, action, target, as_json(details) if details is not None else None))


def record_costs(conn, *, run_id, agent: str, records: Iterable[CallRecord]) -> float:
    total = 0.0
    for r in records:
        execute(conn, """
            INSERT INTO core.cost_ledger (run_id, agent, model, input_tokens, output_tokens,
                                          cache_read_tokens, cache_write_tokens, web_searches, cost_usd)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (run_id, agent, r.model, r.input_tokens, r.output_tokens, r.cache_read_tokens,
                 r.cache_write_tokens, r.web_searches, r.cost_usd))
        total += r.cost_usd
    return round(total, 6)
