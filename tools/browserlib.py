"""Shared Playwright harness: local HTTP server, headless Chromium and error capture."""

import contextlib
import os
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

import catalog

ROOT = Path(__file__).resolve().parents[1]
CAPTURES = ROOT / ".captures"
RUN = catalog.load_run_config(ROOT)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@contextlib.contextmanager
def serve(directory=ROOT):
    prev = os.getcwd()
    os.chdir(directory)
    with ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            os.chdir(prev)


def _env_flag(name, env=None):
    src = os.environ if env is None else env
    raw = src.get(name)
    if raw is None:
        return None
    val = str(raw).strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    return None


def is_container(platform=None, env=None):
    """Detect whether we are running inside a Docker / OCI / Apple Container Linux VM."""
    override = _env_flag("POLYART_CONTAINER", env=env)
    if override is not None:
        return override
    plat = sys.platform if platform is None else platform
    if not str(plat).startswith("linux"):
        return False
    src = os.environ if env is None else env
    if src.get("container"):
        return True
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        return True
    try:
        cgroup = Path("/proc/1/cgroup").read_text(encoding="utf-8", errors="ignore")
        if any(tok in cgroup for tok in ("docker", "containerd", "kubepods", "podman", "libpod")):
            return True
    except OSError:
        pass
    return False


def chromium_launch_options(platform=None, in_container=None, env=None, is_root=None):
    """Build Playwright chromium.launch() kwargs for native macOS/Linux and Linux containers.

    Uses Playwright's `chromium_sandbox` and `ignore_default_args` so explicit opt-outs
    (`POLYART_CHROMIUM_NO_SANDBOX=0`, `POLYART_CHROMIUM_DISABLE_DEV_SHM=0`) genuinely
    override Playwright's built-in defaults on Linux.
    """
    plat = sys.platform if platform is None else platform
    container = is_container(platform=plat, env=env) if in_container is None else bool(in_container)
    if is_root is None:
        geteuid = getattr(os, "geteuid", None)
        is_root = bool(geteuid is not None and geteuid() == 0)

    swiftshader = _env_flag("POLYART_SWIFTSHADER", env=env) if str(plat).startswith("linux") else None
    args = [
        "--ignore-gpu-blocklist",
        "--disable-gpu-vsync",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
    ]
    if swiftshader is not False:
        args.insert(0, "--enable-unsafe-swiftshader")

    opts = {"headless": True, "args": args}
    ignore_default_args = []

    if plat == "darwin":
        args.insert(0, "--use-angle=metal")
    elif str(plat).startswith("linux"):
        no_sandbox = _env_flag("POLYART_CHROMIUM_NO_SANDBOX", env=env)
        if no_sandbox is False:
            opts["chromium_sandbox"] = True
        elif no_sandbox is True or container or is_root:
            opts["chromium_sandbox"] = False
            args.extend(["--no-sandbox", "--disable-setuid-sandbox"])

        disable_shm = _env_flag("POLYART_CHROMIUM_DISABLE_DEV_SHM", env=env)
        if disable_shm is False:
            ignore_default_args.append("--disable-dev-shm-usage")
        elif disable_shm is True or container:
            args.append("--disable-dev-shm-usage")

        if swiftshader is True or (swiftshader is None and container):
            args.extend(["--use-gl=angle", "--use-angle=swiftshader"])

    if ignore_default_args:
        opts["ignore_default_args"] = ignore_default_args
    return opts


def chromium_launch_args(platform=None, in_container=None, env=None, is_root=None):
    """Build headless Chromium launch flags for native macOS/Linux and Linux containers."""
    return chromium_launch_options(platform=platform, in_container=in_container, env=env, is_root=is_root)["args"]


@contextlib.contextmanager
def browser(directory=ROOT):
    with serve(directory) as url, sync_playwright() as p:
        b = p.chromium.launch(**chromium_launch_options())
        try:
            yield b, url
        finally:
            b.close()


def new_page(b, width=1600, height=900, dpr=1):
    page = b.new_page(viewport={"width": width, "height": height}, device_scale_factor=dpr)
    errors = []
    warnings = []

    def on_page_error(e):
        errors.append(f"pageerror: {e}")

    def on_console(m):
        text = m.text
        if m.type == "error":
            errors.append(f"console: {text}")
        elif m.type == "warning":
            warnings.append(text)

    page.on("pageerror", on_page_error)
    page.on("console", on_console)
    page.on("requestfailed", lambda r: errors.append(f"requestfailed: {r.url}"))
    page.on("response", lambda r: errors.append(f"http {r.status}: {r.url}") if r.status >= 400 else None)
    page._voxel_errors = errors
    page._voxel_warnings = warnings
    return page


def worlds(root=ROOT):
    return catalog.world_tuples(root)


def scene_path(name, root=ROOT):
    return Path(root) / name / "index.html"


def reset_captures():
    CAPTURES.mkdir(exist_ok=True)
