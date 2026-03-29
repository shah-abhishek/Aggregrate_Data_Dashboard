from __future__ import annotations

import pytest


def test_detect_chart_request_extracts_filters():
    from app.chat_widgets import detect_chart_request

    result = detect_chart_request(
        "Show me the office price trend for Business Bay over the last 6 months"
    )

    assert result == {
        "kind": "commercial_price_trend",
        "months": 6,
        "location": "Business Bay",
        "property_type": "office",
    }


def test_detect_chart_request_ignores_plain_qa():
    from app.chat_widgets import detect_chart_request

    assert detect_chart_request("What is the best area to invest in Dubai?") is None


def test_detect_chart_request_extracts_transactions_count_trend():
    from app.chat_widgets import detect_chart_request

    result = detect_chart_request(
        "Show me the transaction trend for Business Bay over the last 12 months"
    )

    assert result == {
        "kind": "commercial_transactions_count_trend",
        "months": 12,
        "location": "Business Bay",
        "property_type": None,
    }


def test_detect_chart_request_extracts_compare_trend():
    from app.chat_widgets import detect_chart_request

    result = detect_chart_request(
        "Compare Dubai Marina vs Business Bay apartment price trend over the last 12 months"
    )

    assert result == {
        "kind": "commercial_compare_trend",
        "metric": "avg_meter_sale_price_aed",
        "months": 12,
        "locations": ["Dubai Marina", "Business Bay"],
        "property_type": "apartment",
    }


def test_detect_chart_request_supports_years_and_demand_language():
    from app.chat_widgets import detect_chart_request

    result = detect_chart_request(
        "Show me the demand trend for Business Bay over the last 2 years"
    )

    assert result == {
        "kind": "commercial_transactions_count_trend",
        "months": 24,
        "location": "Business Bay",
        "property_type": None,
    }


def test_detect_chart_request_supports_three_way_compare():
    from app.chat_widgets import detect_chart_request

    result = detect_chart_request(
        "Compare Dubai Marina, Business Bay and Downtown Dubai sales trend over the last 12 months"
    )

    assert result == {
        "kind": "commercial_compare_trend",
        "metric": "transactions_count",
        "months": 12,
        "locations": ["Dubai Marina", "Business Bay", "Downtown Dubai"],
        "property_type": None,
    }


def test_detect_chart_request_normalizes_location_aliases():
    from app.chat_widgets import detect_chart_request

    result = detect_chart_request(
        "Show me a chart of the sales volume for warehouses in DIP vs Al Quoz during the last 36 months"
    )

    assert result == {
        "kind": "commercial_compare_trend",
        "metric": "transactions_count",
        "months": 36,
        "locations": ["Dubai Investment Park", "Al Quoz"],
        "property_type": "warehouse",
    }


@pytest.mark.asyncio
async def test_build_chat_widgets_returns_line_chart(monkeypatch):
    from app.chat_widgets import build_chat_widgets

    calls: list[dict] = []

    async def fake_fetch(conn, **kwargs):
        calls.append(kwargs)
        return {
            "months": 6,
            "source_object_key": "raw/Transactions.csv",
            "file_name_prefix": "Transactions",
            "property_type_filter": "office",
            "place_filter": None,
            "location_filter": "Business Bay",
            "points": [
                {
                    "month": "2025-10",
                    "avg_meter_sale_price_aed": 1234.0,
                    "transactions_count": 9,
                },
                {
                    "month": "2025-11",
                    "avg_meter_sale_price_aed": 1260.0,
                    "transactions_count": 11,
                },
            ],
        }

    monkeypatch.setattr("app.chat_widgets.fetch_commercial_transactions_price_trend", fake_fetch)

    widgets = await build_chat_widgets(
        object(),
        question="Show me the office price trend for Business Bay over the last 6 months",
    )

    assert len(widgets) == 1
    assert calls[0]["property_type"] == "office"
    assert calls[0]["location"] == "Business Bay"
    assert widgets[0]["type"] == "line_chart"
    assert widgets[0]["chart"] == "commercial_transactions_price_trend"
    assert widgets[0]["title"] == "Office Price Trend for Business Bay"
    assert widgets[0]["data"][0]["month"] == "2025-10"
    assert widgets[0]["meta"]["months"] == 6


@pytest.mark.asyncio
async def test_build_chat_widgets_allows_single_point(monkeypatch):
    from app.chat_widgets import build_chat_widgets

    async def fake_fetch(conn, **kwargs):
        return {
            "months": 6,
            "source_object_key": "raw/Transactions.csv",
            "file_name_prefix": "Transactions",
            "property_type_filter": "office",
            "place_filter": None,
            "location_filter": "Business Bay",
            "points": [
                {
                    "month": "2025-11",
                    "avg_meter_sale_price_aed": 1260.0,
                    "transactions_count": 1,
                }
            ],
        }

    monkeypatch.setattr("app.chat_widgets.fetch_commercial_transactions_price_trend", fake_fetch)

    widgets = await build_chat_widgets(
        object(),
        question="Show me the office price trend for Business Bay over the last 6 months",
    )

    assert len(widgets) == 1
    assert widgets[0]["meta"]["point_count"] == 1


