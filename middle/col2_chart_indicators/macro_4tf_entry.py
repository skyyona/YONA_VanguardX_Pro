"""
middle/col2_chart_indicators/macro_4tf_entry.py
Macro & 4TF Entry 분석 전담 — Col2 Macro & 4TF Entry 탭 계산
panel_col2._update_macro() 에서 호출.

섹션:
  Section 1 — MACRO TREND      (일일 추세: 1H·4H·1D 중 같은 방향 2개 이상 — middle.analysis.trend, 1열 4TF와 같은 정의)
                               + 엔진 거시 판정(G7.5 순점수 — M4Entry와 같은 계산, 2026-11-29)
  Section 2 — 4TF ALIGNMENT    (단기 추세: 1M·3M·5M·15M 중 같은 방향 3개 이상 — middle.analysis.trend)
  Section 3 — SIGNAL QUALITY   (실데이터 보유 TF 가중치 합산 신뢰도)
데이터 부족 TF(빈 dict·K 시리즈 없음 — StochRSI 36봉 미만·데이터 준비 전)는 실제 값처럼 쓰지 않고 '부족'으로 표시 (2026-11-29).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from middle.analysis.trend import daily_trend, short_trend
from middle.col2_chart_indicators.mtf_stochrsi import StochRSI, StochRSIResult

from middle.widget.constants import (
    POSITIVE as _POSITIVE, NEGATIVE as _NEGATIVE, ORANGE as _ORANGE,
    YELLOW as _YELLOW, LIGHT_GREEN as _LIGHT_GREEN,
    DIM_TEXT as _DIM,
)

# 실 TF 이름 → ind dict tf_key (단일 정의)
TF_KEY = {
    "1m": "tf1", "3m": "tf3", "5m": "tf5", "15m": "tf15",
    "1h": "tf1h", "4h": "tf4h", "1d": "tf1d",
}
# 거시 TF (MACRO TREND 섹션)
_MACRO_TFS  = ("1h", "4h", "1d")
# 단기 TF (4TF COMPLETE ALIGNMENT 섹션)
_LOCAL_TFS  = ("1m", "3m", "5m", "15m")
# 전체 7TF (SIGNAL QUALITY 섹션)
_ALL_TFS    = ("1m", "3m", "5m", "15m", "1h", "4h", "1d")

DATA_SHORT = "데이터 부족"


def tf_has_data(tf_d: dict) -> bool:
    """TF 지표 계산 여부 — 빈 dict 또는 K 시리즈가 빈 목록(StochRSI 최소 36봉 미만·데이터 준비 전 기본값 K=D=50)이면 False."""
    return bool(tf_d) and tf_d.get("k_series", True) != []


def is_fresh(elapsed: str | None) -> bool:
    """방향 시작 후 30분 이내 — elapsed 형식 '방금' | 'N분 전' | 'N시간 전' (data_manager._fmt_elapsed)."""
    if elapsed == "방금":
        return True
    if elapsed and "분 전" in elapsed:
        try:
            return int(elapsed.split("분")[0].strip()) <= 30
        except ValueError:
            return False
    return False


def engine_macro_score(ind: dict) -> int:
    """엔진 G7.5 거시 순점수 −3~+3 — bottom_engine.strategy.m4_entry G7.5와 같은 계산
    (1h·4h·1d K−D ≥ 2 → +1, ≤ −2 → −1, 데이터 부족은 K=D=50 → 0). −1 이하 롱 보류 · +1 이상 숏 보류 (use_macro 모드)."""
    score = 0
    for tf in _MACRO_TFS:
        td = ind.get(TF_KEY[tf], {})
        k, d = float(td.get("k", 50.0)), float(td.get("d", 50.0))
        if   k > d and abs(k - d) >= 2.0: score += 1
        elif k < d and abs(k - d) >= 2.0: score -= 1
    return score


# ── 결과 데이터클래스 ─────────────────────────────────────────────

@dataclass
class MacroTrendResult:
    """MACRO TREND 섹션 분석 결과."""
    signal:     str    # "STRONG BULLISH" | "BULLISH" | "NEUTRAL" | "BEARISH" | "STRONG BEARISH" | "데이터 부족"
    color:      str    # 신호 색상
    score:      float  # -1.0 ~ +1.0
    up_count:   int    # 상승 TF 수 (0~3)
    dn_count:   int    # 하락 TF 수 (0~3)
    directions: dict[str, str] = field(default_factory=dict)  # {tf: "▲"/"▼"/"↔"/"—"(데이터 부족)}
    engine_score: int = 0   # 엔진 G7.5 거시 순점수 (engine_macro_score)


@dataclass
class FourTFAlignmentResult:
    """4TF COMPLETE ALIGNMENT 섹션 분석 결과."""
    aligned_count: int     # 일치 TF 수 — 0(단기 중립) | 3 | 4 (기준 = 같은 방향 3개 이상)
    base_dir:      str     # "▲" | "▼" | "↔"
    avg_spread:    float   # 일치 TF K-D 평균 스프레드
    directions:    dict[str, str] = field(default_factory=dict)   # {tf: "▲"/"▼"/"↔"/"—"(데이터 부족)}
    color:         str = _DIM
    fresh_count:   int = 0     # 단기 4TF 중 방향 시작 30분 이내 수
    n_valid:       int = 4     # 데이터 있는 단기 TF 수 (0~4)


@dataclass
class SignalQualityResult:
    """SIGNAL QUALITY 섹션 분석 결과."""
    score:       float   # 가중치 정규화 점수 -1.0 ~ +1.0
    direction:   str     # "▲▲ BULLISH" | "▲ BULLISH" | "NEUTRAL" | "▼ BEARISH" | "▼▼ BEARISH" | "데이터 부족"
    fresh_count: int     # 30분 이내 신선 신호 수 (0~7)
    reliability: int     # 신뢰도 % (0~85)
    agree_n:     int     # 합의 TF 수 (같은 방향)
    agree_pct:   float   # 합의 비율 = agree_n / 7 (0.0~1.0) — 점수와 같은 분모 (2026-12-08 K3)
    n_valid:     int     # 실데이터 보유 TF 수 (0~7)
    score_color: str = _YELLOW
    agree_color: str = _YELLOW
    fresh_color: str = _YELLOW
    rely_color:  str = _YELLOW


@dataclass
class MacroAnalysisResult:
    macro_trend:    MacroTrendResult
    fourtf_align:   FourTFAlignmentResult
    signal_quality: SignalQualityResult


# ── 분석기 ────────────────────────────────────────────────────────

class MacroFourTFEntry:
    """Macro & 4TF Entry 분석기.

    panel_col2._update_macro() 의 Section 1/2/3 계산을 전담.
    """

    # ── 공개 진입점 ───────────────────────────────────────────────

    @classmethod
    def analyze_from_ind(
        cls,
        ind: dict,
        bpr: float = 0.5,
        vss: float = 1.0,
    ) -> MacroAnalysisResult:
        """get_ind(sym) 반환 dict에서 직접 분석 결과 생성.

        ind: data_manager.get_ind(sym) 반환 dict
             ind["tf1h"] = {"dir":"▲","k":72.3,"d":68.1,"col":"...","elapsed":"3시간 전","div":None,
                            "k_series":[...],"d_series":[...]}
        """
        stoch_map = cls._ind_to_stoch_map(ind)
        valid = {tf for tf in _ALL_TFS if tf_has_data(ind.get(TF_KEY[tf], {}))}
        return MacroAnalysisResult(
            macro_trend=cls._macro_trend(stoch_map, ind, valid),
            fourtf_align=cls._fourtf_alignment(stoch_map, ind, valid),
            signal_quality=cls._signal_quality(stoch_map, ind, bpr, vss, valid),
        )

    # ── ind dict → StochRSIResult 변환 어댑터 ────────────────────

    @staticmethod
    def _ind_to_stoch_map(ind: dict) -> dict[str, StochRSIResult]:
        """ind dict 내 tf dict들을 StochRSIResult 맵으로 변환."""
        result: dict[str, StochRSIResult] = {}
        for tf_name, ind_key in TF_KEY.items():
            tf_d = ind.get(ind_key, {})
            result[tf_name] = StochRSIResult(
                k         = tf_d.get("k", 50.0),
                d         = tf_d.get("d", 50.0),
                direction = tf_d.get("dir", "↔"),
            )
        return result

    # ── Section 1: MACRO TREND ────────────────────────────────────

    @classmethod
    def _macro_trend(cls, stoch_map: dict[str, StochRSIResult], ind: dict, valid: set[str]) -> MacroTrendResult:
        dirs    = {tf: (stoch_map[tf].direction if tf in valid else "—") for tf in _MACRO_TFS}
        eng     = engine_macro_score(ind)
        if not any(tf in valid for tf in _MACRO_TFS):
            return MacroTrendResult(signal=DATA_SHORT, color=_DIM, score=0.0, up_count=0, dn_count=0,
                                    directions=dirs, engine_score=eng)
        spreads = [abs(stoch_map[tf].k - stoch_map[tf].d) for tf in _MACRO_TFS]
        avg_sp  = sum(spreads) / len(spreads)

        # 방향 = 일일 추세(같은 방향 2개 이상) — 미달(예: ▲·▼·↔, ▲·↔·↔)이면 중립
        daily   = daily_trend(ind)
        up, dn  = daily.up, daily.down
        str_raw = min(1.0, (daily.count / 3.0) * (1.0 + avg_sp / 20.0))
        score   = str_raw if daily.direction == "▲" else (-str_raw if daily.direction == "▼" else 0.0)

        # 방향이 있으면 count ≥ 2 → |score| ≥ 2/3 (> 0.5) — 0.2~0.5 구간(MODERATE)은 나올 수 없어 삭제 (2026-11-29)
        if   score >  0.8: signal, color = "STRONG BULLISH",  _POSITIVE
        elif score >  0.5: signal, color = "BULLISH",          _POSITIVE
        elif score > -0.5: signal, color = "NEUTRAL",          _YELLOW
        elif score > -0.8: signal, color = "BEARISH",          _NEGATIVE
        else:              signal, color = "STRONG BEARISH",   _NEGATIVE

        return MacroTrendResult(
            score=round(score, 4), signal=signal, color=color,
            up_count=up, dn_count=dn, directions=dirs, engine_score=eng,
        )

    # ── Section 2: 4TF COMPLETE ALIGNMENT ────────────────────────

    @classmethod
    def _fourtf_alignment(
        cls,
        stoch_map: dict[str, StochRSIResult],
        ind: dict,
        valid: set[str],
    ) -> FourTFAlignmentResult:
        dir_map = {tf: (stoch_map[tf].direction if tf in valid else "—") for tf in _LOCAL_TFS}

        # 기준 방향 = 단기 추세(4TF 중 같은 방향 3개 이상) — 미달이면 중립(일치 0)
        base  = short_trend(ind).direction
        count = sum(1 for d in dir_map.values() if d == base) if base else 0

        # 정렬된 TF의 K-D 평균 스프레드
        aligned_spreads = [abs(stoch_map[tf].k - stoch_map[tf].d) for tf in _LOCAL_TFS if base and dir_map[tf] == base]
        avg_sp = sum(aligned_spreads) / len(aligned_spreads) if aligned_spreads else 0.0

        if count == 4 and base == "▲":   color = _POSITIVE
        elif count == 4 and base == "▼": color = _NEGATIVE
        elif count == 3:                  color = _LIGHT_GREEN if base == "▲" else _ORANGE   # 하락 3/4는 하락색 (기존: 상승색)
        else:                             color = _DIM

        return FourTFAlignmentResult(
            aligned_count=count,
            base_dir=base or "↔",
            avg_spread=round(avg_sp, 2),
            directions=dir_map,
            color=color,
            fresh_count=sum(1 for tf in _LOCAL_TFS if tf in valid and is_fresh(ind.get(TF_KEY[tf], {}).get("elapsed"))),
            n_valid=sum(1 for tf in _LOCAL_TFS if tf in valid),
        )

    # ── Section 3: SIGNAL QUALITY ─────────────────────────────────

    @classmethod
    def _signal_quality(
        cls,
        stoch_map: dict[str, StochRSIResult],
        ind: dict,
        bpr: float,
        vss: float,
        valid: set[str],
    ) -> SignalQualityResult:

        def _sig(k: float, d: float) -> int:
            # 방향 기준 K−D ≥ 2 — StochRSI._classify·엔진과 같은 경계 (기존 > 2: K−D 정확히 2에서 거시·4TF와 어긋남)
            dr = StochRSI._classify(k, d)
            return +1 if dr == "▲" else (-1 if dr == "▼" else 0)

        def _wt(elapsed: str | None) -> float:
            if elapsed == "방금":             return 1.0
            if elapsed and "분 전" in elapsed:
                try:
                    m = int(elapsed.split("분")[0].strip())
                    return 1.0 if m <= 30 else 0.7
                except ValueError: return 0.7
            if elapsed and "시간 전" in elapsed:
                try:
                    h = int(elapsed.split("시간")[0].strip())
                    return 0.7 if h <= 2 else (0.4 if h <= 6 else 0.2)
                except ValueError: return 0.3
            return 0.3   # 방향 없음(None) — 점수 0이라 결과 무관

        n_valid = sum(1 for tf in _ALL_TFS if tf in valid)
        w_sc, r_sc, fresh = [], [], 0
        for tf in _ALL_TFS:
            if tf not in valid:
                continue   # 데이터 부족 TF는 점수·합의·신선도에서 제외
            r  = stoch_map[tf]
            sc = _sig(r.k, r.d)
            el = ind.get(TF_KEY[tf], {}).get("elapsed")
            w_sc.append(sc * _wt(el))
            r_sc.append(sc)
            if sc != 0 and is_fresh(el):
                fresh += 1

        n_bull = sum(1 for s in r_sc if s > 0)
        n_bear = sum(1 for s in r_sc if s < 0)
        agree_n = max(n_bull, n_bear)
        # 합의 = 같은 방향 TF 수 ÷ 전체 7TF — 점수(÷7)와 같은 분모, 데이터 부족 TF는 합의에 들지 않음 (2026-12-08 K3:
        # 기존 ÷ 데이터 있는 TF 수 → 신규 상장 데이터 2개만 ▲여도 합의 100%·신뢰도 85%인데 점수는 +0.29). 화면에 '데이터 n/7' 함께 표시
        agree  = agree_n / len(_ALL_TFS)
        norm   = max(-1.0, min(1.0, sum(w_sc) / 7.0))

        if n_valid == 0:   direction = DATA_SHORT
        elif norm >  0.50: direction = "▲▲ BULLISH"
        elif norm >  0.15: direction = "▲ BULLISH"
        elif norm > -0.15: direction = "NEUTRAL"
        elif norm > -0.50: direction = "▼ BEARISH"
        else:              direction = "▼▼ BEARISH"

        bpr_w   = 1.0 + (bpr - 0.5) * 0.3
        vss_w   = 1.0 + min(max(vss - 1.0, 0.0), 0.5) * 0.2
        reliab  = min(85, int(agree * bpr_w * vss_w * 100))

        sc_col  = _POSITIVE if norm > 0.15 else (_NEGATIVE if norm <= -0.15 else _YELLOW)   # NEUTRAL = 노랑 (MACRO와 같음, C4)
        ag_col  = _POSITIVE if n_bull > n_bear else (_NEGATIVE if n_bear > n_bull else _YELLOW)
        fr_col  = _POSITIVE if fresh >= 4 else (_YELLOW if fresh >= 2 else _ORANGE)
        re_col  = _POSITIVE if reliab >= 65 else (_YELLOW if reliab >= 50 else _ORANGE)
        if n_valid == 0:
            sc_col = ag_col = fr_col = re_col = _DIM

        return SignalQualityResult(
            score=round(norm, 4),
            direction=direction,
            fresh_count=fresh,
            reliability=reliab,
            agree_n=agree_n,
            agree_pct=round(agree, 4),
            n_valid=n_valid,
            score_color=sc_col,
            agree_color=ag_col,
            fresh_color=fr_col,
            rely_color=re_col,
        )
