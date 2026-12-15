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
    regime = {
        "status": "NORMAL",
        "spy_above_200": True,
        "spy_close": None,
        "spy_sma200": None,
        "vix": None,
        "min_score": 60.0,
        "label": "正常多头低波（默认放行，选股门槛 60 分）"
    }
    if not is_multi:
        return regime

    try:
        lvl0 = raw_data.columns.get_level_values(0)
        if "SPY" in lvl0:
            spy = raw_data["SPY"].dropna(subset=["Close"])
            if len(spy) >= 200:
                spy_close = round(float(spy["Close"].iloc[-1]), 2)
                spy_sma200 = round(float(spy["Close"].rolling(200).mean().iloc[-1]), 2)
                regime["spy_close"] = spy_close
                regime["spy_sma200"] = spy_sma200
                regime["spy_above_200"] = spy_close > spy_sma200

        if "^VIX" in lvl0:
            vix_df = raw_data["^VIX"].dropna(subset=["Close"])
            if not vix_df.empty:
                regime["vix"] = round(float(vix_df["Close"].iloc[-1]), 2)
    except Exception as e:
        print(f"[Regime] 大盘状态读取异常: {e}")
        return regime

    spy_desc = (
        f"SPY({regime['spy_close']}) {'>' if regime['spy_above_200'] else '<='} 200日线({regime['spy_sma200']})"
        if regime["spy_close"] is not None else "SPY数据未获取"
    )
    vix_desc = f"VIX={regime['vix']}" if regime["vix"] is not None else "VIX未获取"

    vix_high = regime["vix"] is not None and regime["vix"] > VIX_CAUTION_LEVEL
    if not regime["spy_above_200"] and vix_high:
        regime["status"] = "HIGH_RISK"
        regime["min_score"] = 999.0
        regime["label"] = f"高危熔断：{spy_desc} 且 {vix_desc}(>25)，已暂停做多"
    elif not regime["spy_above_200"] or vix_high:
        regime["status"] = "CAUTION"
        regime["min_score"] = 70.0
        regime["label"] = f"谨慎环境：{spy_desc}，{vix_desc}，选股门槛收紧至 70 分"
    else:
        regime["label"] = f"正常多头：{spy_desc}，{vix_desc}，选股门槛 60 分"

    print(f"大盘状态: {regime['label']}")
    return regime


