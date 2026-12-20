# ShopFlow 私有同步

在仓库根目录使用 Python 3.11、Git 和已登录 github.com 的 gh。将参数替换为总工独立提供的完整验收 SHA。

    python -B tools/private_sync/sync.py <验收SHA> --apply

去掉 --apply 仅预检。离线测试运行 python -B tools/private_sync/test_sync.py。

脚本核对 main、私有仓库身份和写权限、origin 双向地址及远端祖先关系，检查待推提交消息和每个提交的完整树。首次可新增 origin。仅将核准对象非强制推到 main，复读远端 SHA 和私有状态并设置跟踪。可另用 git ls-remote origin refs/heads/main、git rev-parse refs/heads/main 和 git rev-parse 'main@{u}' 对照三处 SHA，用 gh repo view noahfoundor-debug/shopflow-ai --json isPrivate 核对私有状态。

非零退出时先复核远端，推送可能已成功。禁止强推。扫描是启发式检查，仍需人工审查。仅放行已审查的项目 CSV 版本，变更需复审并更新对象清单。

## 已初始化私库的 REST 增量同步

总工验收后将下列占位符替换为独立核准的 40 位提交 SHA。仅预检时去掉 --apply。

    python -B tools/private_sync/sync.py <验收SHA> --rest --apply

仅支持已配置 origin 和 main 上游的指定私库，依赖 gh 登录和官方 API。远端 main 必须存在且是本地 main 的祖先或相同提交。仅读取已提交历史，按依赖顺序上传增量对象，逐一匹配 SHA，保留父序、时区和消息换行。拒绝签名、扩展头和无法原样重建的提交。仅用 force=false 更新 main，回读确认后校准本地 origin/main。空增量不写远端。

请串行操作。REST 复查与更新之间没有原子锁，期间不要变更权限或分支。失败返回非零，可能留下未引用对象，或远端已更新但本地跟踪尚未更新。先复核 gh api repos/noahfoundor-debug/shopflow-ai/git/ref/heads/main --jq .object.sha 和私有状态，重新预检后再执行。不会自动回滚。

全部离线测试运行 python -B -m unittest discover -s tools/private_sync。

## 阶段二复审

从本地对象库只读扫描以下提交及全部父提交。

    python -B -c "import tools.private_sync.sync as s; s.audit('ea0c443b34c12c38e11d8ea27a7e5f2f283e166d')"

IMAGES 逐路径和对象 ID 记录 19 版测试图，来自 36a4222 和 f3b728b 的 11 张合成色块及 8 张本地测试界面截图。其余二进制默认拒绝。

LEDGERS 限定 10 版项目台账和示例。TOKEN_FIXTURES 限定 21 版源码或契约中的令牌误报，其中 ea0c443 新增 5 版变量引用、模拟响应和无效认证测试值。变更需逐版复审。JSON 递归检查店名、商家名称、门店名称、地址、电话等字段的实际值。
