from __future__ import annotations

from datetime import datetime, date

from fastapi import APIRouter, HTTPException, Query, Request


router = APIRouter(prefix="/api/v1/charts", tags=["charts"])

DEFAULT_TRANSACTIONS_PREFIX = "Transactions"
MAX_LIMIT = 100
MAX_RECENT_SCAN_ROWS = 500_000
MAX_TREND_SCAN_ROWS = 1_000_000


def _parse_ddmmyyyy(name: str, raw: str | None) -> date | None:
    if raw is None:
        return None
    value = raw.strip()
    try:
        return datetime.strptime(value, "%d-%m-%Y").date()
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"{name} must be in DD-MM-YYYY format",
        ) from exc


async def _resolve_source_object_key(
    request: Request,
    *,
    source_object_key: str | None,
    file_name_prefix: str | None,
) -> str:
    if source_object_key:
        return source_object_key

    prefix = (file_name_prefix or "").strip() or DEFAULT_TRANSACTIONS_PREFIX
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    sql = """
        SELECT source_object_key
        FROM rag_documents_raw
        WHERE source_object_key LIKE ($1 || '%')
           OR source_object_key LIKE ('%/' || $1 || '%')
        GROUP BY source_object_key
        ORDER BY max(id) DESC
        LIMIT 1
    """
    async with pool.acquire() as conn:
        key = await conn.fetchval(sql, prefix)
    if not key:
        raise HTTPException(
            status_code=404,
            detail=f"No source_object_key found for prefix '{prefix}'",
        )
    return str(key)


async def resolve_source_object_key_with_conn(
    conn,
    *,
    source_object_key: str | None,
    file_name_prefix: str | None,
) -> str:
    if source_object_key:
        return source_object_key

    prefix = (file_name_prefix or "").strip() or DEFAULT_TRANSACTIONS_PREFIX
    sql = """
        SELECT source_object_key
        FROM rag_documents_raw
        WHERE source_object_key LIKE ($1 || '%')
           OR source_object_key LIKE ('%/' || $1 || '%')
        GROUP BY source_object_key
        ORDER BY max(id) DESC
        LIMIT 1
    """
    key = await conn.fetchval(sql, prefix)
    if not key:
        raise HTTPException(
            status_code=404,
            detail=f"No source_object_key found for prefix '{prefix}'",
        )
    return str(key)


