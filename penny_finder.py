#!/usr/bin/env python3
"""
Home Depot Penny Item Finder
============================
Finds items currently priced at $0.01 at the two Daly City, CA Home Depot
stores and shows exactly which aisle and bay they're in.

Usage
-----
  python penny_finder.py               # check all known penny-item sources
  python penny_finder.py --ids 123456789 987654321   # check specific item IDs
  python penny_finder.py --store 1092  # check only one store
  python penny_finder.py --find-stores # discover stores near 94015
  python penny_finder.py --all         # include items priced above $0.01
"""

import argparse
import sys
import time
from dataclasses import dataclass

from rich.console import Console
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TaskProgressColumn
from rich import box
from rich.panel import Panel
from rich.text import Text

import hd_api
import penny_sources

console = Console()

PENNY_PRICE = 0.01
CLEARANCE_THRESHOLD = 5.00  # also flag items under $5 as "almost penny"


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass
class FindResult:
    item_id: str
    name: str
    model_number: str
    brand: str
    store_id: str
    store_name: str
    store_address: str
    price: float
    original_price: float
    aisle: str
    bay: str
    quantity: int
    source: str
    product_url: str


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

def _enrich_from_api(raw: dict, item: penny_sources.PennyItem) -> penny_sources.PennyItem:
    """Back-fill name, model, brand from the API result when we have a seed item."""
    ids = raw.get("identifiers") or {}
    name = ids.get("productLabel") or item.name
    model = ids.get("modelNumber") or item.model_number
    brand = ids.get("brandName") or ""
    item.name = name
    item.model_number = model
    item.extra["brand"] = brand
    return item


def check_item_at_store(
    item: penny_sources.PennyItem,
    store_id: str,
    store_info: dict,
    include_all: bool = False,
) -> list[FindResult]:
    """
    Query the HD API for one item at one store.
    Returns a list of FindResult (empty if not found or not a penny item).
    """
    results: list[FindResult] = []

    # Try direct lookup first; fall back to search if no item_id match
    raw = hd_api.get_product(item.item_id, store_id, store_info["zip"])

    if raw is None:
        # Attempt a keyword search using the item_id as the keyword
        products = hd_api.search_products(item.item_id, store_id, store_info["zip"])
        # Find the exact match
        for p in products:
            ids = p.get("identifiers") or {}
            if (
                str(p.get("itemId")) == item.item_id
                or str(ids.get("storeSkuNumber")) == item.item_id
                or str(ids.get("upcGtin13")) == item.item_id
            ):
                raw = p
                break
        if raw is None and products:
            raw = products[0]

    if raw is None:
        return results

    _enrich_from_api(raw, item)

    price = hd_api.get_price(raw)
    original_price = hd_api.get_original_price(raw)
    aisle, bay, qty = hd_api.extract_store_location(raw, store_id)

    ids = raw.get("identifiers") or {}
    brand = ids.get("brandName") or item.extra.get("brand", "")

    is_penny = abs(price - PENNY_PRICE) < 0.001
    is_clearance = price <= CLEARANCE_THRESHOLD

    if is_penny or (include_all and is_clearance):
        results.append(
            FindResult(
                item_id=item.item_id,
                name=item.name,
                model_number=item.model_number or ids.get("modelNumber", ""),
                brand=brand,
                store_id=store_id,
                store_name=store_info["name"],
                store_address=store_info["address"],
                price=price,
                original_price=original_price,
                aisle=aisle or "—",
                bay=bay or "—",
                quantity=qty,
                source=item.source,
                product_url=hd_api.product_url(item.item_id),
            )
        )

    return results


