#!/usr/bin/env python3
"""Conan Airdrop Hunter - a personal agent on a Fly.io Sprite.

Scans free quest/airdrop leads, risk-scores trending meme tokens with live
Dexscreener pair data (liquidity, volume, pair age, price change, buy/sell
txns), keeps a hunt history, and stores the log through the Sprites GitHub
connector gateway (no token ever lives on the Sprite).
"""
import base64, hashlib, html, json, os, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(os.environ.get("PORT", "8080"))
GATEWAY = os.environ.get("SPRITES_GATEWAY", "http://sprite.internal/v1/gateway")
DATA = os.path.join(os.path.dirname(__file__), "hunt-log.json")
HISTORY = os.path.join(os.path.dirname(__file__), "hunt-history.json")

CURATED = [
    {"name": "Zentra Finance quests", "slug": "zentra", "url": "https://app.zentraone.xyz/quests",
     "kind": "quest XP", "cost": "free", "note": "Season 1 XP converts to $ZNT at season end (rate not final). Beta wallet, no deposit."},
    {"name": "Polyester testnet", "slug": "polyester", "url": "https://testnet.polyester.com",
     "kind": "testnet trading", "cost": "free", "note": "Paper assets only, daily claim. No token/airdrop officially announced."},
    {"name": "Bullgem mining", "slug": "bullgem", "url": "https://gem.bullshot.io/",
     "kind": "free mining game", "cost": "free", "note": "GEMS/XP mining, conversion unconfirmed. Never deposit."},
    {"name": "Wide Worlds campaigns", "slug": "wideworlds", "url": "https://wideworlds.com",
     "kind": "creator campaign", "cost": "free", "note": "Post official clips, paid by views. Review ~48h."},
    {"name": "RollerCoin free events", "slug": "rollercoin", "url": "https://rollercoin.com",
     "kind": "free game event", "cost": "free", "note": "Daily bonus + free mini-games only."},
]

# Official project banners+logos (from each project's own website og:image /
# favicon / brand assets), embedded and served by this app at /img/<file>
# so cards never hotlink a CDN that can die. X-profile style: wide cover
# banner with the official logo overlapping its bottom-left corner.
ASSETS = {
    "bullgem-banner.webp": (
        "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"
        "0ZqDhbv/HeCR1/qMKc8YqWgAl8czqCWxi/tjC8m/fgrBKjtN2MozPt201kWXnCTdaxQrJV3XMe/hzlaJX+ct8Yi7pTVfS/fC5uzF"
        "KEqFHLlj7G4u8LY5f4KRJEyiyUeDhFN/Y4tI2PcP9YBb+bM/X5HyMfOcUakIsC7Ld7KJwm1lDn2kZ60JXWg+81PDGTizF+RagqWJ"
        "BrBtuu9nVXOrCf6bb080Gvh5CQYquz6gXSZT2aMFQNTYBS6EjIoH3Ubvo5ZekA+4stdKnbJ2vPh6hKjw3WOOa0pydP2uxuMPAt8T"
        "if0z/TcPgZjU+rgkk7mKHdDj9CXhX1YwGyZ+dwNVagwx8M6I4IN/tdCiePSTK3QiFONWEV3SWu+2ksvLiJ8gVH8l71oMGA5ppB+/"
        "PKvEdVwb1rTFg9dtwMiJqXUIAbSNxVHM2pvXpLonZC82nzYHp69MESW1pp0G+D9VZfp6O2s92sSrcHBuj9K2caxfZ0bqQ+lRCPU1"
        "kiFpkdHWqZUj15qiB5OJZ7zA+Oq1DXkEY6xCyMaWxZsXRqqtECotnjyESrlAH/A+x8vsZqeE+tAI7NViDCoBNVDv/LMS3eYLLQdc"
        "kldiYKQAphLVoU9yz9BrELZrEhsy7/E3qd3wszlEzVGrq0LVWqPrkh9chvAz8JUdW3+dBlOnGYaeUJrUo/FKqcdIc4ok8Cj1InLe"
        "RyqmrSVNTcy2G7ARaZnO5qx0tA8SgYgADR9Vs0Ll/8mZYeBEeHk3Yc8bM0uAh3DmEvRHPKfGrVrUnAR1X5JkzHa9RhOblR+X0RM3"
        "E4hjeADBNN+JCKnKIUzkOK20wcn4QlC4KcTnYUGj4XbAcDy6CuR8leXkxMMIazD8+rkwN6/1Iec/UdDKqhsdqtrR+vz0uyNc7hZB"
        "vCHzd/TZshnjgRbJLx0JXmittZglphnUtWYNNPmx04VKquCpdrdlDzD3RHPcGm0zwCcSoPAyS3slX/TV02TWupxQ+B1vFH08OGti"
        "zERXX1l8zECzEE5IyerS3W2bTtqapS7kJfBBZF5uBK2qtH19l85EWty15BqBWOMCMe6s4muuWaqUff9Pmwg9hL9HOFWD+/Kuh5CS"
        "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"
    ),
    "bullgem-logo-v2.webp": (
        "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"
    ),
    "polyester-banner.webp": (
        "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"
    ),
    "polyester-logo.webp": (
        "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"
        "GzqSJ5AAWrbeiZIlNNtuPtUAvZia14qFiwAAAA=="
    ),
    "rollercoin-banner.webp": (
        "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"
        "5esjxkuN4xw6eEeicX571tcAEe+/ifDrqSAAAA=="
    ),
    "rollercoin-logo.webp": (
        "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"
    ),
    "wideworlds-banner.webp": (
        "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"
    ),
    "wideworlds-logo.webp": (
        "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"
        "AAA="
    ),
    "zentra-banner.webp": (
        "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"
        "v5tEdXtZuag55JsEGyqX82j4XgMMpvHoAAAAAA=="
    ),
    "zentra-logo.webp": (
        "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"
    ),
}

