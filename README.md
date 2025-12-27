🏖️ Vacation Rental Price Comparison Scraper

A Flask + Selenium web application that scrapes average nightly prices from multiple vacation rental platforms in parallel, with pagination and live progress tracking.

Platforms scraped (5):

Airbnb

Booking.com

VRBO

Stayz

HomeToGo

🚀 Features

🔍 Search by location, dates, and guests

⚙️ Multi-threaded scraping (all platforms run in parallel)

📊 Calculates average price per night

📄 Handles pagination & lazy loading

🧵 Thread-safe result storage

📈 Live progress bar & status updates

❌ Error reporting per platform

🌐 Single-file Flask app (easy deployment)

🛠 Tech Stack

Python 3.9+

Flask + Flask-CORS

Selenium (ChromeDriver)

HTML / CSS / Vanilla JS

Threading

📦 Requirements

Install dependencies:

pip install flask flask-cors selenium

ChromeDriver (Important)

This version does NOT use webdriver-manager.

You must:

Download ChromeDriver
👉 https://chromedriver.chromium.org/downloads

Either:

Place chromedriver.exe in the project folder

OR add it to your system PATH
▶️ Run the App
python app.py

Then open:
http://127.0.0.1:5000

🧠 How It Works

User submits search (location, dates, guests)

Flask spawns 5 threads (one per platform)

Selenium scrapes listings + paginated results

Prices are normalized to per-night

Results + errors stream back via polling API

UI updates progress bar in real-time

🔌 API Endpoints
Start Search

POST /api/search

{
  "location": "Miami, Florida",
  "guests": 2,
  "checkin": "2025-01-10",
  "checkout": "2025-01-15"
}

Get Results

GET /api/results/<search_id>

Returns progress, status, results, and errors.

⚠️ Notes & Limitations

Websites change DOM frequently → selectors may break

Headless mode is configurable (headless=False by default)

Heavy scraping may trigger anti-bot protections

For production: add proxies + rate limiting