# ==========================================
# 区域 1: utils/config - IO 参数配置管理
# 职责：LoadConfig/SaveConfig
# ==========================================

from dataclasses import dataclass
from typing import Optional, Union, Tuple, Dict, List, Literal
from pathlib import Path

import numpy as np

# 内部依赖（仅依赖types和registry）
from .core import (
    MediaType, FormatInfo, NormalizedDtype,
    parse_format
)
# from ..core.types import MediaType, FormatInfo, NormalizedDtype 拆分后路径
# from ..core.registry import parse_format 拆分后路径

# 禁止循环导入：
# - 不导入normalize（配置类不应依赖数据转换）
# - 不导入path（配置类在更高层被使用）

@dataclass
class LoadConfig:
    """加载配置（可扩展）"""
    target_format: NormalizedDtype = np.float32
    keep_alpha: bool = True
    max_memory_mb: float = 1024.0
    subdir_keep: bool = False
    video_device: Optional[Union[int, str]] = None
    max_frames_per_sequence: Optional[int] = None

    def __post_init__(self):
        """参数校验"""
        if self.max_memory_mb <= 0:
            raise ValueError("max_memory_mb must be positive")

@dataclass(frozen=True)  # ✅ 冻结实例
class SaveConfig:
    """保存配置（支持增量更新）"""
    format: str = "png"
    quality: float = 0.85
    fps: Optional[float] = None
    sample_rate: Optional[int] = None
    need_hdr: bool = True
    keep_alpha: bool = True
    replace_white: bool = False
    max_frames_per_file: Optional[int] = None
    hdr_mapping: Literal["linear", "log", "gamma2.2"] = "linear"
    meta: Optional[Dict[str, Union[str, int, float]]] = None
    filename_prefix: str = "mediaio"
    timefolder: Literal[0, 1, 2, 3] = 0
    suffixes: Optional[List[str]] = None
    size: Optional[Union[int, Tuple[int, int]]] = None
    
    def __post_init__(self):
        """严格参数校验（兼容 frozen=True）"""
        # 质量校验
        quality_rounded = round(float(self.quality), 2)
        if not (0.0 <= quality_rounded <= 1.0):
            raise ValueError(f"quality must be in [0.0, 1.0], got {self.quality}")
        object.__setattr__(self, 'quality', quality_rounded)

        # 格式解析
        try:
            media_meta = parse_format(self.format)
            object.__setattr__(self, '_media_meta', media_meta)
        except ValueError as e:
            raise ValueError(f"Invalid format '{self.format}': {e}")

        # 自动补全 fps
        if media_meta.media_type in (MediaType.SEQUENCE, MediaType.VIDEO):
            if self.fps is None or self.fps <= 0:
                object.__setattr__(self, 'fps', 24.0)
            elif not (0 < self.fps <= 300):
                raise ValueError(f"fps must be in (0, 300], got {self.fps}")

        # suffixes 处理
        if self.suffixes is not None and len(self.suffixes) == 0:
            object.__setattr__(self, 'suffixes', None)

        # size 处理
        if self.size is not None:
            if isinstance(self.size, (int, float)):
                if self.size == 0:
                    object.__setattr__(self, 'size', None)
            elif isinstance(self.size, (tuple, list)):
                if len(self.size) != 2 or 0 in self.size:
                    object.__setattr__(self, 'size', None)
            else:
                raise TypeError(f"size must be int or tuple, got {type(self.size)}")

    @property
    def media_meta(self) -> FormatInfo:
        """获取解析后的格式信息"""
        return getattr(self, '_media_meta')

# ==========================================
# 区域 2: utils/hifi - Hifi系统与品质配置
# 依赖: typing, dataclasses, enum, numpy
# ==========================================

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional, Union, Tuple, Dict, List, Literal, Any
from pathlib import Path
import os
import warnings
import re
import time

import numpy as np

from .core import (
    MediaType, HifiLevel
)
# from ..core.types import MediaType, HifiLevel 拆分后路径

