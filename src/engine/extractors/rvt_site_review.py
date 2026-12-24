"""Deterministic native-site review projection; no absolute geometry authority."""
import math
import hashlib
import struct
import numpy as np


def project_rvt_review_points(points_m, site, derivative_frame):
    """Project internal metre coordinates into native shared coordinate candidate.

    The incoming scaffold must have an explicit identity site frame; a
    pre-rotated IFC would otherwise apply the transform twice. Original
    geometry and all site source observations remain separately retained.
    """
    if (site.get("use")!="NATIVE_ACTIVE_SITE_REVIEW_ONLY" or
            site.get("can_govern_absolute_placement") is not False or
            set(site.get("source_fields",{}))!={"tracker_ids","transform_and_symbol","site_angles"}):
        raise ValueError("Native site evidence not qualified for review projection")
    try:
        fields=site["source_fields"]
        spans={}
        for k,item in fields.items():
            raw=bytes.fromhex(item["bytes_hex"])
            if hashlib.sha256(raw).hexdigest()!=item["sha256"]:raise ValueError("Native site source field digest mismatch")
            spans[k]=raw
        active,project=struct.unpack("<QQ",spans["tracker_ids"])
        mat=struct.unpack("<12dQ",spans["transform_and_symbol"])
        lat,lon=struct.unpack("<dd",spans["site_angles"])
        if (active!=site["active_geo_location_id"] or project!=site["project_geo_location_id"] or mat[-1]!=site["geo_site_id"] or
            list(mat[:9])!=[x for row in site["shared_to_internal_matrix"] for x in row] or list(mat[9:12])!=site["shared_to_internal_origin_feet"] or
            lat!=site["latitude_radians"] or lon!=site["longitude_radians"]):
            raise ValueError("Native site values differ from source fields")
    except (KeyError,TypeError,struct.error) as exc:
        raise ValueError("Native site source fields invalid") from exc
    r=np.asarray(derivative_frame["rotation"],dtype=float);o=np.asarray(derivative_frame["origin_m"],dtype=float)
    if r.shape!=(3,3) or o.shape!=(3,) or not np.allclose(r,np.eye(3),atol=1e-9,rtol=0) or not np.allclose(o,0,atol=1e-9,rtol=0):
        raise ValueError("Derivative site frame not internal identity; projection held")
    m=np.asarray(site["shared_to_internal_matrix"],dtype=float)
    t=np.asarray(site["shared_to_internal_origin_feet"],dtype=float)*0.3048
    if m.shape!=(3,3) or t.shape!=(3,) or not np.isfinite(m).all() or not np.isfinite(t).all() or not np.allclose(m@m.T,np.eye(3),atol=1e-9,rtol=0) or not math.isclose(float(np.linalg.det(m)),1.,abs_tol=1e-9,rel_tol=0):
        raise ValueError("Native site rotation/origin invalid")
    pts=np.asarray(points_m,dtype=float)
    if pts.ndim!=2 or pts.shape[1]!=3 or not np.isfinite(pts).all():raise ValueError("Native site review points invalid")
    return (pts-t)@m
