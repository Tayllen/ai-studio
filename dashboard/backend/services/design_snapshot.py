"""Single bounded, offline Chromium viewport. No user-provided URL, path or command."""
import json
import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / 'frontend/scripts/render-design.mjs'
_SLOT = threading.BoundedSemaphore(1)


class BrowserBusy(RuntimeError):
    pass


class BrowserUnavailable(RuntimeError):
    pass


def capture(html, width):
    if width not in (390, 768, 1280) or len(html.encode()) > 256 * 1024:
        raise ValueError('无效的原型截图请求')
    if not _SLOT.acquire(blocking=False):
        raise BrowserBusy()
    try:
        node = os.environ.get('AI_STUDIO_NODE') or shutil.which('node')
        if not node or not os.path.isabs(node):
            raise BrowserUnavailable()
        # Never pass API keys, proxies, NODE_OPTIONS or Chromium command-line overrides.
        env = {key: os.environ[key] for key in ('HOME', 'PATH', 'LANG', 'LD_LIBRARY_PATH',
               'FONTCONFIG_PATH', 'PLAYWRIGHT_BROWSERS_PATH') if key in os.environ}
        if lib := os.environ.get('AI_STUDIO_BROWSER_LIB'):
            env['LD_LIBRARY_PATH'] = lib
        with subprocess.Popen([node, str(_SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=env, cwd=_SCRIPT.parent,
                              start_new_session=True) as process:
            try:
                png, _ = process.communicate(json.dumps({'html': html, 'width': width},
                                              ensure_ascii=False).encode(), timeout=22)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                raise BrowserUnavailable() from None
        if process.returncode or not png.startswith(b'\x89PNG\r\n\x1a\n') or len(png) > 8 * 1024 * 1024:
            raise BrowserUnavailable()
        return png
    finally:
        _SLOT.release()
