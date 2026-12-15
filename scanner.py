import json
import os
from datetime import datetime, timezone, timedelta, date
import numpy as np
import pandas as pd
import yfinance as yf

FORECAST_DAYS = 10            # 推演周期：未来 10 个交易日（约 2 周波段）
SIMULATIONS = 10000           # 蒙特卡洛模拟次数：10,000 次
CORR_LOOKBACK = 60            # 个股联动相关性回看窗口：60 个交易日
BOOTSTRAP_LOOKBACK = 252      # 历史块抽样回看窗口：252 个交易日（约 1 年）
BLOCK_SIZE = 2                # 块抽样长度：连续 2 个交易日（保留隔夜与次日动量结构）
MAX_PAIRWISE_CORR = 0.72      # 跨行业个股最大允许相关系数
EARNINGS_BLACKOUT_DAYS = 7    # 财报避雷窗口：未来 7 个交易日内有财报直接剔除
ATR_PERIOD = 14               # ATR 波动率周期
STOP_LOSS_ATR_MULT = 1.8      # 止损距离：1.8 倍 ATR
MIN_REWARD_RISK = 2.0         # 最低目标盈亏比：1 : 2.0
TOP_N_SIGNALS = 5             # 最终每日精选跨行业标的上限
VIX_CAUTION_LEVEL = 25.0      # VIX 警戒阈值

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


def check_earnings_status(symbol: str, days_ahead: int = EARNINGS_BLACKOUT_DAYS) -> str:
    """
    返回财报避雷状态：
    - 'upcoming': 未来 days_ahead 个交易日内有财报（需剔除）
    - 'clear':    确认无近期财报
    - 'unknown':  接口异常或缺失，无法确认
    """
    try:
        tk = yf.Ticker(symbol)
        cal = tk.calendar
        if cal is None:
            return "unknown"

        raw_dates = []
        if isinstance(cal, dict):
            val = cal.get("Earnings Date", [])
            raw_dates = val if isinstance(val, (list, tuple)) else [val]
        elif isinstance(cal, pd.DataFrame):
            if cal.empty:
                return "unknown"
            if "Earnings Date" in cal.index:
                raw_dates = cal.loc["Earnings Date"].tolist()
            elif "Earnings Date" in cal.columns:
                raw_dates = cal["Earnings Date"].tolist()
        else:
            return "unknown"

        if not raw_dates:
            return "unknown"

        now_date = datetime.now(timezone.utc).date()
        limit_date = now_date + timedelta(days=days_ahead + 3)
        parsed_any = False
        for item in raw_dates:
            dt = _to_date(item)
            if dt is not None:
                parsed_any = True
                if now_date <= dt <= limit_date:
                    return "upcoming"
        return "clear" if parsed_any else "unknown"
    except Exception as e:
        print(f"[{symbol}] 财报日期检查异常: {e}")
        return "unknown"