# Hifi级别综合配置表
_HIFI_CONFIG: Dict[HifiLevel, Dict[str, Any]] = {
    HifiLevel.CONSUMER: {
        "name": "消费级",
        "description": "适合网页、移动设备和一般消费使用",
        "dtype": ["uint8"],
        "pix_fmt": ["yuv420p", "nv12", "bgr24", "rgb24"],
        "min_vbr_mbps": {"1080p": 2, "2k": 5, "4k": 10, "8k": 20},
        "sample_fmt": ["s16", "s16p", "fltp"],
        "min_rate": 22050,
        "color_space": "bt709",
        "transfer_function": "gamma_2.2",
        "dynamic_range": "SDR"
    },
    HifiLevel.PROFESSIONAL: {
        "name": "专业级",
        "description": "专业制作、印刷和高质量流媒体",
        "dtype": ["uint8", "uint16"],
        "pix_fmt": ["yuv422p", "yuv444p", "yuv420p10le", "yuv422p10le", "gbrp", "gbrp10le"],
        "min_vbr_mbps": {"1080p": 5, "2k": 12, "4k": 25, "8k": 50},
        "sample_fmt": ["s16p", "s32p", "fltp"],
        "min_rate": 44100,
        "color_space": "bt709",
        "transfer_function": "gamma_2.4",
        "dynamic_range": "SDR"
    },
    HifiLevel.STUDIO: {
        "name": "工作室级",
        "description": "录音棚、专业摄影和广播级制作",
        "dtype": ["uint16", "float32"],
        "pix_fmt": ["yuv422p10le", "yuv444p10le", "yuv420p12le", "yuv422p12le", "gbrp10le", "gbrp12le", "gbrp16le"],
        "min_vbr_mbps": {"1080p": 15, "2k": 30, "4k": 60, "8k": 120},
        "sample_fmt": ["s32p", "fltp"],
        "min_rate": 48000,
        "color_space": "bt2020",
        "transfer_function": "pq",
        "dynamic_range": "HDR10"
    },
    HifiLevel.ARCHIVAL: {
        "name": "存档级",
        "description": "长期存档、博物馆数字化和专业归档",
        "dtype": ["uint16", "float32"],
        "pix_fmt": ["yuv444p10le", "yuv444p12le", "gbrp12le", "gbrp16le", "gbrap12le", "gbrap16le"],
        "min_vbr_mbps": {"1080p": 30, "2k": 60, "4k": 120, "8k": 240},
        "sample_fmt": ["fltp", "dblp"],
        "min_rate": 96000,
        "color_space": "bt2020",
        "transfer_function": "hlg",
        "dynamic_range": "HDR10/HLG"
    },
    HifiLevel.MASTER: {
        "name": "母带级",
        "description": "电影母带、科学研究和高保真母版",
        "dtype": ["float32"],
        "pix_fmt": ["gbrp12le", "gbrp16le", "gbrap12le", "gbrap16le", "rgb48le", "rgba64le"],
        "min_vbr_mbps": {"1080p": 50, "2k": 100, "4k": 200, "8k": 400},
        "sample_fmt": ["fltp", "dblp"],
        "min_rate": 192000,
        "color_space": "linear",
        "transfer_function": "linear",
        "dynamic_range": "HDR10+/Dolby Vision"
    }
}

# 品质配置系统
@dataclass(frozen=True)
class QualityConfig:
    avif: Dict[str, Tuple[int, int]] = field(default_factory=lambda: {"quality": (0, 100)})
    # gif 按颜色量化数量作为品质参数，imageio 已经接受 colors 作为关键字参数在支持调色板的图像写入前进行量化
    gif: Dict[str, Tuple[int, int]] = field(default_factory=lambda: {"colors": (2, 256)})
    jpeg: Dict[str, Tuple[int, int]] = field(default_factory=lambda: {"quality": (0, 95)})
    # png 的最高品质为压缩等级 0，所以需要以 10为最佳，业务自行处理为 0
    png: Dict[str, Tuple[int, int]] = field(default_factory=lambda: {"compress_level": (1, 10)})
    tiff: Dict[str, Tuple[int, int]] = field(default_factory=lambda: {"quality": (0, 100)})
    webp: Dict[str, Tuple[int, int]] = field(default_factory=lambda: {"quality": (0, 100)})
    crf: Dict[str, Tuple[int, int]] = field(default_factory=lambda: {
        "av1": (25, 45), "ffv1": (0, 0), "cfhd": (0, 0), "rawvideo": (0, 0),
        "vp9": (25, 40), "h264": (18, 28), "hevc": (20, 30), "mpeg4": (2, 31)
    })

_QUALITY_CONFIG = QualityConfig()

# ==========================================
# 编解码器Hifi级别自动匹配系统
# ==========================================

def get_recommended_bitrate(
    hifi_level: HifiLevel,
    width: int,
    height: int,
    frame_rate: float = 30.0,
    has_alpha: bool = False
) -> float:
    """
    根据Hifi级别获取推荐比特率(Mbps)
    
    Args:
        hifi_level: Hifi级别
        width: 宽度（像素）
        height: 高度（像素）
        frame_rate: 帧率
        has_alpha: 是否有alpha通道
    
    Returns:
        推荐比特率 (Mbps)
    """
    config = _HIFI_CONFIG[hifi_level]
    resolution = get_resolution_category(width, height)
    
    base_bitrate = config["min_vbr_mbps"].get(resolution, config["min_vbr_mbps"]["1080p"])
    
    # 根据帧率调整
    if frame_rate > 60:
        base_bitrate *= 2.0
    elif frame_rate > 30:
        base_bitrate *= 1.5
    
    # 根据alpha通道调整
    if has_alpha:
        base_bitrate *= 1.25
    
    return base_bitrate

def get_resolution_category(width: int, height: int) -> str:
    """
    把分辨率匹配到 Hifi 配置的分类
    
    Args:
        width: 宽度（像素）
        height: 高度（像素）
    
    Returns:
        分辨率分类："1080p", "2k", "4k", "8k"
    """
    total_pixels = width * height
    
    if total_pixels <= 1920 * 1080:  # 1080p及以下
        return "1080p"
    elif total_pixels <= 2560 * 1440:  # 2K (1440p)
        return "2k"
    elif total_pixels <= 3840 * 2160:  # 4K (2160p)
        return "4k"
    else:  # 8K及以上
        return "8k"

