from adapters import platform_tracing


def test_stage_and_tool_spans_are_nested_without_input_payloads(monkeypatch):
    monkeypatch.setenv("PLATFORM_OTLP_ORIGIN", "http://collector:4318")
    exported = []
    monkeypatch.setattr(platform_tracing, "_submit", lambda destination, record: exported.append((destination, record)))

    with platform_tracing.span("stage.observe"):
        with platform_tracing.span("tool.query.loki"):
            pass

    (destination, child), (_, parent) = exported
    assert destination == "http://collector:4318/v1/traces"
    assert child["traceId"] == parent["traceId"] and child["parentSpanId"] == parent["spanId"]
    assert child["status"] == {"code": 1} and "attributes" not in child
