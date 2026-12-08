import os, io, time, pyotp, requests, numpy as np, pandas as pd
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

def flush_batch():
    global BATCH_ITEMS
    if not BATCH_ITEMS:
        return
    try:
        r = requests.post(HOOK, json={"secret_key": SKEY, "batch": BATCH_ITEMS}, timeout=45)
        print(f"Options Batch Response ({len(BATCH_ITEMS)} items): {r.text}", flush=True)
    except Exception as e:
        print(f"Sheet Send Error: {e}", flush=True)
    BATCH_ITEMS = list()

def queue_item(item):
    key = "|".join(str(item.get(k, "")) for k in ("time_frame", "option_name", "legin_date", "entry_price"))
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

def get_bulk_ltps(api, exch, token_list):
    ltps = dict()
    for i in range(0, len(token_list), 40):
        chunk = token_list[i:i+40]
        try:
            res = api.getMarketData("LTP", {exch: chunk})
            if res and res.get("status") and res.get("data"):
                for item in res["data"].get("fetched", list()):
                    ltps[str(item["symbolToken"])] = float(item["ltp"])
        except Exception as e:
            print(f"{exch} LTP fetch warning: {e}", flush=True)
        time.sleep(0.3)
    return ltps

def candles(api, exch, tok, iv, days):
    params = {
        "exchange": exch,
        "symboltoken": str(tok),
        "interval": iv,
        "fromdate": (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 09:00"),
        "todate": datetime.now().strftime("%Y-%m-%d %H:%M")
    }
    for _ in range(3):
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
        except Exception:
            time.sleep(2)
    return None

def resamp(df, rule, off=None):
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return (df.resample(rule, origin="start_day", offset=off).agg(agg) if off else df.resample(rule).agg(agg)).dropna().reset_index()

def calc_htf_trend(df_15m):
    if df_15m is None or len(df_15m) < 20:
        return "NEUTRAL (15m)"
    ema20 = df_15m["close"].ewm(span=20, adjust=False).mean().iloc[-1]
    last_c = df_15m["close"].iloc[-1]
    return "UP (15m)" if last_c > ema20 else "DOWN (15m)"

def body_cover_pct(o, c, cover_i, target_i):
    t_lo, t_hi = min(o[target_i], c[target_i]), max(o[target_i], c[target_i])
    c_lo, c_hi = min(o[cover_i], c[cover_i]), max(o[cover_i], c[cover_i])
    size = t_hi - t_lo
    return 0.0 if size <= 0 else max(0.0, min(t_hi, c_hi) - max(t_lo, c_lo)) / size

def wick_ok(o, h, l, c, i):
    eps = 1e-9
    if c[i] > o[i]: return (h[i] - c[i]) > eps
    if c[i] < o[i]: return (c[i] - l[i]) > eps
    return (h[i] - c[i]) > eps and (c[i] - l[i]) > eps

  var rowsToDelete = new Array();

  for (var r = 0; r < data.length; r++) {
    var row = data[r];
    var tf = String(row[cTf]).trim();
    var optSym = String(row[cSym]).trim();
    var leginDt = fmtDT(row[cDate]);
    var pattern = String(row[cPat]).trim();
    var entry = Number(row[cEntry]);
    var sl = Number(row[cSl]);
    var tp = Number(row[cTp]);

    var info = tokenMap[optSym];
    var tk = info ? ((typeof info === "object") ? info.token : String(info)) : null;
    var exch = info && typeof info === "object" ? info.exch : (/^(CRUDEOIL|NATURALGAS|GOLD|SILVER|COPPER|ZINC)\d/.test(optSym) ? "MCX" : "NFO");
    var cmp = (tk && livePrices[tk]) ? livePrices[tk] : Number(row[cCmp]);

    if (tk && livePrices[tk]) {
      sh.getRange(r + 2, 12).setValue(cmp);
    }

    if (!optSym || !entry || !cmp || isNaN(cmp) || cmp <= 0) continue;

    var alertKey = optSym + "_" + tf + "_" + leginDt + "_" + entry.toFixed(2);
    var isLong = tp > entry;
    var crossedThroughSl = isLong ? (cmp <= sl) : (cmp >= sl);
    var touchedEntry = isLong ? (cmp <= entry) : (cmp >= entry);

    if (!sentAlerts[alertKey]) {
      if (crossedThroughSl || touchedEntry) {
        sentAlerts[alertKey] = {
          msgId: null,
          entered: touchedEntry,
          closedSent: true
        };
        updatedSent = true;
        rowsToDelete.push(r + 2);
        continue;
      }
    }

    if (!alertsEnabled) continue;
    if (exch === "NFO" && (hhmm < 915 || hhmm > 1530)) continue;

    if (sentAlerts[alertKey] && !sentAlerts[alertKey].closedSent) {
      var state = sentAlerts[alertKey];
      var msgId = state.msgId;

      if (!state.entered) {
        if (touchedEntry) {
          state.entered = true;
          updatedSent = true;
        } else if (isLong ? (cmp >= tp) : (cmp <= tp)) {
          state.closedSent = true;
          updatedSent = true;
          rowsToDelete.push(r + 2);
          continue;
        } else {
          continue;
        }
      }

      var slHit = crossedThroughSl;
      var tpHit = isLong ? (cmp >= tp) : (cmp <= tp);

      if (slHit) {
        state.closedSent = true;
        updatedSent = true;
        rowsToDelete.push(r + 2);
        continue;
      }

      if (tpHit) {
        var replyMsg = "🎯 *TP HIT*\n🕒 *Time:* `" + getCurrentIST() + " IST`";
        if (msgId && sendTelegramMessage_(replyMsg, msgId)) {
          state.closedSent = true;
          updatedSent = true;
          rowsToDelete.push(r + 2);
        }
        continue;
      }
      continue;
    }

    var optAlertBand = Math.max(0.005 * entry, 0.25);
    var approachingFromOutside = isLong ? (cmp > entry) : (cmp < entry);
    if (approachingFromOutside && Math.abs(cmp - entry) <= optAlertBand && !sentAlerts[alertKey]) {
      var headerTitle = (exch === "MCX") ? "🛢️ *MCX Option Entry Alert*" : "⚡ *Option Entry Alert*";
      var dateLine = leginDt ? ("\n\n📅 *Leg-In Date:* `" + leginDt + "`") : "";
      var msg = headerTitle + "\n\n" +
                "📈 *Option:* `" + optSym + "`\n\n" +
                "📊 *Zone:* " + pattern + " (" + tf + ")" +
                dateLine + "\n\n" +
                "🔵 *Entry:* `" + entry.toFixed(2) + "`\n\n" +
                "🛑 *SL:* `" + sl.toFixed(2) + "`\n\n" +
                "🎯 *TP:* `" + tp.toFixed(2) + "`\n\n" +
                TG_DISCLAIMER.trim();

      var sentMsgId = sendTelegramMessage_(msg, null);
      if (sentMsgId) {
        sentAlerts[alertKey] = {
          msgId: sentMsgId,
          entered: false,
          closedSent: false
        };
        updatedSent = true;
      }
    }
  }

  for (var d = rowsToDelete.length - 1; d >= 0; d--) {
    sh.deleteRow(rowsToDelete[d]);
  }


def main():
    api = login()
    df_all = load_instruments()
    n100 = get_n100()
    today_norm = pd.Timestamp.now().normalize()

    eq_df = df_all[(df_all["exch_seg"] == "NSE") & (df_all["symbol"].str.endswith("-EQ"))].copy()
    eq_df["clean"] = eq_df["symbol"].str.replace("-EQ", "", regex=False)
    eq_df = eq_df[eq_df["clean"].isin(n100)]
    eq_map = dict(zip(eq_df["clean"], eq_df["token"]))

    all_spot_tokens = [v["token"] for v in INDICES.values()] + list(eq_map.values())
    spot_ltps = get_bulk_ltps(api, "NSE", all_spot_tokens)

    nfo = df_all[(df_all["exch_seg"] == "NFO") & (df_all["instrumenttype"].isin(["OPTIDX", "OPTSTK"]))].copy()
    nfo["exp_dt"] = pd.to_datetime(nfo["expiry"], format="%d%b%Y", errors="coerce")
    nfo = nfo[nfo["exp_dt"] >= today_norm]
    nfo["strike_val"] = pd.to_numeric(nfo["strike"], errors="coerce") / 100.0

    targets = list() # (option_symbol, token, exchange, category)

    # 1. Index ATM +-1 Strike (Nearest Expiry)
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

    # 2. Nifty 100 Stock ATM Options (Nearest Expiry)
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

    # 3. MCX Commodity ATM Options (CRUDEOIL, NATURALGAS, GOLD, SILVER, COPPER, ZINC)
    mcx_all = df_all[df_all["exch_seg"] == "MCX"].copy()
    mcx_all["exp_dt"] = pd.to_datetime(mcx_all["expiry"], format="%d%b%Y", errors="coerce")
    mcx_all = mcx_all[mcx_all["exp_dt"] >= today_norm]

    mcx_futs = mcx_all[(mcx_all["instrumenttype"] == "FUTCOM") & (mcx_all["name"].isin(MCX_COMMODITIES))]
    fut_tokens = dict()
    for cname in MCX_COMMODITIES:
        fsub = mcx_futs[mcx_futs["name"] == cname].sort_values("exp_dt")
        if not fsub.empty:
            fut_tokens[cname] = str(fsub["token"].iloc[0])

    mcx_spot_ltps = get_bulk_ltps(api, "MCX", list(fut_tokens.values()))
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
        # Pick closest ATM strike + 1 strike above/below for liquid commodities
        sorted_strikes = sorted(avail_strikes, key=lambda x: abs(x - spot))
        picked_strikes = sorted_strikes[:2]
        picked = osub[osub["strike_val"].isin(picked_strikes)]
        for _, r in picked.iterrows():
            targets.append((r["symbol"], r["token"], "MCX", "COMMODITY"))

    print(f"Scanning {len(targets)} Option contracts (Index + Nifty 100 + MCX) across 5 timeframes...", flush=True)

    for i, (opt_sym, tok, exch, asset_cat) in enumerate(targets, 1):
        offset_str = "9h00min" if exch == "MCX" else "9h15min"
        d1 = candles(api, exch, tok, "ONE_MINUTE", 12)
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
        time.sleep(0.25)
        if i % 25 == 0:
            print(f"Scanned {i}/{len(targets)} options...", flush=True)


    flush_batch()
    print("OPTIONS + MCX SCAN COMPLETED!", flush=True)

if __name__ == "__main__":
    main()
