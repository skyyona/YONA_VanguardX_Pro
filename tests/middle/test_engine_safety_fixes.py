"""
tests/middle/test_engine_safety_fixes.py
중단 모듈 전체 점검(2026-12-03) 결함 1~6 수정 (2026-12-04 사용자 결정) — 네트워크 없음.
 1 거래 중·포지션 보유 중 3열 '✓ Assigned' 해제 차단 (엔진만 계속 도는 상태 방지)
 2 펀딩비·OI 조회 실패 → 그 값을 쓰는 G8 금지 항목만 진입 보류
 3 상장일 조회 실패 → 60초마다 재조회, 확인 전 common_new 진입 보류
 4 STOP 후 5초 안 재START → 갱신 루프 1개
 5 1열: 긴 목록을 내린 뒤 짧은 목록으로 바뀌어도 행이 보임
 6 1열: STOP·빈 목록 재생성 때 Time Fix 해제
"""
import threading
import time
import tkinter as tk
import types

import pytest

import bottom_engine.widget.bottom_panel as bp
import middle.data.data_manager as dm_mod
from bottom_engine.models import PositionSide, ProhibitionFlags
from bottom_engine.prohibition_settings.prohibition_filter import ProhibitionFilter
from middle.data.data_manager import MiddleDataManager
from middle.widget.middle_panel import MiddlePanel
from tests.middle.test_deriv_fetch_fail import _fr, _ls, env  # noqa: F401 — 상세 갱신 대역 (fixture)

_L, _S = PositionSide.LONG, PositionSide.SHORT


@pytest.fixture()
def root():
    r = tk.Tk()
    yield r
    r.destroy()


def _flags(**on):
    return ProhibitionFlags(**{**{f: False for f in ProhibitionFlags().to_dict()}, **on})


# ── 1 ─────────────────────────────────────────────────────────
class _Reached(Exception):
    """차단되지 않고 '미배치' 초기화까지 진행됨."""


@pytest.mark.parametrize("active,running,pos,blocked", [
    (True, True, False, True), (False, True, False, True), (True, True, True, True),
    (False, False, True, True), (False, False, False, False)])
def test_1_unassign_blocked_while_trading_or_position(root, monkeypatch, active, running, pos, blocked):
    warned = []
    monkeypatch.setattr("tkinter.messagebox.showwarning", lambda t, m: warned.append((t, m)))
    var = tk.StringVar(root, "AUSDT")
    m = MiddlePanel.__new__(MiddlePanel)
    m._shared_sym, m._assigned_sym, m._refresh_header = var, "AUSDT", lambda: None
    b = bp.BottomModuleMockup.__new__(bp.BottomModuleMockup)
    b._shared_sym, b._reverting_sym, b._trading_active = var, False, active
    b._engine = types.SimpleNamespace(get_state=lambda: types.SimpleNamespace(symbol="AUSDT", running=running),
                                      has_open_positions=lambda: pos)
    reached = []

    class _Lbl:
        def configure(self, **k):
            reached.append(k.get("text"))
            raise _Reached
    b._sym_lbl = _Lbl()
    root.report_callback_exception = lambda *a: None
    var.trace_add("write", m._on_shared_sym_changed)      # 앱과 같은 등록 순서 (중단 → 하단)
    var.trace_add("write", b._on_symbol_received)
    try:
        m._on_assign("AUSDT")                             # '✓ Assigned' 재클릭
    except (_Reached, tk.TclError):
        pass
    if blocked:
        assert var.get() == m._assigned_sym == "AUSDT" and reached == []
        assert warned[0][0] == ("포지션 보유 중" if pos else "거래 활성화 중")
    else:
        assert var.get() == "" and reached == ["— 미배치 —"] and warned == []


