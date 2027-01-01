import sys, time
sys.path.insert(0, "scripts")
from camoufox.sync_api import Camoufox
from main import ensure_turnstile_widget

for url in ("https://wispbyte.com/", "https://wispbyte.com/client"):
    print("==== URL", url, flush=True)
    with Camoufox(headless=False, humanize=True, geoip=True, locale="en-US", i_know_what_im_doing=True) as b:
        p = b.new_page()
        ev = []
        p.on("console", lambda m: ev.append(f"console:{m.type}:{m.text[:200]}"))
        p.on("requestfailed", lambda r: ev.append(f"reqfail:{r.url[:110]} {r.failure}"))
        try:
            p.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            print("goto err", e, flush=True)
        time.sleep(4)
        try:
            print("before:", p.evaluate("() => ({ts: typeof window.turnstile, has: 'turnstile' in window, scripts: [...document.scripts].map(s=>s.src).filter(Boolean).map(s=>s.slice(0,110)), ready: document.readyState})"), flush=True)
        except Exception as e:
            print("before err", e, flush=True)
        ok = ensure_turnstile_widget(p)
        print("ensure result:", ok, flush=True)
        try:
            print("after:", p.evaluate("() => ({ts: typeof window.turnstile, has: 'turnstile' in window, scripts: [...document.scripts].map(s=>s.src).filter(Boolean).map(s=>s.slice(0,110)), widget: !!document.getElementById('wb-ts-widget')})"), flush=True)
        except Exception as e:
            print("after err", e, flush=True)
        print("events:", ev[-12:], flush=True)
        time.sleep(2)
