# ==========================================
# 区域 2: core/registry - 媒体格式注册与查询系统
# 职责：编解码器、hifi配置注册表及格式的缓存、查询、解析、便捷函数
# ==========================================

from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Set

import av  # 延迟导入，避免区域1的循环依赖

# 内部依赖
from .types import MediaType, FormatInfo, HifiLevel
from .data import _PACKAGING_FORMATS, _REGISTERED_CODECS
from .utils.logger import logger


class ConfigRegistry:
    """配置注册表（单例模式）"""
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self._data_path = Path(__file__).parent.parent / "data"
        self._load_all()
        self._initialized = True
    
    def _load_json(self, path: Path) -> Dict[str, Any]:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    
    def _load_all(self):
        """加载所有配置"""
        # 1. 信号格式字典
        self.signal_formats = self._load_json(
            self._data_path / "signal_formats" / "signal_formats_v1.9.0.json"
        )
        
        # 2. HiFi分级标准
        hifi_data = self._load_json(self._data_path / "hifi_standards.json")
        self.hifi_standards = hifi_data["standards"]
        
        # 3. 编解码器注册表
        self.codec_registry = self._load_json(self._data_path / "codec_registry.json")
        
        # 4. 构建快速查询表
        self._build_lookup_tables()
    
    def _build_lookup_tables(self):
        """构建反向查询表"""
        self.format_to_max_hifi = {}
        
        for level_name, level_data in self.hifi_standards.items():
            # 视觉格式
            visual_cfg = level_data["visual"]
            for dtype in visual_cfg["supported_pixel_dtypes"]:
                # 从signal_formats获取该dtype的所有格式
                for fmt_name, fmt_info in self.signal_formats.items():
                    if fmt_info["data_type"] == dtype:
                        self.format_to_max_hifi[fmt_name] = HifiLevel[level_name]
            
            # 音频格式
            for fmt in level_data["audio"]["supported_sample_dtypes"]:
                self.format_to_max_hifi[fmt] = HifiLevel[level_name]
    
    def get_hifi_standard(self, level: HifiLevel) -> Dict[str, Any]:
        """获取HiFi分级标准"""
        return self.hifi_standards[level.name]
    
    def get_codec_info(self, codec_name: str) -> Optional[Dict[str, Any]]:
        """获取编解码器信息（视觉/音频/组合）"""
        for category in ["visual_codecs", "audio_codecs", "combo_codecs"]:
            codec = self.codec_registry[category].get(codec_name)
            if codec:
                return codec
        return None
    
    def get_format_max_level(self, format_name: str) -> Optional[HifiLevel]:
        """获取格式支持的最高级别"""
        return self.format_to_max_hifi.get(format_name)

# 全局单例
REGISTRY = ConfigRegistry()
# 注册表一致性验证（开发模式）
def _validate_registries():
    """验证注册表一致性"""
    errors = []
    
    # 验证所有引用的编解码器已注册
    for pkg, info in _PACKAGING_FORMATS.items():
        for codec in info['codecs']:
            if codec not in _REGISTERED_CODECS:
                # 检查是否为组合
                if ':' in codec:
                    vcodec, acodec = codec.split(':', 1)
                    if vcodec not in [k for k,v in _REGISTERED_CODECS.items() if v['type']=='visual']:
                        errors.append(f"容器 '{pkg}' 引用了未注册的视频编解码器 '{vcodec}'")
                    if acodec not in [k for k,v in _REGISTERED_CODECS.items() if v['type']=='audio']:
                        errors.append(f"容器 '{pkg}' 引用了未注册的音频编解码器 '{acodec}'")
                else:
                    errors.append(f"容器 '{pkg}' 引用了未注册的编解码器 '{codec}'")
    
    # 验证 hifi 级别一致性
    for codec_name, info in _REGISTERED_CODECS.items():
        if info['type'] == 'combo':
            vcodec, acodec = info['parsed']
            v_info = _REGISTERED_CODECS.get(vcodec)
            a_info = _REGISTERED_CODECS.get(acodec)
            if v_info and a_info:
                # hifi 级别应为两者中较低者
                expected_hifi = min(v_info['hifi'].value, a_info['hifi'].value)
                if info['hifi'].value != expected_hifi:
                    errors.append(
                        f"组合编解码器 '{codec_name}' 的 hifi 级别应为 "
                        f"{HifiLevel(expected_hifi)}, 实际为 {info['hifi']}"
                    )
    
    if errors:
        raise RuntimeError("注册表验证失败：\n" + "\n".join(errors))

