# pipeline/config.py
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

import numpy as np

from ..core.types import FormatInfo, MediaType, NormalizedDtype, TimeFolderLevel, HifiLevel

# 完全移除registry导入（延迟到使用时）

@dataclass
class LoadConfig:
    """加载配置"""
    target_format: NormalizedDtype = field(default_factory=lambda: np.float32)
    keep_alpha: bool = True
    max_memory_mb: float = 2048.0
    subdir_keep: bool = False
    video_device: Optional[Union[int, str]] = None
    audio_device: Optional[Union[int, str]] = None  # ✅ 新增
    max_frames_per_file: Optional[int] = None  # ✅ 统一命名
    extra: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.max_memory_mb <= 0:
            raise ValueError("max_memory_mb must be positive")

@dataclass(frozen=True)
class SaveConfig:
    """保存配置（不可变）"""
    format: str = "png"
    media_meta: Optional[FormatInfo] = None  # ✅ 可选，延迟解析
    quality: float = 0.85
    fps: Optional[float] = None
    sample_rate: Optional[int] = None
    keep_alpha: bool = True
    replace_white: bool = False
    max_frames_per_file: Optional[int] = None
    hdr_mapping: Literal["linear", "log", "gamma2.2"] = "linear"
    meta: Optional[Dict[str, Union[str, int, float]]] = None
    filename_prefix: str = "mediaio"
    timefolder: TimeFolderLevel = 0
    suffixes: Optional[List[str]] = None
    suf_size: Optional[Union[int, Tuple[int, int]]] = None  # ✅ 语义明确

    # ✅ 新增关键参数
    hifi_level: Optional[HifiLevel] = None
    bitrate: Optional[int] = None
    visual_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        # ✅ 质量校验（不修改）
        if not (0.0 <= self.quality <= 1.0):
            raise ValueError(f"quality must be in [0.0, 1.0], got {self.quality}")

        # ✅ 延迟解析media_meta（避免初始化时的循环依赖）
        if self.media_meta is None:
            from ..core.registry import parse_format
            object.__setattr__(self, 'media_meta', parse_format(self.format))

        # ✅ fps校验与自动补全
        if self.media_meta.media_type in (MediaType.SEQUENCE, MediaType.VIDEO):
            if self.fps is None:
                object.__setattr__(self, 'fps', 24.0)
            elif not (0 < self.fps <= 300):
                raise ValueError(f"fps must be in (0, 300], got {self.fps}")

        # ✅ suffixes处理
        if self.suffixes is not None and len(self.suffixes) == 0:
            object.__setattr__(self, 'suffixes', None)

        # ✅ suf_size 校验
        if self.suf_size is not None:
            if len(self.suf_size) != 2 or not all(isinstance(x, int) and x > 0 for x in self.suf_size):
                raise ValueError(f"suf_size must be (height, width) with positive ints, got {self.suf_size}")

    def __repr__(self) -> str:
        return (f"SaveConfig(format={self.format!r}, media_type={self.media_meta.media_type}, "
                f"quality={self.quality}, hifi_level={self.hifi_level})")