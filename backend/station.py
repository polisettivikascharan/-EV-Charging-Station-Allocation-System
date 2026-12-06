"""
Core allocation logic for the EV Charging Station Allocation System.

Operating-system concepts used
------------------------------
* Counting semaphore  -> threading.BoundedSemaphore(N), N = number of charging points.
  One permit == one charging point in use. A vehicle may only start charging after it
  has acquired a permit, so at most N sessions can ever run at the same time.
* Mutex               -> threading.Lock(). Guards every shared structure (chargers,
  waiting queue, permit bookkeeping, history). All state changes happen while holding it.

Charger lifecycle
-----------------
    AVAILABLE -> CHARGING -> COMPLETED -> RELEASED -> AVAILABLE

The semaphore permit is released exactly once, in the COMPLETED -> RELEASED step, and a
per-charger `permit_held` flag makes a second release attempt a harmless no-op.

Fairness
--------
Every arrival is appended to a FIFO queue and `_dispatch_locked()` then serves the queue
head-first, but only while a permit can be acquired. Because acquisition happens under the
mutex, a newly arrived vehicle can never overtake a vehicle that is already waiting.
"""

import json
import math
import os
import random
import re
import threading
import time
from collections import deque

AVAILABLE, CHARGING, COMPLETED, RELEASED = "AVAILABLE", "CHARGING", "COMPLETED", "RELEASED"

VEHICLE_ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,19}$")

SIM_MODELS = [
    ("Tata Nexon EV", 40.5), ("MG ZS EV", 50.3), ("Hyundai Kona Electric", 39.2),
    ("Mahindra XUV400", 39.4), ("BYD Atto 3", 60.5), ("Tata Tiago EV", 24.0),
    ("Kia EV6", 77.4), ("Tesla Model 3", 60.0),
]


