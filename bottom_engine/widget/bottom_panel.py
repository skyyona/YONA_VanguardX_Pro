"""
YONA VanguardX Pro — Bottom Engine Module
Long Position Engine + Short Position Engine
단일 API 키 · 추세 추종 전용 · RSI 다이버전스 신호 기반 자동 매매
"""
from __future__ import annotations
import json
import tkinter as tk
from tkinter import ttk
import random
import math
import time
from pathlib import Path

try:
    from middle.widget.shared_context import get_ind, request_detail
except ImportError:
    def get_ind(_s: str) -> dict: return {}                                # type: ignore[misc]
    def request_detail(_s: str) -> None: pass                              # type: ignore[misc]

try:
    from bottom_engine.engine_core.trading_engine import TradingEngine
    from bottom_engine.strategy_settings.strategy_loader import StrategyLoader
    from bottom_engine.models import PositionState, ProhibitionFlags
    _HAS_ENGINE = True
except ImportError:
    TradingEngine    = None   # type: ignore[misc,assignment]
    StrategyLoader   = None   # type: ignore[misc,assignment]
    ProhibitionFlags = None   # type: ignore[misc,assignment]
    class PositionState:    # type: ignore[misc]
        OPEN = "open"
    _HAS_ENGINE = False

from bottom_engine.constants import _K_EXIT_LONG_DEFAULT, _K_EXIT_SHORT_DEFAULT
try:
    from bottom_engine.strategy_settings.realtrade_strategy_sort_by import get_mode_config as _get_mode_cfg
except ImportError:
    def _get_mode_cfg(m: str):   # type: ignore[misc]
        from types import SimpleNamespace
        return SimpleNamespace(
            direction_bias="both", k_long_max=20.0, k_short_min=80.0,
            quality_grade_req=None, volume_mult=None,
            atr_min=0.3, atr_max=8.0, macro_ema=False)

try:
    from bottom_engine.backtest.historical_data_loader import HistoricalDataLoader
    from bottom_engine.backtest.backtest_runner import BacktestRunner
    _HAS_BACKTEST = True
except ImportError:
    HistoricalDataLoader = None  # type: ignore[misc,assignment]
    BacktestRunner       = None  # type: ignore[misc,assignment]
    _HAS_BACKTEST = False

import threading as _threading

# ── 색상 팔레트 ──────────────────────────────────────────────────
from core.config import (
    DARK_BG, DARK_HEADER,
    DARK_TEXT, DIM_TEXT, ACCENT_BLUE, POSITIVE, NEGATIVE, ORANGE,
    YELLOW,
)

from bottom_engine.main_header.header_ui.header_ui_mixin import HeaderUiMixin
from bottom_engine.main_header.symbol_set_backtest.pop_set_ui.strategy_popup_mixin import StrategyPopupMixin
from bottom_engine.ctr_ctrl_sess.center_ctrl_mixin import CenterCtrlMixin
from bottom_engine.trade_popup.trade_popup_mixin import TradePopupMixin


# ── 거래 내역 영속화 경로 (C: 보완 2) ────────────────────────────
_TRADE_HISTORY_PATH = Path(__file__).resolve().parents[2] / "trade_history.json"


def _dedup_hist(records: list) -> list:
    """entry_time+exit_time 기준 중복 제거 (첫 등장 우선)."""
    seen: set[tuple] = set()
    out: list = []
    for r in records:
        key = (r.get("entry_time", 0.0), r.get("exit_time", 0.0))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out

_BASE_SL,    _BASE_TRAIL = 2.5,  1.5


