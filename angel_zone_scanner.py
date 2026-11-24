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

SEEN_KEYS = set()

def queue_item(item):
    # Same run me duplicate item dubara queue na ho
    key = item.get("zone_id") or "|".join(str(item.get(k, "")) for k in ("time_frame", "stock", "legin_date", "zone_type", "entry_price"))
    if key in SEEN_KEYS:
        return
    SEEN_KEYS.add(key)
    BATCH_ITEMS.append(item)
    if len(BATCH_ITEMS) >= 25:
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


--------------------

# Base candle ki max size (BC-1 se BC-3 allowed, BC-4/BC-5 reject):
# base candle ki poori range (high-low) legin ki range ke is % se badi nahi honi chahiye
BASE_MAX_RANGE_RATIO = 0.40

# "Special" base: base candle me body bahut chhoti aur dono taraf wick (doji / sirf-wick type).
# body, candle ki range ke is % se zyada na ho to special maana jayega
SPECIAL_BASE_MAX_BODY_RATIO = 0.25


def body_cover_pct(o, c, cover_i, target_i):
    """cover_i candle ki body, target_i candle ki body ka kitna % hissa dhak rahi hai (0 se 1)."""
    t_lo, t_hi = min(o[target_i], c[target_i]), max(o[target_i], c[target_i])
    c_lo, c_hi = min(o[cover_i], c[cover_i]), max(o[cover_i], c[cover_i])
    size = t_hi - t_lo
    if size <= 0:
        return 0.0
    return max(0.0, min(t_hi, c_hi) - max(t_lo, c_lo)) / size


def wick_ok(o, h, l, c, i):
    """Candle ke CLOSE wali side par wick honi chahiye.
    Green: close < high   |   Red: close > low   |   Doji: dono side wick."""
    eps = 1e-9
    if c[i] > o[i]:
        return (h[i] - c[i]) > eps
    if c[i] < o[i]:
        return (c[i] - l[i]) > eps
    return (h[i] - c[i]) > eps and (c[i] - l[i]) > eps


