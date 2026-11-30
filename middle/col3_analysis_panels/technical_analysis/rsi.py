"""
middle/col3_analysis_panels/technical_analysis/rsi.py
RSI (Relative Strength Index) — 1시간봉 RSI(14)
3열 기술 분석·종합분석 표시용 (과매수·과매도 기준 OVERBOUGHT·OVERSOLD 공용 — 엔진 G2는 15m RSI 별도)
"""
from __future__ import annotations

from middle.models import OHLCVBar
from middle.widget.constants import POSITIVE as _POS, NEGATIVE as _NEG, ACCENT_BLUE as _BLU


class RSI:
    """RSI 계산기 (Wilder smoothing)."""

    DEFAULT_PERIOD = 14
    OVERBOUGHT     = 70.0   # 기술 분석 탭·종합분석 공용 (2026-11-30: 기존 종합분석 75/25 — 탭 70/30과 달랐음)
    OVERSOLD       = 30.0

    @classmethod
    def calculate(cls, bars: list[OHLCVBar], period: int = DEFAULT_PERIOD) -> float:
        """Wilder smoothing RSI 반환 (0~100).
        bars: 시간 순 OHLCV 리스트 (최소 period+1개 필요).
        데이터 부족 시 50.0 반환.
        """
        closes = [b.close for b in bars]
        return cls.from_closes(closes, period)

    @classmethod
    def from_closes(cls, closes: list[float], period: int = DEFAULT_PERIOD) -> float:
        if len(closes) < period + 1:
            return 50.0

        gains, losses = [], []
        for i in range(1, len(closes)):
            delta = closes[i] - closes[i - 1]
            gains.append(max(delta, 0.0))
            losses.append(max(-delta, 0.0))

        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period

        for i in range(period, len(gains)):
            avg_gain = (avg_gain * (period - 1) + gains[i]) / period
            avg_loss = (avg_loss * (period - 1) + losses[i]) / period

        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return round(100.0 - 100.0 / (1.0 + rs), 2)

    @staticmethod
    def label(v: float) -> str:
        return "(Overbought)" if v > RSI.OVERBOUGHT else ("(Oversold)" if v < RSI.OVERSOLD else "(Neutral)")

    @staticmethod
    def color(v: float) -> str:
        return _NEG if v > RSI.OVERBOUGHT else (_POS if v < RSI.OVERSOLD else _BLU)

