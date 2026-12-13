import json
from pathlib import Path

from langgraph.graph import (
    StateGraph,
    MessagesState,
    START
)

from langgraph.prebuilt import (
    ToolNode,
    tools_condition
)

from langchain_core.messages import (
    ToolMessage,
    AIMessage
)

from tools.file_tools import create_file_tools


def run_with_tools(agent, task, project_path):

    root = Path(project_path)
    log_dir = root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    tools = create_file_tools(
        project_path,
        agent.agent_id,
        scope=getattr(agent, 'scope', None)
    )

    model = agent.model.bind_tools(tools)

    def call_model(state: MessagesState):

        response = model.invoke(state["messages"])

        print(
            f"[{agent.name}] 收到模型响应",
            flush=True
        )

        with (log_dir / f"{agent.agent_id}_response.md").open(
            "a", encoding="utf-8"
        ) as f:
            f.write(str(response.content) + "\n\n")

        for call in response.tool_calls:

            args = call.get("args", {})

            target = (
                args.get("filename")
                or args.get("dirname")
                or args.get("keyword")
                or ""
            )

            print(
                f"[{agent.name}] 调用工具: "
                f"{call['name']} {target}",
                flush=True
            )

        return {"messages": [response]}

    tool_node = ToolNode(
        tools,
        handle_tool_errors=True
    )

    def execute_tools(state: MessagesState):

        output = tool_node.invoke(state)

        for message in output["messages"]:

            content = str(message.content)

            print(
                f"[{agent.name}] 工具结果: {content[:200]}",
                flush=True
            )

            record = {
                "tool": message.name,
                "result": content
            }

            with (log_dir / f"{agent.agent_id}_tools.jsonl").open(
                "a", encoding="utf-8"
            ) as f:
                f.write(
                    json.dumps(record, ensure_ascii=False)
                    + "\n"
                )

        return output

    builder = StateGraph(MessagesState)

    builder.add_node("model", call_model)
    builder.add_node("tools", execute_tools)

    builder.add_edge(START, "model")

    builder.add_conditional_edges(
        "model",
        tools_condition
    )

    builder.add_edge("tools", "model")

    graph = builder.compile()

    system_prompt = agent.prompt + """

你具备实际文件操作能力。

工作规则：
1. 读取必要的项目资料。
2. 使用write_file创建实际文件。
3. 只能修改自己负责的目录。
4. 尽量减少重复工具调用。
5. 不要反复读取相同文件。
6. 完成后输出简短的交付报告。
7. 禁止虚构测试结果。
8. 不允许写入密钥。
"""

    result = graph.invoke(
        {
            "messages": [
                ("system", system_prompt),
                ("human", task)
            ]
        },
        config={"recursion_limit": 100}
    )

    successful_writes = []

    for message in result["messages"]:

        if isinstance(message, ToolMessage):

            content = str(message.content)

            if content.startswith((
                "文件已保存:",
                "文件已修改:"
            )):
                successful_writes.append(content)

    report = str(
        result["messages"][-1].content
    ).strip()

    if not successful_writes:

        fallback_files = {
            "manager": "docs/plan_fallback.md",
            "designer": "design/ui_design_fallback.md"
        }

        if agent.agent_id in fallback_files and report:

            target = root / fallback_files[agent.agent_id]

            target.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            target.write_text(
                report,
                encoding="utf-8"
            )

            print(
                f"[{agent.name}] 已自动保存文本方案，待审核",
                flush=True
            )

            return report

        raise RuntimeError(
            f"{agent.name} 未成功写入文件，"
            "请查看logs目录中的执行记录"
        )

    return (
        report
        + "\n\n实际文件操作记录：\n"
        + "\n".join(successful_writes)
    )
