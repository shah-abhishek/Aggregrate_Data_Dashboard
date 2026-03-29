from types import SimpleNamespace
import sys

from app import google_search


def test_extract_json_array_handles_fenced_payload():
    raw = """```json
    [{"title":"A","snippet":"B","link":"https://example.com","published_date":"2026-03-09"}]
    ```"""

    rows = google_search._extract_json_array(raw)

    assert rows == [
        {
            "title": "A",
            "snippet": "B",
            "link": "https://example.com",
            "published_date": "2026-03-09",
        }
    ]


def test_search_web_prefers_anthropic_when_configured(monkeypatch):
    monkeypatch.setattr(
        google_search,
        "settings",
        SimpleNamespace(
            anthropic_api_key="test-key",
            allowed_domains=(),
        ),
    )

    calls: list[tuple[str, int, int | None]] = []

    def fake_anthropic(question: str, max_results: int = 3, recency_days: int | None = None):
        calls.append((question, max_results, recency_days))
        return [{"title": "Anthropic Hit", "snippet": "Fresh", "link": "https://example.com"}]

    monkeypatch.setattr(google_search, "_search_web_anthropic", fake_anthropic)

    result = google_search.search_web("latest dubai market", max_results=4, recency_days=7)

    assert calls == [("latest dubai market", 4, 7)]
    assert result[0]["title"] == "Anthropic Hit"


def test_search_web_returns_empty_without_anthropic_key(monkeypatch):
    monkeypatch.setattr(
        google_search,
        "settings",
        SimpleNamespace(
            anthropic_api_key="",
            anthropic_chat_model="claude-test",
            allowed_domains=(),
        ),
    )

    result = google_search.search_web("latest dubai market", max_results=2)

    assert result == []


def test_search_web_anthropic_parses_text_blocks(monkeypatch):
    monkeypatch.setattr(
        google_search,
        "settings",
        SimpleNamespace(
            anthropic_api_key="test-key",
            anthropic_chat_model="claude-test",
            allowed_domains=("example.com",),
        ),
    )

    payload = """```json
    [
      {"title":"Allowed","snippet":"Good","link":"https://example.com/news","published_date":"today"},
      {"title":"Blocked","snippet":"Nope","link":"https://blocked.com/news","published_date":"today"}
    ]
    ```"""

    class FakeMessages:
        def create(self, **kwargs):
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text=payload)]
            )

    class FakeClient:
        def __init__(self, api_key: str):
            self.messages = FakeMessages()

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=FakeClient))

    result = google_search._search_web_anthropic("dubai market", max_results=3, recency_days=3)

    assert result == [
        {
            "title": "Allowed",
            "snippet": "Good",
            "link": "https://example.com/news",
            "published_date": "today",
            "recency_days_hint": 3,
        }
    ]
