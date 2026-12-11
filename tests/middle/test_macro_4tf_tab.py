"""
tests/middle/test_macro_4tf_tab.py
2열 Macro & 4TF Entry 탭 (2026-11-29 사용자 결정 F1·P1·D1·D2·경미, F2 백테스트 거시 데이터는 보류)
 F1 엔진 거시 판정 = 엔진 M4Entry G7.5 (같은 데이터에서 롱·숏 보류가 엔진과 같음) · '진입 가능' 대신 4TF 정렬 사실 + 엔진 보류 표시
 P1 위젯은 처음 1번만 만들고 값만 갱신 · 분석 패널 초기화 뒤 다시 만듦
 D1 데이터 부족(빈 dict·K 시리즈 없음)은 실제 중립과 구분 — '—'·'부족'·'데이터 부족'
 D2 하락 3/4 = 하락색 (기존 상승색)
 경미: 합의·신뢰도 분모 = 전체 7TF(2026-12-08 K3, 점수와 같은 분모 · 데이터 부족 시 '데이터 n/7') · K−D 정확히 2 = 방향 있음(엔진·거시·4TF와 같은 경계) · 신선 별 7칸 · RANKING 탭 안내 문구
네트워크 없음.
"""
import itertools
import tkinter as tk

import pytest

import middle.widget.panel_col2 as pc
from bottom_engine.models import ProhibitionFlags, StrategyParams
from bottom_engine.strategy.m4_entry import M4Entry
from middle.col2_chart_indicators.macro_4tf_entry import (
    MacroFourTFEntry, engine_macro_score, tf_has_data)
from middle.col2_chart_indicators.mtf_stochrsi import StochRSI
from middle.widget.constants import LIGHT_GREEN, ORANGE
from middle.widget.middle_panel import MiddlePanel

KEYS = ("tf1", "tf3", "tf5", "tf15", "tf1h", "tf4h", "tf1d")


def _tf(k, d, el="1시간 전", data=True):
    dr = StochRSI._classify(k, d) if data else "↔"
    return {"dir": dr, "col": "#4EA1FF", "k": k, "d": d, "elapsed": el if dr != "↔" else None, "div": None,
            "k_series": [k] * 5 if data else [], "d_series": []}


MISSING = _tf(50.0, 50.0, data=False)


# ── F1: 엔진 거시 판정 = 엔진 M4Entry G7.5 ─────────────────────────
def _engine_reason(htf, side):
    """G7.5 앞 게이트를 모두 통과하는 단기·지표 값 + 거시 3TF → M4Entry 실제 판정 사유."""
    p = StrategyParams(sort_mode="4TF Optimization",
                       prohibition=ProhibitionFlags(long_short_open=False, short_long_open=False))
    p.use_macro = True
    long = side == "long"
    kd = (40.0, 15.0) if long else (60.0, 85.0)
    ind = {k: _tf(*kd) for k in ("tf1", "tf3", "tf15")}
    ind["tf5"] = _tf(20.0, 0.0) if long else _tf(85.0, 100.0)
    ind["tf5"]["div"] = "bull" if long else "bear"
    ind.update(htf)
    ind.update({"atr_pct": 0.0, "swing_bull": long, "swing_bear": not long, "rsi_div_bull": long,
                "rsi_div_bear": not long, "rsi_div_vol_ok": True, "tf15_rsi": 60.0 if long else 40.0, "_player_keys": []})
    return M4Entry.evaluate(side, ind, p)[1]


CASES = {"up": _tf(60.0, 50.0), "dn": _tf(40.0, 50.0), "flat": _tf(50.0, 49.0),
         "up2": _tf(52.0, 50.0), "dn2": _tf(48.0, 50.0), "missing": MISSING}


def test_engine_macro_score_matches_m4entry_g75():
    checked = 0
    for combo in itertools.product(CASES, repeat=3):
        htf = {key: dict(CASES[c]) for key, c in zip(("tf1h", "tf4h", "tf1d"), combo)}
        s = engine_macro_score(htf)
        for side, blocked in (("long", s <= -1), ("short", s >= 1)):
            reason = _engine_reason(htf, side)
            assert ("거시 추세" in reason) == blocked, (combo, side, s, reason)
            if blocked:
                assert f"({s:+d}/3)" in reason
            checked += 1
    assert checked == 6 ** 3 * 2


