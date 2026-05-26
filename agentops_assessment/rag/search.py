from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from agentops_assessment.backend import database


def tokenize(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9-]+|[\u4e00-\u9fff]", text.lower())


def cosine_score(query_tokens: list[str], doc_tokens: list[str]) -> float:
    if not query_tokens or not doc_tokens:
        return 0.0
    q = Counter(query_tokens)
    d = Counter(doc_tokens)
    dot = sum(q[token] * d[token] for token in q.keys() & d.keys())
    q_norm = math.sqrt(sum(v * v for v in q.values()))
    d_norm = math.sqrt(sum(v * v for v in d.values()))
    if not q_norm or not d_norm:
        return 0.0
    return dot / (q_norm * d_norm)


class KnowledgeIndex:
    """轻量级本地检索索引。"""

    @staticmethod
    def _can_read(row, permissions: set[str]) -> bool:
        return row["permission"] == "knowledge:read" or row["permission"] in permissions

    @staticmethod
    def _citation(row) -> dict[str, str]:
        return {
            "doc_id": row["doc_id"],
            "title": row["title"],
            "source_path": row["source_path"],
            "chunk_id": row["id"],
        }

    @staticmethod
    def _build_answer(rows: list[Any]) -> str:
        if not rows:
            return "未在当前权限可见的知识库中找到相关规则。"

        doc_ids = {row["doc_id"] for row in rows}
        titles = []
        for row in rows:
            if row["title"] not in titles:
                titles.append(row["title"])

        parts: list[str] = []
        if "inventory_policy" in doc_ids or any("库存" in row["title"] for row in rows):
            parts.append("当前库存低于安全库存且未来 14 天预测需求高于可用库存时，应判定为补货风险。")
            parts.append("补货风险达到规则阈值时，应准备包含 SKU、仓库、库存缺口、预测需求和供应商风险的建议。")
        if "approval_policy" in doc_ids or any("审批" in row["title"] for row in rows):
            parts.append("创建 OA 审批草稿前必须具备审批写入权限；无权限用户只能生成分析结论。")
        if not parts:
            parts.append(f"根据可见知识库，已找到相关文档：{'、'.join(titles[:3])}。")
        return "".join(parts)

    def search(
        self,
        query: str,
        user_permissions: list[str],
        top_k: int = 3,
    ) -> dict[str, Any]:
        with database.connect() as conn:
            database.init_db(conn)
            rows = conn.execute(
                """
                SELECT id, doc_id, source_path, title, permission, content
                FROM knowledge_chunks
                """
            ).fetchall()

        permissions = set(user_permissions)
        filtered_doc_ids = sorted(
            {
                row["doc_id"]
                for row in rows
                if not self._can_read(row, permissions)
            }
        )
        query_tokens = tokenize(query)
        visible_rows = [row for row in rows if self._can_read(row, permissions)]
        scored_rows = sorted(
            visible_rows,
            key=lambda row: (
                -cosine_score(query_tokens, tokenize(f"{row['title']} {row['content']}")),
                row["title"],
                row["id"],
            ),
        )
        selected = scored_rows[:top_k]
        return {
            "answer": self._build_answer(selected),
            "citations": [self._citation(row) for row in selected],
            "filtered_doc_ids": filtered_doc_ids,
        }
