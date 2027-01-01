#!/usr/bin/env python3
"""Wispbyte 自动重启 — Camoufox 版（Playwright + Camoufox 替代 SeleniumBase，解决 Turnstile 指纹被拒）。"""

import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import List, Tuple

import requests
from camoufox import DefaultAddons
from camoufox.sync_api import Camoufox

LOGIN_URL = "https://wispbyte.com/client"
CONSOLE_URL_TEMPLATE = "https://wispbyte.com/client/servers/{identifier}/console"
WB_SITEKEY = "0x4AAAAAABT6wll55Cy1WYrA"

WORKSPACE = os.environ.get("GITHUB_WORKSPACE", str(Path.cwd()))
OUTPUT_DIR = Path(WORKSPACE) / "output/screenshots"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("wispbyte_restart")


def mask_email(email: str) -> str:
    if "@" not in email:
        return email[:1] + "***"
    local, domain = email.split("@", 1)
    ml = local[:1] + "***" if local else "***"
    md = f"{domain[0]}***.{domain.split('.')[-1]}" if "." in domain else domain[:1] + "***"
    return f"{ml}@{md}"


def mask_server_id(identifier: str) -> str:
    if not identifier or len(identifier) <= 4:
        return "***"
    return identifier[:2] + "***" + identifier[-2:]


def log(msg: str, level: str = "INFO"):
    logger.info(f"{ {'INFO': '[INFO]', 'WARN': '[WARN]', 'ERROR': '[ERROR]'}.get(level, '[INFO]') } {msg}")


def send_tg_photo(token: str, chat_id: str, photo_path: str, caption: str):
    if not token or not chat_id or not photo_path or not os.path.exists(photo_path):
        return
    try:
        with open(photo_path, "rb") as f:
            requests.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                          data={"chat_id": chat_id, "caption": caption}, files={"photo": f}, timeout=30).raise_for_status()
        log("Telegram 图片通知发送成功")
    except Exception as e:
        log(f"Telegram 通知异常: {e}", "ERROR")


def restart_warp():
    if os.name == "nt":
        log("Windows runner 无 WARP，跳过换 IP", "WARN")
        return False
    log("正在重启 WARP 以更换 IP...")
    try:
        old_ip = requests.get("https://api.ipify.org", timeout=10).text
        log(f"当前 IP: {old_ip}")
    except Exception:
        pass
    try:
        subprocess.run(["sudo", "warp-cli", "--accept-tos", "disconnect"], check=False, timeout=30, capture_output=True)
        time.sleep(3)
        try:
            subprocess.run(["sudo", "warp-cli", "--accept-tos", "registration", "delete"], check=True, timeout=30, capture_output=True)
        except subprocess.CalledProcessError:
            pass
        subprocess.run(["sudo", "warp-cli", "--accept-tos", "registration", "new"], check=True, timeout=30, capture_output=True)
        time.sleep(3)
        subprocess.run(["sudo", "warp-cli", "--accept-tos", "connect"], check=True, timeout=30, capture_output=True)
        time.sleep(10)
        new_ip = requests.get("https://api.ipify.org", timeout=10).text
        log(f"WARP 重连成功，新 IP: {new_ip}")
        return True
    except Exception as e:
        log(f"WARP 重连失败: {e}", "ERROR")
        return False


def take_screenshot(page, account_index: int, suffix: str) -> str:
    filename = f"acc{account_index}-{suffix}-{datetime.now().strftime('%H%M%S')}.png"
    filepath = str(OUTPUT_DIR / filename)
    try:
        page.screenshot(path=filepath, full_page=False, timeout=15000)
        log(f"📸 截图保存: {filepath}")
        return filepath
    except Exception as e:
        log(f"截图失败: {e}", "WARN")
        return ""


def safe_goto(page, url, timeout=45000):
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    except Exception as e:
        log(f"goto 超时/异常: {str(e)[:100]}")


# ====================== 弹窗屏蔽 / 控制台错误 ======================
def block_ads_modals(page, quiet=True):
    try:
        page.evaluate("""() => {
            var style = document.createElement('style');
            style.textContent = '.wisp-offer-modal, .instagram-modal, .qc-cmp2-summary-section { display: none !important; }';
            document.head.appendChild(style);
        }""")
    except Exception:
        pass


def dismiss_guide_dialog(page, quiet=True):
    try:
        return bool(page.evaluate("""() => {
            const cands = [...document.querySelectorAll('button[aria-label="Close"]')];
            for (const b of cands) { if (b.getBoundingClientRect().width > 0) { b.click(); return true; } }
            for (const b of document.querySelectorAll('button')) {
                if ((b.innerText || '').trim() === 'Skip' && b.getBoundingClientRect().width > 0) { b.click(); return true; }
            }
            return false;
        }"""))
    except Exception:
        return False


def has_console_connection_error(page) -> bool:
    try:
        return bool(page.evaluate("""() => {
            const logs = document.querySelectorAll('#consolelogs .log-line');
            for (const l of logs) { if ((l.textContent || '').includes('Failed to connect to server console')) return true; }
            return false;
        }"""))
    except Exception:
        return False


# ====================== Turnstile（Camoufox 鼠标轨迹） ======================
CHECK_TS_SOLVED_JS = """() => {
    for (const inp of document.querySelectorAll('input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]')) {
        if (inp.value && inp.value.length > 20) return true;
    }
    if (window.__wbTok && window.__wbTok.length > 20) return true;
    const iframe = document.querySelector('iframe[src*="challenges.cloudflare.com"]');
    if (iframe && iframe.getAttribute("data-state") === "solved") return true;
    const success = document.getElementById('success');
    return !!(success && getComputedStyle(success).display !== 'none');
}"""

