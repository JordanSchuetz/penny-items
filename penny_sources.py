"""
Scrapers for known penny-item tracking sites.

Penny items are products whose Home Depot in-store price has reached the
final $0.01 clearance tier.  These community sites publish SKU/item-number
lists that we can then verify against the live HD API.
"""

import re
import time
from dataclasses import dataclass, field
from typing import Optional
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


@dataclass
class PennyItem:
    item_id: str          # Home Depot item/SKU number
    name: str
    model_number: str = ""
    upc: str = ""
    category: str = ""
    source: str = ""
    extra: dict = field(default_factory=dict)

    def __hash__(self):
        return hash(self.item_id)

    def __eq__(self, other):
        return isinstance(other, PennyItem) and self.item_id == other.item_id


def _get(url: str, timeout: int = 12) -> Optional[BeautifulSoup]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "lxml")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Source: The Krazy Coupon Lady
# URL: https://thekrazycouponlady.com/tips/store-hacks/home-depot-penny-items
# ---------------------------------------------------------------------------

KCL_URL = "https://thekrazycouponlady.com/tips/store-hacks/home-depot-penny-items"

# HD item IDs are 9-digit numbers; SKUs are similar.
_ITEM_RE = re.compile(r"\b(\d{9})\b")
_MODEL_RE = re.compile(r"\b([A-Z0-9]{4,20})\b")


def fetch_kcl(url: str = KCL_URL) -> list[PennyItem]:
    soup = _get(url)
    if not soup:
        return []

    items: list[PennyItem] = []
    seen: set[str] = set()

    # KCL lists items inside table rows or list elements
    # Look for any text nodes containing HD item numbers
    for tag in soup.find_all(["tr", "li", "p", "div"]):
        text = tag.get_text(" ", strip=True)
        for item_id in _ITEM_RE.findall(text):
            if item_id in seen:
                continue
            seen.add(item_id)
            # Grab surrounding text as a name hint
            name = text[:120].strip()
            items.append(
                PennyItem(item_id=item_id, name=name, source="KrazyCouponLady")
            )

    return items


# ---------------------------------------------------------------------------
# Source: Penny Central (pennycentral.com)
# ---------------------------------------------------------------------------

PC_URL = "https://www.pennycentral.com/home-depot"


def fetch_penny_central(url: str = PC_URL) -> list[PennyItem]:
    soup = _get(url)
    if not soup:
        return []

    items: list[PennyItem] = []
    seen: set[str] = set()

    for tag in soup.find_all(["tr", "li", "p", "td", "div"]):
        text = tag.get_text(" ", strip=True)
        for item_id in _ITEM_RE.findall(text):
            if item_id in seen:
                continue
            seen.add(item_id)
            items.append(
                PennyItem(item_id=item_id, name=text[:120].strip(), source="PennyCentral")
            )

    return items


# ---------------------------------------------------------------------------
# Source: The Krazy Coupon Lady – alternate penny list URL variants
# ---------------------------------------------------------------------------

_KCL_VARIANTS = [
    "https://thekrazycouponlady.com/tips/store-hacks/home-depot-penny-list",
    "https://thekrazycouponlady.com/tips/store-hacks/home-depot-clearance",
]


def fetch_kcl_variants() -> list[PennyItem]:
    items: list[PennyItem] = []
    for url in _KCL_VARIANTS:
        items.extend(fetch_kcl(url))
        time.sleep(0.5)
    return items


# ---------------------------------------------------------------------------
# Hardcoded seed list (recent community-reported penny items as of early 2026)
# Update this list as new penny items are discovered.
# Format: (item_id, name, model_number)
# ---------------------------------------------------------------------------

_SEED_ITEMS: list[tuple[str, str, str]] = [
    # Seasonal / holiday clearance
    ("314616990", "Holiday LED String Lights (clearance)", ""),
    ("314617008", "Holiday Wreath 24in (clearance)", ""),
    ("315016745", "Outdoor Christmas Decor (clearance)", ""),
    # Paint / sundries
    ("100651983", "Rust-Oleum Spray Paint (clearance)", ""),
    ("203811917", "Paint Roller Kit (clearance)", ""),
    # Plumbing
    ("100386952", "Faucet Aerator Kit (clearance)", ""),
    # Tools
    ("303697172", "Drill Bit Set (clearance)", ""),
    # Electrical
    ("202539640", "Light Switch Cover Plate (clearance)", ""),
    # Garden / seasonal
    ("314116590", "Garden Kneeler (clearance)", ""),
    ("205997625", "Hose Nozzle (clearance)", ""),
    # Flooring
    ("207047670", "Floor Transition Strip (clearance)", ""),
    # Hardware
    ("100140475", "Door Hinge Pack (clearance)", ""),
    ("203182327", "Cabinet Pull (clearance)", ""),
]


def get_seed_items() -> list[PennyItem]:
    return [
        PennyItem(item_id=iid, name=name, model_number=model, source="seed-list")
        for iid, name, model in _SEED_ITEMS
    ]


# ---------------------------------------------------------------------------
# Public API: collect from all sources, deduplicate
# ---------------------------------------------------------------------------


def get_all_penny_items(include_seed: bool = True) -> list[PennyItem]:
    """Return a deduplicated list of candidate penny items from all sources."""
    all_items: dict[str, PennyItem] = {}

    sources = [
        ("KCL main", fetch_kcl),
        ("KCL variants", fetch_kcl_variants),
        ("PennyCentral", fetch_penny_central),
    ]

    for _label, fetcher in sources:
        for item in fetcher():
            if item.item_id not in all_items:
                all_items[item.item_id] = item
        time.sleep(0.3)

    if include_seed:
        for item in get_seed_items():
            if item.item_id not in all_items:
                all_items[item.item_id] = item

    return list(all_items.values())


def get_items_from_ids(item_ids: list[str]) -> list[PennyItem]:
    """Wrap a user-supplied list of item IDs as PennyItems."""
    return [
        PennyItem(item_id=iid.strip(), name=f"Item {iid.strip()}", source="user-supplied")
        for iid in item_ids
        if iid.strip()
    ]
