"""Pearl Dental demo. All visit times are Dubai wall-clock times, as in setup.sql."""
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import mysql.connector
from flask import (
    Flask, abort, flash, g, redirect, render_template, request, session, url_for,
)
from mysql.connector import Error, IntegrityError, errorcode
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

config = json.loads(Path(os.environ["PEARL_CONFIG"]).read_text(encoding="utf-8"))
app = Flask(__name__)
# The local Nginx location overwrites this header and strips /dental/ upstream.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=0, x_prefix=1)
app.config.update(
    SECRET_KEY=config["secret_key"],
    # Use a separate name so a prior Secure cookie cannot block this HTTP demo.
    SESSION_COOKIE_NAME="pearl_http_session",
    SESSION_COOKIE_SECURE=False,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=16 * 1024,
)

WEEKS = 6
VISIT = timedelta(minutes=30)
REASONS = {
    1: ["Dental checkup", "Cleaning", "Filling review", "Tooth sensitivity"],
    2: ["Braces adjustment", "Aligner review", "Retainer fitting"],
    3: ["First dental visit", "Child checkup", "Fluoride treatment"],
    4: ["Whitening consultation", "Veneer review", "Bonding review"],
    5: ["Gum checkup", "Implant review", "Gum evaluation"],
}


def now():
    return datetime.now(ZoneInfo("Asia/Dubai")).replace(tzinfo=None)


def db():
    if "db" not in g:
        ca = config.get("db_ca") or None
        g.db = mysql.connector.connect(
            host=config["db_host"], port=config["db_port"],
            user=config["db_user"], password=config["db_password"],
            database="pearl_dental", charset="utf8mb4", autocommit=True,
            connection_timeout=3, read_timeout=5, write_timeout=5,
            ssl_ca=ca, ssl_verify_cert=bool(ca), ssl_verify_identity=bool(ca),
            use_pure=True,
        )
    return g.db


@app.teardown_appcontext
def close_db(_error):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def query(sql, params=()):
    with db().cursor(dictionary=True) as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


def execute(sql, params):
    with db().cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.rowcount


@app.before_request
def prepare():
    g.patient = None
    if request.endpoint in ("static", "health"):
        return
    if request.method == "POST":
        token = request.form.get("csrf", "")
        if not token.isascii() or not token or not hmac.compare_digest(token, session.get("csrf", "")):
            abort(400)
    if session.get("uid"):
        rows = query("SELECT id, name FROM patients WHERE id=%s AND email=%s "
                     "AND password_hash IS NOT NULL", (session["uid"], session["email"]))
        if rows:
            g.patient = rows[0]
        else:
            session.clear()
    session.setdefault("csrf", secrets.token_urlsafe(32))


