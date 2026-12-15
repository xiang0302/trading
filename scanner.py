import json
import os
from datetime import datetime, timezone, timedelta, date
import numpy as np
import pandas as pd
import yfinance as yf

FORECAST_DAYS = 10            # 推演周期：未来 10 个交易日（约 2 周波段）
SIMULATIONS = 10000           # 蒙特卡洛模拟次数：10,000 次
CORR_LOOKBACK = 60            # 个股联动相关性回看窗口：60 个交易日
MAX_PAIRWISE_CORR = 0.72      # 跨行业个股最大允许相关系数
EARNINGS_BLACKOUT_DAYS = 7    # 财报避雷窗口：未来 7 个交易日内有财报直接剔除
ATR_PERIOD = 14               # ATR 波动率周期
STOP_LOSS_ATR_MULT = 1.8      # 止损距离：1.8 倍 ATR
MIN_REWARD_RISK = 2.0         # 最低目标盈亏比：1 : 2.0
TOP_N_SIGNALS = 5             # 最终每日精选跨行业标的上限

SECTOR_ZH = {
    "Information Technology": "信息技术",
    "Communication Services": "通信服务",
    "Financials": "金融",
    "Health Care": "医疗保健",
    "Consumer Discretionary": "非必需消费",
    "Consumer Staples": "必需消费品",
    "Industrials": "工业",
    "Energy": "能源",
    "Utilities": "公用事业",
    "Materials": "原材料",
    "Real Estate": "房地产"
}


