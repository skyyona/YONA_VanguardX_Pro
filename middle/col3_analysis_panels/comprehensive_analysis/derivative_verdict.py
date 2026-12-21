"""
middle/col3_analysis_panels/comprehensive_analysis/derivative_verdict.py
파생분석 종합 판단 — 종합분석 패널 "파생" 요약 라인 + 주의·위험 라인
_refresh_verdict() 파생 요약 / 주의 / 위험 라인 로직 대응
"""
from __future__ import annotations

from dataclasses import dataclass, field

from middle.col3_analysis_panels.derivative_analysis.funding_rate import daily_funding_pct
from middle.widget.constants import (
    POSITIVE as _POSITIVE, NEGATIVE as _NEGATIVE,
    ORANGE as _ORANGE, ACCENT_BLUE as _ACCENT_BLUE,
)


@dataclass
class DerivativeVerdict:
    prefix:  str
    summary: str
    suffix:  str
    color:   str


@dataclass
class DerivativeVerdictResult:
    derivative_line: DerivativeVerdict
    warning_lines:   list[DerivativeVerdict] = field(default_factory=list)
    risk_lines:      list[DerivativeVerdict] = field(default_factory=list)


class DerivativeVerdictPanel:
    """파생분석 종합 판단 생성기."""

    @staticmethod
    def analyze(
        oi_change_pct:  float | None,  # None = OI 미수신 (조회 실패·이력 부족)
        player_tags:    list | None,   # PlayerTag 리스트 · None = 롱숏·펀딩비 미수신·봉 멈춤 (Player 판정 보류)
        fr_pct:         float | None = 0.0,    # 펀딩비 % · None = 미수신 (주의 줄 없음)
        long_pct:       float | None = 50.0,   # 롱 계좌 비율 % · None = 미수신 (위험 줄 없음)
        leverage:       int   = 10,    # 하루 펀딩비 계산 레버리지 (엔진 모드 설정 — 없으면 권장)
        leverage_src:   str   = "엔진", # 레버리지 출처 표시 ("엔진" | "권장")
        interval_h:     int   = 8,     # 정산 간격(시간) — data_manager.funding_interval_hours
    ) -> DerivativeVerdictResult:
        """OI·Player·FR·L/S → 파생 종합 판단 라인 생성."""

        # ① 파생 요약 라인
        # 10분 OI 변화 — Sharp·4TF·Newly 'OI(1h)'와 구분 · 미수신은 0%로 표시하지 않음 (B11)
        if oi_change_pct is not None:
            oi_change_pct = round(oi_change_pct, 1) + 0.0   # 표시 값으로 판정 · + 0.0: '-0.0%' 방지 (파생 분석 탭과 같은 기준, S4)
        oi_txt   = "OI(10분) 미수신" if oi_change_pct is None else f"OI(10분) {oi_change_pct:+.1f}%"
        # 태그 이름 전체 (기존 앞 두 단어 절단 — '🐋 고래 매도'가 '🐋 고래'로 잘려 매수·매도 구분 불가, 2026-12-01 H6)
        # 줄 길이 때문에 강도순 2개까지, 나머지는 '외 N'
        player_txt = (
            "·".join(t[0] for t in player_tags[:2]) + (f" 외 {len(player_tags) - 2}" if len(player_tags) > 2 else "")
            if player_tags else "Player 판정 보류" if player_tags is None else "세력 감지 없음"
        )
        if oi_change_pct is None:
            oi_suffix, oi_col = "→ OI 수신 후 판단", _ORANGE
        elif oi_change_pct >= 5:
            oi_suffix, oi_col = "→ 자금 유입·상승 압력", _POSITIVE
        elif oi_change_pct <= -5:
            oi_suffix, oi_col = "→ 자금 유출·하락 압력", _NEGATIVE
        else:
            oi_suffix, oi_col = "→ 자금 변동 확인", _ACCENT_BLUE

        deriv_line = DerivativeVerdict(
            prefix="파생 ",
            summary=f"{oi_txt}·{player_txt}",
            suffix=oi_suffix,
            color=oi_col,
        )

        # ② 주의 라인 (FR 과열 시) — 실제 정산 간격·지불 방향 (FR > 0 롱 지불·숏 수취, FR < 0 반대)
        #    기존: 하루 3회 고정·방향 없이 '비용' (2026-11-29)
        warnings: list[DerivativeVerdict] = []
        if fr_pct is not None and abs(fr_pct) > 0.03:
            daily = daily_funding_pct(fr_pct, interval_h, leverage)
            payer, receiver = ("롱", "숏") if fr_pct > 0 else ("숏", "롱")
            warnings.append(DerivativeVerdict(
                prefix="주의 ",
                summary=f"펀딩비 {fr_pct:+.3f}% ({interval_h}h 정산)",
                suffix=f"→ {payer} 하루 {daily:.1f}% 지불·{receiver} 수취 ({leverage_src} {leverage}배)",
                color=_ORANGE,
            ))

        # ③ 위험 라인 (L/S 과쏠림 시)
        risks: list[DerivativeVerdict] = []
        if long_pct is None:
            pass
        elif long_pct > 75:
            risks.append(DerivativeVerdict(
                prefix="위험 ",
                summary=f"롱 {long_pct:.0f}% 쏠림",
                # 표시 %(반올림) 80 이상 = 파생 분석 탭 '롱 극단'과 같은 기준 (V5: 86%에도 '80% 초과 시')
                suffix="→ 롱 스퀴즈 위험" if round(long_pct) >= 80 else "→ 80% 이상 시 스퀴즈 경계",
                color=_ORANGE,
            ))
        elif long_pct < 30:
            risks.append(DerivativeVerdict(
                prefix="위험 ",
                summary=f"숏 {100-long_pct:.0f}% 쏠림",
                suffix="→ 숏 스퀴즈 가능성",
                color=_ORANGE,
            ))

        return DerivativeVerdictResult(
            derivative_line=deriv_line,
            warning_lines=warnings,
            risk_lines=risks,
        )

