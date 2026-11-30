"""Energy planning core for director-plus.

This package is an *independent, importable* layer: it holds the energy model
(dimensions, targets, cost), the candidate pool, the joint solver (candidate
variant choice + timeline partitioning + generation-segment packing + template
and reference capability + audio ownership), the canonical plan contract, the
independent verifier and the fidelity compiler.

It must not import ``backend.director_plus.onepass`` or ``backend.production``
at module import time: adapters are the only place that knows about the legacy
shapes, and they do so lazily.

Public entry points:

* :func:`pipeline.analyze` - mode-aware request facade.
* :func:`adapters.run`     - request-level off / shadow / assist / active.
* :func:`solver.solve`     - pure joint solve over a frozen :class:`Problem`.
* :func:`validate.validate_plan` / :func:`validate.validate_solution`
                           - independent verifier (does not reuse the search).
* :func:`compiler_contract.compile_plan`
                           - plan -> prompt payload, with hashes.
"""

from __future__ import annotations

from . import (  # noqa: F401  (re-exported submodules)
    adapters,
    artifacts,
    candidates,
    capabilities,
    compiler_contract,
    constraints,
    costs,
    cpsat_backend,
    exact_backend,
    explain,
    features,
    gates,
    pipeline,
    problem,
    profiles,
    solver,
    strategy,
    targets,
    types,
    validate,
)
from .types import (  # noqa: F401
    CANDIDATE_POOL_VERSION,
    COST_VERSION,
    COMPILER_VERSION,
    FEATURE_DEFINITION_VERSION,
    PROJECTION_VERSION,
    SCHEMA_VERSION,
    TARGET_VERSION,
    Assessment,
    AudioSpan,
    CanonicalPlan,
    CapabilityProfile,
    Constraint,
    Entity,
    EventMarker,
    Feature,
    GenerationSegment,
    PlanningUnit,
    Provenance,
    ReferenceBinding,
    ReferenceRequirement,
    SolverResult,
    StoryBeat,
    StoryInterval,
    Target,
    TargetBand,
    TemplateSpec,
    Timebase,
    Transition,
    VisibleShot,
    canonical_hash,
    canonical_json,
    feature_profile,
    protected_projection,
)

__all__ = [
    "SCHEMA_VERSION",
    "FEATURE_DEFINITION_VERSION",
    "TARGET_VERSION",
    "COST_VERSION",
    "PROJECTION_VERSION",
    "COMPILER_VERSION",
    "CANDIDATE_POOL_VERSION",
    "adapters",
    "artifacts",
    "candidates",
    "capabilities",
    "compiler_contract",
    "constraints",
    "costs",
    "cpsat_backend",
    "exact_backend",
    "explain",
    "features",
    "gates",
    "pipeline",
    "problem",
    "profiles",
    "solver",
    "strategy",
    "targets",
    "types",
    "validate",
    "Assessment",
    "AudioSpan",
    "CanonicalPlan",
    "CapabilityProfile",
    "Constraint",
    "Entity",
    "EventMarker",
    "Feature",
    "GenerationSegment",
    "PlanningUnit",
    "Provenance",
    "ReferenceBinding",
    "ReferenceRequirement",
    "Solution",
    "SolverResult",
    "StoryBeat",
    "StoryInterval",
    "Target",
    "TargetBand",
    "TemplateSpec",
    "Timebase",
    "Transition",
    "VisibleShot",
    "canonical_hash",
    "canonical_json",
    "feature_profile",
    "protected_projection",
]
