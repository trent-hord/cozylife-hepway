"""API for communicating with the CozyLife Battery."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time

from .const import PORT

_LOGGER = logging.getLogger(__name__)

TIMEOUT = 10
CMD_QUERY = 2
CMD_SET = 3

# The battery can take a moment to apply a setting before it reports it.
CONFIRM_READS = 4
CONFIRM_DELAY = 0.5

AC_POWER = "1"
BATTERY_LEVEL = "3"  # Percentage times 10
OUTPUT_WATTS = "4"
INCOMING_WATTS = "21"
MINUTES_REMAINING = "30"
AC_CHARGING_POWER = "47"
AC_SLOW_CHARGING_POWER = "48"

ATTRIBUTES = (
    AC_POWER,
    BATTERY_LEVEL,
    OUTPUT_WATTS,
    INCOMING_WATTS,
    MINUTES_REMAINING,
    AC_CHARGING_POWER,
)
# Not every battery has these. They are read on their own, so a battery that
# refuses or ignores the question still reports everything above.
OPTIONAL_ATTRIBUTES = (AC_SLOW_CHARGING_POWER,)


class CozyLifeError(Exception):
    """The battery refused a request, or its answer can't be trusted."""


def as_number(value) -> float | None:
    """Read a value from the battery as a number, or None if it isn't one."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


class CozyLifeAPI:
    """API to communicate with the CozyLife device."""

    def __init__(self, host: str):
        """Initialize the API."""
        self.host = host
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        # All requests share one connection, so only one operation runs at a time.
        self._lock = asyncio.Lock()
        self._last_sn = 0
        self._unsupported: set[str] = set()
        self._supported: set[str] = set()

    async def _ensure_connection(self):
        """Ensure we have an active TCP connection, reconnecting if needed."""
        if self._writer is not None and not self._writer.is_closing():
            return

        self._drop_connection()

        _LOGGER.debug("Opening connection to %s:%s", self.host, PORT)
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, PORT), timeout=TIMEOUT
        )

    def _drop_connection(self):
        """Give up the connection, so a late answer can't reach a later request."""
        writer, self._reader, self._writer = self._writer, None, None
        if writer:
            writer.close()
        return writer

    def _next_sn(self) -> str:
        """Return a serial number that no earlier request on this object used."""
        self._last_sn = max(self._last_sn + 1, int(time.time() * 1000))
        return str(self._last_sn)

    async def _read_answer(self, cmd: int, sn: str) -> dict:
        """Read until the answer to this request, skipping anything else."""
        while True:
            line = await self._reader.readline()
            if not line.endswith(b"\n"):
                raise ConnectionError("Device closed the connection mid-answer")
            _LOGGER.debug("Received from %s: %s", self.host, line)
            answer = json.loads(line)
            if not isinstance(answer, dict):
                raise ValueError("Device sent an answer that isn't an object")
            # Status pushes and answers to other requests carry another number.
            if str(answer.get("sn", sn)) == sn and answer.get("cmd", cmd) == cmd:
                return answer
            _LOGGER.debug("Skipped a message that doesn't answer request %s", sn)

    async def _request(self, cmd: int, msg: dict) -> dict:
        """Send a request and return the values in its answer.

        Uses a persistent connection. If the exchange fails, it reconnects and
        tries once more. Every request here is safe to repeat. The caller holds
        the lock.
        """
        for attempt in range(2):
            sn = self._next_sn()
            packet = json.dumps({"pv": 0, "cmd": cmd, "sn": sn, "msg": msg}) + "\r\n"
            try:
                await self._ensure_connection()
                _LOGGER.debug("Sending to %s: %s", self.host, packet)
                self._writer.write(packet.encode("utf-8"))
                await self._writer.drain()
                answer = await asyncio.wait_for(
                    self._read_answer(cmd, sn), timeout=TIMEOUT
                )
                break
            except (asyncio.TimeoutError, OSError, ValueError) as err:
                self._drop_connection()
                if attempt:
                    raise
                _LOGGER.debug(
                    "Connection to %s failed (%r), reconnecting...", self.host, err
                )
            except BaseException:
                # For example, canceled while the answer was on its way.
                self._drop_connection()
                raise

        if answer.get("error") or answer.get("res", 0) != 0:
            raise CozyLifeError(
                f"The battery refused the request: {answer.get('error') or answer['res']}"
            )
        body = answer.get("msg")
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    async def _query(self, attributes) -> dict:
        """Read these attributes. Ones the battery leaves out stay left out."""
        data = await self._request(CMD_QUERY, {"attr": [int(a) for a in attributes]})
        return {a: data[a] for a in attributes if data.get(a) is not None}

    async def update(self) -> dict:
        """Fetch the latest data from the device.

        Only what the battery reports now is returned. Nothing is filled in from
        an earlier answer or a default.
        """
        async with self._lock:
            state = await self._query(ATTRIBUTES)
            if not state:
                raise CozyLifeError("The battery answered without any values")
            for attribute in OPTIONAL_ATTRIBUTES:
                if attribute not in self._unsupported:
                    state.update(await self._query_optional(attribute))
            return state

    async def _query_optional(self, attribute: str) -> dict:
        """Read an attribute that some batteries don't have."""
        try:
            value = await self._query((attribute,))
        except (asyncio.TimeoutError, OSError, ValueError, CozyLifeError) as err:
            _LOGGER.debug("Could not read attribute %s: %r", attribute, err)
            value = {}
        if value:
            self._supported.add(attribute)
        elif attribute not in self._supported:
            # Asking again on every update would slow the others down.
            self._unsupported.add(attribute)
            _LOGGER.info(
                "%s does not report attribute %s. Reload the integration to check again",
                self.host, attribute,
            )
        return value

    async def set_state(self, attribute: str, value: int) -> None:
        """Set an attribute, and return only once the battery reports the new value.

        Raises when the battery refuses, can't be reached or keeps reporting
        something else. The setting may or may not have changed then.
        """
        async with self._lock:
            await self._request(
                CMD_SET, {"attr": [int(attribute)], "data": {attribute: value}}
            )
            for read in range(CONFIRM_READS):
                if read:
                    await asyncio.sleep(CONFIRM_DELAY)
                reported = (await self._query((attribute,))).get(attribute)
                if as_number(reported) == value:
                    return
        raise CozyLifeError(f"The battery did not confirm the change to {value}")

    async def async_close(self):
        """Close the persistent connection (called on integration unload)."""
        writer = self._drop_connection()
        if writer:
            try:
                await writer.wait_closed()
            except OSError:
                pass
