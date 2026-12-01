# requirements: playwright
# tier: 2
# domain: nanochip.pt
import asyncio, json, sys, re
from playwright.async_api import async_playwright
from urllib.parse import urljoin

# Nanochip.pt - WooCommerce with Electro theme, JS lazy-loaded products
SEL_CONTAINER = "li.product, .product-item, [class*='product_type']"
SEL_NOMBRE = ".woocommerce-loop-product__title, h2, h3, .product-title"
SEL_PRECIO = ".woocommerce-Price-amount, .price, [class*='price']"
SEL_IMAGEN = "img"
SEL_URL = "a.woocommerce-loop-product__link, a"

async def scrape(url):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox","--disable-dev-shm-usage"])
        ctx = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 900},
        )
        page = await ctx.new_page()
        await page.goto(url, wait_until="networkidle", timeout=45000)
        await page.wait_for_timeout(3000)
        productos = []
        # Try multiple selectors for WooCommerce products
        selectors = [
            "li.product",
            "ul.products li",
            ".product-item",
            ".products-grid .product",
            "[class*='type-product']",
            ".wc-block-grid__product",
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
                for name_sel in [".woocommerce-loop-product__title", "h2", "h3", ".product-title", "[class*='title']"]:
                    try:
                        t = (await item.locator(name_sel).first.inner_text(timeout=2000)).strip()
                        if t and len(t) > 3:
                            nombre = t
                            break
                    except:
                        continue
                if not nombre: continue
                precio = ""
                for price_sel in [".woocommerce-Price-amount", ".price bdi", ".price", "[class*='price']"]:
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
                    href = await item.locator("a.woocommerce-loop-product__link").first.get_attribute("href") or ""
                    if not href:
                        href = await item.locator("a").first.get_attribute("href") or url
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