# 开发期启用，生产环境时注释掉即可
# _validate_registries()


def _get_supported_encoders() -> Tuple[Set[str], Set[str]]:
    """
    动态查询 pyav 支持的编解码器集合
    Returns: (video_encoders_set, audio_encoders_encoder)
    """
    video_encoders = set()
    audio_encoders = set()
    
    try:
        for codec_name in av.codec.codec.codes_available:
            try:
                codec = av.codec.codec.Codec(codec_name)
                if not codec.is_encoder:
                    continue
                
                base_name = codec.name.split('_')[-1].lower()
                if codec.type == 'video':
                    video_encoders.add(base_name)
                    video_encoders.add(codec.name.lower())
                elif codec.type == 'audio':
                    audio_encoders.add(base_name)
                    audio_encoders.add(codec.name.lower())
            except Exception:
                continue
    except ImportError:
        # Fallback: 从注册表提取
        for name, info in _REGISTERED_CODECS.items():
            if info['type'] == 'visual':
                video_encoders.add(info['parsed'][0])
            elif info['type'] == 'audio':
                audio_encoders.add(info['parsed'][1])
    
    return video_encoders, audio_encoders

_SUPPORTED_VIDEO_ENCODER, _SUPPORTED_AUDIO_ENCODER = _get_supported_encoders()

# ✅ 基础格式预设配置（可集中管理，不应作为 query_formats 参数）
#    base 定义：非透明 且 hifi <= PROFESSIONAL（即消费级和专业级）
#    设计目的：快速查询最常见的基本形式，方便应用层快速构建业务
BASE_FORMAT_PRESET = {
    "alpha": False,
    "min_hifi": HifiLevel.CONSUMER.value,
    "max_hifi": HifiLevel.PROFESSIONAL.value,
    "free": None  # 不限制授权类型
}

