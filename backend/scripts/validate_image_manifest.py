"""Reproducible validator for dataset/image_manifest.json against official datasets and assets.

Usage (PowerShell):
    $env:PYTHONPATH='backend;.'
    .venv\\Scripts\\python.exe backend/scripts/validate_image_manifest.py
    .venv\\Scripts\\python.exe backend/scripts/validate_image_manifest.py --check-remote
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
for path in (str(BACKEND_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from app.services.preference_catalog import (  # noqa: E402
    IMAGE_MANIFEST_PATH,
    OFFICIAL_DISHES_PATH,
    OFFICIAL_RESTAURANTS_PATH,
    is_valid_image_url,
    normalize_base_dish_name,
)

PUBLIC_DIR = REPO_ROOT / "frontend" / "public"
VALID_IMAGE_EXTS = {".webp", ".jpg", ".jpeg", ".png", ".avif", ".gif"}


def _verify_remote_url(url: str, timeout: float = 8.0) -> tuple[str, bool, str]:
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.head(url)
            if resp.status_code == 405 or resp.status_code >= 400:
                resp = client.get(url)
            content_type = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if resp.status_code >= 400:
                return url, False, f"HTTP {resp.status_code}"
            if not content_type.startswith("image/"):
                return url, False, f"Non-image content-type: {content_type or 'missing'}"
            return url, True, content_type
    except httpx.RequestError as exc:
        return url, False, f"Request error: {type(exc).__name__}"


def validate_manifest(
    *,
    manifest_path: Path = IMAGE_MANIFEST_PATH,
    restaurants_path: Path = OFFICIAL_RESTAURANTS_PATH,
    dishes_path: Path = OFFICIAL_DISHES_PATH,
    public_dir: Path = PUBLIC_DIR,
    check_remote: bool = False,
) -> dict[str, Any]:
    """Validate manifest coverage, URL syntax, local asset existence, and optional remote URLs."""
    restaurants = json.loads(restaurants_path.read_text(encoding="utf-8"))
    dishes = json.loads(dishes_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    official_rest_ids = {str(r["id"]) for r in restaurants}
    official_dish_ids = {str(d["id"]) for d in dishes}
    official_canon = {normalize_base_dish_name(str(d["name"])) for d in dishes}

    m_rests: dict[str, str] = manifest.get("restaurants", {})
    m_dishes: dict[str, str] = manifest.get("dishes", {})
    m_canon: dict[str, str] = manifest.get("canonical_dishes", {})

    missing_rests = sorted(official_rest_ids - set(m_rests))
    missing_dishes = sorted(official_dish_ids - set(m_dishes))
    missing_canon = sorted(official_canon - set(m_canon))
    extra_canon = sorted(set(m_canon) - official_canon)

    malformed: list[tuple[str, str, str]] = []
    missing_local: list[tuple[str, str, str]] = []
    remote_urls: set[str] = set()
    local_assets_checked: dict[str, bool] = {}

    def _inspect_entries(section: str, mapping: dict[str, str]) -> None:
        for key, url in mapping.items():
            if not is_valid_image_url(url):
                malformed.append((section, key, str(url)))
                continue
            cleaned = url.strip()
            if cleaned.startswith("/"):
                if cleaned not in local_assets_checked:
                    asset_path = public_dir / cleaned.lstrip("/")
                    local_assets_checked[cleaned] = (
                        asset_path.is_file()
                        and asset_path.stat().st_size > 0
                        and asset_path.suffix.lower() in VALID_IMAGE_EXTS
                    )
                if not local_assets_checked[cleaned]:
                    missing_local.append((section, key, cleaned))
            else:
                remote_urls.add(cleaned)

    _inspect_entries("restaurants", m_rests)
    _inspect_entries("dishes", m_dishes)
    _inspect_entries("canonical_dishes", m_canon)

    variant_mismatches: list[tuple[str, str, str, str]] = []
    for d in dishes:
        did = str(d["id"])
        base = normalize_base_dish_name(str(d["name"]))
        dish_url = m_dishes.get(did)
        canon_url = m_canon.get(base)
        if dish_url and canon_url and dish_url != canon_url:
            variant_mismatches.append((did, base, dish_url, canon_url))

    remote_failures: list[tuple[str, str]] = []
    remote_verified_count = 0
    if check_remote and remote_urls:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for url, ok, info in pool.map(_verify_remote_url, sorted(remote_urls)):
                if ok:
                    remote_verified_count += 1
                else:
                    remote_failures.append((url, info))

    unique_rest_urls = sorted({u for u in m_rests.values() if isinstance(u, str)})
    unique_dish_urls = sorted({u for u in m_dishes.values() if isinstance(u, str)})
    unique_canon_urls = sorted({u for u in m_canon.values() if isinstance(u, str)})

    valid = not any(
        (
            missing_rests,
            missing_dishes,
            missing_canon,
            extra_canon,
            malformed,
            missing_local,
            variant_mismatches,
            remote_failures,
        )
    )

    return {
        "valid": valid,
        "official_restaurants": len(official_rest_ids),
        "mapped_restaurants": len(m_rests),
        "unique_restaurant_images": len(unique_rest_urls),
        "official_dishes": len(official_dish_ids),
        "mapped_dishes": len(m_dishes),
        "unique_dish_images": len(unique_dish_urls),
        "official_canonical_dishes": len(official_canon),
        "mapped_canonical_dishes": len(m_canon),
        "unique_canonical_images": len(unique_canon_urls),
        "local_assets_verified": sum(1 for ok in local_assets_checked.values() if ok),
        "remote_urls_found": len(remote_urls),
        "remote_urls_verified": remote_verified_count,
        "missing_restaurants": missing_rests,
        "missing_dishes": missing_dishes,
        "missing_canonical_dishes": missing_canon,
        "extra_canonical_dishes": extra_canon,
        "malformed_urls": malformed,
        "missing_local_assets": missing_local,
        "variant_mismatches": variant_mismatches,
        "remote_failures": remote_failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Twiggy Genie dataset image manifest.")
    parser.add_argument(
        "--check-remote",
        action="store_true",
        help="Verify remote http(s) image URLs return HTTP 2xx with an image/* Content-Type.",
    )
    args = parser.parse_args()

    report = validate_manifest(check_remote=args.check_remote)
    print(json.dumps(report, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
