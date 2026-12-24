"""
tests/middle/test_middle_final_fixes.py
중단 모듈 최종 점검 결함 F1·F3~F7 (2026-12-21)
 F1 하단 배정 종목은 거래량 100위 밖·선택 해제 뒤에도 STAGE2·3 갱신 · F3 Pending Listing은 엔진 거시 미적용
 F4 비교 문구의 반올림 값이 부등호와 어긋나지 않음 · F5 클릭 직후 3열 표시
 F6 STOP 전에 시작한 조회가 비운 캐시에 쓰지 않음·재START 첫 작업을 건너뛰지 않음 · F7 시세 WS 연결 준비 중 STOP
네트워크 없음.
"""
import re
import threading
import time
import tkinter as tk
import types

import pytest

import middle.data.data_manager as dm_mod
import middle.data.websocket_ticker as wst
import middle.widget.panel_col3 as col3
import middle.widget.shared_context as _ctx
from middle.col3_analysis_panels.comprehensive_analysis.technical_verdict import TechnicalVerdictPanel
from middle.data.data_manager import MiddleDataManager
from middle.models import OHLCVBar, SymbolTicker
from middle.widget.middle_panel import MiddlePanel
from tests.middle.test_deriv_tab import _dm, _texts, root  # noqa: F401 — 대역·fixture
from tests.middle.test_verdict_reaudit_fixes import ROW, _ind


def _tkr(s, vol=1e9):
    return SymbolTicker(s, 130.0, 1.0, 1.0, vol, 131.0, 99.0)


