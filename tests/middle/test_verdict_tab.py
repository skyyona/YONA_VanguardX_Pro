"""
tests/middle/test_verdict_tab.py
3열 '종합분석 및 권장 레버리지' (2026-11-29 사용자 결정 1~6)
 1 엔진 판단 = 에너지·장 단계 + 엔진 방향 게이트(G0 모드 방향·G2 15m RSI·G7.5 거시) — M4Entry와 같은 판정
   · 장 단계 7가지 대응(급등·급락 경계, 하락 장 롱 ✅ 억제)
 2 선택 종목 WS 1분봉 재계산이 STAGE2 최신 롱숏·FR을 클릭 시점 값으로 되돌리지 않음 (엔진 종목 입력은 불변)
 3 엔진 판단·권장 레버리지를 위로(잘리지 않음) · 데이터 준비 전 기본값 미표시 · 에너지 중립 = 0.5 · 권장 레버리지 현재 값 ·
   같은 모양 줄은 위젯 재사용 · 3열은 보이는 탭만 갱신
 4 엔진 설정 레버리지 함께 표시 · 펀딩비 하루 = 실제 정산 간격 × 레버리지, 지불·수취 방향
 5 Sort by 변경은 1열 재구성 뒤 갱신 (test_middle_panel_wiring) · 같은 종목 3초 안 재선택 → 캐시로 다시 그림
 6 ⚠(U+FE0F 없음) · OI(10분) 표기 · 고점 대비 부호 · 예상폭 · Volatility 목록 밖 · Pending 안내
네트워크 없음.
"""
import itertools
import threading
import time
import tkinter as tk
import types

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.panel_col3 as col3
import middle.widget.shared_context as _ctx
from bottom_engine.models import ProhibitionFlags
from bottom_engine.strategy.m4_entry import M4Entry
from bottom_engine.strategy.rsi_divergence import calc_rsi_series
from bottom_engine.strategy_settings.realtrade_strategy_sort_by import MODE_CONFIG, get_mode_config
from bottom_engine.strategy_settings.strategy_loader import StrategyLoader
from middle.col2_chart_indicators.mtf_stochrsi import StochRSI
from middle.col3_analysis_panels.comprehensive_analysis.derivative_verdict import DerivativeVerdictPanel
from middle.col3_analysis_panels.derivative_analysis.funding_rate import daily_funding_pct
from middle.col3_analysis_panels.player_detection.energy_balance import EnergyBalance, vwap_pos_from_label
from middle.data.data_manager import MiddleDataManager
from middle.models import FundingRateData, LongShortData, OHLCVBar, SymbolTicker
from middle.widget.middle_panel import MiddlePanel

M15 = 900_000


def _tf(k, d):
    dr = StochRSI._classify(k, d)
    return {"dir": dr, "k": k, "d": d, "elapsed": "1시간 전" if dr != "↔" else None, "div": None,
            "k_series": [k] * 5, "d_series": [d] * 5}


def _bars15(closes):
    return [OHLCVBar(i * M15, c, c * 1.001, c * 0.999, c, 1.0, 1.0, i * M15 + M15 - 1) for i, c in enumerate(closes)]


# ── 1: 엔진 방향 게이트 = M4Entry ─────────────────────────────────
def _engine(side, htf, rsi15, mode):
    """G0·G2·G7.5 앞 게이트를 통과하는 지표 + 거시 3TF + 15m RSI → M4Entry 실제 판정 사유."""
    p = StrategyLoader.load_or_default(mode)
    p.prohibition = ProhibitionFlags(long_short_open=False, short_long_open=False)
    long = side == "long"
    kd = (40.0, 15.0) if long else (60.0, 85.0)
    ind = {k: _tf(*kd) for k in ("tf1", "tf3", "tf15")}
    ind["tf5"] = _tf(20.0, 0.0) if long else _tf(85.0, 100.0)
    ind["tf5"]["div"] = "bull" if long else "bear"
    ind.update(htf)
    ind.update({"atr_pct": 0.0, "swing_bull": long, "swing_bear": not long, "rsi_div_bull": long,
                "rsi_div_bear": not long, "rsi_div_vol_ok": True, "tf15_rsi": rsi15, "_player_keys": [],
                "volume_ratio": 3.0})
    return M4Entry.evaluate(side, ind, p)[1]


