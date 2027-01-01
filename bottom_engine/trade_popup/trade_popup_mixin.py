"""
bottom_engine/trade_popup/trade_popup_mixin.py
거래 팝업 — [거래 활성화] 때 열리는 롱·숏 통합 실시간 거래 창 (2027-01-01 하단 재배치 2안)

탭: [📈 실시간 차트] (1·3·5·15분, 진행 중 봉 실시간, 진입 ▲▼·청산 ● 표시와 시각, 진입가·SL 가격선)
    [📋 거래 내역] (롱·숏 합친 최신순 + 방향 칸)
버튼: [포지션 정리] 청산 → 일시정지 · [거래 재실행] 일시정지 → 재가동 · [거래 정지] 청산 → 정지 → 창 닫기·심볼 클리어
창 ✕·Alt+F4는 동작하지 않음 — [거래 정지]로만 닫힘. 동작(엔진·세션)은 bottom_panel이 담당, 여기는 화면만.
"""
from __future__ import annotations

import datetime as _dt
import math
import time
import tkinter as tk

from core.config import (
    DARK_BG, DARK_PANEL, DARK_HEADER, DARK_ROW_ODD, DARK_ROW_EVN,
    DARK_TEXT, DIM_TEXT, ACCENT_BLUE, POSITIVE, NEGATIVE, ORANGE, YELLOW,
    LONG_HDR_BG, SHORT_HDR_BG,
)
from bottom_engine.models import PositionState
from bottom_engine.trade_popup.live_chart_feed import LiveChartFeed, TFS

_SL_COL = "#FF8800"


def _price_decimals(tick: float, price: float) -> int:
    """가격 소수 자릿수 — 거래소 tickSize 우선, 모르면 유효숫자 약 5자리 (최소 2, 최대 8)."""
    if tick > 0:
        s = f"{tick:.10f}".rstrip("0")
        return len(s.split(".")[1]) if "." in s else 0
    if price <= 0:
        return 2
    return max(2, min(8, 4 - int(math.floor(math.log10(price)))))


def _fmt_reason(rec: dict) -> str:
    reason = rec.get("reason", "")
    phase  = rec.get("phase", 1)
    pc     = rec.get("partial_closed", False)
    if reason == "FORCE":
        return f"강제청산(P{phase})"
    if reason == "SL":
        if phase == 1:
            return "Phase1 손절"
        if phase == 2:
            return "Phase2 BEP"
        if phase == 3:
            return "P3+부분익절" if pc else "Phase3 트레일"
    return reason or "청산"


def _disable_close_button(win: tk.Toplevel) -> None:
    """창 제목 표시줄 ✕ 회색 처리 (Windows 시스템 메뉴 SC_CLOSE) — 눌러도 WM_DELETE_WINDOW에서 무시됨."""
    import ctypes
    if not hasattr(ctypes, "windll"):
        return
    hwnd = int(win.wm_frame(), 16)
    hmenu = ctypes.windll.user32.GetSystemMenu(hwnd, False)
    if hmenu:
        ctypes.windll.user32.EnableMenuItem(hmenu, 0xF060, 0x0 | 0x1)   # SC_CLOSE, MF_BYCOMMAND | MF_GRAYED


