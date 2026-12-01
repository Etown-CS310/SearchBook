"""
YOU MUST DO BELOW STEPS TO RUN THIS APP, THEN RUN THE CODE!!!

Setup:  pip install -r requirements.txt
Run:    python backend.py
Open:   http://127.0.0.1:5000

On Google App Engine, gunicorn imports `app` from this file instead (see app.yaml).
"""
import ipaddress
import os
import posixpath
import re
import socket
import time

import requests
from flask import Flask, abort, jsonify, request, send_from_directory
from openai import OpenAI
from dotenv import load_dotenv
import firebase_admin
from firebase_admin import auth, credentials, firestore

# ---- Settings ----------------------------------------------------------------
# Locally, settings come from .env. On App Engine there is no .env (load_dotenv() then
# does nothing): non-secret settings come from env_variables in app.yaml, and the
# OpenAI key comes from Secret Manager.
load_dotenv()

# App Engine Standard sets GAE_ENV=standard; it's unset on a laptop.
ON_APP_ENGINE = os.environ.get("GAE_ENV") == "standard"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# static_folder=None turns off Flask's automatic file serving, which would hand out
# every file in the project folder (including .env and backend.py). The routes
# below serve only the files the pages need.
app = Flask(__name__, static_folder=None)

_openai_key = None   # cached after the first successful Secret Manager read


def get_openai_key():
    """Return the OpenAI API key, or None if there isn't one.

    Locally: OPENAI_API_KEY from .env (or the environment).
    On App Engine: the latest version of the Secret Manager secret named in
    OPENAI_SECRET_NAME, read once and cached.
    """
    global _openai_key
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        return key
    if _openai_key:
        return _openai_key
    if ON_APP_ENGINE:
        try:
            # Imported here so local runs never need the Secret Manager library.
            from google.cloud import secretmanager
            name = (f"projects/{os.environ['GOOGLE_CLOUD_PROJECT']}/secrets/"
                    f"{os.environ['OPENAI_SECRET_NAME']}/versions/latest")
            response = secretmanager.SecretManagerServiceClient().access_secret_version(name=name)
            _openai_key = response.payload.data.decode("utf-8").strip()
            return _openai_key
        except Exception:
            app.logger.exception("Couldn't read the OpenAI key from Secret Manager.")
    app.logger.warning("No OpenAI key: set OPENAI_API_KEY in .env (local) or the "
                       "Secret Manager secret (App Engine). /chat will return 503.")
    return None


# ---- Firebase Admin SDK ----------------------------------------------------
# Flask, not the browser, writes ping counters. The Admin SDK bypasses
# firestore.rules, which is why the rules can deny those writes to every client.
#
# Locally: the service account key IS a secret (full admin access to the project), unlike
# the web apiKey in js/firebase.js. It stays out of Git (see .gitignore).
# Get one from Firebase console > Project settings > Service accounts > Generate new
# private key, and set its path as FIREBASE_SERVICE_ACCOUNT_PATH in .env (see .env.example).
#
# If neither setup works, log why and keep db = None: lookups still work, pings just aren't saved.
db = None
key_path = os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH")
try:
    if key_path and os.path.isfile(key_path):
        firebase_admin.initialize_app(credentials.Certificate(key_path))
        db = firestore.client()
    elif ON_APP_ENGINE:
        # No key file in the cloud: this uses App Engine's built-in service account
        # (Application Default Credentials). projectId is required because App Engine's
        # own project (searchbook-cs310-515614) is not the Firebase project
        # (searchbook-cs310). Both verify_id_token and firestore.client() use it.
        firebase_admin.initialize_app(options={"projectId": os.environ["FIREBASE_PROJECT_ID"]})
        db = firestore.client()
    else:
        app.logger.error("Firebase Admin not configured: FIREBASE_SERVICE_ACCOUNT_PATH in .env "
                         "is missing or wrong (see .env.example). Pings won't be saved.")
except Exception:
    db = None
    app.logger.exception("Firebase Admin failed to start; pings won't be saved.")

FIBER_KM_PER_MS = 200 # Speed of Fiber optic

# Built on the first /chat request (see get_openai_client), so the rest of the site
# starts and works even without an OpenAI key.
_openai_client = None
CHAT_MODEL = "gpt-6-luna"


def get_openai_client():
    """Return the OpenAI client, creating it the first time. None if there's no key.

    Two threads could both create it at the same moment; that only builds one
    extra client, so no lock is needed.
    """
    global _openai_client
    if _openai_client is None:
        key = get_openai_key()
        if key:
            _openai_client = OpenAI(api_key=key)
    return _openai_client

SYSTEM_PROMPT = """You are the operator for SearchBook, a Telephone & Packet Directory
website that looks up a domain's IP address, the physical location of its server,
and the round-trip time of a ping. Help visitors understand networking terms
(DNS, IP addresses, ping, latency, geolocation, CDNs) and their search results.
Use plain language and short answers, two to four sentences. Use the phonebook and
telephone metaphor when it helps. If asked about something unrelated to the
internet, DNS, or this site, politely steer back to those topics."""

