"""
tests/middle/test_col1_audit_fixes.py
1열 점검 결함 수정 (2026-12-06) — 네트워크 없이 대역.
 H4 Sharp rise·decline 4점 미만 대체 목록 삭제 (4TF와 같이 빈 목록)
 E2 STAGE2가 엔진 종목 롱숏·FR을 덮어쓰지 않음 (상세 갱신 값만 — 청산·Player 키와 같은 회차)
 H3 갱신 대상 밖으로 빠진 종목의 봉 지표 준비 해제 — 복귀 즉시 옛 값으로 채점하지 않음
 m10 '로딩중' = 갱신 대상(_ind_fresh) 전체 · m11 행 대체 풀 = 거래량 순 상위 200
"""
import time

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.shared_context as ctx
from middle.col1_ranking.ranking.sharp_decline_scorer import SharpDeclineScorer
from middle.col1_ranking.ranking.sharp_rise_scorer import SharpRiseScorer
from middle.col1_ranking.ranking.volatility_scorer import VolatilityScorer
from middle.data.data_manager import MiddleDataManager
from middle.models import FundingRateData, LongShortData, OHLCVBar, SymbolTicker


@pytest.fixture()
def dm(monkeypatch):
    m = MiddleDataManager()
    tk = [SymbolTicker(f"S{i}USDT", 1.0, 0.0, 0.0, 1e9 - i, 1.0, 1.0) for i in range(200)]
    m._tickers = m._sorted_tickers = tk
    m._tkr_map = {t.symbol: t for t in tk}
    m._vol_rank = {t.symbol: i + 1 for i, t in enumerate(tk)}
    monkeypatch.setattr(ctx, "_data_mgr", m)
    return m


def _put(dm, sym, **kw):
    ind = dm._simple_ind(dm._tkr_map[sym])
    ind.update(kw)
    ind.update(_data_ready=True, _atr_ready=True, _stage2_ready=True)
    ind["_ls_ts"] = ind["_fr_ts"] = time.time()
    dm._ind_cache[sym] = ind
    return ind


def _stage2_stub(dm, monkeypatch, fr_pct=0.25, long_pct=70.0):
    monkeypatch.setattr(dm, "_refresh_funding_window", lambda: None)
    monkeypatch.setattr(dm, "_get_funding", lambda s: FundingRateData(s, fr_pct / 100.0, 0))
    monkeypatch.setattr(dm._ls_svc, "fetch", lambda s, *a, **k: LongShortData(s, long_pct, 100.0 - long_pct, 1.0, 0))
    monkeypatch.setattr(dm._oi_svc, "fetch_changes", lambda s, *a, **k: (0.0, 0.0))
    monkeypatch.setattr(dm_mod.rate_gate, "defer_if_over_soft_cap", lambda: None)
    monkeypatch.setattr(dm_mod.rate_gate, "remaining", lambda: 0)


# ── H4 ────────────────────────────────────────────────────────
def test_h4_sharp_lists_empty_below_4_points(dm):
    _put(dm, "S3USDT", long_ratio=55.0)                  # decline 자격 · 1점
    _put(dm, "S4USDT", long_ratio=45.0)                  # rise 자격 · 1점
    dm._rebuild_ranking_rows()
    rows = dm.get_ranking_rows()
    assert SharpDeclineScorer.calc_score("S3USDT")["qualified"] and SharpRiseScorer.calc_score("S4USDT")["qualified"]
    assert SharpDeclineScorer.get_sorted(rows) == []     # 수정 전: [S3] (기준 미달 대체 목록)
    assert SharpRiseScorer.get_sorted(rows) == []        # 수정 전: [S4]
    _put(dm, "S5USDT", long_ratio=82.0)                  # 4점 — 목록
    dm._rebuild_ranking_rows()
    assert [r[0] for r in SharpDeclineScorer.get_sorted(dm.get_ranking_rows())] == ["S5USDT"]


