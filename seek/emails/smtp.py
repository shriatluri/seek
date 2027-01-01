"""Check whether a mailbox exists by asking the domain's mail server, without sending anything.

The check opens an SMTP session, names a recipient and reads the server's answer, then
quits before any message is transmitted. A random address is tried first: a server that
accepts it accepts everything ('accept_all'), so its answers prove nothing about one person.
"""
from __future__ import annotations

import random
import smtplib
import socket
import string
import time
from typing import Dict, List, Optional, Tuple

from .. import config

VALID, INVALID, ACCEPT_ALL, UNKNOWN = "valid", "invalid", "accept_all", "unknown"

_BLOCK_WORDS = ("spamhaus", "blocked", "blacklist", "block list", "denied", "policy", "reputation",
                "not allowed", "access denied", "banned", "rbl", "5.7.")
_MISSING_WORDS = ("5.1.1", "does not exist", "user unknown", "no such user", "unknown user", "not found",
                  "no mailbox", "invalid recipient", "recipient rejected", "unknown recipient", "5.1.10",
                  "unrouteable", "address rejected", "doesn't have", "does not have")


def classify(code: int, message: str) -> str:
    """Map one RCPT reply to valid / invalid / unknown."""
    text = (message or "").lower()
    if code in (250, 251):
        return VALID
    if 500 <= code < 600:
        if any(word in text for word in _MISSING_WORDS):
            return INVALID
        if any(word in text for word in _BLOCK_WORDS):
            return UNKNOWN
        return INVALID if code in (550, 551, 553) else UNKNOWN
    return UNKNOWN


def _random_address(domain: str) -> str:
    local = "zq" + "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(14))
    return f"{local}@{domain}"


def available() -> bool:
    return config.get_bool("SEEK_SMTP_VERIFY", True)


NO_NAME = "[127.0.0.1]"      # what mail programs say when a computer has no public name; its real name may hold yours


def verify(domain: str, emails: List[str], mx: List[Tuple[int, str]], stop_on_valid: bool = True,
           timeout: float = 12) -> Dict[str, object]:
    """Probe addresses on one domain in a single session.

    Returns {'accept_all': bool|None, 'results': {email: status}, 'detail': str}.
    accept_all is None when the server could not be reached or refused to talk.
    """
    results: Dict[str, str] = {email: UNKNOWN for email in emails}
    if not mx:
        return {"accept_all": None, "results": {e: INVALID for e in emails}, "detail": "domain has no MX record"}
    helo = config.get("SEEK_SMTP_HELO", "") or NO_NAME
    sender = config.get("SEEK_SMTP_FROM", "")
    last_error = "no mail server answered"
    for _, host in mx[:2]:
        server: Optional[smtplib.SMTP] = None
        try:
            server = smtplib.SMTP(host, 25, local_hostname=helo, timeout=timeout)
            server.ehlo(helo)
            if server.has_extn("starttls"):
                try:
                    server.starttls()
                    server.ehlo(helo)
                except (smtplib.SMTPException, OSError):
                    pass
            code, message = server.mail(sender)
            if code != 250:
                last_error = f"{host} refused the sender: {code} {_text(message)}"
                continue
            code, message = server.rcpt(_random_address(domain))
            verdict = classify(code, _text(message))
            if verdict == VALID:
                return {"accept_all": True, "results": {e: ACCEPT_ALL for e in emails},
                        "detail": f"{host} accepts any address"}
            if verdict == UNKNOWN:
                return {"accept_all": None, "results": results,
                        "detail": f"{host} would not answer recipient checks: {code} {_text(message)[:120]}"}
            for email in emails:
                time.sleep(0.25)
                code, message = server.rcpt(email)
                results[email] = classify(code, _text(message))
                if results[email] == VALID and stop_on_valid:
                    break
            return {"accept_all": False, "results": results, "detail": f"checked against {host}"}
        except (smtplib.SMTPException, OSError) as err:
            last_error = f"{host}: {type(err).__name__}: {err}"[:200]
        finally:
            if server is not None:
                try:
                    server.quit()
                except (smtplib.SMTPException, OSError):
                    pass
    return {"accept_all": None, "results": results, "detail": last_error}


def port_open(host: str = "aspmx.l.google.com", timeout: float = 6) -> bool:
    """Whether outbound port 25 works from this machine. Many home ISPs and clouds block it."""
    try:
        with socket.create_connection((host, 25), timeout=timeout):
            return True
    except OSError:
        return False


def _text(message) -> str:
    if isinstance(message, bytes):
        return message.decode("utf-8", errors="replace")
    return str(message or "")
