from app.run.stream_key import build_run_stream_key, parse_tenant_from_run_stream_key


def test_stream_key_round_trip_supports_tenant_text_without_key_injection():
    """tenantId 经过 URL 安全编码后可以无损还原，同时不会把分隔符注入 key 结构。"""
    tenant_id = "tenant:部门-A"

    stream = build_run_stream_key("agentflow:tenant", tenant_id)

    assert stream.count(":") == 3
    assert parse_tenant_from_run_stream_key("agentflow:tenant", stream) == tenant_id


def test_stream_key_parser_rejects_noncanonical_or_extra_segments():
    """伪造 Base64、额外分段和错误前缀不能被消费者当作合法租户 Stream。"""
    assert parse_tenant_from_run_stream_key(
        "agentflow:tenant",
        "agentflow:tenant:not*base64:run-dispatch",
    ) is None
    assert parse_tenant_from_run_stream_key(
        "agentflow:tenant",
        "agentflow:tenant:extra:segment:run-dispatch",
    ) is None
    assert parse_tenant_from_run_stream_key(
        "agentflow:tenant",
        "other:tenant:ZGVmYXVsdA:run-dispatch",
    ) is None