def scan(df, sym, tf, inv=False):
    if df is None or len(df) < 20:
        return
    
    o = df["open"].to_numpy()
    h = df["high"].to_numpy()
    l = df["low"].to_numpy()
    c = df["close"].to_numpy()
    v = df["volume"].to_numpy()
    ts = df["timestamp"].to_numpy()
    
    prev_c = np.empty_like(c)
    prev_c[0] = o[0]
    prev_c[1:] = c[:-1]
    
    rng = np.where((h - l) == 0, 0.0001, h - l)
    true_rng = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    atr = pd.Series(true_rng).ewm(alpha=1/14, adjust=False).mean().to_numpy()
    
    body = np.abs(c - o)
    body_ratio = body / rng
    
    n = len(df)
    is_htf = tf in ["Daily", "Weekly", "Monthly"]
    start_pos = 15 if is_htf else max(15, n - 80)
    
    idx = start_pos
    while idx < n - 2:
        if body_ratio[idx-1] < 0.55 or true_rng[idx-1] <= atr[idx-1]:
            idx += 1
            continue
            
        legin_rng = rng[idx-1]
        legin_vol = v[idx-1]
        is_legin_bull = c[idx-1] > o[idx-1]

        # Legin se PEHLE wali candle ka filter (Legin Behind Candle):
        # ulte color ki candle legin ki BODY ka 50% se zyada cover kare to reject.
        pidx = idx - 2
        prev_opposite = (c[pidx] != o[pidx]) and ((c[pidx] > o[pidx]) != is_legin_bull)
        if prev_opposite and body_cover_pct(o, c, pidx, idx - 1) > 0.50:
            idx += 1
            continue

        base_count = 0
        for b in range(idx, min(idx + 3, n - 2)):
            if body_ratio[b] <= 0.50 and rng[b] <= BASE_MAX_RANGE_RATIO * legin_rng and true_rng[b] < atr[b]:
                base_count += 1
            else:
                break
                
        if base_count == 0:
            idx += 1
            continue
            
        base_start = idx
        base_end = idx + base_count - 1

        # Base maximum 3 candle: agar 3 ke baad bhi agli candle base jaisi hai, to base 3 se bada hai -> reject
        if base_count == 3:
            nb = base_end + 1
            if nb < n and body_ratio[nb] <= 0.50 and rng[nb] <= BASE_MAX_RANGE_RATIO * legin_rng and true_rng[nb] < atr[nb]:
                idx += 1
                continue
        base_high = np.max(h[base_start : base_end + 1])
        base_low = np.min(l[base_start : base_end + 1])
        max_single_base_rng = np.max(rng[base_start : base_end + 1])
        
        max_base_vol = np.max(v[base_start : base_end + 1])
        if max_base_vol >= legin_vol:
            idx += 1
            continue
            
        legout_start = base_end + 1
        legout_count = 0
        direction = None
        
        for k in range(legout_start, min(legout_start + 3, n - 1)):
            is_gap_up = l[k] > base_high and c[k] >= o[k]
            is_gap_dn = h[k] < base_low and c[k] <= o[k]
            is_strong = (body_ratio[k] >= 0.60) and (true_rng[k] > atr[k])
            
            if not (is_strong or is_gap_up or is_gap_dn):
                break
                
            if (c[k] > o[k] and c[k] > base_high) or is_gap_up:
                if direction in [None, "BULL"]:
                    direction = "BULL"
                    legout_count += 1
                else:
                    break
            elif (c[k] < o[k] and c[k] < base_low) or is_gap_dn:
                if direction in [None, "BEAR"]:
                    direction = "BEAR"
                    legout_count += 1
                else:
                    break
            else:
                break
                
        if legout_count < 1:
            idx += 1
            continue
            
        last_legout_idx = legout_start + legout_count - 1
        if last_legout_idx >= n - 1:
            break

        # Legout ke BAAD wali candle (Forward Candle) ka filter:
        # ulte color ki candle legout ki BODY ka 80% se zyada cover kare to reject.
        nidx = last_legout_idx + 1
        lo_idx = last_legout_idx
        next_opposite = (c[nidx] != o[nidx]) and ((c[nidx] > o[nidx]) != (c[lo_idx] > o[lo_idx]))
        if next_opposite and body_cover_pct(o, c, nidx, lo_idx) > 0.80:
            idx += 1
            continue

        # Legin, Base aur Legout - teeno ki closing side par wick honi chahiye
        # (close aur high/low same nahi hona chahiye)
        if not wick_ok(o, h, l, c, idx - 1):
            idx += 1
            continue
        if not all(wick_ok(o, h, l, c, b) for b in range(base_start, base_end + 1)):
            idx += 1
            continue
        if not all(wick_ok(o, h, l, c, k) for k in range(legout_start, last_legout_idx + 1)):
            idx += 1
            continue

        # Legout ki pehli candle SINGLE candle me legin ka 80% ban jaani chahiye
        # (legin ke close se 80% door close ho) ya legin ki body se badi ho.
        legin_body = abs(c[idx - 1] - o[idx - 1])
        k0 = legout_start
        move_k0 = (c[k0] - c[idx - 1]) if direction == "BULL" else (c[idx - 1] - c[k0])
        if not (move_k0 >= 0.80 * legin_body or abs(c[k0] - o[k0]) > legin_body):
            idx += 1
            continue

        # 2-1-3 formula: agar pehli legout candle sirf 80% tak bani (legin ke upar/neeche close nahi hui),
        # to doosri legout candle ka legin ke upar (BULL) / neeche (BEAR) close hona MANDATORY hai.
        legin_top = max(o[idx - 1], c[idx - 1])
        legin_bot = min(o[idx - 1], c[idx - 1])
        if direction == "BULL":
            first_beyond = c[k0] > legin_top
            second_beyond = any(c[k] > legin_top for k in range(legout_start + 1, last_legout_idx + 1))
        else:
            first_beyond = c[k0] < legin_bot
            second_beyond = any(c[k] < legin_bot for k in range(legout_start + 1, last_legout_idx + 1))
        if not first_beyond and not second_beyond:
            idx += 1
            continue

        if direction == "BULL":
            total_legout_move = np.max(h[legout_start : last_legout_idx + 1]) - base_low
        else:
            total_legout_move = base_high - np.min(l[legout_start : last_legout_idx + 1])
            
        if not (total_legout_move > legin_rng and total_legout_move >= 3.5 * max_single_base_rng):
            idx += 1
            continue
            
        legout_vol = np.max(v[legout_start : last_legout_idx + 1])
        if not (max_base_vol < legin_vol < legout_vol):
            idx += 1
            continue
            
        zt, entry_price, sl_price, target_price = None, 0.0, 0.0, 0.0

        # Reversal     = DBR (demand) / RBD (supply)  -> legin aur legout opposite direction
        # Continuation = RBR (demand) / DBD (supply)  -> legin aur legout same direction
        is_reversal = (direction == "BULL" and not is_legin_bull) or (direction == "BEAR" and is_legin_bull)
        # Reversal  : poore pattern (legin + base + legout) ka extreme low/high = SL
        # Continuation: sirf base + legout ka extreme low/high = SL (legin ignore)
        sl_from = (idx - 1) if is_reversal else base_start

        if direction == "BULL":
            entry_price = round(float(np.max(np.maximum(o[base_start : base_end + 1], c[base_start : base_end + 1]))), 2)
            sl_price = round(float(np.min(l[sl_from : last_legout_idx + 1])), 2)
            risk = entry_price - sl_price
            if risk <= 0:
                idx += 1
                continue
            target_price = round(entry_price + (3.0 * risk), 2)
            
            legout_peak = np.max(h[legout_start : last_legout_idx + 1])
            # Fresh zone: legout ke baad price ne base ka high kabhi touch nahi kiya (touch = tested = reject)
            if legout_peak >= target_price and np.min(l[last_legout_idx + 1:]) > base_high:
                zt = "RBR" if is_legin_bull else "DBR"
                
        elif direction == "BEAR":
            entry_price = round(float(np.min(np.minimum(o[base_start : base_end + 1], c[base_start : base_end + 1]))), 2)
            sl_price = round(float(np.max(h[sl_from : last_legout_idx + 1])), 2)
            risk = sl_price - entry_price
            if risk <= 0:
                idx += 1
                continue
            target_price = round(entry_price - (3.0 * risk), 2)
            
            legout_bottom = np.min(l[legout_start : last_legout_idx + 1])
            # Fresh zone: legout ke baad price ne base ka low kabhi touch nahi kiya (touch = tested = reject)
            if legout_bottom <= target_price and np.max(h[last_legout_idx + 1:]) < base_low:
                zt = "RBD" if is_legin_bull else "DBD"
                
        if not zt:
            idx += 1
            continue
            
        curr_price = float(c[-1])
        dist_pct = abs(curr_price - entry_price) / curr_price
        if is_htf and dist_pct > 0.15:
            idx += 1
            continue
            
        is_single_base = (base_count == 1)
        if direction == "BULL":
            is_opp_base = bool(np.any(c[base_start : base_end + 1] < o[base_start : base_end + 1]))
        else:
            is_opp_base = bool(np.any(c[base_start : base_end + 1] > o[base_start : base_end + 1]))

        t_legin = pd.Timestamp(ts[idx-1])
        t_base = pd.Timestamp(ts[base_start])
        is_315 = False
        if not is_htf:
            if (t_base.hour == 15 and t_base.minute == 15) or (t_legin.hour == 15 and t_legin.minute == 15):
                is_315 = True
            elif tf == "15m" and (t_legin.hour == 15 and t_legin.minute == 0):
                is_315 = True

        date_style = "NORMAL"
        if is_315:
            date_style = "BOLD" if is_opp_base else "ITALIC"
            
        is_multi = legout_count >= 2

        # GAP bonus: base ke baad legout gap ke saath khule (legout ka open, poori base candle ke high/low ke bahar)
        # to zone aur powerful. Ye zaroori nahi, sirf extra strength ka nishan hai.
        if direction == "BULL":
            is_gap = bool(o[legout_start] > h[base_end])
        else:
            is_gap = bool(o[legout_start] < l[base_end])
        zlabel = zt + (" ⚡Gap" if is_gap else "")

        # SPECIAL zone: har base candle me body bahut chhoti aur upar-neeche dono taraf wick
        special_base = all(
            body_ratio[b] <= SPECIAL_BASE_MAX_BODY_RATIO
            and (h[b] - max(o[b], c[b])) > 0
            and (min(o[b], c[b]) - l[b]) > 0
            for b in range(base_start, base_end + 1)
        )
        print(f"1:3 ZONE [{tf}] {sym} -> {zlabel} | Entry:{entry_price} | SL:{sl_price} | TP:{target_price}", flush=True)
        
        if not inv:
            queue_item({
                "zone_id": f"{sym}-{entry_price}-{tf}-{t_legin.strftime('%Y%m%d%H%M')}-{zt}",
                "stock": sym,
                "legin_date": t_legin.strftime("%Y-%m-%d %H:%M"),
                "date_style": date_style,
                "zone_type": zlabel,
                "track_from": pd.Timestamp(ts[last_legout_idx + 1]).strftime("%Y-%m-%d %H:%M"),
                "is_multi": is_multi,
                "is_special": special_base,
                "is_single_base": is_single_base,
                "is_opp_base": is_opp_base,
                "time_frame": tf,
                "entry_price": entry_price,
                "sl_price": sl_price,
                "target_price": target_price
            })
        if inv and zt in ["RBR", "DBR"]:
            queue_item({
                "time_frame": "Investing",
                "stock": sym,
                "legin_date": t_legin.strftime("%Y-%m-%d"),
                "date_style": date_style,
                "zone_type": f"{tf} {zlabel}",
                "is_multi": is_multi,
                "is_special": special_base,
                "is_single_base": is_single_base,
                "is_opp_base": is_opp_base,
                "entry_price": entry_price,
                "sl_price": sl_price,
                "target_price": target_price
            })
            
        idx = last_legout_idx + 1


