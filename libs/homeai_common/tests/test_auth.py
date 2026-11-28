"""Unit tests for homeai_common.auth token verification."""

from __future__ import annotations

import time
from uuid import uuid4

import jwt
import pytest
from homeai_common import auth
from homeai_common.auth import JwksCache, Principal, verify_token
from homeai_common.testing import make_test_keys, mint_service_token, mint_user_token


class _StaticJwks(JwksCache):
    def __init__(self, entry):
        super().__init__(jwks_url="static")
        self._keys = {entry["kid"]: entry}
        self._fetched_at = 1e12

    def _refresh(self):
        pass


@pytest.fixture
def keys():
    private, _public, entry = make_test_keys(kid="test-key")
    auth._default_cache = _StaticJwks(entry)
    auth._default_revocation_cache = None
    yield private
    auth._default_revocation_cache = None


def test_verify_user_token_builds_principal(keys):
    token = mint_user_token(
        keys, kid="test-key", user_id="u1", role="house_owner", tenant_id="t1", house_ids=["h1"]
    )
    principal = verify_token(token)
    assert principal.is_user
    assert principal.sub == "u1"
    assert principal.role == "house_owner"
    assert principal.tenant_id == "t1"
    assert principal.house_ids == ("h1",)


def test_verify_service_token_builds_principal(keys):
    token = mint_service_token(
        keys, kid="test-key", client_id="c3-worker", scopes=["alerts:evaluate"]
    )
    principal = verify_token(token)
    assert principal.is_service
    assert principal.sub == "c3-worker"
    assert principal.has_scope("alerts:evaluate")
    assert not principal.has_scope("feeds:read")


def test_expired_token_returns_token_expired(keys):
    token = mint_user_token(keys, kid="test-key", ttl_seconds=-120)
    with pytest.raises(Exception) as exc:
        verify_token(token)
    # FastAPI HTTPException carries detail dict
    detail = exc.value.detail
    assert detail["code"] == "token_expired"


def test_wrong_audience_rejected(keys):
    now = int(time.time())
    payload = {
        "iss": auth.ISSUER,
        "aud": "someone-else",
        "typ": "user",
        "sub": "u1",
        "role": "house_owner",
        "tenant_id": "t1",
        "house_ids": [],
        "email": "x@y",
        "jti": str(uuid4()),
        "iat": now,
        "exp": now + 60,
    }
    token = jwt.encode(payload, keys, algorithm="RS256", headers={"kid": "test-key"})
    with pytest.raises(Exception) as exc:
        verify_token(token)
    assert exc.value.detail["code"] == "unauthorized"


def test_unknown_kid_rejected(keys):
    other = make_test_keys(kid="other-key")[0]
    token = mint_user_token(other, kid="other-key")
    with pytest.raises(Exception) as exc:
        verify_token(token)
    assert exc.value.detail["code"] == "unauthorized"


def test_revoked_jti_rejected(keys):
    jti = str(uuid4())
    token = mint_user_token(keys, kid="test-key", jti=jti)
    principal = verify_token(token, revoked_jtis=set())
    assert principal.jti == jti
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        verify_token(token, revoked_jtis={jti})
    assert exc.value.detail["code"] == "token_revoked"


def test_revocation_cache_fetches_and_ttl(keys, monkeypatch):
    from fastapi import HTTPException
    from homeai_common.auth import configure_revocation

    jti = str(uuid4())
    token = mint_user_token(keys, kid="test-key", jti=jti)
    calls = {"n": 0}

    def fake_get(url, headers=None, params=None, timeout=None):
        calls["n"] += 1

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"data": {"jti": [jti]}}

        return _Resp()

    monkeypatch.setattr(auth.httpx, "get", fake_get)
    cache = configure_revocation(
        "http://c4-test/api/v1/auth/revoked",
        lambda: "svc-token",
        ttl_seconds=60,
    )
    assert jti in cache.get()
    assert calls["n"] == 1
    assert jti in cache.get()  # still within TTL
    assert calls["n"] == 1

    with pytest.raises(HTTPException) as exc:
        verify_token(token)  # uses process-wide cache
    assert exc.value.detail["code"] == "token_revoked"

    cache.invalidate()
    assert jti in cache.get()
    assert calls["n"] == 2


def test_revocation_cache_concurrent_refresh_calls_once(keys, monkeypatch):
    """Under concurrent get() calls when TTL expired, _refresh runs once (Prathamesh #33 note #2)."""
    import threading

    from homeai_common.auth import configure_revocation

    jti = str(uuid4())
    calls = {"n": 0}
    barrier = threading.Event()

    def fake_get(url, headers=None, params=None, timeout=None):
        calls["n"] += 1
        # Hold the first call so other waiters queue on the lock.
        if calls["n"] == 1:
            barrier.wait(timeout=5)

        class _Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"data": {"jti": [jti]}}

        return _Resp()

    monkeypatch.setattr(auth.httpx, "get", fake_get)
    cache = configure_revocation(
        "http://c4-test/api/v1/auth/revoked",
        lambda: "svc-token",
        ttl_seconds=60,
    )
    # Force expiry so every get() wants to refresh.
    cache.invalidate()

    results: list[set[str]] = []
    threads = [threading.Thread(target=lambda: results.append(cache.get())) for _ in range(8)]
    for t in threads:
        t.start()
    # Let the first refresh proceed past the barrier.
    barrier.set()
    for t in threads:
        t.join(timeout=5)

    assert len(results) == 8
    assert all(jti in r for r in results)
    # Exactly one refresh across 8 concurrent callers within one TTL window.
    assert calls["n"] == 1


def test_parse_revoked_payload_shapes():
    from homeai_common.auth import _parse_revoked_payload

    assert _parse_revoked_payload({"data": {"jti": ["a", "b"]}}) == {"a", "b"}
    assert _parse_revoked_payload({"data": ["x"]}) == {"x"}
    assert _parse_revoked_payload({"data": {}}) == set()


def test_require_roles_dependency(keys):
    from fastapi import HTTPException

    token = mint_user_token(keys, kid="test-key", role="house_owner")
    verify_token(token)
    dep = auth.require_roles("cloud_staff")
    # Simulate FastAPI calling the dependency function with the principal.
    with pytest.raises(HTTPException):
        dep(principal=Principal(kind="user", sub="u", role="house_owner", tenant_id="t"))


def test_assert_house_owner_allowed():
    from fastapi import HTTPException

    principal = Principal(
        kind="user", sub="u", role="house_owner", tenant_id="t", house_ids=("h1",)
    )
    auth.assert_house(principal, "h1")  # no raise
    with pytest.raises(HTTPException):
        auth.assert_house(principal, "h2")


def test_assert_house_cloud_staff_bypasses():
    principal = Principal(kind="user", sub="u", role="cloud_staff", tenant_id="t")
    auth.assert_house(principal, "any-house")  # no raise


def test_tenant_filter_scopes_non_cloud():
    principal = Principal(kind="user", sub="u", role="house_owner", tenant_id="t1")
    assert auth.tenant_filter(principal) == "t1"
    cs = Principal(kind="user", sub="u", role="cloud_staff", tenant_id="t1")
    assert auth.tenant_filter(cs) is None
