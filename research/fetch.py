"""下载回测数据（币安公开数据仓库）：python3 fetch.py A|B|C|D  -> research/data/<段>/

每段：uni.json（每月按最近 90 天日成交额中位数排的名单）、k_币.json（4 小时 K 线 + 资金费率）、m_币.json（持仓量、散户多空比）。
A、B、C 见 README；D 是规则冻结期，2027-06 重跑一次就能和纸上账户对账。数据不进仓库。
"""
import calendar, csv, datetime as dt, io, json, os, re, sys, time, urllib.error, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
S3, DV, DAY = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision", "https://data.binance.vision/", 86_400_000
# first：K 线从哪个月开始（给均线预热）；start～end：名单的月份；metrics：持仓量、多空比从哪天开始有；keep：名单前几名要下载
PERIODS = {"C": dict(kind="spot", first="2017-08", start="2018-01", end="2020-10", metrics=None, keep=15),
           "A": dict(kind="futures/um", first="2020-01", start="2020-09", end="2023-10", metrics="2021-12-01", keep=15),
           "B": dict(kind="futures/um", first="2023-03", start="2023-10", end="2026-12", metrics="2023-08-28", keep=30),
           "D": dict(kind="futures/um", first="2026-03", start="2026-12", end="2027-06", metrics="2026-10-28", keep=30)}
# 稳定币、指数、代币化的黄金 / 原油 / 股票，以及用户要求剔除的波场。新出的股票代币要看一眼打印出来的名单再补
BAD = set("""USDC BUSD TUSD FDUSD USTC PAX USDS USDSB USDP SUSD DAI EUR GBP AUD TRY RUB NGN BKRW IDRT WBTC BTCST TRX PAXG XAUT XAU XAG XPT XPD BTCDOM DEFI BLUEBIRD FOOTBALL
BZ CL CRCL DRAM EWY INTC KORU MRVL MSTR MU NVDA QQQ SAMSUNG SKHY SKHYNIX SNDK SNXX SOXL SOXS SPCX TSLA AMD COIN HOOD GOOGL META AMZN AAPL TQQQ SQQQ SPY NATGAS COPPER PLTR MSFT ORCL TSM AVGO
ARM ASML NFLX BABA IWM EWJ EWT HYUNDAI SMH SP500 NAS100 WDC ANT OPENAI ANTHROPIC SMSN GLD SLV USO MUU LITE NBIS""".split())


def get(url):
    for i in range(4):
        try:
            return urllib.request.urlopen(url, timeout=30).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
        except Exception:
            pass
        time.sleep(1 + i)
    raise RuntimeError("下载失败 " + url)


def rows(path):
    b = get(DV + path)
    if not b:
        return None
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        return list(csv.reader(io.StringIO(z.read(z.namelist()[0]).decode())))


def months(a, b):
    y, m = map(int, a.split("-"))
    while f"{y}-{m:02d}" <= b:
        yield f"{y}-{m:02d}"
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)


