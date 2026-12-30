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

def card(l, i=0):
    risk = l.get("risk", "")
    cls = "free" if risk == "FREE" else "extreme" if "EXTREME" in risk else "high" if "HIGH" in risk else "risky"
    verdict = {"free": "SAFE", "extreme": "WANTED", "high": "SUSPECT", "risky": "SUSPECT"}[cls]
    m = l.get("metrics") or {}
    metrics = ""
    if m:
        metrics = ('<div class=metrics><span class=evtag>Liquidity <b>' + money(m["liquidity_usd"]) + '</b></span>'
                   '<span class=evtag>Vol 24h <b>' + money(m["volume_h24"]) + '</b></span>'
                   '<span class=evtag>Price 24h <b>' + format(m["price_change_h24"], "+.1f") + '%</b></span>'
                   '<span class=evtag>Buys/Sells <b>' + str(m["buys_h24"]) + '/' + str(m["sells_h24"]) + '</b></span>'
                   '<span class=evtag>Pair age <b>' + str(m["pair_age_hours"]) + 'h</b></span></div>')
    flags = "".join('<div class=flag><span aria-hidden=true>🔎</span> Evidence: ' + html.escape(f) + '</div>' for f in l.get("flags", []))
    return ('<article class="card ' + cls + '" data-kind="' + cls + '" style="animation-delay:' + str(round(i*0.07,2)) + 's"><span class=pin></span>'
            '<div class=cardtop><span class=filetab>Police File #' + str(i + 1).zfill(3) + '</span>'
            '<span class="stamp ' + cls + '">' + verdict + '</span></div>'
            '<h3>' + html.escape(l["name"]) + '</h3>'
            '<div class=meta-line>' + html.escape(l["kind"]) + ' · ' + html.escape(l["cost"]) + ' · ' + html.escape(l["source"]) + '</div>'
            '<div class=scorebar role=img aria-label="Safety score ' + str(l["score"]) + ' of 100">'
            '<span class=score-num>' + str(l["score"]) + '<small>/100</small></span>'
            '<span class=track><span class=fill style="width:' + str(l["score"]) + '%"></span></span>'
            '<span class=score-lab>safety score</span></div>'
            '<p>' + html.escape(l["note"]) + '</p>' + metrics + flags +
            '<a class=open href="' + html.escape(l["url"]) + '" target=_blank rel=noopener>Open report <span aria-hidden=true>↗</span></a></article>')

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<meta name=description content="A noir detective agent on a Fly.io Sprite: free quest leads filed, meme-token rugs flagged with live risk scores.">
<title>Conan Airdrop Hunter — Noir Case File</title>
<link rel=preconnect href="https://fonts.googleapis.com"><link rel=preconnect href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Bebas+Neue&family=Inter:wght@400;500;600;700&display=swap" rel=stylesheet>
<style>
:root{
 --bg:#0a0a0c;--bg2:#131316;--paper:#f4f0e4;--paper2:#e9e2cf;
 --ink:#111114;--ink2:#3c3c40;--muted:#8f8f96;--on-dark:#f4f0e4;--on-dark2:#b9b6aa;
 --red:#d92323;--red2:#ff3b30;--blue:#2b4bd8;--safe:#177245;--warn:#b45309;--danger:#c81e1e;
 --line:rgba(244,240,228,.22);--shadow:8px 8px 0 rgba(0,0,0,.85);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;min-height:100vh;color:var(--on-dark);font-family:Inter,system-ui,sans-serif;font-size:16px;line-height:1.6;
background:
 repeating-linear-gradient(0deg,transparent 0 46px,rgba(255,255,255,.028) 46px 62px),
 radial-gradient(820px 420px at 50% -8%,rgba(217,35,35,.20),transparent 62%),
 radial-gradient(700px 420px at 100% 6%,rgba(43,75,216,.16),transparent 60%),
 linear-gradient(180deg,var(--bg2),var(--bg) 340px)}
