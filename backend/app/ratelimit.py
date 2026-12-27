"""Failed-attempt limiter for password and recovery-code checks. In memory: one instance only."""
import threading
import time

from .safety import CommerceError

WINDOW = 15 * 60
PER_CLIENT, PER_ACCOUNT = 5, 20  # the account cap holds even if a client spoofs its address
_failures: dict[str, list[float]] = {}
_lock = threading.Lock()


def _keys(email: str, ip: str):
    return ((f"{email}|{ip}", PER_CLIENT), (email, PER_ACCOUNT))


def check(email: str, ip: str) -> None:
    now = time.time()
    with _lock:
        for key, limit in _keys(email, ip):
            recent = [t for t in _failures.get(key, []) if now - t < WINDOW]
            _failures[key] = recent
            if len(recent) >= limit:
                raise CommerceError("too_many_attempts", "Too many failed attempts. Try again in 15 minutes.", 429)


def fail(email: str, ip: str) -> None:
    with _lock:
        for key, _ in _keys(email, ip):
            _failures.setdefault(key, []).append(time.time())


def succeed(email: str, ip: str) -> None:
    with _lock:
        _failures.pop(f"{email}|{ip}", None)