WB_BOX_JS = """() => {
    const wb = document.getElementById('wb-ts-widget');
    if (wb) {
        const r = wb.getBoundingClientRect();
        if (r.width >= 150 && r.height >= 30) return { x: r.x, y: r.y, w: r.width, h: r.height };
    }
    const els = [...document.querySelectorAll('.cf-turnstile, iframe')];
    for (const el of els) {
        const r = el.getBoundingClientRect();
        if (r.width >= 180 && r.width <= 460 && r.height >= 30 && r.height <= 130) {
            if (el.tagName === 'IFRAME' || String(el.className).includes('cf-turnstile')) {
                return { x: r.x, y: r.y, w: r.width, h: r.height };
            }
        }
    }
    return null;
}"""


def try_click_ts_frame(page) -> bool:
    """在 Turnstile iframe 内直接点击复选框（若 DOM 可访问）；否则返回 False 走坐标点击。"""
    for f in page.frames:
        if "challenges.cloudflare.com" not in (f.url or ""):
            continue
        for sel in ('input[type="checkbox"]', '[role="checkbox"]', 'label'):
            try:
                loc = f.locator(sel).first
                if loc.count() > 0:
                    loc.click(timeout=3000)
                    return True
            except Exception:
                continue
    return False


def solve_turnstile(page, timeout_s=75, tag="Turnstile") -> bool:
    log(f"等待 {tag} 验证...")
    start = time.time()
    attempt = 0
    first_seen = None
    while time.time() - start < timeout_s:
        try:
            if page.evaluate(CHECK_TS_SOLVED_JS):
                log(f"✅ {tag} 验证成功")
                return True
            boxes = []
            try:
                for f in page.frames:
                    if "challenges.cloudflare.com" in (f.url or ""):
                        try:
                            el = f.frame_element()
                            b = el.bounding_box() if el else None
                            if b and b["width"] >= 100 and b["height"] >= 20:
                                boxes.append({"x": b["x"], "y": b["y"], "w": b["width"], "h": b["height"]})
                        except Exception:
                            pass
            except Exception:
                pass
            if not boxes:
                b0 = page.evaluate(WB_BOX_JS)
                if b0:
                    boxes.append(b0)
            if boxes:
                if first_seen is None:
                    first_seen = time.time()
                    time.sleep(2)  # 等组件进入可交互状态再点
                if time.time() - first_seen < 3:
                    time.sleep(0.5)
                    continue
                box = boxes[attempt % len(boxes)]
                if attempt % 3 == 0 and try_click_ts_frame(page):
                    log(f"iframe 内点击 {tag} 复选框")
                else:
                    offset = 27 if attempt % 3 != 2 else min(90, box["w"] * 0.3)
                    x, y = box["x"] + offset, box["y"] + box["h"] / 2
                    try:
                        page.mouse.move(x - 45, y + 22, steps=8)
                        time.sleep(0.12)
                        page.mouse.move(x, y, steps=6)
                        page.mouse.click(x, y)
                        log(f"尝试点击 {tag} ({int(x)},{int(y)}) 第 {attempt + 1} 次")
                    except Exception:
                        pass
                attempt += 1
                for _ in range(8):
                    time.sleep(1)
                    if page.evaluate(CHECK_TS_SOLVED_JS):
                        log(f"✅ {tag} 验证成功")
                        return True
            else:
                time.sleep(1.5)
        except Exception as e:
            log(f"{tag} 检查异常: {e}", "WARN")
            time.sleep(1.5)
    log(f"⏰ {tag} 验证超时", "WARN")
    return False


# ====================== 启动验证码 API ======================
def api_verify_captcha(page, identifier: str, token: str) -> dict:
    try:
        r = page.evaluate("""async ({id, tok}) => {
            try {
                const r = await fetch('/client/api/server/start-captcha/verify', {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ serverId: id, cf_turnstile_response: tok, fallback: true })
                });
                return await r.json();
            } catch (e) { return { error: e.message }; }
        }""", {"id": identifier, "tok": token})
        return r if isinstance(r, dict) else {}
    except Exception as e:
        return {"error": str(e)}


def api_captcha_status_valid(page) -> bool:
    try:
        return bool(page.evaluate("""async () => {
            try {
                const r = await fetch('/client/api/server/start-captcha/status', { headers: { 'Accept': 'application/json' } });
                const d = await r.json();
                return !!(d && d.valid);
            } catch (e) { return false; }
        }"""))
    except Exception:
        return False