-------------------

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
                "date_style": "NORMAL",
                "zone_type": "52W High Breakout",
                "is_multi": False,
                "is_single_base": False,
                "is_opp_base": False,
                "entry_price": round(float(lc["close"]), 2),
                "sl_price": "",
                "target_price": ""
            })
            
        if (lc["atr"] < df.iloc[i-1]["atr"] < df.iloc[i-2]["atr"] < df.iloc[i-3]["atr"]) and (lc["close"] > df.iloc[i-20:i]["high"].max()) and (lc["volume"] > 1.3*lc["vsma"]):
            queue_item({
                "time_frame": "Investing",
                "stock": sym,
                "legin_date": ds,
                "date_style": "NORMAL",
                "zone_type": "VCP Breakout",
                "is_multi": False,
                "is_single_base": False,
                "is_opp_base": False,
                "entry_price": round(float(lc["close"]), 2),
                "sl_price": "",
                "target_price": ""
            })

# ---------------- HISTORY TRACKER ----------------
INTRADAY_TFS = {"3m": "3min", "5m": "5min", "15m": "15min", "120m": "2h"}
TRACK_INTRADAY_DAYS = 29   # Angel 1-minute data ki limit lagbhag 30 din


def tf_frame(d1, dd1, tf):
    if tf in INTRADAY_TFS:
        return None if d1 is None else resamp(d1, INTRADAY_TFS[tf], "9h15min")
    if dd1 is None:
        return None
    if tf == "Daily":
        return dd1.reset_index()
    if tf == "Weekly":
        return resamp(dd1, "W-FRI")
    if tf == "Monthly":
        return resamp(dd1, "ME")
    return None


