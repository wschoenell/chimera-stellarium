# SPDX-FileCopyrightText: 2009-present Paulo Henrique Silva <ph.silva@gmail.com>
# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Controller implementing the Stellarium telescope-control TCP protocol."""

import math
import socket
import socketserver
import struct
import threading

from chimera.core.chimeraobject import ChimeraObject
from chimera.util.coord import Coord
from chimera.util.position import Position

HEADER = struct.Struct("<HH")  # length, type
GOTO = struct.Struct("<QIi")  # time (unused), ra, dec
GOTO_TYPE = 0


def recv_exactly(sock, size):
    """Read size bytes, or return None if the peer closed first."""
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            return None
        data += chunk
    return bytes(data)


def hang_up(sock):
    # shutdown, not close: it wakes the handler thread blocked in recv()
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class GotoMessage:
    def __init__(self, payload):
        _, ra, dec = GOTO.unpack_from(payload)
        self.ra = Coord.from_r(ra * math.pi / 0x80000000).to_hms()
        self.dec = Coord.from_r(dec * math.pi / 0x80000000).to_dms()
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
            # ra; within half a unit of 24 h it rounds to 2**32, which is 0 h
            int(math.floor(0.5 + position.ra.radian * (0x80000000 / math.pi)))
            % 0x100000000,
            # dec
            int(math.floor(0.5 + position.dec.radian * (0x80000000 / math.pi))),
            status,  # status
        )

    def __bytes__(self):
        return self.msg


class StellariumMessageHandler(socketserver.BaseRequestHandler):
    def handle(self):
        server = self.server
        log = server.controller.log
        if not server.attach(self.request):
            return
        log.info(f"[stellarium] client {self.client_address[0]} connected")
        try:
            # one connection carries any number of gotos until Stellarium hangs up
            while True:
                header = recv_exactly(self.request, HEADER.size)
                if header is None:
                    break
                length, msg_type = HEADER.unpack(header)
                if length < HEADER.size:
                    log.warning(f"[stellarium] bad message length {length}")
                    break
                payload = recv_exactly(self.request, length - HEADER.size)
                if payload is None:
                    break
                if msg_type == GOTO_TYPE and len(payload) >= GOTO.size:
                    server.controller.receive_goto(GotoMessage(payload))
                else:
                    log.warning(
                        f"[stellarium] ignored message type {msg_type}, {length} bytes"
                    )
            log.info("[stellarium] client disconnected")
        except OSError as e:
            server.log_lost(e)
        except Exception:
            log.exception("[stellarium] dropping the client")
        finally:
            server.detach(self.request)


class StellariumServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    controller = None
    client = None

    allow_reuse_address = True
    # a client, or a goto waiting on a slew, must not hold up stop or exit
    daemon_threads = True
    block_on_close = False

    def __init__(self, *args, **kwargs):
        self._client_lock = threading.Lock()
        self._closing = False
        super().__init__(*args, **kwargs)

    def attach(self, sock):
        # one client at a time: a new connection replaces the old one
        with self._client_lock:
            if self._closing:
                hang_up(sock)
                return False
            old, self.client = self.client, sock
        if old is not None:
            hang_up(old)
        return True

    def detach(self, sock):
        with self._client_lock:
            if self.client is sock:
                self.client = None

    def close_client(self):
        with self._client_lock:
            self._closing = True
            old, self.client = self.client, None
        if old is not None:
            hang_up(old)

    def log_lost(self, error):
        # Stellarium going away is routine, not worth a traceback
        log = self.controller.log
        if isinstance(error, ConnectionError):
            log.info(f"[stellarium] connection lost: {error}")
        else:
            log.warning(f"[stellarium] connection error: {error}")

    def send_position(self, position, error=False):
        client = self.client
        if client is None:
            return
        self.controller.log.debug(f"[stellarium] send current position: {position}")
        try:
            client.sendall(bytes(CurrentPositionMessage(position, error=error)))
        except OSError as e:
            self.log_lost(e)
            self.detach(client)
            hang_up(client)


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
        if self.server is None:
            return
        self.server.shutdown()
        self.server.close_client()
        # release the listening socket so a restart can bind the port again
        self.server.server_close()
        self.server_thread.join()
        self.server = None

    def control(self):
        if self.server.client is None:
            return True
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
        except Exception as e:
            self.log.warning(f"[stellarium] goto {message.position} failed: {e}")
            self.error = True
