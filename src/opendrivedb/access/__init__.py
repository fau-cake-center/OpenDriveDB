"""Authentication, grants, signed URLs and audit (BUILD-SPEC §2 rule 6, Phase 5).

FAU decides the real identity provider (Q4). The code depends only on the ``AuthProvider`` protocol;
``StaticTokenProvider`` is for development and ``OIDCProvider`` is a stub to be completed for FAU SSO.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import AccessAudit, AccessGrant


@dataclass(frozen=True)
class Subject:
    id: str
    provider: str


class AuthError(Exception):
    pass


class AuthProvider(Protocol):
    name: str

    def authenticate(self, authorization: str | None) -> Subject: ...


log = logging.getLogger("opendrivedb.access")


def is_placeholder_secret(value: str) -> bool:
    return not value or "change-me" in value.lower() or "changeme" in value.lower()


def effective_signing_key(configured: str) -> str:
    """The configured HMAC key, or a random per-process key if it is missing or a placeholder.

    A random key is safe (signed URLs simply stop working after a restart) whereas a published default
    would let anyone forge media URLs.
    """
    if is_placeholder_secret(configured) or len(configured) < 32:
        log.warning("ODDB_SIGNING_KEY is unset, a placeholder or shorter than 32 chars: using a random "
                    "per-process key (signed URLs will not survive a restart)")
        return secrets.token_urlsafe(32)
    return configured


class StaticTokenProvider:
    """``ODDB_API_TOKENS="tok1=alice,tok2=annotate-service"``. Development only."""

    name = "static"

    MIN_TOKEN_LEN = 16

    def __init__(self, spec: str):
        self.tokens: dict[str, str] = {}
        for part in filter(None, (p.strip() for p in spec.split(","))):
            tok, _, subj = part.partition("=")
            if not (tok and subj):
                continue
            if is_placeholder_secret(tok) or len(tok) < self.MIN_TOKEN_LEN:
                # never log the token itself
                log.warning("ignoring weak or placeholder API token for subject %r (need >= %d random chars)",
                            subj, self.MIN_TOKEN_LEN)
                continue
            self.tokens[tok] = subj

    def authenticate(self, authorization: str | None) -> Subject:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise AuthError("missing bearer token")
        tok = authorization.split(" ", 1)[1].strip()
        for known, subj in self.tokens.items():
            if hmac.compare_digest(tok.encode(), known.encode()):
                return Subject(id=subj, provider=self.name)
        raise AuthError("invalid token")


class OIDCProvider:
    """Placeholder for FAU SSO (OIDC/SAML). Validate the ID/access token against the IdP's JWKS here."""

    name = "oidc"

    def authenticate(self, authorization: str | None) -> Subject:  # pragma: no cover - not configured
        raise AuthError("OIDC provider not configured (BUILD-SPEC Q4)")


def provider_from_settings(kind: str, tokens: str) -> AuthProvider:
    if kind == "static":
        return StaticTokenProvider(tokens)
    if kind == "oidc":
        return OIDCProvider()
    raise ValueError(f"unknown auth provider {kind!r}")


# ---- grants --------------------------------------------------------------------------------------
def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(x: dt.datetime) -> dt.datetime:
    return x if x.tzinfo else x.replace(tzinfo=dt.timezone.utc)


def grant(session: Session, subject: str, scope: str, hours: float, granted_by: str) -> AccessGrant:
    g = AccessGrant(subject=subject, scope=scope, granted_by=granted_by,
                    expires_at=_now() + dt.timedelta(hours=hours))
    session.add(g)
    session.commit()
    return g


def revoke(session: Session, grant_id: str) -> bool:
    g = session.get(AccessGrant, grant_id)
    if g is None:
        return False
    g.revoked_at = _now()
    session.commit()
    return True


def has_access(session: Session, subject: str, scope: str) -> bool:
    """``dataset:full`` implies every narrower scope."""
    now = _now()
    for g in session.scalars(select(AccessGrant).where(AccessGrant.subject == subject)).all():
        if g.revoked_at is not None or _aware(g.expires_at) <= now:
            continue
        if g.scope in (scope, "dataset:full"):
            return True
    return False


def audit(session: Session, subject: str | None, action: str, target: str | None, ip: str | None, ok: bool):
    session.add(AccessAudit(subject=subject, action=action, target=target, ip=ip, ok=ok))
    session.commit()


# ---- signed URLs ---------------------------------------------------------------------------------
def sign(key: str, path: str, subject: str, ttl_s: int) -> dict[str, str]:
    exp = str(int(time.time()) + ttl_s)
    msg = f"{path}|{subject}|{exp}".encode()
    sig = base64.urlsafe_b64encode(hmac.new(key.encode(), msg, hashlib.sha256).digest()).decode().rstrip("=")
    return {"exp": exp, "sub": subject, "sig": sig}


def verify_signature(key: str, path: str, subject: str, exp: str, sig: str) -> bool:
    try:
        if int(exp) < time.time():
            return False
    except ValueError:
        return False
    msg = f"{path}|{subject}|{exp}".encode()
    good = base64.urlsafe_b64encode(hmac.new(key.encode(), msg, hashlib.sha256).digest()).decode().rstrip("=")
    return hmac.compare_digest(good, sig)
