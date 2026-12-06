"""Lite 静态执行表：只读诊断、虚拟终端、显式自更新与自身优先级。"""

from .account_tools import TOOLS as ACCOUNT_TOOLS
from .config_read import TOOLS as CONFIG_READ_TOOLS
from .event_trace import TOOLS as TEST_RESULT_TOOLS
from .log_tools import TOOLS as LOG_TOOLS
from .plugin_diagnostics import TOOLS as DIAGNOSTIC_TOOLS
from .files import TOOLS as FILE_TOOLS
from .host import TOOLS as HOST_TOOLS
from .plugin_priority import LITE_TOOL as PRIORITY_TOOL
from .raw_tools import TOOLS as RAW_TOOLS
from .read_tools import TOOLS as READ_TOOLS
from .qqguild_read import TOOLS as QQ_READ_TOOLS
from .qqguild_media import TOOLS as QQ_MEDIA_TOOLS
from .schedule_tools import TOOLS as SCHEDULE_TOOLS
from .self_update import TOOLS as RELEASE_TOOLS
from .terminal import TOOLS as TERMINAL_TOOLS

MODE = 'lite'
TOOLS = tuple(sorted(
    FILE_TOOLS + HOST_TOOLS + RAW_TOOLS + READ_TOOLS + ACCOUNT_TOOLS + TERMINAL_TOOLS
    + RELEASE_TOOLS + (PRIORITY_TOOL,)
    + CONFIG_READ_TOOLS + TEST_RESULT_TOOLS + LOG_TOOLS + DIAGNOSTIC_TOOLS + SCHEDULE_TOOLS
    + QQ_READ_TOOLS + QQ_MEDIA_TOOLS,
    key=lambda tool: tool.name,
))
