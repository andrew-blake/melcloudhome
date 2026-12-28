"""Tests for MELCloud Home authentication.

Tests the OAuth 2.0 PKCE authentication flow, token management,
and session handling. All tests use mocked HTTP (not VCR).
"""

import asyncio
import contextlib
import re
import time
import traceback
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
import pytest_asyncio

from custom_components.melcloudhome.api.auth import MELCloudHomeAuth
from custom_components.melcloudhome.api.exceptions import (
    AuthenticationError,
    LoginIncompleteError,
    ServiceUnavailableError,
)
from custom_components.melcloudhome.api.pacing import RequestPacer


@pytest_asyncio.fixture
async def auth(request_pacer) -> AsyncIterator[MELCloudHomeAuth]:
    """Provide a fresh (unauthenticated) auth instance."""
    auth_instance = MELCloudHomeAuth(request_pacer=request_pacer)
    yield auth_instance
    with contextlib.suppress(Exception):
        await auth_instance.close()


class TestOAuthPKCE:
    """Test OAuth PKCE code generation."""

    def test_pkce_verifier_length(self) -> None:
        """PKCE verifier should be a base64url string of sufficient length."""
        verifier, _challenge = MELCloudHomeAuth._generate_pkce()
        assert 43 <= len(verifier) <= 128
        assert all(
            c in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
            for c in verifier
        )

    def test_pkce_challenge_matches_verifier(self) -> None:
        """PKCE challenge should be S256 hash of verifier."""
        import base64
        import hashlib

        verifier, challenge = MELCloudHomeAuth._generate_pkce()
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        assert challenge == expected

    def test_pkce_generates_unique_values(self) -> None:
        """Each call should generate unique verifier/challenge pairs."""
        v1, c1 = MELCloudHomeAuth._generate_pkce()
        v2, c2 = MELCloudHomeAuth._generate_pkce()
        assert v1 != v2
        assert c1 != c2


class TestTokenManagement:
    """Test token expiry and storage."""

    @pytest.mark.asyncio
    async def test_is_token_expired_when_no_token(self, request_pacer) -> None:
        """No token means expired."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        try:
            assert auth.is_token_expired is True
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_is_token_expired_with_valid_token(self, request_pacer) -> None:
        """Valid token with future expiry should not be expired."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        try:
            auth.restore_tokens("fake-token", "fake-refresh", time.time() + 3600)
            assert auth.is_token_expired is False
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_is_token_expired_with_buffer(self, request_pacer) -> None:
        """Token expiring within 60s buffer should be considered expired."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        try:
            auth.restore_tokens("fake-token", "fake-refresh", time.time() + 30)
            assert auth.is_token_expired is True
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_restore_and_snapshot_roundtrip(self, request_pacer) -> None:
        """Restore/snapshot should roundtrip correctly."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        try:
            expiry = time.time() + 3600
            auth.restore_tokens("access-123", "refresh-456", expiry)
            snapshot = auth.get_token_snapshot()
            assert snapshot == {
                "access_token": "access-123",
                "refresh_token": "refresh-456",
                "token_expiry": expiry,
            }
            assert auth.is_authenticated is True
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_access_token_property(self, request_pacer) -> None:
        """access_token property should return stored token."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        try:
            assert auth.access_token is None
            auth.restore_tokens("my-token", "my-refresh", time.time() + 3600)
            assert auth.access_token == "my-token"
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_refresh_token_property(self, request_pacer) -> None:
        """refresh_token property should return stored token."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        try:
            assert auth.refresh_token is None
            auth.restore_tokens("my-token", "my-refresh", time.time() + 3600)
            assert auth.refresh_token == "my-refresh"
        finally:
            await auth.close()


