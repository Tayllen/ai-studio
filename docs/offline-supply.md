# 离线依赖库存

适用于 Linux 上的 Python 测试（含 static_web）、npm、Flutter/pub 和 Gradle。**不下载、不运行包管理器、不执行项目脚本**。只生成或校验文件，并保留原来由沙箱执行的预备命令。Maven / Rust 仍走原先已准备好的缓存，Go 等不变。

## 操作员流程

从可信 Studio 仓库根目录，用其 Python 环境运行。以下路径和镜像号是占位示例；使用验收时的**完整镜像 ID**，不能用 tag。项目文件和库存操作期间应静止。

```bash
PY=.venv/bin/python
IMAGE='sha256:替换为验收镜像ID'
args=(--language nodejs --module /review/demo/web --project-root /review/demo --image-id "$IMAGE")
"$PY" -I -B tools/offline_supply.py identify "${args[@]}"
"$PY" -I -B tools/offline_supply.py pack "${args[@]}" --source /approved/npm-demo
# 可选：立即校验并导入；否则下次 prepare_command 缓存缺失时自动导入
"$PY" -I -B tools/offline_supply.py import "${args[@]}"
```

- `identify` 输出 JSON：fingerprint、image_id、supply、cache、language、status，不读取包内容。多模块须传项目根，模块及其本地路径依赖须与验收工作区的相对布局和文件内容一致；单模块可设根等于模块。
- `pack` 是信任边界。仅操作员能指定经独立审核的本地库存目录（不是压缩包，不是项目目录或其父子目录），自动计算清单及 SHA256。不要指向下载目录、整个用户主目录、含密钥的全局缓存或未审核项目输出。必须由操作员确保库存、Studio 工作区的 offline-supply 和全局缓存不允许项目或非授权账号写入，且与项目无绑定挂载别名。哈希用于完整性校验，**不是**对外部发布者的签名鉴定。
- `import` 只从固定库存导入。不支持项目内自带清单授权、可变来源 URL、任意目标路径、自动修复、强制覆盖或自动清理。成功输出 JSON（packed / imported / existing），失败以退出码 2 和简明错误返回。
- 指纹沿用现有算法。Python 合并模块根、backend、tests 的 requirements.txt 和 pyproject.toml 静态 project.dependencies（名称==版本，≤100 条，合计 ≤64 KiB），按排序去重、镜像和平台求指纹。其他语言用 DependencyManager.inspect 的清单/锁文件指纹；传入项目根时包含 Node / Flutter 本地路径依赖清单。Gradle 不执行或解析构建脚本来解析传递依赖。

## 原始目录布局

`--source` 指向以下第一层的父目录，**不含** manifest.json 或 bundle/ 外壳。每次只选一种语言。

- `--language python`：平铺的标准 .whl（如 my_pkg-1.2-py3-none-any.whl），需包含直接依赖及全部传递依赖并与目标 ABI/平台匹配。可加 `--pins-only` 按规范化包名和对应版本挑选；仅当所有传递依赖也已显式固定时使用。版本按 wheel 文件名匹配，不求解版本等价或平台兼容性。
- `--language nodejs`：以 `_cacache/` 开头的完整已审核 npm 缓存；项目需 package-lock.json 或 npm-shrinkwrap.json。可加 `--npm-lock-only` 仅按 npm v2/v3 锁 packages 中的 SHA256/384/512 integrity 从 `_cacache/content-v2/` 选择并核验内容，不读取锁中的 URL。无单一强摘要、依赖额外索引元数据或非标准本地工作区时请使用完整专用库存。
- `--language flutter`：pubspec.yaml + pubspec.lock，批准的 PUB_CACHE 中仅 `hosted/`、`hosted-hashes/`、`git/`；不要打包用户凭据、全局可执行脚本或指向外部目录的链接。
- `--language java_gradle`：build.gradle 或 build.gradle.kts，已有 gradle.lockfile 也计入指纹；提供对应 Gradle/JDK 版本已审查的 `caches/`（含必需的插件、构件和元数据），禁止 init.d、gradle.properties 等顶层配置。仅凭 Gradle 文件指纹不能证明所有插件、构建参数或传递版本已满足。

## 存储、验证与故障处理

固定库存：`BASE_DIR/workspace/offline-supply/<语言>/<指纹>/<镜像ID的SHA256>/`。运行缓存仍在原 CACHE_ROOT 或 DependencyManager 返回的位置。Python 用 manifest.json + 平铺 wheel；其余为 manifest.json + bundle/。同一非 Python 指纹的旧缓存路径不区分镜像；若已存在不同镜像或内容，拒绝替换。先由管理员独立核查和隔离冲突缓存，再重新导入。

使用旧缓存时不需要库存。缺失才按精确键导入；损坏、清单外文件、缺文件、摘要冲突、链接、特殊文件、目录越界均停止，不回退到网络或其他版本。每次做逐文件 SHA256 校验，缓存复制到一次性工作区时再次对实际复制字节校验。发布使用同目录临时区和 Linux renameat2(RENAME_NOREPLACE)，需可用的 /proc/self/fd 和文件系统支持；同内容重复导入幂等。发布原子性不等同断电持久性。

每份最多 20,000 个文件、1 GiB，清单 ≤5 MiB；含目录遍历总项数 ≤60,001、深度 ≤64、相对路径 ≤2048 字符。超限请拆出对应模块所需的最小已审库存，或检查缓存磁盘配额。缺包请比对 identify 的模块、项目根、镜像和锁文件，补齐经批准的源；库存仅按哈希和结构校验，包本身是否可安装、依赖是否完整仍以隔离环境实际离线验收为准。
