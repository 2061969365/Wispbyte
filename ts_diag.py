import sys, time, json
sys.path.insert(0, "scripts")
from camoufox.sync_api import Camoufox

with Camoufox(headless=False, humanize=True, geoip=True, locale="en-US", i_know_what_im_doing=True) as b:
    p = b.new_page()
    p.on("pageerror", lambda e: print("PAGEERROR", str(e)[:300], flush=True))
    p.goto("https://wispbyte.com/", wait_until="domcontentloaded", timeout=45000)
    time.sleep(3)
    print("world-test:", p.evaluate("""async () => {
        const before = document.title;
        const s = document.createElement('script');
        s.textContent = "document.title = 'HELLO-DIAG'; window.__mainOnly = 7;";
        document.head.appendChild(s);
        await new Promise(r => setTimeout(r, 400));
        return {before, after: document.title, mainOnly: window.__mainOnly === undefined ? 'undefined' : String(window.__mainOnly)};
    }"""), flush=True)
    print("after title:", p.title(), flush=True)
    code = r"""
(function(){
  var t0 = Date.now();
  function mount(){
    if (!window.turnstile) return;
    try { if (window.turnstile.remove) window.turnstile.remove(); } catch(e){}
    var old = document.getElementById('wb-ts-widget');
    if (old && old.parentNode) old.parentNode.removeChild(old);
    var div = document.createElement('div');
    div.id = 'wb-ts-widget';
    div.style.cssText = 'position:fixed;left:20px;bottom:20px;z-index:2147483647;background:#fff;';
    document.body.appendChild(div);
    try {
      window.turnstile.render('#wb-ts-widget', { sitekey: '0x4AAAAAABT6wll55Cy1WYrA',
        callback: function(t){ window.__wbTok = t; },
        'error-callback': function(){ window.__wbTokErr = (window.__wbTokErr||0)+1; } });
    } catch(e){ window.__wbTsErr = String(e && e.message || e); }
  }
  (function loop(){
    if (window.turnstile) { mount(); return; }
    if (Date.now() - t0 > 12000) { window.__wbTsErr = 'script-timeout'; return; }
    setTimeout(loop, 200);
  })();
})();
"""
    p.evaluate("""(code) => {
        const s = document.createElement('script');
        s.textContent = code;
        document.head.appendChild(s);
    }""", code)
    time.sleep(10)
    print("widget-state:", p.evaluate("""() => ({
        widget: !!document.getElementById('wb-ts-widget'),
        ts: typeof window.turnstile,
        iframes: [...document.querySelectorAll('#wb-ts-widget iframe, #wb-ts-widget input')].map(e => e.tagName + ':' + (e.src || e.name || '').slice(0, 80))
    })"""), flush=True)
    time.sleep(1)
