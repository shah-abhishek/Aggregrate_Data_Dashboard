from __future__ import annotations

import json as _json
import re

from fastapi import HTTPException

from app.charts import (
    DEFAULT_TRANSACTIONS_PREFIX,
    fetch_commercial_transactions_price_trend,
    fetch_transactions_by_property_type,
    fetch_price_vs_size_for_chat,
)


_PRICE_WORDS = ("price", "prices", "pricing", "meter sale price", "price per sqm", "price per square meter")
_COUNT_WORDS = (
    "transaction count",
    "transaction",
    "transactions",
    "sales",
    "sales trend",
    "sales volume",
    "demand",
    "demand trend",
    "volume",
    "activity",
    "activity trend",
)
_TREND_WORDS = ("trend", "trends", "chart", "graph", "plot", "over time", "history", "historical")

_BAR_WORDS = (
    "bar chart", "bar graph", "bar plot", "column chart",
    "bar compare", "bar comparison",
)
_STACKED_WORDS = (
    "stacked", "stacked bar", "breakdown by type", "by property type",
    "property type breakdown", "by type", "type breakdown",
    "transaction breakdown", "type distribution", "breakdown of",
)
_AREA_WORDS = (
    "area chart", "area graph", "area plot", "filled chart", "filled area",
)
_GROUPED_LINE_WORDS = (
    "grouped line", "multi line", "multi-line", "multiple lines", "line group",
    "multiline", "multi line chart", "grouped line chart",
)
_SCATTER_WORDS = (
    "scatter chart", "scatter plot", "scatter graph",
    "price vs size", "size vs price", "price versus size",
    "price by size", "price per sqft scatter", "price against size",
)

# Signals that the user wants a chart built from data already shown in the conversation,
# rather than fetching new data from the database.
_HISTORY_CHART_SIGNALS = (
    "based on the above",
    "based on above",
    "from the above",
    "from above data",
    "the above data",
    "above data",
    "from that data",
    "from those results",
    "the data above",
    "that table",
    "those results",
    "the results above",
    "previous data",
    "data you showed",
    "data shown above",
    "chart from that",
    "chart those",
    "chart this data",
    "chart it",
    "chart them",
    "plot that",
    "plot those",
    "plot the above",
    "plot this data",
    "graph that",
    "graph those",
    "graph the above",
    "visualize that",
    "visualise that",
)
_CHART_VERBS = ("chart", "graph", "plot", "visualize", "visualise")

_ROI_WORDS = (
    "net roi", "gross roi", "net yield", "gross yield", "net return", "real roi",
    "actual roi", "true roi", "calculate roi", "roi calculator",
    "service charge", "service charges", "carrying cost", "carrying costs",
    "empower fee", "chiller fee", "chiller free",
    "real return", "actual return", "investment return",
    "roi after", "yield after", "roi breakdown", "cost breakdown",
    "compare roi", "roi comparison", "jlt vs jvc", "jvc vs jlt",
    "net rental yield", "gross rental yield",
)

