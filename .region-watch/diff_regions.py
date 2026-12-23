#!/usr/bin/env python3
import html, json, os, re, sys, requests
from collections import defaultdict
from datetime import datetime, timezone
from typing import Optional

# Region availability is read from the public Microsoft Learn pages, which serve Markdown when
# requested with "Accept: text/markdown". The MicrosoftDocs/azure-ai-docs GitHub repo that used to
# back these pages is no longer public.
LEARN_BASE = "https://learn.microsoft.com/en-us/azure/foundry/"

# Each source names the heading that carries the deployment type for its tables ("h2", "h3" or
# "tab"), and maps that heading's text to a snapshot SKU key. Tables under unmapped headings are
# ignored. Keys match the historical model-matrix file names so labels and docs stay stable.
LEARN_SOURCES = [
    {
        "name": "models-sold-directly-by-azure-region-availability",
        "url": LEARN_BASE + "foundry-models/concepts/models-sold-directly-by-azure-region-availability",
        "heading": "h2",
        "sections": {
            "global standard": "standard-global",
            "data zone standard": "datazone-standard",
            "standard/regional": "standard-models",
            "global provisioned managed": "provisioned-global",
            "data zone provisioned managed": "datazone-provisioned-managed",
            "regional provisioned managed": "provisioned-models",
            "global batch": "global-batch",
            "data zone batch": "global-batch-datazone",
        },
    },
    {
        "name": "models-from-partners",
        "url": LEARN_BASE + "foundry-models/concepts/models-from-partners",
        "heading": "h3",
        "within_h2": "region availability by deployment type",
        "sections": {
            "global standard": "marketplace-deployments-standard",
            "data zone standard": "marketplace-deployments-datazone-standard",
        },
    },
    {
        "name": "priority-processing",
        "url": LEARN_BASE + "openai/concepts/priority-processing",
        "heading": "tab",
        "sections": {
            "global standard": "standard-global-priority-processing",
            "data zone standard": "datazone-standard-priority-processing",
        },
    },
    {
        "name": "models-sold-directly-by-azure-gov",
        "url": LEARN_BASE + "foundry-models/concepts/models-sold-directly-by-azure-gov",
        "heading": "tab",
        "sections": {
            "data zone standard": "datazone-standard-gov",
            "data zone provisioned managed": "datazone-provisioned-managed-gov",
            "standard": "standard-models-gov",
            "provisioned managed": "provisioned-models-gov",
        },
    },
    # The pages below list deployment types as table columns instead of regions.
    {
        "name": "model-router",
        "url": LEARN_BASE + "openai/concepts/model-router-models",
        "kind": "type_columns",
        "within_h2": "supported regions",
        "model": "model-router",
        "columns": {
            "global standard": "standard-global",
            "data zone standard": "datazone-standard",
        },
    },
    {
        # Fireworks states regions in prose: global types run in every global Azure region (we use
        # the regions Foundry offers Global Standard in) and data zone types in the US regions
        # bulleted under "Region availability".
        "name": "fireworks-model-catalog",
        "url": LEARN_BASE + "how-to/fireworks/fireworks-model-catalog",
        "kind": "type_columns",
        "datazone_regions_h2": "region availability",
        "columns": {
            "global standard": "standard-global",
            "data zone standard": "datazone-standard",
            "global provisioned": "provisioned-global",
            "data zone provisioned": "datazone-provisioned-managed",
        },
    },
]

# Refuse to overwrite the snapshot when the fresh scrape lost more than this share of models,
# unless ALLOW_SNAPSHOT_SHRINK=1. Guards against a docs restructure silently wiping the data.
MAX_MODEL_LOSS_RATIO = 0.5

