"""Amazon Egypt renewed / resale deals -> Telegram channel bot.
Discovery: amazon.eg Resale store page and any extra pages in DISCOVERY_URLS (comma separated).
Every post is verified against the live amazon.eg product page for the ASIN: title, price, was-price
and condition come from that page. Only items whose page shows a condition (Renewed / Refurbished in the
title, or a "Used - <grade>" offer next to the price) and at least MIN_DISCOUNT_PCT off are posted.
Env: BOT_TOKEN, CHANNEL (@name or -100id; empty = refuse to post), MIN_DISCOUNT_PCT (default 20),
     MAX_PER_RUN (default 1), RESALE_PAGES (default 3), AFFILIATE_TAG (optional), DISCOVERY_URLS, DRY_RUN=1 (print only, no Telegram)
"""
import os, re, json, time, html, sqlite3, gzip, random, urllib.request, urllib.parse

TOKEN = os.environ.get("BOT_TOKEN", "")
CHANNEL = os.environ.get("CHANNEL", "").strip()
TAG = os.environ.get("AFFILIATE_TAG", "")
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "1"))
MIN_PCT = int(os.environ.get("MIN_DISCOUNT_PCT", "20"))
DRY = os.environ.get("DRY_RUN") == "1"
DB = os.environ.get("DB_PATH", "seen.db")
# Hard guard: this repo must never post to the old deals channel.
FORBIDDEN = {"@amzon_125"}
RESALE = "https://www.amazon.eg/-/en/b?ie=UTF8&node=27972173031"
DISCOVERY = [u.strip() for u in os.environ.get(
    "DISCOVERY_URLS", ",".join("https://www.amazon.eg/-/en/s?k=" + q for q in ["renewed"])).split(",") if u.strip()]
AMZ_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip",
}
db = sqlite3.connect(DB)
db.execute("create table if not exists seen(k text primary key, ts real)")
db.execute("create table if not exists pool(asin text primary key, url text, ts real)")

def get(url, headers=None):
    r = urllib.request.urlopen(urllib.request.Request(url, headers=headers or AMZ_UA), timeout=25)
    data = r.read()
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data

def get_retry(url, tries=3):
    for i in range(tries):
        try:
            return get(url)
        except Exception as e:
            print(f"  attempt {i+1}/{tries} failed: {e}")
            if i < tries - 1:
                time.sleep(15 * (i + 1) + random.randint(0, 10))
    return None

def asin_of(link):
    m = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", link or "")
    return m.group(1) if m else None

def link_for(asin):
    return f"https://www.amazon.eg/dp/{asin}" + (f"?tag={urllib.parse.quote(TAG)}" if TAG else "")

RESALE_SEARCH = "https://www.amazon.eg/-/en/s?i=warehouse-deals&srs=27972173031&s=popularity-rank&fs=true"
RESALE_PAGES = int(os.environ.get("RESALE_PAGES", "1"))
MAX_FETCH = int(os.environ.get("MAX_FETCH", "4"))
ok_pages = 0

def discover():
    """Returns [(asin, product_url)]. Resale listing pages give per-item links; opening the item through
    that link is what shows the used (Resale) offer on the product page."""
    global ok_pages
    seen, out = set(), []
    urls = [RESALE_SEARCH + (f"&page={n}" if n > 1 else "") for n in range(1, RESALE_PAGES + 1)] + DISCOVERY
    for u in urls:
        raw = get_retry(u)
        if raw is None:
            print("discovery error", u[:90]); continue
        page = raw.decode("utf8", "replace")
        ok_pages += 1
        n = 0
        for href in re.findall(r'href="(/[^"]*/dp/[A-Z0-9]{10}[^"]*)"', page):
            href = html.unescape(href)
            a = asin_of(href)
            if a and a not in seen:
                seen.add(a); n += 1
                out.append((a, "https://www.amazon.eg" + href if "warehouse-deals" in href or "srs=" in href else f"https://www.amazon.eg/dp/{a}?language=en_AE"))
        print(f"discovery {u[:80]}: {n} asins")
        time.sleep(2)
    random.shuffle(out)
    out.sort(key=lambda x: 0 if "srs=" in x[1] else 1)  # Resale listing items first
    return out

def num(s):
    return re.sub(r",", "", s)

LAST_PARENT = [None]

