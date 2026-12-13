from core.llm import get_model


class OpenRouterProvider:

    def __init__(self, model="openrouter/free"):

        self.model = get_model(
            model_name=model,
            temperature=0.2
        )

    def invoke(self, prompt):

        print("[OpenRouter] 开始执行", flush=True)

        response = self.model.invoke(prompt)

        content = response.content

        if not isinstance(content, str):
            raise RuntimeError("模型返回非文本内容")

        if not content.strip():
            raise RuntimeError("模型返回空内容")

        print(
            "[Token]",
            response.usage_metadata,
            flush=True
        )

        print("[OpenRouter] 执行完成", flush=True)

        return content
