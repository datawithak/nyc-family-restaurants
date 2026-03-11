#!/usr/bin/env python3
"""
NYC Family-Friendly Restaurant Map Generator

Searches Yelp for restaurants in Manhattan & Brooklyn where reviews,
descriptions, or tips mention "high chairs" or "family friendly".
Outputs KML for Google My Maps.

Usage:
    python fetch_restaurants.py

Output:
    family_restaurants.kml  → import to mymaps.google.com
"""

import requests
import time
import os
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom import minidom


# --- Config ---

def load_env():
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    os.environ.setdefault(key.strip(), val.strip())

load_env()

API_KEY = os.environ.get("YELP_API_KEY")
if not API_KEY:
    print("Error: YELP_API_KEY not set. Add it to .env file.")
    exit(1)

BASE_URL = "https://api.yelp.com/v3"
HEADERS = {"Authorization": f"Bearer {API_KEY}"}

# Two searches per borough: one for high chairs, one for family friendly
SEARCH_TERMS = [
    "high chairs",
    "family friendly kids",
]

LOCATIONS = [
    ("Manhattan, New York, NY", "Manhattan"),
    ("Brooklyn, New York, NY", "Brooklyn"),
]

MIN_RATING = 4.0
MIN_REVIEWS = 15
MAX_PER_SEARCH = 200  # 4 pages × 50


# --- Fetch ---

def search_restaurants(location, term, offset=0):
    params = {
        "location": location,
        "term": term,
        "categories": "restaurants",
        "limit": 50,
        "offset": offset,
        "sort_by": "rating",
    }
    r = requests.get(f"{BASE_URL}/businesses/search", headers=HEADERS, params=params)
    r.raise_for_status()
    return r.json()


def fetch_for_term(location_name, borough, term):
    results = {}  # keyed by biz id to deduplicate

    for offset in range(0, MAX_PER_SEARCH, 50):
        try:
            data = search_restaurants(location_name, term, offset)
            businesses = data.get("businesses", [])
            total = data.get("total", 0)

            if not businesses:
                break

            for biz in businesses:
                if biz.get("is_closed", False):
                    continue
                rating = biz.get("rating", 0)
                review_count = biz.get("review_count", 0)
                if rating >= MIN_RATING and review_count >= MIN_REVIEWS:
                    biz_id = biz["id"]
                    if biz_id not in results:
                        biz["_borough"] = borough
                        biz["_matched_terms"] = set()
                        results[biz_id] = biz
                    results[biz_id]["_matched_terms"].add(term)

            if offset + 50 >= min(total, MAX_PER_SEARCH):
                break

            time.sleep(0.25)

        except requests.HTTPError as e:
            print(f"    Error: {e}")
            break

    return results


def fetch_all():
    all_results = {}  # biz_id → biz

    for location_name, borough in LOCATIONS:
        print(f"\n--- {borough} ---")

        for term in SEARCH_TERMS:
            results = fetch_for_term(location_name, borough, term)
            print(f"  '{term}': {len(results)} candidates")

            for biz_id, biz in results.items():
                if biz_id not in all_results:
                    all_results[biz_id] = biz
                else:
                    all_results[biz_id]["_matched_terms"].update(biz["_matched_terms"])

        borough_count = sum(1 for b in all_results.values() if b["_borough"] == borough)
        print(f"  Unique restaurants in {borough}: {borough_count}")

    return list(all_results.values())


# --- KML ---