def ensure_turnstile_widget(page) -> bool:
    try:
        page.evaluate("""() => {
            const old = document.getElementById('wb-ts-widget');
            if (old && old.parentNode) old.parentNode.removeChild(old);
            const st = document.getElementById('wb-ts-status');
            if (st && st.parentNode) st.parentNode.removeChild(st);
        }""")
        code = """
(function () {
  function mark(v) {
    try {
      var m = document.getElementById('wb-ts-status');
      if (!m) { m = document.createElement('div'); m.id = 'wb-ts-status'; m.style.display = 'none'; document.body.appendChild(m); }
      m.setAttribute('data-v', String(v));
    } catch (e) {}
  }
  function mount() {
    if (!window.turnstile) { mark('no-turnstile-api'); return; }
    try { if (window.turnstile.remove) window.turnstile.remove(); } catch (e) {}
    var old = document.getElementById('wb-ts-widget');
    if (old && old.parentNode) old.parentNode.removeChild(old);
    var div = document.createElement('div');
    div.id = 'wb-ts-widget';
    div.style.cssText = 'position:fixed;left:20px;bottom:20px;z-index:2147483647;background:#fff;';
    document.body.appendChild(div);
    try {
      window.turnstile.render('#wb-ts-widget', {
        sitekey: __SITEKEY__,
        callback: function (t) { window.__wbTok = t; mark('token:' + t.length); },
        'error-callback': function () { window.__wbTokErr = (window.__wbTokErr || 0) + 1; mark('error'); }
      });
      mark('mounted');
    } catch (e) { mark('render-err:' + ((e && e.message) || e)); }
  }
  if (window.turnstile) { mount(); return; }
  var has = false;
  try { has = [].slice.call(document.scripts).some(function (s) { return (s.src || '').indexOf('challenges.cloudflare.com/turnstile') !== -1; }); } catch (e) {}
  if (!has) {
    var sc = document.createElement('script');
    sc.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
    sc.async = true;
    document.head.appendChild(sc);
  }
  var t0 = Date.now();
  (function loop() {
    if (window.turnstile) { mount(); return; }
    if (Date.now() - t0 > 15000) { mark('script-timeout'); return; }
    setTimeout(loop, 250);
  })();
})();
""".replace("__SITEKEY__", json.dumps(WB_SITEKEY))
        # Camoufox 下 page.evaluate 在隔离世界执行，看不到主世界的 window.turnstile；
        # 因此在主世界插入 inline script 完成加载/渲染，并通过共享 DOM 读取状态。
        page.evaluate("""(code) => {
            const s = document.createElement('script');
            s.textContent = code;
            document.head.appendChild(s);
        }""", code)
        end = time.time() + 20
        last = None
        while time.time() < end:
            try:
                st = page.evaluate("""() => {
                    const m = document.getElementById('wb-ts-status');
                    const d = document.getElementById('wb-ts-widget');
                    const r = d ? d.getBoundingClientRect() : null;
                    return {v: m ? m.getAttribute('data-v') : '', w: r ? r.width : 0, h: r ? r.height : 0};
                }""") or {}
            except Exception:
                st = {}
            last = st
            v = str(st.get("v") or "")
            if v.startswith("render-err") or v in ("script-timeout", "no-turnstile-api"):
                log(f"注入 Turnstile 组件结果: {v}")
                return False
            if st.get("w", 0) > 50 and st.get("h", 0) > 20:
                log(f"注入 Turnstile 组件结果: ok（{v or 'mounted'}）")
                return True
            time.sleep(0.5)
        log(f"注入 Turnstile 组件结果: timeout state={last}")
        return False
    except Exception as e:
        log(f"注入 Turnstile 组件异常: {e!r}", "WARN")
        return False


def solve_turnstile_for_api(page, identifier: str, timeout: int = 90) -> bool:
    try:
        if api_captcha_status_valid(page):
            log("启动验证码已有效，无需处理")
            return True
    except Exception:
        pass

    log("处理启动验证码（自注入 Turnstile 组件）...")
    if not ensure_turnstile_widget(page):
        log("自注入 Turnstile 失败，检查页面状态", "WARN")
        shot_now = take_screenshot(page, 99, "ts-inject-fail")
        return False
    time.sleep(3)
    frames_count = sum(1 for f in page.frames if "challenges.cloudflare.com" in (f.url or ""))
    ts_err = page.evaluate("() => window.__wbTokErr || 0")
    log(f"启动验证码初始状态: frames={frames_count}, errCount={ts_err}, url={page.url[:90]}")
    if not solve_turnstile(page, timeout_s=max(timeout, 90), tag="启动验证码"):
        # 即使 iframe solved 状态未检测到，再读一次 token 兜底
        tok = page.evaluate("() => window.__wbTok || (document.querySelector('input[name=\"cf-turnstile-response\"]') || {}).value || ''")
        if not tok or len(tok) < 20:
            return False

    token = page.evaluate("""() => {
        if (window.__wbTok && window.__wbTok.length > 20) return window.__wbTok;
        for (const inp of document.querySelectorAll('input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]')) {
            if (inp.value && inp.value.length > 20) return inp.value;
        }
        return '';
    }""")
    if not token:
        return False
    result = api_verify_captcha(page, identifier, token)
    log(f"验证 API 响应: {result.get('message') or result.get('error') or result}")
    ok = api_captcha_status_valid(page)
    if ok:
        log("✅ 启动验证已生效")
    return ok


# ====================== 广告页面处理 ======================
def _get_page_situation(page) -> str:
    try:
        current_url = page.url
        if "reward" in current_url or "venatus" in current_url:
            return "reward"
        return page.evaluate("""() => {
            const box = document.querySelector('.check-box');
            const title = document.querySelector('.check-title');
            if (box || (title && (title.textContent || '').toLowerCase().includes('adblocker'))) return 'adblocker';
            const body = (document.body && document.body.innerText || '').toLowerCase();
            if (body.includes('ad blocker detected') || body.includes('your ad blocker ate our ads') || body.includes('allow ads on wispbyte')) return 'adblocker';
            if (document.getElementById('embedWatchBtn') || document.getElementById('embedPlayBtn')) return 'reward';
            return 'unknown';
        }""") or "unknown"
    except Exception:
        return "unknown"


