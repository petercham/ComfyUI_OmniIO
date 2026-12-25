#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
信号（视觉像素 + 音频采样）格式字典生成器
改进：
1. 修复验证函数中遗留的 channels_range 引用
2. 优化 bit_depth 推断逻辑，消除重复判断
3. 增强 _infer_layout 模式匹配的准确性
4. 简化 _infer_plane_desc 中的冗余逻辑
5. 统一代码风格，提升可维护性
"""
import json
import os
import re
from typing import Dict, Any, List

VERSION = "v1.9.0"

# ==============================================================================
# 1. 视觉像素格式清单
# ==============================================================================
PIXEL_FORMAT_NAMES = [
    # YUV 8-bit
    "yuv420p", "yuvj420p", "yuva420p", "yuv422p", "yuvj422p", "yuva422p",
    "yuv444p", "yuvj444p", "yuva444p", "yuv440p", "yuv411p", "yuv410p",
    # YUV 9/10/12/14/16
    "yuv420p9le", "yuv422p9le", "yuv444p9le", "yuva420p9le", "yuva422p9le", "yuva444p9le",
    "yuv420p10le", "yuv422p10le", "yuv444p10le", "yuva420p10le", "yuva422p10le", "yuva444p10le",
    "yuv420p10be", "yuv422p10be", "yuv444p10be",
    "yuv420p12le", "yuv422p12le", "yuv444p12le", "yuva420p12le", "yuva422p12le", "yuva444p12le",
    "yuv420p12be", "yuv422p12be", "yuv444p12be",
    "yuv420p14le", "yuv422p14le", "yuv444p14le",
    "yuv420p16le", "yuv422p16le", "yuv444p16le", "yuva420p16le", "yuva422p16le", "yuva444p16le",
    "yuv420p16be", "yuv422p16be", "yuv444p16be",
    # 打包 YUV
    "yuyv422", "uyvy422", "y210", "v210",
    # 半平面
    "nv12", "nv21", "p010le", "p016le",
    # RGB 8-bit packed
    "rgb24", "rgba", "argb", "bgr24", "bgra", "abgr", "bgr0", "rgb0",
    # RGB 16-bit packed
    "rgb48le", "rgb48be", "rgba64le", "rgba64be", "bgr48le", "bgr48be", "bgra64le", "bgra64be",
    # RGB planar
    "gbrp", "gbrp9le", "gbrp10le", "gbrp12le", "gbrp14le", "gbrp16le",
    "gbrap", "gbrap10le", "gbrap12le", "gbrap14le", "gbrap16le",
    # RGB float
    "gbrpf32le", "gbrapf32le", "gbrpf64le", "gbrapf64le",
    "rgbf32le", "rgbf64le", "rgbaf32le", "rgbaf64le",
    # 灰度
    "gray", "gray8", "ya8", "gray9le", "gray10le", "gray12le", "gray14le",
    "gray16le", "gray16be", "ya16le", "ya16be", "grayf32le",
]

# ==============================================================================
# 2. 音频采样格式清单
# ==============================================================================
SAMPLE_FORMAT_NAMES = [
    # PCM 整数 - packed
    "u8", "s16le", "s16be", "s20le", "s20be", "s24le", "s24be", "s32le", "s32be", "s64le", "s64be",
    # 简称别称
    "s16", "s24", "s32",
    # PCM 整数 - planar
    "u8p", "s16p", "s20p", "s24p", "s32p", "s64p",
    # PCM 浮点 - packed
    "flt", "dbl",
    # PCM 浮点 - planar
    "fltp", "dblp",
]

# ==============================================================================
# 3. 字段顺序定义
# ==============================================================================
PIXEL_FIELD_ORDER = [
    "name", "bit_depth", "data_type", "layout", "color_mode", "channels",
    "subsampling", "planes", "endianness", "bytes_per_pixel", "plane_desc",
    "category", "family", "support_alpha", "description"
]

SAMPLE_FIELD_ORDER = [
    "name", "codec_type", "bit_depth", "data_type", "sample_rate_range",
    "layout", "plane_desc", "endianness", "description"
]

# ==============================================================================
# 4. 视觉像素格式手动覆写
# ==============================================================================
PIXEL_MANUAL_FORMATS: Dict[str, Dict[str, Any]] = {
    "yuvj420p": {"description": "JPEG颜色范围YUV 4:2:0 8-bit planar"},
    "yuv440p": {"plane_desc": ["Y full", "U half-height", "V half-height"], "description": "子采样规则：4:4:0"},
    "yuv411p": {"plane_desc": ["Y full", "U quarter-width", "V quarter-width"], "description": "子采样规则：4:1:1"},
    "yuv410p": {"plane_desc": ["Y full", "U quarter-width half-height", "V quarter-width half-height"], "description": "子采样规则：4:1:0"},

    "gbrp": {"color_mode": "GBR", "bit_depth": 8, "data_type": "uint8", "plane_desc": ["G full", "B full", "R full"]},
    "gbrap": {"color_mode": "GBRA", "bit_depth": 8, "data_type": "uint8", "plane_desc": ["G full", "B full", "R full", "A full"]},
    # 半平面 YUV
    "nv12": {"color_mode": "YUV", "subsampling": "4:2:0", "plane_desc": ["Y full", "UV half"], "bit_depth": 8, "data_type": "uint8"},
    "nv21": {"color_mode": "YUV", "subsampling": "4:2:0", "plane_desc": ["Y full", "VU half"], "bit_depth": 8, "data_type": "uint8"},
    "p010le": {"color_mode": "YUV", "subsampling": "4:2:0", "plane_desc": ["Y full", "UV half"], "bit_depth": 10, "data_type": "uint16"},
    "p016le": {"color_mode": "YUV", "subsampling": "4:2:0", "plane_desc": ["Y full", "UV half"], "bit_depth": 16, "data_type": "uint16"},
    
    # 打包 YUV
    "yuyv422": {"color_mode": "YUV", "subsampling": "4:2:2", "bit_depth": 8, "data_type": "uint8", "description": "YUYV422 8-bit packed"},
    "uyvy422": {"color_mode": "YUV", "subsampling": "4:2:2", "bit_depth": 8, "data_type": "uint8", "description": "UYVY422 8-bit packed"},
    "y210": {"color_mode": "YUV", "subsampling": "4:2:2", "bit_depth": 10, "data_type": "uint16", "description": "Y210 10-bit packed 4:2:2"},
    "v210": {"color_mode": "YUV", "subsampling": "4:2:2", "bit_depth": 10, "data_type": "uint16", "description": "V210 10-bit packed 4:2:2"},
}

# ==============================================================================
# 5. 音频采样格式手动覆写
# ==============================================================================
SAMPLE_MANUAL_FORMATS: Dict[str, Dict[str, Any]] = {
    # PCM 格式采样率范围
    "u8": {"codec_type": "PCM", "bit_depth": 8, "data_type": "uint8", "sample_rate_range": (1, 384000), "plane_desc": "时间帧内通道交错 (T,C)", "description": "Unsigned 8-bit PCM"},
    "s16le": {"codec_type": "PCM", "bit_depth": 16, "data_type": "int16", "sample_rate_range": (1, 192000), "endianness": "little", "plane_desc": "时间帧内通道交错 (T,C)"},
    "s16be": {"codec_type": "PCM", "bit_depth": 16, "data_type": "int16", "sample_rate_range": (1, 192000), "endianness": "big", "plane_desc": "时间帧内通道交错 (T,C)"},
    "s24le": {"codec_type": "PCM", "bit_depth": 24, "data_type": "int32", "sample_rate_range": (1, 192000), "endianness": "little", "plane_desc": "时间帧内通道交错 (T,C)"},
    "s24be": {"codec_type": "PCM", "bit_depth": 24, "data_type": "int32", "sample_rate_range": (1, 192000), "endianness": "big", "plane_desc": "时间帧内通道交错 (T,C)"},
    "s32le": {"codec_type": "PCM", "bit_depth": 32, "data_type": "int32", "sample_rate_range": (1, 192000), "endianness": "little", "plane_desc": "时间帧内通道交错 (T,C)"},
    "s32be": {"codec_type": "PCM", "bit_depth": 32, "data_type": "int32", "sample_rate_range": (1, 192000), "endianness": "big", "plane_desc": "时间帧内通道交错 (T,C)"},
    "s64le": {"codec_type": "PCM", "bit_depth": 64, "data_type": "int64", "sample_rate_range": (1, 192000), "endianness": "little", "plane_desc": "时间帧内通道交错 (T,C)"},
    "s64be": {"codec_type": "PCM", "bit_depth": 64, "data_type": "int64", "sample_rate_range": (1, 192000), "endianness": "big", "plane_desc": "时间帧内通道交错 (T,C)"},
    
    # Planar PCM
    "u8p": {"codec_type": "PCM", "bit_depth": 8, "data_type": "uint8", "sample_rate_range": (1, 384000), "layout": "planar", "plane_desc": "通道独立平面 (C,T)"},
    "s16p": {"codec_type": "PCM", "bit_depth": 16, "data_type": "int16", "sample_rate_range": (1, 192000), "layout": "planar", "plane_desc": "通道独立平面 (C,T)"},
    "s20p": {"codec_type": "PCM", "bit_depth": 20, "data_type": "int32", "sample_rate_range": (8000, 192000), "layout": "planar", "plane_desc": "通道独立平面 (C,T)"},
    "s24p": {"codec_type": "PCM", "bit_depth": 24, "data_type": "int32", "sample_rate_range": (8000, 192000), "layout": "planar", "plane_desc": "通道独立平面 (C,T)"},
    "s32p": {"codec_type": "PCM", "bit_depth": 32, "data_type": "int32", "sample_rate_range": (1, 192000), "layout": "planar", "plane_desc": "通道独立平面 (C,T)"},
    "s64p": {"codec_type": "PCM", "bit_depth": 64, "data_type": "int64", "sample_rate_range": (1, 192000), "layout": "planar", "plane_desc": "通道独立平面 (C,T)"},
    
    # 浮点 PCM
    "flt": {"codec_type": "Float", "bit_depth": 32, "data_type": "float32", "sample_rate_range": (1, 192000), "plane_desc": "时间帧内通道交错 (T,C)"},
    "dbl": {"codec_type": "Float", "bit_depth": 64, "data_type": "float64", "sample_rate_range": (1, 192000), "plane_desc": "时间帧内通道交错 (T,C)"},
    "fltp": {"codec_type": "Float", "bit_depth": 32, "data_type": "float32", "sample_rate_range": (1, 192000), "layout": "planar", "plane_desc": "通道独立平面 (C,T)"},
    "dblp": {"codec_type": "Float", "bit_depth": 64, "data_type": "float64", "sample_rate_range": (1, 192000), "layout": "planar", "plane_desc": "通道独立平面 (C,T)"},
}

# ==============================================================================
# 6. 视觉像素格式补全器
# ==============================================================================
class PixelFormatCompleter:
    DTYPE_MAP = {8: "uint8", 9: "uint16", 10: "uint16", 12: "uint16",
                 14: "uint16", 16: "uint16", 32: "float32", 64: "float64"}

    @classmethod
    def complete_signal_formats(cls, base: Dict[str, Dict]) -> Dict[str, Dict]:
        return {name: cls._complete_one(name, info.copy()) for name, info in base.items()}

    @classmethod
    def _complete_one(cls, name: str, info: Dict) -> Dict:
        if "name" not in info:
            info["name"] = name
            
        # 按依赖顺序调用
        cls._infer_bit_depth(info, name)
        cls._infer_data_type(info)
        cls._infer_layout(info)
        cls._infer_color_mode(info, name)
        cls._infer_channels(info)
        cls._infer_subsampling(info, name)
        cls._infer_planes(info)
        cls._infer_endianness(info)
        cls._calc_bytes_per_pixel(info)
        cls._infer_plane_desc(info, name)
        cls._infer_category(info)
        cls._infer_family(info)
        cls._infer_alpha(info)
        cls._gen_description(info, name)
        return info

    @staticmethod
    def _infer_bit_depth(info: Dict, fmt: str):
        if "bit_depth" in info:
            return
            
        low = fmt.lower()
        
        # 优先处理浮点格式
        if any(x in low for x in ["f32", "f64", "float"]):
            info["bit_depth"] = 64 if "f64" in low else 32
            return
        
        # 处理 48/64 位打包格式
        if any(x in low for x in ["48le", "48be"]):
            info["bit_depth"] = 16  # 48位 = 3通道 × 16位
            return

        if any(x in low for x in ["64le", "64be"]) and "float" not in low:
            info["bit_depth"] = 16  # 64位打包格式 = 4通道 × 16位
            return

        # 精确后缀匹配
        for depth, pts in {9: ("p9", "9le", "9be", "gray9"),
                          10: ("p10", "10le", "10be", "gray10"),
                          12: ("p12", "12le", "12be", "gray12"),
                          14: ("p14", "14le", "14be", "gray14"),
                          16: ("p16", "16le", "16be", "gray16"),
                          32: ("f32", "32le", "32be", "grayf32")}.items():
            if any(p in low for p in pts):
                info["bit_depth"] = depth
                return
                
        # 兜底数字匹配
        m = re.search(r'(\d+)(?:le|be)?$', low)
        if m:
            n = int(m.group(1))
            if n in {8, 9, 10, 12, 14, 16, 32, 64}:
                info["bit_depth"] = n
                return
                
        info["bit_depth"] = 8

    @staticmethod
    def _infer_data_type(info: Dict):
        if "data_type" in info:
            return
        info["data_type"] = PixelFormatCompleter.DTYPE_MAP.get(info["bit_depth"], "uint8")

    @staticmethod
    def _infer_layout(info: Dict):
        if "layout" in info:
            return
        n = info["name"].lower()
        if n.startswith("nv") or n in {"p010le", "p016le"}:
            info["layout"] = "semi-planar"
        elif any(x in n for x in ("yuyv", "uyvy", "y210", "v210")):
            info["layout"] = "packed"
        # ✅ 修复：移除 [a-z] 限制
        elif re.search(r'p\d', n) or n.endswith('p'):
            info["layout"] = "planar"
        else:
            info["layout"] = "packed"

    @staticmethod
    def _infer_color_mode(info: Dict, fmt: str):
        if "color_mode" in info:
            return
        low = fmt.lower()
        for pat, mode in (("yuva", "YUVA"), ("yuv", "YUV"), 
                          ("gbrap", "GBRA"), ("gbrp", "GBR"),
                          ("rgba", "RGBA"), ("bgra", "BGRA"),
                          ("argb", "ARGB"), ("abgr", "ABGR"),
                          ("rgb", "RGB"), ("bgr", "BGR"),
                          ("ya", "GrayA"), ("gray", "Gray")):
            if pat in low:
                info["color_mode"] = mode
                return
        info["color_mode"] = "unknown"

    @staticmethod
    def _infer_channels(info: Dict):
        if "channels" in info:
            return
        info["channels"] = {"YUV": 3, "YUVA": 4, "RGB": 3, "RGBA": 4, "BGR": 3, "BGRA": 4,
                            "ARGB": 4, "ABGR": 4, "GBR": 3, "GBRA": 4, "Gray": 1, "GrayA": 2}.get(info["color_mode"], 3)

    @staticmethod
    def _infer_subsampling(info: Dict, fmt: str):
        if "subsampling" in info:
            return
        low = fmt.lower()
        if low.startswith("nv") or low in {"p010le", "p016le"}:
            info["subsampling"] = "4:2:0"
            return
        if any(x in low for x in ("yuyv", "uyvy", "y210", "v210")):
            info["subsampling"] = "4:2:2"
            return
        for pat, sub in (("420", "4:2:0"), ("422", "4:2:2"), ("444", "4:4:4"),
                         ("440", "4:4:0"), ("411", "4:1:1"), ("410", "4:1:0")):
            if pat in low:
                info["subsampling"] = sub
                return
        info["subsampling"] = ""

    @staticmethod
    def _infer_planes(info: Dict):
        if "planes" in info:
            return
        lyt = info["layout"]
        ch = info["channels"]
        info["planes"] = ch if lyt == "planar" else (2 if lyt == "semi-planar" else 1)

    @staticmethod
    def _infer_endianness(info: Dict):
        if "endianness" in info:
            return
        n = info["name"].lower()
        d = info["bit_depth"]
        if n.endswith("be"):
            info["endianness"] = "big"
        elif n.endswith("le"):
            info["endianness"] = "little"
        elif d > 8:
            info["endianness"] = "little"
        else:
            info["endianness"] = ""

    @staticmethod
    def _calc_bytes_per_pixel(info: Dict):
        if "bytes_per_pixel" in info:
            return
            
        bd = info["bit_depth"]
        cm = info["color_mode"].lower()
        sub = info.get("subsampling", "")
        lyt = info["layout"]
        ch = info["channels"]
        bpc = bd / 8.0

        # 打包 YUV
        if lyt == "packed" and "yuv" in cm:
            name = info["name"].lower()
            if any(x in name for x in ("yuyv", "uyvy", "y210", "v210")):
                # 8 bits 的格式（"yuyv", "uyvy"）为 2.0，否则（"y210", "v210"）为 4.0
                info["bytes_per_pixel"] = (2.0 if bd == 8 else 4.0)
                return
        # planar/semi YUV
        if "yuv" in cm:
            m = {"4:2:0": 1.5, "4:2:2": 2.0, "4:4:4": 3.0, "4:4:0": 2.0,
                 "4:1:1": 1.5, "4:1:0": 1.25}.get(sub, 3.0)
            info["bytes_per_pixel"] = m * bpc
            return
        # 其余
        info["bytes_per_pixel"] = (ch * bd) / 8.0

    @staticmethod
    def _infer_plane_desc(info: Dict, fmt: str):
        if "plane_desc" in info:
            return
        lyt = info["layout"]
        if lyt == "packed":
            info["plane_desc"] = "像素内通道交错 (H,W,C)"
            return
        low = fmt.lower()
        sub = info.get("subsampling", "")
        ch = info["channels"]
        planes = info["planes"]
        if "yuv" in info["color_mode"].lower():
            if sub == "4:2:0":
                desc = ["Y full", "U half", "V half"]
            elif sub == "4:2:2":
                desc = ["Y full", "U half", "V half"]
            elif sub == "4:4:4":
                desc = ["Y full", "U full", "V full"]
            else:
                desc = [f"plane{i+1}" for i in range(planes)]
            if "yuva" in low or info.get("support_alpha"):
                if len(desc) == 3:
                    desc.append("A full")
                elif len(desc) > 3:
                    desc[3] = "A full"
            info["plane_desc"] = desc
            return
        if low.startswith("nv") or low in {"p010le", "p016le"}:
            info["plane_desc"] = ["Y full", ("VU half" if "nv21" in low else "UV half")]
            return
        if "gbrap" in low:
            info["plane_desc"] = ["G full", "B full", "R full", "A full"]
            return
        if "gbrp" in low:
            info["plane_desc"] = ["G full", "B full", "R full"]
            return
        info["plane_desc"] = [f"plane{i+1}" for i in range(planes)]

    @staticmethod
    def _infer_category(info: Dict):
        if "category" in info:
            return
        info["category"] = {"YUV": "YUV", "YUVA": "YUVA", "RGB": "RGB", "RGBA": "RGBA",
                            "BGR": "BGR", "BGRA": "BGRA", "ARGB": "ARGB", "ABGR": "ABGR",
                            "GBR": "GBR", "GBRA": "GBRA", "Gray": "Gray", "GrayA": "GrayA"}.get(
            info["color_mode"], "unknown")

    @staticmethod
    def _infer_alpha(info: Dict):
        if "support_alpha" in info:
            return
        name = info["name"].lower()
        mode = info["color_mode"]
        ch = info["channels"]
        info["support_alpha"] = any(x in name for x in ("yuva", "rgba", "bgra", "argb", "abgr", "gbrap", "ya")) or \
                                mode in {"YUVA", "RGBA", "BGRA", "ARGB", "ABGR", "GBRA", "GrayA"} or ch in {2, 4}

    @staticmethod
    def _gen_description(info: Dict, fmt: str):
        if "description" in info:
            return
            
        parts = [fmt.upper()]
        if info["color_mode"] != "unknown":
            parts.append(f"({info['color_mode']})")
        if info.get("subsampling"):
            parts.append(info["subsampling"])
        parts.append(f"{info['bit_depth']}-bit")
        parts.append(info["layout"])
        if info["endianness"] and info["bit_depth"] > 8:
            parts.append(f"({info['endianness']}-endian)")
        info["description"] = " ".join(parts)

    @staticmethod
    def _infer_family(info: Dict):
        if "family" in info:
            return
        lyt = info["layout"]
        bd = info["bit_depth"]
        dt = info["data_type"]
        if lyt == "planar":
            info["family"] = ("planar_float32" if dt == "float32" else
                              "planar_float64" if dt == "float64" else f"planar_{bd}bit")
        elif lyt == "semi-planar":
            info["family"] = f"semi_planar_{bd}bit"
        else:
            info["family"] = ("packed_float32" if dt == "float32" else
                              "packed_float64" if dt == "float64" else f"packed_{bd}bit")

# ==============================================================================
# 7. 音频采样格式补全器
# ==============================================================================
class AudioFormatCompleter:
    DTYPE_MAP = {8: "uint8", 16: "int16", 20: "int32", 24: "int32",
                 32: "int32", 64: "int64", "float32": "float32", "float64": "float64"}

    @classmethod
    def complete_signal_formats(cls, base: Dict[str, Dict]) -> Dict[str, Dict]:
        return {name: cls._complete_one(name, info.copy()) for name, info in base.items()}

    @classmethod
    def _complete_one(cls, name: str, info: Dict) -> Dict:
        if "name" not in info:
            info["name"] = name
            
        # 按依赖顺序调用
        cls._infer_codec_type(info, name)
        cls._infer_bit_depth(info, name)
        cls._infer_data_type(info, name)
        cls._infer_sample_rate_range(info, name)
        cls._infer_layout(info, name)
        cls._infer_plane_desc(info, name)
        cls._infer_endianness(info, name)
        cls._gen_description(info, name)
        return info

    @staticmethod
    def _infer_codec_type(info: Dict, fmt: str):
        if "codec_type" in info:
            return
            
        name = fmt.lower()
        
        # 浮点格式
        if any(x in name for x in ["flt", "dbl", "f32", "f64"]):
            info["codec_type"] = "Float"
            return
            
        # PCM 格式（整数）
        if any(x in name for x in ["u8", "s16", "s20", "s24", "s32", "s64"]):
            info["codec_type"] = "PCM"
            return
            
        # 默认 PCM
        info["codec_type"] = "PCM"

    @staticmethod
    def _infer_bit_depth(info: Dict, fmt: str):
        if "bit_depth" in info:
            return
            
        name = fmt.lower()
        patterns = {
            8: ["u8", "s8"],
            16: ["s16", "16"],
            20: ["s20", "20"],
            24: ["s24", "24"],
            32: ["s32", "flt", "f32", "32"],
            64: ["s64", "dbl", "f64", "64"]
        }
        
        for depth, pts in patterns.items():
            if any(p in name for p in pts):
                info["bit_depth"] = depth
                return
                
        info["bit_depth"] = 16

    @staticmethod
    def _infer_data_type(info: Dict, fmt: str):
        if "data_type" in info:
            return
            
        bd = info["bit_depth"]
        ctype = info["codec_type"]
        
        # 使用字符串类型名称
        if ctype == "Float":
            info["data_type"] = ("float32" if bd == 32 else "float64")
        else:
            # PCM 整数
            info["data_type"] = AudioFormatCompleter.DTYPE_MAP.get(bd, "int16")

    @staticmethod
    def _infer_sample_rate_range(info: Dict, fmt: str):
        if "sample_rate_range" in info:
            return
            
        info["sample_rate_range"] = (8000, 192000)

    @staticmethod
    def _infer_layout(info: Dict, fmt: str):
        if "layout" in info:
            return
            
        name = fmt.lower()
        
        # Planar 格式
        if name.endswith('p'):
            info["layout"] = "planar"
        else:
            info["layout"] = "packed"

    @staticmethod
    def _infer_plane_desc(info: Dict, fmt: str):
        """推断音频采样平面描述"""
        if "plane_desc" in info:
            return
            
        layout = info["layout"]
        if layout == "packed":
            info["plane_desc"] = "时间帧内通道交错 (T,C)"
        elif layout == "planar":
            info["plane_desc"] = "通道独立平面 (C,T)"
        else:
            info["plane_desc"] = "未知布局"

    @staticmethod
    def _infer_endianness(info: Dict, fmt: str):
        if "endianness" in info:
            return
            
        name = fmt.lower()
        
        if name.endswith("le"):
            info["endianness"] = "little"
        elif name.endswith("be"):
            info["endianness"] = "big"
        else:
            info["endianness"] = "little"

    @staticmethod
    def _gen_description(info: Dict, fmt: str):
        if "description" in info:
            return
            
        parts = [fmt.upper()]
        parts.append(f"({info['codec_type']})")
        
        if info["codec_type"] in ["PCM", "Float"]:
            parts.append(f"{info['bit_depth']}-bit")
            parts.append(info["layout"])
            if info["endianness"]:
                parts.append(f"({info['endianness']}-endian)")
        
        # 采样率范围
        sr_min, sr_max = info["sample_rate_range"]
        parts.append(f"SR:{sr_min/1000:.1f}k-{sr_max/1000:.1f}k")

        info["description"] = " ".join(parts)

# ==============================================================================
# 8. 构建函数
# ==============================================================================
def build_pixel_formats() -> Dict[str, Dict]:
    """构建视觉像素格式字典"""
    base = {name: {} for name in PIXEL_FORMAT_NAMES}
    for name, manual in PIXEL_MANUAL_FORMATS.items():
        if name in base:
            base[name].update(manual)
        else:
            print(f"⚠️ 警告: PIXEL_MANUAL_FORMATS 中的 '{name}' 未定义")
    return PixelFormatCompleter.complete_signal_formats(base)

def build_sample_formats() -> Dict[str, Dict]:
    """构建音频采样格式字典"""
    base = {name: {} for name in SAMPLE_FORMAT_NAMES}
    for name, manual in SAMPLE_MANUAL_FORMATS.items():
        if name in base:
            base[name].update(manual)
        else:
            print(f"⚠️ 警告: SAMPLE_MANUAL_FORMATS 中的 '{name}' 未定义")
    return AudioFormatCompleter.complete_signal_formats(base)

# ==============================================================================
# 9. JSON 导出工具
# ==============================================================================
def export_to_json(data: Dict[str, Dict], field_order: List[str], filepath: str):
    """按字段顺序导出为 JSON"""
    export = {}
    for name, info in data.items():
        export[name] = {}
        for field in field_order:
            if field in info:
                export[name][field] = info[field]
        
        # 添加额外字段
        for field, value in info.items():
            if field not in field_order:
                export[name][field] = value
    
    # 确保保存到脚本所在目录
    script_dir = os.path.dirname(os.path.abspath(__file__))
    full_path = os.path.join(script_dir, filepath)

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(export, f, indent=2, ensure_ascii=False)

# ==============================================================================
# 10. 验证函数
# ==============================================================================
def validate():
    print("=" * 70)
    print(f"v{VERSION} 验证结果")
    print("=" * 70)
    
    # 验证视觉像素格式
    pixel_formats = build_pixel_formats()
    print(f"\n📹 视觉像素格式: {len(pixel_formats)} 个")
    
    pixel_cases = [
        ("yuv420p", 1.5, "YUV", 8, "uint8"),
        ("nv12", 1.5, "YUV", 8, "uint8"),
        ("y210", 4.0, "YUV", 10, "uint16"),
        ("argb", 4.0, "ARGB", 8, "uint8"),
        ("grayf32le", 4.0, "Gray", 32, "float32"),
        ("yuv420p9le", 1.6875, "YUV", 9, "uint16"),  # 验证 planar + bit depth
        ("gbrp16le", 6.0, "GBR", 16, "uint16"),        # 验证 planar RGB
    ]
    
    pixel_errs = []
    for fmt, exp_bpp, exp_mode, exp_depth, exp_dtype in pixel_cases:
        info = pixel_formats.get(fmt)
        if not info:
            pixel_errs.append(f"缺失: {fmt}")
            continue
        act_bpp = info["bytes_per_pixel"]
        act_mode = info["color_mode"]
        act_depth = info["bit_depth"]
        act_dtype = info["data_type"]
        ok = (abs(act_bpp - exp_bpp) < 0.01 and act_mode == exp_mode and 
              act_depth == exp_depth and act_dtype == exp_dtype)
        if not ok:
            pixel_errs.append(f"{fmt}: BPP|Mode|Depth|DType 不符")

    # 验证音频采样格式
    sample_formats = build_sample_formats()
    print(f"\n🎵 音频采样格式: {len(sample_formats)} 个")

    sample_cases = [
        ("s16le", (1, 192000), "PCM", 16, "int16", "时间帧内通道交错 (T,C)"),
        ("fltp", (1, 192000), "Float", 32, "float32", "通道独立平面 (C,T)"),
    ]
    
    sample_errs = []
    for fmt, exp_sr, exp_ct, exp_bd, exp_dt, exp_pd in sample_cases:
        info = sample_formats.get(fmt)
        if not info:
            sample_errs.append(f"缺失: {fmt}")
            continue
        
        act_sr = info["sample_rate_range"]
        act_ct = info["codec_type"]
        act_bd = info.get("bit_depth")
        act_dt = info.get("data_type")
        act_pd = info.get("plane_desc")

        # 类型验证
        if not isinstance(act_sr, tuple):
            sample_errs.append(f"{fmt}: sample_rate_range 必须是元组")
            continue

        sr_ok = act_sr == exp_sr
        ct_ok = act_ct == exp_ct
        bd_ok = act_bd == exp_bd
        dt_ok = act_dt == exp_dt
        pd_ok = act_pd == exp_pd
        
        if not (sr_ok and ct_ok and bd_ok and dt_ok and pd_ok):
            sample_errs.append(f"{fmt}: SR={act_sr}, CT={act_ct}, BD={act_bd}, DT={act_dt}, PD={act_pd}")
    
    total_errs = len(pixel_errs) + len(sample_errs)
    print(f"\n📊 视觉像素错误: {len(pixel_errs)} | 音频采样错误: {len(sample_errs)}")
    if total_errs > 0:
        if pixel_errs:
            print("视觉像素错误详情:", pixel_errs)
        if sample_errs:
            print("音频采样错误详情:", sample_errs)
    
    return total_errs == 0

# ==============================================================================
# 11. JSON 导出工具
# ==============================================================================
def export_signal_formats():
    """导出所有信号格式到脚本所在目录"""
    print("\n📤 开始导出...")
    
    # 构建格式字典
    pixel_formats = build_pixel_formats()
    sample_formats = build_sample_formats()
    
    # 脚本所在目录
    script_dir = os.path.dirname(os.path.abspath(__file__))
    
    # 导出视觉像素格式
    pixel_path = os.path.join(script_dir, f"pixel_formats_{VERSION}.json")
    export_to_json(pixel_formats, PIXEL_FIELD_ORDER, pixel_path)
    print(f"✅ 已导出: {pixel_path}")
    
    # 导出音频采样格式
    sample_path = os.path.join(script_dir, f"sample_formats_{VERSION}.json")
    export_to_json(sample_formats, SAMPLE_FIELD_ORDER, sample_path)
    print(f"✅ 已导出: {sample_path}")
    
    # 合并导出
    signal_formats = {**pixel_formats, **sample_formats}
    all_path = os.path.join(script_dir, f"signal_formats_{VERSION}.json")
    
    # 按字段顺序重新组织
    sorted_signal_formats = {}
    for name, info in signal_formats.items():
        sorted_signal_formats[name] = {}
        field_order = PIXEL_FIELD_ORDER if name in pixel_formats else SAMPLE_FIELD_ORDER
        
        for field in field_order:
            if field in info:
                sorted_signal_formats[name][field] = info[field]
        
        for field, value in info.items():
            if field not in field_order:
                sorted_signal_formats[name][field] = value
    
    with open(all_path, "w", encoding="utf-8") as f:
        json.dump(sorted_signal_formats, f, indent=2, ensure_ascii=False)
    print(f"✅ 已导出: {all_path} (合并版)")

# ==============================================================================
# 12. 主程序
# ==============================================================================
if __name__ == "__main__":
    if validate():
        print("\n✅ 所有验证通过!")
        export_signal_formats()
    else:
        print("\n❌ 验证失败!")
        exit(1)