@app.after_request
def headers(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    response.headers.update({
        "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; "
                                   "frame-ancestors 'none'; form-action 'self'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "same-origin",
    })
    return response


@app.get("/healthz")
def health():
    # A read-only replica should not receive booking requests after a switchover.
    rows = query("SELECT 1 FROM dentists JOIN hours ON dentists.id=hours.dentist_id "
                 "LEFT JOIN appointments ON appointments.dentist_id=dentists.id "
                 "LEFT JOIN patients ON patients.id=appointments.patient_id "
                 "WHERE @@global.read_only=0 AND @@global.super_read_only=0 LIMIT 1")
    if rows:
        return "pearl-dental ok\n", 200, {"Content-Type": "text/plain"}
    return "unavailable\n", 503


@app.errorhandler(Error)
def unavailable(error):
    app.logger.error("MySQL error %s on %s", error.errno, request.endpoint)
    if request.endpoint == "health":
        return "unavailable\n", 503
    return render_template("error.html", title="The calendar is temporarily offline",
                           message="Please try again shortly. Check My appointments before retrying a booking."), 503


@app.errorhandler(400)
def bad_request(_error):
    return render_template("error.html", title="Please refresh your selection",
                           message="The page may have expired or the appointment details are invalid."), 400


@app.template_filter("clock")
def clock(value):
    return value.strftime("%I:%M %p").lstrip("0")


def calendar_for(dentist_id, first, days, current):
    """Rebuild from weekly hours and actual bookings, including the patient's other visits."""
    shifts = {r["weekday"]: r for r in query(
        "SELECT * FROM hours WHERE dentist_id=%s", (dentist_id,))}
    busy = {r["starts_at"] for r in query(
        "SELECT starts_at FROM appointments WHERE (dentist_id=%s OR patient_id=%s) "
        "AND starts_at >= %s AND starts_at < %s",
        (dentist_id, session.get("uid"), first, first + timedelta(days=days)))}
    calendar = []
    for offset in range(days):
        day = first + timedelta(days=offset)
        shift = shifts.get(day.weekday())
        slots = {}
        if shift:
            midnight = datetime.combine(day, datetime.min.time())
            for start, stop in (("opens", "break_start"), ("break_end", "closes")):
                t = midnight + shift[start]
                while t + VISIT <= midnight + shift[stop]:
                    slots[t] = t > current and t not in busy
                    t += VISIT
        calendar.append(dict(day=day, slots=slots, count=sum(slots.values())))
    return calendar


@app.get("/")
def index():
    current = now()
    today = current.date()
    dentists = query("SELECT * FROM dentists ORDER BY id")
    if not dentists:
        return render_template("error.html", title="No calendars available",
                               message="Please try again later."), 503
    dentist = next((d for d in dentists if d["id"] == request.args.get("dentist", type=int)), dentists[0])
    week = min(max(request.args.get("week", 0, type=int), 0), WEEKS - 1)
    days = calendar_for(dentist["id"], today + timedelta(weeks=week), 7, current)
    chosen = next((d for d in days if d["day"].isoformat() == request.args.get("day")), None)
    if not chosen:
        chosen = next((d for d in days if d["count"]), days[0])
    return render_template("index.html", dentists=dentists, dentist=dentist, today=today,
                           week=week, weeks=WEEKS, days=days, chosen=chosen)


def sign_in(patient_id, email):
    session.clear()
    session.permanent = True
    session.update(uid=patient_id, email=email, csrf=secrets.token_urlsafe(32))


@app.route("/signup", methods=["GET", "POST"], endpoint="signup")
@app.route("/login", methods=["GET", "POST"])
def auth():
    signup = request.endpoint == "signup"
    # Only carry a local booking selection across login. Never redirect to a supplied URL.
    selection = {}
    if "slot" in request.args:
        selection = dict(slot=request.args["slot"], dentist=request.args.get("dentist", type=int))
    elif request.args.get("view") == "visits":
        selection = dict(view="visits")
    problem = None
    if request.method == "POST" and not g.patient:
        name = " ".join(request.form.get("name", "").split())
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            problem = "Enter a valid email address."
        elif not 1 <= len(password) <= 128 or (signup and len(password) < 10):
            problem = "Use a password with 10 to 128 characters."
        elif signup:
            if not 1 <= len(name) <= 100:
                problem = "Enter your full name, up to 100 characters."
            else:
                try:
                    with db().cursor() as cursor:
                        cursor.execute("INSERT INTO patients (name, email, password_hash) "
                                       "VALUES (%s, %s, %s)", (name, email, generate_password_hash(password)))
                        sign_in(cursor.lastrowid, email)
                except IntegrityError as error:
                    if error.errno != errorcode.ER_DUP_ENTRY:
                        raise
                    problem = "This email is already registered. Log in or use a different email."
        else:
            rows = query("SELECT id, password_hash FROM patients WHERE email=%s", (email,))
            if rows and rows[0]["password_hash"] and check_password_hash(rows[0]["password_hash"], password):
                sign_in(rows[0]["id"], email)
            else:
                problem = "The email or password is incorrect."
    if "uid" in session:
        if "slot" in selection:
            return redirect(url_for("review", **selection))
        return redirect(url_for("appointments" if "view" in selection else "index"))
    return render_template("auth.html", signup=signup, selection=selection, problem=problem)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


def visit_reasons(dentist):
    return ["Consultation", *REASONS.get(dentist["id"], []), "Follow-up visit"]


def selected_visit(values):
    try:
        slot = datetime.strptime(values["slot"], "%Y-%m-%dT%H:%M")
        dentist_id = int(values["dentist"])
    except (KeyError, ValueError):
        abort(400)
    current = now()
    days_ahead = (slot.date() - current.date()).days
    if not 0 <= days_ahead < WEEKS * 7 or not 1 <= dentist_id <= 255:
        abort(400)
    rows = query("SELECT * FROM dentists WHERE id=%s", (dentist_id,))
    if not rows:
        abort(400)
    day = calendar_for(dentist_id, slot.date(), 1, current)[0]
    return rows[0], slot, day["slots"].get(slot, False), days_ahead // 7


def taken(dentist, slot, week):
    flash("That time is no longer available. Please choose another.", "warning")
    return redirect(url_for("index", dentist=dentist["id"], day=slot.date(), week=week))


@app.get("/review")
def review():
    dentist, slot, available, week = selected_visit(request.args)
    if not available:
        return taken(dentist, slot, week)
    if not g.patient:
        return redirect(url_for("auth", dentist=dentist["id"], slot=slot.isoformat(timespec="minutes")))
    return render_template("review.html", dentist=dentist, slot=slot, week=week,
                           reasons=visit_reasons(dentist))


@app.post("/book")
def book():
    if not g.patient:
        return redirect(url_for("auth"))
    dentist, slot, available, week = selected_visit(request.form)
    reason = request.form.get("reason")
    if reason not in visit_reasons(dentist):
        abort(400)
    if available:
        try:
            # The two unique keys decide races between simultaneous submissions.
            execute("INSERT INTO appointments (patient_id, dentist_id, starts_at, reason) "
                    "VALUES (%s,%s,%s,%s)", (g.patient["id"], dentist["id"], slot, reason))
        except IntegrityError as error:
            if error.errno != errorcode.ER_DUP_ENTRY:
                raise
        else:
            flash("Appointment confirmed with " + dentist["name"] + " on "
                  + slot.strftime("%a, %d %b") + " at " + clock(slot) + ".", "success")
            return redirect(url_for("appointments"))
    return taken(dentist, slot, week)


@app.get("/appointments")
def appointments():
    if not g.patient:
        return redirect(url_for("auth", view="visits"))
    rows = query("SELECT a.id, a.starts_at, a.reason, d.id AS dentist_id, d.name, d.specialty "
                 "FROM appointments a JOIN dentists d ON d.id=a.dentist_id "
                 "WHERE a.patient_id=%s ORDER BY a.starts_at", (g.patient["id"],))
    current = now()
    return render_template("appointments.html", upcoming=[r for r in rows if r["starts_at"] > current],
                           history=[r for r in reversed(rows) if r["starts_at"] <= current])


@app.post("/cancel/<int:appointment_id>")
def cancel(appointment_id):
    if not g.patient:
        return redirect(url_for("auth", view="visits"))
    changed = execute("DELETE FROM appointments WHERE id=%s AND patient_id=%s AND starts_at > %s",
                      (appointment_id, g.patient["id"], now()))
    if changed:
        flash("Your appointment has been cancelled.", "success")
    else:
        flash("This appointment could not be cancelled.", "warning")
    return redirect(url_for("appointments"))
