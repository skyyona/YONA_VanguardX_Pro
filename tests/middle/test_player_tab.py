"""
tests/middle/test_player_tab.py
3열 'Player Detection' 탭 (2026-12-01 사용자 결정 1~3)
 1 P1·P2 엔진 G8 절대 금지 필터 = M4Entry와 같은 판정 (engine_gates) — 종합분석 엔진 판단 ✅ 대신 ⛔,
   Player 탭에 '⛔ 엔진 … 금지' 줄 · 복수 플레이어 메시지에 엔진 진입 권장 문구 없음
 2 P3 상세 갱신 때 롱숏 조회 실패 → _player_keys None (엔진 G8 'Player 판정 데이터 미준비' 진입 보류)
 3 H1 데이터 준비 전·롱숏/FR 미수신 표시 · H2 % 반올림 · H3 50/50 중립 표시 · H4 Sharp 가산점 = 스코어러 준비 상태·근거 태그 ·
   H5 태그 설명 = 감지 규칙 · H6 종합분석 Player 태그 이름 전체 · H7 같은 모양 줄 위젯 재사용
네트워크 없음.
"""
import threading
import time
import tkinter as tk

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.panel_col3 as col3
import middle.widget.shared_context as _ctx
from bottom_engine.models import PositionSide, ProhibitionFlags
from bottom_engine.prohibition_settings.prohibition_filter import ProhibitionFilter
from bottom_engine.strategy.m4_entry import M4Entry
from bottom_engine.strategy_settings.realtrade_strategy_sort_by import MODE_CONFIG
from bottom_engine.strategy_settings.strategy_loader import StrategyLoader
from middle.analysis.tag_detector import _TAG_META
from middle.col3_analysis_panels.comprehensive_analysis.derivative_verdict import DerivativeVerdictPanel
from middle.col3_analysis_panels.player_detection.energy_balance import EnergyBalance
from middle.data.data_manager import MiddleDataManager
from middle.widget.middle_panel import MiddlePanel
from tests.middle.test_deriv_fetch_fail import _fr, _ls, env  # noqa: F401 — 상세 갱신 대역 (fixture)
from tests.middle.test_verdict_tab import HTF, _tf

_ALL_PLAYER = ProhibitionFlags(common_hunter=True, long_fomo=True, short_accum=True,
                               long_short_open=False, short_long_open=False)
_PLAYER_CASES = [["청산 헌터"], ["FOMO 극단"], ["세력 매집"], None, []]


@pytest.fixture()
def flags(monkeypatch):
    """엔진 모드 설정의 금지 항목만 테스트 값으로 (사용자 _strategy.json 편집과 무관하게)."""
    box = {"flags": _ALL_PLAYER}
    orig = StrategyLoader.load_or_default

    def _load(mode):
        p = orig(mode)
        p.prohibition = box["flags"]
        return p
    monkeypatch.setattr(dm_mod.StrategyLoader, "load_or_default", staticmethod(_load))
    return box


def _engine_ind(side, keys):
    """G0~G7.5를 통과하는 지표(15m RSI 50·거시 중립) + Player 키 → M4Entry 입력."""
    long = side == "long"
    kd = (40.0, 15.0) if long else (60.0, 85.0)
    ind = {k: _tf(*kd) for k in ("tf1", "tf3", "tf15")}
    ind["tf5"] = _tf(20.0, 0.0) if long else _tf(85.0, 100.0)
    ind["tf5"]["div"] = "bull" if long else "bear"
    ind.update(HTF["flat"])
    ind.update({"atr_pct": 0.0, "swing_bull": long, "swing_bear": not long, "rsi_div_bull": long,
                "rsi_div_bear": not long, "rsi_div_vol_ok": True, "tf15_rsi": 50.0, "volume_ratio": 3.0})
    if keys is not None:
        ind["_player_keys"] = keys
    return ind