# ══════════════════════════════════════════════════════════════════
class BottomModuleMockup(TradePopupMixin, CenterCtrlMixin, StrategyPopupMixin, HeaderUiMixin, tk.Frame):
    def __init__(self, master: tk.Misc,
                 shared_sym: tk.StringVar | None = None) -> None:
        super().__init__(master, bg=DARK_HEADER)
        # Toplevel 전용 메서드(title/geometry/minsize) 제거 — 단일 창 통합 GUI

        self._trading_active  = False          # 거래 세션 중 — [거래 활성화]~[거래 정지] (거래 팝업 열림, 가동·일시정지 모두)
        self._paused          = False          # 일시정지 — [포지션 정리] 뒤 엔진만 멈춤 (팝업·심볼·전략 유지)
        self._closing         = False          # 강제 청산 진행 중 — 이 동안 들어온 청산 요청은 새 주문 없이 결과만 받음
        self._close_waiters: list = []         # 진행 중 강제 청산 결과를 기다리는 후속 처리 (화면 스레드)
        self._reverting_sym   : bool = False   # 심볼 교체 되돌림 재진입 가드
        self._strategy_ready  = False          # 전략 설정 완료 여부
        self._applied_params  : dict | None = None   # 확정 적용된 파라미터 값
        self._prohibited_vars : dict[str, tk.BooleanVar] = {}   # 절대 거래 금지 체크 상태
        self._use_macro_var   = tk.BooleanVar(value=True)        # 거시적 추세 연동 여부
        self._funds_var = tk.IntVar(value=100)
        self._lev_var   = tk.IntVar(value=10)
        self._sl_var       = tk.DoubleVar(value=_BASE_SL)
        self._trail_var    = tk.DoubleVar(value=_BASE_TRAIL)
        # 전략 팝업 Stoch RSI 스크롤바 (5m K, 5 단위) — 진입 허용 한도·익절 기준선, 모드 선택 시 저장값 복원 (_set_k_vars)
        self._k_vars: dict[str, tk.IntVar] = {
            "k_long_entry":  tk.IntVar(value=40), "k_long_exit":  tk.IntVar(value=80),
            "k_short_entry": tk.IntVar(value=60), "k_short_exit": tk.IntVar(value=20)}
        self._strategy_msg  : tk.Label  | None = None
        self._strat_host    : tk.Frame  | None = None   # 하단 1열 — 전략 설정·백테스팅 패널 자리
        self._strategy_panel_sym: str | None = None     # 1열 패널을 그린 심볼 ("" = 안내 문구)
        self._funds_lev_btn : tk.Button | None = None
        self._sl_trail_btn  : tk.Button | None = None
        self._applied_sort_mode: str = "24h Ticker"

        # middle module 과 공유하는 심볼 변수 — 없으면 독립 동작
        self._shared_sym = shared_sym if shared_sym is not None \
                           else tk.StringVar(self, value="")
        self._shared_sym.trace_add("write", self._on_symbol_received)

        # ── 중앙 컨트롤 세션 — 실데이터 폴링 위젯 참조 ──────────
        self._pos_ind:        dict            = {}
        self._pos_glow:       dict            = {}
        self._macro_f:        tk.Frame | None = None
        self._macro_tf_row:   tk.Frame | None = None
        self._macro_ico_lbl:  tk.Label | None = None
        self._macro_tf_lbls:  dict            = {}
        self._tf_anim:        dict            = {}
        self._tf_tick_fn:     object          = None
        self._tf_ticking:     bool            = False
        self._app_started:    bool            = False
        self._center_running: bool            = False
        self._pnl_running:    bool            = False  # 1초 P&L 폴링 루프 플래그
        self._long_panel:     dict            = {}   # 롱 패널 위젯 참조
        self._short_panel:    dict            = {}   # 숏 패널 위젯 참조
        self._exit_cache:     dict            = {}   # {side: {entry,exit,pnl,reason,until}}
        self._param_info_lbl: tk.Label | None = None  # 전략 파라미터 요약 라벨
        self._last_sig_lbl:   tk.Label | None = None  # 엔진 최근 액션 라벨
        self._long_trade_history:  list[dict] = []   # 롱 거래 완료 내역
        self._short_trade_history: list[dict] = []   # 숏 거래 완료 내역
        self._recorded_trades:     set[tuple]  = set()   # (side, entry_time, exit_time) 중복 방지
        self._load_trade_history()  # [C] 파일에서 이전 거래 내역 복원 (보완 2)

        # ── 잔고 UI 상태 ──────────────────────────────────────────
        self._ui_balance:      float | None = None   # 마지막 확인된 USDT 가용 잔고
        self._prev_long_open:  bool         = False   # 직전 poll_pnl 롱 OPEN 여부
        self._prev_short_open: bool         = False   # 직전 poll_pnl 숏 OPEN 여부

        # ── 거래 엔진 인스턴스 ────────────────────────────────────
        self._engine: "TradingEngine | None" = (
            TradingEngine(data_provider=get_ind, sel_refresher=request_detail)
            if _HAS_ENGINE else None
        )

        # ── 좌우 테두리 선 (콘텐츠보다 먼저 pack → 전체 높이 확보) ──
        tk.Frame(self, bg=DARK_HEADER, width=8).pack(side="left",  fill="y")
        tk.Frame(self, bg=DARK_HEADER, width=8).pack(side="right", fill="y")

        self._build_strategy_header()
        self._build_engine_panels()

    # ══════════════════════════════════════════════════════════════
    # 1단 — 전략 헤더 바 (1행 4섹션)
    # ══════════════════════════════════════════════════════════════
    _LIVE_LOCK_MSG = ("거래가 가동 중이어서 적용할 수 없습니다.\n"
                      "거래 팝업의 [포지션 정리]로 일시정지한 뒤 적용하세요.\n"
                      "(백테스팅은 가동 중에도 실행할 수 있습니다)")

    def _engine_live(self) -> bool:
        """엔진 가동 중(거래 세션 + 일시정지 아님) — 1열 전략 확정·Funds·SL 적용 잠금 기준."""
        return self._trading_active and not self._paused

    def _toggle_trading(self) -> None:
        """헤더 [거래 활성화] — 엔진 시작 + 거래 팝업 열기.
        (거래 정지·포지션 정리·거래 재실행은 거래 팝업 버튼 — 2027-01-01 하단 재배치 2안)"""
        if not _HAS_ENGINE or self._trading_active:
            return
        self._ui_balance = None   # 이전 세션 잔고 초기화
        ok = True
        if self._engine is not None:
            ok = self._engine.start()
        if not ok:
            # API 키 오류·잔고 부족 등 start() 실패 → 세션 시작 안 함
            if self._engine is not None:
                err = self._engine.get_state().error_msg
                if err:
                    from tkinter import messagebox as _mb
                    _mb.showwarning("거래 시작 불가", err)
            return
        self._trading_active = True
        self._paused = False
        self._trade_btn.configure(
            text="  거래 진행 중  ", state="disabled", cursor="arrow",
            bg="#2A0A0F", fg=NEGATIVE,
            activebackground="#3A0A14", activeforeground=NEGATIVE)
        self._clear_btn.configure(state="disabled")
        self._update_last_signal_lbl()   # start() 확인 잔고 즉시 표시
        self._open_trade_popup()
        self._update_engine_panels()

    # ─── 강제 청산 단일 창구 ─────────────────────────────────────
    @staticmethod
    def _close_failed(results: dict) -> bool:
        return results.get("long") == "실패" or results.get("short") == "실패"

    def _run_force_close(self, done) -> None:
        """롱·숏 강제 청산 — 팝업 [포지션 정리]·[거래 정지], 헤더 [STOP]·[forced liquidation] 공통.
        청산이 진행 중이면 새 주문을 보내지 않고 그 결과를 함께 받음 (두 곳에서 동시에 청산하면
        청산 주문이 두 번 나가고 사유가 FORCE → LIQD로 덮이던 문제, 2027-01-01 재현).
        done(results)는 화면 스레드에서 요청 순서대로 호출."""
        self._close_waiters.append(done)
        if self._closing:
            return
        self._closing = True
        self._trade_popup_refresh()
        engine = self._engine

        def _bg() -> None:
            try:
                results = engine.force_close_all()
            except Exception as e:   # 예외로 '청산 중'이 풀리지 않으면 이후 청산 요청이 모두 막힘 → 실패로 처리
                results = {"long": "실패", "short": "실패", "error": str(e)}
            self.after(0, lambda: self._finish_force_close(results))

        _threading.Thread(target=_bg, daemon=True).start()

    def _finish_force_close(self, results: dict) -> None:
        self._closing = False
        waiters, self._close_waiters = self._close_waiters, []
        for w in waiters:
            w(results)
        self._trade_popup_refresh()
        self._update_engine_panels()

    # ─── 거래 팝업 버튼 ──────────────────────────────────────────
    def _pause_trading(self) -> None:
        """일시정지 — 엔진만 멈춤. 심볼·전략·거래 팝업 유지, 전략 다시 확정 가능 ([거래 재실행]으로 재가동)."""
        if self._engine is not None:
            self._engine.stop()
        self._paused = True
        self._update_engine_panels()
        self._trade_popup_refresh()

    def _close_positions_and_pause(self) -> None:
        """[포지션 정리] · 헤더 [forced liquidation] — 롱·숏 청산 → 일시정지 (포지션 없으면 바로 일시정지).
        청산 실패 시 엔진 계속 가동 + 경고."""
        if not self._trading_active or self._paused or self._closing:
            return
        if self._engine is None or not self._engine.has_open_positions():
            self._pause_trading()
            return

        def _done(results: dict) -> None:
            self._on_force_close_done(results)
            if self._close_failed(results):
                self._trade_popup_warn("⚠  포지션 정리 실패 — 엔진은 계속 가동 중입니다. Binance에서 포지션을 확인하세요.")
            elif self._trading_active and not self._paused:
                self._pause_trading()

        self._run_force_close(_done)

    def _resume_trading(self) -> None:
        """[거래 재실행] — 일시정지 → 재가동 (일시정지 중 새로 확정한 전략 그대로, _confirm_strategy가 엔진에 반영)."""
        if not (self._trading_active and self._paused) or self._closing:
            return
        if not self._strategy_ready:
            self._trade_popup_warn("⚠  전략 미설정 — 1열에서 전략을 확정한 뒤 [거래 재실행]을 누르세요.")
            return
        self._ui_balance = None
        ok = self._engine.start() if self._engine is not None else True
        if not ok:
            err = self._engine.get_state().error_msg if self._engine is not None else ""
            self._trade_popup_warn(f"⚠  재실행 불가 — {err}" if err else "⚠  재실행 불가")
            return
        self._paused = False
        self._update_last_signal_lbl()
        self._update_engine_panels()
        self._trade_popup_refresh()

    def _stop_trading(self) -> None:
        """[거래 정지] — (포지션 있으면 청산) → 엔진 정지 → 거래 팝업 닫기 → 심볼 클리어.
        청산 실패 시 팝업·세션 유지 + 경고."""
        if not self._trading_active or self._closing:
            return
        if self._engine is not None and self._engine.has_open_positions():
            def _done(results: dict) -> None:
                self._on_force_close_done(results)
                if self._close_failed(results):
                    self._trade_popup_warn("⚠  청산 실패 — 거래를 정지하지 않았습니다. Binance에서 포지션을 확인하세요.")
                elif self._trading_active:
                    self._end_session()

            self._run_force_close(_done)
            return
        self._end_session()

    def _end_session(self) -> None:
        """거래 세션 종료 — 엔진 정지 → 팝업 닫기 → 심볼 클리어 (새 심볼 선택·전략 확정 후 [거래 활성화])."""
        if self._engine is not None:
            self._engine.stop()
        self._track_closed_positions()   # 방금 청산한 거래 기록 — 심볼 클리어 뒤에는 0.5초 폴링이 멈춤
        self._trading_active = False
        self._paused = False
        self._close_trade_popup()
        self._trade_btn.configure(
            text="  거래 활성화  ", state="disabled", cursor="arrow",
            bg="#252525", fg="#888888",
            activebackground="#303030", activeforeground=DARK_TEXT)
        self._clear_symbol()

    # ─── 하단 1열 전략 설정·백테스팅 패널 ───────────────────────
    def _show_strategy_panel(self, sym: str) -> None:
        """심볼이 바뀔 때만 1열을 새로 그림 (같은 심볼 재배정·되돌림은 그대로, 없으면 안내 문구)."""
        if self._strat_host is None or sym == self._strategy_panel_sym:
            return
        for w in self._strat_host.winfo_children():
            w.destroy()
        self._strategy_panel_sym = sym
        if sym:
            self._build_strategy_panel(self._strat_host)
        else:
            tk.Label(self._strat_host,
                     text="중단 모듈에서 코인 심볼을 배정하면\n"
                          "이 자리에 M4 진입 전략 (Stoch RSI 수동) 설정 및 백테스팅이 표시됩니다",
                     bg=DARK_BG, fg=DIM_TEXT, font=("Segoe UI", 10),
                     justify="center").pack(expand=True)

    # ─── middle module 으로부터 심볼 수신 ────────────────────────
    def _on_symbol_received(self, *_) -> None:
        if self._reverting_sym:             # 되돌림 재진입 차단
            return
        sym = self._shared_sym.get()
        if not sym and self._engine is not None:
            # 거래 중·포지션 보유 중 배정 해제(3열 '✓ Assigned' 재클릭) 차단 — 심볼 교체 차단과 같은 방식
            # (2026-12-04 — 기존: 화면만 '미배치'로 바뀌고 엔진은 계속 진입, 헤더 STOP으로도 멈추지 않음)
            _st = self._engine.get_state()
            _has_pos = self._engine.has_open_positions()
            if _st.symbol and (_has_pos or self._trading_active or _st.running):
                from tkinter import messagebox as _mb
                _mb.showwarning(
                    "포지션 보유 중" if _has_pos else "거래 활성화 중",
                    "포지션이 열려 있어 배정을 해제할 수 없습니다.\n청산 후 해제하세요." if _has_pos else
                    "거래가 활성화되어 있어 배정을 해제할 수 없습니다.\n[거래 정지] 후 해제하세요.")
                self._reverting_sym = True
                try:
                    self._shared_sym.set(_st.symbol)
                finally:
                    self._reverting_sym = False
                return
        if sym:
            # 거래 중 심볼 교체 감지 — 엔진 심볼과 다른 경우에만 판정
            if self._engine is not None:
                _cur = self._engine.get_state().symbol
                if _cur and _cur != sym:
                    if self._engine.has_open_positions():
                        # ① 포지션 보유 중 — 차단
                        from tkinter import messagebox as _mb
                        _mb.showwarning(
                            "포지션 보유 중",
                            "포지션이 열려 있어 심볼을 교체할 수 없습니다.\n"
                            "청산 후 심볼을 변경하세요.")
                        self._reverting_sym = True
                        try:
                            self._shared_sym.set(_cur)
                        finally:
                            self._reverting_sym = False
                        return
                    elif self._trading_active:
                        # ② 거래 활성화 중 (포지션 없음) — 차단
                        from tkinter import messagebox as _mb
                        _mb.showwarning(
                            "거래 활성화 중",
                            "거래가 활성화되어 있어 심볼을 교체할 수 없습니다.\n"
                            "[거래 정지] 후 심볼을 변경하세요.")
                        self._reverting_sym = True
                        try:
                            self._shared_sym.set(_cur)
                        finally:
                            self._reverting_sym = False
                        return
                    else:
                        # ③ 허용 — 전략·센터 상태 초기화 후 새 심볼로 진행
                        self._strategy_ready = False
                        self._strategy_msg.configure(
                            text="  — 전략 미설정 —  ", fg=DIM_TEXT)
                        self._trade_btn.configure(
                            state="disabled", cursor="arrow",
                            bg="#252525", fg="#888888",
                            activebackground="#303030", activeforeground=DARK_TEXT)
                        self._center_running = False
                        self._reset_center()
            # 심볼 라벨 갱신 + 플래시
            self._sym_lbl.configure(text=sym, fg=POSITIVE, bg="#0A2A12")
            self.after(600, lambda: self._sym_lbl.configure(bg=DARK_HEADER))
            # [Clear] 활성 — 거래 세션 중(가동·일시정지)에는 막음
            if not self._trading_active:
                self._clear_btn.configure(
                    state="normal", fg=NEGATIVE,
                    bg="#2A1010", activebackground="#3A1414")
            # 1열 전략 설정·백테스팅 — 새 심볼이면 새로 그림
            self._show_strategy_panel(sym)
            # [거래 활성화]: 전략 설정까지 완료된 경우에만 활성 (거래 세션 중에는 거래 팝업 버튼 사용)
            if self._strategy_ready and not self._trading_active:
                self._trade_btn.configure(
                    state="normal", cursor="hand2",
                    bg="#0A2A12", fg=POSITIVE,
                    activebackground="#0A3A18", activeforeground=POSITIVE)
            # ── 중앙 컨트롤 세션 실데이터 폴링 + 4TF 차트 시작 ──
            request_detail(sym)
            if not self._center_running:
                self._center_running = True
                self.after(500, self._poll_center)
            if not self._tf_ticking and self._tf_tick_fn is not None:
                self._tf_ticking = True
                self.after(100, self._tf_tick_fn)
            if not self._pnl_running:
                self._pnl_running = True
                self.after(1000, self._poll_pnl)
        else:
            # 미배치 상태 전체 초기화
            self._sym_lbl.configure(text="— 미배치 —",
                                     fg=DIM_TEXT, bg=DARK_HEADER)
            self._clear_btn.configure(
                state="disabled", fg="#888888",
                bg="#2A1A1A", activebackground="#2A1A1A")
            # 1열 전략 설정·백테스팅 → 안내 문구
            self._show_strategy_panel("")
            # 전략 상태 초기화
            self._strategy_ready = False
            self._strategy_msg.configure(
                text="  — 전략 미설정 —  ", fg=DIM_TEXT)
            # 거래 중이면 정지
            if self._trading_active:
                self._trading_active = False
                self._trade_btn.configure(text="  거래 활성화  ")
            # [거래 활성화] 비활성
            self._trade_btn.configure(
                state="disabled", cursor="arrow",
                bg="#252525", fg="#888888",
                activebackground="#303030", activeforeground=DARK_TEXT)
            # ── 중앙 컨트롤 세션 정지 + 초기화 ──────────────
            self._center_running = False
            self._reset_center()

    def _restore_strategy_vars(self, sort_mode: str) -> None:
        """sort_mode에 저장된 전략 설정을 UI vars에 복원한다."""
        if StrategyLoader is None:
            return
        loaded = StrategyLoader.load(sort_mode)
        self._set_k_vars(sort_mode, loaded)
        if loaded is None:
            return
        self._funds_var.set(int(loaded.funds_pct))
        self._lev_var.set(int(loaded.leverage))
        self._sl_var.set(float(loaded.stop_loss))
        self._trail_var.set(float(loaded.trail_stop))
        self._use_macro_var.set(bool(loaded.use_macro))
        for k, v in loaded.prohibition.to_dict().items():
            if k in self._prohibited_vars:
                self._prohibited_vars[k].set(bool(v))
            else:
                self._prohibited_vars[k] = tk.BooleanVar(value=bool(v))

    def _set_k_vars(self, sort_mode: str, loaded) -> None:
        """전략 모드의 Stoch RSI 스크롤바 값 — 저장값, 없으면 엔진 기본값(모드 G_K 한도·익절 80/20).
        방향이 막힌 쪽(모드 값 ±999)은 스크롤바를 그리지 않으므로 5~95로 맞춘 값만 둠."""
        cfg = _get_mode_cfg(sort_mode)
        vals = {
            "k_long_entry":  loaded.k_long_entry  if loaded is not None and loaded.k_long_entry  is not None else cfg.k_long_max,
            "k_short_entry": loaded.k_short_entry if loaded is not None and loaded.k_short_entry is not None else cfg.k_short_min,
            "k_long_exit":   loaded.k_long_exit   if loaded is not None else _K_EXIT_LONG_DEFAULT,
            "k_short_exit":  loaded.k_short_exit  if loaded is not None else _K_EXIT_SHORT_DEFAULT,
        }
        for key, v in vals.items():
            self._k_vars[key].set(int(round(min(95.0, max(5.0, float(v))))))

    def _k_params(self, sort_mode: str) -> dict:
        """스크롤바 값 → 전략 파라미터 키 (방향이 막힌 쪽 진입 한도는 None = 모드 기본값)."""
        bias = _get_mode_cfg(sort_mode).direction_bias
        g = lambda k: float(self._k_vars[k].get())
        return {"k_long_entry":  None if bias == "short_only" else g("k_long_entry"),
                "k_short_entry": None if bias == "long_only"  else g("k_short_entry"),
                "k_long_exit":   g("k_long_exit"),
                "k_short_exit":  g("k_short_exit")}

    def _k_invalid(self, sort_mode: str) -> str:
        """잘못된 스크롤바 조합 문구 (없으면 "") — 롱은 진입 한도 < 익절, 숏은 진입 한도 > 익절
        (아니면 진입 직후 익절 조건과 겹침). 방향이 막힌 쪽은 보지 않음."""
        bias = _get_mode_cfg(sort_mode).direction_bias
        g = lambda k: self._k_vars[k].get()
        if bias != "short_only" and g("k_long_entry") >= g("k_long_exit"):
            return (f"롱: 진입 허용 한도(K ≤ {g('k_long_entry')})가 익절 기준선({g('k_long_exit')})보다 "
                    f"작아야 합니다")
        if bias != "long_only" and g("k_short_entry") <= g("k_short_exit"):
            return (f"숏: 진입 허용 한도(K ≥ {g('k_short_entry')})가 익절 기준선({g('k_short_exit')})보다 "
                    f"커야 합니다")
        return ""

    # ══════════════════════════════════════════════════════════════
    # 전략 설정 & 백테스팅 팝업창 (단일 페이지)
    # ══════════════════════════════════════════════════════════════
    # ─── 전략 확정 ───────────────────────────────────────────────
    def _confirm_strategy(self, sort_mode: str = "24h Ticker") -> None:
        # ── 가동 중(일시정지 아님) 확정 잠금 — [포지션 정리]로 일시정지한 뒤 확정 ──
        if self._engine_live():
            from tkinter import messagebox as _mb
            _mb.showwarning("거래 가동 중", self._LIVE_LOCK_MSG)
            return
        # ── 방안 A: 포지션 보유 중 전략 전체 재설정 차단 ──────────
        if self._engine is not None and self._engine.has_open_positions():
            from tkinter import messagebox as _mb
            _mb.showwarning(
                "포지션 보유 중",
                "현재 포지션이 열려 있어 전략을 재설정할 수 없습니다.\n"
                "포지션 청산 후 재시도하세요.")
            return
        _k_err = self._k_invalid(sort_mode)
        if _k_err:
            from tkinter import messagebox as _mb
            _mb.showwarning("Stoch RSI 설정 확인", _k_err + "\n\n스크롤바 값을 조정한 뒤 다시 확정해 주세요.")
            return
        funds, lev, sl, trail = self._current_params()
        prohibited = {k: v.get() for k, v in self._prohibited_vars.items()}
        _saved       = StrategyLoader.load(sort_mode) if StrategyLoader is not None else None
        _m4_rsi_vm   = _saved.m4_rsi_vol_mult if _saved is not None else 1.5
        self._applied_params = {"funds": funds, "leverage": lev,
                                "sl": sl, "trail": trail,
                                "use_macro": self._use_macro_var.get(),
                                "prohibited": prohibited,
                                "m4_rsi_vol_mult": _m4_rsi_vm,
                                **self._k_params(sort_mode)}
        self._applied_sort_mode = sort_mode
        self._strategy_ready = True
        self._strategy_msg.configure(
            text=f"  ✓ 전략설정완료   {sort_mode}   M4  ", fg=POSITIVE)
        if not self._trading_active:   # 일시정지 중 확정 → [거래 재실행] 때 적용 (헤더 버튼은 그대로)
            self._trade_btn.configure(
                state="normal", cursor="hand2",
                bg="#0A2A12", fg=POSITIVE,
                activebackground="#0A3A18", activeforeground=POSITIVE)
        self._funds_lev_btn.configure(
            text=f"  ✓  Funds {funds}%   |   {lev}x  ",
            bg="#0D2A1A", fg=POSITIVE,
            activebackground="#0A3A18", activeforeground=POSITIVE)
        self._sl_trail_btn.configure(
            text=f"  ✓  SL {sl:.1f}%   |   Trail {trail:.1f}%  ",
            bg="#0D2A1A", fg=POSITIVE,
            activebackground="#0A3A18", activeforeground=POSITIVE)

        # ── TradingEngine 파라미터 반영 ───────────────────────────
        # sort_mode: 전략 창에서 사용자가 선택한 Sort by 모드 (람다로 전달)
        if self._engine is not None and StrategyLoader is not None:
            try:
                params = StrategyLoader.save_from_applied(
                    self._applied_params, sort_mode)
                sym = self._shared_sym.get()
                if sym:
                    self._engine.configure(params, sym)
            except Exception as e:
                from tkinter import messagebox as _mb
                _mb.showerror(
                    "전략 적용 오류",
                    f"엔진 설정 중 오류가 발생했습니다:\n{e}\n\n전략을 다시 설정해 주세요.")
                self._strategy_ready = False
                self._strategy_msg.configure(
                    text="  — 설정 오류, 재설정 필요 —  ", fg=NEGATIVE)
                self._trade_btn.configure(
                    state="disabled",
                    bg="#252525", fg="#888888",
                    activebackground="#303030", activeforeground=DARK_TEXT,
                    cursor="arrow")
                return

        self._update_param_info_lbl()
        self._trade_popup_refresh()

    # ══════════════════════════════════════════════════════════════
    # 헤더 버튼 팝업 — Designated Funds & Applied Leverage
    # ══════════════════════════════════════════════════════════════
    # ══════════════════════════════════════════════════════════════
    # 3단 — 엔진 패널 (Long | Short)
    # ══════════════════════════════════════════════════════════════
    def _build_engine_panels(self) -> None:
        """하단 본문 — 1열 전략 설정·백테스팅 | 2열 중앙 컨트롤 (2027-01-01 재배치 2안, 롱·숏 패널은 거래 팝업으로)."""
        ef = tk.Frame(self, bg=DARK_BG)
        ef.pack(fill="both", expand=True)

        # place 로 1열 = (전체 - 중앙고정폭 - 구분선) 을 직접 계산해 중앙 컨트롤 폭을 항상 고정한다.
        CENTER_W = 360
        DIV_W    = 2

        self._strat_host = tk.Frame(ef, bg=DARK_BG)
        div_c            = tk.Frame(ef, bg="#333333")
        self._center_f   = tk.Frame(ef, bg=DARK_BG)

        def _layout_engine_panels(event=None) -> None:
            W = ef.winfo_width()
            H = ef.winfo_height()
            if W < 80 or H < 10:
                return
            left_w = max(0, W - CENTER_W - DIV_W)
            self._strat_host.place(x=0, y=0, width=left_w, height=H)
            div_c.place(x=left_w, y=0, width=DIV_W, height=H)
            self._center_f.place(x=left_w + DIV_W, y=0, width=CENTER_W, height=H)
        ef.bind("<Configure>", _layout_engine_panels)

        self._build_center_panel(self._center_f)
        self._show_strategy_panel("")

    def on_app_start(self) -> None:
        """헤더 [START] 버튼 클릭 시 — 대기 모드 진입."""
        self._app_started = True
        if self._pos_ind and not self._shared_sym.get():
            self._pos_ind["lbl"].configure(
                text="코인 심볼 및 전략을 선택하세요!", fg=YELLOW)

    def on_app_stop(self) -> None:
        """헤더 [STOP] — 대기 모드 해제. 거래 세션 중(가동·일시정지)이면 [거래 정지]와 같게
        엔진 정지 → 거래 팝업 닫기 → 심볼 클리어 (포지션 청산은 main.on_stop이 먼저 _run_force_close로 마침)."""
        self._app_started = False
        if self._trading_active:
            self._end_session()
        self._update_engine_panels()
        if not self._shared_sym.get():
            self._update_position_indicator(None)

    def force_close_all_positions(self) -> None:
        """헤더 [forced liquidation] — 거래 팝업 [포지션 정리]와 같게: 청산 → 일시정지 (팝업·심볼 유지).
        일시정지 중·청산 진행 중·거래 세션이 아니면 아무것도 하지 않음."""
        if self._engine is None:
            return
        self._close_positions_and_pause()

    def _on_force_close_done(self, results: dict) -> None:
        """강제 청산 결과 UI 반영 (메인 스레드 전용) — 거래 팝업 롱·숏 상자와 중앙 라벨."""
        for side, panel in (("long", self._long_panel), ("short", self._short_panel)):
            if not panel:
                continue
            res = results.get(side, "없음")
            if res == "없음":
                continue
            try:
                if res == "성공":
                    panel["status_lbl"].configure(
                        text="🔴  강제 청산 완료  |  포지션 없음", fg=YELLOW)
                    panel["pred_lbl"].configure(
                        text="강제 청산 완료\n신규 신호 대기 중", fg=YELLOW)
                else:
                    panel["status_lbl"].configure(
                        text="⚠  강제 청산 실패  —  수동 확인 필요", fg=NEGATIVE)
                    panel["pred_lbl"].configure(
                        text="강제 청산 실패\n재시도 필요", fg=NEGATIVE)
            except tk.TclError:
                pass
        if self._last_sig_lbl is not None:
            long_r  = results.get("long",  "없음")
            short_r = results.get("short", "없음")
            any_success = (long_r == "성공" or short_r == "성공")
            any_fail    = (long_r == "실패" or short_r == "실패")
            try:
                if any_success and not any_fail:
                    self._last_sig_lbl.configure(
                        text="🔴  강제 청산 완료", fg=YELLOW)
                elif any_fail:
                    self._last_sig_lbl.configure(
                        text="⚠  강제 청산 실패  —  수동 확인 필요", fg=NEGATIVE)
            except tk.TclError:
                pass
        if self._close_failed(results):
            self._trade_popup_warn("⚠  강제 청산 실패 — 수동 확인 필요 (엔진은 계속 가동 중)")

    def force_stop_with_liquidation(
        self,
        on_success: "callable",
        on_fail:    "callable",
    ) -> None:
        """[STOP] 버튼 전용 — 포지션 강제 청산 후 성공 시 on_success(), 실패 시 on_fail(results).
        팝업에서 청산이 진행 중이면 새 주문 없이 그 결과로 이어감 (_run_force_close)."""
        if self._engine is None:
            on_success()
            return
        self._run_force_close(lambda r: on_fail(r) if self._close_failed(r) else on_success())

    # ──────────────────────────────────────────────────────────────
    # [C] 거래 내역 파일 영속화 (보완 2)
    # ──────────────────────────────────────────────────────────────
    def _load_trade_history(self) -> None:
        """앱 시작 시 trade_history.json에서 이전 거래 내역을 복원."""
        try:
            if _TRADE_HISTORY_PATH.exists():
                data = json.loads(
                    _TRADE_HISTORY_PATH.read_text(encoding="utf-8")
                )
                raw_long  = data.get("long",  [])
                raw_short = data.get("short", [])
                self._long_trade_history  = _dedup_hist(raw_long)
                self._short_trade_history = _dedup_hist(raw_short)
                if (len(self._long_trade_history) != len(raw_long) or
                        len(self._short_trade_history) != len(raw_short)):
                    self._save_trade_history()
        except Exception:
            pass
        for rec in self._long_trade_history:
            self._recorded_trades.add(("long",  rec.get("entry_time", 0.0), rec.get("exit_time", 0.0)))
        for rec in self._short_trade_history:
            self._recorded_trades.add(("short", rec.get("entry_time", 0.0), rec.get("exit_time", 0.0)))

    def _save_trade_history(self) -> None:
        """거래 완료 직후 trade_history.json에 전체 내역을 저장."""
        try:
            data = {
                "long":  self._long_trade_history,
                "short": self._short_trade_history,
            }
            _TRADE_HISTORY_PATH.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            import logging as _log
            _log.getLogger(__name__).error(
                "거래 내역 저장 실패 — %s: %s", _TRADE_HISTORY_PATH.name, e)

    # ──────────────────────────────────────────────────────────────
    def _record_trade(
        self, side: str, symbol: str,
        entry: float, exit_p: float,
        pnl_pct: float, pnl_usdt: float,
        reason: str, phase: int, partial_closed: bool,
        entry_time: float, exit_time: float,
        signal_mark: float, entry_slip_pct: float | None,
        exit_trigger_price: float, exit_slip_pct: float | None,
    ) -> None:
        """청산 완료 시 거래 내역 리스트에 추가하고 거래 내역 뷰를 갱신.
        슬리피지 %: + = 불리, None = 기준가 미상(재시작 복구·외부 청산 등)."""
        record = {
            "symbol":             symbol,
            "entry":              entry,
            "exit":               exit_p,
            "pnl_pct":            pnl_pct,
            "pnl_usdt":           pnl_usdt,
            "reason":             reason,
            "phase":              phase,
            "partial_closed":     partial_closed,
            "entry_time":         entry_time,
            "exit_time":          exit_time,
            "signal_mark":        signal_mark,
            "entry_slip_pct":     entry_slip_pct,
            "exit_trigger_price": exit_trigger_price,
            "exit_slip_pct":      exit_slip_pct,
        }
        if side == "long":
            self._long_trade_history.insert(0, record)
        else:
            self._short_trade_history.insert(0, record)
        self._save_trade_history()  # [C] 파일에 즉시 저장 (보완 2)
        self._trade_popup_hist_redraw()   # 거래 팝업 [거래 내역] 탭 (열려 있을 때만)

    # ══════════════════════════════════════════════════════════════
    # 1초 P&L 폴링 루프 — 하단 푸터 + 모니터링 진행 바 갱신
    # ══════════════════════════════════════════════════════════════
    def _poll_pnl(self) -> None:
        """1초 주기 P&L 갱신 루프 — 엔진 포지션 상태만 읽어 4개 위젯 갱신."""
        if not self._pnl_running:
            return
        try:
            _state    = self._engine.get_state() if self._engine else None
            long_pos  = _state.long_pos  if _state else None
            short_pos = _state.short_pos if _state else None

            for side, panel, pos in (
                ("long",  self._long_panel,  long_pos),
                ("short", self._short_panel, short_pos),
            ):
                if not panel:
                    continue
                # 포지션 보유 중이면 실제 값, 아니면 0
                try:
                    if pos is not None and pos.state == PositionState.OPEN:
                        pnl   = pos.pnl_pct
                        usdt  = pos.pnl_usdt
                    else:
                        pnl, usdt = 0.0, 0.0
                except Exception:
                    pnl, usdt = 0.0, 0.0

                pnl_col = (POSITIVE if pnl > 0 else
                           NEGATIVE if pnl < 0 else DIM_TEXT)

                # ① 모니터링 영역 P&L% 텍스트
                txt_lbl = panel.get("pnl_text_lbl")
                if txt_lbl:
                    sign = "+" if pnl > 0 else ""
                    txt_lbl.configure(
                        text=f"{sign}{pnl:.1f}%", fg=pnl_col)

                # ② 모니터링 영역 P&L 진행 바
                bar_cv = panel.get("pnl_bar_cv")
                if bar_cv:
                    ratio = min(abs(pnl) / 10.0, 1.0)
                    bar_cv.delete("all")
                    w = bar_cv.winfo_width()
                    if w >= 4:
                        bar_cv.create_rectangle(
                            0, 2, w, 8, fill="#2A2A2A", outline="")
                        if ratio > 0:
                            bar_cv.create_rectangle(
                                0, 2, int(w * ratio), 8,
                                fill=pnl_col, outline="")

                # ③ 하단 푸터 제목 라벨 — 포지션 보유 시 활성화 색상
                title_col = (DARK_TEXT
                             if pos is not None and pos.state == PositionState.OPEN
                             else DIM_TEXT)
                gain_title = panel.get("foot_gain_title_lbl")
                if gain_title:
                    gain_title.configure(fg=title_col)
                pnl_title = panel.get("foot_pnl_title_lbl")
                if pnl_title:
                    pnl_title.configure(fg=title_col)

                # ④ 하단 푸터 Total Slot Gain / Loss (USDT)
                usdt_lbl = panel.get("foot_usdt_lbl")
                if usdt_lbl:
                    sign = "+" if usdt > 0 else ""
                    usdt_lbl.configure(
                        text=f"{sign}{usdt:.3f}   USDT", fg=pnl_col)

                # ⑤ 하단 푸터 P & L (%)
                pnl_lbl = panel.get("foot_pnl_lbl")
                if pnl_lbl:
                    sign = "+" if pnl > 0 else ""
                    pnl_lbl.configure(
                        text=f"{sign}{pnl:.2f}%", fg=pnl_col)

            # ── 포지션 OPEN → 청산 완료 전환 감지 → 잔고 1회 재조회 ──
            cur_long_open  = (long_pos  is not None
                              and long_pos.state  == PositionState.OPEN)
            cur_short_open = (short_pos is not None
                              and short_pos.state == PositionState.OPEN)
            if ((self._prev_long_open  and not cur_long_open) or
                    (self._prev_short_open and not cur_short_open)):
                self._refresh_ui_balance_bg()
            self._prev_long_open  = cur_long_open
            self._prev_short_open = cur_short_open

        except tk.TclError:
            self._pnl_running = False
            return
        except Exception:
            pass
        try:
            self.after(1000, self._poll_pnl)
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════════
    # 롱/숏 엔진 패널 실시간 갱신
    # ══════════════════════════════════════════════════════════════
    def _update_engine_panels(self) -> None:
        """거래 활성화 상태·방향에 따라 롱/숏 패널 갱신."""
        sym = self._shared_sym.get()
        ind = get_ind(sym) if sym else {}

        _state    = self._engine.get_state() if self._engine else None
        err_msg   = (_state.error_msg        or "") if _state else ""
        blk_long  = (_state.last_blocked_long  or "") if _state else ""
        blk_short = (_state.last_blocked_short or "") if _state else ""

        if not self._trading_active or self._paused or not sym:
            trading_on = False
            direction  = None
        else:
            trading_on = True
            use_macro  = (self._applied_params or {}).get("use_macro", True)
            if use_macro:
                score     = self._calc_macro_score(ind)
                direction = ("long"  if score >= 1 else
                             "short" if score <= -1 else None)
            else:
                direction = None

        for side, panel in (("long", self._long_panel), ("short", self._short_panel)):
            if not panel:
                continue
            pos = None
            if _state is not None:
                pos = _state.long_pos if side == "long" else _state.short_pos
            try:
                blk = blk_long if side == "long" else blk_short
                self._refresh_engine_panel(panel, side, trading_on, direction, ind, pos, err_msg, blk)
            except tk.TclError:
                pass

    def _refresh_engine_panel(self, panel: dict, side: str,
                              trading_on: bool, direction: str | None,
                              ind: dict,
                              pos=None, err: str = "", blk: str = "") -> None:
        """개별 엔진 패널 위젯 갱신."""
        tf1    = ind.get("tf1", {})
        k1, d1 = tf1.get("k", 50.0), tf1.get("d", 50.0)
        _tf5m  = ind.get("tf5",  {}) if ind else {}
        _tf15m = ind.get("tf15", {}) if ind else {}
        _k5m   = float(_tf5m.get("k",  50.0));  _d5m  = float(_tf5m.get("d",  50.0))
        _k15m  = float(_tf15m.get("k", 50.0));  _d15m = float(_tf15m.get("d", 50.0))
        _g2_ok = ((_k15m > _d15m and (_k15m - _d15m) >= 2.0) if side == "long"
                  else (_k15m < _d15m and (_d15m - _k15m) >= 2.0))

        # ── 포지션 상태 파악 ──────────────────────────────────────
        try:
            pos_state = pos.state if pos is not None else None
        except Exception:
            pos_state = None

        pos_open = (pos_state == PositionState.OPEN)
        cached   = self._exit_cache.get(side)
        pos_closed = (cached is not None and time.time() < cached.get("until", 0))

        # ── ① 포지션 OPEN: 실데이터 기반 우선 표시 ──────────────
        if trading_on and pos_open:
            try:
                entry = pos.entry_price
                sl    = pos.current_sl
                phase = pos.phase
                pc    = pos.partial_closed
                qty   = pos.quantity
                et    = getattr(pos, "entry_time", 0.0)
            except Exception:
                entry, sl, phase, pc, qty, et = 0.0, 0.0, 1, False, 0.0, 0.0

            elapsed_s = max(0, int(time.time() - et)) if et > 0 else 0
            if elapsed_s < 60:
                elapsed = f"{elapsed_s}s"
            elif elapsed_s < 3600:
                elapsed = f"{elapsed_s // 60}m {elapsed_s % 60}s"
            else:
                elapsed = f"{elapsed_s // 3600}h {(elapsed_s % 3600) // 60}m"

            if phase == 1:
                phase_txt = "Phase1  초기 SL"
            elif phase == 2:
                phase_txt = "Phase2  BEP 이동 완료"
            elif phase == 3 and not pc:
                phase_txt = "Phase3  트레일링  50% 익절 진행"
            else:
                phase_txt = "Phase3  트레일링  50% 익절 완료"

            _hbg, _tfg = panel["hdr_bg"], panel["hdr_fg"]
            if side == "long":
                _st  = "🟢  롱 포지션 보유 중";  _sc = POSITIVE
                _sl  = (f"📈  진입가 {self._tp_px(entry)}  |  SL {self._tp_px(sl)}\n수량 {qty:g}  |  {phase_txt}"
                        if entry > 0 else "📈  롱 포지션 보유 중")
                _slc = POSITIVE
            else:
                _st  = "🔴  숏 포지션 보유 중";  _sc = NEGATIVE
                _sl  = (f"📉  진입가 {self._tp_px(entry)}  |  SL {self._tp_px(sl)}\n수량 {qty:g}  |  {phase_txt}"
                        if entry > 0 else "📉  숏 포지션 보유 중")
                _slc = NEGATIVE
            _dot = "●";  _dc = POSITIVE if side == "long" else NEGATIVE
            _pt  = f"{phase_txt}\n보유 {elapsed}"
            _pc  = POSITIVE if side == "long" else NEGATIVE

        # ── ② 포지션 CLOSED 30초 오버레이: 청산 결과 표시 ────────
        elif trading_on and pos_closed:
            ep      = cached.get("exit",   0.0)
            pnl     = cached.get("pnl",    0.0)
            reason  = cached.get("reason", "청산")
            pnl_col = POSITIVE if pnl > 0 else (NEGATIVE if pnl < 0 else DIM_TEXT)

            _hbg, _tfg = DARK_HEADER, DIM_TEXT
            _st   = "⏸  청산 완료  —  신호 대기";  _sc = DIM_TEXT
            _sl   = (f"🔴  {reason}  |  체결가 {self._tp_px(ep)}"
                     if ep > 0 else f"🔴  {reason}")
            _slc  = YELLOW
            _dot  = "○";  _dc = DIM_TEXT
            _pt   = f"{pnl:+.2f}%\n신규 신호 대기 중"
            _pc   = pnl_col

        # ── ③-예외 엔진 정지 + 포지션 OPEN (청산 처리 중 또는 엣지케이스) ──
        elif not trading_on and pos_open:
            try:
                entry = pos.entry_price
                sl    = pos.current_sl
                phase = pos.phase
                pc    = pos.partial_closed
            except Exception:
                entry, sl, phase, pc = 0.0, 0.0, 1, False
            if phase == 1:              phase_txt = "Phase1  초기 SL"
            elif phase == 2:            phase_txt = "Phase2  BEP 이동 완료"
            elif phase == 3 and not pc: phase_txt = "Phase3  트레일링  50% 익절 진행"
            else:                       phase_txt = "Phase3  트레일링  50% 익절 완료"
            _hbg, _tfg = DARK_HEADER, YELLOW
            if side == "long":
                _st  = "⚠  청산 중  —  롱 포지션 유지 중";  _sc  = YELLOW
                _sl  = (f"📌  진입가 {self._tp_px(entry)}  |  SL {self._tp_px(sl)}  (Binance 보호 중)"
                        if entry > 0 else "📌  롱 포지션 유지 중  (Binance 보호 중)")
                _slc = YELLOW
            else:
                _st  = "⚠  청산 중  —  숏 포지션 유지 중";  _sc  = YELLOW
                _sl  = (f"📌  진입가 {self._tp_px(entry)}  |  SL {self._tp_px(sl)}  (Binance 보호 중)"
                        if entry > 0 else "📌  숏 포지션 유지 중  (Binance 보호 중)")
                _slc = YELLOW
            _dot = "●";  _dc = YELLOW
            _pt  = f"{phase_txt}\n청산 처리 중...";  _pc = YELLOW

        # ── ③ 거래 비활성 ─────────────────────────────────────────
        elif not trading_on:
            _hbg, _tfg = DARK_HEADER, DIM_TEXT
            if self._paused:
                _st  = "⏸  일시정지  —  [거래 재실행] 대기";  _sc  = YELLOW
                _sl  = "엔진 멈춤  |  신규 진입 없음";  _slc = DIM_TEXT
            else:
                _st  = "⏸  비활성  —  대기 중";  _sc  = DIM_TEXT
                _sl  = "M4 진입 신호 대기  |  엔진 비활성";  _slc = DIM_TEXT
            _dot, _dc = "○", DIM_TEXT
            _pt  = ("롱 엔진 대기  —  전략 우선순위 외" if side == "long"
                    else "숏 엔진 대기  —  전략 우선순위 외");  _pc = DIM_TEXT

        # ── ④ IDLE — 4TF 방향 기반 대기 텍스트 ──────────────────
        elif direction == side:
            _hbg, _tfg = panel["hdr_bg"], panel["hdr_fg"]
            _st,  _sc  = panel["engine_state"], panel["state_col"]
            if _g2_ok:
                _sl  = f"Stoch RSI 다이버전스 탐색 중  /  15m K={_k15m:.0f} D={_d15m:.0f}  |  진입 대기"
                _slc = POSITIVE if side == "long" else NEGATIVE
            else:
                _sl  = f"5m 감지 중  /  15m K={_k15m:.0f} D={_d15m:.0f}  |  G2 대기"
                _slc = YELLOW
            _dot = "●";  _dc = POSITIVE if side == "long" else NEGATIVE
            if   blk:      _pt, _pc = blk,                             YELLOW
            elif k1 < 20:  _pt, _pc = "1m 과매도 진입 신호 대기 중", POSITIVE
            elif k1 > 80:  _pt, _pc = "1m 과매수  —  진입 보류",     YELLOW
            else:          _pt, _pc = f"1m K {k1:.0f}  D {d1:.0f}  —  신호 탐색 중", ACCENT_BLUE

        elif direction is not None:
            _hbg, _tfg = DARK_HEADER, DIM_TEXT
            _st  = ("🔒  숏 추세 — 롱 엔진 잠금" if side == "long"
                    else "🔒  롱 추세 — 숏 엔진 잠금");  _sc  = DIM_TEXT
            _sl  = ("반대 추세 감지  —  롱 진입 금지" if side == "long"
                    else "반대 추세 감지  —  숏 진입 금지");  _slc = DIM_TEXT
            _dot, _dc = "○", DIM_TEXT
            _pt  = ("반대 추세 진행 중\n롱 엔진 대기" if side == "long"
                    else "반대 추세 진행 중\n숏 엔진 대기");  _pc = DIM_TEXT

        else:
            _hbg, _tfg = DARK_HEADER, DIM_TEXT
            _st  = "⏸  방향 미확정  —  엔진 대기 중";  _sc  = DIM_TEXT
            _sl  = "15m 추세 미확정  |  진입 신호 대기";  _slc = DIM_TEXT
            _dot, _dc = "○", DIM_TEXT
            _pt, _pc  = (blk, YELLOW) if blk else ("M4 진입 조건 대기 중", DIM_TEXT)

        # ── 에러 오버레이 (포지션 없을 때 항상, 비활성 시 강조 표시) ─
        if err and not pos_open and not pos_closed:
            _sl  = f"⚠  {err[:55]}"
            _slc = NEGATIVE
            if not trading_on:                    # 비활성 + 잔고 에러 강조
                _hbg = "#2A0A0F"
                _tfg = NEGATIVE
                _st  = "⛔  거래 불가  —  자금 부족"
                _sc  = NEGATIVE
                _dot = "○";  _dc = NEGATIVE
                _pt  = "Designated Funds 비율 또는\n잔고를 확인하세요"
                _pc  = DIM_TEXT

        # ── 위젯 적용 ─────────────────────────────────────────────
        hdr = panel["hdr"]
        hdr.configure(bg=_hbg)
        for _ch in hdr.winfo_children():
            try: _ch.configure(bg=_hbg)
            except tk.TclError: pass
        panel["title_lbl"].configure(fg=_tfg)
        panel["state_lbl"].configure(text=_st, fg=_sc)
        panel["status_lbl"].configure(text=_sl, fg=_slc)
        panel["dot_lbl"].configure(text=_dot, fg=_dc)
        panel["pred_lbl"].configure(text=_pt, fg=_pc)

    # ──────────────────────────────────────────────────────────────
    # 청산 감지 → 거래 내역 기록 · 청산 결과 30초 표시
    # ──────────────────────────────────────────────────────────────
    def _track_closed_positions(self) -> None:
        """0.5초 폴링 — 엔진 포지션이 CLOSED로 바뀌면 거래 내역 기록 + 청산 결과 30초 표시 (_exit_cache).
        거래 팝업·차트와 무관하게 동작 (기존: 롱·숏 차트 그리기 안에서만 기록).
        같은 청산(진입·청산 시각)은 한 번만 처리 — 엔진이 다음 설정 전까지 CLOSED를 유지해
        30초가 지나면 청산 표시가 다시 켜지던 문제 수정 (2026-12-30 재현)."""
        if self._engine is None:
            return
        now = time.time()
        _state = self._engine.get_state()
        for side, pos in (("long", _state.long_pos), ("short", _state.short_pos)):
            pos_state = pos.state if pos is not None else None
            if pos_state != PositionState.CLOSED:
                self._exit_cache.pop(side, None)          # OPEN·IDLE·PENDING → 지난 청산 표시 제거
                continue
            et = getattr(pos, "entry_time", 0.0)
            xt = getattr(pos, "exit_time",  0.0)
            cached = self._exit_cache.get(side)
            if cached is not None and cached.get("key") == (et, xt):
                continue                                  # 이미 처리한 청산 (30초 지나도 다시 켜지 않음)
            ep = pos.exit_price if pos.exit_price > 0 else 0.0
            if ep <= 0:
                continue
            self._exit_cache[side] = {
                "key":    (et, xt),
                "entry":  pos.entry_price,
                "exit":   ep,
                "pnl":    pos.pnl_pct,
                "reason": pos.exit_reason or "",
                "until":  now + 30.0,
            }
            _rec_key = (side, et, xt)
            if _rec_key not in self._recorded_trades:
                self._recorded_trades.add(_rec_key)
                self._record_trade(
                    side, pos.symbol or self._shared_sym.get(),
                    pos.entry_price, ep,
                    pos.pnl_pct, pos.pnl_usdt,
                    pos.exit_reason or "", getattr(pos, "phase", 1), getattr(pos, "partial_closed", False),
                    et, xt,
                    getattr(pos, "signal_mark", 0.0), getattr(pos, "entry_slip_pct", None),
                    getattr(pos, "exit_trigger_price", 0.0), getattr(pos, "exit_slip_pct", None))


# ── Entry ─────────────────────────────────────────────────────────
if __name__ == "__main__":
    _root = tk.Tk()
    _root.withdraw()
    app = BottomModuleMockup(_root)
    app.mainloop()
