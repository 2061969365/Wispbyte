#!/usr/bin/env python3
"""Read-only panel probe for CPU calibration.

Reuses the proven Selenium login from scripts/main.py, then dumps the RAW panel
numbers so we can see exactly how Wispbyte meters CPU:

  - GET /client/api/servers/status  (full JSON, unmasked keys)
  - the console page's own stats values
  - account/store limits that the panel exposes

Nothing is started, stopped or rotated. Output goes to output/panel.jsonl
(one sample per --samples iteration) plus output/panel-raw.json for keys.
"""

import os
import sys
import json
import time
import argparse
import tempfile
from pathlib import Path

from seleniumbase import SB

sys.path.insert(0, str(Path(__file__).parent))
from main import (  # noqa: E402
    login,
    block_ads_modals,
    dismiss_guide_dialog,
    CONSOLE_URL_TEMPLATE,
    OUTPUT_DIR,
    log,
    mask_email,
    load_accounts,
)

OUT_DIR = OUTPUT_DIR.parent
OUT_DIR.mkdir(parents=True, exist_ok=True)

STATUS_JS = """
var callback = arguments[arguments.length - 1];
fetch('/client/api/servers/status', { method: 'GET', headers: { 'Accept': 'application/json' } })
  .then(function (r) { return r.json(); })
  .then(function (d) { callback(d); })
  .catch(function (e) { callback({ error: String(e) }); });
"""

# The console renders live usage; scrape what a human would read on screen.
DOM_JS = """
var _r = (function () {
  try {
    var out = { stats: null, rows: [] };
    var head = document.querySelector('.srv-head__stats');
    if (head) out.stats = (head.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 200);
    var cells = document.querySelectorAll('.srv-row, .server-row, tbody tr');
    for (var i = 0; i < cells.length && i < 10; i++) {
      var t = (cells[i].textContent || '').replace(/\\s+/g, ' ').trim();
      if (t) out.rows.push(t.slice(0, 200));
    }
    return out;
  } catch (e) { return { error: String(e) }; }
})();
"""


def deep_keys(obj, prefix="", depth=0, out=None):
    """Collect dotted key paths so we can see every field the panel exposes."""
    if out is None:
        out = set()
    if depth > 4:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else k
            out.add(p)
            deep_keys(v, p, depth + 1, out)
    elif isinstance(obj, list) and obj:
        deep_keys(obj[0], prefix + "[]", depth + 1, out)
    return out


def pick(obj, key):
    """Find a key anywhere in a nested structure (first match)."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = pick(v, key)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = pick(v, key)
            if r is not None:
                return r
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=6)
    ap.add_argument("--interval", type=int, default=10)
    args = ap.parse_args()

    accounts = load_accounts()
    if not accounts:
        log("未配置账号 secrets", "ERROR")
        sys.exit(1)
    email, password = accounts[0]
    log(f"使用账号 {mask_email(email)} 做只读探测（不重启任何服务器）")

    samples = []
    raw_dump = None

    user_data_dir = tempfile.mkdtemp(prefix="wisp_probe_")
    with SB(uc=True, test=True, locale="en", headed=False,
            user_data_dir=user_data_dir,
            chromium_arg="--disable-blink-features=AutomationControlled") as sb:
        if not login(sb, email, password):
            log("登录失败", "ERROR")
            sys.exit(2)

        first = sb.execute_async_script(STATUS_JS)
        raw_dump = first
        keys = sorted(deep_keys(first))
        log(f"servers/status 暴露字段（{len(keys)} 个）:")
        for k in keys:
            log(f"  {k}")

        # Identify the CPU/RAM field names actually in use.
        for name in ("cpu_absolute", "cpu_limit", "memory_bytes", "memory_limit",
                     "disk_bytes", "current_state", "limits", "resources"):
            v = pick(first, name)
            if v is not None:
                log(f"字段 {name} = {v!r}")

        servers = (first or {}).get("servers") or []
        identifier = None
        if servers and isinstance(servers[0], dict):
            identifier = servers[0].get("identifier")

        for i in range(args.samples):
            data = sb.execute_async_script(STATUS_JS)
            srv = (data or {}).get("servers") or []
            row = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            if srv:
                s = srv[0]
                row.update({
                    "identifier": s.get("identifier"),
                    "state": s.get("current_state"),
                    "cpu_absolute": s.get("cpu_absolute"),
                    "cpu_limit": pick(s, "cpu_limit") or pick(s, "cpu"),
                    "memory_bytes": s.get("memory_bytes"),
                    "memory_limit": pick(s, "memory"),
                })
            samples.append(row)
            log(f"采样 {i + 1}/{args.samples}: cpu_absolute={row.get('cpu_absolute')} "
                f"limit={row.get('cpu_limit')} state={row.get('state')}")
            if i < args.samples - 1:
                time.sleep(args.interval)

        # One look at the console DOM to compare against the API number.
        if identifier:
            url = CONSOLE_URL_TEMPLATE.format(identifier=identifier)
            sb.get(url)
            time.sleep(6)
            block_ads_modals(sb)
            dismiss_guide_dialog(sb)
            dom = sb.execute_script(DOM_JS)
            log(f"控制台 DOM 显示: {json.dumps(dom, ensure_ascii=False)[:400]}")
            raw_dump = {"status": raw_dump, "dom": dom}

    with open(OUT_DIR / "panel.jsonl", "w", encoding="utf-8") as f:
        for row in samples:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    with open(OUT_DIR / "panel-raw.json", "w", encoding="utf-8") as f:
        json.dump(raw_dump, f, ensure_ascii=False, indent=2)

    log(f"写入 {OUT_DIR / 'panel.jsonl'} 与 panel-raw.json（{len(samples)} 条）")


if __name__ == "__main__":
    main()