def match_hifi_levels_for_codec(
    codec_name: str,
    codec_type: Optional[str] = None,
    **kwargs
) -> List[HifiLevel]:
    """
    自动匹配编解码器支持的Hifi级别
    
    Args:
        codec_name: 编解码器名称
        codec_type: 编解码器类型 (visual/audio/combo)，如未提供则从注册表获取
        **kwargs: 额外参数
    
    Returns:
        支持的Hifi级别列表（从高到低排序）
    """
    from .registry import _REGISTERED_CODECS
    
    codec_info = _REGISTERED_CODECS.get(codec_name)
    if not codec_info:
        return []
    
    # 确定编解码器类型
    if codec_type is None:
        codec_type = codec_info.get("type", "visual")
    
    supported_levels = set()
    
    # 根据编解码器类型进行匹配
    if codec_type == "visual":
        # 视觉编解码器：检查pix_fmt（视频）或dtype（图像）
        pix_fmts = codec_info.get("pix_fmt", [])
        dtypes = codec_info.get("dtype", [])
        
        for level in HifiLevel:
            config = _HIFI_CONFIG[level]
            
            # 检查pix_fmt匹配（视频）
            if pix_fmts:
                level_pix_fmts = config.get("pix_fmt", [])
                if any(pf in level_pix_fmts for pf in pix_fmts):
                    supported_levels.add(level)
            
            # 检查dtype匹配（图像）
            elif dtypes:
                level_dtypes = config.get("dtype", [])
                if any(dt in level_dtypes for dt in dtypes):
                    supported_levels.add(level)
    
    elif codec_type == "audio":
        # 音频编解码器：检查sample_fmt和sample_rate
        sample_fmts = codec_info.get("sample_fmt", [])
        sample_rates = codec_info.get("sample_rate", [])
        
        for level in HifiLevel:
            config = _HIFI_CONFIG[level]
            level_sample_fmts = config.get("sample_fmt", [])
            min_rate = config.get("min_rate", 0)
            
            # 检查sample_fmt匹配
            if not any(sf in level_sample_fmts for sf in sample_fmts):
                continue
            
            # 检查采样率匹配
            if sample_rates:
                # 只要有一个支持的采样率 >= 级别要求的最小采样率
                if any(sr >= min_rate for sr in sample_rates):
                    supported_levels.add(level)
            else:
                # 如果没有指定采样率，假设支持所有采样率
                supported_levels.add(level)
    
    elif codec_type == "combo":
        # 组合编解码器：分别检查视频和音频部分
        visual_codec, audio_codec = codec_info.get("parsed", (None, None))
        
        visual_levels = set()
        audio_levels = set()
        
        # 匹配视频编解码器
        if visual_codec:
            visual_levels = set(match_hifi_levels_for_codec(visual_codec, "visual"))
        
        # 匹配音频编解码器
        if audio_codec:
            audio_levels = set(match_hifi_levels_for_codec(audio_codec, "audio"))
        
        # 取交集（两者都支持的级别）
        if visual_levels and audio_levels:
            supported_levels = visual_levels.intersection(audio_levels)
        elif visual_levels:
            supported_levels = visual_levels  # 只有视频
        elif audio_levels:
            supported_levels = audio_levels   # 只有音频
    
    # 排序：从高到低
    sorted_levels = sorted(
        list(supported_levels),
        key=lambda x: x.value,
        reverse=True
    )
    
    return sorted_levels

# ==========================================
# 写入时格式过滤和选择系统
# ==========================================

def filter_formats_for_hifi(
    codec_name: str,
    target_level: HifiLevel,
    media_type: MediaType,
    **constraints
) -> Dict[str, List[str]]:
    """
    根据目标Hifi级别过滤编解码器支持的格式
    
    Args:
        codec_name: 编解码器名称
        target_level: 目标Hifi级别
        media_type: 媒体类型
        constraints: 额外约束条件
            - has_alpha: bool (是否需要有alpha通道)
            - is_rgb: bool (是否为RGB色彩)
            - resolution: str (分辨率，如"1080p")
    
    Returns:
        过滤后的格式字典，包含：
        - "dtypes": 适合的dtype列表
        - "pix_fmts": 适合的像素格式列表
        - "sample_fmts": 适合的采样格式列表
        - "sample_rates": 适合的采样率列表
    """
    from .registry import _REGISTERED_CODECS
    
    codec_info = _REGISTERED_CODECS.get(codec_name)
    if not codec_info:
        return {}
    
    config = _HIFI_CONFIG[target_level]
    result = {}
    
    # 根据媒体类型过滤
    if media_type in [MediaType.IMAGE, MediaType.SEQUENCE]:
        # 图像：过滤dtype
        codec_dtypes = set(codec_info.get("dtype", []))
        level_dtypes = set(config.get("dtype", []))
        
        compatible_dtypes = list(codec_dtypes.intersection(level_dtypes))
        
        # 按质量排序：float32 > uint16 > uint8
        dtype_priority = ["float32", "uint16", "uint8", "float16"]
        compatible_dtypes.sort(key=lambda x: dtype_priority.index(x) if x in dtype_priority else len(dtype_priority))
        
        result["dtypes"] = compatible_dtypes
        
        # Alpha通道处理
        if constraints.get("has_alpha", False):
            alpha_supported = codec_info.get("alpha", False)
            if not alpha_supported:
                result["dtypes"] = []  # 清空，表示不兼容
    
    elif media_type == MediaType.VIDEO:
        # 视频：过滤像素格式
        codec_pix_fmts = set(codec_info.get("pix_fmt", []))
        level_pix_fmts = set(config.get("pix_fmt", []))
        
        compatible_pix_fmts = list(codec_pix_fmts.intersection(level_pix_fmts))
        
        # 按质量排序
        compatible_pix_fmts.sort(key=lambda x: _pix_fmt_quality_score(x))
        
        # Alpha通道处理
        if constraints.get("has_alpha", False):
            compatible_pix_fmts = [pf for pf in compatible_pix_fmts if _supports_alpha(pf)]
        
        # RGB/YUV处理
        is_rgb = constraints.get("is_rgb", True)
        if is_rgb:
            compatible_pix_fmts = [pf for pf in compatible_pix_fmts if _is_rgb_format(pf)]
        else:
            compatible_pix_fmts = [pf for pf in compatible_pix_fmts if not _is_rgb_format(pf)]
        
        result["pix_fmts"] = compatible_pix_fmts
        
        # 获取推荐比特率
        resolution = constraints.get("resolution", "1080p")
        min_bitrate = config["min_vbr_mbps"].get(resolution, config["min_vbr_mbps"]["1080p"])
        result["min_bitrate_mbps"] = min_bitrate
        
        # 色彩空间和传递函数
        result["color_space"] = config["color_space"]
        result["transfer_function"] = config["transfer_function"]
    
    elif media_type == MediaType.AUDIO:
        # 音频：过滤采样格式和采样率
        codec_sample_fmts = set(codec_info.get("sample_fmt", []))
        level_sample_fmts = set(config.get("sample_fmt", []))
        
        compatible_sample_fmts = list(codec_sample_fmts.intersection(level_sample_fmts))
        
        # 按质量排序
        sample_fmt_priority = ["dblp", "fltp", "s32p", "s16p", "s16"]
        compatible_sample_fmts.sort(key=lambda x: sample_fmt_priority.index(x) if x in sample_fmt_priority else len(sample_fmt_priority))
        
        result["sample_fmts"] = compatible_sample_fmts
        
        # 过滤采样率
        codec_sample_rates = codec_info.get("sample_rate", [])
        min_rate = config.get("min_rate", 22050)
        
        compatible_sample_rates = [sr for sr in codec_sample_rates if sr >= min_rate]
        compatible_sample_rates.sort(reverse=True)  # 从高到低
        
        result["sample_rates"] = compatible_sample_rates
        
        # 声道处理
        channels = codec_info.get("channel", ["stereo"])
        result["channels"] = channels
    
    return result

