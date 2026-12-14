"""
tests/middle/test_col2_audit_fixes.py
2열 통합 점검 C2~C5 — 현재 값 아닌 지표 '갱신 대기' · 3열 오류와 2열 갱신 분리 · NEUTRAL 색 · 실시간 봉 없는 차트 표시. 네트워크 없음.
"""
import logging
import time
import tkinter as tk

import pytest

import middle.widget.panel_col2 as pc
from middle.col2_chart_indicators.macro_4tf_entry import MacroFourTFEntry
from middle.widget.constants import DIM_TEXT, NEGATIVE, ORANGE, POSITIVE, YELLOW
from middle.widget.middle_panel import MiddlePanel

KEYS = ("tf1", "tf3", "tf5", "tf15", "tf1h", "tf4h", "tf1d")


@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.geometry("700x500+20+20")
    yield r
    r.destroy()


def _tf(k=70.0, d=60.0, el="10시간 전"):
    dr = "▲" if k - d >= 2 else ("▼" if d - k >= 2 else "↔")
    return {"dir": dr, "col": "#4EA1FF", "k": k, "d": d, "elapsed": el if dr != "↔" else None, "div": None,
            "since": time.time() * 1000 - 36e6, "since_floor": False, "k_series": [k] * 5, "d_series": [d] * 5}


def _panel(root, monkeypatch, age_sec=30.0, ready=True):
    h = {"ind": dict({k: _tf() for k in KEYS}, _data_ready=ready), "last": int((time.time() - age_sec) * 1000)}
    monkeypatch.setattr(pc, "get_ind", lambda s: h["ind"])
    monkeypatch.setattr(pc, "get_last_close", lambda s, tf: h["last"])
    monkeypatch.setattr(pc, "m4_use_macro", lambda: True)
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._mtf_f, p._macro_f, p._chart_f = tk.Frame(p), tk.Frame(p), tk.Frame(p)
    p._sel_var, p._tf_var = tk.StringVar(root, "ABCUSDT"), tk.StringVar(root, "5분봉")
    p._tf_btns = [tk.Radiobutton(p) for _ in p._TF_MAP]
    p._app_state, p._cur_chart_tab = "ANALYSIS", "mtf"
    return p, h


def _texts(w):
    out = []
    for c in w.winfo_children():
        if isinstance(c, tk.Label):
            out.append(c.cget("text"))
        out += _texts(c)
    return out


@pytest.mark.parametrize("age,ready", [(30.0, False), (600.0, True)])
def test_not_current_shows_wait_not_old_values(root, monkeypatch, age, ready):
    p, _ = _panel(root, monkeypatch, age, ready)
    p._refresh_mtf(); p._refresh_macro(); p._refresh_tf_buttons()
    m, c = _texts(p._mtf_f), _texts(p._macro_f)
    assert m.count("갱신 대기") == 7 and "K: 70.0" not in m and "데이터 부족" not in m
    assert "엔진 거시 — · 갱신 대기" in c and "  1M 갱신 대기" in c and not any("정렬 4/4" in x or "데이터 부족" in x for x in c)
    assert p._macro_w["g_val"][2] == "갱신 대기"
    assert all("—" in b.cget("text") for b in p._tf_btns)


def test_current_values_unchanged(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, 170.0)
    p._refresh_mtf(); p._refresh_macro()
    assert _texts(p._mtf_f).count("K: 70.0") == 7 and "  4TF 롱 정렬 4/4" in _texts(p._macro_f)


def test_tick_switches_when_updates_stop_and_resume(root, monkeypatch):
    p, h = _panel(root, monkeypatch)
    p._refresh_mtf()
    h["last"] -= 600_000                      # 갱신 콜백 없이 봉만 오래됨
    p._tick_col2_current()
    assert _texts(p._mtf_f).count("갱신 대기") == 7
    h["last"] += 600_000
    p._tick_col2_current()
    assert _texts(p._mtf_f).count("K: 70.0") == 7


@pytest.mark.parametrize("name", ["_on_data_ready", "_on_klines_ready"])
def test_col3_error_does_not_stop_col2(root, monkeypatch, caplog, name):
    p, _ = _panel(root, monkeypatch)
    p._data_ready_after_ids, ran = {}, []
    p._refresh_mtf = lambda: ran.append(1)

    def boom():
        raise RuntimeError("x")
    p._do_refresh_detail = boom
    with caplog.at_level(logging.ERROR):
        getattr(p, name)(*(("ABCUSDT",) if name == "_on_data_ready" else ()))
        end = time.time() + 2
        while not ran and time.time() < end:
            root.update(); time.sleep(0.01)
    assert ran == [1] and any("3열 갱신 오류" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("k1h,others,color", [(60.0, 50.0, YELLOW), (40.0, 50.0, YELLOW)])
def test_neutral_score_is_yellow(k1h, others, color):
    ind = {k: _tf(others, 50.0) for k in KEYS}
    ind["tf1h"] = _tf(k1h, 50.0)
    sq = MacroFourTFEntry.analyze_from_ind(ind).signal_quality
    assert sq.score != 0 and (sq.direction, sq.score_color) == ("NEUTRAL", color)


def test_directional_score_color():
    up = MacroFourTFEntry.analyze_from_ind({k: _tf(70, 50, "방금") for k in KEYS}).signal_quality
    dn = MacroFourTFEntry.analyze_from_ind({k: _tf(30, 50, "방금") for k in KEYS}).signal_quality
    assert (up.score_color, dn.score_color) == (POSITIVE, NEGATIVE)


def _bars(n, live, skip=()):
    t0 = 1_700_000_100_000 // 300_000 * 300_000
    return [{"t": t0 + i * 300_000, "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.5, "v": 1.0, "live": live and i == n - 1}
            for i in range(n) if i not in skip]


@pytest.mark.parametrize("bars,title,box", [
    (_bars(80, True), "ABCUSDT  5분봉", POSITIVE),
    (_bars(80, False), "ABCUSDT  5분봉  · 실시간 대기 — 마감 종가", DIM_TEXT),
    (_bars(80, True, skip=(70, 71)), "ABCUSDT  5분봉  · 빠진 봉 2개", POSITIVE),
])
def test_chart_marks_missing_live_and_gaps(root, monkeypatch, bars, title, box):
    p, _ = _panel(root, monkeypatch)
    p._cur_chart_tab, p._chart_cv = "chart", None
    p._chart_f.pack(fill="both", expand=True)
    monkeypatch.setattr(pc, "get_chart_bars", lambda s, i: bars)
    monkeypatch.setattr(pc, "set_chart_symbol", lambda s: None)
    root.update(); p._refresh_chart(); root.update()
    cv = p._chart_cv
    t = [i for i in cv.find_all() if cv.type(i) == "text" and cv.itemcget(i, "text").startswith("ABCUSDT")]
    assert [cv.itemcget(i, "text") for i in t] == [title]
    assert cv.itemcget(t[0], "fill") == (DIM_TEXT if title.endswith("5분봉") else ORANGE)
    W = p._chart_f.winfo_width()
    prices = [i for i in cv.find_all() if cv.type(i) == "rectangle" and cv.coords(i)[0] == W - 68]
    assert [cv.itemcget(i, "fill") for i in prices] == [box]
