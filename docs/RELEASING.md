# 阶段交付与 GitHub 发行

## 每完成一个阶段

本项目维护者采用“完成一段、验证一段、推送一段”的节奏。不以关机脚本、文件监视器或自动钩子替代审查。外部贡献者请使用自己的分支和 PR。

1. 核对 `git status -sb`、`git remote -v` 和 `git fetch origin`。共享分支已有其他提交时先检查差异，不能强推。受保护分支通过 PR 合并。
2. 按[贡献指南](../CONTRIBUTING.md)验证代码、示例和迁移路径。更新相应文档与[更新记录](../CHANGELOG.md)，不把未开发的规划写成可用功能。
3. 只暂存本阶段文件，运行 `git diff --cached --check`、`git diff --cached --stat` 并审查完整差异。真实项目库、媒体、日志、私钥、历史包和本机缓存不入库。
4. 提交并推送授权分支。示例：`git push -u origin main`。用 `git rev-parse HEAD` 与 `git ls-remote origin refs/heads/main` 核对 SHA，查看[工作流记录](https://github.com/Abramfreemm/Ab-short-drama-workstation/actions)。本地提交、远端推送、CI 通过和版本发布是四种不同状态。
5. 网络或权限失败时保留本地提交，先读远端再决定是否重试；不要在日志、Git URL 或问题报告中写入访问令牌。

## 仅对正式发行版本

版本提交通过验收后再创建标签，不对每次提交自动打标签。确认项目元数据、包内版本、更新日志和目标提交一致，使用干净环境生成源码包及 Wheel，检查许可证和内容清单。

```bash
python -m build
python tools/check_dist.py
python -m pip install --force-reinstall --no-deps dist/jiang_theatre-0.12.0-py3-none-any.whl
python -m pip check
jiang --help
```

上例使用已安装运行依赖的临时环境，文件名随版本变化。先确认安装位置不是开发副本，核对关键样本，再由维护者从已经推送的提交创建带注释的版本标签。例如首版：

```bash
git tag -a v0.5.1 -m "First public Python baseline"
git push origin refs/tags/v0.5.1
```

本仓库的版本标签会触发 CI。检查通过后，发布任务使用该次构建的 Wheel、源码包与 `SHA256SUMS` 创建 [GitHub Release](https://github.com/Abramfreemm/Ab-short-drama-workstation/releases)。普通分支和 PR 无发布写权限。CI 构建的归档与本地构建不一定逐字节相同，下载时以同一发行页的校验表为准。不会上传 PyPI 或部署旧站。

若 Actions 不可用，维护者可在核对相同版本、提交、测试和包清单后，手动把已验证的三个文件附到同一标签的 Release。发布中断或结果不明时先查现有 Release 与附件，不覆盖已发布的版本。若已发布内容需要修正，使用新补丁版本。

## 下载后核验

将两个安装文件及 `SHA256SUMS` 放在同一目录。Linux 使用 `sha256sum -c SHA256SUMS`；macOS 使用 `shasum -a 256 -c SHA256SUMS`；Windows PowerShell 使用 `Get-FileHash -Algorithm SHA256 .\*.whl, .\*.tar.gz` 对照校验表。校验值用于检测文件差异，不代替发布者身份验证。
