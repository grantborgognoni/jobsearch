"""Job board adapters. Each board is one module with a pure `parse()`.

`ADAPTERS` maps a board name, as stored in `companies.board`, to its adapter.
"""

from __future__ import annotations

from jobsearch.boards.base import Adapter, Job

ADAPTERS: dict[str, Adapter] = {}


def slow_hosts() -> dict[str, float]:
    """Each rate-limited board's domain and the spacing its requests need."""
    return {
        host.removeprefix("*."): adapter.request_interval
        for adapter in ADAPTERS.values()
        if adapter.request_interval
        for host in adapter.hosts
    }


def register(adapter: Adapter) -> Adapter:
    if adapter.name in ADAPTERS:
        raise ValueError(f"board {adapter.name!r} is registered twice")
    ADAPTERS[adapter.name] = adapter
    return adapter


__all__ = ["ADAPTERS", "Adapter", "Job", "register", "slow_hosts"]

# Importing each adapter module registers it. They come last because they import
# `register` from this module.
from jobsearch.boards import ashby, greenhouse, lever, workday  # noqa: E402, F401
