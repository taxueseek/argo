"""except 收窄的具名词汇表——收窄从这里的命名集合里选，不许在调用点现编。"""
IO_BENIGN: tuple[type[Exception], ...] = (OSError,)
SHAPE_BENIGN: tuple[type[Exception], ...] = (AttributeError, IndexError, KeyError, TypeError, ValueError)
OPT_IMPORT: tuple[type[Exception], ...] = (ImportError,)
STATE_BENIGN: tuple[type[Exception], ...] = (RuntimeError,) + IO_BENIGN + SHAPE_BENIGN


def __getattr__(name: str) -> tuple[type[Exception], ...]:
    """PROC_BENIGN 仅在子进程通道使用，避免所有 CLI 启动时导入 subprocess。"""
    if name == "PROC_BENIGN":
        import subprocess
        value = (subprocess.TimeoutExpired,)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
