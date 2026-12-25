"""
core.py
OmniMediaIO Core 模块（修复版 - 整合单文件）
包含：类型定义、媒体格式、缓存管理、路径处理、配置管理、数据规范化
修复要点：消除循环依赖、线程安全、进程隔离、零拷贝、路径穿越防护
"""
# ==========================================
# 区域 1: core/types - 基础类型定义（零依赖）
# 职责：类型别名、枚举、无外部import
# ==========================================

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple, Set, Union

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
    """高保真分级标准（5级）"""
    CONSUMER = 0      # 消费级：mp3, jpg, h264(8bit)
    PROFESSIONAL = 1  # 专业级：aac, png, hevc(10bit)
    STUDIO = 2        # 工作室级：flac, tiff(16bit), ffv1(10bit)
    ARCHIVAL = 3      # 存档级：wavpack, exr(32bit), dnxhr
    MASTER = 4        # 母带级：pcm_s32le, rawvideo, prores4444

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

# 内存布局枚举（用于零拷贝优化）
class MemoryLayout(Enum):
    CUDA_DEVICE = "cuda_device"
    CUDA_PINNED = "cuda_pinned"
    CPU_PAGEABLE = "cpu_pageable"
    NUMPY_ARRAY = "numpy_array"


# ==========================================
# 区域 2: core/registry - 媒体格式注册与查询系统
# 职责：编解码器注册表及格式的缓存、查询、解析、便捷函数
# ==========================================

from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple, Set

import numpy as np  # 用于编码器检测兜底
import torch        # 用于编码器检测兜底
import av           # 后端强依赖

# 内部依赖
from .types import (
    MediaType, FormatInfo, HifiLevel, 
    MediaTensor, NormalizedDtype, SUPPORTED_DTYPES, HIFI_DTYPES
)
from .utils.logger import logger

