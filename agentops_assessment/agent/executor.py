from __future__ import annotations

from typing import Any

from agentops_assessment.agent.planner import PlanStep
from agentops_assessment.agent.state import InMemoryRunStateStore, RunState, StepState
from agentops_assessment.agent.tools import ToolRegistry
from agentops_assessment.backend import database
from agentops_assessment.backend.safety import redact_sensitive, safe_error_message


class ExecutionPermissionError(RuntimeError):
    def __init__(self, missing_permissions: list[str]) -> None:
        self.missing_permissions = missing_permissions
        super().__init__(f"missing_permissions: {missing_permissions}")


class Executor:
    def __init__(
        self,
        registry: ToolRegistry,
        state_store: InMemoryRunStateStore | None = None,
    ) -> None:
        self.registry = registry
        self.state_store = state_store or InMemoryRunStateStore()

    def execute(
        self,
        run_id: str,
        plan: list[PlanStep],
        context: dict[str, Any],
    ) -> RunState:
        """Execute the deterministic tool plan and persist public run events."""
        state = RunState(
            run_id=run_id,
            status="running",
            steps=[
                StepState(
                    step_id=step.id,
                    tool_name=step.tool_name,
                    status="pending",
                )
                for step in plan
            ],
        )
        self.state_store.save(state)

        usage = context.get("llm_usage", {})
        state.token_cost = int(usage.get("prompt_tokens", 0)) + int(
            usage.get("completion_tokens", 0)
        )
        context.setdefault("outputs", {})

        if not context.get("sku"):
            state.status = "failed"
            state.error = "无法从任务中识别 SKU。"
            self.state_store.save(state)
            return state

        try:
            for index, step in enumerate(plan):
                step_state = state.steps[index]
                if step.tool_name == "oa.create_approval_draft" and not self._approval_needed(context):
                    step_state.status = "skipped"
                    continue

                if step.tool_name == "oa.create_approval_draft":
                    self._ensure_permission(run_id, context, "oa:approval:write")

                args = self._build_args(step, context)
                if any(value is None for value in args.values()):
                    missing = [key for key, value in args.items() if value is None]
                    raise ValueError(f"缺少工具输入: {', '.join(missing)}")

                step_state.status = "running"
                try:
                    output = self.registry.call(step.tool_name, args)
                    attempts = self.registry.last_call_attempts.get(step.tool_name, 1)
                    step_state.status = "completed"
                    step_state.output = output
                    state.token_cost += 5
                    self._record_tool_call(
                        run_id,
                        context,
                        step.tool_name,
                        args,
                        {"status": "completed", "output": output, "attempts": attempts},
                    )
                    self._store_output(context, step.tool_name, output)
                except Exception as exc:  # noqa: BLE001 - convert all tool failures to safe state
                    attempts = self.registry.last_call_attempts.get(step.tool_name, 1)
                    message = safe_error_message(exc)
                    step_state.status = "failed"
                    step_state.error = message
                    self._record_tool_call(
                        run_id,
                        context,
                        step.tool_name,
                        args,
                        {"status": "failed", "error": message, "attempts": attempts},
                    )
                    raise

            if (
                context.get("approval_write_intent")
                and self._approval_needed(context)
                and "oa:approval:write" not in context.get("user_permissions", [])
            ):
                self._record_permission_denied(run_id, context, ["oa:approval:write"])
                raise ExecutionPermissionError(["oa:approval:write"])

            state.result = redact_sensitive(self._build_result(context))
            state.status = "completed"
        except Exception as exc:  # noqa: BLE001 - worker persists the safe error string
            state.status = "failed"
            state.error = safe_error_message(exc)
        finally:
            self.state_store.save(state)
        return state

    def _render_template(self, value: Any, context: dict[str, Any]) -> Any:
        if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
            return context.get(value[1:-1])
        if isinstance(value, dict):
            return {key: self._render_template(item, context) for key, item in value.items()}
        if isinstance(value, list):
            return [self._render_template(item, context) for item in value]
        return value

    def _build_args(self, step: PlanStep, context: dict[str, Any]) -> dict[str, Any]:
        if step.tool_name == "oa.create_approval_draft":
            inventory = context["outputs"].get("erp.get_inventory", {})
            sales = context["outputs"].get("bi.get_sales", {})
            supplier = context["outputs"].get("supplier.get_risk", {})
            knowledge = context["outputs"].get("knowledge.search", {})
            return {
                "approval_type": "inventory_replenishment",
                "sku": context.get("sku"),
                "warehouse": inventory.get("warehouse"),
                "stock_gap": inventory.get("stock_gap"),
                "forecast_units_next_14d": sales.get("forecast_units_next_14d"),
                "supplier_risk": supplier,
                "citations": knowledge.get("citations", []),
            }
        return self._render_template(step.input_template, context)

    def _store_output(self, context: dict[str, Any], tool_name: str, output: dict[str, Any]) -> None:
        context["outputs"][tool_name] = output
        if tool_name == "erp.get_inventory":
            context["supplier_id"] = output.get("supplier_id")
        if tool_name == "oa.create_approval_draft":
            context["approval_draft_id"] = output.get("approval_draft_id")

    def _approval_needed(self, context: dict[str, Any]) -> bool:
        inventory = context.get("outputs", {}).get("erp.get_inventory", {})
        sales = context.get("outputs", {}).get("bi.get_sales", {})
        stock_gap = int(inventory.get("stock_gap") or 0)
        current_stock = int(inventory.get("current_stock") or 0)
        forecast = int(sales.get("forecast_units_next_14d") or 0)
        sales_impact = float(sales.get("sales_usd_14d") or 0)
        replenishment_risk = stock_gap > 0 and forecast > current_stock
        return replenishment_risk and (stock_gap >= 30 or sales_impact > 5000)

    def _build_result(self, context: dict[str, Any]) -> dict[str, Any]:
        outputs = context.get("outputs", {})
        inventory = outputs.get("erp.get_inventory", {})
        sales = outputs.get("bi.get_sales", {})
        supplier = outputs.get("supplier.get_risk", {})
        knowledge = outputs.get("knowledge.search", {})

        supplier_summary = {
            key: supplier.get(key)
            for key in (
                "supplier_id",
                "risk_level",
                "lead_time_days",
                "recent_delay_count",
                "recommended_buffer_days",
            )
            if key in supplier
        }
        result = {
            "sku": context.get("sku"),
            "warehouse": inventory.get("warehouse"),
            "stock_gap": inventory.get("stock_gap"),
            "forecast_units_next_14d": sales.get("forecast_units_next_14d"),
            "supplier_risk": supplier_summary,
            "citations": knowledge.get("citations", []),
            "recommended_action": (
                "create_replenishment_approval"
                if self._approval_needed(context)
                else "monitor_inventory"
            ),
        }
        if context.get("approval_draft_id"):
            result["approval_draft_id"] = context["approval_draft_id"]
        return result

    def _record_tool_call(
        self,
        run_id: str,
        context: dict[str, Any],
        tool_name: str,
        args: dict[str, Any],
        payload: dict[str, Any],
    ) -> None:
        event_payload = {"args": args, **payload}
        with database.connect() as conn:
            database.init_db(conn)
            database.insert_run_event(
                conn,
                run_id,
                "tool.call",
                event_payload,
                tool_name=tool_name,
            )
            database.insert_audit_log(
                conn,
                actor_id=context["requested_by"],
                action="tool.call",
                resource=tool_name,
                payload={"run_id": run_id, **event_payload},
            )
            if tool_name == "oa.create_approval_draft" and payload.get("status") == "completed":
                database.insert_audit_log(
                    conn,
                    actor_id=context["requested_by"],
                    action="approval.draft.create",
                    resource=payload.get("output", {}).get("approval_draft_id", "approval_draft"),
                    payload={
                        "run_id": run_id,
                        "sku": args.get("sku"),
                        "approval_type": args.get("approval_type"),
                        "payload": args,
                    },
                )

    def _ensure_permission(self, run_id: str, context: dict[str, Any], permission: str) -> None:
        if permission in context.get("user_permissions", []):
            return
        self._record_permission_denied(run_id, context, [permission])
        raise ExecutionPermissionError([permission])

    def _record_permission_denied(
        self,
        run_id: str,
        context: dict[str, Any],
        missing_permissions: list[str],
    ) -> None:
        with database.connect() as conn:
            database.init_db(conn)
            database.insert_audit_log(
                conn,
                actor_id=context["requested_by"],
                action="permission.denied",
                resource="oa.create_approval_draft",
                payload={
                    "run_id": run_id,
                    "sku": context.get("sku"),
                    "missing_permissions": missing_permissions,
                },
                decision="deny",
            )
