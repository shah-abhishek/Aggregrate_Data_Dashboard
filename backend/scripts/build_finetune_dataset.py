"""
build_finetune_dataset.py — Export conversations + web search context into
OpenAI-compatible JSONL for LLM fine-tuning.

Sources combined:
  1. chat_conversations + chat_messages  — real user↔agent turns
  2. agent_state_checkpoints.state_data  — per-turn: intent, context_rows,
     reasoning_trace (including web/DuckDuckGo search results)

Output (data/finetune/):
  train.jsonl  (80%)
  val.jsonl    (10%)
  test.jsonl   (10%)

Each line:
  {
    "messages": [
      {"role": "system",    "content": "..."},
      {"role": "user",      "content": "..."},
      {"role": "assistant", "content": "..."}
    ],
    "metadata": {
      "conversation_id": "...",
      "intent": "semantic|sql|calculator|unknown",
      "sources": ["Rent_Contracts.csv", "web:duckduckgo"],
      "has_web_search": true|false,
      "created_at": "..."
    }
  }

Usage:
  python scripts/build_finetune_dataset.py
  python scripts/build_finetune_dataset.py --dry-run
  python scripts/build_finetune_dataset.py --min-messages 4
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import asyncpg  # noqa: E402
from app.settings import settings  # noqa: E402


# --------------------------------------------------------------------------- #
# System prompt (mirrors what the live agent uses)                             #
# --------------------------------------------------------------------------- #

SYSTEM_PROMPT = (
    "You are an expert real-estate AI assistant for the Dubai property market. "
    "You answer questions using verified data from official Dubai sources "
    "(Dubai Land Department, Dubai Pulse, RERA) and live web search results. "
    "Always provide citations. Refuse to speculate beyond what the data shows. "
    "Protect user privacy at all times."
)

# --------------------------------------------------------------------------- #
# PII scrubber                                                                 #
# --------------------------------------------------------------------------- #

_PII_PATTERNS = [
    (re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+"), "[EMAIL]"),
    (re.compile(r"\+[0-9]{7,15}\b"), "[PHONE]"),
    (re.compile(r"\b(?:\+971|00971|0)?[5][0-9]{8}\b"), "[PHONE]"),
    (re.compile(r"\b0[0-9]{8,14}\b"), "[PHONE]"),
    (re.compile(r"\b\d{9,15}\b"), "[ID]"),
]


def scrub_pii(text: str) -> str:
    for pattern, replacement in _PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


# --------------------------------------------------------------------------- #
# State data parser                                                            #
# --------------------------------------------------------------------------- #

def _parse_state(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            return {}
    return {}


def _extract_web_sources(context_rows: list[dict]) -> list[str]:
    """Return a list of source labels from context_rows (web or file)."""
    sources = []
    for row in context_rows:
        key = row.get("source_object_key") or ""
        meta = row.get("metadata") or {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except Exception:
                meta = {}
        link = meta.get("link") or meta.get("url") or ""
        if link:
            sources.append(f"web:{link[:80]}")
        elif key:
            sources.append(key)
    return list(dict.fromkeys(sources))  # deduplicate preserving order


def _build_web_context_block(context_rows: list[dict]) -> str:
    """
    Build a compact human-readable block of context (both local CSV rows
    and web search snippets) to embed in the system prompt for fine-tuning.
    Helps the fine-tuned model learn the citation style.
    """
    lines = []
    for i, row in enumerate(context_rows[:10], start=1):
        content = (row.get("content") or "").strip()[:400]
        key = row.get("source_object_key") or ""
        meta = row.get("metadata") or {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except Exception:
                meta = {}
        link = meta.get("link") or meta.get("url") or ""
        source_label = link if link else key
        if content:
            lines.append(f"[Source {i}] ({source_label}): {content}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# DB queries                                                                   #
# --------------------------------------------------------------------------- #

async def fetch_checkpoints_by_conv(conn: asyncpg.Connection) -> dict[str, dict]:
    """Map conversation_id → latest checkpoint state_data."""
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (conversation_id)
            conversation_id,
            state_data
        FROM agent_state_checkpoints
        WHERE conversation_id IS NOT NULL
        ORDER BY conversation_id, created_at DESC
        """
    )
    result: dict[str, dict] = {}
    for row in rows:
        cid = str(row["conversation_id"])
        result[cid] = _parse_state(row["state_data"])
    return result


