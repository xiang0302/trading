import json
from datetime import datetime, timezone, timedelta
import numpy as np
import pandas as pd
import yfinance as yf

from scanner import (
    load_universe,
    calculate_indicators,
    evaluate_setup,
    filter_correlated_candidates,
    SECTOR_ETF,
    FORECAST_DAYS,
    SL_SWING_LOOKBACK,
    SL_ATR_MIN_MULT,
    SL_ATR_MAX_MULT,
    TP_RESIST_LOOKBACK,
    MIN_NATURAL_RR,
    MIN_WIN_RATE,
    MIN_EV_R,
    TOP_N_SIGNALS,
    BOOTSTRAP_LOOKBACK,
    VIX_CAUTION_LEVEL,
    CORR_LOOKBACK,
    MAX_PAIRWISE_CORR,
    MAX_DOWNSIDE_CORR,
)

BACKTEST_PERIOD = "3y"
INITIAL_CAPITAL = 100000.0
RISK_PER_TRADE_PCT = 0.02
ROUND_TRIP_FEE = 3.0
SLIPPAGE_PCT = 0.0005
MAX_CONCURRENT_POS = TOP_N_SIGNALS
MAX_SINGLE_POS_CAPITAL_PCT = 1.0 / MAX_CONCURRENT_POS


def estimate_target_upside_pct(df: pd.DataFrame, signal_idx: int) -> float | None:
    start = max(0, signal_idx - BOOTSTRAP_LOOKBACK)
    hist_high = df["High"].iloc[start : signal_idx + 1].values
    hist_close = df["Close"].iloc[start : signal_idx + 1].values
    if len(hist_close) < 40 + FORECAST_DAYS:
        return None

    upside_ratios = []
    for i in range(len(hist_close) - FORECAST_DAYS):
        c0 = hist_close[i]
        if c0 <= 0:
            continue
        future_max = np.max(hist_high[i + 1 : i + 1 + FORECAST_DAYS])
        upside_ratios.append((future_max - c0) / c0)

    if len(upside_ratios) < 20:
        return None
    return float(np.percentile(upside_ratios, 70))


def estimate_historical_edge(df: pd.DataFrame, signal_idx: int, entry_price: float, stop_loss: float, take_profit: float) -> tuple[float, float] | None:
    """快速历史滚动 10 日路径估算胜率与期望 R，用于与 scanner.py 的胜率/EV 门槛对齐。"""
    risk_per_share = entry_price - stop_loss
    if risk_per_share <= 0:
        return None
    rr = (take_profit - entry_price) / risk_per_share
    sl_ratio = stop_loss / entry_price
    tp_ratio = take_profit / entry_price

    start = max(0, signal_idx - BOOTSTRAP_LOOKBACK)
    closes = df["Close"].iloc[start : signal_idx + 1].values
    highs = df["High"].iloc[start : signal_idx + 1].values
    lows = df["Low"].iloc[start : signal_idx + 1].values
    n = len(closes) - FORECAST_DAYS
    if n < 20:
        return None

    realized_rs = []
    for i in range(n):
        c0 = closes[i]
        if c0 <= 0:
            continue
        win_lows = lows[i + 1 : i + 1 + FORECAST_DAYS] / c0
        win_highs = highs[i + 1 : i + 1 + FORECAST_DAYS] / c0
        sl_hits = np.flatnonzero(win_lows <= sl_ratio)
        tp_hits = np.flatnonzero(win_highs >= tp_ratio)
        first_sl = int(sl_hits[0]) if sl_hits.size > 0 else FORECAST_DAYS + 1
        first_tp = int(tp_hits[0]) if tp_hits.size > 0 else FORECAST_DAYS + 1
        if first_tp < first_sl:
            realized_rs.append(rr)
        elif first_sl <= first_tp and first_sl <= FORECAST_DAYS:
            realized_rs.append(-1.0)
        else:
            end_ratio = closes[i + FORECAST_DAYS] / c0
            realized_rs.append((end_ratio - 1.0) * entry_price / risk_per_share)

    if len(realized_rs) < 20:
        return None
    arr = np.array(realized_rs, dtype=float)
    win_rate = float(np.mean(arr > 0) * 100.0)
    ev_r = float(np.mean(arr))
    return win_rate, ev_r


