from __future__ import annotations
"""
CDP-клиент (Chrome DevTools Protocol), заточенный под ИСПОЛЬЗОВАНИЕ ТЕКУЩЕЙ ВКЛАДКИ,
чтобы при переходе на страницу поставщика и вкладку «联系方式» НЕ открывалась новая вкладка.

Основное отличие от прежней версии: cdp_fetch_contacts_html(..., reuse_current=True)
всегда берёт последнюю имеющуюся вкладку Chrome и НАВИГИРУЕТ её, вместо /json/new.

Экспорт:
- cdp_open_or_navigate(url) -> ws_url                   # общий помощник (может создать новую вкладку)
- cdp_force_navigate(ws_url, url, wait_ms=1200) -> None
- cdp_get_html(ws_url, wait_ms=1200) -> str
- cdp_fetch_contacts_html(supplier_url, wait_ms=2500, reuse_current=True) -> str

Требуется запустить Chrome:
  chrome.exe --remote-debugging-port=9222 --user-data-dir="<профиль>" --remote-allow-origins=http://127.0.0.1:9222

Зависимости: requests, websocket-client
"""
import json
import time
import os
from urllib.parse import urlparse, quote
from typing import Optional, Dict, Any, List

import requests
from websocket import create_connection

CDP_HOST = os.environ.get("CDP_HOST", "http://127.0.0.1:9222")

# ---------------- low-level ----------------

def _get_targets() -> List[Dict[str, Any]]:
    r = requests.get(f"{CDP_HOST}/json", timeout=5)
    r.raise_for_status()
    return r.json()


def _open_new_tab(url: str) -> str:
    r = requests.get(f"{CDP_HOST}/json/new?{quote(url, safe='')}", timeout=5)
    r.raise_for_status()
    return r.json()["webSocketDebuggerUrl"]


def _pick_recent_page_ws() -> Optional[str]:
    pages = [t for t in _get_targets() if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    if not pages:
        return None
    return pages[-1]["webSocketDebuggerUrl"]  # самая последняя вкладка


def _pick_same_host_ws(url: str) -> Optional[str]:
    host = urlparse(url).netloc
    for t in _get_targets():
        if t.get("type") != "page":
            continue
        if host and host in (t.get("url") or ""):
            return t.get("webSocketDebuggerUrl")
    return None


def _ws(ws_url: str):
    # некоторые сборки Chrome требуют Origin
    return create_connection(ws_url, origin="http://127.0.0.1:9222", timeout=10)

_seq = 0


def _send(ws, method: str, params: Optional[dict] = None):
    global _seq
    _seq += 1
    ws.send(json.dumps({"id": _seq, "method": method, "params": params or {}}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == _seq:
            return msg.get("result")


def _eval(ws, js: str):
    res = _send(ws, "Runtime.evaluate", {"expression": js, "returnByValue": True})
    return (res or {}).get("result", {}).get("value")

# ---------------- public helpers ----------------

def cdp_open_or_navigate(url: str) -> str:
    """Возвращает ws текущей вкладки на том же хосте, иначе создаёт новую и навигирует её."""
    ws_url = _pick_same_host_ws(url) or _pick_recent_page_ws()
    if not ws_url:
        ws_url = _open_new_tab(url)
    cdp_force_navigate(ws_url, url, wait_ms=1200)
    return ws_url


def cdp_force_navigate(ws_url: str, url: str, wait_ms: int = 1200) -> None:
    ws = _ws(ws_url)
    try:
        _send(ws, "Page.enable")
        _send(ws, "Runtime.enable")
        _send(ws, "Page.navigate", {"url": url})
        time.sleep(max(0, wait_ms) / 1000)
    finally:
        ws.close()


def cdp_get_html(ws_url: str, wait_ms: int = 1200) -> str:
    ws = _ws(ws_url)
    try:
        _send(ws, "Runtime.enable")
        time.sleep(max(0, wait_ms) / 1000)
        return _eval(ws, "document.documentElement.outerHTML") or ""
    finally:
        ws.close()

# ---------------- contacts flow (NO NEW TAB) ----------------

def _click_contacts(ws) -> str:
    js = r"""
    (() => {
      function clickBySelectors(arr){
        for (const sel of arr){
          const el = document.querySelector(sel);
          if (el){ try{el.scrollIntoView({block:'center'});}catch(e){}; try{el.click();}catch(e){}; return 'sel:'+sel; }
        }
        return '';
      }
      let r = clickBySelectors(['li.contactinfo a','a.contactinfo','a[href*="contactinfo"]','a[href*="contact"]']);
      if (r) return r;
      const el = Array.from(document.querySelectorAll('a,li,button,span,div')).find(x => (x.textContent||'').trim().includes('联系方式'));
      if (el){ try{el.scrollIntoView({block:'center'});}catch(e){}; try{el.click();}catch(e){}; return 'text:联系方式'; }
      return 'not-found';
    })();
    """
    r = _eval(ws, js)
    return r or ''


def _wait_keyword(ws_url: str, keyword: str, timeout_ms: int = 5000) -> str:
    t0 = time.time(); html = ''
    while (time.time() - t0) * 1000 < timeout_ms:
        html = cdp_get_html(ws_url, wait_ms=300)
        if keyword in html:
            break
    return html


def cdp_fetch_contacts_html(supplier_url: str, wait_ms: int = 2500, reuse_current: bool = True) -> str:
    """Открывает страницу поставщика, кликает «联系方式» и возвращает HTML.
    Если reuse_current=True — НИКОГДА не создаёт новую вкладку, всегда переиспользует последнюю существующую.
    """
    if reuse_current:
        ws_url = _pick_recent_page_ws()
        if not ws_url:
            # нет ни одной вкладки — придётся открыть одну (однократно)
            ws_url = _open_new_tab("about:blank")
        cdp_force_navigate(ws_url, supplier_url, wait_ms=1200)
    else:
        ws_url = cdp_open_or_navigate(supplier_url)

    ws = _ws(ws_url)
    try:
        _send(ws, "Page.enable"); _send(ws, "Runtime.enable")
        hit = _click_contacts(ws)
        time.sleep(max(0, wait_ms) / 1000)
    finally:
        ws.close()

    html = _wait_keyword(ws_url, "联系方式", timeout_ms=5000)
    if not html:
        html = cdp_get_html(ws_url, wait_ms=500)
    return html or ""


__all__ = [
    'cdp_open_or_navigate', 'cdp_force_navigate', 'cdp_get_html', 'cdp_fetch_contacts_html'
]
