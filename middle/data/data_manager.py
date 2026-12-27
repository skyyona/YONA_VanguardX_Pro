"""
middle/data/data_manager.py
중단 모듈 실데이터 코디네이터 (DataManager)

역할:
  · 전체 ticker 주기적 갱신 (30초마다, 백그라운드 스레드)
  · 선택된 심볼 상세 데이터 온디맨드 갱신
  · get_ind(symbol) → SYMBOL_IND 포맷 dict  (middle_panel.py 하위 호환)
  · get_ranking_rows() → 실데이터 랭킹 행 목록 (11-tuple 리스트)
  · get_ohlcv(symbol, interval, n) → generate_ohlcv() 호환 dict 리스트
  · get_chart_bars(symbol, interval) → 2열 Coin Chart 실시간 봉 (마감 봉 + 진행 중 봉, 캐시 불변)
"""
from __future__ import annotations

import logging
import statistics
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# ── 배경 갱신 주기 상수 ────────────────────────────────────────
_TICKER_INTERVAL_SEC = 5   # ticker 갱신 (초) — 5초마다 전체 변동률 갱신
_STAGE2_INTERVAL = 60    # 경량 갱신: L/S·FR·OI (초) — Rate Limit 예산 확보 (15→60)
# STAGE2 대상 심볼 수는 100 고정.
# 축소 시 대상 밖 심볼은 갱신이 늦어지는 게 아니라 아예 되지 않으며,
# long_ratio(50.0)/funding_rate(0.0)/oi_change(0.0) 기본값으로 영구 채점된다.
# 이 3개 필드는 sharp_rise·sharp_decline·fourtf·newlisted·player 5개 스코어러가 모두 사용한다.
_STAGE2_TOPN     = 100
_G2_RSI_BARS     = 14 + 5   # M4 준비 G2: 15m 마감 봉 19개 RSI(14) — trading_engine·backtest_runner G2와 동일
_STAGE3_INTERVAL = 60    # klines 갱신: 4TF OHLCV+지표 (초)
# STAGE3 봉 마감 맞춤·새 봉만 받기 (2026-11-16) — 바이낸스 IP 사용량 1분 약 1,200 → 마감된 시간 단위만·새 봉만
_STAGE3_DELAY_MS    = 8_000    # 매분 0초 + 8초 실행 (마감 봉 조회 가능 실측 약 7초)
_STAGE3_RETRY_UNTIL = 50_000   # 새 봉 미게시 시 같은 분 안 재시도 한도 (분 시작 후 50초)
_KLINES_INCR_LIMIT  = 3        # 새 봉만 받을 때 요청 봉 수 (마감 2개 + 진행 1개, 가중치 1)
_TF_MS: dict[str, int] = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
                          "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}
_LOOP_BASE       = 5     # 루프 기본 단위 (초) — TICKER_INTERVAL과 동기화
_SPREAD_INTERVAL = 60    # 호가 스프레드 표본 주기 (초) — bookTicker 전체 1회 가중치 5
_SPREAD_SAMPLES  = 10    # 심볼별 보관 표본 수 → 최근 10분 중앙값 (배정 단계 스프레드 필터)
_STAGE2_WORKERS  = 5     # 경량 갱신 병렬 스레드 수 (3→5: 15초 주기 여유 확보)
_STAGE3_WORKERS  = 7     # klines 갱신 병렬 스레드 수 (3→7: 34초→15초)
# STAGE3에서 갱신할 TF (단기 1m·3m·5m·15m + 일일 1h·4h·1d — middle.analysis.trend 추세 판정)
_KLINES_TFS      = ("1m", "3m", "5m", "15m", "1h", "4h", "1d")
# klines 요청 봉 수 — STAGE3·_refresh_detail·get_ohlcv 세 경로 공통 (미완성 봉 제외 → 마감 봉 = 요청 − 1).
# 경로마다 다르면 같은 TF 캐시를 번갈아 덮어써 지표가 갱신마다 달라진다 (기존 15m 59/79봉).
# 단기 1m·3m·5m·15m 200 → 199봉: StochRSI(G1·G_K·KD 익절·G6)가 백테스트(전체 기록)와 일치 —
#   stochrsi_window_check.py: 15m 59봉 교차 0.73%·79봉 0.15% → 199봉 0.02% 불일치 (5m 59봉 Zone 7.11% → ≈0).
# 1h 200 → 199봉: EMA50(G_ema)·ATR%(G4·G8 청산 근접)·StochRSI(G7.5)가 백테스트와 일치 —
#   59봉 대비 G_ema 불일치 5.30% → 0.00%, ATR% 최대 7.21% → 0.06%, G7.5 기여 1.07% → 0.03% (79봉이면 G_ema 2.43% 잔존).
# 4h·1d 80 → 79봉: G7.5 기여 1.8% → 0.3% (2026-11-01 실측, 59봉 대비).
# 요청 가중치 limit<100 = 1, 100~499 = 2 → 종목당 12 (상위 100 STAGE3 1회 1,200).
_KLINES_LIMITS: dict[str, int] = {
    "1m": 200, "3m": 200, "5m": 200, "15m": 200, "1h": 200,
    "4h": 80,  "1d": 80,
}
# VWAP·5m ATR%는 5m 봉 전체를 쓰지 않고 최근 79봉 창 (VWAP 표시·5m ATR% 손절 제안 값 불변 — 상세 갱신 기존 값)
# STAGE3·상세 갱신 공용 (2026-11-29: 기존 STAGE3 59봉 → 같은 봉에서 VWAP 위치 15.8% 다름, 마지막에 쓴 경로 값이 표시됨)
_VWAP_ATR5M_BARS = 79
_CHART_CLOSED_KEEP      = 250  # 2열 차트 WS 마감 봉 보관 수 (분봉별) — 캐시 200봉 + 여유
# 2열 차트 전용 봉 수 (2026-11-25 사용자 결정) — 4h·1d 공용 캐시 80봉(1열 일일 추세·엔진 G7.5 기준, 변경 불가)으로는
# EMA50 시작값 영향이 남음 → 차트용으로 251봉(마감 250) 따로 받음. 150종목 4h 실측 표시 60봉 EMA50 오차
# 95% 기준 최대 9.57% → 0.008% (r3_ema_measure_20261125.log). 가중치 2 — 차트 종목·분봉당 1회.
_CHART_HIST_LIMITS: dict[str, int] = {"4h": 251, "1d": 251}
_CHART_LIVE_GRACE_MS    = 10_000  # 진행 중 봉 기간이 끝난 뒤 마감 봉(WS 0.01~3초 도착) 대기 한도 — 넘으면 낡은 봉으로 버림
# 가격 예고 — 별도 조회 (위 _KLINES_LIMITS 5m 200은 엔진 지표·백테스트 일치 값이라 변경하지 않음)
_FORECAST_CYCLE_MS   = 900_000     # 15분 봉 마감마다
_FORECAST_DELAY_MS   = 240_000     # 마감 후 240초 — 해당 시각 OI(limit 290 조회) 게시: 90초 63~74%·180초 72~82%·240초 100% (2026-11-11 실측 3회, 24h 상위 100)
_FORECAST_TOPN       = 100         # 1열 24h Ticker 목록 (24h 변동률 상위 100)
_FORECAST_WORKERS    = 3
_FORECAST_BARS_LIMIT = 300         # 마감 299봉 ≥ 지표 필요 289 (가중치 2)
_FORECAST_OI_LIMIT   = 290         # 24h OI (futures/data, 가중치 0·IP 1,000회/5분 — 15분 1회 종목당 1회)
_OHLCV_RETRY_SEC     = 30          # get_ohlcv 빈 결과 뒤 재조회 대기 (초)
_FORECAST_KEEP_MS    = 1_800_000   # 조회 실패·일시 부족 시 직전 정상 판정 유지 한도 (30분 — 15분 주기 1회 실패 허용)
# ── 단계별 필드 소유권 ────────────────────────────────────────
# 각 갱신 단계는 자기가 담당하는 필드만 캐시에 병합한다.
# 통째 교체 방식은 네트워크 대기 중 다른 단계가 쓴 결과를 되돌린다.
_STAGE2_FIELDS = ("long_ratio", "funding_rate", "oi_change", "oi_change_1h", "_stage2_ready", "_ls_ts", "_fr_ts",
                  "_oi_ts", "_oi_1h_ok")
# 채점용 롱숏·FR이 실제 값으로 인정되는 최대 경과 (초) — STAGE2 3회 주기: 연속 2회 조회 실패까지 직전 실제 값 사용 (2026-11-16 H)
_DERIV_FRESH_SEC = 180.0
_STAGE3_FIELDS = (
    "atr", "atr_pct", "atr_pct_5m", "vss", "bpr", "price_change_pct", "rsi", "_bars_1h",
    "pattern", "align", "e5", "e10", "e20", "e50",
    "volume_ratio", "swing_bull", "swing_bear", "vwap", "_data_ready", "_atr_ready", "high_24h_pct",
    "tf1", "tf3", "tf5", "tf15", "tf1h", "tf4h", "tf1d",
)
_ATR_MIN_BARS = 15   # 1h ATR%(14) 계산 최소 마감 봉 수 — 미만이면 AtrPercent 0.0 (V4: '데이터 부족' 표시)

from core import rate_gate
from middle.api.binance_client import MiddleBinanceClient
from middle.data.ticker_data import TickerData
from middle.data.websocket_ticker import WebSocketTicker
from middle.data.websocket_klines import WebSocketKlines
from middle.data.ohlcv_data import OHLCVData
from middle.data.funding_rate_data import FundingRateFetcher
from middle.data.open_interest_data import OpenInterestFetcher
from middle.data.longshort_data import LongShortFetcher
from middle.models import OHLCVBar, SymbolTicker, FundingRateData, LongShortData
from middle.analysis.forecast import compute_features, Forecaster, INSUFFICIENT_TEXT, log_path as forecast_log_path
# M4 준비(1열) = 엔진 M4Entry와 같은 G2 RSI 함수·같은 모드 설정(use_macro) — 엔진 모듈은 중단을 import하지 않음(순환 없음)
from bottom_engine.strategy.rsi_divergence import calc_rsi_series
from bottom_engine.strategy_settings.strategy_loader import StrategyLoader
from bottom_engine.strategy_settings.realtrade_strategy_sort_by import get_mode_config, MODE_CONFIG, k_entry_limits
from bottom_engine.engine_core.sl_calculator import SLCalculator
from bottom_engine.models import PositionSide, ProhibitionFlags
from bottom_engine.prohibition_settings.prohibition_filter import ProhibitionFilter
from bottom_engine.constants import _FR_THRESHOLD, _LIQ_GAUGE_MAX

from middle.col3_analysis_panels.technical_analysis.rsi import RSI
from middle.col3_analysis_panels.technical_analysis.bpr import BPR
from middle.col3_analysis_panels.technical_analysis.vss import VSS
from middle.analysis.atr_percent import AtrPercent
from middle.col3_analysis_panels.technical_analysis.ema_alignment import EMAAlignment
from middle.col3_analysis_panels.technical_analysis.vwap import VWAP
from middle.col3_analysis_panels.technical_analysis.candle_pattern import CandlePattern
from middle.col2_chart_indicators.mtf_stochrsi import StochRSI, StochRSIResult
from middle.col2_chart_indicators.divergence_detector import DivergenceDetector
from middle.col2_chart_indicators.macro_4tf_entry import engine_macro_score
from middle.col3_analysis_panels.derivative_analysis.liquidation_proximity import LiquidationProximityPanel
from middle.analysis.tag_detector import TagDetector, TagDetectionResult
from middle.analysis.number_text import digits_vs

# ── 색상 상수 (middle_panel.py 와 동일 팔레트) ─────────────────
_POS  = "#11de93"
_NEG  = "#ff007a"
_ORA  = "#FF8C25"
_YEL  = "#FFD700"
_DIM  = "#555555"
_BLU  = "#4EA1FF"
_LGR  = "#8ad7b5"

# StochRSI detail TFs
_DETAIL_TFS = ("1m", "3m", "5m", "15m", "1h", "4h", "1d")

# 선택 심볼 갱신 쿨다운 (초)
_DETAIL_COOLDOWN = 3   # 동일 심볼 재클릭 쿨다운 10초→3초 (반응성 개선)


def _dir_col(direction: str) -> str:
    if direction == "▲": return _POS
    if direction == "▼": return _NEG
    return _YEL


def _fmt_elapsed(seconds: float) -> str:
    """교차 후 경과 시간 포맷."""
    if seconds < 60:   return "방금"
    if seconds < 3600: return f"{int(seconds // 60)}분 전"
    return f"{int(seconds // 3600)}시간 전"


def _state_since(bars: list[OHLCVBar], ks: list[float]) -> tuple[int, bool] | None:
    """StochRSI 방향(K−D ≥ MIN_SPREAD ▲/▼)이 실제로 시작된 봉의 마감 시각(ms)과 하한 여부 — 방향 없음(↔)·계산 불가 → None.
    ks = calculate_with_series() K 시리즈 (ks[i] ↔ bars[len(bars) - len(ks) + i]).
    받은 봉 전체가 같은 방향이면 받은 첫 봉 — 실제 시작은 그 이전이라 하한 True (화면 '≥' 표시, 2026-12-07)."""
    if len(ks) < StochRSI.SMOOTH_D:
        return None
    ds = StochRSI._sma(ks, StochRSI.SMOOTH_D)
    pairs = list(zip(ks[len(ks) - len(ds):], ds))   # 같은 봉의 (K, D)
    cur = StochRSI._classify(*pairs[-1])
    if cur == "↔":
        return None
    i = len(pairs) - 1
    while i > 0 and StochRSI._classify(*pairs[i - 1]) == cur:
        i -= 1
    return bars[len(bars) - len(pairs) + i].close_time + 1, i == 0


def _state_elapsed(bars: list[OHLCVBar], ks: list[float], now_ms: int) -> str | None:
    """StochRSI 방향(K−D ≥ MIN_SPREAD ▲/▼)이 실제로 시작된 봉의 마감부터 경과 (2026-11-28).
    백테스트 tf5 교차 추적(backtest_runner: 방향이 처음 나타난 1m 봉 시각부터, _bt_fmt_elapsed)과 같은 정의·형식.
    기존은 앱이 그 방향을 처음 본 시각부터 → START 직후·처음 보는 종목은 실제 10일 된 방향도 '방금'·'1분 전'
    (엔진 G6 품질 등급 지속성 점수가 백테스트와 달랐음, 실측 처음 볼 때 71%).
    ks = calculate_with_series() K 시리즈 (ks[i] ↔ bars[len(bars) - len(ks) + i]). 방향 없음(↔)·계산 불가 → None.
    받은 봉 전체가 같은 방향이면 받은 첫 봉부터 (실제는 그 이상)."""
    since = _state_since(bars, ks)
    if since is None:
        return None
    return _fmt_elapsed(max(0.0, (now_ms - since[0]) / 1000.0))


