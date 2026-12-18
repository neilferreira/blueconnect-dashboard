"""Push notifications through ntfy (https://ntfy.sh).

Set NTFY_URL to a topic URL and subscribe to that topic in the ntfy app.
With NTFY_URL unset, notifications are only logged.
"""

import http.client
import logging
import urllib.error
import urllib.request

log = logging.getLogger("blueconnect.notify")


def _header(text: str) -> str:
    """An HTTP header value: printable ASCII only, so nothing can add a line of its own."""
    return "".join(ch if " " <= ch <= "~" else "?" for ch in text)


def send(settings, notification: dict) -> bool:
    """Deliver one notification.

    Returns True when it went out, and also when notifications are switched off, because
    then there is nothing to try again. Returns False when ntfy could not be reached or
    refused it, so the caller can leave its records as they were and try again later.
    """
    log.info("notification: %s - %s", notification["title"], notification["body"])
    if not settings.ntfy_url:
        return True
    try:
        request = urllib.request.Request(
            settings.ntfy_url,
            data=notification["body"].encode(),
            method="POST",
            headers={
                "Title": _header(notification["title"]),
                "Priority": _header(notification.get("priority", "default")),
                "Tags": _header(notification.get("tags", "")),
                "User-Agent": "blueconnect",
            },
        )
        if settings.ntfy_token:
            request.add_header("Authorization", "Bearer " + settings.ntfy_token)
        with urllib.request.urlopen(request, timeout=6) as response:
            response.read()
        return True
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
        log.error("could not deliver the notification through ntfy: %s", error)
        return False
