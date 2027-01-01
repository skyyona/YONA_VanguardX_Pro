"""
tests/middle/test_select_without_clear.py
1열 종목 클릭 즉시 전환 (2027-01-01 사용자 결정 — [Clear Coin Analysis] 버튼 삭제, 1열 코드 포함 승인)
  - 분석 중에도 1열 클릭 = 바로 그 종목 분석 · 같은 종목 재클릭 무시 · 연속 클릭은 마지막 종목만 그림 · START 전 클릭 무효
  - 분석 중에도 1열 갱신 (5초 시세·봉 마감 재생성·24h Ticker 5초 재배치) — 선택 강조 유지
  - 분석 중 Pending Listing 행 클릭 → 분석 종료 후 강조만 · 블랙리스트 등록(on_clear_analysis) → 분석 종료 + 1열 재생성
네트워크 요청 없음 (DataManager 미시작·조회 함수 대역). 블랙리스트 파일은 tmp_path만 사용.
"""
import time
import tkinter as tk

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.middle_panel as mp_mod
import middle.widget.panel_col1 as pc
import middle.widget.shared_context as _ctx
from bottom_engine.models import StrategyParams
from middle.data.blacklist import BlacklistManager
from middle.data.data_manager import MiddleDataManager
from middle.models import SymbolTicker
from middle.widget.constants import DARK_SEL
from middle.widget.middle_panel import MiddlePanel


@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.withdraw()
    yield r
    r.destroy()


def _dm(n=30):
    m = MiddleDataManager()
    tks = [SymbolTicker(f"S{i}USDT", 100.0, 0.0, 10.0 - i * 0.05, 1e9 - i, 101.0, 99.0) for i in range(n)]
    m._tickers, m._sorted_tickers = list(tks), list(tks)
    m._tkr_map = {t.symbol: t for t in tks}
    m._vol_rank = {t.symbol: i + 1 for i, t in enumerate(tks)}
    m.calls = []
    m.request_selected = lambda s: m.calls.append(("request", s))
    m.clear_selected = lambda: m.calls.append(("clear",))
    for name in ("start_auto_refresh", "stop_auto_refresh", "fetch_pending_listings"):
        setattr(m, name, lambda *a: None)
    return m


@pytest.fixture()
def panel(root, monkeypatch, tmp_path):
    """실제 MiddlePanel (1열 행 생성·선택·갱신 실제 코드). 클릭 직후 그리기(_do_refresh_immediate)는 호출만 기록."""
    monkeypatch.setattr(dm_mod.StrategyLoader, "load_or_default",
                        staticmethod(lambda mode: StrategyParams(sort_mode=mode, use_macro=False)))
    m = _dm()
    bl = BlacklistManager(tmp_path / "bl.json")
    for mod in (mp_mod, _ctx):
        monkeypatch.setattr(mod, "_data_mgr", m)
        monkeypatch.setattr(mod, "_bl_mgr", bl)
    monkeypatch.setattr(pc, "get_player_map", lambda syms: {})
    monkeypatch.setattr(pc.GoldRanking, "get_top1", staticmethod(lambda pm=None, syms=None: ""))
    p = MiddlePanel(root)
    p.pack(fill="both", expand=True)
    p.drawn = []
    p._do_refresh_immediate = lambda: p.drawn.append(p._sel_var.get())
    p.detail = []
    p._refresh_detail_logged = lambda: p.detail.append(p._sel_var.get())
    p._refresh_chart = p._refresh_mtf = p._refresh_macro = lambda: None
    p._app_state = "RANKING"
    p._sort_mode = "24h Ticker"
    p._rebuild_ranking_rows()
    root.update()
    p.dm, p.root_ = m, root
    return p


def _pump(p, sec=0.05):
    end = time.time() + sec
    while time.time() < end:
        p.root_.update()
        time.sleep(0.005)


def _idx(p, sym):
    return [s for _, s in p._row_frames].index(sym)


def _click(p, sym):
    p._on_select(sym, _idx(p, sym))


def _selected_rows(p):
    return [s for f, s in p._row_frames if f.cget("bg") == DARK_SEL or int(f.cget("highlightthickness")) == 1]


def test_clear_button_removed(panel):
    p = panel
    assert not hasattr(p, "_clear_btn")
    _click(p, "S5USDT")
    _pump(p)
    texts = [w.cget("text") for w in p._action_bar.winfo_children() if isinstance(w, tk.Button)]
    assert not any("Clear" in t for t in texts)                 # 수정 전: '✕  Clear Coin Analysis' 표시


def test_click_in_analysis_switches_directly(panel):
    p = panel
    _click(p, "S5USDT")
    _pump(p)
    assert (p._app_state, p._sel_var.get(), p.drawn) == ("ANALYSIS", "S5USDT", ["S5USDT"])
    _click(p, "S7USDT")                                         # 수정 전: 분석 중 클릭 무시 → S5 그대로
    _pump(p)
    assert (p._app_state, p._sel_var.get(), p.drawn) == ("ANALYSIS", "S7USDT", ["S5USDT", "S7USDT"])
    assert p.dm.calls == [("request", "S5USDT"), ("request", "S7USDT")]   # 선택 해제(clear) 없이 새 종목 요청
    assert _selected_rows(p) == ["S7USDT"]                      # 강조는 새 종목 한 줄만


