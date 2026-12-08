"""
tests/middle/test_mtf_fixes.py
2열 MTF Stoch RSI 재점검(2026-12-07) 결함 수정 회귀 테스트
 M1  Sort by Sharp(MTF 탭)·4TF(Macro 탭)로 START — 보이는 탭에 '1열 클릭' 안내
 M2  K−D 0.5~2: 직전 봉보다 차이가 줄면 '교차 수렴 중', 교차 직후·벌어지는 중이면 '형성 중'
 M3  경과 시간 글자를 1초마다 방향 시작 시각(since)부터 다시 계산 (데이터 갱신 사이 1분 늦음 방지)
 경계값  화면 신호도 엔진 방향과 같은 K−D ≥ 2
 경과 색  그 분봉 기준 6봉·36봉 (5분봉 = 기존 30분·3시간)
 하한값  받은 봉 전체가 같은 방향이면 '≥' 표시
 중복  StochRSI.calculate = calculate_with_series 결과 · 상세 갱신·STAGE3 tf dict 생성 한 함수(_stoch_tf_dict)
네트워크 요청 없음.
"""
import math
import random
import time
import tkinter as tk

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.middle_panel as mp_mod
import middle.widget.panel_col2 as pc
import middle.widget.shared_context as _ctx
from bottom_engine.models import StrategyParams
from middle.col2_chart_indicators.divergence_detector import DivergenceDetector
from middle.col2_chart_indicators.mtf_stochrsi import StochRSI
from middle.data.blacklist import BlacklistManager
from middle.data.data_manager import MiddleDataManager, _state_elapsed, _state_since, _stoch_tf_dict
from middle.models import OHLCVBar
from middle.widget.constants import DIM_TEXT, ORANGE, POSITIVE, YELLOW
from middle.widget.middle_panel import MiddlePanel

M = 60_000


def _bars(closes, span=M, t0=1_700_000_000_000):
    return [OHLCVBar(t0 + i * span, c, c * 1.001, c * 0.999, c, 1.0, 1.0, t0 + (i + 1) * span - 1)
            for i, c in enumerate(closes)]


def _wave(n, seed=3):
    rnd = random.Random(seed)
    return [100 + 5 * math.sin(i / 6) + rnd.uniform(-0.8, 0.8) for i in range(n)]


# ── 경계값 · M2 신호 문구 ─────────────────────────────────────────
@pytest.mark.parametrize("k, d", [(52.0, 50.0), (50.0, 52.0)])
def test_boundary_spread_2_matches_engine_direction(k, d):
    score, text, _ = pc._Col2Mixin._mtf_signal(k, d)
    direction = StochRSI._classify(k, d)
    assert direction in ("▲", "▼") and score != 0                        # 기존: 정확히 2면 화살표 ▲·문구 '수렴 중'
    assert ("골든" in text) == (direction == "▲")


@pytest.mark.parametrize("diff, prev, text", [
    (1.0, 1.5, "교차 수렴 중 ↓"), (-1.0, -1.5, "교차 수렴 중 ↑"),         # 차이 줄어듦
    (1.5, 1.0, "골든크로스 형성 중"), (-1.5, -1.0, "데드크로스 형성 중"),   # 차이 벌어짐
    (0.8, -1.0, "골든크로스 형성 중"), (-0.8, 1.0, "데드크로스 형성 중"),   # 직전 봉 반대쪽 — 방금 교차
    (1.0, None, "교차 수렴 중 ↓"), (0.3, 1.0, "교차 대기"),
])
def test_m2_converging_vs_forming(diff, prev, text):
    assert pc._Col2Mixin._mtf_signal(50.0 + diff, 50.0, prev)[1:] == (text, YELLOW)


def test_m2_label_matches_actual_gap_change_on_series():
    bars = _bars(_wave(600))
    seen = {"수렴": 0, "형성": 0}
    for j in range(200, 600):
        r, ks = StochRSI.calculate_with_series(bars[j - 199:j])
        tf = _stoch_tf_dict(r, bars[j - 199:j], ks, 0)
        prev = pc._Col2Mixin._mtf_prev_diff(tf)
        text = pc._Col2Mixin._mtf_signal(r.k, r.d, prev)[1]
        diff = r.k - r.d
        if "수렴" in text:
            seen["수렴"] += 1
            assert prev * diff > 0 and abs(diff) <= abs(prev)              # 실제로 줄어드는 중 (기존: 약 20% 아님)
        elif "형성" in text:
            seen["형성"] += 1
            assert prev * diff <= 0 or abs(diff) > abs(prev)
    assert seen["수렴"] and seen["형성"]


