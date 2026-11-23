import os, io, time, pyotp, requests, numpy as np, pandas as pd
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

def tv_link(sym):
    return f'=HYPERLINK("https://tradingview.com:{sym}", "{sym}")'

def flush_batch():
    global BATCH_ITEMS
    if not BATCH_ITEMS:
        return
    try:
        r = requests.post(HOOK, json={"secret_key": SKEY, "batch": BATCH_ITEMS}, timeout=30)
        print(f"Sheet Batch Response ({len(BATCH_ITEMS)} items): {r.text}", flush=True)
    except Exception as e:
        print(f"Sheet Send Error: {e}", flush=True)
    BATCH_ITEMS = []

def queue_item(item):
    BATCH_ITEMS.append(item)
    if len(BATCH_ITEMS) >= 50:
        flush_batch()

def login():
    obj = SmartConnect(api_key=API_KEY)
    d = obj.generateSession(CLIENT_ID, MPIN, pyotp.TOTP(TOTP).now())
    if d.get("status"):
        print("LOGIN OK!", flush=True)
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
                print(f"Tokens loaded: {len(eq)}", flush=True)
                return dict(zip(eq["symbol"].str.replace("-EQ", "", regex=False), eq["token"]))
        except Exception as e:
            print(f"Token URL warning: {e}", flush=True)
    raise Exception("Could not load Angel tokens")

def get_n500():
    u1 = "https://" + ".".join(["www", "niftyindices", "com"]) + "/IndexConstituent/ind_nifty500list.csv"
    u2 = "https://" + ".".join(["archives", "nseindia", "com"]) + "/content/indices/ind_nifty500list.csv"
    for u in [u1, u2]:
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if "Symbol" in r.text:
                syms = set(pd.read_csv(io.StringIO(r.text))["Symbol"].str.strip().tolist())
                print(f"Nifty 500 loaded: {len(syms)}", flush=True)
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
    print(f"Screener stocks: {len(syms)}", flush=True)
    return syms

