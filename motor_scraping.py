import asyncio
import sqlite3
import re
import sys
from datetime import datetime
from urllib.parse import urljoin
from playwright.async_api import async_playwright

DB_NAME = "ecommerce_colombia.db"
MAX_PRODUCTOS = 50

# URLs
URLS_TIENDAS = {
    "alkosto": {
        "televisores": "https://www.alkosto.com/tv/smart-tv/c/BI_120_ALKOS?sort=relevance",
        "celulares": "https://www.alkosto.com/celulares/smartphones/c/BI_101_ALKOS?sort=relevance",
        "computadores": "https://www.alkosto.com/computadores-tablet/computadores-portatiles/c/BI_104_ALKOS?sort=relevance",
        "neveras": "https://www.alkosto.com/electrodomesticos/refrigeracion/neveras/c/BI_164_ALKOS?sort=relevance"
    },
    "homecenter": {
        "televisores": "https://www.homecenter.com.co/homecenter-co/category/cat740116/televisores-y-smart-tv/",
        "celulares": "https://www.homecenter.com.co/homecenter-co/category/cat910126/celulares-y-smartphones/",
        "neveras": "https://www.homecenter.com.co/homecenter-co/category/cat10850/neveras-y-nevecones/"
    }
}

EXTRA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-CO,es;q=0.9"
}

def log(tienda, msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] 🛒 {tienda}: {msg}")
    sys.stdout.flush()

def init_db():
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    cursor.execute('''CREATE TABLE IF NOT EXISTS productos (
            id INTEGER PRIMARY KEY AUTOINCREMENT, titulo TEXT, precio REAL, tienda TEXT, url TEXT, categoria TEXT,
            fecha_scrap DATETIME DEFAULT CURRENT_TIMESTAMP, marca TEXT, modelo TEXT, capacidad TEXT, color TEXT)''')
    cursor.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_productos_url ON productos (url)')
    conn.commit(); conn.close()

def guardar_batch(productos):
    if not productos: 
        log("DB", "⚠️ No llegaron productos válidos.")
        return
    conn = sqlite3.connect(DB_NAME); cursor = conn.cursor()
    data = [(p['titulo'], p['precio'], p['tienda'], p['url'], p['categoria']) for p in productos]
    try:
        cursor.executemany('''INSERT INTO productos (titulo, precio, tienda, url, categoria) VALUES (?,?,?,?,?)
        ON CONFLICT(url) DO UPDATE SET precio=excluded.precio, titulo=excluded.titulo, fecha_scrap=CURRENT_TIMESTAMP''', data)
        conn.commit()
        log("DB", f"✅ ÉXITO: {len(productos)} registros guardados.")
    except Exception as e: print(f"⚠️ Error DB: {e}")
    finally: conn.close()

def limpiar_numero(t): 
    return re.sub(r'[^\d]', '', t or '')

# --- SCRAPER ALKOSTO ---
async def scrape_alkosto(page, url, categoria):
    log("Alkosto", f"Cargando {categoria}...")
    productos = []
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(2000)
        
        for _ in range(2):
            await page.mouse.wheel(0, 1000)
            await page.wait_for_timeout(1000)

        cards = await page.locator("li.ais-InfiniteHits-item, .product__item, div[data-id]").all()
        log("Alkosto", f"Posibles items: {len(cards)}")

        for card in cards:
            if len(productos) >= MAX_PRODUCTOS: break
            try:
                t_el = card.locator("h3, .product__item__top__title").first
                if await t_el.count() == 0: continue
                t = (await t_el.inner_text()).strip()

                p_el = card.locator(".price, .product__price--discounts__price").first
                if await p_el.count() == 0: continue
                p = float(limpiar_numero(await p_el.inner_text()))

                l_el = card.locator("a").first
                href = await l_el.get_attribute("href")
                if href and not href.startswith("http"): href = "https://www.alkosto.com" + href

                if p > 0:
                    productos.append({"titulo":t, "precio":p, "tienda":"Alkosto", "url":href, "categoria":categoria})
            except: continue
    except Exception as e: log("Alkosto", f"Error: {e}")
    return productos

