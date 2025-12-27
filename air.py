#!/usr/bin/env python3
# airbnb_pagination_next_anchor.py
# Fixed: use a[aria-label="Next"] for next page and avoid unpack error.

import re
import sys
import time
import csv
import random
import glob
import os
from datetime import datetime
from urllib.parse import urljoin, quote, urlparse, parse_qs, unquote
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from statistics import mean

# ----------------- helper functions -----------------
def slugify_for_airbnb(text: str) -> str:
    t = text.strip()
    t = re.sub(r"[^A-Za-z0-9]+", "-", t)
    t = re.sub(r"-+", "-", t)
    t = t.strip("-")
    return t

def build_search_url(country: str, city: str, adults: int, children: int, infants: int, checkin: str, checkout: str, nights: int) -> str:
    country_slug = slugify_for_airbnb(country)
    city_slug = slugify_for_airbnb(city)
    location_path = f"{city_slug}--{country_slug}"
    base = f"https://www.airbnb.com/s/{quote(location_path)}/homes"
    params = (
        f"?date_picker_type=calendar"
        f"&refinement_paths%5B%5D=%2Fhomes"
        f"&adults={adults}"
        f"&children={children}"
        f"&infants={infants}"
        f"&price_filter_num_nights={nights}"
        f"&checkin={quote(checkin)}"
        f"&checkout={quote(checkout)}"
    )
    return base + params

def setup_driver(headless=False, proxy=None, user_agent=None):
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")
    if user_agent:
        options.add_argument(f"--user-agent={user_agent}")
    else:
        options.add_argument(
            "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/117.0.0.0 Safari/537.36"
        )
    if proxy:
        if not proxy.startswith(("http://", "https://")):
            proxy = "http://" + proxy
        options.add_argument(f"--proxy-server={proxy}")

    driver = webdriver.Chrome(options=options)
    return driver

def extract_cursor_from_url(href):
    if not href:
        return None
    try:
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        cur = qs.get("cursor") or qs.get("next_cursor") or qs.get("c")
        if cur:
            return unquote(cur[0])
    except Exception:
        pass
    return None

def collect_pagination_cursors(driver):
    """
    Return an ordered list of (label, href, cursor) for anchors/buttons in the pagination control.
    """
    out = []
    try:
        navs = driver.find_elements(By.CSS_SELECTOR, 'nav[aria-label="Search results pagination"], div[role="navigation"][aria-label="pagination"]')
        elements = []
        for nav in navs:
            try:
                elements.extend(nav.find_elements(By.CSS_SELECTOR, 'a, button'))
            except:
                pass
        if not elements:
            elements = driver.find_elements(By.CSS_SELECTOR, 'nav a, nav button, div[role="navigation"] a, div[role="navigation"] button')
    except Exception:
        elements = []

    for el in elements:
        try:
            tag = el.tag_name.lower()
            href = el.get_attribute("href") or ""
            label = (el.text or el.get_attribute("aria-label") or "").strip()
            if href:
                cur = extract_cursor_from_url(href)
                if cur:
                    out.append((label, href, cur))
                    continue
            data_href = el.get_attribute("data-href") or el.get_attribute("data-url") or ""
            if data_href:
                cur2 = extract_cursor_from_url(data_href)
                if cur2:
                    out.append((label, data_href, cur2))
                    continue
            if href and ("page=" in href or "items_offset" in href):
                out.append((label, href, extract_cursor_from_url(href)))
        except Exception:
            continue

    # remove duplicates preserving order
    seen = set()
    ordered = []
    for label, href, cur in out:
        key = cur or href
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append((label, href, cur))
    return ordered

