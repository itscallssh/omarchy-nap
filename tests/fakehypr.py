"""A stand-in for Hyprland's two IPC sockets, enough for napd's tests."""

import json
import os
import socket
import threading


class FakeHyprland:
    def __init__(self, directory):
        self.dir = directory
        os.makedirs(directory, exist_ok=True)
        self.clients = []
        self.monitors = [{"id": 0, "name": "eDP-1", "activeWorkspace": {"id": 1, "name": "1"},
                          "specialWorkspace": {"id": 0, "name": ""}, "disabled": False,
                          "dpmsStatus": True, "solitaryBlockedBy": ["WINDOWS"]}]
        self.layers = {}
        self.options = {"misc:enable_anr_dialog": {"int": 1}, "misc:anr_missed_pings": {"int": 3}}
        self.active = {}
        self.requests = []
        self._event_conns = []
        self._lock = threading.Lock()
        self._stop = False
        self._cmd = self._listen(".socket.sock", self._serve_cmd)
        self._evt = self._listen(".socket2.sock", self._serve_evt)

    def _listen(self, name, handler):
        path = os.path.join(self.dir, name)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(16)
        srv.settimeout(0.2)
        t = threading.Thread(target=self._accept, args=(srv, handler), daemon=True)
        t.start()
        return srv

    def _accept(self, srv, handler):
        while not self._stop:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            handler(conn)

    def _serve_cmd(self, conn):
        with conn:
            try:
                data = conn.recv(65536).decode()
            except OSError:
                return
            self.requests.append(data)
            with self._lock:
                if data == "j/clients":
                    out = self.clients
                elif data == "j/monitors":
                    out = self.monitors
                elif data == "j/activewindow":
                    out = self.active
                elif data == "j/layers":
                    out = self.layers
                elif data.startswith("j/getoption "):
                    out = self.options.get(data.split(" ", 1)[1], {})
                else:
                    out = {"error": "unknown"}
                payload = json.dumps(out).encode()
            try:
                conn.sendall(payload)
            except OSError:
                pass

    def _serve_evt(self, conn):
        with self._lock:
            self._event_conns.append(conn)

    def emit(self, line):
        with self._lock:
            conns = list(self._event_conns)
        for c in conns:
            try:
                c.sendall((line + "\n").encode())
            except OSError:
                pass

    def set_workspace(self, ws):
        with self._lock:
            self.monitors[0]["activeWorkspace"] = {"id": ws, "name": str(ws)}
        self.emit("workspace>>%d" % ws)

    def lock(self, on=True):
        with self._lock:
            blockers = [b for b in self.monitors[0]["solitaryBlockedBy"] if b != "LOCK"]
            self.monitors[0]["solitaryBlockedBy"] = blockers + (["LOCK"] if on else [])

    def close(self):
        self._stop = True
        for s in (self._cmd, self._evt):
            try:
                s.close()
            except OSError:
                pass
        with self._lock:
            for c in self._event_conns:
                try:
                    c.close()
                except OSError:
                    pass
