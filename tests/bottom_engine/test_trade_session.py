"""
tests/bottom_engine/test_trade_session.py
하단 재배치 2안 (2027-01-01) — 거래 팝업 세션·일시정지·청산 단일 창구·상단 STOP(c①)·forced liquidation(c②)·
앱 종료 시 하단 WebSocket 닫기(c③)·블랙리스트 차단 사유 표시(c④)·거래 내역 기록·차트 표시·X1 KD 익절 직전 K.

엔진·실시간 봉은 테스트 대역(주문·네트워크 없음). 화면은 실제 BottomModuleMockup.
"""
import time
import tkinter as tk
import types

import pytest

import bottom_engine.engine_core.trading_engine as te
import bottom_engine.trade_popup.trade_popup_mixin as tpm
import bottom_engine.trade_popup.live_chart_feed as lcf
import bottom_engine.widget.bottom_panel as bp
from bottom_engine.models import Position, PositionSide, PositionState, StrategyParams

SYM = "TESTUSDT"


# ── 테스트 대역 ───────────────────────────────────────────────────
class FakeEngine:
    def __init__(self):
        self.state = te.EngineState()
        self.calls: list = []
        self.close_result = "성공"
        self.close_delay = 0.0
        self.start_ok = True
        self.is_live = True
        self._client = types.SimpleNamespace(get_price_precision=lambda s: 0.0000001,
                                             get_account_balance=lambda: 100.0)

    def start(self):
        self.calls.append("start")
        if self.start_ok:
            self.state.running = True
            self.state.last_balance = 100.0
        else:
            self.state.error_msg = "잔고 없음 — USDT 입금 후 거래 가능"
        return self.start_ok

    def stop(self):
        self.calls.append("stop")
        self.state.running = False

    def get_state(self):
        return self.state

    def has_open_positions(self):
        return any(p is not None and p.state == PositionState.OPEN for p in (self.state.long_pos, self.state.short_pos))

    def force_close_all(self):
        self.calls.append("force_close_all")
        time.sleep(self.close_delay)
        res = {"long": "없음", "short": "없음"}
        for side in ("long", "short"):
            p = getattr(self.state, f"{side}_pos")
            if p is not None and p.state == PositionState.OPEN:
                res[side] = self.close_result
                if self.close_result == "성공":
                    p.state, p.exit_price, p.exit_reason, p.exit_time = PositionState.CLOSED, p.entry_price, "FORCE", time.time()
        return res

    def configure(self, params, symbol):
        self.calls.append(("configure", symbol))
        self.state.symbol = symbol

    def update_params(self, params):
        self.calls.append("update_params")

    def get_mmr_cached(self, s):
        return 0.004

    def get_mmr(self, s):
        return 0.004


class FakeFeed:
    made: list = []

    def __init__(self, symbol, tick_size_fn=None):
        self.symbol = symbol
        self.tick_size = tick_size_fn(symbol) if tick_size_fn else 0.0
        self.started = self.stopped = False
        self.data = {tf: [] for tf in lcf.TFS}
        FakeFeed.made.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def bars(self, tf):
        return [dict(b) for b in self.data[tf]]

    def status(self):
        return "live"


def _pos(side, state=PositionState.OPEN, entry=100.0, sl=97.0, et=None, **kw):
    return Position(symbol=SYM, side=PositionSide.LONG if side == "long" else PositionSide.SHORT, state=state,
                    entry_price=entry, quantity=1.0, current_sl=sl, entry_time=et or time.time(), **kw)


def _pump(root, cond, timeout=3.0):
    """앱처럼 Tk 메인 루프를 돌리며 cond()가 참이 될 때까지 대기 (작업 스레드의 after(0, …) 전달은 메인 루프 필요)."""
    end = time.time() + timeout

    def _check():
        if cond() or time.time() >= end:
            root.quit()
        else:
            root.after(10, _check)
    root.after(10, _check)
    root.mainloop()
    return cond()


