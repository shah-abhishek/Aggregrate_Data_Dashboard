"""BE-AI-01: LSTM Forecast Engine for Dubai real estate market prediction.

This module provides a standalone forecasting subsystem, architecturally
separated from the RAG retrieval pipeline (as recommended in the roadmap).

Pipeline:
  Historical Transaction Data (PostgreSQL)
    -> Monthly aggregation (avg price per m², transaction count)
    -> Feature engineering (lag features, rolling stats, seasonal encoding)
    -> LSTM model (train or load cached)
    -> N-month-ahead forecast
    -> LLM explanation layer (optional)

Toggle via FORECAST_ENABLED=true.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn

from app.settings import settings

logger = logging.getLogger("uvicorn.error")


# ── LSTM Model Definition ────────────────────────────────────────────


class PriceLSTM(nn.Module):
    """Univariate/multivariate LSTM for time-series price forecasting."""

    def __init__(
        self,
        input_size: int = 1,
        hidden_size: int = 64,
        num_layers: int = 2,
        dropout: float = 0.1,
        output_size: int = 1,
    ):
        super().__init__()
        self.hidden_size = hidden_size
        self.num_layers = num_layers
        self.lstm = nn.LSTM(
            input_size=input_size,
            hidden_size=hidden_size,
            num_layers=num_layers,
            dropout=dropout if num_layers > 1 else 0.0,
            batch_first=True,
        )
        self.fc = nn.Sequential(
            nn.Linear(hidden_size, 32),
            nn.ReLU(),
            nn.Linear(32, output_size),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, seq_len, input_size)
        lstm_out, _ = self.lstm(x)
        # Take the last time step
        last_hidden = lstm_out[:, -1, :]
        return self.fc(last_hidden)


# ── Data Preparation ─────────────────────────────────────────────────


@dataclass
class TimeSeriesData:
    """Monthly aggregated time-series data point."""

    month: str  # YYYY-MM
    avg_price: float  # avg meter_sale_price_aed
    tx_count: int  # transaction count
    total_volume: float = 0.0  # sum of actual_worth


@dataclass
class ForecastRequest:
    """Parameters for a forecast run."""

    area: str | None = None
    property_type: str | None = None
    months_history: int = 24
    months_forecast: int = 6
    target: str = "avg_price"  # avg_price | tx_count | total_volume


@dataclass
class ForecastResult:
    """Output from a forecast run."""

    area: str | None = None
    property_type: str | None = None
    target: str = "avg_price"
    historical: list[dict] = field(default_factory=list)
    predictions: list[dict] = field(default_factory=list)
    model_metrics: dict = field(default_factory=dict)
    explanation: str | None = None
    generated_at: str = ""


# SQL to extract monthly aggregated data from rag_documents_raw
MONTHLY_AGG_SQL = """
WITH source_rows AS (
    SELECT rd.metadata
    FROM rag_documents_raw rd
    WHERE rd.source_object_key LIKE '%Transactions%'
      AND (
        $1::text IS NULL
        OR lower(COALESCE(
            NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
            NULLIF(btrim(rd.metadata->>'place_en'), ''),
            NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
            ''
        )) LIKE ('%' || lower($1) || '%')
      )
      AND (
        $2::text IS NULL
        OR lower(COALESCE(
            NULLIF(btrim(rd.metadata->>'property_type_en'), ''),
            NULLIF(btrim(rd.metadata->>'property_type'), ''),
            ''
        )) LIKE ('%' || lower($2) || '%')
      )
    ORDER BY rd.id DESC
    LIMIT $3::int
),
base AS (
    SELECT
        CASE
            WHEN COALESCE(sr.metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
            THEN to_date(sr.metadata->>'instance_date', 'DD-MM-YYYY')
            WHEN COALESCE(sr.metadata->>'transaction_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
            THEN to_date(sr.metadata->>'transaction_date', 'DD-MM-YYYY')
            ELSE NULL::date
        END AS tx_date,
        CASE
            WHEN regexp_replace(
                COALESCE(
                    NULLIF(sr.metadata->>'meter_sale_price', ''),
                    NULLIF(sr.metadata->>'meter_sale_price_aed', ''),
                    ''
                ), '[^0-9\\.-]', '', 'g'
            ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
            THEN regexp_replace(
                COALESCE(
                    NULLIF(sr.metadata->>'meter_sale_price', ''),
                    NULLIF(sr.metadata->>'meter_sale_price_aed', ''),
                    ''
                ), '[^0-9\\.-]', '', 'g'
            )::double precision
            ELSE NULL::double precision
        END AS meter_sale_price_aed,
        CASE
            WHEN regexp_replace(
                COALESCE(
                    NULLIF(sr.metadata->>'actual_worth', ''),
                    ''
                ), '[^0-9\\.-]', '', 'g'
            ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
            THEN regexp_replace(
                COALESCE(
                    NULLIF(sr.metadata->>'actual_worth', ''),
                    ''
                ), '[^0-9\\.-]', '', 'g'
            )::double precision
            ELSE NULL::double precision
        END AS actual_worth_aed
    FROM source_rows sr
)
SELECT
    to_char(date_trunc('month', tx_date)::date, 'YYYY-MM') AS month,
    AVG(meter_sale_price_aed)::double precision AS avg_price,
    COUNT(*)::int AS tx_count,
    COALESCE(SUM(actual_worth_aed), 0)::double precision AS total_volume
FROM base
WHERE tx_date IS NOT NULL
  AND meter_sale_price_aed IS NOT NULL
GROUP BY date_trunc('month', tx_date)::date
ORDER BY date_trunc('month', tx_date)::date ASC
"""

MAX_SCAN_ROWS = 1_000_000


async def fetch_monthly_data(
    conn,
    area: str | None = None,
    property_type: str | None = None,
    max_rows: int = MAX_SCAN_ROWS,
) -> list[TimeSeriesData]:
    """Fetch monthly aggregated transaction data from the database."""
    rows = await conn.fetch(
        MONTHLY_AGG_SQL,
        area or None,
        property_type or None,
        max_rows,
    )
    return [
        TimeSeriesData(
            month=str(r["month"]),
            avg_price=float(r["avg_price"] or 0.0),
            tx_count=int(r["tx_count"] or 0),
            total_volume=float(r["total_volume"] or 0.0),
        )
        for r in rows
    ]


# ── Feature Engineering ──────────────────────────────────────────────


def _build_features(
    data: list[TimeSeriesData],
    target: str = "avg_price",
    lookback: int = 6,
) -> tuple[np.ndarray, np.ndarray, float, float]:
    """Build LSTM input sequences with lag features.

    Returns:
        (X, y, mean, std) where X has shape (samples, lookback, features)
        and y has shape (samples, 1).
    """
    # Extract target series
    if target == "tx_count":
        values = np.array([d.tx_count for d in data], dtype=np.float32)
    elif target == "total_volume":
        values = np.array([d.total_volume for d in data], dtype=np.float32)
    else:
        values = np.array([d.avg_price for d in data], dtype=np.float32)

    # Normalize
    mean = float(np.mean(values))
    std = float(np.std(values))
    if std < 1e-8:
        std = 1.0
    normalized = (values - mean) / std

    # Add month-of-year seasonal feature
    months_num = []
    for d in data:
        try:
            m = int(d.month.split("-")[1])
        except (IndexError, ValueError):
            m = 1
        months_num.append(m)
    seasonal = np.array(months_num, dtype=np.float32) / 12.0

    # Build sequences: [normalized_price, seasonal_encoding]
    X_list, y_list = [], []
    for i in range(lookback, len(normalized)):
        price_seq = normalized[i - lookback : i]
        season_seq = seasonal[i - lookback : i]
        features = np.stack([price_seq, season_seq], axis=-1)  # (lookback, 2)
        X_list.append(features)
        y_list.append(normalized[i])

    if not X_list:
        return np.array([]), np.array([]), mean, std

    X = np.array(X_list, dtype=np.float32)
    y = np.array(y_list, dtype=np.float32).reshape(-1, 1)
    return X, y, mean, std


# ── Training ─────────────────────────────────────────────────────────


def _cache_key(area: str | None, property_type: str | None, target: str) -> str:
    raw = f"{area or 'all'}:{property_type or 'all'}:{target}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


def _model_cache_path(cache_key: str) -> Path:
    cache_dir = Path(settings.forecast_model_cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"lstm_{cache_key}.pt"


def train_model(
    data: list[TimeSeriesData],
    target: str = "avg_price",
    lookback: int = 6,
    epochs: int | None = None,
    lr: float | None = None,
) -> tuple[PriceLSTM, float, float, dict]:
    """Train an LSTM model on the provided time-series data.

    Returns:
        (model, mean, std, metrics)
    """
    if epochs is None:
        epochs = settings.forecast_epochs
    if lr is None:
        lr = settings.forecast_lr

    X, y, mean, std = _build_features(data, target=target, lookback=lookback)

    if len(X) < 4:
        raise ValueError(
            f"Insufficient data for training: need at least {lookback + 4} monthly "
            f"data points, got {len(data)}."
        )

    # Train/val split (80/20)
    split_idx = max(1, int(len(X) * 0.8))
    X_train, X_val = X[:split_idx], X[split_idx:]
    y_train, y_val = y[:split_idx], y[split_idx:]

    X_train_t = torch.tensor(X_train)
    y_train_t = torch.tensor(y_train)
    X_val_t = torch.tensor(X_val)
    y_val_t = torch.tensor(y_val)

    input_size = X.shape[2]  # number of features
    model = PriceLSTM(
        input_size=input_size,
        hidden_size=settings.forecast_hidden_size,
        num_layers=settings.forecast_num_layers,
    )
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    criterion = nn.MSELoss()

    best_val_loss = float("inf")
    patience_counter = 0
    patience = 15

    started = time.perf_counter()
    for epoch in range(epochs):
        model.train()
        optimizer.zero_grad()
        pred = model(X_train_t)
        loss = criterion(pred, y_train_t)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()

        # Validation
        model.eval()
        with torch.no_grad():
            val_pred = model(X_val_t)
            val_loss = criterion(val_pred, y_val_t).item()

        if val_loss < best_val_loss:
            best_val_loss = val_loss
            patience_counter = 0
        else:
            patience_counter += 1
            if patience_counter >= patience:
                logger.info("forecast_early_stop epoch=%d val_loss=%.6f", epoch, val_loss)
                break

    elapsed_ms = (time.perf_counter() - started) * 1000.0

    # Compute final metrics
    model.eval()
    with torch.no_grad():
        train_pred = model(X_train_t).numpy().flatten()
        val_pred_np = model(X_val_t).numpy().flatten() if len(X_val) > 0 else np.array([])

    # Denormalize for RMSE/MAE in original scale
    train_rmse = float(np.sqrt(np.mean((train_pred * std + mean - (y_train.flatten() * std + mean)) ** 2)))
    val_rmse = 0.0
    val_mae = 0.0
    if len(val_pred_np) > 0:
        val_actual = y_val.flatten() * std + mean
        val_predicted = val_pred_np * std + mean
        val_rmse = float(np.sqrt(np.mean((val_predicted - val_actual) ** 2)))
        val_mae = float(np.mean(np.abs(val_predicted - val_actual)))

    metrics = {
        "train_rmse": round(train_rmse, 2),
        "val_rmse": round(val_rmse, 2),
        "val_mae": round(val_mae, 2),
        "epochs_trained": epoch + 1,
        "training_ms": round(elapsed_ms, 1),
        "data_points": len(data),
        "sequences": len(X),
        "lookback": lookback,
    }
    logger.info(
        "forecast_trained target=%s data_points=%d epochs=%d train_rmse=%.2f val_rmse=%.2f elapsed_ms=%.1f",
        target, len(data), epoch + 1, train_rmse, val_rmse, elapsed_ms,
    )

    return model, mean, std, metrics


# ── Prediction ───────────────────────────────────────────────────────


def predict_future(
    model: PriceLSTM,
    data: list[TimeSeriesData],
    mean: float,
    std: float,
    target: str = "avg_price",
    months_ahead: int = 6,
    lookback: int = 6,
) -> list[dict]:
    """Generate N-month-ahead predictions using the trained LSTM model."""
    if target == "tx_count":
        values = np.array([d.tx_count for d in data], dtype=np.float32)
    elif target == "total_volume":
        values = np.array([d.total_volume for d in data], dtype=np.float32)
    else:
        values = np.array([d.avg_price for d in data], dtype=np.float32)

    normalized = (values - mean) / std

    months_num = []
    for d in data:
        try:
            m = int(d.month.split("-")[1])
        except (IndexError, ValueError):
            m = 1
        months_num.append(m)
    seasonal = np.array(months_num, dtype=np.float32) / 12.0

    # Start from the last `lookback` points
    recent_prices = list(normalized[-lookback:])
    recent_seasonal = list(seasonal[-lookback:])

    # Determine the starting month for predictions
    last_month = data[-1].month
    try:
        last_year, last_m = int(last_month[:4]), int(last_month[5:7])
    except (ValueError, IndexError):
        last_year, last_m = 2026, 1

    model.eval()
    predictions: list[dict] = []

    for step in range(months_ahead):
        # Next month
        next_m = last_m + step + 1
        next_year = last_year + (next_m - 1) // 12
        next_m = ((next_m - 1) % 12) + 1
        month_label = f"{next_year:04d}-{next_m:02d}"

        # Build input
        price_seq = np.array(recent_prices[-lookback:], dtype=np.float32)
        season_seq = np.array(recent_seasonal[-lookback:], dtype=np.float32)
        features = np.stack([price_seq, season_seq], axis=-1)
        x_tensor = torch.tensor(features).unsqueeze(0)  # (1, lookback, 2)

        with torch.no_grad():
            pred_norm = model(x_tensor).item()

        pred_value = pred_norm * std + mean

        # Ensure non-negative for prices/counts
        if target in ("avg_price", "tx_count", "total_volume"):
            pred_value = max(0.0, pred_value)

        predictions.append({
            "month": month_label,
            "predicted_value": round(pred_value, 2),
        })

        # Feed prediction back for next step
        recent_prices.append(pred_norm)
        recent_seasonal.append(next_m / 12.0)

    return predictions


# ── Cache Management ─────────────────────────────────────────────────


def save_model(
    model: PriceLSTM,
    mean: float,
    std: float,
    metrics: dict,
    cache_key: str,
) -> Path:
    """Save a trained model to disk."""
    path = _model_cache_path(cache_key)
    torch.save({
        "model_state_dict": model.state_dict(),
        "mean": mean,
        "std": std,
        "metrics": metrics,
        "input_size": model.lstm.input_size,
        "hidden_size": model.hidden_size,
        "num_layers": model.num_layers,
        "saved_at": datetime.utcnow().isoformat(),
    }, path)
    logger.info("forecast_model_saved path=%s", path)
    return path


def load_model(cache_key: str) -> tuple[PriceLSTM, float, float, dict] | None:
    """Load a cached model from disk. Returns None if not found."""
    path = _model_cache_path(cache_key)
    if not path.exists():
        return None
    try:
        checkpoint = torch.load(path, map_location="cpu", weights_only=False)
        model = PriceLSTM(
            input_size=checkpoint.get("input_size", 2),
            hidden_size=checkpoint.get("hidden_size", 64),
            num_layers=checkpoint.get("num_layers", 2),
        )
        model.load_state_dict(checkpoint["model_state_dict"])
        model.eval()
        logger.info("forecast_model_loaded path=%s", path)
        return model, checkpoint["mean"], checkpoint["std"], checkpoint.get("metrics", {})
    except Exception as exc:
        logger.warning("forecast_model_load_failed path=%s error=%s", path, exc)
        return None


# ── Orchestrator ─────────────────────────────────────────────────────


async def run_forecast(
    conn,
    req: ForecastRequest,
    force_retrain: bool = False,
) -> ForecastResult:
    """Full forecast pipeline: fetch data -> train/load model -> predict.

    This is the main entry point called by the API layer.
    """
    started = time.perf_counter()

    # Step 1: Fetch historical data
    data = await fetch_monthly_data(
        conn,
        area=req.area,
        property_type=req.property_type,
    )

    if len(data) < settings.forecast_lookback + 4:
        return ForecastResult(
            area=req.area,
            property_type=req.property_type,
            target=req.target,
            historical=[{"month": d.month, "value": getattr(d, req.target)} for d in data],
            predictions=[],
            model_metrics={"error": f"Insufficient data: {len(data)} months (need {settings.forecast_lookback + 4}+)"},
            generated_at=datetime.utcnow().isoformat(),
        )

    # Trim to requested history window
    if req.months_history and len(data) > req.months_history:
        data = data[-req.months_history:]

    # Step 2: Try loading cached model
    key = _cache_key(req.area, req.property_type, req.target)
    cached = None if force_retrain else load_model(key)

    if cached is not None:
        model, mean, std, train_metrics = cached
        train_metrics["cache_hit"] = True
    else:
        # Step 3: Train new model
        model, mean, std, train_metrics = train_model(
            data,
            target=req.target,
            lookback=settings.forecast_lookback,
        )
        train_metrics["cache_hit"] = False
        # Save for next time
        save_model(model, mean, std, train_metrics, key)

    # Step 4: Predict
    predictions = predict_future(
        model,
        data,
        mean,
        std,
        target=req.target,
        months_ahead=req.months_forecast,
        lookback=settings.forecast_lookback,
    )

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    train_metrics["total_forecast_ms"] = round(elapsed_ms, 1)

    # Step 5: Build result
    target_field = req.target
    historical = [
        {"month": d.month, "value": round(getattr(d, target_field), 2)}
        for d in data
    ]

    return ForecastResult(
        area=req.area,
        property_type=req.property_type,
        target=req.target,
        historical=historical,
        predictions=predictions,
        model_metrics=train_metrics,
        generated_at=datetime.utcnow().isoformat(),
    )


async def explain_forecast(
    result: ForecastResult,
) -> str:
    """Use LLM to generate a human-readable explanation of the forecast."""
    from app.ollama import _llm_chat

    if not result.predictions:
        return "Insufficient data to generate a forecast."

    hist_summary = result.historical[-6:] if len(result.historical) > 6 else result.historical
    pred_summary = result.predictions

    target_label = {
        "avg_price": "average price per square meter (AED)",
        "tx_count": "monthly transaction count",
        "total_volume": "total transaction volume (AED)",
    }.get(result.target, result.target)

    context = (
        f"Area: {result.area or 'All Dubai'}\n"
        f"Property type: {result.property_type or 'All types'}\n"
        f"Metric: {target_label}\n"
        f"Recent history (last months): {json.dumps(hist_summary)}\n"
        f"Predictions (next months): {json.dumps(pred_summary)}\n"
        f"Model accuracy (val RMSE): {result.model_metrics.get('val_rmse', 'N/A')}\n"
    )

    messages = [
        {
            "role": "system",
            "content": (
                "You are a Dubai real estate market analyst. "
                "Given the historical data and LSTM model predictions below, "
                "write a brief 3-4 sentence market outlook summary. "
                "Mention the trend direction, key numbers, and any caveats. "
                "Always note that predictions are model-based estimates and "
                "should be verified with market experts."
            ),
        },
        {"role": "user", "content": context},
    ]

    try:
        explanation = _llm_chat(messages, max_tokens_override=300, purpose="forecast_explain")
        return explanation.strip()
    except Exception as exc:
        logger.warning("forecast_explain_failed error=%s", exc)
        return "Forecast generated successfully. Please consult a market expert for interpretation."
