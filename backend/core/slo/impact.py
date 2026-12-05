"""The affected set: which services and routes users saw fail, and how much.

Built from the same request rows and the same exclusions as the indicator, so the
per-route counts add up to the indicator. A route is affected when its user-visible
error rate is above the rate the objective allows (0.1% at 99.9%): a few failures inside
the objective are counted and shown, and do not make a route affected. Failures that an
exclusion removed (a canary, the mesh's own limiter, a retried attempt) are shown beside
each route and never count toward it.

Only services that answer user requests appear. A service is not added because it
shares a namespace, a team or a dependency with one that failed.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class RouteImpact:
    service: str
    route: str
    requests: int            # user-visible requests: kept by every exclusion
    errors: int
    excluded: int            # requests an exclusion removed
    excluded_errors: int
    affected: bool = False   # error rate above the allowed rate

    @property
    def error_rate(self) -> Optional[Fraction]:
        return Fraction(self.errors, self.requests) if self.requests else None


@dataclass(frozen=True)
class ServiceImpact:
    service: str
    requests: int
    errors: int
    excluded: int
    excluded_errors: int
    affected: bool
    affected_routes: Tuple[str, ...]

    @property
    def error_rate(self) -> Optional[Fraction]:
        return Fraction(self.errors, self.requests) if self.requests else None


@dataclass(frozen=True)
class Impact:
    """basis: request_rows | series (counters carry no per-request route, so no route list)"""

    basis: str
    allowed_error_rate: Fraction
    routes: Tuple[RouteImpact, ...]       # every route seen, affected first, most failures first
    services: Tuple[ServiceImpact, ...]
    requests: int
    errors: int
    users: Optional[int]                  # None: the rows carry no user or session id

    @property
    def error_rate(self) -> Optional[Fraction]:
        return Fraction(self.errors, self.requests) if self.requests else None

    @property
    def affected_routes(self) -> Tuple[RouteImpact, ...]:
        return tuple(r for r in self.routes if r.affected)

    @property
    def affected_services(self) -> Tuple[ServiceImpact, ...]:
        return tuple(s for s in self.services if s.affected)


def _above(errors: int, requests: int, allowed: Fraction) -> bool:
    return requests > 0 and errors > 0 and Fraction(errors, requests) > allowed


def _order(item) -> tuple:
    return (not item.affected, -item.errors, item.service, getattr(item, "route", ""))


def impact_of(
    routes: Sequence[RouteImpact], basis: str, requests: int, errors: int, allowed: Fraction,
) -> Impact:
    marked = [replace(r, affected=_above(r.errors, r.requests, allowed)) for r in routes]
    by_service: Dict[str, List[RouteImpact]] = {}
    for route in marked:
        by_service.setdefault(route.service, []).append(route)
    services = []
    for name, items in by_service.items():
        total, failed = sum(r.requests for r in items), sum(r.errors for r in items)
        services.append(ServiceImpact(
            service=name,
            requests=total,
            errors=failed,
            excluded=sum(r.excluded for r in items),
            excluded_errors=sum(r.excluded_errors for r in items),
            affected=_above(failed, total, allowed),
            affected_routes=tuple(sorted(r.route for r in items if r.affected)),
        ))
    return Impact(
        basis=basis,
        allowed_error_rate=allowed,
        routes=tuple(sorted(marked, key=_order)),
        services=tuple(sorted(services, key=_order)),
        requests=requests,
        errors=errors,
        users=None,
    )