# ── 1: 엔진 G8 = M4Entry ────────────────────────────────────────
def test_g8_matches_m4entry(flags):
    dm = MiddleDataManager()
    dm._running = False
    compared = 0
    for mode in MODE_CONFIG:
        p = StrategyLoader.load_or_default(mode)                    # 테스트 금지 항목 (fixture)
        for side in ("long", "short"):
            if "진입 조건 충족" not in M4Entry.evaluate(side, _engine_ind(side, []), p)[1]:
                continue                                            # G8 앞 다른 게이트(G4·G6 등)에서 막히는 모드 — 비교 불가
            for keys in _PLAYER_CASES:
                reason = M4Entry.evaluate(side, _engine_ind(side, keys), p)[1]
                ours = dm.engine_gates("AUSDT", mode, _engine_ind(side, keys))[side]
                engine_g8 = "진입 조건 충족" not in reason
                assert (ours is not None) == engine_g8, (mode, side, keys, ours, reason)
                if ours:                                            # 같은 금지 항목 (태그 이름 또는 미준비)
                    key = keys[0] if keys else "미준비"
                    assert ours.endswith("(G8)") and key in ours and key in reason, (ours, reason)
                compared += 1
    assert compared >= len(_PLAYER_CASES) * 2                       # 최소 24h Ticker 롱·숏 비교


def test_g8_reason_text_and_player_only_blocks(flags):
    dm = MiddleDataManager()
    dm._running = False
    g = dm.engine_gates("AUSDT", "24h Ticker", _engine_ind("short", ["청산 헌터"]))
    assert g["long"] == g["short"] == "'청산 헌터' 감지 (G8)"
    assert g["player_long"] == g["player_short"] == "'청산 헌터' 감지 (G8)"
    g = dm.engine_gates("AUSDT", "24h Ticker", _engine_ind("short", None))
    assert g["long"] == g["short"] == "Player 판정 데이터 미준비 (G8)"
    g = dm.engine_gates("AUSDT", "24h Ticker", _engine_ind("short", ["FOMO 극단", "세력 매집"]))
    assert (g["player_long"], g["player_short"]) == ("'FOMO 극단' 감지 (G8)", "'세력 매집' 감지 (G8)")
    # Player 외 금지 항목(신규 상장)은 엔진 판단에는 반영, Player 탭 줄에는 미포함
    flags["flags"] = ProhibitionFlags(common_new=True, long_short_open=False, short_long_open=False)
    g = dm.engine_gates("AUSDT", "24h Ticker", dict(_engine_ind("short", []), _days_listed=3))
    assert g["long"].startswith("신규 상장 3일") and g["long"].endswith("(G8)")
    assert g["player_long"] is None and g["player_short"] is None


# ── 2: 롱숏 조회 실패 → Player 판정 미준비 ─────────────────────────
def test_detail_ls_fail_player_keys_none(env):
    dm, now, feed = env
    feed.update(ls=_ls(85.0), fr=_fr(0.0))
    dm._refresh_detail("AUSDT")
    assert isinstance(dm._ind_cache["AUSDT"]["_player_keys"], list)
    feed.update(ls=None, fr=_fr(0.0))
    now[0] += 181                                                    # 직전 롱숏이 180초 넘게 지남 — 유지할 값 없음 (A2)
    dm._refresh_detail("AUSDT")
    ind = dm._ind_cache["AUSDT"]
    assert ind["_player_keys"] is None                               # 수정 전: [] (기본값 50%로 만든 키 → G8 통과)
    r = ProhibitionFilter.check(ProhibitionFlags(common_hunter=True), PositionSide.SHORT, ind)
    assert r.blocked and "미준비" in r.reason
    # WS 봉 마감 재계산(_deriv_cache의 ls None 유지)도 같은 결과
    dm._compute_detail("AUSDT", dict(dm._ohlcv_cache["AUSDT"]), *dm._deriv_cache["AUSDT"])
    assert dm._ind_cache["AUSDT"]["_player_keys"] is None


# ── 1·3: 패널 ─────────────────────────────────────────────────
_BASE = {"long_ratio": 50.0, "funding_rate": 0.0, "oi_change": 0.0, "vss": 1.0, "bpr": 0.5, "atr": 2.0,
         "price_change_pct": 0.0, "_days_listed": 9999}
