# requirements: playwright
# tier: 2
# domain: kuantokusta.pt
import asyncio, json, sys, re
from playwright.async_api import async_playwright
from urllib.parse import urljoin

# Kuantokusta.pt - price comparison site, blocks curl, needs JS rendering
# Structure: product listing with comparison cards
SEL_CONTAINER = ".product-card, [class*='product-card'], [class*='ProductCard'], .item, [class*='listing-item']"
SEL_NOMBRE = "h2, h3, [class*='title'], [class*='name']"
SEL_PRECIO = "[class*='price'], [class*='Price']"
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
        await page.goto(url, wait_until="domcontentloaded", timeout=40000)
        await page.wait_for_timeout(3000)
        productos = []
        # Try multiple container selectors to find product list
        selectors = [
            ".product-card",
            "[class*='product-card']",
            "[class*='ProductCard']",
            ".ProductCard",
            ".item-product",
            "[class*='listing-item']",
            "li[class*='product']",
            "article[class*='product']",
        ]
        items = None
        count = 0
        for sel in selectors:
            try:
                candidate = page.locator(sel)
                c = await candidate.count()
                if c > 2:
                    items = candidate
                    count = c
                    break
            except:
                continue
        if not items or count == 0:
            await browser.close()
            return []
        for i in range(min(count, 80)):
            try:
                item = items.nth(i)
                nombre = ""
                for name_sel in ["h2", "h3", "[class*='title']", "[class*='name']", "a[title]"]:
                    try:
                        if name_sel == "a[title]":
                            t = await item.locator(name_sel).first.get_attribute("title") or ""
                        else:
                            t = (await item.locator(name_sel).first.inner_text(timeout=2000)).strip()
                        if t and len(t) > 3:
                            nombre = t
                            break
                    except:
                        continue
                if not nombre: continue
                precio = ""
                for price_sel in ["[class*='price']", "[class*='Price']", "[class*='valor']"]:
                    try:
                        p = (await item.locator(price_sel).first.inner_text(timeout=1500)).strip()
                        if p and re.search(r'[\d,.]', p):
                            precio = p
                            break
                    except:
                        continue
                imagen = ""
                try: imagen = await item.locator(SEL_IMAGEN).first.get_attribute("src") or ""
                except: pass
                href = url
                try:
                    href = await item.locator(SEL_URL).first.get_attribute("href") or url
                    if href and not href.startswith("http"): href = urljoin(url, href)
                except: pass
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
