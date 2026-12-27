"""
tests/middle/test_middle_g_fixes.py
중단 모듈 최종 확인 결함 G1~G5 (2026-12-22)
 G1 엔진이 다른 종목을 거래할 때 보는 종목의 엔진 G8 입력(Player 금지 조건·조회 실패 항목)도 STAGE2·3 값으로 갱신
 G2 한 번도 클릭하지 않은 거래량 상위 종목도 클릭 직후 'Player 판정 데이터 미준비'가 아님
 G3 봉 수신이 멈추면 2·3열 위 헤더도 '갱신 대기' · G4 기술 탭 15m RSI 글자가 50과의 비교를 뒤집지 않음
 G5 STOP과 겹친 작업(루프·STAGE·예고·스프레드·랭킹 행·봉 조회·시세 WS)이 비운 캐시에 쓰지 않음
네트워크 없음.
"""
import time
import tkinter as tk
import types

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.panel_col3 as col3
import middle.widget.shared_context as _ctx
from bottom_engine.models import PositionSide, ProhibitionFlags
from bottom_engine.prohibition_settings.prohibition_filter import ProhibitionFilter
from middle.widget.middle_panel import MiddlePanel
from tests.middle.test_deriv_tab import root  # noqa: F401 — fixture
from tests.middle.test_middle_final_fixes import FAR, _tkr, env  # noqa: F401 — fixture

B, ENG = "S003USDT", "S000USDT"
_ALL = ProhibitionFlags(common_hunter=True, long_fomo=True, short_accum=True, common_fr=True,
                        long_short_open=False, short_long_open=False)


@pytest.fixture()
def mkt(env):
    """env + 롱숏·펀딩비·OI 값을 바꿀 수 있는 대역 (OI 조회 기록 status는 실제 OpenInterestFetcher와 같은 모양)."""
    dm, mk = env
    v = types.SimpleNamespace(ls=55.0, fr=0.0001, oi=1.0)
    dm._get_funding = lambda s: None if v.fr is None else types.SimpleNamespace(funding_rate=v.fr, funding_time=0)
    dm._ls_svc = types.SimpleNamespace(fetch=lambda s: None if v.ls is None else types.SimpleNamespace(long_account_pct=v.ls))
    st = {}

    def _oi(s):
        st[s] = (mk.now / 1000, v.oi is not None)
        return (v.oi or 0.0, 2.0)
    dm._oi_svc = types.SimpleNamespace(fetch_changes=_oi, status=st, ok_1h={})
    return dm, mk, v


def _cycle(dm, n=1):
    for _ in range(n):
        dm._refresh_topn_scores(100)
        dm._refresh_topn_klines(100)


def _g8(ind, side=PositionSide.LONG):
    return ProhibitionFilter.check(_ALL, side, ind).reason


# ── G1 ────────────────────────────────────────────────────────
def test_g1_viewed_symbol_follows_market_while_engine_pinned(mkt):
    dm, _, v = mkt
    _cycle(dm)
    dm._last_detail_sym = B
    dm._refresh_detail(B)                                     # 클릭 때 상세 갱신
    dm._engine_sym = ENG                                      # 엔진이 다른 종목 거래 (보는 종목은 STAGE2·3로만 갱신)
    assert "청산 헌터" not in (dm.get_ind(B)["_player_keys"] or [])
    v.ls = 88.0                                               # 롱 88% + ATR 3% 이상 → 청산 헌터
    _cycle(dm)
    keys = dm.get_ind(B)["_player_keys"]
    assert "청산 헌터" in keys and "청산 헌터" in dm.get_player(B).keys   # 수정 전: 클릭 때 키 [] 그대로 → ✅
    assert "청산 헌터" in _g8(dm.get_ind(B))
    v.ls = 55.0                                               # 반대로 풀림
    _cycle(dm)
    assert "청산 헌터" not in dm.get_ind(B)["_player_keys"]    # 수정 전: ⛔ '청산 헌터'가 계속 남음
    assert list(dm.get_ind(B)["_player_keys"]) == list(dm.get_player(B).keys)