async def fetch_consented_user_ids(conn: asyncpg.Connection) -> set[str]:
    """Return user IDs who opted in to anonymized training."""
    rows = await conn.fetch(
        """
        SELECT user_id::text
        FROM user_profiles
        WHERE consent_anonymized_training = TRUE
          AND consented_at IS NOT NULL
        """
    )
    return {row["user_id"] for row in rows}


async def fetch_conversations(
    conn: asyncpg.Connection,
    min_messages: int,
    consented_user_ids: set[str] | None = None,
) -> list[dict]:
    if consented_user_ids is not None and not consented_user_ids:
        return []  # no consented users → no data

    if consented_user_ids is not None:
        conv_rows = await conn.fetch(
            """
            SELECT id, created_at FROM chat_conversations
            WHERE user_id = ANY($1::uuid[])
            ORDER BY created_at ASC
            """,
            list(consented_user_ids),
        )
    else:
        conv_rows = await conn.fetch(
            "SELECT id, created_at FROM chat_conversations ORDER BY created_at ASC"
        )
    conversations = []
    for conv in conv_rows:
        cid = conv["id"]
        msgs = await conn.fetch(
            "SELECT role, content, created_at "
            "FROM chat_messages WHERE conversation_id=$1 "
            "ORDER BY created_at ASC, id ASC",
            cid,
        )
        messages = [{"role": r["role"], "content": r["content"] or ""} for r in msgs]
        if len(messages) >= min_messages:
            conversations.append({
                "conversation_id": str(cid),
                "messages": messages,
                "created_at": conv["created_at"].isoformat() if conv["created_at"] else None,
            })
    return conversations


# --------------------------------------------------------------------------- #
# Record builder                                                               #
# --------------------------------------------------------------------------- #

def build_records(
    conv: dict,
    checkpoints: dict[str, dict],
) -> list[dict]:
    """
    Build one fine-tuning record per (user, assistant) turn pair.
    If a checkpoint exists for this conversation, inject the context_rows
    (including web search snippets) into the system prompt so the LLM learns
    to answer with proper citations.
    """
    messages = conv["messages"]
    conv_id  = conv["conversation_id"]
    state    = checkpoints.get(conv_id, {})

    intent        = state.get("intent") or "unknown"
    context_rows  = state.get("context_rows") or []
    sources       = _extract_web_sources(context_rows)
    has_web       = any(s.startswith("web:") for s in sources)
    context_block = _build_web_context_block(context_rows)

    # Build system prompt — richer when we have checkpoint context
    if context_block:
        system_content = (
            f"{SYSTEM_PROMPT}\n\n"
            f"Evidence available for this query:\n{context_block}"
        )
    else:
        system_content = SYSTEM_PROMPT

    # Group (user, assistant) pairs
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

    if not pairs:
        return []

    records = []
    for user_text, asst_text in pairs:
        record = {
            "messages": [
                {"role": "system",    "content": system_content},
                {"role": "user",      "content": user_text},
                {"role": "assistant", "content": asst_text},
            ],
            "metadata": {
                "conversation_id": conv_id,
                "intent":          intent,
                "sources":         sources,
                "has_web_search":  has_web,
                "created_at":      conv.get("created_at"),
            },
        }
        records.append(record)
    return records


# --------------------------------------------------------------------------- #
# Split & write                                                                #
# --------------------------------------------------------------------------- #

def split_records(
    records: list[dict],
    train_frac: float = 0.8,
    val_frac: float   = 0.1,
) -> tuple[list[dict], list[dict], list[dict]]:
    n = len(records)
    t = math.floor(n * train_frac)
    v = t + math.floor(n * val_frac)
    return records[:t], records[t:v], records[v:]


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- #
# Main                                                                         #
# --------------------------------------------------------------------------- #

