"""Tests for coordinator retry logic on session expiry.

Deliberately white-box (documented exemption from the "test through
hass.states/hass.services only" rule): retry/backoff behavior — the
``retry_after`` values passed to ``UpdateFailed`` and the re-auth sequencing
inside ``_execute_with_retry`` — is not observable through the public entity
surface, and a black-box equivalent would mean flaky time-travel assertions.
The post-write listener guard is here for the same reason: provoking it needs
a listener that raises, which no entity of ours does.
Do not cite this file as precedent for entity or coordinator-state tests.
"""

import asyncio
import contextlib
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.melcloudhome.api.client import MELCloudHomeClient
from custom_components.melcloudhome.api.exceptions import (
    ApiError,
    AuthenticationError,
    ServiceUnavailableError,
)
from custom_components.melcloudhome.coordinator import MELCloudHomeCoordinator

from .conftest import entity_id_for


@pytest.fixture
def mock_client():
    """Create mock MELCloudHomeClient."""
    client = MELCloudHomeClient()
    client.login = AsyncMock()  # type: ignore[method-assign]
    client.close = AsyncMock()  # type: ignore[method-assign]
    return client


@pytest.fixture
async def coordinator(hass, mock_client):
    """Create coordinator instance for testing.

    It has no config entry, so nothing shuts it down; without the teardown a
    debounced refresh leaves HA's cooldown timer behind.
    """
    coordinator = MELCloudHomeCoordinator(
        hass, mock_client, "test@example.com", "password", None
    )
    yield coordinator
    await coordinator.async_shutdown()


@pytest.mark.asyncio
async def test_success_first_attempt(coordinator):
    """Test operation succeeds on first attempt."""
    operation = AsyncMock(return_value="success")
    result = await coordinator._execute_with_retry(operation, "test_op")

    assert result == "success"
    assert operation.call_count == 1


@pytest.mark.asyncio
async def test_session_expired_recovers(coordinator):
    """Test automatic recovery when session expires."""
    operation = AsyncMock(
        side_effect=[
            AuthenticationError("Session expired"),  # First attempt
            AuthenticationError("Session expired"),  # Double-check (still expired)
            "success",  # After re-auth
        ]
    )

    result = await coordinator._execute_with_retry(operation, "test_op")

    assert result == "success"
    assert coordinator.client.login.call_count == 1
    assert operation.call_count == 3  # First attempt + double-check + final retry


@pytest.mark.asyncio
async def test_reauth_fails_raises_config_entry_auth_failed(coordinator):
    """Test that ConfigEntryAuthFailed raised when re-auth fails."""
    operation = AsyncMock(side_effect=AuthenticationError("Session expired"))
    coordinator.client.login.side_effect = AuthenticationError("Invalid credentials")

    with pytest.raises(ConfigEntryAuthFailed, match="Re-authentication failed"):
        await coordinator._execute_with_retry(operation, "test_op")


@pytest.mark.asyncio
async def test_double_check_pattern_prevents_redundant_reauth(coordinator):
    """Test double-check pattern prevents multiple re-auth attempts."""
    operation = AsyncMock(
        side_effect=[
            AuthenticationError("Session expired"),  # First attempt fails
            "success",  # Second attempt (double-check) succeeds
        ]
    )

    result = await coordinator._execute_with_retry(operation, "test_op")

    # Should NOT call login because double-check succeeded
    assert coordinator.client.login.call_count == 0
    assert operation.call_count == 2
    assert result == "success"


@pytest.mark.asyncio
async def test_concurrent_calls_trigger_single_reauth(coordinator):
    """Test concurrent service calls trigger only ONE re-authentication."""
    reauth_count = 0
    session_valid = False  # Shared auth state

    async def mock_login(*args):
        nonlocal reauth_count, session_valid
        reauth_count += 1
        await asyncio.sleep(0.1)  # Simulate re-auth delay
        session_valid = True  # Session now valid
        return True

    async def mock_operation(name: str) -> str:
        """Mock operation that checks shared auth state."""
        if not session_valid:
            raise AuthenticationError("Expired")
        return f"success_{name}"

    coordinator.client.login.side_effect = mock_login

    results = await asyncio.gather(
        coordinator._execute_with_retry(lambda: mock_operation("1"), "op1"),
        coordinator._execute_with_retry(lambda: mock_operation("2"), "op2"),
    )

    assert results == ["success_1", "success_2"]  # type: ignore[comparison-overlap]
    assert reauth_count == 1  # CRITICAL: Only one re-auth


