"""pmsched - Primavera P6-style CPM scheduling engine with CLI and MCP server."""

__version__ = "1.0.0"

from .calendar import WorkCalendar, to_date, opt_date, iso  # noqa: F401
from .cpm import Act, Rel, run_schedule, ScheduleError, norm_rel_type, norm_constraint  # noqa: F401


def Service(*args, **kwargs):
    """Lazy import so the pure scheduling engine can be used without matplotlib."""
    from .service import Service as _Service

    return _Service(*args, **kwargs)


__all__ = [
    "Service", "WorkCalendar", "to_date", "opt_date", "iso",
    "Act", "Rel", "run_schedule", "ScheduleError", "norm_rel_type", "norm_constraint",
    "__version__",
]