def eval_record(df, rec):
    """Zone banne ke baad ki candles dekh kar status nikalta hai (hamesha shuru se dobara calculate).
    PENDING -> entry touch nahi hui | ENTERED -> entry mil gayi, SL/TP baaki | SL HIT | TP HIT
    Ek hi candle me SL aur TP dono aaye to SL maana jata hai (conservative)."""
    entry, sl, tp = float(rec["entry"]), float(rec["sl"]), float(rec["target"])
    is_long = tp > entry
    times = df["timestamp"].dt.strftime("%Y-%m-%d %H:%M").to_numpy()
    mask = times >= str(rec["track_from"])
    hi = df["high"].to_numpy()[mask]
    lo = df["low"].to_numpy()[mask]
    tt = times[mask]
    status, entered_on, closed_on = "PENDING", "", ""
    for t, hh, ll in zip(tt, hi, lo):
        sl_hit = (ll <= sl) if is_long else (hh >= sl)
        tp_hit = (hh >= tp) if is_long else (ll <= tp)
        if status == "PENDING":
            touched = (ll <= entry) if is_long else (hh >= entry)
            if not touched:
                continue
            status, entered_on = "ENTERED", str(t)
            if sl_hit:                      # entry wali candle me hi SL bhi -> SL
                status, closed_on = "SL HIT", str(t)
                break
            continue                        # TP ki jaanch agli candle se
        if sl_hit:
            status, closed_on = "SL HIT", str(t)
            break
        if tp_hit:
            status, closed_on = "TP HIT", str(t)
            break
    return status, entered_on, closed_on