# Azure region codes -> display names
REGION_MAP = {
    "eastus": "East US", "eastus2": "East US 2", "westus": "West US", "westus2": "West US 2", "westus3": "West US 3",
    "centralus": "Central US", "northcentralus": "North Central US", "southcentralus": "South Central US",
    "westcentralus": "West Central US", "brazilsouth": "Brazil South", "brazilsoutheast": "Brazil Southeast",
    "canadacentral": "Canada Central", "canadaeast": "Canada East",
    "northeurope": "North Europe", "westeurope": "West Europe", "uksouth": "UK South", "ukwest": "UK West",
    "francecentral": "France Central", "francesouth": "France South",
    "germanynorth": "Germany North", "germanywestcentral": "Germany West Central",
    "switzerlandnorth": "Switzerland North", "switzerlandwest": "Switzerland West",
    "norwayeast": "Norway East", "norwaywest": "Norway West", "swedencentral": "Sweden Central", "swedensouth": "Sweden South",
    "spaincentral": "Spain Central", "italynorth": "Italy North", "polandcentral": "Poland Central",
    "netherlandswest": "Netherlands West", "finlandcentral": "Finland Central",
    "uaenorth": "UAE North", "uaecentral": "UAE Central", "qatarcentral": "Qatar Central",
    "saudiarabiacentral": "Saudi Arabia Central",
    "southafricanorth": "South Africa North", "southafricawest": "South Africa West",
    "eastasia": "East Asia", "southeastasia": "Southeast Asia",
    "japaneast": "Japan East", "japanwest": "Japan West", "koreacentral": "Korea Central", "koreasouth": "Korea South",
    "australiaeast": "Australia East", "australiasoutheast": "Australia Southeast",
    "australiacentral": "Australia Central", "australiacentral2": "Australia Central 2",
    "indiacentral": "India Central", "indiasouth": "India South", "westindia": "West India",
    "centralindia": "Central India", "southindia": "South India",
    "jioindiawest": "Jio India West", "jioindiacentral": "Jio India Central",
    "mexicocentral": "Mexico Central", "chilecentral": "Chile Central", "israelcentral": "Israel Central",
    "newzealandnorth": "New Zealand North", "indonesiacentral": "Indonesia Central",
    "malaysiawest": "Malaysia West", "taiwannorth": "Taiwan North", "austriaeast": "Austria East",
    "belgiumcentral": "Belgium Central", "denmarkeast": "Denmark East",
}

def normalize_model_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())

def normalize_region_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())

REGION_LOOKUP = {normalize_region_key(k): v for k, v in REGION_MAP.items()}

SKU_LABEL_OVERRIDES = {
    "standard-models": "Standard (all)",
    "standard-global": "Standard global deployments",
    "standard-gpt-4": "Standard GPT-4",
    "standard-gpt-35-turbo": "Standard GPT-3.5 Turbo",
    "standard-chat-completions": "Standard chat completions",
    "standard-completions": "Standard completions",
    "standard-embeddings": "Standard embeddings",
    "standard-audio": "Standard audio",
    "standard-image-generation": "Standard image generation",
    "provisioned-models": "Provisioned (PTU managed)",
    "provisioned-global": "Provisioned global",
    "datazone-standard": "Datazone standard",
    "datazone-provisioned-managed": "Datazone provisioned managed",
    "global-batch": "Global batch",
    "global-batch-datazone": "Global batch datazone",
    "quota": "Quota",
    "marketplace-deployments-datazone-standard": "Marketplace Deployments Datazone Standard",
}

def parse_env_list(name: str, normalizer=None) -> set:
    raw = os.getenv(name, "")
    items = set()
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        if normalizer:
            token = normalizer(token)
        items.add(token)
    return items

def sku_label(slug: str) -> str:
    if slug in SKU_LABEL_OVERRIDES:
        return SKU_LABEL_OVERRIDES[slug]
    words = re.split(r"[-_]+", slug)
    return " ".join(word.capitalize() for word in words if word)

def fetch_markdown(url: str) -> str:
    resp = requests.get(
        url,
        headers={"Accept": "text/markdown", "User-Agent": "foundry-model-availability-notifications"},
        timeout=60,
    )
    resp.raise_for_status()
    if "markdown" not in resp.headers.get("Content-Type", "").lower():
        raise ValueError(f"expected Markdown from {url}, got {resp.headers.get('Content-Type')!r}")
    return resp.text