def test_g1_failed_then_recovered_inputs(mkt):
    dm, mk, v = mkt
    v.ls = None
    _cycle(dm)                                                # STAGE2도 롱숏 실패 — 클릭 때 유지할 값 없음 (A2)
    dm._last_detail_sym = B
    v.ls = v.fr = None
    dm._refresh_detail(B)                                     # 클릭 때 롱숏·펀딩비 조회 실패
    assert dm.get_ind(B)["_player_keys"] is None and "fr" in dm.get_ind(B)["_g8_missing"]
    dm._engine_sym = ENG
    v.ls, v.fr = 55.0, 0.0001
    _cycle(dm)                                                # 다음 STAGE2에서 받음
    ind = dm.get_ind(B)
    assert ind["_player_keys"] is not None and ind["_g8_missing"] == ()   # 수정 전: 계속 '펀딩비 조회 실패'·'미준비'
    assert not ProhibitionFilter.check(_ALL, PositionSide.LONG, ind).blocked
    v.ls = v.fr = v.oi = None                                 # 이후 계속 실패 — 180초 넘으면 다시 보류 (ind_ready와 같은 기준)
    mk.now += 61_000
    _cycle(dm)
    assert dm.get_ind(B)["_player_keys"] is not None          # 1회 실패는 직전 실제 값 (H 확정 사항)
    assert "oi" in dm.get_ind(B)["_g8_missing"]               # OI는 이번 조회 실패
    mk.now += 200_000
    _cycle(dm)
    ind = dm.get_ind(B)
    assert ind["_player_keys"] is None and set(ind["_g8_missing"]) == {"fr", "oi"}
    assert "Player 판정 데이터 미준비" in _g8(ind) or "펀딩비" in _g8(ind)


def test_g1_engine_symbol_input_unchanged(mkt):
    dm, _, v = mkt
    dm._engine_sym = ENG
    dm._refresh_detail(ENG)
    before = dm.get_ind(ENG)
    v.ls = 88.0
    _cycle(dm, 2)
    assert dm.get_ind(ENG) is before                          # 엔진 종목은 STAGE2·3가 쓰지 않음 (엔진 입력 불변)


def test_g1_same_keys_as_detail_refresh(mkt):
    """같은 시장 값이면 상세 갱신과 STAGE2·3가 같은 Player 키 — 선택 종목이 1분봉 재계산과 STAGE 사이를 오가며 바뀌지 않음."""
    dm, _, v = mkt
    for ls, fr, oi in ((88.0, 0.0001, 1.0), (86.0, 0.0012, 12.0), (30.0, -0.0007, 1.0), (70.0, 0.0002, 9.0), (55.0, 0.0001, -6.0)):
        v.ls, v.fr, v.oi = ls, fr, oi
        _cycle(dm)
        stage = list(dm.get_ind(B)["_player_keys"])
        dm._refresh_detail(B)
        assert list(dm.get_ind(B)["_player_keys"]) == stage, (ls, fr, oi)


# ── G2 ────────────────────────────────────────────────────────
def test_g2_never_clicked_symbol_has_g8_inputs(mkt):
    dm, _, _ = mkt
    _cycle(dm)
    for s in ("S001USDT", B, "S099USDT"):
        ind = dm.get_ind(s)
        assert dm.ind_ready(s) and isinstance(ind["_player_keys"], list) and ind["_g8_missing"] == ()
        assert "미준비" not in (_g8(ind) or "")                 # 수정 전: 상세 갱신 전 'Player 판정 데이터 미준비'
    assert dm.get_ind("S140USDT").get("_player_keys") is None   # 갱신 대상 밖은 그대로 없음 (3열 '데이터 준비 중')


def test_g2_stage3_before_first_stage2_is_not_ready(mkt):
    dm, _, _ = mkt
    dm._refresh_topn_klines(100)                              # 시작 직후 STAGE3만 — 롱숏 미수신
    ind = dm.get_ind(B)
    assert ind["_player_keys"] is None and not dm.ind_ready(B)


# ── G3 ────────────────────────────────────────────────────────
class _HdrDM:
    def __init__(self, row, last):
        self.row, self.last = row, last
        self._tkr_map, self._vol_rank = {row[0]: _tkr(row[0])}, {row[0]: 3}

    def get_row(self, s):
        return self.row

    def get_last_close(self, s, tf):
        return self.last


