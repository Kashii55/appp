# booking_scraper_interactive.py
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.options import Options
import time
import pandas as pd
import re
import os
import sys
from urllib.parse import quote_plus


def sanitize_filename(s: str) -> str:
    s = re.sub(r'\s+', '_', s.strip())
    s = re.sub(r'[^A-Za-z0-9_\-\.]', '_', s)
    return s

def parse_number(text: str):
    """Extract first numeric value like '223,632' or '1234.56' -> float (or None)."""
    if not text or not isinstance(text, str):
        return None
    m = re.search(r'(\d{1,3}(?:[,\d]*)(?:\.\d+)?)', text.replace('\xa0',' '))
    if not m:
        m = re.search(r'(\d+(?:\.\d+)?)', text)
    if not m:
        return None
    num = m.group(1).replace(',', '')
    try:
        return float(num)
    except:
        return None

def parse_nights(text: str):
    """Extract number of nights from text like '2 nights, 2 adults' or '1 night'."""
    if not text or not isinstance(text, str):
        return 1
    m = re.search(r'(\d+)\s*night', text, flags=re.IGNORECASE)
    if m:
        try:
            return int(m.group(1))
        except:
            return 1
    # fallback: first integer found
    m2 = re.search(r'(\d+)', text)
    if m2:
        try:
            return int(m2.group(1))
        except:
            return 1
    return 1

def scrape_booking(country, location, checkin, checkout, guests=2, rooms=1, delay=4, driver=None):
    """Scrape Booking.com for the given params. Returns a pandas DataFrame."""
    internal_driver = False
    if driver is None:
        opts = Options()
        # opts.add_argument("--headless=new")  # uncomment if you want headless
        driver = webdriver.Chrome(options=opts)
        internal_driver = True


    encoded_ss = quote_plus(f"{location}, {country}")
    lang = "en-us"         # keep as in your example; change if needed
    sb = 1                 # booking param present in your example URL
    src_elem = "sb"
    src = "searchresults"
    group_children = 0 
    # Build search URL
    url = (
        f"https://www.booking.com/searchresults.html?"
        f"ss={encoded_ss}"
        f"&lang={lang}"
        f"&sb={sb}"
        f"&src_elem={src_elem}"
        f"&src={src}"
        f"&checkin={checkin}"
        f"&checkout={checkout}"
        f"&group_adults={guests}"
        f"&group_children={group_children}"
        f"&no_rooms={rooms}"
    )

    print(f"Opening: {url}")
    driver.get(url)
    time.sleep(delay)

    hotels, prices, nights, urls, taxes = [], [], [], [], []

    # Scroll until no new results found (with an internal safety cap)
    prev_count = 0
    same_count_rounds = 0
    safety_cap = 2000  # internal cap to avoid infinite loops
    attempts = 0
    while True:
        attempts += 1
        driver.find_element(By.TAG_NAME, "body").send_keys(Keys.END)
        time.sleep(delay)

        # Try clicking "Load more results" button if present
        try:
            more_btn = driver.find_element(By.CSS_SELECTOR, "div.c3bdfd4ac2.a084498e74 button[type='button']")
            driver.execute_script("arguments[0].click();", more_btn)
            print("Clicked: Load more results")
            time.sleep(delay)
        except Exception:
            pass

        listings = driver.find_elements(By.CSS_SELECTOR, "div[data-testid='property-card']")
        curr_count = len(listings)
        # debug print
        print(f"[scroll] attempt {attempts}: found {curr_count} listings")

        if curr_count == prev_count:
            same_count_rounds += 1
        else:
            same_count_rounds = 0
        prev_count = curr_count

        # stop when listings count stable for 3 consecutive scrolls or safety cap reached
        if same_count_rounds >= 3:
            print("No new listings after several scrolls — stopping scroll.")
            break
        if attempts >= safety_cap:
            print("Reached safety cap for scrolling — stopping.")
            break

    # Final collection of listing cards
    listings = driver.find_elements(By.CSS_SELECTOR, "div[data-testid='property-card']")
    print(f"Total listings collected: {len(listings)}")

    for i, card in enumerate(listings, start=1):
        # Hotel name
        try:
            name = card.find_element(By.CSS_SELECTOR, "div[data-testid='title']").text
        except:
            name = None

        # Hotel URL
        try:
            url = card.find_element(By.CSS_SELECTOR, "h3.a97d37cded a").get_attribute("href")
        except:
            url = None

        # Price (main)
        try:
            price_text = card.find_element(By.CSS_SELECTOR, "span[data-testid='price-and-discounted-price']").text
        except:
            price_text = None

        # Nights block
        try:
            nights_count_text = card.find_element(By.CSS_SELECTOR, "div[data-testid='price-for-x-nights']").text
        except:
            nights_count_text = None

        # Taxes & charges
        try:
            tax_text = card.find_element(By.CSS_SELECTOR, "div[data-testid='taxes-and-charges']").text
        except:
            tax_text = None

        hotels.append(name)
        urls.append(url)
        prices.append(price_text)
        nights.append(nights_count_text)
        taxes.append(tax_text)

    if internal_driver:
        driver.quit()

    df = pd.DataFrame({
        "Hotel Name": hotels,
        "URL": urls,
        "Price": prices,
        "Nights": nights,
        "Taxes": taxes,
    })

    return df

