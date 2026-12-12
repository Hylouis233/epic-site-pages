import json
import re
import unittest
from urllib.parse import parse_qs, urlencode, urlparse

import test_frontend_rebuild as frontend

PLAYWRIGHT_AVAILABLE = frontend.PLAYWRIGHT_AVAILABLE

if PLAYWRIGHT_AVAILABLE:
    from playwright.sync_api import expect, sync_playwright


@unittest.skipUnless(PLAYWRIGHT_AVAILABLE, "playwright is not installed")
class FilterStateBrowserTests(unittest.TestCase):
    setUp = frontend.FrontendRebuildBrowserTests.setUp
    tearDown = frontend.FrontendRebuildBrowserTests.tearDown

    def open_page(self, browser, query="", width=1440):
        page = browser.new_page(viewport={"width": width, "height": 1000})
        page.route("https://webrd*.is.autonavi.com/**", lambda route: route.abort())
        page.goto(self.base_url + query)
        page.locator("#overview-grid .metric-card__value:not(.skeleton-line)").first.wait_for()
        return page

    def test_shared_select_filters_survive_reload_and_language_switch(self):
        with sync_playwright() as playwright:
            with playwright.chromium.launch() as browser:
                page = self.open_page(browser)
                records = json.loads((frontend.ROOT / 'data/records.json').read_text())
                record = next(item for item in records if item.get('disease') and item.get('continent')
                              and page.locator('#disease-select').evaluate(
                                  '(select, disease) => Array.from(select.options).some(o => o.value === disease)',
                                  item['disease']))
                disease, continent = record['disease'], record['continent']
                page.locator('#disease-select').select_option(disease)
                page.locator('#continent-select').select_option(continent)
                expect(page.locator("#filter-result")).to_have_text(re.compile(r"^[1-9][0-9,]* matches$"))
                expected = page.locator('#filter-result').inner_text()
                self.assertNotEqual(expected, '0 matches')
                for action in ("reload", "language"):
                    if action == "reload":
                        page.reload()
                    else:
                        with page.expect_navigation(wait_until="domcontentloaded"):
                            page.locator('#language-toggle').click()
                    page.locator("#overview-grid .metric-card__value:not(.skeleton-line)").first.wait_for()
                    expect(page.locator('#disease-select')).to_have_value(disease)
                    expect(page.locator('#continent-select')).to_have_value(continent)
                page.goto(self.base_url + '?' + urlencode({'disease': disease, 'continent': continent, 'lang': 'en'}))
                page.locator("#overview-grid .metric-card__value:not(.skeleton-line)").first.wait_for()
                expect(page.locator('#filter-result')).to_have_text(expected)

    def test_reset_clears_both_search_fields_on_desktop_and_mobile(self):
        with sync_playwright() as playwright:
            with playwright.chromium.launch() as browser:
                for width in (1440, 390):
                    with self.subTest(width=width):
                        page = self.open_page(browser, '?keyword=dengue', width)
                        page.locator('#reset-filters').click()
                        self.assertEqual(page.locator('#keyword-input').input_value(), '')
                        self.assertEqual(page.locator('#header-keyword').input_value(), '')
                        self.assertNotIn('keyword', parse_qs(urlparse(page.url).query))
                        page.locator('#keyword-input').fill('measles')
                        page.wait_for_timeout(400)
                        self.assertEqual(page.locator('#header-keyword').input_value(), 'measles')
                        page.locator('#reset-filters').click()
                        self.assertEqual(page.locator('#header-keyword').input_value(), '')
                        page.close()

    def test_filter_changes_keep_explicit_language(self):
        with sync_playwright() as playwright:
            with playwright.chromium.launch() as browser:
                page = self.open_page(browser, '?lang=zh-CN')
                page.locator('#keyword-input').fill('dengue')
                page.wait_for_timeout(400)
                self.assertEqual(parse_qs(urlparse(page.url).query).get('lang'), ['zh-CN'])
                page.reload()
                page.locator("#overview-grid .metric-card").first.wait_for()
                self.assertEqual(page.locator('html').get_attribute('lang'), 'zh-CN')
                page.locator('#reset-filters').click()
                self.assertEqual(parse_qs(urlparse(page.url).query).get('lang'), ['zh-CN'])

    def test_shared_locale_survives_detail_and_return_without_changing_saved_language(self):
        with sync_playwright() as playwright:
            with playwright.chromium.launch() as browser:
                for width, query, expected, saved in (
                    (390, "zh-CN", "zh-CN", "en"), (1440, "en", "en", "zh-CN"),
                ):
                    with self.subTest(width=width):
                        page = self.open_page(browser, "?lang=" + query, width)
                        page.evaluate("lang => localStorage.setItem('epic-lang', lang)", saved)
                        page.locator("#table-panel").scroll_into_view_if_needed()
                        link = ".event-card__detail" if width < 768 else "#table-body a.event-link"
                        page.locator(link).first.click()
                        expect(page.locator(".detail-page")).to_be_visible()
                        expect(page.locator("html")).to_have_attribute("lang", expected)
                        expect(page.locator(f'[data-language-content="{expected}"]')).to_be_visible()
                        self.assertEqual(page.evaluate("localStorage.getItem('epic-lang')"), saved)
                        page.locator(".detail-nav__controls a").click()
                        expect(page.locator("#hero-title")).to_be_visible()
                        expect(page.locator("html")).to_have_attribute("lang", expected)
                        page.close()

    def test_old_shared_link_keeps_unavailable_filters_visible(self):
        with sync_playwright() as playwright:
            with playwright.chromium.launch() as browser:
                page = self.open_page(browser, '?' + urlencode({
                    'disease': 'Retired disease', 'continent': 'Retired region',
                }))
                expect(page.locator('#disease-select')).to_have_value('Retired disease')
                expect(page.locator('#continent-select')).to_have_value('Retired region')
                expect(page.locator('#filter-result')).to_have_text('0 matches')
                page.locator('#reset-filters').click()
                expect(page.locator('#disease-select')).to_have_value('')
                expect(page.locator('#continent-select')).to_have_value('')
                expect(page.locator('#filter-result')).not_to_have_text('0 matches')

    def test_empty_filter_stays_empty_after_zoom_and_retry(self):
        with sync_playwright() as playwright:
            with playwright.chromium.launch() as browser:
                page = self.open_page(browser)
                expect(page.locator("#map .cluster-badge").first).to_be_attached()
                page.locator("#keyword-input").fill("no-such-event-unique-123")
                expect(page.locator("#filter-result")).to_have_text("0 matches")
                expect(page.locator("#map .cluster-badge")).to_have_count(0)
                page.locator(".leaflet-control-zoom-in").evaluate("button => button.click()")
                page.wait_for_timeout(450)
                expect(page.locator("#map .cluster-badge")).to_have_count(0)
                page.locator("#reset-filters").click()
                expect(page.locator("#map .cluster-badge").first).to_be_attached()
                page.route("**/data/records.json*", lambda route: route.fulfill(json={"error": "bad dataset"}))
                page.reload()
                expect(page.locator("#load-error")).to_be_visible()
                expect(page.locator("#brief-status")).to_have_text("Failed")
                page.unroute("**/data/records.json*")
                page.locator("#retry-records").click()
                expect(page.locator("#load-error")).to_be_hidden()
                expect(page.locator("#map .cluster-badge").first).to_be_attached()

    def test_multiword_search_and_map_report_link(self):
        with sync_playwright() as playwright:
            with playwright.chromium.launch() as browser:
                page = self.open_page(browser, "?lang=zh-CN")
                record = json.loads((frontend.ROOT / "data/records.json").read_text(encoding="utf-8"))[0]
                query = record["disease"] + "  " + record["continent"]
                page.locator("#keyword-input").fill(query)
                page.locator("#keyword-input").press("Enter")
                expect(page.locator("#filter-result")).not_to_have_text("命中 0 条")
                self.assertEqual(parse_qs(urlparse(page.url).query)["keyword"], [query])
                page.locator("#reset-filters").click()
                marker = page.locator("#map .cluster-badge").first
                marker.click()
                expect(page.locator(".epic-map-popup__list a").first).to_have_attribute("href", re.compile(r"/\?lang=zh-CN$"))
                page.locator(".epic-map-popup__list a").first.click()
                expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
                expect(page.locator(".detail-card--facts")).to_be_visible()
