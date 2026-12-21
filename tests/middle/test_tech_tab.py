"""
tests/middle/test_tech_tab.py
3열 '기술 분석' 탭 (2026-11-30 사용자 결정 1~4)
 1 EMA: 엔진 G_ema 기준(EMA5 vs EMA50, macro_ema 모드)·EMA50 값 표시 · 엔진 기준값(15m RSI G2·1m 거래량 G5)
 2 STAGE3도 1h RSI 계산 · VWAP·5m ATR% 두 경로 같은 79봉 (test_kline_5m_limit) · 1h 봉 수 기록
 3 신규 상장 안내: 36일 이상 없음(기존 BTC D+2622에도 'Recent') · 24시간 미만 안내 · 데이터 준비 전·1h 봉 부족 '데이터 부족' ·
   표시 값 기준 문구 · 배지 별도 줄·데이터 준비 확인 · 위젯 재사용
 4 🕯 U+FE0F 없음 · 캔들 패턴(도지 다음 장악형 아님·망치형/슈팅스타 추세) · VSS 1.0 색 · 종합분석 RSI 70/30·BPR 반올림 · EMA 유효 숫자
네트워크 없음.
"""
import tkinter as tk

import pytest

import middle.widget.panel_col3 as col3
import middle.widget.shared_context as _ctx
from bottom_engine.strategy.rsi_divergence import calc_rsi_series
from middle.col3_analysis_panels.comprehensive_analysis.technical_verdict import TechnicalVerdictPanel
from middle.col3_analysis_panels.technical_analysis.candle_pattern import CandlePattern
from middle.col3_analysis_panels.technical_analysis.vss import VSS
from middle.data.data_manager import MiddleDataManager
from middle.models import OHLCVBar
from middle.widget.constants import DIM_TEXT, YELLOW
from middle.widget.middle_panel import MiddlePanel

M15 = 900_000


# ── 4: 지표 모듈 ───────────────────────────────────────────────
def _b(o, h, l, c, i=0):
    return OHLCVBar(i, o, h, l, c, 1.0, 1.0, i + 1)


def test_candle_pattern_no_variation_selector_and_fixed_rules():
    doji = _b(10.0, 10.5, 9.5, 10.01)
    bull = _b(9.9, 10.6, 9.8, 10.5)
    assert CandlePattern.detect([_b(11, 11, 10, 10.2), _b(10.8, 11, 10, 10.6), doji, bull]) != "강세 장악형 🕯  (상승 반전 신호)"
    assert CandlePattern.detect([doji, _b(10.0, 10.5, 9.5, 10.01)]).startswith("도지 🕯  ")       # U+FE0F 없음
    # 망치형 — 하락 후에만
    hammer = _b(10.0, 10.25, 9.0, 10.2)          # 몸통 0.2·범위 1.25·아래 수염 1.0
    assert CandlePattern.detect([_b(12, 12, 11, 11.5), _b(11.5, 11.6, 10.9, 11.0), _b(11, 11.1, 10.4, 10.5), hammer]).startswith("망치형")
    assert not CandlePattern.detect([_b(9, 9.6, 8.9, 9.5), _b(9.5, 9.9, 9.4, 9.8), _b(9.8, 10.2, 9.7, 10.1), hammer]).startswith("망치형")
    assert CandlePattern.detect([_b(10, 10, 10, 10), _b(10, 10, 10, 10)]) == "패턴 없음"
    import middle.col3_analysis_panels.technical_analysis.candle_pattern as cp
    assert "️" not in open(cp.__file__, encoding="utf-8-sig").read()


def test_vss_label_color_same_boundary_and_verdict_rsi_bpr():
    assert VSS.label(1.0) == "(Normal)" and VSS.color(1.0) == YELLOW           # 기존 색 dim
    tv = TechnicalVerdictPanel.analyze(rsi_1h=72.0, bpr=0.6599, ema_align="정배열")
    assert tv.suffix == "→ 과매수 주의 (RSI 고점)"                               # 기술 분석 탭과 같은 70 (기존 75)
    assert "BPR 66%" in tv.summary                                              # 반올림 (기존 버림 65%)


# ── 2·1: 데이터 관리자 ─────────────────────────────────────────
def test_stage3_computes_rsi_and_bar_count_fields():
    import middle.data.data_manager as dm_mod
    assert "rsi" in dm_mod._STAGE3_FIELDS and "_bars_1h" in dm_mod._STAGE3_FIELDS


