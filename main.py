import argparse
import asyncio
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import httpx
from rich.console import Console
from rich.table import Table
from rich.progress import (
    Progress,
    SpinnerColumn,
    TextColumn,
    BarColumn,
    MofNCompleteColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class SiteRule:
    name: str
    url_template: str
    detection_mode: str  # "status" | "status_neg_kw"
    negative_keywords: Tuple[str, ...] = tuple()


# Sites are declared in JSON (see sites.json). Keep this empty to avoid hardcoding here.
SITES: Tuple[SiteRule, ...] = tuple()


async def fetch_url(
    client: httpx.AsyncClient, url: str, per_request_timeout: float
) -> Tuple[Optional[int], Optional[str]]:
    try:
        response = await client.get(url, timeout=per_request_timeout)
        content_text: Optional[str] = None
        # Limit content read to avoid heavy memory usage
        if response.headers.get("content-type", "").startswith("text"):
            content_text = response.text[:2000]
        return response.status_code, content_text
    except httpx.TimeoutException:
        return None, None
    except httpx.HTTPError:
        return None, None


def evaluate_existence(
    site_rule: SiteRule, status_code: Optional[int], body_text: Optional[str]
) -> Optional[bool]:
    if status_code is None:
        return None

    if site_rule.detection_mode == "status":
        if status_code == 404:
            return False
        if 200 <= status_code < 300:
            return True
        if status_code in (401, 403):
            # Access denied often means the profile exists but is private/blocked
            return True
        return None

    if site_rule.detection_mode == "status_neg_kw":
        if status_code == 404:
            return False
        if body_text is not None and any(
            keyword.lower() in body_text.lower()
            for keyword in site_rule.negative_keywords
        ):
            return False
        if 200 <= status_code < 300:
            return True
        if status_code in (401, 403):
            return True
        return None

    return None


async def check_single_site(
    client: httpx.AsyncClient,
    username: str,
    site_rule: SiteRule,
    per_request_timeout: float,
    concurrency_limiter: asyncio.Semaphore,
) -> Dict[str, Any]:
    profile_url = site_rule.url_template.format(username=username)
    async with concurrency_limiter:
        status_code, body_text = await fetch_url(client, profile_url, per_request_timeout)
    exists_flag = evaluate_existence(site_rule, status_code, body_text)
    return {
        "site": site_rule.name,
        "url": profile_url,
        "status": status_code,
        "taken": exists_flag,
    }


async def run_checks(
    username: str,
    sites: Tuple[SiteRule, ...],
    timeout: float,
    max_concurrency: int,
) -> List[Dict[str, Any]]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Connection": "keep-alive",
    }
    concurrency_limiter = asyncio.Semaphore(max_concurrency)
    async with httpx.AsyncClient(follow_redirects=True, headers=headers) as client:
        tasks: List[asyncio.Task] = [
            asyncio.create_task(
                check_single_site(
                    client, username, site_rule, timeout, concurrency_limiter
                )
            )
            for site_rule in sites
        ]

        results: List[Dict[str, Any]] = []
        # Animated progress bar while tasks complete
        with Progress(
            SpinnerColumn(style="cyan"),
            TextColumn("[bold]Scanning social profiles..."),
            BarColumn(bar_width=None),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            TimeRemainingColumn(),
            transient=True,
        ) as progress:
            task_id = progress.add_task("scan", total=len(tasks))
            for coro in asyncio.as_completed(tasks):
                result = await coro
                results.append(result)
                progress.advance(task_id, 1)

        return results


async def run_checks_sequential(
    username: str,
    sites: Tuple[SiteRule, ...],
    timeout: float,
) -> List[Dict[str, Any]]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Connection": "keep-alive",
    }
    console = Console()
    results: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(follow_redirects=True, headers=headers) as client:
        for idx, site_rule in enumerate(sites, start=1):
            profile_url = site_rule.url_template.format(username=username)
            with Progress(
                SpinnerColumn(style="cyan"),
                TextColumn(f"[bold]({idx}/{len(sites)})[/bold] Checking [cyan]{site_rule.name}[/cyan]"),
                transient=True,
            ) as progress:
                progress.add_task("spin", total=None)
                status_code, body_text = await fetch_url(client, profile_url, timeout)
            exists_flag = evaluate_existence(site_rule, status_code, body_text)
            color = "green" if exists_flag is False else ("red" if exists_flag is True else "yellow")
            status_display = "-" if status_code is None else str(status_code)
            console.print(
                f"[dim]{site_rule.name:20}[/dim] [bold {color}]{'AVAILABLE' if exists_flag is False else ('TAKEN' if exists_flag is True else 'UNKNOWN')}[/] [dim]status {status_display}[/dim] -> {profile_url}"
            )
            results.append(
                {
                    "site": site_rule.name,
                    "url": profile_url,
                    "status": status_code,
                    "taken": exists_flag,
                }
            )
    return results