def make_kml(restaurants, title):
    kml = Element("kml")
    kml.set("xmlns", "http://www.opengis.net/kml/2.2")
    doc = SubElement(kml, "Document")

    name_el = SubElement(doc, "name")
    name_el.text = title

    desc_el = SubElement(doc, "description")
    desc_el.text = (
        "Family-friendly restaurants in NYC with high chairs mentioned. "
        "Sourced from Yelp. Green = 4.5+ stars, Yellow = 4.0+ stars."
    )

    # Pin styles
    for style_id, icon_href in [
        ("green", "http://maps.google.com/mapfiles/ms/icons/green-dot.png"),
        ("yellow", "http://maps.google.com/mapfiles/ms/icons/yellow-dot.png"),
    ]:
        style = SubElement(doc, "Style", id=style_id)
        icon_style = SubElement(style, "IconStyle")
        icon = SubElement(icon_style, "Icon")
        href = SubElement(icon, "href")
        href.text = icon_href

    # Folder per borough
    folders = {}
    for biz in sorted(restaurants, key=lambda b: b.get("_borough", "")):
        borough = biz.get("_borough", "Other")
        if borough not in folders:
            folder = SubElement(doc, "Folder")
            fname = SubElement(folder, "name")
            fname.text = borough
            folders[borough] = folder

    placed = 0
    for biz in sorted(restaurants, key=lambda b: -b.get("rating", 0)):
        coords = biz.get("coordinates", {})
        lat = coords.get("latitude")
        lng = coords.get("longitude")
        if not lat or not lng:
            continue

        rating = biz.get("rating", 0)
        review_count = biz.get("review_count", 0)
        name = biz.get("name", "Unknown")
        url = biz.get("url", "")
        price = biz.get("price", "")
        categories = ", ".join(c["title"] for c in biz.get("categories", []))
        location = biz.get("location", {})
        address = location.get("address1", "")
        city = location.get("city", "")
        zip_code = location.get("zip_code", "")
        borough = biz.get("_borough", "Other")
        matched = biz.get("_matched_terms", set())

        # Build signal badge
        signals = []
        if any("high chair" in t for t in matched):
            signals.append("High Chairs")
        if any("family" in t for t in matched):
            signals.append("Family Friendly")
        signal_str = " · ".join(signals) if signals else "High-rated"

        # Pin color
        style_url = "#green" if rating >= 4.5 else "#yellow"

        description = (
            f"<![CDATA["
            f"<b>{name}</b><br/>"
            f"⭐ {rating} stars ({review_count} reviews)<br/>"
            f"{price + ' · ' if price else ''}{categories}<br/>"
            f"📍 {address}, {city} {zip_code}<br/>"
            f"✅ {signal_str}<br/>"
            f"<a href=\"{url}\">View on Yelp</a>"
            f"]]>"
        )

        folder = folders[borough]
        placemark = SubElement(folder, "Placemark")

        pm_name = SubElement(placemark, "name")
        pm_name.text = name

        pm_desc = SubElement(placemark, "description")
        pm_desc.text = description

        styleUrl = SubElement(placemark, "styleUrl")
        styleUrl.text = style_url

        point = SubElement(placemark, "Point")
        coord_el = SubElement(point, "coordinates")
        coord_el.text = f"{lng},{lat},0"

        placed += 1

    xml_str = tostring(kml, encoding="unicode")
    dom = minidom.parseString(xml_str)
    return dom.toprettyxml(indent="  "), placed


# --- Main ---

def main():
    print("NYC Family-Friendly Restaurant Map Generator")
    print("=" * 45)

    restaurants = fetch_all()

    manhattan = [r for r in restaurants if r["_borough"] == "Manhattan"]
    brooklyn = [r for r in restaurants if r["_borough"] == "Brooklyn"]

    print(f"\n--- Final Count ---")
    print(f"Manhattan: {len(manhattan)}")
    print(f"Brooklyn:  {len(brooklyn)}")
    print(f"Total:     {len(restaurants)}")

    if not restaurants:
        print("No restaurants found. Check your API key.")
        return

    kml_content, count = make_kml(
        restaurants,
        "NYC Family Restaurants with High Chairs — Brooklyn + Manhattan"
    )

    output_path = os.path.join(os.path.dirname(__file__), "family_restaurants.kml")
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(kml_content)

    print(f"\nSaved: family_restaurants.kml ({count} pins)")
    print("\n--- Import to Google My Maps ---")
    print("1. Go to https://www.google.com/mymaps")
    print("2. Click 'Create a New Map'")
    print("3. Click 'Import' → upload family_restaurants.kml")
    print("4. Share the link with parents!")
    print("\nPin colors: Green = 4.5+ stars | Yellow = 4.0+ stars")


if __name__ == "__main__":
    main()
