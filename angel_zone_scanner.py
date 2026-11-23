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

def flush_batch():
    global BATCH_ITEMS
    if not BATCH_ITEMS:
        return
    try:
        r = requests.post(HOOK, json={"secret_key": SKEY, "batch": BATCH_ITEMS}, timeout=45)
        print(f"Sheet Batch Response ({len(BATCH_ITEMS)} items): {r.text}", flush=True)
    except Exception as e:
        print(f"Sheet Send Error: {e}", flush=True)
    BATCH_ITEMS = []

def queue_item(item):
    BATCH_ITEMS.append(item)
    if len(BATCH_ITEMS) >= 20:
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
    if not SURL:
        return set()
    syms, p = set(), 1
    while True:
        r = requests.get(f"{SURL}{'&' if '?' in SURL else '?'}page={p}", headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        t = BeautifulSoup(r.text, "html.parser").find("table", class_="data-table")
        if not t or len(t.find_all("tr")) <= 1:
            break
        for row in t.find_all("tr")[1:]:
            a = row.find("a")
            if a and "/company/" in a["href"]:
                pts = [x for x in a["href"].split("/") if x]
                if len(pts) >= 2:
                    syms.add(pts[1].strip())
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
    if df is None or len(df) < 20:
        return
    
    o = df["open"].to_numpy()
    h = df["high"].to_numpy()
    l = df["low"].to_numpy()
    c = df["close"].to_numpy()
    ts = df["timestamp"].to_numpy()
    
    rng = np.where((h - l) == 0, 0.0001, h - l)
    body = np.abs(c - o)
    body_ratio = body / rng
    
    n = len(df)
    start_pos = max(15, n - 80)
    
    for idx in range(start_pos, n - 2):
        # 1. LEG-IN (idx-1): Body >= 70%
        if body_ratio[idx-1] < 0.70:
            continue
            
        legin_size = rng[idx-1]
        base_size = rng[idx]
        
        # 2. BASE (idx): Leg-in के साइज का 40% या कम
        if base_size > 0.40 * legin_size or body_ratio[idx] > 0.50:
            continue
            
        is_legin_bull = c[idx-1] > o[idx-1]
        
        # 3. LEG-OUT (idx+1 से आगे): Body >= 70% + Multi-Legout सपोर्ट
        legout_count = 0
        direction = None
        
        for k in range(idx + 1, min(idx + 4, n - 1)):
            if body_ratio[k] < 0.70:
                break
                
            if c[k] > o[k] and c[k] > h[idx]:
                if direction in [None, "BULL"]:
                    direction = "BULL"
                    legout_count += 1
                else:
                    break
            elif c[k] < o[k] and c[k] < l[idx]:
                if direction in [None, "BEAR"]:
                    direction = "BEAR"
                    legout_count += 1
                else:
                    break
            else:
                break
                
        if legout_count < 1:
            continue
            
        last_legout_idx = idx + legout_count
        if last_legout_idx >= n - 1:
            continue
            
        if direction == "BULL":
            total_legout_move = np.max(h[idx+1 : last_legout_idx+1]) - l[idx]
        else:
            total_legout_move = h[idx] - np.min(l[idx+1 : last_legout_idx+1])
            
        # 2-1-3 शर्त: Leg-out सबसे बड़ा (Leg-in से बड़ा और Base का >= 3x)
        if not (total_legout_move > legin_size and total_legout_move >= 3.0 * base_size):
            continue
            
        zt, entry_price = None, 0.0
        
        # 4. Proximal Line (Entry) और Freshness Check
        if direction == "BULL":
            entry_price = round(float(max(o[idx], c[idx])), 2)
            if np.min(l[last_legout_idx + 1:]) > entry_price:
                zt = "RBR" if is_legin_bull else "DBR"
                
        elif direction == "BEAR":
            entry_price = round(float(min(o[idx], c[idx])), 2)
            if np.max(h[last_legout_idx + 1:]) < entry_price:
                zt = "RBD" if is_legin_bull else "DBD"
                
        if not zt:
            continue
            
        dt_obj = pd.Timestamp(ts[idx])
        is_multi = legout_count >= 2
        tag = f"Multi-Legout ({legout_count})" if is_multi else "Single-Legout"
        print(f"2-1-3 ZONE [{tf}] {sym} -> {zt} [{tag}] @ {entry_price}", flush=True)
        
        if not inv:
            queue_item({
                "zone_id": f"{sym}-{int(entry_price)}-{tf}",
                "stock": sym,
                "legin_date": dt_obj.strftime("%Y-%m-%d %H:%M"),
                "zone_type": zt,
                "is_multi": is_multi,
                "time_frame": tf,
                "entry_price": entry_price
            })
        if inv and zt in ["RBR", "DBR"]:
            queue_item({
                "time_frame": "Investing",
                "stock": sym,
                "legin_date": dt_obj.strftime("%Y-%m-%d"),
                "zone_type": f"{tf} {zt}",
                "is_multi": is_multi,
                "entry_price": entry_price
            })

def brk(df_1d, sym):
    if df_1d is None or len(df_1d) < 252:
        return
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
                "stock": sym,
                "legin_date": ds,
                "zone_type": "52W High Breakout",
                "is_multi": False,
                "entry_price": round(float(lc["close"]), 2)
            })
            
        if (lc["atr"] < df.iloc[i-1]["atr"] < df.iloc[i-2]["atr"] < df.iloc[i-3]["atr"]) and (lc["close"] > df.iloc[i-20:i]["high"].max()) and (lc["volume"] > 1.3*lc["vsma"]):
            queue_item({
                "time_frame": "Investing",
                "stock": sym,
                "legin_date": ds,
                "zone_type": "VCP Breakout",
                "is_multi": False,
                "entry_price": round(float(lc["close"]), 2)
            })

api, smap, n500, scr = login(), get_tokens(), get_n500(), get_scr()
alls = n500.union(scr)
print(f"Scanning {len(alls)} stocks for 2-1-3 FRESH zones...", flush=True)

for i, s in enumerate(alls, 1):
    tk = smap.get(s)
    if not tk:
        continue
    try:
        if s in n500:
            d1 = candles(api, tk, "ONE_MINUTE", 10)
            if d1 is not None:
                for r, l in [("3min","3m"), ("5min","5m"), ("15min","15m"), ("2h","120m")]:
                    scan(resamp(d1, r, "9h15min"), s, l, False)
            time.sleep(0.20)
            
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
        time.sleep(0.20)
        
        if i % 50 == 0:
            print(f"Done {i}/{len(alls)}", flush=True)
    except Exception as e:
        print(f"Err {s}: {e}", flush=True)
        time.sleep(1)

flush_batch()
print("SCAN COMPLETED!", flush=True)