def test_macro_neutral_but_engine_blocks_case():
    """탭 MACRO(2/3 일치)는 중립이어도 엔진 거시 판정은 보류 — 두 기준을 함께 보여 줘야 하는 경우."""
    ind = {k: _tf(70.0, 60.0) for k in ("tf1", "tf3", "tf5", "tf15")}
    ind.update({"tf1h": _tf(40.0, 50.0), "tf4h": _tf(50.0, 49.0), "tf1d": _tf(50.0, 49.0)})
    r = MacroFourTFEntry.analyze_from_ind(ind)
    assert r.macro_trend.signal == "NEUTRAL" and r.macro_trend.engine_score == -1
    assert r.fourtf_align.aligned_count == 4 and r.fourtf_align.base_dir == "▲"
    assert "롱 진입 보류" in _engine_reason({k: ind[k] for k in ("tf1h", "tf4h", "tf1d")}, "long")


# ── D1·D2·경미: 계산 ──────────────────────────────────────────
def test_insufficient_data_not_shown_as_real_neutral():
    assert not tf_has_data({}) and not tf_has_data(MISSING) and tf_has_data(_tf(60.0, 50.0))
    assert tf_has_data({"dir": "▲", "k": 60.0, "d": 50.0})               # K 시리즈 키가 없는 dict는 데이터로 취급
    r = MacroFourTFEntry.analyze_from_ind({k: dict(MISSING) for k in KEYS})
    assert r.macro_trend.signal == "데이터 부족" and set(r.macro_trend.directions.values()) == {"—"}
    assert r.fourtf_align.n_valid == 0 and set(r.fourtf_align.directions.values()) == {"—"}
    assert r.signal_quality.direction == "데이터 부족" and r.signal_quality.n_valid == 0
    real = MacroFourTFEntry.analyze_from_ind({k: _tf(50.0, 49.0) for k in KEYS})   # 실제 중립
    assert real.macro_trend.signal == "NEUTRAL" and real.signal_quality.n_valid == 7


def test_down_3of4_uses_down_color():
    ind = {k: _tf(40.0, 50.0) for k in ("tf1", "tf3", "tf5")}
    ind["tf15"] = _tf(60.0, 50.0)
    fa = MacroFourTFEntry.analyze_from_ind(ind).fourtf_align
    assert (fa.aligned_count, fa.base_dir, fa.color) == (3, "▼", ORANGE)
    ind = {k: _tf(60.0, 50.0) for k in ("tf1", "tf3", "tf5")}
    ind["tf15"] = _tf(40.0, 50.0)
    assert MacroFourTFEntry.analyze_from_ind(ind).fourtf_align.color == LIGHT_GREEN


def test_agreement_denominator_is_all_seven_tfs():
    ind = {k: _tf(50.0, 49.0) for k in KEYS}
    ind["tf1d"] = _tf(60.0, 50.0)                                        # 1개만 방향
    sq = MacroFourTFEntry.analyze_from_ind(ind).signal_quality
    assert (sq.agree_n, sq.n_valid) == (1, 7) and sq.agree_pct == round(1 / 7, 4) and sq.reliability < 20
    ind["tf4h"] = dict(MISSING)                                          # 데이터 부족 TF — 데이터 수만 줄고 합의 분모는 7 그대로
    sq = MacroFourTFEntry.analyze_from_ind(ind).signal_quality
    assert sq.n_valid == 6 and sq.agree_pct == round(1 / 7, 4)


def test_kd_exactly_two_counts_as_direction_everywhere():
    ind = {k: _tf(52.0, 50.0) for k in KEYS}
    r = MacroFourTFEntry.analyze_from_ind(ind)
    assert r.macro_trend.signal.endswith("BULLISH") and r.fourtf_align.aligned_count == 4
    assert r.signal_quality.direction != "NEUTRAL" and r.signal_quality.agree_n == 7   # 기존: NEUTRAL 0/0