HTF = {"up": ({"tf1h": _tf(60.0, 50.0), "tf4h": _tf(60.0, 50.0), "tf1d": _tf(50.0, 49.0)}),
       "down": ({"tf1h": _tf(40.0, 50.0), "tf4h": _tf(50.0, 49.0), "tf1d": _tf(50.0, 49.0)}),
       "flat": ({"tf1h": _tf(50.0, 49.0), "tf4h": _tf(50.0, 49.0), "tf1d": _tf(50.0, 49.0)})}
CLOSES = {"low": [100 - i * 0.3 + (i % 3) * 0.1 for i in range(19)],     # RSI < 50
          "high": [100 + i * 0.3 - (i % 3) * 0.1 for i in range(19)]}    # RSI > 50


@pytest.fixture()
def dm():
    m = MiddleDataManager()
    yield m
    m._running = False


def test_engine_gates_match_m4entry(dm):
    checked = 0
    for mode in MODE_CONFIG:
        for (hk, htf), (ck, closes) in itertools.product(HTF.items(), CLOSES.items()):
            dm._ohlcv_cache["AUSDT"] = {"15m": _bars15(closes)}
            rsi15 = calc_rsi_series(closes, period=14)[-1]
            g = dm.engine_gates("AUSDT", mode, dict(htf, _player_keys=[]))   # G8 Player 판정 준비됨·태그 없음 (엔진 입력과 같음)
            assert g["mode"] == mode and g["leverage"] == StrategyLoader.load_or_default(mode).leverage
            for side in ("long", "short"):
                reason = _engine(side, dict(htf), rsi15, mode)
                ours = g[side]
                engine_blocks = any(k in reason for k in ("전용 모드", "G2:", "거시 추세"))
                assert (ours is not None) == engine_blocks, (mode, hk, ck, side, ours, reason)
                if ours:
                    key = "전용 모드" if "전용 모드" in ours else ("G2" if "G2" in ours else "거시")
                    assert (key in reason) or (key == "G2" and "G2:" in reason), (ours, reason)
                checked += 1
    assert checked == len(MODE_CONFIG) * 3 * 2 * 2


def test_engine_gates_none_for_non_engine_mode_and_short_15m(dm):
    assert dm.engine_gates("AUSDT", "Pending Listing", {}) is None
    dm._ohlcv_cache["AUSDT"] = {"15m": _bars15(CLOSES["low"][:10])}            # 19봉 미만 → 엔진도 RSI 50 (G2 통과)
    g = dm.engine_gates("AUSDT", "24h Ticker", dict(HTF["flat"]))
    assert not (g["long"] or "").startswith("15m") and not (g["short"] or "").startswith("15m")


def test_engine_status_phases_and_gates():
    es = col3._Col3Mixin._engine_status
    assert es("▲! 급등 진행", 0.80)[0] == "⚠ 급등·고점 경계"                 # 기존: 키워드 불일치로 ✅
    assert es("▼! 급락 진행", 0.20)[2] == "⚠ 급락·저점 경계"
    assert es("▲! 급등 진행", 0.22)[2] == "⏸ 대기"                            # 상승 장 숏 ✅ 억제 (급등 포함)
    assert es("▼▼ 하락 진행", 0.74)[0] == "⏸ 대기"                            # 하락 장 롱 ✅ 억제 (기존 없음)
    assert es("▲▲ 상승 진행", 0.80)[0] == "✅ 주력 진입"
    g = {"long": "거시 -3/3 (G7.5)", "short": "롱 전용 모드"}
    l_s, _, s_s, _ = es("▲▲ 상승 진행", 0.80, g)
    assert l_s == "⛔ 엔진 차단 · 거시 -3/3 (G7.5)" and s_s == "⛔ 엔진 차단 · 롱 전용 모드"
    assert all("️" not in x for x in es("▲ 상승 초기", 0.48))


def test_energy_neutral_is_half_and_single_definition():
    assert EnergyBalance.calculate().long_ratio == 0.5                          # 기존 0.425 (숏 치우침)
    assert vwap_pos_from_label("VWAP 위 +0.50% (매수 우세)") == "above"
    assert vwap_pos_from_label("VWAP 아래 -0.50% (매도 우세)") == "below"
    assert vwap_pos_from_label("VWAP 근접 +0.01% (균형)") == "near"
    ind = {"bpr": 0.62, "rsi": 58.0, "vwap": "VWAP 위 +1.0% (매수 우세)", "tf1h": {"k": 70.0}}
    assert col3._Col3Mixin._calc_energy(ind) == EnergyBalance.from_ind(ind).long_ratio


