"""
Offline training pipeline — consent-aware export of anonymized training data.

Produces three dataset types:
  1. finetune      — OpenAI-compatible JSONL for LLM fine-tuning
  2. intent_classifier — (question, intent) pairs for training intent classifiers
  3. reranker      — (query, positive_doc, negative_doc) triples from feedback

All exports enforce:
  - consent_anonymized_training = TRUE on user_profiles
  - PII scrubbing (emails, phones, IDs)
  - Separation from production data
"""
from __future__ import annotations

import json
import logging
import math
import re
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import asyncpg

from app.settings import settings

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# PII scrubber (mirrors build_finetune_dataset.py)                            #
# --------------------------------------------------------------------------- #

_PII_PATTERNS = [
    (re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+"), "[EMAIL]"),
    (re.compile(r"\+[0-9]{7,15}\b"), "[PHONE]"),
    (re.compile(r"\b(?:\+971|00971|0)?[5][0-9]{8}\b"), "[PHONE]"),
    (re.compile(r"\b0[0-9]{8,14}\b"), "[PHONE]"),
    (re.compile(r"\b\d{9,15}\b"), "[ID]"),
    # Emirates ID pattern: 784-XXXX-XXXXXXX-X
    (re.compile(r"\b784[-\s]?\d{4}[-\s]?\d{7}[-\s]?\d\b"), "[EMIRATES_ID]"),
]


def scrub_pii(text: str) -> str:
    for pattern, replacement in _PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


# --------------------------------------------------------------------------- #
# DB helpers                                                                   #
# --------------------------------------------------------------------------- #

async def _get_consented_user_ids(conn: asyncpg.Connection) -> set[str]:
    """Return user IDs who have opted in to anonymized training."""
    rows = await conn.fetch(
        """
        SELECT user_id::text
        FROM user_profiles
        WHERE consent_anonymized_training = TRUE
          AND consented_at IS NOT NULL
        """
    )
    return {row["user_id"] for row in rows}


async def _fetch_conversations_for_users(
    conn: asyncpg.Connection,
    user_ids: set[str],
    min_messages: int,
) -> list[dict]:
    """Fetch conversations belonging to consented users with enough messages."""
    if not user_ids:
        return []
    rows = await conn.fetch(
        """
        SELECT c.id, c.user_id, c.created_at,
               COUNT(m.id) AS msg_count
        FROM chat_conversations c
        JOIN chat_messages m ON m.conversation_id = c.id
        WHERE c.user_id = ANY($1::uuid[])
        GROUP BY c.id
        HAVING COUNT(m.id) >= $2
        ORDER BY c.created_at ASC
        """,
        list(user_ids),
        min_messages,
    )
    return [dict(r) for r in rows]


async def _fetch_messages(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
) -> list[dict]:
    rows = await conn.fetch(
        """
        SELECT role, content, created_at
        FROM chat_messages
        WHERE conversation_id = $1
        ORDER BY created_at ASC, id ASC
        """,
        conversation_id,
    )
    return [{"role": r["role"], "content": r["content"] or ""} for r in rows]


async def _fetch_checkpoints_by_conv(conn: asyncpg.Connection) -> dict[str, dict]:
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (conversation_id)
            conversation_id, state_data
        FROM agent_state_checkpoints
        WHERE conversation_id IS NOT NULL
        ORDER BY conversation_id, created_at DESC
        """
    )
    result: dict[str, dict] = {}
    for row in rows:
        cid = str(row["conversation_id"])
        raw = row["state_data"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                raw = {}
        result[cid] = raw if isinstance(raw, dict) else {}
    return result


async def _fetch_feedback_for_conversations(
    conn: asyncpg.Connection,
    conversation_ids: list[str],
) -> dict[str, list[dict]]:
    """Map conversation_id -> list of feedback entries."""
    if not conversation_ids:
        return {}
    rows = await conn.fetch(
        """
        SELECT conversation_id::text, message_id, rating, reason
        FROM user_feedback
        WHERE conversation_id = ANY($1::uuid[])
        ORDER BY conversation_id, created_at ASC
        """,
        conversation_ids,
    )
    result: dict[str, list[dict]] = {}
    for row in rows:
        cid = row["conversation_id"]
        result.setdefault(cid, []).append({
            "message_id": row["message_id"],
            "rating": row["rating"],
            "reason": row["reason"],
        })
    return result


# --------------------------------------------------------------------------- #
# Dataset tracking                                                             #
# --------------------------------------------------------------------------- #

async def _create_dataset_record(
    conn: asyncpg.Connection,
    name: str,
    dataset_type: str,
    config: dict,
) -> str:
    dataset_id = str(uuid.uuid4())
    await conn.execute(
        """
        INSERT INTO training_datasets (id, name, status, dataset_type, config)
        VALUES ($1, $2, 'running', $3, $4::jsonb)
        """,
        dataset_id,
        name,
        dataset_type,
        json.dumps(config),
    )
    return dataset_id


async def _log(conn: asyncpg.Connection, dataset_id: str, level: str, message: str) -> None:
    await conn.execute(
        "INSERT INTO training_logs (dataset_id, level, message) VALUES ($1, $2, $3)",
        dataset_id,
        level,
        message,
    )


async def _complete_dataset(
    conn: asyncpg.Connection,
    dataset_id: str,
    *,
    record_count: int,
    consented_users: int,
    intent_distribution: dict,
    feedback_summary: dict,
    output_path: str,
) -> None:
    await conn.execute(
        """
        UPDATE training_datasets
        SET status = 'completed',
            record_count = $2,
            consented_users = $3,
            intent_distribution = $4::jsonb,
            feedback_summary = $5::jsonb,
            output_path = $6,
            completed_at = now()
        WHERE id = $1
        """,
        dataset_id,
        record_count,
        consented_users,
        json.dumps(intent_distribution),
        json.dumps(feedback_summary),
        output_path,
    )


async def _fail_dataset(conn: asyncpg.Connection, dataset_id: str, error: str) -> None:
    await conn.execute(
        "UPDATE training_datasets SET status = 'failed', error = $2 WHERE id = $1",
        dataset_id,
        error[:2000],
    )


# --------------------------------------------------------------------------- #
# Context helpers                                                              #
# --------------------------------------------------------------------------- #

def _extract_sources(context_rows: list[dict]) -> list[str]:
    sources: list[str] = []
    for row in context_rows:
        key = row.get("source_object_key") or ""
        meta = row.get("metadata") or {}
        if isinstance(meta, str):
            try:
                parsed = json.loads(meta)
                meta = parsed if isinstance(parsed, dict) else {}
            except Exception:
                meta = {}
        link = meta.get("link") or meta.get("url") or ""
        if link:
            sources.append(f"web:{link[:80]}")
        elif key:
            sources.append(key)
    return list(dict.fromkeys(sources))


def _build_context_block(context_rows: list[dict]) -> str:
    lines = []
    for i, row in enumerate(context_rows[:10], start=1):
        content = (row.get("content") or "").strip()[:400]
        key = row.get("source_object_key") or ""
        meta = row.get("metadata") or {}
        if isinstance(meta, str):
            try:
                parsed = json.loads(meta)
                meta = parsed if isinstance(parsed, dict) else {}
            except Exception:
                meta = {}
        link = meta.get("link") or meta.get("url") or ""
        source_label = link if link else key
        if content:
            lines.append(f"[Source {i}] ({source_label}): {content}")
    return "\n".join(lines)


SYSTEM_PROMPT = (
    "You are an expert real-estate AI assistant for the Dubai property market. "
    "You answer questions using verified data from official Dubai sources "
    "(Dubai Land Department, Dubai Pulse, RERA) and live web search results. "
    "Always provide citations. Refuse to speculate beyond what the data shows. "
    "Protect user privacy at all times."
)


# --------------------------------------------------------------------------- #
# Record builders                                                              #
# --------------------------------------------------------------------------- #

def build_finetune_records(
    messages: list[dict],
    conv_id: str,
    state: dict,
    feedback: list[dict] | None = None,
) -> list[dict]:
    """Build OpenAI-compatible fine-tuning records from a conversation."""
    intent = state.get("intent") or "unknown"
    context_rows = state.get("context_rows") or []
    sources = _extract_sources(context_rows)
    has_web = any(s.startswith("web:") for s in sources)
    context_block = _build_context_block(context_rows)

    if context_block:
        system_content = f"{SYSTEM_PROMPT}\n\nEvidence available for this query:\n{context_block}"
    else:
        system_content = SYSTEM_PROMPT

    # Build (user, assistant) pairs
    pairs: list[tuple[str, str]] = []
    i = 0
    while i < len(messages) - 1:
        if messages[i]["role"] == "user" and messages[i + 1]["role"] == "assistant":
            u = scrub_pii(messages[i]["content"].strip())
            a = scrub_pii(messages[i + 1]["content"].strip())
            if u and a:
                pairs.append((u, a))
            i += 2
        else:
            i += 1

    # Determine feedback signal
    fb_signal = "none"
    if feedback:
        up = sum(1 for f in feedback if f["rating"] == "thumbs_up")
        down = sum(1 for f in feedback if f["rating"] == "thumbs_down")
        if up > down:
            fb_signal = "positive"
        elif down > up:
            fb_signal = "negative"
        else:
            fb_signal = "mixed"

    records = []
    for user_text, asst_text in pairs:
        records.append({
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": asst_text},
            ],
            "metadata": {
                "conversation_id": conv_id,
                "intent": intent,
                "sources": sources,
                "has_web_search": has_web,
                "feedback_signal": fb_signal,
            },
        })
    return records


def build_intent_records(
    messages: list[dict],
    conv_id: str,
    state: dict,
) -> list[dict]:
    """Build (question, intent) pairs for training intent classifiers."""
    intent = state.get("intent") or "unknown"
    if intent == "unknown":
        return []
    records = []
    for msg in messages:
        if msg["role"] == "user":
            q = scrub_pii(msg["content"].strip())
            if q:
                records.append({
                    "text": q,
                    "label": intent,
                    "metadata": {"conversation_id": conv_id},
                })
    return records


def build_reranker_records(
    messages: list[dict],
    conv_id: str,
    state: dict,
    feedback: list[dict] | None = None,
) -> list[dict]:
    """Build (query, positive_doc, negative_doc) triples for reranker training.

    Only generates records for conversations with positive feedback so we know
    the retrieved context was actually useful.
    """
    if not feedback or not any(f["rating"] == "thumbs_up" for f in feedback):
        return []
    context_rows = state.get("context_rows") or []
    if len(context_rows) < 2:
        return []

    records = []
    for msg in messages:
        if msg["role"] != "user":
            continue
        q = scrub_pii(msg["content"].strip())
        if not q:
            continue
        # Use top-ranked context as positive, bottom-ranked as negative
        positive = (context_rows[0].get("content") or "").strip()[:500]
        negative = (context_rows[-1].get("content") or "").strip()[:500]
        if positive and negative and positive != negative:
            records.append({
                "query": q,
                "positive": scrub_pii(positive),
                "negative": scrub_pii(negative),
                "metadata": {"conversation_id": conv_id},
            })
    return records


# --------------------------------------------------------------------------- #
# Split & write                                                                #
# --------------------------------------------------------------------------- #

def _split_records(
    records: list[dict],
    train_frac: float,
    val_frac: float,
) -> tuple[list[dict], list[dict], list[dict]]:
    n = len(records)
    t = math.floor(n * train_frac)
    v = t + math.floor(n * val_frac)
    return records[:t], records[t:v], records[v:]


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- #
# Main pipeline — called as ARQ background job                                #
# --------------------------------------------------------------------------- #

async def export_training_dataset(
    ctx: dict,
    dataset_type: str = "finetune",
    name: str | None = None,
) -> dict:
    """Export a consent-filtered, anonymized training dataset.

    Args:
        ctx: ARQ worker context (unused).
        dataset_type: One of 'finetune', 'intent_classifier', 'reranker'.
        name: Optional dataset name (auto-generated if None).
    """
    _ = ctx
    if name is None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        name = f"{dataset_type}_{ts}"

    conn = await asyncpg.connect(settings.postgres_dsn)
    try:
        dataset_id = await _create_dataset_record(conn, name, dataset_type, {
            "min_messages": settings.training_min_messages,
            "train_frac": settings.training_train_frac,
            "val_frac": settings.training_val_frac,
        })
        await _log(conn, dataset_id, "info", f"Starting {dataset_type} export: {name}")

        # Step 1: Get consented users
        consented_ids = await _get_consented_user_ids(conn)
        await _log(conn, dataset_id, "info", f"Consented users: {len(consented_ids)}")

        if not consented_ids:
            await _log(conn, dataset_id, "warn", "No consented users found — empty dataset")
            await _complete_dataset(
                conn, dataset_id,
                record_count=0,
                consented_users=0,
                intent_distribution={},
                feedback_summary={},
                output_path="",
            )
            return {"dataset_id": dataset_id, "status": "completed", "record_count": 0}

        # Step 2: Fetch conversations
        conversations = await _fetch_conversations_for_users(
            conn, consented_ids, settings.training_min_messages,
        )
        await _log(conn, dataset_id, "info", f"Eligible conversations: {len(conversations)}")

        # Step 3: Fetch checkpoints and feedback
        checkpoints = await _fetch_checkpoints_by_conv(conn)
        conv_ids = [str(c["id"]) for c in conversations]
        feedback_map = await _fetch_feedback_for_conversations(conn, conv_ids)

        # Step 4: Build records
        all_records: list[dict] = []
        intent_counter: Counter = Counter()
        fb_counter = Counter({"thumbs_up": 0, "thumbs_down": 0})

        for conv in conversations:
            cid = str(conv["id"])
            msgs = await _fetch_messages(conn, conv["id"])
            state = checkpoints.get(cid, {})
            fb = feedback_map.get(cid, [])

            for f in fb:
                fb_counter[f["rating"]] += 1

            if dataset_type == "finetune":
                recs = build_finetune_records(msgs, cid, state, fb)
            elif dataset_type == "intent_classifier":
                recs = build_intent_records(msgs, cid, state)
            elif dataset_type == "reranker":
                recs = build_reranker_records(msgs, cid, state, fb)
            else:
                recs = []

            for rec in recs:
                intent = (
                    rec.get("metadata", {}).get("intent")
                    or rec.get("label")
                    or "unknown"
                )
                intent_counter[intent] += 1
            all_records.extend(recs)

        await _log(conn, dataset_id, "info", f"Total records built: {len(all_records)}")

        # Step 5: Split and write
        output_dir = Path(settings.training_output_dir) / name
        train, val, test = _split_records(
            all_records, settings.training_train_frac, settings.training_val_frac,
        )
        _write_jsonl(output_dir / "train.jsonl", train)
        _write_jsonl(output_dir / "val.jsonl", val)
        _write_jsonl(output_dir / "test.jsonl", test)

        await _log(
            conn, dataset_id, "info",
            f"Written: train={len(train)}, val={len(val)}, test={len(test)}",
        )

        # Step 6: Finalize
        await _complete_dataset(
            conn, dataset_id,
            record_count=len(all_records),
            consented_users=len(consented_ids),
            intent_distribution=dict(intent_counter),
            feedback_summary=dict(fb_counter),
            output_path=str(output_dir),
        )
        await _log(conn, dataset_id, "info", "Export completed successfully")

        return {
            "dataset_id": dataset_id,
            "status": "completed",
            "record_count": len(all_records),
            "consented_users": len(consented_ids),
            "intent_distribution": dict(intent_counter),
            "output_path": str(output_dir),
        }

    except Exception as exc:
        logger.exception("Training export failed: %s", exc)
        try:
            await _fail_dataset(conn, dataset_id, str(exc))
            await _log(conn, dataset_id, "error", f"Export failed: {exc}")
        except Exception:
            pass
        raise
    finally:
        await conn.close()