_TRAKHEESI_WORDS = (
    "verify listing", "verify the listing", "check listing", "check the listing",
    "fake listing", "real listing", "is this listing", "legitimate listing",
    "trakheesi", "permit number", "rera permit", "listing permit",
    "is this agent", "verify agent", "check agent listing",
    "is this property real", "how do i know this listing",
    "confirm listing", "validate listing",
)
_MONTHS_PATTERN = re.compile(r"\b(?:last|past)\s+(\d{1,2})\s+months?\b", re.IGNORECASE)
_YEARS_PATTERN = re.compile(r"\b(?:last|past)\s+(\d{1,2})\s+years?\b", re.IGNORECASE)
_LOCATION_PATTERN = re.compile(
    r"\b(?:in|for|at|of)\s+([a-z][a-z0-9&,'/\-\s]{2,80}?)(?=\s+(?:over|during|across|within|last|past|this|price|prices|trend|trends|chart|graph|plot|history|historical|months?|years?|transactions?|sales|demand|activity)\b|[?.!,]|$)",
    re.IGNORECASE,
)
_TRIM_LOCATION_SUFFIXES = (
    " area",
    " district",
    " market",
)
_PROPERTY_TYPE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\boffices?\b", re.IGNORECASE), "office"),
    (re.compile(r"\bshops?\b", re.IGNORECASE), "shop"),
    (re.compile(r"\bretail\b", re.IGNORECASE), "retail"),
    (re.compile(r"\bwarehouses?\b", re.IGNORECASE), "warehouse"),
    (re.compile(r"\bcommercial\b", re.IGNORECASE), "commercial"),
    (re.compile(r"\bapartments?\b", re.IGNORECASE), "apartment"),
    (re.compile(r"\bvillas?\b", re.IGNORECASE), "villa"),
)
_LOCATION_ALIASES: dict[str, str] = {
    "dip": "Dubai Investment Park",
    "dubai investment park": "Dubai Investment Park",
    "jlt": "Jumeirah Lakes Towers",
    "jbr": "Jumeirah Beach Residence",
    "difc": "DIFC",
    "dwtc": "Dubai World Trade Centre",
    "bb": "Business Bay",
}
_COMPARE_PATTERN = re.compile(
    r"\bcompare\s+(.+?)\s+(?:vs|versus)\s+(.+?)(?=\s+(?:over|during|across|within|last|past|this|price|prices|trend|trends|chart|graph|plot|history|historical|months?|years?|transactions?)\b|[?.!,]|$)",
    re.IGNORECASE,
)
_VS_PATTERN = re.compile(
    r"\b([a-z][a-z0-9&,'/\-\s]{2,40}?)\s+(?:vs|versus)\s+([a-z][a-z0-9&,'/\-\s]{2,40}?)(?=\s+(?:over|during|across|within|last|past|this|price|prices|trend|trends|chart|graph|plot|history|historical|months?|years?|transactions?)\b|[?.!,]|$)",
    re.IGNORECASE,
)
_COMPARE_LIST_PATTERN = re.compile(
    r"\bcompare\s+(.+?)(?=\s+(?:over|during|across|within|last|past|this|price|prices|trend|trends|chart|graph|plot|history|historical|months?|years?|transactions?|sales|demand|activity)\b|[?.!,]|$)",
    re.IGNORECASE,
)


def _normalize_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip())


def _pretty_location_label(value: str) -> str:
    words = []
    for raw_word in _normalize_whitespace(value).split(" "):
        if not raw_word:
            continue
        if raw_word.isupper() and len(raw_word) <= 5:
            words.append(raw_word)
        else:
            words.append(raw_word[:1].upper() + raw_word[1:])
    return " ".join(words)


def _extract_months(question: str) -> int:
    match = _MONTHS_PATTERN.search(question or "")
    if match:
        try:
            return max(1, min(int(match.group(1)), 60))
        except ValueError:
            return 12
    years_match = _YEARS_PATTERN.search(question or "")
    if years_match:
        try:
            return max(1, min(int(years_match.group(1)) * 12, 60))
        except ValueError:
            return 12
    return 12


def _extract_location(question: str) -> str | None:
    match = _LOCATION_PATTERN.search(question or "")
    if not match:
        return None
    return _clean_location_candidate(match.group(1))


def _extract_property_type(question: str) -> str | None:
    for pattern, canonical in _PROPERTY_TYPE_PATTERNS:
        if pattern.search(question or ""):
            return canonical
    return None