def _handle_adblocker_page(page) -> bool:
    try:
        ok = page.evaluate("""() => {
            const b1 = document.getElementById('recheck-btn');
            if (b1) { b1.click(); return true; }
            for (const b of document.querySelectorAll('button, a, [role="button"]')) {
                if ((b.innerText || b.textContent || '').trim().toLowerCase() === 'check again' && b.getBoundingClientRect().width > 0) {
                    b.click(); return true;
                }
            }
            return false;
        }""")
        log(f"广告拦截墙：已点击 'Check again' ({ok})")
        time.sleep(4)
        return True
    except Exception as e:
        log(f"点击 'Check again' 失败: {e}", "WARN")
        return False


def _wait_for_reward_btn_ready(page, timeout: int = 60) -> bool:
    log(f"等待广告视频加载就绪（最长 {timeout}s）...")
    start = time.time()
    last_log = 0
    while time.time() - start < timeout:
        try:
            result = page.evaluate("""() => {
                try {
                    const btn = document.getElementById('embedWatchBtn');
                    const panel = document.getElementById('embedPlayBtn');
                    if (!btn || !panel) return {ready: false, reason: 'no_element'};
                    if (getComputedStyle(panel).display === 'none') return {ready: false, reason: 'panel_hidden'};
                    return {ready: getComputedStyle(btn).display !== 'none' && getComputedStyle(btn).visibility !== 'hidden', reason: 'ok'};
                } catch (e) { return {ready: false, reason: 'js_error'}; }
            }""")
            if result and result.get("ready"):
                log("✅ 广告已就绪")
                return True
            if time.time() - last_log >= 15:
                log(f"广告加载中... [{int(time.time() - start)}s] reason={result.get('reason') if isinstance(result, dict) else '?'}")
                last_log = time.time()
        except Exception:
            pass
        time.sleep(2)
    log(f"⏰ 广告按钮等待超时 ({timeout}s)", "WARN")
    return False


def _click_watch_ad_btn(page) -> bool:
    try:
        ok = page.evaluate("() => { const b = document.getElementById('embedWatchBtn'); if (!b) return false; b.click(); return true; }")
        if ok:
            log("✅ 广告按钮点击成功")
            time.sleep(1)
            return True
    except Exception:
        pass
    log("❌ 广告按钮点击失败", "ERROR")
    return False


def _wait_for_ad_completion(page, identifier: str, timeout: int = 150) -> bool:
    safe_id = mask_server_id(identifier)
    start = time.time()
    console_path = f"/servers/{identifier}/console"
    last_log = 0
    # 广告播放期间辅助视频 play
    try:
        page.evaluate("() => { const v = document.querySelector('video'); if (v && v.paused) v.play().catch(()=>{}); }")
    except Exception:
        pass
    while time.time() - start < timeout:
        try:
            urls = [p.url for p in page.context.pages]
            current_url = page.url
            if any(("rewardDone=1" in u or console_path in u) for u in urls):
                log(f"✅ 广告完成: {safe_id}")
                return True
            st = page.evaluate("""() => {
                const s = document.getElementById('embedStatus');
                return s ? { visible: getComputedStyle(s).display !== 'none', text: s.textContent || '' } : { visible: false, text: '' };
            }""")
            if st and st.get("visible") and any(k in st["text"].lower() for k in ("starting", "saving", "returning", "session")):
                log(f"✅ 广告完成: {safe_id}")
                time.sleep(6)
                return True
            if time.time() - last_log >= 20:
                log(f"广告观看中... [{int(time.time() - start)}s]")
                last_log = time.time()
        except Exception:
            pass
        time.sleep(2)
    log(f"广告等待超时: {safe_id}", "WARN")
    return False


def _execute_reward_ad_watch(page, identifier: str) -> bool:
    current_url = page.url
    if "venatus" in current_url:
        has_embed = page.evaluate("() => !!(document.getElementById('embedWatchBtn') || document.getElementById('embedPlayBtn'))")
        if not has_embed:
            log("检测到 Venatus 中转广告页（无播放按钮），等待自动跳转（最长 150s）...")
            start = time.time()
            redirected = False
            while time.time() - start < 150:
                if page.url != current_url:
                    log(f"✅ Venatus 广告页已跳转: {page.url[:80]}")
                    redirected = True
                    break
                time.sleep(2)
            if not redirected:
                log("Venatus 广告页 150s 未跳转", "WARN")
            time.sleep(5)
            return True

    if not _wait_for_reward_btn_ready(page, timeout=60):
        path = page.evaluate("() => window.location.pathname") or ""
        if "/servers/" in path and "/console" in path:
            log("广告页面已自动跳转回控制台")
            return True
        log("广告按钮未就绪（可能无广告填充），交给验证码通道处理", "WARN")
        return True
    _click_watch_ad_btn(page)
    _wait_for_ad_completion(page, identifier, timeout=150)
    return True


AD_STEP_CLICK_JS = """() => {
    // 1. 优先点击 'Watch ad to continue' 按钮
    for (const b of document.querySelectorAll('button, a, [role="button"]')) {
        const t = (b.innerText || b.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase();
        const r = b.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) continue;
        if (t.includes('watch ad to continue') || t === 'watch ad' || t.includes('watch ad to')) {
            b.click();
            return 'text:' + t.slice(0, 40);
        }
    }
    // 2. 标准奖励页嵌入按钮（确保容器可见）
    const btn = document.getElementById('embedWatchBtn');
    const panel = document.getElementById('embedPlayBtn');
    if (btn && panel && getComputedStyle(panel).display !== 'none') {
        const r = btn.getBoundingClientRect();
        if (r.width > 0 && getComputedStyle(btn).display !== 'none') {
            btn.click();
            return 'embedWatchBtn';
        }
    }
    return null;
}"""


