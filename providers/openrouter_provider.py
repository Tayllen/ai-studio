from core.llm import get_model
from providers.failures import ProviderFailure, from_exception


class OpenRouterProvider:

    def __init__(self, model="openrouter/free"):

        try:
            self.model = get_model(model_name=model, temperature=0.2)
        except Exception as exc:
            if isinstance(exc, ValueError) and exc.args == ('未配置 API Key',):
                raise ProviderFailure('provider_auth', 'openrouter') from None
            raise from_exception(exc, 'openrouter') from None

    def invoke(self, prompt):

        print("[OpenRouter] 开始执行", flush=True)

        try:
            response = self.model.invoke(prompt)
        except Exception as exc:
            raise from_exception(exc, 'openrouter') from None

        content = getattr(response, 'content', None)
        if not isinstance(content, str) or not content.strip():
            raise ProviderFailure('provider_empty', 'openrouter')

        print(
            "[Token]",
            getattr(response, "usage_metadata", None),
            flush=True
        )

        print("[OpenRouter] 执行完成", flush=True)

        return content
