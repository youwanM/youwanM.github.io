#!/usr/bin/env python3
"""Fetch, filter, override, and format HAL publications for both Website and CV.

Driven by content/publications.yml so you can:
- Fetch live from HAL and cache locally in data/hal_cache.json
- Whitelist or exclude specific HAL IDs separately for Website and CV
- Override individual fields (title, year, venue, authors, category, etc.)
- Add manual entries not yet deposited on HAL
- Export clean BibTeX (cv/references.bib) with automatic author highlighting

Standalone usage:
    python3 query_HAL.py            # fetch fresh HAL data and update cache + cv/references.bib
    python3 query_HAL.py --offline  # reuse data/hal_cache.json without hitting HAL
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import requests
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / "content" / "publications.yml"
DEFAULT_BIB = ROOT / "cv" / "references.bib"

HAL_API_URL = "https://api.archives-ouvertes.fr/search/"
HAL_FIELDS = (
    "title_s,authFullName_s,producedDateY_i,producedDateM_i,producedDate_tdate,"
    "docType_s,docSubType_s,label_s,uri_s,files_s,halId_s,doiId_s,language_s,"
    "journalTitle_s,conferenceTitle_s,volume_s,issue_s,page_s,city_s,country_s,publisher_s"
)

MAIN_TYPE_MAPPING = {
    "ART": "Journal articles",
    "COMM": "Conference papers",
    "POSTER": "Posters",
}
SUB_TYPE_MAPPING = {
    "PREPRINT": "Preprints",
    "WORKINGPAPER": "Preprints",
}
DEFAULT_CAT = "Talks & presentations"

CATEGORY_BIB_TYPE = {
    "Journal articles": "article",
    "Conference papers": "inproceedings",
    "Preprints": "misc",
    "Posters": "inproceedings",
    "Talks & presentations": "misc",
}

MONTH_NAMES = {
    1: "jan", 2: "feb", 3: "mar", 4: "apr", 5: "may", 6: "jun",
    7: "jul", 8: "aug", 9: "sep", 10: "oct", 11: "nov", 12: "dec",
}

# "Journal or conference name, Apr 2026, Location..." -> split venue name from rest
VENUE_SPLIT = re.compile(r"^(.*?),\s*((?:[A-Z][a-z]{2}\s)?\d{4}\b.*)$", re.S)


def first(value: Any, default: Any = "") -> Any:
    if isinstance(value, list):
        return value[0] if value else default
    return value if value is not None else default


def load_config(config_path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    with open(config_path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def get_category(doc: dict[str, Any]) -> str:
    sub = first(doc.get("docSubType_s"))
    if sub in SUB_TYPE_MAPPING:
        return SUB_TYPE_MAPPING[sub]
    if doc.get("docType_s") == "PREPRINT":
        return "Preprints"
    return MAIN_TYPE_MAPPING.get(doc.get("docType_s", ""), DEFAULT_CAT)


def venue_parts(doc: dict[str, Any], title: str) -> tuple[str, str]:
    """Split HAL label_s into (venue_name, rest), removing HAL ID and DOI."""
    label = BeautifulSoup(doc.get("label_s", ""), "html.parser").get_text()
    details = label.split(title)[-1] if title and title in label else label
    details = re.sub(r"\s*⟨hal-[^⟩]*⟩", "", details)
    details = re.sub(r"\s*⟨10\.[^⟩]*⟩", "", details)
    details = details.strip(". ")
    m = VENUE_SPLIT.match(details)
    if not m:
        return details, ""
    rest = re.sub(r"\.\s*\d{4}$", "", m.group(2).strip(". "))
    return m.group(1), rest


def fetch_hal_docs(idhal: str, cache_path: Path) -> list[dict[str, Any]]:
    """Fetch documents from HAL API and update cache atomically on success."""
    params = {
        "q": f"authIdHal_s:{idhal}",
        "sort": "producedDate_tdate desc",
        "rows": 1000,
        "fl": HAL_FIELDS,
        "wt": "json",
    }
    r = requests.get(HAL_API_URL, params=params, timeout=20)
    r.raise_for_status()
    docs = r.json().get("response", {}).get("docs", [])
    if not docs:
        raise ValueError("HAL returned zero documents; refusing to overwrite cache.")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(docs, f, ensure_ascii=False, indent=2)
    os.replace(tmp, cache_path)
    return docs


def load_cached_docs(cache_path: Path) -> list[dict[str, Any]]:
    if not cache_path.exists():
        return []
    with open(cache_path, encoding="utf-8") as f:
        return json.load(f)


def sanitize_bib_key(raw_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", raw_id)


def normalize_hal_doc(doc: dict[str, Any]) -> dict[str, Any]:
    title = first(doc.get("title_s"))
    uri = doc.get("uri_s", "")
    hal_id = doc.get("halId_s") or re.sub(r"v\d+$", "", uri.rsplit("/", 1)[-1])
    category = get_category(doc)
    venue, rest = venue_parts(doc, title)

    # Prefer structured journal/conference fields for BibTeX while keeping HAL venue formatting for web
    journal = first(doc.get("journalTitle_s"))
    conference = first(doc.get("conferenceTitle_s"))
    city = first(doc.get("city_s"))
    country = first(doc.get("country_s"))
    address = ", ".join(p for p in [city, country.upper() if len(country) == 2 else country] if p)

    langs = doc.get("language_s") or []
    lang = "fr" if "fr" in langs else "en"

    return {
        "id": hal_id,
        "bib_key": sanitize_bib_key(hal_id),
        "category": category,
        "title": title,
        "authors": [a.strip() for a in (doc.get("authFullName_s") or [])],
        "venue": venue or journal or conference,
        "venue_rest": rest,
        "journal": journal,
        "conference": conference,
        "year": doc.get("producedDateY_i") or 0,
        "month": doc.get("producedDateM_i"),
        "sort_date": doc.get("producedDate_tdate", ""),
        "volume": first(doc.get("volume_s")),
        "issue": first(doc.get("issue_s")),
        "pages": first(doc.get("page_s")),
        "address": address,
        "publisher": first(doc.get("publisher_s")),
        "doi": first(doc.get("doiId_s")),
        "url": uri,
        "pdf": doc["files_s"][0] if doc.get("files_s") else "",
        "bibtex_url": f"https://hal.science/{hal_id}/bibtex" if hal_id else "",
        "lang": lang,
        "bib_type": CATEGORY_BIB_TYPE.get(category, "misc"),
        "show_on": ["website", "cv"],
    }


def normalize_manual_doc(entry: dict[str, Any]) -> dict[str, Any]:
    pub_id = str(entry["id"])
    category = entry.get("category", "Preprints")
    year = int(entry.get("year") or 0)
    return {
        "id": pub_id,
        "bib_key": sanitize_bib_key(pub_id),
        "category": category,
        "title": entry.get("title", ""),
        "authors": list(entry.get("authors") or []),
        "venue": entry.get("venue", ""),
        "venue_rest": entry.get("venue_rest", str(year) if year else ""),
        "journal": entry.get("venue", "") if category == "Journal articles" else "",
        "conference": entry.get("venue", "") if category != "Journal articles" else "",
        "year": year,
        "month": entry.get("month"),
        "sort_date": f"{year:04d}-{int(entry.get('month') or 1):02d}-01",
        "volume": str(entry.get("volume", "")),
        "issue": str(entry.get("issue", "")),
        "pages": str(entry.get("pages", "")),
        "address": entry.get("address", ""),
        "publisher": entry.get("publisher", ""),
        "doi": entry.get("doi", ""),
        "url": entry.get("url", ""),
        "pdf": entry.get("pdf", ""),
        "bibtex_url": entry.get("bibtex_url", ""),
        "lang": entry.get("lang", "en"),
        "bib_type": entry.get("bib_type") or CATEGORY_BIB_TYPE.get(category, "misc"),
        "show_on": entry.get("show_on") or ["website", "cv"],
    }


def apply_overrides(doc: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    ov = overrides.get(doc["id"])
    if not ov:
        return doc
    merged = dict(doc)
    for k, v in ov.items():
        merged[k] = v
    if "category" in ov and "bib_type" not in ov:
        merged["bib_type"] = CATEGORY_BIB_TYPE.get(merged["category"], merged["bib_type"])
    return merged


def load_publications(
    config_path: Path = DEFAULT_CONFIG,
    fetch: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return (config, all_normalized_docs) from HAL (fetched or cached) + overrides + manual."""
    cfg = load_config(config_path)
    idhal = cfg.get("idhal", "youwan")
    cache_path = ROOT / cfg.get("cache_file", "data/hal_cache.json")

    raw_docs: list[dict[str, Any]] = []
    if fetch:
        try:
            raw_docs = fetch_hal_docs(idhal, cache_path)
            print(f"✅ Fetched {len(raw_docs)} documents from HAL (cached to {cache_path.relative_to(ROOT)})")
        except (requests.RequestException, ValueError) as e:
            print(f"⚠️  HAL fetch failed ({e}); falling back to cache {cache_path.relative_to(ROOT)}", file=sys.stderr)
            raw_docs = load_cached_docs(cache_path)
    else:
        raw_docs = load_cached_docs(cache_path)
        if not raw_docs:
            print(f"ℹ️  No HAL cache found at {cache_path.relative_to(ROOT)}; trying live HAL fetch...")
            try:
                raw_docs = fetch_hal_docs(idhal, cache_path)
                print(f"✅ Fetched {len(raw_docs)} documents from HAL")
            except (requests.RequestException, ValueError) as e:
                print(f"⚠️  HAL unreachable ({e}) and no cache available.", file=sys.stderr)

    overrides = cfg.get("overrides") or {}
    docs = [apply_overrides(normalize_hal_doc(d), overrides) for d in raw_docs]

    for manual in cfg.get("manual") or []:
        docs.append(normalize_manual_doc(manual))

    docs.sort(key=lambda d: (int(d.get("year") or 0), str(d.get("sort_date") or "")), reverse=True)
    return cfg, docs


