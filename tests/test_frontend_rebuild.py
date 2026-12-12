import functools
import json
import re
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]


try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass


class FrontendRebuildBrowserTests(unittest.TestCase):
    def setUp(self):
        handler = functools.partial(QuietHandler, directory=str(ROOT))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}/"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    @unittest.skipUnless(PLAYWRIGHT_AVAILABLE, "playwright is not installed")
    def test_console_rebuild_desktop_and_mobile(self):
        external_requests = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)

            context = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = context.new_page()
            context.on("request", lambda request: external_requests.append(request.url) if request.url.startswith("http") and not request.url.startswith(self.base_url) else None)
            page.goto(self.base_url, wait_until="networkidle")
            page.wait_for_timeout(1200)

            self.assertEqual(page.locator("html").get_attribute("lang"), "en")
            self.assertEqual(page.locator("html").get_attribute("data-theme"), "light")
            # The current header defaults to light; both themes remain supported.
            page.locator("#theme-toggle").click()
            self.assertEqual(page.locator("html").get_attribute("data-theme"), "dark")
            page.reload(wait_until="networkidle")
            self.assertEqual(page.locator("html").get_attribute("data-theme"), "dark")
            page.locator("#theme-toggle").click()
            self.assertEqual(page.locator("html").get_attribute("data-theme"), "light")

            # First-screen density: metrics and filters must sit above the fold.
            self.assertLessEqual(page.locator("#overview-grid").bounding_box()["y"], 1000)
            self.assertLessEqual(page.locator("#filters-form").bounding_box()["y"], 1000)
            records = json.loads((ROOT / "data" / "records.json").read_text(encoding="utf-8"))
            domains = {
                urlsplit(s["url"]).hostname.removeprefix("www.").rstrip(".")
                for row in records for s in row["sources"]
            }
            self.assertEqual(page.locator("#overview-grid .metric-card__value").nth(1).inner_text(), f"{len(domains):,}")
            self.assertEqual(page.locator("#overview-grid .metric-card__value").last.inner_text(),
                             f"{sum(len(r['sources']) for r in records):,}")

            # Real map: Leaflet tile layer, controls and event markers must exist.
            page.locator("#map-panel").scroll_into_view_if_needed()
            page.wait_for_selector("#map.leaflet-container .leaflet-tile", state="attached")
            page.wait_for_selector("#map .leaflet-control-zoom")
            page.wait_for_selector("#map .cluster-badge")
            self.assertGreater(page.locator(".leaflet-tile").count(), 0)
            self.assertIn("Amap", page.locator(".leaflet-control-attribution").inner_text())
            self.assertGreater(page.locator(".cluster-badge").count(), 0)
            self.assertGreater(page.locator(".region-sidebar__item").count(), 0)

            # Register density: compact restores the four data-bearing fields.
            page.locator("#table-panel").scroll_into_view_if_needed()
            page.wait_for_timeout(1600)
            self.assertEqual(page.locator('body').get_attribute("data-density"), "comfortable")
            self.assertFalse(page.locator(".data-table th.th--detail").first.is_visible())
            page.click("#density-compact")
            self.assertTrue(page.locator(".data-table th.th--detail").first.is_visible())
            headers = page.locator(".data-table th").all_inner_texts()
            for expected in ("SYMPTOMS", "MEASURES", "TRANSMISSION", "SOURCE ORG"):
                self.assertIn(expected, headers)
            detail_cells = page.locator(".data-table td.table-cell--detail").all_inner_texts()
            self.assertTrue(detail_cells)
            self.assertFalse([text for text in detail_cells if any("\u3400" <= char <= "\u9fff" for char in text)])
            page.click("#density-comfortable")
            hidden_headers = page.locator('body[data-density="comfortable"] .data-table th.th--detail')
            self.assertEqual(hidden_headers.count(), 3)
            page.click("#density-compact")

            # Map attribution stays on the map in both languages.
            page.goto(self.base_url + "?lang=zh-CN", wait_until="networkidle")
            page.wait_for_timeout(900)
            self.assertIn("高德地图", page.locator(".leaflet-control-attribution").inner_text())
            self.assertEqual(page.locator("#hero-title").inner_text(), "全球传染病事件监测")

            context.close()

            context = browser.new_context(viewport={"width": 390, "height": 844})
            context.on("request", lambda request: external_requests.append(request.url) if request.url.startswith("http") and not request.url.startswith(self.base_url) else None)
            page = context.new_page()
            page.goto(self.base_url, wait_until="networkidle")
            page.wait_for_timeout(900)
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            self.assertLessEqual(overflow, 0)
            page.locator("#table-panel").scroll_into_view_if_needed()
            page.wait_for_timeout(1400)
            self.assertGreater(page.locator(".event-card").count(), 0)
            card_details = page.locator(".event-card__details dd").all_inner_texts()
            self.assertTrue(card_details)
            self.assertFalse([text for text in card_details if any("\u3400" <= char <= "\u9fff" for char in text)])
            context.close()
            browser.close()

        # Leaflet is self-hosted; only the configured Amap raster tiles may be external.
        allowed_tiles = re.compile(r"^https://webrd0[1-4]\.is\.autonavi\.com/appmaptile\?")
        self.assertTrue(external_requests, "the basemap did not request any tiles")
        self.assertEqual([url for url in external_requests if not allowed_tiles.match(url)], [])


if __name__ == "__main__":
    unittest.main()
