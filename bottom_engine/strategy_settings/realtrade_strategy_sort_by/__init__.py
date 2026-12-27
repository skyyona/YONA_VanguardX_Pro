from __future__ import annotations

from bottom_engine.strategy_settings.realtrade_strategy_sort_by.mode_config_base import ModeConfig
from bottom_engine.strategy_settings.realtrade_strategy_sort_by.mode_24h_ticker import CONFIG as _CFG_24H
from bottom_engine.strategy_settings.realtrade_strategy_sort_by.mode_sharp_rise import CONFIG as _CFG_RISE
from bottom_engine.strategy_settings.realtrade_strategy_sort_by.mode_sharp_decline import CONFIG as _CFG_DECLINE
from bottom_engine.strategy_settings.realtrade_strategy_sort_by.mode_volatility import CONFIG as _CFG_VOLATILITY
from bottom_engine.strategy_settings.realtrade_strategy_sort_by.mode_4tf_optim import CONFIG as _CFG_4TF
from bottom_engine.strategy_settings.realtrade_strategy_sort_by.mode_newly_listed import CONFIG as _CFG_NEWLY

MODE_CONFIG: dict[str, ModeConfig] = {
    "24h Ticker":       _CFG_24H,
    "Sharp rise":       _CFG_RISE,
    "Sharp decline":    _CFG_DECLINE,
    "Volatility":       _CFG_VOLATILITY,
    "4TF Optimization": _CFG_4TF,
    "Newly Listed":     _CFG_NEWLY,
}

_DEFAULT_CONFIG = MODE_CONFIG["24h Ticker"]


def get_mode_config(sort_mode: str) -> ModeConfig:
    return MODE_CONFIG.get(sort_mode, _DEFAULT_CONFIG)


def k_entry_limits(params) -> tuple[float, float]:
    """G_K 진입 허용 5m K 한도 (롱 최대, 숏 최소) — 전략 팝업 '진입 허용 한도' 저장값, 없으면 모드 기본값.
    방향이 막힌 쪽(롱 전용 모드의 숏 등)은 모드 값 그대로 (G0이 먼저 막음). 실거래·백테스트·중단 3열 공용."""
    cfg = get_mode_config(params.sort_mode)
    k_long_max  = (cfg.k_long_max if params.k_long_entry is None or cfg.direction_bias == "short_only"
                   else float(params.k_long_entry))
    k_short_min = (cfg.k_short_min if params.k_short_entry is None or cfg.direction_bias == "long_only"
                   else float(params.k_short_entry))
    return k_long_max, k_short_min
