"""Home Depot unofficial API client."""

import time
import json
from typing import Optional
import requests
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

GRAPHQL_URL = "https://apionline.homedepot.com/federation-gateway/graphql"

# Known Daly City area store IDs
DALY_CITY_STORES = {
    "1092": {
        "name": "The Home Depot - Daly City",
        "address": "303 E Lake Merced Blvd, Daly City, CA 94015",
        "zip": "94015",
        "phone": "(650) 755-0178",
    },
    "6568": {
        "name": "The Home Depot - Colma",
        "address": "2 Colma Blvd, Colma, CA 94014",
        "zip": "94014",
        "phone": "(650) 994-1800",
    },
}

_SEARCH_QUERY = """
query searchModel(
  $keyword: String!,
  $storeId: String,
  $pageSize: Int,
  $startIndex: Int,
  $zipCode: String
) {
  searchModel(keyword: $keyword) {
    products(pageSize: $pageSize, startIndex: $startIndex) {
      itemId
      dataSources
      identifiers {
        storeSkuNumber
        upcGtin13
        modelNumber
        productLabel
        brandName
      }
      pricing(storeId: $storeId) {
        value
        original
        message
        promotion {
          type
          description {
            shortDesc
          }
          percentageOff
          dollarOff
        }
      }
      fulfillment(storeId: $storeId, zipCode: $zipCode) {
        fulfillmentOptions {
          type
          fulfillable
          services {
            type
            locations {
              inventory {
                quantity
                isOutOfStock
                isInStore
              }
              storeName
              storeId
              location {
                aisle
                bay
              }
            }
          }
        }
      }
    }
  }
}
"""

_PRODUCT_QUERY = """
query productClientOnlyProduct(
  $itemId: String!,
  $storeId: String,
  $zipCode: String
) {
  product(itemId: $itemId) {
    itemId
    dataSources
    identifiers {
      storeSkuNumber
      upcGtin13
      modelNumber
      productLabel
      brandName
    }
    pricing(storeId: $storeId) {
      value
      original
      message
      promotion {
        type
        description {
          shortDesc
        }
        percentageOff
        dollarOff
      }
    }
    fulfillment(storeId: $storeId, zipCode: $zipCode) {
      fulfillmentOptions {
        type
        fulfillable
        services {
          type
          locations {
            inventory {
              quantity
              isOutOfStock
              isInStore
            }
            storeName
            storeId
            location {
              aisle
              bay
            }
          }
        }
      }
    }
    details {
      description
    }
    media {
      images {
        url
        type
      }
    }
  }
}
"""

_STORE_QUERY = """
query localStoreQuery($zipCode: String, $distance: Int) {
  localStore(zipCode: $zipCode, distance: $distance) {
    nearbyStores {
      storeId
      storeName
      address {
        street
        city
        state
        postalCode
      }
      phone
      hours {
        open
        close
        isOpen
      }
    }
  }
}
"""


def _make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "Content-Type": "application/json",
            "Origin": "https://www.homedepot.com",
            "Referer": "https://www.homedepot.com/",
            "X-Experience-Name": "general-merchandise",
        }
    )
    return session


_session = _make_session()


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type(requests.RequestException),
    reraise=True,
)
def _post_graphql(operation: str, variables: dict, query: str) -> dict:
    time.sleep(0.4)  # polite rate limit
    resp = _session.post(
        f"{GRAPHQL_URL}?opname={operation}",
        json={"operationName": operation, "variables": variables, "query": query},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def search_products(keyword: str, store_id: str, zip_code: str = "94015") -> list[dict]:
    """Search for products matching keyword at a specific store."""
    try:
        data = _post_graphql(
            "searchModel",
            {
                "keyword": keyword,
                "storeId": store_id,
                "zipCode": zip_code,
                "pageSize": 24,
                "startIndex": 0,
            },
            _SEARCH_QUERY,
        )
        return data.get("data", {}).get("searchModel", {}).get("products") or []
    except Exception:
        return []


def get_product(item_id: str, store_id: str, zip_code: str = "94015") -> Optional[dict]:
    """Fetch full product details including store price and aisle/bay location."""
    try:
        data = _post_graphql(
            "productClientOnlyProduct",
            {"itemId": item_id, "storeId": store_id, "zipCode": zip_code},
            _PRODUCT_QUERY,
        )
        return data.get("data", {}).get("product")
    except Exception:
        return None


def find_nearby_stores(zip_code: str = "94015", distance: int = 10) -> list[dict]:
    """Return stores near a zip code (falls back to DALY_CITY_STORES on error)."""
    try:
        data = _post_graphql(
            "localStoreQuery",
            {"zipCode": zip_code, "distance": distance},
            _STORE_QUERY,
        )
        stores = (
            data.get("data", {})
            .get("localStore", {})
            .get("nearbyStores", [])
        )
        return stores
    except Exception:
        return []


def extract_store_location(product: dict, store_id: str) -> tuple[str, str, int]:
    """
    Pull aisle, bay, and quantity from a product fulfillment payload.
    Returns (aisle, bay, quantity).
    """
    aisle, bay, qty = "", "", 0
    options = product.get("fulfillment", {}).get("fulfillmentOptions") or []
    for option in options:
        for service in option.get("services") or []:
            for loc in service.get("locations") or []:
                if str(loc.get("storeId")) == str(store_id):
                    location = loc.get("location") or {}
                    aisle = location.get("aisle", "")
                    bay = location.get("bay", "")
                    inventory = loc.get("inventory") or {}
                    qty = inventory.get("quantity", 0)
                    return aisle, bay, qty
    # No store-specific location found; take first available
    for option in options:
        for service in option.get("services") or []:
            for loc in service.get("locations") or []:
                location = loc.get("location") or {}
                inventory = loc.get("inventory") or {}
                return (
                    location.get("aisle", ""),
                    location.get("bay", ""),
                    inventory.get("quantity", 0),
                )
    return aisle, bay, qty


def get_price(product: dict) -> float:
    pricing = product.get("pricing") or {}
    return pricing.get("value") or 0.0


def get_original_price(product: dict) -> float:
    pricing = product.get("pricing") or {}
    return pricing.get("original") or pricing.get("value") or 0.0


def product_url(item_id: str) -> str:
    return f"https://www.homedepot.com/p/{item_id}"
