# -*- coding: utf-8 -*-
"""
Phase-2 Automated Affiliate Feed Sync for bee-honey.org manuka_prices.json.

Reads an existing manuka_prices.json baseline and updates price_usd, in_stock,
and affiliate URLs strictly from TOS-compliant official merchant/affiliate feeds.
Any merchant without configured credentials keeps its verified baseline values.
"""

import argparse
import base64
import csv
import datetime as dt
import hashlib
import hmac
import io
import json
import os
import re
import statistics
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

MAX_FEED_BYTES = 20 * 1024 * 1024
USER_AGENT = "bee-honey-price-feed/1.0"


def is_safe_https_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    s = url.strip()
    if not s or any(ch in s for ch in (" ", "\t", "\r", "\n")):
        return False
    parsed = urllib.parse.urlparse(s)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    return True


def sanitize_error_message(exc: Exception) -> str:
    msg = str(exc)
    msg = re.sub(r"\?[^\s'\"<>]+", "?[REDACTED]", msg)
    msg = re.sub(r"(?i)Basic\s+[A-Za-z0-9+/=]+", "Basic [REDACTED]", msg)
    return msg


def _read_bounded(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 25) -> bytes:
    if not is_safe_https_url(url):
        raise ValueError("Refusing non-HTTPS or malformed URL")
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url.strip(), headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_FEED_BYTES + 1)
        if len(raw) > MAX_FEED_BYTES:
            raise ValueError(f"Feed response exceeded {MAX_FEED_BYTES} byte limit")
        return raw


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def fetch_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 25) -> dict:
    return json.loads(_read_bounded(url, headers=headers, timeout=timeout).decode("utf-8"))


def fetch_text(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 25) -> str:
    return _read_bounded(url, headers=headers, timeout=timeout).decode("utf-8", errors="replace")


def parse_price(value) -> Optional[float]:
    if value is None:
        return None
    s = str(value).strip().replace("$", "").replace(",", "")
    if not s:
        return None
    try:
        p = round(float(s), 2)
        return p if p > 0 else None
    except ValueError:
        return None


def sync_impact_manukora(items: List[dict]) -> Tuple[int, bool]:
    """Impact Catalog API adapter for Manukora."""
    sid = os.environ.get("IMPACT_ACCOUNT_SID", "").strip()
    token = os.environ.get("IMPACT_AUTH_TOKEN", "").strip()
    catalog_id = os.environ.get("IMPACT_CATALOG_ID", "").strip()
    if not (sid and token and catalog_id):
        print("[skip] Impact (Manukora): missing IMPACT_ACCOUNT_SID/AUTH_TOKEN/CATALOG_ID")
        return 0, False

    auth = base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii")
    url = f"https://api.impact.com/Mediapartners/{sid}/Catalogs/{catalog_id}/Items?PageSize=100"
    data = fetch_json(url, headers={"Authorization": f"Basic {auth}", "Accept": "application/json"})
    catalog_items = data.get("Items", [])

    updated = 0
    for item in items:
        if item.get("brand_slug") != "manukora":
            continue
        mgo_marker = str(int(item["mgo"]))
        wt_marker = str(int(item["weight_g"]))
        for ci in catalog_items:
            name = str(ci.get("Name", "")).lower()
            if mgo_marker in name and (wt_marker in name or f"{int(item['weight_g'])/1000:g}kg" in name):
                new_price = parse_price(ci.get("CurrentPrice") or ci.get("OriginalPrice"))
                if new_price and item.get("purchase_type") == "one_time":
                    item["price_usd"] = new_price
                    item["in_stock"] = str(ci.get("StockAvailability", "InStock")).lower() != "outofstock"
                    if ci.get("Url"):
                        cand = str(ci["Url"]).strip()
                        if is_safe_https_url(cand):
                            item["url"] = cand
                            item["affiliate_network"] = "impact_live"
                        else:
                            print(f"[warn] Impact: rejected unsafe URL for {item['sku_id']}", file=sys.stderr)
                    item["last_verified"] = today_iso()
                    updated += 1
                    break
    print(f"[ok] Impact (Manukora): updated {updated} SKU(s)")
    return updated, True


