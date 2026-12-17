import json
from datetime import datetime, timezone, timedelta
import numpy as np
import pandas as pd
import yfinance as yf

from scanner import (
    load_universe,
    calculate_indicators,
    evaluate_setup,
    SECTOR_ETF,
    FORECAST_DAYS,
    SL_SWING_LOOKBACK,
    SL_ATR_MIN_MULT,
    SL_ATR_MAX_MULT,
    TP_RESIST_LOOKBACK,
    MIN_NATURAL_RR,
    TOP_N_SIGNALS,
    BOOTSTRAP_LOOKBACK,
)

# 回测参数（与实盘对齐）
BACKTEST_PERIOD = "3y"
INITIAL_CAPITAL = 100000.0
RISK_PER_TRADE_PCT = 0.02       # 每笔交易风险占总本金 2%
ROUND_TRIP_FEE = 3.0            # 双边固定手续费（下单 $1.50 + 卖出 $1.50）
SLIPPAGE_PCT = 0.0005           # 单边千分之 0.5 滑点缓冲
MAX_CONCURRENT_POS = TOP_N_SIGNALS
MAX_SINGLE_POS_CAPITAL_PCT = 1.0 / MAX_CONCURRENT_POS  # 单股最多占用总本金 20%


def estimate_target_upside_pct(df: pd.DataFrame, signal_idx: int) -> float | None:
    """
    使用 signal_idx 之前近 252 个交易日的真实 10 日最大向上振幅 70% 分位，
    作为快速且无未来函数的蒙特卡洛 70% 分位上沿近似。
    """
    start = max(0, signal_idx - BOOTSTRAP_LOOKBACK)
    hist_high = df["High"].iloc[start : signal_idx + 1].values
    hist_close = df["Close"].iloc[start : signal_idx + 1].values
    if len(hist_close) < 40 + FORECAST_DAYS:
        return None

    upside_ratios = []
    # 只用历史已完整结束的 10 日窗口，严禁未来函数
    for i in range(len(hist_close) - FORECAST_DAYS):
        c0 = hist_close[i]
        if c0 <= 0:
            continue
        future_max = np.max(hist_high[i + 1 : i + 1 + FORECAST_DAYS])
        upside_ratios.append((future_max - c0) / c0)

    if len(upside_ratios) < 20:
        return None
    return float(np.percentile(upside_ratios, 70))


def simulate_trade(df: pd.DataFrame, signal_idx: int, risk_budget: float) -> dict | None:
    """
    在 signal_idx 收盘发出信号，次日（signal_idx + 1）开盘买入。
    采用与新版 scanner.py 一致的自然结构止损/止盈定价：
    - 止损：近 10 日波段低点 - 0.25×ATR，限制在 [1.0×ATR, 2.0×ATR]
    - 止盈：历史 10 日上行 70% 分位与近 40 日前高阻力（取更保守者），绝不强凑 2.0R
    - 过滤：自然盈亏比 >= MIN_NATURAL_RR (1.5)
    - 仓位：按 2% 风险预算反推，并受单股资金上限（总本金均分 20%）截断
    """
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

    # 1. 自然结构止损（与 scanner.py 对齐）
    sl_start = max(0, signal_idx - SL_SWING_LOOKBACK + 1)
    swing_low = float(df["Low"].iloc[sl_start : signal_idx + 1].min())
    struct_sl = swing_low - 0.25 * atr
    sl_floor = entry_price - SL_ATR_MAX_MULT * atr
    sl_ceil = entry_price - SL_ATR_MIN_MULT * atr
    stop_loss = max(sl_floor, min(sl_ceil, struct_sl))

    risk_per_share = entry_price - stop_loss
    if risk_per_share <= 0:
        return None

    # 2. 自然目标止盈（与 scanner.py 对齐，绝不强凑 2.0R）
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

    # 3. 股数计算：受单笔 2% 风险预算 与 单股 20% 本金上限 双重约束
    usable_risk = max(0.0, risk_budget - ROUND_TRIP_FEE)
    shares_by_risk = int(usable_risk // risk_per_share)
    max_single_capital = INITIAL_CAPITAL * MAX_SINGLE_POS_CAPITAL_PCT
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

        # 1. 隔夜跳空低开直接打穿止损：按真实开盘价成交（亏损可能大于 -1R）
        if bar_open <= stop_loss:
            exit_price = bar_open * (1.0 - SLIPPAGE_PCT)
            exit_reason = "GAP_SL"
            exit_idx = day_idx
            break

        # 2. 隔夜跳空高开越过止盈：按开盘价止盈
        if bar_open >= take_profit:
            exit_price = bar_open * (1.0 - SLIPPAGE_PCT)
            exit_reason = "GAP_TP"
            exit_idx = day_idx
            break

        # 3. 盘中同时触及止损与止盈：保守假设先触发止损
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

    # 4. 持有满 FORECAST_DAYS 未触发止盈/止损：收盘时间止损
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
        "exit_reason": exit_reason,
        "net_pnl": round(net_pnl, 2),
        "realized_r": round(realized_r, 3),
        "hold_days": exit_idx - entry_idx + 1,
    }


