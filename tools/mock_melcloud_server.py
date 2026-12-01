#!/usr/bin/env python3
"""Mock MELCloud Home API Server

A lightweight HTTP server that mimics the MELCloud Home API for development and testing.
Supports both Air-to-Air (ATA) and Air-to-Water (ATW) devices.

Usage:
    python tools/mock_melcloud_server.py                 # Default: 0.0.0.0:8080
    python tools/mock_melcloud_server.py --port 9090     # Custom port
    python tools/mock_melcloud_server.py --debug         # Enable debug logging
    python tools/mock_melcloud_server.py --host 127.0.0.1 --port 8888  # Custom both

Architecture:
    - Single unified API for both device types
    - Shared authentication (OAuth)
    - Multi-type container (UserContext returns both types)
    - Device-specific control endpoints
    - 3-way valve simulation for ATW devices

Reference:
    - Implementation Plan: docs/development/mock-server-implementation-plan.md
    - Architecture: docs/architecture.md
    - ATA API: docs/api/ata-api-reference.md
    - ATW API: docs/api/atw-api-reference.md
"""

import argparse
import asyncio
import hashlib
import json
import logging
import random
import signal
from datetime import UTC, datetime, timedelta
from time import time
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp_cors
from aiohttp import web

# Configure module logger
logger = logging.getLogger(__name__)


# Dataset id -> (base temperature, hidden). `hidden` mirrors the vendor's
# hardcoded per-dataset-id constant:
# a presentation default, not a capability signal.
#
# Suffixed series the unit's hardware lacks are served as a constant 25. The
# real server has been seen doing that (2026-08-21) and also returning an empty
# series (2026-01-14, 2026-08-23) - see docs/api/atw-api-reference.md. 25 is the
# deliberate choice here because it is the unkind one: an empty series is
# discarded by the parser, while a plausible number only stays out of the
# entities if the capability filter works. A kind mock is what hid the
# HasZone2 bug for seven months.
INTEMP_DATASETS = {
    "set_tank_water_temperature": (50.0, False),
    "tank_water_temperature": (48.5, False),
    "flow_temperature": (45.0, False),
    "return_temperature": (42.0, False),
    "flow_temperature_zone1": (44.0, True),
    "return_temperature_zone1": (41.0, True),
    "flow_temperature_zone2": (38.0, True),
    "return_temperature_zone2": (35.0, True),
    "flow_temperature_boiler": (46.0, True),
    "return_temperature_boiler": (43.0, True),
}
ABSENT_HARDWARE_PLACEHOLDER = 25.0


def _safe_log(value: Any) -> str:
    """Strip newlines from request-controlled values before logging.

    Prevents log forging (CWE-117): without this, a value containing
    \\r or \\n could make a single log call appear as multiple log lines.
    Always coerces to str and replaces — no branching — since CodeQL's
    log-injection sanitizer recognition requires an unconditional
    replace() call to treat this as a barrier.
    """
    return str(value).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


# Rate limiting configuration
ENABLE_RATE_LIMITING = True  # Set to False to disable for testing
RATE_LIMIT_INTERVAL = 0.5  # seconds

# Global rate limiting state
rate_limit_lock = asyncio.Lock()
last_request_time = 0.0

# WS + control paths bypass rate limiting: prod's WS infra (API Gateway +
# Lambda hash endpoint) is separate from the BFF the limiter simulates, and
# the client opens /ws immediately after /ws/token — limiting them livelocks
# the listener (token 200 -> upgrade 429 -> backoff -> repeat).
RATE_LIMIT_EXEMPT_PATHS = {"/ws", "/ws/", "/ws/token", "/_mock/ws"}


@web.middleware
async def rate_limit_middleware(request, handler):
    """Enforce rate limiting on all requests."""
    if not ENABLE_RATE_LIMITING:
        return await handler(request)

    if request.path in RATE_LIMIT_EXEMPT_PATHS:
        return await handler(request)

    global last_request_time

    async with rate_limit_lock:
        elapsed = time() - last_request_time
        if elapsed < RATE_LIMIT_INTERVAL:
            # Return 429 Too Many Requests
            logger.debug(
                "Rate limit exceeded: %.3fs since last request (min %.3fs)",
                elapsed,
                RATE_LIMIT_INTERVAL,
            )
            return web.Response(
                status=429,
                text=json.dumps({"error": "Rate limit exceeded"}),
                content_type="application/json",
            )
        last_request_time = time()

    return await handler(request)


# Fixed WS credential — the real Lambda issues a per-user uuid where
# hash == userId (#175 capture); one constant is all the mock needs.
MOCK_WS_HASH = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

