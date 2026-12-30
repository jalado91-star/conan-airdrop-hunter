#!/usr/bin/env python3
"""Conan Airdrop Hunter - a personal agent on a Fly.io Sprite.

Scans free quest/airdrop leads, risk-scores trending meme tokens with live
Dexscreener pair data (liquidity, volume, pair age, price change, buy/sell
txns), keeps a hunt history, and stores the log through the Sprites GitHub
connector gateway (no token ever lives on the Sprite).
"""
import base64, html, json, os, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(os.environ.get("PORT", "8080"))
GATEWAY = os.environ.get("SPRITES_GATEWAY", "http://sprite.internal/v1/gateway")
DATA = os.path.join(os.path.dirname(__file__), "hunt-log.json")
HISTORY = os.path.join(os.path.dirname(__file__), "hunt-history.json")

CURATED = [
    {"name": "Zentra Finance quests", "url": "https://app.zentraone.xyz/quests",
     "kind": "quest XP", "cost": "free", "note": "Season 1 XP converts to $ZNT at season end (rate not final). Beta wallet, no deposit."},
    {"name": "Polyester testnet", "url": "https://testnet.polyester.com",
     "kind": "testnet trading", "cost": "free", "note": "Paper assets only, daily claim. No token/airdrop officially announced."},
    {"name": "Bullgem mining", "url": "https://gem.bullshot.io/",
     "kind": "free mining game", "cost": "free", "note": "GEMS/XP mining, conversion unconfirmed. Never deposit."},
    {"name": "Wide Worlds campaigns", "url": "https://wideworlds.com",
     "kind": "creator campaign", "cost": "free", "note": "Post official clips, paid by views. Review ~48h."},
    {"name": "RollerCoin free events", "url": "https://rollercoin.com",
     "kind": "free game event", "cost": "free", "note": "Daily bonus + free mini-games only."},
]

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
            lead = {"name": f"{(p.get('baseToken') or {}).get('symbol') if p else addr[:8]} ({b.get('chainId')})",
                    "url": b.get("url", ""), "kind": "meme watch", "cost": "paid/risky",
                    "note": (b.get("description") or "")[:140], "source": "dexscreener boosts"}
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

def banner(l):
    """Luxurious inline CSS/SVG banner for every lead card. No external images."""
    name = l.get("name", "")
    theme = next((v for k, v in BANNERS.items() if name.startswith(k)), None)
    if theme:
        icon, title, sub, c1, c2, accent = theme
    else:
        symbol = name.split(" — ")[0].split(" (")[0].strip() or "?"
        title = symbol.upper()[:14]
        icon = "🔎"
        sub = (l.get("kind", "meme watch") + " · safety " + str(l.get("score", 0)) + "/100")
        c1, c2, accent = TOKEN_PALETTES[sum(title.encode()) % len(TOKEN_PALETTES)]
    return (
        '<div class=banner role=img aria-label="Banner ' + html.escape(title) + '" '
        'style="background:radial-gradient(120% 160% at 85% -20%,' + accent + '55,transparent 55%),'
        'linear-gradient(115deg,' + c1 + ',' + c2 + ' 72%)">'
        '<svg class=banner-art viewBox="0 0 400 120" preserveAspectRatio="none" aria-hidden=true>'
        '<defs><pattern id=bp' + str(sum(title.encode()) % 99999) + ' width=26 height=26 patternUnits=userSpaceOnUse patternTransform="rotate(24)">'
        '<path d="M0 0H26" stroke="' + accent + '" stroke-opacity=.16 stroke-width=7/></pattern></defs>'
        '<rect width=400 height=120 fill="url(#bp' + str(sum(title.encode()) % 99999) + ')"/>'
        '<circle cx=348 cy=8 r=64 fill=none stroke="' + accent + '" stroke-opacity=.5 stroke-width=1.5/>'
        '<circle cx=348 cy=8 r=44 fill=none stroke="' + accent + '" stroke-opacity=.35 stroke-width=1.5/>'
        '<path d="M0 96 C70 70 120 108 190 84 S330 52 400 76" fill=none stroke="' + accent +
        '" stroke-opacity=.65 stroke-width=2.5/></svg>'
        '<span class=banner-icon>' + icon + '</span>'
        '<span class=banner-text><b>' + html.escape(title) + '</b><small>' + html.escape(sub) + '</small></span>'
        '<span class=banner-score>' + str(l.get("score", 0)) + '<small>/100</small></span>'
        '<span class=banner-shine></span></div>')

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
            + banner(l) + '<div class=cardbody>'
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
.cardbody{padding:16px 18px 18px}
.banner{position:relative;display:flex;align-items:center;gap:14px;min-height:112px;padding:18px;
border-bottom:1px solid rgba(212,175,55,.55);overflow:hidden;isolation:isolate}
.banner-art{position:absolute;inset:0;width:100%;height:100%;z-index:-1}
.banner-shine{position:absolute;inset:0;background:linear-gradient(105deg,transparent 30%,rgba(255,255,255,.16) 48%,transparent 62%);
transform:translateX(-70%);animation:shine 5.5s ease-in-out infinite;pointer-events:none}
.banner-icon{flex:0 0 auto;width:58px;height:58px;display:grid;place-items:center;font-size:1.9rem;border-radius:50%;
background:rgba(0,0,0,.34);border:1px solid rgba(255,255,255,.45);box-shadow:0 8px 22px rgba(0,0,0,.4),inset 0 1px 0 rgba(255,255,255,.35)}
.banner-text{min-width:0;display:flex;flex-direction:column;gap:2px}
.banner-text b{font-size:clamp(1.25rem,5.4vw,1.7rem);font-weight:800;letter-spacing:.04em;line-height:1.05;color:#fff;
text-shadow:0 2px 14px rgba(0,0,0,.55);overflow-wrap:anywhere}
.banner-text small{font-size:.72rem;font-weight:700;letter-spacing:.22em;text-transform:uppercase;color:rgba(255,255,255,.86)}
.banner-score{margin-left:auto;flex:0 0 auto;font-family:ui-monospace,monospace;font-weight:800;font-size:1.15rem;color:#fff;
background:rgba(0,0,0,.38);border:1px solid rgba(212,175,55,.7);border-radius:999px;padding:6px 12px}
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
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass

if __name__ == "__main__":
    print(f"Conan Airdrop Hunter v5-aggregator on :{PORT}, gateway {GATEWAY}", flush=True)
    HTTPServer(("0.0.0.0", PORT), H).serve_forever()
