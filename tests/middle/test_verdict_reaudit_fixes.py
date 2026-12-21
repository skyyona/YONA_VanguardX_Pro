"""
tests/middle/test_verdict_reaudit_fixes.py
3열 종합분석 재점검 결함 V1~V5 (2026-12-14)
 V1 엔진 판단 = G4 ATR 범위·G_ema까지 M4Entry와 같은 판정 (기존: 엔진이 막는 종목에도 ✅)
 V2 Newly·4TF 최악 줄 구성이 실제 화면 높이(355px) 안 (기존: 전략·위험 줄이 화면 밖)
 V3 롱숏 미수신 → 권장 레버리지 보류 (기존: 기본 50%로 계산해 최대 3배 높음)
 V4 1h 봉 20개 미만 → 판단 보류 (기존: 봉 3개로도 '✅ 주력 진입')
 V5 롱 80% 이상 문구 · OI 조회 실패 '미수신'
네트워크 없음.
"""
import itertools
import tkinter as tk

import pytest

import middle.widget.panel_col3 as col3
import middle.widget.shared_context as _ctx
from bottom_engine.models import ProhibitionFlags
from bottom_engine.strategy.m4_entry import M4Entry
from bottom_engine.strategy_settings.realtrade_strategy_sort_by import MODE_CONFIG
from bottom_engine.strategy_settings.strategy_loader import StrategyLoader
from middle.analysis.trend import daily_trend, short_trend
from middle.col3_analysis_panels.comprehensive_analysis.derivative_verdict import DerivativeVerdictPanel
from middle.data.data_manager import MiddleDataManager
from middle.widget.middle_panel import MiddlePanel


# ── V1 ────────────────────────────────────────────────────────
def _first_block(side, mode, atr, e5, e50):
    """엔진 실제 판정 — G4·G_ema 말고는 모두 통과하는 지표. 사유가 G4·G_ema·전용 모드면 반환."""
    p = StrategyLoader.load_or_default(mode)
    p.prohibition, p.use_macro = ProhibitionFlags(long_short_open=False, short_long_open=False), False
    long = side == "long"
    tf = lambda k, d: {"k": k, "d": d, "dir": "▲" if k > d else "▼", "elapsed": "1시간 전", "div": None}
    ind = {k: tf(40.0, 15.0) if long else tf(60.0, 85.0) for k in ("tf1", "tf3", "tf15", "tf1h", "tf4h", "tf1d")}
    ind["tf5"] = dict(tf(20.0, 0.0) if long else tf(85.0, 100.0), div="bull" if long else "bear")
    ind.update(atr_pct=atr, e5=e5, e50=e50, swing_bull=long, swing_bear=not long, rsi_div_bull=long, rsi_div_bear=not long,
               rsi_div_vol_ok=True, tf15_rsi=50.0, _player_keys=[], volume_ratio=3.0)
    ok, reason = M4Entry.evaluate(side, ind, p)
    assert ok or any(k in reason for k in ("전용 모드", "G4:", "G_ema:")), reason
    return None if ok else reason


def test_v1_engine_gates_match_m4entry_atr_and_ema(monkeypatch):
    dm = MiddleDataManager()
    real = StrategyLoader.load_or_default

    def no_prohibition(mode):
        p = real(mode)
        p.prohibition, p.use_macro = ProhibitionFlags(long_short_open=False, short_long_open=False), False
        return p
    try:
        blocked = checked = 0
        for mode in MODE_CONFIG:
            lo, hi = dm.engine_atr_band(mode)
            atrs = (0.0, lo - 0.01, lo, (lo + hi) / 2, hi, hi + 0.01)
            for atr, (e5, e50), side in itertools.product(atrs, ((1.1, 1.0), (1.0, 1.1), (1.0, 1.0), (0.0, 0.0)), ("long", "short")):
                want = _first_block(side, mode, atr, e5, e50)
                with monkeypatch.context() as m:
                    m.setattr("middle.data.data_manager.StrategyLoader.load_or_default", staticmethod(no_prohibition))
                    got = dm.engine_gates("AUSDT", mode, {"atr_pct": atr, "e5": e5, "e50": e50, "_player_keys": []})[side]
                assert (got is None) == (want is None), (mode, side, atr, e5, e50, got, want)
                if want:
                    key = next(k for k in ("전용 모드", "G4", "G_ema") if k in want)
                    assert key in got, (got, want)
                    blocked += key != "전용 모드"
                checked += 1
        assert checked == 6 * 6 * 4 * 2 and blocked > 0
    finally:
        dm._running = False


# ── 패널 ──────────────────────────────────────────────────────
class _DM:
    def get_last_close(self, sym, tf):
        return 0   # 봉 없음 = 갱신 대기 판정 안 함 (S1)

    def __init__(self):
        self.gates, self.rdy = None, {"fr": True, "ls": True, "oi": True}

    def engine_gates(self, sym, mode, ind):
        return self.gates

    def funding_interval_hours(self, sym):
        return 8

    def deriv_ready(self, sym):
        return self.rdy

    def engine_atr_band(self, mode):
        return 1.85, 6.0

    def engine_k_gate(self, mode):
        return 35.0, 65.0


