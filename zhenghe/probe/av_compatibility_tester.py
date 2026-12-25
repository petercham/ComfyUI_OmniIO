#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 兼容性测试器 v104.2 (Debug增强版)
- [ADD] 增加 patch 生成日志，追踪到底发生了什么
"""

import sys
import os
import importlib
import json
import av
import io
import time
import subprocess
import socket
import atexit
from contextlib import redirect_stdout, redirect_stderr
from typing import Tuple, Optional, List, Dict

# ============================================================================
# 0. 标准头部
# ============================================================================

# [STD HEADER]
_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path: sys.path.insert(0, _parent_dir)
pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))

# ============================================================================
# 1. 核心逻辑部分
# ============================================================================

import av_codec_detector

NULL_PASSTHROUGH_ENCODERS = {'anull', 'vnull', 'rawvideo', 'wrapped_avframe'}
SKIP_DEMUX_CONTAINERS = {
    'crc', 'framecrc', 'framehash', 'framemd5', 'hash', 'md5', 'streamhash', 
    'mkvtimestamp_v2', 'null', 'data', 'asf_stream', 'rtp', 'rtp_mpegts', 'hls', 'dash',
    's16be', 's16le', 'u16be', 'u16le', 's24be', 's24le', 'u24be', 'u24le',
    's32be', 's32le', 'u32be', 'u32le', 'f32be', 'f32le', 'f64be', 'f64le',
    's8', 'u8', 'mulaw', 'alaw', 'sdl', 'spdif', 'aptx', 'aptx_hd', 'ac3', 'dts', 'eac3', 
    'truehd', 'mlp', 'g722', 'g726', 'g723_1', 'sbc', 'latm', 'mp2', 'dfpwm', 'vidc', 
    'opus', 'alac', 'ilbc', 'rawvideo', 'hevc', 'm4v', 'avs2', 'avs3', 'cavsvideo', 
    'mjpeg', 'h261', 'h263'
}

def _get_patch(container_name: str, encoder_name: str, encoder_type: str) -> Dict:
    """
    [CORE] 返回该组合“必须”的物理属性参数
    """
    patch = {}
    
    # [DEBUG] 追踪日志
    # print(f"[PATCH_TRACE] Getting patch for {container_name}:{encoder_name} ({encoder_type})", file=sys.stderr)

    if encoder_type == "video":
        # 1. 特殊古董编码器
        if encoder_name in ["a64multi", "a64multi5"]:
            patch.update({"format": "gray", "width": 320, "height": 200})
            print(f"[PATCH] Applied A64 Patch", file=sys.stderr)
            
        # 2. 专业格式编码器
        elif encoder_name == "libx264rgb":
            patch.update({"format": "gbrp"})
            print(f"[PATCH] Applied RGB Patch", file=sys.stderr)
            
        elif encoder_name == "mjpeg":
            patch.update({"format": "yuv420p"})
            print(f"[PATCH] Applied MJPEG Patch", file=sys.stderr)
            
        elif encoder_name in ["prores", "prores_aw", "prores_ks"]:
            patch.update({"format": "yuv422p"})
            print(f"[PATCH] Applied ProRes Patch", file=sys.stderr)
            
        elif encoder_name == "vc2":
            patch.update({"format": "yuv422p"})
            print(f"[PATCH] Applied VC2 Patch", file=sys.stderr)
            
        # 3. 硬件加速编码器
        elif encoder_name.endswith('_nvenc') or \
             encoder_name.endswith('_mf') or \
             encoder_name.endswith('_amf') or \
             encoder_name.endswith('_qsv'):
             patch.update({"bit_rate": 2000000})
             print(f"[PATCH] Applied HW Patch (bitrate=2M) for {encoder_name}", file=sys.stderr)

    elif encoder_type == "audio":
        if encoder_name == "libopus":
            patch.update({"layout": "stereo", "rate": 48000})
            print(f"[PATCH] Applied Opus Patch", file=sys.stderr)
    
    # [DEBUG] 如果 Patch 为空，也打印一下
    if not patch:
        # print(f"[PATCH] No special patch for {encoder_name}", file=sys.stderr)
        pass
    else:
        print(f"[PATCH] Final Patch Dict: {patch}", file=sys.stderr)
            
    return patch

def _apply_strategies(stream, container_name, hw_suffixes):
    """[STRATEGY] 仅在第二阶段调用"""
    is_hw_enc = any(stream.name.endswith(suffix) for suffix in hw_suffixes)
    if is_hw_enc:
        if stream.bit_rate is None or stream.bit_rate == 0:
            w = getattr(stream, 'width', 640)
            h = getattr(stream, 'height', 480)
            area = w * h
            if area <= 320 * 240: stream.bit_rate = 500000
            elif area <= 640 * 480: stream.bit_rate = 2000000
            elif area <= 1280 * 720: stream.bit_rate = 5000000
            else: stream.bit_rate = 8000000
        
        if container_name in ["rtp", "rtsp", "rtp_mpegts", "udp", "srt"]:
            if "nvenc" in stream.name:
                stream.options['tune'] = 'll'
                stream.options['zerolatency'] = '1'
            elif "qsv" in stream.name:
                if 'rc_mode' not in stream.options: stream.options['rc_mode'] = 'cbr'
            elif "_mf" in stream.name:
                if 'profile' not in stream.options: stream.options['profile'] = 'high'
                if 'rc' not in stream.options: stream.options['rc'] = 'cbr'

    if getattr(stream, 'gop_size', -1) == -1:
        try: stream.gop_size = 10
        except: pass

def _verify_mux_buffer(buffer: io.BytesIO) -> Tuple[bool, str]:
    buffer.seek(0)
    try:
        with av.open(buffer, mode='r') as container:
            for _ in container.demux(): break
        return True, ""
    except Exception as e:
        return False, f"Demux Fail: {str(e)[:60]}"

def test_single_pair_implementation(container_name, encoder_name, encoder_type, hw_suffixes, patch_config, mode="clean"):
    """[CORE] 实际测试执行单元"""
    base_patch = _get_patch(container_name, encoder_name, encoder_type)
    
    width = base_patch.get("width", 32)
    height = base_patch.get("height", 32)
    rate = base_patch.get("rate") 
    pixel_fmt = base_patch.get("format", "yuv420p")
    layout = base_patch.get("layout") 
    
    container_opts = {} 

    is_stream_ok = False
    is_write_ok = False
    is_demux_ok = False
    error_msg = ""
    actual_fmt = None

    try:
        buffer = io.BytesIO()
        with av.open(buffer, mode='w', format=container_name, options=container_opts) as container:
            stream = container.add_stream(encoder_name, rate=rate)
            is_stream_ok = True
            
            if encoder_type in ["video", "audio"]:
                try:
                    if encoder_type == "video":
                        stream.width = width
                        stream.height = height
                        
                        if "bit_rate" in base_patch:
                            stream.bit_rate = base_patch["bit_rate"]
                            print(f"[EXEC] Set bit_rate to {stream.bit_rate} (from patch)", file=sys.stderr)
                        
                        if mode == "full":
                            if rate is not None: stream.rate = rate
                            _apply_strategies(stream, container_name, hw_suffixes)
                            if patch_config:
                                if "thread_count" in patch_config: stream.thread_count = patch_config["thread_count"]
                                if "gop_size" in patch_config: stream.gop_size = patch_config["gop_size"]
                        
                        frame = av.VideoFrame(width=width, height=height, format=pixel_fmt)
                        for plane in frame.planes: plane.update(b'\x80' * plane.buffer_size)
                        
                        for packet in stream.encode(frame): container.mux(packet)
                        for packet in stream.encode(None): container.mux(packet)
                        
                    elif encoder_type == "audio":
                        if layout is not None: stream.layout = layout
                        if rate is not None: stream.rate = rate
                        else: stream.rate = 44100
                        if stream.layout is None: stream.layout = "stereo"
                        
                        if mode == "full":
                            _apply_strategies(stream, container_name, hw_suffixes)

                        frame = av.AudioFrame(layout=stream.layout, samples=1024)
                        frame.rate = stream.rate
                        for plane in frame.planes: plane.update(b'\x00' * plane.buffer_size)
                        for packet in stream.encode(frame): container.mux(packet)
                        for packet in stream.encode(None): container.mux(packet)
                    
                    is_write_ok = True
                    
                    try:
                        if encoder_type == "video":
                            pix_obj = getattr(stream, 'pix_fmt', None)
                            actual_fmt = str(pix_obj) if pix_obj else None
                    except: pass

                except Exception as e: error_msg = f"E/M failed: {e}"

            if encoder_type in ["subtitle", "unknown"]: 
                is_write_ok = True
                is_demux_ok = True
            container.close()
        
        if is_write_ok and encoder_type in ["video", "audio"]:
            if encoder_name in NULL_PASSTHROUGH_ENCODERS:
                is_demux_ok = True
            elif container_name in SKIP_DEMUX_CONTAINERS:
                is_demux_ok = True
            else:
                demux_ok, demux_err = _verify_mux_buffer(buffer)
                if demux_ok:
                    is_demux_ok = True
                else:
                    error_msg = demux_err

    except Exception as e: 
        error_msg = f"Init failed: {e}"
        if "Invalid argument" in str(e) or "ValueError" in str(e):
            raise

    return (container_name, encoder_name, encoder_type, is_stream_ok, is_stream_ok and is_write_ok, is_stream_ok and is_write_ok, error_msg, pixel_fmt, actual_fmt)


def test_single_pair(container_name, encoder_name, encoder_type, hw_suffixes, signal_format=None, patch_config=None):
    try:
        print(f"[EXEC] >>> Running Clean Mode for {encoder_name}", file=sys.stderr)
        return test_single_pair_implementation(
            container_name, encoder_name, encoder_type, hw_suffixes, patch_config, mode="clean"
        )
    except Exception as e:
        print(f"[EXEC] >>> Running Fallback Mode for {encoder_name} (Reason: {str(e)[:50]})", file=sys.stderr)
        try:
            return test_single_pair_implementation(
                container_name, encoder_name, encoder_type, hw_suffixes, patch_config, mode="full"
            )
        except Exception as e2:
            return (container_name, encoder_name, encoder_type, False, False, False, str(e2), None, None)


def test_container_with_all_encoders(container_name_to_test, hw_suffixes, patch_config=None):
    encoders_dict = av_codec_detector.get_encoders()
    results = []
    
    if container_name_to_test == "rtsp":
        print("[INFO] Skipping RTSP container test as requested.", file=sys.stderr, flush=True)
        return {"container": container_name_to_test, "tested_encoders": 0, "results": []}
    else:
        for enc_name, enc_obj in encoders_dict.items():
            if not isinstance(enc_obj, dict) or not enc_obj.get("is_encoder"): continue
            enc_type = enc_obj.get("type", "unknown")
            final_type = ("video" if "video" in enc_type.lower() else "audio" if "audio" in enc_type.lower() else "subtitle" if "subtitle" in enc_type.lower() else "unknown")
            
            # [DEBUG] 仅在调试模式下打印详细过程，否则太吵
            # print(f"[DEBUG] Testing {container_name_to_test}:{enc_name}...", file=sys.stderr)
            result = test_single_pair(container_name_to_test, enc_name, final_type, hw_suffixes, None, patch_config)
            results.append(result)
            
    return {"container": container_name_to_test, "tested_encoders": len(results), "results": results}


def test_single_encoder_formats(container_name, encoder_name, encoder_type, encoders_metadata, hw_suffixes, patch_config=None):
    return {"video_formats": {}, "audio_formats": {}}

# ============================================================================
# 2. CLI 接口部分
# ============================================================================

def _parse_patch_args(cli_args):
    patch = {}
    i = 0
    int_keys = {'width', 'height', 'rate', 'bit_rate', 'gop_size', 'thread_count', 'b_frames'}
    while i < len(cli_args):
        arg = cli_args[i]
        if arg.startswith("-"):
            key = arg.lstrip('-')
            if i + 1 < len(cli_args) and not cli_args[i+1].startswith("-"):
                val = cli_args[i+1]
                if key in int_keys:
                    try: val = int(val)
                    except: pass
                patch[key] = val
                i += 2
            else:
                patch[key] = True
                i += 1
        else:
            i += 1
    return patch

def run_debug_mode(target_str, data_source_path, cli_patch_args):
    print(f"[DEBUG] Starting Debug Mode...", file=sys.stderr)
    print(f"[DEBUG] Target: {target_str}", file=sys.stderr)
    print(f"[DEBUG] Data Source: {data_source_path}", file=sys.stderr)
    
    try:
        with open(data_source_path, 'r', encoding='utf-8') as f:
            encoders_dict = json.load(f)
    except Exception as e:
        print(json.dumps({"error": f"Failed to load data source: {e}"}))
        sys.exit(1)

    container_name = None
    specific_encoder = None
    if ":" in target_str:
        parts = target_str.split(":")
        container_name = parts[0]
        specific_encoder = parts[1]
    else:
        container_name = target_str

    if not container_name:
        print(json.dumps({"error": "Invalid target format"}))
        sys.exit(1)

    patch_config = _parse_patch_args(cli_patch_args)
    print(f"[DEBUG] Applied CLI Patches: {patch_config}", file=sys.stderr)

    debug_hw_suffixes = {'_nvenc', '_mf', '_amf', '_qsv', '_vaapi', '_d3d12va', '_videotoolbox'}
    
    target_encoders = []
    if specific_encoder:
        if specific_encoder in encoders_dict:
            target_encoders = [(specific_encoder, encoders_dict[specific_encoder])]
        else:
            print(json.dumps({"error": f"Encoder not found"}))
            sys.exit(1)
    else:
        target_encoders = encoders_dict.items()

    results = []
    total = len(target_encoders)
    
    for i, (enc_name, enc_obj) in enumerate(target_encoders):
        if not isinstance(enc_obj, dict) or not enc_obj.get("is_encoder"): continue
        enc_type = enc_obj.get("type", "unknown")
        final_type = ("video" if "video" in enc_type.lower() else "audio" if "audio" in enc_type.lower() else "subtitle" if "subtitle" in enc_type.lower() else "unknown")
        
        print(f"[DEBUG] [{i+1}/{total}] Testing {container_name}:{enc_name}...", file=sys.stderr)
        result = test_single_pair(container_name, enc_name, final_type, debug_hw_suffixes, None, patch_config)
        results.append(result)

    output = {
        "target": target_str,
        "cli_patch": patch_config,
        "count": len(results),
        "results": results
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(json.dumps({"error": "Usage..."}))
        sys.exit(1)

    first_arg = sys.argv[1]

    if first_arg.startswith("--"):
        # 主进程模式
        mode = first_arg
        try:
            hw_json = sys.argv[3] if mode == "--container-all-encoders" else sys.argv[5]
            patch_json = sys.argv[4] if mode == "--container-all-encoders" else sys.argv[6]
            hw_suffixes = json.loads(hw_json)
            patch_config = json.loads(patch_json) if patch_json else None
        except json.JSONDecodeError as e:
            print(json.dumps({"error": f"Invalid JSON: {e}"}))
            sys.exit(1)

        if mode == "--container-all-encoders":
            result = test_container_with_all_encoders(sys.argv[2], hw_suffixes, patch_config)
        elif mode == "--single-encoder-format":
            pass
            
        print(json.dumps(result))
    else:
        # 调试模式
        if len(sys.argv) < 3:
            print(json.dumps({"error": "Debug usage: script.py <container[:encoder]> <data.json> [-opt val ...]"}))
            sys.exit(1)
        target = sys.argv[1]
        data_path = sys.argv[2]
        cli_args = sys.argv[3:]
        run_debug_mode(target, data_path, cli_args)