@pytest.fixture
def env(monkeypatch, tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    root.geometry("1500x480+10+10")
    monkeypatch.setattr(bp, "_TRADE_HISTORY_PATH", tmp_path / "trade_history.json")
    monkeypatch.setattr(tpm, "LiveChartFeed", FakeFeed)
    FakeFeed.made = []
    warns: list = []
    monkeypatch.setattr("tkinter.messagebox.showwarning", lambda *a, **k: warns.append(a))
    shared = tk.StringVar(root, "")
    b = bp.BottomModuleMockup(root, shared_sym=shared)
    b.pack(fill="both", expand=True)
    eng = FakeEngine()
    b._engine = eng
    root.update()
    e = types.SimpleNamespace(root=root, b=b, eng=eng, shared=shared, warns=warns)
    yield e
    b._pnl_running = b._center_running = b._tf_ticking = False
    try:
        root.destroy()
    except tk.TclError:
        pass


def _start(e):
    e.b._strategy_ready = True
    e.b._applied_params = {"funds": 100, "leverage": 10, "sl": 2.0, "trail": 1.0, "use_macro": False}
    e.b._applied_sort_mode = "24h Ticker"
    e.shared.set(SYM)
    e.eng.state.symbol = SYM
    e.b._toggle_trading()
    e.root.update()


def _btn_on(btn):
    return str(btn["state"]) == "normal"


# ── 1열 · 거래 활성화 · 팝업 ✕ ─────────────────────────────────────
def test_strategy_panel_in_col1_follows_symbol(env):
    b = env.b
    assert b._strategy_panel_sym == "" and b._strat_host.winfo_children()
    env.shared.set(SYM)
    env.root.update()
    assert b._strategy_panel_sym == SYM
    assert any(isinstance(w, tk.Frame) for w in b._strat_host.winfo_children())
    env.shared.set("")
    env.root.update()
    assert b._strategy_panel_sym == ""


def test_activate_opens_popup_locks_main_and_ignores_close(env):
    _start(env)
    b, win = env.b, env.b._trade_popup
    assert win is not None and b._trading_active and not b._paused
    assert env.eng.calls == ["start"] and FakeFeed.made[0].started and FakeFeed.made[0].symbol == SYM
    assert str(b._trade_btn["state"]) == "disabled" and str(b._clear_btn["state"]) == "disabled"
    win.tk.call(win.protocol("WM_DELETE_WINDOW"))             # ✕ · Alt+F4
    env.root.update()
    assert b._trade_popup is win and win.winfo_exists()
    assert _btn_on(b._tp["close_btn"]) and not _btn_on(b._tp["resume_btn"]) and _btn_on(b._tp["stop_btn"])


def test_activate_start_fail_no_session(env):
    env.eng.start_ok = False
    _start(env)
    assert env.b._trade_popup is None and not env.b._trading_active and env.warns[0][0] == "거래 시작 불가"


# ── 포지션 정리 → 일시정지 → 거래 재실행 ───────────────────────────
def test_close_positions_pauses_then_resume(env):
    _start(env)
    b, eng = env.b, env.eng
    eng.state.long_pos = _pos("long")
    b._close_positions_and_pause()
    assert _pump(env.root, lambda: b._paused)
    assert eng.calls.count("force_close_all") == 1 and eng.calls[-1] == "stop"
    assert b._trade_popup is not None and env.shared.get() == SYM
    assert not _btn_on(b._tp["close_btn"]) and _btn_on(b._tp["resume_btn"])
    b._resume_trading()
    assert not b._paused and eng.calls.count("start") == 2 and _btn_on(b._tp["close_btn"])


def test_close_without_position_pauses_immediately(env):
    _start(env)
    env.b._close_positions_and_pause()
    assert env.b._paused and "force_close_all" not in env.eng.calls


def test_close_fail_keeps_running(env):
    _start(env)
    b, eng = env.b, env.eng
    eng.state.long_pos = _pos("long")
    eng.close_result = "실패"
    b._close_positions_and_pause()
    assert _pump(env.root, lambda: not b._closing and "force_close_all" in eng.calls)
    env.root.update()
    assert not b._paused and "stop" not in eng.calls and "실패" in b._tp["msg_lbl"]["text"]


def test_resume_fail_stays_paused(env):
    _start(env)
    env.b._close_positions_and_pause()
    env.eng.start_ok = False
    env.b._resume_trading()
    assert env.b._paused and "재실행 불가" in env.b._tp["msg_lbl"]["text"]


# ── 일시정지 중: 심볼·Clear 막음, 전략 확정 허용 / 가동 중: 확정·Funds·SL 잠금 ──
def test_pause_blocks_symbol_and_clear_allows_confirm(env, monkeypatch):
    _start(env)
    b = env.b
    b._close_positions_and_pause()
    env.shared.set("OTHERUSDT")
    assert env.shared.get() == SYM and env.warns[-1][0] == "거래 활성화 중"
    b._clear_symbol()
    assert env.shared.get() == SYM
    monkeypatch.setattr(bp, "StrategyLoader", types.SimpleNamespace(
        load=lambda m: None, save_from_applied=lambda ap, m: StrategyParams(sort_mode=m)))
    b._confirm_strategy("Sharp rise")
    assert ("configure", SYM) in env.eng.calls and b._applied_sort_mode == "Sharp rise"
    assert str(b._trade_btn["state"]) == "disabled"               # 헤더 버튼은 세션 중 그대로
    b._resume_trading()
    assert not b._paused and env.eng.calls[-1] == "start"


def test_live_locks_confirm(env):
    _start(env)
    n = len(env.eng.calls)
    env.b._confirm_strategy("Sharp rise")
    assert env.warns[-1][0] == "거래 가동 중" and len(env.eng.calls) == n and env.b._applied_sort_mode == "24h Ticker"


def test_live_locks_funds_and_sl_apply(env):
    _start(env)
    b = env.b
    for opener in (b._open_funds_lev_window, b._open_sl_trail_window):
        before = [w for w in b.winfo_children() if isinstance(w, tk.Toplevel)]
        opener()
        win = [w for w in b.winfo_children() if isinstance(w, tk.Toplevel) and w not in before][0]
        apply_btn = [w for w in win.winfo_children() if isinstance(w, tk.Button) and "적 용" in w["text"]][0]
        apply_btn.invoke()
        assert env.warns[-1][0] == "거래 가동 중" and win.winfo_exists() and "update_params" not in env.eng.calls
        win.grab_release()
        win.destroy()


# ── 거래 정지 ───────────────────────────────────────────────────
def test_stop_trading_closes_then_clears(env):
    _start(env)
    b, eng = env.b, env.eng
    eng.state.short_pos = _pos("short", sl=103.0)
    feed = FakeFeed.made[0]
    b._stop_trading()
    assert _pump(env.root, lambda: b._trade_popup is None)
    assert eng.calls.count("force_close_all") == 1 and "stop" in eng.calls
    assert not b._trading_active and env.shared.get() == "" and feed.stopped
    assert b._trade_btn["text"].strip() == "거래 활성화" and b._strategy_panel_sym == ""
    assert len(b._short_trade_history) == 1 and b._short_trade_history[0]["reason"] == "FORCE"   # 정지 직전 기록


def test_stop_trading_fail_keeps_popup(env):
    _start(env)
    env.eng.state.long_pos = _pos("long")
    env.eng.close_result = "실패"
    env.b._stop_trading()
    assert _pump(env.root, lambda: not env.b._closing and "force_close_all" in env.eng.calls)
    env.root.update()
    assert env.b._trade_popup is not None and env.b._trading_active and env.shared.get() == SYM


# ── c① 상단 STOP · 청산 중복 방지 ─────────────────────────────────
def _header_stop(e, fails):
    """main.on_stop과 같은 흐름 — 포지션 있으면 청산 후 전체 정지, 없으면 바로 전체 정지(bottom.on_app_stop)."""
    if e.eng.has_open_positions():
        e.b.force_stop_with_liquidation(on_success=e.b.on_app_stop, on_fail=lambda r: fails.append(r))
    else:
        e.b.on_app_stop()


def test_header_stop_during_popup_close_sends_one_order(env):
    _start(env)
    b, eng = env.b, env.eng
    eng.state.long_pos = _pos("long")
    eng.close_delay = 0.3
    b._close_positions_and_pause()                              # 팝업 [포지션 정리] 진행 중
    fails: list = []
    _header_stop(env, fails)                                    # 이어서 상단 [STOP]
    assert _pump(env.root, lambda: b._trade_popup is None)
    assert eng.calls.count("force_close_all") == 1 and fails == []
    assert not b._trading_active and env.shared.get() == ""
    assert len(b._long_trade_history) == 1 and b._long_trade_history[0]["reason"] == "FORCE"


def test_header_stop_when_paused_or_running_without_position(env):
    _start(env)
    env.b._close_positions_and_pause()
    _header_stop(env, [])
    assert env.b._trade_popup is None and env.shared.get() == "" and not env.b._trading_active
    _start(env)
    _header_stop(env, [])
    assert env.b._trade_popup is None and env.shared.get() == "" and env.eng.calls[-1] == "stop"


def test_header_stop_fail_keeps_session(env):
    _start(env)
    env.eng.state.long_pos = _pos("long")
    env.eng.close_result = "실패"
    fails: list = []
    _header_stop(env, fails)
    assert _pump(env.root, lambda: fails)
    assert env.b._trade_popup is not None and env.b._trading_active and "stop" not in env.eng.calls


# ── c② 상단 forced liquidation ──────────────────────────────────
def test_forced_liquidation_acts_like_close_positions(env):
    b, eng = env.b, env.eng
    b.force_close_all_positions()                               # 세션 없음 → 아무것도 안 함
    assert eng.calls == []
    _start(env)
    eng.state.long_pos = _pos("long")
    b.force_close_all_positions()
    assert _pump(env.root, lambda: b._paused)
    assert eng.calls.count("force_close_all") == 1 and b._trade_popup is not None and env.shared.get() == SYM
    n = len(eng.calls)
    b.force_close_all_positions()                               # 일시정지 중 → 아무것도 안 함
    assert len(eng.calls) == n


# ── c③ 팝업·앱 종료 시 하단 WebSocket 닫기 ─────────────────────────
def test_app_close_stops_bottom_feed(env):
    _start(env)
    feed = FakeFeed.made[0]
    env.root.destroy()
    assert feed.stopped


# ── c④ 블랙리스트 차단 사유 팝업 표시 ─────────────────────────────
def test_blacklist_reason_shown_in_popup(env):
    _start(env)
    env.eng.state.last_blocked_reason = f"{SYM} 블랙리스트 등록 — 신규 진입 차단 (보유 포지션은 유지)"
    env.b._trade_popup_refresh()
    assert "블랙리스트" in env.b._tp["msg_lbl"]["text"]


# ── 거래 내역 기록 (팝업과 무관) · 청산 표시 30초 재점등 없음 ─────────
def test_closed_position_recorded_once_without_popup_and_no_reshow(env):
    b, eng = env.b, env.eng
    et = time.time() - 120
    eng.state.long_pos = _pos("long", state=PositionState.CLOSED, et=et, exit_price=101.0,
                              exit_reason="KD-EXIT", exit_time=et + 60, pnl_pct=1.0, pnl_usdt=0.1)
    b._track_closed_positions()
    assert b._trade_popup is None and len(b._long_trade_history) == 1
    assert b._exit_cache["long"]["until"] > time.time()
    b._exit_cache["long"]["until"] = 0.0                        # 30초 지남
    b._track_closed_positions()
    assert len(b._long_trade_history) == 1 and b._exit_cache["long"]["until"] == 0.0
    eng.state.long_pos = _pos("long")                           # 새 진입 → 지난 청산 표시 제거
    b._track_closed_positions()
    assert "long" not in b._exit_cache


def test_history_tab_merged_newest_first(env):
    _start(env)
    b = env.b
    base = dict(symbol=SYM, entry=1.0, exit=1.1, pnl_pct=1.0, pnl_usdt=0.5, reason="SL", phase=2, partial_closed=False)
    b._long_trade_history[:] = [dict(base, entry_time=100.0, exit_time=200.0)]
    b._short_trade_history[:] = [dict(base, entry_time=300.0, exit_time=400.0, pnl_usdt=-0.2)]
    b._tp_show("hist")
    rows = b._tp["hist_inner"].winfo_children()
    cells = [[w["text"] for w in r.winfo_children()] for r in rows]
    assert [c[1] for c in cells] == ["숏", "롱"]
    assert cells[0][7] == "+0.300U" and cells[1][7] == "+0.500U"   # 누적손익 = 시간 순 합계
    assert cells[1][9] == "Phase2 BEP"


# ── 실시간 차트 ──────────────────────────────────────────────────
def _bars(n, base, step_ms=300_000, t0=None):
    t0 = t0 or (int(time.time() * 1000) // step_ms - n + 1) * step_ms
    out = []
    for i in range(n):
        p = base * (1 + 0.001 * (i % 7))
        out.append({"t": t0 + i * step_ms, "T": t0 + (i + 1) * step_ms - 1, "o": p, "h": p * 1.002,
                    "l": p * 0.998, "c": p * 1.001, "live": i == n - 1})
    return out


def test_chart_short_sl_inside_canvas_and_price_precision(env):
    _start(env)
    b, eng = env.b, env.eng
    feed = FakeFeed.made[0]
    feed.data["5m"] = _bars(80, 0.0037)
    entry_t = feed.data["5m"][-5]["t"] / 1000 + 10
    eng.state.short_pos = _pos("short", entry=0.00372, sl=0.00400, et=entry_t)   # SL이 봉 범위 위
    env.root.update()
    b._update_trade_chart()
    cv = b._tp["cv"]
    H = cv.winfo_height()
    sl_lines = [cv.coords(i) for i in cv.find_all() if cv.type(i) == "line" and cv.itemcget(i, "fill") == tpm._SL_COL]
    assert sl_lines and 0 <= sl_lines[0][1] <= H                 # 숏 SL이 화면 안
    texts = [cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text"]
    assert any("숏 SL  0.0040000" in t for t in texts)             # tickSize 0.0000001 → 소수 7자리
    assert any(cv.type(i) == "polygon" and cv.itemcget(i, "fill") == tpm.NEGATIVE for i in cv.find_all())   # ▼ 숏 진입
    live = [i for i in cv.find_all() if cv.type(i) == "rectangle" and cv.itemcget(i, "dash")]
    assert len(live) == 1                                       # 진행 중 봉 1개
    b._tp_set_tf("1m")                                          # 1m 봉 없음 → 안내
    assert any("불러오는 중" in cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text")


def test_side_box_price_uses_tick_decimals(env):
    _start(env)
    b, eng = env.b, env.eng
    FakeFeed.made[0].tick_size = 0.1
    eng.state.short_pos = _pos("short", entry=49131.1, sl=49891.2)
    eng.state.short_pos.quantity = 0.001
    b._update_engine_panels()
    txt = b._short_panel["status_lbl"].cget("text")
    assert "진입가 49,131.1  |  SL 49,891.2" in txt and "e+" not in txt    # 수정 전: 4.913e+04
    assert "수량 0.001" in txt


def test_chart_ignores_other_symbol_position(env):
    _start(env)
    b, eng = env.b, env.eng
    FakeFeed.made[0].data["5m"] = _bars(60, 100.0)
    other = _pos("long", entry=100.2, sl=99.0)
    other.symbol = "OTHERUSDT"
    eng.state.long_pos = other
    env.root.update()
    b._update_trade_chart()
    cv = b._tp["cv"]
    assert not [i for i in cv.find_all() if cv.type(i) == "line" and cv.itemcget(i, "fill") == tpm._SL_COL]


def test_price_decimals():
    assert tpm._price_decimals(0.1, 48679.1) == 1
    assert tpm._price_decimals(0.0000001, 0.0037593) == 7
    assert tpm._price_decimals(1.0, 5.0) == 0
    assert tpm._price_decimals(0.0, 48679.1) == 2 and tpm._price_decimals(0.0, 0.0037593) == 7


# ── 하단 전용 실시간 봉 (REST 마감 봉 + WS 진행 중 봉) ─────────────
def test_live_chart_feed_merge(monkeypatch):
    f = lcf.LiveChartFeed(SYM)
    now = int(time.time() * 1000) // 60_000 * 60_000
    rows = [[now - 120_000, "1", "2", "0.5", "1.5", "0", now - 60_001],
            [now - 60_000, "1.5", "2", "1", "1.8", "0", now - 1],
            [now, "1.8", "1.9", "1.7", "1.85", "0", now + 59_999]]

    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            import json
            return json.dumps(rows).encode()

    f._put(SYM, "1m", types.SimpleNamespace(open_time=now, close_time=now + 59_999, open=1.8, high=2.2,
                                            low=1.7, close=2.1), live=True)        # WS가 먼저 도착
    monkeypatch.setattr(lcf.urllib.request, "urlopen", lambda url, timeout=5: _Resp())
    f._fetch_tf("1m")
    bars = f.bars("1m")
    assert [b["t"] for b in bars] == [now - 120_000, now - 60_000, now]
    assert bars[-1]["c"] == 2.1 and bars[-1]["live"] and not bars[0]["live"]     # WS 값 유지
    f._put(SYM, "1m", types.SimpleNamespace(open_time=now, close_time=now + 59_999, open=1.8, high=2.2,
                                            low=1.7, close=2.0), live=False)       # 마감
    assert not f.bars("1m")[-1]["live"] and f.bars("1m")[-1]["c"] == 2.0
    f._put("OTHERUSDT", "1m", types.SimpleNamespace(open_time=now + 60_000, close_time=now + 119_999,
                                                    open=9, high=9, low=9, close=9), live=True)
    assert len(f.bars("1m")) == 3                                               # 다른 종목 무시


# ── X1: 실거래 KD 익절 직전 K (백테스트 '직전 봉 K'와 같게) ───────────
class _Client:
    _last_api_error = ""; _rate_limited_until = 0.0; is_live = True; _has_keys = True
    def __init__(self): self.mark = 100.1
    def _sync_server_time(self): pass
    def get_mark_price(self, s): return self.mark
    def set_leverage(self, s, l): return True
    def get_mmr(self, s): return 0.004


class _Once:
    def __init__(self): self.n = 0
    def is_set(self): self.n += 1; return self.n > 1
    def wait(self, t=None): return True
    def set(self): pass


def _engine(monkeypatch, K):
    monkeypatch.setattr(te, "BottomBinanceClient", _Client)
    eng = te.TradingEngine(data_provider=lambda s: K)
    closed: list = []
    eng._close_long = lambda r, m=0.0: closed.append(("LONG", r))
    eng._close_short = lambda r, m=0.0: closed.append(("SHORT", r))
    eng._sync_position_with_binance = lambda: None
    return eng, closed


def _tick(eng):
    eng._last_pos_sync_ts = eng._last_time_sync = time.time()
    eng._stop_event = _Once()
    eng._sl_loop()


def _open_long(eng):
    eng._state.long_pos = Position(symbol=SYM, side=PositionSide.LONG, state=PositionState.OPEN, entry_price=100.0,
                                   quantity=1.0, stop_loss_pct=3.0, trail_stop_pct=1.5, current_sl=97.0,
                                   trailing_high=100.0, phase=1, entry_time=time.time())


def test_x1_no_false_kd_exit_on_first_check(monkeypatch):
    K = {"tf5": {"k": 35.0}}
    eng, closed = _engine(monkeypatch, K)
    eng.configure(StrategyParams(sort_mode="24h Ticker", k_long_entry=40.0, k_long_exit=50.0), SYM)
    assert eng._k5m_prev_long is None
    _open_long(eng)
    _tick(eng)                                  # 수정 전: 직전 K 50 ≥ 50 → 35 < 50 → 가짜 KD-EXIT
    assert closed == [] and eng._k5m_prev_long == 35.0
    K["tf5"]["k"] = 55.0; _tick(eng)
    K["tf5"]["k"] = 45.0; _tick(eng)            # 진짜 하향 돌파 55 → 45
    assert closed == [("LONG", "KD-EXIT")]


def test_x1_prev_k_follows_while_flat(monkeypatch):
    K = {"tf5": {"k": 90.0}}
    eng, closed = _engine(monkeypatch, K)
    eng.configure(StrategyParams(sort_mode="24h Ticker"), SYM)      # 기본 익절 80
    _tick(eng)
    assert eng._k5m_prev_long == 90.0                             # 포지션 없어도 따라감
    K["tf5"]["k"] = 35.0; _tick(eng)                              # 수정 전: 지난 90이 남아 있었음
    _open_long(eng); _tick(eng)
    assert closed == []


def test_x1_start_resets_prev(monkeypatch):
    eng, _ = _engine(monkeypatch, {"tf5": {"k": 60.0}})
    eng.configure(StrategyParams(sort_mode="24h Ticker"), SYM)
    eng._k5m_prev_long = eng._k5m_prev_short = 90.0
    eng._client._has_keys = False                                  # 키 확인에서 멈춤 (네트워크 없음)
    eng.start()
    assert eng._k5m_prev_long == 90.0                              # 시작 실패 → 그대로
    eng._client._has_keys = True
    eng._client.get_account_balance = lambda: 100.0
    eng._client.is_one_way_mode = lambda: True
    eng._client.get_position = lambda s: {"positionAmt": "1"}      # 포지션 있음 → 레버리지 변경 건너뜀
    eng._client.set_margin_type = lambda s, m: False                # 그다음 단계에서 멈춤 (스레드·주문 없음)
    eng._warn_loss_limits = lambda b: None
    eng._warn_blacklist = lambda: None
    assert eng.start() is False
    assert eng._k5m_prev_long is None and eng._k5m_prev_short is None