# ── 2 ─────────────────────────────────────────────────────────
def test_2_failed_funding_or_oi_holds_only_items_using_it(env):
    dm, now, feed = env
    dm._oi_svc = types.SimpleNamespace(fetch_changes=lambda s: (0.0, 0.0), status={})

    def _refresh(fr, ok):
        feed.update(ls=_ls(50.0), fr=fr)
        dm._oi_svc.status["AUSDT"] = (now[0], ok)
        dm._refresh_detail("AUSDT")
        return dm._ind_cache["AUSDT"]

    def _blk(ind, side, **on):
        r = ProhibitionFilter.check(_flags(**on), side, ind, sl_used=0.1)
        return r.reason.split(" — ")[0] if r.blocked else None

    ind = _refresh(_fr(0.0), True)
    assert ind["_g8_missing"] == ()
    for side in (_L, _S):
        assert _blk(ind, side, common_liq=True, common_fr=True, long_fomo=True, short_accum=True) is None
    ind = _refresh(None, True)                                              # 펀딩비 실패
    assert ind["_g8_missing"] == ("fr",) and ind["funding_rate"] == 0.0
    assert {_blk(ind, s, common_fr=True) for s in (_L, _S)} == {"펀딩비 조회 실패"}   # 수정 전: 통과
    assert {_blk(ind, s, common_liq=True) for s in (_L, _S)} == {"펀딩비 조회 실패"}
    assert _blk(ind, _L, long_fomo=True) == "펀딩비 조회 실패" and _blk(ind, _S, long_fomo=True) is None
    assert _blk(ind, _L, common_hunter=True) is None and _blk(ind, _S, short_accum=True) is None   # 펀딩비 안 쓰는 항목
    ind = _refresh(_fr(0.0), False)                                         # OI 실패
    assert ind["_g8_missing"] == ("oi",) and ind["oi_change"] == 0.0
    assert _blk(ind, _S, short_accum=True) == "OI 조회 실패" and _blk(ind, _L, short_accum=True) is None   # 수정 전: 통과
    assert _blk(ind, _S, common_fr=True, common_liq=True) is None
    # WS 봉 마감 재계산도 실패 상태 유지 (그 사이 다른 조회가 성공해도 이 값은 실패한 값)
    dm._oi_svc.status["AUSDT"] = (now[0], True)
    dm._compute_detail("AUSDT", dict(dm._ohlcv_cache["AUSDT"]), *dm._deriv_cache["AUSDT"])
    assert dm._ind_cache["AUSDT"]["_g8_missing"] == ("oi",)
    assert _refresh(_fr(0.0), True)["_g8_missing"] == ()                    # 다음 갱신 성공 → 해제


def test_2_backtest_input_without_keys_not_held():
    ind = {"funding_rate": 0.0, "_player_keys": [], "liq_long_pct": -5.0, "liq_short_pct": 5.0}
    for side in (_L, _S):
        assert not ProhibitionFilter.check(ProhibitionFlags(**{k: True for k in ProhibitionFlags().to_dict()}), side, ind).blocked


# ── 3·4 ───────────────────────────────────────────────────────
def _loop_dm(monkeypatch):
    dm = MiddleDataManager()
    dm._refresh_tickers = lambda: None
    dm._refresh_spreads = lambda *a: None   # 루프가 시작 회차를 넘김 (G5)
    dm._start_job = lambda *a: None
    dm.request_selected = lambda s: None
    monkeypatch.setattr(dm_mod.rate_gate, "remaining", lambda: 0.0)
    ws = lambda *a, **k: types.SimpleNamespace(start=lambda *a: None, stop=lambda: None, has_received_data=True, last_error="")
    monkeypatch.setattr(dm_mod, "WebSocketTicker", ws)
    monkeypatch.setattr(dm_mod, "WebSocketKlines", ws)
    return dm


def test_3_listing_date_retry_and_hold(monkeypatch):
    dm = _loop_dm(monkeypatch)
    old = int(time.time() * 1000) - 400 * 86_400_000
    calls, slept = [], [0]

    def _info():
        calls.append(slept[0])
        return None if len(calls) < 3 else {"symbols": [{"symbol": "AUSDT", "onboardDate": old}]}
    dm._client = types.SimpleNamespace(fetch_exchange_info=_info)
    dm._ind_cache["AUSDT"] = {"_player_keys": []}
    chk = lambda: ProhibitionFilter.check(_flags(common_new=True), _L, dm.get_ind("AUSDT"),
                                          days_listed=dm.get_ind("AUSDT")["_days_listed"])
    assert chk().blocked and "상장일 미확인" in chk().reason                 # 수정 전: 9999일로 통과
    assert not ProhibitionFilter.check(_flags(common_fr=True), _L, dm.get_ind("AUSDT")).blocked

    class _Inline:                                                          # 재조회 스레드를 바로 실행
        def __init__(self, target, daemon=None, args=()):
            self.start = lambda: target(*args)

    def _sleep(sec):
        slept[0] += sec
        if slept[0] > 400:
            dm._running = False
    monkeypatch.setattr(dm_mod, "threading", types.SimpleNamespace(Thread=_Inline))
    monkeypatch.setattr(dm_mod, "time", types.SimpleNamespace(time=time.time, sleep=_sleep))
    dm._running = True
    dm._auto_refresh_loop()
    assert calls == [0, 60, 120]                                            # 성공하면 더 조회하지 않음 (수정 전: [0] 뒤 3600초)
    assert not chk().blocked


