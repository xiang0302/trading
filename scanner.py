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
MAX_PAIRWISE_CORR = 0.72      # 跨行业个股最大允许全天候相关系数
MAX_DOWNSIDE_CORR = 0.78      # 大盘下跌日尾部最大允许相关系数
EARNINGS_BLACKOUT_DAYS = 14   # 财报避雷窗口：未来 14 个自然日（约覆盖 10 个交易日持仓）内有财报直接剔除
ATR_PERIOD = 14               # ATR 波动率周期
STOP_LOSS_ATR_MULT = 1.8      # 保留兼容 backtest.py 的默认止损倍数
MIN_REWARD_RISK = 2.0         # 保留兼容 backtest.py 的默认止盈倍数
SL_SWING_LOOKBACK = 10        # 结构止损回看窗口：近 10 日波段低点
SL_ATR_MIN_MULT = 1.0         # 结构止损最小距离（防单日毛刺扫损）
SL_ATR_MAX_MULT = 2.0         # 结构止损最大距离（防单笔风险过深）
TP_RESIST_LOOKBACK = 40       # 结构止盈参考窗口：近 40 日波段前高阻力
POC_LOOKBACK = 40             # 筹码密集区（POC）回看窗口：近 40 个交易日
POC_BINS = 20                 # 筹码密集区价格分桶数
MIN_NATURAL_RR = 1.5          # 自然盈亏比过滤门槛（绝不强凑，不达标直接过滤）
MIN_WIN_RATE = 42.0           # 蒙特卡洛正收益路径最低胜率（%）
MIN_EV_R = 0.08               # 蒙特卡洛单笔最低期望（R）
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