# ── 2: 선택 종목 WS 재계산이 STAGE2 최신 값 유지 ─────────────────────
def _bars(tf, n):
    s = dm_mod._TF_MS[tf]
    return [OHLCVBar(i * s, 1 + i * 1e-3, 1.01 + i * 1e-3, 0.99 + i * 1e-3, 1 + i * 1e-3, 100.0 + i % 7, 100.0, i * s + s - 1)
            for i in range(n)]


@pytest.mark.parametrize("engine_pinned", [False, True])
def test_ws_recompute_keeps_stage2_values_for_selected(monkeypatch, engine_pinned):
    now = [1_800_000_000.0]
    monkeypatch.setattr(dm_mod.time, "time", lambda: now[0])
    m = MiddleDataManager()
    t = SymbolTicker("AUSDT", 1.0, 0.0, 0.0, 1e9, 1.0, 1.0)
    m._tickers = m._sorted_tickers = [t]
    m._tkr_map, m._vol_rank = {"AUSDT": t}, {"AUSDT": 1}
    m._client = types.SimpleNamespace(fetch_all_premium_index=lambda: [], fetch_funding_info=lambda: [])
    m._oi_svc = types.SimpleNamespace(fetch_changes=lambda s: (0.0, 0.0))
    m._ohlcv_svc = types.SimpleNamespace(fetch=lambda s, tf, limit=None: _bars(tf, limit - 1))
    feed = {"ls": LongShortData("AUSDT", 72.0, 28.0, 72 / 28, 0), "fr": FundingRateData("AUSDT", 0.0006, 0)}
    m._ls_svc = types.SimpleNamespace(fetch=lambda s: feed["ls"])
    m._fr_svc = types.SimpleNamespace(fetch=lambda s: feed["fr"])
    m._last_detail_sym = "AUSDT"
    if engine_pinned:
        m._engine_sym = "AUSDT"
    m._refresh_detail("AUSDT")
    old = m._deriv_cache["AUSDT"]
    now[0] += 240
    feed.update(ls=LongShortData("AUSDT", 40.0, 60.0, 40 / 60, 0), fr=FundingRateData("AUSDT", -0.0002, 0))
    m._refresh_topn_scores(1)
    now[0] += 1
    last = m._ohlcv_cache["AUSDT"]["1m"][-1]
    m._on_kline_closed("AUSDT", "1m", OHLCVBar(last.close_time + 1, 1, 1.01, 0.99, 1, 100.0, 100.0, last.close_time + 60_000))
    ind = m._ind_cache["AUSDT"]
    if engine_pinned:
        assert m._deriv_cache["AUSDT"] is old                                   # 엔진 종목 — 재계산 입력 불변 (매분 상세 갱신)
    else:
        assert (ind["long_ratio"], ind["funding_rate"]) == (40.0, -0.02)        # 기존: 72·0.06 (클릭 시점)으로 되돌아감
        assert ind["_ls_ts"] == 1_800_000_240.0 and m.ind_ready("AUSDT")        # 기존: 채점 보류


def test_reselect_within_cooldown_redraws_from_cache(dm):
    calls = []
    dm._on_detail_ready_cb = calls.append
    dm._refresh_detail = lambda s, *a: None
    dm._ind_cache["AUSDT"] = {"_data_ready": True}
    dm.request_selected("AUSDT")
    dm.request_selected("AUSDT")                                                # 3초 안 같은 종목 — 조회 생략·캐시로 다시 그림
    assert calls == ["AUSDT"]


# ── 4: 펀딩비 하루 · 파생 문구 ──────────────────────────────────
def test_funding_daily_uses_interval_and_side():
    assert daily_funding_pct(0.1, 8, 10) == pytest.approx(3.0)
    assert daily_funding_pct(-0.1, 4, 20) == pytest.approx(12.0)                # 기존 ×3 고정 → 6.0
    w = DerivativeVerdictPanel.analyze(0.0, [], fr_pct=-0.12, leverage=20, leverage_src="엔진", interval_h=4).warning_lines[0]
    assert w.summary == "펀딩비 -0.120% (4h 정산)" and w.suffix == "→ 숏 하루 14.4% 지불·롱 수취 (엔진 20배)"
    d = DerivativeVerdictPanel.analyze(6.0, []).derivative_line
    assert d.summary.startswith("OI(10분) +6.0%")


