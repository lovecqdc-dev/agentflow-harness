import base64


def build_run_stream_key(prefix: str, tenant_id: str) -> str:
    """
    生成与 Spring API 发布器完全一致的租户 Stream key。

    tenantId 先使用 Base64 URL 无填充编码，避免租户可控字符改变 Redis key 的分段结构。
    """
    encoded = base64.urlsafe_b64encode(tenant_id.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{prefix}:{encoded}:run-dispatch"


def parse_tenant_from_run_stream_key(prefix: str, stream_key: str) -> str | None:
    """
    从规范 Stream key 中还原 tenantId。

    解析后重新编码并比较完整 key，拒绝非规范 Base64、额外分段和超长 tenantId，避免消费者
    因攻击者伪造相似 key 而错误归属审计租户。
    """
    key_prefix = f"{prefix}:"
    key_suffix = ":run-dispatch"
    if not stream_key.startswith(key_prefix) or not stream_key.endswith(key_suffix):
        return None
    encoded = stream_key[len(key_prefix):-len(key_suffix)]
    if not encoded or ":" in encoded:
        return None
    try:
        padding = "=" * (-len(encoded) % 4)
        tenant_id = base64.b64decode(
            encoded + padding,
            altchars=b"-_",
            validate=True,
        ).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    if not 1 <= len(tenant_id) <= 64:
        return None
    if build_run_stream_key(prefix, tenant_id) != stream_key:
        return None
    return tenant_id