@pytest.mark.asyncio
async def test_refusal_after_a_good_login_is_a_failed_update(coordinator):
    """The login just worked, so asking for the password again can't help."""
    operation = AsyncMock(side_effect=AuthenticationError("Session expired"))

    with pytest.raises(UpdateFailed, match="right after a successful login"):
        await coordinator._execute_with_retry(operation, "test_op")


@pytest.mark.asyncio
async def test_token_refresh_on_auth_error(coordinator):
    """Test that auth error triggers token refresh before full re-login."""
    coordinator.client.restore_tokens(
        "expired-token", "valid-refresh", time.time() + 3600
    )
    coordinator.client.refresh_access_token = AsyncMock()

    call_count = 0

    async def mock_operation():
        nonlocal call_count
        call_count += 1
        if call_count <= 2:  # Fails on first attempt + double-check
            raise AuthenticationError("Session expired")
        return "success"

    result = await coordinator._execute_with_retry(mock_operation, "test_op")
    assert result == "success"
    coordinator.client.refresh_access_token.assert_awaited_once()
    # login should NOT be called since refresh succeeded
    assert coordinator.client.login.call_count == 0


@pytest.mark.asyncio
async def test_persist_tokens_updates_config_entry(hass, mock_client):
    """Test that _persist_tokens writes token snapshot to config entry."""
    from custom_components.melcloudhome.const import DOMAIN

    from .ha_testing import MockConfigEntry

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"email": "test@example.com", "password": "pw", "access_token": None},
    )
    entry.add_to_hass(hass)

    coordinator = MELCloudHomeCoordinator(
        hass, mock_client, "test@example.com", "pw", entry
    )
    mock_client.get_token_snapshot = MagicMock(
        return_value={
            "access_token": "new-token",
            "refresh_token": "new-refresh",
            "token_expiry": 1234567890.0,
        }
    )

    coordinator._persist_tokens()

    assert entry.data["access_token"] == "new-token"
    assert entry.data["refresh_token"] == "new-refresh"
    assert entry.data["token_expiry"] == 1234567890.0


@pytest.mark.asyncio
async def test_service_unavailable_passes_through_retry(coordinator):
    """Test ServiceUnavailableError is not retried or re-authed."""
    operation = AsyncMock(side_effect=ServiceUnavailableError(503))

    with pytest.raises(ServiceUnavailableError):
        await coordinator._execute_with_retry(operation, "test_op")

    # Should NOT attempt re-auth — outage is not an auth problem
    assert coordinator.client.login.call_count == 0
    assert operation.call_count == 1


@pytest.mark.asyncio
async def test_outage_backoff_escalates(coordinator, hass):
    """Test retry_after escalates on consecutive outages."""
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from custom_components.melcloudhome.coordinator import (
        _UPDATE_FAILED_HAS_RETRY_AFTER,
    )

    # Ensure client looks unauthenticated so login is attempted
    coordinator.client._auth._authenticated = False
    coordinator.client._auth._access_token = None

    coordinator.client.login = AsyncMock(side_effect=ServiceUnavailableError(503))

    # Collect retry_after values across consecutive failures
    retry_values = []
    for _ in range(5):
        try:
            await coordinator._async_update_data()
        except UpdateFailed as err:
            retry_values.append(getattr(err, "retry_after", None))

    if _UPDATE_FAILED_HAS_RETRY_AFTER:
        assert retry_values == [120, 240, 480, 900, 900]
    else:
        # HA < 2025.12: outages still raise UpdateFailed (no TypeError),
        # just without the escalating retry hint.
        assert retry_values == [None] * 5


@pytest.mark.asyncio
async def test_outage_backoff_resets_on_success(coordinator, hass):
    """Test retry count resets after a successful update."""
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from custom_components.melcloudhome.api.models import UserContext

    # Ensure client looks unauthenticated so login is attempted
    coordinator.client._auth._authenticated = False
    coordinator.client._auth._access_token = None

    # Simulate 3 failures to build up the counter
    coordinator.client.login = AsyncMock(side_effect=ServiceUnavailableError(503))
    for _ in range(3):
        with contextlib.suppress(UpdateFailed):
            await coordinator._async_update_data()

    assert coordinator._outage_retry_count == 3

    # Now simulate success — restore tokens so is_authenticated returns True
    coordinator.client.restore_tokens("token", "refresh", time.time() + 3600)
    coordinator.client.login = AsyncMock()
    mock_context = AsyncMock(spec=UserContext)
    mock_context.buildings = []
    coordinator.client.get_user_context = AsyncMock(return_value=mock_context)
    await coordinator._async_update_data()

    assert coordinator._outage_retry_count == 0


