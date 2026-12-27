"""Deterministic offline generation grouping, evidence and reference manifests."""

from jiang_theatre.production.contracts import (
    Boundary,
    Problem,
    ProductionGroup,
    ProductionPiece,
    Requirement,
)
from jiang_theatre.production.grouping import ProductionOptions
from jiang_theatre.production.media import MediaEntry, MediaManifest, verify_manifest
from jiang_theatre.production.plan import (
    ProductionPlan,
    build_production_plan,
    link_pack,
    production_layout_svg,
)
from jiang_theatre.production.report import group_payload, production_markdown

__all__ = [
    "Boundary",
    "MediaEntry",
    "MediaManifest",
    "Problem",
    "ProductionGroup",
    "ProductionOptions",
    "ProductionPiece",
    "ProductionPlan",
    "Requirement",
    "build_production_plan",
    "group_payload",
    "link_pack",
    "production_layout_svg",
    "production_markdown",
    "verify_manifest",
]
