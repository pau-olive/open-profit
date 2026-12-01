# requirements: playwright
# tier: 2
# domain: bygghemma.se
import asyncio, json, sys, re
from playwright.async_api import async_playwright
from urllib.parse import urljoin

SEL_CONTAINER = "a.product-card"
SEL_NOMBRE = "a.product-card"
SEL_PRECIO = "a.product-card"
SEL_IMAGEN = "img"
SEL_URL = "a"

async def scrape(url):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox","--disable-dev-shm-usage"])
        ctx = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 900},
        )
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=35000)
        await page.wait_for_timeout(2500)
        productos = []
        items = page.locator(SEL_CONTAINER)
        count = await items.count()
        for i in range(min(count, 80)):
            try:
                item = items.nth(i)
                # Bygghemma stores name and price as data attributes on the <a> card itself
                nombre = (await item.get_attribute("data-cnstrc-item-name") or "").strip()
                if not nombre:
                    # fallback: try inner text of any heading
                    try: nombre = (await item.locator("h2,h3,p").first.inner_text(timeout=2000)).strip()
                    except: pass
                if not nombre: continue
                precio_raw = await item.get_attribute("data-cnstrc-item-price") or ""
                precio = precio_raw.strip() if precio_raw else ""
                imagen = ""
                try: imagen = await item.locator(SEL_IMAGEN).first.get_attribute("src") or ""
                except: pass
                href = await item.get_attribute("href") or url
                if href and not href.startswith("http"): href = urljoin(url, href)
                ean = ""
                try:
                    scripts = await page.locator('script[type="application/ld+json"]').all_inner_texts()
                    for s in scripts:
                        for key in ["gtin13","gtin14","gtin8","gtin","ean"]:
                            m = re.search(f'"{key}"\\s*:\\s*"(\\d{{8,14}})"', s)
                            if m: ean = m.group(1); break
                        if ean: break
                except: pass
                if nombre:
                    productos.append({"nombre":nombre,"precio":precio,"imagen":imagen,"url":href,"ean":ean})
            except: continue
        await browser.close()
        return productos

if __name__ == "__main__":
    if len(sys.argv) < 2: print(json.dumps([])); sys.exit()
    print(json.dumps(asyncio.run(scrape(sys.argv[1])), ensure_ascii=False))
