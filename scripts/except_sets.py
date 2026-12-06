"""except 收窄的具名词汇表——收窄从这里的命名集合里选，不许在调用点现编。"""
import subprocess
IO_BENIGN: tuple[type[Exception], ...] = (OSError,)
SHAPE_BENIGN: tuple[type[Exception], ...] = (AttributeError, IndexError, KeyError, TypeError, ValueError)
OPT_IMPORT: tuple[type[Exception], ...] = (ImportError,)
STATE_BENIGN: tuple[type[Exception], ...] = (RuntimeError,) + IO_BENIGN + SHAPE_BENIGN
PROC_BENIGN: tuple[type[Exception], ...] = (subprocess.TimeoutExpired,)
