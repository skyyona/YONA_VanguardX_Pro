"""
tests/middle/test_col1_ui_blacklist_fixes.py
1열 재점검(2026-12-06) 화면·Blacklist 결함 수정 회귀 테스트
 H1  선택 행 — 행 배경을 쓰는 특수 칸(M4·추세 단계·Pending 배지·남은시간)도 선택색, 고유 색 칸(신규 배지)만 유지
 H2  휠 스크롤 목표 상한 = 실제 맨 아래 위치(1 − 보이는 비율)
 m1  Time Fix 해제 후 50ms 안에 다시 켜면 예약된 재정렬 취소
 m2  START 전(IDLE)에는 Time Fix 켜지 않음
 m3  현재 Sort by 재선택 — Time Fix 해제·재생성 없음
 m4  Pending 유형 배지 클릭 = 행 클릭
 m5  상장 24시간 미만(상장일을 알 때) '신규0일' 배지
 H5·H6 데이터 갱신이 멈춰 있을 때(START 전·STOP 뒤) 5분 자동 감지가 exchangeInfo 1회 조회
 m6  Pending Listing 모드에서 Pending 종목 해제 → 1열 재생성
 m7  자동 해제·수동 Release 뒤 목록에 남은 종목의 ☑ 체크 유지
 m8  5분 자동 감지 때 Blacklist Change% 갱신
 m9  형식이 틀린 항목(str 아닌 값·소문자/공백 심볼)은 손상 항목으로 제외 — 1열 빈 화면 방지
네트워크 요청 없음 (DataManager 미시작·조회 함수 대역). 블랙리스트 파일은 tmp_path만 사용.
"""
import json
import queue
import time
import tkinter as tk
import tkinter.ttk as ttk
import types

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.middle_panel as mp_mod
import middle.widget.panel_col1 as pc
import middle.widget.shared_context as _ctx
from bottom_engine.models import StrategyParams
from middle.col1_ranking.ranking.pending_listing import PendingEntry
from middle.data.blacklist import BlacklistManager
from middle.data.data_manager import MiddleDataManager
from middle.models import SymbolTicker
from middle.widget.constants import DARK_SEL, NEW_BG, GOLD_ROW_BG, PLAYER_SHORT_ROW_BG
from middle.widget.middle_panel import MiddlePanel

_NOW_MS = int(time.time() * 1000)


@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.withdraw()
    yield r
    r.destroy()


def _dm(n=150):
    m = MiddleDataManager()
    tks = [SymbolTicker(f"S{i}USDT", 100.0, 0.0, 10.0 - i * 0.05, 1e9 - i, 101.0, 99.0) for i in range(n)]
    m._tickers, m._sorted_tickers = list(tks), list(tks)
    m._tkr_map = {t.symbol: t for t in tks}
    m._vol_rank = {t.symbol: i + 1 for i, t in enumerate(tks)}
    # S1 = 상장 3시간(24시간 미만) · S6 = 5일 · 나머지 상장일 미상
    m._onboard_map = {"S1USDT": _NOW_MS - 3 * 3600_000, "S6USDT": _NOW_MS - 5 * 86400_000 - 3600_000}
    m.fetches = 0
    def _fetch_pending():
        m.fetches += 1
    m.fetch_pending_listings = _fetch_pending
    for name in ("request_selected", "start_auto_refresh", "stop_auto_refresh", "clear_selected"):
        setattr(m, name, lambda *a: None)
    return m


@pytest.fixture()
def panel(root, monkeypatch, tmp_path):
    """실제 MiddlePanel (1열 행 생성·선택·Time Fix 실제 코드) — Gold = S2, Player 숏(태그) = S3."""
    monkeypatch.setattr(dm_mod.StrategyLoader, "load_or_default",
                        staticmethod(lambda mode: StrategyParams(sort_mode=mode, use_macro=False)))
    m = _dm()
    bl = BlacklistManager(tmp_path / "bl.json")
    for mod in (mp_mod, _ctx):
        monkeypatch.setattr(mod, "_data_mgr", m)
        monkeypatch.setattr(mod, "_bl_mgr", bl)
    monkeypatch.setattr(pc, "get_player_map",
                        lambda syms: {"S3USDT": {"direction": "short", "tags": [("TAG", "#ff5555", 80)]}})
    monkeypatch.setattr(pc.GoldRanking, "get_top1", staticmethod(lambda pm=None, syms=None: "S2USDT"))
    p = MiddlePanel(root)
    p.pack(fill="both", expand=True)
    p._do_refresh_immediate = lambda: None
    p._app_state = "RANKING"
    p._rebuild_ranking_rows()
    root.update()
    p.dm = m
    return p


def _cells(p, i):
    f, s = p._row_frames[i]
    return {"frame": f.cget("bg"), "M4": p._m4_labels[s].cget("bg"),
            "ph_f": p._phase_labels[s][0].cget("bg"), "ph_lbl": p._phase_labels[s][1].cget("bg")}


