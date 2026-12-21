"""
middle/widget/shared_context.py
공유 컨텍스트 — DataManager 싱글톤 + 헬퍼 함수 단일 정의

순환 import 없이 panel_col1/col2/col3/middle_panel 모두에서 import 가능.
middle_panel.py __init__에서 _data_mgr, _bl_mgr 설정.
"""
from __future__ import annotations

# ── DataManager / BlacklistManager 싱글톤 참조 ───────────────
_data_mgr = None
_bl_mgr   = None

# ── 실데이터 전용 헬퍼 함수 ──────────────────────────────────

def is_blacklisted(symbol: str) -> bool:
    """블랙리스트 등록 여부 — 하단 엔진 진입 차단용. 매니저 없으면 False."""
    if _bl_mgr is not None:
        return _bl_mgr.is_blacklisted(symbol)
    return False


def blacklist_problem() -> str:
    """블랙리스트 보호 이상 사유 ("" = 정상) — 매니저 미생성(import·생성 실패) 또는 파일 로드 실패·일부 손실·
    손상 백업 남음(Blacklist_Backup 확인 필요)·저장 실패 (BlacklistManager.load_error)."""
    if _bl_mgr is None:
        return "블랙리스트 미로드"
    return _bl_mgr.load_error


MAX_SPREAD_PCT = 0.2   # 배정 차단 기준 — 최근 10분 호가 스프레드 중앙값(%) (2026-10-26 실측 상위100 최대 0.0945%)


def get_wide_spread(symbol: str) -> float | None:
    """호가 스프레드 중앙값(%)이 MAX_SPREAD_PCT 초과면 그 값, 아니면 None (표본·매니저 없음 포함)."""
    if _data_mgr is None:
        return None
    med = _data_mgr.get_spread_median(symbol)
    return med if med is not None and med > MAX_SPREAD_PCT else None


def get_ind(symbol: str) -> dict:
    """실데이터 DataManager에서 지표 반환. DataManager 없으면 빈 dict."""
    if _data_mgr is not None:
        return _data_mgr.get_ind(symbol)
    return {}


def engine_atr_band(mode: str = "Volatility") -> tuple[float, float] | None:
    """같은 이름 엔진 모드의 G4 ATR% 허용 범위 — data_manager.engine_atr_band 단일 정의. 매니저 없으면 None."""
    if _data_mgr is not None:
        return _data_mgr.engine_atr_band(mode)
    return None


def engine_k_gate(mode: str = "4TF Optimization") -> tuple[float, float] | None:
    """같은 이름 엔진 모드의 G_K 5분 K 기준 (롱 최대, 숏 최소) — data_manager.engine_k_gate 단일 정의. 매니저 없으면 None."""
    if _data_mgr is not None:
        return _data_mgr.engine_k_gate(mode)
    return None


def bars_ready(symbol: str) -> bool:
    """봉 지표(ATR% 등)가 실제 값인지 — data_manager.bars_ready 단일 정의. 매니저 없으면 False."""
    if _data_mgr is not None:
        return _data_mgr.bars_ready(symbol)
    return False


def ind_ready(symbol: str) -> bool:
    """채점용 지표가 실제 값인지 — data_manager.ind_ready 단일 정의. 매니저 없으면 False."""
    if _data_mgr is not None:
        return _data_mgr.ind_ready(symbol)
    return False


def fr_ready(symbol: str) -> bool:
    """Newly Listed 채점·생애주기용 지표가 실제 값인지 — data_manager.fr_ready 단일 정의. 매니저 없으면 False."""
    if _data_mgr is not None:
        return _data_mgr.fr_ready(symbol)
    return False


def get_forecast(symbol: str) -> dict | None:
    """가격 예고 기록 — data_manager.get_forecast 단일 정의. 매니저 없거나 계산 전이면 None."""
    if _data_mgr is not None:
        return _data_mgr.get_forecast(symbol)
    return None


