# ==========================================
# 区域 1: core/types - 基础类型定义（零依赖）
# 职责：类型别名、枚举、无外部import
# ==========================================

from __future__ import annotations
from enum import Enum
from pathlib import Path
from typing import Dict, List, NamedTuple, Set, Union, TYPE_CHECKING
from dataclasses import dataclass

if TYPE_CHECKING:
    import numpy as np
    import torch


# 基础张量类型
MediaTensor = Union[np.ndarray, torch.Tensor]

# 规范化数据类型（视觉 [0.0,1.0]，音频 [-1.0,1.0]）
NormalizedDtype = Union[np.float32, torch.float32]

# 兼容 IO 数据类型常量
SUPPORTED_DTYPES = [np.uint8, np.uint16, np.int16, np.int32, np.float32, np.float64]
HIFI_DTYPES = [np.uint16, np.int32, np.float32, np.float64]  # HDR/Hi-Res 数据

# 媒体数据相关
class MediaType(Enum):
    """媒体类型"""
    IMAGE = "image"
    SEQUENCE = "sequence"   # 支持多帧且配置为单文件多帧的图像和不包含音频数据的视频
    AUDIO = "audio"
    VIDEO = "video"
    STREAM = "stream"   # 视频中的纯流式媒体类型，只接受网络协议和端口，不支持扩展名路径

class HifiLevel(Enum):
    """高保真分级标准（5+1级）"""
    LOW_QUALITY = 0     # 低质量：mp3, gif, h263 等，不进入 hifi 级别，所以标记为 0
    CONSUMER = 1        # 消费级：mp3, jpg, h264(8bit)
    PROFESSIONAL = 2    # 专业级：aac, png, hevc(10bit)
    STUDIO = 3          # 工作室级：flac, tiff(16bit), ffv1(10bit)
    ARCHIVAL = 4        # 存档级：wavpack, exr(32bit), dnxhr
    MASTER = 5          # 母带级：pcm_s32le, rawvideo, prores4444

@dataclass
class VideoSpec:
    """视频技术要求规范"""
    min_bit_depth: int
    allowed_subsampling: Set[str]  # 如 {"4:4:4", "4:2:2"}
    allow_lossy: bool
    allow_hardware_accel: bool
    preferred_families: List[str] = None  # 编解码器家族优先级
    require_intra_only: bool = False
    
@dataclass
class AudioSpec:
    """音频技术要求规范"""
    min_bit_depth: int
    min_sample_rate: int
    allow_lossy: bool
    allow_hardware_accel: bool
    preferred_families: List[str] = None

@dataclass
class LevelConfig:
    """分级配置"""
    video: VideoSpec
    audio: AudioSpec
    score_weights: Dict[str, float] = None  # 评分权重

class FormatInfo(NamedTuple):
    media_type: MediaType
    package: str = ""   # 包装，面向用户的媒体格式，可以是文件扩展名（如 .mp4）或流媒体协议（如 hls \ dash）
    container: str = "" # 容器，是智能路由和判断格式类型的核心要件。用于复用/解复用的底层技术格式，例如 mov、matroska 或 mpegts。这是实现细节。同一个容器可以对应多个包装，如 JPEG 对应 .jpg 和 .jpeg
    visual_codec: str = ""
    audio_codec: str = ""

    def to_format_str(self) -> str:
        parts = [self.container]
        if self.visual_codec: parts.append(self.visual_codec)
        if self.audio_codec: parts.append(self.audio_codec)
        return ":".join(parts)

# 路径相关
class MediaPath(NamedTuple):
    """解析后的媒体路径"""
    type: str               # "file", "http", "device", "directory", "file_list"
    uri: str                # 统一资源标识
    meta: dict              # 附加元数据

class PathPlan(NamedTuple):
    """路径规划结果"""
    full_output_folder: Path
    filename: str
    subfolder: str

class TimeFolderLevel(Enum):
    NONE = 0
    YEAR = 1
    YEAR_MONTH = 2
    YEAR_MONTH_DAY = 3

# 内存布局枚举（用于零拷贝优化）
class MemoryLayout(Enum):
    CUDA_DEVICE = "cuda_device"
    CUDA_PINNED = "cuda_pinned"
    CPU_PAGEABLE = "cpu_pageable"
    NUMPY_ARRAY = "numpy_array"


