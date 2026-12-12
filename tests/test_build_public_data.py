import importlib.util
import csv
import json
import re
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_public_data", ROOT / "tools" / "build_public_data.py")
builder = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = builder
SPEC.loader.exec_module(builder)


class DateNormalizationTests(unittest.TestCase):
    def test_dates_do_not_consume_other_numbers_in_the_text(self):
        for text, expected in [
            ("2026年12月9日（12月10日更新）", "2026-12-09"), ("20261209", "2026-12-09"),
            ("2026/1/4 11:55", "2026-01-04"), ("２０２６年３月２日", "2026-03-02"),
            ("2026-12-91", ""), ("2026-10", ""), ("2026年第12期9例", ""),
        ]:
            with self.subTest(value=text):
                self.assertEqual(builder.extract_date_sort_key(text), expected)

    def test_rss_observation_window_uses_shanghai_midnight(self):
        rows = [
            {"event_id": "previous", "updated_at": "2026-08-12T15:59:59Z"},
            {"event_id": "midnight", "first_seen_at": "2026-08-12T16:00:00Z"},
            {"event_id": "later", "updated_at": "2026-08-13T23:00:00+08:00"},
            {"event_id": "next", "updated_at": "2026-08-13T16:00:00Z"},
        ]
        selected, _ = builder.select_daily_records(rows, self.build_utc)
        self.assertEqual([row["event_id"] for row in selected], ["midnight", "later"])

    def test_publication_does_not_establish_an_event_window(self):
        dates = builder.extract_date_fields({"original_date": "2026年8月9日（8月10日更新）"}, self.build_utc)
        self.assertEqual(dates["published_at"], "2026-08-09")
        self.assertEqual(dates["event_start_date"], "")
        self.assertEqual(dates["event_end_date"], "")
        start = builder.extract_date_fields({"start_date": "2026-08-07"}, self.build_utc)
        self.assertEqual(start["event_start_date"], "2026-08-07")
        self.assertEqual(start["event_end_date"], "")
        self.assertEqual(start["published_at"], "")

    def setUp(self):
        self.build_utc = datetime(2026, 8, 13, 4, 22, 42, tzinfo=timezone.utc)

    def test_future_raw_date_is_replaced_by_semantic_report_dates(self):
        record = {
            "original_date": "2026-12-29",
            "start_date": "2026年06月29日",
            "original_text": (
                "Report week: 26; Reporting period: 29 December 2025 to 28 June 2026; "
                "Date of data extraction: 2 July 2026; "
                "In week 26 (22 June 2026 to 28 June 2026), 22 cases were detected."
            ),
        }
        dates = builder.extract_date_fields(record, self.build_utc)

        self.assertEqual(dates["event_start_date"], "2026-06-22")
        self.assertEqual(dates["event_end_date"], "2026-06-28")
        self.assertEqual(dates["reporting_period_start"], "2025-12-29")
        self.assertEqual(dates["reporting_period_end"], "2026-06-28")
        self.assertEqual(dates["published_at"], "2026-07-02")
        self.assertIn("future_original_date", dates["quality_flags"])

    def test_date_parser_does_not_concatenate_a_range(self):
        parsed = builder.parse_flexible_date("29 December 2025 to 28 June 2026")
        self.assertEqual(parsed.isoformat(), "2025-12-29")


