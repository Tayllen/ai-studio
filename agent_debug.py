from agents.manager import ManagerAgent
from agents.designer import DesignerAgent
from agents.frontend import FrontendAgent
from agents.backend import BackendAgent
from agents.tester import TesterAgent


def main():

    agents = {
        "1": ManagerAgent(),
        "2": DesignerAgent(),
        "3": FrontendAgent(),
        "4": BackendAgent(),
        "5": TesterAgent()
    }

    while True:

        print("\n========== AI Studio ==========")
        print("1. 项目经理")
        print("2. UI/UX设计师")
        print("3. 前端工程师")
        print("4. 后端工程师")
        print("5. 测试工程师")
        print("0. 退出系统")

        choice = input("请选择Agent：").strip()

        if choice == "0":
            break

        if choice not in agents:
            print("无效选项")
            continue

        task = input("请输入任务：").strip()

        if not task:
            continue

        try:
            result = agents[choice].run(task)
            print("\n========== 执行结果 ==========")
            print(result)

        except Exception as e:
            print(f"执行失败：{e}")


if __name__ == "__main__":
    main()
