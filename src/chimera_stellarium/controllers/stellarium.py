# SPDX-FileCopyrightText: 2009-present Paulo Henrique Silva <ph.silva@gmail.com>
# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Controller implementing the Stellarium telescope-control TCP protocol."""

import math
import socketserver
import struct
import threading

from chimera.core.chimeraobject import ChimeraObject
from chimera.util.coord import Coord
from chimera.util.position import Position


class GotoMessage:
    def __init__(self, buffer):
        # discard time
        buffer.recv(8)
        self.ra = struct.unpack("<1I", buffer.recv(4))[0]
        self.ra *= math.pi / 0x80000000
        self.ra = Coord.from_r(self.ra).to_hms()
        self.dec = struct.unpack("<1i", buffer.recv(4))[0]
        self.dec *= math.pi / 0x80000000
        self.dec = Coord.from_r(self.dec).to_dms()
        self.position = Position.from_ra_dec(self.ra, self.dec)

    def __str__(self):
        return f"<goto> {self.position}"


class CurrentPositionMessage:
    def __init__(self, position, error=False):
        status = 1 if error else 0
        self.msg = struct.pack(
            "<HHQIii",
            24,  # length
            0,  # type
            0,  # time
            # ra
            int(math.floor(0.5 + position.ra.radian * (0x80000000 / math.pi))),
            # dec
            int(math.floor(0.5 + position.dec.radian * (0x80000000 / math.pi))),
            status,  # status
        )

    def __bytes__(self):
        return self.msg


class StellariumMessageHandler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            if self.server.client:
                self.server.client.close()

            self.server.client = self.request.makefile("wb")

            buff = self.request.recv(2)
            if len(buff) < 2:
                self.server.client.close()
                self.server.client = None
                return

            msg_length = struct.unpack("<1H", buff)[0]  # noqa: F841
            msg_type = struct.unpack("<1H", self.request.recv(2))[0]

            if msg_type == 0:
                msg = GotoMessage(self.request)
                self.server.controller.receive_goto(msg)
            else:
                self.server.controller.log.warning(f"Unknown message type: {msg_type}")
        except Exception as e:
            self.server.controller.log.exception(e)


class StellariumServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    controller = None
    client = None

    allow_reuse_address = True

    def send_position(self, position, error=False):
        if self.client:
            try:
                self.controller.log.debug(
                    f"[stellarium] send current position: {position}"
                )
                msg = CurrentPositionMessage(position, error=error)
                self.client.write(bytes(msg))
                self.client.flush()
            except OSError as e:
                self.controller.log.exception(e)
                self.client = None


class Stellarium(ChimeraObject):
    __config__ = {
        "telescope": "/Telescope/0",
        "position_update_frequency": 1,
        "hostname": "localhost",
        "port": 10001,
    }

    def __init__(self):
        ChimeraObject.__init__(self)

        self.telescope = None
        self.server = None
        self.server_thread = None

        self.error = False

    def __start__(self):
        self.set_hz(self["position_update_frequency"])
        self.telescope = self.get_proxy(self["telescope"])

        self.server = StellariumServer(
            (self["hostname"], self["port"]), StellariumMessageHandler
        )
        self.server.controller = self
        self.server_thread = threading.Thread(target=self.server.serve_forever)
        self.server_thread.daemon = True
        self.server_thread.name = "stellarium server"
        self.server_thread.start()

    def __stop__(self):
        self.server.shutdown()
        self.server_thread.join()

    def control(self):
        ra, dec = self.telescope.get_position_ra_dec()
        self.server.send_position(Position.from_ra_dec(ra, dec), error=self.error)
        self.error = False
        return True

    def receive_goto(self, message):
        self.log.debug(f"[stellarium] goto {message.position}")
        try:
            self.telescope.slew_to_ra_dec(
                message.position.ra.hour, message.position.dec.deg
            )
            self.error = False
        except Exception:
            self.error = True
