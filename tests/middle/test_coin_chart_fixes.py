"""
tests/middle/test_coin_chart_fixes.py
2열 Coin Chart 재점검(2026-12-06) 결함 수정 회귀 테스트
 B1  상장 후 첫 봉 진행 중(마감 봉 0개) — 조회하지 않고 진행 중 봉만 표시 ('로드 중' 고정·30초마다 251봉 재조회 방지)
 B1b 캐시·조회 봉이 없어도 차트 WS 마감 봉이 있으면 표시
 A1  다른 탭에 있는 동안 종목이 바뀐 뒤 Coin Chart 탭으로 오면 즉시 새 종목
 A4  지지·저항 = 마감 봉 20개 (진행 중 봉 제외)
 A6  가격 눈금 5개 같은 자릿수 (fmt_price 경계에 걸친 차트)
 A7  안내 문구 — START 뒤·Clear 뒤 '1열 클릭' 안내, STOP 뒤(IDLE) 안내 없음 · 분봉 버튼 글꼴 8 통일
 A8  분봉 버튼 재사용 (갱신마다 삭제·재생성하지 않음)
 A9  봉이 적으면(신규 상장) 60칸 폭으로 오른쪽에 붙여 그림
네트워크 요청 없음.
"""
import threading
import time
import tkinter as tk

import pytest

import core.rate_gate as rate_gate
import middle.data.data_manager as dm_mod
import middle.widget.middle_panel as mp_mod
import middle.widget.panel_col2 as pc2
import middle.widget.shared_context as _ctx
from bottom_engine.models import StrategyParams
from middle.col2_chart_indicators.coin_chart import CoinChart
from middle.data.blacklist import BlacklistManager
from middle.data.data_manager import MiddleDataManager
from middle.models import OHLCVBar, SymbolTicker
from middle.widget.constants import DIM_TEXT, POSITIVE
from middle.widget.middle_panel import MiddlePanel

M, H4, D = 60_000, 14_400_000, 86_400_000


def _now_floor(span):
    return int(time.time() * 1000) // span * span


def _bar(t, o, h, l, c, span=M):
    return OHLCVBar(t, o, h, l, c, 1.0, 10.0, t + span - 1)


def _wait(cond, limit=3.0):
    end = time.time() + limit
    while not cond() and time.time() < end:
        time.sleep(0.01)
    return cond()


class _WS:
    is_connected = True

    def set_symbol(self, s):
        pass

    def stop(self):
        pass


@pytest.fixture()
def dm(monkeypatch):
    m = MiddleDataManager()
    m.calls = []

    def fetch(sym, tf, limit):
        m.calls.append((sym, tf, limit))
        return []                                                       # 거래소 응답 = 마감 봉 없음
    monkeypatch.setattr(m._ohlcv_svc, "fetch", fetch)
    monkeypatch.setattr(rate_gate, "remaining", lambda: 0.0)
    m._chart_ws = _WS()
    m._running = True
    yield m
    m._running = False


# ── B1 신규 상장 (마감 봉 0개) ──────────────────────────────────
@pytest.mark.parametrize("tf, span", [("1d", D), ("4h", H4)])
def test_b1_new_listing_shows_live_bar_without_refetch(dm, tf, span):
    T = _now_floor(span)
    dm._onboard_map["NEWUSDT"] = T                                      # 현재 봉 안에서 상장 — 마감 봉 0개
    dm.set_chart_symbol("NEWUSDT")
    assert dm.get_chart_bars("NEWUSDT", tf) == []                       # 진행 중 봉 도착 전 — 로드 중
    dm._on_chart_live("NEWUSDT", tf, _bar(T, 1, 2, 0.5, 1.5, span))
    for _ in range(3):
        bars = dm.get_chart_bars("NEWUSDT", tf)
    time.sleep(0.1)
    assert dm.calls == []                                               # 조회 없음 (기존: 30초마다 251봉)
    assert [(b["t"], b["c"], b["live"]) for b in bars] == [(T, 1.5, True)]


def test_b1_first_bar_kept_until_closed_bar_arrives(dm, monkeypatch):
    """상장 첫 봉이 막 마감돼 마감 봉 WS가 오기 전(0.01~3초)에도 '로드 중' 대신 그 봉을 계속 그림 (보완안)."""
    dm._running = False
    T = _now_floor(M) - M                                               # 첫 봉 = 직전 1분 (방금 마감)
    dm._onboard_map["NEWUSDT"] = T
    dm.set_chart_symbol("NEWUSDT")
    dm._on_chart_live("NEWUSDT", "1m", _bar(T, 1, 2, 0.5, 1.5))
    monkeypatch.setattr(dm_mod.time, "time", lambda: (T + M + 300) / 1000)   # 마감 0.3초 뒤
    assert [(b["t"], b["live"]) for b in dm.get_chart_bars("NEWUSDT", "1m")] == [(T, True)]
    dm._on_chart_closed("NEWUSDT", "1m", _bar(T, 1, 2, 0.5, 1.6))
    assert [(b["t"], b["c"], b["live"]) for b in dm.get_chart_bars("NEWUSDT", "1m")] == [(T, 1.6, False)]