SECTOR_ETF = {
    "Information Technology": "XLK",
    "Communication Services": "XLC",
    "Financials": "XLF",
    "Health Care": "XLV",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Industrials": "XLI",
    "Energy": "XLE",
    "Utilities": "XLU",
    "Materials": "XLB",
    "Real Estate": "XLRE"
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
        limit_date = now_date + timedelta(days=days_ahead)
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
        regime["status"] = "DATA_ERROR"
        regime["min_score"] = 999.0
        regime["label"] = f"数据保护熔断：大盘指标读取异常({e})，已暂停出票"
        return regime

    spy_desc = (
        f"SPY({regime['spy_close']}) {'>' if regime['spy_above_200'] else '<='} 200日线({regime['spy_sma200']})"
        if regime["spy_close"] is not None else "SPY数据未获取"
    )
    vix_desc = f"VIX={regime['vix']}" if regime["vix"] is not None else "VIX未获取"

    if regime["spy_close"] is None or regime["vix"] is None:
        regime["status"] = "DATA_ERROR"
        regime["min_score"] = 999.0
        regime["label"] = f"数据保护熔断：{spy_desc}，{vix_desc}，关键大盘指标缺失，已暂停出票"
        print(f"大盘状态: {regime['label']}")
        return regime

    vix_high = regime["vix"] > VIX_CAUTION_LEVEL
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


def calculate_poc(df: pd.DataFrame, lookback: int = POC_LOOKBACK, bins: int = POC_BINS) -> float | None:
    if df is None or len(df) < 10 or "Volume" not in df.columns:
        return None
    sub = df.tail(lookback).dropna(subset=["High", "Low", "Close", "Volume"])
    if len(sub) < 10:
        return None

    low_min = float(sub["Low"].min())
    high_max = float(sub["High"].max())
    if high_max <= low_min or low_min <= 0:
        return None

    typical_price = ((sub["High"] + sub["Low"] + sub["Close"]) / 3.0).values
    volumes = sub["Volume"].clip(lower=0).values
    if float(np.sum(volumes)) <= 0:
        return None

    hist, edges = np.histogram(typical_price, bins=bins, range=(low_min, high_max), weights=volumes)
    max_idx = int(np.argmax(hist))
    poc = (edges[max_idx] + edges[max_idx + 1]) / 2.0
    return round(float(poc), 2)



def calculate_volume_profile(df: pd.DataFrame, lookback: int = 75, bins: int = 24, value_area_pct: float = 0.70) -> dict | None:
    """
    计算指定周期的成交量分布（Volume Profile）：
    - poc: 成交量最大的一档中心价（Point of Control）
    - val / vah: 从 POC 向两侧扩展至覆盖 value_area_pct（默认 70%）总成交量的有量区域下沿/上沿
    仅作参考展示，不介入打分、止损止盈与盈亏比公式。
    """
    if df is None or len(df) < 10 or "Volume" not in df.columns:
        return None
    sub = df.tail(lookback).dropna(subset=["High", "Low", "Close", "Volume"])
    if len(sub) < 10:
        return None

    low_min = float(sub["Low"].min())
    high_max = float(sub["High"].max())
    if high_max <= low_min or low_min <= 0:
        return None

    typical_price = ((sub["High"] + sub["Low"] + sub["Close"]) / 3.0).values
    volumes = sub["Volume"].clip(lower=0).values
    total_vol = float(np.sum(volumes))
    if total_vol <= 0:
        return None

    hist, edges = np.histogram(typical_price, bins=bins, range=(low_min, high_max), weights=volumes)
    poc_idx = int(np.argmax(hist))
    poc = (edges[poc_idx] + edges[poc_idx + 1]) / 2.0

    # 从 POC 向两侧扩展至累计成交量 >= 70%
    low_i = poc_idx
    high_i = poc_idx
    cum_vol = float(hist[poc_idx])
    target_vol = total_vol * value_area_pct

    while cum_vol < target_vol and (low_i > 0 or high_i < bins - 1):
        vol_down = float(hist[low_i - 1]) if low_i > 0 else -1.0
        vol_up = float(hist[high_i + 1]) if high_i < bins - 1 else -1.0
        if vol_up >= vol_down and high_i < bins - 1:
            high_i += 1
            cum_vol += float(hist[high_i])
        elif low_i > 0:
            low_i -= 1
            cum_vol += float(hist[low_i])
        else:
            break

    val = float(edges[low_i])
    vah = float(edges[high_i + 1])
    return {
        "days": len(sub),
        "poc": round(float(poc), 2),
        "val": round(val, 2),
        "vah": round(vah, 2)
    }


def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["Return"] = df["Close"].pct_change()
    df["LogReturn"] = np.log(df["Close"] / df["Close"].shift(1))
    df["Ret20"] = df["Close"].pct_change(20)
    df["SMA20"] = df["Close"].rolling(20).mean()
    df["SMA50"] = df["Close"].rolling(50).mean()
    df["SMA200"] = df["Close"].rolling(200).mean()

    if "Volume" in df.columns:
        df["VolSMA20"] = df["Volume"].rolling(20).mean()
    else:
        df["VolSMA20"] = np.nan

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

    df["LowToClose"] = (df["Low"] / df["Close"]).clip(upper=1.0)
    df["HighToClose"] = (df["High"] / df["Close"]).clip(lower=1.0)

    return df


def evaluate_setup(
    df: pd.DataFrame,
    spy_df: pd.DataFrame | None = None,
    sector_df: pd.DataFrame | None = None
) -> tuple[float, str]:
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    close = float(latest["Close"])
    sma20 = float(latest["SMA20"])
    sma50 = float(latest["SMA50"])
    sma200 = float(latest["SMA200"])
    rsi = float(latest["RSI"])

    if any(pd.isna([sma20, sma50, sma200, rsi, latest["ATR"]])):
        return -1.0, ""

    vol = float(latest["Volume"]) if "Volume" in df.columns and not pd.isna(latest["Volume"]) else np.nan
    vol_sma20 = float(latest["VolSMA20"]) if "VolSMA20" in df.columns and not pd.isna(latest["VolSMA20"]) else np.nan
    has_vol = not pd.isna(vol) and not pd.isna(vol_sma20) and vol_sma20 > 0

    if rsi < 30.0 and close > float(prev["Close"]):
        if close <= sma200 * 0.92:
            return -1.0, ""
        oversold_score = 60.0 + min((30.0 - rsi) * 1.2, 18.0)
        vol_tag = ""
        if has_vol and vol >= vol_sma20 * 1.2:
            oversold_score += 8.0
            vol_tag = "+放量"
        return round(min(oversold_score, 86.0), 1), f"超卖企稳(RSI {rsi:.1f}{vol_tag})"

    if close <= sma200:
        return -1.0, ""
    if rsi > 62.0:
        return -1.0, ""
    dist_20_pre = (close - sma20) / sma20
    dist_50_pre = (close - sma50) / sma50
    if dist_20_pre > 0.05 and dist_50_pre > 0.06:
        return -1.0, ""

    score = 20.0
    tags = ["站稳200日线"]

    if sma20 > sma50 and sma50 > sma200:
        score += 15.0
        tags.append("多头排列")
    elif sma50 > sma200:
        score += 10.0
        tags.append("50>200线")

    if 35.0 <= rsi <= 55.0:
        rsi_pts = 25.0 - abs(rsi - 45.0) * 0.8
        score += rsi_pts
        tags.append(f"RSI蓄力({rsi:.1f})")
    elif 30.0 <= rsi < 35.0:
        score += 15.0
        tags.append(f"深度回调({rsi:.1f})")
    elif 55.0 < rsi <= 62.0:
        score += max(4.0, 10.0 - (rsi - 55.0) * 0.8)

    dist_20 = (close - sma20) / sma20
    dist_50 = (close - sma50) / sma50
    if -0.015 <= dist_20 <= 0.025:
        pb_pts = max(6.0, 15.0 - abs(dist_20) * 350.0)
        score += pb_pts
        tags.append("回踩20日线")
    elif -0.015 <= dist_50 <= 0.025:
        pb_pts = max(6.0, 15.0 - abs(dist_50) * 350.0)
        score += pb_pts
        tags.append("回踩50日线")

    up_close = close > float(prev["Close"])
    bull_candle = close > float(latest["Open"])
    if up_close and bull_candle:
        score += 8.0
        tags.append("收阳企稳")
    elif up_close or bull_candle:
        score += 4.0
        tags.append("止跌")

    if has_vol:
        vol_ratio = vol / vol_sma20
        if up_close and vol_ratio >= 1.15:
            score += 7.0
            tags.append(f"放量({vol_ratio:.1f}x)")
        elif vol_ratio <= 0.85:
            score += 4.0
            tags.append("缩量蓄力")

    ret20 = float(latest["Ret20"]) if "Ret20" in df.columns and not pd.isna(latest["Ret20"]) else np.nan
    if not pd.isna(ret20):
        sec_ret20 = np.nan
        if sector_df is not None and not sector_df.empty and "Ret20" in sector_df.columns:
            sec_ret20 = float(sector_df["Ret20"].iloc[-1])
        spy_ret20 = np.nan
        if spy_df is not None and not spy_df.empty and "Ret20" in spy_df.columns:
            spy_ret20 = float(spy_df["Ret20"].iloc[-1])

        if not pd.isna(sec_ret20):
            rs_vs_sec = ret20 - sec_ret20
            if rs_vs_sec > 0:
                score += min(6.0, rs_vs_sec * 100.0)
                if rs_vs_sec >= 0.02:
                    tags.append(f"强于板块(+{rs_vs_sec * 100:.1f}%)")
        elif not pd.isna(spy_ret20):
            rs_vs_spy = ret20 - spy_ret20
            if rs_vs_spy > 0:
                score += min(6.0, rs_vs_spy * 100.0)

        if not pd.isna(sec_ret20) and not pd.isna(spy_ret20):
            sec_vs_spy = sec_ret20 - spy_ret20
            if sec_vs_spy > 0:
                score += min(4.0, sec_vs_spy * 100.0)
                if sec_vs_spy >= 0.015:
                    tags.append("领涨板块")

    return round(min(score, 100.0), 1), " + ".join(tags)


def filter_correlated_candidates(
    candidates: list[dict],
    dfs: dict[str, pd.DataFrame],
    spy_df: pd.DataFrame | None = None,
    sort_key: str = "tech_score",
    max_select: int | None = TOP_N_SIGNALS
) -> tuple[list[dict], list[str]]:
    if sort_key == "expected_value_r":
        candidates.sort(
            key=lambda x: (x.get("expected_value_r", -999.0), x.get("win_rate", 0.0), x.get("tech_score", 0.0)),
            reverse=True
        )
    else:
        candidates.sort(key=lambda x: x.get("tech_score", 0.0), reverse=True)
    selected = []
    dropped_reasons = []

    returns_60 = {
        c["ticker"]: dfs[c["ticker"]]["LogReturn"].dropna().tail(CORR_LOOKBACK)
        for c in candidates
    }
    returns_252 = {
        c["ticker"]: dfs[c["ticker"]]["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK)
        for c in candidates
    }

    spy_down_dates = None
    if spy_df is not None and "LogReturn" in spy_df.columns:
        spy_ret = spy_df["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK)
        down_mask = spy_ret < -0.005
        if int(down_mask.sum()) >= 20:
            spy_down_dates = spy_ret.index[down_mask]

    for cand in candidates:
        sym = cand["ticker"]
        is_too_correlated = False
        max_corr_seen = 0.0
        max_down_corr_seen = 0.0
        conflict_sym = ""
        conflict_type = ""

        for chosen in selected:
            chosen_sym = chosen["ticker"]
            aligned = pd.concat([returns_60[sym], returns_60[chosen_sym]], axis=1).dropna()
            if len(aligned) >= 30:
                corr = float(aligned.iloc[:, 0].corr(aligned.iloc[:, 1]))
                if not pd.isna(corr):
                    max_corr_seen = max(max_corr_seen, abs(corr))
                    if corr > MAX_PAIRWISE_CORR:
                        is_too_correlated = True
                        conflict_sym = chosen_sym
                        conflict_type = f"全天候相关性 {corr:.2f}"
                        break

            if spy_down_dates is not None:
                aligned_down = pd.concat([returns_252[sym], returns_252[chosen_sym]], axis=1).dropna()
                aligned_down = aligned_down.loc[aligned_down.index.isin(spy_down_dates)]
                if len(aligned_down) >= 18:
                    down_corr = float(aligned_down.iloc[:, 0].corr(aligned_down.iloc[:, 1]))
                    if not pd.isna(down_corr):
                        max_down_corr_seen = max(max_down_corr_seen, down_corr)
                        if down_corr > MAX_DOWNSIDE_CORR:
                            is_too_correlated = True
                            conflict_sym = chosen_sym
                            conflict_type = f"下跌日尾部相关性 {down_corr:.2f}"
                            break

        if is_too_correlated:
            dropped_reasons.append(f"{sym}(与{conflict_sym}{conflict_type}过高)")
        else:
            cand["max_pair_corr"] = round(max_corr_seen, 2)
            cand["max_down_corr"] = round(max_down_corr_seen, 2)
            selected.append(cand)

        if max_select is not None and len(selected) >= max_select:
            break

    return selected, dropped_reasons


def build_correlation_matrix(
    tickers: list[str],
    dfs: dict[str, pd.DataFrame],
    spy_df: pd.DataFrame | None = None
) -> dict:
    if not tickers:
        return {"tickers": [], "all_weather": [], "downside": [], "spy_corr": {}}

    ret60 = {t: dfs[t]["LogReturn"].dropna().tail(CORR_LOOKBACK) for t in tickers if t in dfs}
    ret252 = {t: dfs[t]["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK) for t in tickers if t in dfs}

    spy_ret60 = spy_df["LogReturn"].dropna().tail(CORR_LOOKBACK) if (spy_df is not None and "LogReturn" in spy_df.columns) else None
    spy_down_dates = None
    if spy_df is not None and "LogReturn" in spy_df.columns:
        spy_r = spy_df["LogReturn"].dropna().tail(BOOTSTRAP_LOOKBACK)
        mask = spy_r < -0.005
        if int(mask.sum()) >= 20:
            spy_down_dates = spy_r.index[mask]

    all_mat = []
    down_mat = []
    spy_corr = {}

    for t1 in tickers:
        if spy_ret60 is not None and t1 in ret60:
            al_spy = pd.concat([ret60[t1], spy_ret60], axis=1).dropna()
            if len(al_spy) >= 30:
                c = float(al_spy.iloc[:, 0].corr(al_spy.iloc[:, 1]))
                spy_corr[t1] = round(0.0 if pd.isna(c) else c, 2)
            else:
                spy_corr[t1] = 0.0

        row_all = []
        row_down = []
        for t2 in tickers:
            if t1 == t2:
                row_all.append(1.0)
                row_down.append(1.0)
                continue
            al = pd.concat([ret60[t1], ret60[t2]], axis=1).dropna()
            if len(al) >= 30:
                c = float(al.iloc[:, 0].corr(al.iloc[:, 1]))
                row_all.append(round(0.0 if pd.isna(c) else c, 2))
            else:
                row_all.append(0.0)

            if spy_down_dates is not None:
                ald = pd.concat([ret252[t1], ret252[t2]], axis=1).dropna()
                ald = ald.loc[ald.index.isin(spy_down_dates)]
                if len(ald) >= 18:
                    cd = float(ald.iloc[:, 0].corr(ald.iloc[:, 1]))
                    row_down.append(round(0.0 if pd.isna(cd) else cd, 2))
                else:
                    row_down.append(row_all[-1])
            else:
                row_down.append(row_all[-1])

        all_mat.append(row_all)
        down_mat.append(row_down)

    return {
        "tickers": tickers,
        "all_weather": all_mat,
        "downside": down_mat,
        "spy_corr": spy_corr
    }


def compute_portfolio_stats(
    tickers: list[str],
    realized_r_map: dict[str, np.ndarray],
    sl_hit_map: dict[str, np.ndarray]
) -> dict:
    empty_port = {"joint_sl_threshold": 0, "joint_sl_prob_pct": 0.0, "portfolio_var95_r": 0.0, "evaluated_count": 0}
    valid_tickers = [t for t in tickers if t in realized_r_map and t in sl_hit_map]
    if not valid_tickers:
        return empty_port
    r_mat = np.column_stack([realized_r_map[t] for t in valid_tickers])
    sl_mat = np.column_stack([sl_hit_map[t] for t in valid_tickers])
    n_q = r_mat.shape[1]
    sl_threshold = min(3, n_q) if n_q >= 2 else 1
    joint_sl_prob = float(np.mean(sl_mat.sum(axis=1) >= sl_threshold) * 100)
    port_total_r = r_mat.sum(axis=1)
    var95_r = float(np.percentile(port_total_r, 5))
    return {
        "joint_sl_threshold": sl_threshold,
        "joint_sl_prob_pct": round(joint_sl_prob, 1),
        "portfolio_var95_r": round(var95_r, 2),
        "evaluated_count": n_q,
    }


def run_joint_monte_carlo(
    selected: list[dict],
    dfs: dict[str, pd.DataFrame],
    return_sim_maps: bool = False
):
    n_assets = len(selected)
    empty_port = {"joint_sl_threshold": 0, "joint_sl_prob_pct": 0.0, "portfolio_var95_r": 0.0, "evaluated_count": 0}
    if n_assets == 0:
        return ([], [], empty_port, {}, {}) if return_sim_maps else ([], [], empty_port)

    tickers = [item["ticker"] for item in selected]
    ret_df = pd.DataFrame({
        t: dfs[t]["LogReturn"] for t in tickers
    }).tail(BOOTSTRAP_LOOKBACK + 5).dropna().tail(BOOTSTRAP_LOOKBACK)

    if len(ret_df) < 40:
        msg = [f"共同有效历史交易日不足40天({len(ret_df)}天)"]
        return ([], msg, empty_port, {}, {}) if return_sim_maps else ([], msg, empty_port)

    common_idx = ret_df.index
    low_ratio_df = pd.DataFrame({t: dfs[t].loc[common_idx, "LowToClose"] for t in tickers}).fillna(1.0)
    high_ratio_df = pd.DataFrame({t: dfs[t].loc[common_idx, "HighToClose"] for t in tickers}).fillna(1.0)

    col_means = np.mean(ret_df.values, axis=0, keepdims=True)
    demeaned_rets = ret_df.values - 0.5 * col_means
    n_hist = len(demeaned_rets)
    n_blocks = int(np.ceil(FORECAST_DAYS / BLOCK_SIZE))

    rng = np.random.default_rng(seed=42)
    start_indices = rng.integers(0, n_hist - BLOCK_SIZE + 1, size=(SIMULATIONS, n_blocks))
    offsets = np.arange(BLOCK_SIZE)
    block_indices = (start_indices[:, :, None] + offsets[None, None, :]).reshape(SIMULATIONS, -1)[:, :FORECAST_DAYS]

    sampled_log_rets = demeaned_rets[block_indices]
    sampled_low_ratios = low_ratio_df.values[block_indices]
    sampled_high_ratios = high_ratio_df.values[block_indices]

    final_output = []
    mc_rejected = []
    realized_r_map = {}
    sl_hit_map = {}
    mc_details = {}

    for idx, item in enumerate(selected):
        df = dfs[item["ticker"]]
        latest = df.iloc[-1]
        entry_price = round(float(latest["Close"]), 2)
        atr = float(latest["ATR"])
        rsi = float(latest["RSI"])

        poc_price = calculate_poc(df, lookback=POC_LOOKBACK, bins=POC_BINS)
        poc_dist_pct = None
        if poc_price is not None and poc_price > 0:
            poc_dist_pct = round(((entry_price - poc_price) / poc_price) * 100.0, 2)
        vp_75 = calculate_volume_profile(df, lookback=75, bins=24)
        vp_250 = calculate_volume_profile(df, lookback=250, bins=24)

        swing_low = float(df["Low"].tail(SL_SWING_LOOKBACK).min())
        struct_sl = swing_low - 0.25 * atr
        sl_floor = entry_price - SL_ATR_MAX_MULT * atr
        sl_ceil = entry_price - SL_ATR_MIN_MULT * atr
        stop_loss = round(max(sl_floor, min(sl_ceil, struct_sl)), 2)
        risk_per_share = entry_price - stop_loss
        if risk_per_share <= 0:
            continue

        if struct_sl > sl_floor and struct_sl < sl_ceil:
            sl_basis = f"近{SL_SWING_LOOKBACK}日低点(${swing_low:.2f})下移0.25ATR"
        elif struct_sl <= sl_floor:
            sl_basis = f"上限保护{SL_ATR_MAX_MULT}×ATR"
        else:
            sl_basis = f"下限保护{SL_ATR_MIN_MULT}×ATR"

        daily_log_returns = sampled_log_rets[:, :, idx]
        price_paths = entry_price * np.exp(np.cumsum(daily_log_returns, axis=1))

        intraday_lows = price_paths * sampled_low_ratios[:, :, idx]
        intraday_highs = price_paths * sampled_high_ratios[:, :, idx]

        path_maxs = intraday_highs.max(axis=1)
        path_ends = price_paths[:, -1]

        mc_target_70 = float(np.percentile(path_maxs, 70))
        recent_high = float(df["High"].tail(TP_RESIST_LOOKBACK).max())
        if recent_high > entry_price and recent_high < mc_target_70:
            take_profit = round(recent_high, 2)
            tp_basis = f"近{TP_RESIST_LOOKBACK}日前高阻力(${recent_high:.2f})"
        else:
            take_profit = round(mc_target_70, 2)
            tp_basis = f"MC模拟70%分位上沿(${mc_target_70:.2f})"

        reward_per_share = take_profit - entry_price
        if reward_per_share <= 0:
            mc_rejected.append(f"{item['ticker']}(无合理上行空间)")
            continue
        rr_ratio = round(reward_per_share / risk_per_share, 2)

        sl_mask = intraday_lows <= stop_loss
        tp_mask = intraday_highs >= take_profit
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

        if rr_ratio >= MIN_NATURAL_RR and win_rate >= MIN_WIN_RATE and ev_r >= MIN_EV_R:
            realized_r_map[item["ticker"]] = realized_r
            sl_hit_map[item["ticker"]] = sl_loss
            mc_details[item["ticker"]] = {
                "mc_rr": rr_ratio,
                "mc_tp": take_profit,
                "mc_sl": stop_loss,
                "mc_win_rate": win_rate,
                "mc_ev_r": ev_r,
                "reject_reason": ""
            }

            sector_en = item["sector"]
            reason = item["setup_reason"]
            if item.get("earnings_unverified"):
                reason = f"{reason} (财报日未确认)"

            earnings_note = "财报日未确认，下单前请人工核对" if item.get("earnings_unverified") else "未来14个自然日内无财报"
            corr_val = item.get("max_pair_corr", 0.0)
            down_corr_val = item.get("max_down_corr", 0.0)
            poc_note = (
                f"；近{POC_LOOKBACK}日筹码密集区 POC ${poc_price}（入场距 POC {'+' if poc_dist_pct >= 0 else ''}{poc_dist_pct}%）"
                if poc_price is not None and poc_dist_pct is not None else ""
            )
            why_selected = (
                f"技术评分 {item['tech_score']}/100（{item['setup_reason']}）；"
                f"{earnings_note}；全天候最高相关性 {corr_val} (≤{MAX_PAIRWISE_CORR})，"
                f"下跌日尾部相关性 {down_corr_val} (≤{MAX_DOWNSIDE_CORR}){poc_note}。"
            )
            why_win_rate = (
                f"止损依据：{sl_basis}（${stop_loss}）；止盈依据：{tp_basis}（${take_profit}）。"
                f"基于近{len(ret_df)}个交易日真实2日块抽样10,000次（含日内影线与折半漂移），"
                f"自然盈亏比 {rr_ratio}:1，正收益路径占比 {win_rate}%，单笔期望 +{ev_r}R。"
            )

            paths_with_entry = np.column_stack([np.full((SIMULATIONS, 1), entry_price), price_paths])
            pcts = np.percentile(paths_with_entry, [10, 25, 50, 75, 90], axis=0)
            sample_indices = np.linspace(0, SIMULATIONS - 1, 12, dtype=int)
            sample_paths = [
                [round(float(v), 2) for v in paths_with_entry[si]]
                for si in sample_indices
            ]
            neither = ~(tp_win | sl_loss)
            time_win = neither & (end_r > 0)
            time_loss = neither & (end_r <= 0)
            mc_chart = {
                "days": list(range(FORECAST_DAYS + 1)),
                "p10": [round(float(v), 2) for v in pcts[0]],
                "p25": [round(float(v), 2) for v in pcts[1]],
                "p50": [round(float(v), 2) for v in pcts[2]],
                "p75": [round(float(v), 2) for v in pcts[3]],
                "p90": [round(float(v), 2) for v in pcts[4]],
                "sample_paths": sample_paths,
                "outcomes": {
                    "tp_pct": round(float(np.mean(tp_win) * 100), 1),
                    "sl_pct": round(float(np.mean(sl_loss) * 100), 1),
                    "time_win_pct": round(float(np.mean(time_win) * 100), 1),
                    "time_loss_pct": round(float(np.mean(time_loss) * 100), 1)
                }
            }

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
                "poc_price": poc_price,
                "poc_dist_pct": poc_dist_pct,
                "vp_75": vp_75,
                "vp_250": vp_250,
                "reward_risk_ratio": rr_ratio,
                "expected_value_r": ev_r,
                "atr_14": round(atr, 2),
                "rsi_14": round(rsi, 1),
                "max_pair_corr": corr_val,
                "max_down_corr": down_corr_val,
                "sl_basis": sl_basis,
                "tp_basis": tp_basis,
                "mc_chart": mc_chart
            })
        else:
            reasons = []
            if rr_ratio < MIN_NATURAL_RR:
                reasons.append(f"盈亏比{rr_ratio}:1(<{MIN_NATURAL_RR})")
            if win_rate < MIN_WIN_RATE:
                reasons.append(f"胜率{win_rate}%(<{int(MIN_WIN_RATE)}%)")
            if ev_r < MIN_EV_R:
                reasons.append(f"EV {ev_r}R(<{MIN_EV_R}R)")
            reason_str = " / ".join(reasons)
            mc_details[item["ticker"]] = {
                "mc_rr": rr_ratio,
                "mc_tp": take_profit,
                "mc_sl": stop_loss,
                "mc_win_rate": win_rate,
                "mc_ev_r": ev_r,
                "reject_reason": f"未过MC: {reason_str}"
            }
            mc_rejected.append(f"{item['ticker']}(盈亏比{rr_ratio}:1, 胜率{win_rate}%, EV {ev_r}R)")

    final_output.sort(key=lambda x: x["expected_value_r"], reverse=True)
    portfolio_stats = compute_portfolio_stats(
        [x["ticker"] for x in final_output], realized_r_map, sl_hit_map
    )
    if return_sim_maps:
        return final_output, mc_rejected, portfolio_stats, realized_r_map, sl_hit_map, mc_details
    return final_output, mc_rejected, portfolio_stats


def main():
    universe = load_universe()
    all_tickers = [t for tickers in universe.values() for t in tickers]
    etf_tickers = list(SECTOR_ETF.values())
    download_tickers = sorted(set(all_tickers + etf_tickers + ["SPY", "^VIX"]))
    print(f"正在拉取 {len(all_tickers)} 只跨行业蓝筹股、11 个行业 ETF 及 SPY/VIX 最新日线行情...")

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

    spy_df = None
    sector_etf_dfs = {}
    if is_multi:
        lvl0 = raw_data.columns.get_level_values(0)
        if "SPY" in lvl0:
            spy_raw = raw_data["SPY"].dropna(subset=["Close", "High", "Low"])
            if len(spy_raw) >= 200:
                spy_df = calculate_indicators(spy_raw)
        for sec, etf_sym in SECTOR_ETF.items():
            if etf_sym in lvl0:
                etf_raw = raw_data[etf_sym].dropna(subset=["Close", "High", "Low"])
                if len(etf_raw) >= 50:
                    sector_etf_dfs[sec] = calculate_indicators(etf_raw)

    processed_dfs = {}
    sector_winners = []
    earnings_skipped = []
    near_misses = []
    scanned_count = 0
    pool_rows = []

    for sector, tickers in universe.items():
        sector_cands = []
        sec_etf_df = sector_etf_dfs.get(sector)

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
                score, reason = evaluate_setup(df, spy_df=spy_df, sector_df=sec_etf_df)

                latest = df.iloc[-1]
                close_p = round(float(latest["Close"]), 2)
                atr = float(latest["ATR"]) if not pd.isna(latest["ATR"]) else 0.0
                rsi_val = round(float(latest["RSI"]), 1) if not pd.isna(latest["RSI"]) else None
                sma200_val = float(latest["SMA200"]) if not pd.isna(latest["SMA200"]) else np.nan
                above_sma200 = bool(close_p > sma200_val) if not pd.isna(sma200_val) else False

                swing_low = float(df["Low"].tail(SL_SWING_LOOKBACK).min())
                if atr > 0:
                    struct_sl = swing_low - 0.25 * atr
                    stop_loss = round(max(close_p - SL_ATR_MAX_MULT * atr, min(close_p - SL_ATR_MIN_MULT * atr, struct_sl)), 2)
                else:
                    stop_loss = 0.0
                recent_high = round(float(df["High"].tail(TP_RESIST_LOOKBACK).max()), 2)
                rr_est = round((recent_high - close_p) / (close_p - stop_loss), 2) if (stop_loss > 0 and close_p > stop_loss and recent_high > close_p) else 0.0
                poc_p = calculate_poc(df, lookback=POC_LOOKBACK, bins=POC_BINS)
                vp_75_p = calculate_volume_profile(df, lookback=75, bins=24)
                vp_250_p = calculate_volume_profile(df, lookback=250, bins=24)

                pool_rows.append({
                    "ticker": sym,
                    "sector": sector,
                    "sector_zh": SECTOR_ZH.get(sector, sector),
                    "close": close_p,
                    "rsi": rsi_val,
                    "atr": round(atr, 2),
                    "above_sma200": above_sma200,
                    "tech_score": round(score, 1) if score > 0 else 0.0,
                    "status": "观察中",
                    "setup_reason": reason or ("跌破200日线" if not above_sma200 else "未触发回踩形态"),
                    "est_sl": stop_loss,
                    "est_tp": recent_high,
                    "est_rr": rr_est,
                    "poc_price": poc_p,
                    "vp_75": vp_75_p,
                    "vp_250": vp_250_p
                })

                if regime["status"] not in ("HIGH_RISK", "DATA_ERROR"):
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

        if regime["status"] not in ("HIGH_RISK", "DATA_ERROR"):
            sector_cands.sort(key=lambda x: x["tech_score"], reverse=True)
            for cand in sector_cands[:3]:
                earn_status = check_earnings_status(cand["ticker"])
                if earn_status == "upcoming":
                    print(f"[{cand['ticker']}] 未来 14 个自然日内有财报，顺延同行业下一顺位。")
                    earnings_skipped.append(cand["ticker"])
                    continue
                cand["earnings_unverified"] = (earn_status == "unknown")
                sector_winners.append(cand)
                break

    mc_qualified, mc_rejected, _, realized_r_map, sl_hit_map, mc_details = run_joint_monte_carlo(
        sector_winners, processed_dfs, return_sim_maps=True
    )
    final_signals, corr_dropped = filter_correlated_candidates(
        mc_qualified, processed_dfs, spy_df=spy_df, sort_key="expected_value_r", max_select=TOP_N_SIGNALS
    )
    for sig in final_signals:
        earnings_note = "财报日未确认，下单前请人工核对" if "(财报日未确认)" in sig.get("setup_reason", "") else f"未来{EARNINGS_BLACKOUT_DAYS}个自然日内无财报"
        poc_note = (
            f"；近{POC_LOOKBACK}日筹码密集区 POC ${sig['poc_price']}（入场距 POC {'+' if sig['poc_dist_pct'] >= 0 else ''}{sig['poc_dist_pct']}%）"
            if sig.get("poc_price") is not None and sig.get("poc_dist_pct") is not None else ""
        )
        sig["why_selected"] = (
            f"技术评分 {sig['tech_score']}/100（{sig['setup_reason']}）；"
            f"{earnings_note}；全天候最高相关性 {sig.get('max_pair_corr', 0.0)} (≤{MAX_PAIRWISE_CORR})，"
            f"下跌日尾部相关性 {sig.get('max_down_corr', 0.0)} (≤{MAX_DOWNSIDE_CORR}){poc_note}。"
        )
    portfolio_stats = compute_portfolio_stats(
        [s["ticker"] for s in final_signals], realized_r_map, sl_hit_map
    )
    final_tickers = [s["ticker"] for s in final_signals]
    final_ticker_set = set(final_tickers)
    winner_ticker_set = {w["ticker"] for w in sector_winners}
    correlation_matrix = build_correlation_matrix(final_tickers, processed_dfs, spy_df=spy_df)

    # 标记全池状态并回写 MC 实际盈亏比与淘汰原因
    for row in pool_rows:
        tk = row["ticker"]
        row["reject_reason"] = ""
        row["mc_rr"] = None
        row["mc_win_rate"] = None
        row["mc_ev_r"] = None
        if tk in mc_details:
            d = mc_details[tk]
            row["mc_rr"] = d["mc_rr"]
            row["mc_win_rate"] = d["mc_win_rate"]
            row["mc_ev_r"] = d["mc_ev_r"]
            row["est_rr"] = d["mc_rr"]
            row["est_tp"] = d["mc_tp"]
            row["est_sl"] = d["mc_sl"]
            row["reject_reason"] = d["reject_reason"]
        if tk in final_ticker_set:
            row["status"] = "MC入选"
        elif tk in winner_ticker_set:
            row["status"] = "技术达标"
            if not row["reject_reason"] and tk not in {x["ticker"] for x in mc_qualified}:
                row["reject_reason"] = "未过MC模拟"
            elif not row["reject_reason"]:
                row["reject_reason"] = "相关性过滤剔除"
        elif row["tech_score"] >= min_score and regime["status"] not in ("HIGH_RISK", "DATA_ERROR"):
            row["status"] = "技术候选"
            row["reject_reason"] = "同行业顺位落后于冠军"

    pool_rows.sort(key=lambda x: (
        2 if x["status"] == "MC入选" else (1 if x["status"] in ("技术达标", "技术候选") else 0),
        x["tech_score"],
        x["est_rr"]
    ), reverse=True)

    regime_label = regime["label"]
    if portfolio_stats.get("evaluated_count", 0) >= 2:
        k = portfolio_stats["joint_sl_threshold"]
        p_sl = portfolio_stats["joint_sl_prob_pct"]
        var95 = portfolio_stats["portfolio_var95_r"]
        regime_label = f"{regime_label} ｜ 组合压力测试：10日内≥{k}只同时止损概率 {p_sl}%，95%分位风险 {var95}R"

    empty_reason = ""
    if len(final_signals) == 0:
        if regime["status"] in ("HIGH_RISK", "DATA_ERROR"):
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
            corr_str = f"；相关性剔除：{'、'.join(corr_dropped)}" if corr_dropped else ""
            empty_reason = (
                f"风控期望未达标：共评估 {len(sector_winners)} 只技术面合格行业冠军，"
                f"但自然定价模拟未达到门槛（自然盈亏比≥{MIN_NATURAL_RR}:1、胜率≥{int(MIN_WIN_RATE)}%、EV≥{MIN_EV_R}R）：{mc_str}{corr_str}。"
            )

    myt_tz = timezone(timedelta(hours=8))
    now_myt = datetime.now(myt_tz).strftime("%Y-%m-%d %H:%M:%S MYT")

    payload = {
        "updated_at": now_myt,
        "market_regime": regime["status"],
        "regime_label": regime_label,
        "scanned_count": scanned_count,
        "tech_passed_count": len(sector_winners),
        "portfolio_risk": portfolio_stats,
        "correlation_matrix": correlation_matrix,
        "empty_reason": empty_reason,
        "horizon_days": FORECAST_DAYS,
        "simulations": SIMULATIONS,
        "total_selected": len(final_signals),
        "signals": final_signals
    }

    with open("signals.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    pool_payload = {
        "updated_at": now_myt,
        "total": len(pool_rows),
        "stocks": pool_rows
    }
    with open("pool_snapshot.json", "w", encoding="utf-8") as f:
        json.dump(pool_payload, f, ensure_ascii=False, indent=2)

    # 导出最近 120 根日 K 线快照（精简数组格式：[date, o, h, l, c, v]），供前端 0 延迟秒开与离线兜底
    kline_map = {}
    for sym, df in processed_dfs.items():
        sub = df.tail(120).dropna(subset=["Open", "High", "Low", "Close"])
        bars = []
        for idx_dt, r in sub.iterrows():
            vol_val = int(r["Volume"]) if ("Volume" in sub.columns and not pd.isna(r["Volume"])) else 0
            bars.append([
                idx_dt.strftime("%Y-%m-%d"),
                round(float(r["Open"]), 2),
                round(float(r["High"]), 2),
                round(float(r["Low"]), 2),
                round(float(r["Close"]), 2),
                vol_val
            ])
        if bars:
            kline_map[sym] = bars
    kline_payload = {
        "updated_at": now_myt,
        "bars": 120,
        "data": kline_map
    }
    with open("kline_data.json", "w", encoding="utf-8") as f:
        json.dump(kline_payload, f, ensure_ascii=False, separators=(",", ":"))

    print(f"扫描完成！状态: {regime['status']} | 选中: {len(final_signals)} 只 | 全池快照: {len(pool_rows)} 只 | K线快照: {len(kline_map)} 只 | 诊断: {empty_reason or '正常出票'}")


if __name__ == "__main__":
    main()