def find_best_format_for_hifi(
    codec_name: str,
    target_level: HifiLevel,
    media_type: MediaType,
    **constraints
) -> Optional[Dict[str, Any]]:
    """
    查找指定Hifi级别下的最优格式
    
    Args:
        codec_name: 编解码器名称
        target_level: 目标Hifi级别
        media_type: 媒体类型
        constraints: 额外约束条件
    
    Returns:
        最优格式配置字典，None表示无兼容格式
    """
    filtered = filter_formats_for_hifi(codec_name, target_level, media_type, **constraints)
    
    if not filtered:
        return None
    
    best_config = {"hifi_level": target_level}
    
    if media_type in [MediaType.IMAGE, MediaType.SEQUENCE]:
        if filtered.get("dtypes"):
            best_config["dtype"] = filtered["dtypes"][0]  # 第一个是最优的
    
    elif media_type == MediaType.VIDEO:
        if filtered.get("pix_fmts"):
            best_config["pix_fmt"] = filtered["pix_fmts"][0]
        
        # 添加比特率建议
        best_config["min_bitrate_mbps"] = filtered.get("min_bitrate_mbps", 5)
        
        # 色彩配置
        best_config["color_space"] = filtered.get("color_space", "bt709")
        best_config["transfer_function"] = filtered.get("transfer_function", "gamma_2.2")
        
        # Alpha支持
        best_config["has_alpha"] = constraints.get("has_alpha", False)
        
        # 如果是RGB格式，添加通道顺序信息
        if "pix_fmt" in best_config:
            pix_fmt = best_config["pix_fmt"]
            if pix_fmt.startswith("rgb") or pix_fmt.startswith("bgr"):
                best_config["channel_order"] = "rgb" if pix_fmt.startswith("rgb") else "bgr"
    
    elif media_type == MediaType.AUDIO:
        if filtered.get("sample_fmts"):
            best_config["sample_fmt"] = filtered["sample_fmts"][0]
        
        if filtered.get("sample_rates"):
            best_config["sample_rate"] = filtered["sample_rates"][0]
        
        if filtered.get("channels"):
            best_config["channels"] = filtered["channels"][0]
    
    return best_config if len(best_config) > 1 else None

# ==========================================
# 辅助函数
# ==========================================

def _pix_fmt_quality_score(pix_fmt: str) -> int:
    """计算像素格式的质量分数（越高越好）"""
    score = 0
    
    # 位深：16-bit > 12-bit > 10-bit > 8-bit
    if "16" in pix_fmt:
        score += 400
    elif "12" in pix_fmt:
        score += 300
    elif "10" in pix_fmt:
        score += 200
    else:
        score += 100
    
    # 色彩采样：4:4:4 > 4:2:2 > 4:2:0
    if "444" in pix_fmt:
        score += 30
    elif "422" in pix_fmt:
        score += 20
    elif "420" in pix_fmt:
        score += 10
    
    # Alpha通道支持
    if "a" in pix_fmt or "alpha" in pix_fmt:
        score += 5
    
    # RGB格式通常质量更高（直接编码，无YUV转换损失）
    if pix_fmt.startswith(("rgb", "gbr", "bgr")):
        score += 3
    
    # 平面格式(planar)通常比打包格式(packed)更灵活
    if pix_fmt.endswith("p") or "p" in pix_fmt[-3:]:
        score += 1
    
    return score


