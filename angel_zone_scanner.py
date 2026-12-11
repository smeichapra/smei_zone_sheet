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
TG_TOKEN = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
TG_CHAT = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
TG_SENT_COUNT = 0
MAX_TG_PER_RUN = 5


def send_tg_zone(msg):
    global TG_SENT_COUNT
    if not TG_TOKEN or not TG_CHAT or TG_SENT_COUNT >= MAX_TG_PER_RUN:
        return
    url = "https://api.telegram" + ".org/bot" + TG_TOKEN + "/sendMessage"
    for cid in TG_CHAT.split(","):
        cid = cid.strip()
        if not cid:
            continue
        try:
            r = requests.post(
                url,
                json={"chat_id": cid, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
                timeout=15,
            )
            if r.status_code == 200:
                TG_SENT_COUNT += 1
        except Exception as e:
            print(f"TG Zone Error: {e}", flush=True)


BATCH_ITEMS = list()
DEL_MAP = {}
CORP_MAP = {}
SECTOR_MAP = {}

def get_n500():
    global SECTOR_MAP
    u1 = "https://" + ".".join(["www", "niftyindices", "com"]) + "/IndexConstituent/ind_nifty500list.csv"
    u2 = "https://" + ".".join(["archives", "nseindia", "com"]) + "/content/indices/ind_nifty500list.csv"
    for u in [u1, u2]:
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if "Symbol" in r.text:
                df_n = pd.read_csv(io.StringIO(r.text))
                df_n["Symbol"] = df_n["Symbol"].str.strip()
                if "Industry" in df_n.columns:
                    SECTOR_MAP = dict(zip(df_n["Symbol"], df_n["Industry"].fillna("Other").str.strip()))
                syms = set(df_n["Symbol"].tolist())
                print(f"Nifty 500 loaded: {len(syms)} (Sectors: {len(SECTOR_MAP)})", flush=True)
                return syms
        except Exception:
            pass
    return set()

def flush_batch():
    global BATCH_ITEMS
    if not BATCH_ITEMS:
        return
    try:
        r = requests.post(HOOK, json={"secret_key": SKEY, "batch": BATCH_ITEMS}, timeout=45)
        print(f"Sheet Batch Response ({len(BATCH_ITEMS)} items): {r.text}", flush=True)
    except Exception as e:
        print(f"Sheet Send Error: {e}", flush=True)
    BATCH_ITEMS = list()

SEEN_KEYS = set()

TG_TOKEN = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
TG_CHAT = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
TG_SENT_COUNT = 0
MAX_TG_PER_RUN = 5


def send_tg_zone(msg):
    global TG_SENT_COUNT
    if not TG_TOKEN or not TG_CHAT or TG_SENT_COUNT >= MAX_TG_PER_RUN:
        return
    url = "https://api." + "telegram" + ".org/bot" + TG_TOKEN + "/sendMessage"
    for cid in TG_CHAT.split(","):
        cid = cid.strip()
        if not cid:
            continue
        try:
            r = requests.post(
                url,
                json={"chat_id": cid, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
                timeout=15,
            )
            if r.status_code == 200:
                TG_SENT_COUNT += 1
        except Exception as e:
            print(f"TG Zone Error: {e}", flush=True)



def queue_item(item):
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

SECTOR_MAP = {}

def get_n500():
    global SECTOR_MAP
    u1 = "https://" + ".".join(["www", "niftyindices", "com"]) + "/IndexConstituent/ind_nifty500list.csv"
    u2 = "https://" + ".".join(["archives", "nseindia", "com"]) + "/content/indices/ind_nifty500list.csv"
    for u in [u1, u2]:
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if "Symbol" in r.text:
                df_n = pd.read_csv(io.StringIO(r.text))
                df_n["Symbol"] = df_n["Symbol"].str.strip()
                if "Industry" in df_n.columns:
                    SECTOR_MAP = dict(zip(df_n["Symbol"], df_n["Industry"].fillna("Other").str.strip()))
                syms = set(df_n["Symbol"].tolist())
                print(f"Nifty 500 loaded: {len(syms)} (Sectors: {len(SECTOR_MAP)})", flush=True)
                return syms
        except Exception:
            pass
    return set()


def fetch_nse_institutional_data():
    global DEL_MAP, CORP_MAP
    sess = requests.Session()
    nse_host = "www." + "nseindia" + ".com"
    arch_host = "archives." + "nseindia" + ".com"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Referer": "https://" + nse_host + "/"
    }
    try:
        sess.get("https://" + nse_host + "/", headers=headers, timeout=15)
    except Exception:
        pass

    fii_net, dii_net, fii_date = "N/A", "N/A", ""
    try:
        r_fii = sess.get("https://" + nse_host + "/api/fiidiiTradeReact", headers=headers, timeout=15)
        if r_fii.status_code == 200:
            for row in r_fii.json():
                cat = str(row.get("category", "")).upper()
                if "FII" in cat or "FPI" in cat:
                    fii_net = str(row.get("netValue", "N/A"))
                    fii_date = str(row.get("date", ""))
                elif "DII" in cat:
                    dii_net = str(row.get("netValue", "N/A"))
    except Exception as e:
        print(f"FII/DII fetch warning: {e}", flush=True)

    corp_map = {}
    try:
        from_d = datetime.now().strftime("%d-%m-%Y")
        to_d = (datetime.now() + timedelta(days=7)).strftime("%d-%m-%Y")
        r_corp = sess.get(f"https://{nse_host}/api/corporates-corporateActions?index=equities&from_date={from_d}&to_date={to_d}", headers=headers, timeout=15)
        if r_corp.status_code == 200:
            for item in r_corp.json():
                sym = str(item.get("symbol", "")).strip()
                subj = str(item.get("subject", "")).strip()[:22]
                ex_dt = str(item.get("exDate", "")).strip()
                if sym:
                    corp_map[sym] = f"{subj} ({ex_dt})"
        r_bm = sess.get(f"https://{nse_host}/api/corporate-board-meetings?index=equities&from_date={from_d}&to_date={to_d}", headers=headers, timeout=15)
        if r_bm.status_code == 200:
            for item in r_bm.json():
                sym = str(item.get("bm_symbol", "")).strip()
                bm_dt = str(item.get("bm_date", "")).strip()
                if sym and sym not in corp_map:
                    corp_map[sym] = f"Board Meet ({bm_dt})"
    except Exception as e:
        print(f"Corp Action warning: {e}", flush=True)

    del_map = {}
    for back in range(0, 5):
        dt_str = (datetime.now() - timedelta(days=back)).strftime("%d%m%Y")
        url_mto = f"https://{arch_host}/archives/equities/mto/MTO_{dt_str}.DAT"
        try:
            r_mto = requests.get(url_mto, headers=headers, timeout=15)
            if r_mto.status_code == 200 and "20," in r_mto.text:
                for line in r_mto.text.splitlines():
                    parts = line.split(",")
                    if len(parts) >= 7 and parts[0].strip() == "20" and parts[3].strip() == "EQ":
                        sym = parts[2].strip()
                        del_pct = float(parts[6].strip())
                        if del_pct >= 50.0:
                            del_map[sym] = f"Del: {del_pct:.0f}%"
                print(f"NSE Delivery loaded ({dt_str}): {len(del_map)} heavy delivery stocks", flush=True)
                break
        except Exception:
            continue

    DEL_MAP = del_map
    CORP_MAP = corp_map
    return fii_date, fii_net, dii_net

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

def get_ema20_val(df):
    if df is None or len(df) < 20:
        return None
    return round(float(df["close"].ewm(span=20, adjust=False).mean().iloc[-1]), 2)

def get_datr_val(df_1d):
    if df_1d is None or len(df_1d) < 15:
        return 0.0
    h = df_1d["high"].to_numpy()
    l = df_1d["low"].to_numpy()
    c = df_1d["close"].to_numpy()
    pc = np.concatenate(([df_1d["open"].iloc[0]], c[:-1]))
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    datr = pd.Series(tr).ewm(alpha=1/14, adjust=False).mean().iloc[-1]
    return round(float(datr), 2)


HTF_MAP = {
    "3m": "15m",
    "5m": "15m",
    "15m": "120m",
    "120m": "Daily",
    "Daily": "Weekly",
    "Weekly": "Monthly",
    "Monthly": "Monthly"
}

BASE_MAX_RANGE_RATIO = 0.40
SPECIAL_BASE_MAX_BODY_RATIO = 0.25

def body_cover_pct(o, c, cover_i, target_i):
    t_lo, t_hi = min(o[target_i], c[target_i]), max(o[target_i], c[target_i])
    c_lo, c_hi = min(o[cover_i], c[cover_i]), max(o[cover_i], c[cover_i])
    size = t_hi - t_lo
    if size <= 0:
        return 0.0
    return max(0.0, min(t_hi, c_hi) - max(t_lo, c_lo)) / size

def wick_ok(o, h, l, c, i):
    eps = 1e-9
    if c[i] > o[i]:
        return (h[i] - c[i]) > eps
    if c[i] < o[i]:
        return (c[i] - l[i]) > eps
    return (h[i] - c[i]) > eps and (c[i] - l[i]) > eps

def get_datr_val(df_1d):
    if df_1d is None or len(df_1d) < 15:
        return 0.0
    h = df_1d["high"].to_numpy()
    l = df_1d["low"].to_numpy()
    c = df_1d["close"].to_numpy()
    first_open = float(df_1d["open"].to_numpy()[0])
    pc = np.concatenate(([first_open], c[:-1]))
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    datr = pd.Series(tr).ewm(alpha=1/14, adjust=False).mean().to_numpy()[-1]
    return round(float(datr), 2)

def scan(df, sym, tf, htf_tf="N/A", htf_ema_val=None, datr=0.0, tok=""):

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
    start_pos = 15 if is_htf else max(15, n - 500)
    
    idx = start_pos
    while idx < n - 2:
        if body_ratio[idx-1] < 0.55 or true_rng[idx-1] <= atr[idx-1]:
            idx += 1
            continue
            
        legin_rng = rng[idx-1]
        legin_vol = v[idx-1]
        is_legin_bull = c[idx-1] > o[idx-1]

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
        nidx = last_legout_idx + 1
        lo_idx = last_legout_idx
        next_opposite = (c[nidx] != o[nidx]) and ((c[nidx] > o[nidx]) != (c[lo_idx] > o[lo_idx]))
        if next_opposite and body_cover_pct(o, c, nidx, lo_idx) > 0.80:
            idx += 1
            continue

        if not wick_ok(o, h, l, c, idx - 1):
            idx += 1
            continue
        if not all(wick_ok(o, h, l, c, b) for b in range(base_start, base_end + 1)):
            idx += 1
            continue
        if not all(wick_ok(o, h, l, c, k) for k in range(legout_start, last_legout_idx + 1)):
            idx += 1
            continue

        legin_body = abs(c[idx - 1] - o[idx - 1])
        k0 = legout_start
        move_k0 = (c[k0] - c[idx - 1]) if direction == "BULL" else (c[idx - 1] - c[k0])
        if not (move_k0 >= 0.80 * legin_body or abs(c[k0] - o[k0]) > legin_body):
            idx += 1
            continue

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
        is_reversal = (direction == "BULL" and not is_legin_bull) or (direction == "BEAR" and is_legin_bull)
        sl_from = (idx - 1) if is_reversal else base_start
        sl_buffer = round(0.02 * datr, 2)

        if direction == "BULL":
            entry_price = round(float(np.max(np.maximum(o[base_start : base_end + 1], c[base_start : base_end + 1]))), 2)
            sl_price = round(float(np.min(l[sl_from : last_legout_idx + 1])) - sl_buffer, 2)
            risk = entry_price - sl_price
            if risk <= 0:
                idx += 1
                continue
            target_price = round(entry_price + (3.0 * risk), 2)

            legout_peak = np.max(h[legout_start : last_legout_idx + 1])
            if legout_peak >= target_price and np.min(l[last_legout_idx + 1:]) > entry_price:
                zt = "RBR" if is_legin_bull else "DBR"

        elif direction == "BEAR":
            entry_price = round(float(np.min(np.minimum(o[base_start : base_end + 1], c[base_start : base_end + 1]))), 2)
            sl_price = round(float(np.max(h[sl_from : last_legout_idx + 1])) + sl_buffer, 2)
            risk = sl_price - entry_price
            if risk <= 0:
                idx += 1
                continue
            target_price = round(entry_price - (3.0 * risk), 2)
            
            legout_bottom = np.min(l[legout_start : last_legout_idx + 1])
            if legout_bottom <= target_price and np.max(h[last_legout_idx + 1:]) < entry_price:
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
        t_legout = pd.Timestamp(ts[last_legout_idx])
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
        is_gap = bool(o[legout_start] > h[base_end]) if direction == "BULL" else bool(o[legout_start] < l[base_end])
        zlabel = zt + (" ⚡Gap" if is_gap else "")

        special_base = all(
            body_ratio[b] <= SPECIAL_BASE_MAX_BODY_RATIO
            and (h[b] - max(o[b], c[b])) > 0
            and (min(o[b], c[b]) - l[b]) > 0
            for b in range(base_start, base_end + 1)
        )

        del_tag = DEL_MAP.get(sym, "")
        corp_tag = CORP_MAP.get(sym, "")
        if del_tag and corp_tag:
            inst_events_str = f"{del_tag} | {corp_tag}"
        elif del_tag:
            inst_events_str = del_tag
        elif corp_tag:
            inst_events_str = corp_tag
        else:
            inst_events_str = "NA"

        print(f"1:3 ZONE [{tf}] {sym} -> {zlabel} ({inst_events_str}) | Entry:{entry_price} | SL:{sl_price} | TP:{target_price}", flush=True)
        
        queue_item({
            "zone_id": f"{sym}-{entry_price}-{tf}-{t_legin.strftime('%Y%m%d%H%M')}-{zt}",
            "stock": sym,
            "token": str(tok),
            "legin_date": t_legin.strftime("%Y-%m-%d %H:%M"),
            "legout_date": t_legout.strftime("%Y-%m-%d %H:%M"),
            "date_style": date_style,
            "zone_type": zlabel,
            "htf_tf": htf_tf,
            "htf_ema_val": htf_ema_val if htf_ema_val is not None else "",
            "inst_events": inst_events_str,
            "is_multi": is_multi,
            "is_special": special_base,
            "is_single_base": is_single_base,
            "is_opp_base": is_opp_base,
            "time_frame": tf,
            "entry_price": entry_price,
            "sl_price": sl_price,
            "target_price": target_price
        })
        if dist_pct <= 0.01 and tf not in ("3m", "5m") and (special_base or is_multi):
            tv_sym = f"NSE:{sym.replace('&', '_')}"
            tv_tf_map = {"15m": "15", "120m": "120", "Daily": "1D", "Weekly": "1W", "Monthly": "1M"}
            tv_url = f"https://tradingview.com{tv_sym}&interval={tv_tf_map.get(tf, '60')}"
            send_tg_zone(
                f"🇮🇳 <b>NSE STOCK ZONE ALERT</b>\n\n"
                f"📌 <b>Stock:</b> <code>{sym}</code> | <b>TF:</b> <code>{tf}</code>\n"
                f"📊 <b>Zone:</b> <code>{zlabel}</code>\n"
                f"💰 <b>LTP:</b> <code>{round(curr_price, 2)}</code> ({round(dist_pct * 100, 2)}% away)\n"
                f"🔵 <b>Entry:</b> <code>{entry_price}</code>\n"
                f"🛑 <b>SL:</b> <code>{sl_price}</code> | 🎯 <b>TP (1:3):</b> <code>{target_price}</code>\n"
                f"🏛 <b>Inst:</b> <code>{inst_events_str}</code>\n"
                f"🔗 <a href=\"{tv_url}\">View Chart</a>"
            )     
            
        idx = last_legout_idx + 1

def brk(df_1d, sym):
    if df_1d is None or len(df_1d) < 5:
        return
    df = df_1d.reset_index().copy()
    df["vsma"] = df["volume"].rolling(20).mean()
    df["dma50"] = df["close"].rolling(50).mean()
    df["dma200"] = df["close"].rolling(200).mean()
    pc = df["close"].shift(1)
    df["tr"] = pd.concat([df["high"]-df["low"], (df["high"]-pc).abs(), (df["low"]-pc).abs()], axis=1).max(axis=1)
    df["atr"] = df["tr"].ewm(alpha=1/14, adjust=False).mean()

    last_row = df.iloc[-1]
    today_ds = last_row["timestamp"].strftime("%Y-%m-%d")
    cmp_val = round(float(last_row["close"]), 2)
    d50 = round(float(last_row["dma50"]), 1) if pd.notna(last_row["dma50"]) else "N/A"
    d200 = round(float(last_row["dma200"]), 1) if pd.notna(last_row["dma200"]) else "N/A"

    queue_item({
        "time_frame": "Investing",
        "stock": sym,
        "legin_date": today_ds,
        "date_style": "NORMAL",
        "zone_type": f"SMEI Screen (50D: {d50} | 200D: {d200})",
        "is_multi": False,
        "is_single_base": False,
        "is_opp_base": False,
        "entry_price": cmp_val,
        "sl_price": "",
        "target_price": ""
    })

    if len(df) < 252:
        return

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

INTRADAY_TFS = {"3m": "3min", "5m": "5min", "15m": "15min", "120m": "2h"}
TRACK_INTRADAY_DAYS = 29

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
    entry, sl, tp = float(rec["entry"]), float(rec["sl"]), float(rec["target"])
    is_long = tp > entry
    times = df["timestamp"].dt.strftime("%Y-%m-%d %H:%M").to_numpy()
    
    # हमेशा legout_date के बाद की कैंडल्स से ही ट्रैकिंग शुरू करें
    start_dt = str(rec.get("legout_date") or rec["legin_date"])
    mask = times > start_dt
    hi = df["high"].to_numpy()[mask]
    lo = df["low"].to_numpy()[mask]
    tt = times[mask]
    
    skip = 0 if rec.get("legout_date") else 5
    status, entered_on, closed_on = "PENDING", "", ""
    for t, hh, ll in zip(tt[skip:], hi[skip:], lo[skip:]):
        sl_hit = (ll <= sl) if is_long else (hh >= sl)
        tp_hit = (hh >= tp) if is_long else (ll <= tp)
        
        if sl_hit:
            if not entered_on:
                entered_on = str(t)
            status, closed_on = "SL HIT", str(t)
            break
            
        if status == "PENDING":
            touched = (ll <= entry) if is_long else (hh >= entry)
            if not touched:
                continue
            status, entered_on = "ENTERED", str(t)
            continue
            
        if tp_hit:
            status, closed_on = "TP HIT", str(t)
            break
            
    return status, entered_on, closed_on

def track_history(api, smap):
    try:
        r = requests.get(HOOK, params={"secret_key": SKEY, "action": "open"}, timeout=60)
        records = r.json().get("records", list())
    except Exception as e:
        print(f"Dashboard fetch error: {e}", flush=True)
        return
    if not records:
        print("Dashboard: No open records found", flush=True)
        return
    by_stock = dict()
    for rec in records:
        by_stock.setdefault(rec["stock"], list()).append(rec)

    updates = list()
    for sym, recs in by_stock.items():
        tk = smap.get(sym)
        if not tk:
            continue
        try:
            need_intra = any(x["time_frame"] in INTRADAY_TFS for x in recs)
            need_htf = any(x["time_frame"] not in INTRADAY_TFS for x in recs)
            d1 = candles(api, tk, "ONE_MINUTE", TRACK_INTRADAY_DAYS) if need_intra else None
            time.sleep(0.20)
            dd1 = candles(api, tk, "ONE_DAY", 1500) if need_htf else None
            time.sleep(0.20)
            for rec in recs:
                df = tf_frame(d1, dd1, rec["time_frame"])
                if df is None or len(df) == 0:
                    continue
                st, ent, clo = eval_record(df, rec)
                if (st, ent, clo) != (rec.get("status", ""), str(rec.get("entered_on", "")), str(rec.get("closed_on", ""))):
                    updates.append({
                        "zone_id": rec["zone_id"],
                        "time_frame": rec["time_frame"],
                        "stock": sym,
                        "legin_date": rec["legin_date"],
                        "legout_date": rec.get("legout_date", ""),
                        "entry": rec["entry"],
                        "status": st,
                        "entered_on": ent,
                        "closed_on": clo
                    })
        except Exception as e:
            print(f"Track error {sym}: {e}", flush=True)
            time.sleep(1)

    for i in range(0, len(updates), 50):
        try:
            rr = requests.post(HOOK, json={"secret_key": SKEY, "action": "update_status", "updates": updates[i:i + 50]}, timeout=60)
            print(f"Dashboard update response: {rr.text}", flush=True)
        except Exception as e:
            print(f"Dashboard update error: {e}", flush=True)
    print(f"Dashboard tracked: {len(records)} open records, {len(updates)} updated", flush=True)

api, smap, n500, scr = login(), get_tokens(), get_n500(), get_scr()

fii_date, fii_net, dii_net = fetch_nse_institutional_data()
if fii_net != "N/A":
    try:
        requests.post(HOOK, json={
            "secret_key": SKEY,
            "action": "fii_dii",
            "date": fii_date,
            "fii": fii_net,
            "dii": dii_net
        }, timeout=20)
        print(f"FII/DII Card Updated: FII={fii_net} | DII={dii_net}", flush=True)
    except Exception as e:
        print(f"FII/DII post error: {e}", flush=True)

if DEL_MAP:
    try:
        n500_del = {k: v for k, v in DEL_MAP.items() if k in n500}
        requests.post(HOOK, json={
            "secret_key": SKEY,
            "action": "delivery_radar",
            "del_map": DEL_MAP,
            "n500_del": n500_del,
            "sectors": SECTOR_MAP
        }, timeout=25)
        print(f"Global_Radar + High_Delivery_Radar updated ({len(n500_del)} Nifty 500 delivery stocks)", flush=True)
    except Exception as e:
        print(f"Delivery post error: {e}", flush=True)


alls = n500.union(scr)
print(f"Scanning {len(alls)} stocks...", flush=True)

for i, s in enumerate(alls, 1):
    tk = smap.get(s)
    if not tk:
        continue
    try:
        frames = {}
        ema_vals = {}

        if s in n500:
            d1 = candles(api, tk, "ONE_MINUTE", 29)
            if d1 is not None:
                for r, l in [("3min","3m"), ("5min","5m"), ("15min","15m"), ("2h","120m")]:
                    frames[l] = resamp(d1, r, "9h15min")
                    ema_vals[l] = get_ema20_val(frames[l])
            time.sleep(0.20)
            
        dd1 = candles(api, tk, "ONE_DAY", 1500)
        if dd1 is not None:
            if s in n500:
                datr_val = get_datr_val(dd1)
                frames["Daily"] = dd1.reset_index()
                frames["Weekly"] = resamp(dd1, "W-FRI")
                frames["Monthly"] = resamp(dd1, "ME")
                for l in ["Daily", "Weekly", "Monthly"]:
                    ema_vals[l] = get_ema20_val(frames[l])

                for tf_name in ["3m", "5m", "15m", "120m", "Daily", "Weekly", "Monthly"]:
                    if tf_name in frames:
                        parent_tf = HTF_MAP[tf_name]
                        val = ema_vals.get(parent_tf)
                        scan(frames[tf_name], s, tf_name, parent_tf, val, datr_val, tk)


            if s in scr:
                brk(dd1, s)
        time.sleep(0.20)
        
        if i % 50 == 0:
            print(f"Done {i}/{len(alls)}", flush=True)
    except Exception as e:
        print(f"Error {s}: {e}", flush=True)
        time.sleep(1)

flush_batch()
track_history(api, smap)
print("SCAN COMPLETED!", flush=True)
