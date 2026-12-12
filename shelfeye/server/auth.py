"""User accounts for the dashboard: register, log in, log out, change name and email.

Accounts and sessions live in MongoDB (see db.py). Passwords are hashed with
scrypt. A login creates a random session token that is kept in an httpOnly
cookie; only its SHA-256 hash is stored.
"""
import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from db import database

COOKIE_NAME = "shelfeye_session"
SESSION_DAYS = 30
MIN_PASSWORD_LENGTH = 15
SECURE_COOKIES = os.environ.get("SHELFEYE_SECURE_COOKIES") != "0"
ACCESS_ADMIN_IDS = {value.strip().lower() for value in os.environ.get("SHELFEYE_ACCESS_ADMIN_IDS", "").split(",")}
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

router = APIRouter(prefix="/api/auth")

# Shared by all shelf cameras; set the same value on the server and on each Pi.
DEVICE_TOKEN = os.environ.get("SHELFEYE_DEVICE_TOKEN", "")


def check_device_token(authorization):
    """For routes only the shelf cameras call."""
    if not DEVICE_TOKEN or not secrets.compare_digest(authorization.encode(), f"Bearer {DEVICE_TOKEN}".encode()):
        raise HTTPException(status_code=401, detail="Invalid device token")


class RegisterBody(BaseModel):
    name: str = Field(max_length=80)
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024, repr=False)


class LoginBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024, repr=False)


class AccountBody(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    email: str | None = Field(default=None, max_length=254)
    current_password: str | None = Field(default=None, max_length=1024, repr=False)


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
    return secrets.compare_digest(digest.hex(), digest_hex)


_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc)


def public_user(user):
    """The fields the dashboard may see."""
    user_id = str(user["_id"])
    return {"id": user_id, "name": user["name"], "email": user["email"],
            "access_admin": user_id in ACCESS_ADMIN_IDS}


def find_user_by_email(email):
    return database().users.find_one({"email": email.strip().lower()})


def _start_session(response, user_id):
    token = secrets.token_urlsafe(32)
    database().sessions.insert_one(
        {"_id": _token_hash(token), "user_id": user_id, "expires_at": _now() + timedelta(days=SESSION_DAYS)}
    )
    response.set_cookie(
        COOKIE_NAME, token, max_age=SESSION_DAYS * 86400, httponly=True, secure=SECURE_COOKIES,
        samesite="lax", path="/"
    )


def current_user(shelfeye_session: str | None = Cookie(None)):
    """Dependency for routes that need a logged-in user."""
    if not shelfeye_session or len(shelfeye_session) != 43:
        raise HTTPException(status_code=401, detail="Please log in")
    db = database()
    session = db.sessions.find_one({"_id": _token_hash(shelfeye_session)})
    user = None
    if session and session["expires_at"] > _now():
        try:
            user = db.users.find_one({"_id": ObjectId(session["user_id"])})
        except (InvalidId, TypeError):
            pass
    if not user:
        raise HTTPException(status_code=401, detail="Your session has expired, please log in again")
    return public_user(user)


def require_access_admin(user=Depends(current_user)):
    if not user["access_admin"]:
        raise HTTPException(status_code=403, detail="Administrator access required")
    return user


def limit_auth_attempts(bucket, key, maximum):
    """Count requests in shared ten-minute windows, including requests that fail."""
    now = int(_now().timestamp())
    expires = (now // 600 + 1) * 600
    try:
        database().auth_attempts.update_one(
            {"_id": _token_hash(f"{bucket}:{expires}:{key}"), "count": {"$lt": maximum}},
            {"$inc": {"count": 1}, "$setOnInsert": {"expires_at": datetime.fromtimestamp(expires, timezone.utc)}},
            upsert=True,
        )
    except DuplicateKeyError:
        raise HTTPException(status_code=429, detail="Too many attempts. Please try again later.",
                            headers={"Retry-After": str(expires - now)})


@router.post("/register", status_code=201)
def register(body: RegisterBody, request: Request, response: Response):
    limit_auth_attempts("signup", request.client.host if request.client else "", 10)
    name = body.name.strip()
    email = body.email.strip().lower()
    if not name:
        raise HTTPException(status_code=400, detail="Please enter your name")
    if not EMAIL_PATTERN.match(email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address")
    if len(body.password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(status_code=400, detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters")

    user = {
        "name": name,
        "email": email,
        "password_hash": hash_password(body.password),
        "created_at": _now().isoformat(timespec="seconds"),
    }
    try:
        database().users.insert_one(user)  # sets user["_id"]
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    _start_session(response, str(user["_id"]))
    return public_user(user)


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    email = body.email.strip().lower()
    limit_auth_attempts("login-address", request.client.host if request.client else "", 60)
    limit_auth_attempts("login-email", email, 10)
    user = find_user_by_email(email)
    # Same message either way, so the form doesn't reveal which emails have accounts.
    valid = verify_password(body.password, user["password_hash"] if user else _DUMMY_PASSWORD_HASH)
    if not valid or not user:
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    _start_session(response, str(user["_id"]))
    return public_user(user)


@router.post("/logout")
def logout(response: Response, shelfeye_session: str | None = Cookie(None)):
    if shelfeye_session:
        database().sessions.delete_one({"_id": _token_hash(shelfeye_session)})
    response.delete_cookie(COOKIE_NAME, path="/", secure=SECURE_COOKIES, httponly=True, samesite="lax")
    return {"status": "ok"}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return user


@router.patch("/me")
def update_me(body: AccountBody, user: dict = Depends(current_user)):
    """Change the signed-in user's name and/or email. Changing the email (which is
    what logs in and receives password resets) needs the current password."""
    db = database()
    account = db.users.find_one({"_id": ObjectId(user["id"])})
    changes = {}
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Please enter your name")
        if len(name) > 80:
            raise HTTPException(status_code=400, detail="Please use a shorter name (up to 80 characters)")
        if name != account["name"]:
            changes["name"] = name
    if body.email is not None:
        email = body.email.strip().lower()
        if not EMAIL_PATTERN.match(email):
            raise HTTPException(status_code=400, detail="Please enter a valid email address")
        if email != account["email"]:
            # 403, not 401: the session is fine, the password isn't.
            if not body.current_password:
                raise HTTPException(status_code=403, detail="Please enter your current password to change your email")
            if not verify_password(body.current_password, account["password_hash"]):
                raise HTTPException(status_code=403, detail="Your current password is incorrect")
            changes["email"] = email
    if changes:
        try:
            db.users.update_one({"_id": account["_id"]}, {"$set": changes})
        except DuplicateKeyError:
            raise HTTPException(status_code=409, detail="An account with this email already exists")
        if "email" in changes:  # reset links already sent to the old address stop working
            db.password_resets.delete_many({"user_id": str(account["_id"])})
        account.update(changes)
    return public_user(account)