def forecast_enabled() -> bool:
    """가격 예고 판정식(forecast_params.json) 사용 가능 여부."""
    return _data_mgr is not None and _data_mgr._forecaster.ok


def get_player(symbol: str):
    """Player Detection 결과(TagDetectionResult) — data_manager.get_player 단일 정의. 매니저·지표 없으면 None."""
    if _data_mgr is not None:
        return _data_mgr.get_player(symbol)
    return None


def get_listing_days(symbol: str) -> int:
    """상장 경과일 — 1열 행·Newly Listed와 같은 정의 (거래량 상위 200 밖 포함). 매니저 없거나 미상이면 0."""
    if _data_mgr is not None:
        return _data_mgr.get_listing_days(symbol)
    return 0


def get_player_map(symbols: list[str] | None = None) -> dict:
    """Player 감지 맵 {symbol: {tags, direction, has_rise, has_decline}} — symbols(1열 표시 목록) 또는 랭킹 풀.
    매니저 없으면 빈 dict."""
    if _data_mgr is not None:
        return _data_mgr.get_player_map(symbols)
    return {}


def get_row(symbol: str) -> tuple | None:
    """종목 하나의 1열 행(11-tuple) — data_manager.get_row 단일 정의 (거래량 상위 200 밖 포함). 없으면 None."""
    if _data_mgr is not None:
        return _data_mgr.get_row(symbol)
    return None


def get_rows(symbols: list[str]) -> dict[str, tuple]:
    """여러 종목의 1열 행 — data_manager.get_rows 단일 정의 (설정 파일 1회 읽기). 매니저 없으면 빈 dict."""
    if _data_mgr is not None:
        return _data_mgr.get_rows(symbols)
    return {}


def request_detail(symbol: str) -> None:
    """엔진·배정 종목 상세 데이터 즉시 갱신 요청 — 하단 엔진 폴링용.
    화면 선택 종목(request_selected)은 바꾸지 않는다 — 엔진 1분 요청이 선택을 엔진 종목으로 덮어 다른 종목을 보는 동안
    2열·3열이 갱신 대상에서 빠지던 문제 (2026-12-05 C8). 갱신 내용(_refresh_detail)은 기존과 같음."""
    if _data_mgr is not None:
        _data_mgr.refresh_detail_now(symbol)


def pin_engine_symbol(symbol: str) -> None:
    """거래 엔진 종목 고정("" = 해제) — WS 봉 마감 수신이 중단 모듈 클릭으로 바뀌지 않게 함."""
    if _data_mgr is not None:
        _data_mgr.set_engine_symbol(symbol)


def set_assigned_symbol(symbol: str) -> None:
    """하단에 배정한 종목("" = 해제) 지표·봉 갱신 유지 — data_manager.set_assigned_symbol 단일 정의 (F1).
    매니저가 없거나 이 기능이 없는 매니저(기존 테스트용 가짜 매니저)면 아무것도 하지 않음."""
    fn = getattr(_data_mgr, "set_assigned_symbol", None)
    if fn is not None:
        fn(symbol)


def get_last_close(symbol: str, tf: str) -> int:
    """캐시된 마지막 마감 봉 close_time(ms) — 엔진 봉 마감 반영 확인용. 없으면 0."""
    if _data_mgr is not None:
        return _data_mgr.get_last_close(symbol, tf)
    return 0


def refresh_detail_now(symbol: str) -> None:
    """쿨다운 없이 즉시 상세 갱신 — 엔진 봉 마감 대기 중 WS 미도착 보완용."""
    if _data_mgr is not None:
        _data_mgr.refresh_detail_now(symbol)


def generate_ohlcv(symbol: str, n: int = 60, interval: str = "5m") -> list:
    """실데이터 DataManager에서 OHLCV 반환. interval 미지정 시 5m 기본값."""
    if _data_mgr is not None:
        return _data_mgr.get_ohlcv(symbol, interval, n)
    return []