def _ind(**kw):
    tf = {"k": 50.0, "d": 45.0, "dir": "▲", "k_series": [1]}
    base = {"rsi": 70.0, "bpr": 0.9, "align": "정배열", "vwap": "VWAP 위 +1.0% (매수 우세)", "atr": 3.0, "atr_pct": 3.0, "_atr_ready": True,
            "_bars_1h": 199, "long_ratio": 50.0, "funding_rate": 0.01, "oi_change": 1.0, "oi_change_1h": 2.0, "vss": 2.2,
            "price_change_pct": 12.0, "high_24h_pct": 5.0, "liq_long_pct": -3.0, "liq_short_pct": 3.0, "_data_ready": True}
    base.update({k: dict(tf) for k in ("tf1", "tf3", "tf5", "tf15", "tf1h", "tf4h", "tf1d")})
    base.update(kw)
    return base


FC = {"t": 1_800_000_000_000, "text": "▼ 하락 우세 — 12시간 내 하락 가능성 평소보다 높음", "status": "실사용 검증 중",
      "feats": {"r24": -0.2, "dd_high": -8.8, "oi4h": -1.3}}
ROW = ("AUSDT", 5, "", "#FFFFFF", "+12.0%", "#FFFFFF", "", "", "▲▲ 상승 진행", "#FFFFFF", 0)


