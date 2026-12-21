"""
tests/middle/test_verdict_stale_fixes.py
3열 종합분석 '갱신 대기'·미수신 문구·OI 표시 (2026-12-19)
 S1 봉 멈춤 → '갱신 대기', 봉 기준 값(엔진 판단·예상폭·레버리지·점수·기술 요약·Player) 보류, 따로 받는 값은 유지
 S2 기술·Player 탭 보류 사유 = 실패한 항목만 · S3 종합분석 채점 보류 사유도 같은 기준
 S4 파생 줄 10분 OI — '-0.0%' 없음, ±5% 경계가 파생 분석 탭과 같음
네트워크 없음.
"""
import time
import tkinter as tk

import pytest

import middle.widget.panel_col3 as col3
from middle.col3_analysis_panels.comprehensive_analysis.derivative_verdict import DerivativeVerdictPanel
from middle.col3_analysis_panels.derivative_analysis.open_interest import OpenInterestPanel
from middle.models import OHLCVBar
from middle.widget.middle_panel import MiddlePanel
from tests.middle.test_deriv_tab import _dm, _texts, root  # noqa: F401 — 대역·fixture
from tests.middle.test_verdict_reaudit_fixes import ROW, _ind

MODES = ["24h Ticker", "Sharp rise", "Sharp decline", "Volatility", "4TF Optimization", "Newly Listed", "Pending Listing"]
_WAIT = "⏸ 갱신 대기 — 마지막 1분봉 {}분 전 마감 · 엔진 판단·점수·기술 요약 보류"
_FULL = dict(rsi=60.0, bpr=0.8, funding_rate=0.12, long_ratio=82.0, oi_change=1.0, e5=2.0, e50=1.0)


def _age(m, sec):
    t = int((time.time() - sec) * 1000)
    m._ohlcv_cache["AUSDT"] = {"1m": [OHLCVBar(t - 60_000, 1, 1, 1, 1, 1, 1, t)]}


def _panel(monkeypatch, parent, mode, age=20.0, ready=("ls", "fr"), **kw):
    m = _dm(monkeypatch, {"AUSDT": _ind(**kw)})
    _age(m, age)
    m._ind_cache["AUSDT"].update({f"_{k}_ts": 0.0 for k in ("ls", "fr") if k not in ready})
    for n, v in (("forecast_enabled", lambda: True), ("get_forecast", lambda s: None), ("get_row", lambda s: ROW),
                 ("get_listing_days", lambda s: 5), ("_live_ranking", lambda: [ROW])):
        monkeypatch.setattr(col3, n, v)
    p = MiddlePanel.__new__(MiddlePanel)
    p._verdict_f, p._ind_f, p._energy_f, p._deriv_f = (tk.Frame(parent) for _ in range(4))
    p._sel_var, p._sort_mode, p._row_frames = tk.StringVar(parent, "AUSDT"), mode, []
    p._nl_rows = {"AUSDT": list(ROW)}
    p._get_sorted_ranking = lambda: []
    return m, p


def _verdict(p):
    p._refresh_verdict()
    return _texts(p._verdict_f)


# ── S1 ──
@pytest.mark.parametrize("mode", MODES)
def test_s1_stale_holds_bar_values_keeps_others(monkeypatch, root, mode):
    m, p = _panel(monkeypatch, root, mode, age=1810.0, **_FULL)
    t = _verdict(p)
    assert _WAIT.format(30) in t
    for bad in ("✅", "예상폭", "권장 레버리지", "엔진 판단 ·", "RSI ", "선정 근거", "세력 감지 없음", "★ Newly"):
        assert not any(bad in x for x in t), (bad, t)
    assert "🔮 가격 예고 (12시간)" in t and "OI(10분) +1.0%·Player 판정 보류" in t        # 따로 받는 값은 유지
    assert "펀딩비 +0.120% (8h 정산)" in t and "롱 82% 쏠림" in t
    assert ("🎯 24h 변동률 " in t) == (mode == "24h Ticker")
    _age(m, 20.0)
    t = _verdict(p)                                                                     # 봉이 다시 들어오면 복귀
    assert not any("갱신 대기" in x for x in t) and any("엔진 판단 ·" in x for x in t) and any(x.startswith("RSI ") for x in t)


