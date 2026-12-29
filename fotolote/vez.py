"""F84 (C8): the screen goes first.

Whoever answers the screen calls `marcar()`; background work calls `esperar` between one item
and the next. Monotonic clock only, and no lock is held while waiting.
"""

import time

_POLL = 0.02  # how soon a request to stop is heard
_last = None  # when the screen last asked for something


def marcar():
    global _last
    _last = time.monotonic()


def ativa(segundos=1.0):
    """True when the screen asked for something less than `segundos` ago."""
    return _last is not None and time.monotonic() - _last < segundos


def esperar(parar, segundos=1.0, teto=None):
    """Return once the screen is quiet, when `parar()` is true, or after `teto` seconds."""
    end = None if teto is None else time.monotonic() + teto
    while not parar() and ativa(segundos):
        nap = _POLL if end is None else min(_POLL, end - time.monotonic())
        if nap <= 0:
            return
        time.sleep(nap)
