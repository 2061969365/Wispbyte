import sys, time
sys.path.insert(0, "scripts")
from camoufox.sync_api import Camoufox

with Camoufox(headless=False, humanize=True, geoip=True, locale="en-US", i_know_what_im_doing=True) as b:
    p = b.new_page()
    ev = []
    p.on("console", lambda m: ev.append(f"console:{m.type}:{m.text[:200]}"))
    p.on("pageerror", lambda e: ev.append(f"pageerror:{str(e)[:300]}"))
    p.goto("https://wispbyte.com/", wait_until="domcontentloaded", timeout=45000)
    time.sleep(3)
    print("inline-script-test:", p.evaluate("""() => {
        const s = document.createElement('script');
        s.textContent = 'window.__hello = 42;';
        document.head.appendChild(s);
        return window.__hello;
    }"""), flush=True)
    print("page fetch api.js:", p.evaluate("""async () => {
        try {
            const r = await fetch('https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit');
            const t = await r.text();
            return {status: r.status, len: t.length, hasWT: t.includes('window.turnstile'), head: t.slice(0, 60)};
        } catch (e) { return {err: String(e)}; }
    }"""), flush=True)
    print("inject:", p.evaluate("""async () => {
        const s = document.createElement('script');
        s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
        s.async = true;
        s.onload = () => { window.__tsLoad = 'load'; };
        s.onerror = () => { window.__tsLoad = 'error'; };
        document.head.appendChild(s);
        const t0 = Date.now();
        while (!('turnstile' in window) && Date.now() - t0 < 15000) { await new Promise(r => setTimeout(r, 200)); }
        return {
            load: window.__tsLoad || 'pending',
            has: 'turnstile' in window,
            type: typeof window.turnstile,
            d: Object.getOwnPropertyDescriptor(window, 'turnstile') ? {writable: Object.getOwnPropertyDescriptor(window, 'turnstile').writable, configurable: Object.getOwnPropertyDescriptor(window, 'turnstile').configurable} : null,
            names: Object.getOwnPropertyNames(window).filter(k => k.toLowerCase().includes('turnstile'))
        };
    }"""), flush=True)
    time.sleep(1)
    print("events-tail:", ev[-8:], flush=True)