class DiseaseAndScaleTests(unittest.TestCase):
    def test_specific_labels_take_precedence_over_flu_substrings(self):
        for raw, key in (
            ("流行性感冒", "influenza"), ("人感染H9N2禽流感", "avian-influenza"),
            ("流感嗜血杆菌", "haemophilus-influenzae"), ("立百病毒感染症", "nipah-virus-infection"),
            ("尼帕病毒感染", "nipah-virus-infection"), ("手足口病", "hand-foot-mouth-disease"),
            ("莱姆病", "lyme-disease"), ("恶性疟", "malaria"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(builder.canonicalize_disease(raw)["disease_id"], key)

    def test_aggregate_does_not_inherit_the_first_disease_or_its_count(self):
        for label in ("麻疹、流感", "流感、COVID-19", "多种呼吸道病原体（以A型H1N1流感为主）"):
            row = builder.normalize_record({"disease": label, "scale": "12 cases, 3 deaths"})
            self.assertTrue(row["disease_is_aggregate"])
            self.assertEqual(row["disease_raw"], label)
            self.assertEqual(row["scale_raw"], "12 cases, 3 deaths")
            self.assertIsNone(row["cases"])
            self.assertIsNone(row["deaths"])

    def test_aliases_collapse_to_stable_disease(self):
        aliases = ("流感", "H1N1流感", "甲型流感", "流行性感冒(甲型流感)")
        canonical = [builder.canonicalize_disease(value) for value in aliases]
        self.assertEqual({item["disease_id"] for item in canonical}, {"influenza"})
        self.assertEqual({item["disease_name_zh"] for item in canonical}, {"流行性感冒"})

    def test_multiple_disease_report_remains_an_aggregate(self):
        item = builder.canonicalize_disease("病毒性肝炎、肺结核、新型冠状病毒感染、流行性感冒")
        self.assertEqual(item["disease_id"], "multiple-notifiable-diseases")
        self.assertTrue(item["disease_is_aggregate"])

    def test_current_upstream_labels_have_stable_english_names(self):
        expected = {
            "儿童急性呼吸道": ("pediatric-acute-respiratory-illness", "Pediatric acute respiratory illness"),
            "创伤弧菌": ("vibrio-vulnificus-infection", "Vibrio vulnificus infection"),
            "埃博拉": ("ebola-virus-disease", "Ebola virus disease"),
            "李斯特菌": ("listeriosis", "Listeriosis"),
            "麻疹": ("measles", "Measles"),
            "沙门氏菌": ("salmonellosis", "Salmonellosis"),
            "钩端螺旋体病": ("leptospirosis", "Leptospirosis"),
        }

        for raw_label, (disease_id, english_name) in expected.items():
            with self.subTest(raw_label=raw_label):
                item = builder.canonicalize_disease(raw_label)
                self.assertEqual(item["disease_id"], disease_id)
                self.assertEqual(item["disease_name_en"], english_name)

    def test_chinese_scale_extracts_cases_and_deaths(self):
        scale = builder.parse_scale("累计报告56,422例登革热病例,死亡35例")
        self.assertEqual(scale["cases"], 56422)
        self.assertEqual(scale["deaths"], 35)
        self.assertEqual(scale["period_type"], "cumulative")


class IdentityAndFeedTests(unittest.TestCase):
    def test_source_projection_escapes_text_and_is_stable_on_rebuild(self):
        raw = {"source": "https://example.org/b", "original_date": "2026-08-12",
               "disease": "猴痘", "disease_original": "M痘", "sources": [
            {"url": "https://example.org/b", "date": "2026-08-12", "source_org": "B", "body": "private"},
            {"url": "https://example.org/a", "original_date": "2026-08-11", "organization": "A <test>"},
            {"url": "https://user:pass@example.org/c"}, {"url": "javascript:void(0)"}, None,
        ]}
        row = builder.normalize_record(raw)
        self.assertEqual(row["disease_raw"], "M痘")
        self.assertEqual([x["date"] for x in row["sources"]], ["2026-08-11", "2026-08-12"])
        self.assertNotIn("private", json.dumps(row["sources"]))
        self.assertEqual(builder.normalize_record(row)["sources"], row["sources"])
        self.assertIn("A &lt;test&gt;", builder.build_rss_description(row))
        self.assertEqual(builder.source_links_html(row).count("<li>"), 2)
        raw["sources"].reverse()
        self.assertEqual(builder.normalize_record(raw)["content_hash"], row["content_hash"])
        raw["sources"] = []
        self.assertNotEqual(builder.normalize_record(raw)["content_hash"], row["content_hash"])

    def test_source_url_encodes_spaces_without_changing_structure(self):
        normalized = builder.normalize_source_url(
            "https://example.org/reports/Weekly Bulletin 26.pdf?lang=zh cn"
        )
        self.assertEqual(
            normalized,
            "https://example.org/reports/Weekly%20Bulletin%2026.pdf?lang=zh%20cn",
        )

    def test_signal_id_is_stable_when_event_date_is_corrected(self):
        first = builder.derive_record_ids("https://example.org/report", "influenza", "South Africa", "2026-06-22")
        second = builder.derive_record_ids("https://example.org/report", "influenza", "South Africa", "2026-06-23")
        self.assertEqual(first[1], second[1])
        self.assertEqual(first[0], second[0])

    def test_rss_uses_first_seen_not_event_date(self):
        records = [
            {
                "event_id": "evt_123",
                "first_seen_at": "2026-08-13T01:00:00Z",
                "updated_at": "2026-08-13T01:00:00Z",
                "event_start_date": "2026-08-01",
            },
            {
                "event_id": "evt_456",
                "first_seen_at": "2026-08-12T01:00:00Z",
                "updated_at": "2026-08-12T01:00:00Z",
                "event_start_date": "2026-08-13",
            },
        ]
        selected, _ = builder.select_daily_records(records, datetime(2026, 8, 13, 4, tzinfo=timezone.utc))
        self.assertEqual([record["event_id"] for record in selected], ["evt_123"])

    def test_legacy_record_does_not_become_new_when_ingest_recovers(self):
        build_utc = datetime(2026, 8, 13, 4, tzinfo=timezone.utc)
        raw = {
            "source": "https://example.org/legacy",
            "disease": "登革热",
            "location": "亚洲",
            "original_date": "2026-07-01",
        }
        previous = {
            "source": "https://example.org/legacy",
            "first_seen_at": "",
            "updated_at": "",
            "content_hash": "",
            "revision": 1,
        }
        normalized = builder.normalize_record(
            raw,
            build_utc=build_utc,
            observed_at="2026-08-13T04:00:00Z",
            previous_record=previous,
        )
        self.assertEqual(normalized["first_seen_at"], "")
        self.assertEqual(normalized["seen_at_status"], "unavailable_for_legacy_snapshot")

    def test_new_signal_receives_first_seen_time(self):
        build_utc = datetime(2026, 8, 13, 4, tzinfo=timezone.utc)
        normalized = builder.normalize_record(
            {
                "source": "https://example.org/new",
                "disease": "登革热",
                "location": "亚洲",
                "original_date": "2026-08-12",
            },
            build_utc=build_utc,
            observed_at="2026-08-13T04:00:00Z",
            previous_record=None,
        )
        self.assertEqual(normalized["first_seen_at"], "2026-08-13T04:00:00Z")
        self.assertEqual(normalized["seen_at_status"], "observed")


class SnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = json.loads((ROOT / "data" / "records.json").read_text(encoding="utf-8"))
        cls.manifest = json.loads((ROOT / "data" / "v1" / "manifest.json").read_text(encoding="utf-8"))

    def test_public_snapshot_excludes_original_full_text(self):
        self.assertFalse(any("original_text" in record for record in self.records))

    def test_snapshot_has_no_future_sort_dates(self):
        generated = builder.parse_utc_timestamp(self.manifest["build_generated_at"])
        build_date = generated.astimezone(builder.RSS_TIMEZONE).date().isoformat()
        self.assertFalse(any((record.get("date_sort") or "") > build_date for record in self.records))

    def test_index_and_archive_reference_the_published_snapshot(self):
        text = (ROOT / "index.html").read_text(encoding="utf-8")
        meta = json.loads((ROOT / "data" / "build_meta.json").read_text(encoding="utf-8"))
        stamp = self.manifest["build_generated_at"]
        self.assertIn(f'generatedAt: "{stamp}"', text)
        version = re.sub(r"\D", "", stamp)
        for path in ("records.json", "v1/manifest.json", "epietl_public.json"):
            self.assertIn(f'./data/{path}?v={version}"', text)
        self.assertIn(f'href="./{meta["daily_archive_path"]}"', text)
        self.assertTrue((ROOT / meta["daily_archive_path"]).is_file())
        self.assertEqual(self.manifest["source_link_count"], sum(len(r["sources"]) for r in self.records))

    def test_event_pages_keep_every_report_link(self):
        for row in self.records:
            page = ROOT / "events" / row["event_id"] / "index.html"
            text = page.read_text(encoding="utf-8")
            for link in row["sources"]:
                self.assertIn(f'href="{builder.html_escape(link["url"])}"', text)
            self.assertFalse(any(line != line.rstrip() for line in text.splitlines()))

    def test_manifest_separates_build_and_data_time(self):
        self.assertIsNotNone(builder.parse_utc_timestamp(self.manifest["build_generated_at"]))
        self.assertEqual(self.manifest["data_as_of"], max(r["date_sort"] for r in self.records))
        self.assertIn(self.manifest["source_status"], {"healthy", "degraded", "stale"})
        if self.manifest["source_status"] == "healthy":
            self.assertTrue(self.manifest["quality_gate"]["passed"])
            self.assertTrue(self.manifest["quality_gate"]["ingest_accepted"])
        else:
            self.assertFalse(self.manifest["quality_gate"]["ingest_accepted"])

    def test_same_day_reports_and_late_ingestion_both_preserve_source_date(self):
        for day in ("2026-10-02", "2026-10-03"):
            status = builder.build_status_payload(
                build_utc=datetime(2026, 10, 3, 5, tzinfo=timezone.utc),
                records=[{"date_sort": day}], warnings=[], retained_existing_snapshot=False,
                ingest_accepted=True, previous_meta={}, quality_report={"gate_passed": True},
            )
            self.assertEqual(status["data_as_of"], day)
            self.assertEqual(status["build_generated_at"], "2026-10-03T05:00:00Z")

    def test_compatibility_csv_excludes_third_party_full_text(self):
        with (ROOT / "data" / "weekly_merged_latest.csv").open(
            encoding="utf-8-sig", newline=""
        ) as handle:
            reader = csv.DictReader(handle)
            headers = set(reader.fieldnames or [])
            rows = list(reader)
        self.assertNotIn("原文", headers)
        self.assertNotIn("original_text", headers)
        self.assertTrue(all(len(value or "") <= 2000 for row in rows for value in row.values()))


if __name__ == "__main__":
    unittest.main()
