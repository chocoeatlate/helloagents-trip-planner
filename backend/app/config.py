"""配置管理模块"""

import os
from urllib.parse import urlsplit
from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings
from dotenv import load_dotenv

# 加载环境变量
# 首先尝试加载当前目录的.env
load_dotenv()

# 然后尝试加载HelloAgents的.env(如果存在)
helloagents_env = Path(__file__).parent.parent.parent.parent / "HelloAgents" / ".env"
if helloagents_env.exists():
    load_dotenv(helloagents_env, override=False)  # 不覆盖已有的环境变量


class Settings(BaseSettings):
    """应用配置"""

    # 应用基本配置
    app_name: str = "HelloAgents智能旅行助手"
    app_version: str = "1.0.0"
    debug: bool = False

    # 服务器配置
    host: str = "0.0.0.0"
    port: int = 8000

    # CORS配置 - 使用字符串,在代码中分割
    cors_origins: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173,http://127.0.0.1:3000"

    # 高德地图API配置
    amap_api_key: str = ""
    # Unsplash API配置
    unsplash_access_key: str = ""
    unsplash_secret_key: str = ""

    # LLM配置 (从环境变量读取,由HelloAgents管理)
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4"

    # 日志配置
    log_level: str = "INFO"

    class Config:
        env_file = ".env"
        case_sensitive = False
        extra = "ignore"  # 忽略额外的环境变量

    def get_cors_origins_list(self) -> List[str]:
        """获取CORS origins列表"""
        return [origin.strip() for origin in self.cors_origins.split(',')]


# 创建全局配置实例
settings = Settings()


def llm_options() -> dict[str, str]:
    """显式配置优先，避免混用不同服务商的地址和密钥。"""
    names = ("LLM_MODEL_ID", "LLM_API_KEY", "LLM_BASE_URL")
    if not any(name in os.environ for name in names):
        return {}  # 兼容原有的 HelloAgents 自动配置
    model, key, base = (os.getenv(name, "").strip() for name in names)
    if not all((model, key, base)):
        raise ValueError("请同时填写 LLM_MODEL_ID、LLM_API_KEY 和 LLM_BASE_URL。")
    base = base.rstrip("/").removesuffix("/chat/completions").rstrip("/")
    url = urlsplit(base)
    if url.scheme not in ("https", "http") or not url.hostname or url.username is not None or url.query or url.fragment:
        raise ValueError("LLM_BASE_URL 应为模型服务的 API 根地址。")
    return dict(provider="custom", model=model, api_key=key, base_url=base)


def get_settings() -> Settings:
    """获取配置实例"""
    return settings


# 验证必要的配置
def validate_config():
    """验证配置是否完整"""
    errors = []
    warnings = []

    if not settings.amap_api_key:
        errors.append("AMAP_API_KEY未配置")

    try:
        if not llm_options() and not settings.openai_api_key:
            warnings.append("未配置 LLM，请检查 backend/.env")
    except ValueError as exc:
        warnings.append(str(exc))

    if errors:
        error_msg = "配置错误:\n" + "\n".join(f"  - {e}" for e in errors)
        raise ValueError(error_msg)

    if warnings:
        print("\n⚠️  配置警告:")
        for w in warnings:
            print(f"  - {w}")

    return True
