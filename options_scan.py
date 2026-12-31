import os, io, time, threading, pyotp, requests, numpy as np, pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from SmartApi import SmartConnect

API_KEY = (os.environ.get("ANGEL_API_KEY") or "").strip()
CLIENT_ID = (os.environ.get("ANGEL_CLIENT_ID") or "").strip()
MPIN = (os.environ.get("ANGEL_MPIN") or "").strip()
TOTP = (os.environ.get("ANGEL_TOTP_SECRET") or "").replace(" ", "").strip()
HOOK = (os.environ.get("OPTIONS_SHEET_WEBHOOK") or "").strip()
SKEY = (os.environ.get("SHEET_SECRET_KEY") or "").strip()

INDICES = {
    "NIFTY": {"token": "99926000", "step": 50},
    "BANKNIFTY": {"token": "99926009", "step": 100},
    "FINNIFTY": {"token": "99926037", "step": 50},
}

MCX_COMMODITIES = ["CRUDEOIL", "NATURALGAS", "GOLD", "SILVER", "COPPER", "ZINC"]

BATCH_ITEMS = list()
SEEN_KEYS = set()
TOTAL_QUEUED = 0

QUEUE_LOCK = threading.Lock()
LOGIN_LOCK = threading.Lock()
API_LOCK = threading.Lock()
LAST_API_CALL = [0.0]

# Safely send queued option items and restore them if the request fails
def flush_batch():
    global BATCH_ITEMS
    with QUEUE_LOCK:
        if not BATCH_ITEMS:
            return
        batch_to_send = BATCH_ITEMS
        BATCH_ITEMS = []

    try:
        r = requests.post(HOOK, json={"secret_key": SKEY, "batch": batch_to_send}, timeout=45)
        r.raise_for_status()
        print(f"Options Batch Response ({len(batch_to_send)} items): {r.text}", flush=True)
    except Exception as e:
        print(f"Sheet Send Error: {e}", flush=True)
        with QUEUE_LOCK:
            BATCH_ITEMS = batch_to_send + BATCH_ITEMS

TG_TOKEN = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
TG_CHAT = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
TG_SENT_COUNT = 0
MAX_TG_PER_RUN = 5
TG_LOCK = threading.Lock()

def send_tg_zone(msg):
    global TG_SENT_COUNT
    with TG_LOCK:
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
                print(f"TG Option Error: {e}", flush=True)

def queue_item(item):
    global TOTAL_QUEUED
    with QUEUE_LOCK:
        key = "|".join(str(item.get(k, "")) for k in ("time_frame", "option_name", "legin_date", "entry_price"))
        if key in SEEN_KEYS:
            return
        SEEN_KEYS.add(key)
        BATCH_ITEMS.append(item)
        TOTAL_QUEUED += 1
        if len(BATCH_ITEMS) >= 150:
            flush_batch()

def login():
    obj = SmartConnect(api_key=API_KEY)
    d = obj.generateSession(CLIENT_ID, MPIN, pyotp.TOTP(TOTP).now())
    if d.get("status"):
        print("LOGIN OK!", flush=True)
        return obj
    raise Exception(f"Login Fail: {d}")

def get_n100():
    u1 = "https://" + ".".join(["www", "niftyindices", "com"]) + "/IndexConstituent/ind_nifty100list.csv"
    u2 = "https://" + ".".join(["archives", "nseindia", "com"]) + "/content/indices/ind_nifty100list.csv"
    for u in [u1, u2]:
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if "Symbol" in r.text:
                syms = set(pd.read_csv(io.StringIO(r.text))["Symbol"].str.strip().tolist())
                print(f"Nifty 100 loaded: {len(syms)}", flush=True)
                return syms
        except Exception:
            pass
    return set()

