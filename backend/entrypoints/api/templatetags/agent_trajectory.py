"""`{% agent_trajectory incident.id %}`: the agent's recorded steps on the operator incident page.

Reads the stream `agent:<incident id>` through the AuditStore port. The page that includes
it has already checked that the operator may read the incident.
"""
import json

from django import template

from adapters.reasoning.agent_trajectory import load_trajectory
from config.container import container

register = template.Library()


def _shown(arguments):
    if arguments is None or arguments == "":
        return ""
    if isinstance(arguments, str):
        return arguments
    return json.dumps(arguments, ensure_ascii=False, sort_keys=True)


@register.inclusion_tag("operator_trajectory.html")
def agent_trajectory(incident_id):
    trajectory = load_trajectory(container().audit_store, str(incident_id))
    for run in trajectory["runs"]:
        for step in run["steps"]:
            step["arguments_text"] = _shown(step.get("arguments"))
    return {"trajectory": trajectory}
