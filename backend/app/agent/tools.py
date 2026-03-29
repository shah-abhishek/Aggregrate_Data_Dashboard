"""
Agent tool definitions.

These are thin async wrappers that the LangGraph nodes call.
They do NOT use LangChain's @tool decorator so they remain
testable without a full LangChain setup.
"""
from __future__ import annotations

import ast
import logging
import operator
import re
from typing import Any

import asyncpg

from app.search import personalized_hybrid_search

logger = logging.getLogger("uvicorn.error")

# Allowed nodes for the safe expression evaluator
_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval(expr: str) -> float:
    """
    Evaluate a simple arithmetic expression without using eval().
    Only supports +, -, *, /, ** on numeric literals.
    Raises ValueError for anything else.
    """
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid expression: {exc}") from exc

    def _eval(node: ast.expr) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp):
            op_type = type(node.op)
            if op_type not in _SAFE_OPS:
                raise ValueError(f"Unsupported operator: {op_type.__name__}")
            return _SAFE_OPS[op_type](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp):
            op_type = type(node.op)
            if op_type not in _SAFE_OPS:
                raise ValueError(f"Unsupported unary operator: {op_type.__name__}")
            return _SAFE_OPS[op_type](_eval(node.operand))
        raise ValueError(f"Unsupported AST node: {type(node).__name__}")

    return _eval(tree)


async def semantic_search_tool(
    question: str,
    top_k: int,
    conn: asyncpg.Connection,
    profile: dict | None = None,
) -> tuple[list[dict], dict[str, float]]:
    """
    Wrap the existing personalized_hybrid_search to return
    (context_rows, timings_ms).
    """
    return await personalized_hybrid_search(conn, question, top_k, profile=profile)


async def sql_query_tool(
    sql: str,
    params: list[Any],
    conn: asyncpg.Connection,
    *,
    max_rows: int = 50,
) -> list[dict]:
    """
    Execute a pre-validated read-only SQL query and return rows as dicts.
    Only SELECT statements are allowed.
    """
    stripped = sql.strip().lstrip(";").strip()
    if not re.match(r"(?i)^select\b", stripped):
        raise ValueError("sql_query_tool only accepts SELECT statements.")
    rows = await conn.fetch(sql, *params)
    return [dict(r) for r in rows[:max_rows]]


def calculator_tool(expression: str) -> dict:
    """
    Safely evaluate an arithmetic expression and return the result.
    Returns {"result": float, "expression": str} or {"error": str}.
    """
    try:
        result = _safe_eval(expression)
        return {"result": result, "expression": expression}
    except (ValueError, ZeroDivisionError) as exc:
        return {"error": str(exc), "expression": expression}
