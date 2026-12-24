"""
tests/middle/test_deriv_tab.py
3열 '파생 분석' 탭 (2026-12-02 사용자 결정 D1~D6·경미)
 D1 데이터 준비 전·FR/롱숏/OI 미수신 표시 (기본값을 측정값처럼 표시하지 않음) · OI 조회 실패·이력 부족 기록
 D2 엔진 G8 청산 근접·펀딩비 금지 = ProhibitionFilter 판정 · 청산 행 경고 = 엔진 기준(liq_safe)
 D3 4TF·Newly 배지 — 채점 보류·대상 아님·자격 미달이면 점수 대신 상태
 D4 롱숏 등급에 채점 규칙과 다른 자격 문구 없음 · Sharp 자격 = 스코어러 · OI 10분 표기 · 펀딩비 지불 방향
 D5 FR 숫자·게이지 같은 색 · ⚠는 극단 쪽 · 표시 % 기준 판정 · '근접!' 제거
 D6 같은 모양 줄 위젯 재사용 · 경미: 범위 밖 게이지 표시 · 추정 끝값 '이상·이하' · 등급 글자 색 · FE0F 없음
네트워크 없음.
"""
import threading
import time
import tkinter as tk

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.shared_context as _ctx
from bottom_engine.models import PositionSide, ProhibitionFlags
from bottom_engine.prohibition_settings.prohibition_filter import ProhibitionFilter
from bottom_engine.strategy_settings.strategy_loader import StrategyLoader
from middle.col1_ranking.ranking.sharp_decline_scorer import SharpDeclineScorer
from middle.col1_ranking.ranking.sharp_rise_scorer import SharpRiseScorer
from middle.col3_analysis_panels.derivative_analysis.longshort_ratio import LongShortPanel
from middle.data.data_manager import MiddleDataManager
from middle.data.open_interest_data import OpenInterestFetcher
from middle.widget.constants import LIGHT_GREEN, NEGATIVE, ORANGE
from middle.widget.middle_panel import MiddlePanel

_BASE = {"long_ratio": 50.0, "funding_rate": 0.0, "oi_change": 0.0, "oi_change_1h": 0.0, "vss": 1.0, "bpr": 0.5,
         "atr": 2.0, "price_change_pct": 0.0, "liq_long_pct": -4.0, "liq_short_pct": 4.0, "_days_listed": 9999}


class _OI:
    """OpenInterestFetcher 대역 — 마지막 조회 결과 기록만."""
    def __init__(self):
        self.status = {}


@pytest.fixture()
def flags(monkeypatch):
    """엔진 설정 — 청산 근접·펀딩비 금지 켬, SL 3.0%·10배 (사용자 _strategy.json과 무관)."""
    orig = StrategyLoader.load_or_default

    def _load(mode):
        p = orig(mode)
        p.prohibition = ProhibitionFlags(common_liq=True, common_fr=True, long_short_open=False, short_long_open=False)
        p.stop_loss, p.trail_stop, p.leverage = 3.0, 1.0, 10
        return p
    monkeypatch.setattr(dm_mod.StrategyLoader, "load_or_default", staticmethod(_load))


@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.withdraw()
    yield r
    r.destroy()


def _dm(monkeypatch, ind: dict, ready: bool = True, oi_ok: bool = True) -> MiddleDataManager:
    m = MiddleDataManager.__new__(MiddleDataManager)
    ts = time.time() if ready else 0.0
    m._ind_cache = {s: dict(v, _data_ready=v.get("_data_ready", True), _ls_ts=ts, _fr_ts=ts,
                            _oi_ts=v.get("_oi_ts", time.time() if oi_ok else 0.0), _oi_1h_ok=v.get("_oi_1h_ok", oi_ok))
                    for s, v in ind.items()}
    m._tkr_map, m._onboard_map, m._ranking_rows = {}, {}, []
    m._vol_rank = {s: i + 1 for i, s in enumerate(ind)}
    m._engine_sym = m._assigned_sym = m._last_detail_sym = ""
    m._lock, m._ohlcv_cache, m._fr_hours, m._forecast = threading.Lock(), {}, {}, {}
    m._oi_svc = _OI()
    m._oi_svc.status = {s: (time.time(), oi_ok) for s in ind}
    monkeypatch.setattr(_ctx, "_data_mgr", m)
    return m


def _panel(root, sym, mode="24h Ticker"):
    p = MiddlePanel.__new__(MiddlePanel)
    p._deriv_f, p._sel_var, p._sort_mode, p._nl_rows = tk.Frame(root), tk.StringVar(root, sym), mode, {}
    return p


def _labels(f):
    out = []

    def walk(w):
        if isinstance(w, tk.Label):
            out.append((w.cget("text"), w.cget("fg")))
        for c in w.winfo_children():
            walk(c)
    walk(f)
    return out


def _texts(f):
    return [t for t, _ in _labels(f) if t]