def group_for_target(
    docs: list[dict[str, Any]],
    cfg: dict[str, Any],
    target: str,
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Filter and group publications by category for 'website' or 'cv'."""
    tcfg = cfg.get(target) or {}
    categories = tcfg.get("categories") or []
    whitelist = set(tcfg.get("whitelist") or [])
    exclude = set(tcfg.get("exclude") or [])

    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for doc in docs:
        if target not in (doc.get("show_on") or ["website", "cv"]):
            continue
        if whitelist and doc["id"] not in whitelist:
            continue
        if doc["id"] in exclude:
            continue
        by_cat[doc["category"]].append(doc)

    return [(cat, by_cat[cat]) for cat in categories if by_cat.get(cat)]


def bib_escape(text: str) -> str:
    """Minimal safe escaping for BibTeX field values (LuaLaTeX handles UTF-8 natively)."""
    s = str(text)
    s = s.replace("&", r"\&").replace("%", r"\%").replace("_", r"\_").replace("#", r"\#")
    return s


COMPOUND_SURNAME_PARTICLES = {"di", "de", "del", "della", "da", "du", "des", "van", "von", "le", "la"}


def format_bib_author(name: str) -> str:
    """Protect compound surnames (e.g. 'Alessandro Di Matteo' -> 'Alessandro {Di Matteo}')."""
    parts = name.split()
    if len(parts) >= 3 and parts[-2].lower() in COMPOUND_SURNAME_PARTICLES:
        return " ".join(parts[:-2]) + " {" + " ".join(parts[-2:]) + "}"
    return name


def format_bibtex_entry(doc: dict[str, Any], highlight_author: str) -> str:
    bib_type = doc["bib_type"]
    key = doc["bib_key"]
    authors = doc.get("authors") or []
    fields: list[tuple[str, str]] = []

    fields.append(("title", f"{{{bib_escape(doc['title'])}}}"))
    if authors:
        fields.append(("author", " and ".join(format_bib_author(a) for a in authors)))
        # Add biblatex field annotation to bold the user's name cleanly
        for idx, name in enumerate(authors, start=1):
            if name.strip().lower() == highlight_author.strip().lower():
                fields.append(("author+an", f"{idx}=highlight"))
                break

    if bib_type == "article":
        journal = doc.get("journal") or doc.get("venue")
        if journal:
            fields.append(("journal", bib_escape(journal)))
    elif bib_type == "inproceedings":
        booktitle = doc.get("conference") or doc.get("venue")
        if booktitle:
            fields.append(("booktitle", bib_escape(booktitle)))
    else:
        howpub = doc.get("conference") or doc.get("venue")
        if howpub:
            fields.append(("howpublished", bib_escape(howpub)))
        if doc["category"] == "Posters":
            fields.append(("note", "Poster"))
        elif doc["category"] == "Preprints":
            fields.append(("note", "Preprint"))

    if doc.get("volume"):
        fields.append(("volume", str(doc["volume"])))
    if doc.get("issue"):
        fields.append(("number", str(doc["issue"])))
    if doc.get("pages"):
        fields.append(("pages", str(doc["pages"])))
    if doc.get("year"):
        fields.append(("year", str(doc["year"])))
    if doc.get("month") and int(doc["month"]) in MONTH_NAMES:
        fields.append(("month", MONTH_NAMES[int(doc["month"])]))
    if doc.get("address"):
        fields.append(("address", bib_escape(doc["address"])))
    if doc.get("publisher"):
        fields.append(("publisher", bib_escape(doc["publisher"])))
    if doc.get("doi"):
        fields.append(("doi", doc["doi"]))
    elif doc.get("url"):
        fields.append(("url", doc["url"]))

    lines = [f"@{bib_type}{{{key},"]
    for fname, fval in fields:
        if fname == "month" and fval in MONTH_NAMES.values():
            lines.append(f"  {fname} = {fval},")
        else:
            lines.append(f"  {fname} = {{{fval}}},")
    lines.append("}")
    return "\n".join(lines)


def write_bibtex(
    grouped_docs: list[tuple[str, list[dict[str, Any]]]],
    output_path: Path = DEFAULT_BIB,
    highlight_author: str = "Youwan Mahé",
) -> int:
    """Write grouped publications to a clean BibTeX file."""
    entries: list[str] = []
    seen: set[str] = set()
    for _, docs in grouped_docs:
        for doc in docs:
            if doc["bib_key"] in seen:
                continue
            seen.add(doc["bib_key"])
            entries.append(format_bibtex_entry(doc, highlight_author))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    header = "% Auto-generated by query_HAL.py from HAL + content/publications.yml — do not edit manually.\n\n"
    tmp = output_path.with_suffix(".bib.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(header + "\n\n".join(entries) + "\n")
    os.replace(tmp, output_path)
    return len(entries)


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch HAL publications and generate cv/references.bib.")
    parser.add_argument("--offline", action="store_true", help="Use cached data/hal_cache.json without querying HAL")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="Path to publications.yml")
    parser.add_argument("--bib", type=Path, default=DEFAULT_BIB, help="Output BibTeX path")
    args = parser.parse_args()

    cfg, docs = load_publications(args.config, fetch=not args.offline)
    if not docs:
        print("❌ No publications available.", file=sys.stderr)
        return 1
    cv_grouped = group_for_target(docs, cfg, "cv")
    n = write_bibtex(cv_grouped, args.bib, highlight_author=cfg.get("highlight_author", "Youwan Mahé"))
    print(f"✅ Wrote {n} BibTeX entries to {args.bib.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
