"""
tests/strategy/test_k_slider_settings.py
전략 팝업 Stoch RSI 스크롤바 (2026-12-27 확정 그림) — 진입 허용 5m K 한도(G_K)·익절 5m K 기준선(KD-EXIT).
  - 저장값이 없으면 기존 동작 그대로 (모드 G_K 한도·익절 80/20)
  - 저장값은 실거래·백테스트 진입(M4Entry G_K)·청산(M4Exit·실거래 KD 익절)·중단 3열 표시에 같은 값으로 쓰임
  - 모드별 저장·복원, 방향이 막힌 쪽은 무시, 잘못된 조합(롱 진입 ≥ 익절 / 숏 진입 ≤ 익절) 확정 막기
  - 세로 스크롤바: 5~95·5 단위·끌기/휠/▲▼, 설정값 위·아래 범위 칠하기
"""
import ast
import json
import pickle
import random
import tkinter as tk
import types
from pathlib import Path

import pytest

from bottom_engine.backtest import historical_data_loader as hdl
from bottom_engine.backtest.backtest_runner import BacktestRunner
from bottom_engine.models import ProhibitionFlags, StrategyParams
from bottom_engine.strategy.m4_entry import M4Entry
from bottom_engine.strategy.m4_exit import M4Exit
from bottom_engine.strategy_settings import strategy_loader as sl_mod
from bottom_engine.strategy_settings.realtrade_strategy_sort_by import MODE_CONFIG, get_mode_config, k_entry_limits

_ROOT = Path(__file__).resolve().parents[2]
_MODES = list(MODE_CONFIG)


def _params(mode: str, **kw) -> StrategyParams:
    p = StrategyParams(sort_mode=mode, use_macro=False, prohibition=ProhibitionFlags(
        long_short_open=False, short_long_open=False))
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def _ind(k5: float, **kw) -> dict:
    """G_K 다음 게이트까지 통과하는 입력 — tf5 K만 바꿔 G_K를 확인."""
    d = {"tf5": {"k": k5, "d": k5}, "tf15": {"k": 50.0, "d": 50.0}, "tf15_rsi": 50.0,
         "rsi_div_bull": True, "rsi_div_bear": True, "rsi_div_vol_ok": True,
         "atr_pct": 3.0, "volume_ratio": 9.0, "e5": 0.0, "e50": 0.0, "_player_keys": [],
         "swing_bull": True, "swing_bear": True}
    for t in ("tf1", "tf3"):
        d[t] = {"k": 50.0, "d": 50.0, "div": None}
    d.update(kw)
    return d


# ── 진입 허용 한도 (G_K) ───────────────────────────────────────────

@pytest.mark.parametrize("mode", _MODES)
def test_default_limits_equal_mode_config(mode):
    """저장값 없음(None) → 모드 기본 G_K 한도 그대로 (기존 동작 불변)."""
    cfg = get_mode_config(mode)
    assert k_entry_limits(StrategyParams(sort_mode=mode)) == (cfg.k_long_max, cfg.k_short_min)


def test_g_k_uses_entry_limit_long_and_short():
    """24h Ticker(기본 롱 ≤40·숏 ≥60)에서 진입 한도 25·75로 바꾸면 그 값으로 막고 통과."""
    p = _params("24h Ticker", k_long_entry=25.0, k_short_entry=75.0)
    ok, why = M4Entry.evaluate("long", _ind(30.0), p)
    assert not ok and why.startswith("G_K") and "> 25" in why
    ok, why = M4Entry.evaluate("long", _ind(25.0), p)
    assert ok, why                                           # 한도와 같으면 허용 (K ≤ 25)
    ok, why = M4Entry.evaluate("short", _ind(70.0), p)
    assert not ok and why.startswith("G_K") and "< 75" in why
    ok, why = M4Entry.evaluate("short", _ind(75.0), p)
    assert ok, why


def test_g_k_wider_limit_allows_previously_blocked():
    """기본 한도(40)에서 막히던 K 50 롱이 한도 55에서는 G_K 통과."""
    ok, why = M4Entry.evaluate("long", _ind(50.0), _params("24h Ticker"))
    assert not ok and why.startswith("G_K")
    ok, why = M4Entry.evaluate("long", _ind(50.0), _params("24h Ticker", k_long_entry=55.0))
    assert ok, why


