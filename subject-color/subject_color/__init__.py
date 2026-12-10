"""照片主体色 / 整图主色调分析。

对外稳定入口：
    from subject_color import analyze, analyze_file
    result = analyze_file("photo.jpg", config_path="config/default.yaml")
"""

from .config import Config, load_config
from .pipeline import analyze_file, analyze_image

__all__ = ["Config", "load_config", "analyze_file", "analyze_image", "__version__"]
__version__ = "1.0.0"