def _build_formats_metadata_cache() -> Dict[str, Dict[str, Dict[str, Any]]]:
    """
    构建快速查询缓存，预计算元数据字段（正确处理组合编解码器）
    """
    cache = {mt.value: {} for mt in MediaType}

    for container, info in _PACKAGING_FORMATS.items():
        raw_type = info['raw_type']
        mt_key = raw_type.value

        # 跳过无编解码器的流式容器
        if raw_type == MediaType.STREAM and not info['codecs']:
            continue

        if raw_type == MediaType.IMAGE:
            codec = info['codecs'][0]
            codec_info = _REGISTERED_CODECS[codec]
            cache[mt_key][container] = {
                'alpha': info['alpha'],
                'hifi': codec_info['hifi'].value,
                'free': codec_info['licensor'] == 'free',
            }

        elif raw_type == MediaType.SEQUENCE:
            for codec in info['codecs']:
                fmt_key = f"{container}:{codec}"
                # ✅ 修复：正确处理组合编解码器
                if ':' in codec:  # 组合编解码器如 "av1:opus"
                    vcodec, acodec = codec.split(':', 1)
                    # 检查视频或音频部分是否支持
                    is_supported = (
                        vcodec in _SUPPORTED_VIDEO_ENCODER or 
                        acodec in _SUPPORTED_AUDIO_ENCODER
                    )
                    if is_supported:
                        combo_info = _REGISTERED_CODECS[codec]
                        cache[mt_key][fmt_key] = {
                            'alpha': combo_info.get('alpha', False),
                            'hifi': combo_info['hifi'].value,
                            'free': combo_info['licensor'] == 'free',
                        }
                else:  # 单一编解码器
                    if codec in _SUPPORTED_VIDEO_ENCODER:
                        codec_info = _REGISTERED_CODECS[codec]
                        cache[mt_key][fmt_key] = {
                            'alpha': codec_info['alpha'],
                            'hifi': codec_info['hifi'].value,
                            'free': codec_info['licensor'] == 'free',
                        }

        elif raw_type == MediaType.AUDIO:
            for codec in info['codecs']:
                fmt_key = f"{container}:{codec}"
                if codec in _SUPPORTED_AUDIO_ENCODER:
                    codec_info = _REGISTERED_CODECS[codec]
                    cache[mt_key][fmt_key] = {
                        'alpha': False,
                        'hifi': codec_info['hifi'].value,
                        'free': codec_info['licensor'] == 'free',
                    }

        elif raw_type == MediaType.VIDEO:
            for combo_codec in info['codecs']:
                fmt_key = f"{container}:{combo_codec}"
                if ':' in combo_codec:
                    vcodec, acodec = combo_codec.split(':', 1)
                    v_info = _REGISTERED_CODECS.get(vcodec)
                    a_info = _REGISTERED_CODECS.get(acodec)
                    combo_info = _REGISTERED_CODECS.get(combo_codec)

                    if v_info and a_info and combo_info:
                        cache[mt_key][fmt_key] = {
                            'alpha': v_info['alpha'],
                            'hifi': combo_info['hifi'].value,
                            'free': (v_info['licensor'] == 'free' and a_info['licensor'] == 'free'),
                        }

        elif raw_type == MediaType.STREAM:
            for codec in info['codecs']:
                fmt_key = f"{container}:{codec}"
                if ':' in codec:  # 组合编解码器
                    vcodec, acodec = codec.split(':', 1)
                    v_info = _REGISTERED_CODECS.get(vcodec)
                    a_info = _REGISTERED_CODECS.get(acodec)
                    combo_info = _REGISTERED_CODECS.get(codec)

                    if v_info and a_info and combo_info:
                        cache[mt_key][fmt_key] = {
                            'alpha': v_info['alpha'],
                            'hifi': combo_info['hifi'].value,
                            'free': (v_info['licensor'] == 'free' and a_info['licensor'] == 'free'),
                        }
                elif codec in _SUPPORTED_VIDEO_ENCODER:
                    v_info = _REGISTERED_CODECS[codec]
                    cache[mt_key][fmt_key] = {
                        'alpha': v_info['alpha'],
                        'hifi': v_info['hifi'].value,
                        'free': v_info['licensor'] == 'free',
                    }
                elif codec in _SUPPORTED_AUDIO_ENCODER:
                    a_info = _REGISTERED_CODECS[codec]
                    cache[mt_key][fmt_key] = {
                        'alpha': False,
                        'hifi': a_info['hifi'].value,
                        'free': a_info['licensor'] == 'free',
                    }

    return cache

# ✅ 模块级元数据缓存（包含预计算字段，不含 base）
FORMATS_FAST_CHECK_CACHE = _build_formats_metadata_cache()


def query_formats(
    media_type: Optional[MediaType] = None,
    alpha: Optional[bool] = None,
    free: Optional[bool] = None,
    min_hifi: Optional[int] = None,
    max_hifi: Optional[int] = None,
    ) -> List[str]:
    """
    🔥 通用格式查询函数（底层核心接口）
    支持多条件交叉组合筛选，所有条件取交集

    Args:
        media_type: 媒体类型筛选
        alpha: 透明通道筛选（True=仅透明，False=仅不透明）
        free: 授权筛选（True=仅免费，False=仅收费）
        min_hifi: 最低hifi级别（包含）
        max_hifi: 最高hifi级别（包含）

    Returns:
        满足所有条件的格式列表（已排序）
    """
    # 确定搜索范围
    if media_type is not None:
        search_space = {media_type.value: FORMATS_FAST_CHECK_CACHE.get(media_type.value, {})}
    else:
        search_space = FORMATS_FAST_CHECK_CACHE

    results = []

    # 遍历所有候选格式
    for mt_key, formats in search_space.items():
        for fmt_name, meta in formats.items():
            # 应用筛选条件（所有条件必须满足）
            if alpha is not None and meta['alpha'] != alpha:
                continue

            if free is not None and meta['free'] != free:
                continue

            if min_hifi is not None and meta['hifi'] < min_hifi:
                continue

            if max_hifi is not None and meta['hifi'] > max_hifi:
                continue

            # 所有条件通过
            results.append(fmt_name)
    
    return sorted(results)

