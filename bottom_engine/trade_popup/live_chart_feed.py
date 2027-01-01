"""
bottom_engine/trade_popup/live_chart_feed.py
거래 팝업 실시간 차트 봉 — 하단 전용 (2027-01-01 하단 재배치 2안)

마감 봉: 팝업을 열 때 REST klines 1회 (1·3·5·15분 × 150봉, 가중치 2 × 4 = 8)
진행 중 봉·이후 마감 봉: 중단 모듈 WebSocketKlines를 하단 전용 인스턴스로 그대로 사용 (수정 없음, 가중치 0)
엔진·백테스트 판단은 지금처럼 중단 캐시의 마감 봉 기준 — 이 봉은 화면 표시 전용.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request

from middle.data.websocket_klines import WebSocketKlines

TFS = ("1m", "3m", "5m", "15m")
_LIMIT = 150                 # 표시용 봉 수 (limit 100~499 = 가중치 2)
_RETRY_SEC = 30.0            # REST 실패 뒤 다시 받기까지 대기
_LIVE_STALE_SEC = 10.0       # 진행 중 봉 수신이 이보다 오래 없으면 '수신 대기'
_KLINES_URL = "https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval={i}&limit={n}"


class LiveChartFeed:
    """한 종목의 1·3·5·15분 봉 (마감 봉 + 진행 중 봉). 화면 스레드는 bars()·status()만 읽는다."""

    def __init__(self, symbol: str, tick_size_fn: "callable | None" = None) -> None:
        self.symbol = symbol
        self.tick_size = 0.0                       # PRICE_FILTER tickSize — 0 = 아직 모름
        self._tick_size_fn = tick_size_fn
        self._lock = threading.Lock()
        self._bars: dict[str, dict[int, dict]] = {tf: {} for tf in TFS}   # tf → {봉 시작 ms: 봉}
        self._fail_ts: dict[str, float] = {}
        self._fetching: set[str] = set()
        self._last_live = 0.0
        self._stopped = False
        self._ws = WebSocketKlines(on_closed=self._on_closed, on_live=self._on_live)

    # ── 시작·종료 ─────────────────────────────────────────────
    def start(self) -> None:
        self._ws.start(self.symbol)
        threading.Thread(target=self._fetch_all, daemon=True).start()

    def stop(self) -> None:
        self._stopped = True
        self._ws.stop()

    # ── 화면 스레드 조회 ───────────────────────────────────────
    def bars(self, tf: str) -> list[dict]:
        """시간 순 봉 목록 {t, T, o, h, l, c, live} — 없으면 [] (REST 실패 뒤 _RETRY_SEC 지나면 다시 받음)."""
        with self._lock:
            out = [self._bars[tf][t] for t in sorted(self._bars[tf])][-_LIMIT:]
            retry = (not out and tf not in self._fetching
                     and time.time() - self._fail_ts.get(tf, 0.0) >= _RETRY_SEC)
            if retry:
                self._fetching.add(tf)
        if retry and not self._stopped:
            threading.Thread(target=self._fetch_tf, args=(tf,), daemon=True).start()
        return [dict(b) for b in out]

    def status(self) -> str:
        """'live' = 진행 중 봉 수신 중 / 'wait' = 연결·수신 대기."""
        return "live" if time.time() - self._last_live < _LIVE_STALE_SEC else "wait"

    # ── REST 마감 봉 ───────────────────────────────────────────
    def _fetch_all(self) -> None:
        if self._tick_size_fn is not None:
            try:
                self.tick_size = float(self._tick_size_fn(self.symbol) or 0.0)
            except Exception:
                self.tick_size = 0.0
        for tf in TFS:
            if self._stopped:
                return
            with self._lock:
                if tf in self._fetching:
                    continue
                self._fetching.add(tf)
            self._fetch_tf(tf)

    def _fetch_tf(self, tf: str) -> None:
        rows: list = []
        try:
            url = _KLINES_URL.format(s=self.symbol, i=tf, n=_LIMIT)
            with urllib.request.urlopen(url, timeout=5) as resp:
                rows = json.loads(resp.read().decode("utf-8"))
        except Exception:
            rows = []
        now_ms = int(time.time() * 1000)
        with self._lock:
            self._fetching.discard(tf)
            if not rows:
                self._fail_ts[tf] = time.time()
                return
            book = self._bars[tf]
            for r in rows:
                t = int(r[0])
                if t in book:          # WS가 먼저 넣은 봉이 더 최신
                    continue
                book[t] = {"t": t, "T": int(r[6]), "o": float(r[1]), "h": float(r[2]),
                           "l": float(r[3]), "c": float(r[4]), "live": int(r[6]) >= now_ms}
            self._trim(book)

    # ── WebSocket (중단 WebSocketKlines 콜백, 수신 스레드) ───────
    def _on_closed(self, sym: str, tf: str, bar) -> None:
        self._put(sym, tf, bar, live=False)

    def _on_live(self, sym: str, tf: str, bar) -> None:
        self._last_live = time.time()
        self._put(sym, tf, bar, live=True)

    def _put(self, sym: str, tf: str, bar, live: bool) -> None:
        if sym != self.symbol or tf not in self._bars:
            return
        with self._lock:
            book = self._bars[tf]
            book[bar.open_time] = {"t": bar.open_time, "T": bar.close_time, "o": bar.open, "h": bar.high,
                                   "l": bar.low, "c": bar.close, "live": live}
            if not live:   # 마감 봉이 오면 그 전 봉들의 '진행 중' 표시는 남지 않게
                for t, b in book.items():
                    if t < bar.open_time and b["live"]:
                        b["live"] = False
            self._trim(book)

    @staticmethod
    def _trim(book: dict) -> None:
        extra = len(book) - (_LIMIT + 10)
        if extra > 0:
            for t in sorted(book)[:extra]:
                del book[t]
