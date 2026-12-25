#!/usr/bin/env python3
"""Build Lumia's free product catalogue.

Sources are deliberately limited to free, public material:
- shop sitemaps declared in robots.txt (or the conventional /sitemap.xml);
- schema.org Product/Offer JSON-LD and OpenGraph product metadata on pages;
- Open Beauty Facts enrichment by EAN/GTIN when a shop exposes one.

The crawler is slow by design, obeys robots.txt, caps each run and keeps
recent offers between runs so the catalogue grows incrementally.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = "LumiaCatalog/1.0 (+https://eftalem.github.io/skincare/; free catalogue indexer)"
BEAUTY_WORDS = {
    "skincare", "viso", "face", "crema", "cream", "siero", "serum", "detergente",
    "cleanser", "tonico", "toner", "maschera", "mask", "solare", "spf", "balsamo",
    "labbra", "lip", "occhi", "eye", "mani", "hand", "corpo", "body", "capelli",
    "hair", "shampoo", "bagnoschiuma", "olio", "oil", "scrub", "esfoliante",
    "peeling", "retinolo", "retinal", "vitamina", "niacinamide", "ialuronico",
    "hyaluronic", "ceramide", "centella", "cicaplast", "acne", "macchie",
    "antirughe", "idratante", "moisturizer", "makeup", "trucco", "fondotinta",
    "mascara", "profumo", "fragrance", "dermocosmetici", "cosmetici", "beauty",
}
EXCLUDED_PATH_WORDS = {
    "cart", "carrello", "checkout", "account", "login", "register", "search",
    "cerca", "blog", "news", "guide", "categoria", "category", "categorie",
    "brand", "marche", "offerte", "promozioni", "wishlist", "preferiti",
    "integratori", "farmaci", "medicinali", "veterinari", "animali",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def norm(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def fetch(url: str, timeout: int = 15, max_bytes: int = 12_000_000) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"response too large: {url}")
        return data


def fetch_text(url: str) -> str:
    data = fetch(url)
    if url.endswith(".gz"):
        data = gzip.decompress(data)
    return data.decode("utf-8", "replace")


def shop_origin(shop: dict) -> str:
    origin = str(shop.get("origin") or "").strip()
    if not origin and shop.get("domain"):
        origin = "https://www." + str(shop["domain"]).strip().lstrip(".")
    if origin and not origin.startswith(("http://", "https://")):
        origin = "https://" + origin
    return origin.rstrip("/")


class ShopCrawler:
    def __init__(self, shop: dict, delay: float):
        self.shop = shop
        self.origin = shop_origin(shop)
        if not self.origin:
            raise ValueError(f"negozio senza origin/domain: {shop.get('name')}")
        self.delay = max(delay, 0.2)
        self.last_fetch = 0.0
        self.robots = urllib.robotparser.RobotFileParser()
        self.sitemaps: list[str] = []
        self.errors: list[str] = []

    def polite_fetch_text(self, url: str) -> str:
        wait = self.delay - (time.monotonic() - self.last_fetch)
        if wait > 0:
            time.sleep(wait)
        try:
            return fetch_text(url)
        finally:
            self.last_fetch = time.monotonic()

    def load_robots(self) -> None:
        robots_url = self.origin + "/robots.txt"
        try:
            text = self.polite_fetch_text(robots_url)
            self.robots.parse(text.splitlines())
            self.sitemaps = [
                line.split(":", 1)[1].strip()
                for line in text.splitlines()
                if line.lower().startswith("sitemap:")
            ]
            crawl_delay = self.robots.crawl_delay(USER_AGENT) or self.robots.crawl_delay("*")
            if crawl_delay:
                self.delay = max(self.delay, float(crawl_delay))
        except Exception as exc:  # A missing robots file means no declared restrictions.
            self.errors.append(f"robots: {exc}")
            self.robots.parse([])
        locale = self.shop.get("localePath", "")
        if locale:
            local = [item for item in self.sitemaps if locale in urllib.parse.urlparse(item).path]
            if local:
                self.sitemaps = local
        if not self.sitemaps:
            self.sitemaps = [self.origin + "/sitemap.xml"]

    def allowed(self, url: str) -> bool:
        return self.robots.can_fetch(USER_AGENT, url)

    def sitemap_urls(self, max_sitemaps: int = 15, deadline: float | None = None) -> list[tuple[str, str]]:
        # Sitemaps declared in robots.txt are published for crawlers, so fetch
        # them even when their technical path is otherwise disallowed.
        queue = list(dict.fromkeys(self.sitemaps))
        seen_sitemaps: set[str] = set()
        urls: list[tuple[str, str]] = []
        beauty_terms = ("cosmetici", "bellezza", "beauty", "skincare", "viso", "corpo", "capelli", "dermocosmetici")
        while queue and len(seen_sitemaps) < max_sitemaps:
            if deadline is not None and time.monotonic() > deadline:
                self.errors.append("sitemap: budget negozio raggiunto, uso gli URL gia trovati")
                break
            # Prefer product sitemaps for beauty categories; skip brand/category files.
            queue.sort(key=lambda item: (
                0 if "product" in item.lower() and any(term in item.lower() for term in beauty_terms)
                else 1 if "product" in item.lower()
                else 2 if "index" in item.lower() or "sitemap" in item.lower()
                else 3
            ))
            sitemap = queue.pop(0)
            if sitemap in seen_sitemaps:
                continue
            seen_sitemaps.add(sitemap)
            try:
                text = self.polite_fetch_text(sitemap).lstrip("\ufeff \t\r\n")
                root = ET.fromstring(text)
            except Exception as exc:
                self.errors.append(f"sitemap {sitemap}: {exc}")
                continue
            for element in root.iter():
                if element.tag.rsplit("}", 1)[-1] != "loc" or not element.text:
                    continue
                loc = html.unescape(element.text.strip())
                locale = self.shop.get("localePath", "")
                if locale and locale not in urllib.parse.urlparse(loc).path:
                    continue
                if loc.endswith((".xml", ".xml.gz")) or "sitemap" in loc.lower():
                    lower = loc.lower()
                    if any(term in lower for term in ("brand", "category", "categorie")):
                        continue
                    if loc not in seen_sitemaps:
                        queue.append(loc)
                else:
                    urls.append((loc, sitemap))
        return list(dict.fromkeys(urls))


def is_product_url(url: str, source_sitemap: str = "", root_slug: bool = False) -> bool:
    parsed = urllib.parse.urlparse(url)
    path = urllib.parse.unquote(parsed.path).lower()
    words = set(re.split(r"[^a-z0-9]+", path)) - {""}
    if words & EXCLUDED_PATH_WORDS:
        return False
    product_pattern = bool(
        "/prodotto/" in path
        or "/product/" in path
        or "/products/" in path
        or "/p/" in path
        or re.search(r"/p-\d+/?$", path)
        or path.endswith(".html")
        or re.search(r"/[^/]*\d{5,}[^/]*$", path)
        or (root_slug and re.fullmatch(r"/[a-z0-9]+(?:-[a-z0-9]+){2,}/?", path))
    )
    if not product_pattern:
        return False
    sitemap = source_sitemap.lower()
    beauty_sitemap = "product" in sitemap and any(
        term in sitemap for term in ("cosmetici", "bellezza", "beauty", "skincare", "viso", "corpo", "capelli")
    )
    return beauty_sitemap or bool(words & BEAUTY_WORDS)


def iter_jsonld(html_text: str):
    pattern = re.compile(
        r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        re.I | re.S,
    )
    for match in pattern.finditer(html_text):
        raw = html.unescape(match.group(1)).strip()
        try:
            yield json.loads(raw)
        except json.JSONDecodeError:
            continue


def walk_json(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_json(child)


def first_text(value) -> str:
    if isinstance(value, list):
        for item in value:
            text = first_text(item)
            if text:
                return text
        return ""
    if isinstance(value, dict):
        return first_text(value.get("name") or value.get("url") or value.get("@id") or "")
    return str(value or "").strip()


def parse_price(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    text = str(value or "").replace("\xa0", " ").strip()
    match = re.search(r"\d+(?:[.,]\d{1,2})?", text.replace(".", "").replace(",", ".") if text.count(",") == 1 and text.count(".") >= 1 else text)
    if not match:
        return None
    try:
        price = float(match.group(0).replace(",", "."))
    except ValueError:
        return None
    return price if 0 < price < 10000 else None


def availability_label(value: object) -> str:
    text = norm(value)
    if "instock" in text or "in stock" in text:
        return "Disponibile"
    if "limitedavailability" in text or "limited" in text:
        return "Disponibilità limitata"
    if "outofstock" in text or "soldout" in text or "out of stock" in text:
        return "Esaurito"
    if "preorder" in text:
        return "Preordine"
    if "backorder" in text:
        return "Riordino"
    return ""


def availability_from_text(html_text: str) -> str:
    text = norm(re.sub(r"<[^>]+>", " ", html_text))
    if re.search(r"\b(esaurito|non disponibile|out of stock|sold out)\b", text):
        return "Esaurito"
    if re.search(r"solo \d+ unit", text):
        return "Disponibilità limitata"
    if any(phrase in text for phrase in ("ampia disponibilita", "in magazzino", "disponibile", "in stock")):
        return "Disponibile"
    return ""


def extract_product(html_text: str, url: str, shop_name: str) -> dict | None:
    for payload in iter_jsonld(html_text):
        for node in walk_json(payload):
            types = node.get("@type")
            types = types if isinstance(types, list) else [types]
            if "Product" not in types:
                continue
            offers = node.get("offers") or {}
            offers = offers if isinstance(offers, list) else [offers]
            offer = next((item for item in offers if isinstance(item, dict)), {})
            price = parse_price(offer.get("price") or offer.get("lowPrice"))
            if price is None and isinstance(offer.get("priceSpecification"), dict):
                price = parse_price(offer["priceSpecification"].get("price"))
            title = first_text(node.get("name"))
            if not title or price is None:
                continue
            gtin = first_text(node.get("gtin13") or node.get("gtin") or node.get("gtin14") or node.get("mpn"))
            if not gtin:
                slug_ean = re.search(r"-(\d{13})\.html$", urllib.parse.urlparse(url).path)
                gtin = slug_ean.group(1) if slug_ean else ""
            return {
                "id": hashlib.sha1((shop_name + "|" + url).encode()).hexdigest()[:16],
                "titolo": title,
                "marca": first_text(node.get("brand")),
                "prezzo": round(price, 2),
                "valuta": first_text(offer.get("priceCurrency")) or "EUR",
                "disponibilita": availability_label(offer.get("availability")) or availability_from_text(html_text),
                "sito": shop_name,
                "url": first_text(offer.get("url")) or url,
                "immagine": first_text(node.get("image")),
                "ean": re.sub(r"\D", "", gtin),
                "sku": first_text(node.get("sku")),
                "descrizione": first_text(node.get("description"))[:600],
                "sourceType": "catalog",
                "updatedAt": now_iso(),
            }

    ean_match = re.search(r"EAN[^0-9]{0,20}(\d{13})", html_text, re.I)
    page_ean = ean_match.group(1) if ean_match else ""
    meta = {}
    for match in re.finditer(r"<meta[^>]+(?:property|name)=[\"']([^\"']+)[\"'][^>]+content=[\"']([^\"']*)[\"']", html_text, re.I):
        meta[match.group(1).lower()] = html.unescape(match.group(2))
    price = parse_price(meta.get("product:price:amount") or meta.get("og:price:amount"))
    title = meta.get("og:title", "").strip()
    if title and price is not None:
        return {
            "id": hashlib.sha1((shop_name + "|" + url).encode()).hexdigest()[:16],
            "titolo": title,
            "marca": meta.get("product:brand", ""),
            "prezzo": round(price, 2),
            "valuta": meta.get("product:price:currency") or meta.get("og:price:currency") or "EUR",
            "disponibilita": availability_label(meta.get("product:availability") or meta.get("og:availability")) or availability_from_text(html_text),
            "sito": shop_name,
            "url": meta.get("og:url") or url,
            "immagine": meta.get("og:image", ""),
            "ean": re.sub(r"\D", "", meta.get("product:ean", "")) or page_ean,
            "sku": meta.get("product:retailer_item_id", ""),
            "descrizione": meta.get("og:description", "")[:600],
            "sourceType": "catalog",
            "updatedAt": now_iso(),
        }
    return None


def enrich_open_beauty_facts(offers: list[dict], delay: float, cap: int = 40, deadline: float | None = None) -> int:
    enriched = 0
    for offer in offers:
        if deadline is not None and time.monotonic() > deadline:
            break
        ean = offer.get("ean") or ""
        if enriched >= cap or not (8 <= len(ean) <= 14) or offer.get("ingredienti"):
            continue
        fields = "product_name,brands,quantity,categories_tags,ingredients_text,period_after_opening,image_front_url"
        url = f"https://world.openbeautyfacts.org/api/v2/product/{ean}.json?fields={fields}"
        try:
            time.sleep(max(delay, 0.4))
            payload = json.loads(fetch(url, timeout=8).decode("utf-8", "replace"))
            product = payload.get("product") or {}
            if not product:
                continue
            offer["marca"] = offer.get("marca") or first_text(product.get("brands"))
            offer["formato"] = first_text(product.get("quantity"))
            offer["ingredienti"] = first_text(product.get("ingredients_text"))[:2500]
            offer["pao"] = first_text(product.get("period_after_opening"))
            offer["categorie"] = " ".join(product.get("categories_tags") or [])
            offer["immagine"] = offer.get("immagine") or first_text(product.get("image_front_url"))
            offer["openBeautyFacts"] = True
            enriched += 1
        except Exception:
            continue
    return enriched


def load_existing(path: Path) -> list[dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload.get("offers", []) if isinstance(payload, dict) else []
    except Exception:
        return []


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shops", type=Path, default=ROOT / "catalog" / "shops.json")
    parser.add_argument("--output", type=Path, default=ROOT / "catalog.json")
    parser.add_argument("--max-per-shop", type=int, default=350)
    parser.add_argument("--delay", type=float, default=1.1)
    parser.add_argument("--keep-days", type=int, default=21)
    parser.add_argument("--time-budget", type=int, default=2400, help="Stop gracefully and save partial catalogue after N seconds")
    parser.add_argument("--per-shop-budget", type=int, default=480, help="Max seconds for a single shop")
    args = parser.parse_args()

    config = json.loads(args.shops.read_text(encoding="utf-8"))
    existing = load_existing(args.output)
    locales = {shop["name"]: shop.get("localePath", "") for shop in config.get("shops", [])}
    by_url = {
        (item.get("sito"), item.get("url")): item
        for item in existing
        if item.get("url")
        and (not locales.get(item.get("sito")) or locales[item.get("sito")] in urllib.parse.urlparse(item["url"]).path)
    }
    cutoff = datetime.now(timezone.utc) - timedelta(days=args.keep_days)
    deadline = time.monotonic() + args.time_budget
    source_reports = []

    def save_partial(enriched: int = 0) -> list[dict]:
        offers = []
        for item in by_url.values():
            try:
                updated = datetime.fromisoformat(str(item.get("updatedAt", "")).replace("Z", "+00:00"))
            except ValueError:
                updated = datetime.now(timezone.utc)
            if updated >= cutoff:
                offers.append(item)
        offers.sort(key=lambda item: (norm(item.get("marca")), norm(item.get("titolo")), item.get("prezzo") or 9999))
        payload = {
            "generatedAt": now_iso(),
            "currency": "EUR",
            "attribution": "Prezzi e disponibilità dalle pagine pubbliche dei negozi; arricchimento prodotto Open Beauty Facts (ODbL) quando presente.",
            "sources": source_reports,
            "openBeautyFactsEnriched": enriched,
            "offers": offers,
        }
        args.output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return offers

    enabled = [shop for shop in config.get("shops", []) if shop.get("enabled", True)]
    # Shops with the fewest offers in the catalogue go first, so new or
    # previously failing shops are covered before the time budget runs out
    # and coverage rotates naturally between runs.
    existing_counts: dict[str, int] = {}
    for item in by_url.values():
        existing_counts[item.get("sito")] = existing_counts.get(item.get("sito"), 0) + 1
    enabled.sort(key=lambda shop: existing_counts.get(shop["name"], 0))

    for shop in enabled:
        if time.monotonic() > deadline:
            print(f"Budget tempo raggiunto: salto {shop['name']} e salvo il parziale")
            source_reports.append({"name": shop["name"], "sitemaps": [], "discoveredProductUrls": 0,
                                   "checked": 0, "found": 0, "errors": ["saltato: budget tempo"]})
            continue
        # No single shop may eat the whole run.
        shop_deadline = min(deadline, time.monotonic() + args.per_shop_budget)
        checked = found = 0
        discovered: list[str] = []
        crawler = None
        try:
            crawler = ShopCrawler(shop, args.delay)
            crawler.load_robots()
            discovered = [url for url, source in crawler.sitemap_urls(deadline=shop_deadline) if crawler.allowed(url) and is_product_url(url, source, bool(shop.get("rootSlug")))]
            # Refresh never-seen and oldest pages first; the catalogue grows over runs.
            discovered.sort(key=lambda url: by_url.get((shop["name"], url), {}).get("updatedAt", ""))
            for url in discovered[: int(shop.get("maxPerRun", args.max_per_shop))]:
                if time.monotonic() > shop_deadline:
                    print(f"Budget negozio raggiunto in {shop['name']}: passo al prossimo")
                    break
                checked += 1
                try:
                    product = extract_product(crawler.polite_fetch_text(url), url, shop["name"])
                except Exception as exc:
                    crawler.errors.append(f"page {url}: {exc}")
                    continue
                if product:
                    by_url[(shop["name"], product["url"])] = product
                    found += 1
        except Exception as exc:  # One broken/slow/blocked shop never kills the run.
            print(f"{shop['name']}: errore negozio ignorato: {exc}")
            if crawler is not None:
                crawler.errors.append(f"shop: {exc}")
            else:
                source_reports.append({"name": shop["name"], "sitemaps": [], "discoveredProductUrls": 0,
                                       "checked": 0, "found": 0, "errors": [f"shop: {exc}"]})
                save_partial()
                continue
        source_reports.append({
            "name": shop["name"],
            "sitemaps": crawler.sitemaps if crawler else [],
            "discoveredProductUrls": len(discovered),
            "checked": checked,
            "found": found,
            "errors": (crawler.errors[:12] if crawler else []),
        })
        print(f"{shop['name']}: {len(discovered)} URL prodotto, {checked} controllate, {found} offerte")
        save_partial()  # Partial progress is on disk after every shop.

    offers = save_partial()
    enriched = 0
    if time.monotonic() < deadline:
        enriched = enrich_open_beauty_facts(offers, args.delay, deadline=deadline)
        if enriched:
            offers = save_partial(enriched)
    print(f"Catalogo: {len(offers)} offerte, {enriched} arricchite da Open Beauty Facts -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
