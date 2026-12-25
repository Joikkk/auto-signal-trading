export type Market = "crypto" | "idx";
export type StrategyType = "scalping" | "intraday" | "breakout" | "swing" | "trend_1d" | "trend_4h" | "smc_ob";
export type ScoreMode = "combined" | "technical" | "context";
export type ValidityStatus = "IDEAL" | "LATE" | "MISSED" | "INVALIDATED" | "EXPIRED";

export interface ObWatchlistRow {
  zone_key: string;
  symbol: string;
  tf_pair: "D1_H1" | "H4_M15" | "H1_M5";
  engine?: "V1_Pivot" | "V2_LuxAlgo";
  direction: "BULLISH" | "BEARISH";
  htf_ob_high: number;
  htf_ob_low: number;
  htf_bos_swing: number;
  ema21_flag?: "NORMAL" | "CAUTION";
  status: "WATCHLIST" | "PREPARE_FOR_ENTRY" | "SIGNAL_ENTRY";
  entry_count: number;
  htf_ob_ts_ms?: number | null;
  htf_bos_ts_ms?: number | null;
  refined_ob_high: number | null;
  refined_ob_low: number | null;
  refined_source: "LTF_OB" | "HTF_MID_50" | null;
  last_price: number | null;
  created_at: string;
  updated_at: string;
}

export interface SmcProfileMeta {
  profile_id:
    | "PIVOT_50_BEP"
    | "LUX_100_OFF"
    | "LUX_50_BEP"
    | "LUX_50_BEP_V4L"
    | "LUX_50_RR3_OFF_V4L"
    | "LUX_100_RR3_ON_V4L";
  layer_id?: string;
  engine: "V1_Pivot" | "V2_LuxAlgo";
  tf_pair: "D1_H1" | "H4_M15";
  track: "B";
  order_type: "LIMIT";
  sl_mode: "SL_50_ATR" | "SL_100_ATR";
  tp_mode: "TP_RR_3" | "TP_RR_5";
  cancel_mode?: "ttl" | "conditional";
  multi_layer?: boolean;
  bep_enabled: boolean;
  bep_trigger_r: number | null;
  bep_trigger_price: number | null;
  bep_sl_price: number | null;
  limit_ttl_bars: number | null;
  limit_ttl_minutes: number;
  ltf_minutes: number;
  tp_fee_pct: number;
  sl_fee_pct: number;
  ema21_flag: "NORMAL";
  htf_ob_low?: number;
  htf_ob_high?: number;
  htf_ob_ts_ms?: number | null;
  refined_low?: number;
  refined_high?: number;
  refined_source?: "LTF_OB" | "HTF_MID_50";
}

export interface AssetRow {
  id: string;
  market: Market;
  symbol: string;
  base_code: string;
  display_name: string;
  sector: string | null;
  tick_size: number | null;
  is_liquid: boolean;
  is_syariah: boolean;
  is_fca: boolean;
  last_price: number | null;
  price_change_24h_pct: number | null;
  avg_daily_value: number | null;
}

export interface RuleCheck {
  group: string;
  label: string;
  passed: boolean;
  weight_in_combined: number;
}

export interface ChartZoneOverlay {
  low: number;
  high: number;
  strength: number;
  is_major?: boolean;
}

export interface SignalRow {
  id: string;
  asset_id: string;
  market: Market;
  strategy_type: StrategyType;
  direction: "LONG" | "SHORT";
  timeframe: string;
  strategy_version: string;
  is_delayed_beta: boolean;
  confidence_score: number;
  tech_score: number;
  context_score: number;
  context_available?: boolean;
  tier?: "signal" | "watchlist";
  meta_prob?: number | null;
  signal_close_price: number;
  entry_min: number;
  entry_max: number;
  stop_loss: number;
  tp1: number;
  tp2: number;
  tp3: number;
  initial_rr: number;
  validity_status: ValidityStatus;
  live_rr: number | null;
  price_deviation_pct: number | null;
  candle_time: string;
  data_delay_seconds: number;
  expires_at: string;
  rule_breakdown: {
    strategy_version?: string;
    pipeline?: string;
    method_scores?: { technical: number; context: number; combined: number };
    technical_sub_scores?: Record<string, number>;
    context_sub_scores?: Record<string, number | string | null>;
    plan?: {
      entry_style?: string;
      headroom_r?: number | null;
      rr_net?: number | null;
    };
    smc_profile?: SmcProfileMeta;
    checks?: RuleCheck[];
  };
  chart_overlays: {
    support_zones?: ChartZoneOverlay[];
    resistance_zones?: ChartZoneOverlay[];
    signal_candle_ts?: number;
    pattern_points?: Array<{ ts: number; price: number }>;
  };
  is_next_day_plan: boolean;
  created_at: string;
  assets?: AssetRow | null;
}

export interface ScoreCalibrationRow {
  market: Market;
  strategy_type: StrategyType;
  strategy_version: string;
  score_low: number;
  score_high: number;
  n: number;
  tp1_first_rate: number | null;
  expectancy_r: number | null;
  computed_at: string;
}

