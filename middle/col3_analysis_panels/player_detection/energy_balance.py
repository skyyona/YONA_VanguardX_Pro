"""
middle/col3_analysis_panels/player_detection/energy_balance.py
에너지 균형 (롱/숏) 계산 — 3열 Player Detection 분할 바·종합분석 엔진 판단·권장 레버리지 공용 단일 정의

가중 합산:
  BPR(매수압박) 50% + RSI 1h 25% + VWAP 위치 15% + StochRSI K(1h) 10%
  VWAP 위치: 위 15% · 근접 7.5% · 아래 0% — 모든 입력이 중립(BPR 0.5·RSI 50·VWAP 근접·K 50)이면 정확히 0.5
  (2026-11-29: 기존 근접·아래 모두 0 → 중립 입력이 0.425로 숏 쪽 치우침, 기본값만으로 '숏 ✅' 표시)
"""
from __future__ import annotations

from dataclasses import dataclass

_VWAP_WEIGHT = {"above": 0.15, "near": 0.075, "below": 0.0}


def vwap_pos_from_label(label: str) -> str:
    """ind["vwap"] 표시 문구(VWAP._classify) → "above" | "below" | "near"."""
    if label.startswith("VWAP 위"):
        return "above"
    if label.startswith("VWAP 아래"):
        return "below"
    return "near"


@dataclass
class EnergyBalanceResult:
    long_ratio:  float   # 롱 에너지 비율 (0.05~0.95)
    long_pct:    int     # 롱 에너지 % (정수)
    short_pct:   int     # 숏 에너지 %


class EnergyBalance:
    """에너지 균형 계산기 (각 입력은 해당 전문 모듈에서 계산된 값)."""

    @staticmethod
    def calculate(
        bpr:           float = 0.5,     # BPR.from_candles() (0~1)
        rsi_1h:        float = 50.0,    # RSI.calculate(bars_1h)
        vwap_pos:      str   = "near",  # VWAP.calculate().position — "above" | "near" | "below"
        stochrsi_k_1h: float = 50.0,    # StochRSI.calculate(bars_1h).k
    ) -> EnergyBalanceResult:
        """롱/숏 에너지 균형 계산."""
        raw = (
            bpr                     * 0.50 +
            (rsi_1h / 100.0)        * 0.25 +
            _VWAP_WEIGHT.get(vwap_pos, 0.075) +
            (stochrsi_k_1h / 100.0) * 0.10
        )
        long_ratio = max(0.05, min(0.95, raw))
        long_pct   = int(round(long_ratio * 100))
        return EnergyBalanceResult(
            long_ratio=round(long_ratio, 4),
            long_pct=long_pct,
            short_pct=100 - long_pct,
        )

    @classmethod
    def from_ind(cls, ind: dict) -> EnergyBalanceResult:
        """get_ind(sym) dict에서 바로 계산 — 3열 각 패널 공용."""
        return cls.calculate(
            bpr=ind.get("bpr", 0.5),
            rsi_1h=ind.get("rsi", 50.0),
            vwap_pos=vwap_pos_from_label(ind.get("vwap", "")),
            stochrsi_k_1h=ind.get("tf1h", {}).get("k", 50.0),
        )