# --- SCRAPER HOMECENTER OPTIMIZADO ---
async def scrape_homecenter(page, url_base, categoria):
    url = f"{url_base}?currentpage=1"
    log("Homecenter", f"Iniciando {categoria}...")
    productos = []
    try:
        # 1. Carga rápida
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        
        # 2. Scroll agresivo pero rápido (Homecenter necesita ver el footer a veces)
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
        await page.wait_for_timeout(1500)

        # 3. Selector unificado (Mucho más rápido que try/except anidados)
        cards = await page.locator("div[class*='product-container'], div[class*='product']:has(span[class*=parsedPrice])").all()
        log("Homecenter", f"Analizando {len(cards)} items...")

        for card in cards:
            if len(productos) >= MAX_PRODUCTOS: break 
            try:
                # OPTIMIZACIÓN: Buscar todos los posibles títulos de una sola vez
                t_el = card.locator("h2.product-title, div.title-name, h3.productName").first
                if await t_el.count() == 0: continue
                t = (await t_el.inner_text()).strip()
                
                # Precio
                spans = card.locator("span[class*='parsedPrice']")
                # Comprehension list rápida
                prices = [float(limpiar_numero(await spans.nth(i).inner_text())) for i in range(await spans.count())]
                
                if prices:
                    href = await card.locator("a").first.get_attribute("href")
                    full_url = urljoin(url_base, href)
                    productos.append({"titulo":t, "precio":min(prices), "tienda":"Homecenter", "url":full_url, "categoria":categoria})
            except: continue
            
    except Exception as e: log("Homecenter", f"Error: {e}")
    return productos

async def run_scrapers(cat_usr, tiendas_list):
    init_db()
    cat_key = "televisores"
    cat_lower = cat_usr.lower()
    if any(x in cat_lower for x in ["celu", "iphone", "smartphone"]): cat_key = "celulares"
    elif any(x in cat_lower for x in ["comput", "portatil", "pc"]): cat_key = "computadores"
    elif any(x in cat_lower for x in ["never"]): cat_key = "neveras"

    tiendas_list = [t.lower() for t in tiendas_list]
    all_p = []
    print("\n" + "-"*40)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=['--no-sandbox', '--disable-blink-features=AutomationControlled'])
        context = await browser.new_context(user_agent=EXTRA_HEADERS["User-Agent"], extra_http_headers=EXTRA_HEADERS)
        
        tasks = []
        run_alkosto = "alkosto" in tiendas_list or "todas" in tiendas_list
        run_homecenter = "homecenter" in tiendas_list or "todas" in tiendas_list

        if run_alkosto and cat_key in URLS_TIENDAS["alkosto"]:
            page = await context.new_page()
            tasks.append(scrape_alkosto(page, URLS_TIENDAS["alkosto"][cat_key], cat_key))
        
        if run_homecenter and cat_key in URLS_TIENDAS["homecenter"]:
            page = await context.new_page()
            tasks.append(scrape_homecenter(page, URLS_TIENDAS["homecenter"][cat_key], cat_key))

        if tasks:
            res = await asyncio.gather(*tasks)
            for r in res: all_p.extend(r)
        
        await browser.close()
        guardar_batch(all_p)
    print("-"*40 + "\n")
    return f"Búsqueda finalizada. {len(all_p)} items."

def herramienta_buscar_productos(c, t="todas"):
    print(f"DEBUG: Iniciando herramienta_buscar_productos con query='{c}'")
    if "jumbo" in t.lower() or "olimpica" in t.lower(): t = "alkosto"
    t_lower = t.lower()
    targets = []
    if "alkosto" in t_lower: targets.append("alkosto")
    if "homecenter" in t_lower: targets.append("homecenter")
    if not targets: targets = ["todas"]

    try:
        asyncio.run(run_scrapers(c, targets))
        print("DEBUG: asyncio.run finalizado correctamente")
    except Exception as e:
        print(f"DEBUG: Error CRÍTICO en scraping: {e}")
        return f"Error en scraping: {e}"
        
    msg = "Scraping terminado. DEBES EJECUTAR: estructurar_datos(run)"
    print(f"DEBUG: Retornando mensaje: {msg}")
    return msg