def run_ad_watch(page, identifier: str, budget_s: int = 130) -> bool:
    safe_id = mask_server_id(identifier)
    console_path = f"/servers/{identifier}/console"
    start = time.time()
    last_click = 0.0
    last_log = 0.0
    log(f"开始广告观看流程（最长 {budget_s}s）: {safe_id}")
    seen_pages = set()
    while time.time() - start < budget_s:
        try:
            open_pages = [p for p in page.context.pages if not p.is_closed()]
            # 新开的标签页切到前台，避免后台标签页被 Firefox 计时器节流卡住广告
            for p in open_pages:
                if id(p) not in seen_pages:
                    seen_pages.add(id(p))
                    try:
                        p.bring_to_front()
                        log(f"广告标签页聚焦: {p.url[:90]}")
                    except Exception:
                        pass
                    break

            urls = [p.url for p in open_pages]
            # 原 console 标签页或任一新开页回到 console 且不带 reward 参数
            if any((("rewardDone=1" in u) or (console_path in u and "reward" not in u)) for u in urls):
                log(f"✅ 广告完成（有标签页回到控制台/rewardDone）: {safe_id}")
                return True

            now = time.time()
            # 所有打开的标签页上都做静音播放视频 + 限频点击推进按钮
            for p in open_pages:
                try:
                    p.evaluate("""() => {
                        for (const v of document.querySelectorAll('video')) {
                            v.muted = true;
                            if (v.paused && v.readyState >= 1) { v.play().catch(()=>{}); }
                        }
                    }""")
                    if now - last_click >= 10:
                        clicked = p.evaluate(AD_STEP_CLICK_JS)
                        if clicked:
                            last_click = now
                            log(f"广告推进点击 [{p.url[:50]}]: {clicked}")
                except Exception:
                    pass

            # 若原页面已在控制台且服务器状态已启动，视为成功
            if console_path in page.url:
                st = str(api_server_status(page, identifier) or "").lower()
                if st in ("starting", "running", "booting", "installing"):
                    log(f"✅ 服务器已进入 {st}: {safe_id}")
                    return True

            if now - last_log >= 20:
                log(f"广告观看中... [{int(now - start)}s] tabs={len(open_pages)} urls={[u[:65] for u in urls]}")
                last_log = now
        except Exception as e:
            log(f"广告循环异常: {str(e)[:100]}", "WARN")
        time.sleep(2)
    log(f"广告观看超时: {safe_id}", "WARN")
    return False


def handle_reward_ad_flow(page, identifier: str, console_url: str) -> bool:
    ad_flow_timeout = 35
    start = time.time()
    last_situation = None
    saw_reward = False
    while time.time() - start < ad_flow_timeout:
        situation = _get_page_situation(page)
        if situation != last_situation:
            log(f"当前页面情况: {situation}")
            last_situation = situation
        if situation == "reward":
            saw_reward = True
            return run_ad_watch(page, identifier, budget_s=130)
        elif situation == "adblocker":
            _handle_adblocker_page(page)
            time.sleep(2)
            continue
        # 如果 URL 有 watch ad 中间页按钮也进入
        if not saw_reward and time.time() - start > 5:
            break
        time.sleep(1)
    # 兜底：若页面上存在 'Watch ad to continue' 也尝试跑一次
    if page.evaluate("() => (document.body.innerText || '').toLowerCase().includes('watch ad to continue')"):
        return run_ad_watch(page, identifier, budget_s=120)
    log("广告流程跳过（无广告）")
    return True


# ====================== 登录 & 服务器列表 ======================
def login(page, email: str, password: str) -> bool:
    log("访问登录页...")
    safe_goto(page, LOGIN_URL, timeout=60000)
    time.sleep(4)
    try:
        page.wait_for_selector("input#login-email", state="visible", timeout=15000)
        log("✅ 找到登录表单")
    except Exception:
        log("未找到登录表单，刷新重试...", "WARN")
        safe_goto(page, LOGIN_URL, timeout=60000)
        time.sleep(5)
        try:
            page.wait_for_selector("input#login-email", state="visible", timeout=10000)
        except Exception:
            log("仍然未找到登录表单", "ERROR")
            return False

    try:
        page.locator("input#login-email").first.fill(email, timeout=10000)
        page.locator("input#login-password").first.fill(password, timeout=10000)
    except Exception as e:
        log(f"登录表单填写异常: {e}", "ERROR")
        return False
    time.sleep(0.5)

    if not solve_turnstile(page, timeout_s=90, tag="登录 Turnstile"):
        log("登录 Turnstile 未通过", "ERROR")
        return False

    log("提交登录...")
    page.evaluate("""() => {
        const b = document.querySelector('button.auth-submit') || document.querySelector('button[type="submit"]');
        if (b) b.click();
    }""")
    log("等待跳转到仪表盘...")
    for _ in range(35):
        if "/dashboard" in page.url:
            break
        time.sleep(1)
    if "/dashboard" not in page.url:
        on_form = page.evaluate("() => { const el = document.querySelector('input#login-email'); return !!(el && el.getBoundingClientRect().width > 0); }")
        if on_form or page.url.rstrip("/") == LOGIN_URL:
            log(f"登录后未跳转: {page.url}", "ERROR")
            return False
    block_ads_modals(page)
    dismiss_guide_dialog(page)
    log("✅ 登录成功")
    return True


