"""
tests/middle/test_middle_7_fixes.py
중단 모듈 최종 재확인 결함 A1·A2·B1·B2·C1·C2·D1 (2026-12-25)
 A1 WS 봉 마감 접합이 상한보다 짧은 목록(상장 초기)의 실제 첫 봉을 버리지 않음 — REST 갱신 경로와 같은 봉 수·같은 값
 A2 상세 갱신 롱숏 조회 실패 때 180초 안에 받은 값(STAGE2)·수신 시각 유지 — 엔진 종목은 그대로 진입 보류
 B1 엔진 G8 청산 근접·펀딩비 문구와 파생 탭 숫자가 반올림으로 기준과 같아 보이지 않음
 B2 STAGE3 상장 직후 1h 봉 없음 → 상세 갱신과 같은 ATR 0.0 (1h 조회 실패는 기존 2.0)
 C1 3열 헤더 '롱 대기·숏 대기'가 Sort by 모드 방향 고정(G0)과 모순되지 않음
 C2 1열 Volatility ATR 0 → '진입 차단' 아님 (엔진 G4 생략)
 D1 3열 부호 숫자 '-0.0' 표시 없음
네트워크 없음.
"""
import math
import pathlib
import random
import tempfile
import time
import tkinter as tk
import types

import pytest

import middle.data.data_manager as dm_mod
import middle.widget.middle_panel as mp_mod
import middle.widget.shared_context as _ctx
from bottom_engine.strategy_settings.realtrade_strategy_sort_by import MODE_CONFIG, get_mode_config
from middle.analysis.atr_percent import AtrPercent
from middle.analysis.number_text import signed
from middle.data.blacklist import BlacklistManager
from middle.models import OHLCVBar
from middle.widget.middle_panel import MiddlePanel
from tests.middle.test_deriv_reaudit_fixes import _draw
from tests.middle.test_deriv_tab import _BASE, flags, root  # noqa: F401 — fixture
from tests.middle.test_middle_final_fixes import env  # noqa: F401 — fixture
from tests.middle.test_middle_g_fixes import B, ENG, _HdrDM, _cycle, mkt  # noqa: F401 — fixture
from tests.middle.test_volatility_fixes import _bars_upto, dm  # noqa: F401 — fixture

_DAY, _HOUR = 86_400_000, 3_600_000


