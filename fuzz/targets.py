"""What the fuzzer runs: functions that take bytes and must survive any of them.

Each target feeds the bytes to code that reads what a lock sent, and checks
three things: only the library's own errors come out, no error or repr quotes
the bytes (a payload can hold a PIN or a key), and what was read means the same
when it is written back.

Nothing here imports atheris, so tests/test_fuzz_targets.py runs the same
functions on any machine. fuzz/run.py hands them to the fuzzer.
"""
from __future__ import annotations

import importlib
import logging
from collections.abc import Callable, Iterator
from types import SimpleNamespace

from tests.conftest import PACKAGE, load_component_module

errors = load_component_module("ble.errors")
crypto = load_component_module("ble.crypto")
advertisement = load_component_module("ble.protocol.advertisement")
command = load_component_module("ble.protocol.command")
packet = load_component_module("ble.protocol.packet")
response = load_component_module("ble.protocol.response")
responses = load_component_module("ble.protocol.responses")
# Imported the normal way, not from its file as load_component_module does it:
# atheris only measures coverage in modules that come through the import system.
events = importlib.import_module(f"{PACKAGE}.events")

# What a bad frame may raise. Not BleError: BleValidationError blames the
# caller and BleSessionStateError the call order, and here neither is at fault.
FROM_THE_LOCK = (errors.BleProtocolError, errors.BleOperationError)

PARSERS = tuple(getattr(responses, name) for name in sorted(vars(responses)) if name.startswith("parse_"))

# Shorter runs of bytes turn up in a message by chance, in a length or an id.
LEAK_MIN = 6


def _assert_no_leak(shown: object, *payloads: bytes) -> None:
    text = f"{shown} {shown!r}"
    for payload in payloads:
        if len(payload) >= LEAK_MIN:
            assert payload.hex() not in text.lower(), "payload shown as hex"
            assert repr(payload)[2:-1] not in text, "payload shown as bytes"


def _chunks(data: bytes) -> Iterator[bytes]:
    """Split data into notifications: a length byte, then that many bytes."""
    while data:
        size = data[0]
        yield data[1 : 1 + size]
        data = data[1 + size :]


def read_response(data: bytes) -> None:
    """A whole payload through Layer 3 and every typed parser."""
    try:
        parsed = response.Response.from_bytes(data)
    except FROM_THE_LOCK as err:
        _assert_no_leak(err, data)
        return
    _assert_no_leak(parsed, parsed.payload)
    assert response.Response.from_bytes(parsed.to_bytes()) == parsed
    for parse in PARSERS:
        try:
            result = parse(parsed)
            if isinstance(result, responses.CurrentTime):
                _ = result.moment
        except FROM_THE_LOCK as err:
            _assert_no_leak(err, parsed.payload)


def ble_response(data: bytes) -> None:
    read_response(data)


def ble_notifications(data: bytes) -> None:
    """A run of notifications through reassembly, decryption and the parsers."""
    if not data:
        return
    cipher = crypto.Aes128Cbc(bytes(16), bytes(16), iv_reset=False) if data[0] & 1 else None
    stream = packet.PacketStream(cipher=cipher)
    for notification in _chunks(data[1:]):
        try:
            received = stream.receive(notification)
        except FROM_THE_LOCK as err:
            _assert_no_leak(err, notification)
            assert not stream.receiving_blob, "a refused packet left a blob open"
            continue
        if isinstance(received, packet.ReceivedPayload):
            _assert_no_leak(received, received.data)
            read_response(received.data)


def ble_roundtrip(data: bytes) -> None:
    """What we frame for the lock reads back the same, at any MTU."""
    if len(data) < 2:
        return
    mtu = packet.MTU_MIN + data[0]
    payload = data[1:]
    cipher = crypto.Aes128Cbc(bytes(16), bytes(16), iv_reset=False)
    for used in (None, cipher):
        sender = packet.PacketStream(mtu=mtu, cipher=used)
        receiver = packet.PacketStream(mtu=mtu, cipher=used)
        received = [receiver.receive(write) for write in sender.frame(payload)]
        assert all(part is None for part in received[:-1])
        assert received[-1].data == (payload if used is None else crypto.zero_pad(payload))


def ble_advertisement(data: bytes) -> None:
    try:
        seen = advertisement.parse_advertisement(data)
    except FROM_THE_LOCK as err:
        _assert_no_leak(err, data)
        return
    assert (seen.factory_id is None) == seen.enrolled
    seen.matches(bytes(6))


def ble_command(data: bytes) -> None:
    """The parser the fake lock in tests/ reads our commands with."""
    try:
        parsed = command.Command.from_bytes(data)
    except FROM_THE_LOCK as err:
        _assert_no_leak(err, data)
        return
    _assert_no_leak(parsed, parsed.payload)


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class _Cluster:
    """Hands back what register_event_listener subscribes."""

    report: Callable[[SimpleNamespace], None]

    def on_event(self, name: str, handle: Callable[[SimpleNamespace], None]) -> Callable[[], None]:
        self.report = handle
        return lambda: None


def zigbee_reports(data: bytes) -> None:
    """Attribute reports through the listener: [attribute:2 LE][kind:1][value]."""
    if len(data) < 3:
        return
    attribute = int.from_bytes(data[:2], "little")
    raw = data[3:]
    number = int.from_bytes(raw[:8], "little")
    value = (number, -number, raw, raw.decode("latin-1"), SimpleNamespace(value=number), None)[data[2] % 6]

    fired: list[dict[str, object]] = []
    shown: list[tuple[object, ...]] = []
    used: list[int] = []
    cluster = _Cluster()
    coordinator = SimpleNamespace(
        ieee="00:00:00:00:00:00:00:00",
        transport=SimpleNamespace(cluster=lambda: cluster),
        listened_cluster=None,
        schedule_capability_refresh=lambda: None,
        get_slot_name=lambda slot: f"Slot {slot}",
        wake_echo_pending=lambda: bool(data[2] & 0x80),
        update_activity=lambda *activity: shown.append(activity),
        notify_activity=lambda decoded, *, system_lock: None,
        mark_pin_used=used.append,
    )
    hass = SimpleNamespace(bus=SimpleNamespace(async_fire=lambda name, event: fired.append(event)))

    records = _Records()
    logger = events._LOGGER
    previous = (logger.level, logger.propagate)
    logger.addHandler(records)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    try:
        events.register_event_listener(hass, coordinator)
        records.lines.clear()
        cluster.report(SimpleNamespace(attribute_id=attribute, raw_value=value))
    finally:
        logger.removeHandler(records)
        logger.setLevel(previous[0])
        logger.propagate = previous[1]

    if attribute != events.ATTR_OPERATION_EVENT:
        # 0x0101 is the last PIN used. Nothing but the operation event may
        # reach the log, the event bus, the sensor or storage.
        assert not records.lines and not fired and not shown and not used
        return
    for event in fired:
        assert event["user_slot"] is None or 0 <= event["user_slot"] <= 0xFFFF
    assert len(shown) <= len(fired) <= 1
    # Only a keypad unlock on a slot a lock can have is stored.
    assert used == [
        event["user_slot"]
        for event in fired
        if (event["action"], event["source"]) == ("unlock", "keypad") and event["user_slot"] <= 999
    ]


TARGETS: dict[str, Callable[[bytes], None]] = {
    target.__name__: target
    for target in (ble_response, ble_notifications, ble_roundtrip, ble_advertisement, ble_command, zigbee_reports)
}
