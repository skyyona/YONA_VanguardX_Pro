"""
tests/middle/test_deriv_reaudit_fixes.py
3열 '파생 분석' 재점검 결함 D1~D6·경미 (2026-12-18)
 D1 봉 멈춤 → '갱신 대기'·청산 추정·봉 기준 채점 보류 (FR·OI·롱숏은 따로 수신 — 그대로)
 D2 1h 15봉 미만 → 청산 추정 보류 (ATR 0으로 만든 값 표시 안 함)
 D3 1시간 OI — 조회 실패 '미수신'·이력 13개 미만 '이력 부족' (0.0% 아님)
 D4 엔진 금지 줄 — 막힘 판정은 엔진 그대로, 미수신·보류 값의 숫자만 뺌
 D5 청산 막대 색 대비 · D6 펀딩비 '정산' 표기 · 경미: OI 경계·-0.0%·FR 0 근처·좁은 3열 줄바꿈
네트워크 없음.
"""
import time
import tkinter as tk

import pytest

import middle.widget.shared_context as _ctx
from bottom_engine.models import PositionSide, ProhibitionFlags
from bottom_engine.prohibition_settings.prohibition_filter import ProhibitionFilter
from middle.data.open_interest_data import OpenInterestFetcher
from middle.models import OHLCVBar
from middle.widget.constants import ACCENT_BLUE, LIGHT_GREEN, NEGATIVE, ORANGE
from tests.middle.test_deriv_tab import _BASE, _dm, _labels, _panel, _texts, flags, root  # noqa: F401 — 대역·fixture

_WAIT = "⏸ 갱신 대기 — 마지막 1분봉 {}분 전 마감 · 청산 추정 보류"


def _age(m, sec):
    t = int((time.time() - sec) * 1000)
    m._ohlcv_cache["AUSDT"] = {"1m": [OHLCVBar(t - 60_000, 1, 1, 1, 1, 1, 1, t)]}


def _draw(monkeypatch, root, ind, mode="24h Ticker", age=20.0, **kw):
    m = _dm(monkeypatch, {"AUSDT": ind}, **kw)
    _age(m, age)
    p = _panel(root, "AUSDT", mode)
    p._refresh_deriv()
    return m, p, _texts(p._deriv_f)


# ── D1 ──
def test_d1_stale_bars_hold_only_bar_values(monkeypatch, root, flags):
    ind = dict(_BASE, liq_long_pct=-2.4, liq_short_pct=4.9, funding_rate=0.03)
    m, p, t = _draw(monkeypatch, root, ind, age=1810.0)
    assert _WAIT.format(30) in t and "  봉 갱신 대기 — 추정 보류" in t
    assert not any(x.startswith(("-2.40%", "+4.90%")) or "2.40%" in x for x in t)      # 옛 봉 값 숨김 (금지 줄 숫자 포함)
    assert "⛔ 엔진 롱 금지 · 청산 근접 — 봉 갱신 대기, 거리 표시 보류 (G8) · 24h Ticker" in t
    assert "+0.030%" in t and "롱 50%" in t and "+0.0%" in t                            # 따로 받은 파생 값은 그대로
    _age(m, 20.0)
    p._refresh_deriv()
    t = _texts(p._deriv_f)
    assert "-2.40% ⚠" in t and not any("갱신 대기" in x for x in t)                     # 봉이 다시 들어오면 복귀


def test_d1_stale_holds_4tf_badges(monkeypatch, root):
    _, _, t = _draw(monkeypatch, root, dict(_BASE, oi_change_1h=25.0, long_ratio=65.0), "4TF Optimization", age=600.0)
    assert "🎯 4TF 채점 보류" in t and not any("추세쏠림" in x for x in t)


# ── D2 ──
def test_d2_short_1h_history_holds_estimate(monkeypatch, root, flags):
    ind = dict(_BASE, atr=0.0, atr_pct=0.0, _bars_1h=10, _atr_ready=False, liq_long_pct=-0.9, liq_short_pct=1.0)
    _, _, t = _draw(monkeypatch, root, ind)
    assert "  ATR 데이터 부족 (1h 10봉, 15봉부터) — 추정 보류" in t
    assert not any("0.90%" in x or "1.00%" in x for x in t)
    assert sum(x.startswith("⛔ 엔진") and "거리 표시 보류" in x for x in t) == 2           # 엔진은 실제로 막음 — 막힘은 계속 표시


# ── D3 ──
def test_d3_fetcher_records_1h_status():
    class _C:
        def __init__(self, n):
            self.n = n

        def fetch_open_interest_hist(self, s, p, limit):
            return [{"sumOpenInterest": 100 + i} for i in range(self.n)]
    for n, ok10, ok1h in ((0, False, False), (3, True, False), (12, True, False), (13, True, True)):
        f = OpenInterestFetcher(_C(n))
        f.fetch_changes("AUSDT")
        assert (f.status["AUSDT"][1], f.ok_1h["AUSDT"]) == (ok10, ok1h)


