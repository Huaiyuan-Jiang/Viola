"""后期工具包：做后期时每次都一样、又容易出错的那部分。具体这一处怎么改由你自己写。说明在上一层的 说明.md。

    import postkit
    job = postkit.Job(__file__)       # 读这件活的 活.json
    job.each(fix)                     # 逐帧改像素；或 job.filter(vf='eq=saturation=1.2') 用 ffmpeg 滤镜
"""
from .frame import Frame
from .job import Job, image
from .media import PostError

__all__ = ['Job', 'Frame', 'image', 'PostError']