def sync_awin_manuka_doctor(items: List[dict]) -> Tuple[int, bool]:
    """Awin Product Data Feed CSV adapter for Manuka Doctor."""
    feed_url = os.environ.get("AWIN_FEED_URL", "").strip()
    feed_key = os.environ.get("AWIN_FEED_KEY", "").strip()
    if not feed_url:
        print("[skip] Awin (Manuka Doctor): missing AWIN_FEED_URL")
        return 0, False

    if feed_key and "apikey=" not in feed_url and "{KEY}" in feed_url:
        feed_url = feed_url.replace("{KEY}", feed_key)

    text = fetch_text(feed_url)
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)

    updated = 0
    for item in items:
        if item.get("brand_slug") != "manuka-doctor":
            continue
        mgo_marker = str(int(item["mgo"]))
        wt_marker = str(int(item["weight_g"]))
        for row in rows:
            name = str(row.get("product_name", "")).lower()
            if mgo_marker in name and wt_marker in name:
                new_price = parse_price(row.get("search_price") or row.get("store_price"))
                if new_price:
                    item["price_usd"] = new_price
                    stock_str = str(row.get("in_stock", "1")).strip().lower()
                    item["in_stock"] = stock_str not in ("0", "false", "out of stock", "no")
                    if row.get("aw_deep_link"):
                        cand = str(row["aw_deep_link"]).strip()
                        if is_safe_https_url(cand):
                            item["url"] = cand
                            item["affiliate_network"] = "awin_live"
                        else:
                            print(f"[warn] Awin: rejected unsafe URL for {item['sku_id']}", file=sys.stderr)
                    item["last_verified"] = today_iso()
                    updated += 1
                    break
    print(f"[ok] Awin (Manuka Doctor): updated {updated} SKU(s)")
    return updated, True


