"""Run only against a disposable, seeded MySQL database. Tests create patients.

PEARL_TEST_CONFIG=/path/to/test.json python -m unittest discover -s tests
"""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from uuid import uuid4

if not os.environ.get("PEARL_TEST_CONFIG"):
    raise unittest.SkipTest("Set PEARL_TEST_CONFIG to a disposable test database config")
os.environ["PEARL_CONFIG"] = os.environ["PEARL_TEST_CONFIG"]

from app import app, db, execute


def query(sql, params):
    with app.app_context(), db().cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


def shared_slot():
    """Find a free half-hour during the overlapping Monday shifts of dentists 1 and 4."""
    today = datetime.now(timezone(timedelta(hours=4))).date()
    monday = today + timedelta(days=7 - today.weekday())
    busy = {row[0].isoformat(timespec="minutes") for row in query(
        "SELECT starts_at FROM appointments WHERE dentist_id IN (1,4) AND starts_at >= %s",
        (monday,),
    )}
    for week in range(3):
        day = monday + timedelta(weeks=week)
        for hour in (11, 13, 15, 16):
            for minute in ("00", "30"):
                slot = f"{day}T{hour}:{minute}"
                if slot not in busy:
                    return slot
    raise AssertionError("No shared slot found. Check the disposable test data.")


def post(client, path, **fields):
    with client.session_transaction() as session:
        fields["csrf"] = session["csrf"]
    return client.post(path, data=fields)


class BookingTest(unittest.TestCase):
    def signup(self):
        client = app.test_client()
        self.assertEqual(client.get("/signup").status_code, 200)
        credentials = dict(email=f"{uuid4().hex}@example.com", password=uuid4().hex)
        response = post(client, "/signup", name="Alex Chen", **credentials)
        self.assertIn(response.status_code, (302, 303))
        with client.session_transaction() as session:
            return client, session["uid"], credentials

    def test_http_session(self):
        client = app.test_client()
        response = client.get("/login", base_url="http://demo.test",
                              headers={"X-Forwarded-Prefix": "/dental"})
        self.assertEqual(response.status_code, 200)
        cookie = client.get_cookie("pearl_http_session", domain="demo.test")
        self.assertIsNotNone(cookie)
        self.assertFalse(cookie.secure)
        self.assertTrue(cookie.http_only)
        self.assertEqual(cookie.same_site, "Lax")
        self.assertIn(b'href="/dental/signup"', response.data)
        self.assertNotIn(b"https://", response.data)

    def test_access(self):
        client = app.test_client()
        self.assertEqual(client.get("/healthz").status_code, 200)
        self.assertEqual(client.get("/").status_code, 200)
        self.assertIn(client.get("/appointments").status_code, (302, 303))
        self.assertIn(client.post("/signup").status_code, (400, 403))

    def test_invalid_slots(self):
        client, uid, _ = self.signup()
        monday = shared_slot().split("T")[0]
        for slot in ("2000-01-03T09:00", monday + "T12:00", monday + "T09:15", "bad-date"):
            with self.subTest(slot=slot):
                response = post(client, "/book", dentist=1, slot=slot, reason="Consultation")
                self.assertLess(response.status_code, 500)
                self.assertEqual(query("SELECT id FROM appointments WHERE patient_id=%s", (uid,)), [])

    def test_booking_conflicts_persistence_and_cancellation(self):
        alice, uid, credentials = self.signup()
        bob, other_uid, _ = self.signup()
        visit = dict(slot=shared_slot(), reason="Consultation")
        sql = "SELECT id, patient_id, dentist_id FROM appointments WHERE patient_id IN (%s, %s)"

        def bookings():
            return query(sql, (uid, other_uid))

        self.assertIn(post(alice, "/book", dentist=1, **visit).status_code, (302, 303))
        [(appointment_id, patient, dentist)] = bookings()
        self.assertEqual((patient, dentist), (uid, 1))
        self.assertLess(post(bob, "/book", dentist=1, **visit).status_code, 500)
        self.assertLess(post(alice, "/book", dentist=4, **visit).status_code, 500)
        cancel = f"/cancel/{appointment_id}"
        self.assertLess(post(bob, cancel).status_code, 500)
        self.assertEqual(bookings(), [(appointment_id, uid, 1)])

        post(alice, "/logout")
        self.assertIn(alice.get("/appointments").status_code, (302, 303))
        alice.get("/login")
        self.assertIn(post(alice, "/login", **credentials).status_code, (302, 303))
        self.assertIn(b"Layla Mansour", alice.get("/appointments").data)
        self.assertIn(post(alice, cancel).status_code, (302, 303))
        self.assertEqual(bookings(), [])
        self.assertIn(post(bob, "/book", dentist=1, **visit).status_code, (302, 303))
        [(new_id, patient, dentist)] = bookings()
        self.assertEqual((patient, dentist), (other_uid, 1))
        post(bob, f"/cancel/{new_id}")
        self.assertEqual(bookings(), [])

    def test_simultaneous_bookings(self):
        """Both requests see an open slot before either sends its INSERT."""
        clients = [self.signup()[0] for _ in range(2)]
        slot = shared_slot()
        ready = Barrier(2, timeout=8)

        def simultaneous_insert(sql, params):
            ready.wait()
            return execute(sql, params)

        def reserve(client):
            return post(client, "/book", dentist=1, slot=slot, reason="Consultation")

        with patch("app.execute", simultaneous_insert), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(reserve, clients))
        self.assertEqual(sum(r.location == "/appointments" for r in results), 1)
        winner = next(i for i, r in enumerate(results) if r.location == "/appointments")
        self.assertEqual(results[1 - winner].status_code, 302)
        [(visit,)] = query("SELECT id FROM appointments WHERE dentist_id=1 AND starts_at=%s", (slot,))
        post(clients[winner], f"/cancel/{visit}")
