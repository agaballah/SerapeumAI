"""Adapted OpenQTO 0.0.1 closed-polyline geometry kernel.

Copyright 2026 Kareem Safwat; Apache-2.0.
Original: https://github.com/kareem-sf/openqto/blob/9459357913b1a7d5057747fcb3389050fff61e5e/openqto/geometry_ops.py
Changes: select only straight closed planar LWPOLYLINE, reject invalid,
duplicate or incomplete paths instead of repairing them, require source
identity/unit checks in caller, and cross-check against exact shoelace.
See OPENQTO_LICENSE.txt and OPENQTO_NOTICE.txt.
"""
from decimal import Decimal
import math

OPENQTO_REVISION = "9459357913b1a7d5057747fcb3389050fff61e5e"


def straight_closed_polyline(entity):
    """Return OpenQTO-derived geometry and exact independent source check.

    This kernel does not infer classification, dimensions, deductions,
    drawing scale, or measurement standard. No automatic polygon repair.
    """
    from ezdxf import path as ezpath
    from shapely.geometry import LineString, Polygon
    points=list(entity.get_points("xyseb"))
    if not 3<=len(points)<=10000 or any(p[2]!=0 or p[3]!=0 or p[4]!=0 for p in points):
        raise ValueError("Unsupported curved, widened or incomplete polygon geometry.")
    source=[tuple(Decimal(str(x)) for x in p[:2]) for p in points]
    if any(not x.is_finite() for p in source for x in p) or len(set(source))!=len(source):
        raise ValueError("Invalid or duplicate source vertices.")
    # OpenQTO primitive extraction: native path to a closed Shapely ring.
    path=ezpath.make_path(entity)
    pts=[(float(v.x),float(v.y)) for v in path.flattening(distance=0.001)]
    if not pts or not all(math.isfinite(x) for p in pts for x in p):
        raise ValueError("Non-finite native path.")
    if pts[-1]==pts[0]:
        pts.pop()
    if pts!=[(float(x),float(y)) for x,y in source]:
        raise ValueError("Native geometry differs from explicit source vertices.")
    ring=pts+[pts[0]]
    poly=Polygon(ring)
    if not poly.is_valid or poly.is_empty or poly.area<=0:
        raise ValueError("Invalid or self-intersecting closed polygon; no automatic repair.")
    upstream_area=Decimal(str(poly.area))
    exact=abs(sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(source,source[1:]+source[:1])))/2
    if exact<=0 or abs(upstream_area-exact)>max(Decimal("0.000000001"),exact*Decimal("0.000000001")):
        raise ValueError("OpenQTO geometry failed independent source arithmetic.")
    return {"source_vertices":[[str(x),str(y)] for x,y in source],
            "area_raw":exact,"openqto_area_raw":str(upstream_area),
            "openqto_perimeter_raw":str(LineString(ring).length),
            "kernel_revision":OPENQTO_REVISION}