def simulate_trade(df: pd.DataFrame, signal_idx: int, current_equity: float, check_edge: bool = True) -> dict | None:
    entry_idx = signal_idx + 1
    if entry_idx >= len(df):
        return None

    sig_row = df.iloc[signal_idx]
    entry_row = df.iloc[entry_idx]

    atr = float(sig_row["ATR"])
    if pd.isna(atr) or atr <= 0:
        return None

    raw_entry = float(entry_row["Open"])
    if pd.isna(raw_entry) or raw_entry <= 0:
        return None

    entry_price = raw_entry * (1.0 + SLIPPAGE_PCT)

    sl_start = max(0, signal_idx - SL_SWING_LOOKBACK + 1)
    swing_low = float(df["Low"].iloc[sl_start : signal_idx + 1].min())
    struct_sl = swing_low - 0.25 * atr
    sl_floor = entry_price - SL_ATR_MAX_MULT * atr
    sl_ceil = entry_price - SL_ATR_MIN_MULT * atr
    stop_loss = max(sl_floor, min(sl_ceil, struct_sl))

    risk_per_share = entry_price - stop_loss
    if risk_per_share <= 0:
        return None

    upside_pct_70 = estimate_target_upside_pct(df, signal_idx)
    if upside_pct_70 is None or upside_pct_70 <= 0:
        return None
    target_70 = entry_price * (1.0 + upside_pct_70)

    tp_start = max(0, signal_idx - TP_RESIST_LOOKBACK + 1)
    recent_high = float(df["High"].iloc[tp_start : signal_idx + 1].max())
    if recent_high > entry_price and recent_high < target_70:
        take_profit = recent_high
        tp_basis = "RESISTANCE"
    else:
        take_profit = target_70
        tp_basis = "DIST_70"

    reward_per_share = take_profit - entry_price
    if reward_per_share <= 0:
        return None

    planned_rr = reward_per_share / risk_per_share
    if planned_rr < MIN_NATURAL_RR:
        return None

    if check_edge:
        edge = estimate_historical_edge(df, signal_idx, entry_price, stop_loss, take_profit)
        if edge is None:
            return None
        est_wr, est_ev = edge
        if est_wr < MIN_WIN_RATE or est_ev < MIN_EV_R:
            return None

    risk_budget = current_equity * RISK_PER_TRADE_PCT
    usable_risk = max(0.0, risk_budget - ROUND_TRIP_FEE)
    shares_by_risk = int(usable_risk // risk_per_share)
    max_single_capital = current_equity * MAX_SINGLE_POS_CAPITAL_PCT
    shares_by_cap = int(max_single_capital // entry_price)
    shares = min(shares_by_risk, shares_by_cap)
    if shares <= 0:
        return None

    actual_risk_budget = shares * risk_per_share + ROUND_TRIP_FEE

    exit_price = None
    exit_reason = "TIME_STOP"
    exit_idx = min(entry_idx + FORECAST_DAYS - 1, len(df) - 1)

    for day_idx in range(entry_idx, exit_idx + 1):
        bar = df.iloc[day_idx]
        bar_open = float(bar["Open"])
        bar_high = float(bar["High"])
        bar_low = float(bar["Low"])

        if bar_open <= stop_loss:
            exit_price = bar_open * (1.0 - SLIPPAGE_PCT)
            exit_reason = "GAP_SL"
            exit_idx = day_idx
            break

        if bar_open >= take_profit:
            exit_price = bar_open * (1.0 - SLIPPAGE_PCT)
            exit_reason = "GAP_TP"
            exit_idx = day_idx
            break

        hit_sl = bar_low <= stop_loss
        hit_tp = bar_high >= take_profit

        if hit_sl:
            exit_price = stop_loss * (1.0 - SLIPPAGE_PCT)
            exit_reason = "SL"
            exit_idx = day_idx
            break
        if hit_tp:
            exit_price = take_profit * (1.0 - SLIPPAGE_PCT)
            exit_reason = "TP"
            exit_idx = day_idx
            break

    if exit_price is None:
        exit_price = float(df.iloc[exit_idx]["Close"]) * (1.0 - SLIPPAGE_PCT)
        exit_reason = "TIME_STOP"

    gross_pnl = (exit_price - entry_price) * shares
    net_pnl = gross_pnl - ROUND_TRIP_FEE
    realized_r = net_pnl / actual_risk_budget if actual_risk_budget > 0 else 0.0

    return {
        "entry_date": df.index[entry_idx].strftime("%Y-%m-%d"),
        "exit_date": df.index[exit_idx].strftime("%Y-%m-%d"),
        "entry_price": round(entry_price, 2),
        "stop_loss": round(stop_loss, 2),
        "take_profit": round(take_profit, 2),
        "tp_basis": tp_basis,
        "planned_rr": round(planned_rr, 2),
        "exit_price": round(exit_price, 2),
        "shares": shares,
        "position_value": round(shares * entry_price, 2),
        "equity_at_entry": round(current_equity, 2),
        "exit_reason": exit_reason,
        "net_pnl": round(net_pnl, 2),
        "realized_r": round(realized_r, 3),
        "hold_days": exit_idx - entry_idx + 1,
    }


def is_correlated_with_open(
    sym: str,
    open_tickers: list[str],
    sub_dfs: dict[str, pd.DataFrame],
    sub_spy: pd.DataFrame | None
) -> bool:
    if not open_tickers or sym not in sub_dfs:
        return False

    ret60_sym = sub_dfs[sym]["LogReturn"].dropna().tail(CORR_LOOKBACK)
    ret252_sym = sub_dfs[sym]["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK)

    spy_down_dates = None
    if sub_spy is not None and "LogReturn" in sub_spy.columns:
        spy_ret = sub_spy["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK)
        down_mask = spy_ret < -0.005
        if int(down_mask.sum()) >= 20:
            spy_down_dates = spy_ret.index[down_mask]

    for held_sym in open_tickers:
        if held_sym not in sub_dfs:
            continue
        ret60_held = sub_dfs[held_sym]["LogReturn"].dropna().tail(CORR_LOOKBACK)
        aligned = pd.concat([ret60_sym, ret60_held], axis=1).dropna()
        if len(aligned) >= 30:
            corr = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
            if not pd.isna(corr) and corr > MAX_PAIRWISE_CORR:
                return True

        if spy_down_dates is not None:
            ret252_held = sub_dfs[held_sym]["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK)
            aligned_down = pd.concat([ret252_sym, ret252_held], axis=1).dropna()
            aligned_down = aligned_down.loc[aligned_down.index.isin(spy_down_dates)]
            if len(aligned_down) >= 18:
                down_corr = float(aligned_down.iloc[:, 0].corr(aligned_down.iloc[:, 1]))
                if not pd.isna(down_corr) and down_corr > MAX_DOWNSIDE_CORR:
                    return True

    return False


def compute_stats(trades: list[dict], period_years: float = 0.0) -> dict:
    if not trades:
        return {"count": 0}

    pnls = np.array([t["net_pnl"] for t in trades], dtype=float)
    rs = np.array([t["realized_r"] for t in trades], dtype=float)
    rrs = np.array([t["planned_rr"] for t in trades], dtype=float)
    holds = np.array([t["hold_days"] for t in trades], dtype=float)

    wins = pnls > 0
    losses = pnls < 0
    win_rate = float(np.mean(wins) * 100)
    avg_r = float(np.mean(rs))

    gross_win = float(np.sum(pnls[wins])) if np.any(wins) else 0.0
    gross_loss = float(np.abs(np.sum(pnls[losses]))) if np.any(losses) else 0.0
    profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else float("inf")

    max_consec_loss = 0
    cur_consec = 0
    for r in rs:
        if r < 0:
            cur_consec += 1
            max_consec_loss = max(max_consec_loss, cur_consec)
        else:
            cur_consec = 0

    equity_curve = INITIAL_CAPITAL + np.cumsum(pnls)
    peaks = np.maximum.accumulate(np.insert(equity_curve, 0, INITIAL_CAPITAL))[1:]
    drawdowns = (equity_curve - peaks) / peaks
    max_dd_pct = float(np.min(drawdowns) * 100) if len(drawdowns) > 0 else 0.0

    # 年化收益率 (CAGR) 与卡玛比率 (Calmar Ratio = CAGR / |MaxDD|)
    if period_years <= 0:
        try:
            d0 = datetime.strptime(trades[0]["entry_date"], "%Y-%m-%d")
            d1 = datetime.strptime(trades[-1]["exit_date"], "%Y-%m-%d")
            period_years = max(0.1, (d1 - d0).days / 365.25)
        except Exception:
            period_years = 1.0

    ending_eq = float(equity_curve[-1])
    total_return_ratio = max(0.01, ending_eq / INITIAL_CAPITAL)
    cagr_pct = (total_return_ratio ** (1.0 / period_years) - 1.0) * 100.0
    calmar = round(cagr_pct / abs(max_dd_pct), 2) if max_dd_pct < 0 else (float("inf") if cagr_pct > 0 else 0.0)

    n = len(trades)
    tp_hits = sum(1 for t in trades if t["exit_reason"] in ("TP", "GAP_TP"))
    sl_hits = sum(1 for t in trades if t["exit_reason"] in ("SL", "GAP_SL"))
    time_exits = sum(1 for t in trades if t["exit_reason"] == "TIME_STOP")

    return {
        "count": n,
        "win_rate_pct": round(win_rate, 1),
        "avg_r": round(avg_r, 3),
        "avg_planned_rr": round(float(np.mean(rrs)), 2),
        "avg_hold_days": round(float(np.mean(holds)), 1),
        "total_net_pnl": round(float(np.sum(pnls)), 2),
        "ending_equity": round(ending_eq, 2),
        "cagr_pct": round(cagr_pct, 2),
        "calmar_ratio": calmar,
        "profit_factor": profit_factor,
        "max_consec_losses": max_consec_loss,
        "max_drawdown_pct": round(max_dd_pct, 2),
        "tp_hit_pct": round(tp_hits / n * 100, 1),
        "sl_hit_pct": round(sl_hits / n * 100, 1),
        "time_stop_pct": round(time_exits / n * 100, 1),
        "gap_sl_count": sum(1 for t in trades if t["exit_reason"] == "GAP_SL"),
    }


def run_random_baseline(dfs: dict, base_equity: float, target_count: int, strategy_avg_r: float = 0.0, n_trials: int = 500) -> dict:
    if target_count <= 0 or not dfs:
        return {
            "trials": 0, "pool_size": 0, "avg_win_rate_pct": 0.0,
            "avg_r": 0.0, "p95_r": 0.0, "strategy_percentile_pct": 0.0, "beats_95pct_random": False
        }

    pool_rs = []
    pool_wins = []
    rng_pool = np.random.default_rng(seed=2026)
    syms = sorted(dfs.keys())
    sample_cap = max(target_count * 12, 1500)
    per_sym_step = max(1, (len(syms) * 500) // sample_cap)

    for sym in syms:
        df = dfs[sym]
        if len(df) < 220:
            continue
        indices = np.arange(200, len(df) - 1, per_sym_step)
        for idx in indices:
            res = simulate_trade(df, int(idx), base_equity, check_edge=False)
            if res is not None:
                pool_rs.append(res["realized_r"])
                pool_wins.append(1.0 if res["net_pnl"] > 0 else 0.0)

    if len(pool_rs) < max(20, target_count):
        return {
            "trials": 0, "pool_size": len(pool_rs), "avg_win_rate_pct": 0.0,
            "avg_r": 0.0, "p95_r": 0.0, "strategy_percentile_pct": 0.0, "beats_95pct_random": False
        }

    pool_rs_arr = np.array(pool_rs, dtype=float)
    pool_wins_arr = np.array(pool_wins, dtype=float)
    n_pool = len(pool_rs_arr)

    trial_avg_rs = np.empty(n_trials, dtype=float)
    trial_wrs = np.empty(n_trials, dtype=float)
    for t in range(n_trials):
        picks = rng_pool.choice(n_pool, size=target_count, replace=False)
        trial_avg_rs[t] = float(np.mean(pool_rs_arr[picks]))
        trial_wrs[t] = float(np.mean(pool_wins_arr[picks]) * 100.0)

    p95_r = float(np.percentile(trial_avg_rs, 95))
    pct_rank = float(np.mean(trial_avg_rs < strategy_avg_r) * 100.0)

    return {
        "trials": n_trials,
        "pool_size": n_pool,
        "target_trades_per_trial": target_count,
        "avg_win_rate_pct": round(float(np.mean(trial_wrs)), 1),
        "avg_r": round(float(np.mean(trial_avg_rs)), 3),
        "p95_r": round(p95_r, 3),
        "strategy_percentile_pct": round(pct_rank, 1),
        "beats_95pct_random": bool(strategy_avg_r > p95_r),
    }


def main():
    universe = load_universe()
    all_tickers = sorted({t for tickers in universe.values() for t in tickers})
    etf_tickers = list(SECTOR_ETF.values())
    download_tickers = sorted(set(all_tickers + etf_tickers + ["SPY", "^VIX"]))

    print(f"正在下载 {len(all_tickers)} 只成分股、11 个行业 ETF、SPY 及 ^VIX 过去 {BACKTEST_PERIOD} 日线数据...")
    raw_data = yf.download(
        tickers=download_tickers,
        period=BACKTEST_PERIOD,
        interval="1d",
        group_by="ticker",
        auto_adjust=True,
        threads=True,
        progress=False,
    )

    lvl0 = raw_data.columns.get_level_values(0)
    spy_df = None
    spy_bull_map = {}
    if "SPY" in lvl0:
        spy_raw = raw_data["SPY"].dropna(subset=["Open", "High", "Low", "Close"]).copy()
        if len(spy_raw) >= 200:
            spy_df = calculate_indicators(spy_raw)
            spy_bull_map = (spy_df["Close"] > spy_df["SMA200"]).to_dict()

    vix_map = {}
    if "^VIX" in lvl0:
        vix_raw = raw_data["^VIX"].dropna(subset=["Close"]).copy()
        vix_map = vix_raw["Close"].to_dict()

    sector_etf_dfs = {}
    for sec, etf_sym in SECTOR_ETF.items():
        if etf_sym in lvl0:
            etf_raw = raw_data[etf_sym].dropna(subset=["Open", "High", "Low", "Close"]).copy()
            if len(etf_raw) >= 50:
                sector_etf_dfs[sec] = calculate_indicators(etf_raw)

    dfs = {}
    ticker_sector = {}
    for sector, tickers in universe.items():
        for sym in tickers:
            ticker_sector[sym] = sector
            if sym not in lvl0:
                continue
            df = raw_data[sym].dropna(subset=["Open", "High", "Low", "Close"]).copy()
            if len(df) < 220:
                continue
            dfs[sym] = calculate_indicators(df)

    if not dfs:
        print("未能获取到有效行情数据，请检查网络后重试。")
        return

    all_dates = sorted({dt for df in dfs.values() for dt in df.index[200:-1]})

    current_equity = INITIAL_CAPITAL
    open_positions = []
    executed_trades = []
    skipped_high_risk_days = 0
    skipped_corr_count = 0

    for dt in all_dates:
        dt_str = dt.strftime("%Y-%m-%d")

        still_open = []
        for p in open_positions:
            # 仅结算已严格在前一交易日平仓的头寸，避免当日平仓收益与板块占用被开盘前提前释放
            if p["exit_date"] < dt_str:
                current_equity += p["net_pnl"]
            else:
                still_open.append(p)
        open_positions = still_open

        if len(open_positions) >= MAX_CONCURRENT_POS:
            continue

        spy_bull = bool(spy_bull_map.get(dt, True))
        vix_val = vix_map.get(dt, np.nan)
        vix_high = bool(not pd.isna(vix_val) and float(vix_val) > VIX_CAUTION_LEVEL)

        if not spy_bull and vix_high:
            skipped_high_risk_days += 1
            continue
        elif not spy_bull or vix_high:
            min_score = 70.0
        else:
            min_score = 60.0

        held_tickers = [p["ticker"] for p in open_positions]
        held_ticker_set = set(held_tickers)
        seen_sectors = {p["sector"] for p in open_positions}

        sub_spy = spy_df.loc[:dt] if spy_df is not None else None
        daily_cands = []
        sub_dfs_for_date = {}

        for sym, df in dfs.items():
            if sym in held_ticker_set or dt not in df.index:
                continue
            sec = ticker_sector.get(sym, "")
            if sec in seen_sectors:
                continue
            idx = df.index.get_loc(dt)
            if isinstance(idx, slice) or idx < 200 or idx >= len(df) - 1:
                continue

            sub_df = df.iloc[: idx + 1]
            sec_etf = sector_etf_dfs.get(sec)
            sub_sec = sec_etf.loc[:dt] if sec_etf is not None else None
            score, _ = evaluate_setup(sub_df, spy_df=sub_spy, sector_df=sub_sec)
            if score >= min_score:
                sub_dfs_for_date[sym] = sub_df
                daily_cands.append({
                    "ticker": sym,
                    "sector": sec,
                    "tech_score": score,
                    "idx": idx,
                })

        if not daily_cands:
            continue

        for held_sym in held_tickers:
            if held_sym in dfs and dt in dfs[held_sym].index:
                h_idx = dfs[held_sym].index.get_loc(dt)
                if not isinstance(h_idx, slice):
                    sub_dfs_for_date[held_sym] = dfs[held_sym].iloc[: h_idx + 1]

        filtered_cands, _ = filter_correlated_candidates(daily_cands, sub_dfs_for_date, spy_df=sub_spy, max_select=None)

        for cand in filtered_cands:
            if len(open_positions) >= MAX_CONCURRENT_POS:
                break
            if cand["sector"] in seen_sectors:
                continue

            if is_correlated_with_open(cand["ticker"], held_tickers, sub_dfs_for_date, sub_spy):
                skipped_corr_count += 1
                continue

            res = simulate_trade(dfs[cand["ticker"]], cand["idx"], current_equity)
            if res is None:
                continue

            res["ticker"] = cand["ticker"]
            res["sector"] = cand["sector"]
            res["tech_score"] = cand["tech_score"]
            res["spy_bull"] = spy_bull
            res["vix_at_signal"] = round(float(vix_val), 2) if not pd.isna(vix_val) else None

            executed_trades.append(res)
            open_positions.append({
                "ticker": cand["ticker"],
                "sector": cand["sector"],
                "exit_date": res["exit_date"],
                "net_pnl": res["net_pnl"],
            })
            held_tickers.append(cand["ticker"])
            seen_sectors.add(cand["sector"])

    total_years = max(0.1, (all_dates[-1] - all_dates[0]).days / 365.25) if len(all_dates) >= 2 else 1.0
    overall = compute_stats(executed_trades, period_years=total_years)
    bull_stats = compute_stats([t for t in executed_trades if t["spy_bull"]], period_years=total_years)
    bear_stats = compute_stats([t for t in executed_trades if not t["spy_bull"]], period_years=total_years)

    # 样本内外分段对照（最近 365 天为样本外 OOS，之前为样本内 IS）
    oos_split_date = ""
    in_sample_stats = {"count": 0}
    out_of_sample_stats = {"count": 0}
    if all_dates:
        oos_cutoff = all_dates[-1] - timedelta(days=365)
        oos_split_date = oos_cutoff.strftime("%Y-%m-%d")
        is_years = max(0.1, (oos_cutoff - all_dates[0]).days / 365.25)
        oos_years = max(0.1, (all_dates[-1] - oos_cutoff).days / 365.25)
        is_trades = [t for t in executed_trades if t["entry_date"] < oos_split_date]
        oos_trades = [t for t in executed_trades if t["entry_date"] >= oos_split_date]
        in_sample_stats = compute_stats(is_trades, period_years=is_years)
        out_of_sample_stats = compute_stats(oos_trades, period_years=oos_years)

    baseline = run_random_baseline(
        dfs, INITIAL_CAPITAL, overall.get("count", 0),
        strategy_avg_r=overall.get("avg_r", 0.0), n_trials=500
    )
    alpha_r = round(overall.get("avg_r", 0.0) - baseline.get("avg_r", 0.0), 3)

    myt_tz = timezone(timedelta(hours=8))
    report = {
        "generated_at": datetime.now(myt_tz).strftime("%Y-%m-%d %H:%M:%S MYT"),
        "mode": "natural_structure_sl_tp_vix_regime_corr_dynamic_equity_calmar_oos",
        "assumptions": {
            "initial_capital": INITIAL_CAPITAL,
            "risk_per_trade_pct": RISK_PER_TRADE_PCT * 100,
            "dynamic_equity_sizing": True,
            "max_single_pos_capital_pct": round(MAX_SINGLE_POS_CAPITAL_PCT * 100, 1),
            "round_trip_fee": ROUND_TRIP_FEE,
            "slippage_pct_per_side": SLIPPAGE_PCT * 100,
            "max_hold_days": FORECAST_DAYS,
            "max_concurrent_positions": MAX_CONCURRENT_POS,
            "min_natural_rr": MIN_NATURAL_RR,
            "vix_caution_level": VIX_CAUTION_LEVEL,
        },
        "filters_triggered": {
            "skipped_high_risk_days": skipped_high_risk_days,
            "skipped_correlated_entries": skipped_corr_count,
        },
        "overall": overall,
        "oos_split_date": oos_split_date,
        "in_sample": in_sample_stats,
        "out_of_sample": out_of_sample_stats,
        "random_baseline": baseline,
        "alpha_vs_random_r": alpha_r,
        "spy_above_sma200": bull_stats,
        "spy_below_sma200": bear_stats,
        "recent_trades_sample": executed_trades[-20:],
    }

    with open("backtest_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n================ 历史回测结果汇总（含卡玛比率 + 样本内外分段） ================")
    print(f"总交易笔数: {overall.get('count', 0)} | 真实胜率: {overall.get('win_rate_pct', 0)}%")
    print(f"平均自然盈亏比: {overall.get('avg_planned_rr', 0)}:1 | 单笔平均期望: {overall.get('avg_r', 0)}R | PF: {overall.get('profit_factor', 0)}")
    print(f"期末权益: ${overall.get('ending_equity', INITIAL_CAPITAL)} | 年化CAGR: {overall.get('cagr_pct', 0)}% | 最大回撤: {overall.get('max_drawdown_pct', 0)}% | 卡玛比率: {overall.get('calmar_ratio', 0)}")
    print(f"结局分布: 止盈 {overall.get('tp_hit_pct', 0)}% | 止损 {overall.get('sl_hit_pct', 0)}% | 到期平仓 {overall.get('time_stop_pct', 0)}% | 跳空穿仓 {overall.get('gap_sl_count', 0)} 次")
    print(f"风控拦截: 高危熔断跳过 {skipped_high_risk_days} 个交易日 | 跨日相关性拦截 {skipped_corr_count} 次")
    print("---------------------------------------------------------------------")
    print(f"[样本内 IS < {oos_split_date}] 笔数: {in_sample_stats.get('count', 0)} | 胜率: {in_sample_stats.get('win_rate_pct', 0)}% | 均值: {in_sample_stats.get('avg_r', 0)}R | 卡玛: {in_sample_stats.get('calmar_ratio', 0)}")
    print(f"[样本外 OOS >= {oos_split_date}] 笔数: {out_of_sample_stats.get('count', 0)} | 胜率: {out_of_sample_stats.get('win_rate_pct', 0)}% | 均值: {out_of_sample_stats.get('avg_r', 0)}R | 卡玛: {out_of_sample_stats.get('calmar_ratio', 0)}")
    print(f"[随机对照基准 x{baseline.get('trials', 0)}] 均胜率: {baseline.get('avg_win_rate_pct', 0)}% | 均值: {baseline.get('avg_r', 0)}R | 95%分位: {baseline.get('p95_r', 0)}R | 策略分位: {baseline.get('strategy_percentile_pct', 0)}% | 显著胜出: {'是' if baseline.get('beats_95pct_random') else '否'}")
    print("=====================================================================")
    print("明细已保存至 backtest_report.json")


if __name__ == "__main__":
    main()