def parse_format(format_str: str) -> FormatInfo:
    """
    将格式字符串解析为 FormatInfo
    
    ✅ 修复后的语义：
    - "mp4" → 不指定编码器，由后端自动选择
    - "mp4:h264" → 仅指定视频编码器，强制丢弃音频数据（如果存在）
    - "mp4:aac" → 仅指定音频编码器，强制丢弃视频数据（如果存在）
    - "mp4:h264:aac" → 完整指定音视频编码器
    
    验证规则：
    - 单一编码器：必须存在于容器的 codecs 列表中（如 "h264"）
    - 组合编码器：必须存在于容器的 codecs 列表中（如 "h264:aac"）
    
    Args:
        format_str: 格式字符串，如 "mp4", "mp4:h264", "mp4:h264:aac"
        
    Returns:
        FormatInfo 对象
        
    Raises:
        ValueError: 格式字符串无效或编码器不支持
    """
    parts = format_str.split(':')
    if not parts:
        raise ValueError("Format string cannot be empty")
    
    package = parts[0]
    if package not in _PACKAGING_FORMATS:
        raise ValueError(f"Unsupported package: '{package}'")
    
    format_info = _PACKAGING_FORMATS[package]
    raw_type = format_info['raw_type']
    container = format_info['container']
    
    visual_codec = ""
    audio_codec = ""
    
    # 根据媒体类型处理
    if raw_type == MediaType.IMAGE:
        # 图像格式：不接受编码器参数
        if len(parts) > 1:
            raise ValueError(f"Image format '{package}' does not accept codec parameters")
        visual_codec = format_info['codecs'][0]
        
    elif raw_type == MediaType.SEQUENCE:
        # 序列格式：可接受单一视频编码器
        if len(parts) > 2:
            raise ValueError(f"Sequence format '{package}' accepts at most one codec parameter")
        if len(parts) == 2:
            visual_codec = parts[1]
            if visual_codec not in format_info['codecs']:
                raise ValueError(f"Codec '{visual_codec}' not supported for {package}")
        else:
            visual_codec = format_info['codecs'][0]
            
    elif raw_type == MediaType.AUDIO:
        # 音频格式：可接受单一音频编码器
        if len(parts) > 2:
            raise ValueError(f"Audio format '{package}' accepts at most one codec parameter")
        if len(parts) == 2:
            audio_codec = parts[1]
            if audio_codec not in format_info['codecs']:
                raise ValueError(f"Codec '{audio_codec}' not supported for {package}")
        else:
            audio_codec = format_info['codecs'][0]
        
    elif raw_type in (MediaType.VIDEO, MediaType.STREAM):
        # ✅ 视频/流格式：支持三种模式
        if len(parts) == 1:
            # 模式1：自动选择（不指定编码器）
            visual_codec = ""
            audio_codec = ""
            
        elif len(parts) == 2:
            # 模式2：单一编码器（强制保留单一数据流）
            codec = parts[1]
            # ✅ 检查该编码器是否被容器支持（支持单独条目如 "h264" 或 "aac"）
            if codec not in format_info['codecs']:
                raise ValueError(
                    f"Codec '{codec}' not supported for {package}. "
                    f"Supported codecs: {', '.join(format_info['codecs'])}"
                )
            
            # ✅ 判断编码器类型并赋值
            if codec in _SUPPORTED_VIDEO_ENCODER:
                visual_codec = codec  # 保留视频，丢弃音频
                audio_codec = ""
            elif codec in _SUPPORTED_AUDIO_ENCODER:
                visual_codec = ""  # 丢弃视频，保留音频
                audio_codec = codec
            else:
                raise ValueError(
                    f"Codec '{codec}' is not a valid video or audio encoder. "
                    f"Available video encoders: {list(_SUPPORTED_VIDEO_ENCODER)}, "
                    f"Available audio encoders: {list(_SUPPORTED_AUDIO_ENCODER)}"
                )
        
        else:
            # 模式3：组合编码器（显式指定 video:audio）
            visual_codec = parts[1]
            audio_codec = parts[2]
            combo_key = f"{visual_codec}:{audio_codec}"
            
            # ✅ 检查组合是否在容器的支持列表中
            if combo_key not in format_info['codecs']:
                raise ValueError(
                    f"Codec combination '{combo_key}' not supported for {package}. "
                    f"Supported combinations: {', '.join(c for c in format_info['codecs'] if ':' in c)}"
                )
    
    return FormatInfo(
        media_type=raw_type,
        package=package,
        container=container,
        visual_codec=visual_codec,
        audio_codec=audio_codec
    )