# ── A1 ────────────────────────────────────────────────────────
class _Listed:
    """상장 시각(onboard) 이후 봉만 있는 시장 — REST는 상장 뒤 마감 봉 전부(최대 limit-1)를 돌려줌 (바이낸스와 같음)."""
    def __init__(self, now_ms, onboard_ms):
        self.now, self.onboard = now_ms, onboard_ms

    def bar(self, tf, t):
        ms = dm_mod._TF_MS[tf]
        p = 100.0 + 10 * math.sin(t / ms / 3.0) + (t // ms) % 7
        return OHLCVBar(t, p, p + 2, p - 2, p + 1, 10.0 + (t // ms) % 5, 1000.0, t + ms - 1)

    def fetch(self, sym, tf, limit=200):
        ms = dm_mod._TF_MS[tf]
        end = int(self.now) // ms * ms                                  # 진행 중 봉 시작
        start = max(end - (limit - 1) * ms, (self.onboard + ms - 1) // ms * ms)
        return [self.bar(tf, t) for t in range(start, end, ms)]


@pytest.mark.parametrize("days", [40, 36, 200])     # 40일: 39 → 40봉 · 36일: StochRSI 최소 36봉이 되는 날 · 200일: 꽉 찬 79봉
def test_a1_ws_splice_matches_rest_path(env, monkeypatch, days):
    dm, _ = env
    t0 = (int(time.time() * 1000) // _DAY) * _DAY - 1_000              # UTC 00:00 1초 전
    mk = _Listed(t0, t0 - days * _DAY)
    monkeypatch.setattr(dm_mod, "time", types.SimpleNamespace(time=lambda: mk.now / 1000, sleep=time.sleep))
    dm._ohlcv_svc = mk
    dm._engine_sym = B
    dm._onboard_map[B] = mk.onboard
    dm._refresh_detail(B)
    n = len(dm._ohlcv_cache[B]["1d"])
    mk.now = t0 + 2_000                                                 # 1d 봉 마감 — WS가 먼저 도착
    last = dm._ohlcv_cache[B]["1d"][-1]
    dm._on_kline_closed(B, "1d", mk.bar("1d", last.close_time + 1))
    ws_bars, ws = list(dm._ohlcv_cache[B]["1d"]), dict(dm.get_ind(B)["tf1d"])
    dm._refresh_detail(B)                                               # 같은 봉을 REST로
    rs_bars, rs = list(dm._ohlcv_cache[B]["1d"]), dict(dm.get_ind(B)["tf1d"])
    assert ws_bars == rs_bars                                           # 수정 전: 짧은 목록은 1봉 적음
    assert len(ws_bars) == min(n + 1, dm_mod._KLINES_LIMITS["1d"] - 1)
    assert (ws["k"], ws["d"], ws["dir"]) == (rs["k"], rs["d"], rs["dir"])   # 수정 전 36일: WS 50/50 ↔ · REST 실제 값


# ── A2 ────────────────────────────────────────────────────────
def test_a2_detail_ls_failure_keeps_fresh_stage2_value(mkt):
    dm, mk, v = mkt
    dm._engine_sym = ENG
    dm._last_detail_sym = B
    _cycle(dm)
    dm._refresh_detail(B)                                               # 클릭
    mk.now += 30_000
    v.ls = 61.0
    dm._refresh_topn_scores(100)                                        # STAGE2 롱 61%
    ts = dm.get_ind(B)["_ls_ts"]
    mk.now += 5_000
    v.ls = None                                                         # 5초 뒤 30초 주기 상세 갱신 롱숏 실패
    dm._refresh_detail(B)
    ind = dm.get_ind(B)
    assert ind["long_ratio"] == 61.0 and ind["_ls_ts"] == ts and dm.deriv_ready(B)["ls"]   # 수정 전: 50%·미수신
    assert ind["_player_keys"] is not None and dm._deriv_cache[B][2] is not None
    mk.now += 20_000
    last = dm._ohlcv_cache[B]["1m"][-1]
    dm._on_kline_closed(B, "1m", OHLCVBar(last.close_time + 1, 1, 2, 1, 1, 1, 1, last.close_time + 60_000))
    assert dm.get_ind(B)["long_ratio"] == 61.0 and dm.get_ind(B)["_ls_ts"] == ts   # 봉 마감 재계산도 같은 값·시각
    mk.now += 160_000                                                   # 받은 지 180초 넘음 → 미수신 (ind_ready와 같은 기준)
    dm._refresh_detail(B)
    assert dm.get_ind(B)["_player_keys"] is None and not dm.deriv_ready(B)["ls"]


def test_a2_engine_pinned_during_reused_compute_not_written(mkt):
    """재사용 판단(상세 갱신 잠금) 뒤 계산 중에 이 종목이 엔진 종목으로 고정 → 재사용 롱숏 결과를 엔진 입력으로 쓰지 않음."""
    dm, mk, v = mkt
    dm._engine_sym = ENG
    dm._last_detail_sym = B
    _cycle(dm)
    dm._refresh_detail(B)
    mk.now += 30_000
    v.ls = 61.0
    dm._refresh_topn_scores(100)
    before = dict(dm.get_ind(B))
    mk.now += 5_000
    v.ls = None
    orig = dm._compute_detail

    def pinned(*a, **k):
        dm._engine_sym = B                                              # set_engine_symbol(B)가 이 순간 실행
        return orig(*a, **k)
    dm._compute_detail = pinned
    dm._refresh_detail(B)
    assert dm.get_ind(B) == before                                      # 수정 전 방안: 재사용 61%로 만든 키가 엔진 입력
    dm._compute_detail = orig
    dm._refresh_detail(B)                                               # 고정이 시작한 엔진 상세 갱신 — 롱숏 실패 → 진입 보류
    assert dm.get_ind(B)["_player_keys"] is None and dm.get_ind(B)["long_ratio"] == 50.0


def test_a2_engine_symbol_still_held(mkt):
    dm, mk, v = mkt
    dm._engine_sym = ENG
    dm._refresh_detail(ENG)
    assert dm.get_ind(ENG)["_player_keys"] is not None
    mk.now += 5_000
    v.ls = None
    dm._refresh_detail(ENG)                                             # 엔진 종목 — 입력 규칙 그대로 (진입 보류)
    assert dm.get_ind(ENG)["_player_keys"] is None and dm.get_ind(ENG)["long_ratio"] == 50.0


# ── B1 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("liq, want, basis", [
    (-2.996, "-2.996% ⚠", "엔진 금지 < 3.000% (G8)"),                 # 수정 전 '-3.00% ⚠' · '< 3.00%'
    (-2.4, "-2.40% ⚠", "엔진 금지 < 3.00% (G8)"),                     # 경계 아님 — 기존 2자리
    (-3.004, "-3.004%", "엔진 금지 < 3.000% (G8)"),                   # 통과 (⚠ 없음)
])
def test_b1_liq_text_shows_comparison(monkeypatch, root, flags, liq, want, basis):
    m, _, t = _draw(monkeypatch, root, dict(_BASE, liq_long_pct=liq, liq_short_pct=4.9, funding_rate=0.03))
    assert want in t and basis in t
    g = m.engine_gates("AUSDT", "24h Ticker", m.get_ind("AUSDT"))
    if liq > -3.0:
        d = 3 if liq == -2.996 else 2
        assert g["long"] == g["deriv_long"] == f"롱 청산가 근접도 {abs(liq):.{d}f}% < liq_safe {3.0:.{d}f}% (G8)"
    else:
        assert g["deriv_long"] is None


@pytest.mark.parametrize("fr, txt, blocked", [(0.2004, "+0.2004%", True), (0.2, "+0.200%", False),
                                              (0.3, "+0.300%", True), (-0.2003, "-0.2003%", False)])
def test_b1_fr_text_shows_comparison(monkeypatch, root, flags, fr, txt, blocked):
    m, _, t = _draw(monkeypatch, root, dict(_BASE, funding_rate=fr))
    assert txt in t                                                     # 수정 전 0.2004·0.2000 모두 '+0.200%'
    g = m.engine_gates("AUSDT", "24h Ticker", m.get_ind("AUSDT"))
    assert (g["deriv_long"] == f"FR {txt} 롱 과밀 과열 (G8)") == blocked
    if fr < 0:
        assert g["deriv_short"] == f"FR {txt} 숏 과밀 음수 (G8)"


# ── B2 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("listed_min, want", [(30, 0.0), (24 * 60, 2.0)])   # 상장 30분 → 0.0 · 상장 하루(1h 조회 실패) → 기존 2.0
def test_b2_stage3_no_1h_bars(dm, monkeypatch, listed_min, want):
    now_ms = int(time.time() * 1000)
    dm._sorted_tickers = dm._sorted_tickers[:1]
    dm._onboard_map["S0USDT"] = now_ms - listed_min * 60_000
    dm._ohlcv_svc = types.SimpleNamespace(
        fetch=lambda s, tf, limit=None: [] if tf == "1h" else _bars_upto(tf, limit - 1, now_ms))
    dm._refresh_topn_klines(1)
    ind = dm._ind_cache["S0USDT"]
    assert ind["atr"] == ind["atr_pct"] == want and ind["_atr_ready"] is False
    assert want == 0.0 or ind["_data_ready"] is True                    # 조회 실패 — V4 그대로


def test_b2_stage3_engine_line_matches_detail(dm, monkeypatch, flags):
    now_ms = int(time.time() * 1000)
    dm._sorted_tickers = dm._sorted_tickers[:1]
    dm._onboard_map["S0USDT"] = now_ms - 30 * 60_000
    dm._ohlcv_svc = types.SimpleNamespace(
        fetch=lambda s, tf, limit=None: [] if tf == "1h" else _bars_upto(tf, limit - 1, now_ms))
    dm._refresh_topn_klines(1)
    ind = dm._ind_cache["S0USDT"]
    ind.update(_stage2_ready=True, long_ratio=50.0, funding_rate=0.0, _ls_ts=time.time(), _fr_ts=time.time())
    dm_mod._apply_liq(ind)
    detail = dict(ind, atr=AtrPercent.calculate([]), atr_pct=AtrPercent.calculate([]))   # 상세 갱신 경로 값
    dm_mod._apply_liq(detail)
    assert (ind["liq_long_pct"], ind["liq_short_pct"]) == (detail["liq_long_pct"], detail["liq_short_pct"])
    g, g2 = dm.engine_gates("S0USDT", "24h Ticker", ind), dm.engine_gates("S0USDT", "24h Ticker", detail)
    assert g["deriv_long"] == g2["deriv_long"] is not None              # 수정 전: STAGE3 None · 상세 갱신 ⛔


# ── C1 ────────────────────────────────────────────────────────
def _hdr(monkeypatch, root, m4, mode):
    row = (B, 900, m4, "#11de93", "  +3.00%", "#11de93", "+3.00%", "#11de93", "▲▲ 상승 진행", "#11de93", 3)
    monkeypatch.setattr(_ctx, "_data_mgr", _HdrDM(row, int(time.time() * 1000)))
    p = MiddlePanel.__new__(MiddlePanel)
    p._hdr_f, p._sel_var, p._action_bar, p._assigned_sym = tk.Frame(root), tk.StringVar(root, B), None, ""
    p._sort_mode = mode
    p._refresh_header()
    return [w.cget("text") for f in p._hdr_f.winfo_children() for w in f.winfo_children()]


@pytest.mark.parametrize("mode", list(MODE_CONFIG) + ["Pending Listing"])
@pytest.mark.parametrize("m4", ["▲ 롱 대기", "▼ 숏 대기", "▲ 거시차단", "▼ 거시차단", "↔ 중립", "─ 로딩중"])
def test_c1_header_follows_mode_direction(monkeypatch, root, mode, m4):
    t = _hdr(monkeypatch, root, m4, mode)
    bias = get_mode_config(mode).direction_bias if mode in MODE_CONFIG else None
    wrong = (m4[0] == "▲" and bias == "short_only") or (m4[0] == "▼" and bias == "long_only")
    if wrong:                                                           # 수정 전: Sharp decline '▲ 롱 대기' 등
        assert f"  — {'숏' if bias == 'short_only' else '롱'} 전용 " in t and f"  {m4} " not in t
    else:
        assert f"  {m4} " in t
    assert "▲▲ 상승 진행" in t and "  +3.00%" in t                     # 다른 칸 그대로


def test_c1_modes_with_direction_lock_exist():
    assert {get_mode_config(m).direction_bias for m in MODE_CONFIG} >= {"short_only", "long_only"}


# ── C2 ────────────────────────────────────────────────────────
def _vol_label(monkeypatch, root, dm, atr):
    t = dm._tkr_map["S0USDT"]
    dm._sorted_tickers = dm._tickers = [t]
    dm._vol_rank = {t.symbol: 1}
    for n in ("request_selected", "start_auto_refresh", "stop_auto_refresh", "clear_selected"):
        monkeypatch.setattr(dm, n, lambda *a: None)
    dm._ind_cache = {t.symbol: dict(dm._simple_ind(t), atr=atr, atr_pct=atr, _atr_ready=True, _data_ready=True)}
    bl = BlacklistManager(pathlib.Path(tempfile.mkdtemp()) / "bl.json")
    for mod in (mp_mod, _ctx):
        monkeypatch.setattr(mod, "_data_mgr", dm)
        monkeypatch.setattr(mod, "_bl_mgr", bl)
    p = MiddlePanel(root)
    p._app_state = "RANKING"
    p._select_sort("Volatility", types.SimpleNamespace(destroy=lambda: None))
    root.update()
    txt = p._phase_labels[t.symbol][1].cget("text")
    p.destroy()
    return txt


def test_c2_volatility_atr_zero_not_blocked(monkeypatch, root, dm):
    lo, _ = dm.engine_atr_band("Volatility")
    assert _vol_label(monkeypatch, root, dm, 0.0) == "— ATR 0 · G4 생략"   # 수정 전: '▼ <x% 진입 차단'
    g = dm.engine_gates("S0USDT", "Volatility", dm.get_ind("S0USDT"))
    assert not (g["long"] or "").startswith("ATR") and not (g["short"] or "").startswith("ATR")   # 엔진 G4 생략과 같음
    assert _vol_label(monkeypatch, root, dm, lo / 2) == f"▼ <{lo:.2f}% 진입 차단"                 # 0 초과 하한 미만은 그대로


# ── D1 ────────────────────────────────────────────────────────
def test_d1_signed_never_minus_zero():
    assert signed(-0.04, 1) == "+0.0" and signed(-0.0004, 3) == "+0.000" and signed(-0.004, 2) == "+0.00"
    assert signed(-0.06, 1) == "-0.1" and signed(0.04, 1) == "+0.0" and signed(2.5, 1) == "+2.5"
    rnd = random.Random(1225)
    for _ in range(20_000):
        v, d = rnd.uniform(-5, 5) * 10 ** rnd.randint(-4, 1), rnd.randint(0, 3)
        s, old = signed(v, d), f"{v:+.{d}f}"
        assert s == old or (old.lstrip("-+").strip("0.") == "" and old.startswith("-") and s == "+" + old[1:])


# 다른 방식으로 이미 '-0.0'이 나오지 않는 줄 — FR 0.0005 미만은 '0.001% 미만' · OI는 위에서 round()+0.0 ·
# FR 음수 문구는 digits_vs(fr, 0.0)로 0과 비교가 뒤집히지 않는 자릿수
_GUARDED = ('fr_txt = (f"{fr:+.{digits_vs(fr, _FR_THRESHOLD, -_FR_THRESHOLD, digits=3)}f}%"',
            'self._row(head, self._seg(f"{oi:+.1f}%"', "f\"FR {res['fr']:+.{_fd}f}% 음수\"")


def test_d1_col3_signed_texts_use_signed():
    src = pathlib.Path(__import__("middle.widget.panel_col3", fromlist=["x"]).__file__).read_text(encoding="utf-8-sig")
    left = [ln.strip() for ln in src.splitlines() if ":+." in ln and "+ 0.0" not in ln and "signed(" not in ln
            and not ln.strip().startswith("#") and not any(g in ln for g in _GUARDED)]
    assert left == [], left                                             # 3열 부호 숫자 전부 '-0.0' 방지
    assert all(sum(g in ln for ln in src.splitlines()) == 1 for g in _GUARDED)   # 예외 줄이 실제로 있음
