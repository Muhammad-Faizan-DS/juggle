"""Lets a connected AI app in, without ever giving it the person's password (OAuth 2.1).

1. The app introduces itself and gets a signed id, so nothing about it has to be stored.
2. The person presses Allow, and the app gets a one-time code.
3. The app swaps the code for two keys: a short one to use Juggle and a long one to renew.
"""
import base64
import hashlib
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from flask import current_app
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import delete, or_, select

from ..extensions import db
from ..models import AiConnection
from ..models.base import utc_now

READ, WRITE = "plan:read", "plan:write"
CODE_LIFE = timedelta(minutes=5)
KEY_LIFE = timedelta(hours=1)
UNUSED_LIFE = timedelta(days=60)  # after this long without a visit, the app must ask again
RETRY_TIME = timedelta(minutes=1)
SEEN_EVERY = timedelta(minutes=5)
MAX_ADDRESSES = 10
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
DESKTOP_APPS = ("cursor",)  # address schemes that open an app instead of a web page
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")


class AccessError(Exception):
    """`code` is one of the error names in the OAuth standard."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def fingerprint(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


# --- 1. The app introduces itself ----------------------------------------------------


def signer():
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="ai-app")


def is_safe_address(address):
    """Where people may be sent back to: https, this computer, or a known desktop app."""
    if not isinstance(address, str) or len(address) > 500 or re.search(r"[\s\x00-\x1f\\#]", address):
        return False
    try:
        parts = urlsplit(address)
        host = parts.hostname
    except ValueError:
        return False
    if not host or "@" in parts.netloc:
        return False
    return parts.scheme in ("https", *DESKTOP_APPS) or (
        parts.scheme == "http" and host in LOCAL_HOSTS
    )


def introduce(name, addresses):
    """Give an app its id. The id itself holds the name and addresses, signed by us."""
    if not isinstance(addresses, list) or not 0 < len(addresses) <= MAX_ADDRESSES:
        raise AccessError("invalid_redirect_uri", "Send between 1 and 10 redirect addresses.")
    if not all(is_safe_address(address) for address in addresses):
        raise AccessError("invalid_redirect_uri", "Redirect addresses must use https or localhost.")
    name = " ".join(name.replace("\0", "").split())[:60] if isinstance(name, str) else ""
    return signer().dumps({"name": name or "An AI app", "back": addresses})


def read_app(client_id):
    try:
        return signer().loads(client_id or "")
    except BadSignature:
        raise AccessError("invalid_client", "Juggle does not know this app.") from None


def without_port(address):
    parts = urlsplit(address)
    return parts.scheme, parts.hostname, parts.path, parts.query


def knows_address(app, address):
    """The address must match exactly. Only the port on this computer may differ."""
    if address in app["back"]:
        return True
    if not is_safe_address(address) or urlsplit(address).hostname not in LOCAL_HOSTS:
        return False
    return without_port(address) in [without_port(known) for known in app["back"]]


# --- 2. The person presses Allow -----------------------------------------------------


def allow(user, client_id, address, challenge, can_change):
    """Returns the one-time code. The caller commits."""
    clear_old(user)
    code = secrets.token_urlsafe(32)
    db.session.add(AiConnection(
        user_id=user.id, app_name=read_app(client_id)["name"], client_hash=fingerprint(client_id),
        can_change=can_change, code_hash=fingerprint(code), code_challenge=challenge,
        redirect_uri=address, expires_at=utc_now() + CODE_LIFE,
    ))
    return code


def clear_old(user):
    """Remove codes nobody collected and connections nobody used for a long time."""
    now = utc_now()
    db.session.execute(delete(AiConnection).where(AiConnection.user_id == user.id, or_(
        AiConnection.access_hash.is_(None) & (AiConnection.expires_at < now),
        AiConnection.expires_at < now - UNUSED_LIFE,
    )))


def connections(user):
    return db.session.scalars(
        select(AiConnection)
        .where(AiConnection.user_id == user.id, AiConnection.access_hash.is_not(None))
        .order_by(AiConnection.id.desc())
    ).all()


# --- 3. The app collects and renews its keys -----------------------------------------


def find_locked(condition):
    """Locked, so the same code or key cannot be used twice at the same moment."""
    return db.session.scalar(select(AiConnection).where(condition).with_for_update())


def swap_code(client_id, code, verifier, address=None):
    link = find_locked(AiConnection.code_hash == fingerprint(code))
    digest = hashlib.sha256(verifier.encode()).digest()
    proof = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    if (
        link is None or link.expires_at < utc_now() or link.client_hash != fingerprint(client_id)
        or not secrets.compare_digest(link.code_challenge, proof)
        or (address and address != link.redirect_uri)
    ):
        raise AccessError("invalid_grant", "This code is wrong, used or too old.")
    link.code_hash = link.code_challenge = link.redirect_uri = None
    return new_keys(link)


def renew(client_id, refresh_key):
    mark, now = fingerprint(refresh_key), utc_now()
    link = find_locked(AiConnection.refresh_hash == mark)
    if link and link.client_hash == fingerprint(client_id) and link.expires_at > now - UNUSED_LIFE:
        link.old_refresh_hash = mark
        return new_keys(link)
    copied = find_locked(AiConnection.old_refresh_hash == mark)
    if copied and copied.expires_at < now + KEY_LIFE - RETRY_TIME:
        # A used key came back later, so someone may have copied it. Shut the connection.
        db.session.delete(copied)
        db.session.commit()
    raise AccessError("invalid_grant", "Please connect this app again.")


def new_keys(link):
    access_key, refresh_key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    link.access_hash, link.refresh_hash = fingerprint(access_key), fingerprint(refresh_key)
    link.expires_at = utc_now() + KEY_LIFE
    db.session.commit()
    return {
        "access_token": access_key, "token_type": "Bearer", "refresh_token": refresh_key,
        "expires_in": int(KEY_LIFE.total_seconds()),
        "scope": f"{READ} {WRITE}" if link.can_change else READ,
    }


def open_with(access_key):
    """The connection this key belongs to, or None."""
    now = utc_now()
    link = db.session.scalar(select(AiConnection).where(
        AiConnection.access_hash == fingerprint(access_key), AiConnection.expires_at > now
    ))
    if link and (link.last_used_at is None or link.last_used_at < now - SEEN_EVERY):
        link.last_used_at = now
        db.session.commit()
    return link
