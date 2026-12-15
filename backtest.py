import json
import os
from datetime import datetime, timezone, timedelta
import numpy as np
import pandas as pd
import yfinance as yf

from scanner import (
    load_universe,
    calculate_indicators,
    evaluate_setup,
    FORECAST_DAYS,
    ATR_PERIOD,
    STOP_LOSS_ATR_MULT,
    MIN_REWARD_RISK,
    TOP_N_SIGNALS,
)

# 回测参数（与实盘对齐）
BACKTEST_PERIOD = "3y"
INITIAL_CAPITAL = 100000.0
RISK_PER_TRADE_PCT = 0.02       # 每笔交易风险占总本金 2%
ROUND_TRIP_FEE = 6.0            # 双边固定手续费（下单 $3 + 卖出 $3）
SLIPPAGE_PCT = 0.0005           # 单边千分之 0.5 滑点缓冲
MAX_CONCURRENT_POS = TOP_N_SIGNALS


def simulate_trade(df: pd.DataFrame, signal_idx: int, risk_budget: float) -> dict | None:
    """
    在 signal_idx 收盘发出信号，次日（signal_idx + 1）开盘买入。
    支持真实隔夜跳空缺口成交、日内先止损保守假设、以及 10 日时间止损。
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
    stop_loss = entry_price - STOP_LOSS_ATR_MULT * atr
    risk_per_share = entry_price - stop_loss
    if risk_per_share <= 0:
        return None

    take_profit = entry_price + risk_per_share * MIN_REWARD_RISK

    # 按单笔最大亏损预算计算股数（不超总本金均分上限，避免单股过重）
    usable_risk = max(0.0, risk_budget - ROUND_TRIP_FEE)
    shares = int(usable_risk // risk_per_share)
    if shares <= 0:
        return None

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
    realized_r = net_pnl / risk_budget if risk_budget > 0 else 0.0

    return {
        "entry_date": df.index[entry_idx].strftime("%Y-%m-%d"),
        "exit_date": df.index[exit_idx].strftime("%Y-%m-%d"),
        "entry_price": round(entry_price, 2),
        "exit_price": round(exit_price, 2),
        "shares": shares,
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

    wins = pnls > 0
    losses = pnls < 0
    win_rate = float(np.mean(wins) * 100)
    avg_r = float(np.mean(rs))

    gross_win = float(np.sum(pnls[wins])) if np.any(wins) else 0.0
    gross_loss = float(np.abs(np.sum(pnls[losses]))) if np.any(losses) else 0.0
    profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else float("inf")

    # 最大连续亏损次数与资金回撤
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

    return {
        "count": len(trades),
        "win_rate_pct": round(win_rate, 1),
        "avg_r": round(avg_r, 3),
        "total_net_pnl": round(float(np.sum(pnls)), 2),
        "profit_factor": profit_factor,
        "max_consec_losses": max_consec_loss,
        "max_drawdown_pct": round(max_dd_pct, 2),
        "gap_sl_count": sum(1 for t in trades if t["exit_reason"] == "GAP_SL"),
    }


def main():
    universe = load_universe()
    all_tickers = sorted({t for tickers in universe.values() for t in tickers})
    download_tickers = all_tickers + ["SPY"]

    print(f"正在下载 {len(all_tickers)} 只成分股及 SPY 过去 {BACKTEST_PERIOD} 日线数据...")
    raw_data = yf.download(
        tickers=download_tickers,
        period=BACKTEST_PERIOD,
        interval="1d",
        group_by="ticker",
        auto_adjust=True,
        threads=True,
        progress=False,
    )

    # 准备 SPY 大盘环境对照（SPY > SMA200）
    spy_df = raw_data["SPY"].dropna(subset=["Close"]).copy()
    spy_df["SMA200"] = spy_df["Close"].rolling(200).mean()
    spy_bull_map = (spy_df["Close"] > spy_df["SMA200"]).to_dict()

    # 预处理个股指标
    dfs = {}
    ticker_sector = {}
    for sector, tickers in universe.items():
        for sym in tickers:
            ticker_sector[sym] = sector
            if sym not in raw_data.columns.get_level_values(0):
                continue
            df = raw_data[sym].dropna(subset=["Open", "High", "Low", "Close"]).copy()
            if len(df) < 220:
                continue
            dfs[sym] = calculate_indicators(df)

    if not dfs:
        print("未能获取到有效行情数据，请检查网络后重试。")
        return

    # 对齐所有交易日，按时间顺序逐日滚动回测
    all_dates = sorted({dt for df in dfs.values() for dt in df.index[200:-1]})
    risk_budget = INITIAL_CAPITAL * RISK_PER_TRADE_PCT

    open_positions = []  # [{"ticker": sym, "exit_date": "YYYY-MM-DD"}]
    executed_trades = []

    for dt in all_dates:
        dt_str = dt.strftime("%Y-%m-%d")
        # 清理已到期平仓的持仓占坑
        open_positions = [p for p in open_positions if p["exit_date"] > dt_str]
        if len(open_positions) >= MAX_CONCURRENT_POS:
            continue

        held_tickers = {p["ticker"] for p in open_positions}
        daily_cands = []

        for sym, df in dfs.items():
            if sym in held_tickers or dt not in df.index:
                continue
            idx = df.index.get_loc(dt)
            if isinstance(idx, slice) or idx < 200 or idx >= len(df) - 1:
                continue

            sub_df = df.iloc[: idx + 1]
            score, reason = evaluate_setup(sub_df)
            if score >= 60.0:
                daily_cands.append({
                    "ticker": sym,
                    "sector": ticker_sector.get(sym, ""),
                    "tech_score": score,
                    "idx": idx,
                })

        if not daily_cands:
            continue

        # 每个行业取最高分，再按全局分数排序补位
        daily_cands.sort(key=lambda x: x["tech_score"], reverse=True)
        seen_sectors = set()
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
            open_positions.append({"ticker": cand["ticker"], "exit_date": res["exit_date"]})
            seen_sectors.add(cand["sector"])

    overall = compute_stats(executed_trades)
    bull_stats = compute_stats([t for t in executed_trades if t["spy_bull"]])
    bear_stats = compute_stats([t for t in executed_trades if not t["spy_bull"]])

    myt_tz = timezone(timedelta(hours=8))
    report = {
        "generated_at": datetime.now(myt_tz).strftime("%Y-%m-%d %H:%M:%S MYT"),
        "assumptions": {
            "initial_capital": INITIAL_CAPITAL,
            "risk_per_trade_pct": RISK_PER_TRADE_PCT * 100,
            "round_trip_fee": ROUND_TRIP_FEE,
            "slippage_pct_per_side": SLIPPAGE_PCT * 100,
            "max_hold_days": FORECAST_DAYS,
            "max_concurrent_positions": MAX_CONCURRENT_POS,
        },
        "overall": overall,
        "spy_above_sma200": bull_stats,
        "spy_below_sma200": bear_stats,
        "recent_trades_sample": executed_trades[-20:],
    }

    with open("backtest_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n================ 历史回测结果汇总 ================")
    print(f"总交易笔数: {overall.get('count', 0)} | 胜率: {overall.get('win_rate_pct', 0)}%")
    print(f"单笔平均期望: {overall.get('avg_r', 0)}R | 盈亏因子 (PF): {overall.get('profit_factor', 0)}")
    print(f"累计净盈亏: ${overall.get('total_net_pnl', 0)} | 最大回撤: {overall.get('max_drawdown_pct', 0)}%")
    print(f"最大连亏: {overall.get('max_consec_losses', 0)} 笔 | 隔夜跳空穿仓止损次数: {overall.get('gap_sl_count', 0)}")
    print("--------------------------------------------------")
    print(f"[大盘多头 SPY>SMA200] 笔数: {bull_stats.get('count', 0)} | 胜率: {bull_stats.get('win_rate_pct', 0)}% | 均值: {bull_stats.get('avg_r', 0)}R")
    print(f"[大盘空头 SPY<=SMA200] 笔数: {bear_stats.get('count', 0)} | 胜率: {bear_stats.get('win_rate_pct', 0)}% | 均值: {bear_stats.get('avg_r', 0)}R")
    print("==================================================")
    print("明细已保存至 backtest_report.json")


if __name__ == "__main__":
    main()