def klines(kind, sym, bar, m):
    """一个月的 K 线；月文件还没出时改用日文件。"""
    r = rows(f"data/{kind}/monthly/klines/{sym}/{bar}/{sym}-{bar}-{m}.zip")
    if r is None and m >= (dt.date.today().replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m"):
        r = []
        for d in range(1, calendar.monthrange(*map(int, m.split("-")))[1] + 1):
            r += rows(f"data/{kind}/daily/klines/{sym}/{bar}/{sym}-{bar}-{m}-{d:02d}.zip") or []
    elif r and bar == "4h":                                # 月文件偶尔缺几天（22 个币的 2022-02-26～28、04-01～02 都没有），用日文件补
        have, first = {ms(x[0]) // DAY for x in r if x[0].isdigit()}, calendar.timegm(time.strptime(m, "%Y-%m")) // 86_400
        for d in range(calendar.monthrange(*map(int, m.split("-")))[1]):
            if first + d not in have:
                r += rows(f"data/{kind}/daily/klines/{sym}/{bar}/{sym}-{bar}-{m}-{d + 1:02d}.zip") or []
    return [x for x in r or [] if x[0].isdigit()]


def ms(x):
    return int(x) // 1000 if len(x) > 13 else int(x)      # 2025 年起现货文件用微秒


def main(p):
    c, out = PERIODS[p], os.path.join(HERE, "data", p)
    os.makedirs(out, exist_ok=True)
    kind, end = c["kind"], min(c["end"], dt.date.today().strftime("%Y-%m"))
    syms, mark = [], ""
    while True:
        x = get(f"{S3}?delimiter=/&prefix=data/{kind}/monthly/klines/" + (f"&marker={mark}" if mark else "")).decode()
        syms += re.findall(rf"<Prefix>data/{kind}/monthly/klines/([^<]+)/</Prefix>", x)
        n = re.search(r"<NextMarker>([^<]+)</NextMarker>", x)
        if not n:
            break
        mark = n[1]
    syms = [s for s in syms if re.fullmatch(r"[A-Z0-9]+USDT", s) and s[:-4] not in BAD and not re.search(r"(UP|DOWN|BULL|BEAR)USDT$", s)]
    with ThreadPoolExecutor(32) as ex:
        have = dict(zip(syms, ex.map(lambda s: set(re.findall(r"1d-(\d{4}-\d\d)\.zip</Key>", get(f"{S3}?prefix=data/{kind}/monthly/klines/{s}/1d/").decode())), syms)))
        pre = (dt.date.fromisoformat(c["start"] + "-01") - dt.timedelta(days=100)).strftime("%Y-%m")
        jobs = [(s, m) for s in syms if have[s] for m in list(months(pre, end))[:-1] if m in have[s] or m > max(have[s])]     # 名单只看月初以前，最后一个月不用下
        d1 = {}
        for (s, _), r in zip(jobs, ex.map(lambda a: klines(kind, a[0], "1d", a[1]), jobs)):
            d1.setdefault(s, []).extend((ms(x[0]), float(x[7])) for x in r)
        top = {}
        for m in months(c["start"], end):
            t, v = calendar.timegm(time.strptime(m, "%Y-%m")) * 1000, []
            for s, r in d1.items():
                q = sorted(y for x, y in r if t - 90 * DAY <= x < t)
                if len(q) >= (55 if m == "2023-10" else 75):          # 2023-10：当时下载的日线只从 8 月开始
                    v.append((q[len(q) // 2], s))
            top[m] = [s for _, s in sorted(v, reverse=True)[:60]]
            print(m, len(v), [s[:-4] for s in top[m][:15]], flush=True)
        need = sorted({s for m in top for s in top[m][:c["keep"]]})
        json.dump({"top": top, "need": need}, open(os.path.join(out, "uni.json"), "w"))
        for s in need:
            path = os.path.join(out, f"k_{s}.json")
            if os.path.exists(path):
                continue
            ks = [m for m in months(c["first"], end) if m in have[s] or m > max(have[s])]
            b = {ms(x[0]): [ms(x[0])] + [float(x[i]) for i in (1, 2, 3, 4, 7, 10)] for r in ex.map(lambda m: klines(kind, s, "4h", m), ks) for x in r}
            f = [] if kind == "spot" else sorted((int(x[0]), float(x[2])) for r in ex.map(lambda m: rows(f"data/{kind}/monthly/fundingRate/{s}/{s}-fundingRate-{m}.zip"), ks) for x in r or [] if x[0].isdigit())
            json.dump({"b": sorted(b.values()), "f": f}, open(path, "w"))
        for s in need if c["metrics"] else []:
            path, days = os.path.join(out, f"m_{s}.json"), set()
            if os.path.exists(path):
                continue
            for m, t in top.items():
                if s in t[:c["keep"]]:
                    a = dt.date.fromisoformat(m + "-01")
                    days |= {str(a + dt.timedelta(i)) for i in range(-33, 31)}
            lo = "2020-09-01" if p == "A" and s == "BTCUSDT" else c["metrics"]
            o = []
            for r in ex.map(lambda d: rows(f"data/{kind}/daily/metrics/{s}/{s}-metrics-{d}.zip"), sorted(d for d in days if lo <= d <= str(dt.date.today()))):
                if not r:
                    continue
                h = {x: i for i, x in enumerate(r[0])}
                num = lambda x, k: float(x[h[k]]) if x[h[k]] not in ("", "nan") else None
                o += [(calendar.timegm(time.strptime(x[h["create_time"]], "%Y-%m-%d %H:%M:%S")) * 1000, num(x, "sum_open_interest"), num(x, "count_long_short_ratio"))
                      for x in r[1:] if x[h["create_time"]][14:16] == "00" and int(x[h["create_time"]][11:13]) % 4 == 0]
            json.dump(sorted(o), open(path, "w"))
    print(p, "币", len(need), "完成")


if __name__ == "__main__":
    main(sys.argv[1])
