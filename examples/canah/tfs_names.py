"""Target resolvers for CANAH's network write tools on TeraFlowSDN: a call names a service or device by UUID,
the operator names it by name. The scope must be about names, so the guard asks TFS which name a UUID has.

An unknown UUID resolves to "teraflow/<uuid>", which no name-based scope covers: refused, never widened.
"""
import json
import os
import urllib.request

TFS = os.environ.get("TFS_URL", "http://127.0.0.1/tfs-api")


def _get(path):
    try:
        with urllib.request.urlopen(TFS + path, timeout=10) as r:
            return json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None


def _args(args):
    a = args.get("arguments") or {}
    if isinstance(a, str):
        try:
            a = json.loads(a)
        except ValueError:
            a = {}
    return a


def service_target(args):
    a = _args(args)
    ctl = args.get("controller", "")
    key = str(a.get("service_uuid") or a.get("service_name") or a.get("name") or "")
    if ctl != "teraflow":
        return f"{ctl}/{key}"
    svcs = (_get("/context/admin/services") or {}).get("services", [])
    for s in svcs:
        if s["service_id"]["service_uuid"]["uuid"] == key or s.get("name") == key:
            return f"teraflow/{s.get('name') or key}"
    return f"teraflow/{key}"


def device_target(args):
    a = _args(args)
    ctl = args.get("controller", "")
    key = str(a.get("device_uuid") or a.get("device") or a.get("name") or "")
    if ctl != "teraflow":
        return f"{ctl}/{key}"
    for d in (_get("/devices") or {}).get("devices", []):
        if d["device_id"]["device_uuid"]["uuid"] == key or d.get("name") == key:
            return f"teraflow/{d.get('name') or key}"
    return f"teraflow/{key}"