def test_same_symbol_click_ignored(panel):
    p = panel
    _click(p, "S5USDT")
    _pump(p)
    _click(p, "S5USDT")
    _pump(p)
    assert p.dm.calls == [("request", "S5USDT")] and p.drawn == ["S5USDT"]


def test_rapid_clicks_draw_last_only(panel):
    p = panel
    for s in ("S3USDT", "S4USDT", "S8USDT"):
        _click(p, s)
    _pump(p)
    assert p.drawn == ["S8USDT"] and _selected_rows(p) == ["S8USDT"]
    assert [c[1] for c in p.dm.calls] == ["S3USDT", "S4USDT", "S8USDT"]


def test_click_before_start_ignored(panel):
    p = panel
    p._app_state = "IDLE"
    _click(p, "S5USDT")
    _pump(p)
    assert p.dm.calls == [] and p.drawn == [] and p._app_state == "IDLE"


def test_soft_update_runs_in_analysis(panel):
    p = panel
    _click(p, "S5USDT")
    _pump(p)
    lbl = p._change_labels["S9USDT"]
    lbl.configure(text="옛 값")
    p._soft_update_ranking()                                    # 수정 전: 분석 중 갱신 차단
    _pump(p)
    assert lbl.cget("text") != "옛 값"
    assert _selected_rows(p) == ["S5USDT"]


def test_klines_rebuild_in_analysis_keeps_highlight(panel):
    p = panel
    _click(p, "S5USDT")
    _pump(p)
    old_frames = [f for f, _ in p._row_frames]
    p._on_klines_ready()                                        # 봉 마감(STAGE3) — 수정 전: 분석 중 1열 재생성 안 함
    _pump(p, 0.1)
    assert [f for f, _ in p._row_frames] != old_frames          # 1열 다시 만듦
    assert _selected_rows(p) == ["S5USDT"] and p._sel_idx == _idx(p, "S5USDT")
    assert p.detail and p.detail[-1] == "S5USDT"                # 헤더·3열도 그대로 갱신


def test_klines_rebuild_skipped_while_time_fixed(panel):
    p = panel
    _click(p, "S5USDT")
    _pump(p)
    p._time_fixed = True
    old_frames = [f for f, _ in p._row_frames]
    p._on_klines_ready()
    _pump(p, 0.1)
    assert [f for f, _ in p._row_frames] == old_frames          # Time Fix 중에는 분석 중에도 순서 고정


def test_24h_reorder_keeps_selected_highlight(panel):
    p = panel
    _click(p, "S5USDT")
    _pump(p)
    t = p.dm._tkr_map["S5USDT"]
    t.price_change_pct = 50.0                                   # S5가 24h 변동률 1위로
    p.dm._sorted_tickers = sorted(p.dm._tickers, key=lambda x: -x.price_change_pct)
    p._resort_ts = 0.0
    p._do_soft_ranking_update()                                 # 24h Ticker 5초 재배치
    assert p._row_frames[0][1] == "S5USDT"
    assert _selected_rows(p) == ["S5USDT"] and p._sel_idx == 0  # 수정 전: 재배치가 줄 배경을 다시 칠해 강조가 지워짐
    _click(p, "S9USDT")
    _pump(p)
    assert _selected_rows(p) == ["S9USDT"]                      # 옛 선택 줄 강조가 남지 않음 (선택 위치 갱신)


def test_pending_click_in_analysis_ends_analysis(panel):
    p = panel
    _click(p, "S5USDT")
    p._sort_mode = "Pending Listing"                            # 분석 중 Pending Listing 모드로 바꾼 뒤 행 클릭
    _click(p, "S2USDT")
    _pump(p)
    assert p._app_state == "RANKING" and ("clear",) in p.dm.calls
    assert p.drawn == []                                        # 예약된 옛 종목 그리기 취소
    assert _selected_rows(p) == ["S2USDT"]                      # 강조만
    assert p._sel_var.get() == "S5USDT"                         # 선택 종목으로 남기지 않음 (P8)
    hdr = [w.cget("text") for w in p._hdr_f.winfo_children() if isinstance(w, tk.Label)]
    assert hdr == ["← 1열에서 코인 심볼을 클릭하세요"]
    assert not [w for w in p._action_bar.winfo_children() if hasattr(w, "_is_assign_btn")]


def test_blacklist_end_analysis_rebuilds_col1(panel):
    p = panel
    _click(p, "S5USDT")
    _pump(p)
    old_frames = [f for f, _ in p._row_frames]
    p._time_fixed = True
    p.on_clear_analysis()                                       # 분석 중 종목 블랙리스트 등록 경로
    assert p._app_state == "RANKING" and p.dm.calls[-1] == ("clear",)
    assert p._time_fixed is False and [f for f, _ in p._row_frames] != old_frames
    assert _selected_rows(p) == []
    _click(p, "S6USDT")                                         # 다시 클릭하면 분석 시작
    _pump(p)
    assert (p._app_state, p._sel_var.get()) == ("ANALYSIS", "S6USDT")