_HUNTER = dict(_BASE, long_ratio=81.0, atr=3.5, _player_keys=["청산 헌터"])                 # 청산 헌터 단독
_HUNTER_SQ = dict(_BASE, long_ratio=81.0, atr=3.5, funding_rate=0.12,
                  _player_keys=["청산 헌터", "롱 스퀴즈", "FR+ 과열"])                         # 하락 태그 3개


@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.withdraw()
    yield r
    r.destroy()


def _dm(monkeypatch, ind: dict, ready: bool = True) -> MiddleDataManager:
    m = MiddleDataManager.__new__(MiddleDataManager)
    ts = time.time() if ready else 0.0
    m._ind_cache = {s: dict(v, _data_ready=v.get("_data_ready", True), _ls_ts=ts, _fr_ts=ts) for s, v in ind.items()}
    m._tkr_map, m._onboard_map, m._ranking_rows = {}, {}, []
    m._vol_rank = {s: i + 1 for i, s in enumerate(ind)}
    m._engine_sym = m._last_detail_sym = ""
    m._lock, m._ohlcv_cache, m._fr_hours, m._forecast = threading.Lock(), {}, {}, {}
    m._oi_svc = None                                                      # OI 조회 없음 (미수신 항목 이름은 롱숏·펀딩비만, S2)
    monkeypatch.setattr(_ctx, "_data_mgr", m)
    return m


def _panel(root, sym, mode="24h Ticker"):
    p = MiddlePanel.__new__(MiddlePanel)
    p._energy_f, p._sel_var, p._sort_mode = tk.Frame(root), tk.StringVar(root, sym), mode
    return p


def _texts(f):
    out = []

    def walk(w):
        if isinstance(w, tk.Label):
            out.append(w.cget("text"))
        for c in w.winfo_children():
            walk(c)
    walk(f)
    return out


def test_panel_engine_g8_line_and_no_entry_advice(monkeypatch, root, flags):
    _dm(monkeypatch, {"HUSDT": _HUNTER_SQ})
    p = _panel(root, "HUSDT")
    p._refresh_energy()
    t = _texts(p._energy_f)
    assert "⛔ 엔진 롱·숏 금지 · '청산 헌터' 감지 (G8) · 24h Ticker" in t
    assert "롱 스퀴즈 + 청산 헌터  → 이중 하락 신호" in t                  # 화면은 한 줄 (2026-12-16 P3)
    assert not any("진입" in x and "엔진" in x and "금지" not in x for x in t)    # 엔진 진입 권장 문구 없음
    # 종합분석 엔진 판단 — 숏 ✅ 대신 G8 차단 (수정 전: 에너지·장 단계만으로 ✅ 가능)
    gates = _ctx.engine_gates("HUSDT", "24h Ticker", _ctx.get_ind("HUSDT"))
    _, _, s_s, _ = col3._Col3Mixin._engine_status("▼▼ 하락 진행", 0.2, gates)
    assert s_s == "⛔ 엔진 차단 · '청산 헌터' 감지 (G8)"


def test_combined_msgs_have_no_engine_advice():
    keys = ["세력 매집", "고래 매수", "기관 유입", "FR-", "세력 분산", "청산 헌터", "FOMO 극단", "FR+ 과열", "롱 스퀴즈", "고래 매도"]
    import itertools
    for a, b in itertools.combinations(keys, 2):
        msg, _ = MiddlePanel._player_combined_msg([a, b])
        assert msg is None or ("엔진" not in msg and "진입" not in msg and "권장" not in msg), (a, b, msg)


def test_panel_not_ready_states(monkeypatch, root):
    _dm(monkeypatch, {"NUSDT": dict(_BASE)}, ready=False)                 # 롱숏·FR 미수신
    p = _panel(root, "NUSDT")
    p._refresh_energy()
    t = _texts(p._energy_f)
    assert "⚠ 롱숏·펀딩비 미수신 — Player 판정 보류" in t
    assert not any("감지된 주요 플레이어 없음" in x for x in t)                 # 수정 전: 기본값으로 '플레이어 없음'
    _dm(monkeypatch, {"NUSDT": dict(_BASE, _data_ready=False)})           # 봉 지표 준비 전
    p = _panel(root, "NUSDT")
    p._refresh_energy()
    assert _texts(p._energy_f) == ["⚠ 데이터 준비 중 — 상세 갱신 후 Player 판정·에너지 균형 표시"]


