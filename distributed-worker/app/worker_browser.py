from __future__ import annotations

import os
import platform
from dataclasses import dataclass
from pathlib import Path


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except Exception:
        return default


def browser_mode() -> str:
    raw = (os.getenv("KS_WORKER_BROWSER_MODE") or "").strip().lower()
    if raw:
        return raw
    if platform.system() == "Windows":
        return "local-chrome"
    return "playwright"


def locate_local_chrome() -> str | None:
    explicit = (os.getenv("KS_WORKER_CHROME_PATH") or "").strip()
    if explicit and Path(explicit).exists():
        return explicit

    candidates = [
        os.path.join(os.getenv("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.getenv("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.getenv("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


@dataclass
class BrowserSession:
    browser: object
    context: object
    page: object
    close_browser: bool = True

    async def close(self) -> None:
        try:
            await self.context.close()
        except Exception:
            pass
        if self.close_browser:
            try:
                await self.browser.close()
            except Exception:
                pass


async def open_browser_session(playwright, *, locale: str = "es-ES", user_agent: str = DEFAULT_USER_AGENT):
    mode = browser_mode()
    slow_mo = max(0, _env_int("KS_WORKER_BROWSER_SLOWMO_MS", 0))

    if mode == "local-chrome":
        chrome_path = locate_local_chrome()
        headless = os.getenv("KS_WORKER_HEADLESS", "0").strip().lower() in {"1", "true", "yes", "y"}
        launch_kwargs = {
            "headless": headless,
            "slow_mo": slow_mo,
            "args": ["--start-maximized"] if not headless else [],
        }
        if chrome_path:
            launch_kwargs["executable_path"] = chrome_path
        else:
            launch_kwargs["channel"] = "chrome"

        browser = await playwright.chromium.launch(**launch_kwargs)
        context = await browser.new_context(locale=locale, user_agent=user_agent, viewport=None)
        page = await context.new_page()
        return BrowserSession(browser=browser, context=context, page=page, close_browser=True)

    import asyncio as _asyncio
    import subprocess as _subprocess
    import sys as _sys

    headless = os.getenv("KS_WORKER_HEADLESS", "1").strip().lower() in {"1", "true", "yes", "y"}

    async def _install_browsers_async() -> None:
        print("[worker_browser] Instalando Chromium para Playwright (primera vez)...", flush=True)
        for module in ("playwright", "patchright"):
            try:
                proc = await _asyncio.create_subprocess_exec(
                    _sys.executable, "-m", module, "install", "chromium",
                    stdout=_asyncio.subprocess.PIPE,
                    stderr=_asyncio.subprocess.STDOUT,
                )
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    print(f"[{module}] {line.decode('utf-8', errors='ignore').rstrip()}", flush=True)
                await proc.wait()
            except Exception as _e:
                print(f"[worker_browser] {module} install: {_e}", flush=True)
        print("[worker_browser] Instalacion completada.", flush=True)

    try:
        browser = await _asyncio.wait_for(
            playwright.chromium.launch(headless=headless, slow_mo=slow_mo),
            timeout=30.0,
        )
    except Exception as _launch_err:
        err_str = str(_launch_err)
        if "Executable doesn't exist" in err_str or isinstance(_launch_err, _asyncio.TimeoutError):
            await _install_browsers_async()
            browser = await playwright.chromium.launch(headless=headless, slow_mo=slow_mo)
        else:
            raise

    context = await browser.new_context(locale=locale, user_agent=user_agent)
    page = await context.new_page()
    return BrowserSession(browser=browser, context=context, page=page, close_browser=True)