def _hdr(monkeypatch, root, age_sec):
    row = (B, 900, "▲ 롱 대기", "#11de93", "  +3.00%", "#11de93", "+3.00%", "#11de93", "▲▲ 상승 진행", "#11de93", 3)
    monkeypatch.setattr(_ctx, "_data_mgr", _HdrDM(row, int((time.time() - age_sec) * 1000)))
    p = MiddlePanel.__new__(MiddlePanel)
    p._hdr_f, p._sel_var, p._action_bar, p._assigned_sym = tk.Frame(root), tk.StringVar(root, B), None, ""
    p._sort_mode = "24h Ticker"                               # 양방향 모드 (C1 방향 고정 없음)
    p._refresh_header()
    return [w.cget("text") for f in p._hdr_f.winfo_children() for w in f.winfo_children()]


def test_g3_header_holds_signals_when_bars_stop(monkeypatch, root):
    t = _hdr(monkeypatch, root, 60)
    assert "  ▲ 롱 대기 " in t and "▲▲ 상승 진행" in t
    t = _hdr(monkeypatch, root, 1800)                         # 30분 멈춤
    assert "  ⏸ 갱신 대기 " in t and not any("롱 대기" in x or "상승 진행" in x for x in t)   # 수정 전: 그대로
    assert "  +3.00%" in t and "  TOP 200 " in t             # 시세(WS)·순위는 그대로 표시
    t = _hdr(monkeypatch, root, 181)
    assert "  ⏸ 갱신 대기 " in t                               # 3열과 같은 180초 기준


# ── G4 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("rsi,want", [(49.97, "15m RSI 49.97 (G2"), (50.04, "15m RSI 50.04 (G2"),
                                      (42.31, "15m RSI 42.3 (G2"), (50.0, "15m RSI 50.0 (G2")])
def test_g4_tech_tab_rsi15_text(monkeypatch, rsi, want):
    monkeypatch.setattr(col3, "engine_gates", lambda s, m, i: {"rsi15": rsi, "rsi15_ready": True, "macro_ema": False,
                                                               "volume_mult": None})
    p = MiddlePanel.__new__(MiddlePanel)
    p._sort_mode = "24h Ticker"
    t = " ".join(str(x) for spec in p._engine_ref_specs(B, {"volume_ratio": 1.0}, 2.0, 1.0, 60) for x in spec)
    assert want in t, t                                       # 수정 전: 49.97 → '50.0'


# ── G5 ────────────────────────────────────────────────────────
def _empty(dm):
    return not (dm._ind_cache or dm._ohlcv_cache or dm._deriv_cache or dm._tickers or dm._ranking_rows
                or dm._spread_hist or dm._forecast or dm._stage3_done)


def test_g5_jobs_started_before_stop_write_nothing(mkt, monkeypatch):
    dm, _, _ = mkt
    old = dm._cache_gen
    dm.stop_auto_refresh()                                    # 작업 스레드가 시작되기 전에 STOP
    ts = [_tkr(f"S{i:03d}USDT", 1e9 - i) for i in range(150)]
    with dm._lock:
        dm._tickers, dm._sorted_tickers, dm._tkr_map = list(ts), list(ts), {t.symbol: t for t in ts}
    dm._refresh_topn_klines(100, old)
    dm._refresh_topn_scores(100, old)
    dm._client = types.SimpleNamespace(fetch_all_book_tickers=lambda: [{"symbol": "AUSDT", "bidPrice": 1, "askPrice": 1.1}])
    dm._refresh_spreads(old)
    dm._forecaster = types.SimpleNamespace(ok=True)
    called = []
    monkeypatch.setattr(dm, "_forecast_one_safe", lambda s, f: called.append(s))
    monkeypatch.setattr(dm, "_append_forecast_log", lambda r: None)
    dm._refresh_forecasts(old)
    dm._tickers.clear()
    assert _empty(dm) and called == []                        # 수정 전: 봉·지표 저장·_stage3_done True
    dm._refresh_topn_klines(100)                              # 회차를 넘기지 않은 호출(기존 호출부·테스트)은 그대로
    assert dm._stage3_done and dm._ind_cache