def test_b1_listed_before_current_bar_still_fetches(dm):
    """현재 봉 전에 상장(마감 봉 있음) — 기존대로 251봉 조회 1회 · 실패는 30초 대기."""
    T = _now_floor(D)
    dm._onboard_map["OLDUSDT"] = T - 1
    dm.set_chart_symbol("OLDUSDT")
    dm.get_chart_bars("OLDUSDT", "1d")
    assert _wait(lambda: not dm._chart_fetching)
    dm.get_chart_bars("OLDUSDT", "1d")
    assert dm.calls == [("OLDUSDT", "1d", 251)]


# ── B1b 캐시가 빈 동안 받은 차트 WS 마감 봉 ─────────────────────
def test_b1b_closed_ws_bars_drawn_without_cache(dm):
    dm._running = False                                                 # 빈칸 채움 조회 없음
    T = _now_floor(M)
    dm.set_chart_symbol("ABCUSDT")
    dm._on_chart_live("ABCUSDT", "1m", _bar(T, 1, 2, 0.5, 1.5))
    assert dm.get_chart_bars("ABCUSDT", "1m") == []                     # 진행 중 봉만 — 로드 중 (클릭 직후 캐시 대기)
    for k in (3, 2, 1):
        dm._on_chart_closed("ABCUSDT", "1m", _bar(T - k * M, 1, 2, 0.5, 1.0))
    bars = dm.get_chart_bars("ABCUSDT", "1m")
    assert [b["t"] for b in bars] == [T - 3 * M, T - 2 * M, T - M, T] and bars[-1]["live"]
    assert "ABCUSDT" not in dm._ohlcv_cache                             # 엔진·지표 캐시 불변


# ── A4 지지·저항 = 마감 봉 ─────────────────────────────────────
def test_a4_support_resist_exclude_live_bar():
    closed = [{"o": 100.0, "h": 110.0, "l": 100.0, "c": 105.0, "v": 1.0, "live": False} for _ in range(30)]
    live = {"o": 105.0, "h": 120.0, "l": 90.0, "c": 95.0, "v": 1.0, "live": True}
    cd = CoinChart.prepare(closed + [live])
    assert (cd.support_level, cd.resist_level) == (100.0, 110.0)
    assert cd.candles[-1].c == 95.0                                     # 진행 중 봉은 그대로 그림


# ── 차트 그리기 (A6·A9) ─────────────────────────────────────────
class _ChartDM:
    def __init__(self, bars):
        self.bars = bars

    def get_chart_bars(self, sym, interval):
        return self.bars

    def set_chart_symbol(self, sym):
        pass


@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    yield r
    r.destroy()


def _chart_panel(root, monkeypatch, bars):
    monkeypatch.setattr(_ctx, "_data_mgr", _ChartDM(bars))
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._chart_f = tk.Frame(p, width=500, height=300)
    p._chart_f.pack(fill="both", expand=True)
    p._sel_var, p._tf_var = tk.StringVar(root, "ABCUSDT"), tk.StringVar(root, "1일봉")
    p._app_state = "ANALYSIS"
    root.update()
    return p


def test_a9_few_bars_normal_width_right_aligned(root, monkeypatch):
    p = _chart_panel(root, monkeypatch, [{"t": 0, "o": 1.0, "h": 1.2, "l": 0.9, "c": 1.1, "v": 1.0, "live": True}])
    p._refresh_chart()
    cv = p._chart_f.winfo_children()[0]
    W = p._chart_f.winfo_width()
    pl, pr = 10, 70
    bw = (W - pl - pr) / 60
    body = [cv.coords(i) for i in cv.find_all() if cv.type(i) == "rectangle" and cv.itemcget(i, "fill") == POSITIVE
            and cv.coords(i)[2] <= W - pr]                               # 오른쪽 현재가 상자 제외
    assert len(body) == 1
    x1, _, x2, _ = body[0]
    assert x2 - x1 <= bw * 0.55 + 0.01                                  # 60칸 기준 폭 (기존: 그림 폭의 55%)
    assert abs((x1 + x2) / 2 - (W - pr - bw / 2)) < 0.01                 # 맨 오른쪽 칸


