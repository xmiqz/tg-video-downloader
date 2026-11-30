"""Shared download failure contracts, independent of the engine."""


class DeterministicDownloadError(Exception):
    """永久无效下载错误（消息已删除/无文档/评论组不可用）：
    重试无意义，download_one 收到即零 sleep 快失败（§2 契约）。"""