def get_servers(page) -> List[str]:
    for attempt in range(2):
        try:
            result = page.evaluate("""async () => {
                try {
                    const r = await fetch('/client/api/servers/status', { headers: { 'Accept': 'application/json' } });
                    const d = await r.json();
                    return d.servers ? d.servers.map(s => s.identifier) : [];
                } catch (e) { return []; }
            }""")
            if isinstance(result, list) and result:
                ids = [str(i) for i in result if i]
                log(f"获取到 {len(ids)} 台服务器: {[mask_server_id(i) for i in ids]}")
                return ids
        except Exception as e:
            log(f"fetch 请求失败: {e}", "WARN")
        if attempt == 0:
            time.sleep(6)
    try:
        dom_ids = page.evaluate("""() => [...document.querySelectorAll('[data-server-id], .server-card, .server-item')]
            .map(el => el.getAttribute('data-server-id') || el.id).filter(Boolean)""")
        if dom_ids:
            return list(dom_ids)
    except Exception:
        pass
    log("未能获取任何服务器", "ERROR")
    return []


# ====================== 服务器 API ======================
def api_server_action(page, identifier: str, action: str, retries=2) -> dict:
    for attempt in range(retries):
        try:
            result = page.evaluate("""async ({action, id}) => {
                try {
                    const r = await fetch('/client/api/server/' + action, {
                        method: 'POST', headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ serverId: id })
                    });
                    return await r.json();
                } catch (e) { return { error: e.message }; }
            }""", {"action": action, "id": identifier}) or {}
            if not result.get("error") and "successfully" in str(result.get("message", "")).lower():
                return result
            if "An internal server error" in str(result.get("error", "")) and attempt + 1 < retries:
                log(f"API {action} 500 错误，重试 {attempt + 1}/{retries}...", "WARN")
                time.sleep(10)
            else:
                log(f"API {action} 未成功: message={result.get('message')!r} error={result.get('error')!r}", "WARN")
                return result
        except Exception as e:
            log(f"API {action} 异常 ({attempt + 1}/{retries}): {e}", "WARN")
            time.sleep(8)
    return {"error": "API call failed after retries"}


def api_is_installing(page, identifier: str):
    try:
        return page.evaluate("""async (id) => {
            try {
                const r = await fetch('/client/api/server/isInstalling', {
                    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ serverId: id })
                });
                const d = await r.json();
                return d.isInstalling;
            } catch (e) { return null; }
        }""", identifier)
    except Exception:
        return None


def api_server_status(page, identifier: str):
    try:
        return page.evaluate("""async (id) => {
            try {
                const r = await fetch('/client/api/servers/status', { headers: { 'Accept': 'application/json' } });
                const d = await r.json();
                const s = (d.servers || []).find(x => x.identifier === id);
                return s ? s.current_state : null;
            } catch (e) { return null; }
        }""", identifier)
    except Exception:
        return None


# ====================== 电源按钮 & 重启 ======================
def click_power_button(page, timeout=8) -> str:
    end = time.time() + timeout
    while True:
        try:
            res = page.evaluate("""() => {
                const btns = [...document.querySelectorAll('button')].filter(b => b.getBoundingClientRect().width > 0 && !b.disabled);
                const hasSpan = (b, txt) => [...b.querySelectorAll('span')].some(s => (s.textContent || '').trim() === txt);
                for (const b of btns) if (b.className.includes('btn--secondary') && hasSpan(b, 'Restart')) { b.click(); return 'Restart'; }
                for (const b of btns) if (b.className.includes('btn--success') && hasSpan(b, 'Start')) { b.click(); return 'Start'; }
                for (const b of btns) if (hasSpan(b, 'Restart')) { b.click(); return 'Restart'; }
                for (const b of btns) if (hasSpan(b, 'Start')) { b.click(); return 'Start'; }
                const r1 = document.getElementById('restart-btn');
                if (r1) { r1.click(); return 'Restart'; }
                const r2 = document.getElementById('start-btn');
                if (r2) { r2.click(); return 'Start'; }
                for (const b of btns) if ((b.textContent || '').trim() === 'Restart') { b.click(); return 'Restart'; }
                for (const b of btns) if ((b.textContent || '').trim() === 'Start') { b.click(); return 'Start'; }
                return null;
            }""")
            if res:
                return res
        except Exception:
            pass
        if time.time() >= end:
            return ""
        time.sleep(0.5)


def wait_for_server_running(page, identifier: str, timeout: int = 240) -> bool:
    safe_id = mask_server_id(identifier)
    log(f"等待服务器 running（最长 {timeout}s）: {safe_id}")
    start = time.time()
    last_status, last_log = None, 0
    while time.time() - start < timeout:
        status = api_server_status(page, identifier)
        if status and "running" in str(status).lower():
            log(f"✅ 服务器 {safe_id} 状态: {status}")
            return True
        if status != last_status or time.time() - last_log >= 30:
            log(f"当前状态: {status or '未知'}，继续等待...")
            last_status, last_log = status, time.time()
        time.sleep(5)
    log("❌ 等待超时", "ERROR")
    return False


COOLDOWN_RE = re.compile(r"until (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) UTC")


def parse_cooldown(*texts) -> str:
    for t in texts:
        if t:
            m = COOLDOWN_RE.search(str(t))
            if m:
                return m.group(1)
    return ""


def cooldown_seconds_left(resume_str: str):
    try:
        return (datetime.strptime(resume_str, "%Y-%m-%d %H:%M") - datetime.utcnow()).total_seconds()
    except Exception:
        return None