def load_instruments():
    h1 = ".".join(["margincalculator", "angelbroking", "com"])
    h2 = ".".join(["margincalculator", "angelone", "in"])
    path = "/OpenAPI_File/files/OpenAPIScripMaster.json"
    for h in [h1, h2]:
        try:
            r = requests.get("https://" + h + path, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            if r.status_code == 200 and r.text.strip().startswith("["):
                df = pd.DataFrame(r.json())
                print(f"ScripMaster loaded: {len(df)}", flush=True)
                return df
        except Exception as e:
            print(f"ScripMaster warning: {e}", flush=True)
    raise Exception("Could not load Angel ScripMaster")

# Fetch bulk LTPs safely with the shared API lock
def get_bulk_ltps(api_holder, exch, token_list):
    ltps = dict()
    for i in range(0, len(token_list), 40):
        chunk = token_list[i:i + 40]
        try:
            with API_LOCK:
                elapsed = time.time() - LAST_API_CALL[0]
                if elapsed < 0.36:
                    time.sleep(0.36 - elapsed)
                LAST_API_CALL[0] = time.time()
                res = api_holder[0].getMarketData("LTP", {exch: chunk})
            if res and res.get("status") and res.get("data"):
                for item in res["data"].get("fetched", list()):
                    ltps[str(item["symbolToken"])] = float(item["ltp"])
        except Exception as e:
            print(f"{exch} LTP fetch warning: {e}", flush=True)
    return ltps

def candles(api_holder, exch, tok, iv, days):
    params = {
        "exchange": exch,
        "symboltoken": str(tok),
        "interval": iv,
        "fromdate": (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 09:00"),
        "todate": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    for _ in range(3):
        with API_LOCK:
            elapsed = time.time() - LAST_API_CALL[0]
            if elapsed < 0.36:
                time.sleep(0.36 - elapsed)
            LAST_API_CALL[0] = time.time()
        try:
            res = api_holder[0].getCandleData(params)
            if res and res.get("status") and res.get("data"):
                df = pd.DataFrame(res["data"], columns=["timestamp", "open", "high", "low", "close", "volume"])
                df["timestamp"] = pd.to_datetime(df["timestamp"])
                return df.set_index("timestamp")
            err_code = res.get("errorcode") if res else ""
            if err_code == "AB1021":
                time.sleep(2.0)
                continue
            if err_code == "AG8001":
                with LOGIN_LOCK:
                    print("Token expired (AG8001), re-logging in...", flush=True)
                    api_holder[0] = login()
                continue
            return None
        except Exception:
            time.sleep(2.0)
    return None

def resamp(df, rule, off=None):
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return (df.resample(rule, origin="start_day", offset=off).agg(agg) if off else df.resample(rule).agg(agg)).dropna().reset_index()

def calc_htf_trend(df_tf):
    if df_tf is None or len(df_tf) < 20:
        return "NEUTRAL (15m)"
    ema20 = df_tf["close"].ewm(span=20, adjust=False).mean().iloc[-1]
    last_c = df_tf["close"].iloc[-1]
    return "UP (15m)" if last_c > ema20 else "DOWN (15m)"

def body_cover_pct(o, c, cover_i, target_i):
    t_lo, t_hi = min(o[target_i], c[target_i]), max(o[target_i], c[target_i])
    c_lo, c_hi = min(o[cover_i], c[cover_i]), max(o[cover_i], c[cover_i])
    size = t_hi - t_lo
    return 0.0 if size <= 0 else max(0.0, min(t_hi, c_hi) - max(t_lo, c_lo)) / size

def wick_ok(o, h, l, c, i):
    eps = 1e-9
    if c[i] > o[i]:
        return (h[i] - c[i]) > eps
    if c[i] < o[i]:
        return (c[i] - l[i]) > eps
    return (h[i] - c[i]) > eps and (c[i] - l[i]) > eps

OPT_BASE_MAX_RANGE_RATIO = 0.40
def scan_option(df, opt_sym, tok, exch, tf, asset_cat, htf_trend):
    if df is None or len(df) < 20:
        return

    o = df["open"].to_numpy()
    h = df["high"].to_numpy()
    l = df["low"].to_numpy()
    c = df["close"].to_numpy()
    v = df["volume"].to_numpy()
    ts = df["timestamp"].to_numpy()

    n = len(df)
    recent_start = max(15, n - 300)

    flat_ratio = float(np.mean((h[recent_start:] == l[recent_start:]) | (v[recent_start:] <= 0)))
    if flat_ratio > (0.55 if asset_cat == "STOCK" else 0.35):
        return

    prev_c = np.concatenate(([o[0]], c[:-1]))
    rng = np.where((h - l) == 0, 0.0001, h - l)
    true_rng = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    atr = pd.Series(true_rng).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    body_ratio = np.abs(c - o) / rng

    is_scalp_tf = tf in ("3m", "5m")
    dep_base_mult = 5.0 if is_scalp_tf else 3.0
    min_leg_vol = 500 if asset_cat == "INDEX" else (150 if asset_cat == "STOCK" else 50)

    idx = recent_start
    while idx < n - 2:
        if body_ratio[idx - 1] < 0.55 or true_rng[idx - 1] <= atr[idx - 1]:
            idx += 1
            continue

        legin_rng = rng[idx - 1]
        legin_vol = v[idx - 1]
        if legin_vol < min_leg_vol:
            idx += 1
            continue

        is_legin_bull = c[idx - 1] > o[idx - 1]

        pidx = idx - 2
        if (c[pidx] != o[pidx]) and ((c[pidx] > o[pidx]) != is_legin_bull) and body_cover_pct(o, c, pidx, idx - 1) > 0.50:
            idx += 1
            continue

        base_count = 0
        for b in range(idx, min(idx + 3, n - 2)):
            if body_ratio[b] <= 0.50 and rng[b] <= OPT_BASE_MAX_RANGE_RATIO * legin_rng and true_rng[b] < atr[b]:
                base_count += 1
            else:
                break
        if base_count == 0:
            idx += 1
            continue

        base_start, base_end = idx, idx + base_count - 1

        if base_count == 3:
            nb = base_end + 1
            if nb < n and body_ratio[nb] <= 0.50 and rng[nb] <= OPT_BASE_MAX_RANGE_RATIO * legin_rng and true_rng[nb] < atr[nb]:
                idx += 1
                continue

        base_high = np.max(h[base_start : base_end + 1])
        base_low = np.min(l[base_start : base_end + 1])
        max_single_base_rng = np.max(rng[base_start : base_end + 1])
        max_base_vol = np.max(v[base_start : base_end + 1])
        if max_base_vol >= legin_vol:
            idx += 1
            continue

        legout_start, legout_count, direction = base_end + 1, 0, None
        for k in range(legout_start, min(legout_start + 3, n - 1)):
            is_gap_up = l[k] > base_high and c[k] >= o[k]
            is_gap_dn = h[k] < base_low and c[k] <= o[k]
            is_strong = (body_ratio[k] >= 0.60) and (true_rng[k] > atr[k])
            if not (is_strong or is_gap_up or is_gap_dn):
                break
            if (c[k] > o[k] and c[k] > base_high) or is_gap_up:
                if direction in [None, "BULL"]:
                    direction, legout_count = "BULL", legout_count + 1
                else:
                    break
            elif (c[k] < o[k] and c[k] < base_low) or is_gap_dn:
                if direction in [None, "BEAR"]:
                    direction, legout_count = "BEAR", legout_count + 1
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

        if direction == "BULL" and not htf_trend.startswith("UP"):
            idx += 1
            continue
        if direction == "BEAR" and not htf_trend.startswith("DOWN"):
            idx += 1
            continue

        nidx = last_legout_idx + 1
        next_opposite = (c[nidx] != o[nidx]) and ((c[nidx] > o[nidx]) != (c[last_legout_idx] > o[last_legout_idx]))
        if next_opposite and body_cover_pct(o, c, nidx, last_legout_idx) > 0.80:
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

        total_legout_move = (
            (np.max(h[legout_start : last_legout_idx + 1]) - base_low)
            if direction == "BULL"
            else (base_high - np.min(l[legout_start : last_legout_idx + 1]))
        )
        if not (total_legout_move > legin_rng and total_legout_move >= dep_base_mult * max_single_base_rng):
            idx += 1
            continue

        legout_vol = np.max(v[legout_start : last_legout_idx + 1])
        if legout_vol <= max_base_vol:
            idx += 1
            continue

        is_reversal = (direction == "BULL" and not is_legin_bull) or (direction == "BEAR" and is_legin_bull)
        sl_from = (idx - 1) if is_reversal else base_start
        zt = None

        if direction == "BULL":
            entry_price = round(float(np.max(np.maximum(o[base_start : base_end + 1], c[base_start : base_end + 1]))), 2)
            raw_sl = float(np.min(l[sl_from : last_legout_idx + 1]))
            sl_buf = max(0.05, round(0.05 * atr[idx - 1], 2))
            sl_price = round(max(0.05, raw_sl - sl_buf), 2)
            risk = entry_price - sl_price
            if risk <= 0:
                idx += 1
                continue
            target_price = round(entry_price + (3.0 * risk), 2)
            if np.max(h[legout_start : last_legout_idx + 1]) >= target_price and np.min(l[last_legout_idx + 1:]) > entry_price:
                zt = "RBR" if is_legin_bull else "DBR"

        elif direction == "BEAR":
            entry_price = round(float(np.min(np.minimum(o[base_start : base_end + 1], c[base_start : base_end + 1]))), 2)
            raw_sl = float(np.max(h[sl_from : last_legout_idx + 1]))
            sl_buf = max(0.05, round(0.05 * atr[idx - 1], 2))
            sl_price = round(raw_sl + sl_buf, 2)
            risk = sl_price - entry_price
            if risk <= 0:
                idx += 1
                continue
            target_price = round(entry_price - (3.0 * risk), 2)
            if target_price > 0 and np.min(l[legout_start : last_legout_idx + 1]) <= target_price and np.max(h[last_legout_idx + 1:]) < entry_price:
                zt = "RBD" if is_legin_bull else "DBD"

        if not zt:
            idx += 1
            continue

        curr_price = round(float(c[-1]), 2)
        dist_pct = abs(curr_price - entry_price) / curr_price if curr_price > 0 else 1.0
        if dist_pct > 0.35:
            idx += 1
            continue

        t_legin = pd.Timestamp(ts[idx - 1])
        is_gap = bool(o[legout_start] > h[base_end]) if direction == "BULL" else bool(o[legout_start] < l[base_end])
        zlabel = zt + (" ⚡Gap" if is_gap else "")

        print(f"OPT ZONE [{exch}|{tf}] {opt_sym} -> {zlabel} | Entry:{entry_price} | LTP:{curr_price}", flush=True)
        queue_item({
            "time_frame": tf,
            "option_name": opt_sym,
            "token": str(tok),
            "exch": exch,
            "category": asset_cat,
            "is_index": (asset_cat == "INDEX"),
            "legin_date": t_legin.strftime("%Y-%m-%d %H:%M"),
            "pattern_name": zlabel,
            "htf_20ema": htf_trend,
            "entry_price": entry_price,
            "sl_price": sl_price,
            "target_price": target_price,
            "current_price": curr_price,
        })
        if dist_pct <= 0.015 and (tf not in ("3m", "5m") or asset_cat != "STOCK"):
            send_tg_zone(
                f"⚡ <b>OPTION ZONE ALERT [{exch}]</b>\n\n"
                f"📌 <b>Contract:</b> <code>{opt_sym}</code> | <b>TF:</b> <code>{tf}</code>\n"
                f"📊 <b>Zone:</b> <code>{zlabel}</code> | <b>HTF:</b> <code>{htf_trend}</code>\n"
                f"💰 <b>LTP:</b> <code>{curr_price}</code> ({round(dist_pct * 100, 2)}% away)\n"
                f"🔵 <b>Entry:</b> <code>{entry_price}</code>\n"
                f"🛑 <b>SL:</b> <code>{sl_price}</code> | 🎯 <b>TP (1:3):</b> <code>{target_price}</code>"
            )

        idx = last_legout_idx + 1
NIFTY_FUT_RR = 2.0
PDHL_CONFLUENCE_PCT = 0.0035


def get_nifty_fut_token(df_all):
    futs = df_all[
        (df_all["exch_seg"] == "NFO")
        & (df_all["instrumenttype"] == "FUTIDX")
        & (df_all["name"] == "NIFTY")
    ].copy()
    if futs.empty:
        return None, None
    futs["exp_dt"] = pd.to_datetime(futs["expiry"], format="%d%b%Y", errors="coerce")
    futs = futs.dropna(subset=["exp_dt"]).sort_values("exp_dt")
    today = pd.Timestamp.now().normalize()
    futs = futs[futs["exp_dt"] >= today]
    if futs.empty:
        return None, None
    row = futs.iloc[0]
    return str(row["symbol"]), str(row["token"])


def prev_day_hl(d1):
    ts = pd.to_datetime(d1.index)
    days = ts.normalize()
    uniq = sorted(days.unique())
    if len(uniq) < 2:
        return None, None
    prev_mask = days == uniq[-2]
    return float(d1.loc[prev_mask, "high"].max()), float(d1.loc[prev_mask, "low"].min())


def in_nifty_session(t_stamp):
    hhmm = t_stamp.hour * 100 + t_stamp.minute
    if hhmm < 925 or hhmm > 1500:
        return False
    if 1200 <= hhmm <= 1330:
        return False
    return True


def scan_nifty_fut(df, fut_sym, tok, tf, htf_trend, pdh, pdl):
    if df is None or len(df) < 20:
        return

    o = df["open"].to_numpy()
    h = df["high"].to_numpy()
    l = df["low"].to_numpy()
    c = df["close"].to_numpy()
    v = df["volume"].to_numpy()
    ts = df["timestamp"].to_numpy()

    n = len(df)
    recent_start = max(15, n - 300)

    prev_c = np.concatenate(([o[0]], c[:-1]))
    rng = np.where((h - l) == 0, 0.0001, h - l)
    true_rng = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    atr = pd.Series(true_rng).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    body_ratio = np.abs(c - o) / rng
    dep_base_mult = 5.0 if tf == "5m" else 3.0

    idx = recent_start
    while idx < n - 2:
        t_legin = pd.Timestamp(ts[idx - 1])
        if not in_nifty_session(t_legin):
            idx += 1
            continue

        if body_ratio[idx - 1] < 0.55 or true_rng[idx - 1] <= atr[idx - 1]:
            idx += 1
            continue

        legin_rng = rng[idx - 1]
        legin_vol = v[idx - 1]
        is_legin_bull = c[idx - 1] > o[idx - 1]

        pidx = idx - 2
        if (c[pidx] != o[pidx]) and ((c[pidx] > o[pidx]) != is_legin_bull) and body_cover_pct(o, c, pidx, idx - 1) > 0.50:
            idx += 1
            continue

        base_count = 0
        for b in range(idx, min(idx + 3, n - 2)):
            if body_ratio[b] <= 0.50 and rng[b] <= OPT_BASE_MAX_RANGE_RATIO * legin_rng and true_rng[b] < atr[b]:
                base_count += 1
            else:
                break
        if base_count == 0:
            idx += 1
            continue

        base_start, base_end = idx, idx + base_count - 1
        if base_count == 3:
            nb = base_end + 1
            if nb < n and body_ratio[nb] <= 0.50 and rng[nb] <= OPT_BASE_MAX_RANGE_RATIO * legin_rng and true_rng[nb] < atr[nb]:
                idx += 1
                continue

        base_high = np.max(h[base_start : base_end + 1])
        base_low = np.min(l[base_start : base_end + 1])
        max_single_base_rng = np.max(rng[base_start : base_end + 1])
        max_base_vol = np.max(v[base_start : base_end + 1])
        if max_base_vol >= legin_vol:
            idx += 1
            continue

        legout_start, legout_count, direction = base_end + 1, 0, None
        for k in range(legout_start, min(legout_start + 3, n - 1)):
            is_gap_up = l[k] > base_high and c[k] >= o[k]
            is_gap_dn = h[k] < base_low and c[k] <= o[k]
            is_strong = (body_ratio[k] >= 0.60) and (true_rng[k] > atr[k])
            if not (is_strong or is_gap_up or is_gap_dn):
                break
            if (c[k] > o[k] and c[k] > base_high) or is_gap_up:
                if direction in [None, "BULL"]:
                    direction, legout_count = "BULL", legout_count + 1
                else:
                    break
            elif (c[k] < o[k] and c[k] < base_low) or is_gap_dn:
                if direction in [None, "BEAR"]:
                    direction, legout_count = "BEAR", legout_count + 1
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

        if direction == "BULL" and not htf_trend.startswith("UP"):
            idx += 1
            continue
        if direction == "BEAR" and not htf_trend.startswith("DOWN"):
            idx += 1
            continue

        nidx = last_legout_idx + 1
        next_opposite = (c[nidx] != o[nidx]) and ((c[nidx] > o[nidx]) != (c[last_legout_idx] > o[last_legout_idx]))
        if next_opposite and body_cover_pct(o, c, nidx, last_legout_idx) > 0.80:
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
            beyond = c[k0] > legin_top or any(c[k] > legin_top for k in range(legout_start + 1, last_legout_idx + 1))
        else:
            beyond = c[k0] < legin_bot or any(c[k] < legin_bot for k in range(legout_start + 1, last_legout_idx + 1))
        if not beyond:
            idx += 1
            continue

        total_legout_move = (
            (np.max(h[legout_start : last_legout_idx + 1]) - base_low)
            if direction == "BULL"
            else (base_high - np.min(l[legout_start : last_legout_idx + 1]))
        )
        if not (total_legout_move > legin_rng and total_legout_move >= dep_base_mult * max_single_base_rng):
            idx += 1
            continue

        legout_vol = np.max(v[legout_start : last_legout_idx + 1])
        if legout_vol <= max_base_vol:
            idx += 1
            continue

        is_reversal = (direction == "BULL" and not is_legin_bull) or (direction == "BEAR" and is_legin_bull)
        sl_from = (idx - 1) if is_reversal else base_start
        zt = None

        if direction == "BULL":
            entry_price = round(float(np.max(np.maximum(o[base_start : base_end + 1], c[base_start : base_end + 1]))), 2)
            sl_price = round(float(np.min(l[sl_from : last_legout_idx + 1])) - max(2.0, 0.05 * atr[idx - 1]), 2)
            risk = entry_price - sl_price
            if risk <= 0:
                idx += 1
                continue
            target_price = round(entry_price + (NIFTY_FUT_RR * risk), 2)
            if np.max(h[legout_start : last_legout_idx + 1]) >= target_price and np.min(l[last_legout_idx + 1:]) > entry_price:
                zt = "RBR" if is_legin_bull else "DBR"
        else:
            entry_price = round(float(np.min(np.minimum(o[base_start : base_end + 1], c[base_start : base_end + 1]))), 2)
            sl_price = round(float(np.max(h[sl_from : last_legout_idx + 1])) + max(2.0, 0.05 * atr[idx - 1]), 2)
            risk = sl_price - entry_price
            if risk <= 0:
                idx += 1
                continue
            target_price = round(entry_price - (NIFTY_FUT_RR * risk), 2)
            if np.min(l[legout_start : last_legout_idx + 1]) <= target_price and np.max(h[last_legout_idx + 1:]) < entry_price:
                zt = "RBD" if is_legin_bull else "DBD"

        if not zt:
            idx += 1
            continue

        near_pdhl = any(
            lvl is not None and abs(entry_price - lvl) / entry_price <= PDHL_CONFLUENCE_PCT
            for lvl in (pdh, pdl)
        )
        if not near_pdhl:
            idx += 1
            continue

        curr_price = round(float(c[-1]), 2)
        if curr_price <= 0 or abs(curr_price - entry_price) / curr_price > 0.03:
            idx += 1
            continue

        atm_strike = int(round(entry_price / 50.0) * 50)
        opt_side = "CE" if direction == "BULL" else "PE"

        print(f"NIFTY FUT [{tf}] {fut_sym} -> {zt} {atm_strike}{opt_side} | Entry:{entry_price} | LTP:{curr_price}", flush=True)
        queue_item({
            "time_frame": tf,
            "option_name": f"{fut_sym} [{atm_strike}{opt_side}]",
            "token": str(tok),
            "exch": "NFO",
            "category": "INDEX",
            "is_index": True,
            "legin_date": t_legin.strftime("%Y-%m-%d %H:%M"),
            "pattern_name": f"{zt} PDHL",
            "htf_20ema": htf_trend,
            "entry_price": entry_price,
            "sl_price": sl_price,
            "target_price": target_price,
            "current_price": curr_price,
        })
        fut_dist = abs(curr_price - entry_price) / curr_price if curr_price > 0 else 1.0
        if fut_dist <= 0.01:
            send_tg_zone(
                f"🔥 <b>NIFTY FUT + PDHL ALERT</b>\n\n"
                f"📌 <b>Contract:</b> <code>{fut_sym} [{atm_strike}{opt_side}]</code> | <b>TF:</b> <code>{tf}</code>\n"
                f"📊 <b>Zone:</b> <code>{zt} PDHL</code> | <b>HTF:</b> <code>{htf_trend}</code>\n"
                f"💰 <b>LTP:</b> <code>{curr_price}</code>\n"
                f"🔵 <b>Entry:</b> <code>{entry_price}</code>\n"
                f"🛑 <b>SL:</b> <code>{sl_price}</code> | 🎯 <b>TP (1:2):</b> <code>{target_price}</code>"
            )

        idx = last_legout_idx + 1


def main():
    api_holder = [login()]
    df_all = load_instruments()
    n100 = get_n100()
    today_norm = pd.Timestamp.now().normalize()

    eq_df = df_all[(df_all["exch_seg"] == "NSE") & (df_all["symbol"].str.endswith("-EQ"))].copy()
    eq_df["clean"] = eq_df["symbol"].str.replace("-EQ", "", regex=False)
    eq_df = eq_df[eq_df["clean"].isin(n100)]
    eq_map = dict(zip(eq_df["clean"], eq_df["token"]))

    all_spot_tokens = [v["token"] for v in INDICES.values()] + list(eq_map.values())
    spot_ltps = get_bulk_ltps(api_holder, "NSE", all_spot_tokens)

    nfo = df_all[(df_all["exch_seg"] == "NFO") & (df_all["instrumenttype"].isin(["OPTIDX", "OPTSTK"]))].copy()
    nfo["exp_dt"] = pd.to_datetime(nfo["expiry"], format="%d%b%Y", errors="coerce")
    nfo = nfo[nfo["exp_dt"] >= today_norm]
    nfo["strike_val"] = pd.to_numeric(nfo["strike"], errors="coerce") / 100.0

    targets = list()

    for idx_name, info in INDICES.items():
        spot = spot_ltps.get(info["token"])
        if not spot:
            continue
        sub = nfo[nfo["name"] == idx_name]
        if sub.empty:
            continue
        near_exp = sub["exp_dt"].min()
        sub = sub[sub["exp_dt"] == near_exp]
        atm = round(spot / info["step"]) * info["step"]
        strikes = [atm - info["step"], atm, atm + info["step"]]
        picked = sub[sub["strike_val"].isin(strikes)]
        for _, r in picked.iterrows():
            targets.append((r["symbol"], r["token"], "NFO", "INDEX"))

    for sym, tk in eq_map.items():
        spot = spot_ltps.get(str(tk))
        if not spot:
            continue
        sub = nfo[nfo["name"] == sym]
        if sub.empty:
            continue
        near_exp = sub["exp_dt"].min()
        sub = sub[sub["exp_dt"] == near_exp]
        avail_strikes = sub["strike_val"].unique()
        if len(avail_strikes) == 0:
            continue
        atm_strike = min(avail_strikes, key=lambda x: abs(x - spot))
        picked = sub[sub["strike_val"] == atm_strike]
        for _, r in picked.iterrows():
            targets.append((r["symbol"], r["token"], "NFO", "STOCK"))

    mcx_all = df_all[df_all["exch_seg"] == "MCX"].copy()
    mcx_all["exp_dt"] = pd.to_datetime(mcx_all["expiry"], format="%d%b%Y", errors="coerce")
    mcx_all = mcx_all[mcx_all["exp_dt"] >= today_norm]

    mcx_futs = mcx_all[(mcx_all["instrumenttype"] == "FUTCOM") & (mcx_all["name"].isin(MCX_COMMODITIES))]
    fut_tokens = dict()
    for cname in MCX_COMMODITIES:
        fsub = mcx_futs[mcx_futs["name"] == cname].sort_values("exp_dt")
        if not fsub.empty:
            fut_tokens[cname] = str(fsub["token"].iloc[0])

    mcx_spot_ltps = get_bulk_ltps(api_holder, "MCX", list(fut_tokens.values()))
    mcx_opts = mcx_all[(mcx_all["instrumenttype"] == "OPTFUT") & (mcx_all["name"].isin(MCX_COMMODITIES))].copy()
    mcx_opts["strike_val"] = pd.to_numeric(mcx_opts["strike"], errors="coerce") / 100.0

    for cname, ftok in fut_tokens.items():
        spot = mcx_spot_ltps.get(ftok)
        if not spot:
            continue
        osub = mcx_opts[mcx_opts["name"] == cname]
        if osub.empty:
            continue
        near_exp = osub["exp_dt"].min()
        osub = osub[osub["exp_dt"] == near_exp]
        avail_strikes = osub["strike_val"].unique()
        if len(avail_strikes) == 0:
            continue
        sorted_strikes = sorted(avail_strikes, key=lambda x: abs(x - spot))
        picked_strikes = sorted_strikes[:2]
        picked = osub[osub["strike_val"].isin(picked_strikes)]
        for _, r in picked.iterrows():
            targets.append((r["symbol"], r["token"], "MCX", "COMMODITY"))

    print(f"Scanning {len(targets)} Option contracts with 3 fast parallel workers...", flush=True)

    def process_option(item):
        opt_sym, tok, exch, asset_cat = item
        offset_str = "9h00min" if exch == "MCX" else "9h15min"
        d1 = candles(api_holder, exch, tok, "ONE_MINUTE", 12)
        if d1 is not None and len(d1) >= 20:
            df_15m = resamp(d1, "15min", offset_str)
            htf_trend = calc_htf_trend(df_15m)
            tf_list = (
                [("15min", "15m"), ("30min", "30m"), ("2h", "120m")]
                if asset_cat == "STOCK"
                else [("3min", "3m"), ("5min", "5m"), ("15min", "15m"), ("30min", "30m"), ("2h", "120m")]
            )
            for rule, tf_label in tf_list:
                df_tf = df_15m if tf_label == "15m" else resamp(d1, rule, offset_str)
                scan_option(df_tf, opt_sym, tok, exch, tf_label, asset_cat, htf_trend)

    done_opt = 0
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(process_option, t) for t in targets]
        for fut in as_completed(futures):
            done_opt += 1
            if done_opt % 25 == 0:
                print(f"Scanned {done_opt}/{len(targets)} options...", flush=True)

    flush_batch()

    try:
        fut_sym, fut_tok = get_nifty_fut_token(df_all)
        print(f"NIFTY FUT TARGET: {fut_sym} ({fut_tok})", flush=True)
        if fut_sym and fut_tok:
            d1_fut = candles(api_holder, "NFO", fut_tok, "ONE_MINUTE", 12)
            if d1_fut is not None and len(d1_fut) >= 30:
                pdh, pdl = prev_day_hl(d1_fut)
                df_1h_fut = resamp(d1_fut, "1h", "9h15min")
                htf_fut = calc_htf_trend(df_1h_fut)
                print(f"NIFTY FUT PDH:{pdh} PDL:{pdl} HTF:{htf_fut}", flush=True)
                for rule, tf_label in [("5min", "5m"), ("15min", "15m")]:
                    df_fut_tf = resamp(d1_fut, rule, "9h15min")
                    scan_nifty_fut(df_fut_tf, fut_sym, fut_tok, tf_label, htf_fut, pdh, pdl)
    except Exception as e:
        print(f"NIFTY FUT ERROR: {e}", flush=True)

    flush_batch()
    print(f"TOTAL QUEUED ZONES: {TOTAL_QUEUED}", flush=True)
    print("OPTIONS + MCX SCAN COMPLETED!", flush=True)


if __name__ == "__main__":
    main()
