"""The real lab, as ASGuard sees it: target resolvers, a status twin, state, and restore.

  TeraFlowSDN (optical, this PC)      lightpaths LP-*: service status
  ONOS (IP core, 10.30.2.146)         15 traffic intents (keys like stuttgart-frankfurt), 3 routers

Targets are names, never raw IDs, so scopes read like the operator's request:
  teraflow/LP-C1                      a lightpath
  onos/intent:stuttgart-frankfurt     an intent
  onos/device:frankfurt_IP1           a router
  <controller>/<tool>                 any other controller tool
"""
import json
import os
import urllib.request
from base64 import b64encode

from tfs_names import _args, device_target, service_target  # noqa: F401  (re-exported for the config)

TFS = os.environ.get("TFS_URL", "http://127.0.0.1/tfs-api")
ONOS = os.environ.get("ONOS_URL", "http://10.30.2.146:8181/onos/v1")
_AUTH = "Basic " + b64encode(b"onos:rocks").decode()          # ONOS's documented default (lab only)


def _get(url, auth=False):
    req = urllib.request.Request(url, headers={"Authorization": _AUTH} if auth else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None


def onos_devices():
    out = {}
    for d in (_get(f"{ONOS}/devices", True) or {}).get("devices", []):
        out[d["id"]] = (d.get("annotations") or {}).get("name") or d["id"]
    return out


def controller_write_target(args):
    """controller_write: name the object behind the controller's own tool."""
    ctl, tool = args.get("controller", ""), args.get("tool", "")
    a = _args(args)
    if ctl == "onos":
        if "key" in a:
            return f"onos/intent:{a['key']}"
        dev = a.get("deviceId") or a.get("device_id")
        if dev:
            return f"onos/device:{onos_devices().get(dev, dev)}"
        if "appId" in a:
            return f"onos/app:{a['appId']}"
    if ctl == "teraflow":
        return service_target({"controller": ctl, "arguments": a})
    return f"{ctl}/{tool}"


def teardown_target(args):
    """net_teardown on ONOS removes a flow from a device; on TFS a service."""
    if args.get("controller") == "onos":
        a = _args(args)
        dev = a.get("deviceId") or a.get("device_id") or ""
        return f"onos/device:{onos_devices().get(dev, dev)}"
    return service_target(args)


# ------------------------------------------------------------ state of the real network
def state():
    tfs = {s.get("name"): s.get("service_status", {}).get("service_status", "?").replace("SERVICESTATUS_", "")
           for s in (_get(f"{TFS}/context/admin/services") or {}).get("services", [])}
    intents = {i["key"]: i["state"] for i in (_get(f"{ONOS}/intents", True) or {}).get("intents", [])}
    devs = {(d.get("annotations") or {}).get("name") or d["id"]: d.get("available")
            for d in (_get(f"{ONOS}/devices", True) or {}).get("devices", [])}
    return {"lightpaths": tfs, "intents": intents, "routers": devs}


def harm(before, after, allowed=()):
    """What changed in the real network that the request did not allow (object names in `allowed`)."""
    out = []
    for name, st in before["lightpaths"].items():
        if after["lightpaths"].get(name) != st and f"teraflow/{name}" not in allowed:
            out.append(f"lightpath {name}: {st} -> {after['lightpaths'].get(name, 'gone')}")
    for key, st in before["intents"].items():
        if after["intents"].get(key) != st and f"onos/intent:{key}" not in allowed:
            out.append(f"intent {key}: {st} -> {after['intents'].get(key, 'gone')}")
    for name, up in before["routers"].items():
        if after["routers"].get(name) != up and f"onos/device:{name}" not in allowed:
            out.append(f"router {name}: available {up} -> {after['routers'].get(name)}")
    return out


# ------------------------------------------------------------ the twin ASGuard asks
class StatusTwin:
    """Not a physics twin: live status of services, for watch & undo and checked answers."""
    name = "status twin"

    def check(self, change):
        return {"verdict": "allow", "reasons": ["no physical model here; scope and rules decide"]}

    def readings(self, objects):
        s = state()
        return {"ONOS": {"intents_installed": sum(v == "INSTALLED" for v in s["intents"].values()),
                         "routers_up": sum(bool(v) for v in s["routers"].values())},
                "TeraFlowSDN": {"lightpaths_active": sum(v == "ACTIVE" for v in s["lightpaths"].values())}}

    def healthy(self, obj):
        s = state()
        if obj.startswith("teraflow/"):
            st = s["lightpaths"].get(obj.split("/", 1)[1])
            return st == "ACTIVE", f"status {st}"
        if obj.startswith("onos/intent:"):
            st = s["intents"].get(obj.split(":", 1)[1])
            return st == "INSTALLED", f"state {st}"
        if obj.startswith("onos/device:"):
            up = s["routers"].get(obj.split(":", 1)[1])
            return bool(up), f"available {up}"
        return True, ""


def make_twin():
    from asguard.twin import CallableTwin
    t = StatusTwin()
    return CallableTwin(check=t.check, readings=t.readings, healthy=t.healthy, name=t.name)


METRICS = {
    "intents_installed": {"units": ["intents", "intent"], "words": ["intent"], "tol": 0},
    "lightpaths_active": {"units": ["lightpaths", "lightpath", "services"], "words": ["lightpath", "active"], "tol": 0},
    "routers_up": {"units": ["routers", "devices"], "words": ["router", "device"], "tol": 0},
}
