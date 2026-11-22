import os
import io
import time
import pyotp
import requests
import pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from SmartApi import SmartConnect

# ================= GitHub Secrets से सुरक्षित डिटेल्स =================
API_KEY = (os.environ.get("ANGEL_API_KEY") or "").strip()
CLIENT_ID = (os.environ.get("ANGEL_CLIENT_ID") or "").strip()
MPIN = (os.environ.get("ANGEL_MPIN") or "").strip()
TOTP_SECRET = (os.environ.get("ANGEL_TOTP_SECRET") or "").replace(" ", "").strip()

GOOGLE_SHEET_WEBHOOK = (os.environ.get("SHEET_WEBHOOK") or "").strip()
SECRET_KEY = (os.environ.get("SHEET_SECRET_KEY") or "").strip()
SCREENER_URL = (os.environ.get("SCREENER_URL") or "").strip()

TELEGRAM_BOT_TOKEN = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
# =====================================================================

def send_telegram_alert(message):
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        try:
            requests.post(
                f"https://telegram.org{TELEGRAM_BOT_TOKEN}/sendMessage",
                json={"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "Markdown"},
                timeout=5
            )
        except Exception:
            pass

def login_angel():
    if not all([API_KEY, CLIENT_ID, MPIN, TOTP_SECRET]):
        raise Exception("Missing Angel One Secrets! Please check GitHub Settings > Secrets.")
    obj = SmartConnect(api_key=API_KEY)
    totp = pyotp.TOTP(TOTP_SECRET).now()
    data = obj.generateSession(CLIENT_ID, MPIN, totp)
    if data.get('status'):
        print("Angel One Login Successful!")
        return obj
    raise Exception(f"Angel Login Failed: {data}")

def get_angel_scrip_map():
    scrip_url = "https://angelbroking.com"
    scrip_df = pd.DataFrame(requests.get(scrip_url, timeout=30).json())
    eq_df = scrip_df[(scrip_df['exch_seg'] == 'NSE') & (scrip_df['symbol'].str.endswith('-EQ'))].copy()
    eq_df['clean_symbol'] = eq_df['symbol'].str.replace('-EQ', '', regex=False)
    return dict(zip(eq_df['clean_symbol'], eq_df['token']))

def get_nifty500_symbols():
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'text/csv,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
    }
    urls = [
        "https://niftyindices.com",
        "https://nseindia.com"
    ]
    for url in urls:
        try:
            res = requests.get(url, headers=headers, timeout=15)
            if res.status_code == 200 and 'Symbol' in res.text:
                n500_df = pd.read_csv(io.StringIO(res.text))
                syms = set(n500_df['Symbol'].str.strip().tolist())
                print(f"Loaded {len(syms)} Nifty 500 stocks.")
                return syms
        except Exception as e:
            print(f"Warning fetching {url}: {e}")
    raise Exception("Could not download Nifty 500 list from NSE.")

def get_screener_symbols(screen_url):
    if not screen_url:
        return set()
    headers = {'User-Agent': 'Mozilla/5.0'}
    symbols = set()
    page = 1
    while True:
        sep = '&' if '?' in screen_url else '?'
        res = requests.get(f"{screen_url}{sep}page={page}", headers=headers, timeout=15)
        soup = BeautifulSoup(res.text, 'html.parser')
        table = soup.find('table', class_='data-table')
        if not table:
            break
        rows = table.find_all('tr')[1:]
        if not rows:
            break
        for row in rows:
            link = row.find('a')
            if link and '/company/' in link['href']:
                parts = [p for p in link['href'].split('/') if p]
                if len(parts) >= 2:
                    symbols.add(parts[1].strip())
        page += 1
    print(f"Screener.in Stocks Found ({len(symbols)}): {list(symbols)}")
    return symbols