def test_4_quick_restart_leaves_one_loop(monkeypatch):
    monkeypatch.setattr(dm_mod, "_LOOP_BASE", 0.3)
    dm = _loop_dm(monkeypatch)
    dm._fetch_onboard_map = lambda: None
    dm._onboard_ok, dm._forecast_due = True, lambda ms: False
    before = set(threading.enumerate())
    alive = lambda: len([t for t in threading.enumerate() if t not in before and t.is_alive()])
    dm.start_auto_refresh()
    time.sleep(0.1)
    dm.stop_auto_refresh()
    dm.start_auto_refresh()
    time.sleep(0.8)
    assert alive() == 1                                                     # 수정 전: 2
    dm.stop_auto_refresh()
    time.sleep(0.6)
    assert alive() == 0


# ── 5·6 ───────────────────────────────────────────────────────
def test_5_short_list_visible_after_scrolling_long_list(root):
    root.geometry("400x300+0+0")
    p = MiddlePanel.__new__(MiddlePanel)
    p._row_frames, p._sort_mode, p._app_state = [], "24h Ticker", "IDLE"
    for k in ("_special", "_cum_labels", "_cum_shown", "_change_labels", "_phase_labels", "_m4_labels",
              "_rank_labels", "_nl_rows"):
        setattr(p, k, {})
    cv = p._rank_cv = tk.Canvas(root, highlightthickness=0, yscrollincrement=38)
    cv.pack(fill="both", expand=True)
    p._inner = tk.Frame(cv)
    p._inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
    cv.create_window((0, 0), window=p._inner, anchor="nw", width=400)
    n, rows = [100], []

    def _build(data=None):
        rows.clear()
        for _ in range(n[0]):
            f = tk.Frame(p._inner, height=38, width=400)
            f.pack(fill="x")
            rows.append(f)
    p._build_ranking_rows = _build
    p._destroy_old_rows = lambda old: [w.destroy() for w in old]
    p.after = root.after

    def _pump(sec=0.4):
        end = time.time() + sec
        while time.time() < end:
            root.update()
            time.sleep(0.01)
    top = lambda: cv.winfo_rooty()
    visible = lambda: sum(1 for f in rows if f.winfo_viewable() and top() - 38 < f.winfo_rooty() < top() + cv.winfo_height())
    for seq in ((12,), (0, 12)):                   # 긴 목록 → 짧은 목록 · 긴 목록 → 빈 목록 → 짧은 목록
        for n[0] in (100, *seq):
            p._rebuild_ranking_rows()
            _pump()
            if n[0] == 100:
                cv.yview_moveto(0.5)
                _pump(0.2)
        assert visible() > 0, seq                  # 수정 전: 12행인데 0행 보임


def test_6_time_fix_released_on_stop_and_empty_list_rebuild(monkeypatch):
    import middle.widget.middle_panel as mp
    monkeypatch.setattr(mp, "_data_mgr", None)
    log = []
    p = MiddlePanel.__new__(MiddlePanel)
    p._timer_lbl = p._timefix_btn = p._clear_btn = None
    p._tick_after_id, p._data_ready_after_ids = None, {}
    for k in ("_stop_chart_timer", "_stop_analysis_timer", "_cancel_pending_refresh", "_clear_analysis_panels"):
        setattr(p, k, lambda: None)
    p._set_header_message = lambda m: None
    p._rebuild_ranking_rows = lambda: log.append(p._time_fixed)
    p.after = lambda ms, fn: fn()

    def _fix():
        p._time_fixed, p._timer_running, p._time_fix_prices, p._elapsed_sec = True, True, {"AUSDT": 1.0}, 5
    _fix()
    p.on_app_stop()
    assert log == [False] and p._time_fix_prices == {} and p._timer_running is False    # 수정 전: 고정·타이머 유지
    _fix()
    p._app_state, p._analysis_mode, p._sort_mode, p._row_frames = "RANKING", False, "Sharp rise", []
    p._soft_update_ranking()
    assert log == [False, False]                                            # 빈 목록에서 누른 고정 해제 후 재생성
    _fix()
    p._row_frames = [(None, "AUSDT")]
    p._do_soft_ranking_update = lambda: log.append("soft")
    p._soft_update_ranking()
    assert log[-1] == "soft" and p._time_fixed is True                      # 목록이 있으면 고정 유지