def test_a6_axis_labels_same_decimals_across_fmt_boundary(root, monkeypatch):
    bars = [{"t": i, "o": 1.0, "h": 1.1, "l": 0.9, "c": 1.0, "v": 1.0} for i in range(60)]
    p = _chart_panel(root, monkeypatch, bars)
    p._refresh_chart()
    cv = p._chart_f.winfo_children()[0]
    labels = [cv.itemcget(i, "text") for i in cv.find_all()
              if cv.type(i) == "text" and cv.itemcget(i, "anchor") == "w" and cv.itemcget(i, "fill") == DIM_TEXT]
    assert labels and len({len(s.split(".")[1]) for s in labels}) == 1, labels   # 기존: '0.90000'·'1.000' 섞임
    price = [cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text" and cv.itemcget(i, "fill") == "#000000"]
    assert price == ["1.00000"]


# ── 실제 MiddlePanel (A1·A7·A8) ─────────────────────────────────
@pytest.fixture()
def panel(root, monkeypatch, tmp_path):
    monkeypatch.setattr(dm_mod.StrategyLoader, "load_or_default",
                        staticmethod(lambda mode: StrategyParams(sort_mode=mode, use_macro=False)))
    m = MiddleDataManager()
    tks = [SymbolTicker(f"S{i}USDT", 100.0, 0.0, 1.0, 1e9 - i, 101.0, 99.0) for i in range(5)]
    m._tickers, m._sorted_tickers = list(tks), list(tks)
    m._tkr_map = {t.symbol: t for t in tks}
    for name in ("request_selected", "start_auto_refresh", "stop_auto_refresh", "clear_selected"):
        setattr(m, name, lambda *a: None)
    bl = BlacklistManager(tmp_path / "bl.json")
    for mod in (mp_mod, _ctx):
        monkeypatch.setattr(mod, "_data_mgr", m)
        monkeypatch.setattr(mod, "_bl_mgr", bl)
    drawn = []
    monkeypatch.setattr(pc2, "get_chart_bars", lambda sym, tf: drawn.append(sym) or [
        {"t": i, "o": 1.0, "h": 1.2, "l": 0.9, "c": 1.1, "v": 1.0} for i in range(60)])
    monkeypatch.setattr(pc2, "set_chart_symbol", lambda sym: None)
    p = MiddlePanel(root)
    p.pack(fill="both", expand=True)
    root.update()
    p.drawn = drawn
    return p


def _title(p):
    cv = p._chart_cv
    return [cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text" and "봉" in cv.itemcget(i, "text")]


def _guides(frame):
    return [w for w in frame.winfo_children() if isinstance(w, tk.Label) and "1열에서" in w.cget("text")]


def test_a1_switch_back_to_chart_draws_current_symbol_now(panel):
    p = panel
    p._app_state = "ANALYSIS"
    p._sel_var.set("S1USDT")
    p._switch_chart_tab("chart")
    p.update()
    assert _title(p) == ["S1USDT  5분봉"]
    p._switch_chart_tab("mtf")
    p._sel_var.set("S2USDT")                                            # MTF 탭에서 종목 변경
    p._switch_chart_tab("chart")
    assert _title(p) == ["S2USDT  5분봉"]                                # 1초 갱신 전에 이미 새 종목 (기존: S1USDT)


def test_a8_tf_buttons_reused_font8_and_reset(panel):
    p = panel
    btns = list(p._tf_btns)
    assert [b.cget("font") for b in btns] == ["{Segoe UI} 8 bold"] * 7  # 시작 화면도 분석 중과 같은 글꼴 (기존: 7)
    p._sel_var.set("S1USDT")
    p._refresh_tf_buttons()
    p._refresh_tf_buttons()
    assert p._tf_bar.winfo_children() == btns                           # 같은 버튼 (기존: 갱신마다 새로 만듦)
    assert btns[0].cget("text") == " 1분봉— "
    p._app_state = "ANALYSIS"
    p.on_clear_analysis()
    assert p._tf_bar.winfo_children() == btns and btns[0].cget("text") == " 1분봉 "   # 옛 화살표 지움 · 버튼 유지
    p._tf_var.set("1시간봉")
    btns[4].invoke()                                                    # 버튼 동작 그대로
    assert p._tf_var.get() == "1시간봉"


def test_a7_guides_after_start_and_clear_not_after_stop(panel):
    p = panel
    assert p._app_state == "IDLE" and not _guides(p._chart_f) and not _guides(p._verdict_f)   # 앱 시작 화면
    p.on_app_start()
    assert len(_guides(p._chart_f)) == 1 and len(_guides(p._verdict_f)) == 1   # 기존: START 뒤 빈 화면
    p.on_app_stop()
    assert not _guides(p._chart_f) and not _guides(p._verdict_f)        # 기존: STOP 뒤에도 '1열 클릭' 안내
    p.on_app_start()
    p._app_state = "ANALYSIS"
    p.on_clear_analysis()
    assert len(_guides(p._chart_f)) == 1 and len(_guides(p._verdict_f)) == 1
    p.on_app_start()                                                    # RANKING에서 다시 호출 — 무시, 중복 안내 없음
    assert len(_guides(p._chart_f)) == 1