def _render(monkeypatch, root, ind, mode="24h Ticker", **kw):
    _dm(monkeypatch, {"AUSDT": ind}, **kw)
    p = _panel(root, "AUSDT", mode)
    p._refresh_deriv()
    return p


# ── D1 ──────────────────────────────────────────────────────────
def test_d1_not_ready_states(monkeypatch, root):
    p = _render(monkeypatch, root, dict(_BASE, _data_ready=False))
    assert _texts(p._deriv_f) == ["⚠ 데이터 준비 중 — 상세 갱신 후 펀딩비·OI·롱숏·청산 근접도 표시"]
    p = _render(monkeypatch, root, dict(_BASE), ready=False, oi_ok=False)          # FR·롱숏·OI 미수신
    t = _texts(p._deriv_f)
    for must in ("  펀딩비 미수신 — 0%로 표시하지 않음", "  OI 조회 실패·이력 부족 — 0%로 표시하지 않음",
                 "  롱숏 비율 미수신 — 50%로 표시하지 않음", "  롱숏·펀딩비 미수신 — 추정 보류"):
        assert must in t, t
    assert not any(x in t for x in ("+0.000%", "+0.0%", "롱 50%", "-4.00%"))     # 수정 전: 기본값을 측정값처럼


def test_d1_oi_fetch_status():
    class _C:
        def __init__(self, n):
            self.n = n

        def fetch_open_interest_hist(self, s, p, limit):
            return [{"sumOpenInterest": 100 + i} for i in range(self.n)]
    for n, ok in ((0, False), (2, False), (3, True), (13, True)):
        f = OpenInterestFetcher(_C(n))
        f.fetch_changes("AUSDT")
        assert f.status["AUSDT"][1] is ok and time.time() - f.status["AUSDT"][0] < 5
    f = OpenInterestFetcher(_C(0))
    assert f.fetch_changes("AUSDT") == (0.0, 0.0)                                   # 반환 값은 기존과 같음 (1열 입력 불변)


def test_d1_deriv_ready(monkeypatch):
    m = _dm(monkeypatch, {"AUSDT": dict(_BASE)}, oi_ok=False)
    assert m.deriv_ready("AUSDT") == {"fr": True, "ls": True, "oi": False, "oi_1h": False}
    m._ind_cache["AUSDT"]["_oi_ts"] = time.time() - 200                              # 180초 초과 — 옛 값
    assert m.deriv_ready("AUSDT")["oi"] is False
    m._ind_cache["AUSDT"]["_data_ready"] = False
    assert m.deriv_ready("AUSDT") == {"fr": False, "ls": False, "oi": False, "oi_1h": False}


# ── D2 ──────────────────────────────────────────────────────────
def test_d2_engine_g8_liq_and_fr(monkeypatch, root, flags):
    ind = dict(_BASE, liq_long_pct=-2.4, liq_short_pct=4.9, funding_rate=0.25)
    m = _dm(monkeypatch, {"AUSDT": ind})
    g = m.engine_gates("AUSDT", "24h Ticker", m.get_ind("AUSDT"))
    assert g["common_liq"] and g["liq_safe"] == 3.0
    # 엔진 ProhibitionFilter와 같은 판정 (청산 근접 금지가 먼저)
    for side, key in ((PositionSide.LONG, "deriv_long"), (PositionSide.SHORT, "deriv_short")):
        r = ProhibitionFilter.check(ProhibitionFlags(common_liq=True, common_fr=True), side, m.get_ind("AUSDT"), sl_used=3.0)
        assert (g[key] is not None) == r.blocked and (not r.blocked or g[key].startswith(r.reason.split(" — ")[0]))
    assert g["deriv_long"] == "롱 청산가 근접도 2.40% < liq_safe 3.00% (G8)" and g["deriv_short"] is None
    p = _panel(root, "AUSDT")
    p._refresh_deriv()
    lab = _labels(p._deriv_f)
    t = [x for x, _ in lab]
    assert "⛔ 엔진 롱 금지 · 롱 청산가 근접도 2.40% < liq_safe 3.00% (G8) · 24h Ticker" in t
    assert ("-2.40% ⚠", NEGATIVE) in lab and "+4.90%" in t                       # 수정 전: 1.0% 미만만 ⚠
    assert "엔진 금지 < 3.00% (G8)" in t
    assert not any("근접!" in x for x in t)
    # 펀딩비 금지 (청산 거리 충분할 때)
    m._ind_cache["AUSDT"].update(liq_long_pct=-4.9, liq_short_pct=4.9)
    p._refresh_deriv()
    t = _texts(p._deriv_f)
    assert "⛔ 엔진 롱 금지 · FR +0.250% 롱 과밀 과열 (G8) · 24h Ticker" in t
    assert not any(x.startswith("⛔ 엔진 숏") for x in t)


