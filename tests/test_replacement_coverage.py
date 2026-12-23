"""A retirement date belongs to a version, so its region counts must too."""
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / ".region-watch")]
import diff_regions as watch
import fetch_retirements
from generate_docs import build_availability_bits, build_replacement_coverage, build_version_bits

SOURCE = {"heading": "h2", "sections": {"regional provisioned managed": "provisioned-models", "standard/regional": "standard-models", "global standard": "standard-global"}}
REGIONS = """## Regional provisioned managed

| **Model** | **Version** | **eastus** | **westus** | **uksouth** |
| --- | --- | --- | --- | --- |
| gpt-old | 2024-05 | ✅ | ✅ | |
| gpt-old | 2024-08 | ✅ | | ✅ |
| gpt-mid | 1 | ✅ | | |

## Standard/regional

| **Model** | **Version** | **eastus** |
| --- | --- | --- |
| gpt-old | 2024-05 | ✅ |
| gpt-mid | 1 | ✅ |

## Global standard

| **Model** | **Version** | **eastus** |
| --- | --- | --- |
| gpt-old | 2024-08 | ✅ |
| gpt-new | 1 | ✅ |
"""
SCHEDULE = """## Models

### Azure OpenAI

| Model | Version | Lifecycle | Retirement date | Replacement |
| --- | --- | --- | --- | --- |
| gpt-old | 2024-05 | Deprecated | 2027-01-14^2^ | gpt-mid |
| gpt-old | 2024-08 | Deprecated | 2027-04-14 | Global and Data Zone: gpt-new (2026-09-22)Regional: gpt-mid (2025-11-13) |

^2^ Covers all offers. Regional Standard deployments retired on March 31, 2026; that date is unchanged.
"""


def coverage():
    by_sku = watch.extract_source_models(REGIONS, SOURCE)
    snapshot = {}
    for sku, models in by_sku.items():
        for model, regions in models.items():
            entry = snapshot.setdefault(model, {"all": [], "skus": {}})
            entry["skus"][sku] = {"label": watch.sku_label(sku), "regions": sorted(regions)}
            entry["all"] = sorted({*entry["all"], *regions})
    models, _ = fetch_retirements.parse(SCHEDULE)
    versions = build_version_bits({"page": {"versions": watch.extract_source_versions(REGIONS, SOURCE)}})
    groups, _ = build_replacement_coverage({"models": models}, build_availability_bits(snapshot), datetime(2026, 12, 23), versions)
    return groups


class Coverage(unittest.TestCase):
    def test_only_the_retiring_versions_regions_are_counted(self):
        first, _ = coverage()
        self.assertEqual((first["new"], first["versions"]), ("gpt-mid", ["2024-05"]))
        rows = {row["label"]: row for row in first["rows"]}
        self.assertEqual((rows["Regional Provisioned"]["total"], rows["Regional Provisioned"]["gaps"]), (2, ["West US"]), "UK South only runs the later version")
        self.assertNotIn("Global Standard", rows)

    def test_a_deployment_type_that_already_retired_is_not_offered_an_upgrade(self):
        first, second = coverage()
        self.assertTrue(first["regional_standard_retired"])
        self.assertNotIn("Regional Standard", [row["label"] for row in first["rows"]])
        self.assertFalse(second["regional_standard_retired"])

    def test_global_and_regional_deployments_can_have_different_replacements(self):
        _, second = coverage()
        self.assertEqual([(row["label"], row["to"] or second["new"], row["gaps"]) for row in second["rows"]],
                         [("Global Standard", "gpt-new", []), ("Regional Provisioned", "gpt-mid", ["UK South"])])


if __name__ == "__main__":
    unittest.main()
