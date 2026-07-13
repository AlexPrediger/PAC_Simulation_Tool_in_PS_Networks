"""Configuration models for simulation scenarios."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class SimulationConfig:
    """Top-level configuration for a simulation run."""

    name: str = "unnamed"
    duration_s: float = 10.0
    nodes: list[str] = field(default_factory=list)