def test_d2_liq_basis_when_off_or_non_engine(monkeypatch, root):
    p = _render(monkeypatch, root, dict(_BASE), mode="Pending Listing")
    t = _texts(p._deriv_f)
    assert "엔진 모드 아님" in t and "  ATR·FR·롱숏 기반 추정 거리 — 레버리지 미반영 (엔진 G8과 같은 값)" in t
    assert not any(x.startswith("⛔") for x in t)


# ── D3 ──────────────────────────────────────────────────────────
def test_d3_badges_not_scored(monkeypatch, root):
    p = _render(monkeypatch, root, dict(_BASE, oi_change_1h=25.0, long_ratio=65.0), mode="4TF Optimization", ready=False)
    t = _texts(p._deriv_f)
    assert "🎯 4TF 채점 보류" in t and not any("✅+1" in x for x in t)               # 수정 전: 채점 보류에도 ✅+1
    p = _render(monkeypatch, root, dict(_BASE, funding_rate=-0.12, oi_change_1h=25.0), mode="Newly Listed")
    t = _texts(p._deriv_f)
    assert "🎯 Newly 대상 아님" in t and not any("점" in x and "🎯" in x for x in t)    # 수정 전: '+2점'


# ── D4 ──────────────────────────────────────────────────────────
def test_d4_ls_qualification_from_scorers(monkeypatch, root):
    p = _render(monkeypatch, root, dict(_BASE, long_ratio=75.0, funding_rate=-0.02))
    t = _texts(p._deriv_f)
    rise, decl = SharpRiseScorer.calc_score("AUSDT"), SharpDeclineScorer.calc_score("AUSDT")
    assert rise["qualified"] and not decl["qualified"]
    assert "Sharp Rise 자격 ✅ · Decline 자격 —" in t                               # 수정 전: 'Sharp Decline 자격'
    assert "  롱 과쏠림 🟠" in t and not any("4TF Optim" in x or "Decline 후보" in x for x in t)
    assert "OI 10분" in t and "  숏 지불" in t


def test_d4_fr_payer_text(monkeypatch, root):
    for fr, payer in ((0.04, "  롱 지불"), (-0.01, "  숏 지불"), (0.0, "  지불 없음")):
        p = _render(monkeypatch, root, dict(_BASE, funding_rate=fr))
        assert payer in _texts(p._deriv_f)


# ── D5 ──────────────────────────────────────────────────────────
def test_d5_colors_and_extreme_side(monkeypatch, root):
    p = _render(monkeypatch, root, dict(_BASE, funding_rate=-0.08, long_ratio=92.0))
    lab = _labels(p._deriv_f)
    assert ("-0.080%", LIGHT_GREEN) in lab                                        # 수정 전: 숫자 빨강·게이지 초록
    gauge = next(e for e in p._deriv_pool if e[0] == ("cgauge",))
    assert gauge[4][1] == LIGHT_GREEN
    assert ("롱 92% ⚠", ORANGE) in lab and not any(x.startswith("  숏 8% ⚠") for x, _ in lab)
    p = _render(monkeypatch, root, dict(_BASE, long_ratio=79.6))
    assert "롱 80% ⚠" in _texts(p._deriv_f)                                       # 수정 전: '롱 80%'인데 ⚠ 없음


# ── D6·경미 ─────────────────────────────────────────────────────
def test_d6_rows_reused(monkeypatch, root):
    m = _dm(monkeypatch, {"AUSDT": dict(_BASE, funding_rate=0.03)})
    p = _panel(root, "AUSDT")
    p._refresh_deriv()
    before = [e[1] for e in p._deriv_pool]
    m._ind_cache["AUSDT"].update(funding_rate=0.04, long_ratio=58.0, oi_change=1.2)
    p._refresh_deriv()
    assert [e[1] for e in p._deriv_pool] == before and all(w.winfo_exists() for w in before)
    assert "+0.040%" in _texts(p._deriv_f)


def test_minor_clip_estimate_ends_grade_color(monkeypatch, root):
    # 엔진 모드 아님(Pending) — 청산 행 엔진 경고 없이 추정 끝값 표기만 확인
    p = _render(monkeypatch, root, dict(_BASE, funding_rate=0.30, oi_change=-38.0, liq_long_pct=-5.0, liq_short_pct=0.5),
                mode="Pending Listing")
    gauges = [e[4] for e in p._deriv_pool if e[0] == ("cgauge",)]
    assert [(g[0], g[2]) for g in gauges] == [(1.0, True), (-1.0, True)]          # 범위 밖 표시
    t = _texts(p._deriv_f)
    assert "-5.00% 이상" in t and "+0.50% 이하" in t
    assert ("  과열 ⚠  (포지션 비용 급증)", ORANGE) in _labels(p._deriv_f)
    assert LongShortPanel.from_pct(85.0).warning == "⚠ 롱 극단 — 롱 청산 압박 주의"   # U+FE0F 없음
    assert all(chr(0xFE0F) not in x for x in t)
