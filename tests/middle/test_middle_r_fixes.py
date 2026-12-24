"""
tests/middle/test_middle_r_fixes.py
중단 모듈 최종 재확인 결함 R1~R4 (2026-12-24)
 R1 저장된 OI 값이 실제 값인지 = 그 값을 쓴 조회 결과 (다른 경로 조회가 성공해도 실패 값은 계속 '조회 실패')
 R2 STAGE2도 상세 갱신과 같은 자릿수로 저장 — 화면 Player 표시와 엔진 G8 금지 키가 같은 함수·같은 값
 R3 선택 종목 가격 예고·상세 갱신은 클릭 시점 회차 — 그 사이 STOP이면 비운 캐시에 쓰지 않음
 R4 STOP 전에 연결한 1분봉 WS가 늦게 전달한 봉·STOP 전에 요청한 상세 갱신이 비운 캐시를 다시 채우지 않음
네트워크 없음.
"""
import threading
import time
import types

import pytest

import middle.data.data_manager as dm_mod
from bottom_engine.models import PositionSide, ProhibitionFlags
from bottom_engine.prohibition_settings.prohibition_filter import ProhibitionFilter
from middle.models import OHLCVBar
from tests.middle.test_middle_final_fixes import env  # noqa: F401 — fixture
from tests.middle.test_middle_g_fixes import B, ENG, _cycle, mkt  # noqa: F401 — fixture

_ACCUM = ProhibitionFlags(short_accum=True, long_short_open=False, short_long_open=False)


class _SyncThreads:
    """threading.Thread 대역 — start()를 모아 두었다가 run()에서 실행 (STOP 뒤 스레드가 시작되는 경우 재현)."""
    def __init__(self):
        self.jobs = []

    def __call__(self, target, args=(), daemon=None):
        return types.SimpleNamespace(start=lambda: self.jobs.append((target, args)))

    def run(self):
        jobs, self.jobs = self.jobs, []
        for target, args in jobs:
            target(*args)


def _threads(monkeypatch) -> _SyncThreads:
    """data_manager의 threading만 대역으로 (ThreadPoolExecutor 등 다른 모듈은 실제 스레드) — Lock은 실제."""
    th = _SyncThreads()
    monkeypatch.setattr(dm_mod, "threading", types.SimpleNamespace(Thread=th, Lock=threading.Lock))
    return th


# ── R1 ────────────────────────────────────────────────────────
def test_r1_failed_detail_oi_stays_missing_after_stage3(mkt):
    """상세 갱신 OI 조회 실패(0.0 사용) 직후 같은 종목 STAGE2 조회가 성공 → 그 뒤 STAGE3도 'OI 조회 실패' 유지."""
    dm, mk, v = mkt
    _cycle(dm)
    dm._last_detail_sym, dm._engine_sym = B, ENG
    real_ls = dm._ls_svc.fetch
    state = {"armed": False}

    def ls_hook(s):
        if s == B and state["armed"]:                         # 상세 갱신이 OI 실패를 받은 뒤 (롱숏 조회 중)
            state["armed"] = False
            v.oi = 12.0
            dm._refresh_topn_scores(100)                      # 같은 종목 STAGE2가 끼어들어 성공
        return real_ls(s)
    dm._ls_svc = types.SimpleNamespace(fetch=ls_hook)
    real_oi = dm._oi_svc.fetch_changes

    def oi_wrap(s):
        r = real_oi(s)
        if s == B and v.oi is None:
            state["armed"] = True
        return r
    dm._oi_svc.fetch_changes = oi_wrap
    v.oi = None
    dm._refresh_detail(B)
    ind = dm.get_ind(B)
    assert ind["oi_change"] == 0.0 and "oi" in ind["_g8_missing"] and dm._oi_svc.status[B][1] is True
    mk.now += 61_000
    dm._refresh_topn_klines(100)                              # STAGE3만 (STAGE2 전)
    ind = dm.get_ind(B)
    assert ind["oi_change"] == 0.0 and "oi" in ind["_g8_missing"]   # 수정 전: 'oi' 지워짐 → 실패 값 0.0을 실제 값으로
    assert dm.deriv_ready(B)["oi"] is False                   # 수정 전: True (화면 'OI +0.0%')
    assert "OI 조회 실패" in ProhibitionFilter.check(_ACCUM, PositionSide.SHORT, ind).reason
    dm._refresh_topn_scores(100)                              # 다음 STAGE2 성공 → 실제 값으로 회복
    ind = dm.get_ind(B)
    assert ind["oi_change"] == 12.0 and "oi" not in ind["_g8_missing"] and dm.deriv_ready(B)["oi"] is True


