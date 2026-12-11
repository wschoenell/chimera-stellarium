# SPDX-FileCopyrightText: 2009-present Paulo Henrique Silva <ph.silva@gmail.com>
# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stellarium against core's FakeTelescope; a raw TCP socket plays Stellarium."""

import logging
import math
import random
import socket
import struct
import threading
import time

import pytest
from chimera.core.bus import Bus
from chimera.core.exceptions import ChimeraObjectException
from chimera.core.manager import Manager
from chimera.core.site import Site
from chimera.instruments.faketelescope import FakeTelescope
from chimera.util.position import Position

from chimera_stellarium.controllers.stellarium import (
    CurrentPositionMessage,
    Stellarium,
)

POSITION = struct.Struct("<HHQIii")  # length, type, time, ra, dec, status
LOCATION = "/Stellarium/stellarium"
SLEW_TIME = 10  # FakeTelescope takes 5 s


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def site():
    return Site()


@pytest.fixture
def manager(site):
    bus = Bus(f"tcp://127.0.0.1:{random.randint(20000, 60000)}")
    bus_thread = threading.Thread(target=bus.run_forever, daemon=True)
    bus_thread.start()
    assert bus._bus_started.wait(5)
    manager = Manager(bus, site=site)
    yield manager
    manager.shutdown()
    bus.shutdown()
    bus_thread.join(timeout=10)


@pytest.fixture
def chimera_log(caplog):
    # chimera's logger does not propagate to the root logger caplog listens on
    logger = logging.getLogger("chimera")
    logger.addHandler(caplog.handler)
    yield caplog
    logger.removeHandler(caplog.handler)


@pytest.fixture
def port(manager):
    port = free_port()
    manager.add_class(FakeTelescope, "fake")
    manager.add_class(
        Stellarium,
        "stellarium",
        {
            "telescope": "/FakeTelescope/fake",
            "hostname": "127.0.0.1",
            "port": port,
            "position_update_frequency": 10,
        },
    )
    return port


class FakeStellarium:
    """The client side of the Stellarium telescope-control protocol."""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)

    def close(self, reset=False):
        if reset:
            # SO_LINGER 0 makes close() send RST, as a killed Stellarium does
            self.sock.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )
        self.sock.close()

    def frame(self):
        data = b""
        while len(data) < POSITION.size:
            chunk = self.sock.recv(POSITION.size - len(data))
            if not chunk:
                raise EOFError("server closed the connection")
            data += chunk
        length, kind, _, ra, dec, status = POSITION.unpack(data)
        assert (length, kind) == (24, 0)
        return ra * 12 / 0x80000000, dec * 180 / 0x80000000, status

    def wait_for(self, predicate, timeout=SLEW_TIME):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame = self.frame()
            if predicate(frame):
                return frame
        raise AssertionError(f"no matching frame in {timeout} s, last {frame}")

    def wait_for_eof(self, timeout=3):
        self.sock.settimeout(timeout)
        try:
            while self.sock.recv(4096):
                pass
        except TimeoutError:
            return False
        except ConnectionError:
            pass
        return True

    @staticmethod
    def goto_message(ra, dec):
        return struct.pack(
            "<HHQIi",
            20,
            0,
            0,
            round(ra * 0x80000000 / 12) % 0x100000000,
            round(dec * 0x80000000 / 180),
        )

    def send(self, data, chunk=None):
        if chunk is None:
            self.sock.sendall(data)
            return
        for i in range(0, len(data), chunk):
            self.sock.sendall(data[i : i + chunk])
            time.sleep(0.05)


@pytest.fixture
def clients():
    opened = []
    yield lambda port: opened.append(FakeStellarium(port)) or opened[-1]
    for client in opened:
        client.close()


def high_target(site):
    """An RA/Dec 80 degrees up right now."""
    lst = site.lst_in_rads() * 12 / math.pi
    return (lst - 0.5) % 24, site.latitude_in_degs() + 10