def assess_market_regime(raw_data: pd.DataFrame, is_multi: bool) -> dict:
    """
    评估 SPY 趋势与 ^VIX 波动率状态：
    - HIGH_RISK: SPY <= SMA200 且 VIX > 25，熔断常规顺势做多
    - CAUTION:   SPY <= SMA200 或 VIX > 25，收紧选股阈值至 70 分
    - NORMAL:    正常多头低波环境，阈值 60 分
    """
    regime = {"status": "NORMAL", "spy_above_200": True, "vix": None, "min_score": 60.0}
    if not is_multi:
        return regime

    try:
        lvl0 = raw_data.columns.get_level_values(0)
        if "SPY" in lvl0:
            spy = raw_data["SPY"].dropna(subset=["Close"])
            if len(spy) >= 200:
                spy_close = float(spy["Close"].iloc[-1])
                spy_sma200 = float(spy["Close"].rolling(200).mean().iloc[-1])
                regime["spy_above_200"] = spy_close > spy_sma200

        if "^VIX" in lvl0:
            vix_df = raw_data["^VIX"].dropna(subset=["Close"])
            if not vix_df.empty:
                regime["vix"] = round(float(vix_df["Close"].iloc[-1]), 2)
    except Exception as e:
        print(f"[Regime] 大盘状态读取异常（按默认放行）: {e}")
        return regime

    vix_high = regime["vix"] is not None and regime["vix"] > VIX_CAUTION_LEVEL
    if not regime["spy_above_200"] and vix_high:
        regime["status"] = "HIGH_RISK"
        regime["min_score"] = 999.0  # 熔断做多信号
    elif not regime["spy_above_200"] or vix_high:
        regime["status"] = "CAUTION"
        regime["min_score"] = 70.0

    print(f"大盘状态: {regime['status']} | SPY>SMA200: {regime['spy_above_200']} | VIX: {regime['vix']}")
    return regime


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
    """
    去趋势联合历史块抽样（Zero-Drift Joint Block Bootstrap）：
    1. 对齐所选标的过去 1 年真实对数收益率并去均值（剔除牛市正漂移幻觉）。
    2. 同步抽取连续 2 日收益率块拼接 10 日路径，保留真实肥尾跳空与跨股联动相关性。
    """
    n_assets = len(selected)
    if n_assets == 0:
        return []

    tickers = [item["ticker"] for item in selected]
    ret_df = pd.DataFrame({
        t: dfs[t]["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK) for t in tickers
    }).dropna()

    if len(ret_df) < 40:
        return []

    # 减去历史均值，强制在零漂移（无牛市先验假设）下检验策略结构优势
    demeaned_rets = ret_df.values - np.mean(ret_df.values, axis=0, keepdims=True)
    n_hist = len(demeaned_rets)
    n_blocks = int(np.ceil(FORECAST_DAYS / BLOCK_SIZE))

    rng = np.random.default_rng(seed=42)
    start_indices = rng.integers(0, n_hist - BLOCK_SIZE + 1, size=(SIMULATIONS, n_blocks))
    offsets = np.arange(BLOCK_SIZE)
    block_indices = (start_indices[:, :, None] + offsets[None, None, :]).reshape(SIMULATIONS, -1)[:, :FORECAST_DAYS]

    # shape: (SIMULATIONS, FORECAST_DAYS, n_assets)
    sampled_log_rets = demeaned_rets[block_indices]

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

        daily_log_returns = sampled_log_rets[:, :, idx]
        price_paths = entry_price * np.exp(np.cumsum(daily_log_returns, axis=1))

        path_maxs = price_paths.max(axis=1)
        path_ends = price_paths[:, -1]

        upside_65 = float(np.percentile(path_maxs, 65) - entry_price)
        reward_per_share = max(upside_65, risk_per_share * MIN_REWARD_RISK)
        take_profit = round(entry_price + reward_per_share, 2)
        rr_ratio = round(reward_per_share / risk_per_share, 2)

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

        if win_rate >= 42.0 and ev_r >= 0.15:
            sector_en = item["sector"]
            reason = item["setup_reason"]
            if item.get("earnings_unverified"):
                reason = f"{reason} (财报日未确认)"
            final_output.append({
                "ticker": item["ticker"],
                "sector": sector_en,
                "sector_zh": SECTOR_ZH.get(sector_en, sector_en),
                "setup_reason": reason,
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
    download_tickers = sorted(set(all_tickers + ["SPY", "^VIX"]))
    print(f"正在拉取 {len(all_tickers)} 只跨行业蓝筹股及 SPY/VIX 最新日线行情...")

    raw_data = yf.download(
        tickers=download_tickers,
        period="3y",
        interval="1d",
        group_by="ticker",
        auto_adjust=True,
        threads=True,
        progress=False
    )

    is_multi = isinstance(raw_data.columns, pd.MultiIndex)
    regime = assess_market_regime(raw_data, is_multi)
    min_score = regime["min_score"]

    processed_dfs = {}
    sector_winners = []

    if regime["status"] != "HIGH_RISK":
        for sector, tickers in universe.items():
            sector_cands = []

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

                    if score >= min_score:
                        sector_cands.append({
                            "ticker": sym,
                            "sector": sector,
                            "tech_score": score,
                            "setup_reason": reason
                        })
                except Exception as e:
                    print(f"[{sym}] 跳过: {e}")

            # 按技术分从高到低检查前 3 名，若第 1 名有财报则顺延第 2 名
            sector_cands.sort(key=lambda x: x["tech_score"], reverse=True)
            for cand in sector_cands[:3]:
                earn_status = check_earnings_status(cand["ticker"])
                if earn_status == "upcoming":
                    print(f"[{cand['ticker']}] 未来 7 日内有财报，顺延同行业下一顺位。")
                    continue
                cand["earnings_unverified"] = (earn_status == "unknown")
                sector_winners.append(cand)
                break

    uncorrelated_top = filter_correlated_candidates(sector_winners, processed_dfs)
    final_signals = run_joint_monte_carlo(uncorrelated_top, processed_dfs)

    myt_tz = timezone(timedelta(hours=8))
    now_myt = datetime.now(myt_tz).strftime("%Y-%m-%d %H:%M:%S MYT")

    payload = {
        "updated_at": now_myt,
        "market_regime": regime["status"],
        "horizon_days": FORECAST_DAYS,
        "simulations": SIMULATIONS,
        "total_selected": len(final_signals),
        "signals": final_signals
    }

    with open("signals.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"扫描完成！大盘状态 {regime['status']}，最终生成 {len(final_signals)} 只低相关跨行业蓝筹波段信号。")


if __name__ == "__main__":
    main()