def test_engine_gates_reference_values():
    m = MiddleDataManager()
    closes = [100 + i * 0.3 - (i % 3) * 0.1 for i in range(19)]
    m._ohlcv_cache["AUSDT"] = {"15m": [OHLCVBar(i * M15, c, c, c, c, 1.0, 1.0, i * M15 + M15 - 1) for i, c in enumerate(closes)]}
    g = m.engine_gates("AUSDT", "Sharp rise", {})
    assert g["rsi15"] == calc_rsi_series(closes, period=14)[-1] and g["rsi15_ready"]
    assert g["macro_ema"] is True and m.engine_gates("AUSDT", "24h Ticker", {})["macro_ema"] is False
    m._ohlcv_cache["AUSDT"] = {"15m": []}
    assert m.engine_gates("AUSDT", "Sharp rise", {})["rsi15_ready"] is False


# ── 3·1: 패널 ─────────────────────────────────────────────────
@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.geometry("600x420+20+20")
    yield r
    r.destroy()


class _DM:
    def __init__(self, gates):
        self.gates = gates

    def engine_gates(self, sym, mode, ind):
        return self.gates

    def funding_interval_hours(self, sym):
        return 8

    def listing_age_hours(self, sym):
        return self.hours

    def get_last_close(self, sym, tf):
        return 0   # 봉 없음 = 갱신 대기 판정 안 함 (T1)


GATES = {"mode": "Sharp rise", "leverage": 10, "long": None, "short": None, "rsi15": 56.2, "rsi15_ready": True,
         "macro_ema": True, "volume_mult": 1.5}


def _ind(**kw):
    base = {"rsi": 55.0, "bpr": 0.55, "vss": 1.3, "atr": 3.4, "_atr_ready": True, "_bars_1h": 199, "_data_ready": True,
            "align": "정배열", "e5": 101.0, "e10": 100.5, "e20": 100.0, "e50": 102.0, "pattern": "패턴 없음",
            "vwap": "VWAP 위 +0.50% (매수 우세)", "volume_ratio": 1.32}
    base.update(kw)
    return base


def _panel(root, monkeypatch, ind, mode="Sharp rise", gates=GATES, hours=None, days=0, bars_ok=True):
    d = _DM(gates)
    d.hours = hours
    monkeypatch.setattr(_ctx, "_data_mgr", d)
    holder = {"ind": ind}
    for name, val in (("get_ind", lambda s: holder["ind"]), ("get_listing_days", lambda s: days),
                      ("fr_ready", lambda s: False), ("bars_ready", lambda s: bars_ok), ("ind_ready", lambda s: bars_ok)):
        monkeypatch.setattr(col3, name, val)
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._ind_f, p._ema_f = tk.Frame(p), tk.Frame(p)
    p._ind_f.pack(fill="x"); p._ema_f.pack(fill="x")
    p._sel_var, p._sort_mode, p._nl_rows = tk.StringVar(root, "AUSDT"), mode, {}
    p._calc_newlist_score = lambda s, row=None: {"ready": True, "scores": {"surge": 2}}
    root.update()
    return p, holder


def _texts(w):
    out = []
    def walk(x):
        if isinstance(x, tk.Label):
            out.append(x.cget("text"))
        for c in x.winfo_children():
            walk(c)
    walk(w)
    return out


def _widgets(w):
    out = [w]
    for c in w.winfo_children():
        out.extend(_widgets(c))
    return out


def test_ema_shows_engine_g_ema_and_reference_values(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, _ind())
    p._refresh_ema()
    t = _texts(p._ema_f)
    assert "  ✅ 정배열 (EMA5·10·20)" in t
    assert "EMA5 101.00 · EMA10 100.50 · EMA20 100.00 · EMA50 102.00" in t
    assert "엔진 G_ema (EMA5 vs EMA50, Sharp rise): EMA5 < EMA50 → 숏 통과 · 롱 차단" in t   # 정배열인데 엔진은 롱 차단
    assert "엔진 기준값: 15m RSI 56.2 (G2 롱 ≥50·숏 ≤50) · 1m 거래량 ×1.32 (G5 ≥1.5)" in t


def test_ema_mode_without_g_ema_and_short_history(root, monkeypatch):
    gates = dict(GATES, mode="24h Ticker", macro_ema=False, volume_mult=None, rsi15_ready=False)
    p, holder = _panel(root, monkeypatch, _ind(_bars_1h=30), mode="24h Ticker", gates=gates)
    p._refresh_ema()
    t = _texts(p._ema_f)
    assert "엔진 G_ema (EMA5 vs EMA50): 24h Ticker 모드 미적용" in t
    assert any("EMA50 부족(50봉)" in x for x in t)
    assert any("15m RSI 데이터 부족 → 엔진 50 (G2 양쪽 통과)" in x and "(G5 미적용)" in x for x in t)
    holder["ind"] = _ind(_bars_1h=12, align="혼조")
    p._refresh_ema()
    assert "  ⚠ 데이터 부족 (1h 12봉 — 20봉 필요)" in _texts(p._ema_f)        # 기존: 실제 '혼조'처럼 표시