async def fetch_commercial_transactions_price_trend(
    conn,
    *,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
    property_type: str | None = None,
    option_name: str | None = None,
    place: str | None = None,
    location: str | None = None,
    months: int = 12,
) -> dict:
    resolved_source_key = await resolve_source_object_key_with_conn(
        conn,
        source_object_key=source_object_key,
        file_name_prefix=file_name_prefix,
    )

    months = max(1, min(int(months), 60))
    scan_rows = min(MAX_TREND_SCAN_ROWS, max(100_000, months * 50_000))

    property_type_filter = property_type.strip() if property_type else None
    option_name_filter = option_name.strip() if option_name else None
    place_filter = place.strip() if place else None
    location_filter = location.strip() if location else None

    sql = """
        WITH source_rows AS (
            SELECT rd.id, rd.metadata
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
              AND (
                $2::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'property_type_en'), ''),
                        NULLIF(btrim(rd.metadata->>'property_type'), ''),
                        NULLIF(btrim(rd.metadata->>'Property Type'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($2) || '%')
              )
              AND (
                $3::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'option_name_en'), ''),
                        NULLIF(btrim(rd.metadata->>'option_name'), ''),
                        NULLIF(btrim(rd.metadata->>'Option Name'), ''),
                        NULLIF(btrim(rd.metadata->>'property_usage_en'), ''),
                        NULLIF(btrim(rd.metadata->>'property_sub_type_en'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($3) || '%')
              )
              AND (
                $4::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'place_en'), ''),
                        NULLIF(btrim(rd.metadata->>'place'), ''),
                        NULLIF(btrim(rd.metadata->>'Place'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_ar'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($4) || '%')
              )
              AND (
                $5::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_ar'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                        NULLIF(btrim(rd.metadata->>'location_en'), ''),
                        NULLIF(btrim(rd.metadata->>'location'), ''),
                        NULLIF(btrim(rd.metadata->>'Location'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($5) || '%')
              )
            ORDER BY rd.id DESC
            LIMIT $6::int
        ),
        base AS (
            SELECT
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'property_type_en'), ''),
                    NULLIF(btrim(sr.metadata->>'property_type'), ''),
                    NULLIF(btrim(sr.metadata->>'Property Type'), ''),
                    ''
                ) AS property_type,
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'option_name_en'), ''),
                    NULLIF(btrim(sr.metadata->>'option_name'), ''),
                    NULLIF(btrim(sr.metadata->>'Option Name'), ''),
                    NULLIF(btrim(sr.metadata->>'property_usage_en'), ''),
                    NULLIF(btrim(sr.metadata->>'property_sub_type_en'), ''),
                    ''
                ) AS option_name,
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'place_en'), ''),
                    NULLIF(btrim(sr.metadata->>'place'), ''),
                    NULLIF(btrim(sr.metadata->>'Place'), ''),
                    NULLIF(btrim(sr.metadata->>'master_project_en'), ''),
                    NULLIF(btrim(sr.metadata->>'master_project_ar'), ''),
                    NULLIF(btrim(sr.metadata->>'area_name_en'), ''),
                    NULLIF(btrim(sr.metadata->>'area_name'), ''),
                    ''
                ) AS place,
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'master_project_en'), ''),
                    NULLIF(btrim(sr.metadata->>'master_project_ar'), ''),
                    NULLIF(btrim(sr.metadata->>'area_name_en'), ''),
                    NULLIF(btrim(sr.metadata->>'location_en'), ''),
                    NULLIF(btrim(sr.metadata->>'location'), ''),
                    NULLIF(btrim(sr.metadata->>'Location'), ''),
                    ''
                ) AS location,
                CASE
                    WHEN regexp_replace(
                        COALESCE(
                            NULLIF(sr.metadata->>'meter_sale_price', ''),
                            NULLIF(sr.metadata->>'meter sale price', ''),
                            NULLIF(sr.metadata->>'meter_sale_price_aed', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(
                            NULLIF(sr.metadata->>'meter_sale_price', ''),
                            NULLIF(sr.metadata->>'meter sale price', ''),
                            NULLIF(sr.metadata->>'meter_sale_price_aed', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS meter_sale_price_aed,
                CASE
                    WHEN COALESCE(sr.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(sr.metadata->>'instance_date', 'DD-MM-YYYY')
                    WHEN COALESCE(sr.metadata->>'transaction_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(sr.metadata->>'transaction_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END AS tx_date
            FROM source_rows sr
        ),
        filtered AS (
            SELECT
                date_trunc('month', tx_date)::date AS month_date,
                meter_sale_price_aed
            FROM base
            WHERE tx_date IS NOT NULL
              AND meter_sale_price_aed IS NOT NULL
        ),
        monthly AS (
            SELECT
                month_date,
                AVG(meter_sale_price_aed)::double precision AS avg_meter_sale_price_aed,
                COUNT(*)::int AS transactions_count
            FROM filtered
            GROUP BY month_date
            ORDER BY month_date DESC
            LIMIT $7::int
        )
        SELECT
            to_char(month_date, 'YYYY-MM') AS month,
            avg_meter_sale_price_aed,
            transactions_count
        FROM monthly
        ORDER BY month_date ASC
    """

    rows = await conn.fetch(
        sql,
        resolved_source_key,
        property_type_filter,
        option_name_filter,
        place_filter,
        location_filter,
        scan_rows,
        months,
    )

    points = [
        {
            "month": str(row["month"]),
            "avg_meter_sale_price_aed": float(row["avg_meter_sale_price_aed"] or 0.0),
            "transactions_count": int(row["transactions_count"] or 0),
        }
        for row in rows
    ]

    return {
        "chart": "commercial_transactions_price_trend",
        "source_object_key": resolved_source_key,
        "file_name_prefix": file_name_prefix or DEFAULT_TRANSACTIONS_PREFIX,
        "property_type_filter": property_type_filter,
        "option_name_filter": option_name_filter,
        "place_filter": place_filter,
        "location_filter": location_filter,
        "months": months,
        "count": len(points),
        "points": points,
    }