async def run(args: argparse.Namespace) -> None:
    print(f"\nConnecting to: {settings.postgres_dsn[:45]}…")
    try:
        conn: asyncpg.Connection = await asyncpg.connect(settings.postgres_dsn)
    except Exception as exc:
        print(f"ERROR: Cannot connect to DB — {exc}")
        sys.exit(1)

    try:
        consented_ids: set[str] | None = None
        if not args.skip_consent:
            print("Checking user consent (consent_anonymized_training)…")
            consented_ids = await fetch_consented_user_ids(conn)
            print(f"  {len(consented_ids)} users opted in.")
            if not consented_ids:
                print("  No consented users — use --skip-consent to export all (non-production use only).")
        else:
            print("⚠ Consent check SKIPPED (--skip-consent). Not for production use.")

        print("Fetching conversations…")
        conversations = await fetch_conversations(conn, args.min_messages, consented_ids)
        print(f"  {len(conversations)} conversations with ≥ {args.min_messages} messages.")

        print("Fetching agent state checkpoints (context + web search)…")
        checkpoints = await fetch_checkpoints_by_conv(conn)
        print(f"  {len(checkpoints)} checkpoints found.")
    finally:
        await conn.close()

    # Build records
    all_records: list[dict] = []
    skipped = 0
    web_enriched = 0
    for conv in conversations:
        recs = build_records(conv, checkpoints)
        if recs:
            all_records.extend(recs)
            if any(r["metadata"]["has_web_search"] for r in recs):
                web_enriched += len(recs)
        else:
            skipped += 1

    print(f"\n{'─'*50}")
    print(f"Records built         : {len(all_records)}")
    print(f"  With web search ctx : {web_enriched}")
    print(f"  Local data only     : {len(all_records) - web_enriched}")
    print(f"Conversations skipped : {skipped}  (no valid user/assistant pairs)")

    if not all_records:
        print("\nNo records to export.")
        return

    train, val, test = split_records(all_records, args.train_frac, args.val_frac)
    print(f"\nSplit:")
    print(f"  train.jsonl : {len(train)} records  ({args.train_frac*100:.0f}%)")
    print(f"  val.jsonl   : {len(val)} records  ({args.val_frac*100:.0f}%)")
    print(f"  test.jsonl  : {len(test)} records  ({(1-args.train_frac-args.val_frac)*100:.0f}%)")

    if args.dry_run:
        print("\nDRY RUN — no files written. Sample record:")
        sample = all_records[0]
        # Show compact view
        print(f"  intent        : {sample['metadata']['intent']}")
        print(f"  has_web       : {sample['metadata']['has_web_search']}")
        print(f"  sources       : {sample['metadata']['sources']}")
        print(f"  user msg      : {sample['messages'][1]['content'][:120]}")
        print(f"  assistant msg : {sample['messages'][2]['content'][:120]}")
        sys.content = sample["messages"][0]["content"]
        print(f"  system prompt : {sample['messages'][0]['content'][:200]}…")
        return

    out = Path(args.output_dir)
    write_jsonl(out / "train.jsonl", train)
    write_jsonl(out / "val.jsonl",   val)
    write_jsonl(out / "test.jsonl",  test)

    print(f"\nFiles written to: {out.resolve()}")
    print("  ✓ train.jsonl")
    print("  ✓ val.jsonl")
    print("  ✓ test.jsonl")

    # Intent breakdown
    from collections import Counter
    intent_counts = Counter(r["metadata"]["intent"] for r in all_records)
    print(f"\nIntent breakdown:")
    for intent, cnt in intent_counts.most_common():
        print(f"  {intent:<12} : {cnt} records")

    print("\n" + "─"*50)
    print("Next steps to fine-tune:")
    print("  1. Upload train.jsonl + val.jsonl to your LLM provider:")
    print("       openai api fine_tuning.jobs.create \\")
    print("         --training-file data/finetune/train.jsonl \\")
    print("         --validation-file data/finetune/val.jsonl \\")
    print("         --model gpt-4o-mini")
    print("  2. Once job succeeds, get your model ID (ft:gpt-4o-mini:...)")
    print("  3. Set in .env:  OLLAMA_CHAT_MODEL=<your-fine-tuned-model-id>")
    print("  4. Restart the server — done!")


# --------------------------------------------------------------------------- #
# CLI                                                                          #
# --------------------------------------------------------------------------- #

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="build_finetune_dataset",
        description=(
            "Export agent conversations + web search context → OpenAI JSONL.\n"
            "Captures both local CSV data citations and DuckDuckGo web results."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="Show stats + sample, do NOT write files.")
    parser.add_argument("--min-messages", type=int, default=2, metavar="N",
                        help="Min total messages per conversation (default: 2).")
    parser.add_argument("--train-frac", type=float, default=0.8, metavar="F",
                        help="Train split fraction (default: 0.8).")
    parser.add_argument("--val-frac", type=float, default=0.1, metavar="F",
                        help="Val split fraction (default: 0.1).")
    parser.add_argument("--output-dir", default=str(ROOT / "data" / "finetune"), metavar="DIR",
                        help="Output directory (default: data/finetune/).")
    parser.add_argument("--skip-consent", action="store_true",
                        help="Skip consent check (use ALL conversations). For dev/testing only.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.train_frac + args.val_frac >= 1.0:
        print("Error: --train-frac + --val-frac must be less than 1.0")
        sys.exit(1)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
