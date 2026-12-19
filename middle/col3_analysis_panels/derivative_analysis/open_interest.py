"""
middle/col3_analysis_panels/derivative_analysis/open_interest.py
미결제약정(OI) 분석·등급화 — 파생분석 패널 표시용
_refresh_deriv() 섹션 ② OI 표시에 필요한 분석값 제공
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OpenInterestAnalysis:
    direction:    str     # "유입↑" | "이탈↓" | "보합"
    grade:        str     # 인간 친화적 등급 설명


class OpenInterestPanel:
    """OI 변화 분석 — 파생분석 패널 OI 섹션."""

    # 게이지 최대 범위 (±%) — 10분 OI 변화 기준 '증가·감소' 등급 경계 (기존 30: 10분 변화가 대부분 ±3% 이내라 막대가 거의 빈 상태)
    GAUGE_MAX = 10.0

    @classmethod
    def analyze(cls, oi_change_pct: float) -> OpenInterestAnalysis:
        """OI 변화율 → OpenInterestAnalysis 변환."""
        # 방향
        if oi_change_pct >= 5:        # 아래 등급과 같은 경계 (기존 > 5: 5.0%가 '보합'인데 등급은 '미증')
            direction = "유입↑"
        elif oi_change_pct <= -5:
            direction = "이탈↓"
        else:
            direction = "보합"

        # 등급 (방향 인식)
        abs_oi = abs(oi_change_pct)
        if oi_change_pct > 0:
            if abs_oi >= 20:   grade = "급등 🔴  (포지션 급증 — 추세 가속 가능)"
            elif abs_oi >= 10: grade = "증가 🟠  (관심 유입 중)"
            elif abs_oi >= 5:  grade = "미증 🟡  (소폭 변화)"
            else:              grade = "보합 ⚪  (포지션 변화 미미)"
        else:
            if abs_oi >= 20:   grade = "급락 🔴  (포지션 급감 — 청산 가속 가능)"
            elif abs_oi >= 10: grade = "감소 🟠  (포지션 이탈 중)"
            elif abs_oi >= 5:  grade = "소감 🟡  (소폭 감소)"
            else:              grade = "보합 ⚪  (포지션 변화 미미)"

        return OpenInterestAnalysis(direction=direction, grade=grade)

