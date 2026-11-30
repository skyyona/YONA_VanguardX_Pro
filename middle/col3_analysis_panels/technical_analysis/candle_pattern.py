"""
middle/col3_analysis_panels/technical_analysis/candle_pattern.py
주요 캔들 패턴 감지 — 3열 기술 분석 탭 표시 전용 (마지막 마감 5분봉 기준, 엔진·1열 미사용)
도지·장악형·망치형·슈팅스타·장대봉 감지
"""
from __future__ import annotations

from middle.models import OHLCVBar


class CandlePattern:
    """캔들 패턴 감지기.

    장악형은 직전·현재 2봉, 망치형·슈팅스타는 직전 3봉 추세(하락 후·상승 후) 확인 — 최소 4봉.
    """

    # 도지 판단 기준: 몸통 / 전체 길이 비율
    DOJI_RATIO = 0.1
    # 망치형/슈팅스타: 수염 길이 / 전체 길이
    HAMMER_WICK_RATIO = 0.6

    @classmethod
    def detect(cls, bars: list[OHLCVBar]) -> str:
        """최신 봉 기준 패턴 감지. 감지된 패턴명 반환 (없으면 "패턴 없음").
        bars: 시간 순 OHLCV (최소 2봉)
        """
        if len(bars) < 2:
            return "데이터 부족"

        cur  = bars[-1]
        prev = bars[-2]

        # ── 현재 봉 기본값 ──────────────────────────
        c_body  = abs(cur.close - cur.open)
        c_range = cur.high - cur.low
        if c_range <= 0:
            return "패턴 없음"

        # ── 도지 (몸통이 매우 작음) ─────────────────
        if c_body / c_range <= cls.DOJI_RATIO:
            return "도지 🕯  (추세 전환 주시)"

        c_is_bull = cur.close > cur.open
        p_is_bull = prev.close > prev.open
        p_body    = abs(prev.close - prev.open)
        p_range   = prev.high - prev.low
        # 직전 봉이 도지(몸통 거의 없음)면 장악형 아님 — 기존: 도지 다음 양봉·음봉을 장악형으로 판정 (2026-11-30)
        p_has_body = p_range > 0 and p_body / p_range > cls.DOJI_RATIO

        # ── 강세 장악형 (Bullish Engulfing) ─────────
        if (p_has_body and not p_is_bull and c_is_bull
                and cur.open <= min(prev.open, prev.close)
                and cur.close >= max(prev.open, prev.close)):
            return "강세 장악형 🕯  (상승 반전 신호)"

        # ── 약세 장악형 (Bearish Engulfing) ─────────
        if (p_has_body and p_is_bull and not c_is_bull
                and cur.open >= max(prev.open, prev.close)
                and cur.close <= min(prev.open, prev.close)):
            return "약세 장악형 🕯  (하락 반전 신호)"

        c_upper_wick = cur.high - max(cur.open, cur.close)
        c_lower_wick = min(cur.open, cur.close) - cur.low

        # 직전 3봉 추세 — 망치형은 하락 후, 슈팅스타는 상승 후에만 (기존: 추세 확인 없음 · 망치형은 양봉만)
        fell = len(bars) >= 4 and bars[-2].close < bars[-4].close
        rose = len(bars) >= 4 and bars[-2].close > bars[-4].close

        # ── 망치형 (Hammer) — 하락 추세 후 긴 하단 수염 (양봉·음봉 모두) ──
        if (fell
                and c_lower_wick >= c_range * cls.HAMMER_WICK_RATIO
                and c_upper_wick <= c_body * 0.3):
            return "망치형 🔨  (상승 반전 가능)"

        # ── 슈팅스타 (Shooting Star) — 상승 추세 후 긴 상단 수염 (양봉·음봉 모두) ──
        if (rose
                and c_upper_wick >= c_range * cls.HAMMER_WICK_RATIO
                and c_lower_wick <= c_body * 0.3):
            return "슈팅스타 ⭐  (하락 반전 가능)"

        # ── 강세 장대 양봉 ──────────────────────────
        if c_is_bull and c_body >= c_range * 0.7:
            return "장대 양봉 📈  (강세 지속)"

        # ── 약세 장대 음봉 ──────────────────────────
        if not c_is_bull and c_body >= c_range * 0.7:
            return "장대 음봉 📉  (약세 지속)"

        return "패턴 없음"

