"""Run user-supplied shell hooks (failover scripts, notifications) safely from monitors."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

DEFAULT_HOOK_TIMEOUT_S = 600.0
OUTPUT_LOG_LIMIT = 2000


@dataclass(frozen=True)
class HookResult:
    returncode: int | None  # None = timed out or failed to start
    stdout: str = ""
    stderr: str = ""


async def run_hook(
    cmd: str | None, label: str, timeout: float = DEFAULT_HOOK_TIMEOUT_S
) -> HookResult | None:
    """Run ``cmd`` through the shell (so pipelines work). Never raises: a broken hook must
    not take down the monitor that called it. Returns None when ``cmd`` is empty."""
    if not cmd:
        return None
    log.info("%s: running: %s", label, cmd)
    try:
        proc = await asyncio.create_subprocess_shell(
            cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except OSError as e:
        log.error("%s: hook failed to start: %r", label, e)
        return HookResult(None)
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        log.error("%s: timed out after %.0fs", label, timeout)
        return HookResult(None)
    out = out_b.decode(errors="replace").strip()
    err = err_b.decode(errors="replace").strip()
    if out:
        log.info("%s stdout: %s", label, out[:OUTPUT_LOG_LIMIT])
    if err:
        log.warning("%s stderr: %s", label, err[:OUTPUT_LOG_LIMIT])
    level = logging.INFO if proc.returncode == 0 else logging.WARNING
    log.log(level, "%s: exit %s", label, proc.returncode)
    return HookResult(proc.returncode, out, err)