def _supports_alpha(pix_fmt: str) -> bool:
    """检查像素格式是否支持alpha通道"""
    alpha_indicators = ["a", "alpha", "rgba", "bgra", "gbrap", "yuva"]
    return any(indicator in pix_fmt for indicator in alpha_indicators)


def _is_rgb_format(pix_fmt: str) -> bool:
    """检查是否为RGB格式"""
    rgb_indicators = ["rgb", "bgr", "gbr", "rgba", "bgra", "gbrap"]
    return any(pix_fmt.startswith(indicator) for indicator in rgb_indicators)


# ==========================================
# 区域 3: utils/path - 路径处理系统
# 依赖: os, pathlib, re, json, time, uuid, warnings
# ==========================================

import uuid
import stat
from threading import Lock

from .core import (
    PathPlan, MediaPath,
    LRUCache,
)
# from ..core.types import MediaPath    拆分后路径
# from ..core.cache import LRUCache     拆分后路径
from .logger import logger

# 路径类型常量
STREAMING_PROTOCOLS = {'rtsp', 'rtmp', 'http', 'https', 'udp', 'tcp', 'rtp', 'srtp', 'mms', 'hls'}
DEVICE_PATTERNS = [
    re.compile(r'^/dev/video\d+$'), re.compile(r'^/dev/audio\d+$'),
    re.compile(r'^\d+$'), re.compile(r'^video=.+', re.I), re.compile(r'^audio=.+', re.I),
    re.compile(r'^:dev:\d+$')
]
CLOUD_PATTERNS = [re.compile(r'^s3://.+'), re.compile(r'^gs://.+'), re.compile(r'^obs://.+'), re.compile(r'^cos://.+')]

def is_streaming_protocol(path: Union[str, Path]) -> bool:
    """判断是否为流媒体协议"""
    path_str = str(path)
    if '://' not in path_str: return False
    return path_str.split('://', 1)[0].lower() in STREAMING_PROTOCOLS

def is_device_path(path: Union[str, Path]) -> bool:
    """判断是否为设备路径"""
    return any(p.match(str(path)) for p in DEVICE_PATTERNS)

def is_cloud_storage(path: Union[str, Path]) -> bool:
    """判断是否为云存储路径"""
    return any(p.match(str(path)) for p in CLOUD_PATTERNS)

def get_path_type(path: Union[str, Path]) -> str:
    """获取路径类型"""
    path_str = str(path).strip()
    if is_streaming_protocol(path_str): return path_str.split('://')[0].lower()
    if is_device_path(path_str): return "device"
    if is_cloud_storage(path_str): return "cloud"
    if path_str.startswith('[') and path_str.endswith(']'): return "file_list"
    return "file"

def contains_symlink(path: Path) -> bool:
    """检查路径是否包含符号链接"""
    try:
        for p in [path, *path.parents]:
            if p.is_symlink():
                return True
        return False
    except OSError:
        return True


def safe_resolve_path(path: Path, base_dir: Path) -> Path:
    """安全路径解析（防穿越）"""
    if ".." in path.parts or path.is_absolute():
        raise ValueError(f"Path traversal detected: {path}")
    full_path = (base_dir / path).resolve(strict=False)
    try:
        full_path.relative_to(base_dir.resolve())
    except ValueError:
        raise ValueError(f"Path escapes base directory: {path} → {full_path}")
    return full_path

class PathInspector:
    """路径信息检查器"""
    _stat_cache: LRUCache[Dict[str, Any]] = LRUCache(maxsize=500, name="path_stat", ttl=10)
    _cache_lock = Lock()
    
    @staticmethod
    def get_stat(path: Union[str, Path]) -> Optional[Dict[str, Any]]:
        cache_key = str(path)
        with PathInspector._cache_lock:
            cached = PathInspector._stat_cache.get(cache_key)
            if cached is not None: return cached
        
        try:
            stat_result = os.lstat(path)
            if stat.S_ISLNK(stat_result.st_mode):
                logger.warning(f"Symbolic link detected: {path}")
                return None
            
            info = {
                "exists": True, "size": stat_result.st_size, "mtime": stat_result.st_mtime,
                "is_file": stat.S_ISREG(stat_result.st_mode), "is_dir": stat.S_ISDIR(stat_result.st_mode),
            }
            
            with PathInspector._cache_lock:
                PathInspector._stat_cache.set(cache_key, info)
            return info
        except FileNotFoundError:
            return {"exists": False}
        except OSError as e:
            logger.warning(f"Failed to stat path {path}: {e}")
            return None
    
    @staticmethod
    def check_size_warning(path: Union[str, Path], threshold_gb: float = 2.0) -> bool:
        info = PathInspector.get_stat(path)
        if info and info["exists"] and info["is_file"]:
            size_gb = info["size"] / (1024**3)
            if size_gb > threshold_gb:
                logger.warning(f"Large file detected: {path} ({size_gb:.2f}GB > {threshold_gb}GB)")
                return True
        return False
    
    @staticmethod
    def is_local_path(path: Union[str, Path]) -> bool:
        return get_path_type(path) in {"file", "file_list"}