def test_d3_badge_not_zero_percent(monkeypatch, root):
    ind = dict(_BASE, long_ratio=65.0)
    _, _, t = _draw(monkeypatch, root, ind, "4TF Optimization", oi_ok=False)
    assert "🎯 OI 1h 미수신 —0" in t
    m, p, _ = _draw(monkeypatch, root, ind, "4TF Optimization")
    m._ind_cache["AUSDT"]["_oi_1h_ok"] = False
    p._refresh_deriv()
    assert "🎯 OI 1h 이력 부족 —0" in _texts(p._deriv_f)
    m._ind_cache["AUSDT"]["_oi_1h_ok"] = True
    p._refresh_deriv()
    assert "🎯 OI 1h +0.0% —0" in _texts(p._deriv_f)                                     # 실제 0.0%는 그대로


# ── D4 ──
@pytest.mark.parametrize("fr_age,missing,fr,want", [
    (0, ("fr",), 0.01, "펀딩비 다시 받음, 다음 1분봉에 재판정 (G8)"),
    (999, ("fr",), 0.0, "펀딩비 조회 실패 (G8)"),
    (999, (), 0.25, "펀딩비 과열 — 마지막 수신 값 기준 (G8)"),
    (0, (), 0.25, "FR +0.250% 롱 과밀 과열 (G8)"),
])
def test_d4_gate_line_matches_shown_values(monkeypatch, root, flags, fr_age, missing, fr, want):
    ind = dict(_BASE, funding_rate=fr, _g8_missing=missing)
    m, p, _ = _draw(monkeypatch, root, ind)
    m._ind_cache["AUSDT"]["_fr_ts"] = time.time() - fr_age
    p._refresh_deriv()
    t = _texts(p._deriv_f)
    assert f"⛔ 엔진 롱 금지 · {want} · 24h Ticker" in t
    for side, name in ((PositionSide.LONG, "롱"), (PositionSide.SHORT, "숏")):             # 막힘 여부 = 엔진 필터 그대로
        r = ProhibitionFilter.check(ProhibitionFlags(common_liq=True, common_fr=True), side, m.get_ind("AUSDT"), sl_used=3.0)
        assert any(x.startswith(f"⛔ 엔진 {name} 금지") for x in t) == r.blocked


# ── D5 ──
def test_d5_liq_bar_visible(monkeypatch, root, flags):
    def lum(c):
        v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        v = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]
    _, p, _ = _draw(monkeypatch, root, dict(_BASE, liq_long_pct=-2.4))
    fills = [e[4][1] for e in p._deriv_pool if e[0] == ("liq",)]
    assert fills == [NEGATIVE, ACCENT_BLUE]
    assert all((lum(c) + 0.05) / (lum("#252525") + 0.05) >= 3.0 for c in fills)            # 수정 전 1.01:1


# ── D6·경미 ──
def test_d6_funding_label_and_boundaries(monkeypatch, root):
    for fr, txt, col in ((0.05, "+0.050%", ORANGE), (-0.05, "-0.050%", LIGHT_GREEN), (0.049, "+0.049%", ACCENT_BLUE),
                         (-0.0004, "0.001% 미만", ACCENT_BLUE), (0.0, "+0.000%", ACCENT_BLUE)):
        _, p, t = _draw(monkeypatch, root, dict(_BASE, funding_rate=fr))
        assert "FR 정산" in t and (txt, col) in _labels(p._deriv_f)


@pytest.mark.parametrize("oi,txt,direction", [(4.96, "+5.0%", "  유입↑"), (5.0, "+5.0%", "  유입↑"), (-5.0, "-5.0%", "  이탈↓"),
                                              (4.94, "+4.9%", None), (-0.04, "+0.0%", None)])
def test_oi_direction_grade_same_boundary(monkeypatch, root, oi, txt, direction):
    _, _, t = _draw(monkeypatch, root, dict(_BASE, oi_change=oi), "Pending Listing")
    assert txt in t and "  보합" not in t and "-0.0%" not in t
    assert (direction in t) if direction else any(x.startswith("  보합 ⚪") for x in t)