def test_s1_stale_cost_uses_one_x_not_held_leverage(monkeypatch, root):
    """엔진 모드가 아니면 하루 비용 레버리지 = 권장(ATR·에너지 = 봉) — 보류 중에는 1배 기준 (종합·파생 탭)."""
    _, p = _panel(monkeypatch, root, "Pending Listing", age=1810.0, **_FULL)
    assert any("하루 0.4% 지불" in x and "(기준 1배)" in x for x in _verdict(p))
    p._refresh_deriv()
    assert "기준 1배·8h 하루 0.36%" in _texts(p._deriv_f)


@pytest.mark.parametrize("width", [318, 563])
def test_s1_wait_line_fits(monkeypatch, root, width):
    box = tk.Toplevel(root)
    box.geometry(f"{width}x387")
    _, p = _panel(monkeypatch, box, "24h Ticker", age=100_000.0, **_FULL)
    p._verdict_f.pack(fill="both", expand=True)
    p._refresh_verdict()
    for _ in range(3):
        box.update()
    w = next(c for c in p._verdict_f.winfo_children() if isinstance(c, tk.Label) and c.cget("text").startswith("⏸"))
    assert w.winfo_reqwidth() <= w.winfo_width() + 1 and p._verdict_f.winfo_reqheight() <= 387


# ── S2·S3 ──
@pytest.mark.parametrize("ready,want", [(("ls",), "펀딩비 미수신"), (("fr",), "롱숏 미수신"), ((), "롱숏·펀딩비 미수신")])
def test_s2_s3_hold_reason_names_failed_item(monkeypatch, root, ready, want):
    _, p = _panel(monkeypatch, root, "Sharp rise", ready=ready)
    p._refresh_indicators()
    assert f"🎯 Sharp rise VSS 점수 — 채점 보류 ({want})" in _texts(p._ind_f)
    p._refresh_energy()
    t = _texts(p._energy_f)
    assert f"  — 채점 보류 ({want})" in t and f"⚠ {want} — Player 판정 보류" in t
    for mode in ("Sharp rise", "Sharp decline", "4TF Optimization"):
        p._sort_mode = mode
        assert f"⚠ {mode} 채점 보류 ({want}) — 참고용 분석" in _verdict(p)


def test_s3_newly_reason_funding_only(monkeypatch, root):
    _, p = _panel(monkeypatch, root, "Newly Listed", ready=("ls",))
    assert "⚠ Newly Listed 채점 보류 (펀딩비 미수신) — 참고용 분석" in _verdict(p)
    p._refresh_indicators()
    assert "🎯 Newly Listed Volume Surge — 채점 보류 (펀딩비 미수신)" in _texts(p._ind_f)
    _, p = _panel(monkeypatch, root, "Newly Listed", ready=("fr",))                       # 롱숏은 Newly 채점에 쓰지 않음
    assert not any("채점 보류" in x for x in _verdict(p))


def test_s3_outside_targets_keeps_reason(monkeypatch, root):
    m, p = _panel(monkeypatch, root, "Sharp rise")
    m._vol_rank, m._newly_syms = {"AUSDT": 150}, set()                                   # 거래량 상위 100 밖·선택/엔진 종목 아님
    assert "⚠ Sharp rise 채점 보류 (갱신 대상 밖·데이터 준비 중) — 참고용 분석" in _verdict(p)


# ── S4 ──
@pytest.mark.parametrize("oi", [5.0, 4.96, 4.94, -5.0, -4.96, -4.94, -0.04, 0.0, 12.0])
def test_s4_oi_line_matches_deriv_tab(oi):
    d = DerivativeVerdictPanel.analyze(oi, []).derivative_line
    shown = round(oi, 1) + 0.0
    assert d.summary.startswith(f"OI(10분) {shown:+.1f}%") and "-0.0%" not in d.summary
    want = {"유입↑": "→ 자금 유입·상승 압력", "이탈↓": "→ 자금 유출·하락 압력", "보합": "→ 자금 변동 확인"}
    assert d.suffix == want[OpenInterestPanel.analyze(shown).direction]
