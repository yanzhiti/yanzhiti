# -*- coding: utf-8 -*-
"""Fancy startup display utilities using rich."""
from typing import Optional, Tuple

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.tree import Tree


def _safe_print(console: Console, *args, **kwargs) -> None:
    """Call ``console.print`` with an OSError fallback for legacy Windows.

    On legacy Windows consoles Rich can raise
    ``OSError: [Errno 22] Invalid argument``.  When that happens we fall
    back to the built-in ``print`` so the application does not crash.
    """
    try:
        console.print(*args, **kwargs)
    except OSError:
        print(*args, **kwargs)


# The actual port the server is listening on — passed in via api_info.
# Previously this was hardcoded to 8655 which caused the banner to show
# the wrong port when --port was overridden on the CLI.


def print_ready_banner(
    api_info: Optional[Tuple[str, int]] = None,
    elapsed_seconds: Optional[float] = None,
) -> None:
    """Print a fancy YanZhiTi ready banner with rich formatting.

    Args:
        api_info: Optional tuple of (host, port) for the backend API.
                 The displayed URL uses the actual port the server
                 is bound to (from --port or default 8655).
                 If None, displays a generic ready message.
        elapsed_seconds: Optional startup time in seconds to display.

    Example:
        >>> print_ready_banner(("127.0.0.1", 8655), 2.345)
        # Displays a fancy panel with the server URL and startup time
        >>> print_ready_banner()
        # Displays a generic ready message
    """
    console = Console()

    # Extra spacing before banner
    _safe_print(console)

    if api_info:
        host, port = api_info
        url = f"http://{host}:{port}"

        # Create tree structure (Docker/K8s style)
        tree = Tree(
            "[bold green]✓[/bold green] [bold]YanZhiTi[/bold]",
            guide_style="bright_black",
        )
        tree.add("[dim]Status:[/dim]  [bold green]Ready[/bold green]")
        tree.add(
            f"[dim]Address:[/dim] [blue underline]{url}[/blue underline]",
        )
        if elapsed_seconds is not None:
            tree.add(
                f"[dim]Startup:[/dim] [yellow]{elapsed_seconds:.3f}s[/yellow]",
            )

        # Wrap in clean panel (Apple style)
        panel = Panel(
            tree,
            border_style="green",
            box=box.ROUNDED,
            padding=(1, 2),
            expand=False,
        )
    else:
        # Simple ready message without URL
        tree = Tree(
            "[bold green]✓[/bold green] [bold]YanZhiTi[/bold]",
            guide_style="bright_black",
        )
        tree.add("[dim]Status:[/dim]  [bold green]Ready[/bold green]")
        if elapsed_seconds is not None:
            tree.add(
                f"[dim]Startup:[/dim] [yellow]{elapsed_seconds:.3f}s[/yellow]",
            )

        panel = Panel(
            tree,
            border_style="green",
            box=box.ROUNDED,
            padding=(1, 2),
            expand=False,
        )

    _safe_print(console, panel)
    _safe_print(console)
