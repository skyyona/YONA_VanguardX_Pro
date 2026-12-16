"""
tests/middle/test_tech_reaudit_fixes.py
3열 '기술 분석' 재점검 결함 T1~T5 (2026-12-15)
 T1 봉 조회 멈춤(마지막 1분봉 180초 초과) → 지표·EMA '갱신 대기' (2열 C2와 같은 기준)
 T2 1h 20봉 미만 → EMA 값 줄에 현재가를 계산값처럼 표시하지 않음
 T3 G_ema 비교 대상 문구 — 현재가가 아니라 마지막 마감 1h 종가
 T4 VWAP 이탈률 기준가(마지막 마감 5분봉 종가) 설명
 T5 4TF ATR 범위 경계 — 반올림으로 범위 끝과 같아 보이는 ❌는 소수 4자리
네트워크 없음.
"""
import time
import tkinter as tk

import pytest

import middle.widget.panel_col3 as col3
import middle.widget.shared_context as _ctx
from middle.data.data_manager import MiddleDataManager
from middle.models import OHLCVBar
from middle.widget.middle_panel import MiddlePanel


@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.geometry("563x420+20+20")
    yield r
    r.destroy()


GATES = {"mode": "Sharp decline", "leverage": 10, "long": None, "short": None, "rsi15": 44.0, "rsi15_ready": True,
         "macro_ema": True, "volume_mult": 1.5}


class _DM:
    def __init__(self, last_ms):
        self.last_ms = last_ms

    def engine_gates(self, sym, mode, ind):
        return dict(GATES, mode=mode)

    def listing_age_hours(self, sym):
        return None

    def get_last_close(self, sym, tf):
        return self.last_ms

    def engine_atr_band(self, mode):
        return (1.85, 6.0)


def _ind(**kw):
    base = {"rsi": 55.0, "bpr": 0.55, "vss": 1.3, "atr": 3.4, "_atr_ready": True, "_bars_1h": 199, "_data_ready": True,
            "align": "역배열", "e5": 99.0, "e10": 99.5, "e20": 100.0, "e50": 102.0, "pattern": "패턴 없음",
            "vwap": "VWAP 위 +0.50% (매수 우세)", "volume_ratio": 1.32}
    base.update(kw)
    return base


def _panel(root, monkeypatch, ind, age_sec=30.0, mode="Sharp decline"):
    d = _DM(int((time.time() - age_sec) * 1000) if age_sec is not None else 0)
    monkeypatch.setattr(_ctx, "_data_mgr", d)
    holder = {"ind": ind}
    for name, val in (("get_ind", lambda s: holder["ind"]), ("get_listing_days", lambda s: 0),
                      ("fr_ready", lambda s: False), ("bars_ready", lambda s: True), ("ind_ready", lambda s: True)):
        monkeypatch.setattr(col3, name, val)
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._ind_f, p._ema_f = tk.Frame(p), tk.Frame(p)
    p._ind_f.pack(fill="x"); p._ema_f.pack(fill="x")
    p._sel_var, p._sort_mode, p._nl_rows = tk.StringVar(root, "AUSDT"), mode, {}
    root.update()
    return p, holder, d


def _labels(w):
    out = []
    for c in w.winfo_children():
        out += ([c] if isinstance(c, tk.Label) else []) + _labels(c)
    return out


def _texts(w):
    return [l.cget("text") for l in _labels(w)]


# ── T1 ────────────────────────────────────────────────────────
def test_stale_bars_show_wait_on_both_sections(root, monkeypatch):
    p, holder, d = _panel(root, monkeypatch, _ind(), age_sec=200)
    p._refresh_indicators(); p._refresh_ema()
    assert _texts(p._ind_f) == ["⏸ 갱신 대기 — 마지막 1분봉 3분 전 마감 · 지표 표시 보류"]
    assert _texts(p._ema_f) == ["EMA Trend (1h) — 갱신 대기"]
    d.last_ms = int((time.time() - 20) * 1000)                                   # 봉 다시 들어옴 → 값 표시
    p._refresh_indicators(); p._refresh_ema()
    assert "55.0 (Neutral)" in _texts(p._ind_f)
    assert "  ❌ 역배열 (EMA5·10·20)" in _texts(p._ema_f)


@pytest.mark.parametrize("age, stale", [(None, None), (30.0, None), (179.0, None), (181.0, 3), (3600.0, 60)])
def test_stale_threshold_same_as_col2(root, monkeypatch, age, stale):
    p, _, _ = _panel(root, monkeypatch, _ind(), age_sec=age)
    assert p._COL2_STALE_SEC == 180                                              # 2열 C2와 같은 기준 (단일 정의)
    assert p._ind_stale_min("AUSDT") == stale                                    # 봉 없음(상장 직후) = 판정 안 함