def _idx(p, sym):
    return [s for _, s in p._row_frames].index(sym)


def _new_badges(p, i):
    return [w for w in p._special[i] if isinstance(w, tk.Label) and w.cget("bg") == NEW_BG]


# ── H1 선택 행 ───────────────────────────────────────────────
@pytest.mark.parametrize("sym, orig", [("S2USDT", GOLD_ROW_BG), ("S3USDT", PLAYER_SHORT_ROW_BG)])
def test_h1_select_and_deselect_recolor_all_row_cells(panel, sym, orig):
    i = _idx(panel, sym)
    panel._on_select(sym, i)
    assert set(_cells(panel, i).values()) == {DARK_SEL}          # 기존: M4·추세 단계 칸은 원래 색
    panel._app_state = "RANKING"
    panel._on_select(panel._row_frames[0][1], 0)                 # 다른 행 선택 → 이 행 선택 해제
    assert set(_cells(panel, i).values()) == {orig}


def test_h1_new_badge_keeps_own_color(panel):
    i = _idx(panel, "S1USDT")
    panel._on_select("S1USDT", i)
    assert set(_cells(panel, i).values()) == {DARK_SEL}
    assert [b.cget("bg") for b in _new_badges(panel, i)] == [NEW_BG]


def test_h1_restore_after_rebuild_in_analysis(panel):
    panel._app_state = "ANALYSIS"
    panel._sel_var.set("S3USDT")
    panel._rebuild_ranking_rows()
    assert set(_cells(panel, _idx(panel, "S3USDT")).values()) == {DARK_SEL}


def test_h1_and_m4_pending_row(panel, monkeypatch):
    monkeypatch.setattr(panel, "_start_pending_load", lambda: None)
    panel._select_sort("Pending Listing", tk.Toplevel(panel))
    panel._pending_cache = [PendingEntry("AAAUSDT", "AAA", _NOW_MS + 7200_000, "COIN", [], 1.5),
                            PendingEntry("BBBUSDT", "BBB", _NOW_MS + 9200_000, "COIN", ["DeFi"], 2.5)]
    panel._pending_status = "ok"
    panel._rebuild_ranking_rows()
    panel.update()
    f1, _ = panel._row_frames[1]
    sf = f1.winfo_children()[1]
    badge = sf.winfo_children()[1]
    rem_lbl = f1.winfo_children()[3].winfo_children()[0]
    assert badge.bind("<Button-1>")                              # m4 기존: 배지 클릭 바인딩 없음
    panel._sel_idx = -1
    badge.event_generate("<Button-1>")
    panel.update()
    assert panel._sel_idx == 1 and f1.cget("bg") == DARK_SEL
    assert badge.cget("bg") == DARK_SEL and rem_lbl.cget("bg") == DARK_SEL   # H1 기존: 배지·남은시간 칸은 원래 색


# ── H2 휠 스크롤 ─────────────────────────────────────────────
def test_h2_wheel_target_capped_at_real_bottom():
    p = MiddlePanel.__new__(MiddlePanel)
    p._rank_cv = types.SimpleNamespace(winfo_height=lambda: 269, yview=lambda: (0.931, 1.0))
    p._inner = types.SimpleNamespace(winfo_height=lambda: 3900)
    p._scroll_animating, p._scroll_target, p._scroll_current = True, 0.931, 0.931
    for _ in range(10):                                          # 맨 아래에서 빠르게 아래로
        p._on_wheel_scroll(types.SimpleNamespace(delta=-120))
    assert p._scroll_target == pytest.approx(0.931)             # 기존: 1.0까지 쌓임
    for _ in range(2):                                           # 위로 2칸 = 6행
        p._on_wheel_scroll(types.SimpleNamespace(delta=120))
    assert p._scroll_target == pytest.approx(0.931 - 6 * 38 / 3900)


# ── Time Fix ────────────────────────────────────────────────
def test_m1_reenable_within_50ms_cancels_rebuild(panel):
    panel._toggle_time_fix()                                     # 켬
    first = panel._row_frames[0][0]
    panel._toggle_time_fix()                                     # 끔 → 50ms 뒤 재정렬 예약
    panel._toggle_time_fix()                                     # 바로 다시 켬
    end = time.time() + 0.2
    while time.time() < end:
        panel.update()
    assert panel._time_fixed and panel._row_frames[0][0] is first   # 기존: 켠 상태에서 재생성
    panel._toggle_time_fix()


def test_m1_normal_off_still_rebuilds(panel):
    panel._toggle_time_fix()
    first = panel._row_frames[0][0]
    panel._toggle_time_fix()
    end = time.time() + 0.2
    while time.time() < end:
        panel.update()
    assert not panel._time_fixed and panel._row_frames[0][0] is not first