# Cache-busting: every /img/ URL carries a content hash, so a replaced
# banner/logo is a brand-new URL and phone browsers can never serve a
# stale cached image under the same name again.
ASSET_V = hashlib.sha256(
    "".join(sorted(ASSETS.values())).encode()).hexdigest()[:10]
LOGO_FILE = {"bullgem": "bullgem-logo-v2.webp"}  # renamed 2026-12-30: old gem logo stuck in phone cache

def fetch_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": "conan-airdrop-hunter/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def risk_score(pair):
    """0-100 safety score for a meme pair. Higher = less dangerous."""
    liq = (pair.get("liquidity") or {}).get("usd") or 0
    vol = (pair.get("volume") or {}).get("h24") or 0
    chg = (pair.get("priceChange") or {}).get("h24") or 0
    tx = (pair.get("txns") or {}).get("h24") or {}
    buys, sells = tx.get("buys") or 0, tx.get("sells") or 0
    created = pair.get("pairCreatedAt") or 0
    age_h = max(0.0, (time.time() * 1000 - created) / 3.6e6) if created else 0
    score, flags = 50, []
    if liq < 5000: score -= 35; flags.append("liquidity under $5k — one sell can nuke it")
    elif liq < 25000: score -= 20; flags.append("thin liquidity (<$25k)")
    elif liq < 100000: score -= 5
    else: score += 15
    if vol < 10000: score -= 10; flags.append("low 24h volume")
    elif vol > 500000: score += 10
    if age_h < 1: score -= 20; flags.append("pair under 1h old")
    elif age_h < 24: score -= 8; flags.append("pair under 24h old")
    elif age_h > 24 * 30: score += 10
    if chg > 300: score -= 15; flags.append(f"already +{chg:.0f}% in 24h — chasing")
    elif chg < -50: score -= 10; flags.append(f"down {chg:.0f}% in 24h")
    total = buys + sells
    if total and sells / total > 0.65: score -= 12; flags.append("sellers dominating txns")
    score = max(0, min(100, score))
    label = "EXTREME RISK" if score < 25 else "HIGH RISK" if score < 45 else "RISKY" if score < 65 else "WATCH"
    return score, label, flags, {"liquidity_usd": round(liq), "volume_h24": round(vol),
            "price_change_h24": chg, "buys_h24": buys, "sells_h24": sells,
            "pair_age_hours": round(age_h, 1)}

