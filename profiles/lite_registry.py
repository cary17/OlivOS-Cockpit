"""Lite 静态执行表：只读诊断、虚拟终端与显式自更新。"""

from .account_tools import TOOLS as ACCOUNT_TOOLS
from .files import TOOLS as FILE_TOOLS
from .host import TOOLS as HOST_TOOLS
from .raw_tools import TOOLS as RAW_TOOLS
from .read_tools import TOOLS as READ_TOOLS
from .self_update import TOOLS as RELEASE_TOOLS
from .terminal import TOOLS as TERMINAL_TOOLS

MODE = 'lite'
TOOLS = tuple(sorted(
    FILE_TOOLS + HOST_TOOLS + RAW_TOOLS + READ_TOOLS + ACCOUNT_TOOLS + TERMINAL_TOOLS
    + RELEASE_TOOLS,
    key=lambda tool: tool.name,
))