# ── 3·6: 패널 ─────────────────────────────────────────────────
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
    def get_last_close(self, sym, tf):
        return 0   # 봉 없음 = 갱신 대기 판정 안 함 (S1)

    def __init__(self, ind, gates=None, hours=8, days=0):
        self.ind, self.gates, self.hours, self.days = ind, gates, hours, days

    def engine_gates(self, sym, mode, ind):
        return self.gates

    def funding_interval_hours(self, sym):
        return self.hours

    def deriv_ready(self, sym):
        return {"fr": True, "ls": True, "oi": True}


def _panel(root, monkeypatch, ind, mode="24h Ticker", gates=None, days=0, size=(563, 355)):
    d = _DM(ind, gates)
    monkeypatch.setattr(_ctx, "_data_mgr", d)
    for name, val in (("get_ind", lambda s: d.ind), ("get_player", lambda s: None), ("get_row", lambda s: None),
                      ("get_listing_days", lambda s: days), ("fr_ready", lambda s: True),
                      ("get_forecast", lambda s: None), ("forecast_enabled", lambda: True),
                      ("_live_ranking", lambda: [])):
        monkeypatch.setattr(col3, name, val)
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._verdict_f = tk.Frame(p, width=size[0], height=size[1], bg=DARK_PANEL)
    p._verdict_f.pack_propagate(False)
    p._verdict_f.pack(anchor="nw")
    p._sel_var, p._sort_mode, p._row_frames, p._nl_rows = tk.StringVar(root, "AUSDT"), mode, [], {}
    p._get_sorted_ranking = lambda: []
    root.update()
    return p, d


DARK_PANEL = col3.DARK_PANEL


def _ind(**kw):
    base = {"rsi": 55.0, "bpr": 0.55, "align": "혼조", "vwap": "VWAP 근접 +0.01% (균형)", "atr": 5.3,
            "long_ratio": 50.0, "funding_rate": 0.01, "oi_change": 1.0, "oi_change_1h": 2.0,
            "liq_long_pct": -3.0, "liq_short_pct": 3.0, "tf1h": {"k": 50.0}, "_data_ready": True}
    base.update(kw)
    return base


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


def test_not_ready_shows_message_not_defaults(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, _ind(_data_ready=False))
    p._refresh_verdict()
    t = _texts(p._verdict_f)
    assert any("데이터 준비 중" in x for x in t)
    assert not any(x.startswith(("▲ 롱", "▼ 숏", "권장 레버리지")) for x in t)  # 기존: 기본값으로 숏 ✅·10배 표시


def test_engine_rows_and_leverage_on_top_and_visible(root, monkeypatch):
    gates = {"mode": "Sharp decline", "leverage": 20, "long": "숏 전용 모드", "short": None}
    ind = _ind(funding_rate=0.12, long_ratio=78.0, price_change_pct=40.0, high_24h_pct=20.0, vss=4.2)
    p, _ = _panel(root, monkeypatch, ind, mode="24h Ticker", gates=gates, days=5)
    p._refresh_verdict()
    root.update()
    t = _texts(p._verdict_f)
    i_lev = next(i for i, x in enumerate(t) if x.startswith("권장 레버리지"))
    i_fr = next(i for i, x in enumerate(t) if x.startswith("펀딩비"))
    assert i_lev < i_fr                                                          # 엔진 판단·레버리지가 요약·Newly 위
    assert "권장 레버리지 6배 이하 (ATR 5.3%)" in t and "  · 엔진 설정 20배" in t  # 권장(현재 ATR 5.3→7, 롱 78% −1) + 엔진 설정 (F4·B4)
    assert "⛔ 엔진 차단 · 숏 전용 모드" in t
    assert "  → 롱 하루 7.2% 지불·숏 수취 (엔진 20배)" in t                      # 8h 정산 · 엔진 레버리지
    assert "★ Newly Listed 분석" not in t                                        # Newly 블록은 Newly Listed 모드에서만 (2026-12-05 사용자 결정)
    assert any(x.startswith("예상폭 +") for x in t)
    lev = next(w for w in _widgets(p._verdict_f) if isinstance(w, tk.Label) and w.cget("text").startswith("권장 레버리지"))
    assert lev.winfo_ismapped()                                                  # 기존: 영역 밖으로 잘림 (B1)
    assert not any("️" in x for x in t)
    p._sort_mode = "Newly Listed"
    p._refresh_verdict()
    root.update()
    t = _texts(p._verdict_f)
    assert "★ Newly Listed 분석" in t
    assert any(x.startswith("24h 변화 +40.0%  고점 대비 -16.7%") for x in t)         # 가격 예고와 같은 부호 (기존 '고점차 +20.0%')
    assert any("VSS 4.2" in x and "OI(1h) +2.0%" in x for x in t)                # 선정 근거가 없을 때(1열 목록 밖) 한 줄 (2026-12-14 V2)