def _clean_location_candidate(value: str) -> str | None:
    candidate = _normalize_whitespace(value).strip(" ,.-")
    candidate = re.sub(r"^(the)\s+", "", candidate, flags=re.IGNORECASE)
    for suffix in _TRIM_LOCATION_SUFFIXES:
        if candidate.lower().endswith(suffix):
            candidate = candidate[: -len(suffix)].strip()
    if len(candidate) < 3:
        return None
    alias = _LOCATION_ALIASES.get(candidate.lower())
    if alias:
        return alias
    return _pretty_location_label(candidate)


def _extract_compare_locations(question: str) -> list[str]:
    locations: list[str] = []
    match = _COMPARE_PATTERN.search(question or "") or _VS_PATTERN.search(question or "")
    if match:
        for raw_value in match.groups():
            location = _clean_location_candidate(raw_value)
            if location and location.lower() not in {item.lower() for item in locations}:
                locations.append(location)

    list_match = _COMPARE_LIST_PATTERN.search(question or "")
    if list_match:
        raw_segment = _normalize_whitespace(list_match.group(1))
        raw_parts = re.split(r"\s*(?:,| and | vs | versus )\s*", raw_segment, flags=re.IGNORECASE)
        for raw_value in raw_parts:
            location = _clean_location_candidate(raw_value)
            if location and location.lower() not in {item.lower() for item in locations}:
                locations.append(location)

    return locations[:3]


def detect_roi_widget(question: str) -> dict | None:
    """Return an roi_calculator widget dict if the user is asking about net ROI or carrying costs."""
    q = _normalize_whitespace((question or "").lower())
    if not q:
        return None
    if any(phrase in q for phrase in _ROI_WORDS):
        return {"type": "roi_calculator", "title": "Net ROI Calculator"}
    return None


def detect_trakheesi_widget(question: str) -> dict | None:
    """Return a trakheesi_verify widget dict if the user wants to verify a listing."""
    q = _normalize_whitespace((question or "").lower())
    if not q:
        return None
    if any(phrase in q for phrase in _TRAKHEESI_WORDS):
        return {
            "type": "trakheesi_verify",
            "title": "Verify Property Listing",
        }
    return None


def is_history_chart_request(question: str) -> bool:
    """Return True when the user wants a chart built from data already in the conversation.

    Examples: "create a line chart based on the above data", "plot those results",
    "graph that table", "chart this data".  When True, skip RAG retrieval and let
    the LLM reformat the conversation history instead.
    """
    q = _normalize_whitespace((question or "").lower())
    if not q:
        return False
    # Must contain at least one chart-type verb/word
    if not any(word in q for word in _CHART_VERBS):
        return False
    # Either an explicit history reference signal …
    if any(signal in q for signal in _HISTORY_CHART_SIGNALS):
        return True
    # … or a bare "create/make/draw a <chart-type> chart" with NO location/price/count
    # context (meaning the user has no new data in mind, they want to reuse prior data)
    bare_chart = re.search(
        r"\b(?:create|make|draw|build|show me a?)\s+(?:a\s+)?(?:line|bar|area|column|pie)\s+(?:chart|graph|plot)\b",
        q,
    )
    if bare_chart:
        has_price = any(w in q for w in _PRICE_WORDS)
        has_count = any(w in q for w in _COUNT_WORDS)
        has_location = bool(_LOCATION_PATTERN.search(q))
        if not has_price and not has_count and not has_location:
            return True
    return False