def test_m2_time_fix_blocked_in_idle(panel):
    panel._app_state = "IDLE"
    panel._toggle_time_fix()
    assert not panel._time_fixed and not panel._timer_running


def test_m3_reselect_same_mode_keeps_time_fix(panel):
    panel._toggle_time_fix()
    first = panel._row_frames[0][0]
    panel._select_sort("24h Ticker", tk.Toplevel(panel))
    panel.update()
    assert panel._time_fixed and panel._row_frames[0][0] is first   # 기존: 해제·재생성
    panel._toggle_time_fix()


def test_m3_pending_reselect_still_refetches(panel):
    panel._select_sort("Pending Listing", tk.Toplevel(panel))
    n = panel.dm.fetches
    panel._select_sort("Pending Listing", tk.Toplevel(panel))
    end = time.time() + 0.3
    while time.time() < end and panel.dm.fetches == n:
        panel.update()
    assert panel.dm.fetches == n + 1
    panel._cancel_pending_refresh()


# ── m5 신규 배지 ─────────────────────────────────────────────
def test_m5_new_badge_under_24h_only_when_listing_known(panel):
    assert [b.cget("text") for b in _new_badges(panel, _idx(panel, "S1USDT"))] == [" 신규0일 "]   # 기존: 없음
    assert [b.cget("text") for b in _new_badges(panel, _idx(panel, "S6USDT"))] == [" 신규5일 "]
    assert _new_badges(panel, _idx(panel, "S0USDT")) == []                                       # 상장일 미상


# ── Blacklist 탭 ─────────────────────────────────────────────
def _sym(s, st):
    return {"symbol": s, "status": st}


class _DM:
    """cached_exchange_info = 데이터 갱신 루프가 받은 5분 캐시 · fetch_exchange_info = 새 조회."""
    def __init__(self, running, cached=None, live=None):
        self._running, self.cached, self.live, self.fetches, self.tk = running, cached, live, 0, {}

    def cached_exchange_info(self):
        return self.cached

    def fetch_exchange_info(self):
        self.fetches += 1
        return self.live

    def get_ticker(self, s):
        return self.tk.get(s)


@pytest.fixture()
def blp(root, monkeypatch, tmp_path):
    """Blacklist 탭 부분 패널 — 작업 스레드 결과는 큐로 받아 메인 스레드에서 실행."""
    bl = BlacklistManager(tmp_path / "bl.json")
    monkeypatch.setattr(_ctx, "_bl_mgr", bl)
    q = queue.SimpleQueue()
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p._checked_settling, p._checked_blacklist = set(), set()
    p._settling_cache, p._settling_status = [], "loading"
    p._row_frames, p._sort_mode, p._pending_cache = [], "24h Ticker", []
    p._t_tree = ttk.Treeview(root, columns=("rank", "check", "symbol", "change", "status"), show="headings")
    p._b_tree = ttk.Treeview(root, columns=("rank", "check", "symbol", "change", "added", "status"), show="headings")
    p._post = lambda fn, *a: q.put((fn, a))
    p.after = lambda ms, fn: None
    p._set_header_message = lambda m: None
    p._assigned_sym = None
    p.calls = []
    p._release_time_fix_for_rebuild = lambda: p.calls.append("timefix")
    p._rebuild_ranking_rows = lambda: p.calls.append("rebuild")

    def drain():
        """작업 스레드가 넘긴 화면 작업 1건 실행 — 3초 안에 없으면 False (조회·전달이 없었음)."""
        try:
            fn, a = q.get(timeout=3)
        except queue.Empty:
            return False
        fn(*a)
        return True
    p.drain = drain
    p.bl = bl
    return p


def _rows(tree):
    return [tuple(tree.item(r, "values")[1:4]) for r in tree.get_children()]


def test_h5_pre_start_fetch_failure_retried_by_auto_refresh(blp, monkeypatch):
    dm = _DM(running=False, live=None)
    monkeypatch.setattr(_ctx, "_data_mgr", dm)
    blp._load_settling_data()
    assert blp.drain()
    assert blp._settling_status == "failed"
    dm.live = {"symbols": [_sym("HUSDT", "TRADING_HALT")]}       # 네트워크 복구
    blp._auto_settling_refresh()
    assert blp.drain()                                            # 기존: 5분 자동 감지가 다시 조회하지 않음
    assert blp._settling_status == "ok" and [r[1] for r in _rows(blp._t_tree)] == ["HUSDT"]   # 기존: 재조회 없음