def test_ema_low_price_significant_digits():
    f = col3._Col3Mixin._ema_fmt
    assert f(0.00021234) == "0.00021234" and f(0.00021987) == "0.00021987"   # 기존 fmt_price: 둘 다 0.00022
    assert f(62013.45) == "62,013" and f(0.0) == "—"


def test_indicators_reuse_widgets_and_badge_row(root, monkeypatch):
    p, holder = _panel(root, monkeypatch, _ind())
    p._refresh_indicators()
    t = _texts(p._ind_f)
    assert "55.0 (Neutral)" in t and "🎯 Sharp rise VSS 점수 +1/2 (1.2 초과 +1 · 1.5 초과 +2)" in t
    before = _widgets(p._ind_f)
    holder["ind"] = _ind(rsi=70.04, vss=1.6)
    p._refresh_indicators()
    assert _widgets(p._ind_f) == before                                          # 같은 모양 — 재생성 없음
    t = _texts(p._ind_f)
    assert "70.0 (Neutral)" in t                                                 # 표시 값 기준 (기존 '70.0 (Overbought)')
    assert "🎯 Sharp rise VSS 점수 +2/2 (1.2 초과 +1 · 1.5 초과 +2)" in t


def test_indicators_not_ready_and_short_history(root, monkeypatch):
    p, holder = _panel(root, monkeypatch, _ind(_data_ready=False))
    p._refresh_indicators()
    assert _texts(p._ind_f) == ["⚠ 데이터 준비 중 — 상세 갱신 후 지표 표시"]
    holder["ind"] = _ind(_bars_1h=10, atr=0.0, _atr_ready=False)
    p._sort_mode = "4TF Optimization"
    monkeypatch.setattr(_ctx, "engine_atr_band", lambda mode: (1.85, 6.0))
    p._refresh_indicators()
    t = _texts(p._ind_f)
    assert t.count("데이터 부족 (1h 10봉)") == 3                                 # RSI·BPR·ATR
    assert "엔진 4TF ATR 범위 1.85~6.00% — ATR 데이터 부족 (엔진 G4 건너뜀)" in t   # 기존 ❌ (엔진은 통과)
    p._sort_mode = "Sharp rise"
    monkeypatch.setattr(col3, "ind_ready", lambda s: False)       # 봉 지표는 있어도 롱숏·펀딩비 미수신 → 채점 보류 (B-m8)
    holder["ind"] = _ind()
    p._refresh_indicators()
    monkeypatch.setattr(col3, "bars_ready", lambda s: True)
    monkeypatch.setattr(col3, "deriv_ready", lambda s: {"fr": False, "ls": True, "oi": True, "oi_1h": True})
    p._refresh_indicators()
    assert "🎯 Sharp rise VSS 점수 — 채점 보류 (펀딩비 미수신)" in _texts(p._ind_f)      # 실패한 항목만 (2026-12-19 S2)


@pytest.mark.parametrize("hours, days, expect", [
    (2622 * 24.0, 2622, None),                       # 기존: 'D+2622 Recent — 1D 데이터 제한적'
    (40 * 24.0, 40, None),
    (33 * 24.0, 33, "ℹ D+33 Recent — 1일봉 36개 미만"),
    (12.5, 0, "⚠ 상장 12시간 Ultra New — 데이터 부족"),   # 기존: 경과일 0이라 안내 없음
    (5 * 24.0, 5, "⚠ D+5 Ultra New — 데이터 부족"),
    (None, 0, None),
])
def test_listing_banner_range(root, monkeypatch, hours, days, expect):
    p, _ = _panel(root, monkeypatch, _ind(), hours=hours, days=days)
    p._refresh_indicators()
    t = _texts(p._ind_f)
    heads = [x for x in t if "Ultra New" in x or "Recent" in x or " New " in x]
    assert heads == ([expect] if expect else [])


def test_newly_badge_only_for_listed_symbol(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, _ind(), mode="Newly Listed")
    p._refresh_indicators()
    assert "🎯 Newly Listed 대상 아님 — Volume Surge 점수 없음" in _texts(p._ind_f)   # 기존: 대상 아니어도 점수 표시
    p._nl_rows = {"AUSDT": ("row",)}
    p._refresh_indicators()
    assert "🎯 Newly Listed Volume Surge +2점" in _texts(p._ind_f)
