import os, io, time, pyotp, requests, pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from SmartApi import SmartConnect

API_KEY = (os.environ.get("ANGEL_API_KEY") or "").strip()
CLIENT_ID = (os.environ.get("ANGEL_CLIENT_ID") or "").strip()
MPIN = (os.environ.get("ANGEL_MPIN") or "").strip()
TOTP = (os.environ.get("ANGEL_TOTP_SECRET") or "").replace(" ", "").strip()
HOOK = (os.environ.get("SHEET_WEBHOOK") or "").strip()
SKEY = (os.environ.get("SHEET_SECRET_KEY") or "").strip()
SURL = (os.environ.get("SCREENER_URL") or "").strip()

BATCH_ITEMS = []

def flush_batch():
    global BATCH_ITEMS
    if not BATCH_ITEMS:
        return
    try:
        r = requests.post(HOOK, json={"secret_key": SKEY, "batch": BATCH_ITEMS}, timeout=30)
        print(f"Sheet Batch Response ({len(BATCH_ITEMS)} items): {r.text}")
    except Exception as e:
        print(f"Sheet Send Error: {e}")
    BATCH_ITEMS = []

def queue_item(item):
    BATCH_ITEMS.append(item)
    if len(BATCH_ITEMS) >= 50:
        flush_batch()

def login():
    obj = SmartConnect(api_key=API_KEY)
    d = obj.generateSession(CLIENT_ID, MPIN, pyotp.TOTP(TOTP).now())
    if d.get("status"):
        print("LOGIN OK!")
        return obj
    raise Exception(f"Login Fail: {d}")