class TestAuthenticationState:
    """Test authentication state management."""

    @pytest.mark.asyncio
    async def test_initial_state_not_authenticated(
        self, auth: MELCloudHomeAuth
    ) -> None:
        """New auth instance should not be authenticated."""
        assert not auth.is_authenticated

    @pytest.mark.asyncio
    async def test_is_authenticated_requires_valid_token(self, request_pacer) -> None:
        """is_authenticated should be False with expired tokens."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        try:
            # Set authenticated but with expired token
            auth._authenticated = True
            auth._access_token = "expired"
            auth._token_expiry = time.time() - 100
            assert auth.is_authenticated is False
        finally:
            await auth.close()


class TestMockLogin:
    """Test mock server login flow."""

    @pytest.mark.asyncio
    async def test_login_mock_populates_tokens(self, request_pacer) -> None:
        """_login_mock should populate token fields from response."""
        auth = MELCloudHomeAuth(debug_mode=True, request_pacer=request_pacer)

        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.json = AsyncMock(
            return_value={
                "access_token": "mock-access-token",
                "refresh_token": "mock-refresh-token",
                "expires_in": 3600,
                "token_type": "Bearer",
            }
        )
        mock_response.__aenter__ = AsyncMock(return_value=mock_response)
        mock_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(return_value=mock_response)

        try:
            with patch.object(auth, "_ensure_session", return_value=mock_session):
                result = await auth.login("test@example.com", "password")

            assert result is True
            assert auth.is_authenticated is True
            assert auth.access_token == "mock-access-token"
            assert auth.refresh_token == "mock-refresh-token"
            assert auth._token_expiry > time.time()
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_login_mock_rejects_bad_credentials(self, request_pacer) -> None:
        """_login_mock should raise on 401."""
        auth = MELCloudHomeAuth(debug_mode=True, request_pacer=request_pacer)

        mock_response = MagicMock()
        mock_response.status = 401
        mock_response.__aenter__ = AsyncMock(return_value=mock_response)
        mock_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(return_value=mock_response)

        try:
            with (
                patch.object(auth, "_ensure_session", return_value=mock_session),
                pytest.raises(AuthenticationError, match="Invalid credentials"),
            ):
                await auth.login("test@example.com", "WRONG_PASSWORD")
        finally:
            await auth.close()


class TestTokenRefresh:
    """Test token refresh flow."""

    @pytest.mark.asyncio
    async def test_refresh_success(self, request_pacer) -> None:
        """Successful refresh should update tokens."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        auth.restore_tokens("old-access", "old-refresh", time.time() + 3600)

        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.json = AsyncMock(
            return_value={
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "expires_in": 3600,
            }
        )
        mock_response.__aenter__ = AsyncMock(return_value=mock_response)
        mock_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(return_value=mock_response)

        try:
            with patch.object(auth, "_ensure_session", return_value=mock_session):
                result = await auth.refresh_access_token()

            assert result is True
            assert auth.access_token == "new-access"
            assert auth.refresh_token == "new-refresh"
            assert auth.is_authenticated is True
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_refresh_rejected(self, request_pacer) -> None:
        """Rejected refresh should clear auth state and raise."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        auth.restore_tokens("old-access", "old-refresh", time.time() + 3600)

        mock_response = MagicMock()
        mock_response.status = 400
        mock_response.__aenter__ = AsyncMock(return_value=mock_response)
        mock_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(return_value=mock_response)

        try:
            with (
                patch.object(auth, "_ensure_session", return_value=mock_session),
                pytest.raises(AuthenticationError, match="Refresh token rejected"),
            ):
                await auth.refresh_access_token()

            assert auth.access_token is None
            assert auth.refresh_token is None
            assert auth.is_authenticated is False
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_refresh_without_token_raises(self, request_pacer) -> None:
        """Refresh without stored refresh token should raise."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        try:
            with pytest.raises(AuthenticationError, match="No refresh token"):
                await auth.refresh_access_token()
        finally:
            await auth.close()