def _cooldown_gate(page, identifier: str, resume: str) -> str:
    safe_id = mask_server_id(identifier)
    left = cooldown_seconds_left(resume)
    log(f"⏸ 平台 CPU 惩罚冷却中，解禁时间: {resume} UTC（约 {(left or 0) / 60:.0f} 分钟后）", "WARN")
    print(f"::warning title=Wispbyte CPU 惩罚冷却::服务器 {safe_id} 因 CPU 惩罚冷却至 {resume} UTC，本次跳过自动启动", flush=True)
    if left is not None and 0 < left <= 25 * 60:
        wait_s = int(left) + 30
        log(f"冷却不足 25 分钟，等待 {wait_s} 秒后自动重试启动...", "WARN")
        time.sleep(wait_s)
        result = api_server_action(page, identifier, "start", retries=1)
        if not result.get("error") and "successfully" in str(result.get("message", "")).lower():
            return "ok"
        resume = parse_cooldown(result.get("error"), result.get("message")) or resume
        print(f"::warning title=Wispbyte CPU 惩罚冷却::服务器 {safe_id} 再次冷却至 {resume} UTC，跳过", flush=True)
    log(f"⏸ 服务器 {safe_id} 本次跳过（解禁 {resume} UTC）", "WARN")
    return "deferred"


def restart_server(page, identifier: str) -> str:
    console_url = CONSOLE_URL_TEMPLATE.format(identifier=identifier)
    safe_id = mask_server_id(identifier)
    log("─" * 40)
    log(f"重启服务器: {safe_id}")
    log("─" * 40)

    safe_goto(page, console_url)
    time.sleep(5)
    block_ads_modals(page)
    dismiss_guide_dialog(page)

    btn_name = click_power_button(page, timeout=8)
    if btn_name:
        log(f"✅ 已点击 {btn_name} 按钮，触发广告/启动流程")
    else:
        log("未找到 Start/Restart 按钮，直接调用 API restart 保底...", "WARN")
        result = api_server_action(page, identifier, "restart", retries=2)
        msg = str(result.get("message", result))
        if not result.get("error") and "successfully" in msg.lower():
            return "ok" if wait_for_server_running(page, identifier) else "fail"
        cd = parse_cooldown(result.get("error"), result.get("message"))
        if cd:
            st = _cooldown_gate(page, identifier, cd)
            if st == "ok":
                return "ok" if wait_for_server_running(page, identifier) else "fail"
            return "deferred"

    time.sleep(3)
    handle_reward_ad_flow(page, identifier, console_url)

    safe_goto(page, console_url)
    time.sleep(3)
    block_ads_modals(page)
    dismiss_guide_dialog(page)

    log(f"等待安装完成（最多 30s）: {safe_id}")
    install_start = time.time()
    while time.time() - install_start < 30:
        if api_is_installing(page, identifier) is False:
            log("✅ 安装完成")
            break
        time.sleep(5)

    api_success = False
    pre_status = str(api_server_status(page, identifier) or "").lower()
    if any(s in pre_status for s in ("running", "starting", "booting", "installing")):
        log(f"服务器已处于 {pre_status}，跳过 API 启动")
        api_success = True

    captcha_solve_attempts = 0
    for _ in range(2):
        if api_success:
            break
        for action in ("restart", "start"):
            result = api_server_action(page, identifier, action, retries=2)
            msg = str(result.get("message", result))
            if not result.get("error") and "successfully" in msg.lower():
                log(f"API {action} 成功")
                api_success = True
                break
            cd = parse_cooldown(result.get("error"), result.get("message"))
            if cd:
                st = _cooldown_gate(page, identifier, cd)
                if st == "ok":
                    api_success = True
                    break
                return "deferred"
            if ("CAPTCHA" in str(result.get("error", "")) or "captcha" in str(result.get("message", "")).lower()) and captcha_solve_attempts < 2:
                captcha_solve_attempts += 1
                log("API 报验证码门槛，补过 Turnstile 后重试...", "WARN")
                if solve_turnstile_for_api(page, identifier, timeout=45):
                    r2 = api_server_action(page, identifier, action, retries=1)
                    if not r2.get("error") and "successfully" in str(r2.get("message", "")).lower():
                        log(f"API {action} 成功（验证码补过后）")
                        api_success = True
                        break
        if not api_success:
            time.sleep(5)

    if wait_for_server_running(page, identifier, timeout=90):
        return "ok"

    log("启动保底 UI 方案...")
    safe_goto(page, console_url)
    time.sleep(3)
    block_ads_modals(page)
    dismiss_guide_dialog(page)
    if click_power_button(page, timeout=5):
        time.sleep(3)
        handle_reward_ad_flow(page, identifier, console_url)
        safe_goto(page, console_url)
        time.sleep(3)
        if wait_for_server_running(page, identifier, timeout=90):
            return "ok"
    # 最后仍因 CAPTCHA 受阻时再尝试一次验证码通道
    result = api_server_action(page, identifier, "start", retries=1)
    if "CAPTCHA" in str(result.get("error", "")):
        if solve_turnstile_for_api(page, identifier, timeout=40):
            api_server_action(page, identifier, "start", retries=1)
            if wait_for_server_running(page, identifier, timeout=60):
                return "ok"
    log(f"❌ 服务器 {safe_id} 启动失败", "ERROR")
    return "fail"