# 延迟导入防循环：
# - 不导入任何其他core子模块
# 编解码器能力注册表
#    type 分为 visual / audio / combo 三种
#    alpha 只有 type 为 visual 的编解码器才需要显示定义。用来区分是否支持透明通道
#    parsed 统一按 (visual_codec, audio_codec) 的元组结构定义
#    hifi 当 type 为 combo 时，显示定义为 vcodec 和 acodec 两者中的较小值
#    dtype 当 type 为 combo 时，不显示定义，即为 None，需要按 vcodec 和 acodec 分别查询
#    licensor 全部显示定义，free 为完全免费，expired 为专利已过期，需要授权的显示定义为授权方名称
#    features 当 type 不是 combo 时，先完整标注编解码器的规范名称/别称，再定义其他内容。
_REGISTERED_CODECS = {
    # ==================== 图像类视觉编解码器 ====================
    "bmp": {
        "type": "visual",
        "alpha": False,      # 位图格式不支持透明通道
        "parsed": ("bmp", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "licensor": "free",
        "features": "Bitmap，Windows 位图格式（BMP），无压缩 RLE 算法，文件体积大但解码速度极快，适合嵌入式系统和老旧设备。支持 1-bit 到 32-bit 颜色深度，无透明度支持。"
    },
    "exr": {
        "type": "visual",
        "alpha": True,       # OpenEXR 原生支持 alpha 通道
        "parsed": ("exr", None),
        "hifi": HifiLevel.MASTER,
        "dtype": ["float16", "float32"],
        "licensor": "free",
        "features": "OpenEXR，工业级高动态范围（HDR）图像格式，由 Industrial Light & Magic 开发。支持 16-bit/32-bit 浮点通道、多层深度、任意元数据，是电影 VFX 合成、3D 渲染输出和科研可视化的标准。"
    },
    "gif": {
        "type": "visual",
        "alpha": False,      # GIF 仅支持透明索引，不是真正的 alpha 通道
        "parsed": ("gif", None),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["uint8"],
        "licensor": "free",
        "features": "Graphics Interchange Format，8-bit 色索引动画格式，支持透明索引（非 alpha 通道），文件体积小，网页动画兼容性极佳。"
    },
    "jpeg": {
        "type": "visual",
        "alpha": False,      # JPEG 标准不支持 alpha 通道
        "parsed": ("jpeg", None),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["uint8"],
        "licensor": "free",
        "features": "Joint Photographic Experts Group，有损 DCT 压缩，8-bit 限制，4:2:0 色度抽样，适合照片和网页。专利 1991-2007 已过期，全球免费使用。"
    },
    "jpeg2000": {
        "type": "visual",
        "alpha": True,       # JPEG2000 标准支持 alpha 通道
        "parsed": ("jpeg2000", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8", "uint16"],
        "licensor": "free",
        "features": "Joint Photographic Experts Group 2000，支持小波压缩、16-bit 深度、渐进式传输、感兴趣区域（ROI）编码，用于医疗影像（DICOM）、卫星图像和数字档案馆。DCI（Digital Cinema Initiatives）数字电影发行标准。"
    },
    "png": {
        "type": "visual",
        "alpha": True,       # PNG 标准支持 alpha 通道
        "parsed": ("png", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8", "uint16"],
        "licensor": "free",
        "features": "Portable Network Graphics，W3C 标准。无损 DEFLATE 压缩，完全透明度（alpha 通道），网页标准格式，专利免费。"
    },
    "tiff": {
        "type": "visual",
        "alpha": True,       # TIFF 格式支持 alpha 通道
        "parsed": ("tiff", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8", "uint16", "uint32", "float32"],
        "licensor": "free",
        "features": "Tagged Image File Format，Adobe 主导。无损多页、多层、Tile 分块、LZW/DEFLATE/JPEG 压缩，印刷、扫描、遥感的专业标准，支持 alpha 通道。"
    },
    "webp": {
        "type": "visual",
        "alpha": True,       # WebP 格式支持 alpha 通道
        "parsed": ("webp", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "licensor": "free",
        "features": "Google WebP，开放格式。同时支持有损（VP8 压缩）和无损模式，比 JPEG 小 30%，支持透明度（alpha 通道），现代网页推荐格式。"
    },

    # ==================== 视频类视觉编解码器 ====================
    "av1": {
        "type": "visual",
        "alpha": True,       # AV1 编码标准支持 alpha 通道
        "parsed": ("av1", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder libaom-av1 [libaom AV1]:
            "yuv420p", "yuv422p", "yuv444p", "gbrp", "yuv420p10le", "yuv422p10le", "yuv444p10le", "yuv420p12le", "yuv422p12le", "yuv444p12le", "gbrp10le", "gbrp12le", "gray", "gray10le", "gray12le",
            # Encoder librav1e [librav1e AV1]:
            "yuv420p", "yuvj420p", "yuv420p10le", "yuv420p12le", "yuv422p", "yuvj422p", "yuv422p10le", "yuv422p12le", "yuv444p", "yuvj444p", "yuv444p10le", "yuv444p12le",
            # Encoder av1_nvenc [NVIDIA NVENC av1 encoder]:
            "yuv420p", "nv12", "p010le", "yuv444p", "p016le", "yuv444p16le", "bgr0", "bgra", "rgb0", "rgba", "x2rgb10le", "x2bgr10le", "gbrp", "gbrp16le", "cuda", "d3d11",
            # Encoder av1_qsv [AV1 (Intel Quick Sync Video acceleration)]:
            "nv12", "p010le", "qsv",
            # Encoder av1_amf [AMD AMF AV1 encoder]:
            "nv12", "yuv420p", "d3d11", "dxva2_vld", 
            # Encoder av1_vaapi [AV1 (VAAPI)]:
            "vaapi"
            ],
        "licensor": "free",
        "features": "Alliance for Open Media AV1，AOMedia 开放标准。免版税，压缩效率比 HEVC 高 50%，支持 10/12-bit、HDR、屏幕内容编码、alpha 通道。Netflix、YouTube、腾讯视频主力编码，Chrome/Firefox 原生解码。"
    },
    "cfhd": {
        "type": "visual",
        "alpha": True,       # CineForm 专业中间编码支持 alpha 通道
        "parsed": ("cfhd", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder cfhd [GoPro CineForm HD]:
            "yuv422p10le", "gbrp12le", "gbrap12le"
            ],
        "licensor": "free",
        "features": "GoPro CineForm HD，12-bit 全帧 Wavelet 压缩。4:4:4/4:2:2 色彩，原生 Alpha 通道支持，适合专业中间编码、VFX 合成、Adobe Premiere 原生支持。"
    },
    "ffv1": {
        "type": "visual",
        "alpha": True,       # FFV1 无损编码支持 alpha 通道
        "parsed": ("ffv1", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder ffv1 [FFmpeg video codec #1]:
            "yuv420p", "yuva420p", "yuva422p", "yuv444p", "yuva444p", "yuv440p", "yuv422p", "yuv411p", "yuv410p", "bgr0", "bgra", "yuv420p16le", "yuv422p16le", "yuv444p16le", "yuv444p9le", "yuv422p9le", "yuv420p9le", "yuv420p10le", "yuv422p10le", "yuv444p10le", "yuv420p12le", "yuv422p12le", "yuv444p12le", "yuva444p16le", "yuva422p16le", "yuva420p16le", "yuva444p12le", "yuva422p12le", "yuva444p10le", "yuva422p10le", "yuva420p10le", "yuva444p9le", "yuva422p9le", "yuva420p9le", "gray16le", "gray", "gbrp9le", "gbrp10le", "gbrp12le", "gbrp14le", "gbrap14le", "gbrap10le", "gbrap12le", "ya8", "gray10le", "gray12le", "gray14le", "gbrp16le", "rgb48le", "gbrap16le", "rgba64le", "gray9le", "yuv420p14le", "yuv422p14le", "yuv444p14le", "yuv440p10le", "yuv440p12le"
            ],
        "licensor": "free",
        "features": "FFmpeg video codec #1，开源无损压缩。Golomb-Rice 编码，压缩比 2:1-3:1，快速解码，支持 alpha 通道，适合长期存档、科研录像、数字馆藏。"
    },
    "h264": {
        "type": "visual",
        "alpha": True,       # H.264 通过特定 Profile 支持 alpha 通道（如 Hi444PP）
        "parsed": ("h264", None),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder libx264 [libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10]:
            "yuv420p", "yuvj420p", "yuv422p", "yuvj422p", "yuv444p", "yuvj444p", "nv12", "nv16", "nv21", "yuv420p10le", "yuv422p10le", "yuv444p10le", "nv20le", "gray", "gray10le",
            # Encoder libx264rgb [libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 RGB]:
            "bgr0", "bgr24", "rgb24",
            # Encoder h264_amf [AMD AMF H.264 Encoder]:
            "nv12", "yuv420p", "d3d11", "dxva2_vld",
            # Encoder h264_mf [H264 via MediaFoundation]:
            "nv12", "yuv420p",
            # Encoder h264_nvenc [NVIDIA NVENC H.264 encoder]:
            "yuv420p", "nv12", "p010le", "yuv444p", "p016le", "yuv444p16le", "bgr0", "bgra", "rgb0", "rgba", "x2rgb10le", "x2bgr10le", "gbrp", "gbrp16le", "cuda", "d3d11",
            # Encoder h264_qsv [H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 (Intel Quick Sync Video acceleration)]:
            "nv12", "qsv",
            # Encoder h264_vaapi [H.264/AVC (VAAPI)]:
            "vaapi"
            ],
        "licensor": "MPEG LA",
        "features": "H.264/AVC (Advanced Video Coding)，ISO/IEC 14496-10。8-bit 限制，4:2:0 色彩，全平台兼容，支持 alpha 通道（Hi444PP Profile），专利 1991-2027，企业需授权。"
    },
    "hevc": {
        "type": "visual",
        "alpha": True,       # HEVC 支持 alpha 通道编码
        "parsed": ("hevc", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder libx265 [libx265 H.265 / HEVC]:
            "yuv420p", "yuvj420p", "yuv422p", "yuvj422p", "yuv444p", "yuvj444p", "gbrp", "yuv420p10le", "yuv422p10le", "yuv444p10le", "gbrp10le", "yuv420p12le", "yuv422p12le", "yuv444p12le", "gbrp12le", "gray", "gray10le", "gray12le",
            # Encoder hevc_amf [AMD AMF HEVC encoder]:
            "nv12", "yuv420p", "d3d11", "dxva2_vld",
            # Encoder hevc_mf [HEVC via MediaFoundation]:
            "nv12", "yuv420p",
            # Encoder hevc_nvenc [NVIDIA NVENC hevc encoder]:
            "yuv420p", "nv12", "p010le", "yuv444p", "p016le", "yuv444p16le", "bgr0", "bgra", "rgb0", "rgba", "x2rgb10le", "x2bgr10le", "gbrp", "gbrp16le", "cuda", "d3d11",
            # Encoder hevc_qsv [HEVC (Intel Quick Sync Video acceleration)]:
            "nv12", "p010le", "p012le", "yuyv422", "y210le", "qsv", "bgra", "x2rgb10le", "vuyx", "xv30le",
            # Encoder hevc_vaapi [H.265/HEVC (VAAPI)]:
            "vaapi"
            ],
        "licensor": "MPEG LA",
        "features": "H.265/HEVC (High Efficiency Video Coding)，ISO/IEC 23008-2。10-bit 支持，比 H.264 省 50% 码率，支持 4:2:2/4:4:4、alpha 通道、4K/8K 广播标准，专利池管理。"
    },
    "mpeg4": {
        "type": "visual",
        "alpha": True,       # MPEG-4 Part 2 支持 alpha 通道
        "parsed": ("mpeg4", None),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder mpeg4 [MPEG-4 part 2]:
            "yuv420p"
            ],
        "licensor": "MPEG LA",
        "features": "MPEG-4 Part 2，ASP (Advanced Simple Profile)，DivX/XviD 时代编码。支持 alpha 通道，已被 H.264 淘汰，现仅用于老旧设备兼容和考古用途。"
    },
    "rawvideo": {
        "type": "visual",
        "alpha": True,       # 原始视频数据天然支持 alpha 通道
        "parsed": ("rawvideo", None),
        "hifi": HifiLevel.MASTER,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder rawvideo [raw video]: 没有 pixel formats
            ],
        "licensor": "free",
        "features": "Raw Video 原始未压缩视频，YUV/RGB/RGBA 平面格式，无压缩伪影，原生支持 alpha 通道。最高质量、最大文件，用于专业采集卡、高端摄像机录制、科研直接成像。"
    },
    "vp9": {
        "type": "visual",
        "alpha": True,       # VP9 编码标准支持 alpha 通道
        "parsed": ("vp9", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder libvpx-vp9 [libvpx VP9]:
            "yuv420p", "yuva420p", "yuv422p", "yuv440p", "yuv444p", "yuv420p10le", "yuv422p10le", "yuv440p10le", "yuv444p10le", "yuv420p12le", "yuv422p12le", "yuv440p12le", "yuv444p12le", "gbrp gbrp10le", "gbrp12le", 
            # Encoder vp9_vaapi [VP9 (VAAPI)]:
            "vaapi", 
            # Encoder vp9_qsv [VP9 video (Intel Quick Sync Video acceleration)]:
            "nv12", "p010le", "vuyx", "qsv", "xv30le"
            ],
        "licensor": "free",
        "features": "Google VP9 (Video Processor 9)，WebM 容器主力。免版税，压缩效率接近 HEVC，支持 10-bit、HDR、屏幕内容优化、alpha 通道。YouTube 4K 主力编码，Chrome/Firefox 原生解码。"
    },

    # ==================== 音频编解码器 ====================
    "aac": {
        "type": "audio",
        "parsed": (None, "aac"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int16"],
        "sample_rate": [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350],   # 列表枚举所有支持的固定值
        "sample_fmt": ["fltp"], 
        "channel": (1,48),  # 元组表示取值范围内任意整数均可。理论上最多 48 通道，ffmpeg 未标注
        "licensor": "MPEG LA",
        "features": "Advanced Audio Coding，ISO/IEC 13818-7。移动端标准，比 MP3 高效 30%，支持 8-96kHz 采样、48 通道，全平台兼容。"
    },
    "alac": {
        "type": "audio",
        "parsed": (None, "alac"),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["int24"],
        "sample_rate": (1, 384000),     # ALAC 支持 1Hz - 384kHz，ffmpeg 未标注
        "sample_fmt": ["s32p", "s16p"], 
        "channel": ["mono", "stereo", "3.0", "4.0", "5.0", "5.1", "6.1(back)", "7.1(wide)"],
        "licensor": "free",
        "features": "Apple Lossless Audio Codec，iTunes/iOS 无损格式，压缩比 40-60%，Apple 生态无缝集成。"
    },
    "amr_nb": {
        "type": "audio",
        "parsed": (None, "amr_nb"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int16"],
        "sample_rate": [8000],      # 固定 8kHz，ffmpeg 未标注
        "sample_fmt": ["s16p"],
        "channel": [1],             # 只支持单声道，ffmpeg 未标注
        "licensor": "MPEG LA",
        "features": "Adaptive Multi-Rate Narrowband，电话语音质量，3G/4G 语音通话标准。"
    },
    "amr_wb": {
        "type": "audio",
        "parsed": (None, "amr_wb"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int16"],
        "sample_rate": [16000],     # 固定 16kHz，ffmpeg 未标注
        "sample_fmt": ["s16p"],
        "channel": [1],             # 只支持单声道，ffmpeg 未标注
        "licensor": "MPEG LA",
        "features": "Adaptive Multi-Rate Wideband，高清语音质量，VoIP、微信语音、VoLTE 通话编码。"
    },
    "flac": {
        "type": "audio",
        "parsed": (None, "flac"),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["int24"],
        "sample_rate": (1, 655350),             # FLAC 支持 1Hz - 655350Hz，ffmpeg 未标注
        "sample_fmt": ["s32p", "s16p"],  
        "channel": [1, 2, 3, 4, 5, 6, 7, 8],    # FLAC 支持最多 8 个通道，ffmpeg 未标注
        "licensor": "free",
        "features": "Free Lossless Audio Codec，Hi-Res 音乐归档和发烧友母带存储的事实标准。"
    },
    "gsm": {
        "type": "audio",
        "parsed": (None, "gsm"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int16"],
        "sample_rate": [8000],      # 固定 8kHz，ffmpeg 未标注
        "sample_fmt": ["s16p"], 
        "channel": ["mono"],
        "licensor": "free",
        "features": "Global System for Mobile Communications，2G 时代语音，现仅用于极度压缩场景。"
    },
    "mp2": {
        "type": "audio",
        "parsed": (None, "mp2"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int16"],
        "sample_rate": [44100, 48000, 32000, 22050, 24000, 16000],
        "sample_fmt": ["s16p"], 
        "channel": ["mono", "stereo"],
        "licensor": "free",
        "features": "MPEG Audio Layer II，数字广播（DAB/DVB）和 DVD 标准，现已被 AAC 取代。"
    },
    "mp3": {
        "type": "audio",
        "parsed": (None, "mp3"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int32", "float32", "int16"],
        # Encoder libmp3lame [libmp3lame MP3 (MPEG audio layer 3)]:
        "sample_rate": [44100, 48000, 32000, 22050, 24000, 16000, 11025, 12000, 8000],
        "sample_fmt": [
            "int32",    # s32p，int32 + (C,T), 32-bit signed planar
            "float32",  # fltp，float32 + (C,T), 32-bit float planar
            "int16"     # s16p，int16 + (C,T), 16-bit signed planar
            ], 
        "channel": ["mono", "stereo"],
        "licensor": "free",
        "features": "MPEG Audio Layer III，专利 2017 年过期，消费级音乐分发的终极遗产格式。"
    },
    "opus": {
        "type": "audio",
        "parsed": (None, "opus"),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["int32"],
        "sample_rate": [48000],
        "sample_fmt": ["fltp"], 
        "channel": ["mono", "stereo"],
        "licensor": "free",
        "features": "Opus Interactive Audio Codec，WebRTC 和 VoIP 标准，现代流媒体首选。"
    },
    "pcm_s16le": {
        "type": "audio",
        "parsed": (None, "pcm_s16le"),
        "hifi": HifiLevel.STUDIO,
        "dtype": ["int16"],
        "sample_rate": None,        # 无限制，ffmpeg 未标注
        "sample_fmt": ["s16"], 
        "channel": None,            # 无限制，ffmpeg 未标注
        "licensor": "free",
        "features": "PCM 16-bit Little-Endian，CD 音质标准，专业录音棚内部处理格式。"
    },
    "pcm_s24le": {
        "type": "audio",
        "parsed": (None, "pcm_s24le"),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["int24"],
        "sample_rate": None,        # 无限制，ffmpeg 未标注
        "sample_fmt": ["s32"], 
        "channel": None,            # 无限制，ffmpeg 未标注
        "licensor": "free",
        "features": "PCM 24-bit Little-Endian，144dB 动态范围，适用于母带制作和影视后期。"
    },
    "pcm_s32le": {
        "type": "audio",
        "parsed": (None, "pcm_s32le"),
        "hifi": HifiLevel.MASTER,
        "dtype": ["int32"],
        "sample_rate": None,        # 无限制，ffmpeg 未标注
        "sample_fmt": ["s32"], 
        "channel": None,            # 无限制，ffmpeg 未标注
        "licensor": "free",
        "features": "PCM 32-bit Little-Endian，192dB 动态范围，音频计算中间格式。"
    },
    "vorbis": {
        "type": "audio",
        "parsed": (None, "vorbis"),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["int32"],
        "sample_rate": (8000, 192000),  # Vorbis 支持 8kHz - 192kHz，ffmpeg 未标注
        "sample_fmt": ["fltp"],
        "channel": (1, 255),            # 支持最多 255 个通道，ffmpeg 未标注
        "licensor": "free",
        "features": "Ogg Vorbis，Xiph.Org 开放有损编码，现已被 Opus 取代。"
    },
    "wavpack": {
        "type": "audio",
        "parsed": (None, "wavpack"),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["int24"],
        "sample_rate": (6000, 384000),  # WavPack 支持 6kHz - 384kHz，ffmpeg 未标注
        "sample_fmt": ["u8p", "s16p", "s32p", "fltp"], 
        "channel": (1, 256), # 支持最多 256 个通道，ffmpeg 未标注
        "licensor": "free",
        "features": "WavPack Hybrid Lossless，内置 MD5 校验和纠错码（ECC），适合长期归档。"
    },

    # ==================== 视觉+音频组合编解码器 ====================
    # 消费级组合
    "h264:aac": {
        "type": "combo",
        "parsed": ("h264", "aac"),
        "hifi": HifiLevel.CONSUMER,
        "licensor": "MPEG LA",
        "features": "H.264/AVC + AAC-LC，流媒体黄金标准，全平台硬解支持，企业商用需授权。"
    },
    "h264:mp3": {
        "type": "combo",
        "parsed": ("h264", "mp3"),
        "hifi": HifiLevel.CONSUMER,
        "licensor": "MPEG LA",
        "features": "H.264 + MP3，老旧设备兼容组合，仅用于极度兼容性场景。"
    },
    "mpeg4:mp3": {
        "type": "combo",
        "parsed": ("mpeg4", "mp3"),
        "hifi": HifiLevel.CONSUMER,
        "licensor": "MPEG LA",
        "features": "MPEG-4 Part 2 + MP3，21 世纪初遗产，仅用于考古和极度老旧设备回放。"
    },

    # 专业级组合
    "hevc:aac": {
        "type": "combo",
        "parsed": ("hevc", "aac"),
        "hifi": HifiLevel.PROFESSIONAL,
        "licensor": "MPEG LA",
        "features": "HEVC/H.265 + AAC，4K/8K 广播标准，现代电视、手机、专业设备主力。"
    },
    "av1:opus": {
        "type": "combo",
        "parsed": ("av1", "opus"),
        "hifi": HifiLevel.PROFESSIONAL,
        "licensor": "free",
        "features": "AV1 + Opus，开放免版税组合，YouTube、Netflix 主力编码。"
    },
    "vp9:opus": {
        "type": "combo",
        "parsed": ("vp9", "opus"),
        "hifi": HifiLevel.PROFESSIONAL,
        "licensor": "free",
        "features": "VP9 + Opus，WebM 标准组合，YouTube 4K 编码，开放生态。"
    },
    "h264:alac": {
        "type": "combo",
        "parsed": ("h264", "alac"),
        "hifi": HifiLevel.PROFESSIONAL,
        "licensor": "MPEG LA",
        "features": "H.264 + ALAC，高质量存储组合，Apple 生态无缝。"
    },

    # 工作室级组合
    "h264:flac": {
        "type": "combo",
        "parsed": ("h264", "flac"),
        "hifi": HifiLevel.STUDIO,
        "licensor": "MPEG LA",
        "features": "H.264 + FLAC，视频存档组合，适合独立制作和工作室预览。"
    },
    "hevc:flac": {
        "type": "combo",
        "parsed": ("hevc", "flac"),
        "hifi": HifiLevel.STUDIO,
        "licensor": "MPEG LA",
        "features": "HEVC + FLAC，4K 存档组合，适合专业工作室和独立电影人。"
    },
    
    # 存档级组合
    "ffv1:flac": {
        "type": "combo",
        "parsed": ("ffv1", "flac"),
        "hifi": HifiLevel.ARCHIVAL,
        "licensor": "free",
        "features": "FFV1 + FLAC，无损视频音频组合，适合长期存档和数字馆藏。"
    },
    "ffv1:pcm_s24le": {
        "type": "combo",
        "parsed": ("ffv1", "pcm_s24le"),
        "hifi": HifiLevel.ARCHIVAL,
        "licensor": "free",
        "features": "FFV1 + PCM 24bit，广播级母带存档，适合影视后期 ADR 素材归档。"
    },
    "av1:flac": {
        "type": "combo",
        "parsed": ("av1", "flac"),
        "hifi": HifiLevel.ARCHIVAL,
        "licensor": "free",
        "features": "AV1 + FLAC，开放免版税存档，适合 4K HDR 母带归档和博物馆数字化。"
    },
    
    # 母带级组合
    "rawvideo:pcm_s32le": {
        "type": "combo",
        "parsed": ("rawvideo", "pcm_s32le"),
        "hifi": HifiLevel.MASTER,
        "licensor": "free",
        "features": "RawVideo + PCM 32bit，未压缩最高质量组合，用于专业采集和科研成像。"
    },
    "cfhd:pcm_s24le": {
        "type": "combo",
        "parsed": ("cfhd", "pcm_s24le"),
        "hifi": HifiLevel.MASTER,
        "licensor": "free",
        "features": "CineForm + PCM 24bit，电影拍摄现场录制，适合现场 DIT 备份和 VFX 元素采集。"
    },
    "av1:pcm_s16le": {
        "type": "combo",
        "parsed": ("av1", "pcm_s16le"),
        "hifi": HifiLevel.STUDIO,
        "licensor": "free",
        "features": "Matroska 专用 AV1 + PCM 16bit，工作室级别，适合独立制作和教育视频。"
    },
    "ffv1:pcm_s32le": {
        "type": "combo",
        "parsed": ("ffv1", "pcm_s32le"),
        "hifi": HifiLevel.MASTER,
        "licensor": "free",
        "features": "Matroska 专用 FFV1 + PCM 32bit，终极质量组合，用于视效合成和 Archival Master。"
    },
}

# 媒体格式注册表
#    1、键名是 package，包括去掉.前缀的扩展名（如 mp4），或纯流式数据的协议（如 hls）
#    2、raw_type：本系统中特殊定义的 SEQUENCE 媒体类型，用于区分单帧图像和包含多帧数据的纯视觉数据封装。所以 package 中标注原始格式类型 raw_type。
#       当视频类型 package 指定单独封装视觉数据时 FormatInfo 中应转为 SEQUENCE；而 SEQUENCE 类型的图像格式在指定按单帧策略写入时，FormatInfo 中应转为 IMAGE。
#    3、extension：非空表示当前 package 是表达文件型 IO 的包装，扩展名就是 "." + package 名；
#       如果是 STREAM 类型的 package，extension 表达为 None。
#    4、container：图像、序列原始类型对应 pillow 库的 format；音频、视频原始类型对应 pyav（ffmpeg） 中的 muxer 名。
#       包括大小写格式都和相应后端名称规范严格对应。
#    5、codecs：标注 package 当前已经支持的所有 vcodec 或 acodec 或 v+a 组合。
#       可以直接对应 _REGISTERED_CODECS 字典中的键，而无需额外解析
#    6、alpha：单纯指 container 对 alpha 通道的支持性，实际格式是否支持还受到 vcodec 的影响
#    7、hifi：这里仅根据 codec 的枚举，是否支持 hifi 能力的编解码器作为判定条件，直接声明支持性。
#       具体 hifi 级别信息及具体的数据类型，需要解析为 FormatInfo 后，分别对 v\a 进一步到 _REGISTERED_CODECS 中查询
#    8、notes：对 package 的总述
_PACKAGING_FORMATS = {
    # 图像格式（静态图像）
    "bmp": {
        "raw_type": MediaType.IMAGE,
        "extension": ".bmp",
        "container": "BMP",
        "codecs": ["bmp"],
        "alpha": False,      # bmp 编解码器 alpha=False
        "hifi": False,
        "notes": "无损位图格式，文件较大，兼容性好。"
    },
    "exr": {
        "raw_type": MediaType.IMAGE,
        "extension": ".exr",
        "container": "EXR",
        "codecs": ["exr"],
        "alpha": True,       # exr 编解码器 alpha=True
        "hifi": True,
        "notes": "OpenEXR 高动态范围（HDR）图像格式，用于电影制作和专业渲染。"
    },
    "icns": {
        "raw_type": MediaType.IMAGE,
        "extension": ".icns",
        "container": "ICNS",
        "codecs": ["png"],
        "alpha": True,       # 使用 png 编码（alpha=True）
        "hifi": True,
        "notes": "Apple Icon Image format，macOS 应用图标容器，使用 PNG 编码支持透明度。"
    },
    "ico": {
        "raw_type": MediaType.IMAGE,
        "extension": ".ico",
        "container": "ICO",
        "codecs": ["png"],
        "alpha": True,       # 使用 png 编码（alpha=True）
        "hifi": True,
        "notes": "Windows Icon，图标容器格式，使用 PNG 编码支持透明度。"
    },
    "jfif": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jfif",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "JPEG File Interchange Format，跨平台兼容的消费级格式。"
    },
    "jif": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jif",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "非标准扩展名，通常视为 .jpeg 的别名。"
    },
    "jpe": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jpe",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "8.3 文件名时代的罕见缩写，与 .jpg/.jpeg 内容相同。"
    },
    "jpeg": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jpeg",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "Joint Photographic Experts Group 标准。"
    },
    "jpg": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jpg",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "JPEG 最常见缩写，事实标准扩展名。"
    },
    "j2c": {
        "raw_type": MediaType.IMAGE,
        "extension": ".j2c",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 原始码流别名，与 .j2k 字节级相同。"
    },
    "j2k": {
        "raw_type": MediaType.IMAGE,
        "extension": ".j2k",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 原始码流格式（Code Stream）。"
    },
    "jp2": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jp2",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 标准扩展名（JP2 Box 格式），档案馆数字化首选。"
    },
    "jpc": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jpc",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 原始码流别名，较少使用。"
    },
    "jpf": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jpf",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 官方别名，实际应用罕见。"
    },
    "jpx": {
        "raw_type": MediaType.IMAGE,
        "extension": ".jpx",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 高级扩展容器格式（JPX），支持多码流和透明度。"
    },
    "png": {
        "raw_type": MediaType.IMAGE,
        "extension": ".png",
        "container": "PNG",
        "codecs": ["png"],
        "alpha": True,       # png 编解码器 alpha=True
        "hifi": True,
        "notes": "Portable Network Graphics，支持完全透明度（alpha 通道）。"
    },
    "tif": {
        "raw_type": MediaType.IMAGE,
        "extension": ".tif",
        "container": "TIFF",
        "codecs": ["tiff"],
        "alpha": True,       # tiff 编解码器 alpha=True
        "hifi": True,
        "notes": "tiff 的 8.3 兼容命名版本，单帧图像专用。"
    },

    # 序列图像格式（动画/多帧）
    "apng": {
        "raw_type": MediaType.SEQUENCE,
        "extension": ".apng",
        "container": "PNG",
        "codecs": ["png"],
        "alpha": True,       # png 编解码器 alpha=True
        "hifi": True,
        "notes": "Animated Portable Network Graphics，支持 alpha 的动画格式。"
    },
    "avif": {
        "raw_type": MediaType.SEQUENCE,
        "extension": ".avif",
        "container": "AVIF",
        "codecs": ["av1"],
        "alpha": True,       # av1 编解码器 alpha=True
        "hifi": True,
        "notes": "基于 AV1 的高效图像格式，支持动画、HDR 和 alpha 通道。"
    },
    "gif": {
        "raw_type": MediaType.SEQUENCE,
        "extension": ".gif",
        "container": "GIF",
        "codecs": ["gif"],
        "alpha": False,      # gif 编解码器 alpha=False（仅透明索引）
        "hifi": False,
        "notes": "支持动画的序列格式，颜色数有限（最多 256色），仅支持透明索引。"
    },
    "tiff": {
        "raw_type": MediaType.SEQUENCE,
        "extension": ".tiff",
        "container": "TIFF",
        "codecs": ["tiff"],
        "alpha": True,       # tiff 编解码器 alpha=True
        "hifi": True,
        "notes": "Tagged Image File Format，支持多页、多层、Tile 分块，专业印刷标准。"
    },
    "webp": {
        "raw_type": MediaType.SEQUENCE,
        "extension": ".webp",
        "container": "WebP",
        "codecs": ["webp"],
        "alpha": True,       # webp 编解码器 alpha=True
        "hifi": True,
        "notes": "Google WebP，支持有损/无损压缩和透明度（alpha 通道）。"
    },

    # 音频格式
    "ape": {
        "raw_type": MediaType.AUDIO,
        "extension": ".ape",
        "container": "ape",
        "codecs": ["ape"],
        "alpha": False,
        "hifi": True,
        "notes": "无损音频压缩格式，压缩率高但兼容性一般。"
    },
    "flac": {
        "raw_type": MediaType.AUDIO,
        "extension": ".flac",
        "container": "flac",
        "codecs": ["flac"],
        "alpha": False,
        "hifi": True,
        "notes": "开源无损音频格式，音质与原始文件一致。"
    },
    "gsm": {
        "raw_type": MediaType.AUDIO,
        "extension": ".gsm",
        "container": "gsm",
        "codecs": ["gsm"],
        "alpha": False,
        "hifi": True,
        "notes": "电话音频压缩格式，适用于语音通信。"
    },
    "m4a": {
        "raw_type": MediaType.AUDIO,
        "extension": ".m4a",
        "container": "mov",
        "codecs": ["alac", "aac"],
        "alpha": False,
        "hifi": True,
        "notes": "通常封装 AAC 或 ALAC 音频，广泛用于苹果设备。"
    },
    "mp2": {
        "raw_type": MediaType.AUDIO,
        "extension": ".mp2",
        "container": "mp2",
        "codecs": ["mp2"],
        "alpha": False,
        "hifi": True,
        "notes": "MP2 (MPEG audio layer 2)，数字广播和 DVD 音频。"
    },
    "mp3": {
        "raw_type": MediaType.AUDIO,
        "extension": ".mp3",
        "container": "mp3",
        "codecs": ["mp3"],
        "alpha": False,
        "hifi": True,
        "notes": "MP3 (MPEG audio layer 3)，兼容性极佳但效率低于现代编码器。"
    },
    "ogg": {
        "raw_type": MediaType.AUDIO,
        "extension": ".ogg",
        "container": "ogg",
        "codecs": ["opus", "vorbis"],
        "alpha": False,
        "hifi": True,
        "notes": "Ogg Vorbis/Opus 容器，Xiph.Org 开放格式。"
    },
    "wav": {
        "raw_type": MediaType.AUDIO,
        "extension": ".wav",
        "container": "wav",
        "codecs": ["pcm_s16le", "pcm_s32le", "pcm_s24le"],
        "alpha": False,
        "hifi": True,
        "notes": "无损音频格式，通常为 PCM 编码。"
    },
    "wv": {
        "raw_type": MediaType.AUDIO,
        "extension": ".wv",
        "container": "wv",
        "codecs": ["wavpack"],
        "alpha": False,
        "hifi": True,
        "notes": "raw WavPack，混合无损压缩格式。"
    },
    "3gp": {
        "raw_type": MediaType.AUDIO,
        "extension": ".3gp",
        "container": "3gp",
        "codecs": ["amr_nb", "amr-wb"],
        "alpha": False,
        "hifi": True,
        "notes": "移动设备音频容器，支持 AMR 编码。"
    },

    # 视频容器格式
    "mp4": {
        "raw_type": MediaType.VIDEO,
        "extension": ".mp4",
        "container": "mp4",
        "codecs": ["h264:aac", "hevc:aac", "h264", "hevc"],
        "alpha": False,      # 默认组合 h264:aac 和 hevc:aac 中视频编码支持 alpha，但 MP4 容器在实际应用中较少使用 alpha
        "hifi": True,
        "notes": "MPEG-4 Part 14，通用多媒体容器。支持 H.264/HEVC 视频编码。"
    },
    "mkv": {
        "raw_type": MediaType.VIDEO,
        "extension": ".mkv",
        "container": "matroska",
        "codecs": [
            "av1:opus", "av1:flac", "av1:pcm_s16le", "av1:pcm_s24le", "av1:pcm_s32le", 
            "ffv1:pcm_s32le", "ffv1:pcm_s24le", "ffv1:pcm_s16le", "ffv1:flac", 
            "vp9:opus", "vp9:mp3", 
            "h264:aac", "h264:alac", 
            "hevc:aac", "hevc:alac",
            "av1", "ffv1", "vp9", "h264", "hevc",
        ],
        "alpha": True,       # 包含 av1, ffv1, vp9, h264, hevc 等支持 alpha 的编解码器
        "hifi": True,
        "notes": "Matroska 开放标准万能容器，支持多轨道、字幕和 alpha 通道。"
    },
    "webm": {
        "raw_type": MediaType.VIDEO,
        "extension": ".webm",
        "container": "webm",
        "codecs": ["vp9:opus", "av1:opus", "vp9", "av1"],
        "alpha": True,       # vp9 和 av1 编解码器 alpha=True
        "hifi": True,
        "notes": "Matroska 的子集，支持 VP9/AV1 视频编码和 alpha 通道。"
    },
    "mxf": {
        "raw_type": MediaType.VIDEO,
        "extension": ".mxf",
        "container": "mxf",
        "codecs": ["cfhd:flac"],
        "alpha": True,       # cfhd 编解码器 alpha=True
        "hifi": True,
        "notes": "MXF (Material eXchange Format)，专业视频格式，支持 alpha 通道。"
    },
    "nut": {
        "raw_type": MediaType.VIDEO,
        "extension": ".nut",
        "container": "nut",
        "codecs": ["rawvideo:pcm_s16le", "rawvideo:pcm_s24le", "rawvideo:pcm_s32le", "pcm_s16le", "pcm_s24le", "pcm_s32le"],
        "alpha": True,       # rawvideo 编解码器 alpha=True
        "hifi": True,
        "notes": "开放的多媒体容器，支持原始视频/音频编码和 alpha 通道。"
    },
    "mov": {
        "raw_type": MediaType.VIDEO,
        "extension": ".mov",
        "container": "mov",
        "codecs": ["h264:aac", "hevc:aac", "h264", "hevc"],
        "alpha": True,       # h264 和 hevc 编解码器 alpha=True
        "hifi": True,
        "notes": "QuickTime / MOV，苹果公司的多媒体容器，支持 alpha 通道。"
    },
    "ts": {
        "raw_type": MediaType.VIDEO,
        "extension": ".ts",
        "container": "mpegts",
        "codecs": ["h264:aac"],
        "alpha": False,      # MPEG-TS 主要用于广播，较少使用 alpha 通道
        "hifi": True,
        "notes": "MPEG Transport Stream，流媒体容器，用于数字电视广播。"
    },
    "avi": {
        "raw_type": MediaType.VIDEO,
        "extension": ".avi",
        "container": "avi",
        "codecs": ["mpeg4:mp3"],
        "alpha": True,       # mpeg4 编解码器 alpha=True
        "hifi": False,
        "notes": "AVI (Audio Video Interleaved)，老旧容器但支持 alpha 通道。"
    },

    # 流式视频容器（不支持文件封装）
    "dash": {
        "raw_type": MediaType.STREAM,
        "extension": None,
        "container": "dash",
        "codecs": ["h264:aac", "hevc:aac", "av1:opus", "vp9:opus"],
        "hifi": False,
        "alpha": True,  # av1/vp9 支持 alpha
        "notes": "MPEG-DASH 自适应流媒体协议，支持 alpha 通道的视频流。"
    },
    "hls": {
        "raw_type": MediaType.STREAM,
        "extension": None,
        "container": "hls",
        "codecs": ["h264:aac", "hevc:aac", "h264:mp3"],
        "hifi": False,
        "alpha": False,
        "notes": "HTTP Live Streaming，苹果公司的直播协议，alpha 支持有限。"
    },
    "mpegts": {
        "raw_type": MediaType.STREAM,
        "extension": None,
        "container": "mpegts",
        "codecs": ["h264:aac", "mpeg2:mp2", "h264:mp3", "hevc:aac"],
        "hifi": False,
        "alpha": False,  # 广播标准，不支持 alpha
        "notes": "MPEG Transport Stream，数字电视广播实时传输标准。"
    },
    "rtp": {
        "raw_type": MediaType.STREAM,
        "extension": None,
        "container": "rtp",
        "codecs": ["h264:aac", "opus", "vp9:opus", "mpeg4:mp3", "pcm_s16le"],
        "hifi": False,
        "alpha": True,  # vp9 支持 alpha
        "notes": "Real-time Transport Protocol，实时音视频传输协议，支持 alpha（vp9）。"
    },
    "rtsp": {
        "raw_type": MediaType.STREAM,
        "extension": None,
        "container": "rtsp",
        "codecs": ["h264:aac", "hevc:aac", "mpeg4:mp3"],
        "hifi": False,
        "alpha": True,  # hevc 支持 alpha
        "notes": "Real Time Streaming Protocol，流媒体控制协议，支持 alpha 通道的编码传输。"
    }
}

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
        import av  # 延迟导入，避免区域1的循环依赖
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
BASE_FORMAT_PRESET = {
    "alpha": False,
    "min_hifi": HifiLevel.CONSUMER.value,
    "max_hifi": HifiLevel.PROFESSIONAL.value,
    "free": None  # 不限制授权类型
}

# ✅ 服务启动时构建带预计算字段的元数据缓存
def _build_formats_metadata_cache() -> Dict[str, Dict[str, Dict[str, Any]]]:
    """
    构建快速查询缓存，预计算元数据字段（移除 base）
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
                if codec in _SUPPORTED_VIDEO_ENCODER:
                    codec_info = _REGISTERED_CODECS[codec]
                    cache[mt_key][fmt_key] = {
                        'alpha': codec_info['alpha'],
                        'hifi': codec_info['hifi'].value,
                        'free': codec_info['licensor'] == 'free',
                    }
                    
        elif raw_type == MediaType.AUDIO:
            for codec in info['codecs']:
                if codec in _SUPPORTED_AUDIO_ENCODER:
                    fmt_key = f"{container}:{codec}"
                    codec_info = _REGISTERED_CODECS[codec]
                    cache[mt_key][fmt_key] = {
                        'alpha': False,
                        'hifi': codec_info['hifi'].value,
                        'free': codec_info['licensor'] == 'free',
                    }
                    
        elif raw_type == MediaType.VIDEO:
            for combo_codec in info['codecs']:
                if ':' in combo_codec:
                    fmt_key = f"{container}:{combo_codec}"
                    combo_info = _REGISTERED_CODECS[combo_codec]
                    vcodec, acodec = combo_info['parsed']
                    v_info = _REGISTERED_CODECS[vcodec]
                    a_info = _REGISTERED_CODECS[acodec]
                    
                    cache[mt_key][fmt_key] = {
                        'alpha': v_info['alpha'],
                        'hifi': combo_info['hifi'].value,
                        'free': (v_info['licensor'] == 'free' and a_info['licensor'] == 'free'),
                    }
                    
        elif raw_type == MediaType.STREAM:
            for codec in info['codecs']:
                fmt_key = f"{container}:{codec}"
                if ':' in codec:  # 组合
                    combo_info = _REGISTERED_CODECS[codec]
                    vcodec, acodec = combo_info['parsed']
                    v_info = _REGISTERED_CODECS[vcodec]
                    a_info = _REGISTERED_CODECS[acodec]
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
    支持格式：
    - "png" → IMAGE, package=png, container=PNG, visual_codec=png
    - "mp4:h264:aac" → VIDEO, package=mp4, container=mp4, visual_codec=h264, audio_codec=aac
    - "webm:vp9:opus" → VIDEO, package=webm, container=webm, visual_codec=vp9, audio_codec=opus
    
    Args:
        format_str: 格式字符串，如 "png", "mp4:h264:aac"
        
    Returns:
        FormatInfo 对象
        
    Raises:
        ValueError: 格式字符串无效
    """
    parts = format_str.split(':')
    if not parts:
        raise ValueError("Format string cannot be empty")
    
    package = parts[0]
    
    # 检查 package 是否在注册表中
    if package not in _PACKAGING_FORMATS:
        # 尝试查找别名或支持的扩展名
        # 简化实现：直接报错
        raise ValueError(f"Unsupported package: '{package}'")
    
    format_info = _PACKAGING_FORMATS[package]
    raw_type = format_info['raw_type']
    container = format_info['container']
    
    visual_codec = ""
    audio_codec = ""
    
    if raw_type == MediaType.IMAGE:
        # 图像格式：只有一个编解码器
        visual_codec = format_info['codecs'][0]
    elif raw_type == MediaType.SEQUENCE:
        # 序列格式：默认使用第一个视频编解码器
        # 如果有显式指定，使用指定的
        visual_codec = format_info['codecs'][0] if len(parts) < 2 else parts[1]
        if visual_codec not in format_info['codecs']:
            raise ValueError(f"Codec '{visual_codec}' not supported for {package}")
    elif raw_type == MediaType.AUDIO:
        # 音频格式：只有一个编解码器（或列表）
        audio_codec = format_info['codecs'][0] if len(parts) < 2 else parts[1]
        if audio_codec not in format_info['codecs']:
            raise ValueError(f"Codec '{audio_codec}' not supported for {package}")
    elif raw_type == MediaType.VIDEO:
        # 视频格式：需要组合编解码器
        if len(parts) >= 3:
            # 显式指定：package:vcodec:acodec
            visual_codec = parts[1]
            audio_codec = parts[2]
            combo_key = f"{visual_codec}:{audio_codec}"
            if combo_key not in format_info['codecs']:
                # 检查是否支持单独指定
                if visual_codec not in [c for c in format_info['codecs'] if ':' not in c]:
                    raise ValueError(f"Video codec '{visual_codec}' not supported for {package}")
                if audio_codec not in [c for c in format_info['codecs'] if ':' not in c]:
                    raise ValueError(f"Audio codec '{audio_codec}' not supported for {package}")
        else:
            # 使用默认组合
            # 查找第一个组合编解码器
            combo_codecs = [c for c in format_info['codecs'] if ':' in c]
            if combo_codecs:
                default_combo = combo_codecs[0]
                visual_codec, audio_codec = default_combo.split(':', 1)
            else:
                raise ValueError(f"No default codec combination found for {package}")
    elif raw_type == MediaType.STREAM:
        # 流格式：类似视频格式
        if len(parts) >= 3:
            visual_codec = parts[1]
            audio_codec = parts[2]
        else:
            # 使用默认
            combo_codecs = [c for c in format_info['codecs'] if ':' in c]
            if combo_codecs:
                default_combo = combo_codecs[0]
                visual_codec, audio_codec = default_combo.split(':', 1)
    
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


# ==========================================
# 区域 3: core/cache - 缓存管理（线程/进程安全）
# 职责：LRUCache、NodeLocalCache、全局缓存访问点
# ==========================================

import os
import threading
from collections import OrderedDict
from typing import TypeVar, Generic, Optional, Tuple

T = TypeVar("T")

class LRUCache(Generic[T]):
    """线程安全 LRU 缓存"""
    
    def __init__(self, maxsize: int = 128, name: str = "cache"):
        self.maxsize = maxsize
        self.name = name
        self._cache = OrderedDict()
        self._lock = threading.RLock()  # ✅ 可重入锁
        self.stats = {"hits": 0, "misses": 0}

    def get(self, key: str) -> Optional[T]:
        with self._lock:
            if key in self._cache:
                self.stats["hits"] += 1
                self._cache.move_to_end(key)
                return self._cache[key]
            self.stats["misses"] += 1
        return None

    def set(self, key: str, value: T) -> None:
        with self._lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > self.maxsize:
                self._cache.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

class NodeLocalCache:
    """
    节点本地缓存（进程级隔离，同一节点内任务共享）
    适用于：GPU 节点单业务串行/并行任务
    不适用于：跨节点分布式（需外部 cache 如 Redis）
    """
    def __init__(self):
        self._caches_by_pid = {}  # pid → {name → LRUCache}

    def get(self, name: str, maxsize: int = 128) -> LRUCache:
        pid = os.getpid()  # ✅ 实时取，支持 fork
        caches = self._caches_by_pid.setdefault(pid, {})
        if name not in caches:
            caches[name] = LRUCache(maxsize=maxsize, name=name)
        return caches[name]

# 全局访问点（进程隔离）
_process_cache = NodeLocalCache()

def get_read_cache() -> LRUCache:
    return _process_cache.get("read_task", maxsize=64)

def get_write_cache() -> LRUCache:
    return _process_cache.get("write_task", maxsize=64)

def get_hifi_cache() -> LRUCache:
    return _process_cache.get("hifi_info", maxsize=128)

def get_path_plan_cache() -> LRUCache:
    return _process_cache.get("path_plan", maxsize=128)

def get_params_cache() -> LRUCache:
    return _process_cache.get("write_params", maxsize=128)

def get_batch_cache() -> LRUCache:
    return _process_cache.get("batch_info", maxsize=32)

def estimate_memory_mb(shape: Tuple[int, ...], dtype: np.dtype) -> float:
    """
    估算数组内存占用（MB）
    支持视觉 (N,H,W,C) 和音频 (N,C,L)
    """
    itemsize = dtype.itemsize
    elements = np.prod(shape, dtype=np.int64)
    return (elements * itemsize) / (1024 ** 2)


# ==========================================
# 区域 0: core/__init__ - 顶层导出
# 职责：声明子包版本及提供暴露接口
# ==========================================
"""
OmniMediaIO Core 包
拆分设计：各子模块独立导入，无循环依赖
"""
from .types import *          # 零依赖层
from .cache import *          # 纯工具层
from .registry import *       # 依赖types

__version__ = "0.0.1"
__all__ = [
    # 类型系统
    "MediaTensor", "MediaType", "FormatInfo", "HifiLevel", "MemoryLayout",
    "SUPPORTED_DTYPES", "HIFI_DTYPES", "NormalizedDtype",

    # 格式查询
    "query_formats",
    "get_base_image_formats", "get_alpha_image_formats", "get_hdr_image_formats",
    "get_free_formats", "get_common_formats",
    "get_alpha_video_formats", "get_alpha_sequence_formats",
    "get_base_video_formats", "get_base_audio_formats",
    "get_supported_formats",
    "IMAGE_FORMATS", "SEQUENCE_FORMATS", "AUDIO_FORMATS", "VIDEO_FORMATS", "STREAM_FORMATS",
    "BASE_FORMAT_PRESET",  # 导出预设配置供应用层参考
    
    # 格式解析
    "parse_format",
    
    # 缓存管理
    "LRUCache", "NodeLocalCache",
    "get_read_cache", "get_write_cache", "get_hifi_cache",
    "get_path_plan_cache", "get_params_cache", "get_batch_cache",
    "estimate_memory_mb",
]

# 可选：懒加载模式提示
print(f"✅ OmniMediaIO Core 模块加载完成 | 支持格式总数: {len(get_supported_formats())}")