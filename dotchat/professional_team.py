"""Compatibility shim: unified into dotchat.teams (Phase 2)."""
from .teams import (
    is_initial_objective,
    wants_directions,
    coverage,
    covering_agent,
    reserve_profiles,
    requested_reserve,
    next_seed_step,
    implementer_for,
)

__all__ = [
    "is_initial_objective", "wants_directions", "coverage", "covering_agent",
    "reserve_profiles", "requested_reserve", "next_seed_step", "implementer_for",
]