def track_history(api, smap):
    try:
        r = requests.get(HOOK, params={"secret_key": SKEY, "action": "open"}, timeout=60)
        records = r.json().get("records", [])
    except Exception as e:
        print(f"History fetch error: {e}", flush=True)
        return
    if not records:
        print("History: koi open record nahi", flush=True)
        return
    by_stock = {}
    for rec in records:
        by_stock.setdefault(rec["stock"], []).append(rec)

    updates = []
    for sym, recs in by_stock.items():
        tk = smap.get(sym)
        if not tk:
            continue
        try:
            need_intra = any(x["time_frame"] in INTRADAY_TFS for x in recs)
            need_htf = any(x["time_frame"] not in INTRADAY_TFS for x in recs)
            d1 = candles(api, tk, "ONE_MINUTE", TRACK_INTRADAY_DAYS) if need_intra else None
            time.sleep(0.20)
            dd1 = candles(api, tk, "ONE_DAY", 1200) if need_htf else None
            time.sleep(0.20)
            for rec in recs:
                df = tf_frame(d1, dd1, rec["time_frame"])
                if df is None or len(df) == 0:
                    continue
                st, ent, clo = eval_record(df, rec)
                if (st, ent, clo) != (rec.get("status", ""), str(rec.get("entered_on", "")), str(rec.get("closed_on", ""))):
                    updates.append({"zone_id": rec["zone_id"], "status": st, "entered_on": ent, "closed_on": clo})
        except Exception as e:
            print(f"Track err {sym}: {e}", flush=True)
            time.sleep(1)

    for i in range(0, len(updates), 50):
        try:
            rr = requests.post(HOOK, json={"secret_key": SKEY, "action": "update_status", "updates": updates[i:i + 50]}, timeout=60)
            print(f"History update response: {rr.text}", flush=True)
        except Exception as e:
            print(f"History update error: {e}", flush=True)
    print(f"History tracked: {len(records)} open records, {len(updates)} updated", flush=True)


api, smap, n500, scr = login(), get_tokens(), get_n500(), get_scr()
alls = n500.union(scr)
print(f"Scanning {len(alls)} stocks for 1:3 FRESH zones...", flush=True)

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
            
        dd1 = candles(api, tk, "ONE_DAY", 1200)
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
track_history(api, smap)
print("SCAN COMPLETED!", flush=True)
