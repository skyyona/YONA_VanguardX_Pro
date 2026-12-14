"""
middle/widget/panel_col2.py
2열 차트 (Coin Chart / MTF Stoch RSI / Macro & 4TF Entry) 믹스인
"""
from __future__ import annotations
import logging
import math
import time
import tkinter as tk
import tkinter.ttk as ttk
from tkinter import font as tkfont
from middle.widget.constants import *

# ── shared_context에서 헬퍼 함수 import (단일 정의, 중복 없음) ──
from middle.widget.shared_context import get_ind, get_chart_bars, get_last_close, set_chart_symbol, m4_use_macro
import middle.widget.shared_context as _ctx


# 2열 계산 전담 모듈
from middle.col2_chart_indicators.coin_chart import CoinChart
from middle.col2_chart_indicators.mtf_stochrsi import StochRSI
from middle.col2_chart_indicators.macro_4tf_entry import MacroFourTFEntry, TF_KEY, DATA_SHORT

DATA_WAIT = "갱신 대기"   # 준비 전·봉 조회 멈춤 (데이터 부족 = 상장 초기 봉 수 부족과 구분, C2)


class _Col2Mixin:
    """2열 차트 믹스인."""

    # Coin Chart 실시간 갱신 주기 (진행 중 봉 반영) — 사용자 결정 1초 (2026-11-23)
    _CHART_LIVE_MS = 1000
    # Coin Chart 표시 봉 수 (가로 칸 수)
    _CHART_BARS = 60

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

    # 마지막 1분 마감 봉이 이보다 오래되면 지표가 현재 값이 아님 — 정상 갱신에서는 넘지 않음 (조회 실패·차단, C2)
    _COL2_STALE_SEC = 180

    def _col2_ind(self, sym: str) -> tuple[dict, bool]:
        """2열 표시용 (지표, 현재 값 여부) — 준비 전(3열과 같은 _data_ready)이거나 봉이 멈췄으면 ({}, False).
        기존: 옛 봉으로 계산한 값·경과 시간을 현재 값처럼 표시. 표시 전용 — 엔진·1열·3열 입력은 바꾸지 않음."""
        ind = get_ind(sym)
        last = get_last_close(sym, "1m")
        ok = ind.get("_data_ready", True) and not (last and time.time() - last / 1000 > self._COL2_STALE_SEC)
        self._col2_current = ok
        return (ind, True) if ok else ({}, False)

    def _refresh_tf_buttons(self) -> None:
        """분봉 버튼 글자(방향)·색만 바꿈 — 버튼 7개는 화면 생성 때 만든 것을 재사용 (2026-12-06 A8:
        기존 갱신마다 삭제·재생성 → 버튼을 누르는 중에 갱신되면 클릭이 사라짐)."""
        ind, _ = self._col2_ind(self._sel_var.get())

        for btn, (tf_label, tf_key) in zip(self._tf_btns, self._TF_MAP):
            tf_d   = ind.get(tf_key, {})          # KeyError 방지
            arrow  = tf_d.get("dir", "↔")
            col    = tf_d.get("col", DIM_TEXT)
            if not tf_d.get("k_series"):
                arrow, col = "—", DIM_TEXT   # 봉 부족·준비 전 — MTF 탭 '데이터 부족'과 같은 표시 (기존: 노란 ↔, 2026-12-05)
            btn.configure(text=f" {tf_label}{arrow} ", fg=col, activeforeground=col)

    def _reset_tf_buttons(self) -> None:
        """분봉 버튼 방향 표시 지움 (분석 종료·STOP) — 옛 종목 화살표가 남지 않게 (2026-12-05 C8)."""
        for btn, (tf_label, _k) in zip(self._tf_btns, self._TF_MAP):
            btn.configure(text=f" {tf_label} ", fg=DIM_TEXT, activeforeground=ACCENT_BLUE)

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
            self._refresh_chart()   # 다른 탭에 있는 동안 바뀐 종목·분봉으로 즉시 (기존: 다음 1초 갱신까지 옛 차트, 2026-12-06 A1)
        elif tab == "mtf":
            self._mtf_f.pack(fill="both", expand=True)
            self._mtf_tab_btn.configure(bg=DARK_PANEL, fg=ACCENT_BLUE)
            self._show_select_guide(self._mtf_f)
            self._refresh_mtf()
        elif tab == "macro":
            self._macro_f.pack(fill="both", expand=True)
            self._macro_tab_btn.configure(bg=DARK_PANEL, fg=ACCENT_BLUE)
            self._show_select_guide(self._macro_f)
            self._refresh_macro()

    def _show_select_guide(self, frame: tk.Frame) -> None:
        """RANKING(종목 선택 전)에 MTF·Macro 탭이 빈 화면이면 Coin Chart와 같은 안내 문구 (2026-11-29).
        기존: Sort by 4TF·Sharp 전환으로 탭이 바뀌면 안내 없이 빈 화면. 종목 선택 후 첫 갱신이 프레임을 비우고 새로 만듦."""
        if getattr(self, "_app_state", "IDLE") == "RANKING" and not frame.winfo_children():
            tk.Label(frame, text="← 1열에서 코인 심볼을 클릭하세요", bg=frame.cget("bg"), fg=DIM_TEXT,
                     font=("Segoe UI", 10)).pack(expand=True)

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
            if not sym:
                return
            self._mtf_rows = self._build_mtf_rows()
        self._update_mtf(sym)

    _MTF_TF_MS = {"tf1": 60_000, "tf3": 180_000, "tf5": 300_000, "tf15": 900_000,
                  "tf1h": 3_600_000, "tf4h": 14_400_000, "tf1d": 86_400_000}

    @staticmethod
    def _mtf_prev_diff(tf_d: dict) -> float | None:
        """직전 마감 봉의 K−D (k_series·d_series는 둘 다 최신 봉에서 끝남) — 없으면 None."""
        ks, ds = tf_d.get("k_series") or [], tf_d.get("d_series") or []
        return ks[-2] - ds[-2] if len(ks) >= 2 and len(ds) >= 2 else None

    @staticmethod
    def _mtf_signal(k: float, d: float, prev_diff: float | None = None) -> tuple[int, str, str]:
        """K−D 차이·과매수/과매도로 점수·신호명·색 (방향 기준 K−D ≥ 2 = 엔진 MIN_SPREAD·_classify, 80·20 = 품질 등급 기준).
        K−D 0.5~2: 직전 봉보다 차이가 줄면 '교차 수렴 중', 교차 직후·벌어지는 중이면 '형성 중' (2026-12-07 M2 —
        기존: 모두 '수렴 중', 실측 약 20%가 실제로는 벌어지는 중). 직전 봉 값 없으면 '수렴 중'."""
        diff = k - d
        if diff >= StochRSI.MIN_SPREAD:
            if k > 80:  return +1, "과매수 진입 ⚠",       ORANGE
            if k < 20:  return +2, "과매도 골든크로스 !!",  POSITIVE
            return           +1, "골든크로스",             "#8ad7b5"
        if diff <= -StochRSI.MIN_SPREAD:
            if k > 80:  return -2, "과매수 데드크로스 !!", NEGATIVE
            if k < 20:  return -1, "과매도 데드크로스",    NEGATIVE
            return           -1, "데드크로스",             ORANGE
        if abs(diff) > 0.5:
            if prev_diff is not None and (prev_diff * diff <= 0 or abs(diff) > abs(prev_diff)):
                return 0, ("골든크로스 형성 중" if diff > 0 else "데드크로스 형성 중"), YELLOW
            return 0, ("교차 수렴 중 ↓" if diff > 0 else "교차 수렴 중 ↑"), YELLOW
        return               0, "교차 대기",               YELLOW

    @staticmethod
    def _mtf_time_text(sec: float, floor: bool) -> str:
        """경과 표시 — 엔진·백테스트 공용 elapsed 문자열과 같은 단위(방금·N분 전·N시간 전) + 화면에서만 24시간 이상 'N일 전'.
        받은 봉 전체가 같은 방향(실제 시작은 그 이전)이면 '≥' (2026-12-07)."""
        if sec < 60:      t = "방금"
        elif sec < 3600:  t = f"{int(sec // 60)}분 전"
        elif sec < 86400: t = f"{int(sec // 3600)}시간 전"
        else:             t = f"{int(sec // 86400)}일 전"
        return f"≥ {t}" if floor else t

    @staticmethod
    def _mtf_time_col(bars_ago: float, sig_col: str) -> str:
        """경과 글자 색 — 그 분봉 기준 6봉 이내 신호색, 36봉 이내 옅은 신호색, 그 외 회색
        (5분봉 = 30분·3시간 — 기존 기준. 기존은 분봉과 무관한 절대 시간이라 1분봉 30봉 지난 교차도 새 신호 색, 2026-12-07)."""
        if bars_ago <= 6:  return sig_col
        if bars_ago <= 36: return "#8ad7b5" if sig_col in (POSITIVE, "#8ad7b5") else ORANGE
        return DIM_TEXT

    def _set_mtf_time(self, row: dict, now_ms: float) -> None:
        """행 경과 시간 글자·색 — 방향 시작 시각(since)부터 지금까지."""
        if row["since"] is None:
            row["time"].configure(text="—", fg=DIM_TEXT)
            return
        ms = max(0.0, now_ms - row["since"])
        row["time"].configure(text=self._mtf_time_text(ms / 1000.0, row["floor"]),
                              fg=self._mtf_time_col(ms / self._MTF_TF_MS[row["key"]], row["sig_col"]))

    def _tick_mtf_time(self) -> None:
        """1초마다 경과 시간 글자만 다시 계산 — 데이터 갱신(11~44초 간격) 사이 1분 늦게 보이던 문제 (2026-12-07 M3)."""
        rows = getattr(self, "_mtf_rows", None)
        if not rows or not rows[0]["box"].winfo_exists():
            return
        now_ms = time.time() * 1000
        for row in rows:
            self._set_mtf_time(row, now_ms)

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
                   "time": tl, "div": dv, "sig": sg, "kv": None, "fc": DIM_TEXT,
                   "since": None, "floor": False, "sig_col": DIM_TEXT}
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
        """분봉 7행 값 갱신 (위젯 재생성 없음) — 다이버전스 설명은 행 안에 표시 (C1)."""
        ind, current = self._col2_ind(sym)
        now_ms = time.time() * 1000
        for row in self._mtf_rows:
            tf_d = ind.get(row["key"], {})                 # KeyError 방지
            if not tf_d.get("k_series"):
                # 봉 부족(StochRSI 최소 36봉 미만 — 예: 상장 36일 미만 1일봉)·데이터 준비 전 — 계산 불가.
                # 기존: K 50·D 50 '교차 대기'로 실제 값처럼 표시 (2026-11-28)
                row["sc"].configure(text=" —", fg=DIM_TEXT)
                row["dir"].configure(text="", fg=DIM_TEXT)
                row["k"].configure(text="K:   —", fg=DIM_TEXT)
                row["d"].configure(text="D:   —")
                row["since"] = None
                self._set_mtf_time(row, now_ms)
                row["div"].pack_forget()
                row["sig"].configure(text=DATA_SHORT if current else DATA_WAIT, fg=DIM_TEXT)
                row["kv"] = None
                self._draw_mtf_bar(row)
                continue
            k       = tf_d.get("k", 50.0)
            dv      = tf_d.get("d", 50.0)
            col     = tf_d.get("col", DIM_TEXT)
            div     = tf_d.get("div")
            score, sig_text, sig_col = self._mtf_signal(k, dv, self._mtf_prev_diff(tf_d))
            row["sc"].configure(text=f"[{score:+d}]" if score != 0 else "[ 0]",
                                fg=POSITIVE if score > 0 else (NEGATIVE if score < 0 else YELLOW))
            row["dir"].configure(text=tf_d.get("dir", "↔"), fg=col)
            row["k"].configure(text=f"K:{k:5.1f}", fg=col)
            row["d"].configure(text=f"D:{dv:5.1f}")
            row["since"], row["floor"], row["sig_col"] = tf_d.get("since"), tf_d.get("since_floor", False), sig_col
            self._set_mtf_time(row, now_ms)
            if div in ("bull", "bear"):
                row["div"].configure(text="⚡ 상승 다이버전스 · 가격↓ StochRSI↑ 반등 가능" if div == "bull"
                                     else "⚠ 하락 다이버전스 · 가격↑ StochRSI↓ 고점 경고",
                                     fg=POSITIVE if div == "bull" else ORANGE)
                row["div"].pack(side="right", padx=(0, 6), after=row["time"])
            else:
                row["div"].pack_forget()
            row["sig"].configure(text=sig_text, fg=sig_col)
            row["kv"], row["fc"] = k, col
            self._draw_mtf_bar(row)

        # 종합 요약 → 🎯 Macro & 4TF Entry 탭으로 이동됨

    # ─── Macro & 4TF Entry 패널 갱신 ─────────────────────────
    _MACRO_LOCAL = (("1M", "1m"), ("3M", "3m"), ("5M", "5m"), ("15M", "15m"))
    _MACRO_PEND_THR = 5.0   # 비합의 TF |K-D| ≤ 5 이고 직전 봉보다 기준 방향으로 움직이면 '교차 대기' (2026-12-08 K2)

    @staticmethod
    def _macro_toward(diff: float, prev_diff: float | None, base: str) -> bool:
        """비합의 TF의 K−D가 직전 마감 봉보다 기준 방향(▲ 커짐 · ▼ 작아짐)으로 움직이는지 — 직전 값 없으면 True(기존 판정).
        2026-12-08 K2: 기존 |K−D| ≤ 5만 보고 '교차 대기' → 실데이터 3/4 남은 1개의 52.2%가 실제로는 멀어지는 중
        (다음 3봉 안 교차: 다가가는 중 66.3% · 멀어지는 중 40.2%)."""
        if prev_diff is None:
            return True
        return diff > prev_diff if base == "▲" else diff < prev_diff

    def _refresh_macro(self) -> None:
        """Macro & 4TF Entry 탭 갱신 — 위젯은 처음 1번만 만들고 이후 글자·색·막대만 바꾼다 (2026-11-29).
        기존: 갱신마다 위젯 64~66개 삭제·재생성 → 1회 약 0.13초 화면 멈춤, Macro 탭을 보는 동안 분마다 약 3번."""
        if getattr(self, "_app_state", "IDLE") != "ANALYSIS":
            return   # 분석 중(종목 선택)일 때만 — 대기·Clear 후 탭 전환·Sort by 변경·늦은 예약이 옛 종목을 그리던 문제 (2026-11-28)
        sym = self._sel_var.get()
        w = getattr(self, "_macro_w", None)
        if not sym or not w or not w["gauge"].winfo_exists():
            # 처음·분석 패널 초기화(_clear_analysis_panels가 프레임 내용 삭제)·안내 문구 뒤 — 새로 만듦
            for c in self._macro_f.winfo_children():
                c.destroy()
            self._macro_w = None
            if not sym:
                return
            self._macro_w = self._build_macro_widgets()
        self._update_macro(sym)

    def _build_macro_widgets(self) -> dict:
        """Macro & 4TF Entry 탭 위젯 생성 (값 없이) — 값은 _update_macro가 채움. 배치·글꼴은 기존과 같음."""
        f = self._macro_f
        w: dict = {}

        # ── Section 1: MACRO TREND ──────────────────────────────
        hdr1 = tk.Frame(f, bg=DARK_HEADER, pady=6)
        hdr1.pack(fill="x")
        tk.Label(hdr1, text="MACRO TREND", bg=DARK_HEADER, fg=ACCENT_BLUE,
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=10)
        tk.Frame(f, bg="#333333", height=1).pack(fill="x")

        gf = tk.Frame(f, bg=DARK_BG, pady=6)
        gf.pack(fill="x", padx=10)
        w["gauge"] = tk.Canvas(gf, bg="#1A1A1A", height=18, highlightthickness=0)
        w["gauge"].pack(fill="x", expand=True)
        w["gauge_font"] = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        w["g_val"] = (0.0, DIM_TEXT, "")
        w["gauge"].bind("<Configure>", lambda e: self._draw_macro_gauge())

        ic_f = tk.Frame(f, bg=DARK_BG, pady=3)
        ic_f.pack(fill="x", padx=14)
        w["mac_dir"] = {}
        for tf in ("1h", "4h", "1d"):
            lb = tk.Label(ic_f, bg=DARK_BG, font=("Segoe UI", 9, "bold"))
            lb.pack(side="left", padx=(0, 20))
            w["mac_dir"][tf] = lb
        # 엔진 거시 판정(G7.5 순점수) — 이 탭의 MACRO TREND(2/3 일치, 1열 4TF 공용)와 기준이 달라 함께 표시 (F1, 2026-11-29)
        w["eng"] = tk.Label(ic_f, bg=DARK_BG, font=("Segoe UI", 8, "bold"))
        w["eng"].pack(side="right")

        # ── Section 2: 4TF COMPLETE ALIGNMENT ───────────────────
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
        w["sum_main"] = tk.Label(sum4_f, bg=DARK_BG, font=("Segoe UI", 10, "bold"))
        w["sum_main"].pack(side="left")
        w["sum_sub"] = tk.Label(sum4_f, bg=DARK_BG, font=("Consolas", 8))     # 4/4 avg · 3/4 교차 대기
        w["sum_sub"].pack(side="left")
        w["sum_stars"] = tk.Label(sum4_f, bg=DARK_BG, font=("Segoe UI", 9, "bold"))   # 단기 4TF 신선 신호
        w["sum_stars"].pack(side="right")

        # 4TF 개별 에너지 바 (1M / 3M / 5M / 15M) — grid 균등 4분할
        tk.Frame(f, bg="#2A2A2A", height=1).pack(fill="x", pady=(4, 0))
        bars_f = tk.Frame(f, bg=DARK_BG, pady=5)
        bars_f.pack(fill="x", padx=8)
        for ci in range(4):
            bars_f.columnconfigure(ci, weight=1, uniform="tf_col")
        w["cols"] = {}
        for idx, (lbl, tf) in enumerate(self._MACRO_LOCAL):
            col_f = tk.Frame(bars_f, bg=DARK_BG)
            col_f.grid(row=0, column=idx, sticky="nsew", padx=2)
            lbl_r = tk.Frame(col_f, bg=DARK_BG)
            lbl_r.pack(fill="x")
            tk.Label(lbl_r, text=lbl, bg=DARK_BG, fg=DIM_TEXT,
                     font=("Consolas", 8, "bold")).pack(side="left")
            dr = tk.Label(lbl_r, bg=DARK_BG, font=("Consolas", 8, "bold"))
            dr.pack(side="left")
            st = tk.Label(lbl_r, bg=DARK_BG, font=("Segoe UI", 8))
            st.pack(side="left")
            cv = tk.Canvas(col_f, bg="#1A1A1A", height=11, width=1, highlightthickness=0)
            cv.pack(fill="x", pady=(2, 0))
            c = {"dir": dr, "stat": st, "bar": cv, "k": None, "bc": DIM_TEXT}
            cv.bind("<Configure>", lambda e, c=c: self._draw_macro_bar(c))
            w["cols"][tf] = c

        # Entry verdict
        vd_f = tk.Frame(f, bg=DARK_BG, pady=3)
        vd_f.pack(fill="x", padx=10)
        vd_r2 = tk.Frame(vd_f, bg=DARK_BG)
        vd_r2.pack(fill="x")
        w["vd_ic"] = tk.Label(vd_r2, bg=DARK_BG, font=("Segoe UI", 10, "bold"))
        w["vd_ic"].pack(side="left")
        w["vd_tx"] = tk.Label(vd_r2, bg=DARK_BG, font=("Segoe UI", 9, "bold"))
        w["vd_tx"].pack(side="left")
        q_row = tk.Frame(vd_f, bg=DARK_BG)
        q_row.pack(fill="x")
        w["q_ic"] = tk.Label(q_row, bg=DARK_BG, font=("Segoe UI", 8))
        w["q_ic"].pack(side="left")
        w["q_tx"] = tk.Label(q_row, bg=DARK_BG, font=("Segoe UI", 8))
        w["q_tx"].pack(side="left")

        # ── Section 3: SIGNAL QUALITY ───────────────────────────
        tk.Frame(f, bg=DARK_BG, height=5).pack(fill="x")
        hdr3 = tk.Frame(f, bg=DARK_HEADER, pady=6)
        hdr3.pack(fill="x")
        tk.Label(hdr3, text="SIGNAL QUALITY", bg=DARK_HEADER, fg=ACCENT_BLUE,
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=10)
        tk.Frame(f, bg="#333333", height=1).pack(fill="x")

        sq_f = tk.Frame(f, bg=DARK_PANEL, pady=5)
        sq_f.pack(fill="x")
        r1 = tk.Frame(sq_f, bg=DARK_PANEL)
        r1.pack(fill="x", padx=10, pady=1)
        tk.Label(r1, text="Score", bg=DARK_PANEL, fg=DIM_TEXT,
                 font=("Segoe UI", 8), width=6, anchor="w").pack(side="left")
        w["sq_score"] = tk.Label(r1, bg=DARK_PANEL, font=("Consolas", 9, "bold"))
        w["sq_score"].pack(side="left")
        w["sq_dir"] = tk.Label(r1, bg=DARK_PANEL, font=("Segoe UI", 8))
        w["sq_dir"].pack(side="left")
        w["sq_agree"] = tk.Label(r1, bg=DARK_PANEL, font=("Segoe UI", 8))
        w["sq_agree"].pack(side="left")
        r2 = tk.Frame(sq_f, bg=DARK_PANEL)
        r2.pack(fill="x", padx=10, pady=1)
        tk.Label(r2, text="Fresh", bg=DARK_PANEL, fg=DIM_TEXT,
                 font=("Segoe UI", 8), width=6, anchor="w").pack(side="left")
        w["sq_stars"] = tk.Label(r2, bg=DARK_PANEL, font=("Consolas", 9, "bold"))
        w["sq_stars"].pack(side="left")
        w["sq_fresh"] = tk.Label(r2, bg=DARK_PANEL, font=("Segoe UI", 8))
        w["sq_fresh"].pack(side="left")
        w["sq_rely"] = tk.Label(r2, bg=DARK_PANEL, font=("Segoe UI", 8))
        w["sq_rely"].pack(side="left")
        return w

    def _draw_macro_gauge(self) -> None:
        """MACRO TREND 게이지 — 가운데 0, 오른쪽 상승·왼쪽 하락 + 신호 이름."""
        w = self._macro_w
        cv = w["gauge"]
        if not cv.winfo_exists():
            return
        signed, c, label = w["g_val"]
        cv.delete("all")
        width = cv.winfo_width() or 100
        label_w = w["gauge_font"].measure(label) + 12
        bar_w = max(0, width - label_w)
        mid = bar_w // 2
        cv.create_rectangle(0, 2, bar_w, 16, fill="#252525", outline="")
        filled = int(abs(signed) * mid)
        if signed >= 0:
            cv.create_rectangle(mid, 3, mid + filled, 15, fill=c, outline="")
        else:
            cv.create_rectangle(mid - filled, 3, mid, 15, fill=c, outline="")
        cv.create_line(mid, 1, mid, 17, fill=DIM_TEXT, width=1)
        cv.create_text(width - 6, 9, text=label, fill=c, anchor="e", font=w["gauge_font"])

    @staticmethod
    def _draw_macro_bar(c: dict) -> None:
        """단기 TF K 막대 (데이터 부족이면 막대 없음)."""
        cv = c["bar"]
        if not cv.winfo_exists():
            return
        cv.delete("all")
        width = cv.winfo_width() or 60
        cv.create_rectangle(0, 0, width, 11, fill="#252525", outline="")
        if c["k"] is not None:
            cv.create_rectangle(0, 1, max(2, int(width * c["k"] / 100)), 10, fill=c["bc"], outline="")

    def _update_macro(self, sym: str) -> None:  # noqa: C901
        """Macro & 4TF Entry 값 갱신 (위젯 재생성 없음)."""
        ind, current = self._col2_ind(sym)
        short_tx = DATA_SHORT if current else DATA_WAIT
        result = MacroFourTFEntry.analyze_from_ind(ind, ind.get("bpr", 0.5), ind.get("vss", 1.0))
        mt, fa, sq = result.macro_trend, result.fourtf_align, result.signal_quality
        w = self._macro_w

        # ── Section 1: MACRO TREND + 엔진 거시 판정 ──────────────
        w["g_val"] = (mt.score, mt.color, short_tx if mt.signal == DATA_SHORT else mt.signal)
        self._draw_macro_gauge()
        for tf, lbl in (("1h", "1H"), ("4h", "4H"), ("1d", "1D")):
            dr = mt.directions.get(tf, "↔")
            c  = POSITIVE if dr == "▲" else (NEGATIVE if dr == "▼" else DIM_TEXT)
            w["mac_dir"][tf].configure(text=f"{lbl} {dr}", fg=c)
        es = mt.engine_score
        gate_on = m4_use_macro()
        blocked = ("롱" if es <= -1 else "숏" if es >= 1 else "") if gate_on else ""
        if not current:
            eng_tx, eng_col = f"엔진 거시 — · {DATA_WAIT}", DIM_TEXT
        elif not gate_on:
            eng_tx, eng_col = f"엔진 거시 {es:+d}/3 · 현재 모드 미적용", DIM_TEXT
        elif blocked:
            eng_tx, eng_col = f"엔진 거시 {es:+d}/3 · {blocked} 보류", ORANGE
        else:
            eng_tx, eng_col = f"엔진 거시 {es:+d}/3 · 보류 없음", DIM_TEXT
        w["eng"].configure(text=eng_tx, fg=eng_col)

        # ── Section 2: 4TF COMPLETE ALIGNMENT ───────────────────
        cnt4  = fa.aligned_count
        base4 = fa.base_dir if fa.base_dir != "↔" else None
        side  = ("롱" if base4 == "▲" else "숏") if base4 else ""
        fr4   = fa.fresh_count
        if fa.n_valid == 0:
            w["sum_main"].configure(text=short_tx, fg=DIM_TEXT)
            w["sum_sub"].configure(text="")
            w["sum_stars"].configure(text="")
        elif cnt4 == 4:
            w["sum_main"].configure(text=f"{base4} 4/4", fg=fa.color)
            w["sum_sub"].configure(text=f"   avg +{fa.avg_spread:.1f}", fg=fa.color, font=("Consolas", 8))
            w["sum_stars"].configure(text="★" * fr4 + "☆" * (4 - fr4),
                                     fg=POSITIVE if fr4 >= 3 else (YELLOW if fr4 >= 2 else ORANGE))
        else:
            w["sum_stars"].configure(text="")
            if cnt4 == 3:
                w["sum_main"].configure(text=f"{base4} 3/4", fg=fa.color)
            else:
                # 단기 추세 중립 (같은 방향 3개 미만) — 방향별 TF 수 표시
                u4 = sum(1 for v in fa.directions.values() if v == "▲")
                d4 = sum(1 for v in fa.directions.values() if v == "▼")
                w["sum_main"].configure(text=f"↔ 단기 중립   ▲{u4} · ▼{d4}", fg=DIM_TEXT)
            w["sum_sub"].configure(text="")

        pending = ""   # 3/4일 때 남은 1개 TF가 교차 임박(|K-D| ≤ 5)이면 그 TF
        for lbl, tf in self._MACRO_LOCAL:
            c = w["cols"][tf]
            td = ind.get(TF_KEY[tf], {})
            tf_dir = fa.directions.get(tf, "↔")
            if tf_dir == "—":
                c["dir"].configure(text=" —", fg=DIM_TEXT)
                c["stat"].configure(text=" 부족", fg=DIM_TEXT)
                c["k"] = None
                self._draw_macro_bar(c)
                continue
            kv, dv = td.get("k", 50.0), td.get("d", 50.0)
            if base4 is None:
                # 단기 중립 — 맞출 기준 방향이 없어 ✓·⏳·✗ 판정 없음 (2026-12-08 K2: 기존 ⏳ 표시의 89.4%가 중립에서 나옴)
                bc, sym_, sc = DIM_TEXT, "", DIM_TEXT
            elif tf_dir == base4:
                bc, sym_, sc = fa.color, "✓", (POSITIVE if base4 == "▲" else NEGATIVE)
            elif abs(kv - dv) <= self._MACRO_PEND_THR and self._macro_toward(kv - dv, self._mtf_prev_diff(td), base4):
                bc, sym_, sc = YELLOW, "⏳", YELLOW
                if cnt4 == 3:
                    pending = lbl
            else:
                bc, sym_, sc = ORANGE, "✗", ORANGE
            c["dir"].configure(text=f" {tf_dir}", fg=POSITIVE if tf_dir == "▲" else (NEGATIVE if tf_dir == "▼" else DIM_TEXT))
            c["stat"].configure(text=f" {sym_}", fg=sc)
            c["k"], c["bc"] = kv, bc
            self._draw_macro_bar(c)
        if cnt4 == 3 and pending:
            w["sum_sub"].configure(text=f"  ⏳ {pending} 교차 대기", fg=YELLOW, font=("Segoe UI", 8))

        # Entry verdict — 4TF 정렬 사실만 표시 (진입 여부는 엔진 게이트 전체가 결정) · 엔진 거시가 그 방향을 보류하면 함께 표시
        if fa.n_valid == 0:
            vi, vt, vc = "─ ", short_tx, DIM_TEXT
        elif cnt4 == 4:
            if blocked == side:
                vi, vt, vc = "⏸", f"4TF {side} 정렬 4/4 — 엔진 거시 {side} 보류", ORANGE
            else:
                vi, vt, vc = "✅", f"4TF {side} 정렬 4/4", (POSITIVE if base4 == "▲" else NEGATIVE)
        elif cnt4 == 3:
            vi = "⏳"
            vt = f"{side} 3/4 대기 — {pending} 교차 중" if pending else f"{side} 3/4 대기"
            vc = YELLOW
        else:
            vi, vt, vc = "─ ", "대기 중", DIM_TEXT
        w["vd_ic"].configure(text=vi, fg=vc)
        w["vd_tx"].configure(text=f"  {vt}", fg=vc)

        # 1M 타점 품질 (방향 기준 K−D ≥ 2 = MTF 탭 _mtf_signal과 같은 신호명)
        t1 = ind.get("tf1", {})
        k1, d1 = t1.get("k", 50.0), t1.get("d", 50.0)
        if fa.directions.get("1m") == "—":
            q_ic, q_tx, q_cl = "─", f"1M {short_tx}", DIM_TEXT
        elif cnt4 == 4:
            # 4/4 = 1M도 기준 방향(K−D ≥ 2)과 같음 — 과매도·과매수 위치로 타점 구분
            _, sig_tx, sig_col = self._mtf_signal(k1, d1, self._mtf_prev_diff(t1))
            if base4 == "▲" and k1 < 20:   q_ic, q_tx, q_cl = "★", f"최적 타점  K:{k1:.1f}  과매도 골든크로스", POSITIVE
            elif base4 == "▼" and k1 > 80: q_ic, q_tx, q_cl = "★", f"최적 타점  K:{k1:.1f}  과매수 데드크로스", NEGATIVE
            elif base4 == "▲" and k1 > 80: q_ic, q_tx, q_cl = "⚠", f"추격 주의  K:{k1:.1f}  과매수 진입", ORANGE
            elif base4 == "▼" and k1 < 20: q_ic, q_tx, q_cl = "⚠", f"추격 주의  K:{k1:.1f}  과매도 구간", ORANGE
            else:                           q_ic, q_tx, q_cl = "○", f"양호 타점  K:{k1:.1f}  {sig_tx}", sig_col
        elif cnt4 == 3:
            if base4 == "▲" and k1 < 20:   q_ic, q_tx, q_cl = "★", f"K:{k1:.1f}  과매도 구간 — 완성 시 최적 가능", POSITIVE
            elif base4 == "▼" and k1 > 80: q_ic, q_tx, q_cl = "★", f"K:{k1:.1f}  과매수 구간 — 완성 시 최적 가능", NEGATIVE
            else:                           q_ic, q_tx, q_cl = "─", f"1M K:{k1:.1f}", DIM_TEXT
        else:
            q_ic, q_tx, q_cl = "─", f"1M K:{k1:.1f}", DIM_TEXT
        w["q_ic"].configure(text=f"     1M  {q_ic}", fg=q_cl)
        w["q_tx"].configure(text=f"  {q_tx}", fg=q_cl)

        # ── Section 3: SIGNAL QUALITY ───────────────────────────
        fr = min(7, sq.fresh_count)
        w["sq_score"].configure(text=f"{sq.score:+.2f}", fg=sq.score_color)
        w["sq_dir"].configure(text=f"  {short_tx if sq.direction == DATA_SHORT else sq.direction}", fg=sq.score_color)
        # 합의 = 전체 7TF 기준 (점수와 같은 분모) · 데이터 부족 TF가 있으면 '데이터 n/7' (2026-12-08 K3)
        data_tx = f"  · 데이터 {sq.n_valid}/7" if sq.n_valid < 7 else ""
        w["sq_agree"].configure(text=f"   Agreement  {sq.agree_n}/7  {int(sq.agree_pct * 100)}%{data_tx}",
                                fg=sq.agree_color)
        w["sq_stars"].configure(text="★" * fr + "☆" * (7 - fr), fg=sq.fresh_color)   # 전 7TF (기존 5칸 — 6·7개 표시 안 됨)
        w["sq_fresh"].configure(text=f"  {sq.fresh_count} signals", fg=sq.fresh_color)
        w["sq_rely"].configure(text=f"   Reliability  {sq.reliability}%", fg=sq.rely_color)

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

    def _tick_col2_current(self) -> None:
        """1초마다 — 현재 값 여부가 바뀐 순간 분봉 버튼·보이는 탭을 다시 그림 (조회가 멈추면 갱신 콜백도 오지 않음, C2)."""
        sym = self._sel_var.get()
        if getattr(self, "_app_state", "IDLE") != "ANALYSIS" or not sym:
            return
        was = getattr(self, "_col2_current", True)
        if self._col2_ind(sym)[1] == was:
            return
        self._refresh_tf_buttons()
        if self._cur_chart_tab == "mtf":
            self._refresh_mtf()
        elif self._cur_chart_tab == "macro":
            self._refresh_macro()

    def _chart_live_tick(self) -> None:
        """1초마다 — 분석 중이고 Coin Chart 탭이 보일 때만 다시 그려 진행 중 봉을 실시간 반영 (2026-11-23).
        차트 1회 그리기 약 3 ms (실측)."""
        try:
            if (getattr(self, "_app_state", "IDLE") == "ANALYSIS"
                    and getattr(self, "_cur_chart_tab", "chart") == "chart"
                    and self._sel_var.get()
                    and self._chart_f.winfo_ismapped()):
                self._refresh_chart()
            elif (getattr(self, "_app_state", "IDLE") == "ANALYSIS"
                    and getattr(self, "_cur_chart_tab", "chart") == "mtf"
                    and self._mtf_f.winfo_ismapped()):
                self._tick_mtf_time()   # MTF 탭 — 경과 시간 글자만 (2026-12-07 M3)
            self._tick_col2_current()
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

        chart_data = CoinChart.prepare(candles, sym, show=self._CHART_BARS)   # EMA20·EMA50(전체 봉)·VWAP·지지저항 — 마지막 60봉 (진행 중 봉 포함)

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
        # 눈금 5개 같은 자릿수 — fmt_price 자릿수가 바뀌는 경계(1·100 등)에 걸친 차트에서 '0.90000'·'1.000'처럼 섞이던 문제 (2026-12-06 A6)
        tick_dec = max([dec] + [len(s.split(".")[1]) if "." in s else 0
                                for s in (fmt_price(lo + rng * i / 4) for i in range(5))])

        def plabel(p: float, d: int) -> str:
            return f"{p:,.{min(d, 10)}f}"
        pl, pr, pt, pb = 10, 70, 24, 18   # 오른쪽 여백 = 가격 눈금·현재가 표시
        cw = W - pl - pr
        ch = H - pt - pb
        # 봉 폭 = 표시 칸 60 기준 — 봉이 적으면(신규 상장) 오른쪽(현재가 쪽)에 붙여 그림 (기존: 봉 1개가 화면 절반 폭, 2026-12-06 A9)
        bw = cw / self._CHART_BARS
        x0 = pl + (self._CHART_BARS - len(chart_data.candles)) * bw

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
            tid = cv.create_text(W - pr + 6, gy, text=plabel(gp, tick_dec), fill=DIM_TEXT,
                                 font=("Consolas", 7), anchor="w")
            tb = cv.bbox(tid)   # 실제 글꼴 크기로 판정
            if tb[1] < ly + 7 and tb[3] > ly - 7:
                cv.delete(tid)

        for i, c in enumerate(chart_data.candles):
            x   = x0 + (i + 0.5) * bw
            col = POSITIVE if c.is_bullish else NEGATIVE
            cv.create_line(x, py(c.l), x, py(c.h), fill=col, width=1)
            bdy = max(bw * 0.55, 2)
            y1, y2 = py(max(c.o, c.c)), py(min(c.o, c.c))
            if abs(y2 - y1) < 1:
                y1 -= 1
            cv.create_rectangle(x - bdy/2, y1, x + bdy/2, y2, fill=col, outline="")

        pts = [(x0 + (i + 0.5) * bw, py(v)) for i, v in enumerate(chart_data.ema20_line)]
        if len(pts) > 1:
            flat = [coord for p in pts for coord in p]
            cv.create_line(*flat, fill=ACCENT_BLUE, width=1, smooth=True)

        e50pts = [(x0 + (i + 0.5) * bw, py(v)) for i, v in enumerate(chart_data.ema50_line)]
        if len(e50pts) > 1:
            e50flat = [coord for p in e50pts for coord in p]
            cv.create_line(*e50flat, fill=YELLOW, width=1, smooth=True)

        vpts = [(x0 + (i + 0.5) * bw, py(v)) for i, v in enumerate(chart_data.vwap_line)]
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
        # 실시간 봉이 없으면(차트 WS 연결 전·끊김) 마지막 마감 봉 종가 — 현재가가 아니므로 회색 + 제목에 표시 (C5)
        is_live = candles[-1].get("live", True)
        lcol = (POSITIVE if last.is_bullish else NEGATIVE) if is_live else DIM_TEXT
        cv.create_line(pl, ly, W - pr, ly, fill=lcol, width=1, dash=(2, 2))
        cv.create_rectangle(W - pr + 2, ly - 7, W - 2, ly + 7, fill=lcol, outline="")
        # 현재가 — 눈금보다 1자리 더 (봉 사이 가격 변화가 보이게)
        cv.create_text(W - pr + 6, ly, text=plabel(last.c, max(tick_dec, dec + 1)), fill="#000000",
                       font=("Consolas", 7, "bold"), anchor="w")

        # ── 그림 영역 밖 가리기 — 세로 범위는 봉 고가·저가 기준이라, 전체 봉으로 계산한 EMA가 왼쪽 첫 봉들에서
        #    범위를 벗어나면 제목과 겹치거나 캔버스 밖으로 그려짐 (실측 5m 창 27.9%, 오른쪽 끝 10봉 0%).
        #    봉 크기는 그대로 두고 위·아래 여백을 배경색으로 덮는다 — 오른쪽 가격 눈금·현재가 영역(x ≥ W-pr)은 제외 (2026-11-26)
        bg = cv.cget("bg")
        cv.create_rectangle(0, 0, W - pr, pt - 1, fill=bg, outline="")   # 맨 위 눈금선(y=pt)·봉 고가는 남김
        cv.create_rectangle(0, H - pb + 1, W - pr, H + 1, fill=bg, outline="")   # 맨 아래 눈금선(y=H-pb)·봉 저가는 남김

        shown_t = [c["t"] for c in candles[-self._CHART_BARS:] if "t" in c]
        step_ms = self._MTF_TF_MS[dict(self._TF_MAP)[tf_label]]
        missing = (shown_t[-1] - shown_t[0]) // step_ms + 1 - len(shown_t) if shown_t else 0   # 표시 구간의 빠진 봉 수
        note = ("" if is_live else "  · 실시간 대기 — 마감 종가") + (f"  · 빠진 봉 {missing}개" if missing > 0 else "")
        cv.create_text(W // 2, 12,
                       text=f"{sym}  {tf_label}{note}",
                       fill=ORANGE if note else DIM_TEXT, font=("Segoe UI", 8))
