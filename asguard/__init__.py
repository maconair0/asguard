"""ASGuard: an agentic safeguard layer for AI agents that change real systems.

Put it between the agent and its tools. It fixes what the request allows before the agent reads anything
untrusted, refuses changed tool text, locks read tools against writing, asks your digital twin before every
write, watches and undoes what breaks, and checks the agent's answers against live readings.
"""
from .guard import Guard, GuardRefused, console_approver, deny_all
from .pins import Pins, fingerprint
from .playbooks import Playbooks
from .rules import Rules
from .scope import Scope, ScopeRule, scope_from_request
from .twin import CallableTwin, HttpTwin, Twin
from .types import Call, Decision, ToolSpec, allow, ask, refuse

__version__ = "0.1.0"
__all__ = ["Guard", "GuardRefused", "console_approver", "deny_all", "Pins", "fingerprint", "Playbooks", "Rules",
           "Scope", "ScopeRule", "scope_from_request", "CallableTwin", "HttpTwin", "Twin", "Call", "Decision",
           "ToolSpec", "allow", "ask", "refuse", "__version__"]
