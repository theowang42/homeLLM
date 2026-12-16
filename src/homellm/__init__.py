"""homeLLM：把一台 Apple Silicon Mac 变成家庭大模型服务器。

config.py   所有路径和网页设置（别处都从这里取）
cli.py      命令行 homellm 的入口
sysinfo.py  这台机器的内存
engine/     推理引擎这一侧：oMLX 客户端、模型文件管理（命令行和网页都用）
web/        网页：后端和前端（只有 homellm serve 用）
"""

__version__ = "0.1.0"
