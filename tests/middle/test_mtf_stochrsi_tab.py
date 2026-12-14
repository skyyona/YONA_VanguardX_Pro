"""
tests/middle/test_mtf_stochrsi_tab.py
2열 MTF Stoch RSI 탭 (2026-11-28 사용자 결정 1·3·4·5번, 2번 다이버전스 보류)
 ① 경과 시간(elapsed) = 방향(K−D ≥ 2)이 실제 시작된 봉 마감부터 — 백테스트 tf5 교차 추적(봉이 하나씩 마감될 때
    방향이 처음 나타난 시각)과 같은 값 · 앱이 처음 볼 때도 '방금'이 아님 · 방향 없음 → None
 ③ 패널은 처음 1번만 만들고 이후 값만 바꿈 (위젯 재생성 없음) · 분석 패널 초기화 뒤에는 다시 만듦 · 다이버전스 표시·요약
 ④ 봉 부족(K 시리즈 없음)·데이터 준비 전 → '데이터 부족' (기존: K 50·D 50 '교차 대기')
 ⑤ 화면 경과 24시간 이상 → 'N일 전' (데이터 값은 엔진·백테스트 공용 'N시간 전' 그대로)
네트워크 없음.
"""
import math
import time
import tkinter as tk

import pytest

import middle.widget.panel_col2 as pc
from middle.col2_chart_indicators.mtf_stochrsi import StochRSI
from middle.data.data_manager import _fmt_elapsed, _state_elapsed
from middle.models import OHLCVBar
from middle.widget.middle_panel import MiddlePanel

M5 = 300_000


def _bars(n, end_close_ms):
    """5m 봉 n개 — 마지막 봉 마감 = end_close_ms. 가격은 오르내림 (StochRSI 방향이 여러 번 바뀜)."""
    first = end_close_ms + 1 - n * M5
    out = []
    for i in range(n):
        c = 100 + 5 * math.sin(i / 7) + 2 * math.sin(i / 2.3) + 0.05 * i
        o = c - 0.3 * math.cos(i)
        t = first + i * M5
        out.append(OHLCVBar(t, o, max(o, c) + 0.2, min(o, c) - 0.2, c, 1.0, 1.0, t + M5 - 1))
    return out


def _backtest_style_elapsed(bars, now_ms):
    """백테스트 방식 — 봉이 하나씩 마감될 때마다 그때까지의 봉으로 방향 판정, 방향이 처음 나타난 봉 마감 시각 기록."""
    prev, cross_ms = "↔", None
    need = StochRSI.RSI_PERIOD + StochRSI.STOCH_PERIOD + StochRSI.SMOOTH_K + StochRSI.SMOOTH_D + 2
    for j in range(need, len(bars) + 1):
        cur = StochRSI.calculate(bars[:j]).direction
        if cur != "↔" and cur != prev:
            cross_ms = bars[j - 1].close_time + 1
        prev = cur
    return None if prev == "↔" else _fmt_elapsed((now_ms - cross_ms) / 1000.0)


def test_elapsed_equals_backtest_style_tracking():
    now = int(time.time() * 1000) // M5 * M5 + 40_000          # 마지막 봉 마감 40초 뒤
    checked = with_dir = 0
    for n in range(60, 200, 3):
        bars = _bars(n, now - 40_000 - 1)
        _, ks = StochRSI.calculate_with_series(bars)
        got = _state_elapsed(bars, ks, now)
        assert got == _backtest_style_elapsed(bars, now), n
        checked += 1
        with_dir += got is not None
    assert checked > 40 and with_dir > 20                         # 방향 있는 경우가 충분히 포함됨


def test_elapsed_old_direction_not_just_now():
    """앱이 처음 보는 순간에도 오래된 방향은 실제 경과 (기존: '방금')."""
    now = int(time.time() * 1000) // M5 * M5 + 10_000
    for n in range(60, 200):
        bars = _bars(n, now - 10_000 - 1)
        _, ks = StochRSI.calculate_with_series(bars)
        r = StochRSI.calculate(bars)
        prev = StochRSI.calculate(bars[:-1]).direction
        if r.direction != "↔" and prev == r.direction and StochRSI.calculate(bars[:-3]).direction == r.direction:
            got = _state_elapsed(bars, ks, now)
            assert got is not None and got != "방금" and ("분 전" in got or "시간 전" in got), got
            return
    pytest.fail("3봉 넘게 이어진 방향 표본 없음")


def test_elapsed_none_without_direction_or_series():
    now = int(time.time() * 1000)
    assert _state_elapsed([], [], now) is None
    bars = [OHLCVBar(i, 1, 1, 1, 1, 1, 1, i + 1) for i in range(60)]      # 가격 변화 없음 → K=D (방향 없음)
    _, ks = StochRSI.calculate_with_series(bars)
    assert _state_elapsed(bars, ks, now) is None


# ── 패널 ──────────────────────────────────────────────────────
@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.geometry("600x500+20+20")
    yield r
    r.destroy()