def find_next_anchor(driver):
    """
    Return a single (element, href, cursor) for the immediate Next anchor a[aria-label="Next"].
    If not present, fallback to searching anchors with cursor tokens and returning the 'next' logical anchor.
    """
    try:
        # Primary: anchor with aria-label exactly "Next"
        el = driver.find_element(By.CSS_SELECTOR, 'a[aria-label="Next"]')
        href = el.get_attribute("href") or None
        cur = extract_cursor_from_url(href)
        return (el, href, cur)
    except Exception:
        pass

    # Fallback: try anchor with aria-label containing 'next' (case-insensitive)
    try:
        els = driver.find_elements(By.XPATH, "//a[contains(translate(@aria-label,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'next')]")
        for el in els:
            href = el.get_attribute("href") or None
            if href:
                return (el, href, extract_cursor_from_url(href))
    except Exception:
        pass

    # Final fallback: use collect_pagination_cursors and pick an anchor that looks like the next page (first unseen)
    anchors = collect_pagination_cursors(driver)
    if anchors:
        # return first anchor (document order)
        label, href, cur = anchors[0]
        # try to find the actual element object for click (best-effort)
        try:
            el = driver.find_element(By.CSS_SELECTOR, f'a[href="{href}"]')
        except Exception:
            el = None
        return (el, href, cur)

    return (None, None, None)

def scroll_page_to_load(driver, scrolls=6, base_pause=1.5):
    for _ in range(scrolls):
        driver.execute_script("window.scrollBy(0, window.innerHeight * 0.8);")
        time.sleep(base_pause + random.uniform(0.3, 0.9))

def extract_cards_from_page(driver, dedupe_set):
    cards = driver.find_elements(By.CSS_SELECTOR, 'div[data-testid="card-container"]')
    results = []
    for card in cards:
        try:
            title = ""
            try:
                title = card.find_element(By.CSS_SELECTOR, 'div[data-testid="listing-card-title"]').text.strip()
            except:
                try:
                    title = card.find_element(By.CSS_SELECTOR, "h3, h2, div[role='heading']").text.strip()
                except:
                    title = ""

            price = ""
            try:
                price = card.find_element(By.CSS_SELECTOR, 'span.atm_cs_l3jtxx__1v156lz', "span._hb913q").text.strip()
            except:
                for sel in ["span[data-testid='price']", "div._1fwiw8gv span", "span._tyxjp1"]:
                    try:
                        price = card.find_element(By.CSS_SELECTOR, sel).text.strip()
                        if price:
                            break
                    except:
                        price = ""

            nights = ""
            try:
                nights = card.find_element(By.CSS_SELECTOR, "div span.atm_g3_e3z31c").text.strip()
            except:
                txt = card.text
                m = re.search(r"(\d+)\s*nights?", txt, re.IGNORECASE)
                if m:
                    nights = m.group(0)

            link = ""
            try:
                a = card.find_element(By.CSS_SELECTOR, "a")
                link = a.get_attribute("href") or ""
                if link and link.startswith("/"):
                    link = urljoin("https://www.airbnb.com", link)
            except:
                link = ""

            key = link or (title + "|" + price)
            if key in dedupe_set:
                continue
            dedupe_set.add(key)

            results.append({"title": title, "price": price, "nights": nights, "url": link})
        except Exception as e:
            print("card extraction error:", e)
            continue
    return results

def get_page_signature(driver, limit=10):
    sig_list = []
    try:
        cards = driver.find_elements(By.CSS_SELECTOR, 'div[data-testid="card-container"]')
        for c in cards[:limit]:
            try:
                a = c.find_element(By.CSS_SELECTOR, "a")
                href = (a.get_attribute("href") or "").strip()
                if href:
                    sig_list.append(href)
                    continue
            except:
                pass
            try:
                t = c.find_element(By.CSS_SELECTOR, 'div[data-testid="listing-card-title"]').text.strip()
                sig_list.append("TITLE::" + (t or "")[:120])
            except:
                sig_list.append("TEXT::" + (c.text or "")[:120])
    except:
        try:
            txt = driver.page_source[:2000]
            sig_list.append("SRC::" + str(hash(txt)))
        except:
            pass
    return tuple(sig_list)

