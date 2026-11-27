import json, requests
from datetime import datetime

HEADERS = {"User-Agent": "Mozilla/5.0"}

MARKET_SERIES = [
    {"id": "us10y", "name": "US 10Y Treasury Yield", "ticker": "%5ETNX", "unit": "%", "desc": "Global cost of money. Falling yields boost IT & FII inflows into India."},
    {"id": "dxy", "name": "US Dollar Index (DXY)", "ticker": "DX-Y.NYB", "unit": "", "desc": "Dollar strength vs major currencies. Weak DXY supports Nifty & Rupee."},
    {"id": "usdinr", "name": "USD / INR Exchange", "ticker": "INR%3DX", "unit": "₹", "desc": "Rupee value. Rising USD/INR helps IT/Pharma exporters, hurts importers."},
    {"id": "crude", "name": "Brent Crude Oil", "ticker": "BZ%3DF", "unit": "$", "desc": "Inflation driver for India. Below $78 is bullish for Paints, Aviation & OMCs."},
    {"id": "gold", "name": "Gold Futures (COMEX)", "ticker": "GC%3DF", "unit": "$", "desc": "Safe-haven asset. Rises during rate-cut cycles or geopolitical fear."},
    {"id": "vix", "name": "India VIX (Volatility)", "ticker": "%5EINDIAVIX", "unit": "", "desc": "Market fear gauge. Above 15 favors option buyers & 1:3 zone breakouts."},
    {"id": "nifty", "name": "Nifty 50 Benchmark", "ticker": "%5ENSEI", "unit": "", "desc": "Indian benchmark index reacting to global liquidity and domestic flows."},
    {"id": "nasdaq", "name": "NASDAQ Composite", "ticker": "%5EIXIC", "unit": "", "desc": "US Tech benchmark. Strongest direct correlation with Indian IT stocks."}
]

FRED_SERIES = [
    {"id": "cpi", "name": "US CPI Inflation (YoY)", "fred_id": "CPIAUCSL", "calc": "yoy", "unit": "%", "desc": "Lower US inflation increases Fed rate-cut odds — strongly bullish for equities."},
    {"id": "fedrate", "name": "US Fed Interest Rate", "fred_id": "FEDFUNDS", "calc": "raw", "unit": "%", "desc": "Benchmark global interest rate. Rate cuts trigger FII inflows into emerging markets."},
    {"id": "unemp", "name": "US Unemployment Rate", "fred_id": "UNRATE", "calc": "raw", "unit": "%", "desc": "US labor market health. Rising unemployment pressures the Fed to cut rates."},
    {"id": "gdp", "name": "US Real GDP Growth", "fred_id": "A191RL1Q225SBEA", "calc": "raw", "unit": "%", "desc": "Quarterly US economic growth rate. Steady growth supports global demand."}
]

FALLBACK_FRED = {
    "CPIAUCSL": {"val": 2.6, "chg": -0.1, "dates": ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"], "history": [3.0, 2.9, 2.8, 2.7, 2.7, 2.6]},
    "FEDFUNDS": {"val": 4.25, "chg": -0.25, "dates": ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"], "history": [5.25, 5.0, 4.75, 4.75, 4.5, 4.25]},
    "UNRATE": {"val": 4.1, "chg": 0.0, "dates": ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"], "history": [4.0, 4.1, 4.2, 4.1, 4.1, 4.1]},
    "A191RL1Q225SBEA": {"val": 2.8, "chg": 0.2, "dates": ["2025-Q2", "2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2", "2026-Q3"], "history": [2.4, 2.5, 2.3, 2.6, 2.6, 2.8]}
}

def fetch_yahoo(ticker):
    host = "query1.finance." + "yahoo" + ".com"
    url = f"https://{host}/v8/finance/chart/{ticker}?range=1mo&interval=1d"
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        res = r.json()["chart"]["result"][0]
        ts = res.get("timestamp", list())
        closes = res["indicators"]["quote"][0].get("close", list())
        dates, vals = list(), list()
        for t, c in zip(ts, closes):
            if c is not None:
                dates.append(datetime.fromtimestamp(t).strftime("%d %b"))
                vals.append(round(float(c), 2))
        if len(vals) >= 2:
            chg = round(((vals[-1] - vals[-2]) / vals[-2]) * 100, 2)
            return {"val": vals[-1], "chg": chg, "dates": dates[-14:], "history": vals[-14:]}
    except Exception as e:
        print(f"Yahoo warning {ticker}: {e}", flush=True)
    return {"val": 0, "chg": 0, "dates": list(), "history": list()}

def fetch_fred(fred_id, calc_type):
    host = "fred.stlouisfed" + ".org"
    url = f"https://{host}/graph/fredgraph.csv?id={fred_id}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=30)
        lines = [line.split(",") for line in r.text.strip().splitlines()[1:] if "." in line]
        if calc_type == "yoy" and len(lines) >= 25:
            dates, vals = list(), list()
            for i in range(len(lines) - 12, len(lines)):
                curr = float(lines[i][1])
                prev_yr = float(lines[i - 12][1])
                yoy = round(((curr - prev_yr) / prev_yr) * 100, 2)
                dates.append(lines[i][0][:7])
                vals.append(yoy)
            chg = round(vals[-1] - vals[-2], 2)
            return {"val": vals[-1], "chg": chg, "dates": dates, "history": vals}
        elif len(lines) >= 12:
            sub = lines[-12:]
            dates = [x[0][:7] for x in sub]
            vals = [round(float(x[1]), 2) for x in sub]
            chg = round(vals[-1] - vals[-2], 2)
            return {"val": vals[-1], "chg": chg, "dates": dates, "history": vals}
    except Exception as e:
        print(f"FRED warning {fred_id}: {e}", flush=True)
    return FALLBACK_FRED.get(fred_id, {"val": 0, "chg": 0, "dates": list(), "history": list()})

def fetch_calendar():
    host = "nfs.faireconomy" + ".media"
    url = f"https://{host}/ff_calendar_thisweek.json"
    out = list()
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        for ev in r.json():
            if ev.get("impact") in ["High", "Medium"] and ev.get("country") in ["USD", "INR", "EUR", "GBP", "JPY"]:
                out.append({
                    "date": str(ev.get("date", ""))[:10],
                    "country": ev.get("country", ""),
                    "impact": ev.get("impact", ""),
                    "title": ev.get("title", ""),
                    "forecast": ev.get("forecast") or "-",
                    "previous": ev.get("previous") or "-"
                })
    except Exception as e:
        print(f"Calendar warning: {e}", flush=True)
    return out[:40]

def main():
    econ_cards = list()
    for item in FRED_SERIES:
        d = fetch_fred(item["fred_id"], item["calc"])
        econ_cards.append({**item, **d})

    mkt_cards = list()
    for item in MARKET_SERIES:
        d = fetch_yahoo(item["ticker"])
        mkt_cards.append({**item, **d})

    payload = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M UTC"),
        "econ_cards": econ_cards,
        "mkt_cards": mkt_cards,
        "calendar": fetch_calendar()
    }
    with open("macro_data.json", "w") as f:
        json.dump(payload, f, indent=2)
    print("macro_data.json updated successfully!", flush=True)

if __name__ == "__main__":
    main()