def _tf(k, d, direction="▲", elapsed="5분 전", div=None, series=True, since_sec=300):
    return {"dir": direction, "col": "#4EA1FF", "k": k, "d": d, "elapsed": elapsed, "div": div,
            "since": time.time() * 1000 - since_sec * 1000, "since_floor": False,   # 화면 경과 = since부터 (2026-12-07 M3)
            "k_series": [k] * 5 if series else [], "d_series": []}


KEYS = ("tf1", "tf3", "tf5", "tf15", "tf1h", "tf4h", "tf1d")


def _panel(root, monkeypatch, ind):
    holder = {"ind": ind}
    monkeypatch.setattr(pc, "get_ind", lambda s: holder["ind"])
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._mtf_f = tk.Frame(p)
    p._mtf_f.pack(fill="both", expand=True)
    p._sel_var = tk.StringVar(root, "ABCUSDT")
    p._app_state = "ANALYSIS"
    root.update()
    return p, holder


def _texts(w):
    out = []
    def walk(x):
        if isinstance(x, tk.Label) and x.winfo_manager():
            out.append(x.cget("text"))
        for c in x.winfo_children():
            walk(c)
    walk(w)
    return out


def _all_widgets(w):
    out = []
    def walk(x):
        out.append(x)
        for c in x.winfo_children():
            walk(c)
    walk(w)
    return out


def test_panel_updates_in_place_without_recreating(root, monkeypatch):
    ind = {k: _tf(70.0, 60.0) for k in KEYS}
    p, holder = _panel(root, monkeypatch, ind)
    p._refresh_mtf()
    before = _all_widgets(p._mtf_f)
    assert "K: 70.0" in _texts(p._mtf_f) and "골든크로스" in _texts(p._mtf_f)
    holder["ind"] = {k: _tf(30.0, 45.0, "▼", "방금") for k in KEYS}
    p._refresh_mtf()
    assert _all_widgets(p._mtf_f) == before                              # 같은 위젯 (기존: 매번 85~115개 삭제·재생성)
    t = _texts(p._mtf_f)
    assert "K: 30.0" in t and "D: 45.0" in t and "데드크로스" in t and "K: 70.0" not in t
    for w in p._mtf_f.winfo_children():                                  # 분석 패널 초기화(_clear_analysis_panels)
        w.destroy()
    p._refresh_mtf()
    assert "K: 30.0" in _texts(p._mtf_f)                                 # 다시 만들어 표시


def test_panel_insufficient_data_shows_data_short(root, monkeypatch):
    ind = {k: _tf(70.0, 60.0) for k in KEYS}
    ind["tf1d"] = {"dir": "↔", "col": "#FFD700", "k": 50.0, "d": 50.0, "elapsed": None, "div": None,
                   "k_series": [], "d_series": []}                       # 봉 부족 — StochRSI 계산 불가 기본값
    p, holder = _panel(root, monkeypatch, ind)
    p._refresh_mtf()
    t = _texts(p._mtf_f)
    assert t.count("데이터 부족") == 1 and "K: 50.0" not in t and t.count("교차 대기") == 0
    holder["ind"] = {k: _tf(70.0, 60.0) for k in KEYS}                   # 데이터가 채워지면 값 표시
    p._refresh_mtf()
    assert "데이터 부족" not in _texts(p._mtf_f)


def test_panel_divergence_text_in_row(root, monkeypatch):
    ind = {k: _tf(70.0, 60.0) for k in KEYS}
    ind["tf5"] = _tf(25.0, 15.0, div="bull")
    p, holder = _panel(root, monkeypatch, ind)
    p._refresh_mtf()
    root.update()
    h = p._mtf_f.winfo_reqheight()
    assert [x for x in _texts(p._mtf_f) if "다이버전스" in x] == ["⚡ 상승 다이버전스 · 가격↓ StochRSI↑ 반등 가능"]
    holder["ind"] = {k: _tf(70.0, 60.0, div="bear") for k in KEYS}       # 7개 모두여도 높이 그대로 (기존: 요약이 탭 아래로 넘침)
    p._refresh_mtf()
    root.update()
    assert p._mtf_f.winfo_reqheight() == h
    holder["ind"] = {k: _tf(70.0, 60.0) for k in KEYS}
    p._refresh_mtf()
    root.update()
    assert not [r for r in p._mtf_rows if r["div"].winfo_ismapped()]


def test_panel_days_display_keeps_data_format(root, monkeypatch):
    ind = {k: _tf(70.0, 60.0) for k in KEYS}
    ind["tf1d"] = _tf(90.0, 80.0, elapsed="240시간 전", since_sec=240 * 3600 + 30)
    p, _ = _panel(root, monkeypatch, ind)
    p._refresh_mtf()
    t = _texts(p._mtf_f)
    assert "10일 전" in t and "240시간 전" not in t
    assert ind["tf1d"]["elapsed"] == "240시간 전"                        # 엔진·백테스트 공용 값은 그대로