def scan_stores(
    items: list[penny_sources.PennyItem],
    store_ids: list[str],
    include_all: bool = False,
) -> list[FindResult]:
    all_results: list[FindResult] = []

    total = len(items) * len(store_ids)

    with Progress(
        SpinnerColumn(),
        TextColumn("[bold blue]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("Checking items...", total=total)

        for item in items:
            for store_id in store_ids:
                store_info = hd_api.DALY_CITY_STORES.get(store_id)
                if not store_info:
                    progress.advance(task)
                    continue

                progress.update(
                    task,
                    description=(
                        f"[bold blue]Store {store_id} · Item {item.item_id[:9]}"
                    ),
                )

                try:
                    found = check_item_at_store(item, store_id, store_info, include_all)
                    all_results.extend(found)
                except Exception as exc:
                    console.print(
                        f"[dim red]  Error checking {item.item_id} @ {store_id}: {exc}[/dim red]"
                    )

                progress.advance(task)

    return all_results


# ---------------------------------------------------------------------------
# Display
# ---------------------------------------------------------------------------

def _price_cell(price: float, original: float) -> Text:
    t = Text()
    if abs(price - PENNY_PRICE) < 0.001:
        t.append("$0.01 PENNY!", style="bold green on black")
    else:
        t.append(f"${price:.2f}", style="yellow")
    if original and original > price:
        pct = int((1 - price / original) * 100)
        t.append(f"  (was ${original:.2f}, -{pct}%)", style="dim")
    return t


def _location_cell(aisle: str, bay: str) -> str:
    if aisle and aisle != "—" and bay and bay != "—":
        return f"Aisle {aisle}  Bay {bay}"
    if aisle and aisle != "—":
        return f"Aisle {aisle}"
    if bay and bay != "—":
        return f"Bay {bay}"
    return "—"


def print_results(results: list[FindResult]) -> None:
    if not results:
        console.print("\n[yellow]No penny items found at either store.[/yellow]")
        console.print(
            "[dim]Try running with [bold]--all[/bold] to also show low-clearance items, "
            "or supply specific item IDs with [bold]--ids[/bold].[/dim]\n"
        )
        return

    penny_results = [r for r in results if abs(r.price - PENNY_PRICE) < 0.001]
    other_results = [r for r in results if abs(r.price - PENNY_PRICE) >= 0.001]

    if penny_results:
        console.print(
            Panel(
                f"[bold green]{len(penny_results)} penny item(s) found![/bold green]",
                style="green",
            )
        )
        _print_table(penny_results, title="[bold green]PENNY ITEMS ($0.01)")

    if other_results:
        _print_table(other_results, title="[bold yellow]Low-Clearance Items (< $5.00)")


def _print_table(results: list[FindResult], title: str) -> None:
    # Group by store
    by_store: dict[str, list[FindResult]] = {}
    for r in results:
        by_store.setdefault(r.store_id, []).append(r)

    for store_id, store_results in by_store.items():
        store_name = store_results[0].store_name
        store_addr = store_results[0].store_address

        table = Table(
            title=f"{title}\n[dim]{store_name}  ·  {store_addr}[/dim]",
            box=box.ROUNDED,
            show_lines=True,
            highlight=True,
            expand=True,
        )
        table.add_column("Item ID", style="cyan", no_wrap=True, min_width=9)
        table.add_column("Brand / Name", ratio=3)
        table.add_column("Model #", style="dim", no_wrap=True, min_width=10)
        table.add_column("Price", no_wrap=True, min_width=28)
        table.add_column("Aisle / Bay", style="bold magenta", no_wrap=True, min_width=18)
        table.add_column("Qty", justify="right", min_width=3)

        for r in store_results:
            name_line = r.name[:120]
            if r.brand and r.brand.lower() not in name_line.lower():
                name_line = f"[bold]{r.brand}[/bold]  {name_line}"
            url_line = f"[dim link={r.product_url}]{r.product_url}[/dim link]"

            table.add_row(
                r.item_id,
                f"{name_line}\n{url_line}",
                r.model_number or "—",
                _price_cell(r.price, r.original_price),
                _location_cell(r.aisle, r.bay),
                str(r.quantity) if r.quantity else "?",
            )

        console.print(table)
        console.print()


# ---------------------------------------------------------------------------
# Store discovery
# ---------------------------------------------------------------------------

def cmd_find_stores() -> None:
    console.print("\n[bold]Searching for Home Depot stores near Daly City (94015)...[/bold]\n")
    stores = hd_api.find_nearby_stores("94015", distance=15)
    if stores:
        t = Table(title="Nearby Stores", box=box.SIMPLE)
        t.add_column("Store ID", style="cyan")
        t.add_column("Name")
        t.add_column("Address")
        t.add_column("Phone")
        for s in stores:
            addr = s.get("address") or {}
            full_addr = f"{addr.get('street','')}, {addr.get('city','')}, {addr.get('state','')} {addr.get('postalCode','')}"
            t.add_row(
                str(s.get("storeId", "")),
                s.get("storeName", ""),
                full_addr,
                s.get("phone", ""),
            )
        console.print(t)
    else:
        console.print("[yellow]Could not fetch live store data. Known stores:[/yellow]")
        for sid, info in hd_api.DALY_CITY_STORES.items():
            console.print(f"  [cyan]{sid}[/cyan]  {info['name']}  {info['address']}")
    console.print()


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find Home Depot penny items at Daly City, CA stores",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        metavar="ITEM_ID",
        help="Check specific Home Depot item IDs (9-digit SKUs)",
    )
    parser.add_argument(
        "--store",
        choices=list(hd_api.DALY_CITY_STORES.keys()),
        help="Check only this store (default: both Daly City stores)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Also show clearance items priced under $5 (not just $0.01)",
    )
    parser.add_argument(
        "--no-seed",
        action="store_true",
        help="Skip built-in seed list; only use live-fetched sources",
    )
    parser.add_argument(
        "--find-stores",
        action="store_true",
        help="Discover and display Home Depot store IDs near Daly City",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    console.print(
        Panel(
            "[bold cyan]Home Depot Penny Item Finder[/bold cyan]\n"
            "[dim]Daly City, CA  ·  Stores: 1092 & 6568[/dim]",
            style="cyan",
        )
    )

    if args.find_stores:
        cmd_find_stores()
        sys.exit(0)

    # Determine which stores to check
    store_ids = [args.store] if args.store else list(hd_api.DALY_CITY_STORES.keys())

    # Collect items to check
    if args.ids:
        items = penny_sources.get_items_from_ids(args.ids)
        console.print(f"[dim]Checking {len(items)} user-supplied item(s) at {len(store_ids)} store(s)...[/dim]\n")
    else:
        console.print("[dim]Fetching penny item lists from online sources...[/dim]")
        items = penny_sources.get_all_penny_items(include_seed=not args.no_seed)
        console.print(f"[dim]Found {len(items)} candidate item(s). Checking against {len(store_ids)} store(s)...[/dim]\n")

    if not items:
        console.print("[red]No items to check.[/red]")
        sys.exit(1)

    results = scan_stores(items, store_ids, include_all=args.all)
    print_results(results)

    console.print(
        "[dim]Tip: penny items ($0.01) must be brought to a cashier — "
        "they are not displayed at that price online. "
        "Policies vary by store; always be polite with staff.[/dim]\n"
    )


if __name__ == "__main__":
    main()
