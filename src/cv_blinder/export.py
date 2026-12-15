"""Stage 6 — HTML -> PDF via headless Chrome.

Chrome is the only renderer here that agrees with the browser the HTML was
designed in. Two traps, both learned the hard way and both encoded below:

- Chrome fails on a path containing a space, and this project's own source CVs
  live in a folder called "cv agent". Everything therefore runs from a temporary
  directory whose name has none.
- `--print-to-pdf` returns before webfonts and layout have settled unless it is
  given a virtual time budget, which produces a PDF in a fallback face with no
  error on stderr.

We also wait on the *file* rather than on the process. Chrome writes the PDF and
then takes its time shutting down — and in some launch contexts never exits at
all, because its child processes cannot reach the parent's Mach rendezvous server
on macOS. The PDF is finished either way, so waiting for exit would be waiting
for the wrong thing.
"""

import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .render import strip_live_editor

#: Where Chrome or Edge lives on a Mac and on Windows, then whatever is on PATH.
CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "google-chrome",
    "chromium",
    "chromium-browser",
)

#: Milliseconds of virtual time Chrome is allowed before it snapshots the page.
VIRTUAL_TIME_BUDGET = 8000

#: Seconds to wait for the PDF to appear and stop growing.
EXPORT_TIMEOUT = 90.0
_POLL = 0.25


class ChromeNotFound(RuntimeError):
    pass


class ExportFailed(RuntimeError):
    pass


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if "/" in candidate:
            if Path(candidate).exists():
                return candidate
        elif resolved := shutil.which(candidate):
            return resolved
    raise ChromeNotFound(
        "No Chrome, Chromium or Edge found. Install Google Chrome, or pass "
        "--html-only and print the HTML yourself."
    )


def to_pdf(html: str, destination: Path) -> Path:
    """Write `html` to `destination` as a PDF. Returns the path written."""
    chrome = find_chrome()
    destination.parent.mkdir(parents=True, exist_ok=True)

    # A space anywhere in either path makes Chrome fail with an unhelpful error,
    # so it never sees the real ones: it reads and writes inside a temp dir and
    # the result is moved into place afterwards.
    with tempfile.TemporaryDirectory(prefix="cvblind-") as tmp:
        work = Path(tmp)
        source = work / "cv.html"
        output = work / "cv.pdf"
        source.write_text(strip_live_editor(html), encoding="utf-8")

        process = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--no-first-run",
                "--no-pdf-header-footer",
                # Without its own profile directory, headless Chrome blocks on the
                # singleton lock of whatever Chrome the user already has open.
                f"--user-data-dir={work / 'profile'}",
                f"--virtual-time-budget={VIRTUAL_TIME_BUDGET}",
                f"--print-to-pdf={output}",
                source.as_uri(),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _wait_for_pdf(output, process)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

        shutil.move(output, destination)

    return destination


def _wait_for_pdf(output: Path, process: subprocess.Popen[str]) -> None:
    """Block until the PDF exists and has stopped growing."""
    deadline = time.monotonic() + EXPORT_TIMEOUT
    last_size = -1

    while time.monotonic() < deadline:
        size = output.stat().st_size if output.exists() else -1
        if size > 0 and size == last_size:
            return
        last_size = size

        if process.poll() is not None and size <= 0:
            _, stderr = process.communicate()
            detail = stderr.strip()[:2000]
            raise ExportFailed(f"Chrome exited ({process.returncode}) with no PDF.\n{detail}")
        time.sleep(_POLL)

    raise ExportFailed(f"Chrome did not finish the PDF within {EXPORT_TIMEOUT:.0f}s.")
