"""Roles, permissions and audit. The API enforces these; the UI only follows them."""

import logging
import ssl
import threading
import time
from dataclasses import dataclass, field

from fastapi import Depends, Request
from ldap3 import NONE, Connection, Server, Tls
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars
from sqlalchemy import select
from sqlalchemy.orm import Session

from dps.core.db import db
from dps.core.errors import ApiError
from dps.core.identity import Identity, current_identity
from dps.core.models import AuditEvent, Notification, RoleMapping
from dps.core.settings import Settings

log = logging.getLogger("dps.access")

ADMIN, ENGINEER, STEWARD, OWNER = "platform_admin", "data_engineer", "steward", "product_owner"
CONSUMER = "consumer"  # everyone who can sign in: the marketplace and access requests
ROLES = (ADMIN, ENGINEER, STEWARD, OWNER)

# An administrator may do everything. Engineers create, stewards review and approve, owners publish.
PERMISSIONS: dict[str, set[str]] = {
    "admin": {ADMIN},
    "audit.read": {ADMIN},
    "catalog.read": {ADMIN, ENGINEER, STEWARD, OWNER},
    "asset.register": {ADMIN, ENGINEER},
    "lineage.manage": {ADMIN, ENGINEER},
    "product.edit": {ADMIN, ENGINEER},
    "enrichment.run": {ADMIN, ENGINEER, STEWARD},
    "metadata.review": {ADMIN, ENGINEER, STEWARD},
    "semantics.propose": {ADMIN, ENGINEER, STEWARD},
    "semantics.approve": {ADMIN, STEWARD},
    "approval.decide": {ADMIN, STEWARD, OWNER},  # an owner only where an approval step names the business owner
    "product.publish": {ADMIN, OWNER},
}


@dataclass(frozen=True)
class Principal:
    username: str
    grants: frozenset[tuple[str, str]]  # (role, domain); blank domain means every domain
    groups: frozenset[str] = frozenset()
    request_id: str = ""
    roles_verified: bool = True

    @property
    def roles(self) -> set[str]:
        return {role for role, _ in self.grants}

    def has_role(self, role: str, domain: str | None = None) -> bool:
        """With a domain, a grant limited to another domain does not count."""
        return any(r == role and (not d or not domain or d == domain) for r, d in self.grants)

    def can(self, permission: str, domain: str | None = None) -> bool:
        return any(self.has_role(role, domain) for role in PERMISSIONS[permission])

    def require(self, permission: str, domain: str | None = None) -> None:
        if not self.can(permission, domain):
            raise ApiError(403, "not_allowed", "You do not have permission to do this.")


@dataclass
class GroupDirectory:
    """Finds a user's AD groups. Nested groups are handled by the group filter."""

    settings: Settings
    _cache: dict[str, tuple[float, frozenset[str]]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def groups(self, username: str) -> frozenset[str] | None:
        """None means the directory could not be reached and nothing recent is cached."""
        now = time.monotonic()
        with self._lock:
            found = self._cache.get(username)
        if found and now - found[0] < self.settings.role_cache_seconds:
            return found[1]
        try:
            groups = self.lookup(username)
        except LDAPException as exc:
            log.error("directory lookup failed: %s", type(exc).__name__)
            return None
        with self._lock:
            self._cache[username] = (now, groups)
        return groups

    def lookup(self, username: str) -> frozenset[str]:
        s = self.settings
        ca = str(s.ca_bundle) if s.ca_bundle else None
        tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=ca) if s.ldap_url.startswith("ldaps://") else None
        server = Server(s.ldap_url, get_info=NONE, tls=tls, connect_timeout=5)
        password = s.ldap_bind_password.get_secret_value()
        with Connection(server, s.ldap_bind_dn, password, auto_bind=True, receive_timeout=10, read_only=True) as c:
            c.search(s.ldap_user_base, s.ldap_user_filter.format(user=escape_filter_chars(username)))
            users = [e["dn"] for e in c.response if e["type"] == "searchResEntry"]
            if len(users) != 1:
                return frozenset()
            c.search(s.ldap_group_base, s.ldap_group_filter.format(dn=escape_filter_chars(users[0])), attributes=["cn"])
            names = [e["attributes"]["cn"] for e in c.response if e["type"] == "searchResEntry"]
        return frozenset(n[0] if isinstance(n, list) else n for n in names)


def build_principal(session: Session, directory: GroupDirectory, username: str, request_id: str = "") -> Principal:
    groups = directory.groups(username)
    grants = {(CONSUMER, "")}
    if groups:
        rows = session.scalars(select(RoleMapping).where(RoleMapping.group_name.in_(groups)))
        grants |= {(m.role, m.domain) for m in rows}
        if directory.settings.bootstrap_admin_group in groups:
            grants.add((ADMIN, ""))
    # If the directory is down, the user keeps consumer browsing only.
    return Principal(username, frozenset(grants), groups or frozenset(), request_id, groups is not None)


def current_user(
    request: Request,
    identity: Identity = Depends(current_identity),
    session: Session = Depends(db, scope="function"),
) -> Principal:
    return build_principal(session, request.app.state.directory, identity.username, request.state.request_id)


def needs(permission: str):
    def check(user: Principal = Depends(current_user)) -> Principal:
        user.require(permission)
        return user

    return check


def audit(session: Session, user: Principal, action: str, object_type: str, object_id: str = "", **summary) -> None:
    """Saved in the same transaction as the change it describes. Never pass secrets or prompts."""
    session.add(
        AuditEvent(
            username=user.username,
            roles=sorted(user.roles),
            action=action,
            object_type=object_type,
            object_id=str(object_id),
            request_id=user.request_id,
            summary=summary,
        )
    )


def notify(session: Session, usernames, message: str, link: str = "") -> None:
    for name in {u for u in usernames if u}:
        session.add(Notification(username=name, message=message, link=link))


SYSTEM = Principal("system", frozenset())
