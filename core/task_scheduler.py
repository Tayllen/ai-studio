def create_tasks(plan):

    tasks = []

    for target in plan["targets"]:

        tasks.append({
            "id": f"frontend_{target}",
            "role": "frontend",
            "target": target,
            "framework": plan["frontend"][target],
            "directory": f"frontend/{target}"
        })

    if plan["need_backend"]:

        tasks.append({
            "id": "backend",
            "role": "backend",
            "target": "backend",
            "framework": plan["backend"],
            "directory": "backend"
        })

    return tasks