@pytest.mark.asyncio
async def test_build_chat_widgets_returns_transactions_count_chart(monkeypatch):
    from app.chat_widgets import build_chat_widgets

    async def fake_fetch(conn, **kwargs):
        return {
            "months": 12,
            "source_object_key": "raw/Transactions.csv",
            "file_name_prefix": "Transactions",
            "property_type_filter": None,
            "place_filter": None,
            "location_filter": "Business Bay",
            "points": [
                {
                    "month": "2025-10",
                    "avg_meter_sale_price_aed": 1234.0,
                    "transactions_count": 9,
                },
                {
                    "month": "2025-11",
                    "avg_meter_sale_price_aed": 1260.0,
                    "transactions_count": 11,
                },
            ],
        }

    monkeypatch.setattr("app.chat_widgets.fetch_commercial_transactions_price_trend", fake_fetch)

    widgets = await build_chat_widgets(
        object(),
        question="Show me the transaction trend for Business Bay over the last 12 months",
    )

    assert len(widgets) == 1
    assert widgets[0]["chart"] == "commercial_transactions_count_trend"
    assert widgets[0]["series"] == [{"key": "transactions_count", "label": "Transactions"}]


@pytest.mark.asyncio
async def test_build_chat_widgets_returns_compare_chart(monkeypatch):
    from app.chat_widgets import build_chat_widgets

    async def fake_fetch(conn, **kwargs):
        location = kwargs.get("location")
        points = {
            "Dubai Marina": [
                {"month": "2025-10", "avg_meter_sale_price_aed": 1400.0, "transactions_count": 8},
                {"month": "2025-11", "avg_meter_sale_price_aed": 1420.0, "transactions_count": 10},
            ],
            "Business Bay": [
                {"month": "2025-10", "avg_meter_sale_price_aed": 1300.0, "transactions_count": 9},
                {"month": "2025-11", "avg_meter_sale_price_aed": 1315.0, "transactions_count": 12},
            ],
        }[location]
        return {
            "months": 12,
            "source_object_key": "raw/Transactions.csv",
            "file_name_prefix": "Transactions",
            "property_type_filter": "apartment",
            "place_filter": None,
            "location_filter": location,
            "points": points,
        }

    monkeypatch.setattr("app.chat_widgets.fetch_commercial_transactions_price_trend", fake_fetch)

    widgets = await build_chat_widgets(
        object(),
        question="Compare Dubai Marina vs Business Bay apartment price trend over the last 12 months",
    )

    assert len(widgets) == 1
    assert widgets[0]["chart"] == "commercial_transactions_compare_trend"
    assert widgets[0]["series"] == [
        {"key": "dubai_marina", "label": "Dubai Marina"},
        {"key": "business_bay", "label": "Business Bay"},
    ]
    assert widgets[0]["data"][0]["dubai_marina"] == 1400.0
    assert widgets[0]["data"][0]["business_bay"] == 1300.0


@pytest.mark.asyncio
async def test_build_chat_widgets_returns_three_way_compare_chart(monkeypatch):
    from app.chat_widgets import build_chat_widgets

    async def fake_fetch(conn, **kwargs):
        location = kwargs.get("location")
        points = {
            "Dubai Marina": [
                {"month": "2025-10", "avg_meter_sale_price_aed": 1400.0, "transactions_count": 8},
            ],
            "Business Bay": [
                {"month": "2025-10", "avg_meter_sale_price_aed": 1300.0, "transactions_count": 9},
            ],
            "Downtown Dubai": [
                {"month": "2025-10", "avg_meter_sale_price_aed": 1500.0, "transactions_count": 7},
            ],
        }[location]
        return {
            "months": 12,
            "source_object_key": "raw/Transactions.csv",
            "file_name_prefix": "Transactions",
            "property_type_filter": None,
            "place_filter": None,
            "location_filter": location,
            "points": points,
        }

    monkeypatch.setattr("app.chat_widgets.fetch_commercial_transactions_price_trend", fake_fetch)

    widgets = await build_chat_widgets(
        object(),
        question="Compare Dubai Marina, Business Bay and Downtown Dubai sales trend over the last 12 months",
    )

    assert len(widgets) == 1
    assert widgets[0]["chart"] == "commercial_transactions_compare_trend"
    assert widgets[0]["series"] == [
        {"key": "dubai_marina", "label": "Dubai Marina"},
        {"key": "business_bay", "label": "Business Bay"},
        {"key": "downtown_dubai", "label": "Downtown Dubai"},
    ]
    assert widgets[0]["data"][0]["downtown_dubai"] == 7
