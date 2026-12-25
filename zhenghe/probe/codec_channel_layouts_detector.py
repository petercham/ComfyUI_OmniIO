#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
仅对 PyAV 可用「音频编码器」探测 layouts v9
- [FIX] 严格遵守提供的 AudioCodecContext 数据结构
- [FIX] 使用 ctx.layout (而不是 channel_layout)
- [FIX] 直接赋值标准布局名称字符串 (如 "stereo")
"""
import json
import subprocess
import re
import os
from typing import List, Dict
from pathlib import Path

import av
from av.codec.codec import UnknownCodecError

OUT_JSON = "codec_channel_layouts.json"

# ---------- 通用工具 ----------
def sorted_dict(d: Dict) -> Dict:
    return dict(sorted(d.items()))

# ---------- 1. 仅「PyAV 可写 + type==audio」编码器 ----------
def audio_encoders() -> List[str]:
    enc = []
    for name in sorted(av.codecs_available):
        try:
            codec = av.codec.Codec(name, "w")
        except UnknownCodecError:
            continue
        if codec.type == "audio":
            enc.append(name)
    return enc

# ---------- 2. ffmpeg 帮助行抓取 ----------
LAYOUT_RE = re.compile(r"Supported channel layouts:\s*(.+?)\s*$", re.I)

def ffmpeg_help_lines(kind: str, name: str) -> List[str]:
    try:
        txt = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-h", f"{kind}={name}"],
            stderr=subprocess.STDOUT, text=True
        )
        return [ln.strip() for ln in txt.splitlines() if ln.strip()]
    except Exception:
        return []

def parse_ffmpeg_layouts(lines: List[str]) -> List[str]:
    for ln in lines:
        m = LAYOUT_RE.search(ln)
        if m:
            return m.group(1).split()
    return []

# ---------- 3. 核心探测：使用 ctx.layout 属性 ----------

CANDIDATE_LAYOUT_NAMES = [
    "mono",
    "stereo",
    "2.1",
    "3.0",
    "3.0(back)",
    "4.0",
    "quad",
    "5.0",
    "5.0(side)",
    "5.1",
    "5.1(side)",
    "6.0",
    "6.0(front)",
    "hexagonal",
    "6.1",
    "6.1(back)",
    "6.1(front)",
    "7.0",
    "7.0(front)",
    "7.1",
    "7.1(wide-side)",
    "7.1(wide)",
    "octagonal"
]

print(f"[INIT] Using raw string layout names for ctx.layout (Total: {len(CANDIDATE_LAYOUT_NAMES)})")

def pick_rate(codec: av.codec.Codec):
    rates = codec.audio_rates
    return rates[-1] if rates else 48000

def av_probe(encoder: str, rate: int, supported_fmts: List) -> Dict[str, str]:
    ok = {}
    first_error = None
    
    # 1. 确定有效的 Format 对象
    target_fmt_obj = None
    if supported_fmts:
        for f in supported_fmts:
            if 'float' in f.name.lower():
                target_fmt_obj = f
                break
        if not target_fmt_obj:
            target_fmt_obj = supported_fmts[0]
    else:
        try:
            target_fmt_obj = av.AudioFormat('s16')
        except:
            return {}

    if not target_fmt_obj:
        return {}

    for layout_name in CANDIDATE_LAYOUT_NAMES:
        try:
            ctx = av.CodecContext.create(encoder, 'w')
            
            # [核心修复] 严格按照数据结构：使用 ctx.layout
            # 赋值标准字符串名称，让 PyAV 内部解析
            ctx.layout = layout_name
            
            ctx.sample_rate = rate
            ctx.format = target_fmt_obj
            
            # 尝试打开
            ctx.open()
            
            ok[layout_name] = True
            
        except Exception as e:
            if not first_error:
                first_error = e
            continue
            
    if not ok:
        print(f"  [FAIL] {encoder}: All layouts failed. Reason: {first_error}")
        
    return ok

# ---------- 4. 主流程 ----------
def main():
    result = {"ffmpeg_layouts": {}, "pass_layouts": {}, "no_layouts": {}}

    audio_enc = audio_encoders()
    print(f"PyAV 可用音频编码器: {len(audio_enc)} 款")

    for enc in audio_enc:
        # 4.1 ffmpeg 命令行抓 layouts
        lines = ffmpeg_help_lines("encoder", enc) or ffmpeg_help_lines("decoder", enc)
        ff_layouts = parse_ffmpeg_layouts(lines)

        # 4.2 暴力测试
        codec = av.codec.Codec(enc, "w")
        rate = pick_rate(codec)
        
        formats = codec.audio_formats
        passed_dict = av_probe(enc, rate, formats)
        passed_list = list(passed_dict.keys())

        # 4.3 归类
        if ff_layouts:
            result["ffmpeg_layouts"][enc] = {"layouts": ff_layouts, "type": "audio"}
        if passed_list:
            result["pass_layouts"][enc] = passed_list
        if not ff_layouts and not passed_list:
            result["no_layouts"][enc] = []

    # 4.4 字母序落盘
    final = {k: sorted_dict(v) for k, v in result.items()}
    Path(OUT_JSON).write_text(json.dumps(final, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n✅ 完成！ffmpeg_layouts={}, pass_layouts={}, no_layouts={}".format(
        len(final["ffmpeg_layouts"]),
        len(final["pass_layouts"]),
        len(final["no_layouts"]),
    ))
    print(f"结果 → {OUT_JSON}")

if __name__ == "__main__":
    main()
