import os
from pathlib import Path
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

from core.v4.system_config import MODEL_CALL_TIMEOUT_SECONDS

ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")


def get_model(model_name=None, temperature=0.2):

    api_key = os.getenv("OPENROUTER_API_KEY")

    if not api_key:
        raise ValueError("未配置 API Key")

    model_name = model_name or os.getenv(
        "DEFAULT_MODEL", "openrouter/free"
    )

    if (
        model_name != "openrouter/free"
        and not model_name.endswith(":free")
    ):
        raise ValueError("当前系统仅允许免费模型")

    return ChatOpenAI(
        model=model_name,
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
        temperature=temperature,
        timeout=MODEL_CALL_TIMEOUT_SECONDS,
        max_retries=0,
        extra_body={
            "provider": {
                "require_parameters": True
            }
        }
    )
