"""Tests for the LSTM forecast engine (BE-AI-01)."""

import numpy as np
import pytest
import torch

from app.forecast import (
    ForecastRequest,
    PriceLSTM,
    TimeSeriesData,
    _build_features,
    _cache_key,
    predict_future,
    train_model,
)


# ── Model Architecture Tests ─────────────────────────────────────────


def test_price_lstm_forward_shape():
    model = PriceLSTM(input_size=2, hidden_size=32, num_layers=1)
    x = torch.randn(4, 6, 2)  # batch=4, seq=6, features=2
    out = model(x)
    assert out.shape == (4, 1)


def test_price_lstm_forward_deterministic():
    model = PriceLSTM(input_size=2, hidden_size=16, num_layers=1)
    model.eval()
    x = torch.randn(1, 6, 2)
    with torch.no_grad():
        out1 = model(x)
        out2 = model(x)
    assert torch.allclose(out1, out2)


def test_price_lstm_multilayer():
    model = PriceLSTM(input_size=2, hidden_size=32, num_layers=3, dropout=0.1)
    x = torch.randn(2, 8, 2)
    out = model(x)
    assert out.shape == (2, 1)


# ── Feature Engineering Tests ────────────────────────────────────────


def _make_data(n: int, base_price: float = 1000.0) -> list[TimeSeriesData]:
    """Generate synthetic monthly data."""
    data = []
    for i in range(n):
        year = 2024 + i // 12
        month = (i % 12) + 1
        # Simulate a slight upward trend with seasonal variation
        price = base_price + i * 10.0 + 50.0 * np.sin(2 * np.pi * month / 12)
        data.append(TimeSeriesData(
            month=f"{year:04d}-{month:02d}",
            avg_price=price,
            tx_count=100 + i * 2,
            total_volume=price * (100 + i * 2),
        ))
    return data


def test_build_features_shape():
    data = _make_data(18)
    X, y, mean, std = _build_features(data, target="avg_price", lookback=6)
    assert X.shape == (12, 6, 2)  # 18 - 6 = 12 sequences
    assert y.shape == (12, 1)
    assert std > 0


def test_build_features_normalized():
    data = _make_data(12)
    X, y, mean, std = _build_features(data, target="avg_price", lookback=4)
    # Check that the price feature is roughly normalized
    price_values = X[:, :, 0].flatten()
    assert abs(np.mean(price_values)) < 2.0  # should be near 0
    assert np.std(price_values) < 3.0  # should be near 1


def test_build_features_tx_count_target():
    data = _make_data(12)
    X, y, mean, std = _build_features(data, target="tx_count", lookback=4)
    assert X.shape[0] == 8  # 12 - 4
    assert mean > 0


def test_build_features_insufficient_data():
    data = _make_data(3)
    X, y, mean, std = _build_features(data, target="avg_price", lookback=6)
    assert len(X) == 0


def test_build_features_seasonal_encoding():
    data = _make_data(12)
    X, y, mean, std = _build_features(data, target="avg_price", lookback=4)
    # Second feature channel is seasonal (month/12)
    seasonal = X[:, :, 1]
    assert seasonal.min() >= 0.0
    assert seasonal.max() <= 1.0


# ── Training Tests ───────────────────────────────────────────────────


def test_train_model_basic():
    data = _make_data(24)
    model, mean, std, metrics = train_model(
        data, target="avg_price", lookback=6, epochs=20, lr=0.01
    )
    assert isinstance(model, PriceLSTM)
    assert mean > 0
    assert std > 0
    assert metrics["epochs_trained"] > 0
    assert metrics["data_points"] == 24
    assert "train_rmse" in metrics
    assert "val_rmse" in metrics


def test_train_model_insufficient_data():
    data = _make_data(5)
    with pytest.raises(ValueError, match="Insufficient data"):
        train_model(data, target="avg_price", lookback=6)


def test_train_model_tx_count():
    data = _make_data(24)
    model, mean, std, metrics = train_model(
        data, target="tx_count", lookback=4, epochs=10, lr=0.01
    )
    assert isinstance(model, PriceLSTM)
    assert metrics["data_points"] == 24


# ── Prediction Tests ─────────────────────────────────────────────────


def test_predict_future_shape():
    data = _make_data(24)
    model, mean, std, _ = train_model(
        data, target="avg_price", lookback=6, epochs=20, lr=0.01
    )
    predictions = predict_future(
        model, data, mean, std, target="avg_price", months_ahead=6, lookback=6
    )
    assert len(predictions) == 6
    assert all("month" in p and "predicted_value" in p for p in predictions)


def test_predict_future_months_labels():
    data = _make_data(24)  # Ends at 2025-12
    model, mean, std, _ = train_model(
        data, target="avg_price", lookback=6, epochs=10, lr=0.01
    )
    predictions = predict_future(
        model, data, mean, std, target="avg_price", months_ahead=3, lookback=6
    )
    assert predictions[0]["month"] == "2026-01"
    assert predictions[1]["month"] == "2026-02"
    assert predictions[2]["month"] == "2026-03"


def test_predict_future_non_negative():
    data = _make_data(24)
    model, mean, std, _ = train_model(
        data, target="avg_price", lookback=6, epochs=20, lr=0.01
    )
    predictions = predict_future(
        model, data, mean, std, target="avg_price", months_ahead=12, lookback=6
    )
    assert all(p["predicted_value"] >= 0 for p in predictions)


# ── Utility Tests ────────────────────────────────────────────────────


def test_cache_key_deterministic():
    k1 = _cache_key("Business Bay", "Apartment", "avg_price")
    k2 = _cache_key("Business Bay", "Apartment", "avg_price")
    assert k1 == k2


def test_cache_key_different_for_different_inputs():
    k1 = _cache_key("Business Bay", "Apartment", "avg_price")
    k2 = _cache_key("Dubai Marina", "Villa", "tx_count")
    assert k1 != k2


def test_cache_key_none_handling():
    k = _cache_key(None, None, "avg_price")
    assert len(k) == 12
