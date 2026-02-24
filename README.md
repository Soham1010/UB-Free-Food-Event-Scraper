# 🍕 UB Free Food Finder

Automatically finds free food events at the University at Buffalo, filters for North Campus, and adds them to your calendar — on **iPhone, Android, or Mac**.

![Events](https://img.shields.io/badge/events-free_food-ff6b6b)
![Platform](https://img.shields.io/badge/platform-iOS_%7C_Android_%7C_macOS-blue)
![Python](https://img.shields.io/badge/python-3.9+-green)

---

## ✨ Features

- 🔍 **Scrapes** free food events from [UB's CampusLabs Engage](http://buffalo.campuslabs.com/engage/events?perks=FreeFood)
- 🏫 **Filters** for North Campus locations (Student Union, Capen, Norton, etc.)
- 📱 **Mobile Web App** — open on your phone, tap to select events, add to calendar
- 🍎 **iPhone/Apple Calendar** — downloads `.ics` file (auto-imports on iOS)
- 📱 **Google Calendar** — opens pre-filled Google Calendar links (works on Android)
- 🖥️ **CLI mode** — runs from terminal and adds directly to Apple Calendar via AppleScript
- 🔔 **30-min reminders** on every event
- ⭐ **Smart ranking** — scores events by urgency, food relevance, and location clarity

---

## 🚀 Quick Start

### 1. Install dependencies

```bash
pip3 install -r requirements.txt
```

### 2. Choose your mode

#### 📱 Mobile Web App (iPhone + Android)

```bash
python3 app.py
```

Then open the URL shown in terminal on your phone (same WiFi):

```
📱  http://<your-ip>:5050
```

- Tap events to select them
- Hit **🍎 iPhone / Apple** or **📱 Google Calendar**
- All selected events get added to your calendar

#### 🖥️ CLI Mode (Mac — auto-adds to Apple Calendar)

```bash
python3 ub_free_food_scraper.py
```

- Scrapes events, picks the best North Campus one
- Adds it directly to your Apple Calendar (Home) via AppleScript
- Saves a backup `.ics` file to `output/`

---

## 📁 Project Structure

```
Web-Scraper/
├── app.py                    # 📱 Mobile web app (Flask server)
├── ub_free_food_scraper.py   # 🖥️  CLI scraper + Apple Calendar
├── requirements.txt          # Python dependencies
├── output/                   # Generated .ics files
│   └── ub_free_food_event.ics
└── README.md
```

---

## 📋 How It Works

```
1. Selenium opens headless Chrome
2. Navigates to UB's free food events page
3. Scrapes event cards (name, date, location, org)
4. Visits each event's detail page for extra info
5. Identifies North Campus events via keyword matching
6. Scores & ranks events (urgency, food keywords, specificity)
7. Presents events for selection (web) or auto-picks best (CLI)
8. Generates .ics file / Google Calendar URL
9. Adds to your calendar!
```

---

## 🏫 North Campus Detection

Events are classified as North Campus if their location contains keywords like:

> Student Union, SU, Capen, Clemens, Baldy, Knox, Norton, NSC, Park Hall,
> Ellicott, Governors, Alumni Arena, Center for the Arts, The Courthouse, etc.

South Campus keywords (Main Street, Jacobs School of Medicine, etc.) are excluded.

---

## ⚙️ Configuration

Key constants in both scripts:

| Constant | Description |
|----------|-------------|
| `EVENTS_URL` | UB CampusLabs free food events page |
| `NORTH_CAMPUS_KEYWORDS` | Location keywords for North Campus |
| `SOUTH_CAMPUS_KEYWORDS` | Location keywords to exclude |
| `CACHE_DURATION` | How long web app caches events (30 min) |

---

## 📱 Mobile App Features

| Feature | Description |
|---------|-------------|
| ☐ Select All | Toggle all visible events |
| 🏫 North Campus | Filter to show only North Campus events |
| Multi-select | Tap any number of events |
| 🍎 iPhone / Apple | Downloads `.ics` with all selected events |
| 📱 Google Calendar | Opens Google Calendar for each event |
| 🔄 Refresh | Re-scrape latest events from UB |
| 🔗 View on UBLinked | Link to original event page |

---

## 🔧 Requirements

- **Python 3.9+**
- **Google Chrome** (for Selenium headless scraping)
- Same WiFi network (to access web app from phone)

### Python packages

```
selenium >= 4.15.0
webdriver-manager >= 4.0.0
icalendar >= 5.0.0
python-dateutil >= 2.8.0
flask >= 3.0.0
```

---

## 💡 Tips

- **Schedule it daily** with a cron job:
  ```bash
  crontab -e
  # Run every day at 8 AM
  0 8 * * * cd /path/to/Web-Scraper && python3 ub_free_food_scraper.py
  ```

- **Google Calendar import**: Go to Settings ⚙️ → Import & Export → Import `.ics` file

- **Events cache** for 30 minutes on the web app — hit Refresh to re-scrape

---

## 📄 License

MIT — go get that free food 🍕