def test_r1_status_of_unstored_fetch_does_not_count(mkt):
    """저장되지 않은 다른 조회의 성공(status)은 저장된 실패 값을 실제 값으로 만들지 않음 (STAGE2·STAGE3·화면 모두)."""
    dm, mk, v = mkt
    dm._engine_sym = ENG
    v.oi = None
    _cycle(dm)
    dm._oi_svc.status[B] = (mk.now / 1000, True)              # 예: 엔진 고정 직후 버려진 조회
    dm._refresh_topn_klines(100)
    ind = dm.get_ind(B)
    assert ind["oi_change"] == 0.0 and "oi" in ind["_g8_missing"] and dm.deriv_ready(B)["oi"] is False


def test_r1_concurrent_fetches_each_read_own_result(mkt):
    """같은 종목 OI 조회 2개가 겹쳐도 각자 자기 조회의 성공 여부를 읽음 (조회 직후 status를 다른 조회가 바꾸지 못함)."""
    dm, mk, v = mkt
    st = dm._oi_svc.status
    go, done, out = threading.Event(), threading.Event(), {}

    def fetch(s):
        if threading.current_thread().name == "A":
            st[s] = (mk.now / 1000, False)                    # A: 실패 기록 직후 B 조회 시작
            go.set()
            done.wait(0.5)                                    # 잠금이 없으면 B가 이 사이 성공을 기록
            return 0.0, 0.0
        st[s] = (mk.now / 1000, True)
        done.set()
        return 12.0, 3.0
    dm._oi_svc.fetch_changes = fetch
    a = threading.Thread(target=lambda: out.__setitem__("A", dm._fetch_oi(B)), name="A")
    b = threading.Thread(target=lambda: (go.wait(1), out.__setitem__("B", dm._fetch_oi(B))), name="B")
    a.start(); b.start(); a.join(2); b.join(2)
    assert out["A"][2] is False and out["B"][2] is True       # 수정 전: A가 B의 성공을 자기 성공으로 읽음


def test_r1_one_hour_flag_follows_stored_value(mkt):
    """1시간 OI 실제 값 여부도 그 값을 쓴 조회 결과 — 이력 부족이면 10분은 실제 값, 1시간은 '이력 부족'."""
    dm, _, v = mkt
    dm._engine_sym = ENG
    dm._oi_svc.ok_1h[B] = False
    _cycle(dm)
    assert dm.deriv_ready(B)["oi"] is True and dm.deriv_ready(B)["oi_1h"] is False
    dm._oi_svc.ok_1h[B] = True                                # 저장 뒤 바뀐 조회기 기록은 저장 값에 영향 없음
    assert dm.deriv_ready(B)["oi_1h"] is False
    _cycle(dm)
    assert dm.deriv_ready(B)["oi_1h"] is True


