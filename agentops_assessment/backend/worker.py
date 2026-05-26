from __future__ import annotations

from agentops_assessment.agent.executor import Executor
from agentops_assessment.agent.planner import Planner
from agentops_assessment.agent.tools import ToolRegistry
from agentops_assessment.backend import database
from agentops_assessment.backend.safety import safe_error_message


def execute_run(run_id: str) -> None:
    """后台执行入口。"""
    with database.connect() as conn:
        database.init_db(conn)
        run = conn.execute(
            """
            SELECT runs.*, tasks.prompt, tasks.title, tasks.created_by AS task_created_by,
                   users.permissions_json
            FROM runs
            JOIN tasks ON tasks.id = runs.task_id
            JOIN users ON users.id = runs.requested_by
            WHERE runs.id = ?
            """,
            (run_id,),
        ).fetchone()
        if not run:
            return
        now = database.now_iso()
        conn.execute(
            "UPDATE runs SET status = ?, started_at = ? WHERE id = ?",
            ("running", now, run_id),
        )
        conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            ("running", now, run["task_id"]),
        )
        conn.commit()

    try:
        context = {
            "task_id": run["task_id"],
            "task_title": run["title"],
            "prompt": run["prompt"],
            "requested_by": run["requested_by"],
            "task_created_by": run["task_created_by"],
            "user_permissions": database.decode_json(run["permissions_json"], []),
        }
        planner = Planner()
        plan = planner.create_plan(run["prompt"], context)
        registry = ToolRegistry.with_default_clients(retry_attempts=2)
        state = Executor(registry).execute(run_id, plan, context)
    except Exception as exc:  # noqa: BLE001 - persist a sanitized failure
        from agentops_assessment.agent.state import RunState

        state = RunState(
            run_id=run_id,
            status="failed",
            error=safe_error_message(exc),
        )

    finished_at = database.now_iso()
    with database.connect() as conn:
        database.init_db(conn)
        if state.status == "completed":
            conn.execute(
                """
                UPDATE runs
                SET status = ?, result_json = ?, error = NULL, token_cost = ?, finished_at = ?
                WHERE id = ?
                """,
                (
                    "completed",
                    database.encode_json(state.result or {}),
                    state.token_cost,
                    finished_at,
                    run_id,
                ),
            )
            task_status = "completed"
        else:
            conn.execute(
                """
                UPDATE runs
                SET status = ?, error = ?, token_cost = ?, finished_at = ?
                WHERE id = ?
                """,
                (
                    "failed",
                    state.error or "运行失败。",
                    state.token_cost,
                    finished_at,
                    run_id,
                ),
            )
            task_status = "failed"
        conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            (task_status, finished_at, run["task_id"]),
        )
        conn.commit()
