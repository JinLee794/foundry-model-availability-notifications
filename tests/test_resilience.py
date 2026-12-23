"""A Microsoft Learn page that moves must not silence the watch (python -m unittest discover tests)."""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / ".region-watch")]
import diff_regions as watch
from generate_docs import availability_date_note, freshness_badge

MATRIX = {"name": "matrix", "url": "https://learn/matrix", "heading": "h2", "sections": {"global standard": "standard-global"}}
ROUTER = {"name": "router", "url": "https://learn/router", "kind": "type_columns", "model": "model-router",
          "within_h2": "supported regions", "columns": {"global standard": "standard-global"}}
MATRIX_PAGE = "## Global standard\n\n| Model | eastus | westus |\n| --- | --- | --- |\n| new-model | ✅ | |\n| old-model | ✅ | ✅ |\n"
ROUTER_PAGE = "## Supported regions\n\n| Region | Global Standard |\n| --- | --- |\n| Sweden Central | ✅ |\n"
MOVED_PAGE = "## What is model router\n\nThe table moved to another page.\n"


LAST_READ = {
    "matrix": {"versions": {}, "skus": {"standard-global": {"old-model": ["East US"], "gone-model": ["East US"], "model-router": ["Japan East"]}}},
    "router": {"versions": {}, "skus": {"standard-global": {"model-router": ["UK South"]}}},
}


def scrape(pages, last_read=LAST_READ):
    with mock.patch.object(watch, "fetch_markdown", side_effect=lambda url: pages[url]):
        return watch.build_current_snapshot([MATRIX, ROUTER], last_read)


def everything_known():
    combined = {}
    for source in LAST_READ.values():
        for sku, models in source["skus"].items():
            for model, regions in models.items():
                known = combined.setdefault(model, {"all": [], "skus": {sku: {"label": "", "regions": []}}})
                known["all"] = known["skus"][sku]["regions"] = sorted({*known["all"], *regions})
    return combined


class FailedSource(unittest.TestCase):
    def test_other_sources_are_still_read_and_reported(self):
        page = MATRIX_PAGE + "| model-router | | |\n"
        current, read, failed = scrape({MATRIX["url"]: page, ROUTER["url"]: MOVED_PAGE})
        self.assertEqual(list(failed), ["router"])
        self.assertEqual(read["router"], LAST_READ["router"], "so a second failed day still has it")
        changes = watch.diff(everything_known(), current)
        self.assertEqual(changes["new-model"]["all"]["added"], ["East US"])
        self.assertTrue(changes["gone-model"]["model_removed"], "a source that was read can still remove a model")
        self.assertEqual(current["model-router"]["all"], ["UK South"], "a model two pages describe keeps only the failed page's part")

    def test_a_failure_alone_is_never_a_change(self):
        same = "## Global standard\n\n| Model | eastus | japaneast |\n| --- | --- | --- |\n| old-model | ✅ | |\n| gone-model | ✅ | |\n| model-router | | ✅ |\n"
        current, _, failed = scrape({MATRIX["url"]: same, ROUTER["url"]: MOVED_PAGE})
        self.assertEqual((list(failed), watch.diff(everything_known(), current)), (["router"], {}))

    def test_with_nothing_to_repeat_or_nothing_readable_it_stops(self):
        with self.assertRaises(RuntimeError):
            scrape({MATRIX["url"]: MATRIX_PAGE, ROUTER["url"]: MOVED_PAGE}, last_read={})
        with self.assertRaises(RuntimeError):
            scrape({MATRIX["url"]: MOVED_PAGE, ROUTER["url"]: MOVED_PAGE})


class Status(unittest.TestCase):
    def test_a_failure_keeps_the_day_it_started(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "status.json")
            watch.write_status(path, "2026-11-18T07:00:00+00:00", {"router": "moved"})
            watch.write_status(path, "2026-11-19T07:00:00+00:00", {"router": "moved"})
            self.assertEqual(json.loads(Path(path).read_text())["failed_sources"]["router"]["since"][:10], "2026-11-18")
            watch.write_status(path, "2026-11-20T07:00:00+00:00", {})
            self.assertEqual(json.loads(Path(path).read_text())["failed_sources"], {})

    def test_the_page_says_when_data_was_read_not_when_it_was_built(self):
        status = {"checked_at": "2026-11-17T15:36:00+00:00", "failed_sources": {}}
        self.assertEqual(availability_date_note(status, datetime(2026, 11, 18)), "Availability checked 2026-11-17 15:36 UTC")
        self.assertIn("35 days ago", availability_date_note(status, datetime(2026, 12, 23)))
        self.assertIn("not recorded", availability_date_note({}, datetime(2026, 12, 23)))
        self.assertIn("Live · checked Nov 17, 2026", freshness_badge(status, datetime(2026, 11, 18)))
        self.assertIn("Out of date · last checked Nov 17, 2026", freshness_badge(status, datetime(2026, 12, 23)))


if __name__ == "__main__":
    unittest.main()