def post_process_and_save(df: pd.DataFrame, country: str, location: str, checkin: str, output_dir="outputs"):
    """Parse prices/nights, compute per-night values, save CSV. Returns df (with computed columns)."""
    os.makedirs(output_dir, exist_ok=True)
    df = df.copy()
    df['Country'] = country
    df['Location'] = location
    df['Checkin'] = checkin

    # Parse numeric values
    df['Price_Num'] = df['Price'].apply(parse_number)
    df['Taxes_Num'] = df['Taxes'].apply(parse_number)
    df['Nights_Num'] = df['Nights'].apply(parse_nights)

    # fallback for missing nights
    df['Nights_Num'] = df['Nights_Num'].fillna(1).replace(0, 1)

    # Compute per-night values
    df['Price_per_night'] = df.apply(lambda r: (r['Price_Num'] / r['Nights_Num']) if pd.notnull(r['Price_Num']) else None, axis=1)
    df['Taxes_per_night'] = df.apply(lambda r: (r['Taxes_Num'] / r['Nights_Num']) if pd.notnull(r['Taxes_Num']) else 0.0, axis=1)
    df['PricePlusTaxes_per_night'] = df.apply(
        lambda r: (( (r['Price_Num'] or 0.0) + (r['Taxes_Num'] or 0.0) ) / r['Nights_Num']) if r['Nights_Num'] else None, axis=1
    )

    fname = f"booking_{sanitize_filename(country)}_{sanitize_filename(location)}_{sanitize_filename(checkin)}.csv"
    path = os.path.join(output_dir, fname)
    df.to_csv(path, index=False)
    print(f"Saved {len(df)} rows to {path}")
    return df, path

def create_averages(all_dfs: list, output_dir="outputs"):
    """Create merged listings and average summary CSV (average.csv)."""
    os.makedirs(output_dir, exist_ok=True)
    merged = pd.concat(all_dfs, ignore_index=True, sort=False)
    merged_path = os.path.join(output_dir, "merged_listings.csv")
    merged.to_csv(merged_path, index=False)
    print(f"Saved merged listings to {merged_path}")

    # Group by Location to compute averages
    grp = merged.groupby('Location', dropna=False)
    summary = pd.DataFrame({
        'Price_per_night_avg': grp['Price_per_night'].mean(),
        'Taxes_per_night_avg': grp['Taxes_per_night'].mean(),
        'PricePlusTaxes_per_night_avg': grp['PricePlusTaxes_per_night'].mean(),
        'Listing_Count': grp.size()
    })

    # Reformat summary: each column becomes a Location (user wanted columns for each city)
    summary_t = summary.T
    # compute overall averages
    overall = pd.DataFrame(summary_t.mean(axis=1), columns=['Overall Average'])
    # concat overall column
    avg_table = pd.concat([summary_t, overall], axis=1)

    avg_path = os.path.join(output_dir, "average.csv")
    avg_table.to_csv(avg_path)
    print(f"Saved averaged summary to {avg_path}")

    # Extra stats: average number of listings per file (i.e., mean listing count across locations)
    avg_listing_count = summary['Listing_Count'].mean()
    print(f"Average listings per file (across locations): {avg_listing_count:.2f}")

    return merged_path, avg_path, avg_table

def interactive_run():
    print("=== Booking.com interactive scraper ===")
    all_dfs = []
    saved_files = []
    # Optionally create a single Selenium driver to reuse across searches (faster)
    opts = Options()
    # opts.add_argument("--headless=new")  # uncomment for headless mode
    driver = webdriver.Chrome(options=opts)

    try:
        while True:
            print("\nEnter search parameters:")
            country = input("Country (e.g., United States): ").strip() or "United States"
            location = input("Location / City / Region (e.g., California): ").strip() or "California"
            checkin = input("Check-in date (YYYY-MM-DD) (e.g., 2025-09-01): ").strip() or "2025-09-01"
            checkout = input("Check-out date (YYYY-MM-DD) (e.g., 2025-09-03): ").strip() or "2025-09-03"
            guests_input = input("Number of guests (default 2): ").strip()
            try:
                guests = int(guests_input) if guests_input else 2
            except:
                guests = 2
            rooms_input = input("Number of Rooms: ").strip()
            try: 
                rooms = int(rooms_input) if rooms_input else 1
            except:
                rooms = 1
                
            print("\nStarting scraper for:", location, country, checkin, checkout, f"guests={guests}", f"rooms={rooms}")
            df = scrape_booking(country=country, location=location, checkin=checkin, checkout=checkout, guests=guests, rooms=rooms, delay=6, driver=driver)

            processed_df, path = post_process_and_save(df, country, location, checkin)
            all_dfs.append(processed_df)
            saved_files.append(path)

            cont = input("\nDo another search? (y/n) ").strip().lower()
            if cont not in ('y', 'yes'):
                break

        if not all_dfs:
            print("No searches performed. Exiting.")
            return

        merged_path, avg_path, avg_table = create_averages(all_dfs)
        print("\nSummary (average per-night values by city):")
        print(avg_table)
        print(f"\nFiles saved:\n - " + "\n - ".join(saved_files))
        print(f"\nMerged listings: {merged_path}\nAverages summary: {avg_path}")
    finally:
        try:
            driver.quit()
        except:
            pass

if __name__ == "__main__":
    interactive_run()