@pytest.mark.parametrize("mode,side", [("Sharp rise", "short"), ("Newly Listed", "short"), ("Sharp decline", "long")])
def test_locked_side_ignores_value(mode, side):
    """방향이 막힌 쪽 값은 무시 — 한도는 모드 값, 판정은 G0이 먼저 막음."""
    cfg = get_mode_config(mode)
    p = _params(mode, k_long_entry=90.0, k_short_entry=10.0)
    lim = k_entry_limits(p)
    if side == "short":
        assert lim[1] == cfg.k_short_min and lim[0] == 90.0
    else:
        assert lim[0] == cfg.k_long_max and lim[1] == 10.0
    ok, why = M4Entry.evaluate(side, _ind(50.0), p)
    assert not ok and "전용 모드" in why


@pytest.mark.parametrize("mode", _MODES)
def test_entry_default_equals_explicit_mode_value_fuzz(mode):
    """저장값 None 과 모드 값을 직접 넣은 경우 판정이 모든 입력에서 같음 (기존 동작 불변)."""
    cfg = get_mode_config(mode)
    rnd = random.Random(7)
    p0 = _params(mode)
    p1 = _params(mode,
                 k_long_entry=None if cfg.direction_bias == "short_only" else cfg.k_long_max,
                 k_short_entry=None if cfg.direction_bias == "long_only" else cfg.k_short_min)
    for _ in range(3000):
        ind = _ind(rnd.uniform(0, 100), atr_pct=rnd.uniform(0.0, 10.0), volume_ratio=rnd.uniform(0, 3),
                   tf15_rsi=rnd.uniform(30, 70), rsi_div_bull=rnd.random() < .7, rsi_div_bear=rnd.random() < .7)
        for side in ("long", "short"):
            assert M4Entry.evaluate(side, ind, p0) == M4Entry.evaluate(side, ind, p1)


# ── 익절 기준선 (M4Exit) ──────────────────────────────────────────

def _exit(side, phase, k_prev, k_cur, close, **kw):
    entry = 100.0
    return M4Exit.evaluate(side=side, phase=phase, entry_price=entry, sl_pct=2.0, trail_pct=1.0,
                           trail_ref=0.0, profit_trigger=0.0, hi=close, lo=close, close=close,
                           k_prev=k_prev, k_cur=k_cur, **kw)


@pytest.mark.parametrize("phase,close", [(1, 100.5), (2, 100.5), (3, 100.5)])
def test_exit_long_custom_line(phase, close):
    """롱 익절 기준선 70: 72→68 하향 돌파 시 KD-EXIT, 기본 80이면 없음."""
    assert _exit("LONG", phase, 72.0, 68.0, close, k_exit_long=70.0).reason == "KD-EXIT"
    assert _exit("LONG", phase, 72.0, 68.0, close).reason == ""
    assert _exit("LONG", phase, 82.0, 78.0, close, k_exit_long=70.0).reason == ""   # 70을 지나지 않음


@pytest.mark.parametrize("phase,close", [(1, 99.5), (2, 99.5), (3, 99.5)])
def test_exit_short_custom_line(phase, close):
    """숏 익절 기준선 30: 28→32 상향 돌파 시 KD-EXIT, 기본 20이면 없음."""
    assert _exit("SHORT", phase, 28.0, 32.0, close, k_exit_short=30.0).reason == "KD-EXIT"
    assert _exit("SHORT", phase, 28.0, 32.0, close).reason == ""
    assert _exit("SHORT", phase, 18.0, 22.0, close, k_exit_short=30.0).reason == ""


def test_exit_phase1_bep_rule_kept():
    """기준선만 바뀌고 1단계 본전 조건은 그대로 — 롱 손실 구간(close < entry)이면 돌파해도 익절 없음."""
    assert _exit("LONG", 1, 72.0, 68.0, 99.8, k_exit_long=70.0).reason == ""
    assert _exit("SHORT", 1, 28.0, 32.0, 100.2, k_exit_short=30.0).reason == ""


def test_exit_default_equals_explicit_80_20_fuzz():
    """인자 생략 = 80/20 명시 — 모든 입력에서 같은 결정 (기존 동작 불변)."""
    rnd = random.Random(11)
    for _ in range(20000):
        side = rnd.choice(("LONG", "SHORT")); phase = rnd.choice((1, 2, 3))
        e = 100.0; hi = e * (1 + rnd.uniform(-.05, .05)); lo = min(hi, e * (1 + rnd.uniform(-.05, .05)))
        cl = rnd.uniform(lo, hi)
        kw = dict(side=side, phase=phase, entry_price=e, sl_pct=rnd.uniform(.5, 4), trail_pct=rnd.uniform(.3, 2),
                  trail_ref=rnd.choice((0.0, hi, lo)), profit_trigger=rnd.choice((0.0, hi, lo)),
                  hi=hi, lo=lo, close=cl, k_prev=rnd.uniform(0, 100), k_cur=rnd.uniform(0, 100))
        assert M4Exit.evaluate(**kw) == M4Exit.evaluate(**kw, k_exit_long=80.0, k_exit_short=20.0)


