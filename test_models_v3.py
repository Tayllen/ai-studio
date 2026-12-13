from providers.model_router import ModelRouter

router = ModelRouter()

results = {}

for role in ["manager", "tester"]:

    print(f"\n===== 测试 {role} =====", flush=True)

    try:
        result = router.invoke(
            role,
            "不要读取文件，不要执行命令，"
            "只回复：AI Studio V3 模型连接成功"
        )

        print(result)

        results[role] = (
            "连接成功" in result
        )

    except Exception as e:
        print(type(e).__name__, str(e))
        results[role] = False

print("\n===== 测试结果 =====")

for role, success in results.items():
    print(role, "通过" if success else "失败")

if not all(results.values()):
    raise SystemExit(1)

print("V3 双模型引擎测试通过")
