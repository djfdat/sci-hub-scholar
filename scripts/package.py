#!/usr/bin/env python3
"""Package Sci-Hub Scholar for distribution on Firefox Add-ons (AMO) and Chrome Web Store.

Outputs:
  dist/sci-hub-scholar-<version>-firefox.zip  (Manifest V2, SVG + PNG icons)
  dist/sci-hub-scholar-<version>-chrome.zip   (Manifest V3, PNG icons, host_permissions)
"""

from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

EXTENSION_FILES = [
    "sci-hub-scholar.js",
    "options.html",
    "options.js",
    "options.css",
    "LICENSE",
]

FIREFOX_ICONS = [
    "icons/book.svg",
]

CHROME_ICONS = [
    "icons/book-16.png",
    "icons/book-48.png",
    "icons/book-128.png",
]


def build_chrome_manifest(base_manifest: dict) -> dict:
    """Convert the base MV2 manifest.json into a Chrome Web Store compliant MV3 manifest."""
    permissions: list[str] = []
    host_permissions: list[str] = []
    for perm in base_manifest.get("permissions", []):
        if "://" in perm or perm == "<all_urls>":
            host_permissions.append(perm)
        else:
            permissions.append(perm)

    chrome_manifest = {
        "manifest_version": 3,
        "name": base_manifest["name"],
        "short_name": base_manifest.get("short_name", base_manifest["name"]),
        "description": base_manifest["description"],
        "homepage_url": base_manifest["homepage_url"],
        "version": base_manifest["version"],
        "incognito": base_manifest.get("incognito", "spanning"),
        "icons": {
            "16": "icons/book-16.png",
            "48": "icons/book-48.png",
            "128": "icons/book-128.png",
        },
        "permissions": permissions,
        "host_permissions": host_permissions,
        "options_ui": base_manifest["options_ui"],
        "content_scripts": base_manifest["content_scripts"],
    }
    return chrome_manifest


def write_zip(zip_path: Path, repo_root: Path, files: list[str], manifest_dict: dict) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps(manifest_dict, indent=2) + "\n",
        )
        for rel in files:
            abs_path = repo_root / rel
            if not abs_path.is_file():
                raise FileNotFoundError(f"Required extension file missing: {abs_path}")
            zf.write(abs_path, arcname=rel)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Package Sci-Hub Scholar for Firefox and Chrome."
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory for zip archives (default: <repo-root>/dist).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root directory.",
    )
    args = parser.parse_args()

    repo_root = args.repo_root.resolve()
    out_dir = (args.out_dir or (repo_root / "dist")).resolve()

    manifest_path = repo_root / "manifest.json"
    base_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = base_manifest["version"]

    firefox_zip = out_dir / f"sci-hub-scholar-{version}-firefox.zip"
    chrome_zip = out_dir / f"sci-hub-scholar-{version}-chrome.zip"

    write_zip(
        firefox_zip,
        repo_root,
        EXTENSION_FILES + FIREFOX_ICONS,
        base_manifest,
    )
    write_zip(
        chrome_zip,
        repo_root,
        EXTENSION_FILES + CHROME_ICONS,
        build_chrome_manifest(base_manifest),
    )

    print(f"Built Firefox package: {firefox_zip} ({firefox_zip.stat().st_size} bytes)")
    print(f"Built Chrome package:  {chrome_zip} ({chrome_zip.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