# ── 저장·복원 ─────────────────────────────────────────────────────

def test_loader_roundtrip_and_old_file(tmp_path, monkeypatch):
    path = tmp_path / "_strategy.json"
    path.write_text(json.dumps({"Volatility": {"funds_pct": 50, "leverage": 5, "stop_loss": 1.0,
                                               "trail_stop": 0.5, "prohibition": {}, "use_macro": False,
                                               "m4_rsi_vol_mult": 1.5}}), encoding="utf-8")
    monkeypatch.setattr(sl_mod, "_STRATEGY_PATH", path)
    old = sl_mod.StrategyLoader.load("Volatility")                 # 키가 없는 기존 파일
    assert (old.k_long_entry, old.k_short_entry, old.k_long_exit, old.k_short_exit) == (None, None, 80.0, 20.0)
    applied = {"funds": 50, "leverage": 5, "sl": 1.0, "trail": 0.5, "prohibited": {}, "use_macro": False,
               "m4_rsi_vol_mult": 1.5, "k_long_entry": 25.0, "k_short_entry": 75.0,
               "k_long_exit": 85.0, "k_short_exit": 15.0}
    sl_mod.StrategyLoader.save_from_applied(applied, "Volatility")
    sl_mod.StrategyLoader.save_from_applied(dict(applied, k_short_entry=None), "Sharp rise")
    new = sl_mod.StrategyLoader.load("Volatility")
    assert (new.k_long_entry, new.k_short_entry, new.k_long_exit, new.k_short_exit) == (25.0, 75.0, 85.0, 15.0)
    assert sl_mod.StrategyLoader.load("Sharp rise").k_short_entry is None
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["Volatility"]["k_long_exit"] == 85.0 and raw["Volatility"]["funds_pct"] == 50


# ── 백테스트: 같은 값 전달 ─────────────────────────────────────────

_CACHE = _ROOT / "backtest_cache" / "90일"


def test_backtest_passes_slider_values(monkeypatch):
    """BacktestRunner(진입 M4·청산 CURRENT = 실거래 경로)가 M4Exit에 익절 기준선을, M4Entry에 진입 한도를 그대로 전달."""
    pkl = _CACHE / "BTCUSDT.pkl"
    if not pkl.is_file():
        pytest.skip(f"백테스트 캐시 없음: {pkl}")
    for name in dir(hdl.HistoricalDataLoader):
        if name.startswith("load"):
            monkeypatch.setattr(hdl.HistoricalDataLoader, name,
                                staticmethod(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("네트워크 차단"))))
    data = pickle.load(open(pkl, "rb"))
    seen_exit, seen_entry = set(), set()
    orig_x, orig_e = M4Exit.evaluate, M4Entry.evaluate

    def rec_x(**kw):
        seen_exit.add((kw["side"], kw.get("k_exit_long"), kw.get("k_exit_short")))
        return orig_x(**kw)

    def rec_e(side, ind, params, *a, **k):
        seen_entry.add(k_entry_limits(params))
        return orig_e(side, ind, params, *a, **k)

    monkeypatch.setattr(M4Exit, "evaluate", staticmethod(rec_x))
    monkeypatch.setattr(M4Entry, "evaluate", staticmethod(rec_e))
    p = StrategyParams(sort_mode="24h Ticker", use_macro=False, leverage=10, stop_loss=3.0, trail_stop=1.5,
                       k_long_entry=55.0, k_short_entry=45.0, k_long_exit=70.0, k_short_exit=30.0)
    BacktestRunner.run("BTCUSDT", p, "90일", preloaded=data, entry_variant="M4", exit_variant="CURRENT")
    assert seen_entry == {(55.0, 45.0)}
    assert seen_exit and seen_exit <= {("LONG", 70.0, None), ("SHORT", None, 30.0)}


# ── 실거래 KD 익절: 같은 값 사용 (소스 확인 — 포지션 감시 루프는 단위 실행 불가) ──

def test_live_kd_exit_uses_params():
    src = (_ROOT / "bottom_engine/engine_core/trading_engine.py").read_text(encoding="utf-8-sig")
    assert "self._k5m_prev_long >= self._params.k_long_exit and _k5m < self._params.k_long_exit" in src
    assert "self._k5m_prev_short <= self._params.k_short_exit and _k5m > self._params.k_short_exit" in src
    tree = ast.parse(src)
    lits = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value in (80.0, 20.0)
            and isinstance(n.value, float)]
    assert lits == [], f"실거래 엔진에 K 80/20 고정값이 남음: {lits}"