def detect_chart_request(question: str) -> dict | None:
    q = _normalize_whitespace((question or "").lower())
    if not q:
        return None

    has_price_signal = any(marker in q for marker in _PRICE_WORDS)
    has_count_signal = any(marker in q for marker in _COUNT_WORDS)
    has_trend_signal = any(marker in q for marker in _TREND_WORDS) or bool(_MONTHS_PATTERN.search(q))
    has_bar_signal = any(marker in q for marker in _BAR_WORDS)
    has_stacked_signal = any(marker in q for marker in _STACKED_WORDS)
    has_area_signal = any(marker in q for marker in _AREA_WORDS)
    has_grouped_line_signal = any(marker in q for marker in _GROUPED_LINE_WORDS)
    has_scatter_signal = any(marker in q for marker in _SCATTER_WORDS)
    compare_locations = _extract_compare_locations(question)

    # --- Scatter chart: price vs size ---
    if has_scatter_signal:
        return {
            "kind": "scatter_price_vs_size",
            "months": _extract_months(question),
            "location": _extract_location(question),
            "property_type": _extract_property_type(question),
        }

    # --- Grouped line: explicit multi-line compare request ---
    if has_grouped_line_signal and compare_locations:
        return {
            "kind": "grouped_line_compare",
            "metric": "transactions_count" if has_count_signal and not has_price_signal else "avg_meter_sale_price_aed",
            "months": _extract_months(question),
            "locations": compare_locations,
            "property_type": _extract_property_type(question),
        }

    # --- Stacked bar: breakdown by property type ---
    if has_stacked_signal:
        return {
            "kind": "stacked_by_type",
            "months": _extract_months(question),
            "location": _extract_location(question),
        }

    # --- Grouped bar: compare locations as side-by-side bars ---
    if compare_locations and has_bar_signal and (has_price_signal or has_count_signal or has_trend_signal):
        return {
            "kind": "grouped_bar_compare",
            "metric": "transactions_count" if has_count_signal and not has_price_signal else "avg_meter_sale_price_aed",
            "months": _extract_months(question),
            "locations": compare_locations,
            "property_type": _extract_property_type(question),
        }

    # --- Area compare: compare locations as filled areas ---
    if compare_locations and has_area_signal and (has_price_signal or has_count_signal or has_trend_signal):
        return {
            "kind": "area_compare",
            "metric": "transactions_count" if has_count_signal and not has_price_signal else "avg_meter_sale_price_aed",
            "months": _extract_months(question),
            "locations": compare_locations,
            "property_type": _extract_property_type(question),
        }

    # --- Area single-series trend ---
    if has_area_signal and has_trend_signal:
        return {
            "kind": "area_trend",
            "metric": "transactions_count" if has_count_signal and not has_price_signal else "avg_meter_sale_price_aed",
            "months": _extract_months(question),
            "location": _extract_location(question),
            "property_type": _extract_property_type(question),
        }

    # --- Existing: compare locations as line chart ---
    if compare_locations and has_trend_signal and (has_price_signal or has_count_signal):
        return {
            "kind": "commercial_compare_trend",
            "metric": "transactions_count" if has_count_signal and not has_price_signal else "avg_meter_sale_price_aed",
            "months": _extract_months(question),
            "locations": compare_locations,
            "property_type": _extract_property_type(question),
        }

    if not has_trend_signal:
        return None

    if has_count_signal:
        return {
            "kind": "commercial_transactions_count_trend",
            "months": _extract_months(question),
            "location": _extract_location(question),
            "property_type": _extract_property_type(question),
        }

    if not has_price_signal:
        return None

    return {
        "kind": "commercial_price_trend",
        "months": _extract_months(question),
        "location": _extract_location(question),
        "property_type": _extract_property_type(question),
    }


def _build_price_trend_title(location: str | None, property_type: str | None) -> str:
    subject_parts = []
    if property_type:
        subject_parts.append(property_type.title())
    subject_parts.append("Price Trend")
    title = " ".join(subject_parts)
    if location:
        title = f"{title} for {location}"
    return title


def _build_transactions_count_title(location: str | None, property_type: str | None) -> str:
    subject_parts = []
    if property_type:
        subject_parts.append(property_type.title())
    subject_parts.append("Transaction Count Trend")
    title = " ".join(subject_parts)
    if location:
        title = f"{title} for {location}"
    return title


def _build_compare_title(locations: list[str], metric: str, property_type: str | None) -> str:
    metric_label = "Price Trend" if metric == "avg_meter_sale_price_aed" else "Transaction Count Trend"
    scope = " vs ".join(locations)
    if property_type:
        return f"{property_type.title()} {metric_label}: {scope}"
    return f"{metric_label}: {scope}"