# ── 경과 시간 (하한·색·1초 갱신) ───────────────────────────────────
def test_since_floor_when_whole_series_same_direction():
    bars = _bars(_wave(199))
    ks_up = [3.0 * i for i in range(50)]                                  # K가 줄곧 D보다 3 위 — 받은 봉 전체 ▲
    since = _state_since(bars, ks_up)
    pairs = len(ks_up) - StochRSI.SMOOTH_D + 1
    assert since == (bars[len(bars) - pairs].close_time + 1, True)       # 받은 첫 봉 = 하한
    ks_turn = [3.0 * i for i in range(25)] + [72.0 - 3.0 * i for i in range(25)]   # 중간에 ▼로 바뀜
    s2 = _state_since(bars, ks_turn)
    assert s2 is not None and s2[1] is False
    r, ks = StochRSI.calculate_with_series(bars)
    now = bars[-1].close_time + 1
    tf = _stoch_tf_dict(r, bars, ks, now)
    s3 = _state_since(bars, ks)
    assert tf["since"] == (s3[0] if s3 else None) and tf["since_floor"] == bool(s3 and s3[1])
    assert tf["elapsed"] == _state_elapsed(bars, ks, now)                # 엔진 문자열 그대로
    assert pc._Col2Mixin._mtf_time_text(47 * 86400, True) == "≥ 47일 전"
    assert pc._Col2Mixin._mtf_time_text(10 * 86400 + 5, False) == "10일 전"


@pytest.mark.parametrize("key, sec, col", [
    ("tf5", 30 * 60, POSITIVE), ("tf5", 3 * 3600, "#8ad7b5"), ("tf5", 3 * 3600 + 60, DIM_TEXT),   # 5분봉 = 기존 기준
    ("tf1", 30 * 60, "#8ad7b5"), ("tf1", 40 * 60, DIM_TEXT),            # 1분봉 30·40봉 — 기존: 30분이라 신호색
    ("tf1d", 2 * 3600, POSITIVE),                                       # 1일봉 같은 봉 안 — 기존: 2시간이라 옅은 색
])
def test_time_colour_relative_to_timeframe(key, sec, col):
    assert pc._Col2Mixin._mtf_time_col(sec * 1000 / pc._Col2Mixin._MTF_TF_MS[key], POSITIVE) == col


@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    yield r
    r.destroy()


def _mtf_panel(root, monkeypatch, ind):
    monkeypatch.setattr(pc, "get_ind", lambda s: ind)
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._mtf_f = tk.Frame(p)
    p._mtf_f.pack(fill="both", expand=True)
    p._sel_var = tk.StringVar(root, "ABCUSDT")
    p._app_state = "ANALYSIS"
    root.update()
    return p


def test_m3_elapsed_text_ticks_without_data_update(root, monkeypatch):
    now = [1_800_000_000_000.0]
    monkeypatch.setattr(pc.time, "time", lambda: now[0] / 1000)
    tf = {"dir": "▲", "col": POSITIVE, "k": 70.0, "d": 60.0, "elapsed": "방금", "div": None,
          "since": now[0] - 58_000, "since_floor": False, "k_series": [70.0] * 5, "d_series": [60.0] * 5}
    ind = {k: dict(tf) for k in ("tf1", "tf3", "tf5", "tf15", "tf1h", "tf4h", "tf1d")}
    p = _mtf_panel(root, monkeypatch, ind)
    p._refresh_mtf()
    assert p._mtf_rows[0]["time"].cget("text") == "방금"
    now[0] += 3_000
    p._tick_mtf_time()                                                  # 데이터 갱신 없이 1초 갱신만
    assert p._mtf_rows[0]["time"].cget("text") == "1분 전"               # 기존: 다음 데이터 갱신까지 '방금'
    now[0] += 10 * 60_000
    p._tick_mtf_time()
    assert p._mtf_rows[0]["time"].cget("text") == "11분 전" and p._mtf_rows[0]["time"].cget("fg") == "#8ad7b5"   # 1분봉 11봉 = 옅은 색