# ── 패널 ──────────────────────────────────────────────────────
@pytest.fixture()
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    r.geometry("700x400+20+20")
    yield r
    r.destroy()


def _panel(root, monkeypatch, ind, use_macro=True):
    holder = {"ind": ind}
    monkeypatch.setattr(pc, "get_ind", lambda s: holder["ind"])
    monkeypatch.setattr(pc, "m4_use_macro", lambda: use_macro)
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p.pack(fill="both", expand=True)
    p._macro_f = tk.Frame(p, width=681, height=352)
    p._macro_f.pack_propagate(False)
    p._macro_f.pack(anchor="nw")
    p._sel_var = tk.StringVar(root, "ABCUSDT")
    p._app_state = "ANALYSIS"
    root.update()
    return p, holder


def _texts(w):
    out = []
    def walk(x):
        if isinstance(x, tk.Label):
            out.append(x.cget("text"))
        for c in x.winfo_children():
            walk(c)
    walk(w)
    return out


def _widgets(w):
    out = [w]
    for c in w.winfo_children():
        out.extend(_widgets(c))
    return out


def _aligned_up_ind(h1=(60.0, 50.0)):
    ind = {k: _tf(70.0, 60.0) for k in ("tf1", "tf3", "tf5", "tf15")}
    ind.update({"tf1h": _tf(*h1), "tf4h": _tf(50.0, 49.0), "tf1d": _tf(50.0, 49.0)})
    return ind


def test_panel_engine_line_and_verdict(root, monkeypatch):
    p, holder = _panel(root, monkeypatch, _aligned_up_ind(h1=(40.0, 50.0)))   # 4/4 ▲ · 1h ▼ → 엔진 롱 보류
    p._refresh_macro()
    t = _texts(p._macro_f)
    assert "엔진 거시 -1/3 · 롱 보류" in t
    assert "  4TF 롱 정렬 4/4 — 엔진 거시 롱 보류" in t and not any("진입 가능" in x for x in t)
    holder["ind"] = _aligned_up_ind(h1=(60.0, 50.0))                           # 1h ▲ → 엔진 숏만 보류
    p._refresh_macro()
    t = _texts(p._macro_f)
    assert "엔진 거시 +1/3 · 숏 보류" in t and "  4TF 롱 정렬 4/4" in t


def test_panel_engine_line_mode_without_macro(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, _aligned_up_ind(h1=(40.0, 50.0)), use_macro=False)
    p._refresh_macro()
    t = _texts(p._macro_f)
    assert "엔진 거시 -1/3 · 현재 모드 미적용" in t and "  4TF 롱 정렬 4/4" in t


def test_panel_updates_in_place(root, monkeypatch):
    p, holder = _panel(root, monkeypatch, _aligned_up_ind())
    p._refresh_macro()
    before = _widgets(p._macro_f)
    holder["ind"] = {k: _tf(40.0, 50.0) for k in KEYS}
    p._refresh_macro()
    assert _widgets(p._macro_f) == before                                # 같은 위젯 (기존: 매번 64~66개 재생성)
    assert "  4TF 숏 정렬 4/4" in _texts(p._macro_f)
    for c in p._macro_f.winfo_children():                                # 분석 패널 초기화
        c.destroy()
    p._refresh_macro()
    assert "  4TF 숏 정렬 4/4" in _texts(p._macro_f)
    assert p._macro_f.winfo_reqheight() <= 352                           # 실제 차트 영역 높이 안


def test_panel_insufficient_data(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, {k: dict(MISSING) for k in KEYS})
    p._refresh_macro()
    t = _texts(p._macro_f)
    assert "1H —" in t and "데이터 부족" in t and t.count(" 부족") == 4 and "  1M 데이터 부족" in t
    assert " ⏳" not in t and "1M K:50" not in " ".join(t)               # 기존: 중립과 똑같이 ⏳·K:50