class RequestError(Exception):
    """A request that must be refused; carries an HTTP status and optional per-field messages."""

    def __init__(self, message, status=400, fields=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.fields = fields or {}


def _number(data, key, label, lo, hi, fields, integer=False):
    raw = data.get(key)
    try:
        if isinstance(raw, bool) or raw in (None, ""):
            raise ValueError
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError
    except (TypeError, ValueError):
        fields[key] = f"Enter a number for {label.lower()}."
        return None
    if integer and value != int(value):
        fields[key] = f"{label} must be a whole number."
        return None
    if not lo <= value <= hi:
        fields[key] = f"{label} must be between {lo:g} and {hi:g}."
        return None
    return int(value) if integer else value


def validate_request(data):
    """Return a cleaned request dict or raise RequestError with field-level messages."""
    if not isinstance(data, dict):
        raise RequestError("Request body must be a JSON object.")
    fields = {}

    vehicle_id = str(data.get("vehicle_id", "")).strip().upper()
    if not VEHICLE_ID_RE.match(vehicle_id):
        fields["vehicle_id"] = "Use 3 to 20 letters, digits or hyphens, for example EV-101."

    model = " ".join(str(data.get("model", "")).split())
    if not 2 <= len(model) <= 40:
        fields["model"] = "Enter the vehicle model (2 to 40 characters)."

    battery = _number(data, "battery_kwh", "Battery capacity", 5, 250, fields)
    current = _number(data, "current_pct", "Current battery", 0, 99, fields)
    target = _number(data, "target_pct", "Requested charge", 1, 100, fields)
    if current is not None and target is not None and target <= current:
        fields["target_pct"] = "Requested charge must be higher than the current battery level."

    if fields:
        raise RequestError("Please correct the highlighted fields.", 422, fields)
    return {"vehicle_id": vehicle_id, "model": model, "battery_kwh": battery,
            "current_pct": current, "target_pct": target}


class Charger:
    __slots__ = ("id", "status", "session", "permit_held", "completed_at")

    def __init__(self, charger_id):
        self.id = charger_id
        self.status = AVAILABLE
        self.session = None
        self.permit_held = False
        self.completed_at = None


class Station:
    def __init__(self, chargers=3, power_kw=50.0, speed=60.0, release_delay=3.0,
                 history_path=None, autorun=True):
        self._mutex = threading.Lock()              # protects all shared state below
        self.power_kw = float(power_kw)
        self.speed = float(speed)                    # demo clock: 1 real second = `speed` charging seconds
        self.release_delay = float(release_delay)    # seconds a finished vehicle stays plugged in
        self._history_path = history_path
        self._history = []
        self._next_session = 1
        self._sim_seq = 101
        self._arrivals = 0                           # requests accepted since the last reset
        self._events = deque(maxlen=60)
        self._build(int(chargers))
        self._load_history()
        self._stop = threading.Event()
        self._reaper = None
        if autorun:
            self._reaper = threading.Thread(target=self._reap_loop, name="station-reaper", daemon=True)
            self._reaper.start()

    # ------------------------------------------------------------------ setup / persistence
    def _build(self, n):
        self._n = n
        self._permits = threading.BoundedSemaphore(n)   # the counting semaphore
        self._permits_held = 0                           # shadow counter (a semaphore cannot be read)
        self._chargers = [Charger(i + 1) for i in range(n)]
        self._queue = deque()

    def _load_history(self):
        if not self._history_path or not os.path.exists(self._history_path):
            return
        try:
            with open(self._history_path, encoding="utf-8") as fh:
                blob = json.load(fh)
            self._history = list(blob.get("sessions", []))
            self._next_session = int(blob.get("next_session", len(self._history) + 1))
        except (OSError, ValueError, TypeError):
            self._history, self._next_session = [], 1

    def _save_history_locked(self):
        if not self._history_path:
            return
        tmp = self._history_path + ".tmp"
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self._history_path)), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"next_session": self._next_session, "sessions": self._history}, fh)
            os.replace(tmp, self._history_path)
        except OSError as exc:
            self._log(f"History could not be saved: {exc}")

    def close(self):
        self._stop.set()

    def _reap_loop(self):
        while not self._stop.wait(0.25):
            self.tick()

    def _log(self, message):
        self._events.appendleft({"t": time.time(), "message": message})

    # ------------------------------------------------------------------ internal helpers (mutex held)
    def _free_permits(self):
        return self._n - self._permits_held

    def _is_active(self, vehicle_id):
        if any(r["vehicle_id"] == vehicle_id for r in self._queue):
            return True
        return any(c.status == CHARGING and c.session["vehicle_id"] == vehicle_id for c in self._chargers)

    def _charger_of(self, vehicle_id):
        for c in self._chargers:
            if c.status == CHARGING and c.session["vehicle_id"] == vehicle_id:
                return c
        return None

    def _get_charger(self, charger_id):
        try:
            return self._chargers[int(charger_id) - 1] if int(charger_id) >= 1 else None
        except (ValueError, IndexError, TypeError):
            return None

    def _frac(self, session, now):
        if session.get("ended_at") is not None:
            return session["frac_final"]
        if session["duration_s"] <= 0:
            return 1.0
        return max(0.0, min(1.0, (now - session["started_at"]) / session["duration_s"]))

    def _start_locked(self, charger, req, now):
        energy_needed = req["battery_kwh"] * (req["target_pct"] - req["current_pct"]) / 100.0
        real_seconds = energy_needed / self.power_kw * 3600.0 / self.speed
        charger.session = dict(req, session_id=self._next_session, charger_id=charger.id,
                               started_at=now, duration_s=real_seconds, power_kw=self.power_kw,
                               ended_at=None, frac_final=None)
        self._next_session += 1
        charger.status = CHARGING
        charger.permit_held = True
        self._log(f"{req['vehicle_id']} acquired a permit and started on Charger {charger.id} "
                  f"(free permits: {self._free_permits()})")

    def _dispatch_locked(self, now):
        """Serve the FIFO queue head-first for as long as a semaphore permit is obtainable."""
        while self._queue:
            if not self._permits.acquire(blocking=False):
                break
            self._permits_held += 1
            charger = next((c for c in self._chargers if c.status == AVAILABLE), None)
            if charger is None:  # would mean permits and chargers disagree; undo and stop
                self._permits.release()
                self._permits_held -= 1
                self._log("Allocation halted: permit available but no free charger")
                break
            self._start_locked(charger, self._queue.popleft(), now)

    def _complete_locked(self, charger, now, auto):
        s = charger.session
        frac = 1.0 if auto else self._frac(s, now)
        end_pct = s["current_pct"] + (s["target_pct"] - s["current_pct"]) * frac
        energy = s["battery_kwh"] * (end_pct - s["current_pct"]) / 100.0
        record = {
            "session_id": s["session_id"], "vehicle_id": s["vehicle_id"], "model": s["model"],
            "charger_id": charger.id, "started_at": s["started_at"], "completed_at": now,
            "duration_s": round(now - s["started_at"], 1), "start_pct": s["current_pct"],
            "end_pct": round(end_pct, 1), "energy_kwh": round(energy, 2),
            "status": "Completed" if frac >= 0.999 else "Ended early",
        }
        self._history.append(record)
        self._save_history_locked()
        s["ended_at"], s["frac_final"], s["record"] = now, frac, record
        charger.status = COMPLETED
        charger.completed_at = now
        self._log(f"{s['vehicle_id']} finished on Charger {charger.id} ({record['status'].lower()}), "
                  f"permit still held until the connector is released")

    def _release_locked(self, charger):
        """COMPLETED -> RELEASED -> AVAILABLE. Releases the permit exactly once."""
        if charger.status != COMPLETED or not charger.permit_held:
            self._log(f"Charger {charger.id}: duplicate release ignored")
            return False
        charger.permit_held = False          # flip first: a second call can no longer pass this guard
        charger.status = RELEASED
        try:
            self._permits.release()
        except ValueError:                   # BoundedSemaphore refuses to exceed N
            self._log(f"Charger {charger.id}: over-release blocked by BoundedSemaphore")
            charger.status = AVAILABLE
            charger.session = charger.completed_at = None
            return False
        self._permits_held -= 1
        vehicle = charger.session["vehicle_id"]
        charger.session = charger.completed_at = None
        charger.status = AVAILABLE
        self._log(f"Charger {charger.id} released by {vehicle} (free permits: {self._free_permits()})")
        return True

    def _tick_locked(self, now):
        for c in self._chargers:
            if c.status == CHARGING and now - c.session["started_at"] >= c.session["duration_s"]:
                self._complete_locked(c, now, auto=True)
            if c.status == COMPLETED and now - c.completed_at >= self.release_delay:
                self._release_locked(c)
        self._dispatch_locked(now)

    def tick(self):
        with self._mutex:
            self._tick_locked(time.time())

    # ------------------------------------------------------------------ public operations
    def request_charge(self, payload):
        req = validate_request(payload)
        with self._mutex:
            now = time.time()
            self._tick_locked(now)
            vid = req["vehicle_id"]
            if self._is_active(vid):
                raise RequestError(f"{vid} already has an active request.", 409,
                                   {"vehicle_id": "This vehicle is already charging or waiting."})
            req["requested_at"] = now
            self._arrivals += 1
            self._queue.append(req)
            self._dispatch_locked(now)
            charger = self._charger_of(vid)
            if charger:
                return {"status": "charging", "vehicle_id": vid, "charger_id": charger.id,
                        "message": f"{vid} is charging on Charger {charger.id}."}
            position = [r["vehicle_id"] for r in self._queue].index(vid) + 1
            self._log(f"{vid} found no free permit and joined the queue at position {position}")
            return {"status": "waiting", "vehicle_id": vid, "position": position,
                    "message": f"No charger is free. {vid} is number {position} in the queue."}

    def complete_session(self, charger_id):
        with self._mutex:
            now = time.time()
            self._tick_locked(now)
            c = self._get_charger(charger_id)
            if c is None:
                raise RequestError(f"Charger {charger_id} does not exist.", 404)
            if c.status != CHARGING:
                raise RequestError(f"Charger {c.id} has no active charging session.", 409)
            vehicle = c.session["vehicle_id"]
            self._complete_locked(c, now, auto=False)
            if self.release_delay <= 0:
                self._release_locked(c)
            self._dispatch_locked(now)
            return {"vehicle_id": vehicle, "charger_id": c.id,
                    "message": f"{vehicle} finished charging on Charger {c.id}."}

    def release_charger(self, charger_id):
        """Release a COMPLETED charger now. Returns False if there is nothing to release."""
        with self._mutex:
            now = time.time()
            c = self._get_charger(charger_id)
            if c is None:
                raise RequestError(f"Charger {charger_id} does not exist.", 404)
            released = self._release_locked(c)
            self._dispatch_locked(now)
            return released

    def cancel_waiting(self, vehicle_id):
        vid = str(vehicle_id).strip().upper()
        with self._mutex:
            for r in self._queue:
                if r["vehicle_id"] == vid:
                    self._queue.remove(r)
                    self._log(f"{vid} left the waiting queue")
                    return {"message": f"{vid} removed from the queue."}
        raise RequestError(f"{vid} is not in the waiting queue.", 404)

    def simulate_arrivals(self, count=8):
        """Fire `count` arrivals from separate threads released together by a Barrier."""
        count = max(1, min(int(count), 24))
        with self._mutex:
            free_before = self._n - sum(1 for c in self._chargers if c.status != AVAILABLE)
            start = self._sim_seq
            self._sim_seq += count
        rng = random.Random()
        payloads = []
        for i in range(count):
            model, kwh = rng.choice(SIM_MODELS)
            current = rng.randint(8, 45)
            payloads.append({"vehicle_id": f"SIM-{start + i}", "model": model, "battery_kwh": kwh,
                             "current_pct": current, "target_pct": rng.choice([80, 90, 100])})
        barrier = threading.Barrier(count)
        results = [None] * count

        def arrive(i):
            barrier.wait()                      # every thread starts at the same instant
            try:
                results[i] = self.request_charge(payloads[i])
            except RequestError as exc:
                results[i] = {"status": "rejected", "vehicle_id": payloads[i]["vehicle_id"],
                              "message": exc.message}

        threads = [threading.Thread(target=arrive, args=(i,), name=f"arrival-{i}") for i in range(count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        with self._mutex:                       # settle queue positions after all arrivals finished
            order = {r["vehicle_id"]: n + 1 for n, r in enumerate(self._queue)}
        for r in results:
            if r and r["status"] == "waiting":
                r["position"] = order.get(r["vehicle_id"], r["position"])
        tally = lambda s: sum(1 for r in results if r and r["status"] == s)
        summary = {"total_requests": count, "charging": tally("charging"), "waiting": tally("waiting"),
                   "rejected": tally("rejected"), "free_chargers_before": free_before, "results": results}
        with self._mutex:
            self._log(f"Simulated {count} simultaneous arrivals: {summary['charging']} charging, "
                      f"{summary['waiting']} waiting")
        return summary

    def update_settings(self, data):
        fields = {}
        n = _number(data, "chargers", "Charging points", 1, 12, fields, integer=True) if "chargers" in data else None
        power = _number(data, "power_kw", "Charger power", 7, 350, fields) if "power_kw" in data else None
        speed = _number(data, "speed", "Demo speed", 1, 600, fields) if "speed" in data else None
        delay = _number(data, "release_delay", "Release hold", 0, 60, fields) if "release_delay" in data else None
        if fields:
            raise RequestError("Please correct the highlighted fields.", 422, fields)
        with self._mutex:
            if n is not None and n != self._n:
                if self._queue or any(c.status != AVAILABLE for c in self._chargers):
                    raise RequestError("Finish or reset all sessions before changing the number of "
                                       "charging points.", 409, {"chargers": "Station is busy."})
                self._build(n)
                self._log(f"Station resized to {n} charging points")
            if power is not None:
                self.power_kw = power
            if speed is not None:
                self.speed = speed
            if delay is not None:
                self.release_delay = delay
        return self.snapshot()["settings"]

    def reset(self, clear_history=False):
        with self._mutex:
            self._build(self._n)
            self._arrivals = 0
            if clear_history:
                self._history, self._next_session = [], 1
                self._save_history_locked()
            self._log("Station reset" + (" and history cleared" if clear_history else ""))
        return {"message": "History cleared and station reset." if clear_history else "Station reset."}

    # ------------------------------------------------------------------ read models
    def _invariant_errors_locked(self):
        errors = []
        held = [c for c in self._chargers if c.permit_held]
        if self._permits_held != len(held):
            errors.append("permit counter differs from chargers holding permits")
        if not 0 <= self._permits_held <= self._n:
            errors.append("permit count outside 0..N")
        ids = [c.session["vehicle_id"] for c in self._chargers if c.session] + [r["vehicle_id"] for r in self._queue]
        if len(ids) != len(set(ids)):
            errors.append("a vehicle occupies more than one place")
        if any(c.status in (CHARGING, COMPLETED) and not c.permit_held for c in self._chargers):
            errors.append("occupied charger without a permit")
        return errors

    def check_invariants(self):
        with self._mutex:
            return self._invariant_errors_locked()

    def _charger_view(self, c, now):
        view = {"id": c.id, "status": c.status, "power_kw": self.power_kw}
        s = c.session
        if s:
            frac = self._frac(s, now)
            view.update(vehicle_id=s["vehicle_id"], model=s["model"], battery_kwh=s["battery_kwh"],
                        start_pct=s["current_pct"], target_pct=s["target_pct"],
                        progress=round(frac * 100, 1),
                        battery_pct=round(s["current_pct"] + (s["target_pct"] - s["current_pct"]) * frac, 1),
                        started_at=s["started_at"], duration_s=round(s["duration_s"], 1),
                        completed_at=c.completed_at, release_delay=self.release_delay,
                        final_status=s["record"]["status"] if s.get("record") else None,
                        elapsed_s=round((s["ended_at"] or now) - s["started_at"], 1))
        return view

    def snapshot(self):
        with self._mutex:
            now = time.time()
            self._tick_locked(now)
            chargers = [self._charger_view(c, now) for c in self._chargers]
            queue = [{"position": i + 1, "vehicle_id": r["vehicle_id"], "model": r["model"],
                      "battery_kwh": r["battery_kwh"], "current_pct": r["current_pct"],
                      "target_pct": r["target_pct"], "requested_at": r["requested_at"],
                      "status": "Waiting"} for i, r in enumerate(self._queue)]
            problems = self._invariant_errors_locked()
            return {
                "now": now,
                "stats": {"total_chargers": self._n,
                          "charging": sum(1 for c in self._chargers if c.status == CHARGING),
                          "waiting": len(self._queue),
                          "completed_sessions": len(self._history), "arrivals": self._arrivals,
                          "available": sum(1 for c in self._chargers if c.status == AVAILABLE),
                          "permits_in_use": self._permits_held, "permits_free": self._free_permits(),
                          "consistent": not problems, "problems": problems},
                "chargers": chargers, "queue": queue, "events": list(self._events)[:14],
                "settings": {"chargers": self._n, "power_kw": self.power_kw, "speed": self.speed,
                             "release_delay": self.release_delay},
            }

    def history(self, query="", status="", charger=""):
        q = query.strip().lower()
        with self._mutex:
            rows = list(self._history)
        out = []
        for r in reversed(rows):
            if status and r["status"] != status:
                continue
            if charger and str(r["charger_id"]) != str(charger):
                continue
            if q and q not in f"{r['vehicle_id']} {r['model']} charger {r['charger_id']}".lower():
                continue
            out.append(r)
        return {"sessions": out, "total_energy_kwh": round(sum(r["energy_kwh"] for r in out), 2)}