# ── 중단 3열 G_K 표시 ─────────────────────────────────────────────

def test_middle_engine_k_gate_reads_saved(monkeypatch):
    from middle.data import data_manager as dm_mod
    dm = dm_mod.MiddleDataManager.__new__(dm_mod.MiddleDataManager)
    monkeypatch.setattr(dm_mod.StrategyLoader, "load_or_default",
                        staticmethod(lambda m: StrategyParams(sort_mode=m, k_long_entry=25.0, k_short_entry=75.0)))
    assert dm.engine_k_gate("4TF Optimization") == (25.0, 75.0)
    assert dm.engine_k_gate("Sharp rise") == (25.0, get_mode_config("Sharp rise").k_short_min)
    monkeypatch.setattr(dm_mod.StrategyLoader, "load_or_default", staticmethod(lambda m: StrategyParams(sort_mode=m)))
    assert dm.engine_k_gate("Volatility") == (30.0, 70.0)


# ── 하단 패널 스크롤바 값 보관·확정 ──────────────────────────────────

@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.withdraw()
    yield r
    r.destroy()


def _panel(root):
    from bottom_engine.widget import bottom_panel as bp
    o = types.SimpleNamespace()
    o._k_vars = {k: tk.IntVar(root, value=v) for k, v in
                 (("k_long_entry", 40), ("k_long_exit", 80), ("k_short_entry", 60), ("k_short_exit", 20))}
    for n in ("_set_k_vars", "_k_params", "_k_invalid"):
        setattr(o, n, types.MethodType(getattr(bp.BottomModuleMockup, n), o))
    return o


@pytest.mark.parametrize("mode", _MODES)
def test_set_k_vars_defaults_per_mode(root, mode):
    """저장값 없음 → 모드 G_K 한도·80/20 (방향이 막힌 쪽은 5~95로 맞춘 값), 확정 키는 막힌 쪽 None."""
    o = _panel(root); cfg = get_mode_config(mode)
    o._set_k_vars(mode, None)
    g = {k: v.get() for k, v in o._k_vars.items()}
    if cfg.direction_bias != "short_only":
        assert g["k_long_entry"] == cfg.k_long_max
    if cfg.direction_bias != "long_only":
        assert g["k_short_entry"] == cfg.k_short_min
    assert (g["k_long_exit"], g["k_short_exit"]) == (80, 20)
    kp = o._k_params(mode)
    assert (kp["k_long_entry"] is None) == (cfg.direction_bias == "short_only")
    assert (kp["k_short_entry"] is None) == (cfg.direction_bias == "long_only")
    assert o._k_invalid(mode) == ""


def test_set_k_vars_from_saved(root):
    o = _panel(root)
    o._set_k_vars("Volatility", StrategyParams(sort_mode="Volatility", k_long_entry=25.0, k_short_entry=75.0,
                                               k_long_exit=85.0, k_short_exit=15.0))
    assert {k: v.get() for k, v in o._k_vars.items()} == {
        "k_long_entry": 25, "k_long_exit": 85, "k_short_entry": 75, "k_short_exit": 15}


def test_invalid_combination_blocked(root):
    o = _panel(root)
    o._set_k_vars("24h Ticker", None)
    o._k_vars["k_long_entry"].set(80)                       # 롱 진입 한도 = 익절 80 → 막음
    assert o._k_invalid("24h Ticker").startswith("롱")
    o._k_vars["k_long_entry"].set(40); o._k_vars["k_short_entry"].set(20)
    assert o._k_invalid("24h Ticker").startswith("숏")
    assert o._k_invalid("Sharp rise") == ""                 # 숏이 막힌 모드는 숏 조합을 보지 않음