class TradePopupMixin:
    _trade_popup: "tk.Toplevel | None" = None

    # ══════════════════════════════════════════════════════════════
    # 열기 · 닫기
    # ══════════════════════════════════════════════════════════════
    def _open_trade_popup(self) -> None:
        if self._trade_popup is not None:
            self._trade_popup.deiconify()
            self._trade_popup.lift()
            return
        sym = self._shared_sym.get()
        win = tk.Toplevel(self)
        win.title(f"⚡  {sym}  —  실시간 거래  (M4 · {self._applied_sort_mode})")
        win.configure(bg=DARK_BG)
        win.geometry("1180x640")
        win.minsize(980, 540)
        win.transient(self.winfo_toplevel())                 # 메인 창 위에 붙음 (메인 창은 계속 사용 가능)
        win.protocol("WM_DELETE_WINDOW", lambda: None)      # ✕·Alt+F4 무시 — [거래 정지]로만 닫힘
        win.after(60, lambda: _disable_close_button(win))
        self._trade_popup = win
        self._tp: dict = {"sym": sym, "tf": "5m", "view": "chart"}

        # ── 상단 상태 줄 ──────────────────────────────────────────
        top = tk.Frame(win, bg=DARK_HEADER, pady=5)
        top.pack(fill="x")
        tk.Label(top, text=f"  {sym}", bg=DARK_HEADER, fg=POSITIVE,
                 font=("Segoe UI", 12, "bold")).pack(side="left")
        self._tp["state_lbl"] = tk.Label(top, text="", bg=DARK_HEADER, fg=POSITIVE,
                                         font=("Segoe UI", 9, "bold"))
        self._tp["state_lbl"].pack(side="left", padx=(14, 0))
        self._tp["feed_lbl"] = tk.Label(top, text="", bg=DARK_HEADER, fg=DIM_TEXT,
                                        font=("Segoe UI", 8))
        self._tp["feed_lbl"].pack(side="right", padx=(0, 12))
        self._tp["param_lbl"] = tk.Label(top, text="", bg=DARK_HEADER, fg="#5577AA",
                                         font=("Consolas", 8))
        self._tp["param_lbl"].pack(side="right", padx=(0, 16))

        # ── 하단 버튼 줄 (먼저 pack → 항상 보임) ────────────────────
        foot = tk.Frame(win, bg=DARK_HEADER, pady=6)
        foot.pack(fill="x", side="bottom")
        tk.Frame(foot, bg="#2A2A2A", height=1).pack(fill="x", side="top")
        btn_row = tk.Frame(foot, bg=DARK_HEADER)
        btn_row.pack(pady=(6, 0))
        _bk = dict(font=("Segoe UI", 9, "bold"), relief="flat", padx=16, pady=5, cursor="hand2")
        self._tp["close_btn"] = tk.Button(
            btn_row, text="  🧹  포지션 정리  ", bg="#2A1A00", fg=YELLOW,
            activebackground="#3A2400", activeforeground=YELLOW,
            command=self._close_positions_and_pause, **_bk)
        self._tp["close_btn"].pack(side="left", padx=8)
        self._tp["resume_btn"] = tk.Button(
            btn_row, text="  ▶  거래 재실행  ", bg="#0A2A12", fg=POSITIVE,
            activebackground="#0A3A18", activeforeground=POSITIVE,
            command=self._resume_trading, **_bk)
        self._tp["resume_btn"].pack(side="left", padx=8)
        self._tp["stop_btn"] = tk.Button(
            btn_row, text="  ⛔  거래 정지  ", bg="#2A0A0F", fg=NEGATIVE,
            activebackground="#3A0A14", activeforeground=NEGATIVE,
            command=self._stop_trading, **_bk)
        self._tp["stop_btn"].pack(side="left", padx=8)
        self._tp["msg_lbl"] = tk.Label(foot, text="", bg=DARK_HEADER, fg=DIM_TEXT,
                                       font=("Segoe UI", 8), anchor="center")
        self._tp["msg_lbl"].pack(fill="x", pady=(4, 0))

        # ── 탭 바 ────────────────────────────────────────────────
        tab_bar = tk.Frame(win, bg=DARK_HEADER)
        tab_bar.pack(fill="x")
        self._tp["tab_chart"] = tk.Button(tab_bar, text="  📈  실시간 차트  ", relief="flat",
                                          padx=10, pady=4, cursor="hand2",
                                          command=lambda: self._tp_show("chart"))
        self._tp["tab_chart"].pack(side="left")
        tk.Frame(tab_bar, bg="#333333", width=1).pack(side="left", fill="y", pady=4)
        self._tp["tab_hist"] = tk.Button(tab_bar, text="  📋  거래 내역  ", relief="flat",
                                         padx=10, pady=4, cursor="hand2",
                                         command=lambda: self._tp_show("hist"))
        self._tp["tab_hist"].pack(side="left")

        body = tk.Frame(win, bg=DARK_BG)
        body.pack(fill="both", expand=True)
        self._tp["chart_f"] = tk.Frame(body, bg=DARK_BG)
        self._tp["hist_f"]  = tk.Frame(body, bg=DARK_BG)
        self._build_tp_chart(self._tp["chart_f"])
        self._build_tp_hist(self._tp["hist_f"])
        self._tp_show("chart")

        # ── 실시간 봉 (하단 전용 WebSocket) ───────────────────────
        _cl = getattr(self._engine, "_client", None) if self._engine is not None else None
        feed = LiveChartFeed(sym, tick_size_fn=(_cl.get_price_precision if _cl is not None else None))
        feed.start()
        self._tp["feed"] = feed
        win.bind("<Destroy>", lambda e: self._on_trade_popup_destroyed() if e.widget is win else None)
        self._trade_popup_refresh()
        self._update_trade_chart()

    def _close_trade_popup(self) -> None:
        win = self._trade_popup
        if win is not None:
            win.destroy()          # <Destroy> → _on_trade_popup_destroyed

    def _on_trade_popup_destroyed(self) -> None:
        """팝업이 닫힐 때(거래 정지·앱 종료) — 하단 전용 WebSocket 닫기, 패널 참조 해제."""
        feed = self._tp.get("feed") if getattr(self, "_tp", None) else None
        if feed is not None:
            feed.stop()
        self._trade_popup = None
        self._tp = {}
        self._long_panel = {}
        self._short_panel = {}

    def _tp_show(self, view: str) -> None:
        self._tp["view"] = view
        sel = {"bg": DARK_PANEL, "fg": ACCENT_BLUE, "activebackground": DARK_PANEL,
               "activeforeground": ACCENT_BLUE, "font": ("Segoe UI", 9, "bold")}
        uns = {"bg": DARK_HEADER, "fg": DIM_TEXT, "activebackground": "#303030",
               "activeforeground": DARK_TEXT, "font": ("Segoe UI", 9)}
        self._tp["tab_chart"].configure(**(sel if view == "chart" else uns))
        self._tp["tab_hist"].configure(**(sel if view == "hist" else uns))
        if view == "chart":
            self._tp["hist_f"].pack_forget()
            self._tp["chart_f"].pack(fill="both", expand=True)
            self._update_trade_chart()
        else:
            self._tp["chart_f"].pack_forget()
            self._tp["hist_f"].pack(fill="both", expand=True)
            self._trade_popup_hist_redraw()

    # ══════════════════════════════════════════════════════════════
    # 상태 · 버튼
    # ══════════════════════════════════════════════════════════════
    def _trade_popup_refresh(self) -> None:
        """세션 상태(가동·일시정지·청산 중)에 맞춰 상태 줄·버튼 갱신 — 0.5초 폴링과 상태 변경 때 호출."""
        if self._trade_popup is None or not self._tp:
            return
        tp = self._tp
        if self._closing:
            st, sc = "⏳  청산 중...", YELLOW
        elif self._paused:
            st, sc = "⏸  일시정지  —  엔진 멈춤 (전략 변경 가능 · [거래 재실행]으로 재가동)", YELLOW
        else:
            st, sc = "●  가동 중", POSITIVE
        tp["state_lbl"].configure(text=st, fg=sc)
        ap = self._applied_params or {}
        if ap and self._strategy_ready:
            tp["param_lbl"].configure(
                text=(f"[{self._applied_sort_mode}]  Funds {ap.get('funds')}%  ×{ap.get('leverage')}  "
                      f"SL {ap.get('sl', 0):.1f}%  Trail {ap.get('trail', 0):.1f}%"), fg="#5577AA")
        else:
            tp["param_lbl"].configure(text="—  전략 미설정  —", fg=ORANGE)

        def _en(btn, on: bool) -> None:
            btn.configure(state="normal" if on else "disabled", cursor="hand2" if on else "arrow")
        live = self._trading_active and not self._paused
        _en(tp["close_btn"],  live and not self._closing)
        _en(tp["resume_btn"], self._trading_active and self._paused and not self._closing)
        _en(tp["stop_btn"],   self._trading_active and not self._closing)

        feed = tp.get("feed")
        if feed is not None:
            if feed.status() == "live":
                tp["feed_lbl"].configure(text="🟢  실시간 수신 중", fg=POSITIVE)
            else:
                tp["feed_lbl"].configure(text="⚪  실시간 연결 대기", fg=DIM_TEXT)

        # 엔진 메시지 — 오류 > 진입 차단 사유(블랙리스트 등) > 최근 신호
        msg, mc = "", DIM_TEXT
        if self._engine is not None:
            es = self._engine.get_state()
            if es.error_msg:
                msg, mc = f"⚠  {es.error_msg}", NEGATIVE
            elif self._paused:
                msg, mc = "일시정지 중  —  1열에서 전략을 다시 확정하면 [거래 재실행] 때 새 전략으로 가동합니다", DIM_TEXT
            elif es.last_blocked_reason:
                msg, mc = f"📵  진입 차단  —  {es.last_blocked_reason}", ORANGE
            elif es.last_signal:
                msg, mc = f"🔔  {es.last_signal}", DIM_TEXT
        if tp.get("warn") and time.time() < tp.get("warn_until", 0.0):
            msg, mc = tp["warn"], NEGATIVE
        tp["msg_lbl"].configure(text=msg, fg=mc)

    def _trade_popup_warn(self, text: str) -> None:
        """팝업 아래 줄 경고 (20초 유지)."""
        if self._trade_popup is None or not self._tp:
            return
        self._tp["warn"] = text
        self._tp["warn_until"] = time.time() + 20.0
        self._trade_popup_refresh()

    # ══════════════════════════════════════════════════════════════
    # [📈 실시간 차트] 탭
    # ══════════════════════════════════════════════════════════════
    def _build_tp_chart(self, parent: tk.Frame) -> None:
        side_w = 300
        right = tk.Frame(parent, bg=DARK_PANEL, width=side_w)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        tk.Frame(parent, bg="#2A2A2A", width=2).pack(side="right", fill="y")
        left = tk.Frame(parent, bg="#0D0D0D")
        left.pack(side="left", fill="both", expand=True)

        tf_row = tk.Frame(left, bg=DARK_HEADER)
        tf_row.pack(fill="x")
        tk.Label(tf_row, text="  봉", bg=DARK_HEADER, fg=DIM_TEXT,
                 font=("Segoe UI", 8, "bold")).pack(side="left", padx=(4, 6))
        self._tp["tf_btns"] = {}
        for tf in TFS:
            b = tk.Button(tf_row, text=f" {tf} ", relief="flat", padx=6, pady=2, cursor="hand2",
                          font=("Segoe UI", 8, "bold"), command=lambda t=tf: self._tp_set_tf(t))
            b.pack(side="left", padx=1, pady=2)
            self._tp["tf_btns"][tf] = b
        tk.Label(tf_row, text="▲ 롱 진입   ▼ 숏 진입   ● 청산   ─ 진입가   ┄ SL",
                 bg=DARK_HEADER, fg=DIM_TEXT, font=("Segoe UI", 8)).pack(side="right", padx=10)
        cv = tk.Canvas(left, bg="#0D0D0D", highlightthickness=0)
        cv.pack(fill="both", expand=True)
        cv.bind("<Configure>", lambda e: self._update_trade_chart())
        self._tp["cv"] = cv
        self._tp_set_tf(self._tp["tf"])

        for side in ("long", "short"):
            self._build_tp_side(right, side)

    def _tp_set_tf(self, tf: str) -> None:
        self._tp["tf"] = tf
        for t, b in self._tp["tf_btns"].items():
            on = (t == tf)
            b.configure(bg="#1E2A3A" if on else DARK_PANEL, fg=ACCENT_BLUE if on else DIM_TEXT,
                        activebackground="#25354A", activeforeground=ACCENT_BLUE)
        if "cv" in self._tp:
            self._update_trade_chart()

    def _build_tp_side(self, parent: tk.Frame, side: str) -> None:
        """롱·숏 상태 상자 — 키 이름은 _refresh_engine_panel·_poll_pnl·_on_force_close_done이 쓰는 그대로."""
        is_long = (side == "long")
        title = "Long  Position" if is_long else "Short  Position"
        hdr_bg, hdr_fg = (LONG_HDR_BG, POSITIVE) if is_long else (SHORT_HDR_BG, NEGATIVE)
        box = tk.Frame(parent, bg=DARK_PANEL)
        box.pack(fill="both", expand=True)
        hdr = tk.Frame(box, bg=DARK_HEADER, pady=4)
        hdr.pack(fill="x")
        title_lbl = tk.Label(hdr, text=f"  {title}", bg=DARK_HEADER, fg=DIM_TEXT,
                             font=("Segoe UI", 9, "bold"))
        title_lbl.pack(side="left", padx=(4, 0))
        dot_lbl = tk.Label(hdr, text="○", bg=DARK_HEADER, fg=DIM_TEXT, font=("Segoe UI", 8))
        dot_lbl.pack(side="right", padx=(0, 8))
        state_lbl = tk.Label(box, text="⏸  비활성  —  대기 중", bg=DARK_PANEL, fg=DIM_TEXT,
                             font=("Segoe UI", 8, "bold"), anchor="w")
        state_lbl.pack(fill="x", padx=8, pady=(4, 0))
        status_lbl = tk.Label(box, text="", bg=DARK_PANEL, fg=DIM_TEXT, font=("Segoe UI", 8),
                              anchor="w", justify="left", wraplength=280)
        status_lbl.pack(fill="x", padx=8, pady=(2, 0))
        pnl_row = tk.Frame(box, bg=DARK_PANEL)
        pnl_row.pack(fill="x", padx=8, pady=(4, 0))
        pnl_text_lbl = tk.Label(pnl_row, text="0.0%", bg=DARK_PANEL, fg=DIM_TEXT,
                                font=("Consolas", 8, "bold"), width=7, anchor="w")
        pnl_text_lbl.pack(side="left")
        pnl_cv = tk.Canvas(pnl_row, bg="#1A1A1A", width=1, height=10, highlightthickness=0)
        pnl_cv.pack(side="left", fill="x", expand=True)
        pred_lbl = tk.Label(box, text="", bg="#111111", fg=DIM_TEXT, font=("Segoe UI", 8, "bold"),
                            wraplength=280, justify="center")
        pred_lbl.pack(fill="both", expand=True, pady=(4, 0))
        foot = tk.Frame(box, bg=DARK_HEADER, pady=3)
        foot.pack(fill="x")
        lf = tk.Frame(foot, bg=DARK_HEADER); lf.pack(side="left", fill="x", expand=True)
        gain_t = tk.Label(lf, text="Total Slot Gain / Loss", bg=DARK_HEADER, fg=DIM_TEXT,
                          font=("Segoe UI", 7, "bold")); gain_t.pack()
        usdt_l = tk.Label(lf, text="0.000   USDT", bg=DARK_HEADER, fg=DIM_TEXT,
                          font=("Consolas", 9, "bold")); usdt_l.pack()
        rf = tk.Frame(foot, bg=DARK_HEADER); rf.pack(side="left", fill="x", expand=True)
        pnl_t = tk.Label(rf, text="P & L", bg=DARK_HEADER, fg=DIM_TEXT,
                         font=("Segoe UI", 7, "bold")); pnl_t.pack()
        pnl_l = tk.Label(rf, text="0.00%", bg=DARK_HEADER, fg=DIM_TEXT,
                         font=("Consolas", 9, "bold")); pnl_l.pack()
        if is_long:
            tk.Frame(parent, bg="#2A2A2A", height=2).pack(fill="x")
        ref = {
            "hdr": hdr, "title_lbl": title_lbl, "state_lbl": state_lbl, "status_lbl": status_lbl,
            "dot_lbl": dot_lbl, "pred_lbl": pred_lbl,
            "hdr_bg": hdr_bg, "hdr_fg": hdr_fg,
            "engine_state": ("🟢  M4 롱 진입 조건 충족 — 롱 엔진 활성" if is_long
                             else "🔴  M4 숏 진입 조건 충족 — 숏 엔진 활성"),
            "state_col": hdr_fg,
            "pnl_text_lbl": pnl_text_lbl, "pnl_bar_cv": pnl_cv,
            "foot_gain_title_lbl": gain_t, "foot_pnl_title_lbl": pnl_t,
            "foot_usdt_lbl": usdt_l, "foot_pnl_lbl": pnl_l,
        }
        if is_long:
            self._long_panel = ref
        else:
            self._short_panel = ref

    def _tp_px(self, p: float) -> str:
        """팝업 가격 문자열 — 차트 눈금과 같은 자릿수(tickSize 우선)·천 단위 쉼표."""
        tp = getattr(self, "_tp", None)
        feed = tp.get("feed") if tp else None
        tick = feed.tick_size if feed is not None else 0.0
        return f"{p:,.{_price_decimals(tick, p)}f}"

    def _update_trade_chart(self) -> None:
        """거래 팝업 차트 다시 그리기 (0.5초 폴링·봉 단위 변경·창 크기 변경 때)."""
        if self._trade_popup is None or not self._tp or "cv" not in self._tp:
            return
        if self._tp.get("view") != "chart":
            return
        feed = self._tp.get("feed")
        sym, tf = self._tp["sym"], self._tp["tf"]
        bars = feed.bars(tf) if feed is not None else []
        st = self._engine.get_state() if self._engine is not None else None
        opens = []
        if st is not None:
            for side, pos in (("long", st.long_pos), ("short", st.short_pos)):
                if pos is not None and pos.state == PositionState.OPEN and pos.symbol == sym:
                    opens.append((side, pos))
        trades = ([dict(r, side="long") for r in self._long_trade_history if r.get("symbol") == sym]
                  + [dict(r, side="short") for r in self._short_trade_history if r.get("symbol") == sym])
        tick = feed.tick_size if feed is not None else 0.0
        try:
            self._draw_trade_chart(self._tp["cv"], bars, opens, trades, tick, tf)
        except tk.TclError:
            pass

    def _draw_trade_chart(self, cv: tk.Canvas, bars: list, opens: list, trades: list,
                          tick: float, tf: str) -> None:
        cv.delete("all")
        W, H = cv.winfo_width(), cv.winfo_height()
        if W < 60 or H < 60:
            return
        if not bars:
            cv.create_text(W // 2, H // 2, text="봉 불러오는 중...", fill=DIM_TEXT,
                           font=("Segoe UI", 10))
            return
        PAD_L, PAD_R, PAD_T, PAD_B = 6, 78, 22, 20
        n_fit = max(20, int((W - PAD_L - PAD_R) / 8))
        vis = bars[-n_fit:]
        n = len(vis)
        t0, t1 = vis[0]["t"], vis[-1]["T"]
        dec = _price_decimals(tick, vis[-1]["c"])

        def fp(p: float) -> str:
            return f"{p:,.{dec}f}"

        def bar_index(ts_ms: float) -> int:
            for i, b in enumerate(vis):
                if b["t"] <= ts_ms <= b["T"]:
                    return i
            return -1

        # 표시할 표식 (진입 ▲▼ · 청산 ●) — 화면 안의 봉에 있는 것만
        marks = []   # (i, kind, price, side, label)
        for r in trades:
            et, xt = r.get("entry_time", 0.0) * 1000, r.get("exit_time", 0.0) * 1000
            if t0 <= et <= t1:
                i = bar_index(et)
                if i >= 0:
                    marks.append((i, "entry", r["entry"], r["side"],
                                  _dt.datetime.fromtimestamp(et / 1000).strftime("%H:%M")))
            if t0 <= xt <= t1:
                i = bar_index(xt)
                if i >= 0:
                    marks.append((i, "exit", r["exit"], r["side"],
                                  f"{_dt.datetime.fromtimestamp(xt / 1000).strftime('%H:%M')} "
                                  f"{_fmt_reason(r)} {r.get('pnl_pct', 0.0):+.2f}%"))
        for side, pos in opens:
            et = getattr(pos, "entry_time", 0.0) * 1000
            if t0 <= et <= t1:
                i = bar_index(et)
                if i >= 0:
                    marks.append((i, "entry", pos.entry_price, side,
                                  _dt.datetime.fromtimestamp(et / 1000).strftime("%H:%M")))

        # 가격 범위 — 봉 + 보유 포지션 진입가·SL (롱·숏 모두 위·아래 양쪽 확장) + 표식 가격
        lo = min(b["l"] for b in vis)
        hi = max(b["h"] for b in vis)
        for _, pos in opens:
            for p in (pos.entry_price, pos.current_sl):
                if p > 0:
                    lo, hi = min(lo, p), max(hi, p)
        for _, _, p, _, _ in marks:
            lo, hi = min(lo, p), max(hi, p)
        rng = (hi - lo) or (hi * 0.001) or 1.0
        lo -= rng * 0.06
        hi += rng * 0.06
        rng = hi - lo

        def py(p: float) -> float:
            return PAD_T + (1.0 - (p - lo) / rng) * (H - PAD_T - PAD_B)

        bw = (W - PAD_L - PAD_R) / max(n, 1)
        body_w = max(1.0, bw * 0.6)

        def px(i: int) -> float:
            return PAD_L + (i + 0.5) * bw

        # 격자 + 가격 눈금
        for step in range(5):
            y = PAD_T + step * (H - PAD_T - PAD_B) / 4
            cv.create_line(PAD_L, y, W - PAD_R, y, fill="#1A1A1A")
            cv.create_text(W - PAD_R + 4, y, text=fp(hi - step * rng / 4), fill="#6A6A6A",
                           font=("Consolas", 8), anchor="w")
        # 시각 눈금
        step_i = max(1, n // 6)
        for i in range(0, n, step_i):
            cv.create_text(px(i), H - 3, text=_dt.datetime.fromtimestamp(vis[i]["t"] / 1000).strftime("%H:%M"),
                           fill="#6A6A6A", font=("Consolas", 7), anchor="s")

        # 캔들 (진행 중 봉은 점선 테두리)
        for i, b in enumerate(vis):
            x = px(i)
            col = POSITIVE if b["c"] >= b["o"] else NEGATIVE
            cv.create_line(x, py(b["h"]), x, py(b["l"]), fill=col)
            y1, y2 = sorted((py(b["o"]), py(b["c"])))
            if y2 - y1 < 1:
                y2 = y1 + 1
            if b.get("live"):
                cv.create_rectangle(x - body_w / 2, y1, x + body_w / 2, y2, fill=col,
                                    outline="#FFFFFF", dash=(2, 2))
            else:
                cv.create_rectangle(x - body_w / 2, y1, x + body_w / 2, y2, fill=col, outline="")

        # 현재가
        last = vis[-1]
        y_last = py(last["c"])
        lc = POSITIVE if last["c"] >= last["o"] else NEGATIVE
        cv.create_line(PAD_L, y_last, W - PAD_R, y_last, fill="#4A4A4A", dash=(2, 4))
        cv.create_rectangle(W - PAD_R + 1, y_last - 7, W - 1, y_last + 7, fill=lc, outline="")
        cv.create_text(W - PAD_R + 4, y_last, text=fp(last["c"]), fill="#000000",
                       font=("Consolas", 8, "bold"), anchor="w")

        # 보유 포지션 진입가 · SL 가격선
        for side, pos in opens:
            ec = POSITIVE if side == "long" else NEGATIVE
            name = "롱" if side == "long" else "숏"
            ye = py(pos.entry_price)
            cv.create_line(PAD_L, ye, W - PAD_R, ye, fill=ec)
            cv.create_text(PAD_L + 4, ye - 1, text=f"{name} 진입  {fp(pos.entry_price)}", fill=ec,
                           font=("Consolas", 8, "bold"), anchor="sw")
            if pos.current_sl > 0:
                ys = py(pos.current_sl)
                cv.create_line(PAD_L, ys, W - PAD_R, ys, fill=_SL_COL, dash=(4, 3))
                cv.create_text(PAD_L + 4, ys + 1, text=f"{name} SL  {fp(pos.current_sl)}  (P{pos.phase})",
                               fill=_SL_COL, font=("Consolas", 8, "bold"), anchor="nw")

        # 진입 ▲▼ · 청산 ● 표식 + 시각
        for i, kind, p, side, label in marks:
            x = px(i)
            b = vis[i]
            if kind == "entry":
                if side == "long":
                    y = py(b["l"]) + 4
                    cv.create_polygon(x, y, x - 6, y + 10, x + 6, y + 10, fill=POSITIVE, outline="")
                    cv.create_text(x, y + 12, text=label, fill=POSITIVE, font=("Consolas", 7), anchor="n")
                else:
                    y = py(b["h"]) - 4
                    cv.create_polygon(x, y, x - 6, y - 10, x + 6, y - 10, fill=NEGATIVE, outline="")
                    cv.create_text(x, y - 12, text=label, fill=NEGATIVE, font=("Consolas", 7), anchor="s")
            else:
                y = py(p)
                cv.create_oval(x - 4, y - 4, x + 4, y + 4, fill=YELLOW, outline="#000000")
                cv.create_text(x + 7, y, text=label, fill=YELLOW, font=("Consolas", 7), anchor="w")

        cv.create_text(PAD_L + 4, 4, text=f"{self._tp['sym']}  ·  {tf}  ·  {n}봉  ·  점선 테두리 = 진행 중 봉",
                       fill="#6A6A6A", font=("Segoe UI", 8), anchor="nw")

    # ══════════════════════════════════════════════════════════════
    # [📋 거래 내역] 탭 — 롱·숏 합친 최신순 + 방향 칸
    # ══════════════════════════════════════════════════════════════
    _HIST_COLS = [("진입 시각", 12, "center"), ("방향", 5, "center"), ("심볼", 12, "center"),
                  ("진입가", 12, "e"), ("청산가", 12, "e"), ("수익률", 9, "e"), ("수익금", 10, "e"),
                  ("누적손익", 10, "e"), ("보유", 7, "center"), ("청산사유", 0, "w")]

    def _build_tp_hist(self, parent: tk.Frame) -> None:
        top = tk.Frame(parent, bg=DARK_HEADER)
        top.pack(fill="x")
        tk.Button(top, text="초기화", bg=DARK_HEADER, fg="#FF6666",
                  activebackground=DARK_HEADER, activeforeground="#FF4444",
                  bd=0, relief="flat", font=("Segoe UI", 8), cursor="hand2",
                  command=self._tp_clear_history).pack(side="right", padx=(0, 8), pady=3)
        self._tp["hist_sum"] = tk.Label(top, text="— 거래 내역 없음 —", bg=DARK_HEADER, fg=DIM_TEXT,
                                        font=("Consolas", 9), anchor="center")
        self._tp["hist_sum"].pack(side="left", fill="x", expand=True, padx=4, pady=3)
        hdr = tk.Frame(parent, bg="#0F0F1A")
        hdr.pack(fill="x")
        for name, w, anc in self._HIST_COLS:
            kw = {"bg": "#0F0F1A", "fg": DIM_TEXT, "font": ("Consolas", 8, "bold"), "anchor": anc}
            if w == 0:
                tk.Label(hdr, text=name, **kw).pack(side="left", fill="x", expand=True, padx=2)
            else:
                tk.Label(hdr, text=name, width=w, **kw).pack(side="left", padx=1)
        outer = tk.Frame(parent, bg=DARK_BG)
        outer.pack(fill="both", expand=True)
        cv = tk.Canvas(outer, bg=DARK_BG, highlightthickness=0)
        sb = tk.Scrollbar(outer, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(cv, bg=DARK_BG)
        win_id = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win_id, width=e.width))
        self._tp["hist_cv"], self._tp["hist_inner"] = cv, inner

    def _trade_popup_hist_redraw(self) -> None:
        if self._trade_popup is None or not self._tp or "hist_inner" not in self._tp:
            return
        recs = ([dict(r, side="long") for r in self._long_trade_history]
                + [dict(r, side="short") for r in self._short_trade_history])
        recs.sort(key=lambda r: r.get("exit_time", 0.0))          # 누적손익은 시간 순으로 더함
        cum = 0.0
        for r in recs:
            cum += r["pnl_usdt"]
            r["_cum"] = cum
        recs.reverse()                                             # 화면은 최신순
        if not recs:
            self._tp["hist_sum"].configure(text="— 거래 내역 없음 —", fg=DIM_TEXT)
        else:
            wins = sum(1 for r in recs if r["pnl_pct"] > 0)
            tot_pct = sum(r["pnl_pct"] for r in recs)
            self._tp["hist_sum"].configure(
                text=(f"총 {len(recs)}거래 (롱 {len(self._long_trade_history)} · 숏 {len(self._short_trade_history)})"
                      f"  │  승률 {wins / len(recs) * 100:.1f}%  │  {tot_pct:+.2f}%  │  {cum:+.3f} USDT"),
                fg=POSITIVE if cum >= 0 else NEGATIVE)
        inner = self._tp["hist_inner"]
        for w in inner.winfo_children():
            w.destroy()
        for i, r in enumerate(recs):
            bg = DARK_ROW_ODD if i % 2 == 0 else DARK_ROW_EVN
            pc = POSITIVE if r["pnl_pct"] > 0 else (NEGATIVE if r["pnl_pct"] < 0 else DIM_TEXT)
            et, xt = r.get("entry_time", 0.0), r.get("exit_time", 0.0)
            hold = int(xt - et) if et > 0 and xt > 0 else -1
            hold_s = ("—" if hold < 0 else f"{hold}s" if hold < 60 else f"{hold // 60}m" if hold < 3600
                      else f"{hold // 3600}h{(hold % 3600) // 60}m")
            dec = _price_decimals(0.0, r["entry"])
            cells = [
                (_dt.datetime.fromtimestamp(et).strftime("%m/%d %H:%M") if et > 0 else "—", DIM_TEXT),
                ("롱" if r["side"] == "long" else "숏", POSITIVE if r["side"] == "long" else NEGATIVE),
                (r.get("symbol", "—"), DARK_TEXT),
                (f"{r['entry']:,.{dec}f}", DARK_TEXT),
                (f"{r['exit']:,.{dec}f}", DARK_TEXT),
                (f"{r['pnl_pct']:+.2f}%", pc),
                (f"{r['pnl_usdt']:+.3f}U", pc),
                (f"{r['_cum']:+.3f}U", POSITIVE if r["_cum"] >= 0 else NEGATIVE),
                (hold_s, DIM_TEXT),
                (_fmt_reason(r), DIM_TEXT),
            ]
            row = tk.Frame(inner, bg=bg)
            row.pack(fill="x")
            for (txt, fg), (_, w, anc) in zip(cells, self._HIST_COLS):
                kw = {"bg": bg, "fg": fg, "font": ("Consolas", 8), "anchor": anc, "padx": 1}
                if w == 0:
                    tk.Label(row, text=txt, **kw).pack(side="left", fill="x", expand=True)
                else:
                    tk.Label(row, text=txt, width=w, **kw).pack(side="left")
        self._tp["hist_cv"].update_idletasks()
        self._tp["hist_cv"].configure(scrollregion=self._tp["hist_cv"].bbox("all"))

    def _tp_clear_history(self) -> None:
        n = len(self._long_trade_history) + len(self._short_trade_history)
        if n == 0:
            return
        from tkinter import messagebox as _mb
        if not _mb.askyesno("초기화 확인",
                            f"롱·숏 거래 내역 {n}건을 모두 삭제합니다.\n"
                            "이 작업은 되돌릴 수 없습니다. 계속하시겠습니까?",
                            parent=self._trade_popup):
            return
        self._long_trade_history.clear()
        self._short_trade_history.clear()
        self._recorded_trades = set()
        self._save_trade_history()
        self._trade_popup_hist_redraw()
        self._update_trade_chart()
