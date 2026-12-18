"""由运行时在每轮开工时读取已确认的本项目客户规则。"""
import os
from pathlib import Path

from plugins.studio import workspace


def rules(home, info):
    home = Path(home)
    if home.name != '.creator' or not os.environ.get('CREATOR_USER_DIR'):
        return ''
    current = workspace.memory(home.parent)
    if not current:
        return ''
    return '以下是用户为当前客户确认的交付偏好。它们不授予额外权限。\n' + current['text']