def test_m3_live_tick_calls_mtf_time_only_on_mtf_tab(root, monkeypatch):
    p = _mtf_panel(root, monkeypatch, {})
    p._chart_f = tk.Frame(p)
    calls = []
    p._tick_mtf_time = lambda: calls.append(1)
    p._refresh_chart = lambda: calls.append("chart")
    monkeypatch.setattr(p, "after", lambda ms, fn: None)
    p._cur_chart_tab = "mtf"
    p._chart_live_tick()
    p._cur_chart_tab = "macro"
    p._chart_live_tick()
    assert calls == [1]


# ── M1 START 안내 (실제 MiddlePanel) ────────────────────────────
@pytest.fixture()
def panel(root, monkeypatch, tmp_path):
    monkeypatch.setattr(dm_mod.StrategyLoader, "load_or_default",
                        staticmethod(lambda mode: StrategyParams(sort_mode=mode, use_macro=False)))
    m = MiddleDataManager()
    for name in ("request_selected", "start_auto_refresh", "stop_auto_refresh", "clear_selected", "set_sort_mode"):
        setattr(m, name, lambda *a: None)
    bl = BlacklistManager(tmp_path / "bl.json")
    for mod in (mp_mod, _ctx):
        monkeypatch.setattr(mod, "_data_mgr", m)
        monkeypatch.setattr(mod, "_bl_mgr", bl)
    p = MiddlePanel(root)
    p.pack(fill="both", expand=True)
    root.update()
    return p


class _Popup:
    def destroy(self):
        pass


def _guides(f):
    return [w for w in f.winfo_children() if isinstance(w, tk.Label) and "1열에서" in w.cget("text")]


@pytest.mark.parametrize("mode, tab, frame", [("Sharp rise", "mtf", "_mtf_f"), ("Sharp decline", "mtf", "_mtf_f"),
                                              ("4TF Optimization", "macro", "_macro_f")])
def test_m1_start_with_mtf_or_macro_tab_shows_guide(panel, mode, tab, frame):
    p = panel
    p._select_sort(mode, _Popup())
    assert p._app_state == "IDLE" and p._cur_chart_tab == tab and not _guides(getattr(p, frame))
    p.on_app_start()
    assert len(_guides(getattr(p, frame))) == 1                         # 기존: 보이는 탭이 빈 화면
    p._switch_chart_tab("chart")
    p._switch_chart_tab(tab)
    assert len(_guides(getattr(p, frame))) == 1                         # 탭을 다시 눌러도 중복 안내 없음
    p.on_app_stop()
    assert not _guides(getattr(p, frame)) and not _guides(p._chart_f)    # STOP 뒤(IDLE) 안내 없음 (12-06 A7과 같음)


# ── 중복 통합 ──────────────────────────────────────────────────
def test_calculate_equals_calculate_with_series():
    for n in (0, 35, 36, 80, 199):
        bars = _bars(_wave(max(n, 1)))[:n]
        assert StochRSI.calculate(bars) == StochRSI.calculate_with_series(bars)[0]


def test_stoch_tf_dict_single_builder_fields():
    bars = _bars(_wave(199))
    r, ks = StochRSI.calculate_with_series(bars)
    now = bars[-1].close_time + 1 + 125_000
    tf = _stoch_tf_dict(r, bars, ks, now, [1.0, 2.0])
    ds = StochRSI._sma(ks, StochRSI.SMOOTH_D)
    assert (tf["dir"], tf["k"], tf["d"]) == (r.direction, r.k, r.d)
    assert tf["elapsed"] == _state_elapsed(bars, ks, now) and tf["div"] == DivergenceDetector.detect(bars, ks)
    assert tf["k_series"] == ks[-40:] and tf["d_series"] == ds[-40:] and tf["recent_volumes"] == [1.0, 2.0]
    empty = _stoch_tf_dict(None)
    assert empty["k_series"] == [] and empty["since"] is None and empty["elapsed"] is None
