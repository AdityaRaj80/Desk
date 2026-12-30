"""The helper that opens PDFs, in a process of its own (see pdf.py).

A PDF comes from outside, and a few kilobytes can be made to keep a program busy for hours, fill its memory or crash it.
Here that only costs this helper, which is stopped and started again. The server and everybody else carry on.
"""
import io
import os
import pickle
import struct
import sys
import threading

import pdfplumber
import pypdfium2

MEMORY = 1_000_000_000          # bytes this helper may use. A normal invoice needs about a tenth of it
SECONDS = 25                    # the server stops a slow helper sooner than this. It only matters when the server itself died


def pages(data):
    """How many pages the file has."""
    document = pypdfium2.PdfDocument(data)
    try:
        return len(document)
    finally:
        document.close()


def draw(data, dpi, longest=None, first=None):
    """Every page as (width, height, RGB bytes)."""
    found, document = [], pypdfium2.PdfDocument(data)
    try:
        for n in range(min(len(document), first or len(document))):
            page = document[n]
            scale = min(dpi / 72, longest / max(*page.get_size(), 1)) if longest else dpi / 72
            bitmap = page.render(scale=scale)
            image = bitmap.to_pil().convert("RGB")
            found.append((*image.size, image.tobytes()))
            bitmap.close()
            page.close()
    finally:
        document.close()
    return found


def assemble(*parts):
    """One PDF out of [(file, [page numbers from 1] or None for all), ...]."""
    out, whole, opened = io.BytesIO(), pypdfium2.PdfDocument.new(), []
    try:
        for data, wanted in parts:
            opened.append(pypdfium2.PdfDocument(data))
            whole.import_pages(opened[-1], [n - 1 for n in wanted] if wanted else None)
        whole.save(out)
    finally:
        whole.close()
        for document in opened:
            document.close()
    return out.getvalue()


def words(data, first):
    """The text inside the PDF: [{number, bbox, words: [{text, x0, x1, top, bottom}]}] for each page."""
    found = []
    with pdfplumber.open(io.BytesIO(data)) as document:
        for number, page in enumerate(document.pages[:first], 1):
            got = page.extract_words(keep_blank_chars=False, use_text_flow=False, extra_attrs=["size"])
            found.append(dict(number=number, bbox=[float(v) for v in page.bbox], words=[dict(text=w["text"], **{k: float(w[k]) for k in ("x0", "x1", "top", "bottom")}) for w in got]))
    return found


def limit_memory():
    """A small file can unfold into gigabytes. Past the limit this helper gets a MemoryError, or is ended."""
    if sys.platform != "win32":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                    ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("i", ctypes.c_size_t), ("j", ctypes.c_size_t), ("k", ctypes.c_size_t)]

    windows = ctypes.WinDLL("kernel32", use_last_error=True)
    windows.CreateJobObjectW.restype = windows.GetCurrentProcess.restype = wintypes.HANDLE
    windows.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    windows.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job, wanted = windows.CreateJobObjectW(None, None), Extended()
    wanted.Basic.LimitFlags, wanted.ProcessMemoryLimit = 0x100, MEMORY          # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    if not (windows.SetInformationJobObject(job, 9, ctypes.byref(wanted), ctypes.sizeof(wanted)) and windows.AssignProcessToJobObject(job, windows.GetCurrentProcess())):
        raise OSError("no memory limit")


JOBS = dict(hello=lambda: "ready", pages=pages, draw=draw, assemble=assemble, words=words)


def main():
    """Answer one job at a time until the server goes away: a length, then a pickled (job, arguments)."""
    ask, reply = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr             # anything a library prints must not end up in an answer
    try:
        limit_memory()
    except (ImportError, ValueError, OSError):
        pass                            # not every system allows it. The time limit still holds
    while head := ask.read(8):
        job, arguments = pickle.loads(ask.read(struct.unpack(">Q", head)[0]))
        alone = threading.Timer(SECONDS, os._exit, (3,))
        alone.daemon = True
        alone.start()
        try:
            answer = True, JOBS[job](*arguments)
        except BaseException as error:  # MemoryError and RecursionError too: every problem with a file is just an answer
            answer = False, type(error).__name__
        alone.cancel()
        out = pickle.dumps(answer, pickle.HIGHEST_PROTOCOL)
        reply.write(struct.pack(">Q", len(out)) + out)
        reply.flush()


if __name__ == "__main__":
    main()