class BatchPathResolver:
    """批量路径解析器"""
    @staticmethod
    def expand_paths(
        pattern_or_dir: Union[str, Path],
        extensions: Optional[set] = None,
        max_files: int = 10000,
        recursive: bool = False,
        base_dir: Optional[str] = None
    ) -> List[str]:
        if base_dir:
            base = Path(base_dir).resolve()
            path = base / pattern_or_dir
            try:
                path.resolve().relative_to(base)
            except ValueError:
                raise ValueError(f"Path escapes base: {path}")
        else:
            path = Path(pattern_or_dir)
        
        if path.is_dir() and recursive:
            count = sum(1 for _ in path.rglob('*'))
            if count > max_files:
                raise ValueError(f"Too many files (> {max_files})")
        
        if '*' in str(path) or '?' in str(path):
            files = sorted(path.parent.glob(path.name))
        elif path.is_dir():
            files = sorted(path.glob('**/*' if recursive else '*'))
        else:
            files = [path] if path.exists() else []
        
        if extensions:
            files = [f for f in files if f.suffix.lower().lstrip('.') in extensions]
        
        unique = []
        seen = set()
        for f in files:
            if not f.is_file(): continue
            try:
                resolved = f.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    unique.append(str(resolved))
            except (OSError, ValueError):
                continue
        
        if len(unique) > max_files:
            raise ValueError(f"Too many files matched: {len(unique)} > {max_files}")
        
        return unique

