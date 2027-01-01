"""Two local sandbox principals. No public registration or client-selected roles."""
import hashlib
import json
import secrets
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from backend.storage.repository import cache

router = APIRouter()
USERS = Path("runtime/keys/accounts.json")
COOKIE = "mdlev_session"
HOME = {"borrower": "/apply", "verifier": "/"}


def digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def provision():
    users, passwords = {}, {}
    for role in HOME:
        salt = secrets.token_hex(16)
        passwords[role] = secrets.token_urlsafe(12)
        users[role] = {"salt": salt, "hash": digest(passwords[role], salt)}
    USERS.parent.mkdir(parents=True, exist_ok=True)
    with USERS.open("x", encoding="utf8") as out:
        json.dump(users, out)
    return passwords


class Login(BaseModel):
    username: str = Field(max_length=40)
    password: str = Field(max_length=128)


@router.get("/login")
def login_form():
    return FileResponse(Path(__file__).resolve().parents[1] / "frontend/login.html")


@router.post("/login")
def login(data: Login, request: Request):
    if not USERS.is_file():
        raise HTTPException(503, "Initialize accounts with python -m backend.auth")
    users = json.loads(USERS.read_text())
    role = data.username.strip().lower()
    user = users.get(role, users["borrower"])
    client = cache()
    counter = "mdlev:attempts:" + request.client.host
    if client.incr(counter) == 1:
        client.expire(counter, 60)
    if int(client.get(counter) or 0) > 12:
        raise HTTPException(429, "Wait a minute before trying again.")
    if not secrets.compare_digest(digest(data.password, user["salt"]), user["hash"]) or role not in HOME:
        raise HTTPException(401, "Incorrect username or password.")
    client.delete(counter)
    old = request.cookies.get(COOKIE)
    if old:
        client.delete("mdlev:session:"+old)
    token = secrets.token_urlsafe(32)
    client.set("mdlev:session:"+token, role, ex=3600)
    response = JSONResponse({"home": HOME[role]})
    response.set_cookie(COOKIE, token, max_age=3600, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
    return response


@router.post("/logout")
def logout(request: Request):
    cache().delete("mdlev:session:"+request.cookies.get(COOKIE, ""))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE)
    return response


async def authorize(request, call_next):
    path = request.url.path
    if request.method not in ("GET", "HEAD") and (
        request.headers.get("origin") != str(request.base_url).rstrip("/")
        or request.headers.get("x-mdlev") != "browser"
    ):
        return JSONResponse({"detail":"Same-origin browser request required."}, 403)
    try:
        if path not in ("/login", "/logout") and not path.startswith("/assets/"):
            token = request.cookies.get(COOKIE)
            value = cache().get("mdlev:session:"+token) if token else None
            role = value.decode() if value else None
            if role not in HOME:
                if path in ("/", "/apply"):
                    return RedirectResponse("/login", 303)
                return JSONResponse({"detail":"Sign in first."}, 401)
            required = "borrower" if path == "/apply" or path.startswith("/flow/") else "verifier"
            if role != required and path != "/policies":
                if path in ("/", "/apply"):
                    return RedirectResponse(HOME[role], 303)
                return JSONResponse({"detail":"Access denied for this role."}, 403)
        return await call_next(request)
    except RedisError:
        return JSONResponse({"detail":"Start Docker and Redis, then retry."}, 503)


if __name__ == "__main__":
    if USERS.exists():
        raise SystemExit("Accounts already exist. Keeping existing passwords.")
    for name, password in provision().items():
        print(name, password)