@pytest.mark.asyncio
async def test_api_error_converts_to_home_assistant_error(coordinator):
    """Test that ApiError is converted to HomeAssistantError."""
    operation = AsyncMock(side_effect=ApiError("API failed"))

    with pytest.raises(HomeAssistantError, match="API error: API failed"):
        await coordinator._execute_with_retry(operation, "test_op")


@pytest.mark.asyncio
async def test_wrapper_methods_call_client(coordinator):
    """Test coordinator wrapper methods call client correctly."""
    coordinator.client.ata.set_power = AsyncMock()
    await coordinator.async_set_power("unit123", True)

    # The third argument is the optional fan speed a power-on can carry, so a
    # power-on that also sets a speed is one request (ADR-026). None here.
    coordinator.client.ata.set_power.assert_called_once_with("unit123", True, None)


@pytest.mark.asyncio
async def test_wrapper_method_handles_session_expiry(coordinator):
    """Test wrapper methods automatically recover from session expiry."""
    coordinator.client.ata.set_power = AsyncMock(
        side_effect=[
            AuthenticationError("Session expired"),  # First attempt
            AuthenticationError("Session expired"),  # Double-check
            None,  # After re-auth
        ]
    )

    await coordinator.async_set_power("unit123", True)

    assert coordinator.client.login.call_count == 1
    assert (
        coordinator.client.ata.set_power.call_count == 3
    )  # First + double-check + retry


@pytest.mark.asyncio
async def test_debounced_refresh_coalesces_calls(coordinator, hass):
    """Test debounced refresh coalesces multiple rapid calls into one."""
    # Mock the coordinator's refresh method that control_client will call
    mock_refresh = AsyncMock()
    # Patch the control_client_ata's stored reference to async_request_refresh
    coordinator.control_client_ata._async_request_refresh = mock_refresh

    # Make 5 rapid debounced refresh requests
    await coordinator.async_request_refresh_debounced(delay=0.1)
    await coordinator.async_request_refresh_debounced(delay=0.1)
    await coordinator.async_request_refresh_debounced(delay=0.1)
    await coordinator.async_request_refresh_debounced(delay=0.1)
    await coordinator.async_request_refresh_debounced(delay=0.1)

    # Should not have called refresh yet
    assert mock_refresh.call_count == 0

    # Wait for debounce delay and let hass process the task
    await asyncio.sleep(0.15)
    await hass.async_block_till_done()

    # Should have called refresh exactly once
    assert mock_refresh.call_count == 1


@pytest.mark.asyncio
async def test_new_debounce_request_does_not_cancel_in_flight_refresh(
    coordinator, hass
):
    """A second debounced request must not kill a refresh already running.

    Seen on prod: a WebSocket delta landing while the previous delta's refresh
    was mid-request cancelled that refresh. HA's coordinator treats a cancelled
    refresh as a silent failure (last_update_success=False, no log, no listener
    update), followed by a bogus "recovered" on the next poll.
    """
    from custom_components.melcloudhome.api.models import UserContext

    mock_context = AsyncMock(spec=UserContext)
    mock_context.buildings = []
    coordinator.client.restore_tokens("token", "refresh", time.time() + 3600)

    started = asyncio.Event()
    gate = asyncio.Event()

    async def slow_context() -> UserContext:
        started.set()
        await gate.wait()
        return mock_context

    coordinator.client.get_user_context = slow_context
    await coordinator.async_request_refresh_debounced(delay=0.01)
    await started.wait()  # first refresh is now mid-request

    await coordinator.async_request_refresh_debounced(delay=0.01)  # a new delta
    gate.set()
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()

    assert coordinator.last_update_success is True


@pytest.mark.asyncio
async def test_a_raising_listener_does_not_fail_the_write(hass):
    """A broken entity must not fail a write the API already accepted.

    On the 2025.8.0 floor the coordinator calls listeners unguarded, and the
    service path, unlike the poll path, has nothing scheduled ahead of the
    notify to survive it. _notify_listeners is the guard; delete its try/except
    and this fails.
    """
    from custom_components.melcloudhome.const import DOMAIN

    from .conftest import create_mock_ata_user_context, setup_ata_integration_custom
    from .test_climate_ata import _CLIMATE_ENTITY, _configure_ata_controls

    entry, mock_client = await setup_ata_integration_custom(
        hass, create_mock_ata_user_context(), configure_client=_configure_ata_controls
    )
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]

    def boom() -> None:
        raise RuntimeError("a broken entity")

    coordinator.async_add_listener(boom)

    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": entity_id_for(hass, _CLIMATE_ENTITY), "temperature": 23.0},
        blocking=True,
    )
    await hass.async_block_till_done()

    mock_client.ata.set_temperature.assert_called_once()