def load_universe() -> dict:
    if os.path.exists("universe.json"):
        with open("universe.json", "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("sectors", {})
    return {
        "Information Technology": ["AAPL", "MSFT", "NVDA", "AVGO", "ORCL"],
        "Communication Services": ["GOOGL", "META", "NFLX", "TMUS", "DIS"],
        "Financials": ["JPM", "V", "MA", "BAC", "BLK"],
        "Health Care": ["LLY", "UNH", "JNJ", "ABBV", "MRK"],
        "Consumer Discretionary": ["AMZN", "TSLA", "HD", "MCD", "NKE"],
        "Consumer Staples": ["WMT", "PG", "COST", "KO", "PEP"],
        "Industrials": ["CAT", "GE", "UNP", "HON", "ETN"],
        "Energy": ["XOM", "CVX", "COP", "SLB", "EOG"],
        "Utilities": ["NEE", "SO", "DUK", "CEG", "AEP"],
        "Materials": ["LIN", "SHW", "APD", "FCX", "NEM"],
        "Real Estate": ["PLD", "AMT", "EQIX", "SPG", "O"]
    }


def _to_date(val) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if hasattr(val, "date") and callable(val.date):
        return val.date()
    if isinstance(val, str):
        try:
            return pd.to_datetime(val).date()
        except Exception:
            return None
    return None


def has_upcoming_earnings(symbol: str, days_ahead: int = EARNINGS_BLACKOUT_DAYS) -> bool:
    try:
        tk = yf.Ticker(symbol)
        cal = tk.calendar
        if cal is None:
            return False

        raw_dates = []
        if isinstance(cal, dict):
            val = cal.get("Earnings Date", [])
            raw_dates = val if isinstance(val, (list, tuple)) else [val]
        elif isinstance(cal, pd.DataFrame):
            if cal.empty:
                return False
            if "Earnings Date" in cal.index:
                raw_dates = cal.loc["Earnings Date"].tolist()
            elif "Earnings Date" in cal.columns:
                raw_dates = cal["Earnings Date"].tolist()
        else:
            return False

        now_date = datetime.now(timezone.utc).date()
        limit_date = now_date + timedelta(days=days_ahead + 3)
        for item in raw_dates:
            dt = _to_date(item)
            if dt is not None and now_date <= dt <= limit_date:
                return True
    except Exception as e:
        print(f"[{symbol}] 财报日期检查异常（已跳过）: {e}")
    return False


def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["Return"] = df["Close"].pct_change()
    df["LogReturn"] = np.log(df["Close"] / df["Close"].shift(1))
    df["SMA20"] = df["Close"].rolling(20).mean()
    df["SMA50"] = df["Close"].rolling(50).mean()
    df["SMA200"] = df["Close"].rolling(200).mean()

    # Wilder 平滑 RSI（与 TradingView / Moomoo 等主流软件一致）
    delta = df["Close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    df["RSI"] = 100 - (100 / (1 + rs))

    # Wilder 平滑 ATR
    high_low = df["High"] - df["Low"]
    high_close = (df["High"] - df["Close"].shift()).abs()
    low_close = (df["Low"] - df["Close"].shift()).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df["ATR"] = tr.ewm(alpha=1 / ATR_PERIOD, min_periods=ATR_PERIOD, adjust=False).mean()

    return df


def evaluate_setup(df: pd.DataFrame) -> tuple[float, str]:
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    close = float(latest["Close"])
    sma20 = float(latest["SMA20"])
    sma50 = float(latest["SMA50"])
    sma200 = float(latest["SMA200"])
    rsi = float(latest["RSI"])

    if any(pd.isna([sma20, sma50, sma200, rsi, latest["ATR"]])):
        return -1.0, ""

    # 轨道 B：超级蓝筹极端超卖反弹
    if rsi < 30.0 and close > float(prev["Close"]):
        oversold_score = 65.0 + (30.0 - rsi) * 1.5
        return min(round(oversold_score, 1), 95.0), f"极端超卖止跌 (RSI {rsi:.1f})"

    # 轨道 A：顺势回踩主升浪
    if close <= sma200:
        return -1.0, ""

    score = 30.0
    tags = ["站稳200日线"]

    if sma50 > sma200:
        score += 20.0

    if 38.0 <= rsi <= 55.0:
        score += 30.0
        tags.append(f"RSI蓄力({rsi:.1f})")
    elif 30.0 <= rsi < 38.0:
        score += 25.0
        tags.append(f"深度回调({rsi:.1f})")
    elif 55.0 < rsi <= 62.0:
        score += 10.0

    dist_20 = (close - sma20) / sma20
    dist_50 = (close - sma50) / sma50
    if -0.02 <= dist_20 <= 0.025:
        score += 15.0
        tags.append("回踩20日线")
    elif -0.02 <= dist_50 <= 0.025:
        score += 15.0
        tags.append("回踩50日线")

    if close > float(prev["Close"]) or close > float(latest["Open"]):
        score += 5.0

    return round(score, 1), " + ".join(tags)


def filter_correlated_candidates(candidates: list[dict], dfs: dict[str, pd.DataFrame]) -> list[dict]:
    candidates.sort(key=lambda x: x["tech_score"], reverse=True)
    selected = []
    returns_map = {
        c["ticker"]: dfs[c["ticker"]]["LogReturn"].dropna().tail(CORR_LOOKBACK)
        for c in candidates
    }

    for cand in candidates:
        sym = cand["ticker"]
        is_too_correlated = False
        max_corr_seen = 0.0

        for chosen in selected:
            chosen_sym = chosen["ticker"]
            aligned = pd.concat([returns_map[sym], returns_map[chosen_sym]], axis=1).dropna()
            if len(aligned) >= 30:
                corr = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
                max_corr_seen = max(max_corr_seen, abs(corr))
                if corr > MAX_PAIRWISE_CORR:
                    is_too_correlated = True
                    break

        if not is_too_correlated:
            cand["max_pair_corr"] = round(max_corr_seen, 2)
            selected.append(cand)

        if len(selected) >= TOP_N_SIGNALS:
            break

    return selected


def run_joint_monte_carlo(selected: list[dict], dfs: dict[str, pd.DataFrame]) -> list[dict]:
    n_assets = len(selected)
    if n_assets == 0:
        return []

    tickers = [item["ticker"] for item in selected]
    ret_df = pd.DataFrame({
        t: dfs[t]["LogReturn"].dropna().tail(CORR_LOOKBACK) for t in tickers
    }).dropna()

    if len(ret_df) >= 20 and n_assets > 1:
        corr_matrix = ret_df.corr().values
        corr_matrix = np.nan_to_num(corr_matrix, nan=0.0)
        np.fill_diagonal(corr_matrix, 1.0)
        eigvals, eigvecs = np.linalg.eigh(corr_matrix)
        eigvals = np.maximum(eigvals, 1e-6)
        corr_matrix = eigvecs @ np.diag(eigvals) @ eigvecs.T
        chol_L = np.linalg.cholesky(corr_matrix)
    else:
        chol_L = np.eye(n_assets)

    mus = np.zeros(n_assets)
    sigmas = np.zeros(n_assets)

    for idx, item in enumerate(selected):
        df = dfs[item["ticker"]]
        cur_rsi = float(df.iloc[-1]["RSI"])
        hist = df.iloc[:-1]
        similar_mask = (hist["RSI"] - cur_rsi).abs() <= 5.0
        # 使用整数位置取次日单日对数收益率，避免窗口重叠采样偏差及重复索引崩溃
        sim_pos = np.where(similar_mask.values)[0]
        next_pos = sim_pos + 1
        next_pos = next_pos[next_pos < len(df)]
        analogue_rets = df["LogReturn"].iloc[next_pos].dropna().values

        pool = analogue_rets if len(analogue_rets) >= 40 else df["LogReturn"].dropna().tail(252).values
        mus[idx] = float(np.mean(pool))
        sigmas[idx] = float(np.std(pool, ddof=1))

    rng = np.random.default_rng(seed=42)
    uncorrelated_z = rng.standard_normal(size=(SIMULATIONS, FORECAST_DAYS, n_assets))
    correlated_z = uncorrelated_z @ chol_L.T

    final_output = []
    for idx, item in enumerate(selected):
        df = dfs[item["ticker"]]
        latest = df.iloc[-1]
        entry_price = round(float(latest["Close"]), 2)
        atr = float(latest["ATR"])
        rsi = float(latest["RSI"])

        stop_loss = round(entry_price - STOP_LOSS_ATR_MULT * atr, 2)
        risk_per_share = entry_price - stop_loss
        if risk_per_share <= 0:
            continue

        drift = mus[idx] - 0.5 * (sigmas[idx] ** 2)
        daily_log_returns = drift + sigmas[idx] * correlated_z[:, :, idx]
        price_paths = entry_price * np.exp(np.cumsum(daily_log_returns, axis=1))

        path_maxs = price_paths.max(axis=1)
        path_ends = price_paths[:, -1]

        upside_65 = float(np.percentile(path_maxs, 65) - entry_price)
        reward_per_share = max(upside_65, risk_per_share * MIN_REWARD_RISK)
        take_profit = round(entry_price + reward_per_share, 2)
        rr_ratio = round(reward_per_share / risk_per_share, 2)

        # 向量化计算每条路径真实实现的 R 值，避免将到期微涨虚算为全额止盈
        sl_mask = price_paths <= stop_loss
        tp_mask = price_paths >= take_profit
        has_sl = sl_mask.any(axis=1)
        has_tp = tp_mask.any(axis=1)

        first_sl = np.where(has_sl, np.argmax(sl_mask, axis=1), FORECAST_DAYS + 1)
        first_tp = np.where(has_tp, np.argmax(tp_mask, axis=1), FORECAST_DAYS + 1)

        tp_win = has_tp & (first_tp < first_sl)
        sl_loss = has_sl & (first_sl <= first_tp)
        end_r = (path_ends - entry_price) / risk_per_share

        realized_r = np.where(tp_win, rr_ratio, np.where(sl_loss, -1.0, end_r))

        win_rate = round(float(np.mean(realized_r > 0) * 100), 1)
        ev_r = round(float(np.mean(realized_r)), 2)

        if win_rate >= 45.0 and ev_r >= 0.25:
            sector_en = item["sector"]
            final_output.append({
                "ticker": item["ticker"],
                "sector": sector_en,
                "sector_zh": SECTOR_ZH.get(sector_en, sector_en),
                "setup_reason": item["setup_reason"],
                "win_rate": win_rate,
                "entry_price": entry_price,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "reward_risk_ratio": rr_ratio,
                "expected_value_r": ev_r,
                "atr_14": round(atr, 2),
                "rsi_14": round(rsi, 1),
                "max_pair_corr": item.get("max_pair_corr", 0.0)
            })

    final_output.sort(key=lambda x: x["expected_value_r"], reverse=True)
    return final_output


def main():
    universe = load_universe()
    all_tickers = [t for tickers in universe.values() for t in tickers]
    print(f"正在拉取 {len(all_tickers)} 只跨行业蓝筹股最新日线行情...")

    raw_data = yf.download(
        tickers=all_tickers,
        period="3y",
        interval="1d",
        group_by="ticker",
        auto_adjust=True,
        threads=True,
        progress=False
    )

    is_multi = isinstance(raw_data.columns, pd.MultiIndex)
    processed_dfs = {}
    sector_winners = []

    for sector, tickers in universe.items():
        best_candidate = None

        for sym in tickers:
            try:
                if is_multi:
                    if sym not in raw_data.columns.get_level_values(0):
                        continue
                    df = raw_data[sym].dropna(subset=["Close", "High", "Low"])
                else:
                    if len(all_tickers) != 1 or all_tickers[0] != sym:
                        continue
                    df = raw_data.dropna(subset=["Close", "High", "Low"])

                if len(df) < 220:
                    continue

                df = calculate_indicators(df)
                processed_dfs[sym] = df
                score, reason = evaluate_setup(df)

                if score >= 60.0:
                    if best_candidate is None or score > best_candidate["tech_score"]:
                        best_candidate = {
                            "ticker": sym,
                            "sector": sector,
                            "tech_score": score,
                            "setup_reason": reason
                        }
            except Exception as e:
                print(f"[{sym}] 跳过: {e}")

        if best_candidate:
            if has_upcoming_earnings(best_candidate["ticker"]):
                print(f"[{best_candidate['ticker']}] 未来 7 日内有财报，已自动避雷剔除。")
            else:
                sector_winners.append(best_candidate)

    uncorrelated_top = filter_correlated_candidates(sector_winners, processed_dfs)
    final_signals = run_joint_monte_carlo(uncorrelated_top, processed_dfs)

    myt_tz = timezone(timedelta(hours=8))
    now_myt = datetime.now(myt_tz).strftime("%Y-%m-%d %H:%M:%S MYT")

    payload = {
        "updated_at": now_myt,
        "horizon_days": FORECAST_DAYS,
        "simulations": SIMULATIONS,
        "total_selected": len(final_signals),
        "signals": final_signals
    }

    with open("signals.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"扫描完成！最终生成 {len(final_signals)} 只低相关跨行业蓝筹波段信号。")


if __name__ == "__main__":
    main()
