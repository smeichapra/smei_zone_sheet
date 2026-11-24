import os, time, requests
from datetime import datetime
from zoneinfo import ZoneInfo

# ------------------------------------------------------------
# PRE-OPEN CHECK
# NSE ke pre-open (IEP) price ko History sheet ke open zones se milata hai
# aur sheet ke "PreOpen" tab me bata deta hai ke kaun sa zone gap ke saath
# zone ke paas / andar / SL ke paar khul raha hai.
# Chalane ka time: subah 9:08 ke aaspaas (IST)
# ------------------------------------------------------------

HOOK = (os.environ.get("SHEET_WEBHOOK") or "").strip()
SKEY = (os.environ.get("SHEET_SECRET_KEY") or "").strip()

NEAR_PCT = 0.5   # entry se itne % ke andar ho to "NEAR ENTRY" dikhao

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Referer": "https://www.nseindia.com/market-data/pre-open-market-cm-and-emerge-market",
}


def get_open_zones():
    """History sheet ke PENDING / ENTERED zones."""
    try:
        r = requests.get(HOOK, params={"secret_key": SKEY, "action": "open"}, timeout=60)
        return r.json().get("records", [])
    except Exception as e:
        print(f"Sheet se zones nahi mile: {e}", flush=True)
        return []


def get_preopen():
    """NSE se pre-open data. Return: {SYMBOL: (iep, prev_close)}"""
    for attempt in range(3):
        try:
            s = requests.Session()
            s.headers.update(HEADERS)
            s.get("https://www.nseindia.com", timeout=15)                      # cookies
            s.get("https://www.nseindia.com/market-data/pre-open-market-cm-and-emerge-market", timeout=15)
            r = s.get("https://www.nseindia.com/api/market-data-pre-open?key=ALL", timeout=20)
            data = r.json().get("data", [])
            out = {}
            for item in data:
                meta = item.get("metadata", {}) or {}
                det = (item.get("detail", {}) or {}).get("preOpenMarket", {}) or {}
                sym = meta.get("symbol")
                iep = det.get("IEP") or meta.get("iep") or meta.get("lastPrice")
                if sym and iep:
                    out[str(sym).strip()] = (float(iep), float(meta.get("previousClose") or 0))
            if out:
                print(f"NSE pre-open: {len(out)} stocks mile", flush=True)
                return out
        except Exception as e:
            print(f"NSE attempt {attempt + 1} fail: {e}", flush=True)
        time.sleep(3)
    return {}


def check_zone(rec, iep):
    """Signal (text) lauta hai, ya None agar kuch khaas nahi."""
    try:
        entry, sl, tp = float(rec["entry"]), float(rec["sl"]), float(rec["target"])
    except Exception:
        return None
    is_long = tp > entry                      # demand = long, supply = short
    dist_pct = abs(iep - entry) / iep * 100
    status = rec.get("status")

    if status == "PENDING":
        through_sl = (iep <= sl) if is_long else (iep >= sl)
        inside = (iep <= entry) if is_long else (iep >= entry)
        if through_sl:
            return "GAP THROUGH ZONE (SL ke paar - zone toota)"
        if inside:
            return "OPENS INSIDE ZONE (entry zone me)"
        if dist_pct <= NEAR_PCT:
            return "NEAR ENTRY"
    elif status == "ENTERED":
        if (iep <= sl) if is_long else (iep >= sl):
            return "SL RISK (SL ke paar khul raha)"
        if (iep >= tp) if is_long else (iep <= tp):
            return "TARGET ZONE (target ke paar khul raha)"
    return None


def main():
    IST = ZoneInfo("Asia/Kolkata")
    now = datetime.now(IST)
    print(f"Chal raha hai: {now:%Y-%m-%d %H:%M} IST", flush=True)

    # GitHub Actions kabhi jaldi shuru ho jata hai: 9:07 tak ruk jao (max 40 min)
    target = now.replace(hour=9, minute=7, second=0, microsecond=0)
    wait = (target - now).total_seconds()
    if 0 < wait <= 40 * 60:
        print(f"9:07 tak {int(wait)} second ruk raha hoon...", flush=True)
        time.sleep(wait)
        now = datetime.now(IST)
    if not (9 * 60 <= now.hour * 60 + now.minute <= 9 * 60 + 15):
        print("Dhyan: pre-open ka time subah 9:00-9:15 hai, abhi data khaali/purana ho sakta hai.", flush=True)

    zones = get_open_zones()
    if not zones:
        print("Koi open zone nahi.", flush=True)
        return
    pre = get_preopen()
    if not pre:
        print("NSE se pre-open data nahi mila (IP block ya data abhi aaya nahi).", flush=True)
        return

    rows = []
    for rec in zones:
        sym = rec["stock"]
        if sym not in pre:
            continue
        iep, prev = pre[sym]
        sig = check_zone(rec, iep)
        if not sig:
            continue
        rows.append({
            "checked_at": f"{now:%Y-%m-%d %H:%M}",
            "stock": sym, "time_frame": rec["time_frame"], "zone_type": rec["zone_type"],
            "status": rec["status"], "entry": rec["entry"], "sl": rec["sl"], "target": rec["target"],
            "preopen": iep, "prev_close": prev,
            "dist_pct": round(abs(iep - float(rec["entry"])) / iep * 100, 2),
            "signal": sig,
        })
        print(f"{sym} [{rec['time_frame']}] {rec['zone_type']} | pre-open {iep} | {sig}", flush=True)

    try:
        r = requests.post(HOOK, json={"secret_key": SKEY, "action": "preopen", "rows": rows}, timeout=60)
        print(f"Sheet response: {r.text}", flush=True)
    except Exception as e:
        print(f"Sheet send error: {e}", flush=True)
    print(f"Done: {len(rows)} zones me signal mila", flush=True)


if __name__ == "__main__":
    main()