def norm_title(t):
    w = re.sub(r"[^a-z0-9\u0600-\u06ff ]+", " ", t.lower()).split()
    return " ".join(w[:8])

def dedupe_keys(asin, d):
    ks = [asin]
    if LAST_PARENT[0]: ks.append("p:" + LAST_PARENT[0])
    if d and d.get("title"): ks.append("t:" + norm_title(d["title"]))
    return ks

def already_seen(keys):
    return any(db.execute("select 1 from seen where k=?", (k,)).fetchone() for k in keys)

def mark_seen(keys):
    for k in keys:
        db.execute("insert or ignore into seen values(?,?)", (k, time.time()))
    db.commit()

def product(asin, url=None):
    LAST_PARENT[0] = None
    page = get(url or f"https://www.amazon.eg/dp/{asin}?language=en_AE").decode("utf8", "replace")
    pam = re.search(r'"parentAsin"\s*:\s*"(B[0-9A-Z]{9})"', page)
    LAST_PARENT[0] = pam.group(1) if pam else None
    tm = re.search(r'id="productTitle"[^>]*>(.*?)</span>', page, re.S)
    title = html.unescape(re.sub(r"\s+", " ", tm.group(1))).strip() if tm else ""
    pm = re.search(r'priceToPay.{0,900}?a-price-whole">([\d,]+)<.{0,120}?a-price-fraction">(\d+)<', page, re.S)
    now = float(num(pm.group(1)) + "." + pm.group(2)) if pm else None
    was = None
    wm = re.search(r'apex-basisprice-offscreen-label"[^>]*>([^<]+)<', page) or \
         re.search(r'a-text-price apex-basisprice-value.{0,300}?a-offscreen">(.{0,120}?)</span>', page, re.S)
    if wm:
        nums = re.findall(r"[\d,]+(?:\.\d+)?", re.sub(r"<[^>]+>", "", html.unescape(wm.group(1))))
        if nums:
            was = float(num(nums[0]))
    cond = None
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))
    um = re.search(r"Used\s*:\s*EGP\s*([\d,]+(?:\.\d+)?)", text)
    gm = re.search(r"Condition:\s*Used:\s*(Like New|Very Good|Good|Acceptable)", text)
    if re.search(r"\((Renewed|Refurbished)\)|\b(Renewed|Refurbished)\b", title, re.I):
        cond = "Renewed"
    elif um and gm and "Amazon Resale" in text:
        used = float(num(um.group(1)))
        cond = "Resale (" + gm.group(1) + ")"
        # The Resale-linked page features the used offer; the new price comes from the plain product page.
        time.sleep(3)
        plain = get(f"https://www.amazon.eg/dp/{asin}?language=en_AE").decode("utf8", "replace")
        pp = re.search(r'priceToPay.{0,900}?a-price-whole">([\d,]+)<.{0,120}?a-price-fraction">(\d+)<', plain, re.S)
        new = float(num(pp.group(1)) + "." + pp.group(2)) if pp else None
        if new and new > used and "Condition: Used" not in re.sub(r"<[^>]+>", " ", plain):
            now, was = used, new
        else:
            return {"title": title, "now": used, "was": None, "pct": 0, "cond": cond, "img": None}
    im = re.search(r'"hiRes":"(https://m\.media-amazon\.com[^"]+)"', page) or \
         re.search(r'"large":"(https://m\.media-amazon\.com[^"]+)"', page)
    img = im.group(1).replace("\\u0026", "&") if im else None
    if not title or now is None:
        return None
    pct = round((1 - now / was) * 100) if (was and was > now) else 0
    return {"title": title, "now": now, "was": was, "pct": pct, "cond": cond, "img": img}

def valid_image(url):
    try:
        data = get(url, AMZ_UA)
    except Exception as e:
        print("image fetch failed:", url[:100], e); return False
    return len(data) > 2000 and (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"
                                 or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))

def egp(x):
    return f"{x:,.2f}".rstrip("0").rstrip(".") if x % 1 else f"{x:,.0f}"

