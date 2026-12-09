# 🎟️ CinePulse Movie Bot

An asynchronous Telegram bot that monitors **BookMyShow** and **District** every 45 seconds and sends instant notifications the moment movie tickets or new theater showtimes go live—often 15–45 minutes before official app push alerts arrive.

![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-Stealth-2EAD33?logo=playwright&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-Bot_API-26A5E4?logo=telegram&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-Async-003B57?logo=sqlite&logoColor=white)

---

## ✨ Key Features

- **⚡ 45-Second Real-Time Polling:** Continuously checks live showtime pages on BookMyShow and District using `APScheduler` and headless Chromium.
- **🏙️ Smart City Catalog & Inline Search:** Browse upcoming and now-showing movies via `/upcoming` or search movies inline from any chat using `@CinePulse_Movie_Bot`—no manual link hunting required.
- **🔗 Direct Link Tracking:** Paste any BookMyShow or District movie/buytickets URL to set up instant alerts for specific dates and theaters.
- **🎯 Zero-Spam Variant Deduplication:** Tracks notified `(theater, showtime, format)` combinations in SQLite (`cinepulse.db`). If you track *All Theaters*, you get pinged immediately when the first theater opens, and again only when new theaters or extra show slots (e.g., IMAX/3D/late-night shows) open later.
- **🛡️ Stealth & Resource Optimization:** Uses `playwright-stealth` to mask headless browser fingerprints and blocks heavy assets (images, fonts, stylesheets) for fast, low-RAM execution.
- **📊 Full Alert Management:** View active subscriptions with `/mylist`, remove alerts with `/cancel`, and inspect scraper/notification metrics with `/stats`.

---

## 🏗️ System Architecture

![CinePulse System Architecture](architecture.png)

### How It Works (Step-by-Step)
1. **User (Telegram):** Sends commands (`/upcoming`, `/mylist`), searches inline (`@CinePulse_Movie_Bot`), or pastes a direct BookMyShow/District link.
2. **Telegram Bot Core (`app/bot/handlers.py`):** Validates the movie link/date and registers the request.
3. **SQLite Database (`cinepulse.db`):** Saves active requests in `active_alerts` and tracks already-sent alerts in `notified_variants` to prevent spam.
4. **Scheduler (`APScheduler`):** Runs every 45 seconds, deduplicating identical movie/date checks across all users.
5. **Playwright Scrapers (`bms.py` & `district.py`):** Opens headless Chromium with `playwright-stealth` (blocking heavy images/CSS) to check live showtimes.
6. **Alert Check & Instant Ping:** If new theaters or showtimes open up, it logs them in SQLite and sends an instant booking ping on Telegram.

---

## 🛠️ Tech Stack

| Layer | Technology | Role |
| :--- | :--- | :--- |
| **Core Runtime** | Python 3.11+, `asyncio` | Non-blocking concurrent bot handling and background scraping |
| **Bot Interface** | `python-telegram-bot` | Commands, inline queries, multi-step conversation flows |
| **Browser Automation** | `playwright`, `playwright-stealth` | Headless Chromium rendering for JS-heavy booking pages with anti-bot evasion |
| **Scheduler** | `APScheduler` | Lightweight in-process 45-second background polling loop |
| **Database** | SQLite (`aiosqlite`) | Serverless local persistence for subscriptions and notified variant history |

---

## 📂 Project Structure

```text
CinePulse-Movie-Bot/
├── main.py                     # Entry point: initializes DB, pre-warms city catalogs, starts bot & scheduler
├── start_bot.vbs               # Silent background launcher script for Windows
├── architecture.png            # System architecture diagram
├── requirements.txt            # Python dependencies
├── .env.example                # Environment variable template
├── .gitignore                  # Excludes .env, .venv, SQLite DB, and logs
└── app/
    ├── config.py               # Loads BOT_TOKEN, polling interval, and DB paths
    ├── bot/
    │   └── handlers.py         # Telegram commands (/upcoming, /mylist, /cancel, /stats) & inline search
    ├── database/
    │   └── db.py               # SQLite schema creation and async CRUD operations
    ├── scheduler/
    │   └── worker.py           # 45s polling worker, URL deduplication, and notification dispatcher
    └── scrapers/
        ├── base.py             # Shared Playwright browser context & asset-blocking utilities
        ├── factory.py          # Routes URLs to the appropriate platform scraper
        ├── catalog.py          # Fetches and caches city-wise movie listings
        ├── bms.py              # BookMyShow showtime and theater scraper
        └── district.py         # District showtime and theater scraper
```

---

## 🚀 Local Setup & Installation

### 1. Clone the Repository
```bash
git clone https://github.com/kiran-kaduluri/CinePulse-Movie-Bot.git
cd CinePulse-Movie-Bot
```

### 2. Create a Virtual Environment & Install Dependencies
```bash
python -m venv .venv

# Windows (PowerShell)
.venv\Scripts\Activate.ps1

# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
playwright install chromium
```

### 3. Configure Environment Variables
Copy `.env.example` to `.env` and add your Telegram Bot Token (from [@BotFather](https://t.me/BotFather)):
```bash
cp .env.example .env
```
```env
BOT_TOKEN=your_telegram_bot_token_here
CHECK_INTERVAL_SECONDS=45
DB_PATH=cinepulse.db
```

### 4. Run the Bot
```bash
python main.py
```

### Optional: Silent Background Execution on Windows
To run the bot silently on Windows login without a visible console window, configure **Windows Task Scheduler** to launch `.venv\Scripts\pythonw.exe` with `main.py` as the argument (or run `start_bot.vbs`).

---

## 🧠 Engineering Design Note: Local Residential Execution vs. Cloud

CinePulse is intentionally designed to run as a lightweight background service on a local machine rather than free-tier cloud containers:
1. **Avoiding Datacenter IP Blocks:** Ticketing platforms use Cloudflare/Akamai WAF rules that block known cloud ASN IP ranges (AWS, Render, Railway) with HTTP `403` challenges. Running over a residential ISP connection avoids datacenter IP flags.
2. **Zero-Cost Headless Browser Footprint:** Headless Chromium instances consume ~500–800 MB RAM per check, causing `OOMKilled` crashes on 512 MB free cloud tiers. Local execution eliminates recurring VPS and residential proxy costs.

---

## 🤖 Bot Commands

| Command | Description |
| :--- | :--- |
| `/start` | Welcome message and quick-start guide |
| `/upcoming` | Browse upcoming & now-showing movies by city and set alerts |
| `/mylist` | View all active movie ticket alerts |
| `/cancel` | Cancel an active alert |
| `/stats` | View total active alerts, checks run, and notifications dispatched |
| `@CinePulse_Movie_Bot <movie>` | Inline search for movies directly inside any Telegram chat |