def test_g5_loop_passes_generation_and_stops_after_ticker_call(monkeypatch):
    dm = dm_mod.MiddleDataManager()
    jobs, n = [], [0]
    monkeypatch.setattr(dm_mod.rate_gate, "remaining", lambda: 0.0)
    dm._fetch_onboard_map = lambda: None
    dm._start_job = lambda name, f, *a: jobs.append((name, a))

    def _tickers():
        n[0] += 1
        if n[0] == 2:
            dm._running = False                               # 루프 안 REST 시세 조회 중 STOP
            dm._cache_gen += 1
    dm._refresh_tickers = _tickers
    dm._ws_ticker = None
    spreads = []

    class _T:
        def __init__(self, target, args=(), daemon=None):
            self.start = lambda: spreads.append(args)
    monkeypatch.setattr(dm_mod, "threading", types.SimpleNamespace(Thread=_T))
    monkeypatch.setattr(dm_mod, "time", types.SimpleNamespace(time=lambda: 1_000_000.0, sleep=lambda s: None))
    dm._running = True
    g = dm._cache_gen
    dm._auto_refresh_loop()
    assert jobs == [("stage2", (dm_mod._STAGE2_TOPN, g)), ("stage3", (100, g))] and spreads == [(g,)]
    # 두 번째 반복: 시세 조회 중 STOP → 그 반복의 STAGE2·3·예고를 시작하지 않음 (수정 전: _running False로 시작)


def test_g5_ranking_rows_and_ohlcv_during_stop(mkt, monkeypatch):
    dm, mk, _ = mkt
    monkeypatch.setattr(dm, "_m4_use_macro", lambda: dm.stop_auto_refresh() or False)
    dm._rebuild_ranking_rows()
    assert dm._ranking_rows == []                             # 수정 전: 150행
    monkeypatch.undo()
    mk.hook = lambda s: dm.stop_auto_refresh()
    got = dm.get_ohlcv("AUSDT", "5m", 10)
    assert len(got) == 10 and dm._ohlcv_cache == {}           # 받은 봉은 돌려주고 캐시에는 넣지 않음 (수정 전: 캐시에 남음)
    mk.hook = None
    dm.get_ohlcv("AUSDT", "5m", 10)
    assert dm._ohlcv_cache["AUSDT"]["5m"]                     # STOP과 겹치지 않으면 그대로 저장


def test_g5_ticker_ws_message_after_stop(monkeypatch):
    dm = dm_mod.MiddleDataManager()
    made = []

    class _WS:
        def __init__(self, on_update=None, on_closed=None, on_live=None):
            if on_update is not None:                         # 시세 연결만 (봉 연결 2개는 제외)
                made.append(on_update)
            self.has_received_data = False

        def start(self, *a):
            pass

        def stop(self):
            pass
    monkeypatch.setattr(dm_mod, "WebSocketTicker", _WS)
    monkeypatch.setattr(dm_mod, "WebSocketKlines", _WS)
    monkeypatch.setattr(dm, "_auto_refresh_loop", lambda gen=None: None)
    monkeypatch.setattr(dm_mod.threading, "Thread", lambda target, args=(), daemon=None: types.SimpleNamespace(start=lambda: None))
    dm._client = types.SimpleNamespace(_get_trading_symbols=lambda: set())
    dm.start_auto_refresh()
    first = made[0]
    dm.stop_auto_refresh()
    first([_tkr("AUSDT")])                                    # STOP 직후 늦게 처리된 메시지
    assert dm._tickers == []                                  # 수정 전: 1종목만 채워짐
    dm.start_auto_refresh()
    made[-1]([_tkr("AUSDT")])                                 # 새 연결 메시지는 그대로 반영
    assert [t.symbol for t in dm._tickers] == ["AUSDT"]
    first([_tkr("BUSDT")])                                    # 이전 연결은 재START 뒤에도 버림
    assert [t.symbol for t in dm._tickers] == ["AUSDT"]