# ----------------- main scraping routine (cursor-protected, Next anchor) -----------------
def scrape_airbnb_cursor_protected(start_url, headless=True, proxy=None, out_csv="airbnb_listings.csv", scrolls_per_page=6, user_agent=None):
    driver = setup_driver(headless=headless, proxy=proxy, user_agent=user_agent)
    wait = WebDriverWait(driver, 18)
    collected = []
    dedupe = set()
    try:
        driver.get(start_url)
    except Exception as e:
        print("Failed to load start url:", e)
        driver.quit()
        return collected

    visited_signatures = set()
    visited_cursors = set()
    page_num = 0

    # initial cursor
    initial_cursor = extract_cursor_from_url(driver.current_url)
    if initial_cursor:
        visited_cursors.add(initial_cursor)
        print("Initial cursor detected:", initial_cursor)

    try:
        while True:
            page_num += 1
            print(f"\n=== Page {page_num} === URL: {driver.current_url}")

            try:
                wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, 'div[data-testid="card-container"]')))
            except Exception:
                print("cards not immediately present; continuing.")

            sig_before = get_page_signature(driver, limit=12)
            if sig_before in visited_signatures:
                print("Page signature already seen -> stopping to avoid a loop.")
                break
            visited_signatures.add(sig_before)

            prior_count = len(dedupe)
            prior_url = driver.current_url
            prior_cursor = extract_cursor_from_url(prior_url)
            if prior_cursor:
                print("Current cursor:", prior_cursor)

            # scroll and extract
            scroll_page_to_load(driver, scrolls=scrolls_per_page, base_pause=1.5)
            time.sleep(1 + random.uniform(0.2, 0.9))

            new_items = extract_cards_from_page(driver, dedupe)
            print(f"New items from page {page_num}: {len(new_items)}")
            collected.extend(new_items)

            # find next anchor using the requested selector a[aria-label="Next"]
            next_el, href, next_cursor = find_next_anchor(driver)
            print("Found next anchor -> href:", href, "cursor:", (next_cursor if next_cursor else "None"))

            if not next_el and not href:
                print("No Next found — stopping pagination.")
                break

            # if we already saw the cursor, stop to prevent revisiting
            if next_cursor and next_cursor in visited_cursors:
                print("Next cursor already visited:", next_cursor, "-> stopping to avoid loop.")
                break

            navigated = False
            # prefer direct navigation via href (safer than click)
            if href:
                try:
                    print("Navigating to Next href...")
                    driver.get(href)
                    deadline = time.time() + 18
                    while time.time() < deadline:
                        time.sleep(0.6)
                        if driver.current_url != prior_url:
                            navigated = True
                            break
                        if len(dedupe) > prior_count:
                            navigated = True
                            break
                        sig_after = get_page_signature(driver, limit=12)
                        if sig_after != sig_before:
                            navigated = True
                            break
                    if not navigated:
                        print("Navigation to href produced no detectable progress; attempting to click anchor if element available.")
                except Exception as e:
                    print("Href navigation failed:", e)

            # fallback to clicking the anchor element (if href didn't navigate)
            if not navigated and next_el:
                try:
                    print("Attempting to click Next anchor element...")
                    try:
                        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", next_el)
                        time.sleep(0.25 + random.uniform(0.0, 0.5))
                    except:
                        pass
                    try:
                        next_el.click()
                    except Exception:
                        driver.execute_script("arguments[0].click();", next_el)
                    deadline = time.time() + 18
                    while time.time() < deadline:
                        time.sleep(0.6)
                        if driver.current_url != prior_url:
                            navigated = True
                            break
                        if len(dedupe) > prior_count:
                            navigated = True
                            break
                        sig_after = get_page_signature(driver, limit=12)
                        if sig_after != sig_before:
                            navigated = True
                            break
                    if not navigated:
                        print("Click did not produce detectable progress.")
                except Exception as e:
                    print("Click Next error:", e)

            if not navigated:
                print("No progress after Next attempt — stopping.")
                break

            # after navigation, compute new cursor and check repeats
            time.sleep(0.6 + random.uniform(0.2, 0.9))
            now_cursor = extract_cursor_from_url(driver.current_url) or next_cursor
            print("Now cursor after nav:", now_cursor)
            if now_cursor and now_cursor in visited_cursors:
                print("After navigation cursor already visited -> stopping to avoid loop.")
                break
            if now_cursor:
                visited_cursors.add(now_cursor)

            time.sleep(1 + random.uniform(0.4, 1.2))

    except KeyboardInterrupt:
        print("Interrupted by user.")
    except Exception as e:
        print("Unexpected error during pagination:", e)
    finally:
        try:
            driver.quit()
        except:
            pass

    # save CSV
    if collected:
        keys = ["title", "price", "nights", "url"]
        try:
            with open(out_csv, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=keys)
                writer.writeheader()
                for r in collected:
                    writer.writerow({k: r.get(k, "") for k in keys})
            print(f"\nSaved {len(collected)} rows to {out_csv}")
        except Exception as e:
            print("Failed to write CSV:", e)
    else:
        print("No items collected.")

    return collected

