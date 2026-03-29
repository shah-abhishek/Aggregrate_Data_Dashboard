# Training Your Agent (This Project)

This project currently uses an **agent workflow** (LangGraph + retrieval + tools), not model training.

## What You Can Train

1. **The LLM itself** (fine-tuning)
2. **The retrieval system** (embeddings/reranker/index tuning)
3. **Routing logic** (intent rules and thresholds)

For fastest impact, start with retrieval + prompt/routing improvements, then fine-tune only if needed.

## Current Architecture (Quick View)

- Graph orchestration: `app/agent/graph.py`
- Node logic: `app/agent/nodes.py`
- Tools: `app/agent/tools.py`
- Memory/checkpoints: `app/agent/memory_loader.py`

## Path A: Improve Without Model Fine-Tuning (Recommended First)

1. Create an evaluation set:
   - 100-300 real user questions
   - expected intent (`semantic`, `sql`, `calculator`)
   - expected answer rubric
2. Add automatic eval metrics:
   - retrieval hit@k
   - answer factuality/citation coverage
   - latency per node
3. Tune:
   - `top_k`, hybrid search weights, reranking strategy
   - intent rules in `route_intent`
   - answer style prompts and guardrails

This often gives major gains without any expensive training.

## Path B: Fine-Tune a Model

### Step 1: Build Training Data

Create JSONL records from production conversations and checkpoint traces.

Suggested schema:

```json
{"messages":[{"role":"system","content":"..."},{"role":"user","content":"..."},{"role":"assistant","content":"gold answer with citations"}],"metadata":{"intent":"semantic"}}
```

Rules:
- Remove PII
- Keep only high-quality answers
- Include citation style you want the model to learn
- Balance across intents/use-cases

### Step 2: Create Dataset Splits

- `train.jsonl` (80%)
- `val.jsonl` (10%)
- `test.jsonl` (10%)

### Step 3: Run Fine-Tuning Job

Use your chosen provider (OpenAI/others) to fine-tune a chat model with `train.jsonl` + `val.jsonl`.

### Step 4: Wire Fine-Tuned Model into App

Update your model configuration in the LLM wrapper used by `chat_with_cot_context` and related functions (`app/ollama.py` in this repo).

### Step 5: Re-Evaluate Before Release

Run your full eval suite on `test.jsonl` and compare against baseline:
- answer quality
- hallucination rate
- retrieval grounding
- cost and latency

Promote only if improved.

## Minimal Rollout Plan

1. Shadow mode (no user impact)
2. 5% traffic canary
3. 25% rollout
4. 100% rollout + monitor rollback thresholds

## Risks to Avoid

- Training on low-quality assistant outputs (model collapse)
- No held-out test set
- Mixing stale/incorrect ground truth
- Ignoring retrieval quality and trying to solve everything with fine-tuning

## Practical Next Step in This Repo

1. Add `scripts/build_finetune_dataset.py` to export JSONL from checkpoints/conversations
2. Add `tests/evals/test_agent_evals.py` for regression checks
3. Add env var for model id (e.g. `LLM_MODEL_ID`) and use it in `app/ollama.py`

---

If you want, I can create the dataset builder script next (`scripts/build_finetune_dataset.py`) and a starter eval test file.