def test_h6_after_stop_fetches_fresh_and_running_reuses_cache(blp, monkeypatch):
    blp.bl.add("RUSDT", status="SETTLING")
    snap = {"symbols": [_sym("AUSDT", "TRADING"), _sym("BUSDT", "SETTLING"), _sym("RUSDT", "SETTLING")]}
    live = {"symbols": [_sym("AUSDT", "TRADING_HALT"), _sym("BUSDT", "SETTLING"), _sym("RUSDT", "TRADING")]}
    dm = _DM(running=False, cached=snap, live=live)
    monkeypatch.setattr(_ctx, "_data_mgr", dm)
    blp._auto_settling_refresh()
    assert blp.drain()
    assert dm.fetches == 1
    assert [r[1] for r in _rows(blp._t_tree)] == ["AUSDT", "BUSDT"]   # 기존: STOP 시점 목록 고정
    assert not blp.bl.is_blacklisted("RUSDT")                          # 지금 거래 중 → 자동 해제 (기존 규칙)
    dm._running = True
    blp._auto_settling_refresh()
    assert dm.fetches == 1                                             # 자동 갱신 중 — 새 조회 없음


@pytest.mark.parametrize("mode, calls", [("Pending Listing", ["timefix", "rebuild"]), ("24h Ticker", [])])
def test_m6_pending_release_rebuilds_only_in_pending_mode(blp, monkeypatch, mode, calls):
    monkeypatch.setattr(_ctx, "_data_mgr", _DM(running=True))
    blp.bl.add("NEWUSDT", status="MANUAL")
    blp._sort_mode, blp._pending_cache = mode, [types.SimpleNamespace(symbol="NEWUSDT")]
    blp._refresh_blacklist_ui()
    blp._checked_blacklist.add("NEWUSDT")
    blp._release_from_blacklist()
    assert not blp.bl.is_blacklisted("NEWUSDT") and blp.calls == calls


def test_m7_checks_kept_after_auto_and_manual_release(blp, monkeypatch):
    monkeypatch.setattr(_ctx, "_data_mgr", _DM(running=True))
    for s, st in (("XUSDT", "SETTLING"), ("YUSDT", "SETTLING"), ("ZUSDT", "MANUAL")):
        blp.bl.add(s, status=st)
    blp._refresh_blacklist_ui()
    blp._checked_blacklist.add("YUSDT")
    blp._apply_exchange_info({"symbols": [_sym("XUSDT", "TRADING"), _sym("YUSDT", "SETTLING"),
                                          _sym("SUSDT", "SETTLING"), _sym("TUSDT", "SETTLING")]})
    assert blp._checked_blacklist == {"YUSDT"}                                    # 기존: 자동 해제 때 모두 풀림
    assert [(r[1], r[0]) for r in _rows(blp._b_tree)] == [("YUSDT", "☑"), ("ZUSDT", "☐")]
    blp._checked_settling.add("SUSDT")
    blp._checked_blacklist = {"ZUSDT"}
    blp._release_from_blacklist()
    assert blp._checked_settling == {"SUSDT"}                                     # 기존: 수동 Release 때 풀림
    assert ("☑", "SUSDT") in [(r[0], r[1]) for r in _rows(blp._t_tree)]


def test_m8_change_refreshed_on_auto_cycle(blp, monkeypatch):
    dm = _DM(running=True)
    dm.tk["MUSDT"] = SymbolTicker("MUSDT", 1.0, 0.0, 1.5, 1.0, 1.0, 1.0)
    monkeypatch.setattr(_ctx, "_data_mgr", dm)
    blp.bl.add("MUSDT", status="MANUAL")
    blp._refresh_blacklist_ui()
    assert _rows(blp._b_tree)[0][2] == "+1.50%"
    dm.tk["MUSDT"] = SymbolTicker("MUSDT", 1.0, 0.0, -3.25, 1.0, 1.0, 1.0)
    blp._auto_settling_refresh()
    assert _rows(blp._b_tree)[0][2] == "-3.25%"                                   # 기존: +1.50% 고정


@pytest.mark.parametrize("bad", [
    {"symbol": "BUSDT", "added_utc": None, "status": "SETTLING", "reason": ""},
    {"symbol": "btcusdt ", "added_utc": "2026-01-01 00:00 UTC", "status": "MANUAL", "reason": ""},
])
def test_m9_malformed_entry_skipped_with_warning(tmp_path, bad):
    p = tmp_path / "bl.json"
    p.write_text(json.dumps([{"symbol": "AUSDT", "added_utc": "2026-01-01 00:00 UTC", "status": "SETTLING", "reason": ""},
                             bad]), encoding="utf-8")
    m = BlacklistManager(p)
    assert [e.symbol for e in m.get_all()] == ["AUSDT"]                           # 기존: get_all TypeError·소문자 통과
    assert m.load_error == "블랙리스트 손상 항목 1건 제외"
    m.add("XRPUSDT", status="MANUAL")
    assert list((tmp_path / "Blacklist_Backup").glob("*.json"))                   # 원본 백업 — 경고 없이 버리지 않음
