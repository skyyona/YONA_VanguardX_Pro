"""
tests/bottom_engine/test_load_avail_days.py
하단 1열 [데이터 로딩] 가용 일수·백테스트 기간 (2027-01-02, L1·L2·L3).

L1: 요청한 90일치 4h 봉(540개)을 모두 받으면 90일 — 기존: 90일 − 1ms → 소수 버림 89 → 90일 종목도 '90일 미만'·백테스트 30일.
    상태 문구: 진행 막대가 다 차도 수신 전이면 '데이터 수신 확인 중...', 끝나면 '데이터 로딩 완료 ✓' ('패턴 분석' 문구 없음).
L2: '일 평균 진입'·'일일 평균 거래 빈도' 분모 = 실제 백테스트 일수.
L3: 분석 기간 줄에 실제 백테스트 일수, 90일 미만 안내는 '최근 N일'.

봉 데이터·백테스트 실행은 테스트 대역(네트워크 없음). 화면은 실제 BottomModuleMockup.
"""
import threading
import time
import tkinter as tk
import types

import pytest

import bottom_engine.widget.bottom_panel as bp
from bottom_engine.backtest.historical_data_loader import HistoricalBar, PERIOD_CANDLES
from bottom_engine.main_header.symbol_set_backtest.pop_set_ui import strategy_popup_mixin as pm
from bottom_engine.models import BacktestResult, BacktestTrade

SYM = "TESTUSDT"
_H4 = 14_400_000


def _bars(n: int) -> list:
    """바이낸스 4h klines 모양 — 마지막 봉은 진행 중(close_time이 현재보다 뒤)."""
    now = int(time.time() * 1000)
    last_open = now - now % _H4
    return [HistoricalBar(open_time=o, open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0, close_time=o + _H4 - 1)
            for o in (last_open - (n - 1 - i) * _H4 for i in range(n))]


# ── 계산 함수 ─────────────────────────────────────────────────────
def test_full_request_is_90_days():
    assert PERIOD_CANDLES["90일"] == {"interval": "4h", "limit": 540}
    assert pm._FULL_90D_BARS == 540
    b = _bars(540)
    assert int((b[-1].close_time - b[0].open_time) / 86_400_000) == 89   # 기존 계산식 (결함 재현)
    assert pm._avail_days(b) == 90
    assert pm._avail_days(_bars(540) + _bars(1)) == 90                   # 요청 이상이면 90


@pytest.mark.parametrize("n, days", [(539, 89), (534, 88), (270, 44), (181, 30), (180, 29),
                                     (85, 14), (84, 13), (30, 4), (6, 1), (1, 1)])
def test_young_symbol_days_unchanged(n, days):
    """540개 미만(상장 초기)은 기존 계산식 그대로 — 2027-01-02 실측 BTCUSDT 잘라 붙인 값과 같음."""
    b = _bars(n)
    assert pm._avail_days(b) == days == max(1, int((b[-1].close_time - b[0].open_time) / 86_400_000))


def test_no_bars_is_zero():
    assert pm._avail_days([]) == 0


@pytest.mark.parametrize("avail, key, bt", [(90, "90일", 90), (89, "30일", 30), (44, "30일", 30), (30, "30일", 30),
                                            (29, "14일", 14), (14, "14일", 14), (13, "7일", 7), (7, "7일", 7),
                                            (4, "7일", 4), (1, "7일", 1), (0, "7일", 0)])
def test_period_key_and_bt_days(avail, key, bt):
    assert pm._period_key(avail) == key
    assert pm._bt_days(avail) == bt


def _trade(side: str, pnl: float) -> BacktestTrade:
    return BacktestTrade(entry_time=1_000, exit_time=61_000, side=side, entry_price=1.0, exit_price=1.0,
                         pnl_pct=pnl, pnl_usdt=pnl, exit_reason="SL")


def test_daily_freq_uses_given_days():
    """L2 — 일일 평균 거래 빈도 분모는 넘겨받은 실제 백테스트 일수 (BacktestResult.period_days 무시)."""
    r = BacktestResult(symbol=SYM, sort_mode="24h Ticker", period_days=7,
                       trades=[_trade("long", 1.0)] * 6 + [_trade("short", -1.0)] * 2)
    d = pm._backtest_result_to_dict(r, 4)
    assert d["long"]["daily_freq"] == "1.50회" and d["short"]["daily_freq"] == "0.50회"
    assert d["long_align"] == 6 and d["short_align"] == 2