class PathHook:
    """路径规划与预占"""
    _BASE_NAME = "MediaIO"
    _NAME_PATTERN = re.compile(r'^[a-zA-Z0-9_-]+$')
    _VALID_NAME_CACHE: LRUCache[bool] = LRUCache(maxsize=1000, name="name_validation", ttl=60)
    _UNSAFE_PREFIXES = ["/", "\\", "."]
    _RETRY_MAX = 3
    _TTL = 7200
    _WIN_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    _scan_cache: LRUCache[Tuple[int, float]] = LRUCache(maxsize=2000, name="scan_counter", ttl=5)
    _scan_cache_lock = Lock()

    def __init__(self, output_base_dir: Optional[str] = None, placeholder_ttl: int = 7200):
        if output_base_dir is None:
            output_base_dir = str(Path.cwd() / "output")
        
        self.output_base_dir = Path(output_base_dir).resolve()
        self._TTL = placeholder_ttl
        self._instance_id = str(uuid.uuid4())[:8]
        self._placeholder_suffix = f"{self._instance_id}.tmp"
        self._ts_lock = Lock()
        self._last_ts = 0
        self._last_rnd = 0
        self._placeholder_lock = Lock()
        self._my_placeholders: Dict[str, float] = {}

    @staticmethod
    def _validate_name_part(name: str, field: str) -> str:
        is_valid = PathHook._VALID_NAME_CACHE.get(name)
        if is_valid is not None: return name
        
        if not name or '.' in name or not PathHook._NAME_PATTERN.fullmatch(name):
            raise ValueError(f"Invalid {field}: '{name}'")
        
        PathHook._VALID_NAME_CACHE.set(name, True)
        return name

    def plan_path(self, filename_prefix: str, suffix: Optional[List[str]] = None, 
                 timefolder: Literal[0, 1, 2, 3] = 0) -> PathPlan:
        """增强路径规划（防穿越+Windows保留名）"""
        if not filename_prefix:
            raise ValueError("filename_prefix must be non-empty")
        
        if any(filename_prefix.startswith(p) for p in self._UNSAFE_PREFIXES):
            raise ValueError(f"Unsafe path prefix: '{filename_prefix}'")
        
        prefix_path = Path(filename_prefix)
        if prefix_path.is_absolute() or ".." in prefix_path.parts:
            raise ValueError(f"Path traversal detected: '{filename_prefix}'")
        
        base_dir = self.output_base_dir.resolve()
        if contains_symlink(base_dir):
            raise ValueError("Base directory contains symbolic links")
        
        if contains_symlink(prefix_path):
            raise ValueError(f"Symbolic links not allowed: '{filename_prefix}'")
        
        full_path = safe_resolve_path(prefix_path, base_dir)
        subfolder_raw = str(prefix_path.parent) if prefix_path.parent != Path("") else ""
        basename = prefix_path.name or self._BASE_NAME
        basename = self._validate_name_part(basename, "basename")
        
        if subfolder_raw:
            for part in Path(subfolder_raw).parts:
                if part == ".": raise ValueError(f"Path traversal in subfolder: '{subfolder_raw}'")
                self._validate_name_part(part, "subfolder part")
        
        if suffix:
            filename = "_".join([basename] + [self._validate_name_part(s, "suffix") for s in suffix])
        else:
            filename = basename
        
        time_sub = ""
        if timefolder > 0:
            now = time.localtime()
            parts = [str(now.tm_year)]
            if timefolder >= 2: parts.append(f"{now.tm_mon:02d}")
            if timefolder >= 3: parts.append(f"{now.tm_mday:02d}")
            time_sub = str(Path(*parts))
        
        subfolder = str(Path(subfolder_raw, time_sub).as_posix()) if subfolder_raw or time_sub else ""
        full_output_folder = self.output_base_dir / subfolder
        
        if os.name == 'nt':
            for p in [filename, *Path(subfolder_raw).parts]:
                if Path(p).stem.upper() in self._WIN_RESERVED_NAMES:
                    raise ValueError(f"Windows reserved name detected: '{p}'")
        
        for _ in range(self._RETRY_MAX):
            try:
                full_output_folder.mkdir(parents=True, exist_ok=True)
                break
            except PermissionError:
                time.sleep(0.001)
        else:
            raise RuntimeError(f"Failed to create directory: {full_output_folder}")
        
        return PathPlan(full_output_folder=full_output_folder, filename=filename, subfolder=subfolder)

    def _generate_timestamp(self) -> str:
        with self._ts_lock:
            now_ms = time.time_ns() // 1_000_000
            if now_ms < self._last_ts: now_ms = self._last_ts + 1
            
            if now_ms == self._last_ts:
                self._last_rnd = (self._last_rnd + 1) % 1000
                if self._last_rnd == 0:
                    now_ms += 1
                    self._last_ts = now_ms
            else:
                self._last_ts = now_ms
                self._last_rnd = 0
            
            return f"{now_ms:013d}{self._last_rnd:03d}"

    def get_full_paths(self, path_plan: PathPlan, extension: str, *, 
                      batch_size: int = 1, timestamp: bool = False, 
                      counter_digits: int = 5) -> List[str]:
        final_paths, placeholder_paths = [], []
        
        try:
            if timestamp:
                for _ in range(batch_size):
                    ts = self._generate_timestamp()
                    filename = f"{path_plan.filename}_{ts}{extension}"
                    final_path = path_plan.full_output_folder / filename
                    placeholder_path = final_path.with_suffix(f"{final_path.suffix}{self._placeholder_suffix}")
                    
                    fd = os.open(str(placeholder_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                    os.close(fd)
                    
                    placeholder_paths.append(placeholder_path)
                    final_paths.append(str(final_path))
            else:
                final_paths, placeholder_paths = self._pregenerate_counter_paths_with_placeholder(path_plan, extension, batch_size, counter_digits)
        except Exception:
            for p in placeholder_paths: p.unlink(missing_ok=True)
            raise
        
        with self._placeholder_lock:
            for p in placeholder_paths:
                self._my_placeholders[str(p)] = time.time()
        
        return final_paths

    def _pregenerate_counter_paths_with_placeholder(self, path_plan: PathPlan, extension: str, 
                                                   batch_size: int, counter_digits: int) -> Tuple[List[str], List[Path]]:
        cache_key = f"{path_plan.full_output_folder}:{path_plan.filename}:{extension}:{counter_digits}"

        with PathHook._scan_cache_lock:
            cached = PathHook._scan_cache.get(cache_key)
            if cached and time.time() - cached[1] < 5.0:
                max_counter = cached[0]
            else:
                max_counter = self._scan_existing_counters(path_plan, extension, counter_digits)
                PathHook._scan_cache.set(cache_key, (max_counter, time.time()))

        final_paths, placeholder_paths = [], []

        for i in range(batch_size):
            counter = max_counter + 1 + i
            if counter >= 10 ** counter_digits:
                raise RuntimeError(f"Counter overflow: {counter}")

            filename = f"{path_plan.filename}_{counter:0{counter_digits}d}{extension}"
            final_path = path_plan.full_output_folder / filename
            placeholder_path = final_path.with_suffix(f"{final_path.suffix}{self._placeholder_suffix}")

            fd = os.open(str(placeholder_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            os.close(fd)

            placeholder_paths.append(placeholder_path)
            final_paths.append(str(final_path))

        return final_paths, placeholder_paths

    def _scan_existing_counters(self, path_plan: PathPlan, extension: str, counter_digits: int) -> int:
        pattern = re.compile(rf"^{re.escape(path_plan.filename)}_(\d{{{counter_digits}}}){re.escape(extension)}$")
        max_counter = 0
        
        try:
            for entry in os.scandir(path_plan.full_output_folder):
                if entry.is_file() and (match := pattern.match(entry.name)):
                    max_counter = max(max_counter, int(match.group(1)))
        except OSError:
            pass
        
        return max_counter

    def cleanup_placeholders(self, ttl_multiplier: float = 1.0) -> int:
        cleaned = 0
        cutoff = time.time() - self._TTL * ttl_multiplier

        with self._placeholder_lock:
            expired = [p for p, t in self._my_placeholders.items() if t < cutoff]
            for p in expired:
                Path(p).unlink(missing_ok=True)
                cleaned += 1
                self._my_placeholders.pop(p, None)

        if cleaned > 0:
            logger.warning(f"Cleaned {cleaned} stale placeholders (instance: {self._instance_id})")
        return cleaned


# ==========================================
# 区域 3: utils/transform - 数据规范化
# 依赖: numpy, torch, typing
# ==========================================

import numpy as np
import torch
import torch.utils.dlpack

from ..core.types import MediaTensor, MemoryLayout

def get_memory_layout(tensor: MediaTensor) -> 'MemoryLayout':
    if isinstance(tensor, torch.Tensor):
        if tensor.is_cuda:
            return MemoryLayout.CUDA_DEVICE
        elif tensor.is_pinned():
            return MemoryLayout.CUDA_PINNED
        else:
            return MemoryLayout.CPU_PAGEABLE
    return MemoryLayout.NUMPY_ARRAY

def normalize_media(
    tensor: Union[MediaTensor, Tuple[MediaTensor,MediaTensor]],
    meta: 'FormatInfo'
) -> Tuple[np.ndarray, np.ndarray]:
    """统一媒体规范化入口"""
    if meta.media_type in ['video', 'stream']:
        if not isinstance(tensor, (tuple, list)) or len(tensor) != 2:
            raise ValueError(f"VIDEO/STREAM requires tuple of (visual, audio), got {type(tensor)}")
        visual = _normalize_visual_array(tensor[0])
        audio = _normalize_audio_array(tensor[1])
        return visual, audio
    elif meta.media_type == 'audio':
        return np.zeros((0,0,0,0), dtype=np.float32), _normalize_audio_array(tensor)
    else:
        return _normalize_visual_array(tensor), np.zeros((0,0), dtype=np.float32)

def _normalize_to_numpy_contiguous(tensor: MediaTensor) -> Optional[np.ndarray]:
    """零拷贝转换至连续numpy数组"""
    if tensor is None or (hasattr(tensor, 'size') and tensor.size == 0):
        return None
    
    if isinstance(tensor, torch.Tensor):
        if tensor.is_cuda:
            tensor = tensor.detach().cpu()
        if not tensor.is_contiguous():
            tensor = tensor.contiguous()
        try:
            return torch.utils.dlpack.from_dlpack(torch.utils.dlpack.to_dlpack(tensor))
        except Exception:
            return tensor.numpy()
    return tensor

def _normalize_visual_array(tensor: MediaTensor) -> np.ndarray:
    """规范化视觉数据为(N, H, W, C) float32 [0,1]"""
    arr = _normalize_to_numpy_contiguous(tensor)
    if arr is None:
        return np.zeros((0,0,0,0), dtype=np.float32)

    # 关键修复：确保uint8/16正确归一化
    if arr.dtype in (np.uint8, np.uint16):
        max_val = 255.0 if arr.dtype == np.uint8 else 65535.0
        arr = arr.astype(np.float32) / max_val
    elif arr.dtype not in (np.float32, np.float64):
        arr = arr.astype(np.float32)

    if arr.ndim == 3:
        arr = arr[np.newaxis, ...]
    
    # 通道维度检查 (N,C,H,W) -> (N,H,W,C)
    if arr.ndim == 4 and arr.shape[1] in [1,3,4]:
        arr = arr.transpose(0,2,3,1)

    return np.ascontiguousarray(arr) if not arr.flags['C_CONTIGUOUS'] else arr

def _normalize_audio_array(tensor: MediaTensor) -> np.ndarray:
    """规范化音频数据为(C, T) float32 [-1,1]"""
    arr = _normalize_to_numpy_contiguous(tensor)
    if arr is None:
        return np.zeros((0,0), dtype=np.float32)

    if arr.ndim == 1:
        arr = arr[np.newaxis, :]

    # 整数类型统一归一化到[-1,1]
    if arr.dtype.kind in ('i', 'u'):
        info = np.iinfo(arr.dtype)
        max_val = float(info.max)
        arr = arr.astype(np.float32) / max_val
        if arr.dtype.kind == 'u':  # 无符号[0,1] -> [-1,1]
            arr = arr * 2.0 - 1.0
    elif arr.dtype not in (np.float32, np.float64):
        arr = arr.astype(np.float32)

    return np.ascontiguousarray(arr) if not arr.flags['C_CONTIGUOUS'] else arr

def to_comfy(tensor: MediaTensor) -> torch.Tensor:
    """转ComfyUI格式: (B,H,W,C), float32 [0,1]"""
    if isinstance(tensor, np.ndarray):
        tensor = torch.from_numpy(tensor)
    if tensor.dtype != torch.float32:
        tensor = tensor.float()
    if tensor.max() > 1.0:
        tensor = tensor / 255.0
    if tensor.dim() == 3:
        tensor = tensor.unsqueeze(0)
    return tensor

def to_torch(tensor: MediaTensor) -> torch.Tensor:
    """转PyTorch格式: (B,C,H,W), float32 [0,1]"""
    return to_comfy(tensor).permute(0, 3, 1, 2)

def to_numpy_predictor(tensor: MediaTensor) -> np.ndarray:
    """转预测器格式: (N,H,W,C), uint8 [0,255]"""
    if isinstance(tensor, torch.Tensor):
        arr = tensor.detach().cpu().numpy()
    else:
        arr = tensor
    
    if arr.dtype in (np.float32, np.float64, np.float16):
        if arr.max() <= 1.0:
            arr = arr * 255.0
        arr = arr.astype(np.uint8)
    
    if arr.ndim == 3:
        arr = arr[None, ...]
    if arr.ndim == 4 and arr.shape[1] in [1,3,4]:
        arr = np.transpose(arr, (0, 2, 3, 1))
    
    return arr


# ==========================================
# 区域 4: utils/__init__ - 顶层导出
# 职责：声明子包版本及提供暴露接口
# ==========================================
"""
OmniMediaIO utils 包（logger 为外部独立工具模块，直接整合即可无需关注
拆分设计：各子模块独立导入，无循环依赖
"""
from .config import *           # 依赖 core/types+registry
from .path import *             # 依赖 core/types+cache
from .normalize import *        # 依赖 core/types

__version__ = "0.0.1"
__all__ = [
    # IO 配置
    'LoadConfig', 'SaveConfig', 

    # hifi 系统
    'QualityConfig', '_HIFI_CONFIG',
    
    # 路径系统
    'MediaPath', 'PathPlan', 'PathHook', 'resolve_media_path',
    'safe_resolve_path', 'is_streaming_protocol', 'is_device_path',

    # 规范化系统
    "normalize_media", "to_comfy", "to_torch", "to_numpy_predictor",
    "get_memory_layout",
]
