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
    df["tr"] = pd.concat([df["high"]-df["low"], (df["high"]-pc).abs(), (df["low"]-pc).abs()], axis=1).max(axis=1)
    df["atr"] = df["tr"].ewm(alpha=1/14, adjust=False).mean()
    df["body"] = (df["close"]-df["open"]).abs()
    
    # पिछली 250 कैंडल्स तक स्कैन करें
    start_idx = max(-252, -(len(df)-16))
    for i in range(start_idx, -1):
        c1, c2, c3 = df.iloc[i-2], df.iloc[i-1], df.iloc[i]
        
        # नियम 1: Leg-in (c1) और Leg-out (c3) दोनों Base (c2) से साइज और वॉल्यूम में बड़े हों
        cond_base = (c1["body"] > c2["body"]) and (c1["volume"] > c2["volume"]) and (c3["body"] > c2["body"]) and (c3["volume"] > c2["volume"])
        
        # नियम 2: Leg-out (c3) साइज और वॉल्यूम दोनों में सबसे बड़ा हो (c1 और c2 दोनों से बड़ा)
        cond_legout_max = (c3["body"] > c1["body"]) and (c3["volume"] > c1["volume"])
        
        # नियम 3: Leg-in और Leg-out में TR > ATR, और Base में ATR > TR
        cond_atr = (c1["tr"] > c1["atr"]) and (c3["tr"] > c3["atr"]) and (c2["atr"] > c2["tr"])
        
        if not (cond_base and cond_legout_max and cond_atr):
            continue
            
        din = "Rally" if c1["close"] > c1["open"] else "Drop"
        if c3["close"] > c3["open"]:
            zt, ep = f"{din} Boring Rally (DEMAND)", round(float(c2["high"]), 2)
        elif c3["close"] < c3["open"]:
            zt, ep = f"{din} Boring Drop (SUPPLY)", round(float(c2["low"]), 2)
        else:
            continue
            
        bc = "GREEN" if c2["close"] >= c2["open"] else "RED"
        print(f"FOUND [{tf}] {sym} -> {zt} @ {ep}")
        if not inv:
            requests.post(HOOK, json={"secret_key": SKEY, "zone_id": f"{sym}-{int(ep)}-{tf}", "stock": sym, "legin_date": c1["timestamp"].strftime("%Y-%m-%d %H:%M"), "zone_type": zt, "time_frame": tf, "entry_price": ep, "boring_color": bc}, timeout=15)
        if inv and "DEMAND" in zt:
            requests.post(HOOK, json={"secret_key": SKEY, "time_frame": "Investing", "stock": sym, "legin_date": c1["timestamp"].strftime("%Y-%m-%d"), "zone_type": f"{tf} Demand ({din}-Base-Rally)", "entry_price": ep, "boring_color": bc}, timeout=15)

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
        ds, col = lc["timestamp"].strftime("%Y-%m-%d"), ("GREEN" if lc["close"] >= lc["open"] else "RED")
        if (lc["close"] > h52) and (lc["volume"] > 1.5*lc["vsma"]) and (col == "GREEN"):
            print(f"FOUND 52W BREAKOUT: {sym} @ {lc['close']}")
            requests.post(HOOK, json={"secret_key": SKEY, "time_frame": "Investing", "stock": sym, "legin_date": ds, "zone_type": "52-Week High Breakout", "entry_price": round(float(lc["close"]), 2), "boring_color": col}, timeout=15)
        if (df.iloc[i-1]["atr"] < df.iloc[i-2]["atr"] < df.iloc[i-3]["atr"]) and (lc["close"] > df.iloc[i-20:i]["high"].max()) and (lc["volume"] > 1.3*lc["vsma"]):
            print(f"FOUND VCP BREAKOUT: {sym} @ {lc['close']}")
            requests.post(HOOK, json={"secret_key": SKEY, "time_frame": "Investing", "stock": sym, "legin_date": ds, "zone_type": "VCP Tight Breakout", "entry_price": round(float(lc["close"]), 2), "boring_color": col}, timeout=15)

api, smap, n500, scr = login(), get_tokens(), get_n500(), get_scr()
alls = n500.union(scr)
print(f"Scanning {len(alls)} stocks...")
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