# ── R2 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("oi, stored, tagged", [(10.004, 10.0, False), (10.006, 10.01, True)])
def test_r2_stage2_display_equals_g8_keys(mkt, monkeypatch, oi, stored, tagged):
    """OI 10% 경계 — STAGE2도 상세 갱신과 같은 소수 2자리 저장 → 화면 Player 태그 = 엔진 G8 금지 키 = 금지 판정."""
    dm, _, v = mkt
    monkeypatch.setattr(dm_mod.VSS, "calculate", staticmethod(lambda b: 2.0))   # 세력 매집 VSS 조건 충족
    dm._engine_sym = ENG
    v.oi = oi
    _cycle(dm)
    ind = dm.get_ind(B)
    shown = list(dm.get_player(B).keys)
    assert ind["oi_change"] == stored
    assert shown == ind["_player_keys"]                       # 수정 전 10.004: 화면 '세력 매집', 금지 키 []
    assert ("세력 매집" in shown) is tagged
    assert ProhibitionFilter.check(_ACCUM, PositionSide.SHORT, ind).blocked is tagged


def test_r2_all_paths_same_stored_values_and_keys(mkt):
    """롱숏·OI 경계 바로 옆 — 상세 갱신·STAGE2·STAGE3·1분봉 마감 재계산 어느 경로든 저장 값·화면 태그·금지 키가 같음."""
    dm, mk, v = mkt
    dm._last_detail_sym, dm._engine_sym = B, ENG
    for ls, oi in ((80.004, 1.0), (79.996, 1.0), (55.0, 10.004), (55.0, 8.004), (70.0, -5.004), (85.004, 12.0)):
        v.ls, v.oi = ls, oi
        seen = set()
        for step in ("detail", "stage2", "stage3", "ws"):
            if step == "detail":
                dm._refresh_detail(B)
            elif step == "stage2":
                dm._refresh_topn_scores(100)
            elif step == "stage3":
                mk.now += 61_000
                dm._refresh_topn_klines(100)
            else:
                last = dm._ohlcv_cache[B]["1m"][-1]
                dm._on_kline_closed(B, "1m", OHLCVBar(last.close_time + 1, 1, 1, 1, 1, 1, 1, last.close_time + 60_000))
            ind = dm.get_ind(B)
            assert list(dm.get_player(B).keys) == ind["_player_keys"], (ls, oi, step)
            seen.add((ind["long_ratio"], ind["oi_change"]))   # (봉이 바뀌는 STAGE3에서 VSS 등은 달라질 수 있어 키는 단계마다 비교)
        assert len(seen) == 1, (ls, oi, seen)                 # 수정 전: STAGE2만 원값(80.004·10.004) 저장


# ── R3 ────────────────────────────────────────────────────────
def test_r3_selected_forecast_waiting_during_stop_not_written(mkt, monkeypatch):
    dm, _, _ = mkt
    gen = dm._cache_gen
    monkeypatch.setattr(dm_mod.rate_gate, "defer_if_over_soft_cap", lambda: dm.stop_auto_refresh())   # 사용량 대기 중 STOP
    dm._oi_svc.fetch_series = lambda *a: {}
    monkeypatch.setattr(dm_mod, "compute_features", lambda b, o: None)
    dm._refresh_selected_forecast("S001USDT", gen)
    assert dm._forecast == {} and dm._forecast_checked == {}  # 수정 전: STOP 뒤 '판단 보류'·확인 시각 기록
    dm._refresh_selected_forecast("S002USDT")                 # 회차 없이 불러도 대기 전 회차 기준 (대기 중 다시 STOP)
    assert dm._forecast == {} and dm._forecast_checked == {}


def test_r3_click_passes_its_generation(mkt, monkeypatch):
    """클릭(request_selected)이 상세 갱신·예고 스레드에 클릭 시점 회차를 넘김 — 스레드 시작 전 STOP이면 둘 다 쓰지 않음."""
    dm, _, _ = mkt
    th = _threads(monkeypatch)
    monkeypatch.setattr(dm_mod.rate_gate, "defer_if_over_soft_cap", lambda: None)
    dm._running = True
    dm._forecaster = types.SimpleNamespace(ok=True)
    dm._oi_svc.fetch_series = lambda *a: {}
    monkeypatch.setattr(dm_mod, "compute_features", lambda b, o: None)
    dm.request_selected("S001USDT")
    assert [t.__name__ for t, _ in th.jobs] == ["_refresh_detail", "_refresh_selected_forecast"]
    dm.stop_auto_refresh()
    th.run()
    assert not (dm._ind_cache or dm._ohlcv_cache or dm._deriv_cache or dm._forecast or dm._forecast_checked)


