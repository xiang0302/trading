import io
import json
from datetime import datetime, timezone, timedelta
import pandas as pd
import requests
import yfinance as yf

MIN_MARKET_CAP = 50_000_000_000  # 最低市值门槛：500 亿美元
MAX_PER_SECTOR = 10              # 每个 GICS 行业保留市值前 10 的龙头

FALLBACK_UNIVERSE = {
    "Information Technology": ["AAPL", "MSFT", "NVDA", "AVGO", "ORCL", "CRM", "AMD", "ADBE"],
    "Communication Services": ["GOOGL", "META", "NFLX", "TMUS", "DIS", "VZ", "T"],
    "Financials": ["JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "BLK"],
    "Health Care": ["LLY", "UNH", "JNJ", "ABBV", "MRK", "TMO", "ABT", "PFE"],
    "Consumer Discretionary": ["AMZN", "TSLA", "HD", "MCD", "BKNG", "LOW", "NKE", "SBUX"],
    "Consumer Staples": ["WMT", "PG", "COST", "KO", "PEP", "PM", "MDLZ", "CL"],
    "Industrials": ["CAT", "GE", "UNP", "HON", "ETN", "RTX", "ADP", "DE"],
    "Energy": ["XOM", "CVX", "COP", "SLB", "EOG", "MPC", "PSX", "WMB"],
    "Utilities": ["NEE", "SO", "DUK", "CEG", "AEP", "SRE", "D", "EXC"],
    "Materials": ["LIN", "SHW", "APD", "FCX", "ECL", "NEM", "CTVA", "NUE"],
    "Real Estate": ["PLD", "AMT", "EQIX", "WELL", "SPG", "PSA", "O", "DLR"]
}


def fetch_sp500_table() -> pd.DataFrame:
    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    headers = {"User-Agent": "Mozilla/5.0"}
    resp = requests.get(url, headers=headers, timeout=15)
    resp.raise_for_status()
    tables = pd.read_html(io.StringIO(resp.text))
    df = tables[0][["Symbol", "Security", "GICS Sector"]].copy()
    df["Symbol"] = df["Symbol"].str.replace(".", "-", regex=False)
    return df


def save_universe(universe_dict: dict, source: str):
    myt_tz = timezone(timedelta(hours=8))
    payload = {
        "updated_at": datetime.now(myt_tz).strftime("%Y-%m-%d %H:%M:%S MYT"),
        "source": source,
        "total_tickers": sum(len(v) for v in universe_dict.values()),
        "sectors": universe_dict
    }
    with open("universe.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"universe.json 更新完成，总计 {payload['total_tickers']} 只蓝筹股。")


def main():
    print("开始每周动态更新 GICS 11 大行业蓝筹股票池...")
    try:
        sp500_df = fetch_sp500_table()
    except Exception as e:
        print(f"抓取标普 500 列表失败，启用兜底蓝筹池: {e}")
        save_universe(FALLBACK_UNIVERSE, source="fallback")
        return

    grouped = sp500_df.groupby("GICS Sector")
    new_universe = {}

    for sector, group in grouped:
        candidates = []
        # 遍历该行业全部成分股，避免按字母顺序 [:25] 截断导致漏掉 MSFT/NVDA/UNH 等大盘股
        symbols = group["Symbol"].tolist()
        for sym in symbols:
            try:
                ticker_obj = yf.Ticker(sym)
                fast_info = ticker_obj.fast_info
                mcap = getattr(fast_info, "market_cap", None)
                if mcap and mcap >= MIN_MARKET_CAP:
                    candidates.append((sym, float(mcap)))
            except Exception:
                continue

        candidates.sort(key=lambda x: x[1], reverse=True)
        selected_syms = [item[0] for item in candidates[:MAX_PER_SECTOR]]

        if len(selected_syms) >= 3:
            new_universe[sector] = selected_syms
        else:
            new_universe[sector] = FALLBACK_UNIVERSE.get(sector, selected_syms)

        print(f"[{sector}] 已收录 {len(new_universe[sector])} 只大盘蓝筹: {new_universe[sector]}")

    save_universe(new_universe, source="S&P 500 Dynamic Filter (>50B Market Cap)")


if __name__ == "__main__":
    main()
