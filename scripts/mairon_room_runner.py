"""Relay-side client for separately provisioned, exact-room browser runners.

A provider worker is out of process and holds its own browser session. The
relay cannot fall back to a URL, steal browser state, or substitute providers.
The socket transport is a local browser-worker interface, not the web API of
Muse or Gemini. Never provision an entry until its worker has bound the room.
"""
from dataclasses import asdict
import json
import os
from pathlib import Path
import socket
import stat

from mairon_room import Binding, Incoming, Outgoing, RoomError, RoomLane


MAX_PACKET = 262144


class RoomRunner:
    def __init__(self, socket_path: Path, binding: Binding):
        self.path = socket_path
        self.binding = binding

    def _call(self, op, **extra):
        parent = self.path.parent.lstat()
        leaf = self.path.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o077 or parent.st_uid != os.getuid():
            raise RoomError("Browser runner directory must be private and owned")
        if not stat.S_ISSOCK(leaf.st_mode) or leaf.st_uid != os.getuid() or leaf.st_mode & 0o077:
            raise RoomError("Browser runner socket must be private and owned")
        request = json.dumps(dict(op=op, binding=asdict(self.binding), **extra)).encode() + b"\n"
        if len(request) > MAX_PACKET:
            raise RoomError("Browser runner request too large")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(8 if op == "probe" else 35)
            c.connect(str(self.path))
            c.sendall(request)
            with c.makefile("rb") as f:
                raw = f.readline(MAX_PACKET+1)
        if len(raw) > MAX_PACKET or not raw.endswith(b"\n"):
            raise RoomError("Invalid browser runner envelope")
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get('op') != op:
                raise ValueError
            b = Binding(**data['binding'])
        except (ValueError, TypeError, KeyError) as e:
            raise RoomError("Invalid browser runner envelope") from e
        if b != self.binding:
            raise RoomError("Browser runner returned a different room binding")
        return data

    def probe(self, expected):
        if expected != self.binding:
            return None
        r = self._call('probe')
        return expected if r.get('authenticated') is True and r.get('composer_available') is True else None

    def send(self, expected, work_id, text):
        if expected != self.binding:
            raise RoomError("Room binding changed")
        r = self._call('send', work_id=work_id, text=text)
        if r.get('work_id') != work_id or r.get('receipt_kind') != 'verified_message_id':
            raise RoomError("No verified sent message receipt")
        return Outgoing(expected, work_id, r.get('message_id'))

    def read_replies(self, expected, parent_id):
        if expected != self.binding:
            raise RoomError("Room binding changed")
        r = self._call('read_replies', parent_id=parent_id)
        if r.get('parent_id') != parent_id or r.get('receipt_kind') != 'direct_parent':
            raise RoomError("No authoritative parent evidence")
        rows = r.get('replies')
        if not isinstance(rows, list) or len(rows)>16:
            raise RoomError("Invalid reply observation")
        try:
            return tuple(Incoming(Binding(**x['binding']), x['role'], x['parent_id'], x['reply_id'], x['text']) for x in rows)
        except (TypeError, KeyError) as e:
            raise RoomError("Invalid reply observation") from e


class MuseRoomRunner(RoomRunner):
    def __init__(self, socket_path, binding):
        if binding.provider != 'muse':
            raise RoomError("Expected a Muse room binding")
        super().__init__(socket_path, binding)


class GeminiRoomRunner(RoomRunner):
    def __init__(self, socket_path, binding):
        if binding.provider != 'gemini':
            raise RoomError("Expected a Gemini room binding")
        super().__init__(socket_path, binding)


def room_lane(state, config):
    binding = Binding(**config['binding'])
    lane = config['id']
    root = state / ('room-' + lane)
    runner_cls = {'muse': MuseRoomRunner, 'gemini': GeminiRoomRunner}[binding.provider]
    return RoomLane(root, lane, binding, runner_cls(root / 'runner.sock', binding))