# ── 보완 2판 (독립 검토 지적) ───────────────────────────────────
def test_g1_engine_symbol_not_touched_by_inflight_stage3(mkt):
    """STAGE3 봉 조회 중 그 종목에 거래 활성화(엔진 고정)·상세 갱신 → 진행 중이던 STAGE3 병합이 엔진 입력을 바꾸지 않음."""
    dm, mk, v = mkt
    _cycle(dm)
    v.ls = 80.004                                             # 롱 80.004% — 상세 갱신(반올림 전 값) 기준 청산 헌터 경계
    seen = []

    def hook(s):
        if s == B and not seen:
            seen.append(1)
            dm._engine_sym = B
            dm._refresh_detail(B)                             # 엔진 상세 갱신이 먼저 끝남
            seen.append(list(dm.get_ind(B)["_player_keys"]))
    mk.hook = hook
    mk.now += 61_000
    dm._refresh_topn_klines(100)
    mk.hook = None
    assert seen[1] == ["청산 헌터"] and dm.get_ind(B)["_player_keys"] == ["청산 헌터"]   # 수정 1판: [] (통과)


def test_g1_bar_close_recompute_uses_same_rule(mkt):
    """선택 종목(엔진 아님) 1분봉 마감 재계산이 오래된 롱숏·펀딩비로 키를 만들지 않음 — 매분 ✅·⛔가 번갈아 바뀌지 않음."""
    dm, mk, v = mkt
    _cycle(dm)
    dm._last_detail_sym = B
    dm._refresh_detail(B)
    v.ls = v.fr = None                                        # 이후 계속 조회 실패
    res = []
    for _ in range(5):
        mk.now += 60_000
        last = dm._ohlcv_cache[B]["1m"][-1]
        dm._on_kline_closed(B, "1m", dm_mod.OHLCVBar(last.close_time + 1, 1, 2, 1, 1, 1, 1, last.close_time + 60_000))
        a = (dm.get_ind(B)["_player_keys"], dm.get_ind(B)["_g8_missing"])
        _cycle(dm)
        b = (dm.get_ind(B)["_player_keys"], dm.get_ind(B)["_g8_missing"])
        res.append(a == b)
    assert all(res), res                                      # 수정 1판: 봉 마감 직후 통과 ↔ STAGE 뒤 보류
    assert dm.get_ind(B)["_player_keys"] is None and "fr" in dm.get_ind(B)["_g8_missing"]


def test_g1_rounding_boundary_same_keys(mkt):
    """경계 바로 옆 값 — 상세 갱신(반올림 저장)과 STAGE2(원값 저장)가 번갈아 갱신해도 Player 금지 키가 바뀌지 않음."""
    dm, _, v = mkt
    dm._last_detail_sym = B
    for ls, oi in ((80.01, 1.0), (80.0, 1.0), (55.0, 10.004), (55.0, 9.996), (70.0, 8.004), (55.0, -5.004)):
        v.ls, v.oi = ls, oi
        got = []
        for _ in range(3):
            dm._refresh_detail(B)                             # 선택 종목 상세 갱신
            got.append(dm.get_ind(B)["_player_keys"])
            _cycle(dm)                                        # STAGE2·3
            got.append(dm.get_ind(B)["_player_keys"])
        assert all(g == got[0] for g in got), (ls, oi, got)
        dm._refresh_detail(B)
        a = dm.get_ind(B)["_player_keys"]
        dm._refresh_topn_klines(100)                          # STAGE2 없이 STAGE3만 (롱숏 조회 1회 실패 등)
        assert dm.get_ind(B)["_player_keys"] == a, (ls, oi)   # 수정 1판: OI 10.004·롱 80.01 등에서 상세 ↔ STAGE3 키 다름


def test_g5_forecast_waiting_job_after_stop(mkt, monkeypatch):
    dm, _, _ = mkt
    old = dm._cache_gen
    dm.stop_auto_refresh()                                    # 작업이 사용량 대기 중 STOP → 대기 뒤 조회
    dm._oi_svc.fetch_series = lambda *a: {}
    monkeypatch.setattr(dm_mod, "compute_features", lambda b, o: None)
    assert dm._forecast_one("AUSDT", True, old) is None
    assert dm._forecast == {} and dm._forecast_checked == {}   # 수정 1판: '판단 보류'·확인 시각이 남음
    dm._forecast_one("AUSDT", True)                           # 회차 없이 부르면 지금 회차 (선택 종목 예고는 R3부터 클릭 시점 회차)
    assert "AUSDT" in dm._forecast