def scan():
    leads = [dict(x, source="curated", score=80, risk="FREE") for x in CURATED]
    try:
        boosts = fetch_json("https://api.dexscreener.com/token-boosts/top/v1")[:8]
        addrs = ",".join(b["tokenAddress"] for b in boosts if b.get("tokenAddress"))
        pairs = {}
        try:
            for p in fetch_json(f"https://api.dexscreener.com/latest/dex/tokens/{addrs}").get("pairs") or []:
                a = (p.get("baseToken") or {}).get("address", "")
                liq = (p.get("liquidity") or {}).get("usd") or 0
                if a not in pairs or liq > ((pairs[a].get("liquidity") or {}).get("usd") or 0):
                    pairs[a] = p
        except Exception:
            pass
        for b in boosts:
            addr = b.get("tokenAddress", "")
            p = pairs.get(addr)
            info = (p.get("info") or {}) if p else {}
            lead = {"name": f"{(p.get('baseToken') or {}).get('symbol') if p else addr[:8]} ({b.get('chainId')})",
                    "url": b.get("url", ""), "kind": "meme watch", "cost": "paid/risky",
                    "note": (b.get("description") or "")[:140], "source": "dexscreener boosts",
                    "banner_img": info.get("header") or b.get("header") or info.get("openGraph") or b.get("openGraph") or info.get("imageUrl") or "",
                    "logo_img": info.get("imageUrl") or ""}
            if p:
                lead["score"], lead["risk"], lead["flags"], lead["metrics"] = risk_score(p)
                lead["name"] = f"${(p.get('baseToken') or {}).get('symbol','?')} — {(p.get('baseToken') or {}).get('name','')} ({b.get('chainId')})"
            else:
                lead.update(score=10, risk="EXTREME RISK", flags=["no live pair data found"], metrics={})
            leads.append(lead)
    except Exception as e:
        leads.append({"name": "Dexscreener scan failed", "url": "", "kind": "error", "cost": "-",
                      "note": str(e)[:120], "source": "dexscreener", "score": 0, "risk": "ERROR"})
    leads.sort(key=lambda x: -x["score"])
    return {"scanned_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "leads": leads}

def connector_status():
    try:
        d = fetch_json(f"{GATEWAY}/list", timeout=8)
    except Exception as e:
        return {"connected": [], "error": str(e)[:160]}
    return {"connected": d.get("connections") or d.get("connected") or [], "raw_keys": list(d.keys())}

def github_base():
    st = connector_status()
    for c in st.get("connected", []):
        if isinstance(c, dict) and c.get("provider") == "github":
            return c.get("gateway_base_url"), st
    return None, st

def gh_put(base, login, repo, path, obj, message):
    payload = {"message": message,
               "content": base64.b64encode(json.dumps(obj, indent=2).encode()).decode()}
    try:
        cur = fetch_json(f"{base}/repos/{login}/{repo}/contents/{path}")
        if cur.get("sha"):
            payload["sha"] = cur["sha"]
    except Exception:
        pass
    req = urllib.request.Request(f"{base}/repos/{login}/{repo}/contents/{path}",
        data=json.dumps(payload).encode(), method="PUT",
        headers={"Content-Type": "application/json", "User-Agent": "conan-airdrop-hunter"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status

def load_history(base, login):
    """Previous hunt log from the GitHub repo via connector (or local file)."""
    if base:
        try:
            cur = fetch_json(f"{base}/repos/{login}/conan-airdrop-hunter-log/contents/hunt-history.json")
            return json.loads(base64.b64decode(cur["content"]).decode())
        except Exception:
            pass
    try:
        with open(HISTORY) as f:
            return json.load(f)
    except Exception:
        return []

def save_log(report):
    base, st = github_base()
    summary = {"scanned_at": report["scanned_at"],
               "leads": [{"name": l["name"], "score": l["score"], "risk": l.get("risk")} for l in report["leads"]]}
    if base:
        try:
            login = fetch_json(f"{base}/user")["login"]
            history = load_history(base, login)
            prev = history[-1] if history else None
            if not history or history[-1]["scanned_at"] != report["scanned_at"]:
                history = (history + [summary])[-20:]
            status = gh_put(base, login, "conan-airdrop-hunter-log", "hunt-log.json",
                            report, f"hunt log {report['scanned_at']}")
            gh_put(base, login, "conan-airdrop-hunter-log", "hunt-history.json",
                   history, f"hunt history {report['scanned_at']}")
            return {"stored": "github-connector", "status": status, "user": login}, history, prev
        except Exception as e:
            return {"stored": "local-fallback", "connector_error": str(e)[:200]}, [], None
    with open(DATA, "w") as f:
        json.dump(report, f, indent=2)
    return {"stored": "local (connector not granted yet)"}, [], None

def diff_leads(prev, report):
    if not prev:
        return []
    old = {l["name"]: l["score"] for l in prev["leads"]}
    out = []
    for l in report["leads"]:
        if l["name"] not in old:
            out.append(f"NEW lead: {l['name']} (score {l['score']})")
        elif old[l["name"]] != l["score"]:
            out.append(f"{l['name']}: score {old[l['name']]} → {l['score']}")
    for name in old:
        if name not in {l["name"] for l in report["leads"]}:
            out.append(f"GONE: {name}")
    return out

def money(n):
    return f"${n/1e6:.2f}M" if n >= 1e6 else f"${n/1e3:.1f}k" if n >= 1e3 else f"${n:.0f}"

def cat_of(l):
    if "testnet" in l.get("kind",""): return "testnets"
    if l.get("risk") == "FREE": return "confirmed"
    if (l.get("metrics") or {}).get("volume_h24",0) > 100000: return "hot"
    return "potential"

BANNERS = {
    "Zentra": ("🏦", "ZENTRA", "Season 1 · Quest XP", "#0f766e", "#134e4a", "#5eead4"),
    "Polyester": ("📈", "POLYESTER", "Testnet · Paper Trading", "#1d4ed8", "#172554", "#7dd3fc"),
    "Bullgem": ("💎", "BULLGEM", "Free Mining · GEMS", "#7c3aed", "#3b0764", "#f0abfc"),
    "Wide Worlds": ("🎬", "WIDE WORLDS", "Creator Campaigns", "#c2410c", "#431407", "#fdba74"),
    "RollerCoin": ("🪙", "ROLLERCOIN", "Free Events · Mini Games", "#b45309", "#451a03", "#fcd34d"),
}
TOKEN_PALETTES = [
    ("#7c2d12", "#431407", "#fdba74"), ("#831843", "#500724", "#f9a8d4"),
    ("#365314", "#1a2e05", "#bef264"), ("#164e63", "#083344", "#67e8f9"),
    ("#4c1d95", "#2e1065", "#c4b5fd"), ("#7f1d1d", "#450a0a", "#fca5a5"),
    ("#713f12", "#422006", "#fde68a"), ("#134e4a", "#042f2e", "#5eead4"),
]

def profile(l):
    """X-profile style card head: real project banner image (wide cover)
    with the official logo as a rounded square overlapping bottom-left,
    like airdrops.io / an X profile. Gradient stays as fallback."""
    name = l.get("name", "")
    theme = next((v for k, v in BANNERS.items() if name.startswith(k)), None)
    slug = l.get("slug", "")
    if theme:
        icon, title, sub, c1, c2, accent = theme
    else:
        title = (name.split(" \u2014 ")[0].split(" (")[0].strip() or "?").upper()[:14]
        icon, sub = "\U0001f50e", l.get("kind", "meme watch")
        c1, c2, accent = TOKEN_PALETTES[sum(title.encode()) % len(TOKEN_PALETTES)]
    cover = f"/img/{slug}-banner.webp?v={ASSET_V}" if slug else l.get("banner_img", "")
    logo = ("/img/" + LOGO_FILE.get(slug, f"{slug}-logo.webp") + f"?v={ASSET_V}") if slug else l.get("logo_img", "")
    cover_img = ('<img class=cover-img src="' + html.escape(cover) + '" alt="Banner '
                 + html.escape(title) + '" loading=lazy onerror="this.remove()">') if cover else ""
    if logo:
        avatar = ('<img class=avatar src="' + html.escape(logo) + '" alt="Logo '
                  + html.escape(title) + '" loading=lazy onerror="this.outerHTML=\'<span class=avatar-fallback>'
                  + icon + '</span>\'">')
    else:
        avatar = '<span class=avatar-fallback>' + icon + '</span>'
    return ('<div class=profile><div class=cover role=img aria-label="Banner ' + html.escape(title) + '" '
            'style="background:linear-gradient(115deg,' + c1 + ',' + c2 + ' 72%)">'
            + cover_img
            + '<span class=cover-shade></span>'
            + '<span class=banner-score>' + str(l.get("score", 0)) + '<small>/100</small></span>'
            + '</div>' + avatar + '</div>')

def card(l, i=0):
    risk = l.get("risk", "")
    cls = "free" if risk == "FREE" else "extreme" if "EXTREME" in risk else "high" if "HIGH" in risk else "risky"
    badge = {"free": ("CONFIRMED","b-conf"), "extreme": ("WANTED","b-want"),
             "high": ("SUSPECT","b-susp"), "risky": ("POTENTIAL","b-pot")}[cls]
    m = l.get("metrics") or {}
    metrics = ""
    if m:
        metrics = ('<div class=metrics><span>Liquidity <b>' + money(m["liquidity_usd"]) + '</b></span>'
                   '<span>Vol 24h <b>' + money(m["volume_h24"]) + '</b></span>'
                   '<span>Price 24h <b>' + format(m["price_change_h24"], "+.1f") + '%</b></span>'
                   '<span>Buys/Sells <b>' + str(m["buys_h24"]) + '/' + str(m["sells_h24"]) + '</b></span></div>')
    flags = "".join('<div class=flag>⚠ ' + html.escape(f) + '</div>' for f in l.get("flags", []))
    age = ('<span class=count>⏳ pair ' + str(m["pair_age_hours"]) + 'h old</span>') if m else '<span class=count>⏳ ongoing</span>'
    kyc = '<span class=kyc>No KYC</span>' if cls == "free" else '<span class=kyc warn>Watch only</span>'
    return ('<article class="card ' + cls + '" data-cat="' + cat_of(l) + '" data-score="' + str(l["score"]) +
            '" data-name="' + html.escape(l["name"].lower()) + '" style="animation-delay:' + str(round(i*0.05,2)) + 's">'
            + profile(l) + '<div class=cardbody>'
            '<div class=cardtop><span class="badge ' + badge[1] + '">' + badge[0] + '</span>' + age + kyc + '</div>'
            '<h3>' + html.escape(l["name"]) + '</h3>'
            '<div class=meta-line>' + html.escape(l["kind"]) + ' · ' + html.escape(l["cost"]) + ' · ' + html.escape(l["source"]) + '</div>'
            '<div class=scorebar role=img aria-label="Safety score ' + str(l["score"]) + ' of 100">'
            '<span class=score-num>' + str(l["score"]) + '<small>/100</small></span>'
            '<span class=track><span class=fill style="width:' + str(l["score"]) + '%"></span></span>'
            '<span class=score-lab>safety</span></div>'
            '<p>' + html.escape(l["note"]) + '</p>' + metrics + flags +
            '<div class=actions><a class=claim href="' + html.escape(l["url"]) + '" target=_blank rel=noopener>' +
            ('Join free ↗' if cls == "free" else 'Inspect ↗') + '</a>'
            '<span class=stamp>' + {"free":"SAFE","extreme":"WANTED","high":"SUSPECT","risky":"SUSPECT"}[cls] + '</span></div></div></article>')

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<meta name=description content="Conan Airdrop Hunter: free quest/airdrop leads and meme-token risk scores, aggregator style, detective verified.">
<title>Conan Airdrop Hunter — Latest Leads</title>
<link rel=preconnect href="https://fonts.googleapis.com"><link rel=preconnect href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel=stylesheet>
<style>
:root{--bg:#0b0e11;--card:#151a1f;--card2:#1b2128;--line:#242c34;--txt:#f2f5f7;--muted:#9aa7b1;
--lime:#8ee63a;--blue:#2ea6ff;--yellow:#f5c518;--red:#ff4d4d;--orange:#ff8a3d}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--txt);font-family:Inter,system-ui,sans-serif;font-size:16px;line-height:1.55}
.wrap{max-width:1080px;margin-inline:auto;padding:0 16px 52px}
header{position:sticky;top:0;z-index:10;background:rgba(11,14,17,.94);backdrop-filter:blur(8px);
display:flex;align-items:center;gap:14px;padding:12px 2px;border-bottom:1px solid var(--line)}
.logo{font-weight:800;font-size:1.25rem;letter-spacing:-.02em;text-decoration:none;color:var(--txt);white-space:nowrap}
.logo .air{color:var(--blue)}.logo .drops{color:var(--lime)}
.logo small{display:block;font-size:.62rem;letter-spacing:.28em;color:var(--muted);font-weight:600}
.search{flex:1;display:flex;align-items:center;gap:8px;background:var(--card);border:1px solid var(--line);border-radius:999px;padding:0 14px;min-height:44px}
.search input{flex:1;background:none;border:0;color:var(--txt);font:inherit;outline:none;min-width:0}
.menu{background:var(--card);border:1px solid var(--line);color:var(--txt);border-radius:999px;min-height:44px;padding:0 16px;font:700 .85rem Inter;cursor:pointer;letter-spacing:.08em}
.ticker{display:flex;gap:10px;overflow-x:auto;padding:12px 2px;scrollbar-width:none}
.ticker::-webkit-scrollbar{display:none}
.tick{display:inline-flex;align-items:center;gap:8px;white-space:nowrap;background:var(--card);border:1px solid var(--line);
border-radius:8px;padding:7px 12px;font-size:.85rem;color:var(--muted)}
.tick b{color:var(--txt)}
.tag{font-size:.68rem;font-weight:800;letter-spacing:.08em;padding:3px 8px;border-radius:5px;color:#111}
.tag.live{background:var(--yellow)}.tag.upd{background:var(--lime)}.tag.case{background:var(--blue);color:#fff}
.hero{text-align:center;padding:30px 0 8px;animation:fade .6s ease both}
.frame{position:relative;display:inline-block;background:#f4f0e4;padding:10px 10px 38px;transform:rotate(-2deg);
box-shadow:0 14px 34px rgba(0,0,0,.55);max-width:min(230px,64vw)}
.frame:before{content:"EXHIBIT A";position:absolute;top:-12px;left:-12px;background:#111;color:#f4f0e4;z-index:2;
font-family:ui-monospace,monospace;font-size:.65rem;font-weight:700;letter-spacing:.26em;padding:5px 9px;transform:rotate(-6deg)}
.frame img{width:100%;height:auto;display:block;animation:bob 3.4s ease-in-out infinite}
.frame figcaption{position:absolute;bottom:9px;left:0;right:0;font-family:ui-monospace,monospace;
font-size:.72rem;letter-spacing:.32em;text-transform:uppercase;color:#4a4638}
h1{font-size:clamp(2.3rem,7vw,3.6rem);font-weight:800;letter-spacing:-.03em;margin:.45em 0 .1em;line-height:1.05}
h1 .drops{color:var(--lime)}
.tagline{color:var(--muted);max-width:36rem;margin:.3em auto 1em;min-height:1.55em}
.cta-row{display:flex;gap:10px;flex-wrap:wrap;justify-content:center}
.btn{display:inline-flex;align-items:center;min-height:48px;padding:12px 22px;border-radius:999px;font:700 .92rem Inter;
cursor:pointer;text-decoration:none;border:1px solid var(--line);background:var(--card);color:var(--txt)}
.btn.primary{background:var(--lime);border-color:var(--lime);color:#0d1405}
.stats{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin:26px 0 4px}
@media(min-width:820px){.stats{grid-template-columns:repeat(4,1fr)}}
.stat{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;text-align:center}
.stat b{display:block;font-size:1.7rem;font-weight:800}.stat span{font-size:.72rem;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);font-weight:600}
.boardhead{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:36px 0 4px}
.boardhead h2{font-size:clamp(1.7rem,5vw,2.4rem);font-weight:800;letter-spacing:-.02em;margin:0}
.meta{font-size:.8rem;color:var(--muted)}
.pills{display:flex;gap:8px;overflow-x:auto;padding:14px 2px;scrollbar-width:none}
.pills::-webkit-scrollbar{display:none}
.pills button{flex:0 0 auto;min-height:44px;padding:10px 18px;border-radius:999px;cursor:pointer;
font:600 .92rem Inter;background:var(--card);color:var(--muted);border:1px solid var(--line)}
.pills button.on{background:#fff;color:#111;border-color:#fff;font-weight:700}
.tools{display:flex;gap:10px;flex-wrap:wrap;margin:2px 0 18px}
.tools select{min-height:44px;background:var(--card);color:var(--txt);border:1px solid var(--line);
border-radius:10px;padding:0 12px;font:inherit;flex:1;min-width:150px}
.grid{display:grid;grid-template-columns:1fr;gap:14px}
@media(min-width:820px){.grid{grid-template-columns:1fr 1fr}}
.card{background:linear-gradient(180deg,var(--card2),var(--card));border:1px solid var(--line);border-radius:16px;
padding:0;overflow:hidden;animation:fade .5s ease both;transition:border-color .15s ease,transform .15s ease}
.cardbody{padding:40px 18px 18px}
.profile{position:relative}
.cover{position:relative;height:128px;overflow:hidden;border-bottom:1px solid rgba(212,175,55,.55)}
.cover-img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block}
.cover-shade{position:absolute;inset:0;background:linear-gradient(180deg,transparent 55%,rgba(0,0,0,.45))}
.avatar,.avatar-fallback{position:absolute;left:16px;bottom:-30px;width:64px;height:64px;border-radius:16px;
border:3px solid var(--card);box-shadow:0 8px 22px rgba(0,0,0,.5);background:#111;object-fit:cover;z-index:2}
.avatar-fallback{display:grid;place-items:center;font-size:1.8rem}
.banner-score{position:absolute;top:10px;right:10px;z-index:2;font-family:ui-monospace,monospace;font-weight:800;
font-size:1rem;color:#fff;background:rgba(0,0,0,.55);border:1px solid rgba(212,175,55,.7);
border-radius:999px;padding:5px 11px;backdrop-filter:blur(4px)}
.banner-score small{font-size:.68rem;color:rgba(255,255,255,.75)}
@keyframes shine{0%,55%{transform:translateX(-70%)}85%,100%{transform:translateX(70%)}}
.card:hover{border-color:#3a4652;transform:translateY(-2px)}
.cardtop{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px}
.badge{font-size:.68rem;font-weight:800;letter-spacing:.09em;padding:4px 9px;border-radius:6px;color:#111}
.b-conf{background:var(--lime)}.b-pot{background:var(--yellow)}.b-susp{background:var(--orange)}.b-want{background:var(--red);color:#fff}
.count{font-size:.78rem;color:var(--muted)}
.kyc{margin-left:auto;font-size:.72rem;font-weight:700;color:var(--lime);border:1px solid rgba(142,230,58,.4);padding:3px 8px;border-radius:999px}
.kyc.warn{color:var(--yellow);border-color:rgba(245,197,24,.4)}
.card h3{font-size:1.18rem;font-weight:700;margin:0 0 2px;overflow-wrap:anywhere}
.meta-line{font-size:.8rem;color:var(--muted);overflow-wrap:anywhere}
.scorebar{display:flex;align-items:center;gap:10px;margin:12px 0 2px}
.score-num{font-family:ui-monospace,monospace;font-weight:800}.score-num small{color:var(--muted);font-size:.7rem}
.track{flex:1;height:8px;background:#0d1114;border-radius:99px;overflow:hidden}
.fill{display:block;height:100%;background:var(--lime);border-radius:99px}
.card.extreme .fill,.card.high .fill{background:var(--red)}.card.risky .fill{background:var(--yellow)}
.score-lab{font-size:.68rem;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
.card p{color:#c7d0d8;margin:.55em 0;overflow-wrap:anywhere}
.metrics{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 4px}
.metrics span{font-size:.78rem;color:var(--muted);background:#0d1114;border:1px solid var(--line);border-radius:8px;padding:5px 9px}
.metrics b{color:var(--txt)}
.flag{color:var(--red);font-size:.88rem;font-weight:600;margin:5px 0}
.actions{display:flex;align-items:center;gap:12px;margin-top:14px}
.claim{display:inline-flex;align-items:center;min-height:44px;padding:10px 18px;border-radius:999px;
background:var(--lime);color:#0d1405;font-weight:800;text-decoration:none;font-size:.9rem}
.card.extreme .claim,.card.high .claim,.card.risky .claim{background:var(--card2);color:var(--txt);border:1px solid var(--line)}
.stamp{margin-left:auto;font-family:ui-monospace,monospace;font-weight:800;letter-spacing:.18em;font-size:.75rem;
border:2px double currentColor;border-radius:4px;padding:2px 9px;transform:rotate(4deg);color:var(--lime)}
.card.extreme .stamp{color:var(--red)}.card.high .stamp{color:var(--orange)}.card.risky .stamp{color:var(--yellow)}
.hist{margin:34px 0 0;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:22px}
.hist h2{margin:0 0 4px;font-size:1.3rem}.hist small{color:var(--lime);font-weight:700;letter-spacing:.1em;text-transform:uppercase;font-size:.72rem}
.hist ul{margin:8px 0 14px;padding-left:20px;color:#c7d0d8}.hist li{overflow-wrap:anywhere;margin:3px 0}
footer{margin-top:44px;padding-top:24px;border-top:1px solid var(--line);text-align:center;color:var(--muted);font-size:.9rem}
footer a{color:var(--txt);font-weight:700}
#scanlay{position:fixed;inset:0;background:rgba(5,7,9,.94);z-index:20;display:none;place-items:center;text-align:center}
#scanlay.on{display:grid}#scanlay .mag{font-size:4rem;animation:search 1s ease-in-out infinite;display:inline-block}
#scanlay p{letter-spacing:.35em;color:var(--txt)}
@keyframes fade{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:none}}
@keyframes bob{0%,100%{transform:translateY(0)}50%{transform:translateY(-6px)}}
@keyframes search{0%,100%{transform:translate(-26px,0) rotate(-14deg)}50%{transform:translate(26px,-12px) rotate(14deg)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}html{scroll-behavior:auto}}
</style></head><body><div class=wrap>
<div id=scanlay><div><span class=mag>🔎</span><p>INVESTIGATING…</p></div></div>
<header>
<a class=logo href="#"><span class=air>conan</span><span class=drops>drops</span>.io<small>AIRDROP HUNTER</small></a>
<label class=search>🔍<input id=q type=search placeholder="Search leads…" aria-label="Search leads" oninput="apply()"></label>
<button class=menu onclick="document.getElementById('scanlay').classList.add('on');setTimeout(()=>location.reload(),750)">↻ RESCAN</button>
</header>
<div class=ticker aria-label="Status ticker">
<span class=tick><span class="tag live">CLAIM LIVE</span><b>{safe} free quests</b> open now</span>
<span class=tick><span class="tag upd">UPDATED</span>Snapshot <b>{when}</b></span>
<span class=tick><span class="tag case">CASE #001</span><b>{suspects} suspects</b> flagged by the detective</span>
<span class=tick>💾 Log filed via <b>{stored}</b></span>
</div>
<section class=hero>
<figure class=frame><img src=/mascot.webp alt="Detective Conan holding a magnifying glass" width=512 height=512>
<figcaption>the detective</figcaption></figure>
<h1>Latest <span class=drops>Airdrops</span>,<br>detective-verified.</h1>
<p class=tagline>“Free quests first. Meme rugs flagged. Zero deposits, ever.”</p>
<div class=cta-row>
<a class="btn primary" href="#board">Browse leads ↓</a>
<button class=btn onclick="document.getElementById('scanlay').classList.add('on');setTimeout(()=>location.reload(),750)">🔎 Re-investigate</button>
</div>
</section>
<section class=stats aria-label="Hunt summary">
<div class=stat><b>{count}</b><span>leads listed</span></div>
<div class=stat><b>{safe}</b><span>confirmed free</span></div>
<div class=stat><b>{suspects}</b><span>suspects flagged</span></div>
<div class=stat><b>0</b><span>deposits, ever</span></div>
</section>
<div class=boardhead id=board><h2>Latest Leads</h2><span class=meta>🕐 Scanned {when} · verified by Conan 🔎</span></div>
<nav class=pills role=group aria-label="Filter leads">
<button class=on onclick="filt('all',this)">Latest</button>
<button onclick="filt('hot',this)">🔥 Hot</button>
<button onclick="filt('confirmed',this)">✅ Confirmed</button>
<button onclick="filt('potential',this)">🟡 Potential</button>
<button onclick="filt('testnets',this)">🧪 Testnets</button>
</nav>
<div class=tools>
<select id=sort onchange="apply()" aria-label="Sort leads">
<option value=score>Sort by safety score</option>
<option value=name>Sort by name</option>
</select>
<select id=kind onchange="apply()" aria-label="Filter by cost">
<option value=all>Any cost</option>
<option value=confirmed>Free only</option>
<option value=risky>Risky memes only</option>
</select>
</div>
<main class=grid id=grid>
{cards}
</main>
{history}
<footer>Detective's rules: free leads first, never deposit, never connect a main wallet.
Meme scores are a danger meter, not a buy signal. Nothing here is financial advice.<br>
API: <a href=/api/hunt>/api/hunt</a> · <a href=/api/connector>/api/connector</a> · Case #001 · Hack-mas entry on a Fly.io Sprite</footer>
<script>
let cat='all';
function filt(k,btn){{cat=k;document.querySelectorAll('.pills button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');apply()}}
function apply(){{const q=document.getElementById('q').value.toLowerCase(),kind=document.getElementById('kind').value,
sort=document.getElementById('sort').value,grid=document.getElementById('grid'),cards=[...grid.children];
cards.forEach(c=>{{const okCat=cat==='all'||c.dataset.cat===cat||(cat==='hot'&&c.dataset.cat!=='confirmed'&&+c.dataset.score<45),
okQ=!q||c.dataset.name.includes(q),
okK=kind==='all'||(kind==='confirmed'&&c.dataset.cat==='confirmed')||(kind==='risky'&&c.dataset.cat!=='confirmed');
c.style.display=(okCat&&okQ&&okK)?'':'none'}});
cards.sort((a,b)=>sort==='name'?a.dataset.name.localeCompare(b.dataset.name):b.dataset.score-a.dataset.score)
.forEach(c=>grid.appendChild(c))}}
const tag=document.querySelector('.tagline'),full=tag.textContent;tag.textContent='';let ti=0;
const tw=setInterval(()=>{tag.textContent=full.slice(0,++ti);if(ti>=full.length)clearInterval(tw)},30);
</script></div></body></html>
"""


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.path = self.path.split("?", 1)[0]
        if self.path == "/health":
            return self._send(200, "ok", "text/plain")
        if self.path == "/mascot.webp":
            try:
                with open(os.path.join(os.path.dirname(__file__), "mascot.webp"), "rb") as f:
                    b = f.read()
            except Exception:
                return self._send(404, "not found", "text/plain")
            self.send_response(200)
            self.send_header("Content-Type", "image/webp")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers(); self.wfile.write(b)
            return
        if self.path.startswith("/img/") and self.path[5:] in ASSETS:
            b = base64.b64decode(ASSETS[self.path[5:]])
            self.send_response(200)
            self.send_header("Content-Type", "image/webp")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers(); self.wfile.write(b)
            return
        if self.path == "/api/connector":
            return self._send(200, json.dumps(connector_status(), indent=2, default=str), "application/json")
        report = scan()
        saved, history, prev = save_log(report)
        changes = diff_leads(prev, report)
        if self.path == "/api/hunt":
            report["save"] = saved
            report["changes_since_last_hunt"] = changes
            report["history_scans"] = len(history)
            return self._send(200, json.dumps(report, indent=2), "application/json")
        hist_html = ""
        if history or changes:
            items = "".join(f"<li>{html.escape(c)}</li>" for c in changes) or "<li>No new clues since last hunt.</li>"
            scans = "".join(f"<li>{html.escape(h['scanned_at'])} — {len(h['leads'])} leads</li>" for h in history[-5:])
            hist_html = (f'<div class=hist><h2>🗒️ Investigation log</h2><p><small>Saved in GitHub via connector</small></p>'
                         f'<p><small>New clues since last hunt:</small></p><ul>{items}</ul>'
                         f'<p><small>Case log:</small></p><ul>{scans}</ul></div>')
        page = (PAGE.replace("{when}", report["scanned_at"])
                    .replace("{stored}", html.escape(str(saved.get("stored"))))
                    .replace("{count}", str(len(report["leads"])))
                    .replace("{safe}", str(sum(1 for l in report["leads"] if l.get("risk")=="FREE")))
                    .replace("{suspects}", str(sum(1 for l in report["leads"] if l.get("risk")!="FREE")))
                    .replace("{cards}", "".join(card(l, i) for i, l in enumerate(report["leads"])))
                    .replace("{history}", hist_html))
        self._send(200, page, "text/html")
    def _send(self, code, body, ctype):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        if ctype == "text/html":
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass

if __name__ == "__main__":
    print(f"Conan Airdrop Hunter v5-aggregator on :{PORT}, gateway {GATEWAY}", flush=True)
    HTTPServer(("0.0.0.0", PORT), H).serve_forever()
