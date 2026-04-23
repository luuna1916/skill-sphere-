from __future__ import annotations

import json
import os
import sqlite3
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"
DB_PATH = BASE_DIR / "skillsphere.db"

app = Flask(__name__, static_folder=str(FRONTEND_DIR), static_url_path="")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "skillsphere-dev-secret")


def parse_optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                first_name TEXT NOT NULL,
                last_name TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                location TEXT NOT NULL DEFAULT '',
                avatar_data TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'member',
                skills_json TEXT NOT NULL DEFAULT '[]',
                trust_score INTEGER NOT NULL DEFAULT 0,
                exchanges_completed INTEGER NOT NULL DEFAULT 0,
                is_verified INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS skills (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL,
                wants TEXT NOT NULL DEFAULT '',
                availability TEXT NOT NULL DEFAULT '',
                owner_id INTEGER NOT NULL,
                owner_name TEXT NOT NULL,
                owner_trust INTEGER NOT NULL DEFAULT 0,
                location TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS resources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                duration TEXT NOT NULL DEFAULT '1 week',
                emoji TEXT NOT NULL DEFAULT '📦',
                status TEXT NOT NULL DEFAULT 'available',
                owner_id INTEGER NOT NULL,
                owner_name TEXT NOT NULL,
                location TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,
                skill_id INTEGER,
                resource_id INTEGER,
                skill_wanted TEXT NOT NULL DEFAULT '',
                resource_title TEXT NOT NULL DEFAULT '',
                to_user_id INTEGER NOT NULL,
                to_user_name TEXT NOT NULL,
                from_user_id INTEGER NOT NULL,
                from_name TEXT NOT NULL,
                message TEXT NOT NULL,
                offer TEXT NOT NULL DEFAULT '',
                borrow_date TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(to_user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(from_user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(skill_id) REFERENCES skills(id) ON DELETE SET NULL,
                FOREIGN KEY(resource_id) REFERENCES resources(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id INTEGER NOT NULL,
                reviewer_id INTEGER NOT NULL,
                reviewee_id INTEGER NOT NULL,
                rating INTEGER NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(request_id, reviewer_id),
                FOREIGN KEY(request_id) REFERENCES requests(id) ON DELETE CASCADE,
                FOREIGN KEY(reviewer_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(reviewee_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )

        user_columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "avatar_data" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN avatar_data TEXT NOT NULL DEFAULT ''")
        if "latitude" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN latitude REAL")
        if "longitude" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN longitude REAL")


init_db()


def parse_skills(skills_json: str) -> list[str]:
    try:
        value = json.loads(skills_json)
        if isinstance(value, list):
            return [str(v) for v in value]
    except json.JSONDecodeError:
        pass
    return []


def get_rating_summary(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT COUNT(*) AS rating_count, COALESCE(AVG(rating), 0) AS rating_avg
        FROM reviews
        WHERE reviewee_id = ?
        """,
        (user_id,),
    ).fetchone()
    return {
        "ratingAverage": round(float(row["rating_avg"] or 0), 1),
        "ratingCount": int(row["rating_count"] or 0),
    }


def can_review_request(request_row: sqlite3.Row, reviewer_id: int, reviewee_id: int) -> bool:
    if request_row["status"] != "accepted":
        return False
    participants = {request_row["to_user_id"], request_row["from_user_id"]}
    return reviewer_id in participants and reviewee_id in participants and reviewer_id != reviewee_id


def user_to_dict(row: sqlite3.Row, rating_summary: dict[str, Any] | None = None) -> dict[str, Any]:
    rating_summary = rating_summary or {"ratingAverage": 0.0, "ratingCount": 0}
    return {
        "id": row["id"],
        "firstName": row["first_name"],
        "lastName": row["last_name"],
        "email": row["email"],
        "location": row["location"],
        "avatarData": row["avatar_data"] if "avatar_data" in row.keys() else "",
        "latitude": row["latitude"] if "latitude" in row.keys() else None,
        "longitude": row["longitude"] if "longitude" in row.keys() else None,
        "role": row["role"],
        "skills": parse_skills(row["skills_json"]),
        "trustScore": row["trust_score"],
        "exchangesCompleted": row["exchanges_completed"],
        "ratingAverage": rating_summary["ratingAverage"],
        "ratingCount": rating_summary["ratingCount"],
        "isVerified": bool(row["is_verified"]),
        "createdAt": row["created_at"],
    }


def get_current_user(conn: sqlite3.Connection) -> sqlite3.Row | None:
    user_id = session.get("user_id")
    if not user_id:
        return None
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def login_required(handler):
    @wraps(handler)
    def wrapper(*args, **kwargs):
        with get_db() as conn:
            user = get_current_user(conn)
            if not user:
                return jsonify({"error": "Unauthorized"}), 401
        return handler(*args, **kwargs)

    return wrapper


def admin_required(handler):
    @wraps(handler)
    def wrapper(*args, **kwargs):
        with get_db() as conn:
            user = get_current_user(conn)
            if not user:
                return jsonify({"error": "Unauthorized"}), 401
            if user["role"] != "admin":
                return jsonify({"error": "Admin access required"}), 403
        return handler(*args, **kwargs)

    return wrapper


@app.get("/api/health")
def api_health():
    return jsonify({"ok": True, "service": "skillsphere-python-backend"})


@app.post("/api/auth/signup")
def auth_signup():
    data = request.get_json(silent=True) or {}
    first_name = str(data.get("firstName", "")).strip()
    last_name = str(data.get("lastName", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    location = str(data.get("location", "")).strip()
    avatar_data = str(data.get("avatarData", "")).strip()
    latitude = parse_optional_float(data.get("latitude"))
    longitude = parse_optional_float(data.get("longitude"))
    role = str(data.get("role", "member")).strip().lower()
    skills = data.get("skills") or []

    if not first_name or not email or not password:
        return jsonify({"error": "Missing required fields"}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400
    if role not in {"member", "admin"}:
        role = "member"
    if not isinstance(skills, list):
        skills = []
    if len(avatar_data) > 2_000_000:
        return jsonify({"error": "Profile photo is too large"}), 400

    password_hash = generate_password_hash(password)

    with get_db() as conn:
        try:
            cur = conn.execute(
                """
                INSERT INTO users (first_name, last_name, email, password_hash, location, avatar_data, role, skills_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (first_name, last_name, email, password_hash, location, avatar_data, role, json.dumps(skills)),
            )
            user_id = cur.lastrowid
            conn.execute(
                "UPDATE users SET latitude = ?, longitude = ? WHERE id = ?",
                (latitude, longitude, user_id),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            return jsonify({"error": "Email already registered"}), 409

        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        session["user_id"] = user_id
        return jsonify({"user": user_to_dict(row, get_rating_summary(conn, user_id))})


@app.post("/api/auth/login")
def auth_login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    with get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not row or not check_password_hash(row["password_hash"], password):
            return jsonify({"error": "Invalid email or password"}), 401
        session["user_id"] = row["id"]
        return jsonify({"user": user_to_dict(row, get_rating_summary(conn, row["id"]))})


@app.post("/api/auth/logout")
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/auth/me")
def auth_me():
    with get_db() as conn:
        row = get_current_user(conn)
        if not row:
            return jsonify({"user": None}), 200
        return jsonify({"user": user_to_dict(row, get_rating_summary(conn, row["id"]))})


@app.get("/api/users/me")
@login_required
def users_me_get():
    with get_db() as conn:
        row = get_current_user(conn)
        return jsonify({"user": user_to_dict(row, get_rating_summary(conn, row["id"]))})


@app.put("/api/users/me")
@login_required
def users_me_put():
    data = request.get_json(silent=True) or {}
    first_name = str(data.get("firstName", "")).strip()
    last_name = str(data.get("lastName", "")).strip()
    location = str(data.get("location", "")).strip()
    avatar_data = str(data.get("avatarData", "")).strip()
    latitude = parse_optional_float(data.get("latitude"))
    longitude = parse_optional_float(data.get("longitude"))
    skills = data.get("skills") or []
    if not first_name:
        return jsonify({"error": "First name is required"}), 400
    if not isinstance(skills, list):
        skills = []
    if len(avatar_data) > 2_000_000:
        return jsonify({"error": "Profile photo is too large"}), 400

    with get_db() as conn:
        row = get_current_user(conn)
        if not row:
            return jsonify({"error": "Unauthorized"}), 401

        conn.execute(
            """
            UPDATE users
            SET first_name = ?, last_name = ?, location = ?, avatar_data = ?, skills_json = ?, latitude = ?, longitude = ?
            WHERE id = ?
            """,
            (first_name, last_name, location, avatar_data, json.dumps(skills), latitude, longitude, row["id"]),
        )

        owner_name = f"{first_name} {last_name}".strip()
        conn.execute("UPDATE skills SET owner_name = ?, location = ? WHERE owner_id = ?", (owner_name, location, row["id"]))
        conn.execute("UPDATE resources SET owner_name = ?, location = ? WHERE owner_id = ?", (owner_name, location, row["id"]))
        conn.commit()

        refreshed = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
        return jsonify({"user": user_to_dict(refreshed, get_rating_summary(conn, row["id"]))})


@app.get("/api/skills")
@login_required
def skills_list():
    category = str(request.args.get("category", "all")).strip()
    search = str(request.args.get("search", "")).strip().lower()

    with get_db() as conn:
        rows = conn.execute("SELECT * FROM skills WHERE status != 'inactive' ORDER BY id DESC").fetchall()

    items = []
    for row in rows:
        item = {
            "id": row["id"],
            "title": row["title"],
            "category": row["category"],
            "description": row["description"],
            "wants": row["wants"],
            "availability": row["availability"],
            "ownerId": row["owner_id"],
            "ownerName": row["owner_name"],
            "ownerTrust": row["owner_trust"],
            **get_rating_summary(conn, row["owner_id"]),
            "location": row["location"],
            "status": row["status"],
            "createdAt": row["created_at"],
        }
        if category != "all" and item["category"] != category:
            continue
        if search and search not in item["title"].lower() and search not in item["description"].lower():
            continue
        items.append(item)

    return jsonify({"skills": items})


@app.post("/api/skills")
@login_required
def skills_create():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()
    category = str(data.get("category", "")).strip()
    description = str(data.get("description", "")).strip()
    wants = str(data.get("wants", "")).strip()
    availability = str(data.get("availability", "")).strip()

    if not title or not category or not description:
        return jsonify({"error": "Missing required fields"}), 400

    with get_db() as conn:
        user = get_current_user(conn)
        owner_name = f"{user['first_name']} {user['last_name']}".strip()
        cur = conn.execute(
            """
            INSERT INTO skills (title, category, description, wants, availability, owner_id, owner_name, owner_trust, location)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, category, description, wants, availability, user["id"], owner_name, user["trust_score"], user["location"]),
        )
        conn.commit()
        created = conn.execute("SELECT * FROM skills WHERE id = ?", (cur.lastrowid,)).fetchone()

    return jsonify({"skill": {
        "id": created["id"],
        "title": created["title"],
        "category": created["category"],
        "description": created["description"],
        "wants": created["wants"],
        "availability": created["availability"],
        "ownerId": created["owner_id"],
        "ownerName": created["owner_name"],
        "ownerTrust": created["owner_trust"],
        **get_rating_summary(conn, created["owner_id"]),
        "location": created["location"],
        "status": created["status"],
        "createdAt": created["created_at"],
    }}, 201)


@app.get("/api/resources")
@login_required
def resources_list():
    category = str(request.args.get("category", "all")).strip()
    search = str(request.args.get("search", "")).strip().lower()

    with get_db() as conn:
        rows = conn.execute("SELECT * FROM resources WHERE status = 'available' ORDER BY id DESC").fetchall()

    items = []
    for row in rows:
        item = {
            "id": row["id"],
            "title": row["title"],
            "category": row["category"],
            "description": row["description"],
            "duration": row["duration"],
            "emoji": row["emoji"],
            "status": row["status"],
            "ownerId": row["owner_id"],
            "ownerName": row["owner_name"],
            "location": row["location"],
            "createdAt": row["created_at"],
        }
        if category != "all" and item["category"] != category:
            continue
        if search and search not in item["title"].lower() and search not in item["description"].lower():
            continue
        items.append(item)

    return jsonify({"resources": items})


@app.post("/api/resources")
@login_required
def resources_create():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()
    category = str(data.get("category", "")).strip()
    description = str(data.get("description", "")).strip()
    duration = str(data.get("duration", "1 week")).strip() or "1 week"
    emoji = str(data.get("emoji", "📦")).strip() or "📦"

    if not title or not category:
        return jsonify({"error": "Missing required fields"}), 400

    with get_db() as conn:
        user = get_current_user(conn)
        owner_name = f"{user['first_name']} {user['last_name']}".strip()
        cur = conn.execute(
            """
            INSERT INTO resources (title, category, description, duration, emoji, owner_id, owner_name, location)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, category, description, duration, emoji, user["id"], owner_name, user["location"]),
        )
        conn.commit()
        created = conn.execute("SELECT * FROM resources WHERE id = ?", (cur.lastrowid,)).fetchone()

    return jsonify({"resource": {
        "id": created["id"],
        "title": created["title"],
        "category": created["category"],
        "description": created["description"],
        "duration": created["duration"],
        "emoji": created["emoji"],
        "status": created["status"],
        "ownerId": created["owner_id"],
        "ownerName": created["owner_name"],
        "location": created["location"],
        "createdAt": created["created_at"],
    }}, 201)


@app.get("/api/requests/incoming")
@login_required
def incoming_requests():
    status = str(request.args.get("status", "pending")).strip()
    with get_db() as conn:
        user = get_current_user(conn)
        rows = conn.execute(
            """
            SELECT * FROM requests
            WHERE to_user_id = ? AND (? = '' OR status = ?)
            ORDER BY id DESC
            """,
            (user["id"], status, status),
        ).fetchall()
        user_reviews = {
            row["request_id"]
            for row in conn.execute(
                "SELECT request_id FROM reviews WHERE reviewer_id = ?",
                (user["id"],),
            ).fetchall()
        }

    items = []
    for row in rows:
        items.append({
            "id": row["id"],
            "type": row["type"],
            "skillId": row["skill_id"],
            "resourceId": row["resource_id"],
            "skillWanted": row["skill_wanted"],
            "resourceTitle": row["resource_title"],
            "toUserId": row["to_user_id"],
            "toUserName": row["to_user_name"],
            "fromUserId": row["from_user_id"],
            "fromName": row["from_name"],
            "message": row["message"],
            "offer": row["offer"],
            "borrowDate": row["borrow_date"],
            "status": row["status"],
            "canReview": row["status"] == "accepted" and row["id"] not in user_reviews,
            "createdAt": row["created_at"],
        })

    return jsonify({"requests": items})


@app.post("/api/requests")
@login_required
def create_request():
    data = request.get_json(silent=True) or {}
    req_type = str(data.get("type", "skill")).strip()
    to_user_id = int(data.get("toUserId", 0))
    to_user_name = str(data.get("toUserName", "")).strip()
    message = str(data.get("message", "")).strip()
    offer = str(data.get("offer", "")).strip()
    borrow_date = str(data.get("borrowDate", "")).strip()

    if req_type not in {"skill", "resource"}:
        return jsonify({"error": "Invalid request type"}), 400
    if to_user_id <= 0 or not message:
        return jsonify({"error": "Missing required fields"}), 400

    with get_db() as conn:
        user = get_current_user(conn)
        if user["id"] == to_user_id:
            return jsonify({"error": "Cannot request from yourself"}), 400

        target_user = conn.execute("SELECT id FROM users WHERE id = ?", (to_user_id,)).fetchone()
        if not target_user:
            return jsonify({"error": "Target user not found"}), 404

        from_name = f"{user['first_name']} {user['last_name']}".strip()
        skill_id = data.get("skillId")
        resource_id = data.get("resourceId")
        skill_wanted = str(data.get("skillWanted", "")).strip()
        resource_title = str(data.get("resourceTitle", "")).strip()

        if req_type == "skill":
            if not skill_id:
                return jsonify({"error": "skillId is required for skill requests"}), 400
            skill_exists = conn.execute("SELECT id FROM skills WHERE id = ?", (int(skill_id),)).fetchone()
            if not skill_exists:
                return jsonify({"error": "Skill not found"}), 404

        if req_type == "resource":
            if not resource_id:
                return jsonify({"error": "resourceId is required for resource requests"}), 400
            resource_exists = conn.execute("SELECT id FROM resources WHERE id = ?", (int(resource_id),)).fetchone()
            if not resource_exists:
                return jsonify({"error": "Resource not found"}), 404

        conn.execute(
            """
            INSERT INTO requests (type, skill_id, resource_id, skill_wanted, resource_title, to_user_id, to_user_name, from_user_id, from_name, message, offer, borrow_date, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (
                req_type,
                int(skill_id) if skill_id else None,
                int(resource_id) if resource_id else None,
                skill_wanted,
                resource_title,
                to_user_id,
                to_user_name,
                user["id"],
                from_name,
                message,
                offer,
                borrow_date,
            ),
        )
        conn.commit()

    return jsonify({"ok": True}), 201


@app.patch("/api/requests/<int:req_id>")
@login_required
def update_request(req_id: int):
    data = request.get_json(silent=True) or {}
    status = str(data.get("status", "")).strip()
    if status not in {"accepted", "declined", "pending"}:
        return jsonify({"error": "Invalid status"}), 400

    with get_db() as conn:
        user = get_current_user(conn)
        row = conn.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()
        if not row:
            return jsonify({"error": "Request not found"}), 404

        can_edit = row["to_user_id"] == user["id"] or user["role"] == "admin"
        if not can_edit:
            return jsonify({"error": "Forbidden"}), 403

        was_pending = row["status"] == "pending"
        conn.execute("UPDATE requests SET status = ? WHERE id = ?", (status, req_id))

        if status == "accepted" and was_pending:
            conn.execute(
                "UPDATE users SET exchanges_completed = exchanges_completed + 1, trust_score = trust_score + 2 WHERE id = ?",
                (row["to_user_id"],),
            )
            conn.execute("UPDATE skills SET owner_trust = owner_trust + 2 WHERE owner_id = ?", (row["to_user_id"],))

        conn.commit()

    return jsonify({"ok": True})


@app.get("/api/requests/history")
@login_required
def request_history():
    with get_db() as conn:
        user = get_current_user(conn)
        rows = conn.execute(
            """
            SELECT *
            FROM requests
            WHERE (to_user_id = ? OR from_user_id = ?) AND status = 'accepted'
            ORDER BY id DESC
            """,
            (user["id"], user["id"]),
        ).fetchall()
        reviewed_ids = {
            row["request_id"]
            for row in conn.execute(
                "SELECT request_id FROM reviews WHERE reviewer_id = ?",
                (user["id"],),
            ).fetchall()
        }

    history = []
    for row in rows:
        other_user_id = row["from_user_id"] if row["to_user_id"] == user["id"] else row["to_user_id"]
        other_user_name = row["from_name"] if row["to_user_id"] == user["id"] else row["to_user_name"]
        history.append({
            "id": row["id"],
            "type": row["type"],
            "skillWanted": row["skill_wanted"],
            "resourceTitle": row["resource_title"],
            "otherUserId": other_user_id,
            "otherUserName": other_user_name,
            "status": row["status"],
            "canReview": row["id"] not in reviewed_ids,
            "createdAt": row["created_at"],
        })

    return jsonify({"requests": history})


@app.get("/api/reviews/me")
@login_required
def my_reviews():
    with get_db() as conn:
        user = get_current_user(conn)
        summary = get_rating_summary(conn, user["id"])
        rows = conn.execute(
            """
            SELECT r.*, u.first_name, u.last_name
            FROM reviews r
            JOIN users u ON u.id = r.reviewer_id
            WHERE r.reviewee_id = ?
            ORDER BY r.id DESC
            LIMIT 8
            """,
            (user["id"],),
        ).fetchall()

    reviews = [{
        "id": row["id"],
        "rating": row["rating"],
        "comment": row["comment"],
        "reviewerName": f"{row['first_name']} {row['last_name']}".strip(),
        "createdAt": row["created_at"],
    } for row in rows]
    return jsonify({"summary": summary, "reviews": reviews})


@app.post("/api/reviews")
@login_required
def create_review():
    data = request.get_json(silent=True) or {}
    request_id = int(data.get("requestId", 0))
    reviewee_id = int(data.get("revieweeId", 0))
    rating = int(data.get("rating", 0))
    comment = str(data.get("comment", "")).strip()

    if request_id <= 0 or reviewee_id <= 0:
        return jsonify({"error": "Missing request or user"}), 400
    if rating < 1 or rating > 5:
        return jsonify({"error": "Rating must be between 1 and 5"}), 400

    with get_db() as conn:
        user = get_current_user(conn)
        req_row = conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        if not req_row:
            return jsonify({"error": "Request not found"}), 404
        if not can_review_request(req_row, user["id"], reviewee_id):
            return jsonify({"error": "You can only rate accepted exchanges you participated in"}), 403

        already = conn.execute(
            "SELECT id FROM reviews WHERE request_id = ? AND reviewer_id = ?",
            (request_id, user["id"]),
        ).fetchone()
        if already:
            return jsonify({"error": "You already rated this exchange"}), 409

        conn.execute(
            """
            INSERT INTO reviews (request_id, reviewer_id, reviewee_id, rating, comment)
            VALUES (?, ?, ?, ?, ?)
            """,
            (request_id, user["id"], reviewee_id, rating, comment),
        )
        conn.commit()
        summary = get_rating_summary(conn, reviewee_id)

    return jsonify({"ok": True, "summary": summary}), 201


@app.get("/api/dashboard")
@login_required
def dashboard_data():
    with get_db() as conn:
        user = get_current_user(conn)
        user_dict = user_to_dict(user, get_rating_summary(conn, user["id"]))

        resources_count = conn.execute("SELECT COUNT(*) AS c FROM resources WHERE owner_id = ?", (user["id"],)).fetchone()["c"]
        pending_rows = conn.execute(
            "SELECT * FROM requests WHERE to_user_id = ? AND status = 'pending' ORDER BY id DESC",
            (user["id"],),
        ).fetchall()

        pending = []
        for row in pending_rows:
            pending.append({
                "id": row["id"],
                "fromName": row["from_name"],
                "skillWanted": row["skill_wanted"],
                "resourceTitle": row["resource_title"],
                "status": row["status"],
            })

        return jsonify({
            "user": user_dict,
            "stats": {
                "trustScore": user_dict["trustScore"],
                "exchangesCompleted": user_dict["exchangesCompleted"],
                "skillsCount": len(user_dict["skills"]),
                "resourcesCount": resources_count,
            },
            "pendingRequests": pending,
        })


@app.get("/api/admin/overview")
@admin_required
def admin_overview():
    with get_db() as conn:
        users_rows = conn.execute("SELECT * FROM users ORDER BY id DESC").fetchall()
        skills_rows = conn.execute("SELECT * FROM skills ORDER BY id DESC").fetchall()
        resources_rows = conn.execute("SELECT * FROM resources ORDER BY id DESC").fetchall()
        requests_rows = conn.execute("SELECT * FROM requests ORDER BY id DESC").fetchall()

    users = [user_to_dict(row) for row in users_rows]
    skills = [{
        "id": row["id"],
        "title": row["title"],
        "category": row["category"],
        "ownerName": row["owner_name"],
        "status": row["status"],
    } for row in skills_rows]
    resources = [{
        "id": row["id"],
        "title": row["title"],
        "category": row["category"],
        "ownerName": row["owner_name"],
        "status": row["status"],
        "emoji": row["emoji"],
    } for row in resources_rows]
    requests_data = [{
        "id": row["id"],
        "fromName": row["from_name"],
        "toUserName": row["to_user_name"],
        "type": row["type"],
        "skillWanted": row["skill_wanted"],
        "resourceTitle": row["resource_title"],
        "status": row["status"],
    } for row in requests_rows]

    return jsonify({
        "users": users,
        "skills": skills,
        "resources": resources,
        "requests": requests_data,
    })


@app.patch("/api/admin/users/<int:user_id>/verify")
@admin_required
def admin_verify_user(user_id: int):
    with get_db() as conn:
        conn.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (user_id,))
        conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/admin/users/<int:user_id>")
@admin_required
def admin_delete_user(user_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/admin/skills/<int:skill_id>")
@admin_required
def admin_delete_skill(skill_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM skills WHERE id = ?", (skill_id,))
        conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/admin/resources/<int:resource_id>")
@admin_required
def admin_delete_resource(resource_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM resources WHERE id = ?", (resource_id,))
        conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/admin/requests/<int:req_id>")
@admin_required
def admin_delete_request(req_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM requests WHERE id = ?", (req_id,))
        conn.commit()
    return jsonify({"ok": True})


@app.get("/")
def index_page():
    return send_from_directory(FRONTEND_DIR, "index.html")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port, debug=True)