class TestPARRequest:
    """Test PAR (Pushed Authorization Request) step."""

    @pytest.mark.asyncio
    async def test_par_failure_raises(self, request_pacer) -> None:
        """PAR returning non-201 is no verdict on the password."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)

        mock_response = MagicMock()
        mock_response.status = 400
        mock_response.__aenter__ = AsyncMock(return_value=mock_response)
        mock_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(return_value=mock_response)

        try:
            with (
                patch.object(auth, "_ensure_session", return_value=mock_session),
                pytest.raises(LoginIncompleteError, match=r"PAR request.*HTTP 400"),
            ):
                await auth.login("test@example.com", "password")
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_par_5xx_raises_service_unavailable(self, request_pacer) -> None:
        """PAR returning 5xx should raise ServiceUnavailableError."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)

        mock_response = MagicMock()
        mock_response.status = 503
        mock_response.__aenter__ = AsyncMock(return_value=mock_response)
        mock_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(return_value=mock_response)

        try:
            with (
                patch.object(auth, "_ensure_session", return_value=mock_session),
                pytest.raises(ServiceUnavailableError),
            ):
                await auth.login("test@example.com", "password")
        finally:
            await auth.close()


class TestSessionManagement:
    """Test session creation and management."""

    @pytest.mark.asyncio
    async def test_get_session_when_not_authenticated(
        self, auth: MELCloudHomeAuth
    ) -> None:
        """get_session should raise when not authenticated."""
        with pytest.raises(AuthenticationError, match="Not authenticated"):
            await auth.get_session()

    @pytest.mark.asyncio
    async def test_close_closes_session(self, request_pacer) -> None:
        """close() should close the session."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        auth.restore_tokens("token", "refresh", time.time() + 3600)

        session = await auth.get_session()
        assert not session.closed

        await auth.close()
        assert session.closed


class TestLogout:
    """Test logout functionality."""

    @pytest.mark.asyncio
    async def test_logout_clears_tokens(self, request_pacer) -> None:
        """Logout should clear all token state."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)
        auth.restore_tokens("token", "refresh", time.time() + 3600)
        assert auth.is_authenticated is True

        await auth.logout()
        assert auth.is_authenticated is False
        assert auth.access_token is None
        assert auth.refresh_token is None

    @pytest.mark.asyncio
    async def test_logout_when_not_authenticated(self, auth: MELCloudHomeAuth) -> None:
        """Logout should not raise even when not authenticated."""
        assert not auth.is_authenticated
        await auth.logout()
        assert not auth.is_authenticated


class TestCSRFTokenExtraction:
    """Test CSRF token extraction from HTML."""

    @pytest.mark.asyncio
    async def test_extract_csrf_token_from_html(self, auth: MELCloudHomeAuth) -> None:
        """_extract_csrf_token should extract token from HTML."""
        html = """
        <html>
        <input type="hidden" name="_csrf" value="test-csrf-token-12345">
        </html>
        """
        token = auth._extract_csrf_token(html)
        assert token == "test-csrf-token-12345"

    @pytest.mark.asyncio
    async def test_extract_csrf_token_returns_none_when_missing(
        self, auth: MELCloudHomeAuth
    ) -> None:
        """_extract_csrf_token should return None when token not found."""
        html = "<html><body>No token here</body></html>"
        token = auth._extract_csrf_token(html)
        assert token is None

    @pytest.mark.asyncio
    async def test_extract_csrf_token_from_empty_html(
        self, auth: MELCloudHomeAuth
    ) -> None:
        """_extract_csrf_token should handle empty HTML."""
        token = auth._extract_csrf_token("")
        assert token is None