def _slugify_type_key(value: str) -> str:
    import re as _re
    slug = _re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or "type"


async def fetch_transactions_by_property_type(
    conn,
    *,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
    location: str | None = None,
    months: int = 12,
    top_types: int = 5,
) -> dict:
    """Return monthly transaction counts broken down by top property types (for stacked bar chart)."""
    resolved_source_key = await resolve_source_object_key_with_conn(
        conn,
        source_object_key=source_object_key,
        file_name_prefix=file_name_prefix,
    )
    months = max(1, min(int(months), 60))
    top_types = max(2, min(int(top_types), 8))
    scan_rows = min(MAX_TREND_SCAN_ROWS, max(100_000, months * 50_000))
    location_filter = location.strip() if location else None

    sql = """
        WITH source_rows AS (
            SELECT rd.id, rd.metadata
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
              AND (
                $2::text IS NULL
                OR lower(COALESCE(
                    NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                    NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                    NULLIF(btrim(rd.metadata->>'location_en'), ''),
                    ''
                )) LIKE ('%' || lower($2) || '%')
              )
            ORDER BY rd.id DESC
            LIMIT $3::int
        ),
        base AS (
            SELECT
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'property_type_en'), ''),
                    NULLIF(btrim(sr.metadata->>'property_type'), ''),
                    NULLIF(btrim(sr.metadata->>'Property Type'), ''),
                    'Unknown'
                ) AS property_type,
                CASE
                    WHEN COALESCE(sr.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(sr.metadata->>'instance_date', 'DD-MM-YYYY')
                    WHEN COALESCE(sr.metadata->>'transaction_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(sr.metadata->>'transaction_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END AS tx_date
            FROM source_rows sr
        ),
        top_types_cte AS (
            SELECT property_type
            FROM base
            WHERE tx_date IS NOT NULL AND property_type != 'Unknown'
            GROUP BY property_type
            ORDER BY COUNT(*) DESC
            LIMIT $4::int
        ),
        date_range AS (
            SELECT date_trunc('month', MAX(tx_date))::date AS latest_month
            FROM base WHERE tx_date IS NOT NULL
        ),
        monthly_raw AS (
            SELECT
                to_char(date_trunc('month', b.tx_date)::date, 'YYYY-MM') AS month,
                b.property_type,
                COUNT(*)::int AS transactions_count
            FROM base b
            CROSS JOIN date_range dr
            JOIN top_types_cte tt ON b.property_type = tt.property_type
            WHERE b.tx_date IS NOT NULL
              AND date_trunc('month', b.tx_date)::date >=
                  (dr.latest_month - (($5 - 1) * INTERVAL '1 month'))::date
            GROUP BY 1, 2
        )
        SELECT month, property_type, transactions_count
        FROM monthly_raw
        ORDER BY month ASC, transactions_count DESC
    """

    rows = await conn.fetch(
        sql,
        resolved_source_key,
        location_filter,
        scan_rows,
        top_types,
        months,
    )

    # Pivot: collect ordered months and types
    months_data: dict[str, dict[str, int]] = {}
    types_ordered: list[str] = []
    for row in rows:
        m = str(row["month"])
        pt = str(row["property_type"])
        count = int(row["transactions_count"])
        if m not in months_data:
            months_data[m] = {}
        months_data[m][pt] = count
        if pt not in types_ordered:
            types_ordered.append(pt)

    points = [
        {"month": month, **{_slugify_type_key(pt): months_data[month].get(pt, 0) for pt in types_ordered}}
        for month in sorted(months_data)
    ]
    series = [{"key": _slugify_type_key(pt), "label": pt.title()} for pt in types_ordered]

    return {
        "chart": "stacked_by_type",
        "source_object_key": resolved_source_key,
        "months": months,
        "series": series,
        "points": points,
        "location_filter": location_filter,
    }


