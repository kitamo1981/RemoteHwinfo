"""Authenticated browser sessions attached to the local SSH server."""
import base64
from collections import deque
from dataclasses import dataclass
from http.cookies import CookieError, SimpleCookie
import json
import logging
import os
from pathlib import Path
import secrets
import ssl
import threading
import time
from urllib.parse import parse_qs, urlsplit


COOKIE = "__Host-stan-pc-ssh"
DISCONNECT_TIMEOUT = 300
OUTPUT_LIMIT = 256 * 1024
BODY_LIMIT = 64 * 1024


DEFAULT_CERTIFICATE = "tls/panel.pem"
DEFAULT_PRIVATE_KEY = "tls/panel-key.pem"
DEFAULT_KNOWN_HOSTS = "known_hosts"


def system_host_keys():
    if os.name == "nt":
        directory = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "ssh"
    else:
        directory = Path("/etc/ssh")
    return (directory / f"ssh_host_{kind}_key.pub" for kind in ("ed25519", "ecdsa", "rsa"))


@dataclass(frozen=True)
class TerminalSettings:
    tls: ssl.SSLContext
    host_keys: tuple
    port: int

    @property
    def host(self):
        return "127.0.0.1" if self.port == 22 else f"[127.0.0.1]:{self.port}"

    @classmethod
    def load(cls, data, config_path):
        if data is False:
            return None
        directory = config_path.parent
        if data is None:
            certificate = directory / DEFAULT_CERTIFICATE
            private_key = directory / DEFAULT_PRIVATE_KEY
            try:
                if not (certificate.is_file() and private_key.is_file()):
                    return None
                return cls.from_paths(certificate, private_key, directory / DEFAULT_KNOWN_HOSTS, 22)
            except (OSError, ValueError) as error:
                logging.getLogger(__name__).warning("Terminal SSH niedostępny: %s", error)
                return None

        paths = {
            "certificate": DEFAULT_CERTIFICATE,
            "private_key": DEFAULT_PRIVATE_KEY,
            "known_hosts": DEFAULT_KNOWN_HOSTS,
        }
        if (not isinstance(data, dict) or set(data) - {*paths, "port"}
                or any(not isinstance(data.get(field, fallback), str) or not data.get(field, fallback)
                       for field, fallback in paths.items())):
            raise ValueError("ssh_terminal musi być ustawieniem false lub obiektem z opcjonalnymi ścieżkami i portem.")
        port = data.get("port", 22)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("ssh_terminal.port musi być liczbą z zakresu 1–65535.")
        certificate, private_key, known_hosts = (
            directory / data.get(field, fallback) for field, fallback in paths.items()
        )
        return cls.from_paths(certificate, private_key, known_hosts, port,
                              require_known_hosts="known_hosts" in data)

    @classmethod
    def from_paths(cls, certificate, private_key, known_hosts, port, require_known_hosts=False):
        try:
            import paramiko
        except ImportError as error:
            raise ValueError("Terminal SSH wymaga biblioteki Paramiko. Uruchom instalator Stan PC.") from error

        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        # The key must be readable by the monitor without an interactive prompt.
        tls.load_cert_chain(certificate, private_key, password="")
        host = "127.0.0.1" if port == 22 else f"[127.0.0.1]:{port}"
        try:
            if require_known_hosts or known_hosts.exists():
                keys = paramiko.HostKeys(str(known_hosts)).lookup(host)
                if not keys:
                    raise ValueError(f"W pliku known_hosts brakuje klucza SSH dla {host}.")
                return cls(tls, tuple(keys.values()), port)

            keys = []
            for path in system_host_keys():
                if path.is_file():
                    entry = paramiko.hostkeys.HostKeyEntry.from_line(
                        f"{host} {path.read_text(encoding='ascii').strip()}"
                    )
                    if entry is not None and entry.key is not None:
                        keys.append(entry.key)
            if not keys:
                raise ValueError("Brak publicznego klucza lokalnego OpenSSH. Sprawdź instalację SSH lub known_hosts.")
            return cls(tls, tuple(keys), port)
        except (paramiko.SSHException, paramiko.hostkeys.InvalidHostKey, UnicodeError) as error:
            raise ValueError("Nie można wczytać publicznego klucza hosta SSH.") from error