def test_not_ready_message_kept_before_stale(root, monkeypatch):
    p, _, _ = _panel(root, monkeypatch, _ind(_data_ready=False), age_sec=600)
    p._refresh_indicators()
    assert _texts(p._ind_f) == ["⚠ 데이터 준비 중 — 상세 갱신 후 지표 표시"]


def test_stale_with_real_data_manager_cache():
    m = MiddleDataManager()
    t = int(time.time() * 1000) - 10 * 60_000
    m._ohlcv_cache["AUSDT"] = {"1m": [OHLCVBar(t - 60_000, 1, 1, 1, 1, 1, 1, t - 1)]}
    old = _ctx._data_mgr
    _ctx._data_mgr = m
    try:
        assert col3._Col3Mixin._ind_stale_min(MiddlePanel.__new__(MiddlePanel), "AUSDT") == 10
    finally:
        _ctx._data_mgr = old


# ── T2·T3 ────────────────────────────────────────────────────
def test_short_history_hides_price_as_ema_and_engine_note(root, monkeypatch):
    p, holder, _ = _panel(root, monkeypatch, _ind(_bars_1h=12, align="혼조", e5=100.0, e10=100.0, e20=100.0, e50=100.0))
    p._refresh_ema()
    t = _texts(p._ema_f)
    assert "EMA 값 계산 전 — EMA5·10·20은 1h 20봉, EMA50은 50봉부터" in t
    assert not any("EMA5 100" in x for x in t)                                   # 기존: EMA5 100.00 · EMA10 100.00 · EMA20 100.00
    assert ("엔진 G_ema (EMA5 vs EMA50, Sharp decline): EMA5 = EMA50 → 롱·숏 모두 차단 · 20봉 미만 → 둘 다 마지막 1h 종가"
            in t)
    holder["ind"] = _ind(_bars_1h=30)
    p._refresh_ema()
    t = _texts(p._ema_f)
    assert "EMA5 99.000 · EMA10 99.500 · EMA20 100.00 · EMA50 부족(50봉)" in t
    assert any(x.endswith("· EMA50 부족 → 마지막 1h 종가와 비교") for x in t)
    assert not any("현재가로 비교" in x for x in t)


# ── T4 ────────────────────────────────────────────────────────
def test_vwap_basis_explained(root, monkeypatch):
    p, _, _ = _panel(root, monkeypatch, _ind())
    p._refresh_indicators()
    assert ("패턴 = 마지막 마감 5분봉 · VWAP = 5분봉 최근 79개(약 6.6시간) · 이탈률 = 마지막 마감 5분봉 종가 기준"
            in _texts(p._ind_f))


# ── T5 ────────────────────────────────────────────────────────
@pytest.mark.parametrize("atr, expect", [
    (1.8496, "엔진 4TF ATR 범위 1.8500~6.0000% · ATR 1.8496% ❌"),   # 기존: 'ATR 1.85% ❌' (범위 1.85~)
    (1.85,   "엔진 4TF ATR 범위 1.85~6.00% · ATR 1.85% ✅"),
    (1.8449, "엔진 4TF ATR 범위 1.85~6.00% · ATR 1.84% ❌"),
    (6.004,  "엔진 4TF ATR 범위 1.8500~6.0000% · ATR 6.0040% ❌"),
    (3.4,    "엔진 4TF ATR 범위 1.85~6.00% · ATR 3.40% ✅"),
])
def test_fourtf_atr_boundary_digits(root, monkeypatch, atr, expect):
    p, _, _ = _panel(root, monkeypatch, _ind(atr=atr), mode="4TF Optimization")
    monkeypatch.setattr(_ctx, "engine_atr_band", lambda mode: (1.85, 6.0))
    p._refresh_indicators()
    assert expect in _texts(p._ind_f)


# ── 폭: 가장 긴 새 문구가 3열 폭(563px)에서 잘리지 않음 ─────────────
def test_new_lines_fit_column_width(root, monkeypatch):
    p, holder, _ = _panel(root, monkeypatch, _ind(_bars_1h=12, align="혼조", e5=100.0, e10=100.0, e20=100.0, e50=100.0,
                                                     atr=1.8496), mode="Sharp decline")
    p._refresh_indicators(); p._refresh_ema(); root.update()
    for f in (p._ind_f, p._ema_f):
        for lb in _labels(f):
            assert lb.winfo_reqwidth() <= lb.winfo_width() + 1, lb.cget("text")
    p._sort_mode = "4TF Optimization"
    monkeypatch.setattr(_ctx, "engine_atr_band", lambda mode: (1.85, 6.0))
    p._refresh_indicators(); root.update()
    for lb in _labels(p._ind_f):
        assert lb.winfo_reqwidth() <= lb.winfo_width() + 1, lb.cget("text")