def at(ra, dec, tolerance=1e-4):
    def check(frame):
        dra = abs((frame[0] - ra + 12) % 24 - 12)
        return dra < tolerance and abs(frame[1] - dec) < tolerance

    return check


def test_streams_the_telescope_position(manager, port, clients):
    client = clients(port)
    ra, dec, status = client.frame()
    tel_ra, tel_dec = manager.get_proxy("/FakeTelescope/fake").get_position_ra_dec()
    assert at(tel_ra, tel_dec, tolerance=0.1)((ra, dec, status))
    assert status == 0


def test_goto_slews_and_the_connection_stays_open(manager, port, clients, site):
    client = clients(port)
    client.frame()
    ra, dec = high_target(site)
    client.send(client.goto_message(ra, dec))
    # the same connection ends up on the target and keeps streaming after
    assert client.wait_for(at(ra, dec))[2] == 0
    for _ in range(20):
        assert at(ra, dec)(client.frame())
    tel_ra, tel_dec = manager.get_proxy("/FakeTelescope/fake").get_position_ra_dec()
    assert at(ra, dec)((tel_ra, tel_dec, 0))


def test_goto_split_across_writes(port, clients, site):
    client = clients(port)
    ra, dec = high_target(site)
    client.send(client.goto_message(ra, dec), chunk=3)
    client.wait_for(at(ra, dec))


def test_unknown_message_is_skipped(port, clients, site):
    client = clients(port)
    ra, dec = high_target(site)
    unknown = struct.pack("<HH", 8, 99) + b"\x01\x02\x03\x04"
    client.send(unknown + client.goto_message(ra, dec))
    client.wait_for(at(ra, dec))


def test_failed_goto_sets_the_error_status(port, clients, site, chimera_log):
    client = clients(port)
    # 103 degrees from the site's latitude: never above the horizon
    client.send(client.goto_message(0.0, site.latitude_in_degs() + 103))
    client.wait_for(lambda frame: frame[2] == 1, timeout=5)
    client.wait_for(lambda frame: frame[2] == 0, timeout=5)
    assert any(
        r.levelno == logging.WARNING and "failed" in r.getMessage()
        for r in chimera_log.records
        if "chimera_stellarium" in r.name
    )


def test_reset_connection_logs_no_traceback(port, clients, chimera_log):
    client = clients(port)
    client.frame()
    client.close(reset=True)
    time.sleep(1)
    # FakeTelescope's own control loop logs unrelated errors at alt 0, az 0
    ours = [r for r in chimera_log.records if "chimera_stellarium" in r.name]
    assert [r for r in ours if r.levelno >= logging.ERROR or r.exc_info] == []
    assert "connection lost" in chimera_log.text or "disconnected" in chimera_log.text
    # and Stellarium can come straight back
    clients(port).frame()


def test_new_client_replaces_the_old_one(port, clients):
    first = clients(port)
    first.frame()
    second = clients(port)
    second.frame()
    assert first.wait_for_eof()
    second.frame()


def test_stop_hangs_up_and_restart_rebinds(manager, port, clients):
    client = clients(port)
    client.frame()
    manager.stop(LOCATION)
    assert client.wait_for_eof()
    manager.start(LOCATION)
    clients(port).frame()


def test_port_in_use_fails_start(manager):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        manager.add_class(FakeTelescope, "fake")
        with pytest.raises(ChimeraObjectException):
            manager.add_class(
                Stellarium,
                "stellarium",
                {
                    "telescope": "/FakeTelescope/fake",
                    "hostname": "127.0.0.1",
                    "port": busy.getsockname()[1],
                },
            )


def test_stop_without_start():
    Stellarium().__stop__()


def test_ra_just_below_24h_wraps_to_zero():
    msg = bytes(CurrentPositionMessage(Position.from_ra_dec(23.999999999, 0.0)))
    assert POSITION.unpack(msg)[3] == 0