def split_cells(row: str, allow_no_leading_pipe: bool = False) -> list:
    row = row.strip()
    if not row:
        return []
    if not row.startswith("|"):
        if not allow_no_leading_pipe:
            return []
        # For MaaS format, some data rows don't start with |
        # but still end with | and have | separators
        if "|" not in row:
            return []
        # Add leading | for consistent parsing
        row = "|" + row
    return [c.strip() for c in row.strip().strip("|").split("|")]

def plain_cell(cell: str) -> str:
    """Strip Learn Markdown decoration: footnotes (^1^, <sup>), links, code ticks and emphasis."""
    cell = html.unescape(cell)
    cell = re.sub(r"<sup>.*?</sup>", "", cell)
    cell = re.sub(r"\^[^^\s|]+\^", "", cell)
    cell = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell)
    cell = re.sub(r"<br\s*/?>", "<br>", cell)
    return re.sub(r"[ \t]+", " ", cell.replace("*", "").replace("`", "")).strip()

def parse_model_names(cell: str) -> list:
    cell = plain_cell(cell)
    if not cell:
        return []
    models = []
    seen = set()
    for segment in re.split(r"<br\s*/?>|\n|;", cell):
        segment = segment.strip()
        if not segment:
            continue
        base = segment.split(",")[0].split("/")[0].strip(" -")
        base = re.sub(r"\s+", " ", base)
        if not base or base.lower() in {"region", "model"}:
            continue
        key = normalize_model_name(base)
        if not key or key in seen:
            continue
        seen.add(key)
        models.append(base)
    return models

def is_available_cell(cell: str) -> bool:
    if not cell:
        return False
    if "✅" in cell or "✔" in cell:
        return True
    return cell.strip().lower() in {"yes", "y", "true"}

def format_region_name(cell: str) -> Optional[str]:
    cell = re.sub(r"<br\s*/?>", " ", cell)
    cell = " ".join(cell.split())
    if not cell:
        return None
    key = normalize_region_key(cell)
    return REGION_LOOKUP.get(key, cell)



def parse_table(table: str) -> dict:
    rows = [line for line in table.strip().splitlines() if line.strip()]
    if len(rows) < 3:
        return {}

    header_cells = split_cells(rows[0])
    if not header_cells:
        return {}

    first_header = header_cells[0].lower()
    header_regions = [format_region_name(cell) for cell in header_cells]
    header_models = [parse_model_names(cell) for cell in header_cells]
    model_regions = defaultdict(set)

    if "model" in first_header and any(header_regions[1:]):
        for row in rows[2:]:  # skip separator row
            cells = split_cells(row)
            if not cells:
                continue
            models = parse_model_names(cells[0])
            if not models:
                continue
            for idx, region in enumerate(header_regions):
                if idx == 0 or idx >= len(cells) or not region:
                    continue
                if is_available_cell(cells[idx]):
                    for model in models:
                        model_regions[model].add(region)
        return model_regions

    for row in rows[2:]:  # skip separator row
        cells = split_cells(row)
        if not cells:
            continue
        region = format_region_name(cells[0])
        if not region:
            continue
        for idx, models in enumerate(header_models):
            if idx >= len(cells) or not models:
                continue
            if is_available_cell(cells[idx]):
                for model in models:
                    model_regions[model].add(region)

    return model_regions

def parse_table_versions(table: str) -> dict:
    """{model: {version: set(regions)}} for a model x region table with a Version column. Versions of
    one model retire on different dates and don't run in the same regions."""
    rows = [split_cells(line) for line in table.strip().splitlines() if line.strip()]
    result = defaultdict(lambda: defaultdict(set))
    if len(rows) < 3:
        return result
    header = [plain_cell(cell) for cell in rows[0]]
    column = next((idx for idx, name in enumerate(header) if name.lower() == "version"), None)
    if column is None or "model" not in header[0].lower():
        return result
    for cells in rows[2:]:
        if len(cells) <= column:
            continue
        version = plain_cell(cells[column])
        for model in parse_model_names(cells[0]):
            for idx in range(column + 1, min(len(cells), len(header))):
                if version and is_available_cell(cells[idx]):
                    result[model][version].add(format_region_name(header[idx]))
    return result