def fetch_angel_candles(smart_api, token, interval, days_back):
    to_date = datetime.now().strftime("%Y-%m-%d %H:%M")
    from_date = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%d 09:15")
    params = {
        "exchange": "NSE",
        "symboltoken": str(token),
        "interval": interval,
        "fromdate": from_date,
        "todate": to_date
    }
    res = smart_api.getCandleData(params)
    if not res.get('status') or not res.get('data'):
        return None
    df = pd.DataFrame(res['data'], columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'])
    return df.set_index('timestamp')

def resample_ohlcv(df, rule, offset=None):
    agg_dict = {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'}
    if offset:
        return df.resample(rule, origin='start_day', offset=offset).agg(agg_dict).dropna().reset_index()
    return df.resample(rule).agg(agg_dict).dropna().reset_index()

def add_indicators(df):
    df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
    df['vol_sma20'] = df['volume'].rolling(20).mean()
    prev_close = df['close'].shift(1)
    df['tr'] = pd.concat([
        df['high'] - df['low'],
        (df['high'] - prev_close).abs(),
        (df['low'] - prev_close).abs()
    ], axis=1).max(axis=1)
    df['atr'] = df['tr'].ewm(alpha=1/14, adjust=False).mean()
    df['body'] = (df['close'] - df['open']).abs()
    return df

# ================= TASK 1: 2-1-3 Zone Evaluation =================
def evaluate_213_zone(df, symbol, tf_label, send_to_investing=False):
    if df is None or len(df) < 25:
        return
    df = add_indicators(df.copy())
    c1, c2, c3 = df.iloc[-4], df.iloc[-3], df.iloc[-2]

    cond_213 = (
        (c1['body'] >= 2 * c2['body']) and (c1['volume'] >= 2 * c2['volume']) and (c2['body'] > 0) and
        (c3['body'] > c1['body']) and (c3['body'] > c2['body']) and
        (c3['volume'] > c1['volume']) and (c3['volume'] > c2['volume'])
    )
    cond_atr = (c1['tr'] > c1['atr']) and (c3['tr'] > c3['atr']) and (c2['atr'] > c2['tr'])

    if not (cond_213 and cond_atr):
        return

    dir_in = "Rally" if c1['close'] > c1['open'] else "Drop"
    zone_type, entry_price = None, 0.0

    if (c3['close'] > c3['open']) and (c2['low'] > c2['ema20']):
        zone_type = f"{dir_in} Boring Rally (DEMAND)"
        entry_price = round(float(c2['high']), 2)
    elif (c3['close'] < c3['open']) and (c2['high'] < c2['ema20']):
        zone_type = f"{dir_in} Boring Drop (SUPPLY)"
        entry_price = round(float(c2['low']), 2)

    if zone_type:
        boring_color = "GREEN" if c2['close'] >= c2['open'] else "RED"
        legin_str = c1['timestamp'].strftime("%Y-%m-%d %H:%M")

        if not send_to_investing:
            payload = {
                "secret_key": SECRET_KEY,
                "zone_id": f"{symbol}-{int(entry_price)}-{tf_label}",
                "stock": symbol,
                "legin_date": legin_str,
                "zone_type": zone_type,
                "time_frame": tf_label,
                "entry_price": entry_price,
                "boring_color": boring_color
            }
            res = requests.post(GOOGLE_SHEET_WEBHOOK, json=payload, timeout=15)
            if res.text == "Success":
                send_telegram_alert(f"*{tf_label} Zone:* {symbol}\n{zone_type}\nEntry: Rs.{entry_price}")

        if send_to_investing and "DEMAND" in zone_type:
            inv_payload = {
                "secret_key": SECRET_KEY,
                "time_frame": "Investing",
                "stock": symbol,
                "legin_date": c1['timestamp'].strftime("%Y-%m-%d"),
                "zone_type": f"{tf_label} Demand Zone ({dir_in}-Base-Rally)",
                "entry_price": entry_price,
                "boring_color": boring_color
            }
            res_inv = requests.post(GOOGLE_SHEET_WEBHOOK, json=inv_payload, timeout=15)
            if res_inv.text == "Success":
                send_telegram_alert(f"*INVESTING DEMAND ZONE:* {symbol}\n{tf_label} Demand @ Rs.{entry_price}")

# ================= TASK 2: Investing Breakout & VCP Scanner =================
def evaluate_investing_breakouts(df_1d, symbol):
    if df_1d is None or len(df_1d) < 252:
        return
    df = add_indicators(df_1d.reset_index().copy())
    last_closed = df.iloc[-2]
    prev_252 = df.iloc[-253:-2]

    high_52w = prev_252['high'].max()
    date_str = last_closed['timestamp'].strftime("%Y-%m-%d")
    candle_color = "GREEN" if last_closed['close'] >= last_closed['open'] else "RED"

    if (last_closed['close'] > high_52w) and (last_closed['volume'] > 1.5 * last_closed['vol_sma20']) and (candle_color == "GREEN"):
        entry_p = round(float(last_closed['close']), 2)
        payload = {
            "secret_key": SECRET_KEY,
            "time_frame": "Investing",
            "stock": symbol,
            "legin_date": date_str,
            "zone_type": "52-Week High Volume Breakout",
            "entry_price": entry_p,
            "boring_color": candle_color
        }
        res = requests.post(GOOGLE_SHEET_WEBHOOK, json=payload, timeout=15)
        if res.text == "Success":
            send_telegram_alert(f"*INVESTING 52W HIGH BREAKOUT:* {symbol}\nBreakout Level: Rs.{entry_p}")

    recent_20_high = df.iloc[-22:-2]['high'].max()
    atr_contracting = (df.iloc[-3]['atr'] < df.iloc[-4]['atr'] < df.iloc[-5]['atr'])
    if atr_contracting and (last_closed['close'] > recent_20_high) and (last_closed['volume'] > 1.3 * last_closed['vol_sma20']):
        entry_p = round(float(last_closed['close']), 2)
        payload = {
            "secret_key": SECRET_KEY,
            "time_frame": "Investing",
            "stock": symbol,
            "legin_date": date_str,
            "zone_type": "VCP Tight Range Breakout",
            "entry_price": entry_p,
            "boring_color": candle_color
        }
