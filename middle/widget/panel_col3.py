"""
middle/widget/panel_col3.py
3열 분석 패널 (기술지표/파생/에너지/종합판단) 믹스인
"""
from __future__ import annotations
import math
import time
from datetime import datetime
import tkinter as tk
from middle.widget.constants import *

# ── shared_context에서 헬퍼 함수 import (단일 정의, 중복 없음) ──
from middle.widget.shared_context import (bars_ready, fr_ready, get_ind, _live_ranking, get_ticker_info, get_player,
                                         get_listing_days, get_forecast, forecast_enabled, get_row,
                                         engine_gates, funding_interval_hours, listing_age_hours, ind_ready,
                                         deriv_ready, get_last_close)
import middle.widget.shared_context as _ctx
from middle.col3_analysis_panels.derivative_analysis.open_interest import OpenInterestPanel
from middle.col3_analysis_panels.derivative_analysis.funding_rate import FundingRatePanel
from middle.col3_analysis_panels.derivative_analysis.longshort_ratio import LongShortPanel
from middle.col3_analysis_panels.derivative_analysis.liquidation_proximity import LiquidationProximityPanel
from middle.col3_analysis_panels.technical_analysis.rsi import RSI
from middle.col3_analysis_panels.technical_analysis.bpr import BPR
from middle.col3_analysis_panels.technical_analysis.vss import VSS
from middle.analysis.atr_percent import AtrPercent
from middle.col3_analysis_panels.comprehensive_analysis.technical_verdict import TechnicalVerdictPanel
from middle.col3_analysis_panels.comprehensive_analysis.derivative_verdict import DerivativeVerdictPanel
from middle.col3_analysis_panels.comprehensive_analysis.recommended_leverage import RecommendedLeverage
from middle.col3_analysis_panels.player_detection.energy_balance import EnergyBalance
from middle.analysis.newlisted_lifecycle import lifecycle_summary
from middle.analysis.tag_detector import TagDetector
from middle.analysis.number_text import digits_vs, signed
from bottom_engine.constants import _FR_THRESHOLD
from bottom_engine.strategy_settings.realtrade_strategy_sort_by import get_mode_config, MODE_CONFIG
from middle.col1_ranking.ranking.sharp_rise_scorer import SharpRiseScorer
from middle.col1_ranking.ranking.sharp_decline_scorer import SharpDeclineScorer
from middle.analysis.trend import trend_text
from middle.col2_chart_indicators.mtf_stochrsi import StochRSI