def compute_stats(trades: list[dict]) -> dict:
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
        "profit_factor": profit_factor,
        "max_consec_losses": max_consec_loss,
        "max_drawdown_pct": round(max_dd_pct, 2),
        "tp_hit_pct": round(tp_hits / n * 100, 1),
        "sl_hit_pct": round(sl_hits / n * 100, 1),
        "time_stop_pct": round(time_exits / n * 100, 1),
        "gap_sl_count": sum(1 for t in trades if t["exit_reason"] == "GAP_SL"),
    }


def run_random_baseline(dfs: dict, risk_budget: float, target_count: int, strategy_avg_r: float = 0.0, n_trials: int = 500) -> dict:
    """
    随机对照实验（默认 500 轮）：先预计算同一批股票在可行日期上的自然定价交易池，
    再进行 500 次等笔数随机抽样，输出策略相对随机分布的分位排名（需超过 95% 才具备初步统计显著性）。
    """
    if target_count <= 0 or not dfs:
        return {
            "trials": 0, "pool_size": 0, "avg_win_rate_pct": 0.0,
            "avg_r": 0.0, "p95_r": 0.0, "strategy_percentile_pct": 0.0, "beats_95pct_random": False
        }

    # 预计算有效候选交易池（避免 500 轮重复计算滚动窗口，速度提升数十倍）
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
            res = simulate_trade(df, int(idx), risk_budget)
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
    download_tickers = sorted(set(all_tickers + etf_tickers + ["SPY"]))

    print(f"正在下载 {len(all_tickers)} 只成分股、11 个行业 ETF 及 SPY 过去 {BACKTEST_PERIOD} 日线数据...")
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
    risk_budget = INITIAL_CAPITAL * RISK_PER_TRADE_PCT

    open_positions = []  # [{"ticker": sym, "sector": sec, "exit_date": "YYYY-MM-DD"}]
    executed_trades = []

    for dt in all_dates:
        dt_str = dt.strftime("%Y-%m-%d")
        open_positions = [p for p in open_positions if p["exit_date"] > dt_str]
        if len(open_positions) >= MAX_CONCURRENT_POS:
            continue

        held_tickers = {p["ticker"] for p in open_positions}
        # 跨日持仓同样遵循同行业互斥，避免连续两天买入同板块股票
        seen_sectors = {p["sector"] for p in open_positions}
        min_score = 60.0 if spy_bull_map.get(dt, True) else 70.0

        sub_spy = spy_df.loc[:dt] if spy_df is not None else None
        daily_cands = []

        for sym, df in dfs.items():
            if sym in held_tickers or dt not in df.index:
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
                daily_cands.append({
                    "ticker": sym,
                    "sector": sec,
                    "tech_score": score,
                    "idx": idx,
                })

        if not daily_cands:
            continue

        daily_cands.sort(key=lambda x: x["tech_score"], reverse=True)
        for cand in daily_cands:
            if len(open_positions) >= MAX_CONCURRENT_POS:
                break
            if cand["sector"] in seen_sectors:
                continue

            res = simulate_trade(dfs[cand["ticker"]], cand["idx"], risk_budget)
            if res is None:
                continue

            res["ticker"] = cand["ticker"]
            res["sector"] = cand["sector"]
            res["tech_score"] = cand["tech_score"]
            res["spy_bull"] = bool(spy_bull_map.get(dt, True))

            executed_trades.append(res)
            open_positions.append({
                "ticker": cand["ticker"],
                "sector": cand["sector"],
                "exit_date": res["exit_date"],
            })
            seen_sectors.add(cand["sector"])

    overall = compute_stats(executed_trades)
    bull_stats = compute_stats([t for t in executed_trades if t["spy_bull"]])
    bear_stats = compute_stats([t for t in executed_trades if not t["spy_bull"]])
    baseline = run_random_baseline(dfs, risk_budget, overall.get("count", 0), strategy_avg_r=overall.get("avg_r", 0.0), n_trials=500)
    alpha_r = round(overall.get("avg_r", 0.0) - baseline.get("avg_r", 0.0), 3)

    myt_tz = timezone(timedelta(hours=8))
    report = {
        "generated_at": datetime.now(myt_tz).strftime("%Y-%m-%d %H:%M:%S MYT"),
        "mode": "natural_structure_sl_tp_with_sector_rs",
        "assumptions": {
            "initial_capital": INITIAL_CAPITAL,
            "risk_per_trade_pct": RISK_PER_TRADE_PCT * 100,
            "max_single_pos_capital_pct": round(MAX_SINGLE_POS_CAPITAL_PCT * 100, 1),
            "round_trip_fee": ROUND_TRIP_FEE,
            "slippage_pct_per_side": SLIPPAGE_PCT * 100,
            "max_hold_days": FORECAST_DAYS,
            "max_concurrent_positions": MAX_CONCURRENT_POS,
            "min_natural_rr": MIN_NATURAL_RR,
        },
        "overall": overall,
        "random_baseline": baseline,
        "alpha_vs_random_r": alpha_r,
        "spy_above_sma200": bull_stats,
        "spy_below_sma200": bear_stats,
        "recent_trades_sample": executed_trades[-20:],
    }

    with open("backtest_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n================ 历史回测结果汇总（自然定价 + 行业RS） ================")
    print(f"总交易笔数: {overall.get('count', 0)} | 真实胜率: {overall.get('win_rate_pct', 0)}%")
    print(f"平均自然盈亏比: {overall.get('avg_planned_rr', 0)}:1 | 单笔平均期望: {overall.get('avg_r', 0)}R | PF: {overall.get('profit_factor', 0)}")
    print(f"累计净盈亏: ${overall.get('total_net_pnl', 0)} | 最大回撤: {overall.get('max_drawdown_pct', 0)}%")
    print(f"结局分布: 止盈 {overall.get('tp_hit_pct', 0)}% | 止损 {overall.get('sl_hit_pct', 0)}% | 到期平仓 {overall.get('time_stop_pct', 0)}% | 跳空穿仓 {overall.get('gap_sl_count', 0)} 次")
    print(f"最大连亏: {overall.get('max_consec_losses', 0)} 笔 | 平均持仓: {overall.get('avg_hold_days', 0)} 天")
    print("---------------------------------------------------------------------")
    print(f"[大盘多头 SPY>SMA200] 笔数: {bull_stats.get('count', 0)} | 胜率: {bull_stats.get('win_rate_pct', 0)}% | 均值: {bull_stats.get('avg_r', 0)}R")
    print(f"[大盘空头 SPY<=SMA200] 笔数: {bear_stats.get('count', 0)} | 胜率: {bear_stats.get('win_rate_pct', 0)}% | 均值: {bear_stats.get('avg_r', 0)}R")
    print(f"[随机对照基准 x{baseline.get('trials', 0)}] 均胜率: {baseline.get('avg_win_rate_pct', 0)}% | 均值: {baseline.get('avg_r', 0)}R | 95%分位: {baseline.get('p95_r', 0)}R | 策略分位: {baseline.get('strategy_percentile_pct', 0)}% | 显著胜出: {'是' if baseline.get('beats_95pct_random') else '否'}")
    print("=====================================================================")
    print("明细已保存至 backtest_report.json")


if __name__ == "__main__":
    main()