async def fetch_price_vs_size_for_chat(
    conn,
    *,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
    location: str | None = None,
    property_type: str | None = None,
    months: int = 12,
    max_points: int = 400,
) -> dict:
    """Return price-vs-size scatter data grouped by property type (for scatter chart widget)."""
    resolved_source_key = await resolve_source_object_key_with_conn(
        conn,
        source_object_key=source_object_key,
        file_name_prefix=file_name_prefix,
    )
    months = max(1, min(int(months), 60))
    scan_rows = min(500_000, max(50_000, months * 20_000))
    location_filter = location.strip() if location else None
    property_type_filter = property_type.strip() if property_type else None

    sql = """
        WITH source_rows AS (
            SELECT rd.id, rd.metadata
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
              AND (
                $2::text IS NULL
                OR lower(COALESCE(
                    NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                    NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                    ''
                )) LIKE ('%' || lower($2) || '%')
              )
            ORDER BY rd.id DESC
            LIMIT $3::int
        ),
        base AS (
            SELECT
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'property_type_en'), ''),
                    NULLIF(btrim(sr.metadata->>'property_type'), ''),
                    'Other'
                ) AS property_type,
                CASE
                    WHEN regexp_replace(COALESCE(sr.metadata->>'actual_worth', ''), '[^0-9\\.-]', '', 'g')
                         ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(COALESCE(sr.metadata->>'actual_worth', ''), '[^0-9\\.-]', '', 'g')::double precision
                    ELSE NULL::double precision
                END AS price,
                CASE
                    WHEN regexp_replace(COALESCE(sr.metadata->>'procedure_area', ''), '[^0-9\\.-]', '', 'g')
                         ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(COALESCE(sr.metadata->>'procedure_area', ''), '[^0-9\\.-]', '', 'g')::double precision
                    ELSE NULL::double precision
                END AS size
            FROM source_rows sr
        ),
        filtered AS (
            SELECT property_type, price, size
            FROM base
            WHERE price IS NOT NULL AND size > 0
              AND price BETWEEN 50000 AND 500000000
              AND size BETWEEN 10 AND 100000
              AND ($4::text IS NULL OR lower(property_type) LIKE ('%' || lower($4) || '%'))
        ),
        top_types AS (
            SELECT property_type FROM filtered
            GROUP BY property_type ORDER BY COUNT(*) DESC LIMIT 4
        )
        SELECT f.property_type, f.price, f.size
        FROM filtered f
        JOIN top_types tt ON f.property_type = tt.property_type
        LIMIT $5::int
    """

    rows = await conn.fetch(
        sql,
        resolved_source_key,
        location_filter,
        scan_rows,
        property_type_filter,
        max_points,
    )

    groups: dict[str, list[dict]] = {}
    for row in rows:
        pt = str(row["property_type"])
        if pt not in groups:
            groups[pt] = []
        groups[pt].append({"price": float(row["price"]), "size": float(row["size"])})

    scatter_groups = [{"name": pt.title(), "data": pts} for pt, pts in groups.items()]

    return {
        "chart": "price_vs_size",
        "source_object_key": resolved_source_key,
        "scatter_groups": scatter_groups,
        "x_key": "size",
        "y_key": "price",
        "x_label": "Size (sqft)",
        "y_label": "Price (AED)",
        "total_points": len(rows),
    }


