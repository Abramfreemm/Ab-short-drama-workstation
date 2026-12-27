# 贡献指南

先查看[路线图](docs/ROADMAP.md)和[架构决策](docs/WORKSTATION.md)。错误报告请写清环境、最小复现、期望与实际行为。安全问题请走[私密渠道](SECURITY.md)，不要公开真实剧本、素材、日志或授权信息。

## 本地环境

使用 Python 3.11+ 创建虚拟环境，并按照[快速开始](README.md#快速开始)激活。然后在仓库根目录安装开发依赖：

```bash
python -m pip install -e ".[dev]"
python -m pytest tests/test_cli.py
```

## 改动原则

- 一个 PR 解决一个问题。优先复用现有函数和契约；不要为尚无调用者的服务建空框架或新增运行依赖。
- 纯领域层不读取本机路径、时间、凭据或网络。相同输入必须可以复算。原文、规则建议、人工决定分开保存。
- 先为缺陷增加回归样本，再做最小修复。测试应在全新克隆中可运行，不能读取开发者的输出目录。样本必须可公开且已脱敏。
- JSON 契约发生变化时，说明兼容性，按需升级 `schema_version`，更新 [契约](docs/CONTRACTS.md) 和 [迁移说明](docs/MIGRATION.md)。用 `python -m jiang_theatre schemas --out schemas` 生成 Schema，不手改生成文件。
- AI 输出不能绕过校验。涉及文件写入、传输、费用或权限变化的 PR 必须说明失败和恢复路径。

## 提交前

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m pytest --cov=jiang_theatre --cov-report=term-missing
python -m bandit -q -c pyproject.toml -r src
python -m pip check
python -m build
python tools/check_dist.py
git diff --check
```

`python -m pip_audit` 需要访问漏洞数据库。离线跳过时请在 PR 里注明，不能把未执行的检查记作通过。测试包含公开 Schema 逐项比对；构建产物需从解压后的源码再次验证。

外部贡献者请 fork、创建主题分支并提交 PR。推荐使用 `feat:`、`fix:`、`test:`、`docs:`、`refactor:` 或 `chore:` 等提交前缀。审查暂存文件和差异后再推送，禁止用强推覆盖共享历史。版本发布由维护者按[发行规范](docs/RELEASING.md)执行。
