"""推理引擎这一侧：和 oMLX 通信、管理硬盘上的模型、读 oMLX 的日志。命令行和网页都用。

omlx.py    oMLX 客户端（状态、模型列表、加载卸载、重启、聊天）
models.py  模型文件：下载、软链 LM Studio、删除、让 oMLX 重扫、HuggingFace 搜索
calls.py   最近调用记录（解析 oMLX 的 server.log）
"""
