import pytest
from openai import APIConnectionError

from app import ollama
from app.settings import settings


class _FakeEmbeddings:
    def __init__(self):
        self.calls = 0

    def create(self, model, input):
        self.calls += 1
        if self.calls == 1:
            raise APIConnectionError(request=None)

        data = []
        for idx, _ in enumerate(input):
            data.append(type("Item", (), {"embedding": [float(idx), 1.0]}))
        return type("Resp", (), {"data": data})


class _FakeClient:
    def __init__(self):
        self.embeddings = _FakeEmbeddings()


def test_embed_texts_retries_then_succeeds(monkeypatch):
    fake_client = _FakeClient()
    monkeypatch.setattr(ollama, "_client", lambda: fake_client)
    monkeypatch.setattr(ollama.time, "sleep", lambda _: None)

    original = settings.embed_max_retries
    object.__setattr__(settings, "embed_max_retries", 3)
    try:
        embeddings = ollama.embed_texts(["a", "b"])
    finally:
        object.__setattr__(settings, "embed_max_retries", original)

    assert fake_client.embeddings.calls == 2
    assert embeddings == [[0.0, 1.0], [1.0, 1.0]]


def test_embed_texts_raises_after_max_retries(monkeypatch):
    class _AlwaysFail:
        def create(self, model, input):
            raise APIConnectionError(request=None)

    class _Client:
        embeddings = _AlwaysFail()

    monkeypatch.setattr(ollama, "_client", lambda: _Client())
    monkeypatch.setattr(ollama.time, "sleep", lambda _: None)

    original = settings.embed_max_retries
    object.__setattr__(settings, "embed_max_retries", 2)
    try:
        with pytest.raises(APIConnectionError):
            ollama.embed_texts(["a"])
    finally:
        object.__setattr__(settings, "embed_max_retries", original)


def test_parse_suggested_questions_handles_bullets_and_numbering():
    raw = """
    1. What are the top risk factors in this dataset
    - Which fields are missing and affect confidence?
    * Can you break this down by year?
    """
    out = ollama._parse_suggested_questions(raw, max_items=3)
    assert out == [
        "What are the top risk factors in this dataset?",
        "Which fields are missing and affect confidence?",
        "Can you break this down by year?",
    ]


def test_suggest_followup_questions_uses_chat_output(monkeypatch):
    class _FakeChatCompletions:
        def create(self, model, messages):
            content = "1. What changed after 2023?\n2. Which contracts are missing terms?"
            msg = type("Msg", (), {"content": content})
            choice = type("Choice", (), {"message": msg})
            return type("Resp", (), {"choices": [choice]})

    class _FakeChat:
        completions = _FakeChatCompletions()

    class _FakeClientWithChat:
        chat = _FakeChat()

    monkeypatch.setattr(ollama, "_client", lambda: _FakeClientWithChat())

    out = ollama.suggest_followup_questions(
        question="List traders issued after 2023.",
        answer="Found 12 traders in 2024 and 2025.",
        context_rows=[{"content": "Trader records include issue date and status."}],
        history=[],
        max_items=2,
    )
    assert out == [
        "What changed after 2023?",
        "Which contracts are missing terms?",
    ]