body:before{content:"";position:fixed;inset:0;pointer-events:none;z-index:6;opacity:.5;mix-blend-mode:overlay;
background-image:radial-gradient(rgba(255,255,255,.16) .6px,transparent .7px);background-size:4px 4px}
.wrap{max-width:1040px;margin-inline:auto;padding:0 20px 56px;position:relative;z-index:1}
.topbar{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;
padding:16px 2px;border-bottom:3px double var(--line);
font-family:ui-monospace,Menlo,monospace;font-size:.74rem;letter-spacing:.3em;text-transform:uppercase;color:var(--muted)}
.topbar .conf{color:#fff;background:var(--red);padding:4px 12px;transform:rotate(-2deg);font-weight:700;letter-spacing:.34em}
.hero{text-align:center;padding:36px 0 30px;animation:fade .7s ease both}
.frame{position:relative;display:inline-block;background:var(--paper);padding:12px 12px 42px;margin:0 auto 8px;
transform:rotate(-2deg);box-shadow:var(--shadow),0 0 0 1px #000;transition:transform .25s ease;will-change:transform;max-width:min(270px,72vw)}
.frame:before{content:"EXHIBIT A";position:absolute;top:-13px;left:-14px;z-index:3;background:var(--ink);color:var(--paper);
font-family:ui-monospace,monospace;font-size:.68rem;font-weight:700;letter-spacing:.28em;padding:5px 10px;transform:rotate(-6deg)}
.frame:after{content:"";position:absolute;top:-11px;left:50%;width:22px;height:22px;margin-left:-11px;border-radius:50%;z-index:2;
background:radial-gradient(circle at 35% 30%,#ff8a7a,var(--red) 65%);box-shadow:0 4px 8px rgba(0,0,0,.6)}
.frame .tape{position:absolute;top:-12px;right:-20px;width:80px;height:24px;transform:rotate(38deg);z-index:3;
background:rgba(240,220,160,.55);border-left:1px dashed rgba(0,0,0,.2);border-right:1px dashed rgba(0,0,0,.2)}
.frame img{width:100%;height:auto;display:block;filter:contrast(1.05);animation:bob 3.4s ease-in-out infinite}
.frame figcaption{position:absolute;bottom:11px;left:0;right:0;text-align:center;
font-family:ui-monospace,monospace;font-size:.78rem;letter-spacing:.34em;text-transform:uppercase;color:#4a4638}
.eyebrow{font-family:ui-monospace,monospace;letter-spacing:.38em;font-size:.74rem;color:var(--red2);text-transform:uppercase;margin-top:22px}
h1{font-family:"Bebas Neue",Impact,sans-serif;font-weight:400;font-size:clamp(3.4rem,11vw,6.2rem);line-height:.95;letter-spacing:.02em;margin:.12em 0 .05em;color:var(--on-dark);text-transform:uppercase}
h1 em{font-style:normal;color:transparent;-webkit-text-stroke:2px var(--on-dark)}
h1 .dot{color:var(--red2);-webkit-text-stroke:0}
.tagline{font-family:ui-monospace,monospace;font-size:clamp(.92rem,3vw,1.08rem);color:var(--on-dark2);margin:.4em auto .8em;min-height:1.6em;max-width:38rem}
.sub{color:var(--on-dark2);max-width:37rem;margin:0 auto 26px}
.sub b{color:var(--on-dark);font-weight:700}
.redacted{background:#000;color:transparent;padding:0 .35em;user-select:none;box-shadow:inset 0 0 0 1px #333}
.cta-row{display:flex;gap:14px;flex-wrap:wrap;justify-content:center}
.btn{display:inline-flex;align-items:center;gap:8px;min-height:50px;padding:13px 26px;border-radius:2px;
font:700 .95rem Inter,sans-serif;letter-spacing:.04em;cursor:pointer;text-decoration:none;text-transform:uppercase;
transition:transform .15s ease,box-shadow .15s ease,background .15s ease}
.btn:focus-visible,button:focus-visible,a:focus-visible{outline:3px solid var(--red2);outline-offset:3px}
.btn.primary{background:var(--red);color:#fff;border:2px solid var(--red);box-shadow:5px 5px 0 #000}
.btn.primary:hover{transform:translate(-2px,-2px);box-shadow:8px 8px 0 #000}
.btn.ghost{background:var(--paper);color:var(--ink);border:2px solid var(--paper);box-shadow:5px 5px 0 rgba(0,0,0,.7)}
.btn.ghost:hover{transform:translate(-2px,-2px);box-shadow:8px 8px 0 rgba(0,0,0,.7)}
.pills{display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:24px}
.pill{font-family:ui-monospace,monospace;font-size:.74rem;color:var(--on-dark2);text-transform:uppercase;letter-spacing:.12em;
border:1px solid var(--line);padding:6px 12px;background:rgba(255,255,255,.03)}
.tape-strip{height:26px;margin:30px -20px 0;transform:rotate(-1deg);
background:repeating-linear-gradient(-45deg,#f5c518 0 22px,#111 22px 44px);opacity:.92}
.stats{display:grid;grid-template-columns:repeat(2,1fr);gap:14px;margin:34px 0 8px}
@media(min-width:820px){.stats{grid-template-columns:repeat(4,1fr)}}
.stat{background:var(--paper);color:var(--ink);padding:18px 14px;text-align:center;box-shadow:6px 6px 0 rgba(0,0,0,.8);border-top:6px solid var(--ink)}
.stat:nth-child(2){border-top-color:var(--safe)}.stat:nth-child(3){border-top-color:var(--red)}.stat:nth-child(4){border-top-color:var(--blue)}
.stat b{display:block;font-family:"Bebas Neue",Impact,sans-serif;font-size:2.2rem;line-height:1}
.stat span{font-size:.72rem;letter-spacing:.18em;text-transform:uppercase;color:var(--ink2);font-weight:600}
.boardhead{display:flex;align-items:baseline;justify-content:space-between;gap:14px;flex-wrap:wrap;margin:54px 0 6px}
.boardhead h2{font-family:"Bebas Neue",Impact,sans-serif;font-weight:400;font-size:clamp(2.2rem,6vw,3.2rem);letter-spacing:.03em;margin:0;text-transform:uppercase}
.boardhead h2 em{font-style:normal;color:var(--red2)}
.meta{font-family:ui-monospace,monospace;font-size:.78rem;color:var(--muted)}
.rule{height:6px;background:var(--paper);margin:12px 0 22px;position:relative}
.rule:after{content:"";position:absolute;left:0;top:9px;width:38%;height:3px;background:var(--red)}
.bar{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 28px}
.bar button{min-height:46px;padding:11px 20px;border-radius:2px;cursor:pointer;text-transform:uppercase;letter-spacing:.05em;
font:700 .88rem Inter,sans-serif;background:transparent;color:var(--on-dark2);border:2px solid var(--line);transition:all .15s ease}
.bar button:hover{border-color:var(--paper);color:var(--on-dark);transform:translate(-1px,-1px)}
.bar button.on{background:var(--paper);color:var(--ink);border-color:var(--paper);box-shadow:4px 4px 0 var(--red)}
.grid{display:grid;grid-template-columns:1fr;gap:24px}
@media(min-width:820px){.grid{grid-template-columns:1fr 1fr}}
.card{position:relative;animation:fade .55s ease both;padding:26px 24px 20px;border-radius:2px;color:var(--ink);
background:linear-gradient(180deg,var(--paper),var(--paper2));border:2px solid #000;box-shadow:var(--shadow);
transition:transform .18s ease,box-shadow .18s ease}
.card:nth-child(odd){transform:rotate(-.5deg)}.card:nth-child(even){transform:rotate(.5deg)}
.card:hover{transform:rotate(0) translate(-2px,-3px);box-shadow:11px 11px 0 rgba(0,0,0,.85)}
.card:before{content:"";position:absolute;top:0;left:0;right:0;height:10px;background:var(--ink)}
.card.free:before{background:var(--safe)}.card.extreme:before{background:var(--red)}.card.high:before{background:#e8590c}.card.risky:before{background:var(--warn)}
.pin{position:absolute;top:-10px;left:28px;width:18px;height:18px;border-radius:50%;z-index:2;
background:radial-gradient(circle at 35% 30%,#ff8a7a,var(--red) 65%);box-shadow:0 4px 8px rgba(0,0,0,.55)}
.card.free .pin{background:radial-gradient(circle at 35% 30%,#7ee2a8,var(--safe) 65%)}
.cardtop{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:8px 0 12px}
.filetab{font-family:ui-monospace,monospace;font-size:.72rem;font-weight:700;letter-spacing:.24em;text-transform:uppercase;color:var(--ink2)}
.stamp{font-family:ui-monospace,monospace;font-weight:800;letter-spacing:.2em;font-size:.82rem;
border:3px double currentColor;border-radius:3px;padding:3px 11px;transform:rotate(5deg);
background:rgba(255,255,255,.35);animation:slam .45s cubic-bezier(.2,2.2,.4,1) both;animation-delay:inherit;white-space:nowrap}
.stamp.free{color:var(--safe)}.stamp.extreme{color:var(--danger)}.stamp.high{color:#c2410c}.stamp.risky{color:var(--warn)}
.card h3{font-family:"Bebas Neue",Impact,sans-serif;font-weight:400;font-size:1.75rem;letter-spacing:.03em;line-height:1.05;margin:0 0 4px;color:var(--ink);overflow-wrap:anywhere;text-transform:uppercase}
.meta-line{font-family:ui-monospace,monospace;font-size:.76rem;color:#5c594c;overflow-wrap:anywhere;text-transform:uppercase;letter-spacing:.06em}
.scorebar{display:flex;align-items:center;gap:12px;margin:16px 0 4px}
.score-num{font-family:ui-monospace,monospace;font-size:1.4rem;font-weight:800;color:var(--ink)}
.score-num small{font-size:.72rem;color:#77735f}
.track{flex:1;height:10px;background:rgba(0,0,0,.14);border:1px solid rgba(0,0,0,.35);overflow:hidden}
.fill{display:block;height:100%;background:repeating-linear-gradient(-45deg,var(--ink) 0 8px,#3a3a3e 8px 16px)}
.card.free .fill{background:repeating-linear-gradient(-45deg,var(--safe) 0 8px,#1f9d63 8px 16px)}
.card.extreme .fill,.card.high .fill{background:repeating-linear-gradient(-45deg,var(--red) 0 8px,#ff5a4d 8px 16px)}
.score-lab{font-size:.68rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:#5c594c}
.card p{margin:.6em 0;color:var(--ink2);overflow-wrap:anywhere}
.metrics{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 6px}
.evtag{font-family:ui-monospace,monospace;font-size:.76rem;color:#5c594c;background:rgba(255,255,255,.55);
border:1px dashed rgba(0,0,0,.45);padding:5px 10px;transform:rotate(-1deg)}
.evtag:nth-child(even){transform:rotate(1deg)}
.evtag b{color:var(--ink);font-weight:800}
.flag{color:var(--danger);font-size:.92rem;margin:6px 0;font-weight:600}
.open{display:inline-flex;align-items:center;gap:6px;margin-top:14px;min-height:44px;
color:var(--ink);font-weight:800;text-decoration:none;text-transform:uppercase;letter-spacing:.05em;font-size:.88rem;
border-bottom:3px solid var(--red);transition:background .15s ease,color .15s ease;padding:2px 4px}
.open:hover{background:var(--ink);color:var(--paper)}
.hist{margin:46px 0 0;padding:28px;border-radius:2px;color:var(--ink);border:2px solid #000;box-shadow:var(--shadow);
background:repeating-linear-gradient(0deg,var(--paper) 0 31px,var(--paper2) 31px 32px)}
.hist h2{font-family:"Bebas Neue",Impact,sans-serif;font-weight:400;font-size:2rem;letter-spacing:.03em;margin:0 0 6px;text-transform:uppercase}
.hist small{font-family:ui-monospace,monospace;letter-spacing:.2em;text-transform:uppercase;color:var(--red);font-weight:700}
.hist ul{margin:8px 0 16px;padding-left:20px;color:var(--ink2)}
.hist li{margin:4px 0;overflow-wrap:anywhere}
footer{margin-top:56px;padding-top:28px;border-top:3px double var(--line);text-align:center;color:var(--muted);font-size:.92rem}
footer a{color:var(--on-dark);font-weight:700}
.barcode{width:180px;height:40px;margin:20px auto 2px;opacity:.9;
background:repeating-linear-gradient(90deg,var(--paper) 0 2px,transparent 2px 5px,var(--paper) 5px 9px,transparent 9px 12px,var(--paper) 12px 13px,transparent 13px 17px)}
.barcode small{display:block;text-align:center;letter-spacing:.5em;margin-top:44px;font-family:ui-monospace,monospace}
#scanlay{position:fixed;inset:0;background:rgba(5,5,6,.94);z-index:20;display:none;place-items:center;text-align:center}
#scanlay.on{display:grid}
#scanlay .mag{font-size:4rem;animation:search 1s ease-in-out infinite;display:inline-block}
#scanlay p{font-family:ui-monospace,monospace;letter-spacing:.4em;color:var(--paper)}
@keyframes fade{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes bob{0%,100%{transform:translateY(0)}50%{transform:translateY(-6px)}}
@keyframes slam{0%{transform:rotate(18deg) scale(2.2);opacity:0}60%{opacity:1}100%{transform:rotate(5deg) scale(1);opacity:1}}
@keyframes search{0%,100%{transform:translate(-26px,0) rotate(-14deg)}50%{transform:translate(26px,-12px) rotate(14deg)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}html{scroll-behavior:auto}}
</style></head><body><div class=wrap>
<div id=scanlay><div><span class=mag>🔎</span><p>INVESTIGATING…</p></div></div>
<header class=topbar><span>Case #001 · The Airdrop Files</span><span class=conf>Confidential</span></header>
<section class=hero>
<figure class=frame id=polaroid><span class=tape></span>
<img src=/mascot.webp alt="Detective Conan holding a magnifying glass" width=512 height=512>
<figcaption>the detective</figcaption></figure>
<div class=eyebrow>Fly.io Hack-mas · Agent on a Sprite</div>
<h1>Conan <em>Airdrop</em> Hunter<span class=dot>.</span></h1>
<p class=tagline>“Free quests first. Meme rugs flagged. Zero deposits, ever.”</p>
<p class=sub>A personal detective agent living on a <b>Fly.io Sprite</b>. It files free
quest/airdrop leads as case reports, <b>risk-scores trending meme tokens</b> with live
Dexscreener pair data, tracks new clues between hunts, and logs everything through the Sprites
<b>GitHub connector</b> — the token <span class=redacted>never enters</span> the Sprite.</p>
<div class=cta-row>
<a class="btn primary" href="#board">📌 Open the case files</a>
<button class="btn ghost" onclick="document.getElementById('scanlay').classList.add('on');setTimeout(()=>location.reload(),750)">🔎 Re-investigate</button>
</div>
<div class=pills><span class=pill>🎄 Hack-mas entry</span><span class=pill>🧚 Runs on a Sprite</span>
<span class=pill>🔌 GitHub connector</span><span class=pill>🔍 No token on the box</span></div>
</section>
<div class=tape-strip aria-hidden=true></div>
<section class=stats aria-label="Hunt summary">
<div class=stat><b>{count}</b><span>leads filed</span></div>
<div class=stat><b>{safe}</b><span>safe · free</span></div>
<div class=stat><b>{suspects}</b><span>suspects flagged</span></div>
<div class=stat><b>0</b><span>deposits, ever</span></div>
</section>
<div class=boardhead id=board><h2>Case <em>files</em></h2>
<span class=meta>🕐 Scanned {when} · 💾 Log filed via {stored}</span></div>
<div class=rule></div>
<div class=bar role=group aria-label="Filter case files">
<button class=on onclick="filt('all',this)">All case files</button>
<button onclick="filt('free',this)">🟢 SAFE — free quests</button>
<button onclick="filt('meme',this)">🔴 SUSPECTS — risky memes</button>
</div>
<main class=grid>
{cards}
</main>
{history}
<footer>Detective's rules: free leads first, never deposit, never connect a main wallet.
Meme scores are a danger meter, not a buy signal — thin liquidity and brand-new pairs are
how hunters get rugged. Nothing here is financial advice.<br>
API: <a href=/api/hunt>/api/hunt</a> · <a href=/api/connector>/api/connector</a>
<div class=barcode><small>CASE-001-HACKMAS</small></div></footer>
<script>
function filt(k,btn){{document.querySelectorAll('.bar button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');
document.querySelectorAll('.card').forEach(c=>{{const kind=c.dataset.kind;
c.style.display=(k==='all'||(k==='free'&&kind==='free')||(k==='meme'&&kind!=='free'))?'':'none'}})}}
const pol=document.getElementById('polaroid');
addEventListener('pointermove',e=>{const r=pol.getBoundingClientRect(),dx=(e.clientX-r.left-r.width/2)/r.width,dy=(e.clientY-r.top-r.height/2)/r.height;
pol.style.transform='rotate(-2deg) perspective(700px) rotateY('+(dx*9)+'deg) rotateX('+(-dy*9)+'deg)'});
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
    print(f"Conan Airdrop Hunter v4-noir on :{PORT}, gateway {GATEWAY}", flush=True)
    HTTPServer(("0.0.0.0", PORT), H).serve_forever()
