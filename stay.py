#!/usr/bin/env python3
"""
stayz_scraper_with_scroll_and_pagination.py

This is your original Stayz scraper with two non-invasive enhancements:
1. Smooth incremental scrolling of the results container (`div.scrollable-result-section`) –
   triggers lazy-loading of listings inside the results pane.
2. Pagination support: detects and clicks the "Next page" button (`button[data-stid="next-button"]`)
   and scrapes through pages until the button is disabled/missing or `max_pages` is reached.

Everything else (parsing, CSV format, CLI prompts) is preserved so it plugs into your workflow.

Usage remains the same. If you want different scroll speed or page limits, adjust
`scroll_pause`, `scroll_step`, `max_scrolls`, and `max_pages` when calling `scrape_stayz()`.

"""

import csv
import os
import re
import time
from datetime import datetime
from urllib.parse import quote
from statistics import mean
from pathlib import Path
import glob

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.common.exceptions import (
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# webdriver-manager to auto-install chromedriver
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.options import Options


# ---------- Helper functions ----------

def build_search_url(destination: str, start_date: str, end_date: str, adults: int) -> str:
    encoded_dest = quote(destination, safe='')
    params = (
        f"destination={encoded_dest}"
        f"&d1={start_date}&startDate={start_date}"
        f"&d2={end_date}&endDate={end_date}"
        f"&adults={adults}"
    )
    return f"https://www.stayz.com.au/search?{params}"


def sanitize_filename_component(s: str) -> str:
    s = s.strip().replace(' ', '-')
    s = re.sub(r'[^\w\-]', '', s)
    return s


def parse_price_text(price_text: str):
    if not price_text:
        return (None, None)
    m = re.search(r'([^\d\s]*?)\s*([\d,]+(?:\.\d+)?)', price_text)
    if not m:
        m2 = re.search(r'([\d,]+(?:\.\d+)?)', price_text)
        if not m2:
            return (None, None)
        currency = ''
        value = float(m2.group(1).replace(',', ''))
        return (currency, value)
    currency = m.group(1).strip()
    value = float(m.group(2).replace(',', ''))
    return (currency, value)


def write_csv(filename: str, rows: list):
    headers = ['website', 'destination', 'start_date', 'end_date', 'adults',
               'property_name', 'price_per_night', 'nights', 'currency']
    with open(filename, mode='w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for r in rows:
            writer.writerow(r)


def compute_nights(start_date: str, end_date: str) -> int:
    d1 = datetime.strptime(start_date, "%Y-%m-%d")
    d2 = datetime.strptime(end_date, "%Y-%m-%d")
    delta = (d2 - d1).days
    return max(delta, 0)


# ---------- Scrolling & pagination helpers ----------

def slow_scroll_results_container(driver, scroll_pause: float = 0.8, step: int = 600, max_scrolls: int = 40):
    """
    Try to scroll the results container (`div.scrollable-result-section`) slowly.
    If that element cannot be found, fall back to window scrolling.
    """
    try:
        scroller = driver.find_element(By.CSS_SELECTOR, 'div.scrollable-result-section')
    except Exception:
        scroller = None

    if scroller:
        try:
            last_pos = driver.execute_script("return arguments[0].scrollTop;", scroller)
        except Exception:
            last_pos = None

        scrolls = 0
        while scrolls < max_scrolls:
            try:
                driver.execute_script("arguments[0].scrollTop = arguments[0].scrollTop + arguments[1];", scroller, step)
            except Exception:
                break
            time.sleep(scroll_pause)
            try:
                new_pos = driver.execute_script("return arguments[0].scrollTop;", scroller)
            except Exception:
                new_pos = None
            if last_pos is not None and new_pos is not None and new_pos == last_pos:
                # small nudge then stop
                try:
                    driver.execute_script("arguments[0].scrollTop = arguments[0].scrollTop + 100;", scroller)
                except Exception:
                    pass
                time.sleep(scroll_pause / 2)
                break
            last_pos = new_pos
            scrolls += 1
        time.sleep(1.0)
        return

    # fallback to window scroll
    last_height = driver.execute_script("return document.body.scrollHeight")
    scrolls = 0
    while scrolls < max_scrolls:
        driver.execute_script("window.scrollBy(0, arguments[0]);", step)
        time.sleep(scroll_pause)
        new_height = driver.execute_script("return document.body.scrollHeight")
        if new_height and new_height > last_height:
            last_height = new_height
            scrolls += 1
            continue
        else:
            driver.execute_script("window.scrollBy(0, 100);")
            time.sleep(scroll_pause / 2)
            break
    time.sleep(1.0)


# ---------- Main scraping function (with pagination) ----------

def scrape_stayz(destination, start_date, end_date, adults, headless=True, max_listings=200, scroll_pause=0.8, scroll_step=600, max_scrolls=40, max_pages=20):
    url = build_search_url(destination, start_date, end_date, adults)
    print(f"Built URL:\n{url}\n")

    chrome_opts = Options()
    if headless:
        chrome_opts.add_argument("--headless=new")
    chrome_opts.add_argument("--no-sandbox")
    chrome_opts.add_argument("--disable-dev-shm-usage")
    chrome_opts.add_argument("--window-size=1920,1200")

    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=chrome_opts)

    wait = WebDriverWait(driver, 20)
    all_listings = []
    nights = compute_nights(start_date, end_date)

    try:
        driver.get(url)
        time.sleep(2)

        page = 0
        total_collected = 0
        while page < max_pages and total_collected < max_listings:
            page += 1
            print(f"Scraping page {page}...")

            # wait for at least one name element to appear
            try:
                # selector similar to your VRBO one — robust partial match
                wait.until(EC.presence_of_element_located((By.XPATH, "//h3[contains(@class,'uitk-heading') or contains(@class,'underline-title-on-hover') or contains(@class,'overflow-wrap')]") ))
            except TimeoutException:
                print(f"Timed out waiting for listings on page {page}.")

            # slow scroll to trigger lazy-load within the results container
            slow_scroll_results_container(driver, scroll_pause=scroll_pause, step=scroll_step, max_scrolls=max_scrolls)

            # collect name elements and price candidates
            name_elems = driver.find_elements(By.XPATH, "//h3[contains(@class,'uitk-heading') or contains(@class,'underline-title-on-hover') or contains(@class,'overflow-wrap')]")
            price_candidates = driver.find_elements(By.XPATH, "//div[contains(@class,'uitk-text') and (contains(.,'per night') or contains(.,'for'))]")

            print(f"Found {len(name_elems)} name elements and {len(price_candidates)} price candidates on page {page}.")

            # Attempt best-effort matching by index: pairs name[i] with price_candidates[i]
            max_len = max(len(name_elems), len(price_candidates))
            for i in range(max_len):
                if total_collected >= max_listings:
                    break
                try:
                    name_text = name_elems[i].text.strip() if i < len(name_elems) else ''
                except StaleElementReferenceException:
                    continue
                try:
                    price_text = price_candidates[i].text.strip() if i < len(price_candidates) else ''
                except StaleElementReferenceException:
                    price_text = ''

                if not name_text:
                    continue

                currency, value = parse_price_text(price_text or '')
                price_str = f"{value:.2f}" if value is not None else ''

                all_listings.append((
                    "stayz",
                    destination,
                    start_date,
                    end_date,
                    adults,
                    name_text,
                    price_str,
                    nights,
                    currency or ''
                ))
                total_collected += 1

            # Try to find next button
            try:
                next_btn = driver.find_element(By.CSS_SELECTOR, 'button[data-stid="next-button"]')
            except Exception:
                print("No next button found — assuming last page.")
                break

            # check if next is disabled
            try:
                disabled_attr = next_btn.get_attribute('disabled')
                aria_disabled = next_btn.get_attribute('aria-disabled')
                classes = next_btn.get_attribute('class') or ''
                if disabled_attr or (aria_disabled and aria_disabled.lower() == 'true') or 'disabled' in classes:
                    print("Next button disabled — reached last page.")
                    break
            except Exception:
                pass

            # keep a sentinel to detect page change
            prev_first = None
            try:
                if name_elems:
                    prev_first = name_elems[0].text.strip()
            except Exception:
                prev_first = None

            # click next (use JS click)
            try:
                driver.execute_script("arguments[0].click();", next_btn)
            except Exception:
                try:
                    next_btn.click()
                except Exception:
                    print("Failed to click next button — stopping pagination.")
                    break

            # wait for the new page to load by detecting first listing change
            try:
                def first_listing_changed(drv):
                    els = drv.find_elements(By.XPATH, "//h3[contains(@class,'uitk-heading') or contains(@class,'underline-title-on-hover') or contains(@class,'overflow-wrap')]")
                    if not els:
                        return False
                    cur = els[0].text.strip()
                    return prev_first is None or cur != prev_first

                wait.until(first_listing_changed)
            except Exception:
                time.sleep(2)

            # small buffer before next loop
            time.sleep(0.5)

        driver.quit()
        print(f"Scraped {len(all_listings)} listings total.")
        return all_listings

    except Exception as e:
        driver.quit()
        raise


# ---------- Average calculation across CSV files ----------
def compute_averages_and_save():
    files = glob.glob("stayz_*.csv")
    if not files:
        print("No stayz_*.csv files found in current directory to compute averages.")
        return

    dest_values = {}
    for f in files:
        fname = os.path.basename(f)
        if not fname.startswith("stayz_"):
            continue
        core = fname[len("stayz_"):]
        parts = core.rsplit("_", 2)
        if len(parts) < 3:
            destination_key = parts[0].replace('.csv', '')
        else:
            destination_key = parts[0]
        with open(f, newline='', encoding='utf-8') as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                price_str = row.get('price_per_night', '') or ''
                try:
                    val = float(price_str)
                except Exception:
                    m = re.search(r'([\d,]+(?:\.\d+)?)', price_str)
                    if m:
                        val = float(m.group(1).replace(',', ''))
                    else:
                        continue
                dest_values.setdefault(destination_key, []).append(val)

    averages = []
    for dest, vals in dest_values.items():
        if not vals:
            continue
        avg = mean(vals)
        averages.append((dest, f"AU$ {round(avg)}"))

    avg_file = "average.csv"
    with open(avg_file, mode='w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(["Destination", "Average per night"])
        for row in averages:
            writer.writerow(row)

    print(f"Wrote averages to {avg_file}.")
    for r in averages:
        print(r)


# ---------- Main loop ----------

def main():
    print("Stayz scraper — terminal-based (with scroll + pagination).")
    while True:
        destination = input("Destination (e.g. 'Orlando (and vicinity), Florida, United States of America'): ").strip()
        start_date = input("Start date (YYYY-MM-DD): ").strip()
        end_date = input("End date (YYYY-MM-DD): ").strip()
        adults = input("Adults (number): ").strip()
        try:
            adults = int(adults)
        except:
            adults = 2

        try:
            listings = scrape_stayz(destination, start_date, end_date, adults, headless=False)
        except Exception as e:
            print("Error during scraping:", e)
            listings = []

        dest_sanit = sanitize_filename_component(destination)
        file_name = f"stayz_{dest_sanit}_{start_date}_{end_date}.csv"
        write_csv(file_name, listings)
        print(f"Saved results to {file_name}")

        again = input("Run another search? (yes/no): ").strip().lower()
        if again in ('y', 'yes'):
            continue
        else:
            print("Computing averages across all stayz_*.csv files in current directory...")
            compute_averages_and_save()
            print("Task finished. Exiting.")
            break


if __name__ == "__main__":
    main()