export interface ActiveTradeRow {
  id: string;
  user_id: string;
  signal_id: string | null;
  asset_id: string;
  market: Market;
  strategy_type: string;
  direction: "LONG" | "SHORT";
  actual_entry_price: number;
  locked_sl: number;
  locked_tp1: number;
  locked_tp2: number;
  locked_tp3: number;
  position_size: number | null;
  leverage: number;
  liquidation_price: number | null;
  status: "OPEN" | "HIT_TP1" | "HIT_TP2" | "HIT_TP3" | "HIT_SL" | "CLOSED_MANUAL";
  has_reversal_warning: boolean;
  reversal_note: string | null;
  close_price: number | null;
  realized_pnl_pct: number | null;
  notes: string | null;
  opened_at: string;
  closed_at: string | null;
  assets?: { symbol: string; base_code: string; last_price: number | null } | null;
}

export interface InboxRow {
  id: string;
  category: "NEW_SIGNAL" | "ACTIVE_TRADE" | "DAILY_DIGEST" | "SYSTEM";
  market: Market | null;
  signal_id: string | null;
  active_trade_id: string | null;
  title: string;
  body: string;
  is_read: boolean;
  created_at: string;
}

export interface IdxFundamentalRow {
  asset_id: string;
  per: number | null;
  pbv: number | null;
  roe_pct: number | null;
  der: number | null;
  npm_pct: number | null;
  eps_growth_yoy_pct: number | null;
  revenue_growth_yoy_pct: number | null;
  dividend_yield_pct: number | null;
  fundamental_score: number | null;
  completeness_ratio: number | null;
  data_source: string;
  fiscal_period: string | null;
}

export type ObRadarTfGroup = "2H" | "H4" | "D1";
export type ObRadarReactionState = "IN_RANGE" | "BOUNCE" | "BOUNCE_WITH_CHOCH" | "BROKEN";

export interface ObRadarRow {
  radar_key: string;
  ob_id: string;
  symbol: string;
  tf_group: ObRadarTfGroup;
  htf: "2h" | "4h" | "1d";
  ltf: "15m" | "1h";
  direction: "BULLISH" | "BEARISH";
  ob_score: number;
  sources_hit: string[];
  reaction_state: ObRadarReactionState;
  is_breaker: boolean;
  ob_low: number;
  ob_high: number;
  origin_ts_ms: number;
  last_price: number | null;
  htf_atr: number | null;
  ltf_atr: number | null;
  bounce_atr_dist: number | null;
  choch_level: number | null;
  choch_ts_ms: number | null;
  choch_atr_dist: number | null;
  trend_label: "UP" | "DOWN" | "SIDEWAYS";
  ema_21: number | null;
  ema_50: number | null;
  ema_200: number | null;
  ema_alignment: string | null;
  adx: number | null;
  plus_di: number | null;
  minus_di: number | null;
  adx_regime: string | null;
  ichimoku_json: {
    tenkan?: number;
    kijun?: number;
    senkou_a?: number;
    senkou_b?: number;
    price_vs_kumo?: string;
    kumo_bias?: string;
    kumo_twist?: string;
    tk_cross?: string;
    context?: string;
  } | null;
  stoch_rsi_k: number | null;
  stoch_rsi_d: number | null;
  stoch_rsi_label: "OVERSOLD" | "OVERBOUGHT" | "NEUTRAL";
  context_hint: string;
  checklist_json?: {
    tf_group?: string;
    tf_pair?: string;
    ob_score?: string;
    sources_hit?: string[];
    hit_sources?: string[];
    first_hit_ob_id?: string | null;
    reaction_state?: string;
    is_breaker?: boolean;
    choch_state?: string;
    choch_score?: number;
    choch_badge?: "1/2" | "2/2" | null;
    choch_sources?: string[];
    htf_choch?: {
      level: number;
      ts_ms: number;
      atr_dist?: number;
      method?: string;
      tf?: string;
    } | null;
    ltf_choch?: {
      level: number;
      ts_ms: number;
      atr_dist?: number;
      method?: string;
      tf?: string;
    } | null;
    first_choch?: {
      level: number;
      ts_ms: number;
      atr_dist?: number;
      method?: string;
    } | null;
    archived_chochs?: Array<{
      level: number;
      ts_ms: number;
      atr_dist?: number;
      status?: string;
      bos_level?: number | null;
      bos_ts_ms?: number | null;
    }>;
    rearmed_after_bos?: boolean;
    trend?: string;
    ema_alignment?: string;
    ichimoku_context?: string;
    adx?: number;
    plus_di?: number;
    minus_di?: number;
    stoch_rsi?: string;
    context_hint?: string;
    ltf_ob?: ObRadarBoxPayload | null;
    ltf_ob_boxes?: ObRadarBoxPayload[];
    htf_ob_boxes?: ObRadarBoxPayload[];
    htf_merged_obs?: ObRadarBoxPayload[];
    hit_merged_boxes?: ObRadarBoxPayload[];
    context_ob_boxes?: ObRadarBoxPayload[];
  } | null;
  updated_at: string;
}

export interface ObRadarBoxPayload {
  ob_id?: string;
  low: number;
  high: number;
  direction: "BULLISH" | "BEARISH";
  origin_ts_ms?: number | null;
  ob_score?: number;
  source?: string;
  subtype?: string | null;
  source_tag?: string;
  sources_hit?: string[];
  subtypes?: string[];
  is_breaker?: boolean;
  is_locked_first_hit?: boolean;
  trimmed?: boolean;
  raw_low?: number;
  raw_high?: number;
  is_post_choch_fresh?: boolean;
  is_fresh?: boolean;
  overlaps_with?: string[];
  overlap_tags?: string[];
  overlap_note?: string;
  box_scope?: string;
}