def clean_domain(text):
    """'HTTPS://www.Example.com:8080/a/?q=1' -> 'www.example.com'.

    Lowercase, then drop the scheme, then cut at the first / : ? or # to drop the
    path, port, query and trailing slash.
    """
    text = text.strip().lower().split("://", 1)[-1]
    return re.split(r"[/:?#]", text)[0]


# ---- Static files ------------------------------------------------------------
# Only these are served. Everything else (.env, secrets/, backend.py, app.yaml,
# requirements.txt, tests/, ...) gets a 404.
STATIC_FOLDERS = ("js", "styles", "images", "web_src")
STATIC_ROOT_FILES = ("index.html", "JavaScript.js")


@app.route("/")
def home():
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/<path:path>")
def static_file(path):
    """Serve an allowed file. Flask's other routes (/lookup, /chat, ...) match first."""
    # Reject "..", "." and backslashes before checking the allowlist. send_from_directory
    # only blocks paths that leave the project folder, so "js/../.env" would otherwise
    # pass the "js" check and then resolve to the project's .env file.
    if "\\" in path or posixpath.normpath(path) != path:
        abort(404)
    folder = path.split("/", 1)[0]
    if path in STATIC_ROOT_FILES or (folder in STATIC_FOLDERS and "/" in path):
        # send_from_directory 404s on missing files.
        return send_from_directory(BASE_DIR, path)
    abort(404)


# ---- Per-user ping tracking + leaderboard ----------------------------------
# Signed-in lookups update users/{uid} (private) AND leaderboard/{uid} (public copy with
# just the username and the two counters, because users/{uid} also holds the email).
# Only Flask writes these (Admin SDK); firestore.rules block browsers from changing them.

LEADERBOARD_LIMIT = 10   # rows shown on the main page; the totals still count everyone

def current_uid():
    """Return the signed-in user's Firebase uid, or None if logged out.

    JavaScript.js sends "Authorization: Bearer <ID token>"; we verify it with Firebase.
    A missing or bad token, or db being None, counts as logged out (return None),
    so a token problem never breaks the lookup itself.
    """
    if db is None:
        return None
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    try:
        return auth.verify_id_token(header[len("Bearer "):])["uid"]
    except Exception:
        app.logger.warning("Ignoring an invalid or expired ID token.")
        return None


def record_user_ping(uid, fiber_km):
    """Credit one lookup to users/{uid} and leaderboard/{uid}.

    Only when users/{uid} exists (the profile is finished):
      - pingsSent        += 1                     (always, even if the ping failed)
      - totalDistanceKm  += fiber_km, or 0 when the ping got no reply (fiber_km is None)
    firestore.Increment() makes Firestore add on its side, so two lookups at once can't
    overwrite each other. Distance is stored in km only; pages convert to miles for display.
    """
    user_ref = db.collection("users").document(uid)
    user = user_ref.get()
    if not user.exists:
        return

    km = fiber_km or 0
    batch = db.batch()   # both writes succeed together or not at all
    batch.update(user_ref, {
        "pingsSent": firestore.Increment(1),
        "totalDistanceKm": firestore.Increment(km),
    })
    # merge=True creates leaderboard/{uid} on the user's first ping and adds to it after that.
    # Usernames can't change (firestore.rules), so copying it each time is safe.
    batch.set(db.collection("leaderboard").document(uid), {
        "username": user.to_dict().get("username"),
        "pingsSent": firestore.Increment(1),
        "totalDistanceKm": firestore.Increment(km),
    }, merge=True)
    batch.commit()


def tcp_rtt_ms(ip):
    """Round-trip time to ip in ms (2 decimals), or None if it can't be reached.

    App Engine blocks ICMP, so instead of a real ping this times a TCP connection to
    port 443, then port 80. A TCP handshake takes about one round trip (SYN out,
    SYN-ACK back), so this approximates the ICMP ping time.
    """
    for port in (443, 80):
        try:
            start = time.perf_counter()
            with socket.create_connection((ip, port), timeout=3):
                elapsed_ms = (time.perf_counter() - start) * 1000
            return round(elapsed_ms, 2)
        except OSError:
            continue
    return None