def get_chart_bars(symbol: str, interval: str) -> list:
    """2열 Coin Chart용 봉 (마감 봉 + 진행 중 봉, 화면 스레드 조회 없음) — data_manager.get_chart_bars 단일 정의. 매니저 없으면 []."""
    if _data_mgr is not None:
        return _data_mgr.get_chart_bars(symbol, interval)
    return []


def set_chart_symbol(symbol: str) -> None:
    """2열 Coin Chart 실시간 WS가 따라갈 종목 = 2열이 그리는 화면 선택 종목 — data_manager.set_chart_symbol 단일 정의."""
    if _data_mgr is not None:
        _data_mgr.set_chart_symbol(symbol)


def engine_gates(symbol: str, mode: str, ind: dict) -> dict | None:
    """3열 '엔진 판단'용 엔진 방향 게이트(G0·G2·G7.5) 판정 — data_manager.engine_gates 단일 정의.
    매니저가 없거나 이 기능이 없는 매니저(기존 테스트용 가짜 매니저)면 None — 엔진 판정 없이 에너지·장 단계만 표시."""
    fn = getattr(_data_mgr, "engine_gates", None)
    return fn(symbol, mode, ind) if fn is not None else None


def deriv_ready(symbol: str) -> dict[str, bool]:
    """3열 파생 분석 항목별(fr·ls·oi) 실제 값 여부 — data_manager.deriv_ready 단일 정의.
    매니저가 없거나 이 기능이 없는 매니저(기존 테스트용 가짜 매니저)면 모두 False (기본값을 측정값처럼 표시하지 않음)."""
    fn = getattr(_data_mgr, "deriv_ready", None)
    return fn(symbol) if fn is not None else {"fr": False, "ls": False, "oi": False, "oi_1h": False}


def funding_interval_hours(symbol: str) -> int:
    """펀딩비 정산 간격(시간) — data_manager.funding_interval_hours 단일 정의.
    매니저가 없거나 이 기능이 없는 매니저(기존 테스트용 가짜 매니저)면 바이낸스 기본 8."""
    fn = getattr(_data_mgr, "funding_interval_hours", None)
    return fn(symbol) if fn is not None else 8


def listing_age_hours(symbol: str) -> float | None:
    """상장 후 경과 시간(시간), 미상이면 None — data_manager.listing_age_hours 단일 정의.
    매니저가 없거나 이 기능이 없는 매니저(기존 테스트용 가짜 매니저)면 None."""
    fn = getattr(_data_mgr, "listing_age_hours", None)
    return fn(symbol) if fn is not None else None


def m4_use_macro() -> bool:
    """1열 Sort by와 이름이 같은 엔진 모드의 use_macro(G7.5 거시 게이트 적용 여부) — data_manager._m4_use_macro 단일 정의
    (1열 M4 준비 '거시차단'과 같은 기준). 매니저 없으면 False."""
    if _data_mgr is not None:
        return _data_mgr._m4_use_macro()
    return False


def _live_ranking() -> list:
    """실데이터 DataManager에서 랭킹 반환. DataManager 없으면 빈 리스트."""
    return _data_mgr.get_ranking_rows() if _data_mgr is not None else []


def get_vol_rank(symbol: str) -> int:
    """현재 24h 거래량 순위 (5초 시세 갱신마다 재계산되는 _vol_rank) — 지표 캐시 생성 시 고정된 ind["volume"]["rank"] 대신
    (2026-11-16 T3). 매니저 없거나 순위 없음 → 999."""
    if _data_mgr is None:
        return 999
    return _data_mgr._vol_rank.get(symbol, 999)


def get_ticker_info(sym: str) -> tuple[float, int] | None:
    """심볼의 (24h 변동률%, 거래량 순위) 반환. DataManager 없거나 심볼 없으면 None."""
    if _data_mgr is None:
        return None
    tkr = _data_mgr._tkr_map.get(sym)
    if tkr is None:
        return None
    rank = _data_mgr._vol_rank.get(sym, 999)
    return tkr.price_change_pct, rank