def _clean_heading(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return " ".join(text.replace("*", "").split()).lower()


def iter_tables(markdown: str):
    """Yield (headings, table_text) for each pipe table, with the active h2/h3/h4 and tab headings.

    Learn Markdown renders tab groups as "# [Title](#tab/id)" lines that end at a "---" rule.
    """
    headings: dict = {}
    table: list = []

    def flush():
        if table:
            yield dict(headings), "\n".join(table) + "\n"
            table.clear()

    for line in markdown.splitlines():
        if line.startswith("|"):
            table.append(line)
            continue
        yield from flush()
        tab = re.match(r"^#\s+\[(.+?)\]\(#tab/[^)]*\)\s*$", line)
        if tab:
            headings["tab"] = _clean_heading(tab.group(1))
            continue
        heading = re.match(r"^(#{2,4})\s+(.+?)\s*#*\s*$", line)
        if heading:
            level = len(heading.group(1))
            headings[f"h{level}"] = _clean_heading(heading.group(2))
            for deeper in range(level + 1, 5):
                headings.pop(f"h{deeper}", None)
            if level == 2:
                headings.pop("tab", None)
            continue
        if line.strip() == "---":
            headings.pop("tab", None)
    yield from flush()


def extract_source_models(markdown: str, source: dict) -> dict:
    """Return {sku_key: {model: set(regions)}} for one Learn page."""
    result = defaultdict(lambda: defaultdict(set))
    unmapped = set()
    for headings, table in iter_tables(markdown):
        if source.get("within_h2") and headings.get("h2") != source["within_h2"]:
            continue
        section = headings.get(source["heading"])
        if not section:
            continue
        sku = source["sections"].get(section)
        data = parse_table(table)
        if not sku:
            if data:
                unmapped.add(section)
            continue
        for model, regions in data.items():
            result[sku][model].update(regions)
    for section in sorted(unmapped):
        print(f"Warning: {source['name']}: ignoring unmapped section {section!r}", file=sys.stderr)
    return result


def extract_source_versions(markdown: str, source: dict) -> dict:
    """{sku_key: {model: {version: [regions]}}} for a region-matrix page."""
    result: dict = {}
    for headings, table in iter_tables(markdown):
        if source.get("within_h2") and headings.get("h2") != source["within_h2"]:
            continue
        sku = source["sections"].get(headings.get(source["heading"]))
        if not sku:
            continue
        for model, versions in parse_table_versions(table).items():
            known = result.setdefault(sku, {}).setdefault(model, {})
            for version, regions in versions.items():
                known[version] = sorted({*known.get(version, []), *regions})
    return result


def section_region_codes(markdown: str, h2: str) -> set:
    """Regions written as `code` in the prose of one h2 section."""
    regions = set()
    current = None
    for line in markdown.splitlines():
        heading = re.match(r"^##\s+(.+?)\s*$", line)
        if heading:
            current = _clean_heading(heading.group(1))
            continue
        if current == h2:
            for code in re.findall(r"`([a-z0-9]+)`", line):
                if normalize_region_key(code) in REGION_LOOKUP:
                    regions.add(REGION_LOOKUP[normalize_region_key(code)])
    return regions


def parse_type_columns_table(table: str, source: dict, scope_regions) -> dict:
    """Parse a table whose columns are deployment types. Rows are either regions (for a single
    model named by the source) or models (whose regions come from scope_regions(sku))."""
    rows = [line for line in table.strip().splitlines() if line.strip()]
    result = defaultdict(lambda: defaultdict(set))
    if len(rows) < 3:
        return result
    header = [plain_cell(cell).lower() for cell in split_cells(rows[0])]
    col_sku = {idx: source["columns"][name] for idx, name in enumerate(header) if name in source["columns"]}
    if not col_sku:
        return result
    if header[0] == "region":
        model = source["model"]
        for row in rows[2:]:
            cells = split_cells(row)
            region = format_region_name(plain_cell(cells[0])) if cells else None
            if not region:
                continue
            for idx, sku in col_sku.items():
                if idx < len(cells) and is_available_cell(cells[idx]):
                    result[sku][model].add(region)
        return result
    name_col = next((idx for idx, name in enumerate(header) if name in ("model name", "model")), None)
    if name_col is None:
        return result
    for row in rows[2:]:
        cells = split_cells(row)
        if len(cells) <= name_col:
            continue
        for model in parse_model_names(cells[name_col]):
            for idx, sku in col_sku.items():
                if idx < len(cells) and is_available_cell(cells[idx]):
                    result[sku][model].update(scope_regions(sku))
    return result


def extract_type_columns_models(markdown: str, source: dict, global_regions: set) -> dict:
    datazone_regions = set()
    if source.get("datazone_regions_h2"):
        datazone_regions = section_region_codes(markdown, source["datazone_regions_h2"])
        if not datazone_regions:
            raise RuntimeError(f"No data zone regions found in {source['url']}")

    def scope_regions(sku: str) -> set:
        return datazone_regions if "datazone" in sku else global_regions

    result = defaultdict(lambda: defaultdict(set))
    for headings, table in iter_tables(markdown):
        if source.get("within_h2") and headings.get("h2") != source["within_h2"]:
            continue
        for sku, models in parse_type_columns_table(table, source, scope_regions).items():
            for model, regions in models.items():
                result[sku][model].update(regions)
    return result


def build_current_snapshot(sources: list, last_read: Optional[dict] = None) -> tuple:
    """Scrape every source. Returns (snapshot, read, failed): what each source said, and the error
    of each one that could not be read.

    One page that moved or changed shape must not silence the others, and must not read as models
    disappearing either. So a failed source repeats what it said last time (last_read) and is
    reported instead. Raises when a source fails with nothing to repeat, or when all of them fail."""
    combined = defaultdict(lambda: defaultdict(set))
    read = {}
    failed = {}

    def scrape(source: dict, extract) -> None:
        name = source["name"]
        try:
            markdown = fetch_markdown(source["url"])
            by_sku = extract(markdown)
            if not any(by_sku.values()):
                raise RuntimeError(f"No model availability tables parsed from {source['url']}")
            read[name] = {
                "skus": {sku: {model: sorted(regions) for model, regions in models.items()} for sku, models in by_sku.items()},
                "versions": extract_source_versions(markdown, source) if source.get("kind", "matrix") == "matrix" else {},
            }
        except Exception as exc:
            if name not in (last_read or {}):
                raise
            failed[name] = str(exc)
            read[name] = last_read[name]
            print(f"Warning: {name}: {exc}. Repeating what it said last time.", file=sys.stderr)
        for sku, models in read[name]["skus"].items():
            for model, regions in models.items():
                combined[model][sku].update(regions)

    # Region-matrix pages first: they define the Global Standard footprint used by type_columns pages.
    for source in sources:
        if source.get("kind", "matrix") == "matrix":
            scrape(source, lambda markdown, source=source: extract_source_models(markdown, source))
    global_regions = {
        region
        for skus in combined.values()
        for region in skus.get("standard-global", ())
        if region in REGION_LOOKUP.values()
    }
    for source in sources:
        if source.get("kind") == "type_columns":
            scrape(source, lambda markdown, source=source: extract_type_columns_models(markdown, source, global_regions))
    if len(failed) == len(sources):
        raise RuntimeError("; ".join(failed.values()))

    result = {}
    for model in sorted(combined.keys(), key=str.lower):
        sku_map = combined[model]
        all_regions = set()
        formatted_skus = {}
        for sku_key in sorted(sku_map.keys()):
            regions = sorted(sku_map[sku_key])
            if not regions:
                continue
            all_regions.update(regions)
            formatted_skus[sku_key] = {
                "label": sku_label(sku_key),
                "regions": regions,
            }
        if not formatted_skus:
            continue
        result[model] = {
            "all": sorted(all_regions),
            "skus": formatted_skus,
        }
    return result, read, failed

def write_status(path: str, now: str, failed: dict) -> None:
    """When availability was last read, and which sources could not be, since when."""
    previous = load_snapshot(path).get("failed_sources", {})
    status = {
        "checked_at": now,
        "failed_sources": {
            name: {"since": previous.get(name, {}).get("since", now), "error": error}
            for name, error in sorted(failed.items())
        },
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(status, handle, indent=2)
        handle.write("\n")

def _history_filename(now: datetime) -> str:
    base = now.strftime("%Y%m%dT%H%M%S")
    millis = int(now.microsecond / 1000)
    return f"diff-{base}{millis:03d}Z.json"

def write_diff_history(changes: dict, timestamp: str, now: datetime) -> None:
    if not changes:
        return
    history_dir = ".region-watch/history"
    os.makedirs(history_dir, exist_ok=True)
    payload = {
        "timestamp": timestamp,
        "changes": changes,
    }
    filename = os.path.join(history_dir, _history_filename(now))
    with open(filename, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)

def filter_models(data: dict) -> dict:
    """Filter models based on environment variables.
    
    By default (when no filters are set), returns all models.
    Only applies filtering when MODEL_MATRIX_INCLUDE_MODELS or MODEL_MATRIX_EXCLUDE_MODELS are set.
    """
    include_models = parse_env_list("MODEL_MATRIX_INCLUDE_MODELS", normalize_model_name)
    exclude_models = parse_env_list("MODEL_MATRIX_EXCLUDE_MODELS", normalize_model_name)

    # If no filters are set, return all models (default behavior for mkdocs pages)
    if not include_models and not exclude_models:
        return data

    filtered = {}
    for model, info in data.items():
        key = normalize_model_name(model)
        if include_models and key not in include_models:
            continue
        if key in exclude_models:
            continue
        filtered[model] = info
    return filtered

def load_snapshot(path: str) -> dict:
    return json.load(open(path, "r", encoding="utf-8")) if os.path.exists(path) else {}

def _normalize_model_entry(entry) -> dict:
    if isinstance(entry, dict):
        all_regions = entry.get("all", [])
        skus = entry.get("skus", {})
        normalized_skus = {}
        for sku_key, sku_value in skus.items():
            if isinstance(sku_value, dict):
                normalized_skus[sku_key] = {
                    "label": sku_value.get("label", sku_label(sku_key)),
                    "regions": sku_value.get("regions", []),
                }
            elif isinstance(sku_value, list):
                normalized_skus[sku_key] = {
                    "label": sku_label(sku_key),
                    "regions": sku_value,
                }
        return {
            "all": all_regions,
            "skus": normalized_skus,
        }
    if isinstance(entry, list):
        return {"all": entry, "skus": {}}
    return {"all": [], "skus": {}}

def diff(old: dict, new: dict) -> dict:
    changes = {}
    for model, info in new.items():
        new_info = _normalize_model_entry(info)
        old_info = _normalize_model_entry(old.get(model, {}))

        overall_added = sorted(set(new_info["all"]) - set(old_info["all"]))
        overall_removed = sorted(set(old_info["all"]) - set(new_info["all"]))

        sku_changes = {}
        for sku_key, sku_detail in new_info["skus"].items():
            old_sku_detail = old_info["skus"].get(sku_key, {"label": sku_detail["label"], "regions": []})
            added = sorted(set(sku_detail["regions"]) - set(old_sku_detail.get("regions", [])))
            removed = sorted(set(old_sku_detail.get("regions", [])) - set(sku_detail["regions"]))
            if added or removed or sku_key not in old_info["skus"]:
                sku_changes[sku_key] = {
                    "label": sku_detail["label"],
                    "added": added,
                    "removed": removed,
                }

        for sku_key, old_sku_detail in old_info["skus"].items():
            if sku_key not in new_info["skus"]:
                sku_changes[sku_key] = {
                    "label": old_sku_detail.get("label", sku_label(sku_key)),
                    "added": [],
                    "removed": sorted(old_sku_detail.get("regions", [])),
                    "sku_removed": True,
                }

        if overall_added or overall_removed or sku_changes:
            changes[model] = {
                "all": {"added": overall_added, "removed": overall_removed},
                "skus": sku_changes,
            }

    # Detect models removed entirely
    for model, old_info in old.items():
        if model not in new:
            normalized_old = _normalize_model_entry(old_info)
            changes[model] = {
                "all": {"added": [], "removed": normalized_old["all"]},
                "skus": {
                    sku: {
                        "label": detail.get("label", sku_label(sku)),
                        "added": [],
                        "removed": detail.get("regions", []),
                        "sku_removed": True,
                    }
                    for sku, detail in normalized_old["skus"].items()
                },
                "model_removed": True,
            }

    return changes

def main() -> int:
    snap_path = ".region-watch/regions_snapshot.json"
    sources_path = ".region-watch/sources.json"
    baseline = load_snapshot(snap_path)
    try:
        current, read, failed = build_current_snapshot(LEARN_SOURCES, load_snapshot(sources_path))
        current = filter_models(current)
    except Exception as exc:
        print(f"Error: could not build region snapshot: {exc}", file=sys.stderr)
        return 1

    if not current:
        print("Error: scrape returned no models; leaving snapshot unchanged.", file=sys.stderr)
        return 1
    if (
        baseline
        and len(current) < len(baseline) * (1 - MAX_MODEL_LOSS_RATIO)
        and os.getenv("ALLOW_SNAPSHOT_SHRINK") != "1"
    ):
        print(
            f"Error: scrape found {len(current)} models vs {len(baseline)} in the snapshot; "
            "refusing to overwrite. Set ALLOW_SNAPSHOT_SHRINK=1 if this is expected.",
            file=sys.stderr,
        )
        return 1

    if not baseline:
        baseline = current

    changes = diff(baseline, current)
    now = datetime.now(timezone.utc)
    timestamp_iso = now.isoformat()
    file_names = [source["name"] for source in LEARN_SOURCES]
    output = {
        "timestamp": timestamp_iso,
        "changes": changes,
        "current": current,
        "files": file_names,
        "failed_sources": failed,
    }
    print(json.dumps(output, indent=2))

    write_diff_history(changes, timestamp_iso, now)

    if os.getenv("TEAMS_WEBHOOK") and any(
        change["all"]["added"]
        or change["all"]["removed"]
        or any(sku_change.get("added") or sku_change.get("removed") or sku_change.get("sku_removed") for sku_change in change["skus"].values())
        or change.get("model_removed")
        for change in changes.values()
    ):
        lines = ["Model region changes detected:"]
        for model, change in changes.items():
            if change["all"]["added"]:
                lines.append(f"• {model}: added -> {', '.join(change['all']['added'])}")
            if change["all"]["removed"]:
                lines.append(f"• {model}: removed -> {', '.join(change['all']['removed'])}")
            for sku_key, sku_change in change["skus"].items():
                if sku_change.get("added"):
                    lines.append(
                        f"  - {sku_change['label']} ({sku_key}): added -> {', '.join(sku_change['added'])}"
                    )
                if sku_change.get("removed"):
                    lines.append(
                        f"  - {sku_change['label']} ({sku_key}): removed -> {', '.join(sku_change['removed'])}"
                    )
                if sku_change.get("sku_removed"):
                    lines.append(f"  - {model} ({sku_change['label']} / {sku_key}): deployment type removed")
            if change.get("model_removed"):
                lines.append(f"• {model}: model removed from all regions")
        try:
            requests.post(os.getenv("TEAMS_WEBHOOK"), json={"text": "\n".join(lines)}, timeout=10)
        except Exception:
            pass

    os.makedirs(".region-watch", exist_ok=True)
    with open(snap_path, "w", encoding="utf-8") as handle:
        json.dump(current, handle, indent=2, sort_keys=True)
    with open(sources_path, "w", encoding="utf-8") as handle:
        json.dump(read, handle, indent=1, sort_keys=True)
    write_status(".region-watch/status.json", timestamp_iso, failed)

    return 0

if __name__ == "__main__":
    sys.exit(main())