def print_human(results: List[Dict[str, Any]]) -> None:
    console = Console()

    table = Table(title="Username scan results", header_style="bold white")
    table.add_column("Site", style="cyan", no_wrap=True)
    table.add_column("Availability", justify="center")
    table.add_column("HTTP", justify="right")
    table.add_column("URL", style="magenta")

    # Grouping: Taken, Available, Unknown
    groups = [
        ("Taken", [r for r in results if r["taken"] is True], "red"),
        ("Available", [r for r in results if r["taken"] is False], "green"),
        ("Unknown", [r for r in results if r["taken"] is None], "yellow"),
    ]

    for group_name, group_items, color in groups:
        if not group_items:
            continue
        table.add_row(
            f"[bold]{group_name}[/bold]",
            "",
            "",
            "",
            end_section=True,
        )
        for r in group_items:
            status_display = "-" if r["status"] is None else str(r["status"])
            availability_text = (
                "TAKEN" if r["taken"] is True else ("AVAILABLE" if r["taken"] is False else "UNKNOWN")
            )
            table.add_row(
                r["site"],
                f"[{color}]{availability_text}[/{color}]",
                status_display,
                r["url"],
            )

    console.print(table)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "OSINT username checker that scans many sites in parallel to see if a username is taken."
        )
    )
    parser.add_argument("username", help="Username to check")
    parser.add_argument(
        "--timeout",
        type=float,
        default=8.0,
        help="Per-request timeout in seconds (default: 8.0)",
    )
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=20,
        help="Maximum number of concurrent requests (default: 20)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output JSON instead of human-readable text",
    )
    parser.add_argument(
        "--sites-file",
        type=str,
        default=None,
        help="Path to a JSON file with additional or overriding site rules",
    )
    parser.add_argument(
        "--sequential",
        action="store_true",
        help="Scan sites one-by-one with an animated spinner (slower, more cinematic)",
    )
    return parser.parse_args()


def load_sites_from_file(path: Optional[str]) -> Tuple[SiteRule, ...]:
    if not path:
        return tuple()
    import json
    from pathlib import Path

    file_path = Path(path)
    if not file_path.exists():
        return tuple()
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except Exception:
        return tuple()
    loaded: List[SiteRule] = []
    for item in data if isinstance(data, list) else []:
        try:
            name = str(item["name"]).strip()
            url_template = str(item["url_template"]).strip()
            detection_mode = str(item.get("detection_mode", "status")).strip()
            negative_keywords_list = item.get("negative_keywords", [])
            if not isinstance(negative_keywords_list, list):
                negative_keywords_list = []
            loaded.append(
                SiteRule(
                    name=name,
                    url_template=url_template,
                    detection_mode=detection_mode,
                    negative_keywords=tuple(str(x) for x in negative_keywords_list),
                )
            )
        except Exception:
            continue
    return tuple(loaded)


def merge_sites_unique_by_name(*site_groups: Tuple[SiteRule, ...]) -> Tuple[SiteRule, ...]:
    merged_by_name: Dict[str, SiteRule] = {}
    for group in site_groups:
        if not group:
            continue
        for site in group:
            # Last one wins; case-insensitive compare on name
            merged_by_name[site.name.lower()] = site
    return tuple(merged_by_name.values())


def main() -> None:
    args = parse_args()
    # Auto-load local sites.json if present, and also allow --sites-file.
    from pathlib import Path

    default_sites_path = str(Path(__file__).with_name("sites.json"))
    default_file_sites = load_sites_from_file(default_sites_path)
    cli_file_sites = load_sites_from_file(args.sites_file)

    # Merge with built-ins; CLI-provided file has highest precedence, then default file, then built-ins
    active_sites = merge_sites_unique_by_name(SITES, default_file_sites, cli_file_sites)
    if not active_sites:
        Console().print(
            "[bold red]No sites configured.[/bold red] Provide a sites JSON file (e.g., sites.json) or pass --sites-file.")
        sys.exit(2)
    if args.sequential:
        results = asyncio.run(
            run_checks_sequential(
                username=args.username,
                sites=active_sites,
                timeout=args.timeout,
            )
        )
    else:
        results = asyncio.run(
            run_checks(
                username=args.username,
                sites=active_sites,
                timeout=args.timeout,
                max_concurrency=args.max_concurrency,
            )
        )
    if args.json:
        # Minimal JSON printer without extra deps
        import json

        print(json.dumps(results, indent=2))
    else:
        print_human(results)


if __name__ == "__main__":
    main()