def test_confirm_strategy_blocks_invalid_and_saves_values(root, monkeypatch):
    """잘못된 조합이면 경고 후 확정 안 함, 올바르면 _applied_params에 스크롤바 값 포함."""
    from bottom_engine.widget import bottom_panel as bp
    import tkinter.messagebox as mb
    warned = []
    monkeypatch.setattr(mb, "showwarning", lambda *a, **k: warned.append(a))
    o = _panel(root)
    o._engine = None; o._prohibited_vars = {}; o._use_macro_var = tk.BooleanVar(root, value=False)
    o._current_params = lambda: (100, 10, 2.0, 1.0)
    o._strategy_ready = False; o._applied_params = None; o._applied_sort_mode = ""
    for n in ("_strategy_msg", "_trade_btn", "_funds_lev_btn", "_sl_trail_btn"):
        setattr(o, n, types.SimpleNamespace(configure=lambda **k: None))
    o._shared_sym = types.SimpleNamespace(get=lambda: "")
    o._update_param_info_lbl = lambda: None
    o._engine_live = lambda: False; o._trading_active = False; o._trade_popup_refresh = lambda: None
    monkeypatch.setattr(bp, "StrategyLoader", types.SimpleNamespace(load=lambda m: None))
    o._set_k_vars("Sharp rise", None)
    o._k_vars["k_long_entry"].set(85)
    bp.BottomModuleMockup._confirm_strategy(o, "Sharp rise")
    assert warned and o._strategy_ready is False
    o._k_vars["k_long_entry"].set(35); o._k_vars["k_long_exit"].set(75)
    bp.BottomModuleMockup._confirm_strategy(o, "Sharp rise")
    assert o._strategy_ready is True
    ap = o._applied_params
    assert (ap["k_long_entry"], ap["k_short_entry"], ap["k_long_exit"], ap["k_short_exit"]) == (35.0, None, 75.0, 20.0)
    p = StrategyParams.from_applied_params(ap, "Sharp rise")
    assert k_entry_limits(p) == (35.0, get_mode_config("Sharp rise").k_short_min) and p.k_long_exit == 75.0


# ── 세로 스크롤바 부품 ────────────────────────────────────────────

def _slider(root, zone_above: bool, start: int):
    from bottom_engine.main_header.symbol_set_backtest.pop_set_ui import strategy_popup_mixin as pm
    root.geometry("320x320+20+20"); root.deiconify()       # 마우스 이벤트는 보이는 창에만 전달
    f = tk.Frame(root); f.pack()
    var = tk.IntVar(root, value=start); calls = []
    cap = pm.StrategyPopupMixin._vertical_k_slider(None, f, "익절", var, zone_above=zone_above,
                                                   zone_col=pm._K_EXIT_ZONE, on_change=lambda: calls.append(var.get()))
    root.update()
    box = f.winfo_children()[0]
    cv = next(w for w in box.winfo_children() if isinstance(w, tk.Canvas))
    btns = [w for w in box.winfo_children() if isinstance(w, tk.Button)]
    return var, calls, cv, btns, cap, pm


def _zone(cv, pm):
    return [cv.coords(i) for i in cv.find_all() if cv.type(i) == "rectangle" and cv.itemcget(i, "fill") == pm._K_EXIT_ZONE][0]


def test_slider_click_snaps_to_5_and_bounds(root):
    var, calls, cv, btns, cap, pm = _slider(root, True, 80)
    H, T, B = pm._K_SLIDER_H, 6, 6
    y_for = lambda v: T + (100 - v) / 100 * (H - T - B)
    cv.event_generate("<Button-1>", x=40, y=int(y_for(63)))
    assert var.get() == 65 and calls == [65]
    cv.event_generate("<Button-1>", x=40, y=0)              # 맨 위 → 95 상한
    assert var.get() == 95
    cv.event_generate("<Button-1>", x=40, y=H)              # 맨 아래 → 5 하한
    assert var.get() == 5
    btns[0].invoke(); assert var.get() == 10                 # ▲ +5
    btns[1].invoke(); btns[1].invoke(); assert var.get() == 5    # ▼ 하한에서 멈춤
    n = len(calls); btns[1].invoke(); assert len(calls) == n # 값이 안 바뀌면 on_change 없음


def test_slider_zone_above_and_below(root):
    var, _, cv, _, _, pm = _slider(root, True, 80)
    z = _zone(cv, pm); H, T, B = pm._K_SLIDER_H, 6, 6
    y80 = T + 20 / 100 * (H - T - B)
    assert abs(z[1] - (T + 1)) < 1.5 and abs(z[3] - y80) < 1e-6         # 롱 익절: 80 위쪽
    var2, _, cv2, _, _, _ = _slider(root, False, 20)
    z2 = _zone(cv2, pm); y20 = T + 80 / 100 * (H - T - B)
    assert abs(z2[1] - y20) < 1e-6 and abs(z2[3] - (H - B)) < 1e-6      # 숏 익절: 20 아래쪽


def test_slider_mouse_wheel(root):
    var, calls, cv, _, _, _ = _slider(root, False, 40)
    cv.event_generate("<MouseWheel>", delta=120); assert var.get() == 45
    cv.event_generate("<MouseWheel>", delta=-120); cv.event_generate("<MouseWheel>", delta=-120)
    assert var.get() == 35 and calls == [45, 40, 35]
