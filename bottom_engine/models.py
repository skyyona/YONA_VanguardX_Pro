"""
bottom/models.py
하단 거래 엔진 모듈 데이터 모델 전체
"""
from __future__ import annotations

from bottom_engine.constants import _K_EXIT_LONG_DEFAULT, _K_EXIT_SHORT_DEFAULT
from dataclasses import dataclass, field
from enum import Enum


# ── 기본 열거형 ──────────────────────────────────────────────────
class PositionSide(str, Enum):
    LONG  = "long"
    SHORT = "short"


class PositionState(str, Enum):
    IDLE    = "idle"      # 포지션 없음
    PENDING = "pending"   # 진입 주문 대기
    OPEN    = "open"      # 포지션 보유 중
    CLOSING = "closing"   # 청산 주문 진행 중
    CLOSED  = "closed"    # 청산 완료


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT  = "LIMIT"


class OrderSide(str, Enum):
    BUY  = "BUY"
    SELL = "SELL"


# ── 전략 파라미터 ─────────────────────────────────────────────────
@dataclass
class ProhibitionFlags:
    """절대 거래 금지 체크리스트 10개 항목 상태."""
    common_liq:       bool = False   # 청산 근접도 위험 구간
    common_fr:        bool = False   # FR 임계치 초과
    common_new:       bool = False   # 신규 상장 심볼 (14일 미만)
    common_hunter:    bool = False   # Player Detection 청산 헌터
    long_fomo:        bool = False   # FOMO 극단 태그 — 롱 금지
    long_short_open:  bool = True    # 숏 보유 중 동시 롱 금지 (One-way Mode 기본 활성)
    short_accum:      bool = False   # 세력 매집 태그 — 숏 금지
    short_long_open:  bool = True    # 롱 보유 중 동시 숏 금지 (One-way Mode 기본 활성)

    @classmethod
    def from_dict(cls, d: dict) -> "ProhibitionFlags":
        return cls(**{k: bool(v) for k, v in d.items() if hasattr(cls, k)})

    def to_dict(self) -> dict:
        return {f: getattr(self, f) for f in self.__dataclass_fields__}


@dataclass
class StrategyParams:
    """사용자가 전략 팝업에서 설정하는 전체 파라미터."""
    sort_mode:      str   = "24h Ticker"
    funds_pct:      int   = 100         # Designated Funds (% of portfolio)
    leverage:       int   = 10          # Applied Leverage
    stop_loss:      float = 2.5         # Stop Loss (%)
    trail_stop:     float = 1.5         # Trailing Stop (%)
    prohibition:    ProhibitionFlags = field(default_factory=ProhibitionFlags)
    use_macro:      bool             = True   # 거시적 추세(1H·4H·1D) 연동 여부
    portfolio_usdt: float            = 1000.0 # [B-1] 백테스트 기준 자본금 (실잔고 주입)
    mmr:            float            = 0.004  # [C-2] 유지증거금률 — liq_safe 산출용 (실거래 get_mmr 주입)
    m4_rsi_vol_mult:   float         = 1.5    # G1 거래량 확인 배수 (진입봉 vol ≥ avg × mult)
    phase1_timeout_bars: int         = 0      # Phase1 Time-out (5m봉 수, 0=비활성)
    # 전략 팝업 Stoch RSI 스크롤바 (5m K) — 진입 허용 한도(G_K, None=모드 기본값)·익절 기준선(KD-EXIT)
    k_long_entry:  float | None      = None   # 롱 진입 허용: 다이버전스 때 K ≤ 이 값
    k_short_entry: float | None      = None   # 숏 진입 허용: 다이버전스 때 K ≥ 이 값
    k_long_exit:   float             = _K_EXIT_LONG_DEFAULT    # 롱 익절: K가 이 값 하향 돌파
    k_short_exit:  float             = _K_EXIT_SHORT_DEFAULT   # 숏 익절: K가 이 값 상향 돌파

    @classmethod
    def from_applied_params(cls, d: dict, sort_mode: str = "24h Ticker") -> "StrategyParams":
        p = cls()
        p.sort_mode      = sort_mode
        p.funds_pct      = int(d.get("funds", 100))
        p.leverage       = int(d.get("leverage", 10))
        p.stop_loss      = float(d.get("sl", 2.5))
        p.trail_stop     = float(d.get("trail", 1.5))
        p.prohibition    = ProhibitionFlags.from_dict(d.get("prohibited", {}))
        p.use_macro      = bool(d.get("use_macro", True))
        p.m4_rsi_vol_mult    = float(d.get("m4_rsi_vol_mult", 1.5))
        p.phase1_timeout_bars = int(d.get("phase1_timeout_bars", 0))
        p.k_long_entry  = None if d.get("k_long_entry")  is None else float(d["k_long_entry"])
        p.k_short_entry = None if d.get("k_short_entry") is None else float(d["k_short_entry"])
        p.k_long_exit   = float(d.get("k_long_exit",  _K_EXIT_LONG_DEFAULT))
        p.k_short_exit  = float(d.get("k_short_exit", _K_EXIT_SHORT_DEFAULT))
        return p


