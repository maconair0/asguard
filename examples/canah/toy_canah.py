"""The toy network as CANAH extra tools, with the twin and plug-ins ASGuard's config names.

One network is shared by CANAH's tools and ASGuard's twin. The read lock is enforced at the network's write
path by asking ASGuard whether a read tool is running (as a device proxy would ask GET /writable).
"""
from asguard.demo.toynet import ToyNet, ToyTwin, both_ends, service_twin
from asguard.guard import _in_read_tool

NET = ToyNet(gate=lambda: _in_read_tool.get() is None)


def make_twin():
    return ToyTwin(NET)


service = service_twin(NET)
ends = both_ends(NET)


def langchain_tools():
    from langchain_core.tools import StructuredTool
    return [StructuredTool.from_function(t.fn, name=t.name, description=t.description) for t in NET.tools()]


WRITES = {t.name: t.target for t in NET.tools() if t.kind == "write"}
ACTIONS = {t.name: t.verb for t in NET.tools() if t.kind == "write"}
CUTS = [t.name for t in NET.tools() if t.cuts_traffic]