class _Market:
    """현재 시각 기준 마감 봉 — 봉 값은 시작 시각으로 정해짐."""
    def __init__(self):
        self.now, self.calls, self.hook = time.time() * 1000, [], None

    def fetch(self, sym, tf, limit=200):
        self.calls.append((sym, tf))
        if self.hook:
            self.hook(sym)
        ms = dm_mod._TF_MS[tf]
        end = int(self.now) // ms * ms
        out = []
        for i in range(limit - 1, 0, -1):
            t = end - i * ms
            p = 100.0 + (t // ms) % 17
            out.append(OHLCVBar(t, p, p + 2, p - 2, p + 1, 10.0 + (t // ms) % 5, 1000.0, t + ms - 1))
        return out


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(dm_mod.rate_gate, "remaining", lambda: 0.0)
    monkeypatch.setattr(dm_mod.rate_gate, "defer_if_over_soft_cap", lambda: None)
    dm, mk = MiddleDataManager(), _Market()
    monkeypatch.setattr(dm_mod, "time", types.SimpleNamespace(time=lambda: mk.now / 1000, sleep=time.sleep))
    dm._ohlcv_svc = mk
    ts = [_tkr(f"S{i:03d}USDT", 1e9 - i) for i in range(150)]
    dm._tickers, dm._sorted_tickers, dm._tkr_map = list(ts), list(ts), {t.symbol: t for t in ts}
    dm._vol_rank = {t.symbol: i + 1 for i, t in enumerate(ts)}
    dm._refresh_funding_window = lambda: None
    dm._get_funding = lambda s: types.SimpleNamespace(funding_rate=0.0001, funding_time=0)
    dm._ls_svc = types.SimpleNamespace(fetch=lambda s: types.SimpleNamespace(long_account_pct=55.0))
    dm._oi_svc = types.SimpleNamespace(fetch_changes=lambda s: (1.0, 2.0), status={})
    return dm, mk


FAR = "S130USDT"


# ── F1 ────────────────────────────────────────────────────────
def test_f1_assigned_far_symbol_keeps_updating(env):
    dm, mk = env
    dm.set_assigned_symbol(FAR)
    dm._refresh_topn_klines(100)
    dm._refresh_topn_scores(100)
    a = dm.get_last_close(FAR, "5m")
    assert a and dm.bars_ready(FAR) and dm.ind_ready(FAR)
    mk.now += 6 * 3_600_000                                   # 6시간 뒤 (선택 해제 상태)
    dm._refresh_topn_klines(100)
    assert mk.now - dm.get_last_close(FAR, "5m") < 300_000    # 수정 전: 6시간 전 봉 그대로
    assert dm.get_ind(FAR)["_data_ready"] and dm.get_ind(FAR)["atr_pct_5m"] > 0
    dm.set_assigned_symbol("")                                # 배정 해제 → 갱신 대상에서 빠지고 옛 지표는 미준비
    dm._refresh_topn_klines(100)
    assert not dm.bars_ready(FAR) and dm.get_ind(FAR)["_data_ready"] is False


def test_f1_no_duplicate_target_and_engine_symbol_excluded(env):
    dm, _ = env
    base = [t.symbol for t in dm._refresh_targets(100)]
    dm.set_assigned_symbol("S005USDT")                        # 100위 안 — 그대로
    assert [t.symbol for t in dm._refresh_targets(100)] == base
    dm.set_assigned_symbol(FAR)
    dm._last_detail_sym = FAR                                 # 선택 종목 = 배정 종목 → 1번만
    assert [t.symbol for t in dm._refresh_targets(100)] == base + [FAR]
    dm._last_detail_sym = "S140USDT"
    assert [t.symbol for t in dm._refresh_targets(100)] == base + ["S140USDT", FAR]
    dm._engine_sym = FAR                                      # 거래 활성화 → STAGE 대상 아님 (엔진 입력 불변)
    assert [t.symbol for t in dm._refresh_targets(100)] == base + ["S140USDT"]
    dm._engine_sym, dm._last_detail_sym = "", ""
    dm.stop_auto_refresh()
    assert dm._assigned_sym == FAR                            # STOP에도 배정은 남음


def test_f1_shared_symbol_reaches_manager(monkeypatch, root):
    m = _dm(monkeypatch, {})
    p = MiddlePanel.__new__(MiddlePanel)
    p._shared_sym, p._assigned_sym, p._app_state = tk.StringVar(root, ""), None, "RANKING"
    p._refresh_header = lambda: None
    p._shared_sym.trace_add("write", p._on_shared_sym_changed)
    monkeypatch.setattr(_ctx, "get_wide_spread", lambda s: None)
    monkeypatch.setattr(_ctx, "_bl_mgr", None)
    p._on_assign("AUSDT")                                     # 3열 Assign
    assert m._assigned_sym == "AUSDT"
    p._shared_sym.set("")                                     # 하단 [Clear]
    assert m._assigned_sym == "" and p._assigned_sym is None


# ── F3 ────────────────────────────────────────────────────────
def test_f3_pending_listing_has_no_engine_macro_gate():
    dm = MiddleDataManager()
    for mode in dm_mod.MODE_CONFIG:
        dm._sort_mode = mode
        assert dm._m4_use_macro() == dm_mod.StrategyLoader.load_or_default(mode).use_macro
    dm._sort_mode = "Pending Listing"
    assert dm._m4_use_macro() is False                        # 수정 전: 기본값 True → '롱 보류'·'거시차단'
    assert dm.engine_gates("AUSDT", "Pending Listing", {}) is None


# ── F4 ────────────────────────────────────────────────────────
def test_f4_digits_vs():
    from middle.analysis.number_text import digits_vs
    assert digits_vs(8.003, 8.0, digits=2) == 3 and digits_vs(8.2, 8.0, digits=2) == 2
    assert digits_vs(8.0, 8.0, digits=2) == 2 and digits_vs(1.8499, 1.85, 6.0, digits=2) == 4
    assert digits_vs(-0.0004, 0.0, digits=3) == 4 and digits_vs(35.04, 35.0, digits=0) == 2


_CMP = re.compile(r"([+-]?\d+(?:\.\d+)?)%?\s*\(?(?:롱|숏)?\s*([<>≤≥])\s*(\d+(?:\.\d+)?)")


def _contradictions(texts, must_hold=True):
    ops = {"<": lambda a, b: a < b, ">": lambda a, b: a > b, "≤": lambda a, b: a <= b, "≥": lambda a, b: a >= b}
    bad = []
    for t in texts:
        for a, op, b in _CMP.findall(t):
            want = "❌" not in t.split(f"{op}{b}")[-1][:4] if "5분 K" in t else True
            if ops[op](float(a), float(b)) != want:
                bad.append(t)
    return bad


def _verdict_panel(monkeypatch, root, mode, **kw):
    m = _dm(monkeypatch, {"AUSDT": _ind(**kw)})
    t = int(time.time() * 1000)
    m._ohlcv_cache["AUSDT"] = {"1m": [OHLCVBar(t - 60_000, 1, 1, 1, 1, 1, 1, t)]}
    for n, v in (("forecast_enabled", lambda: False), ("get_row", lambda s: ROW), ("get_listing_days", lambda s: 5),
                 ("_live_ranking", lambda: [ROW])):
        monkeypatch.setattr(col3, n, v)
    p = MiddlePanel.__new__(MiddlePanel)
    p._verdict_f = tk.Frame(root)
    p._sel_var, p._sort_mode, p._row_frames, p._nl_rows = tk.StringVar(root, "AUSDT"), mode, [], {"AUSDT": list(ROW)}
    p._get_sorted_ranking = lambda: []
    p._refresh_verdict()
    return m, _texts(p._verdict_f)


def _tfs(k5, d):
    up = {"k": 60.0, "d": 50.0, "dir": d, "k_series": [1]}
    return dict({k: dict(up) for k in ("tf1h", "tf4h", "tf1d")}, tf5={"k": k5, "d": k5, "dir": "↔", "k_series": [1]})


@pytest.mark.parametrize("mode,kw,want", [
    ("Sharp rise", dict(long_ratio=50.3, funding_rate=0.0), "SR 49.7%<50% & FR 미달"),
    ("Sharp decline", dict(long_ratio=49.7), "롱쏠림 49.7% < 50%"),
    ("Sharp decline", dict(long_ratio=60.0, funding_rate=-0.0004), "FR -0.0004% 음수"),
    ("Newly Listed", dict(vss=1.197, oi_change_1h=2.97), "VSS 1.197<1.2 & OI 1h +2.97%<3%"),
    ("4TF Optimization", _tfs(35.4, "▲"), "5분 K 35.4 (롱 ≤35) ❌"),
    ("4TF Optimization", _tfs(64.6, "▼"), "5분 K 64.6 (숏 ≥65) ❌"),
    ("4TF Optimization", _tfs(30.2, "▲"), "5분 K 30 (롱 ≤35) ✅"),
])
def test_f4_near_limit_texts(monkeypatch, root, mode, kw, want):
    _, t = _verdict_panel(monkeypatch, root, mode, **kw)
    assert any(want in x for x in t), t
    assert not _contradictions(t)


@pytest.mark.parametrize("width", [564, 318])
def test_f4_long_condition_line_wraps(monkeypatch, root, width):
    """소수 자리가 늘어난 4TF 기본 조건 줄이 오른쪽에서 잘리지 않음 (실제 앱 3열 564px·최소 318px)."""
    root.geometry(f"{width}x700+20+20")
    root.deiconify()
    _, t = _verdict_panel(monkeypatch, root, "4TF Optimization", atr=1.8499, atr_pct=1.8499, **_tfs(64.96, "▼"))
    f = root.winfo_children()[-1]
    f.pack(fill="both", expand=True)
    for _ in range(5):
        root.update()
        time.sleep(0.02)
    lab = [w for w in f.winfo_children() if isinstance(w, tk.Label) and "기본 조건" in w.cget("text")]
    assert len(lab) == 1 and "ATR 1.8499% (1.8500~6.0)" in lab[0].cget("text")
    assert lab[0].winfo_reqwidth() <= lab[0].winfo_width() + 1 and lab[0].winfo_height() >= lab[0].winfo_reqheight()


def test_f4_sweep_all_modes_no_contradiction(monkeypatch, root):
    """기준 바로 옆 값 전부 — 화면의 'a < b' 문구가 실제로 성립."""
    m = _dm(monkeypatch, {})
    n = 0
    for mode in dm_mod.MODE_CONFIG:
        lo, hi = m.engine_atr_band(mode)
        for e in (-0.004, -0.0004, 0.0004, 0.004, 0.04):
            for base in (lo, hi):
                _, t = _verdict_panel(monkeypatch, root, mode, atr=base + e, atr_pct=base + e, long_ratio=50.0 + e * 10,
                                      funding_rate=-abs(e) / 10, vss=1.2 - abs(e), oi_change_1h=3.0 - abs(e), **_tfs(35.0 + e, "▲"))
                assert not _contradictions(t), t
                n += len(_CMP.findall(" ".join(t)))
    assert n > 50


@pytest.mark.parametrize("rsi15,want", [(49.97, "15m RSI 49.97 < 50 (G2)"), (42.31, "15m RSI 42.3 < 50 (G2)")])
def test_f4_engine_gate_reason(monkeypatch, rsi15, want):
    m = _dm(monkeypatch, {"AUSDT": _ind()})
    m._ohlcv_cache["AUSDT"] = {"15m": [OHLCVBar(i, 1, 1, 1, 1, 1, 1, i) for i in range(30)]}
    monkeypatch.setattr(dm_mod, "calc_rsi_series", lambda c, period: [rsi15])
    mode = "24h Ticker"
    lo, hi = m.engine_atr_band(mode)
    ind = dict(_ind(), atr_pct=(lo + hi) / 2, e5=2.0, e50=1.0)
    assert m.engine_gates("AUSDT", mode, ind)["long"] == want
    ind["atr_pct"] = hi + 0.003
    r = m.engine_gates("AUSDT", mode, ind)["long"]
    assert r == f"ATR {hi + 0.003:.3f}% > {hi:.3f}% (G4)"      # 판정은 그대로, 글자만


@pytest.mark.parametrize("rsi,bpr,align", [(55.0, 0.654, "혼조"), (55.0, 0.346, "혼조"), (70.04, 0.5, "정배열"), (29.96, 0.5, "혼조")])
def test_f4_summary_uses_tech_tab_values(rsi, bpr, align):
    s = TechnicalVerdictPanel.analyze(rsi, bpr, align).suffix  # 기술 분석 탭: 0.65·0.35 (Balanced) · 70.0·30.0 (Neutral)
    assert s == ("→ 상승 구조" if align == "정배열" else "→ 방향 미결정")
    assert "매수 압박" in TechnicalVerdictPanel.analyze(55.0, 0.656, "혼조").suffix
    assert "과매수" in TechnicalVerdictPanel.analyze(70.06, 0.5, "정배열").suffix


# ── F5 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("state,drawn", [("ANALYSIS", 1), ("RANKING", 0)])
def test_f5_click_draws_col3_immediately(state, drawn):
    p, seen = MiddlePanel.__new__(MiddlePanel), []
    p._app_state, p._cur_chart_tab, p._cur_mid_tab = state, "chart", "verdict"
    p._refresh_header = p._refresh_tf_buttons = p._refresh_chart = lambda: None
    p._refresh_verdict = lambda: seen.append("v")
    p.after = lambda ms, fn: seen.append("col2")
    p._do_refresh_immediate()
    assert seen.count("v") == drawn and "col2" in seen
    p._refresh_verdict = lambda: 1 / 0                        # 3열 오류가 2열을 막지 않음
    seen.clear()
    p._do_refresh_immediate()
    assert seen == ["col2"]


# ── F6 ────────────────────────────────────────────────────────
def _empty(dm):
    return not (dm._ind_cache or dm._ohlcv_cache or dm._deriv_cache or dm._tickers or dm._forecast or dm._spread_hist)


def test_f6_stage3_result_after_stop_is_dropped(env):
    dm, mk = env
    mk.hook = lambda s: dm.stop_auto_refresh() if len(mk.calls) == 40 else None
    dm._refresh_topn_klines(100)
    assert _empty(dm) and dm._stage3_done is False            # 수정 전: 옛 봉 저장·첫 완료 표시
    assert len(mk.calls) < 40 + 7 * (dm_mod._STAGE3_WORKERS + 1)   # 남은 종목은 조회하지 않음 (진행 중이던 종목만)


def test_f6_stage2_detail_ticker_spread_forecast_after_stop(env, monkeypatch):
    dm, mk = env
    stop = dm.stop_auto_refresh
    n = []
    dm._ls_svc = types.SimpleNamespace(fetch=lambda s: n.append(s) or (stop() if len(n) == 5 else None)
                                       or types.SimpleNamespace(long_account_pct=55.0))
    dm._refresh_topn_scores(100)
    assert _empty(dm) and len(n) <= 5 + dm_mod._STAGE2_WORKERS
    n.extend([0] * 100)
    mk.hook = lambda s: stop() if mk.calls[-1][1] == "5m" else None
    dm._refresh_detail(FAR)
    assert _empty(dm)
    mk.hook = None
    dm._tkr_svc = types.SimpleNamespace(fetch_all=lambda: stop() or [_tkr("AUSDT")])
    dm._refresh_tickers()
    assert _empty(dm) and dm._tickers_full_loaded is False
    dm._client = types.SimpleNamespace(_get_trading_symbols=lambda: stop(),
                                       fetch_all_book_tickers=lambda: stop() or [{"symbol": "AUSDT", "bidPrice": 1, "askPrice": 1.1}])
    dm._on_ws_ticker_update([_tkr("AUSDT")])
    dm._refresh_spreads()
    assert _empty(dm)
    dm._oi_svc.fetch_series = lambda *a: stop() or {}
    monkeypatch.setattr(dm_mod, "compute_features", lambda b, o: None)
    assert dm._forecast_one("AUSDT", True) is None and _empty(dm)


def test_f6_without_stop_results_are_kept(env):
    dm, _ = env
    dm._refresh_detail(FAR)                                   # 정상 경로 — STOP이 없으면 그대로 저장
    assert dm.get_ind(FAR)["_data_ready"] and FAR in dm._deriv_cache and dm.get_last_close(FAR, "1m")


def test_f6_detail_started_after_stop_is_kept_across_start(env):
    """STOP 상태에서 시작한 상세 갱신은 START 전후로 버리지 않음 (버리는 기준은 캐시를 비우는 STOP뿐)."""
    dm, mk = env
    dm.stop_auto_refresh()
    def bump(s):
        dm._loop_gen += 1
    mk.hook = bump
    dm._refresh_detail(FAR)
    assert dm.get_last_close(FAR, "1m")


def test_f6_restart_does_not_skip_first_job():
    dm, gate, seen = MiddleDataManager(), threading.Event(), []
    dm._start_job("stage3", lambda: seen.append("old") or gate.wait(5))
    for _ in range(200):
        if seen:
            break
        time.sleep(0.01)
    dm.stop_auto_refresh()
    hold = threading.Event()
    dm._start_job("stage3", lambda: seen.append("new") or hold.wait(5))   # 수정 전: 이전 작업 때문에 건너뜀
    for _ in range(200):
        if len(seen) == 2:
            break
        time.sleep(0.01)
    assert seen == ["old", "new"]
    gate.set()                                                # 이전 작업이 끝나도 새 작업의 실행 표시는 남음
    time.sleep(0.1)
    dm._start_job("stage3", lambda: seen.append("dup"))
    time.sleep(0.05)
    assert seen == ["old", "new"] and "stage3" in dm._jobs_running
    hold.set()


def test_f6_stop_during_first_load_starts_no_jobs():
    dm, jobs = MiddleDataManager(), []
    dm._running, dm._loop_gen = True, 1
    dm._refresh_tickers = lambda: setattr(dm, "_running", False)
    dm._fetch_onboard_map = lambda: None
    dm._start_job = lambda *a: jobs.append(a[0])
    dm._refresh_spreads = lambda *a: jobs.append("spread")   # 루프가 시작 회차를 넘김 (G5)
    dm._auto_refresh_loop(1)
    assert jobs == []


# ── F7 ────────────────────────────────────────────────────────
def test_f7_ticker_ws_opened_after_stop_is_closed():
    ws, closed = wst.WebSocketTicker(on_update=lambda t: None), []
    conn = types.SimpleNamespace(close=lambda: closed.append(1))
    ws._running = True
    ws._on_open(conn)
    assert ws.is_connected and not closed
    ws.stop()
    ws._on_open(conn)                                         # stop() 뒤에 열린 연결
    assert closed == [1] and not ws.is_connected
