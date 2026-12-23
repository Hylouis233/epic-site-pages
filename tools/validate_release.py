#!/usr/bin/env python3
import argparse
import hashlib
import csv
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
V1 = ROOT / "data" / "v1"
PUBLIC_SITE_URL = "https://hylouis233.github.io/epic-site-pages/"
VPS_SOURCE_URL = "https://epidemic.hylouis.top/"
VPS_SOURCE_URLS = (VPS_SOURCE_URL, "https://epicdemic.hylouis.top/")


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for attribute in ("href", "src"):
            if attrs.get(attribute):
                self.targets.append(attrs[attribute])


def fail(message):
    print(f"FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read {path.relative_to(ROOT)}: {exc}")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_internal_links():
    html_files = [ROOT / "index.html", ROOT / "404.html", ROOT / "methodology.html", ROOT / "limitations.html"]
    html_files.extend((ROOT / "events").glob("*/index.html"))
    for html_file in html_files:
        parser = LinkParser()
        parser.feed(html_file.read_text(encoding="utf-8"))
        for target in parser.targets:
            parsed = urlparse(target)
            if parsed.scheme in {"http", "https", "mailto", "data"} or target.startswith("#"):
                continue
            path_text = unquote(parsed.path)
            if not path_text:
                continue
            if path_text.startswith("/"):
                resolved = ROOT / path_text.lstrip("/")
            else:
                resolved = (html_file.parent / path_text).resolve()
            if resolved.is_dir():
                resolved = resolved / "index.html"
            if not resolved.exists():
                fail(f"broken internal link in {html_file.relative_to(ROOT)}: {target}")


def validate_english_surface():
    required_pages = [
        ROOT / "index.html",
        ROOT / "404.html",
        ROOT / "methodology.html",
        ROOT / "limitations.html",
    ]
    event_pages = sorted((ROOT / "events").glob("*/index.html"))
    for html_file in [*required_pages, *event_pages]:
        text = html_file.read_text(encoding="utf-8")
        if '<html lang="en">' not in text:
            fail(f"public page is not English-first: {html_file.relative_to(ROOT)}")
        if 'id="language-toggle"' not in text or "i18n.js" not in text:
            fail(f"public page is missing the Chinese language switch: {html_file.relative_to(ROOT)}")

    index_text = (ROOT / "index.html").read_text(encoding="utf-8")
    if 'id="hero-title" data-zh="全球传染病事件监测">Global infectious disease monitor</h1>' not in index_text:
        fail("homepage title is missing or inconsistent across languages")

    required_surface_markers = {
        'id="event-cards"': "responsive event cards",
        'id="map"': "interactive event map",
        "assets/epic/vendor/leaflet/leaflet.css": "self-hosted Leaflet styles",
        "assets/epic/vendor/leaflet/leaflet.js": "self-hosted Leaflet runtime",
        'id="density-compact"': "table density switch",
        'type="text" inputmode="numeric"': "locale-neutral date inputs",
        'placeholder="YYYY-MM-DD"': "ISO date guidance",
    }
    for marker, feature in required_surface_markers.items():
        if marker not in index_text:
            fail(f"homepage is missing {feature}")
    if 'type="date"' in index_text:
        fail("homepage still uses locale-dependent native date inputs")

    dashboard_text = (ROOT / "assets" / "epic" / "js" / "dashboard.js").read_text(encoding="utf-8")
    for marker in (
        "DISEASE_LABELS_EN",
        "CONTINENT_LABELS_EN",
        "LOCATION_LABELS_EN",
        "SOURCE_ORG_LABELS_EN",
        "isValidIsoDate",
        "aggregateRegions",
        "aggregateMapItems",
        "displaySymptoms",
        "displayMeasures",
        "displayTransmission",
        "renderEventCards",
        "window.L.map(elements.map",
        "window.L.tileLayer",
        "renderLeafletClusters",
        'attribution: t("© Amap", "© 高德地图")',
        'item.geo_resolution_level === "country"',
    ):
        if marker not in dashboard_text:
            fail(f"dashboard regression: missing {marker}")
    for retired_marker in ("abstract-world", "location-mini-map"):
        if retired_marker in dashboard_text:
            fail(f"dashboard still contains retired simulated map UI: {retired_marker}")

    i18n_text = (ROOT / "assets" / "epic" / "js" / "i18n.js").read_text(encoding="utf-8")
    if 'url.searchParams.set("lang", nextLanguage)' not in i18n_text:
        fail("language toggle does not force a navigable locale change")

    css_text = (ROOT / "assets" / "epic" / "css" / "app.css").read_text(encoding="utf-8")
    if ".detail-hero::after" in css_text:
        fail("event detail page still contains the decorative CSS-art circle")

    rss_text = (ROOT / "rss.xml").read_text(encoding="utf-8")
    if "<language>en-US</language>" not in rss_text:
        fail("RSS feed is not English-first")

    poster_path = ROOT / "assets" / "epic" / "poster.jpg"
    if not poster_path.exists() or poster_path.stat().st_size < 100_000:
        fail("README poster is missing or unexpectedly small")
    readme_text = (ROOT / "README.md").read_text(encoding="utf-8")
    poster_reference = "![EPIC public event intelligence poster](assets/epic/poster.jpg)"
    if poster_reference not in readme_text:
        fail("README does not reference the generated poster")
    if readme_text.index(poster_reference) > readme_text.index("# EPIC"):
        fail("README poster must appear before the project title")
    if "assets/epic/preview.png" in readme_text:
        fail("README still references the retired browser screenshot")

    public_url_artifacts = [
        *required_pages,
        *event_pages,
        ROOT / "robots.txt",
        ROOT / "rss.xml",
        ROOT / "sitemap.xml",
        V1 / "schema.json",
        ROOT / "skills" / "epic-disease-query" / "SKILL.md",
        ROOT / "skills" / "epic-disease-query" / "scripts" / "query.py",
    ]
    for artifact in public_url_artifacts:
        text = artifact.read_text(encoding="utf-8")
        if any(vps_url in text for vps_url in VPS_SOURCE_URLS):
            fail(f"deployed public artifact links to the upstream VPS: {artifact.relative_to(ROOT)}")
    if PUBLIC_SITE_URL not in index_text or PUBLIC_SITE_URL not in rss_text:
        fail("public artifacts do not use the deployed GitHub Pages base URL")


