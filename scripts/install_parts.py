"""Used by the setup scripts: installs the program parts and shows what is happening.

Everything pip says goes to setup-log.txt. On the screen: names, sizes, a sign of life, and every real problem."""

import re
import subprocess
import sys
import threading
import time
from pathlib import Path

LOG = Path("setup-log.txt")
# Known and harmless. Nothing else is left out: an unknown warning or error is always shown.
HARMLESS = re.compile(
    r"(?i)DEPRECATION:.*(editable|setup\.py)|notice\] |is not on PATH|adding this directory to PATH|"
    r"Requirement already satisfied|Cache entry deserialization failed|Ignoring invalid distribution"
)


def shorten(line: str) -> str | None:
    """What a person should see of one line of pip's output, or None."""
    line = line.strip()
    if not line or HARMLESS.search(line):
        return None
    if found := re.match(r"Downloading (\S+?)(?:-\d[^ ]*)? \(([\d.]+) ([kMG]?B)\)", line):
        name = found[1].rsplit("/", 1)[-1]
        name = re.split(r"-\d", name)[0].replace("_", "-")
        big = found[3] == "GB" or (found[3] == "MB" and float(found[2]) >= 1)
        return f"downloading {name} ({found[2]} {found[3]})" if big else None
    if line.startswith("Installing collected packages"):
        count = line.count(",") + 1
        return f"installing {count} parts on this computer. This takes a few minutes without new messages"
    if line.startswith("Successfully installed"):
        return f"installed {len(line.split()) - 2} parts"
    if re.match(r"(?i)(error|warning)\b", line) or "Error:" in line:
        return line
    return None


def run(arguments: list[str], title: str, sign_of_life: float = 20) -> int:
    started = last = time.monotonic()
    done = threading.Event()

    def say(text: str) -> None:
        nonlocal last
        last = time.monotonic()
        print(f"  {text}", flush=True)

    def alive() -> None:
        while not done.wait(1):
            if time.monotonic() - last > sign_of_life:
                passed = time.monotonic() - started
                say(f"still working ({passed / 60:.0f} min so far)" if passed > 90 else "still working")

    say(title)
    threading.Thread(target=alive, daemon=True).start()
    tail: list[str] = []
    with LOG.open("a", encoding="utf-8") as log:
        log.write(f"\n=== {time.ctime()}: {title}\n")
        process = subprocess.Popen(
            [sys.executable, "-m", "pip", *arguments],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        )  # fmt: skip
        assert process.stdout
        for line in process.stdout:
            log.write(line)
            tail = [*tail, line.rstrip()][-25:]
            if text := shorten(line):
                say(text)
    code = process.wait()
    done.set()
    if code:
        print("\nThe last messages were:\n" + "\n".join(f"  {t}" for t in tail))
        print(f"\nThe whole record is in {LOG.resolve()}")
    return code


def main() -> int:
    LOG.write_text("", encoding="utf-8")
    common = ["install", "--upgrade", "--disable-pip-version-check", "--no-input", "--progress-bar", "off"]
    run([*common, "pip"], "preparing")  # an old pip works, too, so a failure here is not the end
    what = sys.argv[1] if len(sys.argv) > 1 else "."
    return run([*common, "--prefer-binary", "--editable", what], "fetching the program parts")


if __name__ == "__main__":
    sys.exit(main())
