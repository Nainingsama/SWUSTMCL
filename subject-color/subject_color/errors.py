"""领域异常。CLI 会把它们转成结构化错误，而不是抛原始 traceback。"""


class SubjectColorError(Exception):
    """所有可预期错误的基类。"""


class ConfigError(SubjectColorError):
    """配置文件缺失、格式错误或取值越界。"""


class ImageLoadError(SubjectColorError):
    """图片无法读取、尺寸非法或完全透明。"""


class EmptyMaskError(SubjectColorError):
    """分割 / 过滤后没有可用像素。"""


class ProcessingError(SubjectColorError):
    """流程内部无法继续的错误。"""