def test_panel_fresh_stars_seven(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, {k: _tf(70.0, 60.0, el="방금") for k in KEYS})
    p._refresh_macro()
    assert "★★★★★★★" in _texts(p._macro_f)                              # 기존 5칸 — 6·7개 표시 안 됨


def test_ranking_tab_shows_select_guide(root):
    p = MiddlePanel.__new__(MiddlePanel)
    tk.Frame.__init__(p, root)
    p._macro_f, p._mtf_f = tk.Frame(p), tk.Frame(p)
    p._app_state = "RANKING"
    p._show_select_guide(p._macro_f)
    p._show_select_guide(p._macro_f)                                      # 중복 생성 없음
    assert _texts(p._macro_f) == ["← 1열에서 코인 심볼을 클릭하세요"]
    p._app_state = "ANALYSIS"
    p._show_select_guide(p._mtf_f)
    assert _texts(p._mtf_f) == []


def test_warning_sign_without_variation_selector(root, monkeypatch):
    """'⚠'에 변형 선택자(U+FE0F)를 붙이면 Segoe UI에서 기호 뒤 약 2글자 빈칸 (2026-11-29 화면 캡처) — MTF·Macro 모두 없앰."""
    assert pc._Col2Mixin._mtf_signal(85.0, 80.0)[1] == "과매수 진입 ⚠"
    ind = {k: _tf(85.0, 75.0) for k in KEYS}                             # 4/4 ▲ · 1M K>80 → 추격 주의
    p, _ = _panel(root, monkeypatch, ind)
    p._refresh_macro()
    t = _texts(p._macro_f)
    assert "     1M  ⚠" in t and not any("\ufe0f" in x for x in t)
    src = open(pc.__file__, encoding="utf-8").read()
    assert "\ufe0f" not in src


# ── 2026-12-08 K2: '⏳ 교차 대기' = 기준 방향 있음 + 직전 봉보다 기준 방향으로 움직임 ─────────────
def _tf_prev(k, d, prev_k, prev_d):
    """직전 마감 봉 K·D가 있는 TF (k_series·d_series 마지막 2개 = 직전·현재)."""
    t = _tf(k, d)
    t["k_series"], t["d_series"] = [prev_k, k], [prev_d, d]
    return t


def _stat_texts(p):
    return {tf: c["stat"].cget("text") for tf, c in p._macro_w["cols"].items()}


def test_pending_only_when_moving_toward_base(root, monkeypatch):
    ind = {k: _tf(70.0, 60.0) for k in ("tf1", "tf3", "tf5")}            # 3/4 ▲
    ind["tf15"] = _tf_prev(48.0, 51.0, 49.0, 51.0)                       # K−D −2 → −3: ▲에서 멀어지는 중
    p, holder = _panel(root, monkeypatch, ind)
    p._refresh_macro()
    t = _texts(p._macro_f)
    assert _stat_texts(p)["15m"] == " ✗" and not any("교차" in x for x in t)   # 기존: ⏳ 15M 교차 대기
    assert "▲ 3/4" in t and "  롱 3/4 대기" in t and p._macro_w["sum_sub"].cget("text") == ""
    holder["ind"] = dict(ind, tf15=_tf_prev(48.0, 51.0, 47.0, 51.0))    # K−D −4 → −3: ▲ 쪽으로 다가가는 중
    p._refresh_macro()
    t = _texts(p._macro_f)
    assert _stat_texts(p)["15m"] == " ⏳" and "  ⏳ 15M 교차 대기" in t and "  롱 3/4 대기 — 15M 교차 중" in t


def test_pending_toward_base_for_short(root, monkeypatch):
    ind = {k: _tf(40.0, 50.0) for k in ("tf1", "tf3", "tf5")}            # 3/4 ▼
    ind["tf15"] = _tf_prev(53.0, 50.0, 52.0, 50.0)                       # K−D +2 → +3: ▼에서 멀어지는 중
    p, holder = _panel(root, monkeypatch, ind)
    p._refresh_macro()
    assert _stat_texts(p)["15m"] == " ✗"
    holder["ind"] = dict(ind, tf15=_tf_prev(53.0, 50.0, 54.0, 50.0))    # K−D +4 → +3: ▼ 쪽으로 다가가는 중
    p._refresh_macro()
    assert _stat_texts(p)["15m"] == " ⏳" and "  숏 3/4 대기 — 15M 교차 중" in _texts(p._macro_f)


