import json
from pathlib import Path
from core.llm import get_model

ROOT = Path(__file__).resolve().parent.parent


class BaseAgent:

    def __init__(self, agent_id):
        self.agent_id = agent_id

        config_path = ROOT / "config/agents.json"

        configs = json.loads(
            config_path.read_text(encoding="utf-8")
        )

        self.config = configs[agent_id]
        self.name = self.config["name"]

        prompt_path = ROOT / self.config["prompt"]

        self.prompt = prompt_path.read_text(
            encoding="utf-8"
        )

        self.model = get_model(
            model_name=self.config["model"],
            temperature=self.config["temperature"]
        )

    def run(self, task):
        print(f"\n[{self.name}] 开始执行任务...")

        response = self.model.invoke([
            ("system", self.prompt),
            ("human", task)
        ])

        print(f"[{self.name}] 任务执行完成")

        return response.content