@router.get("/revenue-trend")
async def revenue_trend(
    request: Request,
    start_date: str | None = None,
    end_date: str | None = None,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
    limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
):
    start_dt = _parse_ddmmyyyy("start_date", start_date)
    end_dt = _parse_ddmmyyyy("end_date", end_date)
    if start_dt and end_dt and start_dt > end_dt:
        raise HTTPException(status_code=422, detail="start_date must be <= end_date")

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    resolved_source_key = await _resolve_source_object_key(
        request,
        source_object_key=source_object_key,
        file_name_prefix=file_name_prefix,
    )
    sql = """
        WITH base AS (
            SELECT
                CASE
                    WHEN COALESCE(rd.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(rd.metadata->>'instance_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END AS tx_date,
                CASE
                    WHEN regexp_replace(COALESCE(rd.metadata->>'actual_worth', ''), '[^0-9\\.-]', '', 'g')
                         ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(rd.metadata->>'actual_worth', ''),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS actual_worth_num
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
        ),
        agg AS (
            SELECT tx_date, SUM(actual_worth_num)::double precision AS revenue
            FROM base
            WHERE actual_worth_num IS NOT NULL
              AND tx_date IS NOT NULL
              AND ($2::date IS NULL OR tx_date >= $2::date)
              AND ($3::date IS NULL OR tx_date <= $3::date)
            GROUP BY tx_date
        )
        SELECT to_char(tx_date, 'YYYY-MM-DD') AS instance_date, revenue
        FROM (
            SELECT tx_date, revenue
            FROM agg
            ORDER BY tx_date DESC
            LIMIT $4::int
        ) t
        ORDER BY tx_date ASC
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, resolved_source_key, start_dt, end_dt, limit)

    points = [
        {
            "instance_date": str(row["instance_date"]),
            "revenue": float(row["revenue"] or 0.0),
        }
        for row in rows
    ]
    return {
        "chart": "revenue_trend",
        "source_object_key": resolved_source_key,
        "file_name_prefix": file_name_prefix or DEFAULT_TRANSACTIONS_PREFIX,
        "count": len(points),
        "points": points,
    }


@router.get("/area-revenue-scatter")
async def area_revenue_scatter(
    request: Request,
    start_date: str | None = None,
    end_date: str | None = None,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
    limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
):
    start_dt = _parse_ddmmyyyy("start_date", start_date)
    end_dt = _parse_ddmmyyyy("end_date", end_date)
    if start_dt and end_dt and start_dt > end_dt:
        raise HTTPException(status_code=422, detail="start_date must be <= end_date")

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    resolved_source_key = await _resolve_source_object_key(
        request,
        source_object_key=source_object_key,
        file_name_prefix=file_name_prefix,
    )
    sql = """
        WITH base AS (
            SELECT
                CASE
                    WHEN COALESCE(rd.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(rd.metadata->>'instance_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END AS tx_date,
                NULLIF(btrim(rd.metadata->>'area_name_en'), '') AS area_name_en,
                CASE
                    WHEN regexp_replace(COALESCE(rd.metadata->>'actual_worth', ''), '[^0-9\\.-]', '', 'g')
                         ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(rd.metadata->>'actual_worth', ''),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS actual_worth_num
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
        )
        SELECT
            area_name_en,
            SUM(actual_worth_num)::double precision AS revenue
        FROM base
        WHERE actual_worth_num IS NOT NULL
          AND area_name_en IS NOT NULL
          AND tx_date IS NOT NULL
          AND ($2::date IS NULL OR tx_date >= $2::date)
          AND ($3::date IS NULL OR tx_date <= $3::date)
        GROUP BY area_name_en
        ORDER BY revenue DESC
        LIMIT $4::int
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, resolved_source_key, start_dt, end_dt, limit)

    points = [
        {
            "area_name_en": str(row["area_name_en"]),
            "revenue": float(row["revenue"] or 0.0),
        }
        for row in rows
    ]
    return {
        "chart": "area_revenue_scatter",
        "source_object_key": resolved_source_key,
        "file_name_prefix": file_name_prefix or DEFAULT_TRANSACTIONS_PREFIX,
        "count": len(points),
        "points": points,
    }


@router.get("/price-vs-size")
async def price_vs_size(
    request: Request,
    start_date: str | None = None,
    end_date: str | None = None,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
    limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
):
    start_dt = _parse_ddmmyyyy("start_date", start_date)
    end_dt = _parse_ddmmyyyy("end_date", end_date)
    if start_dt and end_dt and start_dt > end_dt:
        raise HTTPException(status_code=422, detail="start_date must be <= end_date")

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    resolved_source_key = await _resolve_source_object_key(
        request,
        source_object_key=source_object_key,
        file_name_prefix=file_name_prefix,
    )
    sql = """
        WITH base AS (
            SELECT
                CASE
                    WHEN COALESCE(rd.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(rd.metadata->>'instance_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END AS tx_date,
                NULLIF(btrim(rd.metadata->>'area_name_en'), '') AS area_name_en,
                NULLIF(btrim(rd.metadata->>'property_type_en'), '') AS property_type_en,
                CASE
                    WHEN regexp_replace(COALESCE(rd.metadata->>'actual_worth', ''), '[^0-9\\.-]', '', 'g')
                         ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(rd.metadata->>'actual_worth', ''),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS actual_worth_num,
                CASE
                    WHEN regexp_replace(COALESCE(rd.metadata->>'procedure_area', ''), '[^0-9\\.-]', '', 'g')
                         ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(rd.metadata->>'procedure_area', ''),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS procedure_area_num
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
        )
        SELECT
            to_char(tx_date, 'YYYY-MM-DD') AS instance_date,
            area_name_en,
            property_type_en,
            actual_worth_num AS price,
            procedure_area_num AS size
        FROM base
        WHERE actual_worth_num IS NOT NULL
          AND procedure_area_num > 0
          AND tx_date IS NOT NULL
          AND ($2::date IS NULL OR tx_date >= $2::date)
          AND ($3::date IS NULL OR tx_date <= $3::date)
        ORDER BY tx_date DESC
        LIMIT $4::int
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, resolved_source_key, start_dt, end_dt, limit)

    points = [
        {
            "instance_date": str(row["instance_date"]),
            "area_name_en": str(row["area_name_en"] or ""),
            "property_type_en": str(row["property_type_en"] or ""),
            "price": float(row["price"] or 0.0),
            "size": float(row["size"] or 0.0),
        }
        for row in rows
    ]
    return {
        "chart": "price_vs_size",
        "source_object_key": resolved_source_key,
        "file_name_prefix": file_name_prefix or DEFAULT_TRANSACTIONS_PREFIX,
        "count": len(points),
        "points": points,
    }


@router.get("/commercial-transactions/recent")
async def recent_commercial_transactions(
    request: Request,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
    property_type: str | None = Query(default=None, min_length=1),
    option_name: str | None = Query(default=None, min_length=1),
    place: str | None = Query(default=None, min_length=1),
    location: str | None = Query(default=None, min_length=1),
    limit: int = Query(default=20, ge=1, le=MAX_LIMIT),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    resolved_source_key = await _resolve_source_object_key(
        request,
        source_object_key=source_object_key,
        file_name_prefix=file_name_prefix,
    )

    sql = """
        WITH base AS (
            SELECT
                rd.id,
                COALESCE(
                    NULLIF(btrim(rd.metadata->>'transaction_id'), ''),
                    NULLIF(btrim(rd.metadata->>'Transaction ID'), ''),
                    NULLIF(btrim(rd.metadata->>'transaction no'), ''),
                    NULLIF(btrim(rd.metadata->>'Transaction No'), ''),
                    rd.id::text
                ) AS transaction_id,
                COALESCE(
                    NULLIF(btrim(rd.metadata->>'property_type_en'), ''),
                    NULLIF(btrim(rd.metadata->>'property_type'), ''),
                    NULLIF(btrim(rd.metadata->>'Property Type'), ''),
                    ''
                ) AS property_type,
                COALESCE(
                    NULLIF(btrim(rd.metadata->>'option_name_en'), ''),
                    NULLIF(btrim(rd.metadata->>'option_name'), ''),
                    NULLIF(btrim(rd.metadata->>'Option Name'), ''),
                    NULLIF(btrim(rd.metadata->>'property_usage_en'), ''),
                    NULLIF(btrim(rd.metadata->>'property_sub_type_en'), ''),
                    ''
                ) AS option_name,
                COALESCE(
                    NULLIF(btrim(rd.metadata->>'place_en'), ''),
                    NULLIF(btrim(rd.metadata->>'place'), ''),
                    NULLIF(btrim(rd.metadata->>'Place'), ''),
                    NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                    NULLIF(btrim(rd.metadata->>'area_name'), ''),
                    ''
                ) AS place,
                COALESCE(
                    NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                    NULLIF(btrim(rd.metadata->>'location_en'), ''),
                    NULLIF(btrim(rd.metadata->>'location'), ''),
                    NULLIF(btrim(rd.metadata->>'Location'), ''),
                    ''
                ) AS location,
                CASE
                    WHEN regexp_replace(
                        COALESCE(
                            NULLIF(rd.metadata->>'meter_sale_price', ''),
                            NULLIF(rd.metadata->>'meter sale price', ''),
                            NULLIF(rd.metadata->>'meter_sale_price_aed', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(
                            NULLIF(rd.metadata->>'meter_sale_price', ''),
                            NULLIF(rd.metadata->>'meter sale price', ''),
                            NULLIF(rd.metadata->>'meter_sale_price_aed', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS meter_sale_price_aed,
                CASE
                    WHEN regexp_replace(
                        COALESCE(
                            NULLIF(rd.metadata->>'actual_worth', ''),
                            NULLIF(rd.metadata->>'actual worth', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(
                            NULLIF(rd.metadata->>'actual_worth', ''),
                            NULLIF(rd.metadata->>'actual worth', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS actual_worth_aed,
                CASE
                    WHEN COALESCE(rd.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(rd.metadata->>'instance_date', 'DD-MM-YYYY')
                    WHEN COALESCE(rd.metadata->>'transaction_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(rd.metadata->>'transaction_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END AS tx_date
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
        )
        SELECT
            transaction_id,
            property_type,
            to_char(tx_date, 'DD-MM-YYYY') AS transaction_date,
            option_name,
            place,
            location,
            meter_sale_price_aed,
            actual_worth_aed
        FROM base
        WHERE tx_date IS NOT NULL
          AND ($2::text IS NULL OR lower(property_type) LIKE ('%' || lower($2) || '%'))
          AND ($3::text IS NULL OR lower(option_name) LIKE ('%' || lower($3) || '%'))
          AND ($4::text IS NULL OR lower(place) LIKE ('%' || lower($4) || '%'))
          AND ($5::text IS NULL OR lower(location) LIKE ('%' || lower($5) || '%'))
        ORDER BY tx_date DESC, id DESC
        LIMIT $6::int
    """

    property_type_filter = property_type.strip() if property_type else None
    option_name_filter = option_name.strip() if option_name else None
    place_filter = place.strip() if place else None
    location_filter = location.strip() if location else None
    scan_rows = min(MAX_RECENT_SCAN_ROWS, max(50_000, limit * 10_000))

    sql = """
        WITH source_rows AS (
            SELECT rd.id, rd.metadata
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
              AND (
                $2::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'property_type_en'), ''),
                        NULLIF(btrim(rd.metadata->>'property_type'), ''),
                        NULLIF(btrim(rd.metadata->>'Property Type'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($2) || '%')
              )
              AND (
                $3::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'option_name_en'), ''),
                        NULLIF(btrim(rd.metadata->>'option_name'), ''),
                        NULLIF(btrim(rd.metadata->>'Option Name'), ''),
                        NULLIF(btrim(rd.metadata->>'property_usage_en'), ''),
                        NULLIF(btrim(rd.metadata->>'property_sub_type_en'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($3) || '%')
              )
              AND (
                $4::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'place_en'), ''),
                        NULLIF(btrim(rd.metadata->>'place'), ''),
                        NULLIF(btrim(rd.metadata->>'Place'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_ar'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($4) || '%')
              )
              AND (
                $5::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_ar'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                        NULLIF(btrim(rd.metadata->>'location_en'), ''),
                        NULLIF(btrim(rd.metadata->>'location'), ''),
                        NULLIF(btrim(rd.metadata->>'Location'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($5) || '%')
              )
            ORDER BY rd.id DESC
            LIMIT $6::int
        ),
        base AS (
            SELECT
                sr.id,
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'transaction_id'), ''),
                    NULLIF(btrim(sr.metadata->>'Transaction ID'), ''),
                    NULLIF(btrim(sr.metadata->>'transaction no'), ''),
                    NULLIF(btrim(sr.metadata->>'Transaction No'), ''),
                    sr.id::text
                ) AS transaction_id,
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'property_type_en'), ''),
                    NULLIF(btrim(sr.metadata->>'property_type'), ''),
                    NULLIF(btrim(sr.metadata->>'Property Type'), ''),
                    ''
                ) AS property_type,
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'option_name_en'), ''),
                    NULLIF(btrim(sr.metadata->>'option_name'), ''),
                    NULLIF(btrim(sr.metadata->>'Option Name'), ''),
                    NULLIF(btrim(sr.metadata->>'property_usage_en'), ''),
                    NULLIF(btrim(sr.metadata->>'property_sub_type_en'), ''),
                    ''
                ) AS option_name,
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'place_en'), ''),
                    NULLIF(btrim(sr.metadata->>'place'), ''),
                    NULLIF(btrim(sr.metadata->>'Place'), ''),
                    NULLIF(btrim(sr.metadata->>'master_project_en'), ''),
                    NULLIF(btrim(sr.metadata->>'master_project_ar'), ''),
                    NULLIF(btrim(sr.metadata->>'area_name_en'), ''),
                    NULLIF(btrim(sr.metadata->>'area_name'), ''),
                    ''
                ) AS place,
                COALESCE(
                    NULLIF(btrim(sr.metadata->>'master_project_en'), ''),
                    NULLIF(btrim(sr.metadata->>'master_project_ar'), ''),
                    NULLIF(btrim(sr.metadata->>'area_name_en'), ''),
                    NULLIF(btrim(sr.metadata->>'location_en'), ''),
                    NULLIF(btrim(sr.metadata->>'location'), ''),
                    NULLIF(btrim(sr.metadata->>'Location'), ''),
                    ''
                ) AS location,
                CASE
                    WHEN regexp_replace(
                        COALESCE(
                            NULLIF(sr.metadata->>'meter_sale_price', ''),
                            NULLIF(sr.metadata->>'meter sale price', ''),
                            NULLIF(sr.metadata->>'meter_sale_price_aed', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(
                            NULLIF(sr.metadata->>'meter_sale_price', ''),
                            NULLIF(sr.metadata->>'meter sale price', ''),
                            NULLIF(sr.metadata->>'meter_sale_price_aed', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS meter_sale_price_aed,
                CASE
                    WHEN regexp_replace(
                        COALESCE(
                            NULLIF(sr.metadata->>'actual_worth', ''),
                            NULLIF(sr.metadata->>'actual worth', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(
                            NULLIF(sr.metadata->>'actual_worth', ''),
                            NULLIF(sr.metadata->>'actual worth', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS actual_worth_aed,
                CASE
                    WHEN COALESCE(sr.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(sr.metadata->>'instance_date', 'DD-MM-YYYY')
                    WHEN COALESCE(sr.metadata->>'transaction_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(sr.metadata->>'transaction_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END AS tx_date
            FROM source_rows sr
        )
        SELECT
            transaction_id,
            property_type,
            to_char(tx_date, 'DD-MM-YYYY') AS transaction_date,
            option_name,
            place,
            location,
            meter_sale_price_aed,
            actual_worth_aed
        FROM base
        WHERE tx_date IS NOT NULL
        ORDER BY tx_date DESC, id DESC
        LIMIT $7::int
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            sql,
            resolved_source_key,
            property_type_filter,
            option_name_filter,
            place_filter,
            location_filter,
            scan_rows,
            limit,
        )

    transactions = [
        {
            "transaction_id": str(row["transaction_id"]),
            "property_type": str(row["property_type"] or ""),
            "transaction_date": str(row["transaction_date"] or ""),
            "option_name": str(row["option_name"] or ""),
            "place": str(row["place"] or ""),
            "location": str(row["location"] or ""),
            "meter_sale_price_aed": (
                float(row["meter_sale_price_aed"])
                if row["meter_sale_price_aed"] is not None
                else None
            ),
            "actual_worth_aed": (
                float(row["actual_worth_aed"])
                if row["actual_worth_aed"] is not None
                else None
            ),
        }
        for row in rows
    ]

    return {
        "chart": "recent_commercial_transactions",
        "source_object_key": resolved_source_key,
        "file_name_prefix": file_name_prefix or DEFAULT_TRANSACTIONS_PREFIX,
        "property_type_filter": property_type_filter,
        "option_name_filter": option_name_filter,
        "place_filter": place_filter,
        "location_filter": location_filter,
        "count": len(transactions),
        "transactions": transactions,
    }


@router.get("/commercial-transactions/price-trend")
async def commercial_transactions_price_trend(
    request: Request,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_TRANSACTIONS_PREFIX,
    property_type: str | None = Query(default=None, min_length=1),
    option_name: str | None = Query(default=None, min_length=1),
    place: str | None = Query(default=None, min_length=1),
    location: str | None = Query(default=None, min_length=1),
    months: int = Query(default=12, ge=1, le=60),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    async with pool.acquire() as conn:
        return await fetch_commercial_transactions_price_trend(
            conn,
            source_object_key=source_object_key,
            file_name_prefix=file_name_prefix,
            property_type=property_type,
            option_name=option_name,
            place=place,
            location=location,
            months=months,
        )
