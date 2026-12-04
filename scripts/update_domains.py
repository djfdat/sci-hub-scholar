#!/usr/bin/env python3
"""Fetch the canonical list of active Sci-Hub domains and update this project.

Canonical sources (actively moderated, in priority order):
1. English Wikipedia Sci-Hub infobox via the MediaWiki Action API:
   https://en.wikipedia.org/wiki/Sci-Hub
2. Wikidata item Q21980377 (Sci-Hub) official website (P856) claims without an
   end time (P582) qualifier:
   https://www.wikidata.org/wiki/Q21980377

Both sources are maintained by community editors who remove dead/seized domains
and revert unofficial/phishing mirrors.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

WIKIPEDIA_API_URL = (
    "https://en.wikipedia.org/w/api.php"
    "?action=query&titles=Sci-Hub&prop=revisions"
    "&rvprop=content&rvslots=main&format=json&formatversion=2"
)
WIKIDATA_ENTITY_URL = "https://www.wikidata.org/wiki/Special:EntityData/Q21980377.json"

USER_AGENT = (
    "sci-hub-scholar-domain-updater/1.0 "
    "(https://github.com/djfdat/sci-hub-scholar)"
)

DOMAIN_BLOCK_START = "// BEGIN SCIHUB_DOMAINS (managed by scripts/update_domains.py)"
DOMAIN_BLOCK_END = "// END SCIHUB_DOMAINS"

HOSTNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")


def http_get_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def normalize_domain_url(raw_url: str) -> str | None:
    """Normalize a raw domain or URL into 'https://<host>/' or None if invalid/onion."""
    candidate = raw_url.strip()
    if not candidate:
        return None
    if not re.match(r"^https?://", candidate, re.IGNORECASE):
        candidate = "https://" + candidate.lstrip("/")

    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in ("http", "https"):
        return None

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host.endswith(".onion"):
        return None
    if not HOSTNAME_RE.match(host):
        return None

    return f"https://{host}/"


def _extract_balanced_template(text: str, start_idx: int) -> str:
    """Extract a '{{...}}' MediaWiki template starting at start_idx."""
    depth = 0
    i = start_idx
    n = len(text)
    while i < n - 1:
        pair = text[i : i + 2]
        if pair == "{{":
            depth += 1
            i += 2
            continue
        if pair == "}}":
            depth -= 1
            i += 2
            if depth == 0:
                return text[start_idx:i]
            continue
        i += 1
    return text[start_idx:]


def _extract_infobox_param(infobox: str, param_name: str) -> str | None:
    """Extract a top-level parameter value from an Infobox template."""
    # Strip outer {{ and }}
    body = infobox[2:-2] if infobox.startswith("{{") and infobox.endswith("}}") else infobox

    # Walk top-level '|' separators (depth 0 for {{}} and [[]])
    parts: list[str] = []
    cur: list[str] = []
    brace_depth = 0
    bracket_depth = 0
    i = 0
    n = len(body)
    while i < n:
        pair = body[i : i + 2]
        if pair == "{{":
            brace_depth += 1
            cur.append(pair)
            i += 2
        elif pair == "}}":
            brace_depth = max(0, brace_depth - 1)
            cur.append(pair)
            i += 2
        elif pair == "[[":
            bracket_depth += 1
            cur.append(pair)
            i += 2
        elif pair == "]]":
            bracket_depth = max(0, bracket_depth - 1)
            cur.append(pair)
            i += 2
        elif body[i] == "|" and brace_depth == 0 and bracket_depth == 0:
            parts.append("".join(cur))
            cur = []
            i += 1
        else:
            cur.append(body[i])
            i += 1
    parts.append("".join(cur))

    pattern = re.compile(rf"^\s*{re.escape(param_name)}\s*=(.*)$", re.IGNORECASE | re.DOTALL)
    for part in parts[1:]:
        match = pattern.match(part)
        if match:
            return match.group(1).strip()
    return None


def parse_wikipedia_wikitext(wikitext: str) -> list[str]:
    """Extract active official Sci-Hub domain URLs from Wikipedia Sci-Hub wikitext."""
    infobox_match = re.search(r"\{\{\s*Infobox\s+website\b", wikitext, re.IGNORECASE)
    if not infobox_match:
        raise ValueError("Could not locate Infobox website template in Wikipedia wikitext")

    infobox = _extract_balanced_template(wikitext, infobox_match.start())
    website_field = _extract_infobox_param(infobox, "website")
    if not website_field:
        raise ValueError("Could not locate 'website' parameter in Wikipedia infobox")

    # Remove HTML comments and <ref> citations so citation URLs are ignored.
    cleaned = re.sub(r"<!--.*?-->", "", website_field, flags=re.DOTALL)
    cleaned = re.sub(r"<ref\b[^>]*/>", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<ref\b[^>]*>.*?</ref>", "", cleaned, flags=re.IGNORECASE | re.DOTALL)

    candidates: list[str] = []

    # Extract {{URL|...}} templates and [https://...] / bare https://... URLs in document order.
    token_re = re.compile(
        r"\{\{\s*url\s*\|\s*([^|}\n]+)|(https?://[^\s\]\|<>\"']+)",
        re.IGNORECASE,
    )
    for match in token_re.finditer(cleaned):
        raw = match.group(1) or match.group(2)
        if raw:
            candidates.append(raw)

    domains: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        normalized = normalize_domain_url(raw)
        if normalized and normalized not in seen:
            seen.add(normalized)
            domains.append(normalized)

    if not domains:
        raise ValueError("No valid Sci-Hub domains found in Wikipedia infobox website field")
    return domains


def fetch_domains_from_wikipedia() -> list[str]:
    data = http_get_json(WIKIPEDIA_API_URL)
    pages = data.get("query", {}).get("pages", [])
    if not pages:
        raise ValueError("Wikipedia API returned no pages")
    revisions = pages[0].get("revisions", [])
    if not revisions:
        raise ValueError("Wikipedia API returned no revisions")
    wikitext = revisions[0]["slots"]["main"]["content"]
    return parse_wikipedia_wikitext(wikitext)


def parse_wikidata_entity(data: dict) -> list[str]:
    """Extract active official Sci-Hub domain URLs from Wikidata Q21980377 JSON."""
    claims = data.get("entities", {}).get("Q21980377", {}).get("claims", {})
    p856 = claims.get("P856", [])

    preferred: list[str] = []
    normal: list[str] = []

    for claim in p856:
        rank = claim.get("rank", "normal")
        if rank == "deprecated":
            continue
        qualifiers = claim.get("qualifiers", {})
        # P582 = end time -> domain is historical / no longer active.
        if "P582" in qualifiers:
            continue
        raw_val = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if not isinstance(raw_val, str):
            continue
        normalized = normalize_domain_url(raw_val)
        if not normalized:
            continue
        if rank == "preferred":
            preferred.append(normalized)
        else:
            normal.append(normalized)

    domains: list[str] = []
    seen: set[str] = set()
    for url in preferred + normal:
        if url not in seen:
            seen.add(url)
            domains.append(url)

    if not domains:
        raise ValueError("No active Sci-Hub domains found in Wikidata Q21980377")
    return domains


def fetch_domains_from_wikidata() -> list[str]:
    data = http_get_json(WIKIDATA_ENTITY_URL)
    return parse_wikidata_entity(data)


def fetch_canonical_domains(source: str = "auto") -> tuple[str, list[str]]:
    if source == "wikipedia":
        return "wikipedia", fetch_domains_from_wikipedia()
    if source == "wikidata":
        return "wikidata", fetch_domains_from_wikidata()

    errors: list[str] = []
    for name, fetcher in (
        ("wikipedia", fetch_domains_from_wikipedia),
        ("wikidata", fetch_domains_from_wikidata),
    ):
        try:
            return name, fetcher()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")

    raise RuntimeError("All canonical domain sources failed: " + "; ".join(errors))


def probe_domains(domains: list[str], timeout: int = 10) -> dict[str, str]:
    results: dict[str, str] = {}
    for url in domains:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                results[url] = f"OK ({resp.status})"
        except urllib.error.HTTPError as exc:
            results[url] = f"HTTP {exc.code}"
        except Exception as exc:  # noqa: BLE001
            results[url] = f"ERROR ({type(exc).__name__}: {exc})"
    return results


def read_current_domains(js_path: Path) -> list[str]:
    content = js_path.read_text(encoding="utf-8")
    pattern = re.compile(
        re.escape(DOMAIN_BLOCK_START) + r"(.*?)" + re.escape(DOMAIN_BLOCK_END),
        re.DOTALL,
    )
    match = pattern.search(content)
    if not match:
        raise ValueError(
            f"Could not find domain block markers in {js_path}. "
            f"Expected {DOMAIN_BLOCK_START!r} and {DOMAIN_BLOCK_END!r}."
        )
    return re.findall(r'"(https?://[^"]+)"', match.group(1))


def format_domains_js_block(domains: list[str]) -> str:
    entries = "\n".join(f'  "{domain}",' for domain in domains)
    return (
        f"{DOMAIN_BLOCK_START}\n"
        f"const DEFAULT_SCIHUB_DOMAINS = [\n"
        f"{entries}\n"
        f"];\n"
        f"{DOMAIN_BLOCK_END}"
    )


def update_js_content(content: str, domains: list[str]) -> str:
    pattern = re.compile(
        re.escape(DOMAIN_BLOCK_START) + r".*?" + re.escape(DOMAIN_BLOCK_END),
        re.DOTALL,
    )
    if not pattern.search(content):
        raise ValueError(
            f"Could not find domain block markers ({DOMAIN_BLOCK_START!r} ... {DOMAIN_BLOCK_END!r})"
        )
    return pattern.sub(format_domains_js_block(domains), content, count=1)


def update_options_html_content(content: str, primary_domain: str) -> str:
    primary_display = primary_domain.rstrip("/")
    updated = re.sub(
        r"(Specify a custom Sci-Hub domain \(e\.g\.,\s*)https?://[^\s)]+(\)\.)",
        rf"\g<1>{primary_display}\g<2>",
        content,
    )
    updated = re.sub(
        r'(id="customSciHubUrl"[^>]*placeholder="e\.g\.,\s*)https?://[^"]+(")',
        rf"\g<1>{primary_display}\g<2>",
        updated,
    )
    return updated


def write_github_output(path: Path, payload: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"changed={'true' if payload['changed'] else 'false'}\n")
        fh.write(f"source={payload['source']}\n")
        fh.write(f"primary_domain={payload['primary_domain']}\n")
        fh.write(f"old_primary_domain={payload['old_primary_domain']}\n")
        fh.write(f"domains_json={json.dumps(payload['domains'])}\n")
        fh.write(f"old_domains_json={json.dumps(payload['old_domains'])}\n")
        fh.write(f"added_json={json.dumps(payload['added'])}\n")
        fh.write(f"removed_json={json.dumps(payload['removed'])}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Update sci-hub-scholar with canonical active Sci-Hub domains."
    )
    parser.add_argument(
        "--source",
        choices=("auto", "wikipedia", "wikidata"),
        default="auto",
        help="Canonical source to fetch domains from (default: auto).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show detected changes without modifying any files.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit with status 2 if project domains differ from canonical domains (implies --dry-run).",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Probe each fetched domain over HTTP and include reachability status in output.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print summary as JSON.",
    )
    parser.add_argument(
        "--github-output",
        type=Path,
        default=None,
        help="Append step outputs to the given GitHub Actions output file.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root directory (defaults to parent of scripts/).",
    )
    args = parser.parse_args(argv)

    dry_run = args.dry_run or args.check
    js_path = args.repo_root / "sci-hub-scholar.js"
    options_html_path = args.repo_root / "options.html"

    try:
        source_used, new_domains = fetch_canonical_domains(args.source)
    except Exception as exc:  # noqa: BLE001
        print(f"Error fetching canonical Sci-Hub domains: {exc}", file=sys.stderr)
        return 1

    old_domains = read_current_domains(js_path)
    old_primary = old_domains[0] if old_domains else ""
    new_primary = new_domains[0]

    # Avoid false-positive diffs if a fallback source returns the exact same
    # primary domain and the exact same set of fallback domains in a different order.
    if old_primary == new_primary and set(old_domains) == set(new_domains):
        new_domains = list(old_domains)

    old_js = js_path.read_text(encoding="utf-8")
    new_js = update_js_content(old_js, new_domains)

    old_html = options_html_path.read_text(encoding="utf-8")
    new_html = update_options_html_content(old_html, new_primary)

    changed_files: list[str] = []
    if new_js != old_js:
        changed_files.append("sci-hub-scholar.js")
    if new_html != old_html:
        changed_files.append("options.html")

    changed = (old_domains != new_domains) or bool(changed_files)
    added = [d for d in new_domains if d not in old_domains]
    removed = [d for d in old_domains if d not in new_domains]

    if not dry_run:
        if new_js != old_js:
            js_path.write_text(new_js, encoding="utf-8")
        if new_html != old_html:
            options_html_path.write_text(new_html, encoding="utf-8")

    payload: dict = {
        "source": source_used,
        "changed": changed,
        "dry_run": dry_run,
        "old_primary_domain": old_primary,
        "primary_domain": new_primary,
        "old_domains": old_domains,
        "domains": new_domains,
        "added": added,
        "removed": removed,
        "changed_files": changed_files,
    }

    if args.verify:
        payload["reachability"] = probe_domains(new_domains)

    if args.github_output is not None:
        write_github_output(args.github_output, payload)

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"Source: {source_used}")
        print(f"Primary domain: {new_primary}")
        print("Canonical domains:")
        for domain in new_domains:
            suffix = ""
            if args.verify:
                suffix = f"  [{payload['reachability'][domain]}]"
            print(f"  - {domain}{suffix}")
        if changed:
            action = "Would update" if dry_run else "Updated"
            print(f"{action} files: {', '.join(changed_files)}")
            if added:
                print(f"  Added: {', '.join(added)}")
            if removed:
                print(f"  Removed: {', '.join(removed)}")
        else:
            print("No domain changes detected; project is already up to date.")

    if args.check and changed:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
