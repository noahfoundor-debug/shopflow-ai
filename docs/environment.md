# 2026-12-19 本地盘点

用户已确认没有可复用旧版，项目按独立开发推进。下方保留早期排查记录。
C:\Users\Administrator\orca\projects\ShopFlow 初查 Get-ChildItem -Force 为空，git rev-parse --show-toplevel 报非仓库；New-Item 新建 shopflow-ai 后 git init -b main，仅提交 .gitignore，提交身份按命令临时指定。无全局配置变更。
git/python/node --version 分别 2.53.0.windows.2、3.11.0、24.22.0。Get-Command ffmpeg 无返回，imageio_ffmpeg 也未发现，需审批后提供本地 FFmpeg 与 ffprobe 并核对构建许可。nvidia-smi 查询 RTX 2060 6144 MiB 驱动 560.94；Get-PSDrive C 空闲 299050344448 字节，未验证 CUDA 或模型可运行性。
仅列当前用户 Desktop、Documents、orca/projects 和 C:/dev 一级名称匹配 千店千面|shop.?flow|视频广告工作台，仅命中新空父目录；用户 source/repos、dev、projects、code 和 C:/projects 不存在。未扫隐藏、嵌套或其他盘，未执行旧工程。无可证实模块路径或依赖，复用未验证。若提供确切路径，先审来源授权、清单锁文件和媒体读写边界，再在隔离无网环境用虚构素材比对镜头毫秒、槽位映射和导出时长。当前独立实现契约假数据，后补本机合成。
独立审查补充（总工转述）覆盖 C 至 F 常见开发根限深3，实际进入 Desktop、Documents、orca/projects、C盘 dev、D盘 Documents 与 git，仅命中新项目父目录。异名或更深位置待定位。