# ── 화면 (실제 하단 패널) ──────────────────────────────────────────
@pytest.fixture
def env(monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    root.geometry("1500x480+10+10")
    shared = tk.StringVar(root, "")
    b = bp.BottomModuleMockup(root, shared_sym=shared)
    b.pack(fill="both", expand=True)
    b._engine = None
    root.update()
    yield root, b, shared
    b._pnl_running = b._center_running = b._tf_ticking = False
    try:
        root.destroy()
    except tk.TclError:
        pass


def _widgets(w):
    yield w
    for c in w.winfo_children():
        yield from _widgets(c)


def _texts(b) -> list:
    return [w.cget("text") for w in _widgets(b._strat_host) if isinstance(w, (tk.Label, tk.Button))]


def _button(b, text: str) -> tk.Button:
    return next(w for w in _widgets(b._strat_host) if isinstance(w, tk.Button) and text in w.cget("text"))


def _pump(root, until, timeout: float = 10.0) -> None:
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if until():
            return
        time.sleep(0.02)
    raise AssertionError("시간 초과")


def _load(env, monkeypatch, n: int, gate: "threading.Event | None" = None):
    root, b, shared = env
    def _fake_load(sym, period):
        assert (sym, period) == (SYM, "90일")
        if gate is not None:
            gate.wait(10)
        return _bars(n)
    monkeypatch.setattr(pm.HistoricalDataLoader, "load_for_period", staticmethod(_fake_load))
    shared.set(SYM)
    root.update()
    _button(b, "데이터 로딩").invoke()


def test_full_load_shows_90_days(env, monkeypatch):
    root, b, _ = env
    _load(env, monkeypatch, 540)
    _pump(root, lambda: "  데이터 로딩 완료  ✓  " in _texts(b))
    t = _texts(b)
    assert "  분석 기간  90일 기준" in t and "  (90일치 데이터 기준 — 신뢰도 높음)" in t
    assert not any("89일" in x or "패턴 분석" in x for x in t)


def test_status_waits_for_data(env, monkeypatch):
    """진행 막대가 다 차도 봉 수신 전이면 '완료' 문구 없음 → 수신 후 '데이터 로딩 완료 ✓'."""
    root, b, _ = env
    gate = threading.Event()
    _load(env, monkeypatch, 540, gate)
    _pump(root, lambda: "  데이터 수신 확인 중...  " in _texts(b))
    t = _texts(b)
    assert "  데이터 로딩 완료  ✓  " not in t and "  데이터 로딩 완료  " not in t
    assert "  분석 기간  —" in t                                    # 수신 전 — 분석 기간 미정
    gate.set()
    _pump(root, lambda: "  데이터 로딩 완료  ✓  " in _texts(b))
    assert "  데이터 수신 확인 중...  " not in _texts(b)


@pytest.mark.parametrize("n, avail, key, bt", [(540, 90, "90일", 90), (270, 44, "30일", 30),
                                               (120, 19, "14일", 14), (30, 4, "7일", 4)])
def test_backtest_period_and_daily_avg(env, monkeypatch, n, avail, key, bt):
    """L1·L2·L3 — 백테스트 기간 키·분석 기간 줄·'일 평균 진입'·'일일 평균 거래 빈도'가 같은 실제 백테스트 일수."""
    root, b, _ = env
    calls: list = []
    def _fake_run(sym, params, period, **kw):
        calls.append(period)
        return BacktestResult(symbol=sym, sort_mode=params.sort_mode, period_days=pm.BacktestRunner._days(period),
                              trades=[_trade("long", 1.0)] * 6 + [_trade("short", -1.0)] * 3)
    monkeypatch.setattr(pm.BacktestRunner, "run", staticmethod(_fake_run))
    _load(env, monkeypatch, n)
    _pump(root, lambda: "  데이터 로딩 완료  ✓  " in _texts(b))
    t = _texts(b)
    if avail >= 90:
        assert "  분석 기간  90일 기준" in t
    elif avail >= 14:
        assert f"  분석 기간  {avail}일 기준  (상장 {avail}일차 심볼)  ·  백테스트 {bt}일" in t
        assert f"  ⚠️ 90일 미만 — 백테스트는 가용 데이터 중 최근 {bt}일" in t
    else:
        assert f"  분석 기간  {avail}일 기준  ⚠️ 데이터 부족  ·  백테스트 {bt}일" in t
    # 작업 스레드의 win.after는 mainloop 밖(테스트 update 반복)에서 Tk가 거부 → 백테스트 작업만 같은 스레드에서 바로 실행
    class _SyncThread:
        def __init__(self, target, daemon=None):
            self._t = target
        def start(self):
            self._t()
    monkeypatch.setattr(pm, "_threading", types.SimpleNamespace(Thread=_SyncThread))   # 이 모듈만 (threading 모듈 자체는 그대로)
    _button(b, "백테스팅").invoke()
    _pump(root, lambda: any("백테스팅 완료" in x for x in _texts(b)))
    assert calls == [key]
    t = _texts(b)
    assert f"{9 / bt:.2f}회" in t                                   # 일 평균 진입 (롱 6 + 숏 3)
    assert f"롱 :  {6 / bt:.2f}회" in t and f"숏 :  {3 / bt:.2f}회" in t   # 일일 평균 거래 빈도 롱·숏
