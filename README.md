# EV Charging Station Allocation System

A Python-based web application that manages a limited number of EV charging points using **counting semaphores, mutex locks, and a FIFO waiting queue**. The project demonstrates Operating Systems synchronization concepts through a working dashboard and a threaded HTTP/JSON backend.

> Academic project — Project ID 11, Operating Systems and Computer Networks.

## Overview

A charging station has a fixed number of chargers, while vehicles may request charging at the same time. This application allocates available chargers safely, places excess requests in a first-in-first-out (FIFO) queue, and assigns a released charger to the next waiting vehicle.

The default configuration uses three charging points. When eight vehicles arrive together, the expected allocation is **3 charging and 5 waiting**.

## Features

- Live dashboard with charger cards, session progress, queue positions, and allocation logs.
- Add EV charging requests with vehicle details, battery level, target charge, and capacity.
- Counting `threading.BoundedSemaphore` to limit concurrent charging sessions.
- `threading.Lock` to protect shared charger, queue, permit, and history state.
- FIFO queue so the longest-waiting vehicle receives the next available charger.
- Completion, permit release, and automatic reallocation to the next queued vehicle.
- Simulation of eight simultaneous vehicle arrivals using real Python threads and a barrier.
- Duplicate-request validation and protection against double permit release.
- Searchable charging history persisted in a JSON file, with CSV export from the interface.
- Settings for charger count, power, demo speed, and release delay.
- Automated unit, concurrency, and HTTP integration tests.

## Technology Stack

| Layer | Technologies |
|---|---|
| Backend | Python 3.9+, `threading`, `http.server`, `json`, `collections.deque` |
| Frontend | HTML5, CSS3, JavaScript |
| Communication | HTTP and JSON API |
| Persistence | JSON history file |
| Testing | Python `unittest` |

**No third-party Python packages are required.**

## Project Structure

```text
EV-Charging-Station-Allocation-System/
├── backend/
│   ├── server.py             # Threaded HTTP server and JSON API
│   ├── station.py            # Semaphore, mutex, FIFO queue and allocation logic
│   ├── data/
│   │   └── .gitkeep          # Runtime history is created in this folder
│   └── tests/
│       └── test_station.py   # 15 automated tests
├── frontend/
│   ├── index.html
│   ├── css/
│   │   └── styles.css
│   └── js/
│       └── app.js
├── screenshots/              # Application screenshots
├── docs/
│   └── Project-Report.docx
├── .gitignore
└── README.md
```

## Getting Started

### Requirements

- Python 3.9 or later
- A modern web browser
- Git (only if cloning the repository)

### 1. Clone the repository

```bash
git clone <YOUR_GITHUB_REPOSITORY_URL>
cd EV-Charging-Station-Allocation-System
```

Replace `<YOUR_GITHUB_REPOSITORY_URL>` with the URL of your GitHub repository.

### 2. Start the application

Run this command from the project root:

```bash
python backend/server.py
```

Open the dashboard in your browser:

```text
http://127.0.0.1:8000
```

Stop the server with `Ctrl+C` in the terminal.

### Optional configuration

```bash
python backend/server.py --chargers 3 --power 50 --speed 60 --release-delay 3
```

Available options:

| Option | Default | Purpose |
|---|---:|---|
| `--host` | `127.0.0.1` | Local host address |
| `--port` | `8000` | HTTP server port |
| `--chargers` | `3` | Number of charging points / semaphore permits |
| `--power` | `50.0` | Charger power in kW |
| `--speed` | `60.0` | Demo-time speed multiplier |
| `--release-delay` | `3.0` | Delay before a completed charger is released, in seconds |

## Run the Tests

Run from the project root:

```bash
python -m unittest discover -s backend/tests -v
```

The supplied test suite contains **15 tests** covering allocation, FIFO behaviour, simultaneous arrivals, stress behaviour, duplicate requests, permit release, validation, history persistence, and HTTP API behaviour.

Verified against the included source files: **15 tests passed**.

## Synchronization Design

### Counting semaphore

`threading.BoundedSemaphore(N)` starts with one permit per charger. A vehicle must acquire a permit before it can start charging. This ensures that no more than `N` vehicles charge at the same time. A bounded semaphore also detects an attempt to release more permits than were acquired.

### Mutex

`threading.Lock()` protects shared data such as charger status, the waiting queue, permit accounting, and session history. This prevents multiple request-handling threads from changing the shared state simultaneously.

### FIFO queue

Requests are added to a `collections.deque`. The dispatcher takes requests from the head of the queue, so later arrivals do not bypass vehicles that are already waiting.

### Charging lifecycle

```text
AVAILABLE → CHARGING → COMPLETED → RELEASED → AVAILABLE
```

When a charger is released, its permit is returned and the next waiting vehicle can be allocated automatically.

## Application Screenshots

### Dashboard

![Main dashboard](screenshots/01-dashboard.png)

### Charger details

![Charger details](screenshots/02-charger-details.png)

### Add EV request

![Add EV request](screenshots/03-add-request.png)

### Requests and active sessions

![Requests page](screenshots/04-requests.png)

### Allocation workflow and synchronization

![Workflow](screenshots/05-workflow.png)

### Charging history

![Charging history](screenshots/06-history.png)

### Eight-arrival simulation

![Eight arrivals](screenshots/07-simulate-eight-arrivals.png)

## API Overview

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/state` | Full consistent station snapshot |
| GET | `/api/stats` | Dashboard statistics |
| GET | `/api/chargers` | Charger details |
| GET | `/api/queue` | Waiting queue |
| GET | `/api/history` | Search/filter session history |
| GET / POST | `/api/settings` | Read or update station settings |
| POST | `/api/requests` | Submit a charging request |
| POST | `/api/simulate` | Simulate concurrent vehicle arrivals |
| POST | `/api/chargers/<id>/complete` | Complete a charging session |
| POST | `/api/chargers/<id>/release` | Release a completed charger |
| POST | `/api/queue/<vehicle>/cancel` | Cancel a waiting request |
| POST | `/api/reset` | Reset station state |

## Limitations and Future Improvements

- The current application is intended as an academic/local demonstration, not a production charging network.
- Active station state is maintained in process memory; completed-session history is stored in a local JSON file.
- The local HTTP server does not provide user authentication, payment processing, or hardware charger integration.
- Future work could add a database, authentication and authorization, secure deployment, WebSocket updates, real charger hardware integration, and multi-station management.

## Project Report

The editable project report is available in [`docs/Project-Report.docx`](docs/Project-Report.docx). Add the final team names, roll numbers, faculty details, and any institution-specific information before sharing or submitting it.

## Author / Team

Add your team members, university, department, and contact or profile links here before publishing the repository.
