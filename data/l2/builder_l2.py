#!/usr/bin/env python3
"""
L2 知识库构建脚本 V1.5
输入：codec_families, packaging_formats, video/audio codecs, pixel/sample formats
输出：符合 V1.5 规范的 l2_codec_registry_v1.5.0.json
"""
import json
import argparse
from pathlib import Path
from typing import Dict, Any, List
import sys

# 质量参数白名单（从 options 中提取）
QUALITY_PARAMS = {
    "visual": ["crf", "qp", "quality", "preset", "level", "profile"],
    "audio": ["bitrate", "qscale", "compression_level"]
}

# HifiLevel 枚举映射（假设你在 _REGISTERED_CODEC_FAMILIES 中定义了这些）
HIFI_LEVEL_MAP = {
    "HifiLevel.DISABLED": 0,
    "HifiLevel.CONSUMER": 1,
    "HifiLevel.PROFESSIONAL": 2,
    "HifiLevel.STUDIO": 3,
    "HifiLevel.ARCHIVAL": 4,
    "HifiLevel.MASTER": 5
}

class L2RegistryBuilder:
    def __init__(self, args):
        self.args = args
        self.l2 = {
            "version": "1.5.0",
            "codec_specs": {},
            "packaging_formats": {},
            "compress_quality_ranges": self._load_manual_config("manual_ranges.json"),
            "preset_for_crf": self._load_manual_config("preset_mappings.json"),
            "image_codec_tables": self._load_manual_config("image_codec_tables_seed.json"),
            "pixel_format_specs": {},
            "sample_format_specs": {}
        }
    
    def _load_manual_config(self, filename: str) -> Dict:
        """加载手动配置文件"""
        path = Path("config") / filename
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        print(f"⚠️  手动配置 {filename} 不存在，将生成空模板", file=sys.stderr)
        return {}
    
    def load_external_json(self, path: Path) -> Dict:
        """加载外部 JSON 文件"""
        if not path.exists():
            raise FileNotFoundError(f"必需文件不存在: {path}")
        return json.loads(path.read_text(encoding="utf-8"))
    
    def build_pixel_format_specs(self):
        """从 pixel_formats_v2.1.4.json 转换"""
        data = self.load_external_json(Path(self.args.pixel_formats))
        for name, spec in data.items():
            self.l2["pixel_format_specs"][name] = {
                "bit_depth": spec["bit_depth"],
                "channels": spec.get("channels", 3),
                "bpp": spec["bytes_per_pixel"] * 8,  # 转换为 bits per pixel
                "layout": spec["layout"],
                "subsampling": spec.get("subsampling", ""),
                "alpha": spec.get("is_alpha", False)
            }
        print(f"✅ 转换 {len(self.l2['pixel_format_specs'])} 个像素格式")
    
    def build_sample_format_specs(self):
        """从 sample_formats_v2.1.4.json 转换"""
        data = self.load_external_json(Path(self.args.sample_formats))
        for name, spec in data.items():
            self.l2["sample_format_specs"][name] = {
                "bit_depth": spec["bit_depth"],
                "bps": spec["bytes_per_sample"] * 8,  # 转换为 bits per sample
                "sample_mode": spec["sample_mode"],
                "layout": spec["layout"],
                "dynamic_range": spec.get("dynamic_range", 96.0)
            }
        print(f"✅ 转换 {len(self.l2['sample_format_specs'])} 个采样格式")
    
    def build_codec_specs(self):
        """从 codec_families 和 video/audio_codecs 提取"""
        # 动态加载用户提供的 Python 模块
        import importlib.util
        spec = importlib.util.spec_from_file_location("codec_data", self.args.codec_families)
        codec_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(codec_module)
        
        # 提取视觉编解码器
        for name, cfg in codec_module._REGISTERED_CODEC_FAMILIES.items():
            if cfg["type"] == "visual":
                self._build_visual_codec_spec(name, cfg)
            elif cfg["type"] == "audio":
                self._build_audio_codec_spec(name, cfg)
            elif cfg["type"] == "combo":
                self._build_combo_codec_spec(name, cfg)
        
        print(f"✅ 构建 {len(self.l2['codec_specs'])} 个编解码器规格")
    
    def _build_visual_codec_spec(self, name: str, cfg: Dict):
        """构建视觉编解码器规格"""
        spec = {
            "type": "video",
            "hifi_level": HIFI_LEVEL_MAP.get(str(cfg["hifi"]), 0),
            "supports_alpha": cfg.get("alpha", False),
            "implementations": {}
        }
        
        # 合并所有 encoder 的 pix_fmt
        if "encoder" in cfg:
            for impl_name, impl_cfg in cfg["encoder"].items():
                spec["implementations"][impl_name] = {
                    "is_hwaccel": impl_cfg.get("is_hwaccel", False),
                    "supported_pix_fmts": impl_cfg.get("pix_fmt", []),
                    "supported_dtypes": impl_cfg.get("dtype", ["uint8"]),
                    "max_bit_depth": max([fmt.get("bit_depth", 8) for fmt in impl_cfg.get("pix_fmt", [])], default=8)
                }
        
        self.l2["codec_specs"][name] = spec
    
    def _build_audio_codec_spec(self, name: str, cfg: Dict):
        """构建音频编解码器规格"""
        spec = {
            "type": "audio",
            "hifi_level": HIFI_LEVEL_MAP.get(str(cfg["hifi"]), 0),
            "implementations": {}
        }
        
        # 提取采样格式和采样率
        if "encoder" in cfg:
            for impl_name, impl_cfg in cfg["encoder"].items():
                spec["implementations"][impl_name] = {
                    "supported_sample_fmts": impl_cfg.get("sample_fmt", []),
                    "supported_sample_rates": impl_cfg.get("sample_rate", []),
                    "max_channels": max(impl_cfg.get("channel", [2]), default=2) if isinstance(impl_cfg.get("channel"), list) else impl_cfg.get("channel", [2])[-1]
                }
        
        self.l2["codec_specs"][name] = spec
    
    def _build_combo_codec_spec(self, name: str, cfg: Dict):
        """构建组合编解码器规格"""
        self.l2["codec_specs"][name] = {
            "type": "combo",
            "hifi_level": HIFI_LEVEL_MAP.get(str(cfg["hifi"]), 0),
            "video_codec": cfg["parsed"][0],
            "audio_codec": cfg["parsed"][1],
            "features": cfg.get("features", "")
        }
    
    def build_packaging_formats(self):
        """从 _PACKAGING_FORMATS 转换"""
        import importlib.util
        spec = importlib.util.spec_from_file_location("packaging_data", self.args.packaging_formats)
        packaging_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(packaging_module)
        
        # 加载 backends 手动配置
        backends = self._load_manual_config("manual_backends.json")
        
        for name, cfg in packaging_module._PACKAGING_FORMATS.items():
            self.l2["packaging_formats"][name] = {
                "media_type": cfg["media_type"].value if hasattr(cfg["media_type"], "value") else str(cfg["media_type"]),
                "extension": cfg["extension"],
                "container": cfg["container"],
                "supported_codecs": cfg["codecs"],
                "supports_alpha": cfg["alpha"],
                "backends": backends.get(name, "ffmpeg"),  # 默认 ffmpeg
                "notes": cfg.get("notes", "")
            }
        
        print(f"✅ 构建 {len(self.l2['packaging_formats'])} 个封装格式")
    
    def extract_quality_params(self):
        """从 video/audio_codecs 提取质量参数（生成建议配置）"""
        video_data = self.load_external_json(Path(self.args.video_codecs))
        audio_data = self.load_external_json(Path(self.args.audio_codecs))
        
        suggested = {"crf": {}, "quality": {}, "bitrate": {}}
        
        # 提取视频编码器参数
        for codec_name, codec_data in video_data.items():
            if "options" in codec_data:
                for param_name, param_cfg in codec_data["options"].items():
                    if param_name in QUALITY_PARAMS["visual"]:
                        if param_name == "crf":
                            suggested["crf"][codec_name] = {
                                "min": int(param_cfg["min"]),
                                "max": int(param_cfg["max"]),
                                "default": int(param_cfg["default"]) if param_cfg["default"] != -1 else 23
                            }
                        elif param_name == "qp":
                            suggested["quality"][codec_name] = {
                                "min": int(param_cfg["min"]),
                                "max": int(param_cfg["max"]),
                                "default": 23
                            }
        
        # 提取音频编码器参数
        for codec_name, codec_data in audio_data.items():
            if "options" in codec_data:
                for param_name, param_cfg in codec_data["options"].items():
                    if param_name in QUALITY_PARAMS["audio"]:
                        if param_name == "bitrate":
                            suggested["bitrate"][codec_name] = {
                                "min": 8000,
                                "max": 576000,
                                "default": 128000
                            }
        
        # 保存建议配置
        Path("config/suggested_ranges.json").write_text(
            json.dumps(suggested, indent=2), encoding="utf-8"
        )
        print("✅ 生成质量参数建议配置 -> config/suggested_ranges.json")
        print("⚠️  请人工审核后复制到 manual_ranges.json")
    
    def build(self):
        """执行完整构建流程"""
        print("🚀 开始构建 L2 知识库...")
        self.build_pixel_format_specs()
        self.build_sample_format_specs()
        self.build_codec_specs()
        self.build_packaging_formats()
        self.extract_quality_params()
        
        # 保存最终 L2
        output_path = Path(self.args.output)
        output_path.write_text(json.dumps(self.l2, indent=2), encoding="utf-8")
        print(f"✅ L2 知识库生成完成: {output_path}")
        print(f"📊 总计: {len(self.l2['codec_specs'])} 编解码器, {len(self.l2['packaging_formats'])} 封装格式")

def main():
    parser = argparse.ArgumentParser(description="构建 L2 知识库")
    parser.add_argument("--codec-families", required=True, help="codec_families.py 文件路径")
    parser.add_argument("--packaging-formats", required=True, help="packaging_formats.py 文件路径")
    parser.add_argument("--video-codecs", required=True, help="video_codecs_v3.1.0.json 路径")
    parser.add_argument("--audio-codecs", required=True, help="audio_codecs_v3.1.0.json 路径")
    parser.add_argument("--pixel-formats", required=True, help="pixel_formats_v2.1.4.json 路径")
    parser.add_argument("--sample-formats", required=True, help="sample_formats_v2.1.4.json 路径")
    parser.add_argument("--output", default="l2_codec_registry_v1.5.0.json", help="输出文件路径")
    
    args = parser.parse_args()
    
    try:
        builder = L2RegistryBuilder(args)
        builder.build()
    except Exception as e:
        print(f"❌ 构建失败: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()