"""Entry point for ``tapo`` and ``python -m tapo_local``.

The CLI's dependencies live in the ``cli`` extra so the library stays lightweight; this
shim turns a missing extra into a one-line hint instead of a traceback.
"""

from __future__ import annotations

import sys

CLI_MODULES = frozenset({"typer", "rich", "click"})


def main() -> None:
    try:
        from tapo_local.cli import app
    except ModuleNotFoundError as e:
        if (e.name or "").split(".")[0] not in CLI_MODULES:
            raise
        sys.exit("the tapo command needs the 'cli' extra: pip install 'tapo-local[cli]'")
    app()


if __name__ == "__main__":
    main()