def test_panel_energy_rounding_and_neutral(monkeypatch, root):
    _dm(monkeypatch, {"EUSDT": dict(_BASE)})                               # 중립 입력 → 50/50
    p = _panel(root, "EUSDT")
    p._refresh_energy()
    t = _texts(p._energy_f)
    assert "─ 0%p" in t and "▼ +0%p" not in t and "롱 50%" in t and "숏 50%" in t
    _dm(monkeypatch, {"EUSDT": dict(_BASE, bpr=0.5992)})                   # 롱 에너지 0.5496
    ind = _ctx.get_ind("EUSDT")
    eb = EnergyBalance.from_ind(ind)
    assert eb.long_ratio == 0.5496 and int(eb.long_ratio * 100) == 54 and eb.long_pct == 55
    p = _panel(root, "EUSDT")
    p._refresh_energy()
    t = _texts(p._energy_f)
    assert "롱 55%" in t and "숏 45%" in t and "▲ +10%p" in t
    # 종합분석 엔진 판단도 같은 55% (수정 전 int 절삭 54% → '⚠ 신중 접근')
    l_s, _, _, _ = col3._Col3Mixin._engine_status("▲ 상승 초기", eb.long_ratio, None)
    assert l_s == "✅ 진입 검토"


def test_panel_sharp_bonus_follows_scorer_ready(monkeypatch, root):
    whale = dict(_BASE, vss=3.0, bpr=0.7)                                 # 고래 매수 (Sharp rise 가산 태그)
    _dm(monkeypatch, {"WUSDT": whale}, ready=False)
    p = _panel(root, "WUSDT", "Sharp rise")
    p._refresh_energy()
    t = _texts(p._energy_f)
    assert "  — 채점 보류 (롱숏·펀딩비 미수신)" in t and "  ✅ +2/2점" not in t   # 수정 전: 미수신에도 ✅ +2/2점
    _dm(monkeypatch, {"WUSDT": whale})
    p = _panel(root, "WUSDT", "Sharp rise")
    p._refresh_energy()
    t = _texts(p._energy_f)
    assert "  ✅ +2/2점" in t and "  고래 매수" in t


def test_panel_rows_reused(monkeypatch, root, flags):
    m = _dm(monkeypatch, {"HUSDT": _HUNTER_SQ})
    p = _panel(root, "HUSDT")
    p._refresh_energy()
    before = [e[1] for e in p._energy_pool]
    m._ind_cache["HUSDT"]["bpr"] = 0.3                                    # 값만 변경 → 같은 모양
    p._refresh_energy()
    assert [e[1] for e in p._energy_pool] == before                       # 위젯 그대로 (수정 전: 매번 전체 삭제·재생성)
    assert all(w.winfo_exists() for w in before)
    assert "숏" in " ".join(_texts(p._energy_f))


# ── H5·H6: 태그 설명·종합분석 Player 줄 ─────────────────────────────
def test_tag_descriptions_match_rules():
    text = " ".join(v[0] for v in _TAG_META.values())
    for wrong in ("90%+", "대형 단일 체결", "기관급", "지속 누적", "활동 포착"):
        assert wrong not in text
    assert "85%+" in _TAG_META["FOMO 극단"][0] and "80%+" in _TAG_META["청산 헌터"][0]


def test_verdict_player_text_full_names():
    tags = [("🐋 고래 매도", "#f00", 90), ("💰 FR+ 과열", "#f80", 80), ("🎯 청산 헌터", "#f00", 70)]
    r = DerivativeVerdictPanel.analyze(oi_change_pct=0.0, player_tags=tags)
    assert r.derivative_line.summary == "OI(10분) +0.0%·🐋 고래 매도·💰 FR+ 과열 외 1"
    r = DerivativeVerdictPanel.analyze(oi_change_pct=0.0, player_tags=tags[:1])
    assert r.derivative_line.summary == "OI(10분) +0.0%·🐋 고래 매도"