@app.route("/lookup")
def lookup():
    start = time.perf_counter()

    domain = clean_domain(request.args.get("domain", ""))
    if not domain:
        return jsonify(error="Please enter a domain."), 400

    # 1. DNS
    try:
        ip = socket.gethostbyname(domain)
    except socket.gaierror:
        return jsonify(error=f"Couldn't find '{domain}'. Check the spelling."), 404

    # 2. Ping (timed with a TCP connection, see tcp_rtt_ms)
    rtt_ms = tcp_rtt_ms(ip)
    if not rtt_ms:
        rtt_ms = None
        fiber_km = None
    else:
        fiber_km = round(rtt_ms / 2 * FIBER_KM_PER_MS)

    # 3. Server location
    try:
        geo = requests.get(f"http://ip-api.com/json/{ip}", timeout=5).json()
    except requests.RequestException:
        geo = {}

    # 4. Credit the ping to the signed-in user. A failed save is only logged, so it
    # never hides the lookup result from the user.
    try:
        uid = current_uid()
        if uid:
            record_user_ping(uid, fiber_km)
    except Exception:
        app.logger.exception("Couldn't save this ping to the leaderboard.")

    return jsonify(
        domain=domain,
        ip=ip,
        city=geo.get("city"),
        region=geo.get("regionName"),
        country=geo.get("country"),
        isp=geo.get("isp"),
        lat=geo.get("lat"),
        lon=geo.get("lon"),
        ping_ms=rtt_ms,
        fiber_km=fiber_km,
        fiber_miles=round(fiber_km * 0.621) if fiber_km else None,
        lookup_time_ms=round((time.perf_counter() - start) * 1000),
    )

@app.route("/leaderboard")
def leaderboard():
    """Standings for the main page: ?sort=pings (default) or ?sort=distance."""
    sort = request.args.get("sort", "pings")
    if sort not in ("pings", "distance"):
        return jsonify(error="sort must be 'pings' or 'distance'."), 400
    if db is None:
        return jsonify(error="The leaderboard is unavailable right now."), 503

    try:
        rows = [doc.to_dict() for doc in db.collection("leaderboard").stream()]
    except Exception:
        app.logger.exception("Couldn't read the leaderboard.")
        return jsonify(error="The leaderboard is unavailable right now."), 503

    entries = [{
        "username": row.get("username") or "unknown",
        "pingsSent": int(row.get("pingsSent") or 0),
        "totalDistanceKm": row.get("totalDistanceKm") or 0,
    } for row in rows]

    # Sort by the chosen column, then the other column, then name, so ties are stable.
    first, second = (("pingsSent", "totalDistanceKm") if sort == "pings"
                     else ("totalDistanceKm", "pingsSent"))
    entries.sort(key=lambda e: (-e[first], -e[second], e["username"].lower()))

    totals = {  # everyone on the board, not just the rows shown
        "users": len(entries),
        "pingsSent": sum(e["pingsSent"] for e in entries),
        "totalDistanceKm": sum(e["totalDistanceKm"] for e in entries),
    }
    top = entries[:LEADERBOARD_LIMIT]
    for rank, entry in enumerate(top, start=1):
        entry["rank"] = rank
    return jsonify(sort=sort, entries=top, totals=totals)


@app.route("/api/client-geo")
def client_geo():
    """Approximate location of the visitor, for the Stats page (js/netstats.js).

    The visitor's IP is passed to ip-api on purpose: this request comes from our
    server, so on App Engine ip-api would otherwise locate Google's server instead
    of the visitor.
    """
    # App Engine's front end puts the visitor's IP first in X-Forwarded-For.
    forwarded = request.headers.get("X-Forwarded-For", "")
    client_ip = forwarded.split(",")[0].strip() or request.remote_addr

    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return jsonify(error="Couldn't tell where you're connecting from."), 400

    # A private or loopback address (a local run sees 127.0.0.1) means the visitor is
    # on this machine's network. Asking ip-api with no IP makes it locate this
    # machine's public IP, which locally is the user's real location.
    target = "" if (ip.is_private or ip.is_loopback) else str(ip)
    try:
        data = requests.get(f"http://ip-api.com/json/{target}",
                            params={"fields": "status,message,lat,lon,city,country"},
                            timeout=5).json()
    except (requests.RequestException, ValueError):
        return jsonify(error="The location service is unavailable right now."), 502
    if data.get("status") != "success":
        return jsonify(error="Couldn't find your location."), 502

    return jsonify(status="success", lat=data.get("lat"), lon=data.get("lon"),
                   city=data.get("city"), country=data.get("country"))


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    history = data.get("messages", [])
    #request to get JSON
 
    # Keep only the last 10 turns and cap length, to limit cost and abuse.
    messages = [
        {"role": m["role"], "content": str(m.get("content", ""))[:1000]}
        for m in history[-10:]
        if m.get("role") in ("user", "assistant")
    ]
    if not messages or messages[-1]["role"] != "user":
        return jsonify(error="Send a message first."), 400

    #create chat bot
    client = get_openai_client()
    if client is None:
        return jsonify(error="The operator is unavailable right now."), 503

    try:
        response = client.chat.completions.create(
            model=CHAT_MODEL,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}] + messages,
            max_completion_tokens=300,
        )
        return jsonify(reply=response.choices[0].message.content)
    except Exception as exc:
        app.logger.exception("OpenAI error")
        return jsonify(error="The operator is unavailable. Try again shortly."), 502


 

# Local runs only (python backend.py). Debug mode never runs on App Engine: gunicorn
# imports `app` from this module, so __name__ isn't "__main__" and this block is skipped.
if __name__ == "__main__":
    app.run(debug=True)