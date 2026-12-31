import os, time, requests
from datetime import datetime
from zoneinfo import ZoneInfo

HOOK = (os.environ.get("SHEET_WEBHOOK") or "").strip()
SKEY = (os.environ.get("SHEET_SECRET_KEY") or "").strip()

NEAR_PCT = 0.5   # Show "NEAR ENTRY" if within 0.5% of entry price

BASE_URL = "https://www." + "nseindia" + ".com"
PREOPEN_PAGE = BASE_URL + "/market-data/pre-open-market-cm-and-emerge-market"
PREOPEN_API = BASE_URL + "/api/market-data-pre-open?key=ALL"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Referer": PREOPEN_PAGE,
}


def get_open_zones():
    """Fetch PENDING / ENTERED zones from the Dashboard sheet safely."""
    try:
        r = requests.get(HOOK, params={"secret_key": SKEY, "action": "open"}, timeout=60)
        r.raise_for_status()
        payload = r.json()
        return payload.get("records", []) if isinstance(payload, dict) else []
    except Exception as e:
        print(f"Failed to fetch zones from sheet: {e}", flush=True)
        return []


def get_preopen():
    """Fetch NSE pre-open data. Returns: {SYMBOL: (iep, prev_close)}"""
    for attempt in range(3):
        try:
            s = requests.Session()
            s.headers.update(HEADERS)
            s.get(BASE_URL, timeout=15)
            s.get(PREOPEN_PAGE, timeout=15)
            r = s.get(PREOPEN_API, timeout=20)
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
                print(f"NSE pre-open loaded: {len(out)} stocks found", flush=True)
                return out
        except Exception as e:
            print(f"NSE attempt {attempt + 1} failed: {e}", flush=True)
        time.sleep(3)
    return {}


def check_zone(rec, iep):
    """Returns a simple English alert signal, or None if not near/triggered."""
    try:
        entry, sl, tp = float(rec["entry"]), float(rec["sl"]), float(rec["target"])
    except Exception:
        return None
    is_long = tp > entry
    dist_pct = abs(iep - entry) / iep * 100
    status = rec.get("status")

    if status == "PENDING":
        through_sl = (iep <= sl) if is_long else (iep >= sl)
        inside = (iep <= entry) if is_long else (iep >= entry)
        if through_sl:
            return "GAP THROUGH ZONE (SL Breached)"
        if inside:
            return "OPENS INSIDE ZONE (Entry Triggered)"
        if dist_pct <= NEAR_PCT:
            return "NEAR ENTRY"
    elif status == "ENTERED":
        if (iep <= sl) if is_long else (iep >= sl):
            return "SL RISK (Opening Beyond SL)"
        if (iep >= tp) if is_long else (iep <= tp):
            return "TARGET ZONE (Opening Beyond Target)"
    return None


def main():
    IST = ZoneInfo("Asia/Kolkata")
    now = datetime.now(IST)
    print(f"Running at: {now:%Y-%m-%d %H:%M} IST", flush=True)

    target = now.replace(hour=9, minute=7, second=0, microsecond=0)
    wait = (target - now).total_seconds()
    if 0 < wait <= 40 * 60:
        print(f"Waiting {int(wait)} seconds until 9:07 AM IST...", flush=True)
        time.sleep(wait)
        now = datetime.now(IST)
    if not (9 * 60 <= now.hour * 60 + now.minute <= 9 * 60 + 15):
        print("Note: Pre-open window is 9:00-9:15 AM IST; data might be empty or stale.", flush=True)

    zones = get_open_zones()
    if not zones:
        print("No open zones found.", flush=True)
        return
    pre = get_preopen()
    if not pre:
        print("Could not fetch NSE pre-open data (IP blocked or data not published yet).", flush=True)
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
        print(f"{sym} [{rec['time_frame']}] {rec['zone_type']} | Pre-Open: {iep} | {sig}", flush=True)

    if not rows:
        print("No pre-open signals matched; skipping sheet POST.", flush=True)
        return

    try:
        r = requests.post(HOOK, json={"secret_key": SKEY, "action": "preopen", "rows": rows}, timeout=60)
        r.raise_for_status()
        print(f"Sheet response: {r.text}", flush=True)
    except Exception as e:
        print(f"Sheet send error: {e}", flush=True)
    print(f"Done: Signals found in {len(rows)} zones", flush=True)


if __name__ == "__main__":
    main()