# ── E2 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("sym", ["S0USDT", "S150USDT"])
def test_e2_stage2_leaves_engine_symbol_to_detail(dm, monkeypatch, sym):
    ind = _put(dm, sym, long_ratio=50.0, funding_rate=0.01, liq_long_pct=-3.0)
    ts = ind["_ls_ts"]
    dm._engine_sym = sym
    _stage2_stub(dm, monkeypatch)
    dm._refresh_topn_scores(100)
    e = dm.get_ind(sym)
    assert (e["funding_rate"], e["long_ratio"], e["_ls_ts"]) == (0.01, 50.0, ts)   # 수정 전 S0(거래량 1위): 0.25·70
    assert dm._ind_cache["S1USDT"]["funding_rate"] == pytest.approx(0.25)          # 다른 종목은 STAGE2 값


# ── H3 ────────────────────────────────────────────────────────
def test_h3_leaving_refresh_set_clears_ready_except_engine(dm):
    _put(dm, "S150USDT", atr=7.5, atr_pct=7.5)          # 100위 밖에 남은 옛 STAGE3 값
    _put(dm, "S170USDT", atr=7.5, atr_pct=7.5)          # 엔진 종목 (100위 밖)
    _put(dm, "S5USDT", atr=7.5, atr_pct=7.5)            # 갱신 대상
    dm._engine_sym = "S170USDT"
    dm._refresh_targets(100)                             # STAGE2·3 매분 실행
    assert dm._ind_cache["S150USDT"]["_data_ready"] is False
    assert dm._ind_cache["S170USDT"]["_data_ready"] is True and dm._ind_cache["S5USDT"]["_data_ready"] is True
    st = list(dm._sorted_tickers)                        # S150 거래량 50위로 복귀
    st[49], st[150] = st[150], st[49]
    dm._sorted_tickers = st
    dm._vol_rank = {t.symbol: i + 1 for i, t in enumerate(st)}
    assert dm.bars_ready("S150USDT") is False and dm.ind_ready("S150USDT") is False   # 수정 전 True (옛 ATR 7.5)
    assert VolatilityScorer.get_sorted([dm._make_row(dm._tkr_map["S150USDT"], False)]) == []


def test_h3_row_does_not_use_unready_bars(dm):
    step = 900_000
    bars = [OHLCVBar(i * step, 1.0 + i * 0.01, 1.0 + i * 0.01, 1.0 + i * 0.01, 1.0 + i * 0.01, 1.0, 1.0,
                     (i + 1) * step - 1) for i in range(40)]            # 15m 상승 봉 (옛 값)
    _put(dm, "S5USDT", align="정배열")
    dm._ohlcv_cache["S5USDT"] = {"15m": bars}
    assert dm._make_row(dm._tkr_map["S5USDT"], False)[2] == "▲ 롱 대기"
    dm._ind_cache["S5USDT"]["_data_ready"] = False
    row = dm._make_row(dm._tkr_map["S5USDT"], False)
    assert row[2] == "─ 로딩중" and row[8] == "⟳ 전환 대기"            # 수정 전: 옛 봉 '▲ 롱 대기'·'▲▲ 상승 진행'


# ── m10 · m11 ─────────────────────────────────────────────────
def test_m10_loading_text_for_selected_symbol(dm):
    assert dm._make_row(dm._tkr_map["S150USDT"], False)[2] == "─ 데이터 없음"
    dm._last_detail_sym = "S150USDT"
    assert dm._make_row(dm._tkr_map["S150USDT"], False)[2] == "─ 로딩중"   # 수정 전 '데이터 없음'


def test_m11_fallback_pool_by_volume(dm):
    lo = SymbolTicker("LOWUSDT", 1.0, 0, 0, 10.0, 1, 1)
    hi = SymbolTicker("HIUSDT", 1.0, 0, 0, 1e12, 1, 1)
    dm._tickers = [lo] + [SymbolTicker(f"X{i}USDT", 1, 0, 0, 100.0 + i, 1, 1) for i in range(199)] + [hi]
    dm._sorted_tickers = sorted(dm._tickers, key=lambda t: t.volume_usdt, reverse=True)
    dm._ranking_rows = []
    pool = [r[0] for r in dm.get_ranking_rows()]
    assert "HIUSDT" in pool and "LOWUSDT" not in pool and len(pool) == 200   # 수정 전: API 순서 (HI 누락)