class TestExistingSessionLogin:
    """Test login when auth server already has a session.

    When the auth server has a valid session from a previous login,
    it skips Cognito and redirects straight to the callback with an
    auth code. The login flow must handle this fast path.
    """

    @pytest.mark.asyncio
    async def test_login_with_existing_session_redirect_page(self) -> None:
        """Auth server returns Redirect page with callback URL in body.

        Runs with a real RequestPacer, not the no-op fixture: following the
        callback while still holding the pacer lock deadlocked login forever
        (a plain asyncio.Lock is not reentrant), and a lock-free pacer hides
        that. The timeout turns a deadlock into a failure instead of a hang.
        """
        auth = MELCloudHomeAuth(request_pacer=RequestPacer())

        # Step 1: PAR response
        par_response = MagicMock()
        par_response.status = 201
        par_response.json = AsyncMock(
            return_value={"request_uri": "urn:ietf:params:oauth:request_uri:TEST123"}
        )
        par_response.__aenter__ = AsyncMock(return_value=par_response)
        par_response.__aexit__ = AsyncMock(return_value=None)

        # Step 2: Authorize returns Redirect page (existing session)
        redirect_page = MagicMock()
        redirect_page.status = 200
        redirect_page.url = "https://auth.melcloudhome.com/Redirect?RedirectUri=/connect/authorize/callback"
        redirect_page.text = AsyncMock(
            return_value='<script>window.location="/connect/authorize/callback?request_uri=TEST&client_id=homemobile"</script>'
        )
        redirect_page.__aenter__ = AsyncMock(return_value=redirect_page)
        redirect_page.__aexit__ = AsyncMock(return_value=None)

        # Step 5 (callback follow): Returns melcloudhome:// with code
        callback_response = MagicMock()
        callback_response.status = 302
        callback_response.headers = {
            "Location": "melcloudhome://?code=AUTH_CODE_123&state=test"
        }
        callback_response.__aenter__ = AsyncMock(return_value=callback_response)
        callback_response.__aexit__ = AsyncMock(return_value=None)

        # Step 6: Token exchange
        token_response = MagicMock()
        token_response.status = 200
        token_response.json = AsyncMock(
            return_value={
                "access_token": "new-access-token",
                "refresh_token": "new-refresh-token",
                "expires_in": 3600,
            }
        )
        token_response.__aenter__ = AsyncMock(return_value=token_response)
        token_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(side_effect=[par_response, token_response])
        mock_session.get = MagicMock(side_effect=[redirect_page, callback_response])

        try:
            with patch.object(auth, "_ensure_session", return_value=mock_session):
                result = await asyncio.wait_for(
                    auth.login("test@example.com", "password"), timeout=5
                )

            assert result is True
            assert auth.is_authenticated
            assert auth.access_token == "new-access-token"
            assert auth.refresh_token == "new-refresh-token"
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_login_with_existing_session_code_in_url(self, request_pacer) -> None:
        """Auth server redirects to page with code directly in URL."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)

        par_response = MagicMock()
        par_response.status = 201
        par_response.json = AsyncMock(
            return_value={"request_uri": "urn:ietf:params:oauth:request_uri:TEST123"}
        )
        par_response.__aenter__ = AsyncMock(return_value=par_response)
        par_response.__aexit__ = AsyncMock(return_value=None)

        # Authorize lands on a URL with code= parameter
        redirect_with_code = MagicMock()
        redirect_with_code.status = 200
        redirect_with_code.url = (
            "https://auth.melcloudhome.com/Redirect?code=DIRECT_CODE_456&state=test"
        )
        redirect_with_code.text = AsyncMock(return_value="<html></html>")
        redirect_with_code.__aenter__ = AsyncMock(return_value=redirect_with_code)
        redirect_with_code.__aexit__ = AsyncMock(return_value=None)

        token_response = MagicMock()
        token_response.status = 200
        token_response.json = AsyncMock(
            return_value={
                "access_token": "new-access-token",
                "refresh_token": "new-refresh-token",
                "expires_in": 3600,
            }
        )
        token_response.__aenter__ = AsyncMock(return_value=token_response)
        token_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(side_effect=[par_response, token_response])
        mock_session.get = MagicMock(return_value=redirect_with_code)

        try:
            with patch.object(auth, "_ensure_session", return_value=mock_session):
                result = await auth.login("test@example.com", "password")

            assert result is True
            assert auth.is_authenticated
            assert auth.access_token == "new-access-token"
        finally:
            await auth.close()

    @pytest.mark.asyncio
    async def test_login_with_non_http_redirect_extracts_code(
        self, request_pacer
    ) -> None:
        """aiohttp throws NonHttpUrlRedirectClientError for melcloudhome:// redirect."""
        auth = MELCloudHomeAuth(request_pacer=request_pacer)

        par_response = MagicMock()
        par_response.status = 201
        par_response.json = AsyncMock(
            return_value={"request_uri": "urn:ietf:params:oauth:request_uri:TEST123"}
        )
        par_response.__aenter__ = AsyncMock(return_value=par_response)
        par_response.__aexit__ = AsyncMock(return_value=None)

        # Authorize throws because aiohttp tries to follow melcloudhome://
        authorize_error = aiohttp.NonHttpUrlRedirectClientError(
            "melcloudhome://?code=REDIRECT_CODE_789&state=test&session_state=abc"
        )
        authorize_response = MagicMock()
        authorize_response.__aenter__ = AsyncMock(side_effect=authorize_error)
        authorize_response.__aexit__ = AsyncMock(return_value=None)

        token_response = MagicMock()
        token_response.status = 200
        token_response.json = AsyncMock(
            return_value={
                "access_token": "new-access-token",
                "refresh_token": "new-refresh-token",
                "expires_in": 3600,
            }
        )
        token_response.__aenter__ = AsyncMock(return_value=token_response)
        token_response.__aexit__ = AsyncMock(return_value=None)

        mock_session = AsyncMock()
        mock_session.post = MagicMock(side_effect=[par_response, token_response])
        mock_session.get = MagicMock(return_value=authorize_response)

        try:
            with patch.object(auth, "_ensure_session", return_value=mock_session):
                result = await auth.login("test@example.com", "password")

            assert result is True
            assert auth.is_authenticated
            assert auth.access_token == "new-access-token"
        finally:
            await auth.close()


