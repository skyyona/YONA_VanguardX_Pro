"""
middle/col3_analysis_panels/derivative_analysis/longshort_ratio.py
롱숏 비율 분석 — 파생분석 패널 표시용
_refresh_deriv() 섹션 ③ 롱/숏 비율 표시에 필요한 분석값 제공
(Sharp rise/decline 자격은 1열 스코어러 판정을 그대로 표시 — 이 등급은 쏠림 정도만, 2026-12-02 D4)
"""
from __future__ import annotations

from dataclasses import dataclass
from middle.models import LongShortData


@dataclass
class LongShortAnalysis:
    grade:            str     # 인간 친화적 등급 설명 (쏠림 정도)
    extreme:          str     # 극단 쏠림 쪽 "long" | "short" | "" (80% 이상) — ⚠·주황 표시 위치
    warning:          str     # ⚠ 경고 문구 (극단 쏠림 시)


class LongShortPanel:
    """롱숏 비율 분석 — 파생분석 패널 L/S 섹션."""

    @classmethod
    def from_pct(cls, long_pct: float) -> LongShortAnalysis:
        """long_pct(%) float 직접 입력 — panel_col3 인라인 대체용.

        analyze()는 long_account_pct/short_account_pct/long_short_ratio만
        참조하므로 symbol/timestamp는 더미값으로 전달.
        """
        short_pct = round(100.0 - long_pct, 2)
        ratio     = long_pct / short_pct if short_pct > 0 else 1.0
        return cls.analyze(
            LongShortData(
                symbol="",
                long_account_pct=long_pct,
                short_account_pct=short_pct,
                long_short_ratio=ratio,
                timestamp=0,
            )
        )

    @classmethod
    def analyze(cls, long_short: LongShortData | None) -> LongShortAnalysis:
        """LongShortData → LongShortAnalysis 변환."""
        if long_short is None:
            return LongShortAnalysis("데이터 없음", "", "")

        long_pct  = long_short.long_account_pct
        short_pct = long_short.short_account_pct

        # 등급 — 쏠림 정도만 (기존 '롱 70%+ = Sharp Decline 자격'·'균형 = 4TF 적합'은 실제 채점 규칙과 달라 제거, D4)
        # 기존 '불균형' 분기는 도달 불가(롱·숏 합 100)라 제거
        if long_pct >= 80:
            grade, extreme = "롱 극단 🔴  (롱 스퀴즈 위험 ↑)", "long"
        elif short_pct >= 80:
            grade, extreme = "숏 극단 🔴  (숏 스퀴즈 위험 ↑)", "short"
        elif long_pct >= 70:
            grade, extreme = "롱 과쏠림 🟠", ""
        elif short_pct >= 70:
            grade, extreme = "숏 과쏠림 🟠", ""
        elif long_pct >= 55:
            grade, extreme = "롱 우세 🟡", ""
        elif short_pct >= 55:
            grade, extreme = "숏 우세 🟡", ""
        else:
            grade, extreme = "균형 🟢", ""

        # 경고 (U+FE0F 없는 ⚠ — 앱 공통)
        warning = {"long": "⚠ 롱 극단 — 롱 청산 압박 주의", "short": "⚠ 숏 극단 — 숏 청산 압박 주의"}.get(extreme, "")
        return LongShortAnalysis(grade=grade, extreme=extreme, warning=warning)