def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["Return"] = df["Close"].pct_change()
    df["LogReturn"] = np.log(df["Close"] / df["Close"].shift(1))
    df["SMA20"] = df["Close"].rolling(20).mean()
    df["SMA50"] = df["Close"].rolling(50).mean()
    df["SMA200"] = df["Close"].rolling(200).mean()

    delta = df["Close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    df["RSI"] = 100 - (100 / (1 + rs))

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

    if rsi < 30.0 and close > float(prev["Close"]):
        oversold_score = 65.0 + (30.0 - rsi) * 1.5
        return min(round(oversold_score, 1), 95.0), f"极端超卖止跌 (RSI {rsi:.1f})"

    if close <= sma200:
        return -1.0, ""

    score = 30.0
    tags = ["站稳200日线"]

    if sma50 > sma200:
        score += 20.0
        tags.append("50日线高于200日线")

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
        tags.append("当日收阳/企稳")

    return round(score, 1), " + ".join(tags)


def filter_correlated_candidates(candidates: list[dict], dfs: dict[str, pd.DataFrame]) -> tuple[list[dict], list[str]]:
    candidates.sort(key=lambda x: x["tech_score"], reverse=True)
    selected = []
    dropped_reasons = []
    returns_map = {
        c["ticker"]: dfs[c["ticker"]]["LogReturn"].dropna().tail(CORR_LOOKBACK)
        for c in candidates
    }

    for cand in candidates:
        sym = cand["ticker"]
        is_too_correlated = False
        max_corr_seen = 0.0
        conflict_sym = ""

        for chosen in selected:
            chosen_sym = chosen["ticker"]
            aligned = pd.concat([returns_map[sym], returns_map[chosen_sym]], axis=1).dropna()
            if len(aligned) >= 30:
                corr = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
                if abs(corr) > max_corr_seen:
                    max_corr_seen = abs(corr)
                if corr > MAX_PAIRWISE_CORR:
                    is_too_correlated = True
                    conflict_sym = chosen_sym
                    break

        if is_too_correlated:
            dropped_reasons.append(f"{sym}(与{conflict_sym}相关度过高)")
        else:
            cand["max_pair_corr"] = round(max_corr_seen, 2)
            selected.append(cand)

        if len(selected) >= TOP_N_SIGNALS:
            break

    return selected, dropped_reasons


def run_joint_monte_carlo(selected: list[dict], dfs: dict[str, pd.DataFrame]) -> tuple[list[dict], list[str]]:
    n_assets = len(selected)
    if n_assets == 0:
        return [], []

    tickers = [item["ticker"] for item in selected]
    ret_df = pd.DataFrame({
        t: dfs[t]["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK) for t in tickers
    }).dropna()

    if len(ret_df) < 40:
        return [], [f"共同有效历史交易日不足40天({len(ret_df)}天)"]

    col_means = np.mean(ret_df.values, axis=0, keepdims=True)
    demeaned_rets = ret_df.values - 0.5 * col_means
    n_hist = len(demeaned_rets)
    n_blocks = int(np.ceil(FORECAST_DAYS / BLOCK_SIZE))

    rng = np.random.default_rng(seed=42)
    start_indices = rng.integers(0, n_hist - BLOCK_SIZE + 1, size=(SIMULATIONS, n_blocks))
    offsets = np.arange(BLOCK_SIZE)
    block_indices = (start_indices[:, :, None] + offsets[None, None, :]).reshape(SIMULATIONS, -1)[:, :FORECAST_DAYS]
    sampled_log_rets = demeaned_rets[block_indices]

    final_output = []
    mc_rejected = []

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

        if win_rate >= 42.0 and ev_r >= 0.05:
            sector_en = item["sector"]
            reason = item["setup_reason"]
            if item.get("earnings_unverified"):
                reason = f"{reason} (财报日未确认)"

            earnings_note = "财报日未确认，下单前请人工核对" if item.get("earnings_unverified") else "未来7个交易日内无财报"
            corr_val = item.get("max_pair_corr", 0.0)
            why_selected = (
                f"技术评分 {item['tech_score']}/100（{item['setup_reason']}）；"
                f"{earnings_note}；与同批标的最高相关性 {corr_val} (≤{MAX_PAIRWISE_CORR})。"
            )
            why_win_rate = (
                f"基于该股近{len(ret_df)}个交易日真实2日块抽样10,000次（趋势漂移折半以防过拟合），"
                f"在 1.8×ATR 止损(${stop_loss})、{rr_ratio}:1 止盈(${take_profit})与10日到期平仓约束下，"
                f"模拟正收益路径占比 {win_rate}%，单笔期望 +{ev_r}R。"
            )

            final_output.append({
                "ticker": item["ticker"],
                "sector": sector_en,
                "sector_zh": SECTOR_ZH.get(sector_en, sector_en),
                "tech_score": item["tech_score"],
                "setup_reason": reason,
                "why_selected": why_selected,
                "why_win_rate": why_win_rate,
                "win_rate": win_rate,
                "entry_price": entry_price,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "reward_risk_ratio": rr_ratio,
                "expected_value_r": ev_r,
                "atr_14": round(atr, 2),
                "rsi_14": round(rsi, 1),
                "max_pair_corr": corr_val
            })
        else:
            mc_rejected.append(f"{item['ticker']}(胜率{win_rate}%, EV {ev_r}R)")

    final_output.sort(key=lambda x: x["expected_value_r"], reverse=True)
    return final_output, mc_rejected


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
    earnings_skipped = []
    near_misses = []
    scanned_count = 0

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

                    scanned_count += 1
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
                    elif score > 0:
                        near_misses.append((sym, score, reason))
                except Exception as e:
                    print(f"[{sym}] 跳过: {e}")

            sector_cands.sort(key=lambda x: x["tech_score"], reverse=True)
            for cand in sector_cands[:3]:
                earn_status = check_earnings_status(cand["ticker"])
                if earn_status == "upcoming":
                    print(f"[{cand['ticker']}] 未来 7 日内有财报，顺延同行业下一顺位。")
                    earnings_skipped.append(cand["ticker"])
                    continue
                cand["earnings_unverified"] = (earn_status == "unknown")
                sector_winners.append(cand)
                break

    uncorrelated_top, corr_dropped = filter_correlated_candidates(sector_winners, processed_dfs)
    final_signals, mc_rejected = run_joint_monte_carlo(uncorrelated_top, processed_dfs)

    # 生成透明、可追溯的空仓/过滤诊断原因
    empty_reason = ""
    if len(final_signals) == 0:
        if regime["status"] == "HIGH_RISK":
            empty_reason = f"触发大盘风控熔断：{regime['label']}，今日强制空仓。"
        elif len(sector_winners) == 0:
            near_misses.sort(key=lambda x: x[1], reverse=True)
            near_str = "、".join([f"{s}({sc}分)" for s, sc, _ in near_misses[:3]]) if near_misses else "无"
            earn_str = f"；因财报剔除：{'、'.join(earnings_skipped)}" if earnings_skipped else ""
            empty_reason = (
                f"技术面未达标：共扫描 {scanned_count} 只蓝筹，0 只达到 {int(min_score)} 分门槛"
                f"（需站稳200日线且处于RSI回踩蓄力区）。最接近标的：{near_str}{earn_str}。"
            )
        else:
            mc_str = "、".join(mc_rejected) if mc_rejected else "无"
            empty_reason = (
                f"风控期望未达标：{len(uncorrelated_top)} 只通过技术面与相关性筛选，"
                f"但10,000次块抽样模拟未达到门槛（胜率≥42% 且 EV≥0.05R）：{mc_str}。"
            )

    myt_tz = timezone(timedelta(hours=8))
    now_myt = datetime.now(myt_tz).strftime("%Y-%m-%d %H:%M:%S MYT")

    payload = {
        "updated_at": now_myt,
        "market_regime": regime["status"],
        "regime_label": regime["label"],
        "scanned_count": scanned_count,
        "tech_passed_count": len(sector_winners),
        "empty_reason": empty_reason,
        "horizon_days": FORECAST_DAYS,
        "simulations": SIMULATIONS,
        "total_selected": len(final_signals),
        "signals": final_signals
    }

    with open("signals.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"扫描完成！状态: {regime['status']} | 选中: {len(final_signals)} 只 | 诊断: {empty_reason or '正常出票'}")


if __name__ == "__main__":
    main()
