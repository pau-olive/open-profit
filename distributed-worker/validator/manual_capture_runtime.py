from __future__ import annotations

import asyncio
import json
import re
from typing import Any


def manual_pause_storage_key(base_domain: str) -> str:
    safe = re.sub(r"[^a-z0-9._-]+", "_", (base_domain or "").lower()).strip("_") or "site"
    return f"ks_manual_pause_{safe}"


def manual_load_more_selector_key(base_domain: str) -> str:
    safe = re.sub(r"[^a-z0-9._-]+", "_", (base_domain or "").lower()).strip("_") or "site"
    return f"ks_manual_load_more_selector_{safe}"


async def read_manual_load_more_selector(cdp: Any, base_domain: str) -> str:
    key = manual_load_more_selector_key(base_domain)
    js = f"""
(function() {{
    try {{
        var val = sessionStorage.getItem({json.dumps(key)}) || '';
        return String(val || '').trim();
    }} catch (e) {{
        return '';
    }}
}})()
"""
    try:
        val = await cdp.eval_js(js, timeout=4)
        return str(val or "").strip()
    except Exception:
        return ""


async def is_manual_paused(cdp: Any, base_domain: str) -> bool:
    key = manual_pause_storage_key(base_domain)
    js = f"""
(function() {{
    try {{
        var raw = String(sessionStorage.getItem({json.dumps(key)}) || '').toLowerCase();
        return raw === '1' || raw === 'true' || raw === 'yes' || raw === 'on';
    }} catch (e) {{
        return false;
    }}
}})()
"""
    try:
        return bool(await cdp.eval_js(js, timeout=4))
    except Exception:
        return False


async def maybe_wait_if_paused(cdp: Any, base_domain: str, label: str = "ciclo") -> None:
    warned = False
    while await is_manual_paused(cdp, base_domain):
        if not warned:
            print(f"    [pause] Pausado por usuario en {label}. Esperando reanudar...")
            warned = True
        await asyncio.sleep(1.0)


def manual_capture_storage_key(base_domain: str, session_id: str | None = None) -> str:
    safe = re.sub(r"[^a-z0-9._-]+", "_", (base_domain or "").lower()).strip("_") or "site"
    suffix = ""
    if session_id:
        suffix = f"_{re.sub(r'[^a-zA-Z0-9._-]+', '_', str(session_id)).strip('_')}"
    return f"ks_manual_capture_{safe}{suffix}"


def manual_play_storage_key(base_domain: str, session_id: str | None = None) -> str:
    safe = re.sub(r"[^a-z0-9._-]+", "_", (base_domain or "").lower()).strip("_") or "site"
    suffix = ""
    if session_id:
        suffix = f"_{re.sub(r'[^a-zA-Z0-9._-]+', '_', str(session_id)).strip('_')}"
    return f"ks_manual_play_{safe}{suffix}"


def manual_indicators_storage_key(base_domain: str, session_id: str | None = None) -> str:
    safe = re.sub(r"[^a-z0-9._-]+", "_", (base_domain or "").lower()).strip("_") or "site"
    suffix = ""
    if session_id:
        suffix = f"_{re.sub(r'[^a-zA-Z0-9._-]+', '_', str(session_id)).strip('_')}"
    return f"ks_manual_indicators_{safe}{suffix}"


async def reset_manual_capture_state(cdp: Any, base_domain: str, session_id: str | None = None) -> None:
    play_key = manual_play_storage_key(base_domain, session_id=session_id)
    capture_key = manual_capture_storage_key(base_domain, session_id=session_id)
    indicators_key = manual_indicators_storage_key(base_domain, session_id=session_id)
    play_prefix = manual_play_storage_key(base_domain)
    capture_prefix = manual_capture_storage_key(base_domain)
    load_more_key = manual_load_more_selector_key(base_domain)
    js = f"""
(function() {{
    try {{
        var panelId = '__ks_manual_capture_panel__';
        var panel = document.getElementById(panelId);
        if (panel && panel.parentNode) {{
            panel.parentNode.removeChild(panel);
        }}

        var keys = [];
        for (var i = 0; i < sessionStorage.length; i++) {{
            var k = sessionStorage.key(i);
            if (k) keys.push(String(k));
        }}
        for (var j = 0; j < keys.length; j++) {{
            var key = keys[j];
            if (key.indexOf({json.dumps(play_prefix)}) === 0 || key.indexOf({json.dumps(capture_prefix)}) === 0) {{
                sessionStorage.removeItem(key);
            }}
        }}

        sessionStorage.removeItem({json.dumps(play_key)});
        sessionStorage.removeItem({json.dumps(capture_key)});
        sessionStorage.removeItem({json.dumps(indicators_key)});
        sessionStorage.removeItem({json.dumps(indicators_key + '_asked')});
        sessionStorage.removeItem({json.dumps(load_more_key)});
        return true;
    }} catch (e) {{
        return false;
    }}
}})()
"""
    try:
        await cdp.eval_js(js, timeout=4)
    except Exception:
        pass


async def read_manual_captured_urls(cdp: Any, base_domain: str, session_id: str | None = None) -> list[str]:
    capture_key = manual_capture_storage_key(base_domain, session_id=session_id)
    play_key = manual_play_storage_key(base_domain, session_id=session_id)
    js = f"""
(function() {{
    try {{
        var raw = sessionStorage.getItem({json.dumps(capture_key)}) || '[]';
        var arr = JSON.parse(raw);
        if (!Array.isArray(arr)) arr = [];
        sessionStorage.removeItem({json.dumps(play_key)});
        return arr.filter(function(v) {{ return typeof v === 'string' && v; }});
    }} catch (e) {{
        return [];
    }}
}})()
"""
    try:
        data = await cdp.eval_js(js, timeout=6)
        if not isinstance(data, list):
            return []
        uniq: list[str] = []
        seen: set[str] = set()
        for item in data:
            s = str(item or "").strip()
            if not s:
                continue
            s = s.rstrip("/")
            if s in seen:
                continue
            seen.add(s)
            uniq.append(s)
        return uniq
    except Exception:
        return []


async def read_manual_indicator_selectors(
    cdp: Any,
    base_domain: str,
    session_id: str | None = None,
) -> dict[str, str]:
    indicators_key = manual_indicators_storage_key(base_domain, session_id=session_id)
    js = f"""
(function() {{
    try {{
        var raw = sessionStorage.getItem({json.dumps(indicators_key)}) || '';
        if (!raw) return {{}};
        var obj = JSON.parse(raw);
        if (!obj || typeof obj !== 'object') return {{}};
        return {{
            sel_nombre: String(obj.sel_nombre || '').trim(),
            sel_precio: String(obj.sel_precio || '').trim(),
            sel_imagen: String(obj.sel_imagen || '').trim(),
            sel_precio_ficha: String(obj.sel_precio_ficha || '').trim(),
            next_page_selector: String(obj.next_page_selector || '').trim()
        }};
    }} catch (e) {{
        return {{}};
    }}
}})()
"""
    try:
        data = await cdp.eval_js(js, timeout=4)
        if not isinstance(data, dict):
            return {}
        return {
            "sel_nombre": str(data.get("sel_nombre") or "").strip(),
            "sel_precio": str(data.get("sel_precio") or "").strip(),
            "sel_imagen": str(data.get("sel_imagen") or "").strip(),
            "sel_precio_ficha": str(data.get("sel_precio_ficha") or "").strip(),
            "next_page_selector": str(data.get("next_page_selector") or "").strip(),
        }
    except Exception:
        return {}