# ====================== 账号处理 ======================
def _process_account_once(idx: int, email: str, password: str, tg_token: str, tg_chat: str) -> str:
    # Wispbyte 靠广告盈利，内置 uBlock Origin 会触发它的 "Your ad blocker ate our ads" 拦截墙
    with Camoufox(headless=False, humanize=True, geoip=True, locale="en-US",
                  exclude_addons=[DefaultAddons.UBO], i_know_what_im_doing=True) as browser:
        page = browser.new_page()
        # 自动关闭 alert 弹窗，避免阻塞 WebDriver 会话
        page.on("dialog", lambda d: d.accept())
        page.set_default_timeout(30000)
        try:
            if not login(page, email, password):
                send_tg_photo(tg_token, tg_chat, take_screenshot(page, idx, "login-fail"), f"❌ 登录失败\n账号: {email}\n\nWispbyte Auto Restart")
                return "login_fail"
            servers = get_servers(page)
            if not servers:
                send_tg_photo(tg_token, tg_chat, take_screenshot(page, idx, "no-server"), f"❌ 未找到服务器\n账号: {email}\n\nWispbyte Auto Restart")
                return "partial_fail"
            failed = deferred = 0
            for si, server_id in enumerate(servers, start=1):
                console_url = CONSOLE_URL_TEMPLATE.format(identifier=server_id)
                safe_goto(page, console_url)
                time.sleep(5)
                block_ads_modals(page)
                dismiss_guide_dialog(page)
                if has_console_connection_error(page):
                    log(f"❌ 控制台连接错误，跳过: {mask_server_id(server_id)}")
                    send_tg_photo(tg_token, tg_chat, take_screenshot(page, idx, f"console-error-{si}"),
                                  f"⚠️ 控制台连接错误，跳过重启\n\n账号: {email}\n服务器: {server_id}\n\nWispbyte Auto Restart")
                    failed += 1
                    continue
                status = restart_server(page, server_id)
                if status == "deferred":
                    deferred += 1
                elif status != "ok":
                    failed += 1
                suffix = f"done-{si}" if len(servers) > 1 else "done"
                shot = take_screenshot(page, idx, suffix)
                icon, text = ("✅", "重启成功") if status == "ok" else (("⏸", "平台 CPU 惩罚冷却，跳过（解禁后自动补启）") if status == "deferred" else ("❌", "重启失败"))
                send_tg_photo(tg_token, tg_chat, shot, f"{icon} {text}\n\n账号: {email}\n服务器: {server_id}\n\nWispbyte Auto Restart")
            log(f"账号 {idx} 处理完成: 共 {len(servers)} 台，冷却跳过 {deferred} 台，失败 {failed} 台")
            return "ok" if failed == 0 else "partial_fail"
        except Exception as e:
            log(f"账号 {idx} 处理异常: {e}", "ERROR")
            send_tg_photo(tg_token, tg_chat, take_screenshot(page, idx, "exception"), f"❌ 脚本异常\n账号: {email}\n信息: {str(e)[:200]}\n\nWispbyte Auto Restart")
            return "exception"
        finally:
            try:
                page.close()
            except Exception:
                pass


def process_account(idx: int, email: str, password: str, tg_token: str, tg_chat: str) -> bool:
    log("=" * 50)
    log(f"开始处理账号 {idx} | {mask_email(email)}")
    log("=" * 50)
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        if attempt > 1:
            log(f"账号 {idx} 第 {attempt}/{max_attempts} 次尝试（新会话 + 新 IP）...", "WARN")
            restart_warp()
            time.sleep(5)
        status = _process_account_once(idx, email, password, tg_token, tg_chat)
        if status == "ok":
            return True
        if status == "partial_fail":
            return False
        log(f"账号 {idx} 本次结果: {status}", "WARN")
    return False


def load_accounts() -> List[Tuple[str, str]]:
    accounts = []
    for i in range(1, 6):
        raw = os.environ.get(f"WISPBYTE_{i}")
        if not raw:
            continue
        parts = raw.split("-----", 1)
        if len(parts) >= 2:
            email, password = parts[0].strip(), parts[1].strip()
            if email and password:
                accounts.append((email, password))
                log(f"加载账号 WISPBYTE_{i}: {mask_email(email)}")
            else:
                log(f"WISPBYTE_{i} 格式不正确", "WARN")
        else:
            log(f"WISPBYTE_{i} 格式错误", "WARN")
    return accounts


def parse_target_emails(raw: str) -> List[str]:
    if not raw or not raw.strip():
        return []
    seen, result = set(), []
    for part in raw.split(","):
        email = part.strip().lower()
        if email and "@" in email and email not in seen:
            seen.add(email)
            result.append(email)
    return result


def main():
    tg_token = os.environ.get("TG_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TG_CHAT_ID", "").strip()
    all_accounts = load_accounts()
    if not all_accounts:
        log("未找到任何有效账号", "ERROR")
        sys.exit(1)

    target_emails = parse_target_emails(os.environ.get("INPUT_ACCOUNTS", "").strip())
    if target_emails:
        emap = {email.lower(): (idx, email, pw) for idx, (email, pw) in enumerate(all_accounts, 1)}
        selected = [emap[t] for t in target_emails if t in emap]
        if not selected:
            log("指定的邮箱全部无效", "ERROR")
            sys.exit(1)
    else:
        selected = [(idx, email, pw) for idx, (email, pw) in enumerate(all_accounts, 1)]
        log("未指定账号，运行全部账号")

    all_ok = True
    for order, (idx, email, password) in enumerate(selected):
        if order > 0:
            restart_warp()
        all_ok = process_account(idx, email, password, tg_token, tg_chat) and all_ok
        if order < len(selected) - 1:
            time.sleep(5)
    if all_ok:
        log("所有账号处理完毕")
        sys.exit(0)
    log("部分账号/服务器处理失败，请检查日志与截图", "ERROR")
    sys.exit(1)


if __name__ == "__main__":
    main()