class Session:
    def __init__(self, client, channel, username):
        self.client = client
        self.channel = channel
        self.username = username
        self.last_seen = time.monotonic()
        self.output = bytearray()
        self.end = 0
        self.lock = threading.Lock()
        self.closed = threading.Event()
        threading.Thread(target=self.collect, daemon=True).start()

    def collect(self):
        import paramiko

        try:
            while not self.closed.is_set():
                if self.channel.recv_ready():
                    data = self.channel.recv(32768)
                    if not data:
                        break
                    with self.lock:
                        self.output.extend(data)
                        self.end += len(data)
                        del self.output[:max(0, len(self.output) - OUTPUT_LIMIT)]
                elif self.channel.closed:
                    break
                else:
                    self.closed.wait(.05)
        except (OSError, EOFError, paramiko.SSHException):
            pass
        finally:
            self.close()

    def read(self, cursor):
        with self.lock:
            start = self.end - len(self.output)
            reset = cursor < start or cursor > self.end
            cursor = start if reset else cursor
            return dict(
                connected=not self.closed.is_set(), username=self.username, cursor=self.end,
                reset=reset, output=base64.b64encode(self.output[cursor - start:]).decode("ascii"),
            )

    def close(self):
        with self.lock:
            if self.closed.is_set():
                return
            self.closed.set()
        self.client.close()


class TerminalSessions:
    def __init__(self, settings):
        self.settings = settings
        self.sessions = {}
        self.attempts = deque()
        self.pending = 0
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        threading.Thread(target=self.reap_expired, daemon=True).start()

    def reap_expired(self):
        while not self.stopped.wait(5):
            with self.lock:
                now = time.monotonic()
                expired = [token for token, session in self.sessions.items()
                           if now - session.last_seen > DISCONNECT_TIMEOUT]
                sessions = [self.sessions.pop(token) for token in expired]
            for session in sessions:
                session.close()

    def close(self):
        self.stopped.set()
        with self.lock:
            sessions = list(self.sessions.values())
            self.sessions.clear()
        for session in sessions:
            session.close()

    def get(self, token):
        with self.lock:
            session = self.sessions.get(token)
            if session:
                session.last_seen = time.monotonic()
            return session

    def disconnect(self, token):
        with self.lock:
            session = self.sessions.pop(token, None)
        if session:
            session.close()

    def connect(self, address, username, password, cols, rows):
        import paramiko

        with self.lock:
            now = time.monotonic()
            while self.attempts and now - self.attempts[0][0] >= 60:
                self.attempts.popleft()
            if (self.pending + len(self.sessions) >= 8 or len(self.attempts) >= 24
                    or sum(ip == address for _, ip in self.attempts) >= 5):
                raise TerminalError(429, "Limit logowań lub sesji SSH. Spróbuj ponownie za chwilę.")
            self.attempts.append((now, address))
            self.pending += 1

        client = paramiko.SSHClient()
        retained = False
        try:
            for key in self.settings.host_keys:
                client.get_host_keys().add(self.settings.host, key.get_name(), key)
            client.connect("127.0.0.1", port=self.settings.port, username=username,
                           password=password, allow_agent=False, look_for_keys=False,
                           timeout=5, banner_timeout=5, auth_timeout=8, channel_timeout=5)
            transport = client.get_transport()
            transport.set_keepalive(20)
            deadline = threading.Timer(8, transport.close)
            deadline.daemon = True
            deadline.start()
            try:
                channel = client.invoke_shell(term="xterm-256color", width=cols, height=rows)
                channel.settimeout(3)
            finally:
                deadline.cancel()
            token = secrets.token_urlsafe(32)
            with self.lock:
                if self.stopped.is_set():
                    raise TerminalError(503, "Monitor kończy pracę.")
                self.sessions[token] = Session(client, channel, username)
                retained = True
            return token
        except paramiko.AuthenticationException as error:
            raise TerminalError(401, "SSH odrzuciło login lub hasło.") from error
        except paramiko.BadHostKeyException as error:
            raise TerminalError(502, "Klucz hosta SSH różni się od klucza zapisanego na monitorowanym komputerze.") from error
        except (OSError, EOFError, paramiko.SSHException) as error:
            raise TerminalError(502, "Nie udało się otworzyć sesji. Sprawdź lokalną usługę SSH i klucz hosta.") from error
        finally:
            with self.lock:
                self.pending -= 1
            if not retained:
                client.close()


