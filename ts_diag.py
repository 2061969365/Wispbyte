import sys, time, json
sys.path.insert(0, "scripts")
from camoufox.sync_api import Camoufox

try:
    import requests
    r = requests.get("https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit", timeout=30)
    print("python fetch api.js:", r.status_code, len(r.content), r.headers.get("content-type"), flush=True)
except Exception as e:
    print("python fetch api.js err:", e, flush=True)

for url in ("https://wispbyte.com/", "https://wispbyte.com/client"):
    print("==== URL", url, flush=True)
    with Camoufox(headless=False, humanize=True, geoip=True, locale="en-US", i_know_what_im_doing=True) as b:
        p = b.new_page()
        ev = []
        p.on("console", lambda m: ev.append(f"console:{m.type}:{m.text[:200]}"))
        p.on("requestfailed", lambda r: ev.append(f"reqfail:{r.url[:110]} {r.failure}"))
        p.on("response", lambda r: ev.append(f"resp:{r.status}:{r.url[:110]}") if "challenges.cloudflare.com" in r.url else None)
        try:
            p.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            print("goto err", e, flush=True)
        time.sleep(4)
        print("before:", p.evaluate("""() => ({
            ts: typeof window.turnstile,
            has: 'turnstile' in window,
            iframes: [...document.querySelectorAll('iframe')].map(f => (f.src || '').slice(0, 120)),
            scripts: [...document.scripts].map(s => (s.src || '')).filter(Boolean).map(s => s.slice(0, 110))
        })"""), flush=True)
        if url.endswith("/"):
            print("inject:", p.evaluate("""async () => {
                const s = document.createElement('script');
                s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
                s.async = true;
                s.onload = () => { window.__tsLoad = 'load:' + (typeof window.turnstile); };
                s.onerror = () => { window.__tsLoad = 'error'; };
                document.head.appendChild(s);
                const t0 = Date.now();
                while (!window.turnstile && Date.now() - t0 < 15000) { await new Promise(r => setTimeout(r, 200)); }
                return {load: window.__tsLoad || 'pending', ts: typeof window.turnstile};
            }"""), flush=True)
        time.sleep(2)
        print("perf:", p.evaluate("""() => performance.getEntriesByType('resource').filter(e => e.name.includes('challenges.cloudflare.com')).map(e => ({n: e.name.slice(0, 110), dur: Math.round(e.duration), size: e.encodedBodySize, status: e.responseStatus || null}))"""), flush=True)
        print("events-tail:", ev[-10:], flush=True)
        time.sleep(1)
