from flask import Flask, render_template, request, redirect, url_for
import uuid
import sqlite3
import os
from collections import Counter
from datetime import datetime, timedelta


app = Flask(__name__)

SESSION_LENGTH = timedelta(hours=1)  # adjust here

DB_NAME = "scheduler.db"

# Create database tables if not exist
if not os.path.exists(DB_NAME):
    with sqlite3.connect(DB_NAME) as conn:
        c = conn.cursor()
        c.execute("""
            CREATE TABLE groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                invite_code TEXT UNIQUE
            )
        """)
        c.execute("""
            CREATE TABLE availability (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER,
                username TEXT,
                email TEXT,
                slots TEXT,
                FOREIGN KEY(group_id) REFERENCES groups(id)
            )
        """)
        conn.commit()

def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

#Home Route
@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        group_name = request.form.get("group_name")
        if group_name:
            invite_code = str(uuid.uuid4())[:6]
            conn = get_db_connection()
            conn.execute(
                "INSERT INTO groups (name, invite_code) VALUES (?, ?)",
                (group_name, invite_code)
            )
            conn.commit()
            conn.close()
            return render_template("group_created.html", group_code=invite_code)
    return render_template("index.html")

#Join Route for Joining a Group
@app.route("/join", methods=["GET", "POST"])
def join():
    if request.method == "POST":
        invite_code = request.form.get("invite_code").strip()
        conn = get_db_connection()
        group = conn.execute("SELECT * FROM groups WHERE invite_code = ?", (invite_code,)).fetchone()
        conn.close()
        if group:
            return redirect(url_for("availability_form", group_code=invite_code))
        else:
            return render_template("join.html", error="Invalid invite code.")
    return render_template("join.html")

#Group Code Building
@app.route("/group/<group_code>", methods=["GET", "POST"])
def availability_form(group_code):
    conn = get_db_connection()
    group = conn.execute("SELECT * FROM groups WHERE invite_code = ?", (group_code,)).fetchone()
    if not group:
        conn.close()
        return "Group not found.", 404

    if request.method == "POST":
        username = request.form.get("username")
        email = request.form.get("email")
        slots = request.form.get("slots")  # CSV of datetime-local values

        if username and email and slots:
            existing = conn.execute(
                "SELECT * FROM availability WHERE group_id = ? AND email = ?",
                (group["id"], email)
            ).fetchone()

            if existing:
                current_slots = existing["slots"].split(",") if existing["slots"] else []
                new_slots = [s.strip() for s in slots.split(",") if s.strip() and s.strip() not in current_slots]
                all_slots = current_slots + new_slots
                conn.execute(
                    "UPDATE availability SET slots = ?, username = ? WHERE id = ?",
                    (",".join(all_slots), username, existing["id"])
                )
            else:
                conn.execute(
                    "INSERT INTO availability (group_id, username, email, slots) VALUES (?, ?, ?, ?)",
                    (group["id"], username, email, slots)
                )
            conn.commit()
            conn.close()
            # Redirect to results with email so the edit link works
            return redirect(url_for("results", group_code=group_code, email=email))

    conn.close()
    return render_template("availability_form.html", group=group)

#Editing Availability
@app.route("/edit/<group_code>/<email>", methods=["GET", "POST"])
def edit_availability(group_code, email):
    conn = get_db_connection()
    group = conn.execute("SELECT * FROM groups WHERE invite_code = ?", (group_code,)).fetchone()
    if not group:
        conn.close()
        return "Group not found.", 404

    entry = conn.execute(
        "SELECT * FROM availability WHERE group_id = ? AND email = ?",
        (group["id"], email)
    ).fetchone()

    if not entry:
        conn.close()
        return "No availability found for this player.", 404

    if request.method == "POST":
        delete_slot = request.form.get("delete_slot")
        new_slot = request.form.get("new_slot")

        slots = entry["slots"].split(",") if entry["slots"] else []

        if delete_slot and delete_slot in slots:
            slots.remove(delete_slot)
        if new_slot and new_slot not in slots:
            slots.append(new_slot)

        conn.execute("UPDATE availability SET slots = ? WHERE id = ?", (",".join(slots), entry["id"]))
        conn.commit()
        conn.close()
        return redirect(url_for("edit_availability", group_code=group_code, email=email))

    conn.close()
    return render_template("edit_availability.html", group=group, entry=entry)

#Showing Results of Availability
@app.route("/results/<group_code>")
def results(group_code):
    email = request.args.get("email")
    # Get session length from query (defaults to 1 hour)
    try:
        hours = float(request.args.get("session_length", 1))
    except ValueError:
        hours = 1
    session_length = timedelta(hours=hours)

    conn = get_db_connection()
    group = conn.execute("SELECT * FROM groups WHERE invite_code = ?", (group_code,)).fetchone()
    if not group:
        conn.close()
        return "Group not found.", 404

    rows = conn.execute(
        "SELECT username, slots FROM availability WHERE group_id = ?", (group["id"],)
    ).fetchall()
    conn.close()

    intervals = []
    for row in rows:
        username = row["username"]
        for slot_str in row["slots"].split(","):
            slot_str = slot_str.strip()
            if not slot_str:
                continue
            try:
                start = datetime.fromisoformat(slot_str)
            except ValueError:
                continue
            end = start + session_length
            intervals.append((start, end, username))

    # Sweep line overlap logic...
    events = []
    for start, end, player in intervals:
        events.append((start, 1, player))
        events.append((end, -1, player))

    events.sort(key=lambda x: x[0])

    active_players = set()
    time_points = []
    prev_time = None

    for time, delta, player in events:
        if prev_time is not None and time > prev_time and active_players:
            time_points.append((prev_time, time, active_players.copy()))
        if delta == 1:
            active_players.add(player)
        else:
            active_players.discard(player)
        prev_time = time

    max_count = 0
    best_times = []
    for start, end, players in time_points:
        count = len(players)
        if count > max_count:
            max_count = count
            best_times = [(start, end, players)]
        elif count == max_count:
            best_times.append((start, end, players))

    labels = [f"{start.strftime('%Y-%m-%d %H:%M')} - {end.strftime('%H:%M')}" for start, end, _ in best_times]
    counts = [len(players) for _, _, players in best_times]
    users_for_slots = [list(players) for _, _, players in best_times]

    sorted_slots = [(labels[i], counts[i]) for i in range(len(labels))]

    return render_template(
        "results.html",
        group=group,
        sorted_slots=sorted_slots,
        total=len(rows),
        labels=labels,
        counts=counts,
        users_for_slots=users_for_slots,
        email=email,
        session_length=hours
    )



if __name__ == "__main__":
    app.run(debug=True)
