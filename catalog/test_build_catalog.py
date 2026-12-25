import unittest

from build_catalog import ShopCrawler, availability_from_text, availability_label, extract_product, is_product_url, parse_price, shop_origin


class CatalogTests(unittest.TestCase):
    def test_product_url_filter(self):
        self.assertTrue(is_product_url("https://shop.example/crema-viso/123456-crema-idratante.html"))
        self.assertTrue(is_product_url("https://shop.example/product/siero-vitamina-c"))
        self.assertFalse(is_product_url("https://shop.example/blog/crema-viso"))
        self.assertFalse(is_product_url("https://shop.example/cart"))
        self.assertFalse(is_product_url("https://shop.example/integratori/123456-vitamina-d.html"))
        self.assertTrue(is_product_url(
            "https://www.promofarma.com/it/bioderma-hydrabio-h2o-acqua-micellare-250ml/p-10376",
            "https://www.promofarma.com/it/sitemaps/cp-sitemap_product-cosmetici_e_bellezza-viso.xml",
        ))
        self.assertFalse(is_product_url("https://www.promofarma.com/it/bioderma-hydrabio-h2o-acqua-micellare-250ml/p-10376"))

    def test_jsonld_product(self):
        page = '''<script type="application/ld+json">
        {"@context":"https://schema.org","@type":"Product","name":"Brand Siero Viso 30 ml",
         "brand":{"@type":"Brand","name":"Brand"},"image":"https://img.example/siero.jpg",
         "gtin13":"1234567890123","sku":"ABC1",
         "offers":{"@type":"Offer","price":"19.90","priceCurrency":"EUR",
         "availability":"https://schema.org/InStock","url":"https://shop.example/siero"}}
        </script>'''
        product = extract_product(page, "https://shop.example/siero", "Negozio")
        self.assertEqual(product["marca"], "Brand")
        self.assertEqual(product["prezzo"], 19.9)
        self.assertEqual(product["disponibilita"], "Disponibile")
        self.assertEqual(product["ean"], "1234567890123")

    def test_opengraph_fallback(self):
        page = '''<meta property="og:title" content="Crema mani 50 ml">
        <meta property="og:image" content="https://img.example/mani.jpg">
        <meta property="product:price:amount" content="7,50">
        <meta property="product:availability" content="out of stock">'''
        product = extract_product(page, "https://shop.example/mani", "Negozio")
        self.assertEqual(product["prezzo"], 7.5)
        self.assertEqual(product["disponibilita"], "Esaurito")

    def test_prices_and_availability(self):
        self.assertEqual(parse_price("€ 1.299,00"), 1299.0)
        self.assertEqual(parse_price("12.99"), 12.99)
        self.assertEqual(availability_label("https://schema.org/LimitedAvailability"), "Disponibilità limitata")
        self.assertEqual(availability_from_text("<p>Ampia disponibilità</p>"), "Disponibile")
        self.assertEqual(availability_from_text("<p>Solo 6 unità a questo prezzo</p>"), "Disponibilità limitata")


    def test_shop_origin_from_domain(self):
        # Regression: shops added with only "domain" crashed the whole run
        # with KeyError 'origin' after ~22 minutes, saving nothing.
        self.assertEqual(shop_origin({"name": "X", "domain": "example.it"}), "https://www.example.it")
        self.assertEqual(shop_origin({"name": "X", "origin": "https://www.example.it/"}), "https://www.example.it")
        crawler = ShopCrawler({"name": "X", "domain": "example.it"}, 1.1)
        self.assertEqual(crawler.origin, "https://www.example.it")


if __name__ == "__main__":
    unittest.main()
