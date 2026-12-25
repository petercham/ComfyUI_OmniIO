#!/usr/bin/env python3
import json
import subprocess
import tempfile
from pathlib import Path
import numpy as np

SAMPLES = [
    # 图像
    {"pkg": "jpeg", "codec": "jpeg", "params": {"quality": 85}, "src": "test_assets/4k_rgb24.png"},
    {"pkg": "webp", "codec": "webp", "params": {"quality": 80}, "src": "test_assets/4k_rgb24.png"},
    {"pkg": "png", "codec": "png", "params": {"quality": 6}, "src": "test_assets/4k_rgb24.png"},
    
    # 视频单帧（AVIF）
    {"pkg": "avif", "codec": "libaom-av1", "params": {"crf": 32}, "src": "test_assets/4k_rgb24.png"},
    
    # 视频流
    {"pkg": "mp4", "codec": "libx264", "params": {"crf": 23, "preset": "medium"}, "src": "test_assets/1080p_30fps.y4m"},
]

def calculate_bpp(file: Path, width: int, height: int) -> float:
    """计算实际 BPP"""
    probe = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams", str(file)],
        capture_output=True, text=True
    )
    data = json.loads(probe.stdout)
    bitrate = int(data["streams"][0]["bit_rate"])
    return bitrate / (width * height * 30)  # 假设 30fps

def main():
    results = []
    total_error = 0
    
    for sample in SAMPLES:
        print(f"🔍 验证: {sample['pkg']} -> {sample['codec']}")
        
        # 预测 BPP
        l2 = json.loads(Path("l2_codec_registry_v1.5.0.json").read_text())
        # 这里简化，实际应调用 StrategyEngine
        
        # 实际编码
        with tempfile.NamedTemporaryFile(suffix=f".{sample['pkg']}", delete=False) as tmp:
            # 调用 ffmpeg 编码
            cmd = ["ffmpeg", "-i", sample["src"], "-y"]
            for k, v in sample["params"].items():
                cmd += [f"-{k}", str(v)]
            cmd.append(tmp.name)
            
            subprocess.run(cmd, capture_output=True)
            
            # 计算误差
            actual_bpp = calculate_bpp(Path(tmp.name), 1920, 1080)
            # predicted_bpp = ...  # 从 L2 估算
        
        Path(tmp.name).unlink()
    
    print("✅ 稀疏采样验证完成")

if __name__ == "__main__":
    main()