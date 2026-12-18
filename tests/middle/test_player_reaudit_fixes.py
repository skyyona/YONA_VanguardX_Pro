"""
tests/middle/test_player_reaudit_fixes.py
3열 'Player Detection' 재점검 결함 P1~P4 (2026-12-16)
 P1 STAGE2가 롱숏·펀딩비 중 하나만 받아도 WS 봉 마감 재계산 입력을 그 항목만 갱신 — 클릭 때 값·수신 시각으로 되돌아가지 않음
 P2 봉 조회 멈춤(마지막 1분봉 180초 초과) → Player 탭 '갱신 대기' (기술 분석 T1과 같은 기준)
 P3 복수 플레이어 통합 메시지 한 줄 — 태그 6개·Sharp 모드에서도 3열 높이(387px) 안
 P4 고래 매수·매도 설명 = 실제 기준(5분 거래량·1시간봉 종가 위치 BPR) · FR- 조합 문구 '음수 펀딩비'
네트워크 없음.
"""
import time
import tkinter as tk

import pytest

import middle.widget.shared_context as _ctx
from middle.analysis.tag_detector import _TAG_META, TagDetector
from middle.data.data_manager import MiddleDataManager
from middle.widget.middle_panel import MiddlePanel
from tests.middle.test_deriv_fetch_fail import _T0, _fr, _ls, _stage2, env  # noqa: F401 — 대역 (fixture)


# ── P1 ────────────────────────────────────────────────────────
def _recompute(dm):
    dm._compute_detail("AUSDT", dict(dm._ohlcv_cache["AUSDT"]), *dm._deriv_cache["AUSDT"])
    return dm._ind_cache["AUSDT"]


def test_stage2_ls_only_kept_by_bar_close_recompute(env):
    dm, now, feed = env
    feed.update(ls=_ls(60.0), fr=_fr(0.0001))
    dm._refresh_detail("AUSDT")                                   # 클릭 — 롱 60%·FR 0.01% (T0)
    now[0] = _T0 + 60
    feed.update(ls=_ls(82.0), fr=None)                            # STAGE2: 롱숏만 받음
    _stage2(dm)
    ind = _recompute(dm)                                          # 다음 1분봉 마감 재계산
    assert ind["long_ratio"] == 82.0 and ind["_ls_ts"] == _T0 + 60          # 수정 전: 60.0 · T0 (되돌아감)
    assert ind["funding_rate"] == 0.01 and ind["_fr_ts"] == _T0             # FR은 클릭 때 값·시각 그대로
    now[0] = _T0 + 150
    assert dm.ind_ready("AUSDT") is True                          # FR 150초 전·롱숏 90초 전 — 둘 다 180초 이내
    now[0] = _T0 + 181
    assert dm.ind_ready("AUSDT") is False                         # FR 수신 181초 전 → 채점 보류 (기존 기준 그대로)


def test_stage2_fr_only_kept_and_both_and_oi(env):
    dm, now, feed = env
    feed.update(ls=_ls(60.0), fr=_fr(0.0001))
    dm._refresh_detail("AUSDT")
    now[0] = _T0 + 60
    feed.update(ls=None, fr=_fr(0.0009))
    dm._oi_svc.fetch_changes = lambda s: (2.5, 4.0)
    dm._oi_svc.status = {"AUSDT": (now[0], True)}
    _stage2(dm)
    ind = _recompute(dm)
    assert (ind["funding_rate"], ind["_fr_ts"]) == (0.09, _T0 + 60)
    assert (ind["long_ratio"], ind["_ls_ts"]) == (60.0, _T0)
    assert (ind["oi_change"], ind["oi_change_1h"]) == (2.5, 4.0)          # 수정 전: 클릭 때 OI로 되돌아감
    now[0] = _T0 + 120
    feed.update(ls=_ls(70.0), fr=_fr(0.0002))                     # 둘 다 받음 — 기존 동작과 같음
    _stage2(dm)
    ind = _recompute(dm)
    assert (ind["long_ratio"], ind["funding_rate"], ind["_ls_ts"], ind["_fr_ts"]) == (70.0, 0.02, _T0 + 120, _T0 + 120)