@pytest.fixture()
def panel(monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    root.geometry("600x420+20+20")
    d, st = _DM(), {"ind": _ind(), "days": 0}
    monkeypatch.setattr(_ctx, "_data_mgr", d)
    for n, v in (("get_ind", lambda s: st["ind"]), ("get_player", lambda s: None), ("get_row", lambda s: ROW), ("get_listing_days", lambda s: st["days"]),
                 ("fr_ready", lambda s: True), ("bars_ready", lambda s: True), ("get_forecast", lambda s: FC),
                 ("forecast_enabled", lambda: True), ("_live_ranking", lambda: [ROW])):
        monkeypatch.setattr(col3, n, v)
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._verdict_f = tk.Frame(p, width=563, height=355)          # 실제 앱 실측 크기 (2026-12-14)
    p._verdict_f.pack_propagate(False)
    p._verdict_f.pack(anchor="nw")
    p._sel_var, p._sort_mode, p._row_frames, p._nl_rows = tk.StringVar(root, "AUSDT"), "24h Ticker", [], {}
    p._get_sorted_ranking = lambda: []

    def draw(mode="24h Ticker", days=0, **kw):
        st["ind"], st["days"], p._sort_mode = _ind(**kw), days, mode
        p._refresh_verdict()
        root.update()
        return _texts(p._verdict_f)
    yield p, d, draw
    root.destroy()


def _texts(w):
    out = []
    for c in w.winfo_children():
        out += ([c.cget("text")] if isinstance(c, tk.Label) else []) + _texts(c)
    return out


def _cut(f):
    """화면 밖이거나 높이가 잘린 줄."""
    return [_texts(w) or w.cget("text") for w in f.winfo_children()
            if not w.winfo_ismapped() or w.winfo_height() < w.winfo_reqheight() or w.winfo_y() + w.winfo_height() > f.winfo_height()]


WORST = dict(funding_rate=0.12, long_ratio=82.0)               # 주의 + 위험 줄


@pytest.mark.parametrize("qualified", [True, False, None])
def test_v2_newly_rows_fit(panel, qualified):
    p, d, draw = panel
    d.gates = {"mode": "Newly Listed", "leverage": 10, "long": None, "short": "롱 전용 모드"}
    if qualified is not None:
        p._nl_rows = {"AUSDT": list(ROW)}
    p._calc_newlist_score = lambda s, r=None: {
        "ready": True, "qualified": qualified, "total": 5, "max": 12, "age_weight": 2.0, "weighted": 10.0, "vss": 2.2, "oi": 2.0,
        "chg": 12.0, "fr": 0.12, "scores": {"surge": 2, "oi": 1, "velocity": 2, "funding": 0}}
    t = draw("Newly Listed", days=5, **WORST)
    assert _cut(p._verdict_f) == []                            # 기존: 단계·24h·거래·전략 줄이 화면 밖
    assert "★ Newly Listed 분석" in t and "  → VSS+OI 유지 확인 — 발화 시 즉각 대응" in t and "  ⚡ 지연 펌프 대기" in t
    facts = [x for x in t if x.startswith("24h 변화")]
    assert facts == ([] if qualified else ["24h 변화 +12.0%  고점 대비 -4.8%  VSS 2.2  OI(1h) +2.0%"])   # 선정 근거와 같은 값은 한 번만


@pytest.mark.parametrize("kw", [dict(price_change_pct=-20.0, oi_change_1h=-6.0), dict(price_change_pct=20.0), dict(), dict(vss=1.0),
                                dict(price_change_pct=40.0, high_24h_pct=20.0, vss=1.0), dict(price_change_pct=25.0, vss=0.5)])
def test_v2_newly_title_row_not_clipped(panel, kw):
    """생애주기 6단계 모두 — 제목·단계·전략·D+ 한 줄이 폭 543px 안."""
    p, d, draw = panel
    draw("Newly Listed", days=14 if kw.get("vss") == 0.5 else 5, **kw)
    labels = [c for w in p._verdict_f.winfo_children() for c in w.winfo_children() if isinstance(c, tk.Label) and c.cget("text")]
    assert any(c.cget("text") == "★ Newly Listed 분석" for c in labels)
    assert [c.cget("text") for c in labels if c.winfo_width() < c.winfo_reqwidth()] == []


@pytest.mark.parametrize("base", ["▲", None])
def test_v2_fourtf_rows_fit(panel, base):
    p, d, draw = panel
    d.gates = {"mode": "4TF Optimization", "leverage": 20, "long": None, "short": None}
    i = _ind()
    p._calc_4tf_score = lambda s: {
        "ready": True, "total": 6, "max": 10, "base_dir": base, "daily": daily_trend(i), "short": short_trend(i), "vol_rank": 100,
        "oi": 4.0, "atr": 3.0, "scores": {"align": 3, "entry": 1, "macro": 1, "volume": 0, "oi": 1, "balance": 1}}
    t = draw("4TF Optimization", **WORST)
    assert _cut(p._verdict_f) == []                            # 기존: 중립이면 위험 줄이 화면 밖
    assert any(x.startswith("단기일치") for x in t) == (base is not None)
    assert any(x.startswith("거래량Top10") for x in t)


# ── V3 ────────────────────────────────────────────────────────
def test_v3_leverage_held_without_longshort(panel):
    p, d, draw = panel
    d.gates = {"mode": "24h Ticker", "leverage": 10, "long": None, "short": None}
    d.rdy = {"fr": True, "ls": False, "oi": True}
    t = draw()
    assert "권장 레버리지 보류 — 롱숏 비율 미수신" in t and not any("배 이하" in x for x in t) and "  · 엔진 설정 10배" in t
    d.rdy = {"fr": True, "ls": True, "oi": True}
    assert any("배 이하 (ATR 3.0%)" in x for x in draw())
    d.gates, d.rdy = None, {"fr": True, "ls": False, "oi": True}
    assert "  → 롱 하루 0.4% 지불·숏 수취 (기준 1배)" in draw("Pending Listing", funding_rate=0.12)


# ── V4 ────────────────────────────────────────────────────────
def test_v4_engine_status_held_on_few_1h_bars(panel):
    p, d, draw = panel
    d.gates = {"mode": "Newly Listed", "leverage": 10, "long": None, "short": "롱 전용 모드"}
    t = draw(_bars_1h=14, atr=0.0, atr_pct=0.0, _atr_ready=False)
    assert "⏸ 판단 보류 (1h 14봉)" in t and "⛔ 엔진 차단 · 롱 전용 모드" in t and not any("✅" in x for x in t)
    assert "✅ 주력 진입" in draw(_bars_1h=20)                  # 봉이 차면 기존과 같은 판단


# ── V5 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("lp, want", [(75.1, "→ 80% 이상 시 스퀴즈 경계"), (79.4, "→ 80% 이상 시 스퀴즈 경계"),
                                      (79.6, "→ 롱 스퀴즈 위험"), (86.1, "→ 롱 스퀴즈 위험")])
def test_v5_long_crowd_text(lp, want):
    assert DerivativeVerdictPanel.analyze(0.0, [], 0.0, lp).risk_lines[0].suffix == want


def test_v5_oi_missing_not_zero(panel):
    p, d, draw = panel
    d.rdy = {"fr": True, "ls": True, "oi": False}
    t = draw("Newly Listed", days=5, oi_change=0.0, oi_change_1h=0.0)
    assert any("OI(1h) 미수신" in x for x in t) and not any("OI" in x and "+0.0%" in x for x in t)
    p._nl_rows = {"AUSDT": list(ROW)}
    p._calc_newlist_score = lambda s, r=None: {"ready": True, "qualified": False, "vss": 1.0, "oi": 0.0}
    assert any("(VSS 1.00<1.2 & OI 1h 미수신)" in x for x in draw("Newly Listed", oi_change_1h=0.0))
    d.rdy["oi"] = True
    assert any("(VSS 1.00<1.2 & OI 1h +0.0%<3%)" in x for x in draw("Newly Listed", oi_change_1h=0.0))