@pytest.mark.parametrize("width", [318, 563])
def test_gate_line_wraps_and_fits(root, monkeypatch, flags, width):
    box = tk.Toplevel(root)
    box.geometry(f"{width}x387")
    m, p, _ = _draw(monkeypatch, box, dict(_BASE, liq_long_pct=-2.4, liq_short_pct=2.4, long_ratio=85.0, funding_rate=0.2))
    p._deriv_f.pack(fill="both", expand=True)
    for a in (20.0, 1810.0):                                                              # 정상·봉 멈춤
        _age(m, a)
        p._refresh_deriv()
        for _ in range(3):
            box.update()
        lines = [e[1] for e in p._deriv_pool if e[0][0] == "wrap"]
        assert sum(w.cget("text").startswith("⛔") for w in lines) == 2 and all(w.winfo_reqwidth() <= w.winfo_width() + 1 for w in lines)
        assert p._deriv_f.winfo_reqheight() <= 387


@pytest.mark.parametrize("mode", ["24h Ticker", "4TF Optimization", "Newly Listed", "Pending Listing"])
def test_no_clipping_at_min_width(root, monkeypatch, mode):                                # 3열 최소 318px
    box = tk.Toplevel(root)
    box.geometry("318x387")
    m, p, _ = _draw(monkeypatch, box, dict(_BASE, funding_rate=-1.965, long_ratio=85.0, oi_change=-12.3, oi_change_1h=-12.3), mode)
    p._deriv_f.pack(fill="both", expand=True)
    for _ in range(3):
        box.update()
    for w in [x for e in p._deriv_pool for x in e[2]]:
        assert not w.cget("text") or w.winfo_reqwidth() <= w.winfo_width() + 1, w.cget("text")


# ── 재검토 보완 (2026-12-19) ──
def test_oi_1h_flag_written_before_status(monkeypatch, root):
    """OI 조회기가 1시간 값 여부(ok_1h)를 status보다 먼저 기록 — status를 본 시점에 이력 부족(8개)이 이미 기록돼 있음.
    (화면 deriv_ready는 R1부터 그 값을 쓴 조회 결과로 기록한 종목 지표 _oi_1h_ok를 읽음 — test_middle_r_fixes)"""
    m = _dm(monkeypatch, {"AUSDT": dict(_BASE)})
    seen = []

    class _C:
        def fetch_open_interest_hist(self, s, p, limit):
            return [{"sumOpenInterest": 100 + i} for i in range(8)]

    class _Status(dict):
        def __setitem__(self, k, v):
            super().__setitem__(k, v)
            seen.append(m._oi_svc.ok_1h.get("AUSDT"))
    m._oi_svc = OpenInterestFetcher(_C())
    m._oi_svc.status = _Status()
    m._oi_svc.fetch_changes("AUSDT")
    assert seen == [False]


def test_oi_1h_badge_no_negative_zero(monkeypatch, root):
    _, _, t = _draw(monkeypatch, root, dict(_BASE, long_ratio=65.0, oi_change_1h=-0.04), "4TF Optimization")
    assert "🎯 OI 1h +0.0% —0" in t


def test_fr_color_follows_grade_near_boundary(monkeypatch, root):
    _, p, t = _draw(monkeypatch, root, dict(_BASE, funding_rate=0.049971))                # 2026-12-19 실제 TRUSTUSDT 값
    assert any("주의" in x for x in t) and ("+0.050%", ACCENT_BLUE) in _labels(p._deriv_f)


def test_long_outage_wait_line_fits_min_width(root, monkeypatch):
    box = tk.Toplevel(root)
    box.geometry("318x387")
    _, p, _ = _draw(monkeypatch, box, dict(_BASE), age=100_000.0)                          # 1,666분
    p._deriv_f.pack(fill="both", expand=True)
    for _ in range(3):
        box.update()
    w = p._deriv_pool[0][1]
    assert w.cget("text").startswith("⏸") and w.winfo_reqwidth() <= w.winfo_width() + 1


@pytest.mark.parametrize("fr_ok,ls_ok,want", [(False, True, "펀딩비 미수신"), (True, False, "롱숏 미수신"),
                                              (False, False, "롱숏·펀딩비 미수신")])
def test_hold_reason_names_only_failed_item(monkeypatch, root, flags, fr_ok, ls_ok, want):
    """수정 전: 펀딩비만 실패해도 '롱숏·펀딩비 미수신' — 추정 줄·엔진 금지 줄 모두 실패한 항목만."""
    m, p, _ = _draw(monkeypatch, root, dict(_BASE, liq_long_pct=-2.4))
    m._ind_cache["AUSDT"].update({k: 0.0 for k, ok in (("_fr_ts", fr_ok), ("_ls_ts", ls_ok)) if not ok})
    p._refresh_deriv()
    t = _texts(p._deriv_f)
    assert f"  {want} — 추정 보류" in t
    assert f"⛔ 엔진 롱 금지 · 청산 근접 — {want}, 거리 표시 보류 (G8) · 24h Ticker" in t