def candles(api, tok, iv, days):
    params = {
        "exchange": "NSE",
        "symboltoken": str(tok),
        "interval": iv,
        "fromdate": (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 09:15"),
        "todate": datetime.now().strftime("%Y-%m-%d %H:%M")
    }
    for attempt in range(3):
        try:
            res = api.getCandleData(params)
            if res and res.get("status") and res.get("data"):
                df = pd.DataFrame(res["data"], columns=["timestamp", "open", "high", "low", "close", "volume"])
                df["timestamp"] = pd.to_datetime(df["timestamp"])
                return df.set_index("timestamp")
            if res and res.get("errorcode") == "AB1021":
                time.sleep(2)
                continue
            return None
        except Exception as e:
            if "exceeding access rate" in str(e) or "Too many requests" in str(e):
                time.sleep(2)
                continue
            return None
    return None

def resamp(df, rule, off=None):
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return (df.resample(rule, origin="start_day", offset=off).agg(agg) if off else df.resample(rule).agg(agg)).dropna().reset_index()
def scan(df, sym, tf, inv=False):
    if df is None or len(df) < 20: return
    
    o = df["open"].to_numpy()
    h = df["high"].to_numpy()
    l = df["low"].to_numpy()
    c = df["close"].to_numpy()
    v = df["volume"].to_numpy()
    ts = df["timestamp"].to_numpy()
    
    rng = np.where((h - l) == 0, 0.0001, h - l)
    pc = np.roll(c, 1)
    pc[0] = c[0]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    
    atr = pd.Series(tr).ewm(alpha=1/14, adjust=False).mean().to_numpy()
    body = np.abs(c - o)
    body_ratio = body / rng
    
    n = len(df)
    start_pos = max(15, n - 250)
    
    for idx in range(start_pos, n - 2):
        if not (body_ratio[idx-2] >= 0.70 and body_ratio[idx] >= 0.70 and body_ratio[idx+1] >= 0.70):
            continue
            
        b2 = body[idx-1]
        v2 = v[idx-1]
        if not (body_ratio[idx-1] <= 0.35 and body[idx-2] >= 3.0 * b2 and body[idx] >= 3.0 * b2 and v[idx-2] >= 1.5 * v2 and v[idx] >= 2.0 * v2):
            continue
            
        if not (tr[idx-2] > atr[idx-2] and tr[idx] > atr[idx] and atr[idx-1] > tr[idx-1]):
            continue
            
        is_c1_bull = c[idx-2] > o[idx-2]
        zt, entry_price = None, 0.0
        
        if c[idx] > o[idx] and c[idx+1] > o[idx+1]:
            entry_price = round(float(max(o[idx-1], c[idx-1])), 2)
            if np.min(l[idx+2:]) > entry_price:
                zt = "RBR" if is_c1_bull else "DBR"
                
        elif c[idx] < o[idx] and c[idx+1] < o[idx+1]:
            entry_price = round(float(min(o[idx-1], c[idx-1])), 2)
            if np.max(h[idx+2:]) < entry_price:
                zt = "RBD" if is_c1_bull else "DBD"
                
        if not zt:
            continue
            
        dt_obj = pd.Timestamp(ts[idx-2])
        print(f"A+ MULTI-LEGOUT [{tf}] {sym} -> {zt} @ {entry_price}", flush=True)
        
        if not inv:
            queue_item({
                "zone_id": f"{sym}-{int(entry_price)}-{tf}",
                "stock": tv_link(sym),
                "legin_date": dt_obj.strftime("%Y-%m-%d %H:%M"),
                "zone_type": zt,
                "time_frame": tf,
                "entry_price": entry_price
            })
        if inv and zt in ["RBR", "DBR"]:
            queue_item({
                "time_frame": "Investing",
                "stock": tv_link(sym),
                "legin_date": dt_obj.strftime("%Y-%m-%d"),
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
            queue_item({
                "time_frame": "Investing",
                "stock": tv_link(sym),
                "legin_date": ds,
                "zone_type": "52W High Breakout",
                "entry_price": round(float(lc["close"]), 2)
            })
            
        if (lc["atr"] < df.iloc[i-1]["atr"] < df.iloc[i-2]["atr"] < df.iloc[i-3]["atr"]) and (lc["close"] > df.iloc[i-20:i]["high"].max()) and (lc["volume"] > 1.3*lc["vsma"]):
            queue_item({
                "time_frame": "Investing",
                "stock": tv_link(sym),
                "legin_date": ds,
                "zone_type": "VCP Breakout",
                "entry_price": round(float(lc["close"]), 2)
            })

api, smap, n500, scr = login(), get_tokens(), get_n500(), get_scr()
alls = n500.union(scr)
print(f"Scanning {len(alls)} stocks for A+ MULTI-LEGOUT FRESH zones...", flush=True)

for i, s in enumerate(alls, 1):
    tk = smap.get(s)
    if not tk: continue
    try:
        if s in n500:
            d1 = candles(api, tk, "ONE_MINUTE", 10)
            if d1 is not None:
                for r, l in [("3min","3m"), ("5min","5m"), ("15min","15m"), ("2h","120m")]:
                    scan(resamp(d1, r, "9h15min"), s, l, False)
            time.sleep(0.35)
            
        dd1 = candles(api, tk, "ONE_DAY", 1000)
        if dd1 is not None:
            dd, dw, dm = dd1.reset_index(), resamp(dd1, "W-FRI"), resamp(dd1, "ME")
            if s in n500:
                scan(dd, s, "Daily", False)
                scan(dw, s, "Weekly", False)
                scan(dm, s, "Monthly", False)
            if s in scr:
                scan(dd, s, "Daily", True)
                scan(dw, s, "Weekly", True)
                brk(dd1, s)
        time.sleep(0.35)
        
        if i % 50 == 0: 
            print(f"Done {i}/{len(alls)}", flush=True)
    except Exception as e:
        print(f"Err {s}: {e}", flush=True)
        time.sleep(1)

flush_batch()
print("SCAN COMPLETED!", flush=True)
