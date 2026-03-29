from __future__ import annotations

import csv
import io
import json
import os
import re
import ssl
import time
from collections import defaultdict
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen


TIMEOUT_SECONDS = 60


class CkanError(RuntimeError):
    pass


def _verify_ssl() -> bool:
    raw = os.getenv("CKAN_VERIFY_SSL", "true").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _catalog_url() -> str:
    value = os.getenv("DUBAIPULSE_CATALOG_CSV_URL", "").strip()
    if not value:
        raise CkanError("DUBAIPULSE_CATALOG_CSV_URL is not set")
    return value


def _catalog_urls() -> list[str]:
    primary = _catalog_url()
    extra_raw = os.getenv("DUBAIPULSE_CATALOG_CSV_URLS", "").strip()
    urls = [primary]
    if extra_raw:
        for item in extra_raw.split(","):
            value = item.strip()
            if value and value not in urls:
                urls.append(value)
    return urls


def _fetch_one_catalog_source(source: str) -> bytes:
    parsed = urlparse(source)

    if parsed.scheme in {"", "file"}:
        path = parsed.path if parsed.scheme == "file" else source
        try:
            with open(path, "rb") as f:
                return f.read()
        except OSError as exc:
            raise CkanError(f"Catalog file read failed: {exc}") from exc

    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept": "text/csv,text/plain,application/octet-stream,*/*",
    }
    request = Request(url=source, headers=headers, method="GET")
    context = ssl.create_default_context() if _verify_ssl() else ssl._create_unverified_context()
    retries = 3
    attempt = 0
    last_error: Exception | None = None
    while attempt < retries:
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS, context=context) as response:
                status_code = int(response.getcode() or 0)
                data = response.read()
            if status_code >= 400:
                raise CkanError(f"Catalog HTTP error {status_code}")
            return data
        except HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="ignore")
            except Exception:
                body = str(exc)
            last_error = CkanError(f"Catalog HTTP error {exc.code}: {body[:200]}")
            if exc.code not in (429, 500, 502, 503, 504):
                break
        except URLError as exc:
            last_error = CkanError(f"Catalog request failed: {exc}")
        attempt += 1
        time.sleep(min(2**attempt, 5))

    if isinstance(last_error, CkanError):
        raise last_error
    raise CkanError("Catalog request failed")


def _fetch_catalog_csv_bytes() -> bytes:
    errors: list[str] = []
    for source in _catalog_urls():
        try:
            return _fetch_one_catalog_source(source)
        except CkanError as exc:
            errors.append(f"{source}: {exc}")
    raise CkanError(" | ".join(errors))


class _CsvLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        if tag.lower() != "a":
            return
        href = ""
        for key, value in attrs:
            if str(key).lower() == "href" and value:
                href = str(value)
                break
        if href:
            self.links.append(href)


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", key.strip().lower()).strip("_")


def _pick(row: dict[str, str], candidates: tuple[str, ...], default: str = "") -> str:
    for key in candidates:
        value = row.get(key)
        if value is not None:
            text = str(value).strip()
            if text:
                return text
    return default


def _slugify(value: str, fallback: str = "dataset") -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return raw or fallback


def _looks_csv(url: str, fmt: str) -> bool:
    return fmt.lower() == "csv" or url.lower().endswith(".csv")


def _extract_csv_links_from_html(html_text: str, base_url: str) -> list[str]:
    parser = _CsvLinkParser()
    parser.feed(html_text)
    results: list[str] = []
    for href in parser.links:
        full = urljoin(base_url, href).strip()
        low = full.lower()
        if "/download/" in low and ".csv" in low:
            results.append(full)
        elif low.endswith(".csv"):
            results.append(full)
    # keep order, remove duplicates
    unique: list[str] = []
    for item in results:
        if item not in unique:
            unique.append(item)
    return unique


def _load_catalog_rows() -> list[dict[str, str]]:
    raw_bytes = _fetch_catalog_csv_bytes()
    text = raw_bytes.decode("utf-8", errors="replace")
    stripped = text.lstrip()
    if stripped.startswith("<!DOCTYPE html") or stripped.startswith("<html"):
        links = _extract_csv_links_from_html(text, _catalog_url())
        rows: list[dict[str, str]] = []
        for i, link in enumerate(links, start=1):
            dataset_hint = "dataset"
            match = re.search(r"/dataset/([^/]+)/", link)
            if match:
                dataset_hint = match.group(1)
            rows.append(
                {
                    "dataset_id": dataset_hint,
                    "dataset_title": dataset_hint.replace("-", " "),
                    "resource_name": f"resource_{i}",
                    "resource_url": link,
                    "format": "csv",
                }
            )
        return rows

    sample = text[:4096]
    delimiter = ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise CkanError("Catalog CSV has no header")

    rows: list[dict[str, str]] = []
    for row in reader:
        norm = {_norm_key(str(k)): ("" if v is None else str(v).strip()) for k, v in row.items() if k}
        rows.append(norm)
    return rows


def _catalog_to_datasets() -> list[dict]:
    rows = _load_catalog_rows()

    grouped: dict[str, dict] = {}
    resources_by_dataset: defaultdict[str, list[dict]] = defaultdict(list)

    for row in rows:
        dataset_id = _pick(
            row,
            (
                "dataset_id",
                "dataset",
                "dataset_name",
                "dataset_slug",
                "package_id",
                "name",
                "id",
            ),
        )
        dataset_title = _pick(row, ("dataset_title", "title", "dataset_label", "name"), default=dataset_id)
        if not dataset_id:
            url_hint = _pick(
                row,
                ("resource_url", "download_url", "file_url", "csv_url", "url", "link"),
            )
            if url_hint:
                parsed = urlparse(url_hint)
                dataset_id = _slugify(f"{parsed.netloc}-{parsed.path}")
            else:
                dataset_id = _slugify(dataset_title)

        resource_url = _pick(
            row,
            (
                "resource_url",
                "download_url",
                "file_url",
                "csv_url",
                "url",
                "link",
            ),
        )
        if not resource_url:
            continue

        resource_name = _pick(
            row,
            ("resource_name", "resource", "file_name", "resource_title", "name", "title"),
            default="resource",
        )
        fmt = _pick(row, ("format", "file_format", "resource_format", "type", "extension"))
        if not fmt:
            fmt = "csv" if resource_url.lower().endswith(".csv") else ""

        organization = _pick(row, ("organization", "org", "publisher", "department", "owner"))
        notes = _pick(row, ("notes", "description", "dataset_description"))

        grouped.setdefault(
            dataset_id,
            {
                "name": dataset_id,
                "title": dataset_title,
                "organization": {"title": organization, "name": organization} if organization else None,
                "notes": notes,
                "resources": [],
            },
        )

        resource = {
            "id": _pick(row, ("resource_id", "id"), default=f"{dataset_id}-{len(resources_by_dataset[dataset_id]) + 1}"),
            "name": resource_name,
            "format": fmt,
            "url": resource_url,
        }
        grouped[dataset_id]["resources"].append(resource)
        resources_by_dataset[dataset_id].append(resource)

    datasets = list(grouped.values())
    datasets.sort(key=lambda item: (item.get("title") or item.get("name") or "").lower())
    return datasets


def _search_filter(dataset: dict, q: str) -> bool:
    query = (q or "*:*").strip().lower()
    if not query or query == "*:*":
        return True
    haystack = " ".join(
        [
            str(dataset.get("name") or "").lower(),
            str(dataset.get("title") or "").lower(),
            str((dataset.get("organization") or {}).get("title") or "").lower(),
        ]
    )
    return query in haystack


def status_show() -> dict:
    datasets = _catalog_to_datasets()
    resources = sum(len(item.get("resources") or []) for item in datasets)
    return {
        "success": True,
        "result": {
            "mode": "catalog_csv",
            "catalog_url": _catalog_url(),
            "dataset_count": len(datasets),
            "resource_count": resources,
        },
    }


def package_search(q: str = "*:*", rows: int = 100, start: int = 0) -> dict:
    datasets = [item for item in _catalog_to_datasets() if _search_filter(item, q)]
    safe_rows = max(1, int(rows or 100))
    safe_start = max(0, int(start or 0))
    sliced = datasets[safe_start : safe_start + safe_rows]

    return {
        "success": True,
        "result": {
            "count": len(datasets),
            "results": sliced,
        },
    }


def package_show(dataset_id: str) -> dict:
    target = (dataset_id or "").strip().lower()
    for dataset in _catalog_to_datasets():
        if str(dataset.get("name") or "").strip().lower() == target:
            return {"success": True, "result": dataset}

    raise CkanError(json.dumps({"message": f"Dataset not found: {dataset_id}"}))