def get_tokens():
    h1 = ".".join(["margincalculator", "angelbroking", "com"])
    h2 = ".".join(["margincalculator", "angelone", "in"])
    path = "/OpenAPI_File/files/OpenAPIScripMaster.json"
    for h in [h1, h2]:
        try:
            r = requests.get("https://" + h + path, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            if r.status_code == 200 and r.text.strip().startswith("["):
                df = pd.DataFrame(r.json())
                eq = df[(df["exch_seg"] == "NSE") & (df["symbol"].str.endswith("-EQ"))].copy()
                print(f"Tokens loaded: {len(eq)}")
                return dict(zip(eq["symbol"].str.replace("-EQ", "", regex=False), eq["token"]))
        except Exception as e:
            print(f"Token URL warning: {e}")
    raise Exception("Could not load Angel tokens")

def get_n500():
    u1 = "https://" + ".".join(["www", "niftyindices", "com"]) + "/IndexConstituent/ind_nifty500list.csv"
    u2 = "https://" + ".".join(["archives", "nseindia", "com"]) + "/content/indices/ind_nifty500list.csv"
    for u in [u1, u2]:
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if "Symbol" in r.text:
                syms = set(pd.read_csv(io.StringIO(r.text))["Symbol"].str.strip().tolist())
                print(f"Nifty 500 loaded: {len(syms)}")
                return syms
        except Exception:
            pass
    return set()

def get_scr():
    if not SURL: return set()
    syms, p = set(), 1
    while True:
        r = requests.get(f"{SURL}{'&' if '?' in SURL else '?'}page={p}", headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        t = BeautifulSoup(r.text, "html.parser").find("table", class_="data-table")
        if not t or len(t.find_all("tr")) <= 1: break
        for row in t.find_all("tr")[1:]:
            a = row.find("a")
            if a and "/company/" in a["href"]:
                pts = [x for x in a["href"].split("/") if x]
                if len(pts) >= 2: syms.add(pts[1].strip())
        p += 1
    print(f"Screener stocks: {len(syms)}")
    return syms

def candles(api, tok, iv, days):
    res = api.getCandleData({"exchange": "NSE", "symboltoken": str(tok), "interval": iv, "fromdate": (datetime.now()-timedelta(days=days)).strftime("%Y-%m-%d 09:15"), "todate": datetime.now().strftime("%Y-%m-%d %H:%M")})
    if not res.get("status") or not res.get("data"): return None
    df = pd.DataFrame(res["data"], columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df.set_index("timestamp")

def resamp(df, rule, off=None):
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return (df.resample(rule, origin="start_day", offset=off).agg(agg) if off else df.resample(rule).agg(agg)).dropna().reset_index()

def scan(df, sym, tf, inv=False):
    if df is None or len(df) < 20: return
    df = df.copy()
    pc = df["close"].shift(1)
    df["range"] = (df["high"] - df["low"]).replace(0, 0.0001)
    df["tr"] = pd.concat([df["high"]-df["low"], (df["high"]-pc).abs(), (df["low"]-pc).abs()], axis=1).max(axis=1)
    df["atr"] = df["tr"].ewm(alpha=1/14, adjust=False).mean()
    df["body"] = (df["close"] - df["open"]).abs()
    df["body_ratio"] = df["body"] / df["range"]
    
    n = len(df)
    start_pos = max(15, n - 250)
    # n - 2 तक लूप ताकि c3 और c4 (Multiple Leg-outs) और उसके बाद की टेस्टिंग चेक हो सके
    for idx in range(start_pos, n - 2):
        c1 = df.iloc[idx-2]  # Leg-in
        c2 = df.iloc[idx-1]  # Base Candle
        c3 = df.iloc[idx]    # Leg-out 1
        c4 = df.iloc[idx+1]  # Leg-out 2 (Multiple Leg-out Confirmation)
        
        # 1. Leg-in और दोनों Leg-out कैंडल्स की बॉडी कम से कम 70% (>= 0.70) हो
        cond_exciting = (c1["body_ratio"] >= 0.70) and (c3["body_ratio"] >= 0.70) and (c4["body_ratio"] >= 0.70)
        
        # 2. Base Candle जितनी छोटी हो सके: बॉडी <= 35% और पूरा साइज Leg-in व Leg-out के 1/3 से भी छोटा
        cond_tiny_base = (
            (c2["body_ratio"] <= 0.35) and
            (c1["body"] >= 3.0 * c2["body"]) and
            (c3["body"] >= 3.0 * c2["body"]) and
            (c1["volume"] >= 1.5 * c2["volume"]) and
            (c3["volume"] >= 2.0 * c2["volume"])
        )
        
        # 3. ATR नियम: Leg-in व Leg-out में हाई मोमेंटम और Base में शांत कैंडल
        cond_atr = (c1["tr"] > c1["atr"]) and (c3["tr"] > c3["atr"]) and (c2["atr"] > c2["tr"])
        
        if not (cond_exciting and cond_tiny_base and cond_atr):
            continue
            
        # मल्टीपल Leg-out के बाद की सभी कैंडल्स (idx+2 से अंत तक)
        future_candles = df.iloc[idx+2:]
        is_c1_bull = c1["close"] > c1["open"]
        zt, entry_price = None, 0.0
        
        # Demand Zone (RBR / DBR): दोनों Leg-out (c3 और c4) हरी हों
        if (c3["close"] > c3["open"]) and (c4["close"] > c4["open"]):
            entry_price = round(float(max(c2["open"], c2["close"])), 2)
            if future_candles["low"].min() > entry_price:
                zt = "RBR" if is_c1_bull else "DBR"
                
        # Supply Zone (RBD / DBD): दोनों Leg-out (c3 और c4) लाल हों
        elif (c3["close"] < c3["open"]) and (c4["close"] < c4["open"]):
            entry_price = round(float(min(c2["open"], c2["close"])), 2)
            if future_candles["high"].max() < entry_price:
                zt = "RBD" if is_c1_bull else "DBD"
                
        if not zt:
            continue
            
        print(f"A+ MULTI-LEGOUT [{tf}] {sym} -> {zt} @ {entry_price}")
        if not inv:
            queue_item({
                "zone_id": f"{sym}-{int(entry_price)}-{tf}",
                "stock": sym,
                "legin_date": c1["timestamp"].strftime("%Y-%m-%d %H:%M"),
                "zone_type": zt,
                "time_frame": tf,
                "entry_price": entry_price
            })
        if inv and zt in ["RBR", "DBR"]:
            queue_item({
                "time_frame": "Investing",
                "stock": sym,
                "legin_date": c1["timestamp"].strftime("%Y-%m-%d"),
                "zone_type": f"{tf} {zt} (Multi-Legout)",
                "entry_price": entry_price
            })

def brk(df_1d, sym):
    if df_1d is None or len(df_1d) < 252: return
    df = df_1d.reset_index().copy()
    df["vsma"] = df["volume"].rolling(20).mean()
    pc = df["close"].shift(1)
    df["tr"] = pd.concat([df["high"]-df["low"], (df["high"]-pc).abs(), (df["low"]-pc).abs()], axis=1).max(axis=1)
    df["atr"] = df["tr"].ewm(alpha=1/14, adjust=False).mean()
    for i in range(-15, -1):
        lc = df.iloc[i]
        h52 = df.iloc[i-252:i]["high"].max()
        ds = lc["timestamp"].strftime("%Y-%m-%d")
        if (lc["close"] > h52) and (lc["volume"] > 1.5*lc["vsma"]) and (lc["close"] > lc["open"]):
            queue_item({"time_frame": "Investing", "stock": sym, "legin_date": ds, "zone_type": "52W High Breakout", "entry_price": round(float(lc["close"]), 2)})
        if (df.iloc[i-1]["atr"] < df.iloc[i-2]["atr"] < df.iloc[i-3]["atr"]) and (lc["close"] > df.iloc[i-20:i]["high"].max()) and (lc["volume"] > 1.3*lc["vsma"]):
            queue_item({"time_frame": "Investing", "stock": sym, "legin_date": ds, "zone_type": "VCP Breakout", "entry_price": round(float(lc["close"]), 2)})

api, smap, n500, scr = login(), get_tokens(), get_n500(), get_scr()
alls = n500.union(scr)
print(f"Scanning {len(alls)} stocks for A+ MULTI-LEGOUT FRESH zones...")
for i, s in enumerate(alls, 1):
    tk = smap.get(s)
    if not tk: continue
    try:
        if s in n500:
            d1 = candles(api, tk, "ONE_MINUTE", 25)
            if d1 is not None:
                for r, l in [("3min","3m"), ("5min","5m"), ("15min","15m"), ("2h","120m")]: scan(resamp(d1, r, "9h15min"), s, l, False)
            time.sleep(0.35)
        dd1 = candles(api, tk, "ONE_DAY", 1200)
        if dd1 is not None:
            dd, dw, dm = dd1.reset_index(), resamp(dd1, "W-FRI"), resamp(dd1, "ME")
            if s in n500:
                scan(dd, s, "Daily", False); scan(dw, s, "Weekly", False); scan(dm, s, "Monthly", False)
            if s in scr:
                scan(dd, s, "Daily", True); scan(dw, s, "Weekly", True); brk(dd1, s)
        time.sleep(0.35)
        if i % 50 == 0: print(f"Done {i}/{len(alls)}")
    except Exception as e:
        print(f"Err {s}: {e}"); time.sleep(1)

flush_batch()
print("ALL DONE!")