COGNITO_LOGIN = "https://pool.auth.eu-west-1.amazoncognito.com/login"
CANNOT_RESOLVE = aiohttp.ClientConnectorDNSError(
    MagicMock(host="auth.melcloudhome.com", port=443, ssl=True),
    OSError(8, "Name does not resolve"),
)
CALLBACK_PAGE = '<a href="/connect/authorize/callback?request_uri=TEST">'


def _reply(
    status: int = 200,
    *,
    url: str = "",
    text: str = "",
    json: Any = None,
    location: str = "",
    error: Exception | None = None,
) -> MagicMock:
    """Fake one aiohttp response, or the error raised while waiting for it."""
    reply = MagicMock(status=status, url=url, headers={"Location": location})
    reply.text = AsyncMock(return_value=text)
    reply.json = AsyncMock(return_value=json)
    reply.__aenter__ = AsyncMock(return_value=reply, side_effect=error)
    reply.__aexit__ = AsyncMock(return_value=None)
    return reply


def _par() -> MagicMock:
    return _reply(201, json={"request_uri": "urn:TEST"})


def _login_page() -> MagicMock:
    return _reply(url=COGNITO_LOGIN, text='<input name="_csrf" value="token">')


async def _login_error(
    request_pacer: RequestPacer, posts: list[MagicMock], gets: list[MagicMock]
) -> AuthenticationError:
    """Run a real login against faked replies and return the error it raises."""
    auth = MELCloudHomeAuth(request_pacer=request_pacer)
    session = MagicMock(
        post=MagicMock(side_effect=posts), get=MagicMock(side_effect=gets)
    )
    try:
        with (
            patch.object(auth, "_ensure_session", return_value=session),
            pytest.raises(AuthenticationError) as caught,
        ):
            await auth.login("test@example.com", "password")
    finally:
        await auth.close()
    error: AuthenticationError = caught.value
    return error


