from typing import Protocol

from app.tools.models import ToolAdapterRequest


class ToolAdapter(Protocol):
    """具体工具适配器必须实现的最小异步协议。"""

    async def execute(self, request: ToolAdapterRequest) -> dict[str, object]:
        """使用已经治理通过的参数执行工具，并返回 JSON 对象。"""


class ToolAdapterTemporaryError(RuntimeError):
    """表示适配器超时、限流或临时不可用，可以按 Tool Contract 重试。"""


class ToolAdapterPermanentError(RuntimeError):
    """表示适配器配置或业务请求不可恢复，不能无限重试。"""


class ToolAdapterRegistry:
    """
    按 tool_code 注册明确的适配器。

    使用精确工具编码而不是按 HTTP、SQL 等大类自动执行，防止一个通用适配器绕过单工具治理边界。
    """

    def __init__(self):
        """创建空注册表；生产适配器必须由启动装配代码显式注册。"""
        self._adapters: dict[str, ToolAdapter] = {}

    def register(self, tool_code: str, adapter: ToolAdapter) -> None:
        """注册一个工具适配器，并拒绝空编码或静默覆盖。"""
        normalized_code = tool_code.strip()
        if not normalized_code:
            raise ValueError("tool_code 不能为空。")
        if normalized_code in self._adapters:
            raise ValueError(f"工具适配器已注册：{normalized_code}")
        self._adapters[normalized_code] = adapter

    def resolve(self, tool_code: str) -> ToolAdapter | None:
        """返回精确匹配的适配器；未注册时由 Gateway 明确失败。"""
        return self._adapters.get(tool_code)
