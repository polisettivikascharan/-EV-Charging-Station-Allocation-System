"""
Run from the project folder:  python -m unittest discover -s tests -v

Tests 1-3, 5-7 exercise Station directly; test 4 and 5 are also repeated through the real
HTTP server with simultaneous requests from separate client threads.
"""

import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import make_server  # noqa: E402
from station import AVAILABLE, CHARGING, COMPLETED, RequestError, Station  # noqa: E402


def ev(n, **kw):
    base = {"vehicle_id": f"EV-{n}", "model": "Test EV", "battery_kwh": 50,
            "current_pct": 20, "target_pct": 80}
    base.update(kw)
    return base


def make_station(**kw):
    # speed=1 keeps sessions running for hours, so only explicit calls end them in tests
    opts = dict(chargers=3, power_kw=50, speed=1, release_delay=0, autorun=False)
    opts.update(kw)
    return Station(**opts)


class SynchronizationTests(unittest.TestCase):
    def test_1_three_vehicles_all_get_chargers(self):
        s = make_station()
        results = [s.request_charge(ev(n)) for n in (101, 102, 103)]
        self.assertTrue(all(r["status"] == "charging" for r in results))
        self.assertEqual(sorted(r["charger_id"] for r in results), [1, 2, 3])
        st = s.snapshot()["stats"]
        self.assertEqual((st["charging"], st["waiting"], st["permits_free"]), (3, 0, 0))

    def test_2_fourth_vehicle_waits(self):
        s = make_station()
        for n in (101, 102, 103):
            s.request_charge(ev(n))
        r = s.request_charge(ev(104))
        self.assertEqual((r["status"], r["position"]), ("waiting", 1))
        self.assertEqual(s.snapshot()["stats"]["charging"], 3)

    def test_3_release_hands_charger_to_next_in_fifo_order(self):
        s = make_station()
        for n in (101, 102, 103, 104, 105):
            s.request_charge(ev(n))
        s.complete_session(1)
        snap = s.snapshot()
        bay1 = snap["chargers"][0]
        self.assertEqual((bay1["status"], bay1["vehicle_id"]), (CHARGING, "EV-104"))
        self.assertEqual([q["vehicle_id"] for q in snap["queue"]], ["EV-105"])
        s.complete_session(3)
        self.assertEqual(s.snapshot()["chargers"][2]["vehicle_id"], "EV-105")
        self.assertEqual(s.check_invariants(), [])

    def test_4_eight_simultaneous_arrivals(self):
        s = make_station()
        out = s.simulate_arrivals(8)
        self.assertEqual((out["total_requests"], out["charging"], out["waiting"], out["rejected"]), (8, 3, 5, 0))
        self.assertEqual(len({r["vehicle_id"] for r in out["results"]}), 8)
        self.assertEqual(sorted(r["position"] for r in out["results"] if r["status"] == "waiting"), [1, 2, 3, 4, 5])
        self.assertEqual(s.check_invariants(), [])

    def test_5_stress_no_duplicate_allocation(self):
        s = make_station(chargers=4)
        errors, rng = [], random.Random(7)

        def arrive(i):
            try:
                s.request_charge(ev(1000 + i))
            except RequestError as exc:
                errors.append(exc)

        def finish():
            for _ in range(25):
                for c in s.snapshot()["chargers"]:
                    if c["status"] == CHARGING and rng.random() < 0.5:
                        try:
                            s.complete_session(c["id"])
                        except RequestError:
                            pass  # another thread finished it first - that is correct behaviour

        threads = [threading.Thread(target=arrive, args=(i,)) for i in range(60)]
        threads += [threading.Thread(target=finish) for _ in range(3)]
        rng.shuffle(threads)
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        snap = s.snapshot()
        self.assertEqual(s.check_invariants(), [])
        self.assertLessEqual(snap["stats"]["charging"], 4)
        seen = [c["vehicle_id"] for c in snap["chargers"] if "vehicle_id" in c] + [q["vehicle_id"] for q in snap["queue"]]
        self.assertEqual(len(seen), len(set(seen)))
        done = len(s.history()["sessions"])
        self.assertEqual(done + len(seen), 60)  # every vehicle is either finished, charging or waiting

    def test_6_duplicate_active_request_rejected(self):
        s = make_station(chargers=1)
        s.request_charge(ev(101))
        s.request_charge(ev(102))
        for dup in (101, 102):  # one charging, one waiting
            with self.assertRaises(RequestError) as cm:
                s.request_charge(ev(dup, vehicle_id=f"ev-{dup}"))
            self.assertEqual(cm.exception.status, 409)
        self.assertEqual(s.snapshot()["stats"]["waiting"], 1)

    def test_7_double_release_is_prevented(self):
        s = make_station(release_delay=60)           # keep the charger in COMPLETED
        for n in (101, 102, 103, 104):
            s.request_charge(ev(n))
        s.complete_session(2)
        self.assertEqual(s.snapshot()["chargers"][1]["status"], COMPLETED)
        self.assertEqual(s.snapshot()["stats"]["permits_free"], 0)     # permit still held
        with self.assertRaises(RequestError):                          # cannot complete twice
            s.complete_session(2)
        self.assertTrue(s.release_charger(2))                          # first release works
        self.assertEqual(s.snapshot()["chargers"][1]["vehicle_id"], "EV-104")
        before = s.snapshot()["stats"]
        self.assertFalse(s.release_charger(2))                         # second one is ignored
        self.assertFalse(s.release_charger(1))                         # charger still charging
        after = s.snapshot()["stats"]
        self.assertEqual((before["permits_in_use"], before["charging"]), (after["permits_in_use"], after["charging"]))
        self.assertEqual(s.check_invariants(), [])
        # the underlying BoundedSemaphore also refuses to exceed N
        with self.assertRaises(ValueError):
            for _ in range(5):
                s._permits.release()

    def test_completed_state_is_visible_then_released_automatically(self):
        s = make_station(chargers=1, release_delay=0.2)
        s.request_charge(ev(101))
        s.request_charge(ev(102))
        s.complete_session(1)
        bay = s.snapshot()["chargers"][0]
        self.assertEqual((bay["status"], bay["vehicle_id"]), (COMPLETED, "EV-101"))
        time.sleep(0.3)
        bay = s.snapshot()["chargers"][0]
        self.assertEqual((bay["status"], bay["vehicle_id"]), (CHARGING, "EV-102"))

    def test_validation(self):
        s = make_station()
        for bad in (ev(1, vehicle_id="!"), ev(1, battery_kwh="abc"), ev(1, current_pct=90, target_pct=50),
                    ev(1, target_pct=101), ev(1, model="")):
            with self.assertRaises(RequestError) as cm:
                s.request_charge(bad)
            self.assertEqual(cm.exception.status, 422)

    def test_history_is_persisted_and_searchable(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "history.json")
            s = make_station(history_path=path)
            s.request_charge(ev(101))
            s.request_charge(ev(102, model="Kia EV6"))
            s.complete_session(1)
            reloaded = make_station(history_path=path)
            rows = reloaded.history()["sessions"]
            self.assertEqual([r["vehicle_id"] for r in rows], ["EV-101"])
            self.assertEqual(rows[0]["status"], "Ended early")
            self.assertEqual(reloaded.history("101")["sessions"][0]["charger_id"], 1)
            self.assertEqual(reloaded.history("kia")["sessions"], [])


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.station = make_station()
        cls.server = make_server(cls.station, "127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.call("POST", "/api/reset", {"clear_history": True})

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_dashboard_page_and_state(self):
        with urllib.request.urlopen(self.base + "/") as resp:
            self.assertIn(b"EV Charging Station", resp.read())
        code, state = self.call("GET", "/api/state")
        self.assertEqual((code, state["stats"]["total_chargers"], state["stats"]["available"]), (200, 3, 3))

    def test_eight_concurrent_http_requests(self):
        statuses, lock, barrier = [], threading.Lock(), threading.Barrier(8)

        def post(i):
            barrier.wait()
            code, body = self.call("POST", "/api/requests", ev(200 + i))
            with lock:
                statuses.append((code, body["status"]))

        threads = [threading.Thread(target=post, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(1 for c, s in statuses if s == "charging"), 3)
        self.assertEqual(sum(1 for c, s in statuses if s == "waiting"), 5)
        stats = self.call("GET", "/api/stats")[1]
        self.assertEqual((stats["charging"], stats["waiting"], stats["consistent"]), (3, 5, True))

    def test_simulate_endpoint(self):
        code, out = self.call("POST", "/api/simulate", {"count": 8})
        self.assertEqual((code, out["charging"], out["waiting"]), (200, 3, 5))

    def test_duplicate_and_double_release_over_http(self):
        self.assertEqual(self.call("POST", "/api/requests", ev(301))[0], 201)
        self.assertEqual(self.call("POST", "/api/requests", ev(301))[0], 409)
        self.assertEqual(self.call("POST", "/api/chargers/1/complete")[0], 200)
        self.assertEqual(self.call("POST", "/api/chargers/1/complete")[0], 409)
        self.assertEqual(self.call("POST", "/api/chargers/1/release")[0], 409)
        self.assertEqual(self.call("POST", "/api/chargers/9/complete")[0], 404)
        code, body = self.call("GET", "/api/history?q=301")
        self.assertEqual((code, len(body["sessions"])), (200, 1))

    def test_malformed_input(self):
        req = urllib.request.Request(self.base + "/api/requests", data=b"{nope", method="POST")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        self.assertEqual(cm.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(self.base + "/../server.py")
        self.assertEqual(cm.exception.code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