class _Col3Mixin:
    """3열 분석 패널 믹스인."""

    # ─── 심볼 헤더 갱신 ───────────────────────────────────────
    def _refresh_header(self) -> None:
        for w in self._hdr_f.winfo_children():
            w.destroy()

        sym  = self._sel_var.get()
        # 1열 행과 같은 값 — 거래량 상위 200 밖 종목(24h Ticker·Newly Listed 목록)도 포함 (data_manager.get_row 단일 정의)
        data = get_row(sym)

        # ── Assign Symbol 버튼: sym 있으면 top-200 여부 무관하게 항상 갱신 ──
        action_bar = getattr(self, '_action_bar', None)
        if action_bar is not None and sym:
            for w in action_bar.winfo_children():
                if hasattr(w, '_is_assign_btn'):
                    w.destroy()
            is_assigned = (self._assigned_sym == sym)
            assign_btn = tk.Button(
                action_bar,
                text="✓  Assigned" if is_assigned else "  Assign Symbol  ",
                bg=POSITIVE       if is_assigned else "#252525",
                fg="#000000"      if is_assigned else "#888888",
                activebackground="#0ab875" if is_assigned else "#303030",
                activeforeground="#000000" if is_assigned else DARK_TEXT,
                font=("Segoe UI", 8, "bold"),
                relief="flat", padx=10, pady=4,
                cursor="hand2",
                command=lambda s=sym: self._on_assign(s),
            )
            assign_btn._is_assign_btn = True
            assign_btn.pack(side="right", padx=4)
            # 블랙리스트 직접 등록 (2026-11-22 사용자 결정 1번) — Assign 버튼과 같은 표식으로 함께 생성·제거
            bl_btn = tk.Button(
                action_bar,
                text="⛔  Blacklist",
                bg="#252525", fg=NEGATIVE,
                activebackground="#303030", activeforeground=NEGATIVE,
                font=("Segoe UI", 8, "bold"),
                relief="flat", padx=10, pady=4,
                cursor="hand2",
                command=lambda s=sym: self._blacklist_selected_symbol(s),
            )
            bl_btn._is_assign_btn = True
            bl_btn.pack(side="right", padx=4)

        if not data:
            # 시세 없는 심볼(거래 목록에 없음): 심볼명 + —— (M4 준비/추세 단계) + 등락률 + 순위 뱃지
            info = get_ticker_info(sym)
            chg      = info[0] if info else 0.0
            vol_rank = info[1] if info else 999
            chg_txt  = f"  {signed(chg, 2)}%"
            chg_col  = POSITIVE if chg > 0 else (NEGATIVE if chg < 0 else DIM_TEXT)

            left = tk.Frame(self._hdr_f, bg=DARK_PANEL)
            left.pack(side="left", padx=16)
            tk.Label(left, text=sym, bg=DARK_PANEL, fg=DARK_TEXT,
                     font=("Segoe UI", 10, "bold")).pack(side="left")
            tk.Label(left, text="  ——  ", bg=DARK_PANEL, fg=DIM_TEXT,
                     font=("Segoe UI", 9, "bold"), padx=4, pady=1).pack(side="left", padx=(10, 0))
            tk.Label(left, text="——", bg=DARK_PANEL, fg=DIM_TEXT,
                     font=("Segoe UI", 9, "bold")).pack(side="left", padx=(6, 0))
            tk.Label(left, text=chg_txt, bg=DARK_PANEL, fg=chg_col,
                     font=("Segoe UI", 10, "bold")).pack(side="left", padx=(10, 0))
            tk.Label(left, text=f"  {vol_rank}위 ",
                     bg="#2A1A00", fg="#CC6600",
                     font=("Segoe UI", 7, "bold"), padx=3).pack(side="left", padx=(6, 0))
            return

        (symbol, days,
         tf_text, tf_color,
         change, change_color,
         cum_pct, cum_color,
         phase, phase_color, phase_priority) = data
        if self._ind_stale_min(symbol) is not None:
            # 봉 수신 멈춤 — 옛 15m RSI·EMA로 만든 '롱 대기·상승 진행'을 현재 신호처럼 두지 않음 (3열 '갱신 대기'와 같은 기준, G3).
            # 1열 행(get_row)은 그대로 (1열 확정)
            tf_text, tf_color, phase, phase_color = "⏸ 갱신 대기", ORANGE, "——", DIM_TEXT
        elif tf_text[:1] in ("▲", "▼") and self._sort_mode in MODE_CONFIG:
            # 모드 방향 고정(G0)으로 엔진이 받지 않는 방향은 '롱 대기·숏 대기'로 쓰지 않음 (C1 — 3열 엔진 판단 '숏 전용 모드'와 같은 기준).
            # 1열 행(get_row)은 그대로 (1열 확정)
            bias = get_mode_config(self._sort_mode).direction_bias
            if (tf_text[0] == "▲" and bias == "short_only") or (tf_text[0] == "▼" and bias == "long_only"):
                tf_text, tf_color = ("— 숏 전용" if bias == "short_only" else "— 롱 전용"), DIM_TEXT

        left = tk.Frame(self._hdr_f, bg=DARK_PANEL)
        left.pack(side="left", padx=16)

        tk.Label(left, text=symbol, bg=DARK_PANEL, fg=DARK_TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left")

        if 0 < days <= 30 or (days == 0 and listing_age_hours(symbol) is not None):   # 1열 신규 배지와 같은 조건 (상장 30일 이하 — 24시간 미만은 상장일을 알 때만, 2026-12-06)
            tk.Label(left, text=f" 신규{days}일",
                     bg=NEW_BG, fg=NEW_FG,
                     font=("Segoe UI", 7, "bold"), padx=3).pack(side="left", padx=(6, 0))

        tk.Label(left, text=f"  {tf_text} ", bg=DARK_PANEL, fg=tf_color,
                 font=("Segoe UI", 9, "bold"), padx=4, pady=1).pack(side="left", padx=(10, 0))

        tk.Label(left, text=phase, bg=DARK_PANEL, fg=phase_color,
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=(6, 0))

        tk.Label(left, text=change, bg=DARK_PANEL, fg=change_color,
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=(10, 0))

        info = get_ticker_info(sym)
        vol_rank = info[1] if info else 999
        if vol_rank <= 200:
            tk.Label(left, text="  TOP 200 ",
                     bg="#0A1F0A", fg=POSITIVE,
                     font=("Segoe UI", 7, "bold"), padx=3).pack(side="left", padx=(6, 0))
        else:   # 거래량 상위 200 밖 (24h Ticker·Newly Listed 목록 종목) — 거래량 순위 뱃지
            tk.Label(left, text=f"  {vol_rank}위 ",
                     bg="#2A1A00", fg="#CC6600",
                     font=("Segoe UI", 7, "bold"), padx=3).pack(side="left", padx=(6, 0))

    # ─── Assign 버튼 처리 ─────────────────────────────────────
    def _on_assign(self, symbol: str) -> None:
        if self._assigned_sym == symbol:
            self._assigned_sym = None
            if self._shared_sym is not None:
                self._shared_sym.set("")        # 배치 해제
        else:
            if _ctx._bl_mgr is not None and _ctx._bl_mgr.is_blacklisted(symbol):
                self._set_header_message(
                    f"⛔ {symbol} — 블랙리스트 등록 심볼이므로 배정할 수 없습니다")
                return
            _wide = _ctx.get_wide_spread(symbol)
            if _wide is not None:
                self._set_header_message(
                    f"⛔ {symbol} — 호가 스프레드 {_wide:.3f}% (최근 10분 이내 표본 중앙값)가 "
                    f"기준 {_ctx.MAX_SPREAD_PCT}%를 초과해 배정할 수 없습니다")
                return
            self._assigned_sym = symbol
            if self._shared_sym is not None:
                self._shared_sym.set(symbol)    # bottom module 에 즉시 전달
        self._refresh_header()

    def _on_shared_sym_changed(self, *_) -> None:
        """bottom [Clear] 등 외부에서 shared_sym 변경 시 Assign 버튼 동기화"""
        if self._shared_sym is None:
            return
        new_val = self._shared_sym.get() or None
        _ctx.set_assigned_symbol(new_val or "")   # 배정 종목 지표·봉 갱신 유지 (F1)
        if self._assigned_sym != new_val:
            self._assigned_sym = new_val
            # 헤더·Assign 버튼은 분석 중(종목 선택 상태)일 때만 — RANKING·IDLE에서 그리면 [Clear]·STOP 전 종목의 헤더·버튼이
            # 되살아남 (B7). 배정 상태(_assigned_sym)는 항상 갱신
            if getattr(self, "_app_state", "IDLE") == "ANALYSIS":
                self._refresh_header()

    # ─── 3열 기술 분석 탭 — 지표 (줄 재사용 렌더러, 2026-11-30) ──────────
    # 기존: 갱신마다 위젯 33~41개 삭제·재생성(약 65~100ms) · 데이터 준비 전 기본값을 측정값처럼 표시 · 30일 넘은 코인에도 'Recent' 안내
    _BARS_OK = 10_000   # _bars_1h 키가 없는 지표(이전 형식) → 봉 충분으로 간주

    def _refresh_indicators(self) -> None:
        sym  = self._sel_var.get()
        ind  = get_ind(sym)
        if not ind.get("_data_ready", True):
            # 데이터 준비 전(_simple_ind·_default_ind) — RSI 50·BPR 0.5·ATR 2.0 등 기본값을 측정값처럼 쓰지 않음
            self._render_rows(self._ind_f, [("label", "⚠ 데이터 준비 중 — 상세 갱신 후 지표 표시", ORANGE,
                                             ("Segoe UI", 8, "bold"), 8, (4, 2))], "_ind_pool")
            return
        stale = self._ind_stale_min(sym)
        if stale is not None:
            # 봉 조회 멈춤(REST 실패·WS 끊김) — 옛 봉으로 계산한 값을 현재 값처럼 쓰지 않음 (2열 '갱신 대기'와 같은 기준, T1)
            self._render_rows(self._ind_f, [("label", f"⏸ 갱신 대기 — 마지막 1분봉 {stale}분 전 마감 · 지표 표시 보류", ORANGE,
                                             ("Segoe UI", 8, "bold"), 8, (4, 2))], "_ind_pool")
            return
        specs = self._listing_specs(sym, ind)

        # 4개 지표 — 1h(RSI·BPR·ATR%)는 1h 봉 15개 미만이면 계산 불가(기본값) → '데이터 부족'
        n1h   = ind.get("_bars_1h", self._BARS_OK)
        ok1h  = n1h >= 15
        short = f"데이터 부족 (1h {n1h}봉)"
        rsi = round(ind.get("rsi", 50.0), 1)     # 문구·색 판정도 표시 값 기준 (70.04 → '70.0 (Overbought)' 모순 방지)
        bpr = round(ind.get("bpr", 0.5), 2)
        vss = round(ind.get("vss", 1.0), 2)
        atr = ind.get("atr", 0.0)
        atr_ok = self._atr_ok(ind)
        if ok1h:
            specs.append(("bar", "RSI 1h", rsi / 100.0, RSI.color(rsi), f"{rsi:.1f} {RSI.label(rsi)}", RSI.color(rsi)))
            specs.append(("bar", "BPR 1h", bpr, BPR.color(bpr), f"{bpr:.2f} {BPR.label(bpr)}", BPR.color(bpr)))
        else:
            specs.append(("bar", "RSI 1h", 0.0, DIM_TEXT, short, DIM_TEXT))
            specs.append(("bar", "BPR 1h", 0.0, DIM_TEXT, short, DIM_TEXT))
        specs.append(("bar", "VSS 5m", vss / 2.5, VSS.color(vss), f"{vss:.2f} {VSS.label(vss)}", VSS.color(vss)))
        if atr_ok:
            specs.append(("bar", "ATR% 1h", atr / 10.0, ACCENT_BLUE, f"{atr:.2f} (변동성)", ACCENT_BLUE))
        else:
            specs.append(("bar", "ATR% 1h", 0.0, DIM_TEXT, short if not ok1h else "데이터 부족", DIM_TEXT))
        specs += self._tech_badges(sym, ind, vss, atr, atr_ok)

        specs.append(("sep", "#333333", 8, (4, 2)))
        # 캔들 패턴(마지막 마감 5m 봉) | VWAP(5m 최근 79봉 — 세션 VWAP 아님)
        _vwap_val = ind.get("vwap", "")
        vwap_col  = POSITIVE if "위" in _vwap_val else (NEGATIVE if "아래" in _vwap_val else DIM_TEXT)
        specs.append(self._row(self._seg(f"📊 {ind.get('pattern', '—')}", YELLOW, ("Segoe UI", 8, "bold"), anchor="w"),
                               self._seg("  |  ", DIM_TEXT, ("Segoe UI", 8)),
                               self._seg(f"💧 {_vwap_val or '—'}", vwap_col, ("Segoe UI", 8, "bold"), anchor="w"),
                               padx=6, pady=(2, 0)))
        specs.append(("label", "패턴 = 마지막 마감 5분봉 · VWAP = 5분봉 최근 79개(약 6.6시간) · 이탈률 = 마지막 마감 5분봉 종가 기준",
                      DIM_TEXT, ("Consolas", 7), 8, (0, 4)))
        self._render_rows(self._ind_f, specs, "_ind_pool")

    def _ind_stale_min(self, sym: str) -> int | None:
        """마지막 1분 마감 봉이 2열 기준(_COL2_STALE_SEC)보다 오래됐으면 경과 분, 아니면 None (봉 없음 = 상장 직후 → None).
        3열 표시 전용 — 엔진·1열·2열 입력은 바꾸지 않음 (T1)."""
        last = get_last_close(sym, "1m")
        age = time.time() - last / 1000 if last else 0.0
        return int(age // 60) if age > self._COL2_STALE_SEC else None

    def _atr_ok(self, ind: dict) -> bool:
        """ATR%가 실제 값인지 — 1h 봉 15개 이상·ATR 계산됨 (기술 분석 탭 ATR 줄·종합분석 권장 레버리지·예상폭·4TF 기본 조건 공용)."""
        return (ind.get("_bars_1h", self._BARS_OK) >= 15 and ind.get("_atr_ready", True)
                and ind.get("atr", 0.0) > 0)

    @staticmethod
    def _hold_why(sym: str) -> str:
        """롱숏·펀딩비가 필요한 채점·판정의 보류 사유 — 실패한 항목만 (S2·S3: 하나만 실패해도 '롱숏·펀딩비 미수신',
        종합분석은 수신 실패에도 '갱신 대상 밖·데이터 준비 중')."""
        if bars_ready(sym):
            rdy = deriv_ready(sym)
            miss = "·".join(name for key, name in (("ls", "롱숏"), ("fr", "펀딩비")) if not rdy[key])
            if miss:
                return f"{miss} 미수신"
        return "갱신 대상 밖·데이터 준비 중"

    def _listing_specs(self, sym: str, ind: dict) -> list:
        """신규 상장 분석 신뢰도 안내 — 상장 36일 미만만 (1일봉 StochRSI 최소 36봉).
        기존: 30일 초과 분기에 상한이 없어 BTC(상장 2,622일)에도 'Recent — 1D 데이터 제한적' 3줄 ·
        24시간 미만은 경과일 0이라 안내 없음 (2026-11-30)."""
        hours = listing_age_hours(sym)
        if hours is None:
            return []
        _days = get_listing_days(sym)    # 1열 행·Newly Listed와 같은 정의 (D+ 숫자)
        d1_min = StochRSI.RSI_PERIOD + StochRSI.STOCH_PERIOD + StochRSI.SMOOTH_K + StochRSI.SMOOTH_D + 2
        if hours < 24:
            bg, col, ttl = "#1A0A00", ORANGE, f"⚠ 상장 {int(hours)}시간 Ultra New — 데이터 부족"
            valid, invalid = "✅ 유효: 에너지·VSS·Player·OI·FR", "❌ 제한: M4 준비·추세·4TF·Macro"
        elif _days <= 7:
            bg, col, ttl = "#1A0A00", ORANGE, f"⚠ D+{_days} Ultra New — 데이터 부족"
            valid, invalid = "✅ 유효: 에너지·VSS·Player·OI·FR", "❌ 제한: M4 준비·추세·4TF·Macro"
        elif _days <= 30:
            bg, col, ttl = "#1A1400", YELLOW, f"⚠ D+{_days} New — 일부 분석 제한"
            valid, invalid = "✅ 유효: 에너지·VSS·Player·OI·FR", "⚠ 주의: 4TF·Macro 부분 제한"
        elif _days < d1_min:
            bg, col, ttl = DARK_PANEL, DIM_TEXT, f"ℹ D+{_days} Recent — 1일봉 {d1_min}개 미만"
            valid, invalid = "✅ 대부분 분석 유효", "ℹ 1D StochRSI·거시 1D 데이터 부족"
        else:
            return []
        lines = [(ttl, col, ("Segoe UI", 8, "bold"), 6),
                 (valid, "#7FBF7F", ("Segoe UI", 7), 8),
                 (invalid, col, ("Segoe UI", 7), 8)]
        # 라이프사이클 — 봉 지표·FR·OI 실제 값일 때만 (N7·N-1: Newly 채점과 같은 fr_ready)
        _lc_res = None
        if _days > 0:
            _lc_res = lifecycle_summary(_days, ind) if fr_ready(sym) else None
        if _lc_res:
            _, _lc_lbl, _lc_col, _ = _lc_res
            _h24p = ind.get("high_24h_pct", 0.0)
            _dd = -_h24p / (100.0 + _h24p) * 100.0 if _h24p > -100.0 else 0.0   # 고점 대비 (가격 예고·종합분석과 같은 부호)
            lines += [(_lc_lbl, _lc_col, ("Segoe UI", 8, "bold"), 6),
                      (f"   24h {signed(ind.get('price_change_pct', 0.0), 1)}%  고점 대비 {signed(_dd, 1)}%  VSS {ind.get('vss', 1.0):.2f}",
                       DIM_TEXT, ("Consolas", 7), 6)]
        return [("box", bg, tuple(lines))]

    def _tech_badges(self, sym: str, ind: dict, vss: float, atr: float, atr_ok: bool) -> list:
        """Sort by 🎯 표시 — 지표 줄 아래 별도 줄 (기존: 같은 줄에 붙어 막대 폭이 줄마다 달라짐).
        1열과 같이 데이터 준비 여부를 먼저 확인 (기존: 미준비·대상 아님에도 점수 표시)."""
        mode, font = self._sort_mode, ("Segoe UI", 7, "bold")
        if mode in ("Sharp rise", "Sharp decline"):
            if not ind_ready(sym):     # 1열 스코어러·종합분석·Player 가산점과 같은 채점 준비 기준 (B-m8, 기존 bars_ready)
                return [("label", f"🎯 {mode} VSS 점수 — 채점 보류 ({self._hold_why(sym)})", DIM_TEXT, font, 10, (0, 1))]
            raw = ind.get("vss", 1.0)
            s = 2 if raw > 1.5 else 1 if raw > 1.2 else 0      # sharp_rise·decline_scorer와 같은 기준
            return [("label", f"🎯 {mode} VSS 점수 +{s}/2 (1.2 초과 +1 · 1.5 초과 +2)",
                     ACCENT_BLUE if s else DIM_TEXT, font, 10, (0, 1))]
        if mode == "Volatility":
            if not atr_ok:
                return [("label", "🎯 Volatility 정렬 기준 — ATR 데이터 부족 (1열 '데이터 부족')", DIM_TEXT, font, 10, (0, 1))]
            return [("label", f"🎯 Volatility 정렬 기준 — ATR {atr:.2f}% ({AtrPercent.label(atr)})",
                     AtrPercent.color(atr), font, 10, (0, 1))]
        if mode == "4TF Optimization":
            # ATR은 점수 항목 아님(2026-11-16 제거) — 엔진 4TF 모드 G4 범위 안 여부만
            _band4 = _ctx.engine_atr_band("4TF Optimization")
            if _band4 is None:
                return []
            lo, hi = _band4
            if not atr_ok:
                # 엔진 G4는 ATR% 0(계산 불가)이면 건너뜀 (m4_entry: atr_pct > 0일 때만 판정)
                return [("label", f"엔진 4TF ATR 범위 {lo:.2f}~{hi:.2f}% — ATR 데이터 부족 (엔진 G4 건너뜀)",
                         DIM_TEXT, font, 10, (0, 1))]
            ok = lo <= atr <= hi
            d = 4 if not ok and f"{atr:.2f}" in (f"{lo:.2f}", f"{hi:.2f}") else 2   # 반올림으로 '1.85 < 1.85'처럼 보이지 않게
            return [("label", f"엔진 4TF ATR 범위 {lo:.{d}f}~{hi:.{d}f}% · ATR {atr:.{d}f}% {'✅' if ok else '❌'}",
                     POSITIVE if ok else ORANGE, font, 10, (0, 1))]
        if mode == "Newly Listed":
            shown = self._nl_rows.get(sym) if hasattr(self, "_nl_rows") else None
            if shown is None:
                return [("label", "🎯 Newly Listed 대상 아님 — Volume Surge 점수 없음", DIM_TEXT, font, 10, (0, 1))]
            res = self._calc_newlist_score(sym, shown)
            if not res["ready"]:
                why = "펀딩비 미수신" if bars_ready(sym) else "데이터 준비 중"      # Newly 채점은 롱숏을 쓰지 않음 (S3)
                return [("label", f"🎯 Newly Listed Volume Surge — 채점 보류 ({why})", DIM_TEXT, font, 10, (0, 1))]
            s = res["scores"]["surge"]
            return [("label", f"🎯 Newly Listed Volume Surge +{s}점", ACCENT_BLUE if s > 0 else DIM_TEXT, font, 10, (0, 1))]
        return []

    # ─── 3열 기술 분석 탭 — EMA (1h) + 엔진 기준값 ──────────────────
    @staticmethod
    def _ema_fmt(v: float) -> str:
        """EMA 표시 — 유효 숫자 5자리 (기존 fmt_price는 0.0001~1 가격이 소수 5자리 → 0.00021 세 값이 같게 보임)."""
        if v <= 0:
            return "—"
        d = max(0, 4 - math.floor(math.log10(v)))
        return f"{v:,.{d}f}"

    def _refresh_ema(self) -> None:
        sym = self._sel_var.get()
        ind = get_ind(sym)
        if not ind.get("_data_ready", True):
            self._render_rows(self._ema_f, [("label", "EMA Trend (1h) — 데이터 준비 중", DIM_TEXT,
                                             ("Segoe UI", 9, "bold"), 8, (0, 2))], "_ema_pool")
            return
        if self._ind_stale_min(sym) is not None:
            self._render_rows(self._ema_f, [("label", "EMA Trend (1h) — 갱신 대기", DIM_TEXT,
                                             ("Segoe UI", 9, "bold"), 8, (0, 2))], "_ema_pool")
            return
        n1h = ind.get("_bars_1h", self._BARS_OK)
        align = ind.get("align", "—")
        if n1h < 20:
            # EMAAlignment 20봉 미만 → '혼조'·세 값 = 현재가 (계산 불가) — 실제 혼조처럼 보이지 않게
            head, head_col = f"  ⚠ 데이터 부족 (1h {n1h}봉 — 20봉 필요)", YELLOW
        else:
            icon = "✅" if align == "정배열" else ("❌" if align == "역배열" else "⚠")
            head = f"  {icon} {align} (EMA5·10·20)"
            head_col = POSITIVE if align == "정배열" else (NEGATIVE if align == "역배열" else YELLOW)
        e5, e10, e20, e50 = (ind.get(k, 0.0) for k in ("e5", "e10", "e20", "e50"))
        e50_txt = self._ema_fmt(e50) if n1h >= 50 else "부족(50봉)"
        # 20봉 미만이면 EMAAlignment가 네 값을 모두 마지막 1h 종가로 둠 — 계산값처럼 보이지 않게 (T2)
        vals = (f"EMA5 {self._ema_fmt(e5)} · EMA10 {self._ema_fmt(e10)} · EMA20 {self._ema_fmt(e20)} · EMA50 {e50_txt}"
                if n1h >= 20 else "EMA 값 계산 전 — EMA5·10·20은 1h 20봉, EMA50은 50봉부터")
        specs = [
            self._row(self._seg("EMA Trend (1h)", DIM_TEXT, ("Segoe UI", 9, "bold")),
                      self._seg(head, head_col, ("Segoe UI", 9, "bold")), padx=8, pady=(0, 2)),
            ("label", vals, DARK_TEXT if n1h >= 20 else DIM_TEXT, ("Consolas", 8), 8, (0, 2)),
        ]
        specs += self._engine_ref_specs(sym, ind, e5, e50, n1h)
        self._render_rows(self._ema_f, specs, "_ema_pool")

    def _engine_ref_specs(self, sym: str, ind: dict, e5: float, e50: float, n1h: int) -> list:
        """엔진 기준값 — 이 탭의 지표와 엔진 진입 조건이 다른 부분 (2026-11-30 E1·경미):
        G_ema = EMA5 vs EMA50 (정배열 EMA5>10>20과 다름, Sharp rise·decline 모드) · G2 = 15m RSI · G5 = 1m 거래량 배수."""
        mode = self._sort_mode
        gates = engine_gates(sym, mode, ind)
        font = ("Consolas", 7)
        if gates is None:
            return [("label", f"엔진 기준 · {mode}는 엔진 모드 아님", DIM_TEXT, font, 8, (0, 2))]
        if not gates.get("macro_ema"):
            ema_txt, ema_col = f"엔진 G_ema (EMA5 vs EMA50): {mode} 모드 미적용", DIM_TEXT
        elif e5 <= 0 or e50 <= 0:
            ema_txt, ema_col = "엔진 G_ema (EMA5 vs EMA50): EMA 값 없음 — 엔진 판정 건너뜀", DIM_TEXT
        else:
            if e5 > e50:
                res, ema_col = "EMA5 > EMA50 → 롱 통과 · 숏 차단", POSITIVE
            elif e5 < e50:
                res, ema_col = "EMA5 < EMA50 → 숏 통과 · 롱 차단", NEGATIVE
            else:
                res, ema_col = "EMA5 = EMA50 → 롱·숏 모두 차단", ORANGE
            ema_txt = f"엔진 G_ema (EMA5 vs EMA50, {mode}): {res}"
            if n1h < 20:
                ema_txt += " · 20봉 미만 → 둘 다 마지막 1h 종가"
            elif n1h < 50:
                ema_txt += " · EMA50 부족 → 마지막 1h 종가와 비교"
        rsi_txt = (f"15m RSI {gates['rsi15']:.{digits_vs(gates['rsi15'], 50.0, digits=1)}f} (G2 롱 ≥50·숏 ≤50)"
                   if gates.get("rsi15_ready")
                   else "15m RSI 데이터 부족 → 엔진 50 (G2 양쪽 통과)")
        vm = gates.get("volume_mult")
        vol_txt = f"1m 거래량 ×{ind.get('volume_ratio', 1.0):.2f} (G5 {'≥' + format(vm, '.1f') if vm else '미적용'})"
        return [("label", ema_txt, ema_col, font, 8, (0, 1)),
                ("label", f"엔진 기준값: {rsi_txt} · {vol_txt}", DIM_TEXT, font, 8, (0, 2))]

    # ─── Col 3: 파생 분석 패널 갱신 ──────────────────────────
    # 줄 목록(spec)을 만든 뒤 공용 _render_rows가 그린다 — 같은 모양의 줄은 위젯 재사용 (2026-12-02 D6: 기존 매번 33~35개 위젯
    # 삭제·재생성 66~79ms, 지운 막대에 남은 after(15) 그리기 예약 Tcl 오류)
    def _refresh_deriv(self) -> None:
        if self._deriv_f is None:
            return
        sym = self._sel_var.get()
        ind = get_ind(sym)
        if not ind.get("_data_ready", True):
            # 데이터 준비 전(_simple_ind·_default_ind) — 기본값(FR 0·OI 0·롱 50%·청산 ±2%)을 측정값처럼 표시하지 않음 (D1)
            self._render_rows(self._deriv_f, [
                ("label", "⚠ 데이터 준비 중 — 상세 갱신 후 펀딩비·OI·롱숏·청산 근접도 표시",
                 ORANGE, ("Segoe UI", 8, "bold"), 10, (4, 2))], "_deriv_pool")
            return
        rdy   = deriv_ready(sym)                       # 항목별 실제 값 여부 (조회 실패·미수신 기본값 구분, D1)
        gates = engine_gates(sym, self._sort_mode, ind)
        specs: list = []
        stale = self._ind_stale_min(sym)
        # 청산 추정(ATR·FR·롱숏) 보류 사유 — 없으면 "" (D1 봉 멈춤 · D2 ATR 0으로 만든 1.00% 등을 추정값처럼 표시하지 않음)
        if stale is not None:
            liq_hold = "봉 갱신 대기"
            # FR·OI·롱숏은 봉과 따로 조회하고 항목별 수신 시각을 확인하므로 그대로 표시 — 봉으로 계산하는 값만 보류
            specs.append(("wrap", f"⏸ 갱신 대기 — 마지막 1분봉 {stale}분 전 마감 · 청산 추정 보류", ORANGE,
                          ("Segoe UI", 8, "bold"), 10, (4, 0)))
        elif not (rdy["fr"] and rdy["ls"]):
            liq_hold = self._hold_why(sym)
        elif not self._atr_ok(ind):
            liq_hold = f"ATR 데이터 부족 (1h {ind.get('_bars_1h', 0)}봉, 15봉부터)"
        else:
            liq_hold = ""
        # ── 엔진 G8 파생 금지 항목 (청산 근접·펀딩비) — 엔진과 같은 판정 (D2) ──
        if gates:
            for side, key in (("롱", "deriv_long"), ("숏", "deriv_short")):
                if gates.get(key):
                    why = self._deriv_gate_reason(gates[key], rdy["fr"], liq_hold)
                    specs.append(("wrap", f"⛔ 엔진 {side} 금지 · {why} · {gates['mode']}", NEGATIVE,
                                  ("Segoe UI", 8, "bold"), 10, (4, 0)))
        specs += self._deriv_fr_specs(sym, ind, rdy["fr"], gates)
        specs += self._deriv_oi_specs(sym, ind, rdy["oi"], stale is not None)
        specs.append(("sep", "#2A2A2A", 8, (3, 0)))
        specs += self._deriv_ls_specs(sym, ind, rdy["ls"], stale is not None)
        specs.append(("sep", "#2A2A2A", 8, (3, 0)))
        specs += self._deriv_liq_specs(ind, gates, liq_hold)
        self._render_rows(self._deriv_f, specs, "_deriv_pool")

    @staticmethod
    def _deriv_gate_reason(reason: str, fr_ready: bool, liq_hold: str) -> str:
        """엔진 G8 금지 사유 글자 — 판정(막힘)은 엔진과 같은 결과 그대로, 화면이 보류·미수신으로 표시하는 값의 숫자만 뺀다
        (D4 — 기존: '미수신' 위에 옛 FR 숫자, 펀딩비를 다시 받은 뒤에도 '조회 실패')."""
        if reason.startswith("펀딩비 조회 실패"):
            return "펀딩비 다시 받음, 다음 1분봉에 재판정 (G8)" if fr_ready else reason
        if reason.startswith("FR "):
            return reason if fr_ready else "펀딩비 과열 — 마지막 수신 값 기준 (G8)"
        return f"청산 근접 — {liq_hold}, 거리 표시 보류 (G8)" if liq_hold else reason

    @staticmethod
    def _grade_col(grade: str) -> str:
        """등급 글자 색 — Windows Tk에서 색 이모지(🔴🟠🟡🟢⚪)가 회색 글리프로 나와 색 정보가 없으므로 글자 색으로 표시."""
        if "🔴" in grade:
            return NEGATIVE
        if "🟠" in grade or "⚠" in grade:
            return ORANGE
        if "🟡" in grade:
            return YELLOW
        return POSITIVE if "🟢" in grade else DIM_TEXT

    def _newly_badge(self, sym: str, item: str) -> tuple:
        """Newly Listed 배지 (글자, 색, 채점 여부) — 1열에 표시한 같은 행으로 채점 (종합분석 선정 근거와 같은 기준).
        1열 목록 밖·채점 보류·자격 미달이면 점수 대신 상태 표시 (D3 — 기존: 대상 아님·미준비에도 +점 표시)."""
        row = getattr(self, "_nl_rows", {}).get(sym)
        res = self._calc_newlist_score(sym, row) if row is not None else None
        if res is None:
            return "🎯 Newly 대상 아님", DIM_TEXT, False
        if not res["ready"] or self._ind_stale_min(sym) is not None:      # 봉 멈춤 — VSS(봉) 기준 채점 보류 (D1)
            return "🎯 Newly 채점 보류", DIM_TEXT, False
        if not res["qualified"]:
            return "🎯 Newly 자격 미달", DIM_TEXT, False
        s = res["scores"][item]
        txt = (f"🎯 FR 숏 쏠림(≤−0.05%) {s}/2점" if item == "funding"
               else f"🎯 OI 1h {self._oi1h_txt(sym, res['oi'])} {s}/3점")
        return txt, (ACCENT_BLUE if s > 0 else DIM_TEXT), True

    # ── ① 펀딩비 (FR) ─────────────────────────────────────────
    def _deriv_fr_specs(self, sym: str, ind: dict, ready: bool, gates: dict | None) -> list:
        # 마지막 정산 값 (엔진 G8·백테스트와 같은 값) — 바이낸스 화면의 '다음 정산 예상'과 다름 (D6)
        head = self._seg("FR 정산", DIM_TEXT, ("Segoe UI", 8, "bold"), anchor="w")
        badge, badge_col = "", DIM_TEXT
        if self._sort_mode == "Newly Listed":
            badge, badge_col, _ = self._newly_badge(sym, "funding")    # 채점 못 하면 상태(대상 아님·보류·미달)를 여기 한 번
        badge_seg = self._seg(badge, badge_col, ("Segoe UI", 7, "bold"), "right")
        if not ready:
            return [self._row(head, self._seg("미수신", DIM_TEXT, ("Consolas", 9, "bold"), padx=(3, 0)), padx=8, pady=(5, 1)),
                    self._row(self._seg("  펀딩비 미수신 — 0%로 표시하지 않음", ORANGE, ("Segoe UI", 7), anchor="w"),
                              badge_seg, padx=8, pady=0)]
        fr = ind.get("funding_rate", 0.0)
        lev, src = self._cost_leverage(sym, ind, gates)
        h = funding_interval_hours(sym)
        fra = FundingRatePanel.from_rate(fr, lev, h)
        # 숫자·지불 문구·게이지 같은 색 (Player 'FR-' 라이트 그린·'FR+ 과열' 주황과 같은 계열, D5 — 기존 숫자 빨강·게이지 초록)
        col = (ORANGE if fr > 0 else LIGHT_GREEN) if fra.grade[:2] in ("압박", "과열") else ACCENT_BLUE   # 등급과 같은 판정
        # 엔진 펀딩비 금지 기준(±0.20%)과 같아 보이지 않는 자릿수 (B1 — 기존 0.2004%(막힘)·0.2000%(통과) 모두 '+0.200%')
        fr_txt = (f"{fr:+.{digits_vs(fr, _FR_THRESHOLD, -_FR_THRESHOLD, digits=3)}f}%" if fr == 0 or abs(fr) >= 0.0005
                  else "0.001% 미만")                                                       # 기존 '-0.000%'
        # 지불 방향 — 부호 그대로 (FR > 0 롱이 지불·숏이 수취, D4 — 기존 0.05 기준 '롱 비용/숏 비용/중립', 종합분석은 0.03 기준)
        payer = "롱 지불" if fr > 0 else ("숏 지불" if fr < 0 else "지불 없음")
        g = FundingRatePanel.GAUGE_MAX
        return [
            self._row(head, self._seg(fr_txt, col, ("Consolas", 9, "bold"), padx=(3, 0)),
                      self._seg(f"  {payer}", col, ("Segoe UI", 8)),
                      self._seg(f"{src} {lev}배·{h}h 하루 {fra.daily_cost_pct:.2f}%", DIM_TEXT,
                                ("Segoe UI", 7), "right"), padx=8, pady=(5, 1)),
            self._row(self._seg(f"  {fra.grade}", self._grade_col(fra.grade), ("Segoe UI", 7), anchor="w"),
                      badge_seg, padx=8, pady=0),
            ("cgauge", max(-1.0, min(1.0, fr / g)), col, abs(fr) > g),
        ]

    # ── ② OI 10분 변화 ────────────────────────────────────────
    def _deriv_oi_specs(self, sym: str, ind: dict, ready: bool, stale: bool) -> list:
        head = self._seg("OI 10분", DIM_TEXT, ("Segoe UI", 8, "bold"), anchor="w")   # 기간 표기 (옆 배지는 1시간, D4)
        badge, badge_col = "", DIM_TEXT
        if self._sort_mode == "4TF Optimization":
            _res4b = self._calc_4tf_score(sym)
            if not _res4b["ready"] or stale:                        # 추세(봉) 기준 채점 — 봉 멈춤이면 보류 (D1)
                badge = "🎯 4TF 채점 보류"                              # D3 — 기존: 채점 보류에도 ✅+1
            else:
                # T6: 점수 함수 결과 그대로 — 점수 기준은 1시간 OI(위 수치는 10분 OI)
                _oi_ok = _res4b["scores"]["oi"] == 1
                badge = f"🎯 OI 1h {self._oi1h_txt(sym, _res4b['oi'])} {'✅+1' if _oi_ok else '—0'}"
                badge_col = ACCENT_BLUE if _oi_ok else DIM_TEXT
        elif self._sort_mode == "Newly Listed":
            _txt, _col, _ok = self._newly_badge(sym, "oi")
            if _ok:
                badge, badge_col = _txt, _col
        badge_seg = self._seg(badge, badge_col, ("Segoe UI", 7, "bold"), "right")
        if not ready:
            return [self._row(head, self._seg("미수신", DIM_TEXT, ("Consolas", 9, "bold"), padx=(3, 0)), padx=8, pady=(2, 1)),
                    self._row(self._seg("  OI 조회 실패·이력 부족 — 0%로 표시하지 않음", ORANGE, ("Segoe UI", 7), anchor="w"),
                              badge_seg, padx=8, pady=0)]
        oi = round(ind.get("oi_change", 0.0), 1) + 0.0   # 표시 값으로 판정 (4.96 → '5.0%'인데 '보합' 방지) · + 0.0: '-0.0%' 방지
        oia = OpenInterestPanel.analyze(oi)
        col = POSITIVE if oia.direction == "유입↑" else (NEGATIVE if oia.direction == "이탈↓" else ACCENT_BLUE)
        g = OpenInterestPanel.GAUGE_MAX
        return [
            self._row(head, self._seg(f"{oi:+.1f}%", col, ("Consolas", 9, "bold"), padx=(3, 0)),
                      self._seg("" if oia.direction == "보합" else f"  {oia.direction}", col, ("Segoe UI", 8)),   # '보합'은 아래 등급 줄에
                      padx=8, pady=(2, 1)),
            self._row(self._seg(f"  {oia.grade}", self._grade_col(oia.grade), ("Segoe UI", 7), anchor="w"),
                      badge_seg, padx=8, pady=0),
            ("cgauge", max(-1.0, min(1.0, oi / g)), col, abs(oi) > g),
        ]

    # ── ③ 롱/숏 비율 ─────────────────────────────────────────
    def _deriv_ls_specs(self, sym: str, ind: dict, ready: bool, stale: bool) -> list:
        if not ready:
            return [self._row(self._seg("롱숏 미수신", DIM_TEXT, ("Segoe UI", 8, "bold")), padx=8, pady=(4, 1)),
                    ("label", "  롱숏 비율 미수신 — 50%로 표시하지 않음", ORANGE, ("Segoe UI", 7), 8, 0)]
        lr = int(round(ind.get("long_ratio", 50.0)))   # 표시 %로 등급·⚠ 판정 (79.6 → '80%'인데 ⚠ 없음 방지, D5)
        sr = 100 - lr
        lsa = LongShortPanel.from_pct(lr)
        # ⚠·주황은 극단 쏠림 쪽 글자에 (기존: 롱 92%에도 '숏 8% ⚠')
        l_col = ORANGE if lsa.extreme == "long" else POSITIVE
        s_col = ORANGE if lsa.extreme == "short" else NEGATIVE
        badge, badge_col = "", DIM_TEXT
        if self._sort_mode == "4TF Optimization" and not stale and self._calc_4tf_score(sym)["ready"]:
            # T6: 점수 함수 결과 그대로 (추세쏠림: 상승 롱>60 / 하락 롱<40) — 채점 보류는 OI 줄에 한 번 (D3)
            _bal_ok = self._calc_4tf_score(sym)["scores"]["balance"] == 1
            badge = f"🎯 추세쏠림 {'✅+1' if _bal_ok else '—0'}"
            badge_col = ACCENT_BLUE if _bal_ok else DIM_TEXT
        # Sharp rise·decline 자격 = 1열 스코어러 판정 그대로 (D4 — 기존 '롱 70%+ = Sharp Decline 자격'·50.5%면 'Decline 후보'는
        # 실제 규칙(rise: FR<-0.01 또는 숏≥50 · decline: 롱≥50 그리고 FR≥0)과 다름)
        rise, decl = SharpRiseScorer.calc_score(sym), SharpDeclineScorer.calc_score(sym)
        q = (f"Sharp Rise 자격 {'✅' if rise['qualified'] else '—'} · Decline 자격 {'✅' if decl['qualified'] else '—'}"
             if rise["ready"] else "Sharp 자격 채점 보류")
        return [
            self._row(self._seg(f"롱 {lr}%" + (" ⚠" if lsa.extreme == "long" else ""), l_col, ("Segoe UI", 8, "bold")),
                      self._seg(f"  숏 {sr}%" + (" ⚠" if lsa.extreme == "short" else ""), s_col, ("Segoe UI", 8, "bold")),
                      self._seg(badge, badge_col, ("Segoe UI", 7, "bold"), "right"), padx=8, pady=(4, 1)),
            self._row(self._seg(f"  {lsa.grade}", self._grade_col(lsa.grade), ("Segoe UI", 7), anchor="w"),
                      self._seg(q, ACCENT_BLUE, ("Segoe UI", 7), "right"), padx=8, pady=(1, 0)),
            ("lsbar", lr / 100.0, l_col, s_col),
        ]

    # ── ④ 청산 근접도 (추정) ─────────────────────────────────
    def _deriv_liq_specs(self, ind: dict, gates: dict | None, hold: str) -> list:
        """ATR·FR·롱숏으로 추정한 청산 거리 — 엔진 G8 청산 근접 금지(common_liq)와 같은 값·같은 기준(liq_safe)으로 표시 (D2).
        기존: 1.0% 미만만 ⚠, 양쪽 거리 차이 0.3만 보는 '근접!' — 엔진이 막는 거리(예 2.40% < 3.20%)도 경고 없음."""
        max_d = LiquidationProximityPanel.GAUGE_MAX_PCT
        vals = (abs(ind.get("liq_long_pct", -2.0)), abs(ind.get("liq_short_pct", 2.0)))
        # 거리·기준 같은 자릿수 — 반올림으로 '-3.00% ⚠'와 '엔진 금지 < 3.00%'처럼 보이지 않게 (B1, 판정은 원래 값)
        ld = (max(digits_vs(v, gates["liq_safe"], digits=2) for v in vals)
              if gates and gates["common_liq"] and not hold else 2)
        if gates is None:
            basis, basis_col = "엔진 모드 아님", DIM_TEXT
        elif gates["common_liq"]:
            basis, basis_col = f"엔진 금지 < {gates['liq_safe']:.{ld}f}% (G8)", ACCENT_BLUE
        else:
            basis, basis_col = "엔진 청산 근접 금지 꺼짐", DIM_TEXT
        specs = [self._row(self._seg("청산 근접도 (추정)", DIM_TEXT, ("Segoe UI", 8, "bold")),
                           self._seg(basis, basis_col, ("Segoe UI", 7, "bold"), "right"), padx=8, pady=(4, 0)),
                 ("label", "  ATR·FR·롱숏 기반 추정 거리 — 레버리지 미반영 (엔진 G8과 같은 값)", DIM_TEXT,
                  ("Segoe UI", 7), 8, (0, 2))]
        if hold:
            specs.append(("label", f"  {hold} — 추정 보류", ORANGE, ("Segoe UI", 7), 8, 0))
            return specs
        for name, name_col, sign, d in (("↓ 롱", NEGATIVE, "-", vals[0]), ("↑ 숏", POSITIVE, "+", vals[1])):
            blocked = bool(gates and gates["common_liq"] and d < gates["liq_safe"])   # ProhibitionFilter와 같은 비교
            # 추정 범위 0.5~5.0% 끝값은 '이하·이상' (기존: 5% 넘는 값도 '+5.0%')
            txt = f"{sign}{d:.{ld}f}%" + (" 이상" if d >= max_d else " 이하" if d <= 0.5 else "") + (" ⚠" if blocked else "")
            specs.append(("liq", name, name_col, min(d / max_d, 1.0), NEGATIVE if blocked else ACCENT_BLUE,   # 기존 #1A2A1A: 대비 1.01:1로 안 보임 (D5)
                          txt, NEGATIVE if blocked else DIM_TEXT))
        return specs

    # ─── 3열 종합 분석 갱신 ──────────────────────────────────
    # 줄 목록(spec)을 만든 뒤 _render_verdict_rows가 그린다 — 같은 모양의 줄은 위젯을 다시 만들지 않고 글자·색만 바꿈
    # (2026-11-29: 기존 매번 31~64개 위젯 삭제·재생성, 4TF 1회 약 0.095초).
    # 줄 순서: 가격 예고 → 엔진 판단·권장 레버리지(핵심, 잘리지 않게 위로) → Sort by 선정 근거 → 기술·파생 요약 → Newly 분석
    # (기존 권장 레버리지가 맨 아래라 경고·Newly 줄이 붙으면 영역(약 355px) 밖으로 잘림, 2026-11-29 B1).
    def _refresh_verdict(self) -> None:
        if self._verdict_f is None:
            return
        sym = self._sel_var.get()
        ind = get_ind(sym)
        specs = self._forecast_specs(sym)
        if not ind.get("_data_ready", True):
            # 데이터 준비 전(_simple_ind·_default_ind) — 기본값(RSI 50·ATR 2.0·청산 ±2% 등)을 측정값처럼 쓰지 않음 (B3)
            specs.append(("label", "⚠ 데이터 준비 중 — 상세 갱신 후 엔진 판단·권장 레버리지·분석 표시",
                          ORANGE, ("Segoe UI", 8, "bold"), 10, (4, 2)))
            self._render_verdict_rows(specs)
            return
        stale = self._ind_stale_min(sym)
        if stale is not None:
            # 봉 조회 멈춤 — 봉으로 만든 엔진 판단(✅)·예상폭·권장 레버리지·점수·기술 요약·Player를 현재 값처럼 쓰지 않음 (다른 탭과 같은 기준, S1).
            # 봉과 따로 받는 값(24h 변동률·OI·펀딩비·롱숏)과 자체 판정 시각이 있는 가격 예고는 그대로
            specs.append(("wrap", f"⏸ 갱신 대기 — 마지막 1분봉 {stale}분 전 마감 · 엔진 판단·점수·기술 요약 보류", ORANGE,
                          ("Segoe UI", 8, "bold"), 10, (4, 2)))
            if self._sort_mode in ("24h Ticker", "Pending Listing"):      # 봉을 쓰지 않는 선정 근거 줄
                specs += self._mode_context_specs(sym, ind)
            specs += self._summary_specs(sym, ind, True)
            self._render_verdict_rows(specs)
            return
        specs += self._engine_specs(sym, ind)
        specs += self._mode_context_specs(sym, ind)
        specs += self._summary_specs(sym, ind)
        specs += self._newly_specs(sym, ind)
        self._render_verdict_rows(specs)

    # ── 줄 그리기 (위젯 재사용) ──────────────────────────────
    @staticmethod
    def _verdict_shape(spec: tuple) -> tuple:
        """위젯 모양 — 같으면 글자·색만 바꿔 재사용."""
        kind = spec[0]
        if kind == "row":
            return ("row", spec[1], spec[2], tuple((s[2], s[3], tuple(sorted(s[4].items()))) for s in spec[3]))
        if kind in ("label", "wrap"):
            return (kind, spec[3], spec[4], spec[5])
        if kind == "sep":
            return spec
        if kind == "bar":
            return ("bar",)
        if kind == "box":
            return ("box", spec[1], tuple((ln[2], ln[3]) for ln in spec[2]))
        if kind == "tag":
            return ("tag", spec[5], spec[8])          # 🎯 가산 표시 유무 · 첫 줄 여백
        if kind in ("msg", "split", "cgauge", "lsbar", "liq"):
            return (kind,)
        return ("lev",)

    def _render_verdict_rows(self, specs: list) -> None:
        self._render_rows(self._verdict_f, specs, "_vd_pool")

    @staticmethod
    def _fit_wrap(e) -> None:
        """라벨 줄바꿈 폭 = 실제 너비 (글자 영역 = 너비 − 테두리·안쪽 여백)."""
        w = max(e.width - 2 * (int(e.widget.cget("bd")) + int(e.widget.cget("padx"))) - 2, 1)
        if int(e.widget.cget("wraplength")) != w:
            e.widget.configure(wraplength=w)

    def _render_rows(self, f: tk.Frame, specs: list, pool_attr: str) -> None:
        """줄 목록(spec)을 프레임에 그림 — 같은 모양의 줄은 위젯 재사용(글자·색·막대만 갱신), 모양이 바뀐 지점부터 다시 만듦.
        3열 종합분석(_vd_pool)·기술 분석(_ind_pool·_ema_pool)·Player Detection(_energy_pool)·파생 분석(_deriv_pool) 공용 (2026-11-29·30·12-01·02)."""
        pool = getattr(self, pool_attr, None)
        if not pool or not pool[0][1].winfo_exists():
            # 처음·분석 패널 초기화(안내 문구) 뒤 — 프레임을 비우고 새로 시작
            for w in f.winfo_children():
                w.destroy()
            pool = []
        for i, spec in enumerate(specs):
            shape = self._verdict_shape(spec)
            if i < len(pool) and pool[i][0] == shape:
                self._update_verdict_row(pool[i], spec)
                continue
            for e in pool[i:]:                       # 모양이 바뀐 지점부터 다시 만듦 (pack 순서 유지)
                e[1].destroy()
            del pool[i:]
            pool.append(self._create_row(f, spec, shape))
        for e in pool[len(specs):]:
            e[1].destroy()
        del pool[len(specs):]
        setattr(self, pool_attr, pool)

    def _create_row(self, f: tk.Frame, spec: tuple, shape: tuple) -> list:
        kind = spec[0]
        if kind == "sep":
            _, col, padx, pady = spec
            w = tk.Frame(f, bg=col, height=1)
            w.pack(fill="x", padx=padx, pady=pady)
            return [shape, w, []]
        if kind in ("label", "wrap"):
            _, text, fg, font, padx, pady = spec
            w = tk.Label(f, text=text, bg=DARK_PANEL, fg=fg, font=font, anchor="w")
            w.pack(fill="x", padx=padx, pady=pady)
            if kind == "wrap":                           # 좁은 3열에서 잘리지 않고 줄바꿈
                w.configure(justify="left")
                w.bind("<Configure>", self._fit_wrap)
            return [shape, w, [w]]
        if kind == "row":
            _, padx, pady, segs = spec
            w = tk.Frame(f, bg=DARK_PANEL)
            w.pack(fill="x", padx=padx, pady=pady)
            labels = []
            for text, fg, font, side, kw in segs:
                kw = dict(kw)
                pad = kw.pop("padx", 0)
                lb = tk.Label(w, text=text, bg=kw.pop("bg", DARK_PANEL), fg=fg, font=font, **kw)
                lb.pack(side=side, padx=pad)
                labels.append(lb)
            return [shape, w, labels]
        if kind == "bar":
            # 지표 막대 줄 — 이름(고정 폭) · 비례 막대(남은 폭) · 값·문구(고정 폭). 배지는 별도 줄 → 막대 폭이 모든 줄에서 같음
            _, name, ratio, col, vtext, vcol = spec
            w = tk.Frame(f, bg=DARK_PANEL)
            w.pack(fill="x", padx=8, pady=2)
            l1 = tk.Label(w, text=name, bg=DARK_PANEL, fg=DIM_TEXT, font=("Segoe UI", 9, "bold"), width=8, anchor="w")
            l1.pack(side="left")
            cv = tk.Canvas(w, bg="#1A1A1A", height=10, width=120, highlightthickness=0)
            cv.pack(side="left", fill="x", expand=True, padx=(2, 4))
            l2 = tk.Label(w, text=vtext, bg=DARK_PANEL, fg=vcol, font=("Segoe UI", 9), width=19, anchor="w")
            l2.pack(side="left")
            entry = [shape, w, [l1, l2], cv, (ratio, col)]
            cv.bind("<Configure>", lambda e, en=entry: self._draw_ind_bar(en))
            return entry
        if kind == "box":
            # 색 배경 안내 상자 (신규 상장 등) — 줄마다 글자·색·글꼴
            _, bg, lines = spec
            w = tk.Frame(f, bg=bg, pady=4)
            w.pack(fill="x", padx=6, pady=(2, 4))
            labels = []
            for text, fg, font, padx in lines:
                lb = tk.Label(w, text=text, bg=bg, fg=fg, font=font, anchor="w")
                lb.pack(fill="x", padx=padx)
                labels.append(lb)
            return [shape, w, labels]
        if kind == "tag":
            # Player 태그 줄 — 이름·방향·(🎯 가산) + 강도 막대·% / 설명 (3열 Player Detection)
            _, text, col, dtxt, dcol, bonus, pct, action, first = spec
            w = tk.Frame(f, bg="#1A1A1A", pady=4)
            w.pack(fill="x", padx=8, pady=(4 if first else 0, 0))
            hdr = tk.Frame(w, bg="#1A1A1A")
            hdr.pack(fill="x", padx=6, pady=(0, 2))
            # RIGHT 먼저 pack → 막대 70px 공간 보장
            l_pct = tk.Label(hdr, text=f"{pct}%", bg="#1A1A1A", fg=col, font=("Consolas", 8, "bold"), anchor="e")
            l_pct.pack(side="right")
            cv = tk.Canvas(hdr, bg="#252525", height=8, width=70, highlightthickness=0)
            cv.pack(side="right", padx=(4, 4))
            l_name = tk.Label(hdr, text=text, bg="#1A1A1A", fg=col, font=("Segoe UI", 9, "bold"), anchor="w")
            l_name.pack(side="left")
            l_dir = tk.Label(hdr, text=dtxt, bg="#1A1A1A", fg=dcol, font=("Segoe UI", 8, "bold"))
            l_dir.pack(side="left")
            if bonus:
                tk.Label(hdr, text="  🎯 가산", bg="#1A1A1A", fg=ACCENT_BLUE,
                         font=("Segoe UI", 7, "bold")).pack(side="left")
            l_act = tk.Label(w, text=action, bg="#1A1A1A", fg=DIM_TEXT, font=("Segoe UI", 8), anchor="w",
                             wraplength=520, justify="left")
            l_act.pack(fill="x", padx=6, pady=(0, 4))
            l_act.bind("<Configure>", self._fit_wrap)   # 3열 너비 따라 줄바꿈 — 넓으면 한 줄, 좁으면 잘리지 않고 줄바꿈 (P3)
            entry = [shape, w, [l_name, l_dir, l_pct, l_act], cv, (pct / 100.0, col)]
            cv.bind("<Configure>", lambda e, en=entry: self._draw_tag_bar(en))
            return entry
        if kind == "msg":
            # 복수 플레이어 통합 메시지 상자
            _, text, fg = spec
            w = tk.Label(f, text=text, bg="#161B2E", fg=fg, font=("Segoe UI", 8, "bold"),
                         wraplength=520, justify="center", pady=3)
            w.pack(fill="x", padx=8, pady=(0, 2))
            w.bind("<Configure>", self._fit_wrap)
            return [shape, w, [w]]
        if kind == "split":
            # 에너지 균형 분할 바 — 롱 % · 막대 · 숏 % · 우세 차이
            _, lp, sp, lr, dtxt, dcol = spec
            w = tk.Frame(f, bg=DARK_PANEL, pady=3)
            w.pack(fill="x", padx=8, pady=(0, 5))
            l_dom = tk.Label(w, text=dtxt, bg=DARK_PANEL, fg=dcol, font=("Consolas", 8, "bold"))
            l_dom.pack(side="right", padx=(4, 2))
            l_s = tk.Label(w, text=f"숏 {sp}%", bg=DARK_PANEL, fg=NEGATIVE, font=("Consolas", 8, "bold"),
                           width=6, anchor="e")
            l_s.pack(side="right")
            l_l = tk.Label(w, text=f"롱 {lp}%", bg=DARK_PANEL, fg=POSITIVE, font=("Consolas", 8, "bold"),
                           width=6, anchor="w")
            l_l.pack(side="left")
            cv = tk.Canvas(w, bg="#1A1A1A", height=10, highlightthickness=0)
            cv.pack(side="left", fill="x", expand=True, padx=(3, 3))
            entry = [shape, w, [l_l, l_s, l_dom], cv, lr]
            cv.bind("<Configure>", lambda e, en=entry: self._draw_split_bar(en))
            return entry
        if kind == "cgauge":
            # 가운데 기준 게이지 (파생 분석 FR·OI) — 범위 밖 값은 끝에 흰 표시
            _, ratio, col, clipped = spec
            cv = tk.Canvas(f, bg="#1A1A1A", height=8, highlightthickness=0)
            cv.pack(fill="x", padx=8, pady=(1, 3))
            entry = [shape, cv, [], cv, (ratio, col, clipped)]
            cv.bind("<Configure>", lambda e, en=entry: self._draw_cgauge(en))
            return entry
        if kind == "lsbar":
            # 롱·숏 비율 막대 (파생 분석)
            _, ratio, lcol, scol = spec
            cv = tk.Canvas(f, bg="#1A1A1A", height=10, highlightthickness=0)
            cv.pack(fill="x", padx=8, pady=(1, 3))
            entry = [shape, cv, [], cv, (ratio, lcol, scol)]
            cv.bind("<Configure>", lambda e, en=entry: self._draw_lsbar(en))
            return entry
        if kind == "liq":
            # 청산 근접도 줄 — 방향 · 거리 막대 · 거리 글자
            _, name, name_col, ratio, fill, text, tcol = spec
            w = tk.Frame(f, bg=DARK_PANEL)
            w.pack(fill="x", padx=8, pady=(1, 1))
            l1 = tk.Label(w, text=name, bg=DARK_PANEL, fg=name_col, font=("Consolas", 8, "bold"), width=5)
            l1.pack(side="left")
            l2 = tk.Label(w, text=text, bg=DARK_PANEL, fg=tcol, font=("Consolas", 8, "bold"))
            l2.pack(side="right")                   # RIGHT 먼저 pack → 캔버스가 중간 공간 채움
            cv = tk.Canvas(w, bg="#1A1A1A", height=8, highlightthickness=0)
            cv.pack(side="left", fill="x", expand=True, padx=(2, 4))
            entry = [shape, w, [l1, l2], cv, (ratio, fill)]
            cv.bind("<Configure>", lambda e, en=entry: self._draw_liq_bar(en))
            return entry
        # 권장 레버리지 줄 — 글자 2개(권장·엔진 설정) + 안전 구간 막대
        _, text, eng_text, eng_col, safe = spec
        w = tk.Frame(f, bg=DARK_PANEL)
        w.pack(fill="x", padx=10, pady=(2, 3))
        l1 = tk.Label(w, text=text, bg=DARK_PANEL, fg=DARK_TEXT, font=("Segoe UI", 8, "bold"), anchor="w")
        l1.pack(side="left")
        l2 = tk.Label(w, text=eng_text, bg=DARK_PANEL, fg=eng_col, font=("Segoe UI", 8), anchor="w")
        l2.pack(side="left")
        cv = tk.Canvas(w, bg="#1A1A1A", height=12, highlightthickness=0)
        cv.pack(side="left", fill="x", expand=True, padx=(12, 12))
        entry = [shape, w, [l1, l2], cv, safe]
        cv.bind("<Configure>", lambda e, en=entry: self._draw_lev_bar(en))
        return entry

    def _update_verdict_row(self, entry: list, spec: tuple) -> None:
        kind = spec[0]
        if kind in ("label", "wrap"):
            entry[2][0].configure(text=spec[1], fg=spec[2])
        elif kind == "row":
            for lb, seg in zip(entry[2], spec[3]):
                lb.configure(text=seg[0], fg=seg[1])
        elif kind == "bar":
            entry[2][0].configure(text=spec[1])
            entry[2][1].configure(text=spec[4], fg=spec[5])
            entry[4] = (spec[2], spec[3])
            self._draw_ind_bar(entry)
        elif kind == "box":
            for lb, ln in zip(entry[2], spec[2]):
                lb.configure(text=ln[0], fg=ln[1])
        elif kind == "tag":
            l_name, l_dir, l_pct, l_act = entry[2]
            l_name.configure(text=spec[1], fg=spec[2])
            l_dir.configure(text=spec[3], fg=spec[4])
            l_pct.configure(text=f"{spec[6]}%", fg=spec[2])
            l_act.configure(text=spec[7])
            entry[4] = (spec[6] / 100.0, spec[2])
            self._draw_tag_bar(entry)
        elif kind == "msg":
            entry[2][0].configure(text=spec[1], fg=spec[2])
        elif kind == "split":
            entry[2][0].configure(text=f"롱 {spec[1]}%")
            entry[2][1].configure(text=f"숏 {spec[2]}%")
            entry[2][2].configure(text=spec[4], fg=spec[5])
            entry[4] = spec[3]
            self._draw_split_bar(entry)
        elif kind == "cgauge":
            entry[4] = spec[1:]
            self._draw_cgauge(entry)
        elif kind == "lsbar":
            entry[4] = spec[1:]
            self._draw_lsbar(entry)
        elif kind == "liq":
            entry[2][0].configure(text=spec[1], fg=spec[2])
            entry[2][1].configure(text=spec[5], fg=spec[6])
            entry[4] = (spec[3], spec[4])
            self._draw_liq_bar(entry)
        elif kind == "lev":
            entry[2][0].configure(text=spec[1])
            entry[2][1].configure(text=spec[2], fg=spec[3])
            entry[4] = spec[4]
            self._draw_lev_bar(entry)

    @staticmethod
    def _draw_ind_bar(entry: list) -> None:
        """지표 비례 막대 (0~1)."""
        cv, (ratio, col) = entry[3], entry[4]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        w = cv.winfo_width()
        if w < 2:
            return
        cv.create_rectangle(0, 0, w, 10, fill="#1A1A1A", outline="")
        filled = int(w * min(max(ratio, 0.0), 1.0))
        if filled > 0:
            cv.create_rectangle(0, 1, filled, 9, fill=col, outline="")

    @staticmethod
    def _draw_tag_bar(entry: list) -> None:
        """Player 태그 강도 막대 (0~1, 높이 8)."""
        cv, (ratio, col) = entry[3], entry[4]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        w = cv.winfo_width()
        if w < 2:
            return
        cv.create_rectangle(0, 0, w, 8, fill="#252525", outline="")
        filled = int(w * ratio)
        if filled > 0:
            cv.create_rectangle(0, 1, filled, 7, fill=col, outline="")

    @staticmethod
    def _draw_split_bar(entry: list) -> None:
        """에너지 균형 분할 막대 — 왼쪽 롱(초록)·오른쪽 숏(빨강), 경계선."""
        cv, lr = entry[3], entry[4]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        w = cv.winfo_width()
        if w < 4:
            return
        lp = int(w * lr)
        cv.create_rectangle(0, 0, w, 10, fill="#1E1E1E", outline="")
        if lp > 0:
            cv.create_rectangle(0, 1, lp, 9, fill=POSITIVE, outline="")
            cv.create_rectangle(1, 1, max(2, lp - 1), 3, fill="#FFFFFF", outline="", stipple="gray50")
        if lp < w:
            cv.create_rectangle(lp, 1, w, 9, fill=NEGATIVE, outline="")
        if 0 < lp < w:
            cv.create_line(lp, 0, lp, 10, fill="#FFFFFF", width=1)

    @staticmethod
    def _draw_cgauge(entry: list) -> None:
        """가운데 기준 게이지 (-1~1) — 범위를 넘은 값은 끝에 흰 표시 (기존: 범위 밖 값이 표시 없이 같은 막대)."""
        cv, (ratio, col, clipped) = entry[3], entry[4]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        w = cv.winfo_width()
        if w < 4:
            return
        mid = w // 2
        px = max(1, min(w - 1, int(mid + ratio * mid)))
        cv.create_rectangle(0, 1, w, 7, fill="#252525", outline="")
        cv.create_line(mid, 0, mid, 8, fill=DIM_TEXT, width=1)
        if ratio >= 0:
            cv.create_rectangle(mid, 2, px, 6, fill=col, outline="")
        else:
            cv.create_rectangle(px, 2, mid, 6, fill=col, outline="")
        if clipped:
            x0 = w - 3 if ratio > 0 else 0
            cv.create_rectangle(x0, 0, x0 + 3, 8, fill="#FFFFFF", outline="")

    @staticmethod
    def _draw_lsbar(entry: list) -> None:
        """롱·숏 비율 막대 — 왼쪽 롱·오른쪽 숏."""
        cv, (ratio, lcol, scol) = entry[3], entry[4]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        w = cv.winfo_width()
        if w < 4:
            return
        lp = int(w * ratio)
        cv.create_rectangle(0, 1, w, 9, fill="#252525", outline="")
        if lp > 0:
            cv.create_rectangle(0, 2, lp, 8, fill=lcol, outline="")
        if lp < w:
            cv.create_rectangle(lp, 2, w, 8, fill=scol, outline="")

    @staticmethod
    def _draw_liq_bar(entry: list) -> None:
        """청산 거리 막대 (0~1, 추정 범위 최대 5% 기준)."""
        cv, (ratio, fill) = entry[3], entry[4]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        w = cv.winfo_width()
        if w < 4:
            return
        filled = int(w * ratio)
        cv.create_rectangle(0, 1, w, 7, fill="#252525", outline="")
        if filled > 0:
            cv.create_rectangle(0, 2, filled, 6, fill=fill, outline="")

    @staticmethod
    def _draw_lev_bar(entry: list) -> None:
        """권장 레버리지 막대 — 권장 이하 초록 · 2배까지 노랑 · 그 위 빨강 (50배 기준 폭)."""
        cv, safe = entry[3], entry[4]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        w = cv.winfo_width()
        if w < 4:
            return
        safe_px = int(w * min(safe / 50, 1.0))
        warn_px = int(w * min(safe * 2 / 50, 1.0))
        cv.create_rectangle(0,       1, safe_px, 11, fill=POSITIVE, outline="")
        cv.create_rectangle(safe_px, 1, warn_px, 11, fill=YELLOW,   outline="")
        cv.create_rectangle(warn_px, 1, w,       11, fill=NEGATIVE,  outline="")
        cv.create_text(w // 2, 6, text=f"{safe}배", fill=DARK_TEXT, font=("Segoe UI", 7, "bold"))

    @staticmethod
    def _seg(text: str, fg: str, font: tuple, side: str = "left", **kw) -> tuple:
        return (text, fg, font, side, kw)

    def _row(self, *segs, padx: int = 10, pady=(0, 1)) -> tuple:
        return ("row", padx, pady, tuple(segs))

    # ── 가격 예고 (12시간) — 맨 위, 화면 표시 전용 ─────────────
    def _forecast_specs(self, sym: str) -> list:
        """data_manager.get_forecast 결과: 문구(방향·내용) + 판정 시각·근거 수치·검증 상태."""
        fc = get_forecast(sym)
        if not forecast_enabled():
            head, tail, col, sub = "─ 판정식 없음", "forecast_params.json 학습 필요", DIM_TEXT, ""
        elif fc is None:
            head, tail, col, sub = "─ 계산 중", "5분 봉·OI 24시간치 수신 대기", DIM_TEXT, ""
        else:
            head, _, tail = fc["text"].partition(" — ")
            col = (NEGATIVE if head.startswith("▼") else POSITIVE if head.startswith("▲")
                   else ORANGE if head.startswith("⚡") else DIM_TEXT)
            ft = fc["feats"]
            sub = "" if ft is None else (
                f"{datetime.fromtimestamp(fc['t'] / 1000):%H:%M} 판정 · 24h {signed(ft['r24'], 1)}% · "
                f"고점 대비 {signed(ft['dd_high'], 1)}% · OI 4h {signed(ft['oi4h'], 1)}%")
            if sub and fc["status"]:
                sub += f" · {fc['status']}"
        specs = [
            self._row(self._seg("🔮 가격 예고 (12시간)", ACCENT_BLUE, ("Segoe UI", 8, "bold"), anchor="w"), pady=(4, 0)),
            self._row(self._seg(head, col, ("Segoe UI", 9, "bold"), anchor="w"),
                      self._seg(f"  {tail}", col, ("Segoe UI", 8), anchor="w"), pady=(1, 0)),
        ]
        if sub:
            specs.append(("label", sub, DIM_TEXT, ("Consolas", 7), 10, 0))
        specs.append(("sep", "#2A2A2A", 10, (3, 2)))
        return specs

    # ── 엔진 판단 (롱·숏) + 권장 레버리지 ──────────────────────
    def _rec_leverage(self, ind: dict) -> int:
        """권장 레버리지 — 표시 시점의 ATR%·롱 비율·에너지로 계산 (B4: 기존 상세 갱신 때 값 고정 → 주기 갱신 ATR과 어긋남)."""
        return RecommendedLeverage.calculate(
            ind.get("atr", 2.0), ind.get("long_ratio", 50.0), self._calc_energy(ind)).leverage

    def _engine_specs(self, sym: str, ind: dict) -> list:
        phase, _ = self._get_phase_for_sym(sym)
        long_r   = self._calc_energy(ind)
        gates    = engine_gates(sym, self._sort_mode, ind)
        l_s, l_c, s_s, s_c = self._engine_status(phase, long_r, gates)
        n1h = ind.get("_bars_1h", self._BARS_OK)
        if n1h < 20:
            # 1h 봉 부족(상장 직후) — 봉 몇 개·기본값(RSI 50·EMA 혼조)으로 만든 에너지 판단 보류, 엔진 차단은 그대로 (기술 요약과 같은 기준, V4)
            hold = f"⏸ 판단 보류 (1h {n1h}봉)"
            l_s, l_c = (l_s, l_c) if l_s.startswith("⛔") else (hold, DIM_TEXT)
            s_s, s_c = (s_s, s_c) if s_s.startswith("⛔") else (hold, DIM_TEXT)
        atr_ok = self._atr_ok(ind)
        rdy    = deriv_ready(sym)
        if atr_ok and rdy["fr"] and rdy["ls"]:
            long_ret, short_ret = self._calc_both_returns(ind)
        else:
            # ATR(1h 15봉 미만)·롱숏·펀딩비 미수신 — 기본값으로 만든 예상폭을 표시하지 않음 (기술·파생 탭과 같은 기준, B11)
            long_ret = short_ret = "예상폭 보류"
        # 예상폭 색상: 엔진 판단에 연동 (✅ → 방향색 · ⚠ → 노랑/주황 · 그 외 회색)
        long_ret_col  = POSITIVE if "✅" in l_s else (YELLOW if "⚠" in l_s else DIM_TEXT)
        short_ret_col = NEGATIVE if "✅" in s_s else (ORANGE if "⚠" in s_s else DIM_TEXT)
        if gates is None:
            hdr = f"엔진 판단 · {self._sort_mode}는 엔진 모드 아님 — 에너지·장 단계 참고"
        else:
            hdr = f"엔진 판단 · {gates['mode']} 모드 기준 (방향·ATR·EMA·15m RSI·거시·금지 항목 반영, 진입 시점 조건 별도)"
        eng_txt = "" if gates is None else f"  · 엔진 설정 {gates['leverage']}배"
        if atr_ok and rdy["ls"]:
            rec = self._rec_leverage(ind)
            eng_col = ORANGE if gates is not None and gates["leverage"] > rec else DIM_TEXT   # 엔진이 권장보다 높은 레버리지를 씀 (F4)
            lev_spec = ("lev", f"권장 레버리지 {rec}배 이하 (ATR {ind.get('atr', 2.0):.1f}%)", eng_txt, eng_col, rec)
        else:
            # ATR 계산 불가 — 'ATR 0.0%'·기본 10배를 권장처럼 표시하지 않음 (B11)
            # 롱숏 미수신 — 기본 50%로 계산하면 쏠림 보정이 빠져 최대 3배 높게 나옴 (V3)
            why = "롱숏 비율 미수신" if atr_ok else f"ATR 데이터 부족 (1h {n1h}봉)"
            lev_spec = self._row(self._seg(f"권장 레버리지 보류 — {why}",
                                           DIM_TEXT, ("Segoe UI", 8, "bold"), anchor="w"),
                                 self._seg(eng_txt, DIM_TEXT, ("Segoe UI", 8), anchor="w"), pady=(2, 3))
        return [
            ("label", hdr, DIM_TEXT, ("Consolas", 7), 10, (0, 1)),
            self._row(self._seg("▲ 롱", POSITIVE, ("Segoe UI", 9, "bold"), width=5, anchor="w"),
                      self._seg(l_s, l_c, ("Segoe UI", 9, "bold"), padx=(2, 6)),
                      self._seg(long_ret, long_ret_col, ("Consolas", 8), "right"), pady=(1, 1)),
            self._row(self._seg("▼ 숏", NEGATIVE, ("Segoe UI", 9, "bold"), width=5, anchor="w"),
                      self._seg(s_s, s_c, ("Segoe UI", 9, "bold"), padx=(2, 6)),
                      self._seg(short_ret, short_ret_col, ("Consolas", 8), "right"), pady=(1, 1)),
            lev_spec,
            ("sep", "#2A2A2A", 10, (1, 2)),
        ]

    @staticmethod
    def _engine_status(phase: str, long_r: float, gates: dict | None = None):
        """→ (long_stat, long_col, short_stat, short_col) — 에너지·장 단계 판단 + 엔진 방향 게이트(G0·G2·G7.5·G8) 차단.
        장 단계 = 1열 '추세 단계' 7가지(▲▲ 상승 진행·▲! 급등 진행·▲ 상승 초기·▼▼ 하락 진행·▼! 급락 진행·▼ 하락 초기·⟳ 전환 대기).
        기존: 실제 장 단계와 맞지 않는 키워드(상승 과열·하락 과매도·상승/하락 전환)로 급등·급락 경계가 동작하지 않았고,
        하락 장에서 롱 ✅ 억제가 없었으며, 엔진이 막는 방향에도 ✅ 표시 (2026-11-29 F1~F3·F7)."""
        pct = int(round(long_r * 100))       # 에너지 패널·EnergyBalance.long_pct와 같은 반올림 (기존 int 절삭 — 0.58 → 57, H2)
        sct = 100 - pct
        up, down = phase.startswith("▲"), phase.startswith("▼")

        # ── 롱 ──
        if "급등" in phase:
            l_s, l_c = "⚠ 급등·고점 경계", ORANGE
        elif pct >= 65 and up:
            l_s, l_c = "✅ 주력 진입",     POSITIVE
        elif pct >= 55:
            l_s, l_c = "✅ 진입 검토",     LIGHT_GREEN
        elif pct >= 45:
            l_s, l_c = "⚠ 신중 접근",     YELLOW
        elif pct >= 30:
            l_s, l_c = "⏸ 대기",           DIM_TEXT
        else:
            l_s, l_c = "❌ 부적합",        ORANGE

        # ── 숏 ──
        if "급락" in phase:
            s_s, s_c = "⚠ 급락·저점 경계", ORANGE
        elif sct >= 65 and down:
            s_s, s_c = "✅ 주력 진입",     NEGATIVE
        elif sct >= 55:
            s_s, s_c = "✅ 진입 검토",     ORANGE
        elif sct >= 45:
            s_s, s_c = "⚠ 신중 접근",     YELLOW
        elif sct >= 30:
            s_s, s_c = "⏸ 대기",           DIM_TEXT
        else:
            s_s, s_c = "❌ 부적합",        DIM_TEXT

        # 장 단계와 반대 방향 ✅ 억제 (상승 장 숏 · 하락 장 롱)
        if up and "✅" in s_s:
            s_s, s_c = "⏸ 대기", DIM_TEXT
        if down and "✅" in l_s:
            l_s, l_c = "⏸ 대기", DIM_TEXT

        if "전환 대기" in phase:
            l_s, l_c = "⏸ 방향 대기", YELLOW
            s_s, s_c = "⏸ 방향 대기", YELLOW

        # 엔진 방향 게이트 — 엔진이 이 방향 진입을 막으면 에너지 판단보다 우선 (최종 override)
        if gates:
            if gates.get("long"):
                l_s, l_c = f"⛔ 엔진 차단 · {gates['long']}", DIM_TEXT
            if gates.get("short"):
                s_s, s_c = f"⛔ 엔진 차단 · {gates['short']}", DIM_TEXT

        return l_s, l_c, s_s, s_c

    @staticmethod
    def _calc_both_returns(ind: dict) -> tuple:
        """롱·숏 예상폭 (레버리지 없는 가격 변동 %) — ATR×0.7과 반대쪽 청산 근접 추정 중 작은~큰 값 (참고용 추정)."""
        atr   = ind.get("atr", 2.0)
        liq_l = abs(ind.get("liq_long_pct",  -1.5))
        liq_s = abs(ind.get("liq_short_pct",  1.5))
        base      = round(atr * 0.7, 1)
        long_ret  = f"예상폭 +{min(base, liq_s):.1f}~+{max(base, liq_s):.1f}%"
        short_ret = f"예상폭 +{min(base, liq_l):.1f}~+{max(base, liq_l):.1f}%"
        return long_ret, short_ret

    # ── Sort by 선정 근거 ─────────────────────────────────────
    def _ctx_head(self, text: str, fg: str = ACCENT_BLUE) -> tuple:
        return self._row(self._seg(text, fg, ("Segoe UI", 8, "bold"), anchor="w"), pady=(2, 1))

    def _detail_rows(self, lines: list) -> list:
        return [self._row(self._seg(t, DIM_TEXT, ("Consolas", 8), anchor="w")) for t in lines]

    def _shown_rank(self, sym: str) -> int | None:
        """1열에 표시된 순위 우선 (분석 중 1열은 멈춰 있음 — 1열 # 칸과 같은 숫자), 1열에 없으면 실시간 순위.
        24h Ticker·Sharp rise/decline·Volatility·4TF 공용 (B-m2 — 기존 24h·Newly만 1열 순위, 나머지는 실시간 재계산)."""
        _rank = next((i + 1 for i, (_, s) in enumerate(getattr(self, "_row_frames", [])) if s == sym), None)
        if _rank is None:
            _sorted = self._get_sorted_ranking()
            _rank = next((i + 1 for i, r in enumerate(_sorted) if r[0] == sym), None)
        return _rank

    @staticmethod
    def _oi1h_txt(sym: str, oi: float, below: float | None = None) -> str:
        """1시간 OI 변화 (below: '<기준%'를 붙이고 글자 반올림으로 '3.0%<3%'처럼 보이지 않게, F4) — 조회 실패는 0.0%가 아니라 '미수신' (파생 요약과 같은 기준, V5), 이력 1시간 미만은 '이력 부족' (D3)."""
        rdy = deriv_ready(sym)
        if not rdy["oi"]:
            return "미수신"
        if not rdy.get("oi_1h", True):
            return "이력 부족"
        d = 1 if below is None else digits_vs(oi, below, digits=1)
        return f"{round(oi, d) + 0.0:+.{d}f}%{'' if below is None else f'<{below:.0f}%'}"   # + 0.0: '-0.0%' 방지

    def _mode_context_specs(self, sym: str, ind: dict) -> list:  # noqa: C901
        mode = self._sort_mode
        out: list = []
        if mode == "24h Ticker":
            _row = get_row(sym)   # 24h 목록은 거래량 상위 200 밖 종목 포함
            if _row is None:
                return []
            _rank = self._shown_rank(sym)
            segs = [self._seg("🎯 24h 변동률 ", ACCENT_BLUE, ("Segoe UI", 8, "bold"), anchor="w"),
                    self._seg(_row[4], _row[5], ("Consolas", 8, "bold"), anchor="w")]
            if _rank is not None:
                segs.append(self._seg(f"  (전체 {_rank}위)", DIM_TEXT, ("Segoe UI", 8), anchor="w"))
            out.append(self._row(*segs, pady=(2, 1)))
        elif mode in ("Sharp rise", "Sharp decline"):
            rise = mode == "Sharp rise"
            res  = self._calc_rise_score(sym) if rise else self._calc_decline_score(sym)
            if not res["ready"]:
                # 갱신 대상 밖·데이터 준비 전·롱숏/펀딩비 미수신 — 옛 값·기본값이라 채점하지 않음 (2026-11-16)
                out.append(self._ctx_head(f"⚠ {mode} 채점 보류 ({self._hold_why(sym)}) — 참고용 분석", ORANGE))
            elif not res["qualified"]:
                # Sharp decline: 미달 조건 표시 (롱 50% 미만 / FR 음수) · 글자 반올림으로 '50% < 50%'처럼 보이지 않게 (F4)
                _side = res["sr"] if rise else res["lr"]
                _sd, _fd = digits_vs(_side, 50.0, digits=0), digits_vs(res["fr"], 0.0, digits=3)
                _why = (f"SR {_side:.{_sd}f}%<50% & FR 미달" if rise
                        else f"롱쏠림 {_side:.{_sd}f}% < 50%" if _side < 50.0 else f"FR {res['fr']:+.{_fd}f}% 음수")
                out.append(self._ctx_head(f"⚠ {mode} 자격 미달 ({_why}) — 참고용 분석", ORANGE))
            else:
                _rank = self._shown_rank(sym)
                # 자격은 있으나 목록에 없음(4점 미만·20/30위 밖·블랙리스트) → 'None위' 대신 목록 밖 표시 (2026-11-16)
                # 채점 풀(거래량 상위 200) 밖이면 그 사유 (B-m3)
                _rank_txt = (f"전체 {_rank}위" if _rank is not None
                             else "목록 밖 (거래량 상위 200 밖)" if not any(d[0] == sym for d in _live_ranking())
                             else f"목록 밖 (4점 미만·{20 if rise else 30}위 밖)")
                out.append(self._row(self._seg(f"🎯 {mode} 선정 근거 ", ACCENT_BLUE, ("Segoe UI", 8, "bold"), anchor="w"),
                                     self._seg(f"{_rank_txt} · 총 {res['total']}/{res['max']}점", DARK_TEXT,
                                               ("Consolas", 8, "bold"), anchor="w"), pady=(2, 1)))
                sc = res["scores"]
                if rise:
                    lines = [f"숏쏠림 {res['sr']:.0f}%(+{sc['sr']})  FR {signed(res['fr'], 3)}%(+{sc['fr']})",
                             f"OI(1h) {self._oi1h_txt(sym, res['oi'])}(+{sc['oi']})  VSS {res['vss']:.2f}(+{sc['vss']})  "
                             f"Player{'✅' if res['has_rise_tag'] else '—'}(+{sc['player']})"]
                else:
                    lines = [f"롱쏠림 {res['lr']:.0f}%(+{sc['lr']})  FR {signed(res['fr'], 3)}%(+{sc['fr']})",
                             f"OI(1h) {self._oi1h_txt(sym, res['oi'])}(+{sc['oi']})  VSS {res['vss']:.2f}(+{sc['vss']})  "
                             f"Player{'✅' if res['has_decline_tag'] else '—'}(+{sc['player']})"]
                out += self._detail_rows(lines)
        elif mode == "Volatility":
            _row = next((d for d in _live_ranking() if d[0] == sym), None)
            if _row is None:
                # 거래량 상위 200 밖 — 기존: 아무것도 표시하지 않음
                out.append(self._ctx_head("⚠ Volatility 목록 밖 (거래량 상위 200 밖) — 참고용 분석", ORANGE))
            elif not bars_ready(sym):
                # 갱신 대상 밖·데이터 준비 전 — 옛 값·기본값 ATR이라 표시하지 않음 (V6)
                out.append(self._ctx_head("⚠ Volatility 채점 보류 (갱신 대상 밖·데이터 준비 중) — 참고용 분석", ORANGE))
            elif not ind.get("_atr_ready"):
                out.append(self._ctx_head("⚠ Volatility ATR 데이터 부족 (1h 봉 15개 미만·조회 실패)", ORANGE))
            else:
                _rank = self._shown_rank(sym)
                _atr = ind.get("atr", 2.0)
                _band = _ctx.engine_atr_band("Volatility")
                _ad = digits_vs(_atr, *(_band or ()), digits=2)     # 아래 엔진 범위 줄과 어긋나 보이지 않게 (F4)
                # 목록 밖(100위 밖·블랙리스트) → 순위 대신 목록 밖 표시 (V6)
                _rank_txt = f"  (전체 {_rank}위)" if _rank is not None else "  (목록 밖 — 100위 밖)"
                out.append(self._row(self._seg("🎯 Volatility 선정 근거 ", ACCENT_BLUE, ("Segoe UI", 8, "bold"), anchor="w"),
                                     self._seg(f"ATR {_atr:.{_ad}f}% ({AtrPercent.label(_atr)})", AtrPercent.color(_atr),
                                               ("Consolas", 8, "bold"), anchor="w"),   # 소수 2자리 (V5)
                                     self._seg(_rank_txt, DIM_TEXT, ("Segoe UI", 8), anchor="w"), pady=(2, 1)))
                # 엔진 Volatility 모드 G4 ATR% 허용 범위 — 1열 '엔진 ATR 범위' 열과 같은 판정 (진입 보장 아님)
                if _band is not None:
                    _lo, _hi = _band
                    if _atr > _hi:
                        _btxt, _bcol = f"▲ 엔진 ATR 범위 초과 (>{_hi:.1f}%) — 진입 차단", ORANGE
                    elif _atr < _lo:
                        _btxt, _bcol = f"▼ 엔진 ATR 범위 미만 (<{_lo:.{_ad}f}%) — 진입 차단", DIM_TEXT
                    else:
                        _btxt, _bcol = f"✓ 엔진 ATR 범위 안 ({_lo:.{_ad}f}~{_hi:.1f}%) — 다른 진입 조건은 별도", POSITIVE
                    out.append(self._row(self._seg(_btxt, _bcol, ("Consolas", 8), anchor="w")))
        elif mode == "4TF Optimization":
            res = self._calc_4tf_score(sym)
            if not res["ready"]:
                # T8: 갱신 대상 밖·데이터 준비 전·롱숏/펀딩비 미수신 — 옛 값·기본값이라 채점하지 않음
                out.append(self._ctx_head(f"⚠ 4TF Optimization 채점 보류 ({self._hold_why(sym)}) — 참고용 분석", ORANGE))
            else:
                _rank = self._shown_rank(sym)
                sc = res["scores"]
                # T8: 목록 밖(4점 미만·일일 중립·50위 밖·블랙리스트) → 'None위' 대신 목록 밖 표시 · 채점 풀 밖이면 그 사유 (B-m3)
                _rank_txt = (f"전체 {_rank}위" if _rank is not None
                             else "목록 밖 (거래량 상위 200 밖)" if not any(d[0] == sym for d in _live_ranking())
                             else "목록 밖 (4점 미만·일일 중립·50위 밖)")
                out.append(self._row(self._seg("🎯 4TF Optimization 선정 근거 ", ACCENT_BLUE, ("Segoe UI", 8, "bold"), anchor="w"),
                                     self._seg(f"{_rank_txt} · 총 {res['total']}/{res['max']}점", DARK_TEXT,
                                               ("Consolas", 8, "bold"), anchor="w"), pady=(2, 1)))
                # 일일 추세(1h·4h·1d 같은 방향 2개 이상) = 기준 방향, 단기 추세(1m~15m 3개 이상) 참고
                out.append(("label", f"일일 추세 {trend_text(res['daily'])}  ·  단기 추세 {trend_text(res['short'])}",
                            DARK_TEXT, ("Consolas", 8, "bold"), 10, (0, 1)))
                if res["base_dir"] is None:
                    out.append(("label", "⚠ 일일 추세 중립 (1h·4h·1d 같은 방향 2개 미만) — 목록 제외, 단기일치·1m진입·일일강도·추세쏠림 0점",
                                ORANGE, ("Segoe UI", 8), 10, (0, 1)))
                else:     # 중립이면 이 세 항목은 위 안내대로 0점 — 줄 생략 (주의·위험 줄이 화면 밖으로 밀리지 않게, V2)
                    out += self._detail_rows([
                        f"단기일치 {sc['align']}/4(+{sc['align']})  1m진입{'✅' if sc['entry'] else '—'}(+{sc['entry']})  "
                        f"일일강도 {sc['macro']}/2(+{sc['macro']})"])
                out += self._detail_rows([
                    f"거래량Top10{'✅' if sc['volume'] else '—'}(+{sc['volume']}, rank {res['vol_rank']})  "
                    f"OI 1h {self._oi1h_txt(sym, res['oi'])}{'✅' if sc['oi'] else '—'}(+{sc['oi']})  "
                    f"추세쏠림{'✅' if sc['balance'] else '—'}(+{sc['balance']})",
                ])
                # 엔진 4TF 모드 기본 조건 (G4 ATR 범위 · G_K 5분 K) — 점수 아님, 배정 전 확인용 (다른 진입 조건은 별도)
                _band4 = _ctx.engine_atr_band("4TF Optimization")
                _kg = _ctx.engine_k_gate("4TF Optimization")
                if _band4 is not None and _kg is not None:
                    _atr4 = res["atr"]
                    _atr_rdy = self._atr_ok(ind)
                    # ATR 계산 불가 → 엔진 G4 건너뜀 (m4_entry: atr_pct > 0일 때만 판정 — 기술 분석 탭과 같은 표시, B11)
                    _atr_ok = (not _atr_rdy) or _band4[0] <= _atr4 <= _band4[1]
                    _ad = digits_vs(_atr4, *_band4, digits=2)     # 글자 반올림으로 기준과 어긋나 보이지 않게 (F4)
                    _atr_txt = (f"ATR {_atr4:.{_ad}f}% ({_band4[0]:.{_ad}f}~{_band4[1]:.1f}) {'✅' if _atr_ok else '❌'}"
                                if _atr_rdy else "ATR 데이터 부족 (G4 건너뜀)")
                    _k5 = ind.get("tf5", {}).get("k", 50.0)
                    if res["base_dir"] == "▲":
                        _k_ok, _k_rule, _k_lim = _k5 <= _kg[0], f"롱 ≤{_kg[0]:.0f}", _kg[0]
                    elif res["base_dir"] == "▼":
                        _k_ok, _k_rule, _k_lim = _k5 >= _kg[1], f"숏 ≥{_kg[1]:.0f}", _kg[1]
                    else:
                        _k_ok, _k_rule, _k_lim = False, "방향 중립", _k5
                    out.append(("wrap",     # 소수 자리가 늘면 543px를 넘음 — 잘리지 않고 다음 줄로 (F4)
                                f"엔진 4TF 기본 조건: {_atr_txt} · 5분 K {_k5:.{digits_vs(_k5, _k_lim, digits=0)}f} ({_k_rule}) {'✅' if _k_ok else '❌'}"
                                f" — 다른 진입 조건 별도",
                                # 오른쪽 여백 0 — 최악(ATR 12.34%·방향 중립) 545px가 폭 543px에서 잘리던 문제 (2026-11-29)
                                POSITIVE if (_atr_ok and _k_ok) else ORANGE, ("Consolas", 8), (10, 0), (0, 1)))
        elif mode == "Newly Listed":
            # 1열에 표시한 같은 행(상장 경과일·24h 등락률)으로 계산 → 점수·순위 1열과 일치
            _nl_shown = self._nl_rows.get(sym)
            res = self._calc_newlist_score(sym, _nl_shown) if _nl_shown is not None else None
            if res is None:
                out.append(self._ctx_head(
                    "⚠ Newly Listed 대상 아님 (1열 목록 밖 — 상장 30일 초과·미상·주식/ETF·자격 미달 또는 상위 30위 밖)", ORANGE))
            elif not res["ready"] and bars_ready(sym):
                # 봉 지표는 정상 — Newly 채점 준비(fr_ready)의 나머지 조건은 펀딩비 수신뿐 (롱숏은 사용하지 않음, S3)
                out.append(self._ctx_head("⚠ Newly Listed 채점 보류 (펀딩비 미수신) — 참고용 분석", ORANGE))
            elif not res["ready"]:
                # N6: 봉 지표 미준비(갱신 대상 밖·데이터 준비 중) — 기본값을 측정값처럼 표시하지 않음
                out.append(self._ctx_head("⚠ Newly Listed 채점 보류 (갱신 대상 밖·데이터 준비 중) — 참고용 분석", ORANGE))
            elif not res["qualified"]:
                out.append(self._ctx_head(
                    f"⚠ Newly Listed 자격 미달 (VSS {res['vss']:.{digits_vs(res['vss'], 1.2, digits=2)}f}<1.2 & OI 1h {self._oi1h_txt(sym, res['oi'], 3.0)}) — 참고용 분석", ORANGE))
            else:
                _rank = list(self._nl_rows).index(sym) + 1   # 1열 표시 순위
                out.append(self._row(self._seg("🎯 Newly Listed 선정 근거 ", ACCENT_BLUE, ("Segoe UI", 8, "bold"), anchor="w"),
                                     self._seg(f"전체 {_rank}위 · 총 {res['total']}/{res['max']}점 × 연령가중 "
                                               f"{res['age_weight']:.1f} = {res['weighted']:.1f}점", DARK_TEXT,
                                               ("Consolas", 8, "bold"), anchor="w"), pady=(2, 1)))
                sc = res["scores"]
                out += self._detail_rows([
                    f"Volume Surge VSS {res['vss']:.2f}(+{sc['surge']})  OI 1h Momentum {self._oi1h_txt(sym, res['oi'])}(+{sc['oi']})",
                    f"Price Velocity 24h {signed(res['chg'], 2)}%(+{sc['velocity']})  FR 숏 쏠림 {signed(res['fr'], 3)}%(+{sc['funding']})",
                ])
        elif mode == "Pending Listing":
            # 상장 예정 종목 목록 모드 — 선택된 종목(이전 Sort by에서 고른 종목)은 이 모드의 분석 대상이 아님
            out.append(self._ctx_head("⚠ Pending Listing은 상장 예정 종목 목록 — 아래는 선택 종목 일반 분석", ORANGE))
        if out:
            out.append(("sep", "#2A2A2A", 10, (2, 2)))
        return out

    # ── 기술·파생 요약 ────────────────────────────────────────
    def _summary_specs(self, sym: str, ind: dict, stale: bool = False) -> list:
        lines = []
        n1h = ind.get("_bars_1h", self._BARS_OK)
        if stale:
            pass                                  # 봉 멈춤 — 기술 줄 없음 (위 '갱신 대기' 안내, S1)
        elif n1h < 20:
            # 1h 봉 부족(신규 상장) — RSI 50·EMA 혼조 등 기본값을 측정값처럼 표시하지 않음 (기술 분석 탭과 같은 기준, B11)
            lines.append(("기술 ", f"데이터 부족 (1h {n1h}봉)", "→ 판단 보류 (EMA 20봉 필요)", DIM_TEXT))
        else:
            # 기술 요약 — TechnicalVerdictPanel 위임
            tv = TechnicalVerdictPanel.analyze(
                rsi_1h    = ind.get("rsi", 50.0),
                bpr       = ind.get("bpr", 0.5),
                ema_align = ind.get("align", ""),
            )
            lines.append((tv.prefix, tv.summary, tv.suffix, tv.color))
        # 파생 요약/주의/위험 — DerivativeVerdictPanel 위임
        # Player 태그 — 에너지 패널·1열과 같은 결과 (data_manager.get_player 단일 정의, 표시용 상위 4개)
        # 미수신 항목은 None — 기본값(OI 0%·롱숏 50%·FR 0%)으로 만든 '세력 감지 없음' 등을 표시하지 않음
        # (파생 분석 탭 deriv_ready와 같은 기준 · Player는 롱숏·펀딩비 모두 수신 = Player 탭 ind_ready와 같은 조건, B11)
        rdy  = deriv_ready(sym)
        _det = get_player(sym)
        player_tags = (([(t.tag_text, t.tag_color, t.strength_pct) for t in _det.tags] if _det else [])
                       if rdy["fr"] and rdy["ls"] and not stale else None)
        lev, lev_src = self._cost_leverage(sym, ind)
        dvr = DerivativeVerdictPanel.analyze(
            oi_change_pct = ind.get("oi_change", 0.0) if rdy["oi"] else None,
            player_tags   = player_tags,
            fr_pct        = ind.get("funding_rate", 0.0) if rdy["fr"] else None,
            long_pct      = ind.get("long_ratio", 50.0) if rdy["ls"] else None,
            leverage      = lev,
            leverage_src  = lev_src,
            interval_h    = funding_interval_hours(sym),
        )
        lines.append((dvr.derivative_line.prefix, dvr.derivative_line.summary,
                      dvr.derivative_line.suffix, dvr.derivative_line.color))
        for w in dvr.warning_lines + dvr.risk_lines:
            lines.append((w.prefix, w.summary, w.suffix, w.color))
        return [self._row(self._seg(prefix, DIM_TEXT, ("Segoe UI", 8, "bold"), width=4, anchor="w"),
                          self._seg(mid, DARK_TEXT, ("Segoe UI", 8), anchor="w"),
                          self._seg(f"  {suffix}", col, ("Segoe UI", 8, "bold"), anchor="w"), pady=1)
                for prefix, mid, suffix, col in lines]

    def _cost_leverage(self, sym: str, ind: dict, gates: dict | None = None) -> tuple[int, str]:
        """펀딩비 하루 비용 계산 레버리지 — Sort by와 같은 엔진 모드의 설정 레버리지(실제 사용), 엔진 모드가 아니면 권장 레버리지."""
        gates = gates or engine_gates(sym, self._sort_mode, ind)   # 파생분석 탭은 이미 구한 판정 전달 (중복 계산 제거)
        if gates is not None:
            return gates["leverage"], "엔진"
        if not (self._atr_ok(ind) and deriv_ready(sym)["ls"]) or self._ind_stale_min(sym) is not None:
            return 1, "기준"                      # 권장 레버리지 보류 중(봉 멈춤 포함, S1) — 1배 기준 비용 (V3)
        return self._rec_leverage(ind), "권장"

    # ── Newly Listed 생애주기 (상장 일수가 있는 종목 — Sort by가 Newly Listed일 때만) ──
    def _newly_specs(self, sym: str, ind: dict) -> list:
        if self._sort_mode != "Newly Listed":
            return []   # 다른 Sort by에서는 표시하지 않음 — 엔진 판단·선정 근거 줄이 영역 밖으로 밀려 잘리던 문제 (2026-12-05 사용자 결정)
        _nl_days = get_listing_days(sym)   # 1열 행·Newly Listed와 같은 정의 (거래량 상위 200 밖 포함)
        _lc_res = None
        if _nl_days > 0 and fr_ready(sym):     # N7·N-1: 갱신 대상 밖 기본값·옛 OI로 생애주기 판정하지 않음 (Newly 채점과 같은 기준)
            _lc_res = lifecycle_summary(_nl_days, ind)
        if not _lc_res:
            return []
        _lc_stage, _lc_lbl, _lc_col, _lc_strat = _lc_res
        _pchg = ind.get("price_change_pct", 0.0)
        _h24p = ind.get("high_24h_pct",     0.0)       # (24h 고가 − 현재가) ÷ 현재가 %
        _dd   = -_h24p / (100.0 + _h24p) * 100.0 if _h24p > -100.0 else 0.0   # 고점 대비 (현재가 ÷ 고가 − 1) — 가격 예고와 같은 부호
        specs = [
            ("sep", "#333333", 10, (4, 2)),
            self._row(self._seg("★ Newly Listed 분석", ACCENT_BLUE, ("Segoe UI", 8, "bold")),
                      self._seg(f"  {_lc_lbl}", _lc_col, ("Segoe UI", 8, "bold")),
                      self._seg(f"  → {_lc_strat}", ACCENT_BLUE, ("Segoe UI", 8)),
                      self._seg(f" D+{_nl_days} ", NEW_FG, ("Segoe UI", 7, "bold"), "right", bg=NEW_BG, padx=0),
                      pady=(0, 2)),
        ]
        # 24h 변화·VSS·OI(1h)는 위 선정 근거 줄과 같은 값 — 근거 줄이 없을 때(대상 아님·자격 미달)만 한 줄로 (V2: 전략 줄이 화면 밖으로 잘림)
        _nl_row = self._nl_rows.get(sym)
        if _nl_row is None or not self._calc_newlist_score(sym, _nl_row)["qualified"]:
            specs += self._detail_rows([f"24h 변화 {signed(_pchg, 1)}%  고점 대비 {signed(_dd, 1)}%  VSS {ind.get('vss', 1.0):.1f}"
                                        f"  OI(1h) {self._oi1h_txt(sym, ind.get('oi_change_1h', 0.0))}"])
        return specs

    # ─── 에너지 계산 (3열 공용 — EnergyBalance 단일 정의) ─────────
    @staticmethod
    def _calc_energy(ind: dict) -> float:
        """BPR 50% + RSI 25% + VWAP 15%(위 15·근접 7.5·아래 0) + Stoch 10% → 롱 에너지 비율 (중립 입력 = 0.5)."""
        return EnergyBalance.from_ind(ind).long_ratio

    def _get_phase_for_sym(self, sym: str) -> tuple:
        """1열 행의 추세 단계 (거래량 상위 200 밖 종목 포함 — 엔진 판단이 1열 표시와 같은 추세 단계 사용)."""
        data = get_row(sym)
        return (data[8], data[9]) if data else ("", DIM_TEXT)

    # ─── Col 4: Player Detection 상세 + 에너지 ────────────────
    # 줄 목록(spec)을 만든 뒤 공용 _render_rows가 그린다 — 같은 모양의 줄은 위젯 재사용 (2026-12-01 H7, 기존 매번 전체 삭제·재생성)
    def _refresh_energy(self) -> None:
        sym = self._sel_var.get()
        ind = get_ind(sym)
        if not ind.get("_data_ready", True):
            # 데이터 준비 전(_simple_ind·_default_ind) — 기본값(롱숏 50%·BPR 0.5 등)으로 '플레이어 없음'·에너지 50/50을 표시하지 않음 (H1)
            self._render_rows(self._energy_f, [
                ("label", "⚠ 데이터 준비 중 — 상세 갱신 후 Player 판정·에너지 균형 표시",
                 ORANGE, ("Segoe UI", 8, "bold"), 10, (4, 2))], "_energy_pool")
            return
        stale = self._ind_stale_min(sym)
        if stale is not None:
            # 봉 조회 멈춤 — 옛 봉으로 만든 에너지·판정을 현재 값처럼 쓰지 않음 (기술 분석 T1과 같은 기준, P2)
            self._render_rows(self._energy_f, [("label", f"⏸ 갱신 대기 — 마지막 1분봉 {stale}분 전 마감 · 판정 표시 보류",
                                                ORANGE, ("Segoe UI", 8, "bold"), 10, (4, 2))], "_energy_pool")
            return
        specs: list = []

        # Player Detection — 1열 행 배경·Sharp 점수와 같은 결과 (data_manager.get_player 단일 정의)
        _det  = get_player(sym)
        _tags = list(_det.tags) if _det else []
        _ready = ind_ready(sym)     # 롱숏·FR 실제 수신 (Sharp 채점 준비와 같은 기준)

        # ── Sort by="Sharp rise"/"Sharp decline" 모드: Player 가산점(+2점) — 1열 스코어러 채점 결과 그대로 (H4) ──
        _is_rise_mode    = self._sort_mode == "Sharp rise"
        _is_decline_mode = self._sort_mode == "Sharp decline"
        #   가산 태그 = 각 스코어러 PLAYER_KEYS (rise: 'FR-' 제외 · decline: 롱비율·FR 조건 태그 3개·청산 헌터 제외 — 점수와 같은 집합)
        _bonus_keys = SharpRiseScorer.PLAYER_KEYS if _is_rise_mode else SharpDeclineScorer.PLAYER_KEYS
        if _is_rise_mode or _is_decline_mode:
            res = (SharpRiseScorer if _is_rise_mode else SharpDeclineScorer).calc_score(sym)
            _hit = ""
            if not res["ready"]:
                # 롱숏·FR 미수신 — 1열은 자격 미달로 채점하지 않으므로 가산점도 표시하지 않음 (기존: 기본값 태그로 ✅ +2)
                _bonus_txt, _bonus_col = f"— 채점 보류 ({self._hold_why(sym)})", DIM_TEXT
            elif res["scores"]["player"]:
                _bonus_txt, _bonus_col = f"✅ +{res['scores']['player']}/2점", POSITIVE
                _hit = "·".join(k for k in (_det.keys if _det else []) if k in _bonus_keys)   # 가산 근거 태그
            else:
                _bonus_txt, _bonus_col = "— 0/2점", DIM_TEXT
            specs.append(self._row(
                self._seg(f"🎯 {self._sort_mode} Player 가산점", ACCENT_BLUE, ("Segoe UI", 8, "bold"), anchor="w"),
                self._seg(f"  {_bonus_txt}", _bonus_col, ("Consolas", 8, "bold"), anchor="w"),
                self._seg(f"  {_hit}" if _hit else "", POSITIVE, ("Segoe UI", 8), anchor="w"), padx=8, pady=(4, 2)))
            specs.append(("sep", "#2A2A2A", 8, (2, 2)))
            _tags.sort(key=lambda t: 0 if t.tag_key in _bonus_keys else 1)

        # ── 엔진 G8 Player 금지 항목 (청산 헌터·FOMO 극단·세력 매집) — 엔진과 같은 판정 (P1) ──
        gates = engine_gates(sym, self._sort_mode, ind)
        if gates:
            pl, ps = gates.get("player_long"), gates.get("player_short")
            if pl and pl == ps:
                specs.append(("label", f"⛔ 엔진 롱·숏 금지 · {pl} · {gates['mode']}", NEGATIVE,
                              ("Segoe UI", 8, "bold"), 10, (4, 2)))
            else:
                for side, why in (("롱", pl), ("숏", ps)):
                    if why:
                        specs.append(("label", f"⛔ 엔진 {side} 금지 · {why} · {gates['mode']}", NEGATIVE,
                                      ("Segoe UI", 8, "bold"), 10, (4, 2)))

        # ── 에너지 균형 (단일 분할 바) — 롱·숏 %는 반올림 (EnergyBalance 단일 정의, H2) ──
        # Player 상세 위 (B-m6: Sharp 가산점·G8 줄·태그 4개가 겹치면 맨 아래였던 에너지 막대가 영역 밖으로 잘림)
        eb = EnergyBalance.from_ind(ind)
        diff = eb.long_pct - eb.short_pct
        if diff > 0:
            dom_txt, dom_col = f"▲ +{diff}%p", POSITIVE
        elif diff < 0:
            dom_txt, dom_col = f"▼ +{-diff}%p", NEGATIVE
        else:
            dom_txt, dom_col = "─ 0%p", DIM_TEXT          # 50/50 중립 (기존 '▼ +0%p' 빨강, H3)
        specs.append(("label", "⚡ 에너지 균형", ACCENT_BLUE, ("Segoe UI", 9, "bold"), 10, (4, 2)))
        specs.append(("split", eb.long_pct, eb.short_pct, eb.long_ratio, dom_txt, dom_col))
        specs.append(("sep", "#2A2A2A", 8, (0, 0)))

        # ── Player Detection 상세 ─────────────────────────────
        if not _ready:
            # 롱숏·FR 조회 실패·미수신 — 기본값(50%·0%)으로 만든 '플레이어 없음'을 표시하지 않음 (H1)
            specs.append(("label", f"⚠ {self._hold_why(sym)} — Player 판정 보류", ORANGE, ("Segoe UI", 8, "bold"), 12, (8, 1)))
            specs.append(("label", "수신 후 다음 갱신에 표시", DIM_TEXT, ("Segoe UI", 8), 12, (1, 4)))
        elif not _tags:
            specs.append(("label", "─  감지된 주요 플레이어 없음", DIM_TEXT, ("Segoe UI", 9), 12, (8, 0)))
            specs.append(("label", "소매 투자자 중심 거래 진행 중", DIM_TEXT, ("Segoe UI", 8), 12, (2, 0)))
            specs.append(("label", "→ 추세 단계 기준으로 엔진 방향 판단 권장", DIM_TEXT, ("Segoe UI", 8, "bold"), 12, (1, 12)))
        else:
            for i, tag in enumerate(_tags):
                if i > 0:
                    specs.append(("sep", "#2A2A2A", 12, (2, 2)))
                dir_txt, dir_col = self._player_direction(tag)
                bonus = (_is_rise_mode or _is_decline_mode) and tag.tag_key in _bonus_keys
                specs.append(("tag", tag.tag_text, tag.tag_color, f"  {dir_txt}", dir_col, bonus,
                              tag.strength_pct, tag.action, i == 0))

            # 복수 플레이어 통합 메시지 — 절단 전 전체 태그 키 기준 (표시는 상위 4개)
            if len(_det.keys) >= 2:
                cmb_msg, cmb_col = self._player_combined_msg(_det.keys)
                if cmb_msg:
                    specs.append(("sep", "#333333", 8, (6, 2)))
                    specs.append(("msg", cmb_msg.replace("\n", "  "), cmb_col))   # 한 줄 (P3)

        self._render_rows(self._energy_f, specs, "_energy_pool")

    # ─── Player Detection 방향 표시 ──────────────────────────
    @staticmethod
    def _player_direction(tag) -> tuple:
        """태그 방향 표시 (텍스트, 색) — TagDetector 상승 키=롱 우세, 하락 키 중 주의색(FOMO 극단·FR+ 과열)=주의,
        나머지 하락 키=숏 우세. 롱 우세 색은 FR-만 라이트 그린, 나머지(기관 유입 포함) 초록."""
        if tag.tag_key in TagDetector.RISE_KEYS:
            return "롱 우세", (LIGHT_GREEN if tag.tag_color == LIGHT_GREEN else POSITIVE)
        if tag.tag_key in TagDetector.DECLINE_KEYS:
            return ("주의", ORANGE) if tag.tag_color == ORANGE else ("숏 우세", NEGATIVE)
        return "중립", DIM_TEXT

    @staticmethod
    def _player_combined_msg(keys: list) -> tuple:
        """복수 플레이어 통합 메시지 — keys: 절단 전 전체 태그 키(TagDetectionResult.keys).
        상승·하락 태그가 함께 있으면 혼재 경고, 한쪽만 있을 때만 조합·복수 메시지 (태그 키 정확 일치).
        상황 설명만 표시 — 엔진 진입 권장 문구 없음 (2026-12-01 P1: 청산 헌터 등 엔진 G8 금지 상황에도 '숏 엔진 즉시 진입' 권장).
        엔진 금지 여부는 Player 탭 '⛔ 엔진 … 금지' 줄 (engine_gates G8)"""
        if len(keys) < 2:
            return None, None
        ks = set(keys)
        up = len(ks & TagDetector.RISE_KEYS)
        dn = len(ks & TagDetector.DECLINE_KEYS)
        if up and dn:
            return "상승·하락 플레이어 혼재\n→ 방향 신호 상충", ORANGE
        if "세력 매집" in ks and ks & {"고래 매수", "기관 유입"}:
            return "세력 + 대형 자금 동시 매집\n→ 강한 상승 신호", POSITIVE
        if {"세력 분산", "청산 헌터"} <= ks:
            return "세력 이탈 + 청산 헌터 동시 활동\n→ 강한 하락 압력", NEGATIVE
        if {"FOMO 극단", "FR+ 과열"} <= ks:
            return "FOMO + 펀딩비 과열 이중 경고\n→ 상승 말기 과열", ORANGE
        if {"FR-", "세력 매집"} <= ks:
            return "음수 펀딩비 + 세력 매집\n→ 이중 상승 신호", POSITIVE
        if {"롱 스퀴즈", "청산 헌터"} <= ks:
            return "롱 스퀴즈 + 청산 헌터\n→ 이중 하락 신호", NEGATIVE
        if up >= 2:
            return "복수 상승 플레이어 동시 활동\n→ 롱 에너지 복합 확인", POSITIVE
        if dn >= 2:
            return "복수 하락 플레이어 동시 활동\n→ 숏 에너지 복합 확인", NEGATIVE
        return None, None