def sync_shareasale_manukaguard(items: List[dict]) -> Tuple[int, bool]:
    """ShareASale Product Search / Feed adapter for ManukaGuard."""
    aff_id = os.environ.get("SHAREASALE_AFFILIATE_ID", "").strip()
    token = os.environ.get("SHAREASALE_TOKEN", "").strip()
    secret = os.environ.get("SHAREASALE_SECRET", "").strip()
    if not (aff_id and token and secret):
        print("[skip] ShareASale (ManukaGuard): missing SHAREASALE credentials")
        return 0, False

    ts = dt.datetime.now(dt.timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    action = "getProducts"
    sig_str = f"{token}:{ts}:{action}:{secret}"
    sig = hashlib.sha256(sig_str.encode("utf-8")).hexdigest()
    url = f"https://api.shareasale.com/x.cfm?affiliateId={aff_id}&token={token}&version=2.9&action={action}&keyword=ManukaGuard&format=csv"
    text = fetch_text(url, headers={"x-ShareASale-Date": ts, "x-ShareASale-Authentication": sig})
    rows = list(csv.DictReader(io.StringIO(text)))

    updated = 0
    for item in items:
        if item.get("brand_slug") != "manukaguard":
            continue
        mgo_marker = str(int(item["mgo"]))
        for row in rows:
            name = str(row.get("Name", "") or row.get("name", "")).lower()
            if mgo_marker in name:
                new_price = parse_price(row.get("Price") or row.get("price"))
                if new_price:
                    item["price_usd"] = new_price
                    if row.get("URL") or row.get("url"):
                        cand = str(row.get("URL") or row.get("url")).strip()
                        if is_safe_https_url(cand):
                            item["url"] = cand
                            item["affiliate_network"] = "shareasale_live"
                        else:
                            print(f"[warn] ShareASale: rejected unsafe URL for {item['sku_id']}", file=sys.stderr)
                    item["last_verified"] = today_iso()
                    updated += 1
                    break
    print(f"[ok] ShareASale (ManukaGuard): updated {updated} SKU(s)")
    return updated, True


def sync_direct_feed(items: List[dict], brand_slug: str, env_var: str) -> Tuple[int, bool]:
    """Generic direct merchant JSON/CSV feed hook (matches sku_id or product_name)."""
    feed_url = os.environ.get(env_var, "").strip()
    if not feed_url:
        print(f"[skip] Direct ({brand_slug}): missing {env_var}")
        return 0, False

    raw = fetch_text(feed_url)
    records = []
    if raw.lstrip().startswith(("{", "[")):
        parsed = json.loads(raw)
        records = parsed.get("items", parsed) if isinstance(parsed, dict) else parsed
    else:
        records = list(csv.DictReader(io.StringIO(raw)))

    by_sku = {str(r.get("sku_id", "")).strip(): r for r in records if r.get("sku_id")}
    updated = 0
    for item in items:
        if item.get("brand_slug") != brand_slug:
            continue
        match = by_sku.get(item["sku_id"])
        if not match:
            continue
        new_price = parse_price(match.get("price_usd") or match.get("price"))
        if new_price:
            item["price_usd"] = new_price
            if "in_stock" in match:
                item["in_stock"] = str(match["in_stock"]).lower() not in ("0", "false", "no")
            if match.get("url"):
                cand = str(match["url"]).strip()
                if is_safe_https_url(cand):
                    item["url"] = cand
                    item["affiliate_network"] = "direct_live"
                else:
                    print(f"[warn] Direct ({brand_slug}): rejected unsafe URL for {item['sku_id']}", file=sys.stderr)
            item["last_verified"] = today_iso()
            updated += 1
    print(f"[ok] Direct ({brand_slug}): updated {updated} SKU(s)")
    return updated, True


def validate_payload(data: dict) -> None:
    items = data.get("items", [])
    if not items:
        raise ValueError("manuka_prices.json contains no items")
    seen = set()
    for it in items:
        sid = it.get("sku_id")
        if not sid or sid in seen:
            raise ValueError(f"Duplicate or missing sku_id: {sid}")
        seen.add(sid)
        for field in ("weight_g", "mgo", "price_usd"):
            val = float(it.get(field, 0))
            if val <= 0:
                raise ValueError(f"{sid}: {field} must be > 0, got {val}")
        c100 = (float(it["price_usd"]) / (float(it["mgo"]) * (float(it["weight_g"]) / 1000.0))) * 100.0
        if c100 < 2.0 or c100 > 500.0:
            raise ValueError(f"{sid}: implausible cost/100mg MGO = ${c100:.2f}")
        if it.get("url") is not None and str(it["url"]).strip() != "":
            if not is_safe_https_url(str(it["url"])):
                raise ValueError(f"{sid}: unsafe or non-HTTPS url rejected")


def record_daily_history(data: dict, history_path: str) -> None:
    date_str = today_iso()
    ot = []
    for it in data.get("items", []):
        if it.get("purchase_type") != "one_time":
            continue
        kg = float(it["weight_g"]) / 1000.0
        tot = float(it["mgo"]) * kg
        if tot > 0:
            ot.append((float(it["price_usd"]) / tot) * 100.0)
    median_ot = round(statistics.median(ot), 2) if ot else 0.0
    min_ot = round(min(ot), 2) if ot else 0.0
    prices_map = {it["sku_id"]: round(float(it["price_usd"]), 2) for it in data.get("items", [])}

    if os.path.exists(history_path):
        with open(history_path, "r", encoding="utf-8") as f:
            history = json.load(f)
    else:
        history = {
            "meta": {
                "schema_version": "1.0",
                "tracking_started": date_str,
                "last_snapshot_date": date_str,
                "remote_history_url": "",
                "max_days": 365,
            },
            "snapshots": [],
        }
    max_days = int(history.setdefault("meta", {}).get("max_days", 365))
    snap = {
        "date": date_str,
        "source_mode": data["meta"].get("source_mode", "manual_verified"),
        "market_median_100mg": median_ot,
        "market_min_100mg": min_ot,
        "prices_usd": prices_map,
    }
    snaps = [s for s in history.get("snapshots", []) if s.get("date") != date_str]
    snaps.append(snap)
    snaps.sort(key=lambda s: s["date"])
    if len(snaps) > max_days:
        snaps = snaps[-max_days:]
    history["snapshots"] = snaps
    history["meta"]["tracking_started"] = snaps[0]["date"]
    history["meta"]["last_snapshot_date"] = snaps[-1]["date"]

    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(history, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"[ok] Recorded daily history snapshot for {date_str} ({len(snaps)} total day(s))")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="manuka_prices.json")
    ap.add_argument("--output", default="manuka_prices.json")
    ap.add_argument("--history", default="", help="Optional path to manuka_price_history.json")
    args = ap.parse_args()

    with open(args.input, "r", encoding="utf-8") as f:
        data = json.load(f)

    items = data["items"]
    total_updated = 0
    any_feed_ran = False

    adapters = [
        lambda: sync_impact_manukora(items),
        lambda: sync_awin_manuka_doctor(items),
        lambda: sync_shareasale_manukaguard(items),
        lambda: sync_direct_feed(items, "new-zealand-honey-co", "DIRECT_FEED_NZHONEYCO_URL"),
        lambda: sync_direct_feed(items, "wedderspoon", "DIRECT_FEED_WEDDERSPOON_URL"),
        lambda: sync_direct_feed(items, "comvita", "DIRECT_FEED_COMVITA_URL"),
    ]

    for fn in adapters:
        try:
            count, ran = fn()
            total_updated += count
            any_feed_ran = any_feed_ran or ran
        except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError, KeyError, ValueError) as exc:
            print(f"[warn] Adapter error (keeping baseline): {sanitize_error_message(exc)}", file=sys.stderr)

    if any_feed_ran and total_updated > 0:
        data["meta"]["last_verified_utc"] = utc_now_iso()
        data["meta"]["source_mode"] = "affiliate_feed_auto"

    validate_payload(data)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")

    if args.history:
        record_daily_history(data, args.history)

    print(f"Done. Feeds ran={any_feed_ran}, updated SKUs={total_updated}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