def test_pending_without_previous_bar_keeps_rule(root, monkeypatch):
    ind = {k: _tf(70.0, 60.0) for k in ("tf1", "tf3", "tf5")}
    ind["tf15"] = _tf(48.0, 51.0)                                        # 직전 봉 값 없음 → 기존 판정(|K−D| ≤ 5 → ⏳)
    p, _ = _panel(root, monkeypatch, ind)
    p._refresh_macro()
    assert _stat_texts(p)["15m"] == " ⏳"


def test_neutral_short_trend_has_no_marks(root, monkeypatch):
    ind = {"tf1": _tf(80.0, 60.0), "tf3": _tf(51.0, 50.0), "tf5": _tf(40.0, 60.0), "tf15": _tf(49.0, 52.0)}
    p, _ = _panel(root, monkeypatch, ind)                                # ▲·↔·▼·▼ → 단기 중립 (기준 방향 없음)
    p._refresh_macro()
    stats = _stat_texts(p)
    assert all(s.strip() == "" for s in stats.values())                 # 기존: ✗·⏳·✗·⏳
    assert p._macro_w["cols"]["1m"]["dir"].cget("text") == " ▲"          # 방향은 그대로 표시
    assert "↔ 단기 중립   ▲1 · ▼2" in _texts(p._macro_f)


def test_macro_toward_directions():
    f = pc._Col2Mixin._macro_toward
    assert f(-3.0, -4.0, "▲") and not f(-3.0, -2.0, "▲") and not f(-3.0, -3.0, "▲")
    assert f(3.0, 4.0, "▼") and not f(3.0, 2.0, "▼") and f(3.0, None, "▼")


# ── 2026-12-08 K3: 합의·신뢰도 분모 = 점수와 같은 7 · 데이터 부족 시 '데이터 n/7' ────────────────
def test_new_listing_agreement_uses_seven(root, monkeypatch):
    ind = {k: dict(MISSING) for k in KEYS}
    ind.update({k: _tf(70.0, 50.0, el="방금") for k in ("tf1", "tf3", "tf5", "tf15")})   # 상장 1.5일 미만: 단기 4개만
    sq = MacroFourTFEntry.analyze_from_ind(ind).signal_quality
    assert (sq.agree_n, sq.n_valid, sq.agree_pct, sq.score) == (4, 4, round(4 / 7, 4), round(4 / 7, 4))
    assert sq.reliability == 57                                          # 기존: 합의 100% · 신뢰도 85%
    p, _ = _panel(root, monkeypatch, ind)
    p._refresh_macro()
    assert "   Agreement  4/7  57%  · 데이터 4/7" in _texts(p._macro_f)
    row = p._macro_w["sq_agree"].master
    assert row.winfo_reqwidth() <= 681                                   # 실제 2열 폭 안


def test_two_tfs_only_reliability_low(root, monkeypatch):
    ind = {k: dict(MISSING) for k in KEYS}
    ind.update({k: _tf(70.0, 50.0, el="방금") for k in ("tf1", "tf3")})  # 상장 3시간 미만
    sq = MacroFourTFEntry.analyze_from_ind(ind).signal_quality
    assert (sq.agree_n, sq.n_valid, sq.reliability) == (2, 2, 28)       # 기존: 2/2 100% · 85%


def test_full_data_agreement_text_unchanged(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, {k: _tf(70.0, 50.0) for k in KEYS})
    p._refresh_macro()
    t = _texts(p._macro_f)
    assert "   Agreement  7/7  100%" in t and not any("데이터 7/7" in x for x in t)


def test_no_data_agreement_text(root, monkeypatch):
    p, _ = _panel(root, monkeypatch, {k: dict(MISSING) for k in KEYS})
    p._refresh_macro()
    assert "   Agreement  0/7  0%  · 데이터 0/7" in _texts(p._macro_f)