# Wire-format mapping for ATA deltas, per the #175 captures: the socket sends
# NATIVELY TYPED values (int enums, bools, floats) even though REST /context
# stringifies everything. The integration only reads setting NAMES (values
# trigger a refresh, never parsed), so unlisted enum ints are plausible
# placeholders — only 3=Cool, 4=Fan, 0=Auto(fan) were captured.
_ATA_OPERATION_MODE_ENUM = {"Heat": 1, "Dry": 2, "Cool": 3, "Fan": 4, "Automatic": 8}
_ATA_VANE_ENUM = {"Auto": 0, "Swing": 7}  # 6/7 = swing captured; rest plausible
# Only 0=Auto confirmed from capture; 1-5 for One..Five are plausible placeholders.
_ATA_FAN_SPEED_ENUM = {"Auto": 0, "One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}

ATA_WIRE_MAP = {
    "power": ("Power", bool),
    "set_temperature": ("SetTemperature", float),
    "operation_mode": ("OperationMode", lambda v: _ATA_OPERATION_MODE_ENUM.get(v, 1)),
    "set_fan_speed": ("SetFanSpeed", lambda v: _ATA_FAN_SPEED_ENUM.get(v, 0)),
    "vane_vertical_direction": (
        "VaneVerticalDirection",
        lambda v: _ATA_VANE_ENUM.get(v, 0),
    ),
    "vane_horizontal_direction": (
        "VaneHorizontalDirection",
        lambda v: _ATA_VANE_ENUM.get(v, 0),
    ),
    "in_standby_mode": ("InStandbyMode", bool),
}


def _actual_fan_speed(state: dict[str, Any]) -> str:
    """Derive ActualFanSpeed the way a real indoor unit reports it.

    The real API sends this field on every ATA unit, so omitting it made the
    mock's /context unlike anything a real server returns. A running unit
    reports the speed it picked and never "Auto"; a unit that is off reports
    "Off".

    ponytail: Auto resolves to a fixed middle speed rather than modelling the
    unit's own logic. Real hardware modulates minute to minute (observed
    two/one alternating on consecutive polls), which nothing here needs.
    """
    if not state["power"] or state["in_standby_mode"]:
        return "Off"
    requested = state["set_fan_speed"]
    return "Three" if requested == "Auto" else requested


def _delta_frame(unit_id: str, settings: list) -> list:
    """One unitStateChanged frame in the wire shape the socket sends."""
    return [
        {
            "messageType": "unitStateChanged",
            "Data": {"id": unit_id, "settings": settings},
        }
    ]


def _atw_wire_name(key: str) -> str:
    """snake_case -> PascalCase. ASSUMPTION: no ATW frame has ever been
    captured; verify against Andrew's prod soak (backlog) and correct here."""
    return "".join(part.capitalize() for part in key.split("_"))


# Paths that don't require Bearer auth
# /ws is hash-in-URL auth (the real client sends no Authorization header on
# the upgrade — matching prod). Both spellings: the client builds
# "{host}/?hash=", so the mock's path arrives as "/ws/" (trailing slash).
AUTH_EXEMPT_PATHS = {
    "/api/login",
    "/api/auth/login",
    "/connect/token",
    "/ws",
    "/ws/",
}


@web.middleware
async def bearer_auth_middleware(request, handler):
    """Reject data endpoint requests without a Bearer token.

    Catches client bugs where Authorization header is missing or malformed.
    Auth endpoints (login, token) are exempt.
    """
    if request.path not in AUTH_EXEMPT_PATHS:
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            logger.warning(
                "🔒 Rejected %s %s — missing Bearer token", request.method, request.path
            )
            return web.json_response(
                {"error": "unauthorized", "error_description": "Bearer token required"},
                status=401,
            )

    return await handler(request)


class MockMELCloudServer:
    """Mock MELCloud Home API server supporting ATA and ATW devices."""

    def __init__(self) -> None:
        """Initialize mock server with default device states."""
        self.ata_states = self._init_ata_devices()
        self.atw_states = self._init_atw_devices()
        self.buildings = self._init_buildings()
        self.guest_buildings = self._init_guest_buildings()
        self.ws_clients: set[web.WebSocketResponse] = set()
        self.ws_accept_then_close = False
        self.ws_reject_hash = False
        # Test-only: HTTP statuses the next /context calls answer with, in order
        self.context_fail_queue: list[int] = []

    def _init_ata_devices(self) -> dict[str, dict[str, Any]]:
        """Initialize default ATA (Air-to-Air) device states.

        Returns 2 ATA devices by default:
        - Living Room AC
        - Bedroom AC

        Note: Using UUIDs for cleaner entity names (e.g., "MELCloudHome 0efc 76db")
        """
        return {
            "0efc1234-5678-9abc-def0-1234567887db": {
                "name": "Living Room AC",
                "power": True,
                "operation_mode": "Heat",
                "set_temperature": 21.0,
                "room_temperature": 20.5,
                "set_fan_speed": "Auto",
                "vane_vertical_direction": "Auto",
                "vane_horizontal_direction": "Auto",
                "in_standby_mode": False,
                "is_in_error": False,
                # All three configured, so the full set of protection-mode
                # entities is exercised in the dev environment.
                "frost_protection": {
                    "active": False,
                    "enabled": True,
                    "min": 10,
                    "max": 12,
                },
                "overheat_protection": {
                    "active": False,
                    "enabled": False,
                    "min": 35,
                    "max": 37,
                },
                "holiday_mode": {
                    "enabled": True,
                    "active": False,
                    "startDate": "2026-07-20T18:30:53.79",
                    "endDate": "2026-07-22T12:00:00",
                },
            },
            "bf8d5678-90ab-cdef-0123-456789ab5119": {
                "name": "Bedroom AC",
                "power": False,
                "operation_mode": "Cool",
                "set_temperature": 22.0,
                "room_temperature": 21.0,
                "set_fan_speed": "Two",
                "vane_vertical_direction": "Three",
                "vane_horizontal_direction": "Centre",
                "in_standby_mode": False,
                "is_in_error": False,
                # Frost protection only, at the server-side default the real API
                # returns for every ATA unit whether or not it was ever set up.
                # Overheat and holiday mode stay null, so this unit covers the
                # "entity not created" path.
                "frost_protection": {
                    "active": False,
                    "enabled": False,
                    "min": 10,
                    "max": 12,
                },
                "overheat_protection": None,
                "holiday_mode": None,
            },
        }

    def _init_atw_devices(self) -> dict[str, dict[str, Any]]:
        """Initialize default ATW (Air-to-Water) device states.

        Returns 2 ATW devices by default:
        - House Heat Pump (single zone + DHW)
        - Dual Zone Heat Pump (zone 1 + zone 2 + DHW)

        Note: Using UUID that matches chrome_override test data
        """
        return {
            "bf2d256c-42ac-4799-a6d8-c6ab433e5666": {
                "name": "House Heat Pump",
                "power": True,
                "operation_mode": "HeatRoomTemperature",  # STATUS: What's heating now
                "operation_mode_zone1": "HeatRoomTemperature",  # CONTROL: How to heat zone
                "set_temperature_zone1": 21.0,
                "room_temperature_zone1": 20.0,
                "set_tank_water_temperature": 50.0,
                "tank_water_temperature": 48.5,
                "forced_hot_water_mode": False,
                "has_zone2": False,
                "in_standby_mode": False,
                "is_in_error": False,
                "ftc_model": 4,  # API internal value, mapping to physical FTC controller unknown
                "outdoor_temperature": 7.5,
            },
            "aed21234-5678-9abc-def0-123456789abc": {
                "name": "Dual Zone Heat Pump",
                "power": True,
                "operation_mode": "Heating",
                "operation_mode_zone1": "HeatFlowTemperature",
                "set_temperature_zone1": 19.0,
                "room_temperature_zone1": 21.0,
                "operation_mode_zone2": "HeatFlowTemperature",
                "set_temperature_zone2": 21.0,
                "room_temperature_zone2": 21.0,
                "set_tank_water_temperature": 40.0,
                "tank_water_temperature": 40.0,
                "forced_hot_water_mode": False,
                "has_zone2": True,
                "has_boiler": True,
                "in_standby_mode": False,
                "is_in_error": False,
                "ftc_model": 5,
                "outdoor_temperature": 3.0,
            },
        }

    def _ata_protection_modes(self, unit_id: str) -> dict[str, Any]:
        """Return the unit-level protection-mode objects for an ATA unit.

        These sit alongside "settings" and "capabilities" in the real /context
        payload, not inside them, and are null until the mode has been configured
        (except frostProtection, which the API defaults on every unit).
        """
        state = self.ata_states[unit_id]
        return {
            "frostProtection": state.get("frost_protection"),
            "overheatProtection": state.get("overheat_protection"),
            "holidayMode": state.get("holiday_mode"),
        }

    def _init_buildings(self) -> dict[str, dict[str, Any]]:
        """Initialize building structure with device assignments."""
        return {
            "building-home": {
                "id": "building-home",
                "name": "My Home",
                "timezone": "Europe/London",
                "ata_unit_ids": [
                    "0efc1234-5678-9abc-def0-1234567887db",
                    "bf8d5678-90ab-cdef-0123-456789ab5119",
                ],
                "atw_unit_ids": ["bf2d256c-42ac-4799-a6d8-c6ab433e5666"],
            },
        }

    def _init_guest_buildings(self) -> dict[str, dict[str, Any]]:
        """Initialize guest buildings (shared device access).

        Real-world use case: Users with guest access to other users' buildings.
        Guest buildings have full control capabilities, identical to owned buildings.
        """
        return {
            "building-guest": {
                "id": "building-guest",
                "name": "Shared Building",
                "timezone": "Europe/Madrid",
                "ata_unit_ids": [],
                "atw_unit_ids": ["aed21234-5678-9abc-def0-123456789abc"],
            },
        }

    def create_app(self) -> web.Application:
        """Create aiohttp application with routes."""
        app = web.Application(
            middlewares=[rate_limit_middleware, bearer_auth_middleware]
        )

        # Configure CORS to allow web client access from melcloudhome.com
        cors = aiohttp_cors.setup(
            app,
            defaults={
                "*": aiohttp_cors.ResourceOptions(
                    allow_credentials=True,
                    expose_headers="*",
                    allow_headers="*",
                    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                )
            },
        )

        # Authentication (legacy mock login paths for compatibility)
        auth_route = app.router.add_post("/api/auth/login", self.handle_login)
        login_route = app.router.add_post("/api/login", self.handle_login)

        # OAuth token endpoint (matches real IdentityServer)
        token_route = app.router.add_post("/connect/token", self.handle_token)

        # Device discovery (mobile BFF path)
        context_route = app.router.add_get("/context", self.handle_user_context)

        # Device control (mobile BFF paths)
        ata_route = app.router.add_put(
            "/monitor/ataunit/{unit_id}", self.handle_ata_control
        )
        atw_route = app.router.add_put(
            "/monitor/atwunit/{unit_id}", self.handle_atw_control
        )

        # Schedule endpoints (mobile BFF paths)
        schedule_get = app.router.add_get(
            "/monitor/atwcloudschedule/{unit_id}", self.handle_schedule
        )
        schedule_post = app.router.add_post(
            "/monitor/atwcloudschedule/{unit_id}", self.handle_schedule
        )
        schedule_enabled_get = app.router.add_get(
            "/monitor/atwcloudschedule/{unit_id}/enabled",
            self.handle_schedule_enabled_get,
        )
        schedule_enabled_put = app.router.add_put(
            "/monitor/atwcloudschedule/{unit_id}/enabled",
            self.handle_schedule_enabled_put,
        )

        # Telemetry endpoints (mobile BFF paths)
        energy_route = app.router.add_get(
            "/telemetry/telemetry/energy/{unit_id}", self.handle_telemetry_energy
        )
        actual_route = app.router.add_get(
            "/telemetry/telemetry/actual/{unit_id}", self.handle_telemetry_actual
        )

        # Report endpoints (mobile BFF path)
        trendsummary_route = app.router.add_get(
            "/report/v1/trendsummary", self.get_trend_summary
        )
        comfort_graph_route = app.router.add_get(
            "/report/v1/comfort-graph", self.get_comfort_graph
        )
        internal_temps_route = app.router.add_get(
            "/report/v1/internaltemperatures", self.get_internal_temperatures
        )
        combined_energy_route = app.router.add_get(
            "/report/v1/combined-energy", self.get_combined_energy
        )

        # WebSocket endpoints (not added to CORS — native ws handshake, no CORS preflight)
        app.router.add_get("/ws/token", self.handle_ws_token)
        app.router.add_get("/ws", self.handle_ws_upgrade)
        app.router.add_get("/ws/", self.handle_ws_upgrade)

        # Test-only fault-injection control (not added to CORS)
        app.router.add_post("/_mock/ws", self.handle_ws_control)

        # Add CORS to all routes
        for route in [
            auth_route,
            login_route,
            token_route,
            context_route,
            ata_route,
            atw_route,
            schedule_get,
            schedule_post,
            schedule_enabled_get,
            schedule_enabled_put,
            energy_route,
            actual_route,
            trendsummary_route,
            comfort_graph_route,
            internal_temps_route,
            combined_energy_route,
        ]:
            cors.add(route)

        return app

    async def handle_ws_token(self, request: web.Request) -> web.Response:
        """GET /ws/token - WS credential (bearer-checked by middleware)."""
        return web.json_response({"hash": MOCK_WS_HASH, "userId": MOCK_WS_HASH})

    async def handle_ws_upgrade(self, request: web.Request) -> web.WebSocketResponse:
        """GET /ws?hash= - upgrade; server-push only, inbound is discarded."""
        if self.ws_reject_hash or request.query.get("hash") != MOCK_WS_HASH:
            raise web.HTTPForbidden(reason="bad hash")
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if self.ws_accept_then_close:
            await ws.close()  # churn scenario: 101 then instant close
            return ws
        self.ws_clients.add(ws)
        logger.info("🔌 WS client connected (%d total)", len(self.ws_clients))
        try:
            async for _msg in ws:
                pass  # real clients send nothing, not even a subscribe
        finally:
            self.ws_clients.discard(ws)
            logger.info("🔌 WS client disconnected (%d left)", len(self.ws_clients))
        return ws

    async def _send_frame(self, frame: list) -> None:
        """Send one frame to every connected socket, dropping dead ones."""
        for ws in set(self.ws_clients):
            try:
                await ws.send_json(frame)
            except (ConnectionResetError, RuntimeError):
                self.ws_clients.discard(ws)

    async def handle_ws_control(self, request: web.Request) -> web.Response:
        """POST /_mock/ws - test-only fault injection (bearer-checked).

        Requires the mock bearer like every other endpoint: the server binds
        0.0.0.0 for Docker, so an unauthenticated control endpoint would let
        any LAN peer inject faults when the mock runs outside a container.
        """
        body = await request.json()
        action = body.get("action")
        if action == "close-now":
            for ws in set(self.ws_clients):
                await ws.close()
            self.ws_clients.clear()
        elif action == "accept-then-close":
            self.ws_accept_then_close = True
        elif action == "reject-hash":
            self.ws_reject_hash = True
        elif action == "clear":
            self.ws_accept_then_close = False
            self.ws_reject_hash = False
            self.context_fail_queue = []
        elif action == "fail-context":
            # Next `count` /context calls answer with `status` (default one 503)
            self.context_fail_queue = [int(body.get("status", 503))] * int(
                body.get("count", 1)
            )
        elif action == "emit-delta":
            if "unit_id" not in body or "settings" not in body:
                return web.json_response(
                    {"error": "emit-delta requires unit_id and settings"}, status=400
                )
            await self._send_frame(_delta_frame(body["unit_id"], body["settings"]))
        elif action == "status":
            return web.json_response({"clients": len(self.ws_clients)})
        else:
            return web.json_response({"error": f"unknown action {action}"}, status=400)
        logger.info("🎛️  WS control: %s", _safe_log(action))
        return web.json_response({"ok": True})

    async def _broadcast_delta(self, unit_id, changed, wire_map=None):
        """Push one unitStateChanged frame for `changed` to every socket.

        wire_map maps internal keys -> (WireName, coercer); keys absent from
        the map fall back to PascalCase name + raw value (the ATW path).
        """
        settings = []
        for key, value in changed.items():
            if wire_map and key in wire_map:
                name, coerce = wire_map[key]
                settings.append({"name": name, "value": coerce(value)})
            else:
                settings.append({"name": _atw_wire_name(key), "value": value})
        if not settings or not self.ws_clients:
            return
        await self._send_frame(_delta_frame(unit_id, settings))
        logger.info(
            "📡 WS delta for %s: %s",
            _safe_log(unit_id),
            _safe_log([s["name"] for s in settings]),
        )

    async def handle_login(self, request: web.Request) -> web.Response:
        """Mock OAuth login endpoint.

        Architecture: Shared authentication for all device types

        Note: No token validation in subsequent requests (design decision).
        Returns valid-looking tokens for integration compatibility.
        """
        try:
            body = await request.json()
        except json.JSONDecodeError:
            return web.json_response(
                {"error": "invalid_request", "error_description": "Invalid JSON"},
                status=400,
            )

        email = body.get("email")
        password = body.get("password")

        # Validate password (for reauth testing)
        # Accept anything EXCEPT "WRONG_PASSWORD"
        if email and password:
            # Sanitize before logging: strip newlines so request-controlled
            # input can't forge fake log lines (CWE-117).
            safe_email = (
                str(email).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
            )
            if password == "WRONG_PASSWORD":
                logger.warning(
                    "🔐 Login: %s (mock - REJECTED: WRONG_PASSWORD)", safe_email
                )
                return web.json_response(
                    {
                        "error": "invalid_credentials",
                        "error_description": "Invalid email or password",
                    },
                    status=401,
                )
            else:
                logger.info("🔐 Login: %s (mock - success)", safe_email)
                return web.json_response(
                    {
                        "access_token": "mock-access-token-abc123",
                        "refresh_token": "mock-refresh-token-xyz789",
                        "expires_in": 3600,
                        "token_type": "Bearer",
                    }
                )

        return web.json_response(
            {
                "error": "invalid_credentials",
                "error_description": "Missing credentials",
            },
            status=401,
        )

    async def handle_token(self, request: web.Request) -> web.Response:
        """Mock OAuth token endpoint (POST /connect/token).

        Returns application/json (matching real IdentityServer behaviour).
        Supports authorization_code and refresh_token grant types.
        """
        data = await request.post()
        grant_type = data.get("grant_type")

        if grant_type in ("authorization_code", "refresh_token"):
            logger.info("🔑 Token: grant_type=%s (mock - success)", grant_type)
            return web.json_response(
                {
                    "access_token": "mock-access-token",
                    "refresh_token": "mock-refresh-token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": "openid profile email offline_access IdentityServerApi",
                }
            )
        return web.json_response({"error": "unsupported_grant_type"}, status=400)

    async def handle_user_context(self, request: web.Request) -> web.Response:
        """GET /context - Returns all devices (both types).

        Architecture: Multi-type container
        Format: {buildings: [...], guestBuildings: [...]}

        Supports:
        - buildings: Owned buildings (full access)
        - guestBuildings: Shared buildings (guest access, full control)
        """
        if self.context_fail_queue:
            status = self.context_fail_queue.pop(0)
            logger.info("🎛️  User Context Request answered with injected %d", status)
            return web.Response(status=status)
        logger.info("📋 User Context Request")

        buildings_response = []
        guest_buildings_response = []

        # Build owned buildings
        for building_id, building in self.buildings.items():
            # Build ATA units array
            ata_units = []
            for unit_id in building["ata_unit_ids"]:
                state = self.ata_states[unit_id]
                ata_units.append(
                    {
                        "id": unit_id,
                        "givenDisplayName": state.get("name", unit_id),
                        "rssi": -45,
                        "timeZone": building["timezone"],
                        "scheduleEnabled": False,
                        "settings": self._build_ata_settings(unit_id),
                        "capabilities": self._get_ata_capabilities(),
                        "schedule": [],
                        **self._ata_protection_modes(unit_id),
                    }
                )

            # Build ATW units array
            atw_units = []
            for unit_id in building["atw_unit_ids"]:
                state = self.atw_states[unit_id]
                atw_units.append(
                    {
                        "id": unit_id,
                        "givenDisplayName": state.get("name", unit_id),
                        "rssi": -42,
                        "timeZone": building["timezone"],
                        "scheduleEnabled": False,
                        "settings": self._build_atw_settings(unit_id),
                        "capabilities": self._get_atw_capabilities(unit_id),
                        "schedule": [],
                    }
                )

            buildings_response.append(
                {
                    "id": building_id,
                    "name": building["name"],
                    "timezone": building["timezone"],
                    "airToAirUnits": ata_units,  # ATA devices
                    "airToWaterUnits": atw_units,  # ATW devices
                }
            )

        # Build guest buildings (shared device access)
        for building_id, building in self.guest_buildings.items():
            # Build ATA units array
            guest_ata_units = []
            for unit_id in building["ata_unit_ids"]:
                state = self.ata_states[unit_id]
                guest_ata_units.append(
                    {
                        "id": unit_id,
                        "givenDisplayName": state.get("name", unit_id),
                        "rssi": -45,
                        "timeZone": building["timezone"],
                        "scheduleEnabled": False,
                        "settings": self._build_ata_settings(unit_id),
                        "capabilities": self._get_ata_capabilities(),
                        "schedule": [],
                        **self._ata_protection_modes(unit_id),
                    }
                )

            # Build ATW units array
            guest_atw_units = []
            for unit_id in building["atw_unit_ids"]:
                state = self.atw_states[unit_id]
                guest_atw_units.append(
                    {
                        "id": unit_id,
                        "givenDisplayName": state.get("name", unit_id),
                        "rssi": -42,
                        "timeZone": building["timezone"],
                        "scheduleEnabled": False,
                        "settings": self._build_atw_settings(unit_id),
                        "capabilities": self._get_atw_capabilities(unit_id),
                        "schedule": [],
                    }
                )

            guest_buildings_response.append(
                {
                    "id": building_id,
                    "name": building["name"],
                    "timezone": building["timezone"],
                    "airToAirUnits": guest_ata_units,
                    "airToWaterUnits": guest_atw_units,
                }
            )

        total_ata = sum(len(b["ata_unit_ids"]) for b in self.buildings.values()) + sum(
            len(b["ata_unit_ids"]) for b in self.guest_buildings.values()
        )
        total_atw = sum(len(b["atw_unit_ids"]) for b in self.buildings.values()) + sum(
            len(b["atw_unit_ids"]) for b in self.guest_buildings.values()
        )

        logger.info(
            "   ✅ Returned %d ATA + %d ATW devices (%d owned buildings, %d guest buildings)",
            total_ata,
            total_atw,
            len(buildings_response),
            len(guest_buildings_response),
        )

        return web.Response(
            text=json.dumps(
                {
                    "buildings": buildings_response,
                    "guestBuildings": guest_buildings_response,
                }
            ),
            content_type="text/plain",
            charset="utf-8",
        )

    async def handle_ata_control(self, request: web.Request) -> web.Response:
        """PUT /monitor/ataunit/{unit_id} - Control ATA device.

        Architecture: Device-specific endpoint
        Reference: docs/api/ata-api-reference.md

        Note: Auto-creates device if not found (permissive for testing)
        """
        unit_id = request.match_info.get("unit_id")

        try:
            body = await request.json()
        except json.JSONDecodeError:
            return web.json_response({"error": "Invalid JSON"}, status=400)

        # Auto-create device if not found (permissive for testing)
        if unit_id not in self.ata_states:
            logger.info("📝 Auto-creating ATA device: %s", _safe_log(unit_id))
            self.ata_states[unit_id] = {
                "name": f"ATA Device {len(self.ata_states) + 1}",
                "power": False,
                "operation_mode": "Heat",
                "set_temperature": 21.0,
                "room_temperature": 20.0,
                "set_fan_speed": "Auto",
                "vane_vertical_direction": "Auto",
                "vane_horizontal_direction": "Auto",
                "in_standby_mode": False,
                "is_in_error": False,
            }

        logger.info("🌡️  ATA Control: %s", _safe_log(unit_id))
        logger.debug("   Request: %s", _safe_log(json.dumps(body)))

        state = self.ata_states[unit_id]
        before = dict(state)

        # Update state based on non-null values (sparse update pattern)
        # Permissive: Accept all values, warn if suspicious

        if body.get("power") is not None:
            state["power"] = body["power"]
            logger.info("   ✅ Power: %s", _safe_log(body["power"]))

        if body.get("operationMode") is not None:
            mode = body["operationMode"]
            valid_modes = ["Heat", "Cool", "Automatic", "Dry", "Fan"]
            if mode not in valid_modes:
                logger.warning("   ⚠️  Unusual operation mode: %s", _safe_log(mode))
            state["operation_mode"] = mode
            logger.info("   ✅ Mode: %s", _safe_log(mode))

        if body.get("setTemperature") is not None:
            temp = body["setTemperature"]
            if temp < 10 or temp > 35:
                logger.warning(
                    "   ⚠️  Temperature %s°C outside typical range (10-35°C)",
                    _safe_log(temp),
                )
            state["set_temperature"] = temp
            logger.info("   ✅ Temperature: %s°C", _safe_log(temp))

        if body.get("setFanSpeed") is not None:
            state["set_fan_speed"] = body["setFanSpeed"]
            logger.info("   ✅ Fan: %s", _safe_log(body["setFanSpeed"]))

        if body.get("vaneVerticalDirection") is not None:
            state["vane_vertical_direction"] = body["vaneVerticalDirection"]
            logger.info(
                "   ✅ Vertical Vane: %s", _safe_log(body["vaneVerticalDirection"])
            )

        if body.get("vaneHorizontalDirection") is not None:
            state["vane_horizontal_direction"] = body["vaneHorizontalDirection"]
            logger.info(
                "   ✅ Horizontal Vane: %s", _safe_log(body["vaneHorizontalDirection"])
            )

        if body.get("inStandbyMode") is not None:
            state["in_standby_mode"] = body["inStandbyMode"]
            logger.info("   ✅ Standby: %s", _safe_log(body["inStandbyMode"]))

        # Print summary
        logger.info(
            "📊 State: Power=%s, Mode=%s, Target=%s°C, Current=%s°C",
            _safe_log(state["power"]),
            _safe_log(state["operation_mode"]),
            _safe_log(state["set_temperature"]),
            _safe_log(state["room_temperature"]),
        )

        changed = {k: v for k, v in state.items() if before.get(k) != v}
        await self._broadcast_delta(unit_id, changed, ATA_WIRE_MAP)

        # Real API returns 200 with empty body
        return web.Response(status=200, body=b"")

    async def handle_atw_control(self, request: web.Request) -> web.Response:
        """PUT /monitor/atwunit/{unit_id} - Control ATW device.

        Architecture: Device-specific endpoint
        Reference: docs/api/atw-api-reference.md
        3-Way Valve: Simulates physical limitation (DHW or Zone, not both)

        Note: Auto-creates device if not found (permissive for testing)
        """
        unit_id = request.match_info.get("unit_id")

        try:
            body = await request.json()
        except json.JSONDecodeError:
            return web.json_response({"error": "Invalid JSON"}, status=400)

        # Auto-create device if not found (permissive for testing)
        if unit_id not in self.atw_states:
            logger.info("📝 Auto-creating ATW device: %s", _safe_log(unit_id))
            self.atw_states[unit_id] = {
                "name": f"ATW Device {len(self.atw_states) + 1}",
                "power": True,
                "operation_mode": "HeatRoomTemperature",
                "operation_mode_zone1": "HeatRoomTemperature",
                "set_temperature_zone1": 21.0,
                "room_temperature_zone1": 20.0,
                "set_tank_water_temperature": 50.0,
                "tank_water_temperature": 48.5,
                "forced_hot_water_mode": False,
                "has_zone2": False,
                "operation_mode_zone2": "HeatRoomTemperature",
                "set_temperature_zone2": 21.0,
                "room_temperature_zone2": 20.0,
                "in_standby_mode": False,
                "is_in_error": False,
                "ftc_model": 4,
            }

        logger.info("♨️  ATW Control: %s", _safe_log(unit_id))
        logger.debug("   Request: %s", _safe_log(json.dumps(body)))

        state = self.atw_states[unit_id]
        before = dict(state)

        # Update state based on non-null values
        if body.get("power") is not None:
            state["power"] = body["power"]
            logger.info("   ✅ Power: %s", _safe_log(body["power"]))

        if body.get("setTemperatureZone1") is not None:
            temp = body["setTemperatureZone1"]
            if temp < 10 or temp > 30:
                logger.warning(
                    "   ⚠️  Zone temperature %s°C outside typical range (10-30°C)",
                    _safe_log(temp),
                )
            state["set_temperature_zone1"] = temp
            logger.info("   ✅ Zone 1 Target: %s°C", _safe_log(temp))

        if body.get("operationModeZone1") is not None:
            mode = body["operationModeZone1"]
            valid_modes = [
                "HeatRoomTemperature",
                "HeatFlowTemperature",
                "HeatCurve",
                "CoolRoomTemperature",
                "CoolFlowTemperature",
            ]
            if mode not in valid_modes:
                logger.warning("   ⚠️  Unusual zone operation mode: %s", _safe_log(mode))
            state["operation_mode_zone1"] = mode
            logger.info("   ✅ Zone 1 Mode: %s", _safe_log(mode))

        if body.get("setTemperatureZone2") is not None:
            temp = body["setTemperatureZone2"]
            if temp < 10 or temp > 30:
                logger.warning(
                    "   ⚠️  Zone 2 temperature %s°C outside typical range (10-30°C)",
                    _safe_log(temp),
                )
            state["set_temperature_zone2"] = temp
            logger.info("   ✅ Zone 2 Target: %s°C", _safe_log(temp))

        if body.get("operationModeZone2") is not None:
            mode = body["operationModeZone2"]
            valid_modes = [
                "HeatRoomTemperature",
                "HeatFlowTemperature",
                "HeatCurve",
                "CoolRoomTemperature",
                "CoolFlowTemperature",
            ]
            if mode not in valid_modes:
                logger.warning(
                    "   ⚠️  Unusual zone 2 operation mode: %s", _safe_log(mode)
                )
            state["operation_mode_zone2"] = mode
            logger.info("   ✅ Zone 2 Mode: %s", _safe_log(mode))

        if body.get("setTankWaterTemperature") is not None:
            temp = body["setTankWaterTemperature"]
            if temp < 40 or temp > 60:
                logger.warning(
                    "   ⚠️  DHW temperature %s°C outside typical range (40-60°C)",
                    _safe_log(temp),
                )
            state["set_tank_water_temperature"] = temp
            logger.info("   ✅ DHW Target: %s°C", _safe_log(temp))

        if body.get("forcedHotWaterMode") is not None:
            state["forced_hot_water_mode"] = body["forcedHotWaterMode"]
            logger.info("   ✅ Forced DHW: %s", _safe_log(body["forcedHotWaterMode"]))

        if body.get("inStandbyMode") is not None:
            # Real device behavior: Cannot enter standby mode when powered on
            # API accepts the command but device ignores it
            if body["inStandbyMode"] and state["power"]:
                logger.info(
                    "   ⚠️  Standby mode ON ignored (device powered on - realistic behavior)"
                )
                # Don't change state - matches real ATW device behavior
            else:
                state["in_standby_mode"] = body["inStandbyMode"]
                logger.info("   ✅ Standby: %s", _safe_log(body["inStandbyMode"]))

        # Update operation_mode STATUS based on 3-way valve logic
        self._update_atw_operation_mode(unit_id)

        # Print summary with 3-way valve status
        logger.info(
            "📊 State: Zone1=%s°C→%s°C, DHW=%s°C→%s°C",
            _safe_log(state["room_temperature_zone1"]),
            _safe_log(state["set_temperature_zone1"]),
            _safe_log(state["tank_water_temperature"]),
            _safe_log(state["set_tank_water_temperature"]),
        )
        self._log_3way_valve_status(unit_id)

        changed = {k: v for k, v in state.items() if before.get(k) != v}
        await self._broadcast_delta(unit_id, changed)

        # Real API returns 200 with empty body
        return web.Response(status=200, body=b"")

    def _update_atw_operation_mode(self, unit_id: str):
        """Update ATW operation_mode STATUS field based on 3-way valve logic.

        Architecture: 3-way valve behavior (architecture:line 264-305)

        Logic:
        - If forced_hot_water_mode: "HotWater"
        - Else if DHW < target: "HotWater"
        - Else if Zone needs heating/cooling: "Heating" or "Cooling"
        - Else: "Stop"

        Critical: operation_mode is STATUS (read-only), not control parameter
        Note: Real API returns "Heating" or "Cooling" (not mode-specific strings)
        """
        state = self.atw_states[unit_id]

        if not state["power"]:
            state["operation_mode"] = "Stop"
            return

        # Forced DHW mode takes priority
        if state["forced_hot_water_mode"]:
            state["operation_mode"] = "HotWater"
            return

        # Check if DHW needs heating
        dhw_needs_heat = (
            state["tank_water_temperature"] < state["set_tank_water_temperature"]
        )

        # Check zone mode to determine if heating or cooling
        zone_mode = state.get("operation_mode_zone1", "HeatRoomTemperature")
        is_cooling_mode = zone_mode.startswith("Cool")

        # Check if Zone 1 needs heating or cooling
        if is_cooling_mode:
            zone_needs_cooling = (
                state["room_temperature_zone1"] > state["set_temperature_zone1"]
            )
            if dhw_needs_heat:
                state["operation_mode"] = "HotWater"
            elif zone_needs_cooling:
                state["operation_mode"] = "Cooling"
            else:
                state["operation_mode"] = "Stop"
        else:
            zone_needs_heat = (
                state["room_temperature_zone1"] < state["set_temperature_zone1"]
            )
            if dhw_needs_heat:
                state["operation_mode"] = "HotWater"
            elif zone_needs_heat:
                state["operation_mode"] = "Heating"
            else:
                state["operation_mode"] = "Stop"

    async def handle_telemetry_energy(self, request: web.Request) -> web.Response:
        """GET /telemetry/telemetry/energy/{unit_id} - Get energy telemetry data.

        Returns hourly energy data for ATA devices only. ATW energy is served
        by get_combined_energy (ADR-027); ATW no longer calls this route.
        """
        from datetime import UTC, datetime, timedelta

        unit_id = request.match_info.get("unit_id")
        measure = request.rel_url.query.get("measure", "interval_energy_consumed")

        logger.info(
            "⚡ Energy telemetry request: unit=%s, measure=%s",
            _safe_log(unit_id),
            _safe_log(measure),
        )

        # Generate 24 hours of hourly energy data
        values = []
        now = datetime.now(UTC)

        # Generate realistic energy values (Wh per hour)
        for hour_ago in range(24, 0, -1):
            timestamp = (now - timedelta(hours=hour_ago)).replace(
                minute=0, second=0, microsecond=0
            )

            # ATW interval_energy_* values are kWh (the real API contract);
            # anything else (ATA cumulative measures) is Wh.
            if measure == "interval_energy_consumed":
                # Consumed: 2-4 kWh per hour
                value: float = random.randint(2000, 4000) / 1000
            elif measure == "interval_energy_produced":
                # Produced: 6-12 kWh per hour (COP ~3)
                value = random.randint(6000, 12000) / 1000
            else:
                value = 0

            # Known cloud quirk (issue #161): the real API re-sends a corrupt
            # 16-bit-wrapped reading (65536 * 100 Wh = 6553.6 kWh) for the
            # same hour on every poll, for days. Reproduce it at today's
            # 00:00 UTC so the hour key is stable across polls within a day.
            if timestamp == now.replace(hour=0, minute=0, second=0, microsecond=0):
                value = 6553.6 if measure.startswith("interval_energy") else 6553600

            values.append(
                {
                    "time": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                    "value": str(value),
                }
            )

        logger.info("⚡ Returning 24 hours of data for %s", _safe_log(measure))

        return web.Response(
            text=json.dumps(
                {
                    "deviceId": unit_id,
                    "measureData": [
                        {
                            "type": self._snake_to_camel(measure),
                            "values": values,
                        }
                    ],
                }
            ),
            content_type="text/plain",
            charset="utf-8",
        )

    async def handle_telemetry_actual(self, request: web.Request) -> web.Response:
        """GET /telemetry/telemetry/actual/{unit_id}?measure=rssi - Wi-Fi signal.

        Shaped like the real endpoint (measured, ADR-028): the first point is
        the last reading before "from", carried forward with its own stamp, then
        readings up to one hour after "from". Values are integer dBm strings and
        stamps are UTC. Only the integration's own request is modelled: any
        measure is answered as rssi, and a missing "from" is a 500.
        """
        from datetime import UTC, datetime, timedelta

        unit_id = request.match_info.get("unit_id", "")
        start = datetime.strptime(
            request.rel_url.query["from"], "%Y-%m-%d %H:%M"
        ).replace(tzinfo=UTC)
        end = min(start + timedelta(hours=1), datetime.now(UTC))

        base = -50 - sum(map(ord, unit_id)) % 20  # stable per unit, -50..-69
        values = []
        stamp = start - timedelta(minutes=3, seconds=17)  # the carry-forward point
        while stamp <= end:
            values.append(
                {
                    "time": stamp.strftime("%Y-%m-%d %H:%M:%S.000000000"),
                    "value": str(base - stamp.minute % 3),
                }
            )
            stamp += timedelta(minutes=10)

        logger.info(
            "📶 rssi telemetry request: unit=%s, %d points",
            _safe_log(unit_id),
            len(values),
        )
        return web.Response(
            text=json.dumps(
                {
                    "measureData": [
                        {"deviceId": unit_id, "type": "rssi", "values": values}
                    ],
                }
            ),
            content_type="text/plain",
            charset="utf-8",
        )

    def _unit_timezone(self, unit_id: str) -> str:
        """IANA zone of the building owning `unit_id`, as /context reports it.

        Same source as the per-unit "timeZone" key, so a client that reads that
        key and a client that reads these stamps agree.
        """
        for building in (*self.buildings.values(), *self.guest_buildings.values()):
            if (
                unit_id in building["ata_unit_ids"]
                or unit_id in building["atw_unit_ids"]
            ):
                return str(building["timezone"])
        return "UTC"

    def _parse_report_window(
        self, request: web.Request, unit_id: str
    ) -> tuple[datetime, datetime]:
        """Parse "from"/"to" and return them as NAIVE times in the unit's own zone.

        This is what the real server does, and getting it wrong makes the mock
        useless for the thing it is most needed for. The real server keeps each
        unit's points in that unit's local time: it interprets the window in
        that zone (an offset-less bound is taken as already-local, an explicit
        one is converted) and stamps the points it returns the same way. So a
        request for `to = 10:27Z` against a Europe/Stockholm unit comes back
        with stamps around 12:27, two hours AHEAD of UTC - measured against the
        real backend 2026-08-24.

        Two mistakes are therefore both possible and both invisible downstream,
        which is why this is one function and not three:

        - Emitting timezone-AWARE stamps. parse_api_timestamp converts an aware
          stamp and ignores the zone it was given, so the unit-timezone path is
          bypassed entirely and every unit looks identical.
        - Emitting naive UTC. The conversion then runs but on the wrong input,
          so ages come out wrong by the unit's offset while still differing
          per unit.

        The integration sends an explicit "Z" (api/client.py _report_params),
        so the bounds arrive aware; they are normalised to UTC and then shifted
        into the unit's zone.
        """
        zone = ZoneInfo(self._unit_timezone(unit_id))

        def to_unit_local(value: datetime) -> datetime:
            """UTC (aware or naive) -> naive wall-clock time in the unit's zone."""
            if value.tzinfo is None:
                value = value.replace(tzinfo=UTC)
            return value.astimezone(zone).replace(tzinfo=None)

        to_param = request.query.get("to", "")
        from_param = request.query.get("from", "")

        if to_param:
            to_time = to_unit_local(
                datetime.fromisoformat(to_param.replace(".0000000", ""))
            )
        else:
            to_time = to_unit_local(datetime.now(UTC))

        if from_param:
            from_time = to_unit_local(
                datetime.fromisoformat(from_param.replace(".0000000", ""))
            )
        else:
            from_time = to_time - timedelta(hours=1)

        return from_time, to_time

    async def get_trend_summary(self, request: web.Request) -> web.Response:
        """GET /report/v1/trendsummary - Temperature trend data.

        Models the real endpoint as it behaves since 2026-11-30, which is why
        it does not use _parse_report_window like the other report handlers:

        - A bound with "Z" or an offset is an HTTP 500.
        - A naive "from" only names a day: the response is the whole
          unit-local day containing it, from 00:00 to now (or to the next
          midnight for a past day). "to" is ignored.
        - Keys are PascalCase and the body is a one-element list.
        - Genuine readings carry millisecond stamps; hourly HH:00:00 points
          repeat the last value; every dataset ends in a synthetic point,
          stamped at "now" with 7 fractional digits for today, or equal to
          "To" for a past day.
        """
        unit_id = request.query.get("unitId")

        if not unit_id:
            return web.json_response({"error": "unitId required"}, status=400)

        try:
            bounds = [
                datetime.fromisoformat(request.query[k].replace(".0000000", ""))
                for k in ("from", "to")
                if k in request.query
            ]
        except ValueError:
            return web.json_response({"error": "bad from/to"}, status=400)
        if not bounds or any(b.tzinfo is not None for b in bounds):
            return web.Response(status=500, text="Internal Server Error")

        zone = ZoneInfo(self._unit_timezone(unit_id))
        now_local = datetime.now(UTC).astimezone(zone).replace(tzinfo=None)
        day_start = bounds[0].replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        is_today = day_start.date() == now_local.date()
        end = now_local if is_today else day_end

        def series(value: float) -> list[dict[str, Any]]:
            points: list[dict[str, Any]] = []
            current = day_start + timedelta(seconds=26, milliseconds=123)
            while current < end:
                points.append(
                    {"X": current.isoformat(timespec="milliseconds"), "Y": value}
                )
                current += timedelta(minutes=10)
            hour = day_start + timedelta(hours=1)
            while hour <= end:  # hourly carry-forwards
                points.append({"X": hour.isoformat(), "Y": value})
                hour += timedelta(hours=1)
            points.sort(key=lambda p: p["X"])
            if points and points[-1]["X"] == day_end.isoformat():
                points.pop()  # re-added below as the final point
            final = (
                now_local.isoformat(timespec="microseconds") + "0"
                if is_today
                else day_end.isoformat()
            )
            if day_start <= now_local:
                points.append({"X": final, "Y": value})
            return points

        # Check if device has outdoor sensor (Living Room AC has it, Bedroom doesn't)
        has_outdoor_sensor = unit_id == "0efc1234-5678-9abc-def0-1234567887db"

        label = "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS."
        datasets = [
            {
                "Id": "set_temperature",
                "Label": label + "SET_TEMPERATURE",
                "Data": series(21.0),
            },
            {
                "Id": "room_temperature",
                "Label": label + "ROOM_TEMPERATURE",
                "Data": series(20.5),
            },
        ]
        if has_outdoor_sensor:
            datasets.append(
                {
                    "Id": "outside_temperature",
                    "Label": label + "OUTDOOR_TEMPERATURE",
                    "Data": series(12.0),
                }
            )

        return web.Response(
            text=json.dumps(
                [
                    {
                        "ReportPeriod": 0,
                        "Datasets": datasets,
                        "Annotations": [],
                        "From": day_start.isoformat(),
                        "To": day_end.isoformat(),
                    }
                ]
            ),
            content_type="text/plain",
            charset="utf-8",
        )

    async def get_comfort_graph(self, request: web.Request) -> web.Response:
        """GET /report/v1/comfort-graph - ATW outdoor temperature data.

        Only models the OUTDOOR_TEMPERATURE dataset — the real endpoint also
        returns zone/tank temperature datasets and annotations, but
        get_atw_outdoor_temperature only reads OUTDOOR_TEMPERATURE.
        """
        unit_id = request.query.get("unitId")

        if not unit_id:
            return web.json_response({"error": "unitId required"}, status=400)
        if unit_id not in self.atw_states:
            return web.json_response({"error": "unit not found"}, status=404)

        from_time, to_time = self._parse_report_window(request, unit_id)

        outdoor_temp = self.atw_states[unit_id].get("outdoor_temperature", 10.0)

        datapoints = []
        current = from_time.replace(second=26)
        while current <= to_time:
            datapoints.append({"x": current.isoformat(), "y": outdoor_temp})
            current += timedelta(minutes=10)
        datapoints.append({"x": to_time.isoformat(), "y": outdoor_temp})  # to-echo

        datasets = [
            {
                "label": "REPORT.TREND_SUMMARY_REPORT.DATASET.LABELS.OUTDOOR_TEMPERATURE",
                "data": datapoints,
            }
        ]

        return web.Response(
            text=json.dumps(
                {"datasets": datasets, "annotations": [], "to": to_time.isoformat()}
            ),
            content_type="text/plain",
            charset="utf-8",
        )

    async def get_internal_temperatures(self, request: web.Request) -> web.Response:
        """GET /report/v1/internaltemperatures - all ATW water temperatures.

        Zone-2 datasets are emitted only for units with has_zone2, which models
        the assumption the integration's switch depends on (ADR-023). The real
        server has only ever been observed on single-zone units, which get 8
        datasets with the zone-2 pair absent. If a real two-zone capture ever
        shows the report omitting zone 2 for everyone, the integration switch is
        wrong - fix the integration, not this mock.
        """
        unit_id = request.query.get("unitId")
        if not unit_id:
            return web.json_response({"error": "unitId required"}, status=400)
        if unit_id not in self.atw_states:
            return web.json_response({"error": "unit not found"}, status=404)

        from_time, to_time = self._parse_report_window(request, unit_id)
        state = self.atw_states[unit_id]
        has_zone2 = state.get("has_zone2", False)
        has_boiler = state.get("has_boiler", False)

        datasets = []
        for dataset_id, (base, hidden) in INTEMP_DATASETS.items():
            if dataset_id.endswith("zone2") and not has_zone2:
                continue  # Server omits these entirely on single-zone units
            absent = (dataset_id.endswith("boiler") and not has_boiler) or (
                dataset_id.endswith("zone1") and not has_zone2
            )

            # Genuine readings carry arbitrary seconds (:16 here); the final
            # point is the server's synthetic echo of the query "to".
            data = []
            current = from_time.replace(second=16)
            while current <= to_time:
                value = (
                    ABSENT_HARDWARE_PLACEHOLDER
                    if absent
                    else round(base + random.uniform(-2, 2), 1)
                )
                data.append({"x": current.isoformat(), "y": value})
                current += timedelta(minutes=10)
            data.append({"x": to_time.isoformat(), "y": data[-1]["y"]})  # to-echo

            datasets.append(
                {
                    "id": dataset_id,
                    "label": f"REPORT.INTEMP_REPORT.DATASET.LABELS.{dataset_id.upper()}",
                    "data": data,
                    "hidden": hidden,
                }
            )

        logger.info(
            "🌡️  Internal temperatures: unit=%s, %d datasets",
            _safe_log(unit_id),
            len(datasets),
        )

        # Mobile API wraps the report in a list
        return web.Response(
            text=json.dumps(
                [{"datasets": datasets, "annotations": [], "to": to_time.isoformat()}]
            ),
            content_type="text/plain",
            charset="utf-8",
        )

    async def get_combined_energy(self, request: web.Request) -> web.Response:
        """GET /report/v1/combined-energy - ATW hourly energy for one local day.

        Mirrors the real server as measured 2026-09-24 (ADR-027): labels are the
        unit's naive local hour starts, idle hours are omitted, the in-progress
        hour grows through the hour, and a completed hour's value never changes.
        ATA units get HTTP 500, as on the real server. Values are derived from a
        hash of unit and hour, so repeated requests agree and the integration's
        delta tracking isn't fed random revisions.
        """
        unit_id = request.query.get("unitId")
        if not unit_id:
            return web.json_response({"error": "unitId required"}, status=400)
        if unit_id in self.ata_states:
            return web.json_response({"error": "not supported for ATA"}, status=500)
        if unit_id not in self.atw_states:
            return web.json_response({"error": "unit not found"}, status=404)

        from_local, to_local = self._parse_report_window(request, unit_id)
        now_local = (
            datetime.now(UTC)
            .astimezone(ZoneInfo(self._unit_timezone(unit_id)))
            .replace(tzinfo=None)
        )
        consumed, produced = [], []
        hour = from_local.replace(minute=0, second=0, microsecond=0)
        while hour < to_local and hour <= now_local:
            digest = hashlib.sha256(f"{unit_id}|{hour.isoformat()}".encode()).digest()
            if digest[0] % 5:  # about one hour in five is idle and omitted
                full = 0.1 + digest[1] / 255 * 0.9  # 0.1 to 1.0 kWh consumed
                fraction = min(1.0, (now_local - hour).total_seconds() / 3600)
                used = round(full * fraction, 4)
                consumed.append({"x": hour.isoformat(), "y": used})
                produced.append({"x": hour.isoformat(), "y": round(used * 3.2, 4)})
            hour += timedelta(hours=1)

        report = {
            "reportPeriod": 1,
            "datasets": [
                {"id": "interval_energy_consumed", "data": consumed},
                {"id": "interval_energy_produced", "data": produced},
                {"id": "outside_temperature", "data": []},
            ],
            "from": from_local.isoformat(),
            "to": to_local.isoformat(),
        }
        return web.Response(
            text=json.dumps([report]), content_type="text/plain", charset="utf-8"
        )

    def _snake_to_camel(self, snake_str: str) -> str:
        """Convert snake_case to camelCase."""
        components = snake_str.split("_")
        return components[0] + "".join(x.title() for x in components[1:])

    async def handle_schedule(self, request: web.Request) -> web.Response:
        """GET/POST /monitor/atwcloudschedule/{unit_id} - Get or update schedule."""
        unit_id = request.match_info.get("unit_id")
        method = request.method

        if method == "GET":
            logger.info("📅 Schedule GET: %s", _safe_log(unit_id))
            # Return empty schedule array
            return web.json_response([])

        elif method == "POST":
            try:
                body = await request.json()
            except json.JSONDecodeError:
                return web.json_response({"error": "Invalid JSON"}, status=400)

            logger.info("📅 Schedule POST: %s", _safe_log(unit_id))
            logger.debug("   Schedule data: %s", _safe_log(json.dumps(body)))

            # Real API returns 200 with empty body
            return web.Response(status=200, body=b"")

        return web.Response(status=405, body=b"Method Not Allowed")

    async def handle_schedule_enabled_get(self, request: web.Request) -> web.Response:
        """GET /monitor/atwcloudschedule/{unit_id}/enabled - Get schedule enabled status."""
        unit_id = request.match_info.get("unit_id")
        logger.info("📅 Schedule Enabled GET: %s", _safe_log(unit_id))

        # Return schedule enabled status (true/false)
        enabled = True  # Default to enabled
        return web.json_response({"enabled": enabled})

    async def handle_schedule_enabled_put(self, request: web.Request) -> web.Response:
        """PUT /monitor/atwcloudschedule/{unit_id}/enabled - Set schedule enabled status."""
        unit_id = request.match_info.get("unit_id")

        try:
            body = await request.json()
        except json.JSONDecodeError:
            return web.json_response({"error": "Invalid JSON"}, status=400)

        enabled = body.get("enabled", True)
        logger.info(
            "📅 Schedule Enabled PUT: %s -> %s", _safe_log(unit_id), _safe_log(enabled)
        )

        # Real API returns 200 with empty body
        return web.Response(status=200, body=b"")

    def _log_3way_valve_status(self, unit_id: str):
        """Log 3-way valve status for debugging."""
        state = self.atw_states[unit_id]
        mode = state["operation_mode"]

        if mode == "HotWater":
            if state["forced_hot_water_mode"]:
                logger.info("   🔄 3-Way Valve: → DHW TANK (Forced Hot Water Mode)")
            else:
                logger.info("   🔄 3-Way Valve: → DHW TANK (Priority heating)")

            zone_mode = state.get("operation_mode_zone1", "HeatRoomTemperature")
            zone_needs_action = (
                state["room_temperature_zone1"] < state["set_temperature_zone1"]
                if not zone_mode.startswith("Cool")
                else state["room_temperature_zone1"] > state["set_temperature_zone1"]
            )
            if zone_needs_action:
                action = "cooling" if zone_mode.startswith("Cool") else "heating"
                logger.warning("   ⚠️  Zone 1 %s suspended", action)
        elif mode == "Heating":
            zone_mode = state.get("operation_mode_zone1", "HeatRoomTemperature")
            logger.info(
                "   🔄 3-Way Valve: → ZONE 1 HEATING (%s)", _safe_log(zone_mode)
            )
        elif mode == "Cooling":
            zone_mode = state.get("operation_mode_zone1", "CoolRoomTemperature")
            logger.info(
                "   🔄 3-Way Valve: → ZONE 1 COOLING (%s)", _safe_log(zone_mode)
            )
        else:
            logger.info("   🔄 3-Way Valve: IDLE (%s)", _safe_log(mode))

    def _build_ata_settings(self, unit_id: str) -> list[dict]:
        """Build ATA settings array from state dict.

        Format: Array of {name, value} pairs (ata-api-reference.md)
        Boolean values as strings: "True"/"False"

        Note: Returns minimal field set for MVP. Real API returns 20+ fields.
        """
        state = self.ata_states[unit_id]
        return [
            {"name": "Power", "value": str(state["power"])},
            {"name": "OperationMode", "value": state["operation_mode"]},
            {"name": "SetTemperature", "value": str(state["set_temperature"])},
            {"name": "RoomTemperature", "value": str(state["room_temperature"])},
            {"name": "SetFanSpeed", "value": state["set_fan_speed"]},
            {"name": "ActualFanSpeed", "value": _actual_fan_speed(state)},
            {
                "name": "VaneVerticalDirection",
                "value": state["vane_vertical_direction"],
            },
            {
                "name": "VaneHorizontalDirection",
                "value": state["vane_horizontal_direction"],
            },
            {"name": "InStandbyMode", "value": str(state["in_standby_mode"])},
            {"name": "IsInError", "value": str(state["is_in_error"])},
            {"name": "ErrorCode", "value": state.get("error_code", "")},
        ]

    def _build_atw_settings(self, unit_id: str) -> list[dict]:
        """Build ATW settings array from state dict.

        Format: Array of {name, value} pairs (atw-api-reference.md)
        Note: OperationMode is STATUS field (what's heating now)

        Note: Returns minimal field set for MVP. Real API returns 25+ fields.
        """
        state = self.atw_states[unit_id]
        settings = [
            {"name": "Power", "value": str(state["power"])},
            {"name": "OperationMode", "value": state["operation_mode"]},
            {"name": "OperationModeZone1", "value": state["operation_mode_zone1"]},
            {
                "name": "SetTemperatureZone1",
                "value": str(state["set_temperature_zone1"]),
            },
            {
                "name": "RoomTemperatureZone1",
                "value": str(state["room_temperature_zone1"]),
            },
            {
                "name": "SetTankWaterTemperature",
                "value": str(state["set_tank_water_temperature"]),
            },
            {
                "name": "TankWaterTemperature",
                "value": str(state["tank_water_temperature"]),
            },
            {
                "name": "ForcedHotWaterMode",
                "value": str(state["forced_hot_water_mode"]),
            },
            # Real single-zone devices report "None" here, not "0"
            {"name": "HasZone2", "value": "1" if state["has_zone2"] else "None"},
            {"name": "InStandbyMode", "value": str(state["in_standby_mode"])},
            {"name": "IsInError", "value": str(state["is_in_error"])},
            {"name": "ErrorCode", "value": state.get("error_code", "")},
            {"name": "FTCModel", "value": str(state["ftc_model"])},
            {"name": "OutdoorTemperature", "value": str(state["outdoor_temperature"])},
        ]

        # Zone 2 settings (only if device has zone 2)
        if state.get("has_zone2"):
            settings.extend(
                [
                    {
                        "name": "OperationModeZone2",
                        "value": state.get(
                            "operation_mode_zone2", "HeatRoomTemperature"
                        ),
                    },
                    {
                        "name": "SetTemperatureZone2",
                        "value": str(state.get("set_temperature_zone2", 21.0)),
                    },
                    {
                        "name": "RoomTemperatureZone2",
                        "value": str(state.get("room_temperature_zone2", 21.0)),
                    },
                ]
            )

        return settings

    def _get_ata_capabilities(self) -> dict:
        """Get ATA device capabilities.

        Reference: ata-api-reference.md:line 474
        """
        return {
            "numberOfFanSpeeds": 5,
            "minTempHeat": 10.0,
            "maxTempHeat": 31.0,
            "minTempCoolDry": 16.0,
            "maxTempCoolDry": 31.0,
            "minTempAutomatic": 16.0,
            "maxTempAutomatic": 31.0,
            "hasHalfDegreeIncrements": True,
            "hasExtendedTemperatureRange": True,
            "hasAutomaticFanSpeed": True,
            "hasSwing": True,
            "hasAirDirection": True,
            "hasCoolOperationMode": True,
            "hasHeatOperationMode": True,
            "hasAutoOperationMode": True,
            "hasDryOperationMode": True,
            "hasStandby": False,
        }

    def _get_atw_capabilities(self, unit_id: str) -> dict:
        """Get ATW device capabilities.

        Reference: atw-api-reference.md
        """
        state = self.atw_states.get(unit_id, {})
        has_zone2 = state.get("has_zone2", False)

        return {
            "hasHotWater": True,
            "minSetTankTemperature": 40.0,
            "maxSetTankTemperature": 60.0,
            "minSetTemperature": 10.0,
            "maxSetTemperature": 30.0,
            "hasHalfDegrees": True,
            "hasZone2": has_zone2,
            "hasBoiler": state.get("has_boiler", False),
            "hasThermostatZone1": True,
            "hasThermostatZone2": True,
            "hasHeatZone1": True,
            "hasHeatZone2": has_zone2,
            "hasCoolingMode": True,
            "hasMeasuredEnergyConsumption": False,
            "hasEstimatedEnergyConsumption": True,
            "hasMeasuredEnergyProduction": False,
            "hasEstimatedEnergyProduction": True,
            "ftcModel": state.get("ftc_model", 4),
        }

    def print_startup_banner(self, host: str, port: int):
        """Print startup banner with server info and device list."""
        print("\n" + "=" * 70)
        print("🚀 Mock MELCloud Home API Server")
        print("=" * 70)
        print(f"Server running at: http://{host}:{port}")
        print()
        print("📋 Configure Home Assistant with:")
        print("   Email: test@example.com (any credentials work)")
        print("   Password: test123")
        print()

        for building_id, building in self.buildings.items():
            print(f"🏢 Building: {building['name']} ({building_id})")
            print()

            if building["ata_unit_ids"]:
                print(f"🔌 ATA (Air-to-Air) - {len(building['ata_unit_ids'])} devices:")
                for unit_id in building["ata_unit_ids"]:
                    state = self.ata_states[unit_id]
                    print(f"   🌡️  {state['name']} ({unit_id})")
                print()

            if building["atw_unit_ids"]:
                print(
                    f"🔌 ATW (Air-to-Water) - {len(building['atw_unit_ids'])} devices:"
                )
                for unit_id in building["atw_unit_ids"]:
                    state = self.atw_states[unit_id]
                    print(f"   ♨️  {state['name']} ({unit_id})")
                    print(
                        f"       - Zone 1: Space heating "
                        f"({state['room_temperature_zone1']}°C → {state['set_temperature_zone1']}°C)"
                    )
                    print(
                        f"       - DHW Tank: Hot water "
                        f"({state['tank_water_temperature']}°C → {state['set_tank_water_temperature']}°C)"
                    )
                print()

        for building_id, building in self.guest_buildings.items():
            print(f"🏢 Guest Building: {building['name']} ({building_id})")
            print()

            if building["ata_unit_ids"]:
                print(f"🔌 ATA (Air-to-Air) - {len(building['ata_unit_ids'])} devices:")
                for unit_id in building["ata_unit_ids"]:
                    state = self.ata_states[unit_id]
                    print(f"   🌡️  {state['name']} ({unit_id})")
                print()

            if building["atw_unit_ids"]:
                print(
                    f"🔌 ATW (Air-to-Water) - {len(building['atw_unit_ids'])} devices:"
                )
                for unit_id in building["atw_unit_ids"]:
                    state = self.atw_states[unit_id]
                    print(f"   ♨️  {state['name']} ({unit_id})")
                    print(
                        f"       - Zone 1: Space heating "
                        f"({state['room_temperature_zone1']}°C → {state['set_temperature_zone1']}°C)"
                    )
                    if state.get("has_zone2"):
                        print(
                            f"       - Zone 2: Space heating "
                            f"({state['room_temperature_zone2']}°C → {state['set_temperature_zone2']}°C)"
                        )
                    print(
                        f"       - DHW Tank: Hot water "
                        f"({state['tank_water_temperature']}°C → {state['set_tank_water_temperature']}°C)"
                    )
                print()

        print("💡 Tip: Use --port and --host to customize server address")
        print()
        print("Press Ctrl+C to stop")
        print("=" * 70)
        print()


async def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Mock MELCloud Home API Server",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s                              # Default: 0.0.0.0:8080
  %(prog)s --port 9090                  # Custom port
  %(prog)s --debug                      # Enable debug logging
  %(prog)s --host 127.0.0.1             # Localhost only
  %(prog)s --host 127.0.0.1 --port 8888 # Custom both
        """,
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Host to bind to (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="Port to bind to (default: 8080)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging (shows full request payloads)",
    )
    parser.add_argument(
        "--no-rate-limit",
        action="store_true",
        help="Disable rate limiting (useful for CI testing)",
    )

    args = parser.parse_args()

    # Configure rate limiting based on command-line argument
    global ENABLE_RATE_LIMITING
    if args.no_rate_limit:
        ENABLE_RATE_LIMITING = False
        logger.info("⚠️  Rate limiting DISABLED")

    # Configure logging
    log_level = logging.DEBUG if args.debug else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(message)s",  # Simple format for console output
        handlers=[logging.StreamHandler()],
    )

    # Create server and app
    server = MockMELCloudServer()
    app = server.create_app()

    # Print startup banner
    server.print_startup_banner(args.host, args.port)

    # Run server
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, args.host, args.port)

    try:
        await site.start()
    except OSError as e:
        logger.error("Failed to start server: %s", e)
        logger.error(
            "Port %d may already be in use. Try a different port with --port", args.port
        )
        await runner.cleanup()
        return

    # Setup signal handlers for clean shutdown
    loop = asyncio.get_running_loop()
    shutdown_event = asyncio.Event()

    # Use loop.add_signal_handler for proper asyncio signal handling
    def handle_shutdown():
        """Handle shutdown signals."""
        logger.info("\n\n👋 Shutting down mock server...")
        shutdown_event.set()

    # Register signal handlers (asyncio-compatible)
    loop.add_signal_handler(signal.SIGINT, handle_shutdown)
    loop.add_signal_handler(signal.SIGTERM, handle_shutdown)

    # Keep running until interrupted
    try:
        await shutdown_event.wait()
    finally:
        logger.info("Cleaning up...")
        await runner.cleanup()
        logger.info("Server stopped")


if __name__ == "__main__":
    asyncio.run(main())
