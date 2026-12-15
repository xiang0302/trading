import io
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
import pandas as pd
import requests
import yfinance as yf

MIN_MARKET_CAP = 50_000_000_000  # 最低市值门槛：500 亿美元
MAX_PER_SECTOR = 10              # 每个 GICS 行业保留市值前 10 的龙头
MAX_WORKERS = 6                  # 受控并发数，兼顾速度与防 Yahoo 429 限流

# 剔除同一家公司的重复次级股，避免占用同行业名额
DUAL_CLASS_EXCLUDE = {"GOOG", "FOXA", "NWSA", "UA"}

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
    df["Symbol"] = df["Symbol"].astype(str).str.strip().str.replace(".", "-", regex=False)
    df = df[~df["Symbol"].isin(DUAL_CLASS_EXCLUDE)].drop_duplicates(subset=["Symbol"])
    return df


def fetch_market_cap_with_retry(sym: str, retries: int = 2) -> tuple[str, float | None]:
    for attempt in range(retries + 1):
        try:
            ticker_obj = yf.Ticker(sym)
            fast_info = ticker_obj.fast_info
            mcap = getattr(fast_info, "market_cap", None)
            last_price = getattr(fast_info, "last_price", None)
            if mcap and mcap >= MIN_MARKET_CAP and last_price and last_price > 0:
                return sym, float(mcap)
            return sym, None
        except Exception:
            if attempt < retries:
                time.sleep(0.6 * (attempt + 1))
    return sym, None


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

    symbol_sector = dict(zip(sp500_df["Symbol"], sp500_df["GICS Sector"]))
    all_symbols = list(symbol_sector.keys())
    print(f"共获取 {len(all_symbols)} 只标普 500 成分股（已去重同公司多类股），开始受控并发筛选市值...")

    sector_candidates: dict[str, list[tuple[str, float]]] = {
        sec: [] for sec in sp500_df["GICS Sector"].unique()
    }

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(fetch_market_cap_with_retry, sym): sym for sym in all_symbols}
        for future in as_completed(futures):
            sym, mcap = future.result()
            if mcap is not None:
                sec = symbol_sector[sym]
                sector_candidates[sec].append((sym, mcap))

    new_universe = {}
    for sector, candidates in sorted(sector_candidates.items()):
        candidates.sort(key=lambda x: x[1], reverse=True)
        selected_syms = [item[0] for item in candidates[:MAX_PER_SECTOR]]

        if len(selected_syms) >= 3:
            new_universe[sector] = selected_syms
        else:
            new_universe[sector] = FALLBACK_UNIVERSE.get(sector, selected_syms)

        print(f"[{sector}] 已收录 {len(new_universe[sector])} 只大盘蓝筹: {new_universe[sector]}")

    save_universe(new_universe, source="S&P 500 Dynamic Filter (>50B Market Cap, Deduplicated)")


if __name__ == "__main__":
    main()
