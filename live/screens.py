"""Which operations a screen uses: the ones a ninja route serves (``live.ninja.bind``) and the live queries
(``live.live_registry.live``), each written down as it is declared."""

from importlib import import_module

from django.conf import settings

used: set[str] = set()


def use(name: str) -> None:
    """Write down that a route or a live query serves the operation ``name``."""
    used.add(name)


def on_screen(name: str) -> bool:
    """Whether a route or a live query serves the operation ``name``."""
    # A worker or a command serves no request, so nothing else imports the routes there.
    import_module(settings.ROOT_URLCONF)
    return name in used
