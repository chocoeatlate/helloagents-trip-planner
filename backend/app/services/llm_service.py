"""LLM服务模块"""

from hello_agents import HelloAgentsLLM
from threading import Lock
from ..config import llm_options
from .planning_time import remaining_seconds

# 全局LLM实例
_llm_instance = None
_init_lock = Lock()


class PlanningLLM(HelloAgentsLLM):
    def _create_client(self):
        # 由规划器统一重试，避免 SDK 和规划器层层重试。
        return super()._create_client().with_options(max_retries=0)

    def invoke(self, messages, **kwargs):
        left = remaining_seconds()
        if left <= 0:
            raise TimeoutError("本次规划已超时")
        if left != float("inf"):
            kwargs["timeout"] = min(kwargs.get("timeout") or self.timeout, max(1, left))
        return super().invoke(messages, **kwargs)


def get_llm() -> HelloAgentsLLM:
    """
    获取LLM实例(单例模式)
    
    Returns:
        HelloAgentsLLM实例
    """
    global _llm_instance
    
    if _llm_instance is None:
        with _init_lock:
            if _llm_instance is None:
                _llm_instance = PlanningLLM(**llm_options())

    return _llm_instance


def reset_llm():
    """重置LLM实例(用于测试或重新配置)"""
    global _llm_instance
    _llm_instance = None