class TestLoginFailureCause:
    """Only a rejected password may be reported as one (#455, #151)."""

    @pytest.mark.asyncio
    async def test_rejected_password(self, request_pacer) -> None:
        """Landing back on the Cognito login page means the password was refused."""
        err = await _login_error(
            request_pacer, [_par(), _reply(url=COGNITO_LOGIN)], [_login_page()]
        )
        assert not isinstance(err, LoginIncompleteError)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("posts", "gets", "cause"),
        [
            pytest.param(
                [_reply(error=CANNOT_RESOLVE)],
                [],
                "PAR request.*Cannot connect to host auth.melcloudhome.com",
                id="network",
            ),
            pytest.param(
                [_reply(error=TimeoutError())],
                [],
                "PAR request.*TimeoutError",
                id="timeout",
            ),
            pytest.param(
                [_reply(201, json={})], [], "PAR request.*KeyError", id="malformed"
            ),
            pytest.param(
                [_par()],
                [_reply(url=COGNITO_LOGIN, text="maintenance")],
                "login page.*HTTP 200 from pool.auth.*/login",
                id="login-page-without-form",
            ),
            pytest.param(
                [_par()],
                [_reply(url="https://auth.melcloudhome.com/terms?a=1", text="terms")],
                "login page.*HTTP 200 from auth.melcloudhome.com/terms",
                id="unexpected-page",
            ),
            pytest.param(
                [_par(), _reply(403, url=COGNITO_LOGIN)],
                [_login_page()],
                "password.*HTTP 403",
                id="cognito-403",
            ),
            pytest.param(
                [_par(), _reply(429, url=COGNITO_LOGIN)],
                [_login_page()],
                "password.*HTTP 429",
                id="cognito-429",
            ),
            pytest.param(
                [_par(), _reply(url="https://auth.melcloudhome.com/terms")],
                [_login_page()],
                "password.*HTTP 200 from auth.melcloudhome.com/terms",
                id="no-code-after-password",
            ),
            pytest.param(
                [_par(), _reply(url="https://auth/x", text=CALLBACK_PAGE)],
                [_login_page(), _reply(503)],
                "callback.*HTTP 503",
                id="callback-without-redirect",
            ),
            pytest.param(
                [_par(), _reply(url="https://auth/x", text=CALLBACK_PAGE)],
                [_login_page(), _reply(302, location="/next"), _reply(400)],
                "callback.*HTTP 400",
                id="callback-second-hop",
            ),
            pytest.param(
                [_par(), _reply(url="https://auth/x?code=C"), _reply(400)],
                [_login_page()],
                "token exchange.*HTTP 400",
                id="token-exchange",
            ),
        ],
    )
    async def test_other_failures_are_incomplete_logins(
        self, request_pacer, posts, gets, cause
    ) -> None:
        """Any other failure names its step and cause."""
        err = await _login_error(request_pacer, posts, gets)
        assert isinstance(err, LoginIncompleteError)
        assert re.search(cause, str(err)), str(err)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("posts", "gets"),
        [
            pytest.param(
                [
                    _par(),
                    _reply(
                        error=aiohttp.NonHttpUrlRedirectClientError(
                            "melcloudhome://?code=SECRETCODE&state=s"
                        )
                    ),
                ],
                [_login_page()],
                id="password-post-redirects-to-app",
            ),
            pytest.param(
                [_par()],
                [_reply(url="https://auth/x?ReturnUrl=%2Fcb%3Fa%26code%3DSECRETCODE")],
                id="encoded-code-in-page-url",
            ),
            pytest.param(
                [_par(), _reply(url="https://auth/x", text=CALLBACK_PAGE)],
                [
                    _login_page(),
                    _reply(302, location="/next?code=SECRETCODE"),
                    _reply(
                        error=aiohttp.ConnectionTimeoutError(
                            "Connection timeout to host https://auth/next?code=SECRETCODE"
                        )
                    ),
                ],
                id="timeout-quotes-url",
            ),
            pytest.param(
                [_par()],
                [
                    _reply(
                        error=aiohttp.NonHttpUrlRedirectClientError(
                            "app://x?ReturnUrl=%26code%3DSECRETCODE"
                        )
                    )
                ],
                id="encoded-code-in-redirect",
            ),
        ],
    )
    async def test_login_code_never_reaches_the_error(
        self, request_pacer, posts, gets
    ) -> None:
        """Neither the message nor its traceback may carry a login code."""
        err = await _login_error(request_pacer, posts, gets)
        assert "SECRETCODE" not in "".join(traceback.format_exception(err))


class TestMultipleAuthInstances:
    """Test multiple auth instances can coexist."""

    @pytest.mark.asyncio
    async def test_multiple_instances_independent(self, request_pacer) -> None:
        """Multiple auth instances should be independent."""
        from tests.conftest import NoOpRequestPacer

        auth1 = MELCloudHomeAuth(request_pacer=NoOpRequestPacer())
        auth2 = MELCloudHomeAuth(request_pacer=NoOpRequestPacer())

        try:
            assert not auth1.is_authenticated
            assert not auth2.is_authenticated
            assert auth1 is not auth2
        finally:
            await auth1.close()
            await auth2.close()