class TerminalError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def session_token(headers):
    try:
        cookie = SimpleCookie(headers.get("Cookie", ""))
    except CookieError:
        return None
    return cookie[COOKIE].value if COOKIE in cookie else None


def dimensions(payload):
    cols, rows = payload.get("cols"), payload.get("rows")
    if type(cols) is not int or type(rows) is not int or not (2 <= cols <= 400 and 2 <= rows <= 150):
        raise TerminalError(400, "Nieprawidłowy rozmiar terminala.")
    return cols, rows


def read_payload(handler):
    if (handler.headers.get("Transfer-Encoding") is not None
            or handler.headers.get_content_type() != "application/json"):
        raise TerminalError(400, "Nieprawidłowy format żądania.")
    try:
        length = int(handler.headers.get("Content-Length", 0))
        if not 0 < length <= BODY_LIMIT:
            raise ValueError()
        payload = json.loads(handler.rfile.read(length))
        if not isinstance(payload, dict):
            raise ValueError()
        return payload
    except (ValueError, RecursionError, OSError) as error:
        raise TerminalError(400, "Nieprawidłowa treść żądania.") from error


def handle_terminal(handler, post=False):
    manager = handler.server.terminal
    url = urlsplit(handler.path)
    prefix = "/api/terminal/"
    route = url.path[len(prefix):] if url.path.startswith(prefix) else url.path
    token = session_token(handler.headers)
    cookie = None
    status = 200
    try:
        if not manager:
            if post or route != "state":
                raise TerminalError(404, "Terminal SSH jest wyłączony.")
            response = {"enabled": False}
        elif post and (handler.headers.get("Origin") != "https://" + handler.headers["Host"]
                       or handler.headers.get("X-Stan-PC-Action") != "terminal"):
            raise TerminalError(403, "Niedozwolone żądanie.")
        else:
            session = manager.get(token)
            if not post and route == "state":
                response = dict(enabled=True, connected=bool(session and not session.closed.is_set()))
            elif not post and route == "output" and session:
                try:
                    cursor = max(0, int(parse_qs(url.query, max_num_fields=4).get("cursor", ["0"])[0]))
                except ValueError as error:
                    raise TerminalError(400, "Nieprawidłowa pozycja terminala.") from error
                response = session.read(cursor)
                if not response["connected"]:
                    manager.disconnect(token)
            elif post and route == "login":
                if session and not session.closed.is_set():
                    raise TerminalError(409, "Sesja SSH jest już aktywna.")
                manager.disconnect(token)
                payload = read_payload(handler)
                username, password = payload.get("username"), payload.get("password")
                if not (isinstance(username, str) and 0 < len(username) <= 128 and "\x00" not in username
                        and isinstance(password, str) and 0 < len(password) <= 1024):
                    raise TerminalError(400, "Podaj login i hasło SSH.")
                token = manager.connect(handler.client_address[0], username, password, *dimensions(payload))
                cookie = token
                response = {"connected": True}
            elif post and route == "logout":
                manager.disconnect(token)
                cookie = ""
                response = {"connected": False}
            elif post and route in {"input", "resize"} and session and not session.closed.is_set():
                import paramiko

                payload = read_payload(handler)
                try:
                    if route == "resize":
                        cols, rows = dimensions(payload)
                        session.channel.resize_pty(width=cols, height=rows)
                    else:
                        data = payload.get("data")
                        if not isinstance(data, str) or len(data) > 16000:
                            raise TerminalError(400, "Nieprawidłowe dane terminala.")
                        session.channel.sendall(data.encode("utf-8", "replace"))
                except (OSError, EOFError, paramiko.SSHException) as error:
                    manager.disconnect(token)
                    raise TerminalError(409, "Połączenie SSH zostało zakończone.") from error
                response = {"ok": True}
            else:
                raise TerminalError(401, "Sesja SSH wygasła lub została zakończona.")
    except TerminalError as error:
        status, response = error.status, {"error": str(error)}
    headers = ()
    if cookie is not None:
        expires = "; Max-Age=0" if not cookie else ""
        headers = (("Set-Cookie", f"{COOKIE}={cookie}; Path=/; Secure; HttpOnly; SameSite=Strict{expires}"),)
    handler.send_body(status, "application/json", json.dumps(response).encode("utf-8"), headers)