def build_calendar_date(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=8))).date()


def validate_fresh_ingest(manifest):
    quality_gate = manifest.get("quality_gate") or {}
    if manifest.get("source_status") != "healthy":
        fail(
            "scheduled refresh did not produce a healthy snapshot "
            f"(status={manifest.get('source_status') or 'missing'})"
        )
    if quality_gate.get("passed") is not True:
        fail("scheduled refresh did not pass the public quality gate")
    if quality_gate.get("ingest_accepted") is not True:
        fail("scheduled refresh retained an old snapshot instead of accepting upstream data")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate EPIC public release artifacts.")
    parser.add_argument(
        "--require-fresh-ingest",
        action="store_true",
        help="Fail unless this build accepted a healthy, quality-gated upstream snapshot.",
    )
    args = parser.parse_args(argv)
    manifest = read_json(V1 / "manifest.json")
    records = read_json(V1 / "records.json")
    schema = read_json(V1 / "schema.json")

    try:
        import jsonschema

        validator = jsonschema.Draft202012Validator(
            schema,
            format_checker=jsonschema.FormatChecker(),
        )
        errors = sorted(validator.iter_errors(records), key=lambda error: list(error.path))
        if errors:
            first = errors[0]
            fail(f"schema validation: {list(first.path)} {first.message}")
    except ImportError:
        print("WARN: jsonschema is unavailable; skipped JSON Schema validation")

    if len(records) != manifest.get("record_count"):
        fail("manifest record_count does not match records.json")
    if manifest.get("source_status") not in {"healthy", "degraded", "stale", "failed"}:
        fail("manifest source_status is invalid")
    if not manifest.get("build_generated_at") or not manifest.get("data_as_of"):
        fail("manifest must separate build_generated_at and data_as_of")
    if args.require_fresh_ingest:
        validate_fresh_ingest(manifest)

    build_date = build_calendar_date(manifest["build_generated_at"])
    if manifest.get("quality_gate", {}).get("ingest_accepted"):
        latest_day = max((r.get("date_sort") or "" for r in records), default="")
        if manifest.get("data_as_of") != latest_day:
            fail("manifest data_as_of does not match accepted records")
    ids = set()
    signals = set()
    for index, record in enumerate(records):
        event_id = record.get("event_id")
        signal_id = record.get("signal_id")
        if event_id in ids:
            fail(f"duplicate event_id at record {index}: {event_id}")
        if signal_id in signals:
            fail(f"duplicate signal_id at record {index}: {signal_id}")
        ids.add(event_id)
        signals.add(signal_id)
        if "original_text" in record:
            fail(f"record {event_id} leaks original_text")
        if len(record.get("description_cn") or "") > 600:
            fail(f"record {event_id} summary exceeds public limit")
        date_sort = record.get("date_sort")
        if date_sort and datetime.fromisoformat(date_sort).date() > build_date:
            fail(f"record {event_id} has a future date_sort")
        source = urlparse(record.get("source") or "")
        if source.scheme not in {"http", "https"} or not source.hostname or source.username is not None:
            fail(f"record {event_id} has invalid source URL")
        if "sources" in record:
            links = record["sources"]
            urls = set()
            for link in links:
                if set(link) != {"url", "organization", "date"}:
                    fail(f"record {event_id} has unexpected public source fields")
                parsed = urlparse(link["url"])
                if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None:
                    fail(f"record {event_id} has invalid report URL")
                urls.add(link["url"])
            if len(urls) != len(links) or record["source"] not in urls:
                fail(f"record {event_id} has inconsistent report links")
        if record.get("disease_is_aggregate") and any(
            record.get(field) is not None for field in ("cases", "deaths", "hospitalizations")
        ):
            fail(f"record {event_id} assigns individual counts to a multi-disease report")
        detail_page = ROOT / "events" / event_id / "index.html"
        if not detail_page.exists():
            fail(f"missing event detail page for {event_id}")

    for name, expected in manifest.get("checksums_sha256", {}).items():
        path = V1 / name
        if not path.exists() or sha256(path) != expected:
            fail(f"checksum mismatch for {name}")

    ET.parse(ROOT / "rss.xml")
    ET.parse(ROOT / "sitemap.xml")
    validate_internal_links()
    validate_english_surface()
    with (ROOT / "data" / "weekly_merged_latest.csv").open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = {header.lower() for header in (reader.fieldnames or [])}
        if "原文" in headers or "original_text" in headers:
            fail("public weekly CSV contains a full-text column")
        for row_index, row in enumerate(reader, start=2):
            if any(len(value or "") > 2000 for value in row.values()):
                fail(f"public weekly CSV contains an oversized cell at row {row_index}")
    rss_text = (ROOT / "rss.xml").read_text(encoding="utf-8")
    for link in re.findall(r"<link>(.*?)</link>", rss_text):
        if "/events/" in link and not link.rstrip("/").split("/")[-1].startswith("evt_"):
            fail(f"RSS event link is not stable: {link}")

    print(
        "Release validation passed: "
        f"records={len(records)} events={len(ids)} status={manifest['source_status']}"
    )


if __name__ == "__main__":
    main()