async def _fetch_trend_payload(
    conn,
    *,
    source_object_key: str | None,
    file_name_prefix: str | None,
    property_type: str | None,
    location: str | None,
    months: int,
) -> dict | None:
    try:
        payload = await fetch_commercial_transactions_price_trend(
            conn,
            source_object_key=source_object_key,
            file_name_prefix=file_name_prefix,
            property_type=property_type,
            location=location,
            months=months,
        )
        if not payload.get("points") and location:
            payload = await fetch_commercial_transactions_price_trend(
                conn,
                source_object_key=source_object_key,
                file_name_prefix=file_name_prefix,
                property_type=property_type,
                place=location,
                months=months,
            )
        return payload
    except HTTPException:
        return None


def _slugify_series_key(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or "series"


def _merge_compare_series(payloads: list[tuple[str, dict]], metric: str) -> list[dict]:
    merged: dict[str, dict] = {}
    for location, payload in payloads:
        series_key = _slugify_series_key(location)
        for point in payload.get("points") or []:
            month = str(point.get("month") or "")
            if not month:
                continue
            row = merged.setdefault(month, {"month": month})
            row[series_key] = point.get(metric)
    return [merged[month] for month in sorted(merged)]


async def build_chat_widgets(
    conn,
    *,
    question: str,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
) -> list[dict]:
    roi = detect_roi_widget(question)
    if roi:
        return [roi]

    trakheesi = detect_trakheesi_widget(question)
    if trakheesi:
        return [trakheesi]

    request = detect_chart_request(question)
    if not request:
        return []

    kind = request["kind"]

    # --- Scatter chart: price vs size ---
    if kind == "scatter_price_vs_size":
        try:
            payload = await fetch_price_vs_size_for_chat(
                conn,
                source_object_key=source_object_key,
                file_name_prefix=file_name_prefix,
                location=request.get("location"),
                property_type=request.get("property_type"),
                months=int(request["months"]),
            )
        except Exception:
            return []
        scatter_groups = payload.get("scatter_groups") or []
        if not scatter_groups:
            return []
        title = "Price vs Size"
        if request.get("location"):
            title += f" — {request['location']}"
        if request.get("property_type"):
            title += f" ({request['property_type'].title()})"
        return [{
            "type": "scatter_chart",
            "chart": "price_vs_size",
            "title": title,
            "x_key": payload.get("x_key", "size"),
            "y_key": payload.get("y_key", "price"),
            "x_label": payload.get("x_label", "Size (sqft)"),
            "y_label": payload.get("y_label", "Price (AED)"),
            "scatter_groups": scatter_groups,
            "meta": {"total_points": payload.get("total_points", 0)},
        }]

    # --- Grouped line: compare locations as distinct styled lines ---
    if kind == "grouped_line_compare":
        property_type = request.get("property_type")
        months = int(request["months"])
        metric = str(request.get("metric", "avg_meter_sale_price_aed"))
        locations = list(request.get("locations") or [])
        payloads: list[tuple[str, dict]] = []
        for location in locations:
            payload = await _fetch_trend_payload(
                conn,
                source_object_key=source_object_key,
                file_name_prefix=file_name_prefix,
                property_type=property_type,
                location=location,
                months=months,
            )
            if payload and payload.get("points"):
                payloads.append((location, payload))
        if not payloads:
            return []
        data = _merge_compare_series(payloads, metric)
        if not data:
            return []
        series = [{"key": _slugify_series_key(loc), "label": loc} for loc, _ in payloads]
        return [{
            "type": "grouped_line_chart",
            "chart": "grouped_line_compare",
            "title": _build_compare_title([loc for loc, _ in payloads], metric, property_type),
            "x_key": "month",
            "series": series,
            "data": data,
            "meta": {
                "metric": metric,
                "months": months,
                "locations": [loc for loc, _ in payloads],
            },
        }]

    # --- Stacked bar: property type breakdown ---
    if kind == "stacked_by_type":
        try:
            payload = await fetch_transactions_by_property_type(
                conn,
                source_object_key=source_object_key,
                file_name_prefix=file_name_prefix,
                location=request.get("location"),
                months=int(request["months"]),
            )
        except Exception:
            return []
        points = list(payload.get("points") or [])
        series = list(payload.get("series") or [])
        if not points or not series:
            return []
        title = "Transaction Breakdown by Property Type"
        if request.get("location"):
            title += f" — {request['location']}"
        return [{
            "type": "stacked_bar_chart",
            "chart": "stacked_by_type",
            "title": title,
            "x_key": "month",
            "series": series,
            "data": points,
            "meta": {"months": payload.get("months"), "location_filter": payload.get("location_filter")},
        }]

    # --- Compare-based charts (grouped bar, area compare, or line) ---
    if kind in ("commercial_compare_trend", "grouped_bar_compare", "area_compare"):
        chart_type = {
            "commercial_compare_trend": "line_chart",
            "grouped_bar_compare": "grouped_bar_chart",
            "area_compare": "area_chart",
        }[kind]
        property_type = request["property_type"]
        months = int(request["months"])
        metric = str(request["metric"])
        locations = list(request["locations"] or [])
        payloads: list[tuple[str, dict]] = []
        for location in locations:
            payload = await _fetch_trend_payload(
                conn,
                source_object_key=source_object_key,
                file_name_prefix=file_name_prefix,
                property_type=property_type,
                location=location,
                months=months,
            )
            if payload and payload.get("points"):
                payloads.append((location, payload))
        if not payloads:
            return []
        data = _merge_compare_series(payloads, metric)
        if not data:
            return []
        series = [{"key": _slugify_series_key(loc), "label": loc} for loc, _ in payloads]
        return [{
            "type": chart_type,
            "chart": f"{chart_type}_compare",
            "title": _build_compare_title([loc for loc, _ in payloads], metric, property_type),
            "x_key": "month",
            "series": series,
            "data": data,
            "meta": {
                "metric": metric,
                "point_count": len(data),
                "months": months,
                "property_type_filter": property_type,
                "locations": [loc for loc, _ in payloads],
            },
        }]

    location = request.get("location")
    property_type = request.get("property_type")
    months = int(request["months"])
    payload = await _fetch_trend_payload(
        conn,
        source_object_key=source_object_key,
        file_name_prefix=file_name_prefix,
        property_type=property_type,
        location=location,
        months=months,
    )
    if not payload:
        return []

    points = list(payload.get("points") or [])
    if not points:
        return []

    # --- Area single-series trend ---
    if kind == "area_trend":
        metric = str(request.get("metric", "avg_meter_sale_price_aed"))
        if metric == "transactions_count":
            series_key, series_label = "transactions_count", "Transactions"
            title = _build_transactions_count_title(location, property_type)
        else:
            series_key, series_label = "avg_meter_sale_price_aed", "Avg price / sqm (AED)"
            title = _build_price_trend_title(location, property_type)
        return [{
            "type": "area_chart",
            "chart": "area_trend",
            "title": title,
            "x_key": "month",
            "series": [{"key": series_key, "label": series_label}],
            "data": points,
            "meta": {
                "point_count": len(points),
                "months": payload.get("months", months),
                "property_type_filter": payload.get("property_type_filter"),
                "location_filter": payload.get("location_filter"),
            },
        }]

    if kind == "commercial_transactions_count_trend":
        return [
            {
                "type": "line_chart",
                "chart": "commercial_transactions_count_trend",
                "title": _build_transactions_count_title(location, property_type),
                "x_key": "month",
                "series": [
                    {
                        "key": "transactions_count",
                        "label": "Transactions",
                    }
                ],
                "data": points,
                "meta": {
                    "point_count": len(points),
                    "months": payload.get("months", months),
                    "source_object_key": payload.get("source_object_key"),
                    "file_name_prefix": payload.get("file_name_prefix"),
                    "property_type_filter": payload.get("property_type_filter"),
                    "place_filter": payload.get("place_filter"),
                    "location_filter": payload.get("location_filter"),
                },
            }
        ]

    return [
        {
            "type": "line_chart",
            "chart": "commercial_transactions_price_trend",
            "title": _build_price_trend_title(location, property_type),
            "x_key": "month",
            "series": [
                {
                    "key": "avg_meter_sale_price_aed",
                    "label": "Avg price / sqm (AED)",
                }
            ],
            "data": points,
            "meta": {
                "point_count": len(points),
                "months": payload.get("months", months),
                "source_object_key": payload.get("source_object_key"),
                "file_name_prefix": payload.get("file_name_prefix"),
                "property_type_filter": payload.get("property_type_filter"),
                "place_filter": payload.get("place_filter"),
                "location_filter": payload.get("location_filter"),
            },
        }
    ]


# ── Table widget ──────────────────────────────────────────────────────────────

_TABLE_WORDS = (
    "table", "tabular", "spreadsheet",
    "list all", "show all", "show me all",
    "list properties", "show properties", "all properties",
    "which properties", "what properties",
    "properties in", "apartments in", "villas in", "offices in",
    "show me properties", "find properties", "available properties",
)


def detect_table_request(question: str) -> bool:
    """Return True if the user is asking for a tabular/list view of properties."""
    q = _normalize_whitespace((question or "").lower())
    return any(phrase in q for phrase in _TABLE_WORDS)


def _format_price(val: object) -> str:
    if val is None or val == "":
        return "—"
    try:
        n = float(str(val))
        if n <= 0:
            return "—"
        if n >= 1_000_000:
            return f"{n / 1_000_000:.2f}M"
        if n >= 1_000:
            return f"{n / 1_000:.0f}K"
        return str(int(n))
    except (ValueError, TypeError):
        return str(val)


def build_table_widget(rows: list[dict]) -> dict | None:
    """
    Build a data_table widget from RAG search result rows.

    Each row is expected to have a 'metadata' field (dict or JSON string)
    with optional keys: project_name_en, area_name_en, property_type_en,
    actual_worth, last_updated_at, source_org, title.
    """
    if not rows:
        return None

    table_rows: list[dict] = []
    for row in rows:
        meta = row.get("metadata") or {}
        if isinstance(meta, str):
            try:
                meta = _json.loads(meta)
            except Exception:
                meta = {}

        compact_facts: list[str] = row.get("compact_facts") or []
        first_fact_value = compact_facts[0].split(":", 1)[-1].strip() if compact_facts else ""

        project = (
            meta.get("project_name_en")
            or meta.get("title")
            or first_fact_value
            or "—"
        )
        area = meta.get("area_name_en") or "—"
        prop_type = meta.get("property_type_en") or "—"
        price = _format_price(meta.get("actual_worth"))
        updated = meta.get("last_updated_at") or "—"
        source = meta.get("source_org") or "—"

        table_rows.append({
            "project": str(project),
            "area": str(area),
            "type": str(prop_type),
            "price_aed": price,
            "updated": str(updated),
            "source": str(source),
        })

    if not table_rows:
        return None

    return {
        "type": "data_table",
        "title": "Matching Properties",
        "columns": [
            {"key": "project", "label": "Project"},
            {"key": "area",    "label": "Area"},
            {"key": "type",    "label": "Type"},
            {"key": "price_aed", "label": "Price (AED)"},
            {"key": "updated", "label": "Updated"},
            {"key": "source",  "label": "Source"},
        ],
        "rows": table_rows,
    }
