"""BE-AI-01: Forecast API endpoints.

Provides REST endpoints for the LSTM forecast engine, architecturally
separated from the RAG query pipeline.

Endpoints:
    POST /api/forecast/predict   - Generate price/volume forecasts
    GET  /api/forecast/areas     - List available areas with data
    POST /api/forecast/retrain   - Force retrain a cached model (admin)
"""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.forecast import (
    ForecastRequest,
    explain_forecast,
    fetch_monthly_data,
    run_forecast,
    _cache_key,
    _model_cache_path,
)
from app.settings import settings

router = APIRouter(prefix="/api/forecast", tags=["forecast"])


def _check_forecast_enabled() -> None:
    if not settings.forecast_enabled:
        raise HTTPException(
            status_code=503,
            detail="Forecast engine is not enabled. Set FORECAST_ENABLED=true.",
        )


def _verify_admin_token(provided: str | None) -> None:
    expected = settings.admin_api_token
    if not expected:
        raise HTTPException(status_code=503, detail="ADMIN_API_TOKEN is not configured")
    if provided != expected:
        raise HTTPException(status_code=401, detail="Invalid admin token")


# ── Request / Response Models ────────────────────────────────────────


class PredictRequest(BaseModel):
    area: str | None = Field(default=None, description="Filter by area (e.g., 'Business Bay', 'Dubai Marina')")
    property_type: str | None = Field(default=None, description="Filter by property type (e.g., 'Apartment', 'Villa')")
    months_history: int = Field(default=24, ge=12, le=60, description="Months of history to use for training")
    months_forecast: int = Field(default=6, ge=1, le=24, description="Months ahead to forecast")
    target: str = Field(default="avg_price", pattern="^(avg_price|tx_count|total_volume)$")
    include_explanation: bool = Field(default=True, description="Include LLM-generated explanation")
    force_retrain: bool = Field(default=False, description="Force retrain even if cached model exists")


class PredictResponse(BaseModel):
    area: str | None = None
    property_type: str | None = None
    target: str = "avg_price"
    historical: list[dict] = []
    predictions: list[dict] = []
    model_metrics: dict = {}
    explanation: str | None = None
    generated_at: str = ""


# ── Endpoints ────────────────────────────────────────────────────────


@router.post("/predict", response_model=PredictResponse)
async def predict(payload: PredictRequest, request: Request):
    """Generate an LSTM-based market forecast."""
    _check_forecast_enabled()

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    req = ForecastRequest(
        area=payload.area,
        property_type=payload.property_type,
        months_history=payload.months_history,
        months_forecast=payload.months_forecast,
        target=payload.target,
    )

    async with pool.acquire() as conn:
        result = await run_forecast(conn, req, force_retrain=payload.force_retrain)

    # Optional LLM explanation
    explanation = None
    if payload.include_explanation and result.predictions:
        try:
            explanation = await explain_forecast(result)
        except Exception:
            explanation = "Forecast generated. Consult a market expert for interpretation."

    return PredictResponse(
        area=result.area,
        property_type=result.property_type,
        target=result.target,
        historical=result.historical,
        predictions=result.predictions,
        model_metrics=result.model_metrics,
        explanation=explanation,
        generated_at=result.generated_at,
    )


@router.get("/areas")
async def list_areas(
    request: Request,
    min_months: int = Query(default=6, ge=1, le=60),
):
    """List areas that have enough transaction data for forecasting."""
    _check_forecast_enabled()

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    sql = """
    WITH area_months AS (
        SELECT
            COALESCE(
                NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                NULLIF(btrim(rd.metadata->>'place_en'), ''),
                NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                'Unknown'
            ) AS area,
            date_trunc('month',
                CASE
                    WHEN COALESCE(rd.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(rd.metadata->>'instance_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END
            )::date AS month_date
        FROM rag_documents_raw rd
        WHERE rd.source_object_key LIKE '%Transactions%'
          AND rd.metadata->>'meter_sale_price' IS NOT NULL
    )
    SELECT
        area,
        COUNT(DISTINCT month_date)::int AS months_available,
        COUNT(*)::int AS total_transactions
    FROM area_months
    WHERE month_date IS NOT NULL
      AND area != '' AND area != 'Unknown'
    GROUP BY area
    HAVING COUNT(DISTINCT month_date) >= $1
    ORDER BY total_transactions DESC
    LIMIT 100
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, min_months)

    return {
        "areas": [
            {
                "area": str(r["area"]),
                "months_available": int(r["months_available"]),
                "total_transactions": int(r["total_transactions"]),
            }
            for r in rows
        ],
        "min_months_filter": min_months,
    }


@router.post("/retrain")
async def retrain_model(
    payload: PredictRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    """Force retrain a forecast model (admin only)."""
    _check_forecast_enabled()
    _verify_admin_token(x_admin_token)

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    req = ForecastRequest(
        area=payload.area,
        property_type=payload.property_type,
        months_history=payload.months_history,
        months_forecast=payload.months_forecast,
        target=payload.target,
    )

    async with pool.acquire() as conn:
        result = await run_forecast(conn, req, force_retrain=True)

    return {
        "status": "retrained",
        "model_metrics": result.model_metrics,
        "predictions_count": len(result.predictions),
    }