def get_base_image_formats() -> List[str]:
    """获取基础图像格式（非透明 + hifi<=PROFESSIONAL）"""
    return query_formats(
        media_type=MediaType.IMAGE,
        alpha=BASE_FORMAT_PRESET["alpha"],
        min_hifi=BASE_FORMAT_PRESET["min_hifi"],
        max_hifi=BASE_FORMAT_PRESET["max_hifi"]
    )


def get_alpha_image_formats() -> List[str]:
    """获取透明图像格式"""
    return query_formats(media_type=MediaType.IMAGE, alpha=True)


def get_hdr_image_formats() -> List[str]:
    """获取HDR图像格式（hifi>=STUDIO）"""
    return query_formats(media_type=MediaType.IMAGE, min_hifi=HifiLevel.STUDIO.value)


def get_free_formats(media_type: Optional[MediaType] = None) -> List[str]:
    """获取免费格式"""
    return query_formats(media_type=media_type, free=True)


def get_common_formats(media_type: Optional[MediaType] = None) -> List[str]:
    """获取常用收费格式"""
    return query_formats(media_type=media_type, free=False)


def get_alpha_video_formats() -> List[str]:
    """获取支持alpha通道的视频格式"""
    return query_formats(media_type=MediaType.VIDEO, alpha=True)


def get_alpha_sequence_formats() -> List[str]:
    """获取支持alpha的序列格式"""
    return query_formats(media_type=MediaType.SEQUENCE, alpha=True)


def get_base_video_formats() -> List[str]:
    """获取基础视频格式（非透明 + hifi<=PROFESSIONAL）"""
    return query_formats(
        media_type=MediaType.VIDEO,
        alpha=BASE_FORMAT_PRESET["alpha"],
        min_hifi=BASE_FORMAT_PRESET["min_hifi"],
        max_hifi=BASE_FORMAT_PRESET["max_hifi"]
    )


def get_base_audio_formats() -> List[str]:
    """获取基础音频格式（hifi<=PROFESSIONAL）"""
    return query_formats(
        media_type=MediaType.AUDIO,
        min_hifi=BASE_FORMAT_PRESET["min_hifi"],
        max_hifi=BASE_FORMAT_PRESET["max_hifi"]
    )


def get_supported_formats(media_type: Optional[MediaType] = None) -> List[str]:
    """
    用户查询接口（从缓存读取，O(1)复杂度）
    简化版：始终返回 List[str]，详细查询用 query_formats()
    
    Args:
        media_type: 可选，指定时返回对应格式列表；为空返回所有格式列表
        
    Returns:
        List[str] 如 ["png", "jpg", ...] 或所有格式的列表
    """
    if media_type is not None:
        return list(FORMATS_FAST_CHECK_CACHE.get(media_type.value, {}).keys())
    
    # 返回所有格式列表
    return [fmt for mt_cache in FORMATS_FAST_CHECK_CACHE.values() for fmt in mt_cache.keys()]


# ✅ 向后兼容的全局常量（完全动态生成）
IMAGE_FORMATS = get_supported_formats(MediaType.IMAGE)
SEQUENCE_FORMATS = get_supported_formats(MediaType.SEQUENCE)
AUDIO_FORMATS = get_supported_formats(MediaType.AUDIO)
VIDEO_FORMATS = get_supported_formats(MediaType.VIDEO)
STREAM_FORMATS = get_supported_formats(MediaType.STREAM)