"""Immutable, explicitly scripted replies for the keyless operator walkthrough."""
import json

from core.domain.actions import ReasoningOutput


class ScriptedRecovery:
    def __init__(self, answers):
        self.answers = answers

    def propose(self, request):
        stage = request.context["routing_stage"]
        entry = {"luna": "luna_query", "sol": "finding", "planner": "planner"}[stage]
        return ReasoningOutput("scripted", True, json.dumps(self.answers[entry]),
                               model="scripted-" + stage, usage_status="simulated")