def caption(asin, d):
    lines = [f"♻️ <b>{html.escape(d['title'][:200])}</b>",
             f"🔎 الحالة: <b>{html.escape(d['cond'])}</b>",
             f"💰 الآن: <b>{egp(d['now'])} جنيه</b>  |  {'سعر الجديد' if d['cond'].startswith('Resale') else 'قبل'}: <s>{egp(d['was'])} جنيه</s>",
             f"🏷 خصم {d['pct']}%",
             f"🛒 <a href=\"{html.escape(link_for(asin))}\">اشتري من أمازون مصر</a>",
             "<i>تأكد من حالة المنتج والضمان في صفحة المنتج قبل الشراء. الكميات محدودة.</i>"]
    if TAG:
        lines.append("<i>الرابط يحتوي على رابط أفلييت.</i>")
    return "\n".join(lines)

def tg(method, **p):
    r = urllib.request.urlopen(f"https://api.telegram.org/bot{TOKEN}/{method}",
                               urllib.parse.urlencode(p).encode(), timeout=25)
    return json.load(r)

def post(asin, d):
    cap = caption(asin, d)
    if DRY:
        print("DRY would post:\n" + cap + "\n---"); return
    try:
        if d.get("img"):
            tg("sendPhoto", chat_id=CHANNEL, photo=d["img"], caption=cap, parse_mode="HTML"); return
    except Exception as e:
        print("photo failed, text fallback:", e)
    tg("sendMessage", chat_id=CHANNEL, text=cap, parse_mode="HTML")

import re,html,sys
def _txt(s): return re.sub(r"\s+"," ",html.unescape(re.sub(r"<[^>]+>"," ",re.sub(r"<(style|script)[^>]*>.*?</\1>"," ",s,flags=re.S))))
def parse_offers(p):
    out={"new":None,"used":None,"grade":None,"seller":None}
    m=re.search(r'id="newAccordionRow_0".{0,4000}?EGP\s*([\d,]+(?:\.\d+)?)',p,re.S)
    if m: out["new"]=float(m.group(1).replace(",",""))
    i=p.find('data-csa-c-slot-id="usedAccordionRow"')
    if i>=0:
        seg=p[i:i+14000]; t=_txt(seg)
        g=re.search(r"Used\s*[–-]\s*(Like New|Very Good|Good|Acceptable)",t)
        pr=re.search(r"EGP\s*([\d,]+(?:\.\d+)?)",t)
        if g: out["grade"]=g.group(1)
        if pr: out["used"]=float(pr.group(1).replace(",",""))
        s=re.search(r"Sold by:?\s*([A-Za-z.][^|]{1,30}?)(?: FREE| Returns| Fulfilled| Ships|$)",t)
        out["seller"]= "Amazon Resale" if "Amazon Resale" in t else (s.group(1) if s else None)
    return out

MAX_FETCH_Q = int(os.environ.get("MAX_FETCH", "8"))
QUEUE_CAP = 600

db.execute("create table if not exists queue(asin text primary key, added real, checked real)")

def q_add(asins):
    n = 0
    for a in asins:
        if db.execute("select 1 from seen where k=?", (a,)).fetchone(): continue
        cur = db.execute("insert or ignore into queue values(?,?,NULL)", (a, time.time()))
        n += cur.rowcount
    db.commit()
    db.execute("delete from queue where asin in (select asin from queue order by checked is null desc, added asc limit -1 offset ?)", (QUEUE_CAP,))
    db.commit()
    return n

def seed_queue():
    if db.execute("select 1 from seen where k='seeded-v1'").fetchone(): return
    try:
        a = [x.strip() for x in open("queue-seed.txt") if re.fullmatch(r"B[0-9A-Z]{9}", x.strip())]
    except OSError:
        a = []
    q_add(a)
    db.execute("insert or ignore into seen values('seeded-v1', ?)", (time.time(),)); db.commit()
    print(f"queue seeded with {len(a)} asins")