# ── 주문 ─────────────────────────────────────────────────────────
@dataclass
class Order:
    """거래소에 전송할 주문 정보."""
    symbol:     str
    side:       OrderSide
    order_type: OrderType       = OrderType.MARKET
    quantity:   float           = 0.0
    price:      float | None    = None   # LIMIT 주문 시 사용
    leverage:   int             = 10
    stop_loss_pct:  float       = 2.5
    trail_stop_pct: float       = 1.5
    reduce_only:    bool        = False


@dataclass
class OrderResult:
    """주문 실행 결과."""
    success:   bool
    order_id:  str   = ""
    fill_price: float = 0.0
    quantity:   float = 0.0
    error:     str   = ""


# ── 포지션 ───────────────────────────────────────────────────────
@dataclass
class Position:
    """보유 중인 포지션 상태."""
    symbol:        str
    side:          PositionSide
    state:         PositionState   = PositionState.IDLE
    entry_price:   float           = 0.0
    quantity:      float           = 0.0
    leverage:      int             = 10
    stop_loss_pct: float           = 2.5
    trail_stop_pct: float          = 1.5
    trailing_high: float           = 0.0   # 롱: 최고가 추적 (SL 이동 기준)
    trailing_low:  float           = 0.0   # 숏: 최저가 추적
    current_sl:    float           = 0.0   # 현재 SL 가격
    pnl_pct:       float           = 0.0
    pnl_usdt:      float           = 0.0
    phase:         int             = 1     # 멀티페이즈: 1=초기SL, 2=BEP이동, 3=트레일링
    partial_closed:     bool       = False  # Phase3 50% 부분 청산 완료 여부
    partial_in_progress: bool      = False  # 부분 청산 API 호출 진행 중 (중복 호출 방지)
    exit_price:    float           = 0.0   # 청산 체결가 (CLOSED 시 기록)
    exit_reason:   str             = ""    # 청산 사유 (CLOSED 시 기록)
    entry_time:    float           = 0.0   # 진입 체결 시각 (unix timestamp)
    exit_time:     float           = 0.0   # 청산 체결 시각 (unix timestamp)
    # 실측 슬리피지 기록 (+ = 불리: 롱 고가 매수·저가 매도 / 숏 저가 매도·고가 매수)
    signal_mark:        float        = 0.0   # 진입 판단 시 마크가 (0 = 미상, 재시작 복구 포지션)
    entry_slip_pct:     float | None = None  # 진입 체결가 vs signal_mark (%)
    exit_trigger_price: float        = 0.0   # 청산 기준가: SL·트레일링 발동가 또는 청산 판단 시 마크가 (0 = 미상)
    exit_slip_pct:      float | None = None  # 청산 체결가 vs exit_trigger_price (%)


# ── 리스크 체크 ──────────────────────────────────────────────────
@dataclass
class RiskCheckResult:
    """리스크 관리자 검증 결과."""
    allowed:  bool
    reason:   str  = ""   # 거부 사유 (allowed=False 시)


# ── 백테스팅 결과 ─────────────────────────────────────────────────
@dataclass
class BacktestTrade:
    """백테스팅 단일 거래 기록."""
    entry_time:  int    # Unix ms
    exit_time:   int
    side:        str
    entry_price: float
    exit_price:  float
    pnl_pct:     float
    pnl_usdt:    float
    exit_reason: str    # "SL" | "BEP-SL" | "PARTIAL" | "TRAIL" | "KD-EXIT" | "LIQD" | "FORCE" | "BACKSTOP"
    qty_ratio:   float = 1.0  # 포지션 수량 비율 — 건수·승률 가중용 (pnl_pct에 재적용 금지)


@dataclass
class BacktestResult:
    """백테스팅 전체 결과."""
    symbol:       str
    sort_mode:    str
    period_days:  int
    total_trades: float     = 0.0   # qty_ratio 가중 합계 (정수 포지션 수와 일치하지 않을 수 있음)
    win_trades:   float     = 0.0
    loss_trades:  float     = 0.0
    win_rate:     float     = 0.0    # %
    total_return: float     = 0.0    # %
    max_profit:   float     = 0.0    # %
    max_drawdown: float     = 0.0    # % (MDD)
    avg_profit:   float     = 0.0    # %
    avg_loss:     float     = 0.0    # %
    trades:       list[BacktestTrade] = field(default_factory=list)
    long_ratio_coverage: float = 0.0
    # ── 아래 2개: 스윕 집계용 1R 단일 소스 (BacktestRunner.run 이 주입) ──
    l_eff:     float = 0.0   # 유효 레버리지 — R-cap(8%) 반영 후 실제 적용값
    one_r_pct: float = 0.0   # 1R (%) = sl_used × l_eff. 0.0 = 미산출(데이터 부족 조기 반환)

