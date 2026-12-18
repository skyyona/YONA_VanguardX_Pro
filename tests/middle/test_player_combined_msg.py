"""
tests/middle/test_player_combined_msg.py
3열 에너지 패널 복수 플레이어 통합 메시지 — 절단 전 전체 태그 키, 정확한 키 일치,
상승·하락 혼재 시 경고(한쪽 메시지 우선 표시 금지).
상황 설명만 — 엔진 진입 권장 문구 없음 (2026-12-01 P1).
"""
import threading
import time
import tkinter as tk

import pytest

import middle.widget.shared_context as _ctx
from middle.data.data_manager import MiddleDataManager
from middle.widget.constants import NEGATIVE, ORANGE, POSITIVE
from middle.widget.middle_panel import MiddlePanel

_MIXED = ("상승·하락 플레이어 혼재\n→ 방향 신호 상충", ORANGE)


@pytest.mark.parametrize("keys,expected", [
    # 세력 매집 + 고래 매도 — 기존 '고래' 글자 판정으로 '가장 강력한 상승 신호'였던 경우
    (["세력 매집", "고래 매도"], _MIXED),
    # 상승 2 + 하락 2 — 기존 상승 우선 판정으로 '가장 강력한 상승 신호'였던 경우
    (["세력 매집", "기관 유입", "롱 스퀴즈", "청산 헌터"], _MIXED),
    (["세력 매집", "고래 매수"],
     ("세력 + 대형 자금 동시 매집\n→ 강한 상승 신호", POSITIVE)),
    (["FR-", "세력 매집"],
     ("음수 펀딩비 + 세력 매집\n→ 이중 상승 신호", POSITIVE)),
    (["세력 분산", "청산 헌터"],
     ("세력 이탈 + 청산 헌터 동시 활동\n→ 강한 하락 압력", NEGATIVE)),
    (["FOMO 극단", "FR+ 과열"],
     ("FOMO + 펀딩비 과열 이중 경고\n→ 상승 말기 과열", ORANGE)),
    (["롱 스퀴즈", "청산 헌터"],
     ("롱 스퀴즈 + 청산 헌터\n→ 이중 하락 신호", NEGATIVE)),
    (["고래 매수", "FR-"],
     ("복수 상승 플레이어 동시 활동\n→ 롱 에너지 복합 확인", POSITIVE)),
    (["고래 매도", "FR+ 과열"],
     ("복수 하락 플레이어 동시 활동\n→ 숏 에너지 복합 확인", NEGATIVE)),
    (["고래 매수"], (None, None)),
])
def test_combined_msg_rules(keys, expected):
    assert MiddlePanel._player_combined_msg(keys) == expected


def test_energy_panel_uses_full_keys_beyond_display_top4(monkeypatch):
    """태그 6개(표시 상위 4개는 모두 하락 계열, 5·6번째 고래 매수·세력 매집) → 전체 키 기준 혼재 경고."""
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk 디스플레이 없음")
    root.withdraw()
    try:
        m = MiddleDataManager.__new__(MiddleDataManager)
        _ts = time.time()   # 봉 지표·롱숏·FR 수신 (ind_ready) — 미수신이면 Player 판정 보류 표시 (2026-12-01 H1)
        m._ind_cache = {"CUTUSDT": {"long_ratio": 86.0, "funding_rate": 0.105, "oi_change": 10.1, "vss": 2.6,
                                    "bpr": 0.66, "atr": 5.0, "price_change_pct": 1.0,
                                    "_data_ready": True, "_ls_ts": _ts, "_fr_ts": _ts}}
        m._lock, m._ohlcv_cache = threading.Lock(), {}   # 엔진 판단(engine_gates) — 15m 봉 없음
        m._tkr_map, m._onboard_map, m._ranking_rows = {}, {}, []
        m._vol_rank, m._engine_sym, m._last_detail_sym = {"CUTUSDT": 1}, "", ""   # 갱신 대상 — 지표 사용 (_ind_fresh)
        monkeypatch.setattr(_ctx, "_data_mgr", m)
        det = m.get_player("CUTUSDT")
        assert [t.tag_key for t in det.tags] == ["FOMO 극단", "FR+ 과열", "롱 스퀴즈", "청산 헌터"]
        assert det.keys[4:] == ["고래 매수", "세력 매집"]
        p = MiddlePanel.__new__(MiddlePanel)
        p._energy_f, p._sel_var, p._sort_mode = tk.Frame(root), tk.StringVar(root, "CUTUSDT"), "24h Ticker"
        p._refresh_energy()
        texts = [w.cget("text") for w in p._energy_f.winfo_children() if isinstance(w, tk.Label)]
        assert _MIXED[0].replace("\n", "  ") in texts      # 화면은 한 줄 (2026-12-16 P3)
        assert not any("FOMO + 펀딩비 과열" in t for t in texts)
    finally:
        root.destroy()
