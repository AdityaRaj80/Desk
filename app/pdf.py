"""Opens PDFs, safely. The work is done by helper processes (pdf_work.py), one file at a time in each.

Two reasons. PDFium, which draws the pages, takes its whole process down when two threads use it together. And a hostile
file can keep any reader busy for hours. A helper that crashes or takes too long is stopped, a new one is started, and only
that one file is refused.
"""
import atexit
import logging
import os
import pickle
import queue
import struct
import subprocess
import sys
import threading

from PIL import Image

from . import config

log = logging.getLogger("pdf")
SECONDS = 15                    # for one job. A normal invoice takes well under one
START = 60                      # for a helper to start, on a busy computer
HELPERS = 2 if config.PUBLIC else 3          # each may use up to a gigabyte on a hostile file (pdf_work.MEMORY)
_free = queue.LifoQueue()       # the helper used last is warm, so it goes first
for _ in range(HELPERS):
    _free.put(None)             # a place for a helper. It starts when it is first needed


class CantOpen(Exception):
    """Damaged, or protected with a password. `slow` means it was stopped for taking too long, or it crashed the helper."""

    def __init__(self, slow=False):
        super().__init__("too slow" if slow else "can't open")
        self.slow = slow


def _start():
    helper = subprocess.Popen([sys.executable, "-m", "app.pdf_work"], cwd=config.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    atexit.register(helper.kill)
    if _ask(helper, "hello", (), START) is None:            # the time a helper needs to start isn't the file's fault
        _stop(helper)
        raise OSError("the PDF helper didn't start")
    return helper


def _stop(helper):
    atexit.unregister(helper.kill)
    helper.kill()
    helper.wait(5)
    for pipe in (helper.stdin, helper.stdout):
        try:
            pipe.close()
        except OSError:
            pass


def _ask(helper, job, arguments, seconds=None):
    """The helper's answer, or None when it crashed or ran out of time."""
    timer = threading.Timer(seconds or SECONDS, helper.kill)
    timer.daemon = True
    timer.start()
    try:
        out = pickle.dumps((job, arguments), pickle.HIGHEST_PROTOCOL)
        helper.stdin.write(struct.pack(">Q", len(out)) + out)
        helper.stdin.flush()
        head = helper.stdout.read(8)
        size = struct.unpack(">Q", head)[0] if len(head) == 8 else 0
        body = helper.stdout.read(size)
        return pickle.loads(body) if size and len(body) == size else None
    except OSError:
        return None
    finally:
        timer.cancel()


def _do(job, *arguments):
    helper = _free.get()
    try:
        if helper is not None and helper.poll() is not None:        # it died while nobody was using it
            _stop(helper)
            helper = None
        helper = helper or _start()
        answer = _ask(helper, job, arguments)
        if answer is None:
            log.warning("a PDF was too slow or crashed the helper (%s)", job)
            _stop(helper)
            helper = None
            raise CantOpen(slow=True)
    finally:
        _free.put(helper)
    good, got = answer
    if not good:
        log.info("a PDF could not be opened: %s", got)
        raise CantOpen(slow=got in ("MemoryError", "RecursionError"))
    return got


def warm():
    """Start one helper before anybody needs it."""
    try:
        _do("pages", b"")
    except (CantOpen, OSError):
        pass


def pages(data):
    """How many pages the file has."""
    return _do("pages", data)


def draw(data, dpi, longest=None, first=None):
    """Every page as a picture. `longest` caps the longer side, in pixels; `first` stops after that many pages."""
    return [Image.frombytes("RGB", (w, h), raw) for w, h, raw in _do("draw", data, dpi, longest, first)]


def words(data, first):
    """The text inside, with positions, page by page (see pdf_work.words)."""
    return _do("words", data, first)


def assemble(*parts):
    """One PDF out of [(file, [page numbers from 1] or None for all), ...]."""
    return _do("assemble", *parts)
