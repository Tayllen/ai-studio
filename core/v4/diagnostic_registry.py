ERROR_POLICIES = {
    "syntax_error": {
        "category": "code",
        "repairable": True,
        "action": "repair_code",
        "description": "代码语法错误",
    },

    "compile_error": {
        "category": "code",
        "repairable": True,
        "action": "repair_code",
        "description": "编译错误",
    },

    "undefined_symbol": {
        "category": "code",
        "repairable": True,
        "action": "repair_code",
        "description": "未定义变量、函数或类型",
    },

    "dependency_error": {
        "category": "dependency",
        "repairable": False,
        "action": "resolve_dependencies",
        "description": "依赖缺失或无法解析",
    },

    "version_error": {
        "category": "environment",
        "repairable": False,
        "action": "check_versions",
        "description": "语言或依赖版本不兼容",
    },

    "test_failure": {
        "category": "code",
        "repairable": True,
        "action": "repair_code",
        "description": "自动化测试失败",
    },

    "network_error": {
        "category": "network",
        "repairable": False,
        "action": "check_network",
        "description": "网络连接异常",
    },

    "rate_limit": {
        "category": "provider",
        "repairable": False,
        "action": "check_provider",
        "description": "模型服务限流",
    },

    "authentication_error": {
        "category": "provider",
        "repairable": False,
        "action": "check_authentication",
        "description": "账户认证异常",
    },

    "memory_error": {
        "category": "resource",
        "repairable": False,
        "action": "check_memory",
        "description": "内存不足",
    },

    "disk_error": {
        "category": "resource",
        "repairable": False,
        "action": "check_storage",
        "description": "磁盘空间不足",
    },

    "timeout": {
        "category": "resource",
        "repairable": False,
        "action": "review_timeout",
        "description": "任务执行超时",
    },

    "docker_error": {
        "category": "infrastructure",
        "repairable": False,
        "action": "check_docker",
        "description": "Docker运行环境异常",
    },

    "permission_error": {
        "category": "security",
        "repairable": False,
        "action": "manual_review",
        "description": "权限或安全策略限制",
    },

    "unsupported": {
        "category": "environment",
        "repairable": False,
        "action": "configure_environment",
        "description": "尚未支持的构建环境",
    },

    "unknown": {
        "category": "unknown",
        "repairable": False,
        "action": "manual_review",
        "description": "未知错误",
    },
}


def get_error_policy(error_type):

    return dict(
        ERROR_POLICIES.get(
            error_type,
            ERROR_POLICIES["unknown"],
        )
    )
