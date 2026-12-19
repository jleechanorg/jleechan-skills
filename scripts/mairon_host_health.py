"""Fail-closed policy for a two-host health-only MCP connector.

This module is not a network service or an OAuth verifier. A transport must use
an OAuth resource-server verifier and the owner's current pairing store before
constructing it. No credentials, server URLs, or transport bootstrapping live here.
"""
from dataclasses import dataclass
from secrets import token_urlsafe
from time import time
from typing import Callable
from urllib.parse import urlsplit
import re

SCOPE = "mairon.host-health.read"


class NotAuthorized(Exception):
    pass


class InvalidToolCall(Exception):
    pass


@dataclass(frozen=True)
class VerifiedGrant:
    """Claims from external cryptographic verification, never from the request body."""

    issuer: str
    audience: str
    subject: str
    client: str
    scopes: frozenset[str]
    expires_at: int


@dataclass(frozen=True)
class HealthSample:
    """A sample from a dedicated authenticated backend health handler."""

    hostname: str
    challenge: str
    healthy: bool


@dataclass(frozen=True)
class HostHealth:
    expected_hostname: str
    read: Callable[[str], HealthSample]

    def __post_init__(self):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}", self.expected_hostname):
            raise ValueError("Invalid host binding")


def https_resource(value: str) -> bool:
    try:
        uri = urlsplit(value)
        return uri.scheme == "https" and bool(uri.hostname) and not (
            uri.username or uri.password or uri.fragment or uri.query
        )
    except (TypeError, ValueError):
        return False


class HealthTools:
    def __init__(self, *, issuer, audience, is_paired, mac: HostHealth, linux: HostHealth,
                 clock=time):
        if not https_resource(issuer) or not https_resource(audience):
            raise ValueError("HTTPS issuer and exact resource audience are required")
        if mac.expected_hostname.casefold() == linux.expected_hostname.casefold():
            raise ValueError("The two host bindings must be distinct")
        self._issuer = issuer
        self._audience = audience
        self._is_paired = is_paired
        self._clock = clock
        self._tools = {"mac_health": mac, "linux_health": linux}

    def _authorize(self, grant: VerifiedGrant | None):
        if not isinstance(grant, VerifiedGrant) or grant.issuer != self._issuer or \
                grant.audience != self._audience or not grant.subject or not grant.client or \
                grant.scopes != frozenset([SCOPE]) or type(grant.expires_at) is not int or \
                grant.expires_at <= self._clock():
            raise NotAuthorized("Pairing authorization required")
        try:
            paired = self._is_paired(grant.issuer, grant.subject, grant.client)
        except Exception:
            paired = False
        if paired is not True:
            raise NotAuthorized("Pairing authorization required")

    def list_tools(self, grant: VerifiedGrant | None) -> list[dict]:
        self._authorize(grant)
        return [{
            "name": name,
            "description": "Check the configured host's current health and hostname without changing it.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        } for name in self._tools]

    def call_tool(self, grant: VerifiedGrant | None, name: str, arguments: dict | None) -> dict:
        self._authorize(grant)
        if not isinstance(name, str) or name not in self._tools or (arguments is not None and
                (type(arguments) is not dict or arguments)):
            raise InvalidToolCall("Unknown operation or unsupported arguments")
        host = self._tools[name]
        challenge = token_urlsafe(24)
        try:
            sample = host.read(challenge)
            if isinstance(sample, HealthSample) and sample.healthy is True and \
                    sample.hostname == host.expected_hostname and sample.challenge == challenge:
                return {"healthy": True, "hostname": sample.hostname}
        except Exception:
            pass  # Adapter and transport failures are not user-visible private context.
        return {"healthy": False, "hostname": None}
