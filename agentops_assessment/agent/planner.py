from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from agentops_assessment.agent.fake_llm import FakeLLM


@dataclass(frozen=True)
class PlanStep:
    id: str
    tool_name: str
    description: str
    input_template: dict[str, Any] = field(default_factory=dict)


class Planner:
    def __init__(self, llm: FakeLLM | None = None) -> None:
        self.llm = llm or FakeLLM()

    def analyze_prompt(self, prompt: str) -> dict[str, Any]:
        lower = prompt.lower()
        sku_match = re.search(r"\bsku[-_][a-z0-9][a-z0-9_-]*\b", prompt, re.IGNORECASE)
        sku = sku_match.group(0).replace("_", "-").upper() if sku_match else None

        analysis_only_terms = (
            "只分析",
            "仅分析",
            "不创建",
            "不要创建",
            "无需创建",
            "不得创建",
            "不生成",
            "analysis only",
            "do not create",
            "without creating",
        )
        text_only_terms = ("建议文本", "审批建议文本", "补货建议文本", "text recommendation")
        create_terms = ("创建", "生成", "建立", "发起", "create", "draft")

        analysis_only = any(term in lower or term in prompt for term in analysis_only_terms)
        text_only = any(term in lower or term in prompt for term in text_only_terms)
        mentions_approval = "审批" in prompt or "approval" in lower or "oa" in lower
        mentions_replenishment = "补货" in prompt or "replenish" in lower
        approval_write_intent = (
            mentions_approval
            and mentions_replenishment
            and any(term in lower or term in prompt for term in create_terms)
            and not analysis_only
            and not text_only
        )

        return {
            "sku": sku,
            "analysis_only": analysis_only,
            "approval_write_intent": approval_write_intent,
            "knowledge_query": f"{sku or ''} 库存异常 补货 审批规则".strip(),
        }

    def create_plan(self, prompt: str, context: dict[str, Any] | None = None) -> list[PlanStep]:
        """Create a deterministic business tool plan for the task prompt."""
        intent = self.analyze_prompt(prompt)
        usage = self.llm.complete(prompt)
        if context is not None:
            context.update(intent)
            context["llm_usage"] = usage

        plan = [
            PlanStep(
                id="get_inventory",
                tool_name="erp.get_inventory",
                description="读取 ERP 库存数据。",
                input_template={"sku": "{sku}"},
            ),
            PlanStep(
                id="get_sales",
                tool_name="bi.get_sales",
                description="读取 BI 销售和预测数据。",
                input_template={"sku": "{sku}"},
            ),
            PlanStep(
                id="search_knowledge",
                tool_name="knowledge.search",
                description="检索库存和审批规则知识库。",
                input_template={
                    "query": "{knowledge_query}",
                    "user_permissions": "{user_permissions}",
                    "top_k": 3,
                },
            ),
            PlanStep(
                id="get_supplier_risk",
                tool_name="supplier.get_risk",
                description="查询供应商风险。",
                input_template={"supplier_id": "{supplier_id}"},
            ),
        ]
        permissions = set(context.get("user_permissions", [])) if context is not None else None
        if intent["approval_write_intent"] and (
            permissions is None or "oa:approval:write" in permissions
        ):
            plan.append(
                PlanStep(
                    id="create_approval_draft",
                    tool_name="oa.create_approval_draft",
                    description="按业务规则创建 OA 审批草稿。",
                    input_template={"approval_type": "inventory_replenishment"},
                )
            )
        return plan