def test_detail_ls_fail_then_stage2_ls_restores_player_keys(env):
    dm, now, feed = env
    feed.update(ls=None, fr=_fr(0.0001))
    dm._refresh_detail("AUSDT")
    assert dm._ind_cache["AUSDT"]["_player_keys"] is None         # 롱숏 실패 → 엔진 Player 판정 미준비 (12-01 P3 그대로)
    now[0] = _T0 + 60
    feed.update(ls=_ls(55.0), fr=None)
    _stage2(dm)
    ind = _recompute(dm)
    assert ind["_player_keys"] == [] and ind["long_ratio"] == 55.0          # 수정 전: 다시 None·50%


def test_rest_detail_stores_both_times_and_engine_symbol_unchanged(env):
    dm, now, feed = env
    feed.update(ls=_ls(60.0), fr=_fr(0.0001))
    dm._refresh_detail("AUSDT")
    assert dm._deriv_cache["AUSDT"][4:] == (_T0, _T0)
    dm._engine_sym = "AUSDT"                                      # 엔진 종목 — STAGE2가 건드리지 않음
    old = dm._deriv_cache["AUSDT"]
    now[0] = _T0 + 60
    feed.update(ls=_ls(90.0), fr=None)
    _stage2(dm)
    assert dm._deriv_cache["AUSDT"] is old


# ── P2·P3·P4 패널 ─────────────────────────────────────────────
@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.geometry("563x387+20+20")
    yield r
    r.destroy()


_WORST = dict(long_pct=86.0, fr_pct=0.12, oi_change_pct=-6.0, vss=3.0, bpr=0.2, atr_pct=3.5, price_chg_pct=6.0)


def _panel(root, last_age=20.0):
    det = TagDetector.detect(**_WORST)
    dm = MiddleDataManager()
    dm._vol_rank["AUSDT"] = 1
    dm._ind_cache["AUSDT"] = {"rsi": 40.0, "bpr": 0.2, "vss": 3.0, "atr": 3.5, "atr_pct": 3.5, "_atr_ready": True, "_bars_1h": 199,
                              "_data_ready": True, "vwap": "VWAP 아래 -1.00% (매도 우세)", "tf1h": {"k": 20.0}, "long_ratio": 86.0,
                              "funding_rate": 0.12, "oi_change": -6.0, "oi_change_1h": -6.0, "price_change_pct": 6.0,
                              "_ls_ts": time.time(), "_fr_ts": time.time(), "_player_keys": list(det.keys), "e5": 0.0, "e50": 0.0,
                              "liq_long_pct": -99.0, "liq_short_pct": 99.0, "_days_listed": 9999, "_days_known": True}
    t = int((time.time() - last_age) * 1000)
    from middle.models import OHLCVBar
    dm._ohlcv_cache["AUSDT"] = {"1m": [OHLCVBar(t - 60_000, 1, 1, 1, 1, 1, 1, t)]}
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._energy_f = tk.Frame(p)
    p._energy_f.pack(fill="both", expand=True)
    p._sel_var, p._nl_rows = tk.StringVar(root, "AUSDT"), {}
    return p, dm, det


def _labels(w):
    out = []
    for c in w.winfo_children():
        out += ([c] if isinstance(c, tk.Label) else []) + _labels(c)
    return out


def test_stale_bars_show_wait(root, monkeypatch):
    p, dm, _ = _panel(root, last_age=240.0)
    monkeypatch.setattr(_ctx, "_data_mgr", dm)
    p._sort_mode = "Sharp decline"
    p._refresh_energy()
    assert [l.cget("text") for l in _labels(p._energy_f)] == ["⏸ 갱신 대기 — 마지막 1분봉 4분 전 마감 · 판정 표시 보류"]
    dm._ohlcv_cache["AUSDT"]["1m"][-1].close_time = int(time.time() * 1000)   # 봉 다시 들어옴
    p._refresh_energy()
    assert "⚡ 에너지 균형" in [l.cget("text") for l in _labels(p._energy_f)]