# ── R4 ────────────────────────────────────────────────────────
def test_r4_late_kline_after_stop_ignored(mkt, monkeypatch):
    dm, mk, _ = mkt
    closed = []

    class _WS:
        def __init__(self, on_update=None, on_closed=None, on_live=None):
            if on_closed is not None and on_live is None:     # 엔진·상세 갱신용 1분봉 연결만 (차트 연결 제외)
                closed.append(on_closed)
            self.has_received_data = False

        def start(self, *a):
            pass

        def set_symbol(self, s):
            pass

        def stop(self):
            pass
    monkeypatch.setattr(dm_mod, "WebSocketTicker", _WS)
    monkeypatch.setattr(dm_mod, "WebSocketKlines", _WS)
    monkeypatch.setattr(dm, "_auto_refresh_loop", lambda gen=None: None)
    th = _threads(monkeypatch)
    dm._engine_sym = ENG                                      # STOP은 엔진 고정을 풀지 않음 (하단 STOP이 뒤에 실행)
    dm.start_auto_refresh()
    first = closed[0]
    th.jobs.clear()
    dm.stop_auto_refresh()
    bar = OHLCVBar(int(mk.now) - 60_000, 1, 1, 1, 1, 1, 1, int(mk.now) - 1)
    first(ENG, "1m", bar)                                     # STOP 직후 늦게 처리된 봉 마감 메시지
    th.run()
    assert th.jobs == [] and ENG not in dm._ind_cache and ENG not in dm._ohlcv_cache   # 수정 전: 상세 갱신으로 다시 채움
    dm.start_auto_refresh()
    closed[-1](ENG, "1m", bar)                                # 새 연결의 봉은 그대로 처리 (캐시 없음 → 상세 갱신)
    th.run()
    assert ENG in dm._ind_cache and dm._ind_cache[ENG]["_data_ready"]
    n = len(dm._ind_cache)
    dm.stop_auto_refresh()
    first(ENG, "1m", bar)                                     # 이전 연결은 재START 뒤에도 버림
    th.run()
    assert len(dm._ind_cache) == 0 and n == 1


def test_r4_kline_fallback_queued_before_stop_not_written(mkt, monkeypatch):
    """STOP 전 봉 마감(캐시 없음) → 상세 갱신 보완 예약 → 스레드가 STOP 뒤 실행돼도 쓰지 않음 (독립 검토 보완)."""
    dm, mk, _ = mkt
    th = _threads(monkeypatch)
    dm._engine_sym = ENG
    gen = dm._cache_gen
    dm._on_kline_closed(ENG, "1m", OHLCVBar(int(mk.now) - 60_000, 1, 1, 1, 1, 1, 1, int(mk.now) - 1), gen)
    assert [t.__name__ for t, _ in th.jobs] == ["_refresh_detail"]
    dm.stop_auto_refresh()
    th.run()
    assert ENG not in dm._ind_cache and ENG not in dm._deriv_cache and ENG not in dm._deriv_oi


@pytest.mark.parametrize("call", ["refresh_detail_now", "set_engine_symbol"])
def test_r4_engine_detail_requested_before_stop_not_written(mkt, monkeypatch, call):
    dm, _, _ = mkt
    th = _threads(monkeypatch)
    getattr(dm, call)(ENG)
    dm.stop_auto_refresh()                                    # 스레드 시작 전 STOP
    th.run()
    assert ENG not in dm._ind_cache and ENG not in dm._ohlcv_cache and ENG not in dm._deriv_cache
