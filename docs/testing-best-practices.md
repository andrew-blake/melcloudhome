# Testing Best Practices for MELCloud Home Integration

This document outlines testing standards for the MELCloud Home integration, based on official Home Assistant and HACS guidelines.

**Last Updated:** 2026-01-23

---

## Table of Contents

- [Core Principles](#core-principles)
- [Test Categories](#test-categories)
- [Integration Testing Standards](#integration-testing-standards)
- [API Testing Standards](#api-testing-standards)
- [Common Pitfalls](#common-pitfalls)
- [Running Tests](#running-tests)
- [References](#references)

---

## Core Principles

### Official Home Assistant Guidance

> **"Make sure to not interact with any integration details in tests of integrations. Following this pattern will make the tests more robust for changes in the integration."**
>
> — [Home Assistant Developer Docs](https://developers.home-assistant.io/docs/development_testing/)

### Key Testing Principles

1. **Test through stable interfaces** - Use `hass.states` and `hass.services` exclusively for integration tests
2. **Mock at boundaries** - Mock external APIs (client), not internal logic (coordinator, entities)
3. **Assert on observable behavior** - Check state machine results, not internal method calls
4. **Setup through core** - Use `async_setup_component` or `hass.config_entries.async_setup`
5. **Test real scenarios** - Focus on user-facing behavior, not implementation details

---

## Test Categories

### 1. Integration Tests (`tests/integration/`)

**Purpose:** Test user-facing behavior of the integration within Home Assistant

**What to test:**

- Entity state reflects device data correctly
- Service calls change entity state as expected
- Config flow accepts valid/invalid credentials
- Integration setup/teardown works correctly
- Device discovery and dynamic updates

**Rules:**

- ✅ Test through `hass.states` and `hass.services` ONLY
- ✅ Mock `MELCloudHomeClient` at API boundary
- ✅ Use `hass.config_entries.async_setup()` for setup
- ❌ Never import or test internal classes (coordinator, entity classes)
- ❌ Never assert coordinator/entity methods were called
- ❌ Never manipulate `coordinator.data` directly

### 2. API Tests (`tests/api/`)

**Purpose:** Test the MELCloud Home API client in isolation

**What to test:**

- Authentication flows (login, token refresh, session expiry)
- API request/response handling
- Error handling (401, 500, timeouts, malformed responses)
- Data normalization (fan speeds, vane positions, temperatures)
- Edge cases (empty responses, missing fields)

**Rules:**

- ✅ Use VCR cassettes for real API responses (`@pytest.mark.vcr()`)
- ✅ Test client methods directly
- ✅ Create cassettes for error scenarios
- ✅ Scrub sensitive data (credentials, tokens)

#### VCR Testing Pattern

**Recording Real API Responses:**

VCR tests record HTTP interactions with the real MELCloud API, then replay them for fast, deterministic tests.

**Setup:**

1. **Credentials file** - `.env` in repository root contains:

   ```bash
   MELCLOUD_USER=your_email@example.com
   MELCLOUD_PASSWORD=your_password
   ```

2. **Recording cassettes** - Tests replay by default; recording needs `--record-mode`:

   ```bash
   # Source credentials (pytest doesn't auto-load .env)
   set -a && source .env && set +a

   # Record cassettes that are missing
   pytest tests/api/test_outdoor_temperature_vcr.py --record-mode=once -v

   # Re-record existing cassettes
   pytest tests/api/test_outdoor_temperature_vcr.py --record-mode=rewrite -v
   ```

   Without `--record-mode`, VCR only replays, credentials or not: a test whose cassette is missing fails with an error naming the cassette, and no request reaches the real API. See `tests/api/VCR_RECORDING.md`.

3. **Cassette storage** - `tests/api/cassettes/<test_name>.yaml`

**Test Pattern (Use This):**

```python
from typing import TYPE_CHECKING
import pytest
from freezegun import freeze_time

if TYPE_CHECKING:
    from custom_components.melcloudhome.api.client import MELCloudHomeClient

@freeze_time("2026-02-03 12:30:00", real_asyncio=True)  # For time-sensitive data
@pytest.mark.vcr()
@pytest.mark.asyncio
async def test_get_outdoor_temperature(
    authenticated_client: "MELCloudHomeClient",
) -> None:
    """Test fetching outdoor temperature for ATA unit."""
    # Get data
    context = await authenticated_client.get_user_context()
    unit = context.buildings[0].air_to_air_units[0]

    # Call API
    result = await authenticated_client.get_outdoor_temperature(unit.id)

    # Assert
    assert result is not None
    assert isinstance(result, float)
```

**Key Rules:**

- ✅ Use `authenticated_client` fixture (handles login automatically)
- ✅ Use standalone functions (no test classes)
- ✅ Use `@freeze_time` for time-sensitive data (energy, telemetry)
- ✅ Use `TYPE_CHECKING` import guard to avoid HA dependency
- ❌ Don't manually login/close (fixture handles it)
- ❌ Don't use test classes (use standalone functions)

**Worktree Considerations:**

Cassettes are branch-specific and live in the worktree:

- When tests run from worktree, cassettes go to main repo initially
- Move cassettes to worktree for committing: `mv ../../tests/api/cassettes/<file> tests/api/cassettes/`

### 3. Unit Tests (`tests/integration/test_coordinator_retry.py`, etc.)

**Purpose:** Test internal component logic in isolation

**What to test:**

- Coordinator retry logic
- Session expiry recovery
- Debouncing algorithms
- Immediate state update after a write

**Rules:**

- ✅ Can test private methods and internal state
- ✅ Can assert on method calls and implementation details
- ✅ Create component instances directly
- ⚠️ Label files clearly (e.g., `test_coordinator_*.py`)

### 4. Tool Tests (`tests/tools/`)

**Purpose:** Test the repo's own tooling under `tools/`, such as `tools/prose_check.py`

**Rules:**

- ✅ Import the tool directly; no Home Assistant and no Docker
- ✅ Collected by `make test-api` and `make test`, so CI runs them
- ⚠️ The mock server's tests (`tests/api/test_mock_*.py`) predate this folder and still live in `tests/api/`

---

## Test Architecture

### Separation of Concerns

Integration and E2E tests run in separate Docker services due to conflicting infrastructure needs:

- **Integration tests** run WITH an HA test package: `pytest-homeassistant` on the latest HA (Python 3.14), `pytest-homeassistant-custom-component` on the `hacs.json` floor (Python 3.13)
  - Includes pytest-socket (blocks network access for safety)
  - Tests Home Assistant integration logic
  - Validates entity behavior through `hass.states` and `hass.services`

- **E2E tests** run WITHOUT an HA test package (Python 3.14)
  - Real network access to mock server
  - Tests full HTTP stack (DNS, TCP, HTTP request/response)
  - Validates rate limiting enforcement with RequestPacer

See `docker-compose.test.yml` for implementation details.

---

## Integration Testing Standards

### Working Examples

**Study these test files for correct patterns:**

- **ATA (Air-to-Air) devices:** `tests/integration/test_climate_ata.py`, `tests/integration/test_sensor_ata.py`
  - Uses `setup_ata_integration_custom()` from conftest — no inline boilerplate
  - ATA-specific device mocking (`mock_client.ata.*`) captured from return value
  - Entity state validation through `hass.states`
  - Service call testing through `hass.services`

- **ATW (Air-to-Water) devices:** `tests/integration/test_climate_atw.py`, `tests/integration/test_sensor_atw.py`
  - Uses `setup_atw_integration_custom()` from conftest
  - ATW-specific device mocking (`mock_client.atw.*`) captured from return value
  - Multi-zone climate entity patterns
  - Water heater entity integration

- **Shared fixtures:** `tests/integration/conftest.py`
  - **ATA helpers:** `create_mock_ata_unit()`, `create_mock_ata_building()`, `create_mock_ata_user_context()`, `setup_ata_integration_custom()`
  - **ATW helpers:** `create_mock_atw_unit()`, `create_mock_atw_building()`, `create_mock_atw_user_context()`, `setup_atw_integration_custom()`
  - Both `setup_*_integration_custom()` helpers return `(entry, mock_client)` — capture `mock_client` when you need to assert on calls or reconfigure mocks after setup
  - Reusable test constants (`TEST_ATA_UNIT_ID`, `TEST_ATW_UNIT_ID`, entity keys, etc.)
  - `entity_id_for(hass, (domain, unique_id))` looks an entity ID up in the entity registry; `find_entity_id()` returns `None` for an entity that was never created. Never hard-code an entity ID: from HA 2026.6 a generated ID includes the device's area, and the post-setup dialog can rewrite it

**Critical rule:** Always check conftest for existing helpers before writing local `create_mock_*` functions or copying the `MockConfigEntry` setup block. If helpers are missing for your use case, add them to conftest rather than duplicating inline.

### Key Pattern Summary

The tests follow this consistent pattern:

1. **Mock at API boundary** - `MELCloudHomeClient`, not coordinator
2. **Setup through core** - `hass.config_entries.async_setup()`
3. **Assert through interfaces** - `hass.states.get()` and `hass.services.async_call()`
4. **Never test internals** - No coordinator/entity imports or method assertions

See the actual test files for complete, working implementations.

### ❌ WRONG Approach (DO NOT DO THIS)

```python
"""ANTI-PATTERN: Testing internal implementation details."""
from custom_components.melcloudhome.coordinator import MELCloudHomeCoordinator
from custom_components.melcloudhome.climate import MELCloudHomeClimate

@pytest.mark.asyncio
async def test_climate_calls_coordinator(hass: HomeAssistant) -> None:
    """DON'T DO THIS: Testing internal method calls."""
    # ❌ Importing internal classes
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]

    # ❌ Mocking coordinator methods
    coordinator.async_set_temperature = AsyncMock()

    # Service call...
    await hass.services.async_call(...)

    # ❌ Asserting internal method calls
    coordinator.async_set_temperature.assert_called_once_with("device_id", 22.0)

    # ❌ Directly manipulating coordinator data
    coordinator.data = create_mock_user_context(...)
    coordinator.async_set_updated_data(coordinator.data)
```

**Why this is wrong:**

- Tests break when coordinator is refactored (even if behavior unchanged)
- Tests pass but integration could still be broken for users
- Violates HA's core testing principle
- Creates maintenance burden

---

## API Testing Standards

### Working Examples

**Study these test files for API testing patterns:**

- **Authentication:** `tests/api/test_auth.py`
  - VCR cassette usage with `@pytest.mark.vcr()`
  - Login flows, token refresh, session expiry
  - Error handling (401, 500, timeouts)

- **Device control:** `tests/api/test_client_ata.py`, `tests/api/test_client_atw.py`
  - ATA/ATW device-specific API calls
  - Request/response validation
  - Data normalization tests

- **Cassette configuration:** `tests/conftest.py`
  - VCR settings (cassette storage, scrubbing)
  - Sensitive data filtering
  - Recording modes

### Key Patterns

- Use `@pytest.mark.vcr()` to record/replay real API responses
- Store cassettes in `tests/fixtures/vcr_cassettes/`
- Scrub credentials and tokens (see conftest.py)
- Test client methods directly (no Home Assistant mocking needed)

---

## Common Pitfalls

### ❌ Pitfall 1: Mocking Too Deep

```python
# ❌ WRONG: Mocking internal coordinator
coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
coordinator.async_set_power = AsyncMock()

# ✅ CORRECT: Mock at API boundary
with patch(MOCK_CLIENT_PATH) as mock_client:
    mock_client.return_value.set_power = AsyncMock()
```

### ❌ Pitfall 2: Asserting Internal Calls

```python
# ❌ WRONG: Asserting coordinator methods
coordinator.async_set_temperature.assert_called_once()

# ✅ CORRECT: Assert observable state
state = hass.states.get("climate.entity_id")
assert state.attributes["temperature"] == 22.0
```

### ❌ Pitfall 3: Accessing Integration Internals

```python
# ❌ WRONG: Importing internal classes
from custom_components.melcloudhome.climate import MELCloudHomeClimate
entity = MELCloudHomeClimate(coordinator, unit, building, entry)

# ✅ CORRECT: Test through state machine
state = hass.states.get("climate.entity_id")
```

### ❌ Pitfall 5: A Green Test That Never Waited for the Data

Since [ADR-021](decisions/021-deferred-startup-fetch.md) the first energy/telemetry fetch runs as a
background task, and `hass.async_block_till_done()` **does not await background tasks**. A test that
sets the integration up and asserts immediately sees the pre-fetch state — `unknown`, or an
attribute reading `null` — and passes against it.

```python
# ❌ WRONG: asserts before the background fetch has run, and still goes green
await setup_integration(hass)
await hass.async_block_till_done()
assert hass.states.get(SENSOR).attributes["last_reading"] is None   # meaningless

# ✅ RIGHT: await the background task, and disable the websocket so it terminates
entry = MockConfigEntry(domain=DOMAIN, data={...}, options={CONF_ENABLE_WEBSOCKET: False})
await setup_integration(hass, entry)
await hass.async_block_till_done(wait_background_tasks=True)
```

`wait_background_tasks=True` on its own **hangs**: the websocket listener is also a background task
and it reconnects forever, so the entry must set `CONF_ENABLE_WEBSOCKET: False`. Both are needed
together. `tests/integration/test_reading_provenance.py::_setup_with_telemetry` is the reference
implementation.

### ❌ Pitfall 4: Testing Implementation, Not Behavior

```python
# ❌ WRONG: Testing that cache is used
assert coordinator._last_call_time is not None

# ✅ CORRECT: Testing the immediate state update after a write
await set_temperature(20.0)
# Verify the entity reads 20.0 before the next poll, via cassette or mock
```

---

## Running Tests

### Run All Tests

```bash
# API unit tests (native, fast)
make test-api

# Integration tests only
make test-integration

# E2E tests only
make test-e2e

# All tests with combined coverage
make test

# Note: Integration and E2E tests run in separate Docker services.
# See docker-compose.test.yml for test environment setup.
```

### Docker Compose Test Details

**Why Docker Compose?**

- The HA test packages pin Home Assistant and its dependencies, which conflict with `uv.lock`
- The latest HA needs Python 3.14; the floor's test package only installs on Python 3.13
- E2E tests need mock MELCloud server with rate limiting
- Docker Compose provides isolated environment with both services

**What happens when you run `make test`:**

1. Runs API unit tests natively (creates `.coverage` file)
2. Starts mock MELCloud server (with rate limiting enabled)
3. Runs integration-tests service (Python 3.14, WITH pytest-homeassistant, appends to `.coverage`)
4. Runs e2e-tests service (Python 3.14, WITHOUT an HA test package, appends to `.coverage`, generates final reports)
5. Tears down containers

`make test-integration-floor` runs the floor separately, in the `integration-tests-floor` service on the Python 3.13 image.

### Running Targeted Tests (Debugging)

**Test type requirements:**

| Test Type   | Mock Server? | Docker? | Why                                                   |
| ----------- | ------------ | ------- | ----------------------------------------------------- |
| API unit    | ❌ No        | ❌ No   | Uses VCR cassettes (recorded responses)               |
| Integration | ❌ No        | ✅ Yes  | Mocks client with `patch()`, needs an HA test package |
| E2E         | ✅ Yes       | ✅ Yes  | Tests real HTTP stack with rate limiting              |

Different test types have different requirements:

**API unit tests** (VCR cassettes - no Docker needed):

```bash
# Run natively - very fast, no containers
pytest tests/api/test_auth.py -vv
pytest tests/api/test_auth.py::test_login_success -vv -s
pytest tests/api/test_client_ata.py -k "temperature" -vv
```

**Integration tests** (mocked client - no mock server needed):

```bash
# Run in Docker on the latest HA. --no-sync keeps HA's pinned versions
# (a plain `uv run` re-syncs to uv.lock); -p no:respx is required by
# pytest-homeassistant.
docker compose -f docker-compose.test.yml run --rm integration-tests \
  sh -c "uv pip install -r ci/latest-ha/requirements.txt && \
         uv run --no-sync pytest tests/integration/test_climate_ata.py -p no:respx -vv"

# Run specific test function
docker compose -f docker-compose.test.yml run --rm integration-tests \
  sh -c "uv pip install -r ci/latest-ha/requirements.txt && \
         uv run --no-sync pytest tests/integration/test_climate_ata.py::test_set_temperature -p no:respx -vv -s"

# Interactive shell for debugging
docker compose -f docker-compose.test.yml run --rm integration-tests bash
# Then inside container:
# uv pip install -r ci/latest-ha/requirements.txt
# uv run --no-sync pytest tests/integration/test_climate_ata.py -p no:respx -vv
```

**E2E tests** (real HTTP stack - REQUIRES mock server):

```bash
# 1. Start mock server first (REQUIRED for E2E)
docker-compose -f docker-compose.test.yml up -d melcloud-mock

# 2. Run E2E test
docker-compose -f docker-compose.test.yml run --rm e2e-tests \
  sh -c "uv run pytest tests/api/test_rate_limiting_e2e.py -vv -s"

# Run specific E2E test
docker-compose -f docker-compose.test.yml run --rm e2e-tests \
  sh -c "uv run pytest tests/api/test_rate_limiting_e2e.py::test_scene_with_three_devices -vv -s"

# 3. Cleanup when done
docker-compose -f docker-compose.test.yml down
```

**Useful pytest flags:**

- `-vv` - Very verbose (show full diffs, test names)
- `-s` - Show print statements (disable output capture)
- `--pdb` - Drop into debugger on failure
- `-k "pattern"` - Run tests matching pattern (e.g., `-k "temperature"`)
- `--lf` - Run last failed tests only
- `--tb=short` - Shorter traceback format

### Run with Coverage

```bash
# API coverage only (local, native)
pytest tests/api/ --cov=custom_components.melcloudhome.api --cov-report term-missing -vv

# Full test suite with coverage (use Makefile)
make test
```

### Update VCR Cassettes

```bash
# Re-record cassettes (requires real API credentials in .env). Control tests
# write to real devices: follow tests/api/VCR_RECORDING.md, one file at a time.
pytest tests/api/test_file.py --record-mode=rewrite -v
```

### Snapshot Testing

```bash
# Update snapshots (for entity state dumps, JSON responses)
pytest tests/ --snapshot-update
```

---

## HACS Quality Standards

When publishing to HACS, ensure:

### Required Files

- `manifest.json` with keys: `domain`, `documentation`, `issue_tracker`, `codeowners`, `name`, `version`
- Comprehensive `README.md`
- `hacs.json` for HACS-specific configuration
- GitHub releases for version management

### Best Practices

- Register with [home-assistant/brands](https://github.com/home-assistant/brands) for UI compliance
- Follow semantic versioning
- Provide clear installation instructions
- Document breaking changes in releases

---

## References

### Official Documentation

- [Home Assistant: Testing your code](https://developers.home-assistant.io/docs/development_testing/)
- [Home Assistant: Creating a custom integration](https://developers.home-assistant.io/docs/creating_integration_manifest)
- [HACS: Integration requirements](https://www.hacs.xyz/docs/publish/integration/)
- [HACS: Publishing standards](https://www.hacs.xyz/docs/publish/start/)

### Community Resources

- [Building a HA Custom Component Part 2: Unit Testing and CI](https://aarongodfrey.dev/home%20automation/building_a_home_assistant_custom_component_part_2/)
- [pytest-homeassistant](https://pypi.org/project/pytest-homeassistant/) (HA's official test package, HA 2026.11 onward)
- [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) (retired after HA 2026.10.4; used for the floor run)
- [HA Community: Best practices for custom components](https://community.home-assistant.io/t/best-practices-to-develop-and-maintain-a-custom-component/339295)

### Working Examples in This Project

**Primary references** - these are the source of truth:

**Integration Tests:**

- `tests/integration/conftest.py` - **Start here.** All shared helpers and setup factories live here.
- `tests/integration/test_climate_ata.py` - ATA device testing patterns (uses conftest helpers)
- `tests/integration/test_sensor_atw.py` - ATW sensor patterns (uses conftest helpers, no inline boilerplate)
- `tests/integration/test_config_flow.py` - Config flow validation
- `tests/integration/test_init.py` - Integration setup/teardown

**API Tests:**

- `tests/api/test_auth.py` - Authentication with VCR cassettes
- `tests/api/test_client_ata.py` - ATA device control
- `tests/api/test_client_atw.py` - ATW device control

**External References:**

- **HA Core:** `homeassistant/tests/components/demo/test_climate.py`
- **Platinum integrations:** Philips Hue, deCONZ, National Weather Service

---

## Quick Reference Checklist

Before submitting a PR with new tests:

- [ ] Integration tests mock at API client boundary ONLY
- [ ] Integration tests use `hass.states` and `hass.services` exclusively
- [ ] No assertions on internal coordinator/entity method calls
- [ ] No direct imports of internal classes (coordinator, entity classes)
- [ ] No local `create_mock_*` functions — use or extend conftest helpers instead
- [ ] No local `MOCK_CLIENT_PATH` constant — import from conftest
- [ ] No inline `MockConfigEntry` + `async_setup` block — use `setup_ata/atw_integration_custom()`
- [ ] API tests use VCR cassettes or appropriate mocks
- [ ] Tests follow naming convention: `test_<feature>_<scenario>`
- [ ] Tests include docstrings explaining what's being tested
- [ ] All tests pass: `make test`
- [ ] Coverage improved: `pytest tests/ --cov=custom_components.melcloudhome --cov-report term-missing`
- [ ] No new pylint/mypy errors: `make all`

---

## Questions?

If unsure about testing approach:

1. **Study working tests first** - See files listed in References section above
2. **Check principles** - Review this document for patterns and anti-patterns
3. **Review HA core** - Look at similar features in `homeassistant/tests/`
4. **Ask yourself** - "Am I testing observable user behavior, or internal implementation?"

**Rule of thumb:** If your test would break when refactoring the coordinator but the integration still works for users, you're testing the wrong thing.

**Don't duplicate** - Tests are the single source of truth for implementation patterns. This document explains the "why", tests show the "how".
