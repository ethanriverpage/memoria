"""Addresses of other servers that the user enters in the settings."""

from urllib.parse import urlsplit


def normalize_address(url: str, example: str) -> str:
    """Return the base address of a server from what the user entered.

    Args:
        url: What the user entered. https is added if the scheme is missing.
        example: An address to show if this is none.

    Raises:
        ValueError: If it is no address. The message is meant for the user.
    """
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    url = url.rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"Enter an address like {example}.")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError(
            "Enter only the address, without a password or anything after it."
        )
    return url


def localhost_hint(url: str) -> str:
    """In Docker, localhost is the container rather than the computer."""
    if urlsplit(url).hostname not in ("localhost", "127.0.0.1", "::1"):
        return ""
    return " If Memoria runs in Docker, use host.docker.internal instead of localhost."