def product_aod(asin):
    """One product-page fetch with aod=1. Returns dict (title, now=used, was=new, pct, cond, img, related) or None if unreadable.
    The discount is the used offer against the page's own 'Buy New' price, never a list price."""
    page = get(f"https://www.amazon.eg/dp/{asin}?aod=1&language=en_AE").decode("utf8", "replace")
    if len(page) < 50000 or "productTitle" not in page:
        return None
    pam = re.search(r'"parentAsin"\s*:\s*"(B[0-9A-Z]{9})"', page)
    LAST_PARENT[0] = pam.group(1) if pam else None
    tm = re.search(r'id="productTitle"[^>]*>(.*?)</span>', page, re.S)
    title = html.unescape(re.sub(r"\s+", " ", tm.group(1))).strip() if tm else ""
    related = [a for a in dict.fromkeys(re.findall(r"/dp/(B[0-9A-Z]{9})", page)) if a != asin][:15]
    o = parse_offers(page)
    im = re.search(r'"hiRes":"(https://m\.media-amazon\.com[^"]+)"', page) or re.search(r'"large":"(https://m\.media-amazon\.com[^"]+)"', page)
    img = im.group(1).replace("\\u0026", "&") if im else None
    d = {"title": title, "now": o["used"], "was": o["new"], "pct": 0, "cond": None, "img": img, "related": related, "seller": o["seller"]}
    if o["used"] and o["new"] and o["grade"] and o["seller"] == "Amazon Resale" and o["new"] > o["used"]:
        d["cond"] = "Resale (" + o["grade"] + ")"
        d["pct"] = round((1 - o["used"] / o["new"]) * 100)
    return d

def run_once():
    target = os.environ.get("POST_ASIN", "").strip()
    if target:
        d = None
        for i in range(3):
            try: d = product_aod(target)
            except Exception as e: print(f"attempt {i+1}/3 failed: {e}")
            if d: break
            time.sleep(20 + 20 * i)
        if not d:
            print("ERROR: could not read the item live, not posting"); raise SystemExit(3)
        print({k: v for k, v in d.items() if k not in ("img", "related")})
        if not d["cond"] or d["pct"] < MIN_PCT:
            print("not posting: does not qualify"); return
        if already_seen(dedupe_keys(target, d)):
            print("not posting: same product already posted"); return
        if d.get("img") and not valid_image(d["img"]): d["img"] = None
        post(target, d)
        if not DRY: mark_seen(dedupe_keys(target, d)); open(".posted", "w").write(target)
        print("manual post done"); return
    seed_queue()
    rows = db.execute("select asin from queue order by checked is null desc, checked asc, added asc limit 60").fetchall()
    cand = [r[0] for r in rows if not db.execute("select 1 from seen where k=?", (r[0],)).fetchone()]
    # unchecked first, in random order so one bad item at the front cannot stall the queue
    random.shuffle(cand)
    if not cand:
        print("ERROR: queue is empty"); raise SystemExit(2)
    fetched = readable = n = bad_streak = 0
    for asin in cand:
        if n >= MAX_PER_RUN or fetched >= MAX_FETCH_Q: break
        fetched += 1
        try:
            d = product_aod(asin)
        except Exception as e:
            print("skip (page unreadable):", asin, e); bad_streak += 1
            if bad_streak >= 2: print("two unreadable pages in a row, stopping this run (blocked)"); break
            time.sleep(6); continue
        db.execute("update queue set checked=? where asin=?", (time.time(), asin)); db.commit()
        if d is None:
            print("skip (page not readable / blocked):", asin); bad_streak += 1
            if bad_streak >= 2: print("two unreadable pages in a row, stopping this run (blocked)"); break
            time.sleep(6); continue
        readable += 1; bad_streak = 0
        added = q_add(d.get("related") or [])
        print(f"{asin}: used={d['now']} new={d['was']} pct={d['pct']} cond={d['cond']} related_added={added}")
        time.sleep(6)
        if not d["cond"]:
            continue
        if d["pct"] < MIN_PCT:
            print(f"skip ({d['pct']}% < {MIN_PCT}%):", asin); continue
        keys = dedupe_keys(asin, d)
        if already_seen(keys):
            print("skip (same product already posted):", asin); continue
        if d.get("img") and not valid_image(d["img"]): d["img"] = None
        post(asin, d)
        if not DRY:
            mark_seen(keys); db.execute("delete from queue where asin=?", (asin,)); db.commit()
            open(".posted", "w").write(asin)
        n += 1
    print(f"fetched {fetched} product pages, readable {readable}, queue {db.execute('select count(*) from queue').fetchone()[0]}, posted/printed: {n}")
    if fetched and not readable:
        print("ERROR: no product page was readable (blocked?)"); raise SystemExit(2)

if __name__ == "__main__":
    assert DRY or CHANNEL, "CHANNEL not set yet: refusing to post"
    assert CHANNEL.lower() not in FORBIDDEN, "refusing: old channel"
    assert DRY or TOKEN, "BOT_TOKEN missing"
    run_once()