def _days_since_listing(onboard_date_ms: int) -> int:
    """상장 후 경과일 (소수점 버림) — onboard_date_ms: exchangeInfo symbols[i].onboardDate (Unix ms).
    엔진 신규 상장 금지(G8 common_new) 판정 입력(_days_listed)이자 Newly Listed·신규 배지 기준."""
    diff_ms = int(time.time() * 1000) - onboard_date_ms
    return max(0, diff_ms // (24 * 60 * 60 * 1000))


def _build_onboard_map(exchange_info: dict) -> dict[str, int]:
    """exchangeInfo 응답에서 symbol → onboardDate(ms) 매핑 생성."""
    result: dict[str, int] = {}
    for sym_info in exchange_info.get("symbols", []):
        symbol = sym_info.get("symbol", "")
        onboard = sym_info.get("onboardDate")
        if symbol and onboard:
            result[symbol] = int(onboard)
    return result


_NEWLY_MAX_DAYS = 30   # 신규 상장 판정 상한 (일) — Newly Listed 목록·갱신 대상 공용
# 주식·ETF (exchangeInfo underlyingType) — Pending Listing 제외·유형 배지 기준
_EQUITY_TYPES = frozenset({"EQUITY", "HK_EQUITY", "KR_EQUITY", "CN_EQUITY"})
# TradFi 계약 (exchangeInfo contractType) — 주식·ETF·원자재·FX·상장 전 주식(Pre-IPO) 전부.
#   Newly Listed 목록·추가 갱신 대상에서 제외 (2026-11-16 결정 ③ 주식·ETF → 2026-11-17 TradFi 전체로 확대).
#   상장 전 코인(PREMARKET·contractType PERPETUAL, 예: PREDICT)은 일반 코인 선물이라 포함 (사용자 선택 11-17)
_TRADFI_CONTRACT = "TRADIFI_PERPETUAL"


def _build_tradfi_set(exchange_info: dict) -> set[str]:
    """exchangeInfo 응답에서 TradFi 계약 심볼 집합 (contractType == TRADIFI_PERPETUAL)."""
    return {s.get("symbol", "") for s in exchange_info.get("symbols", [])
            if s.get("contractType") == _TRADFI_CONTRACT and s.get("symbol")}


def _has_newer(cur: dict, bars: dict) -> bool:
    """캐시(cur)에 bars보다 최신 마감 봉이 있는 TF가 하나라도 있으면 True — 늦게 도착한 오래된 봉의 덮어쓰기 방지."""
    for tf, cb in cur.items():
        nb = bars.get(tf)
        if cb and (not nb or cb[-1].close_time > nb[-1].close_time):
            return True
    return False


def _latest_close_ms(tf: str, now_ms: int) -> int:
    """now_ms 기준 마지막 마감 봉의 마감 시각(+1ms = 진행 중 봉 open_time). 바이낸스 봉 경계 = UTC epoch 배수."""
    step = _TF_MS[tf]
    return now_ms // step * step


def _splice_bars(cur: list, new: list, need: int) -> list | None:
    """저장 마감 봉 cur 뒤에 new의 새 마감 봉을 이어붙여 최근 need개 유지 (전체 조회와 같은 목록).
    새 봉 없음 → cur 그대로. 이어지지 않음(빠진 봉) → None (호출부가 전체 조회)."""
    last = cur[-1].close_time
    fresh = [b for b in new if b.close_time > last]
    if not fresh:
        return cur
    prev = last
    for b in fresh:
        if b.open_time != prev + 1:
            return None
        prev = b.close_time
    return (cur + fresh)[-need:]


def _detect_player(ind: dict) -> TagDetectionResult:
    """Player 태그 — 캐시 지표 7개 입력. 화면 Player 표시(get_player)와 엔진 G8 금지 키(_set_g8_inputs)가 같이 사용 (R2 —
    기존: 금지 키만 따로 반올림해 STAGE2가 원값으로 저장한 OI 10.004%에서 화면 '세력 매집'·금지 판정 통과)."""
    return TagDetector.detect(
        long_pct      = ind.get("long_ratio",       50.0),
        fr_pct        = ind.get("funding_rate",      0.0),
        oi_change_pct = ind.get("oi_change",         0.0),
        vss           = ind.get("vss",               1.0),
        bpr           = ind.get("bpr",               0.5),
        atr_pct       = ind.get("atr",               2.0),
        price_chg_pct = ind.get("price_change_pct",  0.0),
    )


def _apply_liq(ind: dict) -> None:
    """갱신 대상 행 청산 근접도 — 상세 경로(_compute_detail)와 같은 함수·입력(1h ATR%·FR%·롱 비율).
    STAGE2(FR·롱 비율)와 STAGE3(1h ATR%)가 모두 반영된 뒤에만 계산 — 그 전에는 기본값(±2.0) 유지."""
    if ind.get("_data_ready") and ind.get("_stage2_ready"):
        liq = LiquidationProximityPanel.estimate(ind["atr_pct"], ind["funding_rate"], ind["long_ratio"])
        ind["liq_long_pct"]  = liq.liq_long_pct
        ind["liq_short_pct"] = liq.liq_short_pct


def _read_logged_times(path: Path, tail_bytes: int = 262_144) -> dict[str, int]:
    """가격 예고 기록 파일 끝부분(약 256KB ≈ 최근 2,500행 · 15분 100행 기준 약 6시간)의 종목별 마지막 판정 시각.
    파일 없음·읽기 실패 → 빈 dict. 형식이 다른 줄(헤더·잘린 첫 줄)은 건너뛴다."""
    out: dict[str, int] = {}
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return out
    if size > tail_bytes and lines:
        lines = lines[1:]                    # 중간부터 읽은 첫 줄은 잘렸을 수 있음
    for line in lines:
        parts = line.split(",", 2)
        if len(parts) < 3:
            continue
        try:
            t = int(parts[0])
        except ValueError:
            continue
        if t > out.get(parts[1], 0):
            out[parts[1]] = t
    return out


def _stoch_tf_dict(r: StochRSIResult | None, bars: list[OHLCVBar] = (), ks: list[float] = (),
                   now_ms: int = 0, recent_volumes: list[float] = ()) -> dict:
    """StochRSIResult → tf dict (SYMBOL_IND 포맷) — 상세 갱신·STAGE3 공용 (2026-12-07: 같은 코드 두 곳 통합).
    r 없음(봉 부족·계산 불가) → 기본값. elapsed = 엔진 G6·백테스트 공용 문자열(_state_elapsed),
    since·since_floor = 방향 시작 시각(ms)·하한 여부 — 2열 MTF 탭이 1초마다 경과를 다시 계산하는 데 사용."""
    if r is None:
        return {"dir": "↔", "col": _YEL, "k": 50.0, "d": 50.0,
                "elapsed": None, "div": None, "since": None, "since_floor": False,
                "k_series": [], "d_series": [], "recent_volumes": []}
    ks = list(ks)
    since = _state_since(bars, ks)
    ds = StochRSI._sma(ks, StochRSI.SMOOTH_D) if len(ks) >= StochRSI.SMOOTH_D else []
    return {"dir": r.direction, "col": _dir_col(r.direction),
            "k": r.k, "d": r.d,
            "elapsed": _state_elapsed(bars, ks, now_ms), "div": DivergenceDetector.detect(bars, ks),
            "since": since[0] if since else None, "since_floor": bool(since and since[1]),
            "k_series": ks[-40:], "d_series": ds[-40:], "recent_volumes": list(recent_volumes)}


class MiddleDataManager:
    """중단 모듈 전체 데이터 파이프라인 코디네이터."""

    def __init__(self) -> None:
        self._client    = MiddleBinanceClient()
        self._tkr_svc   = TickerData(self._client)
        self._ohlcv_svc = OHLCVData(self._client)
        self._fr_svc    = FundingRateFetcher(self._client)
        self._oi_svc    = OpenInterestFetcher(self._client)
        self._ls_svc    = LongShortFetcher(self._client)

        # ── 캐시 ───────────────────────────────────────────────
        self._tickers:         list[SymbolTicker]         = []   # API 응답 원본 순서
        self._sorted_tickers:  list[SymbolTicker]         = []   # 거래량 내림차순 정렬
        self._tkr_map:         dict[str, SymbolTicker]    = {}
        self._vol_rank:        dict[str, int]             = {}
        self._ind_cache:       dict[str, dict]            = {}   # symbol → ind dict
        self._ohlcv_cache:     dict[str, dict[str, list[OHLCVBar]]] = {}
        self._ranking_rows:    list                       = []
        self._sort_mode:       str                        = "24h Ticker"   # 1열 Sort by — M4 준비 G7.5 적용 여부 기준
        self._onboard_map:     dict[str, int]             = {}
        self._tradfi_syms:     set[str]                   = set()   # TradFi 계약 심볼 (exchangeInfo, onboard와 함께 갱신)
        self._newly_syms:      set[str]                   = set()   # 추가 갱신 대상 신규 상장(30일 이내·TradFi 제외) — STAGE 실행마다 갱신
        self._spread_hist:     dict[str, deque]           = {}   # symbol → 최근 스프레드(%) 표본
        self._deriv_cache:     dict[str, tuple]           = {}   # symbol → (fr, oi, ls, oi_1h, 롱숏 수신 시각, 펀딩비 수신 시각) — WS 봉 마감 재계산용
        self._deriv_oi:        dict[str, tuple]           = {}   # symbol → (_deriv_cache OI 실제 값 수신 시각(실패 0), 1시간 OI 실제 값 여부) (R1)
        self._oi_locks:        dict[str, threading.Lock]  = {}   # 종목별 OI 조회 잠금 — 조회와 그 성공 여부 읽기 사이에 다른 경로 조회가 끼지 않게 (R1)
        # 정산 펀딩비 재사용 — 값은 정산 시각에만 바뀌므로 다음 정산 전 재조회 생략 (fundingRate 500회/5분/IP 한도)
        self._fr_cache:        dict[str, FundingRateData] = {}   # symbol → 마지막으로 받은 정산 펀딩비
        self._fr_window:       dict[str, tuple[int, int]] = {}   # symbol → (마지막 정산 시각, 다음 정산 시각) ms
        self._fr_hours:        dict[str, int]             = {}   # symbol → 정산 간격(시간) — fundingInfo에 있는 종목만 (없으면 8)
        # 가격 예고 — 판정식 forecast_params.json (없거나 형식 오류면 비활성)
        self._forecaster = Forecaster.load()
        self._forecast_log: Path = forecast_log_path(self._forecaster.version)   # 판정식 버전별 기록 파일
        self._forecast_checked: dict[str, int] = {}                             # symbol → 마지막 계산 5분 구간
        # 1열 목록 제외 판정(블랙리스트) — middle_panel이 BlacklistManager.is_blacklisted 연결. 24h 목록·예고 목록 공용
        self._list_excluded = lambda symbol: False
        # 주기 작업 겹침 방지·시작 직후 요청 몰림 분산 (2026-11-15)
        self._jobs_running: set[str] = set()      # 실행 중 주기 작업 이름 (STAGE2·STAGE3·예고)
        self._stage3_done = False                  # 시작 후 STAGE3 첫 갱신 완료 — 그 전엔 예고 판정 안 함
        self._stage3_minute = -1                   # 마지막 STAGE3 실행 분 (분 0초 + _STAGE3_DELAY_MS 기준)
        self._stage3_stale = False                 # 마지막 STAGE3에서 새 마감 봉 미게시 TF 있음 → 같은 분 안 재시도
        self._ohlcv_fail: dict[tuple[str, str], float] = {}   # (symbol, tf) → get_ohlcv 빈 결과 시각
        self._forecast:        dict[str, dict]            = {}   # symbol → get_forecast() 기록
        self._forecast_slot:   int                        = -1   # 마지막 실행 15분 구간 (-1 = 시작 첫 확인)
        self._forecast_logged: dict[str, int] | None      = None # symbol → 마지막 기록 판정 시각 (None = 파일에서 아직 안 읽음)

        # ── 상태 ───────────────────────────────────────────────
        self._last_tkr_refresh: float = 0.0
        # REST 전체 시세 1회 이상 성공 여부 — 성공 전엔 WS 수신 중에도 REST 재시도 (WS는 바뀐 종목만 보내므로
        # 시작 시 REST 실패 후 WS만으로는 일부 종목 목록이 됨 — 2026-11-16)
        self._tickers_full_loaded: bool = False
        # Fix②: 실데이터 준비 완료 시 화면 재갱신 콜백 (middle_panel이 등록)
        self._on_detail_ready_cb:  "callable | None" = None   # 심볼 상세 갱신 콜백
        self._on_ranking_ready_cb: "callable | None" = None   # ticker 갱신 완료 콜백
        self._on_klines_ready_cb:  "callable | None" = None   # STAGE3 완료 콜백 → TF합의 즉시 반영
        self._last_detail_sym:  str   = ""
        self._last_detail_time: float = 0.0
        self._engine_sym:       str   = ""   # 거래 엔진 종목 — 설정 중에는 WS klines가 이 종목에 고정
        self._assigned_sym:     str   = ""   # 하단에 배정한 종목 — 거래 활성화 전에도 STAGE2·3 갱신 (F1)
        self._lock = threading.Lock()
        # WebSocket 실시간 ticker (1초 Push)
        self._ws_ticker: WebSocketTicker | None = None
        # WebSocket klines — 선택 심볼 봉 마감 즉시 감지
        self._ws_klines: WebSocketKlines | None = None
        # 2열 Coin Chart 실시간 표시 전용 WS — 엔진 고정과 무관하게 2열이 그리는 화면 선택 종목만 따라감
        # (set_chart_symbol — 엔진 갱신 요청(refresh_detail_now)·화면 보조 갱신(request_selected)으로는 바뀌지 않음, 2026-11-25 F1).
        # 받은 봉은 _chart_bars 에만 저장 — 엔진·지표·백테스트가 쓰는 마감 봉 캐시(_ohlcv_cache)에는 넣지 않는다.
        self._chart_ws:   WebSocketKlines | None = None
        self._chart_sym:  str = ""
        # tf → {"hist": {open_time: OHLCVBar} 차트 전용 조회(4h·1d 251봉·빈칸 채움), "closed": {...} WS 마감 봉,
        #       "live": OHLCVBar | None 진행 중 봉}
        self._chart_bars:     dict[str, dict] = {}
        self._chart_fetching: set[str]         = set()   # 차트 전용 조회 중인 tf
        self._chart_fail:     dict[str, float] = {}      # tf → 차트 전용 조회 실패 시각 (_OHLCV_RETRY_SEC 안 재조회 안 함)
        self._ws_update_count: int = 0   # rebuild_ranking_rows 주기 카운터
        self._running: bool = False      # auto_refresh_loop 실행 여부
        self._loop_gen: int = 0          # START 회차 — 이전 회차 루프가 남아 이중 갱신되지 않게
        self._cache_gen: int = 0         # STOP(캐시 비움) 회차 — STOP 전에 시작한 조회 결과를 비운 캐시에 쓰지 않게 (F6)
        self._onboard_ok: bool = False   # 마지막 상장일(exchangeInfo) 조회 성공 여부 — 실패면 60초마다 재조회
        self._last_refresh_error:      str   = ""
        self._last_refresh_error_time: float = 0.0

    # ══ 공개 인터페이스 ══════════════════════════════════════════

    def start_auto_refresh(self) -> None:
        """백그라운드 자동 갱신 시작."""
        if self._running:
            return   # 이미 실행 중이면 무시
        self._running = True
        self._loop_gen += 1
        gen = self._cache_gen   # 이 연결이 STOP 뒤 늦게 전달한 시세는 버림 (G5)
        self._ws_ticker = WebSocketTicker(on_update=lambda t: self._on_ws_ticker_update(t, gen))
        self._ws_ticker.start()
        self._ws_klines = WebSocketKlines(on_closed=lambda s, tf, b: self._on_kline_closed(s, tf, b, gen))   # 늦은 봉 버림 (R4)
        self._ws_klines.start(self._engine_sym or self._last_detail_sym)
        self._chart_ws = WebSocketKlines(on_closed=self._on_chart_closed, on_live=self._on_chart_live)
        self._chart_ws.start(self._chart_sym)   # "" 이면 2열이 종목을 그릴 때(set_chart_symbol) 연결
        threading.Thread(target=self._auto_refresh_loop, args=(self._loop_gen,), daemon=True).start()

    def stop_auto_refresh(self) -> None:
        """백그라운드 자동 갱신 중지 + 캐시 초기화."""
        self._running = False
        if self._ws_ticker is not None:
            try:
                self._ws_ticker.stop()
            except Exception:
                pass
            self._ws_ticker = None
        if self._ws_klines is not None:
            try:
                self._ws_klines.stop()
            except Exception:
                pass
            self._ws_klines = None
        if self._chart_ws is not None:
            try:
                self._chart_ws.stop()
            except Exception:
                pass
            self._chart_ws = None
        # 캐시 초기화 — STOP 후 재START 시 신선한 데이터
        with self._lock:
            self._cache_gen += 1                   # 진행 중인 조회 결과는 버림 (F6)
            self._jobs_running = set()             # 재START 첫 STAGE2·3를 이전 회차 작업 때문에 건너뛰지 않게 (F6)
            self._chart_sym = ""   # 재START 후 같은 종목을 다시 그려도 4h·1d 차트 전용 봉을 새로 받게
            self._last_detail_sym = ""   # 화면 선택 해제 — 재START 후 옛 선택 종목을 WS 구독·추가 갱신하지 않게 (2026-12-05 C8)
            self._chart_bars = {}
            self._chart_fetching = set()
            self._chart_fail = {}
            self._tickers.clear()
            self._sorted_tickers.clear()
            self._tkr_map.clear()
            self._ind_cache.clear()
            self._ohlcv_cache.clear()
            self._ranking_rows.clear()
            self._spread_hist.clear()
            self._deriv_cache.clear()
            self._deriv_oi.clear()
            self._forecast.clear()
            self._forecast_checked.clear()
            self._forecast_slot = -1
            self._stage3_done = False
            self._stage3_minute = -1
            self._stage3_stale = False
            self._tickers_full_loaded = False

    def request_selected(self, symbol: str) -> None:
        """선택 심볼 상세 데이터 비동기 갱신 요청."""
        now = time.time()
        with self._lock:
            cooled = (symbol == self._last_detail_sym
                      and now - self._last_detail_time < _DETAIL_COOLDOWN)
            cached = symbol in self._ind_cache
        if cooled:
            # 같은 종목 3초 안 재요청 — 조회는 생략하되, 캐시가 있으면 완료 알림으로 2열·3열을 다시 그림
            # (기존: Clear 직후 같은 종목 재선택 시 알림이 없어 3열이 '1열에서 클릭' 안내로 남음, 2026-11-29 B5)
            cb = self._on_detail_ready_cb
            if cb is not None and cached:
                try:
                    cb(symbol)
                except Exception:
                    pass
            return
        with self._lock:
            self._last_detail_sym  = symbol
            self._last_detail_time = now
            pinned = bool(self._engine_sym)
            cgen = self._cache_gen   # 요청 시점 회차 — 그 사이 STOP이면 상세·예고 결과를 쓰지 않음 (R3)
        if self._ws_klines is not None and not pinned:
            self._ws_klines.set_symbol(symbol)
        threading.Thread(target=self._refresh_detail, args=(symbol, cgen), daemon=True).start()
        if self._running and self._forecaster.ok:   # 가격 예고 — 자동 갱신 중에만 (최근 5m 마감 기준 재계산)
            threading.Thread(target=self._refresh_selected_forecast, args=(symbol, cgen), daemon=True).start()

    def clear_selected(self) -> None:
        """화면 선택 해제(Clear Coin Analysis) — 선택 종목 추가 갱신(_refresh_targets)·메인 WS(엔진 고정 아닐 때)·차트 WS 구독 중단.
        엔진 고정 종목은 그대로 (2026-12-05 C8 — 기존: Clear 후에도 옛 종목을 계속 구독·갱신 대상으로 둠)."""
        with self._lock:
            self._last_detail_sym = ""
            pinned = bool(self._engine_sym)
        if self._ws_klines is not None and not pinned:
            self._ws_klines.set_symbol("")
        self.set_chart_symbol("")

    def set_engine_symbol(self, symbol: str) -> None:
        """거래 엔진 종목 고정("" = 해제). 고정 중에는 WS klines가 이 종목만 구독 — 중단 모듈 클릭으로 바뀌지 않음."""
        with self._lock:
            self._engine_sym = symbol
            ws_sym = symbol or self._last_detail_sym
            cgen = self._cache_gen   # 요청 시점 회차 (R4)
        if self._ws_klines is not None and ws_sym:
            self._ws_klines.set_symbol(ws_sym)
        if symbol:
            threading.Thread(target=self._refresh_detail, args=(symbol, cgen), daemon=True).start()

    def set_assigned_symbol(self, symbol: str) -> None:
        """하단에 배정한 종목("" = 해제) — 거래량 상위 100 밖이어도 STAGE2·3 갱신 대상에 포함 (F1 — 기존: 선택을 해제하면
        거래 활성화 전까지 지표·봉이 멈춰 하단 차트와 SL/Trail 자동 계산이 옛 값). STOP에도 유지 (배정이 남으므로)."""
        with self._lock:
            self._assigned_sym = symbol

    def refresh_detail_now(self, symbol: str) -> None:
        """쿨다운 없이 즉시 상세 갱신(백그라운드) — 엔진 봉 마감 대기 중 WS 미도착 보완용."""
        threading.Thread(target=self._refresh_detail, args=(symbol, self._cache_gen), daemon=True).start()   # 요청 시점 회차 (R4)

    def get_last_close(self, symbol: str, tf: str) -> int:
        """캐시된 마지막 마감 봉 close_time(ms). 봉이 없으면 0."""
        with self._lock:
            bars = self._ohlcv_cache.get(symbol, {}).get(tf)
            return bars[-1].close_time if bars else 0

    def get_ind(self, symbol: str) -> dict:
        """SYMBOL_IND 포맷 dict 반환 (캐시 우선, 없으면 ticker 기반 기본값)."""
        cached = self._ind_cache.get(symbol)
        if cached:
            ob = self._onboard_map.get(symbol, 0)
            cached["_days_listed"] = (
                _days_since_listing(ob) if ob else 9999
            )
            cached["_days_known"] = bool(ob)   # False = 상장일 미확인 → 엔진 common_new 진입 보류
            return cached
        tkr = self._tkr_map.get(symbol)
        if tkr:
            return self._simple_ind(tkr)
        return self._default_ind()

    def get_ranking_rows(self) -> list:
        """실데이터 랭킹 행 목록 반환 (11-tuple 리스트)."""
        if self._ranking_rows:
            return self._ranking_rows
        # 캐시 없으면 ticker 기반 즉시 생성
        use_macro = self._m4_use_macro()
        return [self._make_row(t, use_macro) for t in self._sorted_tickers[:200]]   # 거래량 순 (2026-12-06 — 기존 API 응답 순서)

    def set_sort_mode(self, mode: str) -> None:
        """1열 Sort by 변경 — M4 준비 G7.5 적용 기준(같은 이름 엔진 모드의 use_macro) 교체 후 랭킹 풀 즉시 재생성.
        표시 전용: 하단 엔진 모드·설정은 바꾸지 않는다 (읽기만)."""
        with self._lock:
            self._sort_mode = mode
        self._rebuild_ranking_rows()

    def _m4_use_macro(self) -> bool:
        """1열 Sort by와 이름이 같은 엔진 모드의 use_macro (_strategy.json, 없으면 엔진 기본값) — 행 생성 1회마다 읽음.
        엔진 모드가 아니면(Pending Listing) False (F3 — 기존: 기본값 True로 2열 '롱 보류'·헤더 '거시차단', 3열은 '엔진 모드 아님')."""
        with self._lock:
            mode = self._sort_mode
        return mode in MODE_CONFIG and StrategyLoader.load_or_default(mode).use_macro

    def get_ohlcv(self, symbol: str, interval: str = "5m", n: int = 60) -> list[dict]:
        """generate_ohlcv() 호환 dict 리스트 반환.
        캐시 없으면 갱신 경로와 같은 봉 수(_KLINES_LIMITS)로 받아 캐시 — 짧은 목록이 캐시에 남지 않게 함."""
        cgen = self._cache_gen
        bars = self._ohlcv_cache.get(symbol, {}).get(interval, [])
        key = (symbol, interval)
        # 빈 결과(조회 실패·차단) 뒤 _OHLCV_RETRY_SEC 안에는 다시 조회하지 않음 — 하단 차트 약 2초 갱신이 매번
        # 재조회하던 문제 (2026-11-15)
        if not bars and time.time() - self._ohlcv_fail.get(key, 0.0) >= _OHLCV_RETRY_SEC:
            try:
                bars = self._ohlcv_svc.fetch(symbol, interval, _KLINES_LIMITS[interval])
            except Exception:
                bars = []
            if bars:
                self._ohlcv_fail.pop(key, None)
                # 조회 중 상세 갱신·WS가 넣은 같거나 더 최신 봉은 유지, 실패(빈 결과)는 캐시에 쓰지 않음 (2026-12-05 D5)
                with self._lock:
                    if cgen == self._cache_gen:   # 조회 중 STOP이면 받은 봉은 돌려주기만 하고 비운 캐시에 넣지 않음 (G5)
                        sym_cache = self._ohlcv_cache.setdefault(symbol, {})
                        cur = sym_cache.get(interval)
                        if cur and cur[-1].close_time >= bars[-1].close_time:
                            bars = cur
                        else:
                            sym_cache[interval] = bars
            else:
                self._ohlcv_fail[key] = time.time()
        return [{"o": b.open, "h": b.high, "l": b.low,
                 "c": b.close, "v": b.quote_volume} for b in bars[-n:]]

    # ── 2열 Coin Chart 실시간 표시 (2026-11-23 사용자 결정 — 엔진·백테스트는 마감 봉 기준 그대로) ──
    def set_chart_symbol(self, symbol: str) -> None:
        """차트 WS가 따라갈 종목 교체 — 2열이 그리는 화면 선택 종목 (화면 스레드에서만 호출).
        엔진 갱신 요청(refresh_detail_now)으로는 바뀌지 않는다 — 엔진 고정 중 다른 종목을 볼 때 1분마다
        차트 WS가 엔진 종목으로 넘어가 실시간 봉이 끊기던 문제 (2026-11-25 F1). 이전 종목의 차트 봉은 버린다."""
        with self._lock:
            if symbol == self._chart_sym:
                return
            self._chart_sym      = symbol
            self._chart_bars     = {}
            self._chart_fetching = set()
            self._chart_fail     = {}
            ws = self._chart_ws
        if ws is not None:
            ws.set_symbol(symbol)

    def _chart_slot(self, tf: str) -> dict:
        """(self._lock 안에서 호출) 차트 봉 보관 칸."""
        return self._chart_bars.setdefault(tf, {"hist": {}, "closed": {}, "live": None})

    def _start_chart_hist(self, symbol: str, tf: str) -> None:
        """(self._lock 안에서 호출) 차트 전용 봉 조회를 백그라운드로 시작 — 자동 갱신 중이 아니거나, 같은 tf 조회 중이거나,
        최근 실패 후 _OHLCV_RETRY_SEC 안이면 생략 (화면 스레드는 조회하지 않음)."""
        if (not self._running or tf in self._chart_fetching
                or time.time() - self._chart_fail.get(tf, 0.0) < _OHLCV_RETRY_SEC):
            return
        self._chart_fetching.add(tf)
        threading.Thread(target=self._fetch_chart_hist, args=(symbol, tf), daemon=True).start()

    def _fetch_chart_hist(self, symbol: str, tf: str) -> None:
        """차트 전용 봉 조회 (백그라운드) — 4h·1d 251봉(R-3) 또는 빈칸 채움(그 밖 tf는 _KLINES_LIMITS 봉 수).
        마감 봉만 보관 (진행 중 봉은 차트 WS). 엔진·지표 캐시(_ohlcv_cache)에는 넣지 않는다."""
        bars: list[OHLCVBar] = []
        if rate_gate.remaining() <= 0:   # 차단 중이면 조회하지 않음 (실패로 기록 → 재조회 대기)
            try:
                bars = self._ohlcv_svc.fetch(symbol, tf, _CHART_HIST_LIMITS.get(tf, _KLINES_LIMITS[tf]))
            except Exception:
                bars = []
        now_ms = int(time.time() * 1000)
        with self._lock:
            if symbol != self._chart_sym:
                return   # 조회 중 종목 전환 — 버림 (전환 시 조회 중 표시도 초기화됨)
            self._chart_fetching.discard(tf)
            closed = {b.open_time: b for b in bars if b.close_time < now_ms}
            if closed:
                self._chart_slot(tf)["hist"] = closed
                self._chart_fail.pop(tf, None)
            else:
                self._chart_fail[tf] = time.time()

    def _on_chart_live(self, symbol: str, tf: str, bar: OHLCVBar) -> None:
        """차트 WS 진행 중 봉 (약 0.3초마다) — 표시 전용 보관."""
        with self._lock:
            if symbol == self._chart_sym:
                self._chart_slot(tf)["live"] = bar

    def _on_chart_closed(self, symbol: str, tf: str, bar: OHLCVBar) -> None:
        """차트 WS 마감 봉 — 표시 전용 보관 (엔진 고정 중 선택 종목은 메인 WS가 마감 봉을 캐시에 넣지 않으므로).
        직전에 알던 마지막 마감 봉과 사이가 비면(WS 재연결 중 마감 등) 차트용으로 다시 받아 채운다 (R-5)."""
        cached = self._ohlcv_cache.get(symbol, {}).get(tf, [])
        with self._lock:
            if symbol != self._chart_sym:
                return
            slot = self._chart_slot(tf)
            # 조회 봉(차트 전용·캐시) 끝과 이 봉 사이에 WS 마감 봉으로도 없는 칸이 있으면 다시 받음 — 채움 조회 1회 실패 뒤에도
            # 다음 마감 봉마다 재시도(_OHLCV_RETRY_SEC 간격). 기존: 가장 최신 봉과만 비교 → 실패 후 이어 온 WS 봉 때문에 빈칸 영구 (2026-12-05)
            step = _TF_MS[tf]
            base = max(max(slot["hist"], default=0), cached[-1].open_time if cached else 0)
            if base and any(t not in slot["closed"] for t in range(base + step, bar.open_time, step)):
                self._start_chart_hist(symbol, tf)
            slot["closed"][bar.open_time] = bar
            if len(slot["closed"]) > _CHART_CLOSED_KEEP:
                del slot["closed"][min(slot["closed"])]
            # 마감된 봉의 진행 중 값은 버림 — 다음 봉 첫 실시간 값 전까지 최종값 대신 보이던 문제 (R-2)
            if slot["live"] is not None and slot["live"].open_time <= bar.open_time:
                slot["live"] = None

    def get_chart_bars(self, symbol: str, interval: str) -> list[dict]:
        """2열 Coin Chart용 봉 — 마감 봉 캐시 + 차트 전용 조회 봉 + 차트 WS 마감 봉 + 진행 중 봉(맨 끝), 시간 순.
        화면 스레드에서 거래소를 조회하지 않는다 (4h·1d 차트 전용 봉은 백그라운드 조회 — 받기 전에는 캐시 봉으로 그림).
        캐시·차트 전용 봉이 모두 없으면 빈 목록 (상세 갱신이 채운 뒤 다시 그림).
        진행 중 봉은 차트 WS 연결 중이고, 마지막 마감 봉보다 새 봉이며, 그 봉 기간이 끝난 지
        _CHART_LIVE_GRACE_MS 안일 때만 붙인다 — 끊김·낡은 값이 현재가처럼 보이거나 마감 봉을 덮지 않게 (R-2).
        반환 dict: {"t" 봉 시작 ms, "o","h","l","c","v"}. 캐시를 바꾸지 않는다 (엔진·지표 입력 불변)."""
        cached = self._ohlcv_cache.get(symbol, {}).get(interval, [])
        hist: dict = {}
        closed: dict = {}
        live = None
        # 상장 후 첫 봉이 아직 진행 중(마감 봉 0개) — 조회해도 빈 결과라 '로드 중' 고정·30초마다 251봉 재조회하던 문제
        # (2026-12-06 B1). 이때는 조회하지 않고 진행 중 봉만 그린다 (첫 봉 마감 후 차트 WS 마감 봉·조회로 이어짐)
        step = _TF_MS.get(interval, 0)
        ob = self._onboard_map.get(symbol, 0)
        no_closed = bool(ob and step) and ob // step == int(time.time() * 1000) // step
        with self._lock:
            if symbol == self._chart_sym:
                slot = self._chart_bars.get(interval)
                if slot:
                    hist, closed, live = dict(slot["hist"]), dict(slot["closed"]), slot["live"]
                if interval in _CHART_HIST_LIMITS and not hist and not no_closed:
                    self._start_chart_hist(symbol, interval)   # 4h·1d 251봉 — 백그라운드, 1회 (실패 시 30초 뒤)
            connected = self._chart_ws is not None and self._chart_ws.is_connected
        # 캐시·조회 봉이 없어도 차트 WS 마감 봉이 있으면 그림 — 기존: 캐시가 빈 동안 받은 마감 봉을 버려 '로드 중' (B1b).
        # 진행 중 봉이 상장 첫 봉이면 그 봉이 막 마감돼 마감 봉 WS가 오기 전(0.01~3초)에도 그대로 그림
        first_live = bool(ob and step) and live is not None and live.open_time // step == ob // step
        if not cached and not hist and not closed and not no_closed and not first_live:
            return []
        merged = {b.open_time: b for b in cached}
        merged.update(hist)
        merged.update(closed)
        if (live is not None and connected and live.open_time > max(merged, default=0)
                and int(time.time() * 1000) <= live.close_time + _CHART_LIVE_GRACE_MS):
            merged[live.open_time] = live
        else:
            live = None
        # v = 거래량 — 차트 VWAP 가중 · live = 진행 중 봉 (지지·저항은 마감 봉으로, 2026-12-06 A4)
        return [{"t": b.open_time, "o": b.open, "h": b.high, "l": b.low, "c": b.close, "v": b.volume, "live": b is live}
                for b in (merged[k] for k in sorted(merged))]

    def get_listing_days(self, symbol: str) -> int:
        """상장 경과일 — 랭킹 행 [1]·신규 배지·Newly Listed 기준과 같은 정의 (onboardDate 미상 → 0)."""
        ob = self._onboard_map.get(symbol, 0)
        return _days_since_listing(ob) if ob else 0

    def listing_age_hours(self, symbol: str) -> float | None:
        """상장 후 경과 시간(시간) — onboardDate 미상이면 None. 3열 기술 분석 신규 상장 안내용
        (get_listing_days는 '24시간 미만'과 '미상'이 모두 0이라 구분 불가, 2026-11-30)."""
        ob = self._onboard_map.get(symbol, 0)
        if not ob:
            return None
        return max(0.0, (time.time() * 1000 - ob) / 3_600_000)

    def get_ticker(self, symbol: str) -> SymbolTicker | None:
        """심볼 최신 24h ticker (WS·REST 병합본). 없으면 None."""
        return self._tkr_map.get(symbol)

    def get_spread_median(self, symbol: str) -> float | None:
        """최근 표본(최대 _SPREAD_SAMPLES개) 호가 스프레드 중앙값(%). 표본 없으면 None."""
        with self._lock:
            hist = self._spread_hist.get(symbol)
            return statistics.median(hist) if hist else None

    def _ind_fresh(self, symbol: str) -> bool:
        """지표 캐시가 지금 갱신되는 종목인지 — 거래량 상위 100(STAGE2·3 대상)·엔진 종목·배정 종목·선택 종목.
        그 밖(갱신 대상에서 빠진 종목)에 남은 캐시는 옛 값이라 1열 행·Player 표시에 쓰지 않는다
        (2026-11-12 — 급등 때 100위 안에 들었다 빠진 종목이 옛 '롱 대기'·추세 단계를 계속 표시하던 문제).
        엔진 입력(get_ind)은 바꾸지 않는다."""
        return (self._vol_rank.get(symbol, 999) <= _STAGE2_TOPN
                or symbol in (self._engine_sym, self._assigned_sym, self._last_detail_sym)
                or symbol in self._newly_syms)        # 신규 상장 추가 갱신 대상 (2026-11-16 Newly ①)

    def engine_atr_band(self, mode: str = "Volatility") -> tuple[float, float]:
        """같은 이름 엔진 모드의 G4 ATR% 허용 범위 (하한, 상한) — M4Entry G4와 같은 식:
        하한 = max(모드 atr_min, clamp된 SL ÷ 2), 상한 = 모드 atr_max. 설정(_strategy.json)을 읽기만 함 (1열·3열 표시 전용).
        엔진은 실행 중 조회한 MMR을 쓰므로 SL이 청산 안전 상한에 걸리는 설정이면 하한이 다를 수 있음."""
        p   = StrategyLoader.load_or_default(mode)
        cfg = get_mode_config(mode)
        sl, _ = SLCalculator.clamp(p.stop_loss, p.trail_stop, p.leverage, mmr=p.mmr)
        return max(cfg.atr_min, sl / 2.0), cfg.atr_max

    def engine_k_gate(self, mode: str = "4TF Optimization") -> tuple[float, float]:
        """같은 이름 엔진 모드의 G_K 5분 K 기준 (롱 최대, 숏 최소) — M4Entry G_K와 같은 설정값 (3열 표시 전용, 읽기만).
        전략 팝업 '진입 허용 한도' 저장값, 없으면 모드 기본값 (k_entry_limits — 엔진과 같은 해석)."""
        return k_entry_limits(StrategyLoader.load_or_default(mode))

    def engine_gates(self, symbol: str, mode: str, ind: dict) -> dict | None:
        """3열 '엔진 판단' 줄용 — 1열 Sort by와 이름이 같은 엔진 모드 기준, M4Entry 게이트 중 진입 방향을 막는 4개를
        엔진과 같은 계산·순서로 판정 (2026-11-29): G0 모드 방향 고정 → G2 15m 마감 봉 19개 RSI(14) 50 기준
        (trading_engine: 봉 부족이면 50 → 양쪽 통과) → G7.5 거시 순점수(use_macro 모드)
        → G8 절대 금지 필터(ProhibitionFilter — 엔진과 같은 함수, 2026-12-01 청산 헌터 등 금지 항목에도 ✅가 나오던 문제).
        mode·ind = 화면(3열)이 쓰는 Sort by 모드·지표. 반환 {"mode", "leverage"(모드 설정), "long"·"short": 차단 사유 또는 None, "player_long"·"player_short"}.
        엔진 모드가 아니면(Pending Listing) None.
        G1 다이버전스·G5 거래량·G6 등급·G_K 5분 K(봉마다 바뀌는 진입 시점 조건)는 판정하지 않음 — 차단 없음이 진입 보장은 아님 (설정은 읽기만)."""
        if mode not in MODE_CONFIG:
            return None
        with self._lock:
            b15 = list(self._ohlcv_cache.get(symbol, {}).get("15m", []))
        p   = StrategyLoader.load_or_default(mode)
        cfg = get_mode_config(mode)
        rsi15 = 50.0
        if len(b15) >= _G2_RSI_BARS:
            _r = calc_rsi_series([b.close for b in b15[-_G2_RSI_BARS:]], period=14)
            if _r:
                rsi15 = _r[-1]
        mac = engine_macro_score(ind) if p.use_macro else None
        # G8 절대 금지 필터 — 엔진과 같은 함수·설정·입력 (상장일 _days_listed · clamp된 SL). 보유 포지션은 없다고 보고 판정
        # (반대 포지션 보유 중 동시 진입 금지는 3열 판단 대상 아님). Player 탭용은 Player 태그 항목 3개만 켠 사본으로 따로 판정
        sl_used, _ = SLCalculator.clamp(p.stop_loss, p.trail_stop, p.leverage, mmr=p.mmr)
        days = ind.get("_days_listed", 9999)
        pf = p.prohibition
        player_flags = ProhibitionFlags(common_hunter=pf.common_hunter, long_fomo=pf.long_fomo,
                                        short_accum=pf.short_accum, long_short_open=False, short_long_open=False)
        # 파생 분석 탭용 — 청산 근접·펀딩비 금지 항목 2개만 켠 사본 (2026-12-02 D2)
        deriv_flags = ProhibitionFlags(common_liq=pf.common_liq, common_fr=pf.common_fr,
                                       long_short_open=False, short_long_open=False)

        def _g8(flags: ProhibitionFlags, is_long: bool) -> str | None:
            r = ProhibitionFilter.check(flags, PositionSide.LONG if is_long else PositionSide.SHORT, ind,
                                        days_listed=days, sl_used=sl_used)
            if not r.blocked:
                return None
            why = r.reason.split(' — ')[0].replace('Player Detection ', '')
            side = "롱" if is_long else "숏"
            # 엔진 문구 숫자(청산 거리 소수 2자리·FR 3자리)가 반올림으로 기준과 같아 보이지 않게 (B1 — 기존 '3.00% < liq_safe 3.00%').
            # 판정은 엔진 그대로, 같은 값·기준을 비교가 드러나는 자릿수로만 다시 씀 (G4·G2 F4와 같은 방식)
            if why.startswith(f"{side} 청산가 근접도 "):
                v = abs(ind.get("liq_long_pct", -99.0) if is_long else ind.get("liq_short_pct", 99.0))
                safe = min(sl_used, _LIQ_GAUGE_MAX * 0.95)
                d = digits_vs(v, safe, digits=2)
                why = f"{side} 청산가 근접도 {v:.{d}f}% < liq_safe {safe:.{d}f}%"
            elif why.startswith("FR "):
                fr = ind.get("funding_rate", 0.0)
                d = digits_vs(fr, _FR_THRESHOLD if is_long else -_FR_THRESHOLD, digits=3)
                why = f"FR {fr:+.{d}f}% {why.split('% ', 1)[1]}"
            return f"{why} (G8)"

        atr = float(ind.get("atr_pct", 0.0))
        atr_lo, atr_hi = self.engine_atr_band(mode)
        e5, e50 = float(ind.get("e5", 0.0)), float(ind.get("e50", 0.0))

        def _block(is_long: bool) -> str | None:
            if is_long and cfg.direction_bias == "short_only":
                return "숏 전용 모드"
            if not is_long and cfg.direction_bias == "long_only":
                return "롱 전용 모드"
            # G4·G_ema — 1시간봉 조건이라 몇 시간씩 이어짐 (2026-12-14 V1: 빠져 있어 엔진이 막는 종목에 ✅). 값이 없으면 엔진처럼 건너뜀
            if 0 < atr < atr_lo:
                d = digits_vs(atr, atr_lo, digits=2)     # 글자 반올림으로 '8.00% > 8.00%'처럼 보이지 않게 (F4)
                return f"ATR {atr:.{d}f}% < {atr_lo:.{d}f}% (G4)"
            if atr > atr_hi:
                d = digits_vs(atr, atr_hi, digits=2)
                return f"ATR {atr:.{d}f}% > {atr_hi:.{d}f}% (G4)"
            if cfg.macro_ema and e5 > 0 and e50 > 0 and (e5 <= e50 if is_long else e5 >= e50):
                return f"1h EMA5 {'≤' if is_long else '≥'} EMA50 (G_ema)"
            if is_long and rsi15 < 50.0:
                return f"15m RSI {rsi15:.{digits_vs(rsi15, 50.0, digits=1)}f} < 50 (G2)"
            if not is_long and rsi15 > 50.0:
                return f"15m RSI {rsi15:.{digits_vs(rsi15, 50.0, digits=1)}f} > 50 (G2)"
            if mac is not None and ((is_long and mac <= -1) or (not is_long and mac >= 1)):
                return f"거시 {mac:+d}/3 (G7.5)"
            return _g8(pf, is_long)

        # 3열 기술 분석 '엔진 기준값' 표시용 (판정 아님) — G2 15m RSI·G_ema 적용 여부·G5 거래량 배수 기준 (2026-11-30)
        # player_long·player_short = Player 태그 금지 항목(청산 헌터·FOMO 극단·세력 매집) 차단 사유 — 3열 Player 탭 표시용
        return {"mode": mode, "leverage": p.leverage, "long": _block(True), "short": _block(False),
                "player_long": _g8(player_flags, True), "player_short": _g8(player_flags, False),
                # deriv_long·deriv_short = 청산 근접·펀딩비 금지 항목 차단 사유, liq_safe = 엔진 청산 근접 금지 기준
                # (ProhibitionFilter common_liq와 같은 식) — 3열 파생 분석 탭 표시용
                "deriv_long": _g8(deriv_flags, True), "deriv_short": _g8(deriv_flags, False),
                "common_liq": pf.common_liq, "liq_safe": min(sl_used, _LIQ_GAUGE_MAX * 0.95),
                "rsi15": rsi15, "rsi15_ready": len(b15) >= _G2_RSI_BARS,
                "macro_ema": cfg.macro_ema, "volume_mult": cfg.volume_mult}

    def deriv_ready(self, symbol: str) -> dict[str, bool]:
        """3열 파생 분석 항목별 실제 값 여부 (2026-12-02 D1 — 기존: 기본값·조회 실패 값을 측정값처럼 표시).
        공통: 봉 지표가 들어온 갱신 대상 종목(bars_ready). FR·롱숏: 조회 성공 시각(_fr_ts·_ls_ts)이 _DERIV_FRESH_SEC 이내
        (ind_ready와 같은 기준). OI: 저장된 OI 값이 실제 값(이력 3개 이상)으로 받은 시각(_oi_ts)이 _DERIV_FRESH_SEC 이내
        (조회 실패·이력 부족은 0.0을 반환해 값으로 구분 불가 — 그 값을 쓴 조회 결과로 기록, R1 — 기존: 마지막 조회 상태
        OpenInterestFetcher.status를 봐서 다른 경로 조회가 성공하면 저장된 실패 값도 실제 값으로 표시).
        oi_1h: 같은 조회에서 1시간 값(이력 13개)까지 실제로 계산된 경우 (2026-12-18 D3)."""
        ok = self.bars_ready(symbol)
        ind = self._ind_cache.get(symbol) or {}
        now = time.time()
        oi = ok and now - ind.get("_oi_ts", 0.0) <= _DERIV_FRESH_SEC
        return {"fr": ok and now - ind.get("_fr_ts", 0.0) <= _DERIV_FRESH_SEC,
                "ls": ok and now - ind.get("_ls_ts", 0.0) <= _DERIV_FRESH_SEC,
                "oi": oi, "oi_1h": oi and bool(ind.get("_oi_1h_ok"))}

    def funding_interval_hours(self, symbol: str) -> int:
        """펀딩비 정산 간격(시간) — fundingInfo(간격이 조정된 종목만 포함)에 있으면 그 값, 없으면 바이낸스 기본 8시간.
        STAGE2(_refresh_funding_window)가 갱신 — 3열 펀딩비 하루 비용 계산용 (2026-11-29, 기존 8시간 고정)."""
        with self._lock:
            return self._fr_hours.get(symbol, 8)

    def bars_ready(self, symbol: str) -> bool:
        """봉 지표(ATR% 등)가 실제 값인지 — 지금 갱신되는 종목(_ind_fresh)이고 STAGE3·상세 갱신 봉 지표가 들어온 경우.
        갱신 대상 밖에 남은 옛 값·시작 직후 기본값(ATR 2.0)은 False (2026-11-16 Volatility V1~V3 · Gold).
        롱숏·FR까지 필요한 채점은 ind_ready."""
        if not self._ind_fresh(symbol):
            return False
        ind = self._ind_cache.get(symbol)
        return bool(ind and ind.get("_data_ready"))

    def ind_ready(self, symbol: str) -> bool:
        """채점용 지표가 실제 값인지 — 지금 갱신되는 종목(_ind_fresh)이고 봉 지표가 들어왔으며
        롱숏·FR을 실제로 받은 지 _DERIV_FRESH_SEC 이내인 경우 (STAGE2·상세 갱신이 남긴 성공 시각 _ls_ts·_fr_ts).
        그 밖(갱신 대상 밖에 남은 옛 값·시작 직후 기본값·조회 실패로 남은 기본값 50%·0%)은 False
        (2026-11-16 Sharp rise A · H — 조회 실패 기본값이 rise·decline 자격을 동시에 얻던 문제)."""
        if not self._ind_fresh(symbol):
            return False
        ind = self._ind_cache.get(symbol)
        if not ind or not ind.get("_data_ready"):
            return False
        now = time.time()
        return (now - ind.get("_ls_ts", 0.0) <= _DERIV_FRESH_SEC
                and now - ind.get("_fr_ts", 0.0) <= _DERIV_FRESH_SEC)

    def fr_ready(self, symbol: str) -> bool:
        """Newly Listed 채점·생애주기용 지표가 실제 값인지 — 지금 갱신되는 종목(_ind_fresh)이고 봉 지표가 들어왔으며
        FR을 실제로 받은 지 _DERIV_FRESH_SEC 이내 (2026-11-17 N-1).
        롱숏 비율은 요구하지 않는다 (Newly 미사용 — ind_ready는 롱숏 수신까지 요구).
        OI(oi_change_1h)는 STAGE2·상세 갱신이 FR과 같은 회차에 함께 기록하므로 FR 수신 시각이 최신이면 OI도 그 회차 값
        (OI 조회 실패 회차는 0.0 — 가점·자격 없음). STAGE2가 멈추면(차단 등) FR 수신 시각이 오래되어 False."""
        if not self._ind_fresh(symbol):
            return False
        ind = self._ind_cache.get(symbol)
        if not ind or not ind.get("_data_ready"):
            return False
        return time.time() - ind.get("_fr_ts", 0.0) <= _DERIV_FRESH_SEC

    def get_row(self, symbol: str) -> tuple | None:
        """종목 하나의 1열 행(11-tuple) — 1열 목록과 같은 _make_row·현재 Sort by의 use_macro. 시세 없으면 None.
        3열이 거래량 상위 200(get_ranking_rows) 밖 종목(24h Ticker·Newly Listed 목록)도 1열과 같은 값을 쓰도록."""
        tkr = self._tkr_map.get(symbol)
        return self._make_row(tkr, self._m4_use_macro()) if tkr is not None else None

    def get_rows(self, symbols: list[str]) -> dict[str, tuple]:
        """여러 종목의 1열 행 — get_row 와 같은 값이지만 use_macro(_strategy.json)를 1회만 읽는다.
        1초 소프트 갱신이 순위 이탈 종목을 갱신할 때 종목마다 설정 파일을 읽지 않도록."""
        use_macro = self._m4_use_macro()
        rows = {}
        for sym in symbols:
            tkr = self._tkr_map.get(sym)
            if tkr is not None:
                rows[sym] = self._make_row(tkr, use_macro)
        return rows

    def get_player(self, symbol: str) -> TagDetectionResult | None:
        """Player Detection 단일 정의 — 캐시 지표(STAGE2·STAGE3·상세 갱신) 7개 입력.
        has_rise_tag·has_decline_tag는 절단 전 전체 태그 기준, tags는 강도순 상위 4개(표시용).
        1열 행 배경·Sharp rise/decline Player 가산점·Gold·3열 Player 가산점이 함께 사용.
        지표 없음·갱신 대상 밖(_ind_fresh 아님) → None.
        (엔진 금지 조건용 ind["_player_keys"]는 STAGE2·STAGE3·화면 종목 상세 갱신이 같은 함수(_detect_player)로 기록 — G1·R2)"""
        if not self._ind_fresh(symbol):
            return None
        ind = self.get_ind(symbol)
        if not ind:
            return None
        return _detect_player(ind)

    def get_player_map(self, symbols: list[str] | None = None) -> dict[str, dict]:
        """Player 감지 — 태그가 감지된 심볼만. symbols: 대상 종목(1열에 표시할 목록), None이면 랭킹 풀(거래량 상위 200).
        {symbol: {"tags": [(tag_text, tag_color, strength_pct), ...] 강도순 상위 4,
                  "direction": "long" | "short" | "mixed",   # 상승 태그만 / 하락 태그만 / 둘 다
                  "has_rise": bool, "has_decline": bool,
                  "keys": [tag_key, ...] 절단 전 전체 (강도순)}}"""
        result: dict[str, dict] = {}
        syms = symbols if symbols is not None else [row[0] for row in self.get_ranking_rows()]
        for sym in syms:
            try:
                det = self.get_player(sym)
            except Exception:
                continue
            if det is None or not det.tags:
                continue
            has_rise, has_decline = det.has_rise_tag, det.has_decline_tag
            direction = "mixed" if has_rise and has_decline else ("long" if has_rise else "short")
            result[sym] = {"tags": [(t.tag_text, t.tag_color, t.strength_pct) for t in det.tags],
                           "direction": direction,
                           "has_rise": has_rise, "has_decline": has_decline,
                           "keys": list(det.keys)}
        return result

    def fetch_exchange_info(self) -> dict | None:
        """exchangeInfo 1회 조회 (동기) — 1열 Blacklist 탭 Settling 감지용."""
        return self._client.fetch_exchange_info()

    def cached_exchange_info(self) -> dict | None:
        """TRADING 심볼 5분 캐시가 마지막으로 받은 exchangeInfo — 새로 조회하지 않음 (화면 스레드에서 호출해도 안전).
        1열 Blacklist 탭 Settling 자동 감지·거래 재개 자동 해제용 (2026-11-22 사용자 결정 2·3번). 아직 없으면 None."""
        return self._client.cached_exchange_info()

    def fetch_pending_listings(self) -> list[tuple[dict, dict | None]] | None:
        """PENDING_TRADING 상장 예정 USDT 심볼 원본 조회 (동기) — exchangeInfo 1회 + 심볼당 markPrice 1회. 주식·ETF 제외.
        반환: [(exchangeInfo 심볼 dict, premiumIndex 응답 또는 None), ...] onboardDate 오름차순.
        exchangeInfo 조회 실패·예외 → None (조회 실패를 '상장 예정 없음'과 구분)."""
        result: list[tuple[dict, dict | None]] = []
        try:
            info = self._client.fetch_exchange_info()
            if not info:
                return None
            pending = [
                s for s in info.get("symbols", [])
                if s.get("symbol", "").endswith("USDT")
                and s.get("status") == "PENDING_TRADING"
                and s.get("underlyingType") not in _EQUITY_TYPES   # 주식·ETF 제외 (2026-11-17) — markPrice 요청도 생략
            ]
            pending.sort(key=lambda s: s.get("onboardDate") or float("inf"))   # P1: 예정일 미상은 맨 뒤
            for s in pending:
                result.append((s, self._client.fetch_mark_price(s["symbol"])))
        except Exception as e:
            logging.warning("middle fetch_pending_listings: %s", e)
            return None
        return result

    def refresh_tickers_now(self) -> None:
        """즉시 ticker 갱신 (동기, 초기화 시 사용)."""
        threading.Thread(target=self._refresh_tickers, daemon=True).start()

    # ══ 내부 갱신 ══════════════════════════════════════════════

    def _auto_refresh_loop(self, gen: int | None = None) -> None:
        """4단계 자동 갱신 루프 (데몬 스레드, 5초 기본 단위).

        Ticker: 5초마다  — 전체 24h 변동률 갱신 → 랭킹 순위 반영
        STAGE2: 60초마다 — L/S·FR·OI 경량 갱신 → Sharp 별점·필터 정확도
        STAGE3: 매분 봉 마감 + 8초 — 7TF klines 갱신(마감된 TF만 새 봉 조회) → TF정렬·ATR%·EMA·4TF별점
        STAGE1: 클릭 즉시 — request_selected() 에서 처리
        """
        if gen is None:        # STOP 후 5초 안에 다시 START하면 이 루프는 끝나고 새 루프만 돈다 (2026-12-04)
            gen = self._loop_gen
        # ── 초기 실행 ─────────────────────────────────────────
        self._refresh_tickers()
        self._fetch_onboard_map()
        # 작업에 넘길 회차는 실행 중 확인보다 먼저 읽음 — STOP이 끝난 뒤 읽으면 새 회차 번호로 STOP 뒤 작업이 저장 (G5)
        cg = self._cache_gen
        if not self._running or gen != self._loop_gen:
            return             # 초기 조회 중 STOP — STAGE2·3를 시작하지 않음 (F6)
        self._start_job("stage2", self._refresh_topn_scores, _STAGE2_TOPN, cg)
        self._stage3_minute = (int(time.time() * 1000) - _STAGE3_DELAY_MS) // 60_000
        self._start_job("stage3", self._refresh_topn_klines, 100, cg)
        threading.Thread(target=self._refresh_spreads, args=(cg,), daemon=True).start()

        # ── 주기 카운터 (5초 단위) ────────────────────────────
        _elapsed = 0   # 누적 경과 시간 (초)

        while self._running:
            time.sleep(_LOOP_BASE)   # 5초 대기 (기본 단위)
            cg = self._cache_gen     # 실행 중 확인보다 먼저 (G5)
            if not self._running or gen != self._loop_gen:
                break
            _elapsed += _LOOP_BASE

            # ── Ticker: WebSocket 실제 데이터 수신 중일 때만 REST 건너뜀 ──
            # WebSocket 연결(is_connected=True)만으로는 충분하지 않음:
            # 한국 IP에서 연결은 되나 데이터 Push가 없는 상황 존재
            # → 실제 데이터를 받은 경우(has_received_data=True)만 REST 스킵
            #   전체 REST 시세가 한 번도 성공하지 못했으면 WS 수신 중에도 재시도 (_tickers_full_loaded)
            if _elapsed % _TICKER_INTERVAL_SEC == 0 and rate_gate.remaining() <= 0:   # 차단 중 REST 생략
                if (self._ws_ticker is None or not self._ws_ticker.has_received_data
                        or not self._tickers_full_loaded):
                    self._refresh_tickers()
                    if not self._running or gen != self._loop_gen:
                        break        # REST 시세 조회 중 STOP — 이번 회차 작업을 시작하지 않음 (G5)

            # ── STAGE2: 60초마다 경량 갱신 (L/S·FR·OI) ───────
            if _elapsed % _STAGE2_INTERVAL == 0:
                self._start_job("stage2", self._refresh_topn_scores, _STAGE2_TOPN, cg)

            # ── STAGE3: 매분 봉 마감 + 8초 klines 갱신 (마감된 TF만 새 봉 조회) ──
            #   새 봉 미게시 TF가 있으면 같은 분 50초까지 5초마다 재시도 (최신 종목은 조회·계산 생략)
            _now_ms = int(time.time() * 1000)
            _minute = (_now_ms - _STAGE3_DELAY_MS) // 60_000
            if _minute != self._stage3_minute:
                self._stage3_minute = _minute
                self._start_job("stage3", self._refresh_topn_klines, 100, cg)
            elif self._stage3_stale and _now_ms % 60_000 < _STAGE3_RETRY_UNTIL:
                self._start_job("stage3", self._refresh_topn_klines, 100, cg)

            if _elapsed % _STAGE3_INTERVAL == 0:
                # WS klines 미수신 시 선택 심볼 지표 고착 방지 (엔진 정지 상태 대응)
                if self._ws_klines is None or not self._ws_klines.has_received_data:
                    with self._lock:
                        _fallback_sym = self._last_detail_sym
                    if _fallback_sym:
                        _ws_err = (self._ws_klines.last_error
                                   if self._ws_klines is not None else "")
                        if _ws_err:
                            with self._lock:
                                self._last_refresh_error      = _ws_err
                                self._last_refresh_error_time = time.time()
                            logging.warning("middle WS: %s", _ws_err)
                        self.request_selected(_fallback_sym)

            # ── 호가 스프레드: 60초마다 전체 표본 1회 ─────────
            if _elapsed % _SPREAD_INTERVAL == 0:
                threading.Thread(target=self._refresh_spreads, args=(cg,), daemon=True).start()

            # ── 가격 예고: 15분 봉 마감 + 240초마다 24h 상위 100·선택 종목 ──
            #   시작 후 STAGE3 첫 갱신이 끝난 뒤부터 (시작 1분 요청 몰림 분산 — 11-13 시작 분 1,501·판정 분 1,818)
            if self._stage3_done and self._forecast_due(int(time.time() * 1000)):
                self._start_job("forecast", self._refresh_forecasts, cg)

            # ── 카운터 리셋 (1시간 기준) + onboard_map 갱신 ──
            if _elapsed >= 3600:
                threading.Thread(target=self._fetch_onboard_map, daemon=True).start()
                _elapsed = 0
            elif not self._onboard_ok and _elapsed % 60 == 0 and rate_gate.remaining() <= 0:
                threading.Thread(target=self._fetch_onboard_map, daemon=True).start()   # 실패 → 60초마다 재조회

    # ══ 가격 예고 (화면 표시 전용 — 엔진·백테스트 미사용) ══════════

    def get_forecast(self, symbol: str) -> dict | None:
        """{"t": 판정 봉 마감 ms, "feats", "result", "text", "status", "price"} — 계산 전이면 None,
        연속 기록 부족이면 feats·result·price None + 판단 보류 문구."""
        with self._lock:
            return self._forecast.get(symbol)

    def _forecast_one(self, symbol: str, in_list: bool, cgen: int | None = None) -> dict | None:
        """5m 봉 300개(마감 299)·5m OI 290개 조회 → 지표·판정 (forecast.compute_features·Forecaster 단일 정의).
        in_list: 1열 24h Ticker 목록(24h 변동률 상위 100) 종목 — 목록 조건 경계로 판정."""
        now_ms = int(time.time() * 1000)
        with self._lock:
            if cgen is None:
                cgen = self._cache_gen
            elif cgen != self._cache_gen:
                return None   # 작업 시작 뒤 STOP (사용량 대기 중 등) — 새 회차 캐시에 쓰지 않음 (G5)
            self._forecast_checked[symbol] = now_ms // 300_000
        bars = self._ohlcv_svc.fetch(symbol, "5m", _FORECAST_BARS_LIMIT)
        oi   = self._oi_svc.fetch_series(symbol, "5m", _FORECAST_OI_LIMIT)
        feats = compute_features(bars, oi)
        if feats is None and bars and (bars[-1].close_time + 1) not in oi:
            bars = bars[:-1]                     # 마지막 봉 마감 OI 미게시(마감 후 최대 약 240초) → 직전 마감 봉 기준
            feats = compute_features(bars, oi)
        if feats is None:   # 판단 보류 표시 (기록 파일 제외)
            with self._lock:
                if cgen != self._cache_gen:
                    return None   # 조회 중 STOP — 비운 캐시에 쓰지 않음 (F6)
                prev = self._forecast.get(symbol)
                # 조회 일시 실패(빈 응답)·일시 부족: 30분 안의 직전 정상 판정은 유지 — '휴장·신규 상장' 오표시·판정 소실 방지
                if prev is None or prev["feats"] is None or now_ms - prev["t"] > _FORECAST_KEEP_MS:
                    self._forecast[symbol] = {"t": bars[-1].close_time + 1 if bars else 0, "feats": None,
                                              "result": None, "text": INSUFFICIENT_TEXT, "status": "", "price": None}
            return None
        result = self._forecaster.judge(feats, in_list)
        text, status = self._forecaster.display(result)
        rec = {"t": bars[-1].close_time + 1, "feats": feats, "result": result,
               "text": text, "status": status, "price": bars[-1].close}
        with self._lock:
            if cgen != self._cache_gen:
                return None
            self._forecast[symbol] = rec
        return rec

    def _refresh_forecasts(self, cgen: int | None = None) -> None:
        """판정 → 캐시 갱신·기록 파일 추가(4주 실사용 검증용).
        대상: 24h 변동률 상위 100(1열 24h Ticker 목록, 'list' 조건) + 그 밖 거래량 상위 100('all' 조건 — 검증 표본,
        2026-11-12 추가: 그 밖 조건 표시가 기록 0행이라 검증 불가였음) + 선택 종목.
        cgen: 작업을 시작한 회차 (자동 갱신 루프가 넘김 — STOP과 겹쳐 시작된 작업은 아무것도 하지 않음, G5)."""
        if cgen is None:
            cgen = self._cache_gen
        with self._lock:
            by_vol = list(self._sorted_tickers[:_FORECAST_TOPN])
            selected = self._last_detail_sym
        list_syms = [t.symbol for t in self._change_ranked(_FORECAST_TOPN)]
        in_set = set(list_syms)
        other_syms = [t.symbol for t in by_vol if t.symbol not in in_set]
        syms = list_syms + other_syms
        flags = [True] * len(list_syms) + [False] * len(other_syms)
        if selected and selected not in syms:
            syms.append(selected)
            flags.append(False)
        if not syms or not self._forecaster.ok:
            return
        with ThreadPoolExecutor(max_workers=_FORECAST_WORKERS) as pool:
            recs = list(pool.map(lambda s, f: self._forecast_one_safe(s, f, cgen) if cgen == self._cache_gen else None,
                                 syms, flags))        # STOP 뒤 남은 종목은 조회하지 않음 (F6)
        self._append_forecast_log([(s, r) for s, r in zip(syms, recs) if r is not None])
        cb = self._on_detail_ready_cb
        if cb is not None and selected and selected in syms:
            try:
                cb(selected)
            except Exception:
                pass

    def _forecast_one_safe(self, symbol: str, in_list: bool, cgen: int | None = None) -> dict | None:
        if cgen is None:
            cgen = self._cache_gen   # 사용량 대기 전 회차 — 대기 중 STOP이면 쓰지 않음 (R3 — 기존: 대기 뒤 새 회차를 읽어 기록)
        rate_gate.defer_if_over_soft_cap()   # 이번 분 IP 사용량 1,900 이상 → 다음 분까지 대기 (2026-11-16)
        if rate_gate.remaining() > 0:   # 차단 중 — 조회하지 않음 (직전 판정 유지)
            return None
        try:
            return self._forecast_one(symbol, in_list, cgen)
        except Exception as e:
            logging.warning("middle forecast %s: %s", symbol, e)
            return None

    def _forecast_due(self, now_ms: int) -> bool:
        """판정 실행 여부 — 15분 봉 마감 + _FORECAST_DELAY_MS마다 1회.
        시작(앱 실행·STOP 후 START) 첫 확인: 마감 후 대기 시간 안이면 곧 있을 정기 실행을 기다리고
        (같은 봉 두 번 판정 방지 — 2026-11-10 23:01 시작 시 93행 중복), 그 밖이면 바로 실행."""
        slot = (now_ms - _FORECAST_DELAY_MS) // _FORECAST_CYCLE_MS
        if self._forecast_slot == -1:
            self._forecast_slot = slot
            return now_ms % _FORECAST_CYCLE_MS >= _FORECAST_DELAY_MS
        if slot != self._forecast_slot:
            self._forecast_slot = slot
            return True
        return False

    def _append_forecast_log(self, rows: list) -> None:
        """data/forecast_log_{판정식 버전}.csv — 판정 시점·종목·조건·가격·점수·해당 표시(채택 여부 무관 전체 후보) 기록.
        이미 기록한 판정 시점 이하(같은 봉 재판정·직전 봉 대체 판정)는 건너뛴다 — 앱 재시작 후에도
        기존 파일 끝부분에서 종목별 마지막 기록 시점을 읽어 이어간다."""
        if self._forecast_logged is None:
            self._forecast_logged = _read_logged_times(self._forecast_log)
        rows = [(s, r) for s, r in rows if r["t"] > self._forecast_logged.get(s, 0)]
        if not rows:
            return
        new = not self._forecast_log.exists()
        try:
            self._forecast_log.parent.mkdir(parents=True, exist_ok=True)
            with open(self._forecast_log, "a", encoding="utf-8", newline="") as f:
                if new:
                    f.write("t_close,symbol,context,price,r24,score_dn,score_up,score_big,labels,shown\n")
                for sym, r in rows:
                    sc = r["result"].get("scores", {})
                    f.write(f"{r['t']},{sym},{r['result']['context']},{r['price']},{r['feats']['r24']:.4f},"
                            f"{sc.get('dn', 0):.6f},{sc.get('up', 0):.6f},{sc.get('big', 0):.6f},"
                            f"{'|'.join(r['result'].get('labels', []))},{'|'.join(r['result'].get('shown', []))}\n")
                    self._forecast_logged[sym] = r["t"]
        except OSError as e:
            logging.warning("middle forecast log: %s", e)

    def _refresh_selected_forecast(self, symbol: str, cgen: int | None = None) -> None:
        """선택 종목 예고 — 마지막 판정이 최근 마감 5m 봉보다 이전이면 재계산 후 화면 갱신 콜백.
        같은 5분 구간에 이미 계산했으면 생략 (판단 보류 종목을 30초마다 다시 조회하던 문제 — 2026-11-12).
        cgen: 클릭한 시점 회차 (request_selected가 넘김 — IP 사용량 대기 중 STOP이면 쓰지 않음, R3)."""
        cur = self.get_forecast(symbol)
        now_ms = int(time.time() * 1000)
        last_close = (now_ms - 60_000) // 300_000 * 300_000
        if cur is not None and cur["t"] >= last_close:
            return
        with self._lock:
            if self._forecast_checked.get(symbol) == now_ms // 300_000:
                return
        in_list = symbol in {t.symbol for t in self._change_ranked(_FORECAST_TOPN)}
        self._forecast_one_safe(symbol, in_list, cgen)
        if self.get_forecast(symbol) is not None and symbol == self._last_detail_sym:   # 판단 보류도 화면 갱신
            cb = self._on_detail_ready_cb
            if cb is not None:
                try:
                    cb(symbol)
                except Exception:
                    pass

    def _set_g8_inputs(self, ind: dict, missing: tuple = ()) -> None:
        """(self._lock 안) STAGE2·STAGE3가 갱신한 종목의 엔진 G8 입력(_player_keys·_g8_missing)을 지금 값으로 다시 계산 —
        Player 태그는 화면 Player 표시(get_player)와 같은 함수·같은 저장 값(_detect_player, R2). 롱숏을 _DERIV_FRESH_SEC 안에 받지 못했으면
        None(Player 판정 데이터 미준비), 펀딩비·OI는 같은 기준(deriv_ready)으로 받지 못한 항목만 _g8_missing (G1·G2 — 기존: 상세 갱신 때만
        계산해 엔진 고정 중 다른 종목은 클릭 때 값에 고정·한 번도 클릭하지 않은 종목은 클릭 직후 'Player 판정 데이터 미준비').
        OI는 저장된 값이 실제 값으로 받은 시각(_oi_ts — 그 값을 쓴 조회 결과, R1). 엔진 종목은 STAGE2·3 대상이 아님 (엔진 입력 불변).
        missing: 호출부 계산이 실제로 쓴 값 중 조회 실패 항목 (상세 갱신 — 그 사이 다른 조회가 성공해도 이 계산 값은 실패 값이므로 유지)."""
        now = time.time()
        if now - ind.get("_ls_ts", 0.0) <= _DERIV_FRESH_SEC:
            ind["_player_keys"] = list(_detect_player(ind).keys)
        else:
            ind["_player_keys"] = None
        ind["_g8_missing"] = tuple(k for k, ok in (("fr", now - ind.get("_fr_ts", 0.0) <= _DERIV_FRESH_SEC),
                                                   ("oi", now - ind.get("_oi_ts", 0.0) <= _DERIV_FRESH_SEC)) if not ok or k in missing)

    def _start_job(self, name: str, target, *args) -> None:
        """주기 작업 스레드 시작 — 같은 작업이 아직 실행 중이면 건너뜀 (느린 응답·차단 중 겹침 방지, 2026-11-15)."""
        with self._lock:
            running = self._jobs_running     # STOP이 새 집합으로 바꿈 — 이전 회차 작업은 이전 집합만 지움 (F6)
            if name in running:
                return
            running.add(name)

        def run():
            try:
                target(*args)
            finally:
                with self._lock:
                    running.discard(name)
        threading.Thread(target=run, daemon=True).start()

    def _refresh_spreads(self, cgen: int | None = None) -> None:
        """전체 심볼 호가 스프레드 (ask−bid)/mid×100 표본 1개씩 추가 — 조회 실패 시 기존 표본 유지.
        cgen: 작업을 시작한 회차 (자동 갱신 루프가 넘김, G5)."""
        if cgen is None:
            cgen = self._cache_gen
        rows = self._client.fetch_all_book_tickers()
        with self._lock:
            if cgen != self._cache_gen:
                return   # 조회 중 STOP (F6)
            for d in rows:
                sym = d.get("symbol", "")
                try:
                    bid = float(d.get("bidPrice", 0))
                    ask = float(d.get("askPrice", 0))
                except (TypeError, ValueError):
                    continue
                if not sym or bid <= 0 or ask < bid:
                    continue
                hist = self._spread_hist.setdefault(sym, deque(maxlen=_SPREAD_SAMPLES))
                hist.append((ask - bid) / ((ask + bid) / 2) * 100.0)

    def _refresh_funding_window(self) -> None:
        """종목별 (마지막 정산 시각, 다음 정산 시각) 갱신 — premiumIndex 전체 1회(가중치 10) + fundingInfo 1회.
        fundingInfo에 없는 종목은 간격 1시간(최소)으로 본다 → 받은 값이 최신으로 확인되지 않아 매 주기 조회(기존 동작).
        premiumIndex 조회 실패 시 창을 비운다 → 모든 종목 매 주기 조회(기존 동작)."""
        rows  = self._client.fetch_all_premium_index()
        hours = {d.get("symbol", ""): d.get("fundingIntervalHours")
                 for d in self._client.fetch_funding_info()} if rows else {}
        if rows and not hours:
            # fundingInfo 조회 실패(빈 응답) — 직전 간격 유지 (기존: 표시 간격 전부 8시간·정산 창 1시간 → 100종목 FR 매 주기 재조회, 2026-12-05 D7)
            with self._lock:
                hours = dict(self._fr_hours)
        win: dict[str, tuple[int, int]] = {}
        for d in rows:
            try:
                sym = d["symbol"]
                nxt = int(d["nextFundingTime"])
                h   = int(hours.get(sym) or 1)
            except (KeyError, TypeError, ValueError):
                continue
            if nxt > 0 and h > 0:
                win[sym] = (nxt - h * 3_600_000, nxt)
        fr_hours: dict[str, int] = {}
        for s, h in hours.items():
            try:
                if s and h and int(h) > 0:
                    fr_hours[s] = int(h)
            except (TypeError, ValueError):
                continue
        with self._lock:
            self._fr_window = win
            self._fr_hours  = fr_hours

    def _get_funding(self, symbol: str) -> FundingRateData | None:
        """가장 최근 정산 펀딩비 (fundingRate?limit=1 — 백테스트 이력과 같은 정산 값).
        저장 값이 마지막 정산 시각 이후 값이고 다음 정산 전이면 재사용, 아니면 조회
        (정산 직후 새 값 미게시 → 저장 값이 마지막 정산 시각보다 이전 → 다음 호출에서 재조회)."""
        now_ms = time.time() * 1000
        with self._lock:
            cur = self._fr_cache.get(symbol)
            win = self._fr_window.get(symbol)
        if cur is not None and win is not None and cur.funding_time >= win[0] and now_ms < win[1]:
            return cur
        fr = self._fr_svc.fetch(symbol)
        if fr is not None:
            with self._lock:
                self._fr_cache[symbol] = fr
        return fr

    def _oi_ok(self, symbol: str) -> bool:
        """마지막 OI 조회가 실제 값인지 (실패·이력 3개 미만이면 False — fetch_changes는 이때 0.0 반환)."""
        return getattr(self._oi_svc, "status", {}).get(symbol, (0.0, True))[1]

    def _fetch_oi(self, symbol: str) -> tuple[float, float, bool, bool]:
        """OI 조회와 이 조회의 성공 여부 — (10분 %, 1시간 %, 10분 실제 값, 1시간 실제 값).
        같은 종목 조회(STAGE2·상세 갱신)를 잠금으로 줄 세워, 조회 직후 읽는 status가 이 조회 결과임을 보장 (R1 — 기존: 두 경로가 동시에
        조회하면 다른 경로의 성공을 이 조회의 성공으로 읽음). 다른 종목 조회는 기다리지 않음."""
        with self._lock:
            lk = self._oi_locks.setdefault(symbol, threading.Lock())
        with lk:
            oi, oi_1h = self._oi_svc.fetch_changes(symbol)
            ok = self._oi_ok(symbol)
            ok_1h = ok and getattr(self._oi_svc, "ok_1h", {}).get(symbol, True)
        return oi, oi_1h, ok, ok_1h

    def _refresh_topn_scores(self, n: int = 100, cgen: int | None = None) -> None:
        """STAGE2: 상위 N개 심볼 L/S·FR·OI 병렬 갱신 (5스레드, ~15초).
        Sharp Rise·Decline 별점·필터 정확도 및 장 단계 실데이터화.
        cgen: 작업을 시작한 회차 (자동 갱신 루프가 넘김 — 스레드 시작 전 STOP이면 아무것도 쓰지 않음, G5).
        """
        if cgen is None:
            cgen = self._cache_gen
        tickers = self._refresh_targets(n)
        self._refresh_funding_window()

        def _one(ticker: "SymbolTicker") -> None:
            if cgen != self._cache_gen:
                return   # STOP — 남은 종목은 대기·조회하지 않음 (F6)
            rate_gate.defer_if_over_soft_cap()   # 이번 분 IP 사용량 1,900 이상 → 다음 분까지 대기 (2026-11-16)
            if rate_gate.remaining() > 0:   # 차단 중 — 남은 종목 조회 생략 (기존 값 유지)
                return
            sym      = ticker.symbol
            if sym == self._engine_sym:
                return   # 엔진 종목 롱숏·FR·OI는 매분 상세 갱신(엔진 request_detail)만 기록 — 청산·Player 키와 같은 회차 (2026-12-06)
            existing = self._ind_cache.get(sym, {})
            try:
                ls = self._ls_svc.fetch(sym)
                fr = self._get_funding(sym)
                oi, oi_1h, oi_ok, oi_1h_ok = self._fetch_oi(sym)
                ind = dict(existing) if existing else self._simple_ind(ticker)
                now_s = time.time()
                # 조회 실패(None)면 값·성공 시각 모두 직전 그대로 — 성공 시각은 채점 가능 판정(ind_ready)에만 사용
                if ls:
                    ind["long_ratio"]   = round(ls.long_account_pct, 2)   # 상세 갱신과 같은 자릿수 (R2)
                    ind["_ls_ts"]       = now_s
                if fr:                                   # 저장 값 재사용(_get_funding)도 다음 정산 전까지 실제 값
                    ind["funding_rate"] = fr.funding_rate * 100.0
                    ind["_fr_ts"]       = now_s
                # 상세 갱신과 같은 자릿수 — 경로마다 저장 값·Player 태그가 달라지지 않게 (R2 — 기존: STAGE2만 원값). 실패 회차는 0.0
                ind["oi_change"] = round(oi, 2)
                ind["_oi_ts"]    = now_s if oi_ok else 0.0   # 이 값이 실제 OI인지 — 이 조회 결과로 기록 (R1)
                ind["_oi_1h_ok"] = oi_1h_ok
                ind["oi_change_1h"] = oi_1h   # Sharp rise OI 항목 (1시간, 부호 유지)
                ind["_stage2_ready"] = True   # 청산 근접도 계산 조건 (_apply_liq)
                with self._lock:
                    if cgen != self._cache_gen:
                        return   # 조회 중 STOP — 비운 캐시에 옛 값을 쓰지 않음 (F6)
                    if sym == self._engine_sym:
                        return   # 조회 중 엔진 고정 — 엔진 입력은 상세 갱신 값만 (2026-12-06, 기존: 롱숏·FR만 덮어씀)
                    # 네트워크 대기 중 다른 단계가 갱신한 필드를 되돌리지 않도록
                    # 현재 캐시를 기준으로 이 단계 담당 필드만 덮어쓴다.
                    cur = self._ind_cache.get(sym)
                    if cur is not None:
                        merged = dict(cur)
                        merged.update({k: ind[k] for k in _STAGE2_FIELDS if k in ind})
                        ind = merged
                    _apply_liq(ind)
                    self._set_g8_inputs(ind)   # 롱숏·FR·OI가 바뀜 → 엔진 G8 입력도 지금 값 (G1)
                    # 선택 종목의 WS 봉 마감 재계산(_on_kline_closed → _compute_detail)이 클릭 때 받은 롱숏·FR로
                    # 이 최신 값을 1분마다 되돌리고 '채점 보류'로 바꾸던 문제 (2026-11-29 F8) — 받은 항목마다 재계산 입력도 최신으로
                    # (P1: 기존 롱숏·FR 둘 다 받아야 갱신 → 하나만 받으면 클릭 때 값·수신 시각으로 되돌아감). OI는 이 회차 값 (ind와 같음)
                    d = self._deriv_cache.get(sym)
                    if d is not None:
                        o_fr, _, o_ls, _, o_ls_ts, o_fr_ts = d
                        self._deriv_cache[sym] = (fr or o_fr, oi if oi_ok else None, ls or o_ls, oi_1h,
                                                  now_s if ls else o_ls_ts, now_s if fr else o_fr_ts)
                        self._deriv_oi[sym] = (now_s if oi_ok else 0.0, oi_1h_ok)
                    self._ind_cache[sym] = ind
            except Exception:
                pass

        with ThreadPoolExecutor(max_workers=_STAGE2_WORKERS) as pool:
            pool.map(_one, tickers)

    def _refresh_topn_klines(self, n: int = 100, cgen: int | None = None) -> None:
        """STAGE3: 상위 N개 심볼 TF klines 병렬 갱신 (7스레드).
        TF정렬·ATR%·EMA·StochRSI·4TF별점·장 단계 실데이터화.
        갱신 TF: 1m·3m·5m·15m·1h·4h·1d (단기·일일 추세 — middle.analysis.trend)
        cgen: 작업을 시작한 회차 (자동 갱신 루프가 넘김 — STOP 뒤 첫 완료 표시를 남기지 않음, G5).
        """
        if cgen is None:
            cgen = self._cache_gen
        tickers = self._refresh_targets(n)
        self._stage3_stale = False

        def _one(ticker: "SymbolTicker") -> None:
            if cgen != self._cache_gen:
                return   # STOP — 남은 종목은 대기·조회하지 않음 (F6)
            rate_gate.defer_if_over_soft_cap()   # 이번 분 IP 사용량 1,900 이상 → 다음 분까지 대기 (2026-11-16)
            if rate_gate.remaining() > 0:   # 차단 중 — 남은 종목 조회 생략 (기존 값 유지)
                return
            sym      = ticker.symbol
            if sym == self._engine_sym:
                return   # 엔진 종목은 상세 갱신·WS 봉 마감 경로만 사용 (STAGE3 갱신 시점 경합 차단)
            existing = self._ind_cache.get(sym, {})
            try:
                # ── klines 수집 (2026-11-16) ─────────────────
                #   새 마감 봉이 없는 TF는 저장 봉 재사용, 있으면 새 봉만(3개) 받아 이어붙임 — 마감 봉은 바뀌지 않으므로
                #   전체 조회와 같은 목록. 저장 봉 없음·봉 수 다름·이어지지 않음 → 전체 조회.
                now_ms = int(time.time() * 1000)
                with self._lock:
                    cached = dict(self._ohlcv_cache.get(sym, {}))
                bars: dict = {}
                fetched = False
                for tf in _KLINES_TFS:
                    need = _KLINES_LIMITS[tf] - 1          # 마지막(진행 중) 봉 제외 마감 봉 수
                    due  = _latest_close_ms(tf, now_ms)
                    cur  = cached.get(tf)
                    b = None
                    if cur and len(cur) == need:
                        if cur[-1].close_time + 1 >= due:
                            b = cur                        # 새 마감 봉 없음 — 조회 생략
                        else:
                            fetched = True
                            b = _splice_bars(cur, self._ohlcv_svc.fetch(sym, tf, _KLINES_INCR_LIMIT), need)
                    if b is None:
                        fetched = True
                        b = self._ohlcv_svc.fetch(sym, tf, _KLINES_LIMITS[tf]) or cur
                    if b:
                        bars[tf] = b
                        if b[-1].close_time + 1 < due:
                            self._stage3_stale = True      # 새 봉 미게시(또는 조회 실패) — 같은 분 안 재시도
                    elif tf == "1h":
                        self._stage3_stale = True          # 1h 첫 조회 실패(저장 봉 없음) — ATR 미준비, 같은 분 안 재시도 (V4)
                if not bars:
                    return
                if not fetched and existing.get("_data_ready"):
                    return                                 # 재시도 실행에서 이미 최신인 종목 — 계산 생략

                b1h = bars.get("1h", [])
                b5m = bars.get("5m", [])
                b5m_w = b5m[-_VWAP_ATR5M_BARS:]   # VWAP·5m ATR% 창 (상세 갱신과 같음)

                # ── 지표 계산 ────────────────────────────────
                if b1h:
                    atr = AtrPercent.calculate(b1h)
                else:
                    # 상장 2시간 안이라 1h 봉이 아직 없음 → 상세 갱신과 같은 0.0 (B2 — 기존 2.0으로 청산 추정·엔진 G8 판정이
                    # 상세 갱신(엔진 종목 경로)과 달라 3열 ⛔가 1분마다 생겼다 사라짐). 1h 조회 실패는 기존대로 2.0 (V4)
                    ob = self._onboard_map.get(sym, 0)
                    atr = 0.0 if ob and now_ms - ob < 2 * _TF_MS["1h"] else 2.0
                atr_5m = AtrPercent.calculate(b5m_w) if len(b5m_w) >= 15  else 0.0
                ema = EMAAlignment.calculate(b1h) if b1h else None
                vwap_r = VWAP.calculate(b5m_w or b1h) if (b5m_w or b1h) else None
                pat  = CandlePattern.detect(b5m or b1h) if (b5m or b1h) else "분석 중 …"

                stoch:        dict[str, StochRSIResult] = {}
                stoch_series: dict[str, list[float]]   = {}
                for tf, b in bars.items():
                    stoch[tf], stoch_series[tf] = StochRSI.calculate_with_series(b)

                # ── ind 업데이트 (기존 캐시 기반) ────────────
                ind = dict(existing) if existing else self._simple_ind(ticker)

                ind["atr"]        = atr
                ind["_atr_ready"] = len(b1h) >= _ATR_MIN_BARS   # False → Volatility '데이터 부족' (값은 기존대로)
                ind["_bars_1h"]   = len(b1h)                     # 3열 지표별 데이터 부족 판정 (RSI·ATR 15 · EMA 20·50)
                if b1h:
                    # 1h RSI — 상세 갱신과 같은 계산 (기존 STAGE3 미계산 → 상세 갱신 없으면 클릭 시점 값 고정·없으면 50, 2026-11-29)
                    ind["rsi"] = round(RSI.calculate(b1h), 2)
                ind["atr_pct"]    = atr
                ind["atr_pct_5m"] = atr_5m
                vss = VSS.calculate(b5m or b1h) if (b5m or b1h) else 1.0
                bpr = BPR.from_candles(b1h)     if b1h           else 0.5
                ind["vss"]              = round(vss, 4)
                ind["bpr"]              = round(bpr, 4)
                ind["price_change_pct"] = round(ticker.price_change_pct, 4)
                # 24h 고점 대비 현재가 % — 상세 갱신과 같은 식 (N7: 기존엔 상세 갱신에서만 기록 → 1열 '고점 형성 의심' 불가)
                ind["high_24h_pct"] = (round((ticker.high_24h - ticker.last_price) / ticker.last_price * 100, 2)
                                       if ticker.last_price > 0 else 0.0)
                ind["pattern"] = pat

                if ema:
                    ind["align"] = ema.align
                    ind["e5"]    = ema.ema5
                    ind["e10"]   = ema.ema10
                    ind["e20"]   = ema.ema20
                    ind["e50"]   = ema.ema50

                # volume_ratio — 1m 최근 봉 / 20봉 평균
                b1m_kr = bars.get("1m", [])
                if len(b1m_kr) >= 21:
                    # 현재봉 제외 — backtest_runner._calc_vol_ratio_series 와 동일 정의
                    avg_vol = sum(b.volume for b in b1m_kr[-21:-1]) / 20.0
                    ind["volume_ratio"] = b1m_kr[-1].volume / avg_vol if avg_vol > 0 else 1.0
                else:
                    ind["volume_ratio"] = 1.0

                # swing_bull / swing_bear — 15m 봉 고/저가 구조
                b15m_kr = bars.get("15m", [])
                sw_bull = sw_bear = False
                if len(b15m_kr) >= 6:
                    h = [b.high for b in b15m_kr[-6:]]
                    l = [b.low  for b in b15m_kr[-6:]]
                    sw_bull = (h[-1] > h[-3] > h[-5]) and (l[-1] > l[-3] > l[-5])
                    sw_bear = (h[-1] < h[-3] < h[-5]) and (l[-1] < l[-3] < l[-5])
                ind["swing_bull"] = sw_bull
                ind["swing_bear"] = sw_bear

                if vwap_r:
                    ind["vwap"] = vwap_r.label

                # StochRSI tf 딕셔너리 업데이트
                tf_key_map = {
                    "1m":  "tf1",  "3m":  "tf3",
                    "5m":  "tf5",  "15m": "tf15",
                    "1h":  "tf1h", "4h":  "tf4h", "1d":  "tf1d",
                }
                now_ms = int(time.time() * 1000)
                for tf, key in tf_key_map.items():
                    if tf in stoch:
                        ind[key] = _stoch_tf_dict(stoch[tf], bars[tf], stoch_series.get(tf, []), now_ms,
                                                  [b.volume for b in bars.get("5m", [])[-21:]] if key == "tf5" else [])

                ind["_data_ready"] = True
                with self._lock:
                    if cgen != self._cache_gen:
                        return   # 조회 중 STOP — 비운 캐시에 옛 봉을 쓰지 않음 (F6)
                    if sym == self._engine_sym:
                        return   # 조회 중 엔진 고정 — 엔진 입력은 상세 갱신 값만 (STAGE2와 같음 · G1 엔진 G8 입력 보호)
                    if _has_newer(self._ohlcv_cache.get(sym, {}), bars):
                        return   # 수집 중 더 최신 봉이 반영됨 — 이번 STAGE3 결과로 되돌리지 않음
                    # 네트워크 대기 중 다른 단계가 갱신한 필드를 되돌리지 않도록
                    # 현재 캐시를 기준으로 이 단계 담당 필드만 덮어쓴다.
                    cur = self._ind_cache.get(sym)
                    if cur is not None:
                        merged = dict(cur)
                        merged.update({k: ind[k] for k in _STAGE3_FIELDS if k in ind})
                        ind = merged
                    _apply_liq(ind)   # 엔진 종목은 STAGE3 대상 아님 (함수 첫머리에서 제외)
                    self._set_g8_inputs(ind)   # VSS·BPR·ATR이 바뀜 → Player 금지 조건도 지금 값 (G1)
                    self._ind_cache[sym] = ind
                    sym_cache = self._ohlcv_cache.setdefault(sym, {})
                    sym_cache.update(bars)

            except Exception as e:
                with self._lock:
                    self._last_refresh_error      = f"[stage3:{sym}] {e}"
                    self._last_refresh_error_time = time.time()
                logging.warning("middle STAGE3 %s: %s", sym, e)

        with ThreadPoolExecutor(max_workers=_STAGE3_WORKERS) as pool:
            pool.map(_one, tickers)
        with self._lock:
            if cgen != self._cache_gen:
                return             # 이전 회차 작업 — 새 회차의 첫 완료로 치지 않음 (F6)
            self._stage3_done = True   # 시작 후 첫 완료 → 예고 판정 시작 가능

        # STAGE3 완료 콜백 → TF합의·ATR%·EMA 즉시 UI 반영
        cb = self._on_klines_ready_cb
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _on_ws_ticker_update(self, tickers: list, cgen: int | None = None) -> None:
        """WebSocket 1초 Push 수신 콜백.
        _tickers / _tkr_map / _sorted_tickers 갱신 → 소프트 UI 업데이트.
        5회(5초)마다 _rebuild_ranking_rows() 실행 (Sharp/4TF 모드 풀 갱신).

        !miniTicker@arr는 변경된 심볼만 담으므로(실측 747개 중 메시지당 136~361개) 기존 목록에 병합한다.
        시작 시 REST(_refresh_tickers)가 채운 전체 목록을 유지하고, REST와 같은 기준으로
        TRADING 심볼만 남긴다(_get_trading_symbols 5분 캐시 — 거래정지·상장폐지 심볼 제거).
        cgen: 연결을 만든 회차 (start_auto_refresh) — STOP 직후 늦게 처리된 메시지가 비운 목록을 일부 종목으로 채우지 않음 (G5).
        """
        if not tickers:
            return
        if cgen is None:
            cgen = self._cache_gen
        trading = self._client._get_trading_symbols()
        with self._lock:
            if cgen != self._cache_gen:
                return   # 처리 중 STOP (F6)
            merged = dict(self._tkr_map)
            for t in tickers:
                merged[t.symbol] = t
            if trading:
                merged = {s: t for s, t in merged.items() if s in trading}
            all_tickers = list(merged.values())
            sorted_vol  = sorted(all_tickers, key=lambda t: t.volume_usdt, reverse=True)
            self._tickers        = all_tickers
            self._sorted_tickers = sorted_vol
            self._tkr_map        = merged
            self._vol_rank       = {t.symbol: i + 1 for i, t in enumerate(sorted_vol)}

        # 5회(=5초)마다 ranking_rows 재빌드 (Sharp/4TF 모드용)
        self._ws_update_count += 1
        if self._ws_update_count % 5 == 0:
            self._rebuild_ranking_rows()
            if self._ws_update_count >= 300:   # 5분(300초)마다 카운터 리셋
                self._ws_update_count = 0

        # UI 소프트 갱신 콜백 (1초마다 Change% 숫자 업데이트)
        cb = self._on_ranking_ready_cb
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _on_kline_closed(self, symbol: str, tf: str, bar: OHLCVBar, cgen: int | None = None) -> None:
        """WebSocket klines 봉 마감 콜백 — 마감 봉 최종값을 캐시에 즉시 접합 후 지표 재계산 (REST 없음).
        cgen: 이 WS를 연결한 회차 (start_auto_refresh가 묶음 — STOP 뒤 늦게 전달된 봉은 버림, R4).

        캐시·파생 데이터가 없거나 봉이 이어지지 않으면(누락) REST 상세 갱신으로 보완.
        """
        with self._lock:
            if cgen is not None and cgen != self._cache_gen:
                return   # STOP 전에 연결한 WS가 늦게 전달한 봉 — 비운 캐시를 다시 채우지 않음 (R4)
            if symbol not in (self._engine_sym, self._last_detail_sym):
                return
            cgen   = self._cache_gen
            cached = self._ohlcv_cache.get(symbol, {})
            cur    = cached.get(tf)
            deriv  = self._deriv_cache.get(symbol)
            oi_meta = self._deriv_oi.get(symbol, (0.0, False))
            bars: dict | None = None
            if cur and deriv is not None and all(cached.get(t) for t in _DETAIL_TFS):
                last = cur[-1]
                if bar.close_time <= last.close_time:
                    return                                   # 이미 반영된 봉
                if bar.open_time == last.close_time + 1:
                    bars = dict(cached)
                    # 갱신 경로(REST)와 같은 봉 수 — 꽉 찬 목록만 가장 오래된 봉을 뺌 (A1 — 기존 cur[1:]: 상장 초기처럼 상한보다
                    # 짧은 목록도 실제 첫 봉을 버려 REST보다 1봉 적은 창으로 StochRSI·거시 계산)
                    bars[tf] = (cur + [bar])[-(_KLINES_LIMITS[tf] - 1):]
        if bars is None:
            threading.Thread(target=self._refresh_detail, args=(symbol, cgen), daemon=True).start()
            return
        self._compute_detail(symbol, bars, *deriv, cgen=cgen, oi_meta=oi_meta)

    def _refresh_tickers(self) -> None:
        cgen = self._cache_gen
        try:
            tickers = self._tkr_svc.fetch_all()
            if not tickers:
                # 조회 실패(네트워크·5xx·429 → 빈 응답): 직전 시세 유지 — 덮어쓰면 1열 목록이 비고, WS 복구 뒤에도
                # 바뀐 종목만 다시 채워져 일부 종목 순위가 됨 (2026-11-16)
                with self._lock:
                    kept = len(self._tickers)
                logging.warning("middle _refresh_tickers: REST 시세 빈 응답 — 직전 시세 유지 (%d종목)", kept)
                return
            # 거래량 내림차순 정렬 — 다른 Sort by 모드의 스코어링 풀로 사용
            sorted_vol = sorted(tickers, key=lambda t: t.volume_usdt, reverse=True)
            vol_rank = {t.symbol: i + 1 for i, t in enumerate(sorted_vol)}
            with self._lock:
                if cgen != self._cache_gen:
                    return   # 조회 중 STOP — 비운 시세 목록을 옛 값으로 채우지 않음 (F6)
                self._tickers         = tickers          # API 응답 원본 (전체)
                self._sorted_tickers  = sorted_vol       # 거래량 내림차순 (전체)
                self._tkr_map         = {t.symbol: t for t in tickers}
                self._vol_rank        = vol_rank
                self._last_tkr_refresh = time.time()
                self._tickers_full_loaded = True
            self._rebuild_ranking_rows()
            # 5초 ticker 갱신 완료 콜백 → middle_panel 경량 랭킹 업데이트
            cb = self._on_ranking_ready_cb
            if cb is not None:
                try:
                    cb()   # → middle_panel._soft_update_ranking()
                except Exception:
                    pass
        except Exception as e:
            logging.warning("middle _refresh_tickers: %s", e)

    def _rebuild_ranking_rows(self) -> None:
        """Sharp Rise/Decline/Volatility/4TF 모드용 랭킹 풀 빌드.
        거래량 상위 200개 기준 — 유동성 높은 심볼 우선.
        (24h Ticker 모드는 get_all_ranked_by_change() 별도 사용)
        """
        with self._lock:
            cgen = self._cache_gen
            # 거래량 정렬된 상위 200개 (기존: API 응답 순서 첫 200개 → 수정)
            tickers_snap = list(self._sorted_tickers[:200])
        use_macro = self._m4_use_macro()
        rows = [self._make_row(t, use_macro) for t in tickers_snap]
        with self._lock:
            if cgen != self._cache_gen:
                return   # 만드는 중 STOP — 비운 목록에 옛 행을 넣지 않음 (G5)
            self._ranking_rows = rows

    def get_all_ranked_by_change(self, limit: int = 100) -> list:
        """24h Ticker 모드 전용: 전체 심볼 변동률 내림차순 top N 반환 (블랙리스트 먼저 제외 — _change_ranked).
        tickers[:200] 절단 없이 전체에서 가장 많이 오른 심볼 표시.
        """
        use_macro = self._m4_use_macro()
        return [self._make_row(t, use_macro) for t in self._change_ranked(limit)]

    def _change_ranked(self, limit: int) -> list[SymbolTicker]:
        """24h 변동률 내림차순 상위 limit — 블랙리스트를 먼저 빼고 자른다 (항상 limit개, 2026-11-12).
        1열 24h Ticker 목록과 가격 예고 '목록' 조건의 단일 정의."""
        with self._lock:
            tickers_snap = list(self._tickers)   # 전체 원본 복사
        tickers_snap = [t for t in tickers_snap if not self._list_excluded(t.symbol)]
        tickers_snap.sort(key=lambda t: t.price_change_pct, reverse=True)
        return tickers_snap[:limit]

    def get_newlisted_rows(self) -> list:
        """Newly Listed 모드 전용: 전체 _tickers에서 상장 30일 이내 심볼만 행 반환.
        get_ranking_rows()의 거래량 상위 200개 제한 없이 전체 유니버스 탐색.
        """
        with self._lock:
            tickers_snap = list(self._tickers)
        use_macro = self._m4_use_macro()
        return [self._make_row(t, use_macro) for t in self._newly_tickers(tickers_snap)]

    def _newly_tickers(self, tickers: list[SymbolTicker]) -> list[SymbolTicker]:
        """상장 0~30일(24시간 미만 포함 — Newly N4)·TradFi 계약 제외(주식·ETF·원자재·FX·Pre-IPO) 종목.
        onboardDate 미상은 제외."""
        with self._lock:
            onboard = dict(self._onboard_map)
            tradfi  = set(self._tradfi_syms)
        out = []
        for t in tickers:
            ob = onboard.get(t.symbol, 0)
            if ob and t.symbol not in tradfi and 0 <= _days_since_listing(ob) <= _NEWLY_MAX_DAYS:
                out.append(t)
        return out

    def _refresh_targets(self, n: int) -> list[SymbolTicker]:
        """STAGE2·STAGE3 갱신 대상 = 거래량 상위 n + 신규 상장(30일 이내·TradFi 제외) — 신규 상장은 대부분 거래량 상위 100 밖이라
        지표를 한 번도 받지 못해 Newly Listed 목록이 기본값 '자격 미달'로만 채워지던 문제 (2026-11-16 Newly ①).
        추가 대상은 _newly_syms로 기록 → _ind_fresh(채점·표시 갱신 대상 판정)에 포함."""
        with self._lock:
            ranked = list(self._sorted_tickers)
        top = ranked[:n]
        top_set = {t.symbol for t in top}
        extra = [t for t in self._newly_tickers(ranked[n:]) if t.symbol not in top_set]
        with self._lock:
            self._newly_syms = {t.symbol for t in extra}
            # 화면 선택 종목(2열·3열이 보는 종목)이 대상 밖이면 추가 — 클릭 때 1회 조회 뒤 갱신이 없어 파생 값 '미수신'·지표 고정 (2026-12-05 C8).
            # 하단 배정 종목도 같은 방식 (F1). 엔진 종목은 넣지 않음 (상세 갱신·WS 경로만 — 엔진 입력 불변)
            for sym in dict.fromkeys((self._last_detail_sym, self._assigned_sym)):
                sel = self._tkr_map.get(sym)
                if (sel is not None and sym != self._engine_sym and sym not in top_set
                        and sym not in self._newly_syms):
                    extra.append(sel)
            # 갱신 대상 밖으로 빠진 종목의 봉 지표는 옛 값 — 준비 해제 → 다시 들어오면 다음 STAGE3 계산까지 채점·표시 보류
            # (2026-12-06 — 기존: 순위 복귀 즉시 몇 시간 전 ATR·StochRSI로 채점). 엔진 종목은 제외 (엔진 입력 불변)
            keep = top_set | {t.symbol for t in extra} | {self._engine_sym}
            for s, ind in list(self._ind_cache.items()):
                if s not in keep and ind.get("_data_ready"):
                    self._ind_cache[s] = dict(ind, _data_ready=False)
        return top + extra

    def _fetch_onboard_map(self) -> None:
        ok = False
        try:
            ei = self._client.fetch_exchange_info()
            if ei:
                m = _build_onboard_map(ei)
                tf = _build_tradfi_set(ei)
                with self._lock:
                    self._onboard_map = m
                    self._tradfi_syms = tf
                ok = True
        except Exception:
            pass
        self._onboard_ok = ok

    def _refresh_detail(self, symbol: str, cgen: int | None = None) -> None:
        """선택 심볼 전체 지표 갱신 (REST).
        cgen: 요청한 시점 회차 (클릭·엔진 고정·봉 마감 보완이 넘김 — 스레드 시작 전 STOP이면 쓰지 않음, R3·R4)."""
        if cgen is None:
            cgen = self._cache_gen
        try:
            # OHLCV 7 TF 병렬 수집
            with ThreadPoolExecutor(max_workers=len(_DETAIL_TFS)) as ex:
                futs = {tf: ex.submit(self._ohlcv_svc.fetch, symbol, tf, _KLINES_LIMITS[tf])
                        for tf in _DETAIL_TFS}
                bars: dict[str, list[OHLCVBar]] = {tf: fut.result() for tf, fut in futs.items()}

            # 파생 데이터
            fr  = self._get_funding(symbol)
            oi, oi_1h, oi_ok, oi_1h_ok = self._fetch_oi(symbol)
            if not oi_ok:
                oi = None   # 조회 실패·이력 부족 — 실제 0%와 구분 (엔진 G8 '세력 매집' 보류)
            ls  = self._ls_svc.fetch(symbol)
            deriv_ts = time.time()   # 파생 데이터 조회 시각 — WS 봉 마감 재계산도 이 시각 기준 (재계산 시각 아님)

            with self._lock:
                if cgen != self._cache_gen:
                    return   # 조회 중 STOP — 비운 캐시에 옛 값을 쓰지 않음 (F6)
                ls_ts, ls_reused = deriv_ts, False
                if ls is None and symbol != self._engine_sym:
                    # 롱숏만 조회 실패 — 180초 안에 받은 값(STAGE2·직전 상세 갱신)과 그 수신 시각 유지 (A2 — STAGE2 조회 실패 규칙 P1과
                    # 같음, 기존: 몇 초 전 STAGE2 값을 버리고 '미수신'). 엔진 종목은 그대로 진입 보류 (엔진 입력 규칙 불변)
                    cur = self._ind_cache.get(symbol) or {}
                    if cur.get("_ls_ts", 0.0) and deriv_ts - cur["_ls_ts"] <= _DERIV_FRESH_SEC:
                        lr = cur.get("long_ratio", 50.0)
                        ls = LongShortData(symbol=symbol, long_account_pct=lr, short_account_pct=100.0 - lr,
                                           long_short_ratio=lr / (100.0 - lr) if lr < 100.0 else 0.0, timestamp=0)
                        ls_ts, ls_reused = cur["_ls_ts"], True
                self._deriv_cache[symbol] = (fr, oi, ls, oi_1h, ls_ts, deriv_ts)
                self._deriv_oi[symbol] = (deriv_ts if oi is not None else 0.0, oi_1h_ok)
                # 단조 가드 — WS로 이미 반영된 더 최신 봉을 REST 응답(마감 직후 이전 봉까지)으로 되돌리지 않음
                cached = self._ohlcv_cache.get(symbol, {})
                for tf in _DETAIL_TFS:
                    cb = cached.get(tf)
                    if cb and (not bars.get(tf) or cb[-1].close_time > bars[tf][-1].close_time):
                        bars[tf] = cb
                ob = self._onboard_map.get(symbol, 0)
            # 봉이 있어야 할 TF(상장 후 2봉 이상 지남·상장일 미상)가 비었으면 조회 실패 — 지표 미준비로 둠 (2026-12-05 D6).
            # 기존: ATR 0·EMA 0·K 50으로 _data_ready True → 엔진 G4·G_ema 생략(백테스트는 실제 값으로 판정)
            now_ms = int(time.time() * 1000)
            bars_ok = all(bars.get(tf) or (ob and now_ms - ob < 2 * _TF_MS[tf]) for tf in _DETAIL_TFS)
        except Exception as e:
            with self._lock:
                self._last_refresh_error      = f"[detail:{symbol}] {e}"
                self._last_refresh_error_time = time.time()
            logging.warning("middle detail %s: %s", symbol, e)
            return
        self._compute_detail(symbol, bars, fr, oi, ls, oi_1h, ls_ts, deriv_ts, bars_ok, cgen,
                             oi_meta=(deriv_ts, oi_1h_ok), ls_reused=ls_reused)

    def _compute_detail(self, symbol: str, bars: dict, fr, oi, ls, oi_1h: float = 0.0,
                        ls_ts: float = 0.0, fr_ts: float = 0.0, bars_ok: bool = True,
                        cgen: int | None = None, oi_meta: tuple | None = None, ls_reused: bool = False) -> None:
        """봉·파생 데이터로 상세 지표 계산 후 캐시 반영 — REST 갱신·WS 봉 마감 접합 공용.
        oi: 10분 OI 변화율 · oi_1h: 1시간 OI 변화율 (Sharp rise OI 항목) · ls_ts·fr_ts: 롱숏·FR 수신 시각
        (STAGE2가 한 항목만 받으면 그 항목만 새 시각, P1).
        롱숏·FR·OI 조회 실패(None)면 값은 기존대로 50%·0%·0%, 롱숏·FR 성공 시각은 0 → 채점 보류.
        엔진은 실패한 값을 쓰는 G8 금지 항목의 진입을 보류한다 (_player_keys None·_g8_missing).
        oi_meta: (OI 실제 값 수신 시각, 1시간 OI 실제 값 여부) — 없으면 파생 캐시와 함께 기록한 값 (R1).
        ls_reused: 롱숏 조회 실패로 180초 안 값을 다시 쓴 계산 (A2) — 그 사이 이 종목이 엔진 종목이 되면 쓰지 않음."""
        if oi_meta is None:
            with self._lock:
                oi_meta = self._deriv_oi.get(symbol, (0.0, False))
        try:
            # 지표 계산 (1h 기준)
            b1h  = bars.get("1h", [])
            b5m  = bars.get("5m", [])
            b5m_w = b5m[-_VWAP_ATR5M_BARS:]   # VWAP·5m ATR% 창 (STAGE3와 같음)
            rsi  = RSI.calculate(b1h)
            bpr  = BPR.from_candles(b1h)
            vss  = VSS.calculate(b5m or b1h)
            atr    = AtrPercent.calculate(b1h)
            atr_5m = AtrPercent.calculate(b5m_w) if len(b5m_w) >= 15 else 0.0
            ema  = EMAAlignment.calculate(b1h)
            vwap_r = VWAP.calculate(b5m_w or b1h)
            pat  = CandlePattern.detect(b5m or b1h)

            # StochRSI 7 TF
            stoch:        dict[str, StochRSIResult] = {}
            stoch_series: dict[str, list[float]]   = {}
            for tf, b in bars.items():
                stoch[tf], stoch_series[tf] = StochRSI.calculate_with_series(b)

            # 파생 값
            fr_pct   = fr.funding_rate * 100.0 if fr else 0.0
            long_pct = ls.long_account_pct  if ls else 50.0
            oi_chg   = oi if oi is not None else 0.0

            # 청산 근접도
            liq = LiquidationProximityPanel.estimate(atr, fr_pct, long_pct)

            # ticker (price_chg_pct 전달을 위해 앞으로 이동)
            tkr = self._tkr_map.get(symbol)
            price_chg = tkr.price_change_pct if tkr else 0.0

            # Player Detection
            det = TagDetector.detect(
                long_pct=long_pct, fr_pct=fr_pct,
                oi_change_pct=oi_chg, vss=vss, bpr=bpr, atr_pct=atr,
                price_chg_pct=price_chg,
            )

            # 에너지 균형·권장 레버리지는 3열이 표시할 때 현재 값으로 계산 (2026-11-29 — 기존: 상세 갱신 때만 계산해
            # STAGE2·STAGE3가 바꾼 ATR·롱숏과 어긋남, 에너지 계산식은 3열과 중복)

            # ind dict 구성
            ind = self._build_ind_dict(
                symbol=symbol, tkr=tkr, bars=bars, stoch=stoch,
                stoch_series=stoch_series,
                rsi=rsi, bpr=bpr, vss=vss, atr=atr, atr_5m=atr_5m, ema=ema,
                vwap_r=vwap_r, pat=pat, fr_pct=fr_pct, oi_chg=oi_chg, oi_1h=oi_1h,
                long_pct=long_pct, liq=liq,
                # 롱숏 조회 실패(ls 없음)면 None — 기본값 50%로 만든 키(청산 헌터 등 누락)로 엔진 G8을 통과시키지 않고
                # 'Player 판정 데이터 미준비'로 진입 보류 (2026-12-01 P3)
                player_keys=list(det.keys) if ls else None,
                ls_ts=ls_ts if ls else 0.0, fr_ts=fr_ts if fr else 0.0,
                atr_ready=len(b1h) >= _ATR_MIN_BARS,
            )

            # 조회 실패한 엔진 G8 입력 — ProhibitionFilter가 이 값을 쓰는 금지 항목만 진입 보류 (2026-12-04)
            ind["_g8_missing"] = tuple(k for k, v in (("fr", fr), ("oi", oi)) if v is None)
            ind["_oi_ts"]    = oi_meta[0] if oi is not None else 0.0   # 화면 OI 미수신·STAGE3 금지 재계산 기준 (R1)
            ind["_oi_1h_ok"] = oi is not None and oi_meta[1]
            if not bars_ok:
                ind["_data_ready"] = False   # 봉 조회 실패 — 엔진 '실시간 지표 미준비' 진입 보류·화면 준비 중 (다음 갱신에서 재조회)

            # volume_ratio — 1m 최근 봉 / 20봉 평균
            b1m_d = bars.get("1m", [])
            if len(b1m_d) >= 21:
                # 현재봉 제외 — backtest_runner._calc_vol_ratio_series 와 동일 정의
                avg_v = sum(b.volume for b in b1m_d[-21:-1]) / 20.0
                ind["volume_ratio"] = b1m_d[-1].volume / avg_v if avg_v > 0 else 1.0
            else:
                ind["volume_ratio"] = 1.0

            # swing_bull / swing_bear — 15m 봉 고/저가 구조
            b15m_d = bars.get("15m", [])
            s_bull = s_bear = False
            if len(b15m_d) >= 6:
                hd = [b.high for b in b15m_d[-6:]]
                ld = [b.low  for b in b15m_d[-6:]]
                s_bull = (hd[-1] > hd[-3] > hd[-5]) and (ld[-1] > ld[-3] > ld[-5])
                s_bear = (hd[-1] < hd[-3] < hd[-5]) and (ld[-1] < ld[-3] < ld[-5])
            ind["swing_bull"] = s_bull
            ind["swing_bear"] = s_bear

            with self._lock:
                if cgen is not None and cgen != self._cache_gen:
                    return   # 계산 중 STOP (F6)
                if _has_newer(self._ohlcv_cache.get(symbol, {}), bars):
                    return   # 계산 중 더 최신 봉이 반영됨 — 그 결과 유지
                if ls_reused and symbol == self._engine_sym:
                    return   # 다시 쓴 롱숏으로 계산하는 중 엔진 고정 — 엔진 입력은 고정이 시작한 엔진 상세 갱신 값만 (A2, 엔진 규칙 불변)
                if symbol != self._engine_sym:
                    # 화면 종목 — STAGE2·3와 같은 정의·입력 (G1: 1분봉 마감 재계산이 오래된 롱숏·펀딩비로 키를 만들어
                    # 매분 ✅·⛔가 번갈아 바뀌던 문제 · 반올림 저장 값 기준 통일). 엔진 종목은 위 계산 그대로 (엔진 입력 불변)
                    self._set_g8_inputs(ind, ind["_g8_missing"])
                self._ind_cache[symbol] = ind
                self._ohlcv_cache[symbol] = bars

            # Fix②: 실데이터 준비 완료 콜백 — after(0)으로 메인 스레드에 위임
            # cb 자체가 after() 를 호출하므로 백그라운드에서 호출해도 안전
            cb = self._on_detail_ready_cb
            if cb is not None:
                try:
                    cb(symbol)   # → middle_panel._on_data_ready(symbol)
                except Exception:
                    pass         # 위젯 삭제/None 상황 무시

        except Exception as e:
            with self._lock:
                self._last_refresh_error      = f"[detail:{symbol}] {e}"
                self._last_refresh_error_time = time.time()
            logging.warning("middle detail %s: %s", symbol, e)

    # ══ dict 빌더 ═════════════════════════════════════════════

    def _build_ind_dict(
        self, symbol, tkr, bars, stoch,
        stoch_series,
        rsi, bpr, vss, atr, atr_5m, ema, vwap_r, pat,
        fr_pct, oi_chg, oi_1h, long_pct, liq,
        player_keys,
        ls_ts=0.0, fr_ts=0.0, atr_ready=False,
    ) -> dict:
        price = tkr.last_price if tkr else 1.0
        chg   = tkr.price_change_pct if tkr else 0.0

        # tf dict 매핑 (mockup 키 → 실제 TF)
        tf_key_map = {
            "tf1": "1m", "tf3": "3m", "tf5": "5m", "tf15": "15m",
            "tf1h": "1h", "tf4h": "4h", "tf1d": "1d",
        }

        d: dict = {
            # 기술 지표
            "rsi":     round(rsi, 2),
            "bpr":     round(bpr, 4),
            "vss":     round(vss, 4),
            "atr":        atr,      # SYMBOL_IND에서 "atr" 키 사용
            "atr_pct":    atr,      # 두 이름 모두 지원
            "atr_pct_5m": atr_5m,   # 5m ATR% — SL 자동 계산용
            "_bars_1h":   len(bars.get("1h", [])),   # 3열 지표별 데이터 부족 판정 (RSI·ATR 15 · EMA 20·50)
            # EMA
            "e5":    ema.ema5,
            "e10":   ema.ema10,
            "e20":   ema.ema20,
            "e50":   ema.ema50,
            "align": ema.align,
            # VWAP
            "vwap":   vwap_r.label,
            # 캔들 패턴
            "pattern": pat,
            # 펀딩비 (% 단위, SYMBOL_IND 포맷 호환)
            "funding_rate": fr_pct,
            # OI 변화 %
            "oi_change": round(oi_chg, 2),
            "oi_change_1h": oi_1h,   # 1시간 OI 변화 % (Sharp rise OI 항목)
            # 롱숏 비율
            "long_ratio": round(long_pct, 2),
            # 청산 근접도 (추정)
            "liq_long_pct":  liq.liq_long_pct,
            "liq_short_pct": liq.liq_short_pct,
            # 차트용
            "base":  round(price, 8),
            "trend": 0.0,
            # 신규 상장 생애주기용
            "price_change_pct": round(chg, 4),
            "high_24h_pct":     round((tkr.high_24h - price) / price * 100, 2)
                                if tkr and price > 0 else 0.0,
            # 거래량
            "volume": {
                "rank":  self._vol_rank.get(symbol, 999),
                "usd_b": round((tkr.volume_usdt / 1e9) if tkr else 0.0, 3),
            },
            # Player 태그 (내부용) — _player_keys: 절단 전 전체 키 (엔진 금지 조건)
            #   상세 갱신·STAGE2·STAGE3(_set_g8_inputs)가 생성 — 없으면 엔진은 Player 판정 데이터 미준비로 진입 보류
            #   (화면 표시 태그는 get_player 단일 정의 사용)
            "_player_keys": player_keys,
            # 롱숏·FR 조회 성공 시각 (실패 = 0 → 채점 보류, ind_ready) — 엔진 미사용
            "_ls_ts": ls_ts,
            "_fr_ts": fr_ts,
            "_atr_ready": atr_ready,   # 1h 봉 15개 이상으로 ATR% 계산 (False → Volatility '데이터 부족')
            "_data_ready":  True,
        }

        # StochRSI TF dict 추가 (elapsed = 방향이 실제 시작된 봉 마감부터 — 백테스트와 같은 정의, _state_elapsed)
        now_ms = int(time.time() * 1000)
        for tf_key, tf_real in tf_key_map.items():
            d[tf_key] = _stoch_tf_dict(stoch.get(tf_real), bars.get(tf_real, []), stoch_series.get(tf_real, []), now_ms,
                                       [b.volume for b in bars.get(tf_real, [])[-21:]] if tf_key == "tf5" else [])

        return d

    def _simple_ind(self, tkr: SymbolTicker) -> dict:
        """ticker 데이터만으로 생성하는 최소 ind dict."""
        chg_dir = "▲" if tkr.price_change_pct > 0 else "▼" if tkr.price_change_pct < 0 else "↔"
        tf_default = _stoch_tf_dict(None)
        d: dict = {
            "rsi": 50.0, "bpr": 0.5, "vss": 1.0, "atr": 2.0, "atr_pct": 2.0, "atr_pct_5m": 0.0,
            "e5": tkr.last_price, "e10": tkr.last_price, "e20": tkr.last_price,
            "e50": tkr.last_price,
            "align": "혼조", "vwap": "VWAP 근접", "pattern": "분석 중 …",
            "funding_rate": 0.0, "oi_change": 0.0, "oi_change_1h": 0.0, "long_ratio": 50.0,
            "price_change_pct": round(tkr.price_change_pct, 4),
            "liq_long_pct": -2.0, "liq_short_pct": 2.0,
            "base": tkr.last_price, "trend": 0.0,
            "volume": {"rank": self._vol_rank.get(tkr.symbol, 999),
                       "usd_b": round(tkr.volume_usdt / 1e9, 3)},
            "_days_listed": 9999,
            "volume_ratio": 1.0,
            "swing_bull": False,
            "swing_bear": False,
            "_data_ready":  False,
        }
        for k in ("tf1","tf3","tf5","tf15","tf1h","tf4h","tf1d"):
            d[k] = dict(tf_default)
        return d

    def _default_ind(self) -> dict:
        """심볼 정보 없을 때 반환할 기본 ind dict."""
        tf_default = _stoch_tf_dict(None)
        d: dict = {
            "rsi": 50.0, "bpr": 0.5, "vss": 1.0, "atr": 2.0, "atr_pct": 2.0, "atr_pct_5m": 0.0,
            "e5": 100.0, "e10": 99.0, "e20": 98.0, "e50": 97.0,
            "align": "혼조", "vwap": "VWAP 근접", "pattern": "분석 중 …",
            "funding_rate": 0.0, "oi_change": 0.0, "oi_change_1h": 0.0, "long_ratio": 50.0,
            "liq_long_pct": -2.0, "liq_short_pct": 2.0,
            "base": 100.0, "trend": 0.0,
            "volume": {"rank": 999, "usd_b": 0.0},
            "_days_listed": 9999,
            "volume_ratio": 1.0,
            "swing_bull": False,
            "swing_bear": False,
            "_data_ready":  False,
        }
        for k in ("tf1","tf3","tf5","tf15","tf1h","tf4h","tf1d"):
            d[k] = dict(tf_default)
        return d

    # ══ 랭킹 행 빌더 ══════════════════════════════════════════════

    def _make_row(self, tkr: SymbolTicker, use_macro: bool) -> tuple:
        """ticker → 실데이터 11-tuple 랭킹 행 생성.
        use_macro: 1열 Sort by와 이름이 같은 엔진 모드의 G7.5 적용 여부 (_m4_use_macro)."""
        sym  = tkr.symbol
        chg  = tkr.price_change_pct

        # [1] 신규 상장 days
        days = self.get_listing_days(sym)

        # [2,3] M4 진입 준비 상태 (G2 15m RSI 50 + G7.5 거시 점수) — 엔진 M4Entry와 같은 판정
        # 갱신 대상 밖 종목의 남은 캐시(옛 값)는 쓰지 않음 → '데이터 없음'·추세 단계는 24h 변동률 구간 (_ind_fresh)
        fresh = self._ind_fresh(sym)
        ind = self._ind_cache.get(sym) if fresh else None
        if ind is not None and not ind.get("_data_ready", True):
            ind = None   # 봉 지표 미준비(순위 복귀 직후 옛 봉·조회 실패) — '로딩중'·24h 변동률 단계 (2026-12-06)
        b15 = self._ohlcv_cache.get(sym, {}).get("15m", []) if fresh else []
        rsi15: float | None = None
        if ind and len(b15) >= _G2_RSI_BARS:
            # G2: 엔진·백테스트와 같은 15m 마감 봉 19개 RSI(14) — 엔진도 이 캐시(get_ohlcv)를 사용
            _rsi_list = calc_rsi_series([b.close for b in b15[-_G2_RSI_BARS:]], period=14)
            if _rsi_list:
                rsi15 = _rsi_list[-1]
        if rsi15 is not None:
            # G7.5: 거시 추세 점수 -3~+3 (M4Entry G7.5 게이트 동일 로직)
            macro_score = 0
            for _tf in ("tf1h", "tf4h", "tf1d"):
                _k  = ind.get(_tf, {}).get("k", 50.0)
                _d  = ind.get(_tf, {}).get("d", 50.0)
                _sp = _k - _d
                if   _sp >=  2.0: macro_score += 1
                elif _sp <= -2.0: macro_score -= 1

            if rsi15 > 50.0:            # G2 롱만 통과
                if use_macro and macro_score <= -1:
                    align_txt = "▲ 거시차단"
                    align_col = _ORA
                else:
                    align_txt = "▲ 롱 대기"
                    align_col = _POS
            elif rsi15 < 50.0:          # G2 숏만 통과
                if use_macro and macro_score >= 1:
                    align_txt = "▼ 거시차단"
                    align_col = _YEL
                else:
                    align_txt = "▼ 숏 대기"
                    align_col = _NEG
            else:                       # RSI 정확히 50 — 엔진 G2 롱·숏 모두 통과
                align_txt = "↔ 중립"
                align_col = _DIM
        elif fresh:
            align_txt = "─ 로딩중"      # 갱신 대상(거래량 상위 100·엔진·선택·신규 상장 — _ind_fresh, 2026-12-06) — 다음 STAGE3 완료 시 표시
            align_col = _DIM
        else:
            align_txt = "─ 데이터 없음"  # 갱신 대상 밖 — 15m 봉·지표를 계산하지 않음
            align_col = _DIM

        # [4,5] 24h 변동률
        chg_txt = f"  {chg:+.2f}%"
        chg_col = _POS if chg > 0 else (_NEG if chg < 0 else _DIM)

        # [6,7] Cumulative (세션 중 누적 — 단순화: 24h 변동률 사용)
        cum_txt = f"{chg:+.2f}%"
        cum_col = chg_col

        # [8,9,10] 장 단계 (EMA 정배열/역배열 기반)
        ema_align = ind.get("align", "혼조") if ind else "혼조"
        if ema_align == "정배열":
            phase_txt, phase_col, prio = "▲▲ 상승 진행", _POS, 3
        elif ema_align == "역배열":
            phase_txt, phase_col, prio = "▼▼ 하락 진행", _NEG, 3
        elif chg > 5:
            phase_txt, phase_col, prio = "▲! 급등 진행",  _ORA, 5
        elif chg < -5:
            phase_txt, phase_col, prio = "▼! 급락 진행",  _ORA, 5
        elif chg > 2:
            phase_txt, phase_col, prio = "▲ 상승 초기",   _LGR, 2
        elif chg < -2:
            phase_txt, phase_col, prio = "▼ 하락 초기",   _NEG, 2
        else:
            phase_txt, phase_col, prio = "⟳ 전환 대기",   _YEL, 4

        return (sym, days,
                align_txt, align_col,
                chg_txt, chg_col,
                cum_txt, cum_col,
                phase_txt, phase_col,
                prio)

