"""
middle/data/settling.py
Settling 심볼 감지 — 1열 Blacklist 탭 Settling Update 목록용
Binance exchangeInfo status 기반 결제 진행 중 심볼 필터
"""
from __future__ import annotations

from dataclasses import dataclass

# Binance USDⓈ-M 선물 비정상 거래 상태 코드 — 공식 Contract status 목록 중 TRADING·PENDING_TRADING(Pending Listing 담당) 제외
# https://developers.binance.com/docs/derivatives/usds-margined-futures/common-definition
# (BREAK·END_OF_DAY는 현물 전용 상태라 선물 exchangeInfo에 나오지 않음 — A4)
_SETTLING_STATUSES = frozenset({
    "PRE_SETTLE", "SETTLING", "CLOSE",
    "PRE_DELIVERING", "DELIVERING", "DELIVERED",
    "TRADING_HALT", "TRADING_CANCEL_ONLY",
})


@dataclass
class SettlingEntry:
    symbol:    str
    status:    str     # Binance status code
    label:     str     # 표시 레이블 ("SETTLING", "HALT" 등)
    color_hint: str    # "settling" | "halt" | "warning"


class SettlingDetector:
    """Binance exchangeInfo 기반 Settling 심볼 감지."""

    @classmethod
    def detect(cls, exchange_info: dict) -> list[SettlingEntry]:
        """exchangeInfo 응답에서 Settling 상태 USDT 심볼 목록 반환."""
        result: list[SettlingEntry] = []
        for sym_info in exchange_info.get("symbols", []):
            symbol = sym_info.get("symbol", "")
            status = sym_info.get("status", "TRADING")
            if not symbol.endswith("USDT"):
                continue
            if status in _SETTLING_STATUSES:
                result.append(SettlingEntry(
                    symbol=symbol,
                    status=status,
                    label=cls._label(status),
                    color_hint=cls._color_hint(status),
                ))
        return sorted(result, key=lambda e: e.symbol)

    @staticmethod
    def _label(status: str) -> str:
        mapping = {
            "SETTLING":            "SETTLING",
            "TRADING_HALT":        "HALT",
            "TRADING_CANCEL_ONLY": "CANCEL_ONLY",
            "PRE_DELIVERING":      "DELISTING",
            "DELIVERING":          "DELISTING",
            "DELIVERED":           "DELISTED",
        }   # PRE_SETTLE·CLOSE는 상태 코드 그대로 표시
        return mapping.get(status, status)

    @staticmethod
    def _color_hint(status: str) -> str:
        if status in ("SETTLING", "PRE_SETTLE"):
            return "settling"
        if status in ("TRADING_HALT", "TRADING_CANCEL_ONLY"):
            return "halt"
        return "warning"

