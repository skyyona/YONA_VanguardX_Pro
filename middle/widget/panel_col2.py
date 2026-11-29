"""
middle/widget/panel_col2.py
2열 차트 (Coin Chart / MTF Stoch RSI / Macro & 4TF Entry) 믹스인
"""
from __future__ import annotations
import logging
import math
import tkinter as tk
import tkinter.ttk as ttk
from tkinter import font as tkfont
from middle.widget.constants import *

# ── shared_context에서 헬퍼 함수 import (단일 정의, 중복 없음) ──
from middle.widget.shared_context import get_ind, get_chart_bars, set_chart_symbol
import middle.widget.shared_context as _ctx


# 2열 계산 전담 모듈
from middle.col2_chart_indicators.coin_chart import CoinChart
from middle.col2_chart_indicators.macro_4tf_entry import MacroFourTFEntry


class _Col2Mixin:
    """2열 차트 믹스인."""

    # Coin Chart 실시간 갱신 주기 (진행 중 봉 반영) — 사용자 결정 1초 (2026-11-23)
    _CHART_LIVE_MS = 1000

    # ─── 분봉 버튼 갱신 (Trend 방향 + 색상 통합) ─────────────
    _TF_MAP = [
        ("1분봉",   "tf1"),
        ("3분봉",   "tf3"),
        ("5분봉",   "tf5"),
        ("15분봉",  "tf15"),
        ("1시간봉", "tf1h"),
        ("4시간봉", "tf4h"),
        ("1일봉",   "tf1d"),
    ]

    # TF 레이블 → Binance interval 변환 (get_chart_bars interval 파라미터용)
    _TF_LABEL_TO_INTERVAL = {
        "1분봉":   "1m",
        "3분봉":   "3m",
        "5분봉":   "5m",
        "15분봉":  "15m",
        "1시간봉": "1h",
        "4시간봉": "4h",
        "1일봉":   "1d",
    }

    def _refresh_tf_buttons(self) -> None:
        for w in self._tf_bar.winfo_children():
            w.destroy()

        sym = self._sel_var.get()
        ind = get_ind(sym)

        for tf_label, tf_key in self._TF_MAP:
            tf_d   = ind.get(tf_key, {})          # KeyError 방지
            arrow  = tf_d.get("dir", "↔")
            col    = tf_d.get("col", DIM_TEXT)
            btn_text = f" {tf_label}{arrow} "
            tk.Radiobutton(
                self._tf_bar,
                text=btn_text,
                variable=self._tf_var, value=tf_label,
                bg="#161616", fg=col,
                activebackground="#1A1A1A", activeforeground=col,
                selectcolor="#252525", indicatoron=False,
                font=("Segoe UI", 8, "bold"), padx=4, pady=4,
                relief="flat",
                command=self._refresh_chart,
            ).pack(side="left", expand=True, fill="x", padx=1)

    # ─── Coin Chart / MTF Stoch RSI / Macro & 4TF Entry 탭 전환 ──
    def _switch_chart_tab(self, tab: str) -> None:
        self._cur_chart_tab = tab
        # 모든 콘텐츠 숨김
        self._tf_bar.pack_forget()
        self._chart_f.pack_forget()
        self._mtf_f.pack_forget()
        self._macro_f.pack_forget()
        # 모든 버튼 비활성
        self._chart_tab_btn.configure(bg=DARK_BG, fg=DIM_TEXT)
        self._mtf_tab_btn.configure(bg=DARK_BG, fg=DIM_TEXT)
        self._macro_tab_btn.configure(bg=DARK_BG, fg=DIM_TEXT)

        if tab == "chart":
            self._tf_bar.pack(fill="x")
            self._chart_f.pack(fill="both", expand=True)
            self._chart_tab_btn.configure(bg=DARK_PANEL, fg=ACCENT_BLUE)
        elif tab == "mtf":
            self._mtf_f.pack(fill="both", expand=True)
            self._mtf_tab_btn.configure(bg=DARK_PANEL, fg=ACCENT_BLUE)
            self._refresh_mtf()
        elif tab == "macro":
            self._macro_f.pack(fill="both", expand=True)
            self._macro_tab_btn.configure(bg=DARK_PANEL, fg=ACCENT_BLUE)
            self._refresh_macro()

    # ─── MTF StochRSI 패널 갱신 ─────────────────────────────
    _MTF_TF_ROWS = (
        (" 1M", "tf1"),
        (" 3M", "tf3"), (" 5M", "tf5"), ("15M", "tf15"),
        (" 1H", "tf1h"), (" 4H", "tf4h"), (" 1D", "tf1d"),
    )

    def _refresh_mtf(self) -> None:
        """MTF 탭 갱신 — 행은 처음 1번만 만들고 이후에는 글자·색·막대만 바꾼다 (2026-11-28).
        기존: 갱신마다 위젯 85~115개 삭제·재생성 → 1회 약 0.14초 화면 멈춤(실앱), MTF 탭을 보는 동안 분마다 약 2번."""
        if getattr(self, "_app_state", "IDLE") != "ANALYSIS":
            return   # 분석 중(종목 선택)일 때만 — 대기·Clear 후 탭 전환·Sort by 변경·늦은 예약이 옛 종목을 그리던 문제 (2026-11-28)
        sym = self._sel_var.get()
        rows = getattr(self, "_mtf_rows", None)
        if not sym or not rows or not rows[0]["box"].winfo_exists():
            # 처음·분석 패널 초기화(_clear_analysis_panels가 프레임 내용 삭제) 뒤 — 새로 만듦
            for w in self._mtf_f.winfo_children():
                w.destroy()
            self._mtf_rows = None
            self._mtf_div_key = None
            self._mtf_div_widgets = []
            if not sym:
                return
            self._mtf_rows = self._build_mtf_rows()
        self._update_mtf(sym)

    @staticmethod
    def _mtf_signal(k: float, d: float) -> tuple[int, str, str]:
        """K−D 차이·과매수/과매도로 점수·신호명·색 (방향 기준 K−D 2 = 엔진 MIN_SPREAD, 80·20 = 품질 등급 기준)."""
        diff = k - d
        if diff > 2:
            if k > 80:  return +1, "과매수 진입 ⚠️",       ORANGE
            if k < 20:  return +2, "과매도 골든크로스 !!",  POSITIVE
            return           +1, "골든크로스",             "#8ad7b5"
        if diff < -2:
            if k > 80:  return -2, "과매수 데드크로스 !!", NEGATIVE
            if k < 20:  return -1, "과매도 데드크로스",    NEGATIVE
            return           -1, "데드크로스",             ORANGE
        if diff >  0.5: return 0, "교차 수렴 중 ↓",        YELLOW
        if diff < -0.5: return 0, "교차 수렴 중 ↑",        YELLOW
        return               0, "교차 대기",               YELLOW

    @staticmethod
    def _mtf_time_text(elapsed: str | None) -> str:
        """경과 표시 — 데이터 값('N시간 전', 엔진·백테스트 공용 형식)은 그대로 두고 화면에서만 24시간 이상을 'N일 전'으로."""
        if not elapsed:
            return "—"
        if "시간 전" in elapsed:
            try:
                h = int(elapsed.split("시간")[0].strip())
                if h >= 24:
                    return f"{h // 24}일 전"
            except ValueError:
                pass
        return elapsed

    @staticmethod
    def _mtf_time_col(elapsed: str | None, sig_col: str) -> str:
        """경과 시간 글자 색 — 30분 이내 신호색, 3시간 이내 옅은 신호색, 그 외 회색."""
        if elapsed:
            if elapsed == "방금":          return sig_col
            if "분 전" in elapsed:
                try:
                    if int(elapsed.split("분")[0].strip()) <= 30:
                        return sig_col
                except ValueError: pass
                return "#8ad7b5" if sig_col in (POSITIVE, "#8ad7b5") else ORANGE
            if "시간 전" in elapsed:
                try:
                    if int(elapsed.split("시간")[0].strip()) <= 3:
                        return "#8ad7b5" if sig_col in (POSITIVE, "#8ad7b5") else ORANGE
                except ValueError: pass
                return DIM_TEXT
            return DIM_TEXT
        return DIM_TEXT

    def _build_mtf_rows(self) -> list[dict]:
        """분봉 7행 위젯 생성 (값 없이) — 값은 _update_mtf가 채움."""
        rows_f = tk.Frame(self._mtf_f, bg=DARK_BG)
        rows_f.pack(fill="x", pady=(2, 0))
        rows: list[dict] = []
        for i, (tf_label, tf_key) in enumerate(self._MTF_TF_ROWS):
            row_bg = DARK_ROW_ODD if i % 2 == 0 else DARK_ROW_EVN
            box = tk.Frame(rows_f, bg=row_bg)
            box.pack(fill="x")

            # ── 1행: TF 라벨 · 점수 · 방향 · K · D · 바 ──────
            r1 = tk.Frame(box, bg=row_bg, pady=4)
            r1.pack(fill="x")
            tk.Label(r1, text=tf_label, bg=row_bg, fg=DARK_TEXT,
                     font=("Consolas", 9, "bold"), width=4, anchor="e").pack(side="left", padx=(8, 3))
            sc = tk.Label(r1, bg=row_bg, font=("Consolas", 9, "bold"), width=4)
            sc.pack(side="left", padx=(0, 3))
            dr = tk.Label(r1, bg=row_bg, font=("Segoe UI", 9, "bold"), width=2)
            dr.pack(side="left")
            kl = tk.Label(r1, bg=row_bg, font=("Consolas", 8), width=7)
            kl.pack(side="left", padx=(3, 0))
            dl = tk.Label(r1, bg=row_bg, fg=DIM_TEXT, font=("Consolas", 8), width=7)
            dl.pack(side="left", padx=(1, 3))
            bar = tk.Canvas(r1, bg="#1A1A1A", height=10, highlightthickness=0)
            bar.pack(side="left", fill="x", expand=True, padx=(0, 6))

            # ── 2행: 신호명 + 시간 [+ 다이버전스 태그] ──────────
            r2 = tk.Frame(box, bg=row_bg, pady=2)
            r2.pack(fill="x")
            tl = tk.Label(r2, bg=row_bg, font=("Consolas", 8))
            tl.pack(side="right", padx=(0, 8))
            dv = tk.Label(r2, bg=row_bg, font=("Segoe UI", 7, "bold"))   # 다이버전스 있을 때만 배치
            sg = tk.Label(r2, bg=row_bg, font=("Segoe UI", 8, "bold"), anchor="w")
            sg.pack(side="left", padx=(42, 0))
            tk.Frame(box, bg="#222222", height=1).pack(fill="x")

            row = {"key": tf_key, "box": box, "sc": sc, "dir": dr, "k": kl, "d": dl, "bar": bar,
                   "time": tl, "div": dv, "sig": sg, "kv": None, "fc": DIM_TEXT}
            bar.bind("<Configure>", lambda e, r=row: self._draw_mtf_bar(r))
            rows.append(row)
        return rows

    @staticmethod
    def _draw_mtf_bar(row: dict) -> None:
        """K 막대 — 과매도(20 미만)·과매수(80 초과) 구간 표시 + K 길이 (데이터 부족이면 막대 없음)."""
        cv = row["bar"]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        w = cv.winfo_width() or 70
        os_x, ob_x = int(w * 0.20), int(w * 0.80)
        cv.create_rectangle(0, 1, os_x, 9, fill="#1C2A1C", outline="")
        cv.create_rectangle(ob_x, 1, w, 9, fill="#2A1C1C", outline="")
        cv.create_rectangle(os_x, 1, ob_x, 9, fill="#1E1E1E", outline="")
        if row["kv"] is not None:
            cv.create_rectangle(0, 1, int(w * row["kv"] / 100), 9, fill=row["fc"], outline="")
        cv.create_line(os_x, 0, os_x, 10, fill="#3A5A3A", width=1)
        cv.create_line(ob_x, 0, ob_x, 10, fill="#5A3A3A", width=1)

    def _update_mtf(self, sym: str) -> None:
        """분봉 7행 값 갱신 (위젯 재생성 없음) + 다이버전스 요약(바뀔 때만 다시 만듦)."""
        ind = get_ind(sym)
        div_tfs: list[tuple[str, str]] = []
        for i, row in enumerate(self._mtf_rows):
            tf_d = ind.get(row["key"], {})                 # KeyError 방지
            if not tf_d.get("k_series"):
                # 봉 부족(StochRSI 최소 36봉 미만 — 예: 상장 36일 미만 1일봉)·데이터 준비 전 — 계산 불가.
                # 기존: K 50·D 50 '교차 대기'로 실제 값처럼 표시 (2026-11-28)
                row["sc"].configure(text=" —", fg=DIM_TEXT)
                row["dir"].configure(text="", fg=DIM_TEXT)
                row["k"].configure(text="K:   —", fg=DIM_TEXT)
                row["d"].configure(text="D:   —")
                row["time"].configure(text="—", fg=DIM_TEXT)
                row["div"].pack_forget()
                row["sig"].configure(text="데이터 부족", fg=DIM_TEXT)
                row["kv"] = None
                self._draw_mtf_bar(row)
                continue
            k       = tf_d.get("k", 50.0)
            dv      = tf_d.get("d", 50.0)
            col     = tf_d.get("col", DIM_TEXT)
            elapsed = tf_d.get("elapsed")
            div     = tf_d.get("div")
            score, sig_text, sig_col = self._mtf_signal(k, dv)
            row["sc"].configure(text=f"[{score:+d}]" if score != 0 else "[ 0]",
                                fg=POSITIVE if score > 0 else (NEGATIVE if score < 0 else YELLOW))
            row["dir"].configure(text=tf_d.get("dir", "↔"), fg=col)
            row["k"].configure(text=f"K:{k:5.1f}", fg=col)
            row["d"].configure(text=f"D:{dv:5.1f}")
            row["time"].configure(text=self._mtf_time_text(elapsed), fg=self._mtf_time_col(elapsed, sig_col))
            if div in ("bull", "bear"):
                div_tfs.append((self._MTF_TF_ROWS[i][0].strip(), div))
                row["div"].configure(text="⚡ 상승 다이버전스" if div == "bull" else "⚠️ 하락 다이버전스",
                                     fg=POSITIVE if div == "bull" else ORANGE)
                row["div"].pack(side="right", padx=(0, 6), after=row["time"])
            else:
                row["div"].pack_forget()
            row["sig"].configure(text=sig_text, fg=sig_col)
            row["kv"], row["fc"] = k, col
            self._draw_mtf_bar(row)

        # ── 다이버전스 요약 (감지된 경우만, 내용이 바뀔 때만 다시 만듦) ─────
        key = tuple(div_tfs)
        if key == self._mtf_div_key:
            return
        self._mtf_div_key = key
        for w in self._mtf_div_widgets:
            w.destroy()
        self._mtf_div_widgets = []
        if not div_tfs:
            return
        sep = tk.Frame(self._mtf_f, bg="#2A2A2A", height=1)
        sep.pack(fill="x", pady=(3, 0))
        div_f = tk.Frame(self._mtf_f, bg=DARK_PANEL, pady=4)
        div_f.pack(fill="x")
        self._mtf_div_widgets = [sep, div_f]
        for tf_lbl, dtype in div_tfs:
            dr = tk.Frame(div_f, bg=DARK_PANEL)
            dr.pack(fill="x", padx=10, pady=1)
            if dtype == "bull":
                tk.Label(dr, text="⚡ 상승 다이버전스", bg=DARK_PANEL, fg=POSITIVE,
                         font=("Segoe UI", 8, "bold")).pack(side="left")
                tk.Label(dr, text=f"  [{tf_lbl}]  가격↓ + StochRSI↑ → 반등 가능",
                         bg=DARK_PANEL, fg=DIM_TEXT,
                         font=("Segoe UI", 7)).pack(side="left")
            else:
                tk.Label(dr, text="⚠️ 하락 다이버전스", bg=DARK_PANEL, fg=ORANGE,
                         font=("Segoe UI", 8, "bold")).pack(side="left")
                tk.Label(dr, text=f"  [{tf_lbl}]  가격↑ + StochRSI↓ → 고점 경고",
                         bg=DARK_PANEL, fg=DIM_TEXT,
                         font=("Segoe UI", 7)).pack(side="left")

        # 종합 요약 → 🎯 Macro & 4TF Entry 탭으로 이동됨

    # ─── Macro & 4TF Entry 패널 갱신 ─────────────────────────
    def _refresh_macro(self) -> None:
        if getattr(self, "_app_state", "IDLE") != "ANALYSIS":
            return   # 분석 중(종목 선택)일 때만 — 대기·Clear 후 탭 전환·Sort by 변경·늦은 예약이 옛 종목을 그리던 문제 (2026-11-28)
        for w in self._macro_f.winfo_children():
            w.destroy()
        sym = self._sel_var.get()
        if sym:
            self._build_macro_panel(sym)

    def _build_macro_panel(self, sym: str) -> None:  # noqa: C901
        ind = get_ind(sym)
        bpr = ind.get("bpr", 0.5)
        vss = ind.get("vss", 1.0)

        f = self._macro_f

        # ── 계산 전담: MacroFourTFEntry ──────────────────────────
        result = MacroFourTFEntry.analyze_from_ind(ind, bpr, vss)
        mt     = result.macro_trend
        fa     = result.fourtf_align
        sq     = result.signal_quality

        # ── Section 1: MACRO TREND ──────────────────────────────
        hdr1 = tk.Frame(f, bg=DARK_HEADER, pady=6)
        hdr1.pack(fill="x")
        tk.Label(hdr1, text="MACRO TREND", bg=DARK_HEADER, fg=ACCENT_BLUE,
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=10)
        tk.Frame(f, bg="#333333", height=1).pack(fill="x")

        gf = tk.Frame(f, bg=DARK_BG, pady=6)
        gf.pack(fill="x", padx=10)
        g_cv = tk.Canvas(gf, bg="#1A1A1A", height=18, highlightthickness=0)
        g_cv.pack(fill="x", expand=True)
        _gauge_font = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        def _gauge(e=None, cv=g_cv, signed=mt.score, c=mt.color, label=mt.signal):
            cv.delete("all"); w = cv.winfo_width() or 100
            label_w = _gauge_font.measure(label) + 12
            bar_w = max(0, w - label_w)
            mid = bar_w // 2
            cv.create_rectangle(0, 2, bar_w, 16, fill="#252525", outline="")
            filled = int(abs(signed) * mid)
            if signed >= 0:
                cv.create_rectangle(mid, 3, mid + filled, 15, fill=c, outline="")
            else:
                cv.create_rectangle(mid - filled, 3, mid, 15, fill=c, outline="")
            cv.create_line(mid, 1, mid, 17, fill=DIM_TEXT, width=1)
            cv.create_text(w - 6, 9, text=label, fill=c, anchor="e", font=_gauge_font)
        g_cv.bind("<Configure>", _gauge); g_cv.after(15, _gauge)

        ic_f = tk.Frame(f, bg=DARK_BG, pady=3)
        ic_f.pack(fill="x", padx=14)
        for tf_name, lbl in (("1h", "1H"), ("4h", "4H"), ("1d", "1D")):
            dr = mt.directions.get(tf_name, "↔")
            c  = POSITIVE if dr == "▲" else (NEGATIVE if dr == "▼" else DIM_TEXT)
            tk.Label(ic_f, text=f"{lbl} {dr}", bg=DARK_BG, fg=c,
                     font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 20))

        # ── Section 2: 4TF COMPLETE ALIGNMENT ───────────────────
        cnt4     = fa.aligned_count
        base4    = fa.base_dir if fa.base_dir != "↔" else None
        avg_sp4  = fa.avg_spread
        prog_col = fa.color
        dir_sym  = base4 if base4 else "↔"

        # 신선도 (디스플레이 전용 — elapsed 직접 읽기)
        local_tfs = [(" 1M", "tf1"), (" 3M", "tf3"), (" 5M", "tf5"), ("15M", "tf15")]
        fresh4 = 0
        for _, key in local_tfs:
            el = ind.get(key, {}).get("elapsed")
            if el:
                if el == "방금": fresh4 += 1
                elif "분 전" in el:
                    try:
                        if int(el.split("분")[0].strip()) <= 30: fresh4 += 1
                    except: pass
        fresh_stars4 = "★" * min(4, fresh4) + "☆" * (4 - min(4, fresh4))
        fresh_col4   = POSITIVE if fresh4 >= 3 else (YELLOW if fresh4 >= 2 else ORANGE)

        # 비합의 TF 교차 임박 감지 (|K-D| ≤ 5 → "교차 대기" 표시)
        _PEND_THR = 5.0
        ap4_lbl = ""
        if cnt4 == 3 and base4:
            for lbl, key in local_tfs:
                tf_d = ind.get(key, {})
                if tf_d.get("dir", "↔") != base4:
                    if abs(tf_d.get("k", 50.0) - tf_d.get("d", 50.0)) <= _PEND_THR:
                        ap4_lbl = lbl.strip()
                    break

        tk.Frame(f, bg=DARK_BG, height=5).pack(fill="x")
        hdr2 = tk.Frame(f, bg=DARK_HEADER, pady=6)
        hdr2.pack(fill="x")
        tk.Label(hdr2, text="4TF COMPLETE ALIGNMENT", bg=DARK_HEADER, fg=ACCENT_BLUE,
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=10)
        # T10: 이 칸의 일치 수 = 단기 다수 방향 기준 — 1열·3열 '단기일치'는 일일 추세 방향 기준 (서로 다른 기준임을 표시)
        tk.Label(hdr2, text="단기 다수 방향 기준 (1열·3열 단기일치 = 일일 방향 기준)", bg=DARK_HEADER, fg=DIM_TEXT,
                 font=("Segoe UI", 7)).pack(side="left")
        tk.Frame(f, bg="#333333", height=1).pack(fill="x")

        sum4_f = tk.Frame(f, bg=DARK_BG, pady=5)
        sum4_f.pack(fill="x", padx=10)

        if cnt4 == 4:
            tk.Label(sum4_f, text=f"{dir_sym} 4/4", bg=DARK_BG, fg=prog_col,
                     font=("Segoe UI", 10, "bold")).pack(side="left")
            tk.Label(sum4_f, text=f"   avg +{avg_sp4:.1f}", bg=DARK_BG, fg=prog_col,
                     font=("Consolas", 8)).pack(side="left")
            tk.Label(sum4_f, text=fresh_stars4, bg=DARK_BG, fg=fresh_col4,
                     font=("Segoe UI", 9, "bold")).pack(side="right")
        elif cnt4 == 3:
            s_col3 = "#8ad7b5" if base4 == "▲" else ORANGE
            tk.Label(sum4_f, text=f"{dir_sym} 3/4", bg=DARK_BG, fg=s_col3,
                     font=("Segoe UI", 10, "bold")).pack(side="left")
            if ap4_lbl:
                tk.Label(sum4_f, text=f"  ⏳ {ap4_lbl} 교차 대기", bg=DARK_BG, fg=YELLOW,
                         font=("Segoe UI", 8)).pack(side="left")
        else:
            # 단기 추세 중립 (같은 방향 3개 미만) — 방향별 TF 수 표시
            _u4 = sum(1 for v in fa.directions.values() if v == "▲")
            _d4 = sum(1 for v in fa.directions.values() if v == "▼")
            tk.Label(sum4_f, text=f"↔ 단기 중립   ▲{_u4} · ▼{_d4}", bg=DARK_BG, fg=DIM_TEXT,
                     font=("Segoe UI", 10, "bold")).pack(side="left")

        # 4TF 개별 에너지 바 (1M / 3M / 5M / 15M) — grid 균등 4분할
        tk.Frame(f, bg="#2A2A2A", height=1).pack(fill="x", pady=(4, 0))
        bars_f = tk.Frame(f, bg=DARK_BG, pady=5)
        bars_f.pack(fill="x", padx=8)
        for _ci in range(4):
            bars_f.columnconfigure(_ci, weight=1, uniform="tf_col")

        for _idx, (_tf_lbl, _tf_key, _tf_id) in enumerate((
            ("1M",  "tf1",  "1m"),
            ("3M",  "tf3",  "3m"),
            ("5M",  "tf5",  "5m"),
            ("15M", "tf15", "15m"),
        )):
            _tf_d    = ind.get(_tf_key, {})
            _kv      = _tf_d.get("k", 50.0)
            _dv      = _tf_d.get("d", 50.0)
            _tf_dir  = fa.directions.get(_tf_id, "↔")
            _aligned = base4 is not None and _tf_dir == base4
            _pending = (not _aligned) and abs(_kv - _dv) <= _PEND_THR

            if _aligned:
                _bar_col  = prog_col
                _stat_sym = "✓"
                _stat_col = POSITIVE if base4 == "▲" else NEGATIVE
            elif _pending:
                _bar_col  = YELLOW
                _stat_sym = "⏳"
                _stat_col = YELLOW
            else:
                _bar_col  = ORANGE
                _stat_sym = "✗"
                _stat_col = ORANGE

            _dir_col = POSITIVE if _tf_dir == "▲" else (NEGATIVE if _tf_dir == "▼" else DIM_TEXT)

            _col_f = tk.Frame(bars_f, bg=DARK_BG)
            _col_f.grid(row=0, column=_idx, sticky="nsew", padx=2)

            _lbl_r = tk.Frame(_col_f, bg=DARK_BG)
            _lbl_r.pack(fill="x")
            tk.Label(_lbl_r, text=_tf_lbl, bg=DARK_BG, fg=DIM_TEXT,
                     font=("Consolas", 8, "bold")).pack(side="left")
            tk.Label(_lbl_r, text=f" {_tf_dir}", bg=DARK_BG, fg=_dir_col,
                     font=("Consolas", 8, "bold")).pack(side="left")
            tk.Label(_lbl_r, text=f" {_stat_sym}", bg=DARK_BG, fg=_stat_col,
                     font=("Segoe UI", 8)).pack(side="left")

            _bar_cv = tk.Canvas(_col_f, bg="#1A1A1A", height=11, width=1,
                                highlightthickness=0)
            _bar_cv.pack(fill="x", pady=(2, 0))

            def _draw_bar(e=None, cv=_bar_cv, k=_kv, bc=_bar_col):
                cv.delete("all"); w = cv.winfo_width() or 60
                cv.create_rectangle(0, 0, w, 11, fill="#252525", outline="")
                filled = max(2, int(w * k / 100))
                cv.create_rectangle(0, 1, filled, 10, fill=bc, outline="")
            _bar_cv.bind("<Configure>", _draw_bar); _bar_cv.after(50, _draw_bar)

        # Entry verdict
        vd_f = tk.Frame(f, bg=DARK_BG, pady=3); vd_f.pack(fill="x", padx=10)
        ap_lbl = ap4_lbl

        if cnt4 == 4:
            vi, vt, vc2 = "✅", f"{'롱' if base4=='▲' else '숏'} 진입 가능", \
                          (POSITIVE if base4 == "▲" else NEGATIVE)
        elif cnt4 == 3:
            dir_lbl = "롱" if base4 == "▲" else "숏"
            vi  = "⏳"
            vt  = f"{dir_lbl} 3/4 대기 — {ap_lbl} 교차 중" if ap_lbl else f"{dir_lbl} 3/4 대기"
            vc2 = YELLOW
        elif cnt4 == 2:
            vi, vt, vc2 = "⏸", "합의 형성 중 (2/4)", DIM_TEXT
        else:
            vi, vt, vc2 = "─ ", "대기 중", DIM_TEXT

        # 1M 타점 품질
        _tf1v  = ind.get("tf1", {})
        _k1v   = _tf1v.get("k", 50.0)
        _d1v   = _tf1v.get("d", 50.0)
        _diff1 = _k1v - _d1v
        if cnt4 == 4 and base4:
            if base4 == "▲":
                if _diff1 > 2 and _k1v < 20:  q_ic, q_tx, q_cl = "★", f"최적 타점  K:{_k1v:.0f}  과매도 골든크로스", POSITIVE
                elif _diff1 > 2 and _k1v > 80: q_ic, q_tx, q_cl = "⚠️", f"추격 주의  K:{_k1v:.0f}  과매수 진입", ORANGE
                elif _diff1 > 2:               q_ic, q_tx, q_cl = "○", f"양호 타점  K:{_k1v:.0f}  골든크로스", "#8ad7b5"
                else:                          q_ic, q_tx, q_cl = "─", f"K:{_k1v:.0f}  교차 대기", DIM_TEXT
            else:
                if _diff1 < -2 and _k1v > 80:  q_ic, q_tx, q_cl = "★", f"최적 타점  K:{_k1v:.0f}  과매수 데드크로스", NEGATIVE
                elif _diff1 < -2 and _k1v < 20: q_ic, q_tx, q_cl = "⚠️", f"추격 주의  K:{_k1v:.0f}  과매도 구간", ORANGE
                elif _diff1 < -2:               q_ic, q_tx, q_cl = "○", f"양호 타점  K:{_k1v:.0f}  데드크로스", ORANGE
                else:                           q_ic, q_tx, q_cl = "─", f"K:{_k1v:.0f}  교차 대기", DIM_TEXT
        elif cnt4 >= 3 and base4:
            if base4 == "▲" and _k1v < 20:  q_ic, q_tx, q_cl = "★", f"K:{_k1v:.0f}  과매도 구간 — 완성 시 최적 가능", POSITIVE
            elif base4 == "▼" and _k1v > 80: q_ic, q_tx, q_cl = "★", f"K:{_k1v:.0f}  과매수 구간 — 완성 시 최적 가능", NEGATIVE
            else:                             q_ic, q_tx, q_cl = "─", f"1M K:{_k1v:.0f}", DIM_TEXT
        else:
            q_ic, q_tx, q_cl = "─", f"1M K:{_k1v:.0f}", DIM_TEXT

        vd_r2 = tk.Frame(vd_f, bg=DARK_BG); vd_r2.pack(fill="x")
        tk.Label(vd_r2, text=vi, bg=DARK_BG, fg=vc2,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(vd_r2, text=f"  {vt}", bg=DARK_BG, fg=vc2,
                 font=("Segoe UI", 9, "bold")).pack(side="left")
        q_row = tk.Frame(vd_f, bg=DARK_BG); q_row.pack(fill="x")
        tk.Label(q_row, text=f"     1M  {q_ic}", bg=DARK_BG, fg=q_cl,
                 font=("Segoe UI", 8)).pack(side="left")
        tk.Label(q_row, text=f"  {q_tx}", bg=DARK_BG, fg=q_cl,
                 font=("Segoe UI", 8)).pack(side="left")

        # ── Section 3: SIGNAL QUALITY ───────────────────────────
        stars = "★" * min(5, sq.fresh_count) + "☆" * (5 - min(5, sq.fresh_count))

        tk.Frame(f, bg=DARK_BG, height=5).pack(fill="x")
        hdr3 = tk.Frame(f, bg=DARK_HEADER, pady=6)
        hdr3.pack(fill="x")
        tk.Label(hdr3, text="SIGNAL QUALITY", bg=DARK_HEADER, fg=ACCENT_BLUE,
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=10)
        tk.Frame(f, bg="#333333", height=1).pack(fill="x")

        sq_f = tk.Frame(f, bg=DARK_PANEL, pady=5); sq_f.pack(fill="x")
        r1 = tk.Frame(sq_f, bg=DARK_PANEL); r1.pack(fill="x", padx=10, pady=1)
        tk.Label(r1, text="Score", bg=DARK_PANEL, fg=DIM_TEXT,
                 font=("Segoe UI", 8), width=6, anchor="w").pack(side="left")
        tk.Label(r1, text=f"{sq.score:+.2f}", bg=DARK_PANEL, fg=sq.score_color,
                 font=("Consolas", 9, "bold")).pack(side="left")
        tk.Label(r1, text=f"  {sq.direction}", bg=DARK_PANEL, fg=sq.score_color,
                 font=("Segoe UI", 8)).pack(side="left")
        tk.Label(r1, text=f"   Agreement  {sq.agree_n}/{sq.n_valid}  {int(sq.agree_pct*100)}%",
                 bg=DARK_PANEL, fg=sq.agree_color, font=("Segoe UI", 8)).pack(side="left")
        r2 = tk.Frame(sq_f, bg=DARK_PANEL); r2.pack(fill="x", padx=10, pady=1)
        tk.Label(r2, text="Fresh", bg=DARK_PANEL, fg=DIM_TEXT,
                 font=("Segoe UI", 8), width=6, anchor="w").pack(side="left")
        tk.Label(r2, text=stars, bg=DARK_PANEL, fg=sq.fresh_color,
                 font=("Consolas", 9, "bold")).pack(side="left")
        tk.Label(r2, text=f"  {sq.fresh_count} signals", bg=DARK_PANEL, fg=sq.fresh_color,
                 font=("Segoe UI", 8)).pack(side="left")
        tk.Label(r2, text=f"   Reliability  {sq.reliability}%",
                 bg=DARK_PANEL, fg=sq.rely_color, font=("Segoe UI", 8)).pack(side="left")
        # ── (end of _build_macro_panel) ─────────────────────────

    # ─── 차트 갱신 ────────────────────────────────────────────
    # Coin Chart = tk Canvas 정식 차트 (2026-11-23 사용자 결정 — 실행되지 않던 matplotlib 경로 삭제:
    # 앱 환경·requirements.txt에 matplotlib 없음 → 항상 이 Canvas 차트가 표시되고 있었음)
    def _refresh_chart(self) -> None:
        """Coin Chart 다시 그리기 (분봉 버튼·탭 전환·데이터 갱신·1초 실시간 갱신·창 크기 변경 공통).
        분석 중(종목 선택)일 때만 그린다 — 그리는 순간에 확인하므로 대기 상태 분봉 버튼('데이터 로드 중' 고착),
        Clear·STOP 직전에 예약된 그리기(옛 종목 차트 남음), RANKING 분봉 버튼(옛 종목 차트·차트 전용 조회)을 모두 막는다 (2026-11-28)."""
        if getattr(self, "_app_state", "IDLE") != "ANALYSIS":
            return
        self._draw_chart()

    def _chart_live_tick(self) -> None:
        """1초마다 — 분석 중이고 Coin Chart 탭이 보일 때만 다시 그려 진행 중 봉을 실시간 반영 (2026-11-23).
        차트 1회 그리기 약 3 ms (실측)."""
        try:
            if (getattr(self, "_app_state", "IDLE") == "ANALYSIS"
                    and getattr(self, "_cur_chart_tab", "chart") == "chart"
                    and self._sel_var.get()
                    and self._chart_f.winfo_ismapped()):
                self._refresh_chart()
        except tk.TclError:
            pass
        except Exception:
            # 그리기 오류 1번에 다음 예약까지 건너뛰어 1초 갱신이 앱 재시작 전까지 멈추던 문제 (2026-11-25 R-1)
            logging.exception("2열 Coin Chart 1초 갱신 오류")
        try:
            self.after(self._CHART_LIVE_MS, self._chart_live_tick)
        except tk.TclError:
            pass   # 앱 종료 중

    def _chart_canvas(self) -> tk.Canvas:
        """차트 캔버스 — 있으면 재사용 (1초 갱신마다 위젯을 새로 만들지 않음), 없으면(초기·분석 패널 초기화 후) 생성."""
        cv = getattr(self, "_chart_cv", None)
        if cv is None or not cv.winfo_exists():
            for w in self._chart_f.winfo_children():
                w.destroy()
            cv = tk.Canvas(self._chart_f, bg="#0D0D0D", highlightthickness=0)
            cv.pack(fill="both", expand=True)
            # 프레임 배치 전(크기 1)·창 크기 변경 시 실제 크기로 다시 그림
            cv.bind("<Configure>", lambda e: self._refresh_chart())
            self._chart_cv = cv
        return cv

    def _draw_chart(self) -> None:
        cv = self._chart_canvas()
        # 캔버스 = 차트 프레임 전체 → 프레임의 현재 크기 사용
        # (update_idletasks()는 앱 전체 화면 배치를 즉시 강제 처리 — 실측 메인 스레드 12%)
        W = self._chart_f.winfo_width()
        H = self._chart_f.winfo_height()
        if W <= 1 or H <= 1:
            return   # 프레임이 아직 화면 배치 전 — 배치되면(Configure) 실제 크기로 다시 그림
        cv.delete("all")

        sym      = self._sel_var.get()
        tf_label = self._tf_var.get()
        interval = self._TF_LABEL_TO_INTERVAL.get(tf_label, "5m")
        if sym:
            set_chart_symbol(sym)   # 차트 실시간 WS = 그리는 종목 (엔진 갱신 요청으로는 바뀌지 않음, 2026-11-25 F1)
        # 마감 봉 캐시 + 진행 중 봉(차트 WS) — 화면 스레드 조회 없음 (거래소 조회로 멈추던 문제, 2026-11-23)
        candles  = get_chart_bars(sym, interval)

        # 빈 캔들 처리 — ValueError 방지 (상세 갱신이 봉을 받으면 데이터 갱신·1초 갱신으로 다시 그림)
        if not candles:
            cv.create_text(W // 2, H // 2, text=f"{sym}\n데이터 로드 중...",
                           fill="#555555", font=("Segoe UI", 11), justify="center")
            return

        chart_data = CoinChart.prepare(candles, sym)   # EMA20·EMA50(전체 봉)·VWAP·지지저항 — 마지막 60봉 (진행 중 봉 포함)

        lo  = min(c.l for c in chart_data.candles)
        hi  = max(c.h for c in chart_data.candles)
        if hi <= lo:
            # 표시 구간 가격이 모두 같음(봉 1개·거래 없음) — 가격 위아래로 0.05% 범위를 잡아 가운데 그림
            # (기존: 범위 1.0 고정 → 가짜 0~1 눈금, 봉이 바닥에 붙음, 2026-11-25)
            pad = abs(hi) * 0.0005 or 1e-8
            lo, hi = lo - pad, hi + pad
        rng = hi - lo
        # 눈금 소수 자릿수 — fmt_price 자릿수로 눈금 간격이 구분되지 않으면(0.001대 코인 등 같은 숫자 반복) 늘림 (2026-11-25)
        step = rng / 4
        dec  = max(0, math.ceil(-math.log10(step)))

        def plabel(p: float, extra: int = 0) -> str:
            s = fmt_price(p)
            cur = len(s.split(".")[1]) if "." in s else 0
            need = min(dec + extra, 10)
            return s if need <= cur else f"{p:,.{need}f}"
        pl, pr, pt, pb = 10, 70, 24, 18   # 오른쪽 여백 = 가격 눈금·현재가 표시
        cw = W - pl - pr
        ch = H - pt - pb
        bw = cw / len(chart_data.candles)

        def py(p: float) -> float:
            return pt + ch * (1 - (p - lo) / rng)

        last = chart_data.candles[-1]   # 마지막 봉 = 진행 중 봉 — 현재가
        ly   = py(last.c)

        # ── 가격 눈금 (오른쪽 5단계) ──────────────────────────────
        # 현재가 상자(ly ± 7)와 겹치는 눈금 글자는 생략, 눈금선은 유지 — 상자에 일부 가려 잘린 글자가 보이던 문제
        # (실측 5m 창 25.4%, 2026-11-27). 생략되는 눈금 값은 현재가와 거의 같아 현재가 상자가 대신 보여 줌
        for i in range(5):
            gp = lo + rng * i / 4
            gy = py(gp)
            cv.create_line(pl, gy, W - pr, gy, fill="#1C1C1C", width=1)
            tid = cv.create_text(W - pr + 6, gy, text=plabel(gp), fill=DIM_TEXT,
                                 font=("Consolas", 7), anchor="w")
            tb = cv.bbox(tid)   # 실제 글꼴 크기로 판정
            if tb[1] < ly + 7 and tb[3] > ly - 7:
                cv.delete(tid)

        for i, c in enumerate(chart_data.candles):
            x   = pl + (i + 0.5) * bw
            col = POSITIVE if c.is_bullish else NEGATIVE
            cv.create_line(x, py(c.l), x, py(c.h), fill=col, width=1)
            bdy = max(bw * 0.55, 2)
            y1, y2 = py(max(c.o, c.c)), py(min(c.o, c.c))
            if abs(y2 - y1) < 1:
                y1 -= 1
            cv.create_rectangle(x - bdy/2, y1, x + bdy/2, y2, fill=col, outline="")

        pts = [(pl + (i + 0.5) * bw, py(v)) for i, v in enumerate(chart_data.ema20_line)]
        if len(pts) > 1:
            flat = [coord for p in pts for coord in p]
            cv.create_line(*flat, fill=ACCENT_BLUE, width=1, smooth=True)

        e50pts = [(pl + (i + 0.5) * bw, py(v)) for i, v in enumerate(chart_data.ema50_line)]
        if len(e50pts) > 1:
            e50flat = [coord for p in e50pts for coord in p]
            cv.create_line(*e50flat, fill=YELLOW, width=1, smooth=True)

        vpts = [(pl + (i + 0.5) * bw, py(v)) for i, v in enumerate(chart_data.vwap_line)]
        if len(vpts) > 1:
            vflat = [coord for p in vpts for coord in p]
            cv.create_line(*vflat, fill="#BBBBBB", width=1, smooth=True, dash=(4, 3))

        # 지지·저항 — 표식은 왼쪽 (오른쪽은 가격 눈금)
        if chart_data.support_level is not None:
            sy = py(chart_data.support_level)
            cv.create_line(pl, sy, W - pr, sy, fill=POSITIVE, width=1, dash=(3, 4))
            cv.create_text(pl + 2, sy - 6, text="S", fill=POSITIVE,
                           font=("Consolas", 6), anchor="w")

        if chart_data.resist_level is not None:
            ry = py(chart_data.resist_level)
            cv.create_line(pl, ry, W - pr, ry, fill=NEGATIVE, width=1, dash=(3, 4))
            cv.create_text(pl + 2, ry + 6, text="R", fill=NEGATIVE,
                           font=("Consolas", 6), anchor="w")

        # ── 현재가 (마지막 봉 = 진행 중 봉 종가) — 선 + 오른쪽 가격 상자 ─────────
        lcol = POSITIVE if last.is_bullish else NEGATIVE
        cv.create_line(pl, ly, W - pr, ly, fill=lcol, width=1, dash=(2, 2))
        cv.create_rectangle(W - pr + 2, ly - 7, W - 2, ly + 7, fill=lcol, outline="")
        # 현재가 — 눈금보다 1자리 더 (봉 사이 가격 변화가 보이게)
        cv.create_text(W - pr + 6, ly, text=plabel(last.c, 1), fill="#000000",
                       font=("Consolas", 7, "bold"), anchor="w")

        # ── 그림 영역 밖 가리기 — 세로 범위는 봉 고가·저가 기준이라, 전체 봉으로 계산한 EMA가 왼쪽 첫 봉들에서
        #    범위를 벗어나면 제목과 겹치거나 캔버스 밖으로 그려짐 (실측 5m 창 27.9%, 오른쪽 끝 10봉 0%).
        #    봉 크기는 그대로 두고 위·아래 여백을 배경색으로 덮는다 — 오른쪽 가격 눈금·현재가 영역(x ≥ W-pr)은 제외 (2026-11-26)
        bg = cv.cget("bg")
        cv.create_rectangle(0, 0, W - pr, pt - 1, fill=bg, outline="")   # 맨 위 눈금선(y=pt)·봉 고가는 남김
        cv.create_rectangle(0, H - pb + 1, W - pr, H + 1, fill=bg, outline="")   # 맨 아래 눈금선(y=H-pb)·봉 저가는 남김

        cv.create_text(W // 2, 12,
                       text=f"{sym}  {tf_label}",
                       fill=DIM_TEXT, font=("Segoe UI", 8))