@pytest.mark.parametrize("mode", ["Sharp rise", "Sharp decline", "24h Ticker", "Pending Listing"])
def test_worst_case_fits_and_message_one_line(root, monkeypatch, mode):
    p, dm, det = _panel(root)
    monkeypatch.setattr(_ctx, "_data_mgr", dm)
    assert len(det.keys) == 6
    p._sort_mode = mode
    p._refresh_energy()
    root.update()
    assert p._energy_f.winfo_reqheight() <= 387                  # 수정 전 Sharp 모드 399
    msgs = [l for l in _labels(p._energy_f) if "→" in l.cget("text") and "동시" in l.cget("text")]
    assert msgs and "\n" not in msgs[0].cget("text")
    for l in _labels(p._energy_f):
        assert l.winfo_height() >= l.winfo_reqheight() and l.winfo_reqwidth() <= l.winfo_width() + 1, l.cget("text")


@pytest.mark.parametrize("keys", [["세력 매집", "고래 매수"], ["FR-", "세력 매집"], ["세력 분산", "청산 헌터"],
                                  ["FOMO 극단", "FR+ 과열"], ["롱 스퀴즈", "청산 헌터"], ["고래 매수", "FR-"],
                                  ["고래 매도", "FR+ 과열"], ["세력 매집", "고래 매도"]])
def test_every_combined_message_single_line_fits(root, keys):
    msg, col = MiddlePanel._player_combined_msg(keys)
    lb = tk.Label(root, text=msg.replace("\n", "  "), font=("Segoe UI", 8, "bold"), wraplength=520, pady=3)
    lb.pack(fill="x", padx=8)
    root.update()
    assert lb.winfo_reqheight() <= 30 and lb.winfo_reqwidth() <= 547, msg        # 한 줄 (두 줄이면 약 41px)


def test_whale_and_fr_minus_wording():
    assert _TAG_META["고래 매수"][0] == "거래량 급증 + 1시간봉 종가 고점권(BPR) — 강한 매수 압력"
    assert _TAG_META["고래 매도"][0] == "거래량 급증 + 1시간봉 종가 저점권(BPR) — 강한 매도 압력"
    assert "체결" not in _TAG_META["고래 매수"][0] + _TAG_META["고래 매도"][0]     # BPR은 체결 방향이 아님
    assert MiddlePanel._player_combined_msg(["FR-", "세력 매집"])[0].startswith("음수 펀딩비 + 세력 매집")


def test_every_tag_action_single_line(root):
    for key, (action, _) in _TAG_META.items():
        lb = tk.Label(root, text=action, font=("Segoe UI", 8), wraplength=520, justify="left")
        lb.pack(fill="x", padx=14)
        root.update()
        assert lb.winfo_reqheight() <= 20 and lb.winfo_reqwidth() <= 520, (key, action)   # 기존 240px: 고래 설명 두 줄
        lb.destroy()


@pytest.mark.parametrize("width", [318, 400, 563])                 # 3열 최소(middle_panel minsize 318)·중간·실제 너비
def test_tag_action_and_message_follow_column_width(root, monkeypatch, width):
    # 고정 줄바꿈 폭(520)이면 좁은 3열에서 고래·기관 유입·세력 매집 설명이 가로로 잘림 → 실제 너비 따라 줄바꿈
    box = tk.Frame(root, width=width, height=2000)
    box.pack_propagate(False)
    box.pack()
    p, dm, det = _panel(box)
    monkeypatch.setattr(_ctx, "_data_mgr", dm)
    p._sort_mode = "24h Ticker"
    p._refresh_energy()
    for _ in range(3):
        root.update()
    acts = {a for a, _ in _TAG_META.values()}
    checked = [l for l in _labels(p._energy_f) if l.cget("text") in acts or "→" in l.cget("text")]
    assert len(checked) >= 2
    for l in checked:
        assert l.winfo_reqwidth() <= l.winfo_width() + 1, (width, l.cget("text"))
    if width >= 400:                                                # 넓으면 한 줄 (높이 387 안 — 최악 사례 테스트와 같음)
        assert all(l.winfo_reqheight() <= 30 for l in checked)
    box.destroy()


def test_wait_text_fits_min_column(root):
    from tkinter import font as tkfont
    f8b = tkfont.Font(root, family="Segoe UI", size=8, weight="bold")
    assert f8b.measure("⏸ 갱신 대기 — 마지막 1분봉 99분 전 마감 · 판정 표시 보류") <= 318 - 20