def test_rows_reused_when_shape_same(root, monkeypatch):
    p, d = _panel(root, monkeypatch, _ind())
    p._refresh_verdict()
    before = _widgets(p._verdict_f)
    d.ind = _ind(rsi=61.0, atr=3.1, oi_change=2.5)
    p._refresh_verdict()
    assert _widgets(p._verdict_f) == before                                      # 같은 모양 — 위젯 재생성 없음
    assert "권장 레버리지 10배 이하 (ATR 3.1%)" in _texts(p._verdict_f)
    for c in p._verdict_f.winfo_children():                                      # 분석 패널 초기화
        c.destroy()
    p._refresh_verdict()
    assert "권장 레버리지 10배 이하 (ATR 3.1%)" in _texts(p._verdict_f)


def test_volatility_outside_list_and_pending_notice(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, _ind(), mode="Volatility")
    p._refresh_verdict()
    assert "⚠ Volatility 목록 밖 (거래량 상위 200 밖) — 참고용 분석" in _texts(p._verdict_f)   # 기존: 아무 표시 없음
    p._sort_mode = "Pending Listing"
    p._refresh_verdict()
    t = _texts(p._verdict_f)
    assert "⚠ Pending Listing은 상장 예정 종목 목록 — 아래는 선택 종목 일반 분석" in t
    assert any("엔진 모드 아님" in x for x in t)


def test_mid_tab_refresh_only_visible_and_on_switch():
    p = MiddlePanel.__new__(MiddlePanel)
    calls = []
    for name in ("_refresh_verdict", "_refresh_indicators", "_refresh_ema", "_refresh_energy", "_refresh_deriv",
                 "_refresh_header", "_refresh_tf_buttons"):
        setattr(p, name, (lambda n: lambda: calls.append(n))(name))
    p._app_state, p._cur_mid_tab = "ANALYSIS", "player"
    p._do_refresh_detail()
    assert calls == ["_refresh_header", "_refresh_energy", "_refresh_tf_buttons"]   # 기존: 5개 패널 모두
    calls.clear()
    p._cur_mid_tab = "tech"
    p._refresh_mid_visible()
    assert calls == ["_refresh_indicators", "_refresh_ema"]


# ── B11: 미수신·1h 봉 부족 — 기본값을 측정값처럼 표시하지 않음 (기술·파생 탭과 같은 기준) ──
def test_summary_and_engine_rows_hold_on_missing_data(root, monkeypatch):
    p, d = _panel(root, monkeypatch, _ind(atr=0.0, _atr_ready=False, _bars_1h=10, oi_change=0.0))
    d.deriv_ready = lambda s: {"fr": False, "ls": False, "oi": False}
    p._refresh_verdict()
    t = _texts(p._verdict_f)
    assert "OI(10분) 미수신·Player 판정 보류" in t and "  → OI 수신 후 판단" in t   # 기존 'OI(10분) +0.0%·세력 감지 없음'
    assert "데이터 부족 (1h 10봉)" in t and not any(x.startswith("RSI ") for x in t)   # 기존 'RSI 50·BPR …·EMA 혼조'
    assert "권장 레버리지 보류 — ATR 데이터 부족 (1h 10봉)" in t                     # 기존 '10배 이하 (ATR 0.0%)'
    assert t.count("예상폭 보류") == 2 and not any(x.startswith("예상폭 +") for x in t)
    d.deriv_ready = lambda s: {"fr": True, "ls": True, "oi": True}
    d.ind = _ind()
    p._refresh_verdict()
    t = _texts(p._verdict_f)
    assert "권장 레버리지 7배 이하 (ATR 5.3%)" in t and any(x.startswith("OI(10분) +1.0%") for x in t)
