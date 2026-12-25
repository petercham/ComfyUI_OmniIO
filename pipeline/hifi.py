# ==========================================
# 区域 2: utils/hifi - Hifi系统与品质配置
# 依赖: typing, dataclasses, enum, numpy
# ==========================================

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..core.types import MediaType, HifiLevel

# Hifi级别综合配置表
_HIFI_CONFIG: Dict[HifiLevel, Dict[str, Any]] = {
    HifiLevel.CONSUMER: {
        "name": "消费级",
        "description": "适合网页、移动设备和一般消费使用。音频采用 CD 标准 (44.1kHz/16-bit)",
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
        "description": "专业制作、印刷和高质量流媒体。专业音频采用 (48kHz/24-bit)",
        "dtype": ["uint8", "uint16"],
        "pix_fmt": ["yuv422p", "yuv444p", "yuv420p10le", "yuv422p10le", "gbrp", "gbrp10le"],
        "min_vbr_mbps": {"1080p": 5, "2k": 12, "4k": 25, "8k": 50},
        "sample_fmt": ["s24", "s24p", "s24le", "s24be", "s32", "s32p", "s32le", "s32be", "fltp"],
        "min_rate": 48000,
        "color_space": "bt709",
        "transfer_function": "gamma_2.4",
        "dynamic_range": "SDR"
    },
    HifiLevel.STUDIO: {
        "name": "工作室级",
        "description": "录音棚、专业摄影和广播级制作。音频采用 Hi-Res小金标 (≥96kHz/24-bit)",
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
        "description": "长期存档、博物馆数字化和专业归档。音频采用超高分辨率 (192kHz/32-bit float)",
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
        "description": "电影母带、科学研究和高保真母版。音频采用母带级 (384kHz/64-bit float)",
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