# ----------------- parsing helpers & aggregation (unchanged) -----------------
def parse_price_to_number(price_str):
    if not price_str or not str(price_str).strip():
        return None
    s = str(price_str)
    m = re.search(r"(\d{1,3}(?:[,\s]\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)", s)
    if not m:
        return None
    num = m.group(0)
    num = num.replace(",", "").replace(" ", "")
    try:
        return float(num)
    except:
        return None

def parse_nights_to_int(nights_str):
    if not nights_str or not str(nights_str).strip():
        return None
    s = str(nights_str)
    m = re.search(r"(\d+)\s*nights?", s, re.IGNORECASE)
    if m:
        try:
            return int(m.group(1))
        except:
            pass
    m2 = re.search(r"(\d+)", s)
    if m2:
        try:
            return int(m2.group(1))
        except:
            pass
    return None

def aggregate_by_city_and_write_average(output_filename="average.csv", pattern="airbnb_*.csv"):
    files = sorted(glob.glob(pattern))
    files = [f for f in files if os.path.basename(f).lower() != output_filename.lower()]
    if not files:
        print("No CSV files found matching pattern", pattern)
        return

    city_data = {}
    for fpath in files:
        basename = os.path.basename(fpath)
        parts = basename.split("_", 2)
        if len(parts) >= 2:
            city_slug = parts[1]
        else:
            city_slug = "unknown"
        city_name = city_slug.replace("-", " ").lower()

        print("Reading:", fpath)
        try:
            with open(fpath, newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    price_raw = row.get("price", "").strip()
                    nights_raw = row.get("nights", "").strip()

                    price_num = parse_price_to_number(price_raw)
                    nights_int = parse_nights_to_int(nights_raw)
                    if nights_int is None or nights_int == 0:
                        nights_int = 1
                    if price_num is None:
                        continue

                    avg_per_night = price_num / nights_int

                    city_data.setdefault(city_name, []).append({
                        "price_num": price_num,
                        "nights": nights_int,
                        "avg_per_night": avg_per_night
                    })
        except Exception as e:
            print("Failed to read", fpath, ":", e)
            continue

    if not city_data:
        print("No valid rows found in CSVs.")
        return

    cities = sorted(city_data.keys())
    metric_price_avg = {}
    metric_taxes_avg = {}
    metric_priceplustaxes = {}
    metric_listing_count = {}

    for c in cities:
        rows = city_data[c]
        avg_list = [r["avg_per_night"] for r in rows if r.get("avg_per_night") is not None]
        price_avg = mean(avg_list) if avg_list else 0.0
        taxes_avg = 0.0
        price_plus = price_avg + taxes_avg
        count = float(len(rows))

        metric_price_avg[c] = price_avg
        metric_taxes_avg[c] = taxes_avg
        metric_priceplustaxes[c] = price_plus
        metric_listing_count[c] = count

    def simple_city_mean(d):
        vals = list(d.values())
        return mean(vals) if vals else 0.0

    overall_price = simple_city_mean(metric_price_avg)
    overall_taxes = simple_city_mean(metric_taxes_avg)
    overall_priceplus = simple_city_mean(metric_priceplustaxes)
    overall_count = simple_city_mean(metric_listing_count)

    header = [""] + cities + ["Overall Average"]
    rows_out = []
    price_row = ["Price_per_night_avg"] + [round(metric_price_avg[c], 12) for c in cities] + [round(overall_price, 12)]
    rows_out.append(price_row)
    taxes_row = ["Taxes_per_night_avg"] + [round(metric_taxes_avg[c], 12) for c in cities] + [round(overall_taxes, 12)]
    rows_out.append(taxes_row)
    ppt_row = ["PricePlusTaxes_per_night_avg"] + [round(metric_priceplustaxes[c], 12) for c in cities] + [round(overall_priceplus, 12)]
    rows_out.append(ppt_row)
    count_row = ["Listing_Count"] + [round(metric_listing_count[c], 1) for c in cities] + [round(overall_count, 1)]
    rows_out.append(count_row)

    try:
        with open(output_filename, "w", newline="", encoding="utf-8") as outfh:
            writer = csv.writer(outfh)
            writer.writerow(header)
            for r in rows_out:
                writer.writerow(r)
        total_rows = sum(len(v) for v in city_data.values())
        print(f"\nWrote {total_rows} rows distributed across {len(cities)} cities to {output_filename}")
    except Exception as e:
        print("Failed to write", output_filename, ":", e)

# ----------------- CLI helpers & main (unchanged user flow) -----------------
def prompt_integer(prompt_text, default=0):
    while True:
        raw = input(f"{prompt_text} (default {default}): ").strip()
        if raw == "":
            return default
        try:
            val = int(raw)
            if val < 0:
                print("Enter a non-negative integer.")
                continue
            return val
        except:
            print("Please enter a valid integer.")

def prompt_date(prompt_text):
    while True:
        raw = input(f"{prompt_text} (YYYY-MM-DD): ").strip()
        try:
            d = datetime.strptime(raw, "%Y-%m-%d").date()
            return d
        except Exception:
            print("Invalid date format. Use YYYY-MM-DD.")

def main():
    print("Airbnb listing scraper (cards only) — cursor-protected pagination (uses a[aria-label=\"Next\"]).")
    print("This version tracks visited pagination cursor tokens and page signatures to avoid loops.\n")

    while True:
        country = input("Country: ").strip() or "United States"
        city = input("City (e.g. New York State or Lahore): ").strip() or "New-York-State"

        checkin = prompt_date("Check-in date")
        checkout = prompt_date("Check-out date")

        if checkout <= checkin:
            print("Check-out must be after check-in. Try again.")
            continue

        nights = (checkout - checkin).days

        adults = prompt_integer("Number of adults (age 13+)", default=2)
        children = prompt_integer("Number of children (age 2-12)", default=0)
        infants = prompt_integer("Number of infants (age <2)", default=0)

        start_url = build_search_url(country=country, city=city, adults=adults, children=children, infants=infants, checkin=checkin.isoformat(), checkout=checkout.isoformat(), nights=nights)

        print("\nConstructed search URL:\n", start_url)
        print(f"Price filter nights computed from dates: {nights}")

        proxy = input("Proxy (host:port) [leave empty to not use proxy]: ").strip() or None
        safe_city = slugify_for_airbnb(city)
        out_csv = f"airbnb_{safe_city}_{checkin.isoformat()}_{checkout.isoformat()}.csv"

        headless_input = input("Run headless? (yes/no) [default no]: ").strip().lower()
        headless = headless_input in ("yes", "y")  # user chooses yes to run headless

        user_agent = None
        print("\nStarting scraper. Browser will open (unless headless). Pagination will continue until no Next is found or a repeat is detected.\n")

        results = scrape_airbnb_cursor_protected(start_url, headless=headless, proxy=proxy, out_csv=out_csv, scrolls_per_page=6, user_agent=user_agent)

        print("Done. Collected:", len(results), "listings. Output file:", out_csv)

        while True:
            another = input("\nDo you want to search another city? (yes/no): ").strip().lower()
            if another in ("yes", "y", "no", "n"):
                break
            print("Please answer 'yes' or 'no'.")

        if another in ("yes", "y"):
            print("\nPreparing to run another search...\n")
            continue
        else:
            print("\nAggregating by city and writing average CSV...")
            aggregate_by_city_and_write_average(output_filename="average.csv", pattern="airbnb_*.csv")
            print("All done — exiting.")
            break

if __name__ == "__main__":
    main()
