# av_compatibility_tester.py v108.00 (Exclude RTSP)
import sys
import json
import av
import io
import time
import os
import subprocess
import socket
import atexit
from contextlib import redirect_stdout, redirect_stderr
from typing import Tuple, Optional, List, Dict

# --- 核心逻辑部分 ---

# 特殊编码器：空编码器不需要 D 测试
NULL_PASSTHROUGH_ENCODERS = {'anull', 'vnull', 'rawvideo', 'wrapped_avframe'}

# 跳过 D 测试的容器白名单
SKIP_DEMUX_CONTAINERS = {
    # --- Hash / Metadata / Debug / Sink ---
    'crc', 'framecrc', 'framehash', 'framemd5', 
    'hash', 'md5', 'streamhash', 
    'mkvtimestamp_v2', 'null', 'data',
    
    # --- Streaming / Network Protocols ---
    'asf_stream', 'rtp', 'rtp_mpegts', 'hls', 'dash',
    
    # --- Raw Audio (PCM) ---
    's16be', 's16le', 'u16be', 'u16le',
    's24be', 's24le', 'u24be', 'u24le',
    's32be', 's32le', 'u32be', 'u32le',
    'f32be', 'f32le', 'f64be', 'f64le',
    's8', 'u8', 'mulaw', 'alaw', 'sdl', 'spdif',
    
    # --- Raw / Bitstream Audio ---
    'aptx', 'aptx_hd', 'ac3', 'dts', 'eac3', 'truehd', 'mlp',
    'g722', 'g726', 'g723_1', 'sbc', 'latm', 'mp2', 'dfpwm', 'vidc',
    'opus', 'alac', 'ilbc',
    
    # --- Raw / Bitstream Video ---
    'rawvideo', 'hevc', 'm4v', 'avs2', 'avs3', 'cavsvideo', 'mjpeg',
    'h261', 'h263'
}

def _get_container_patch(container_name: str) -> dict:
    if container_name in ["rtp", "udp", "srt"]:
        return {
            "container_options": {"flush_packets": "1"},
            "stream_options": {"thread_count":1, "gop_size": 10, "b_frames": 0},
            "encoder_options": {"rc_mode": "cbr", "aq-mode": "0"},
        }
    return {}

def _apply_encoder_strategy(stream, encoder_name, container_name, hw_suffixes):
    is_hw_enc = any(encoder_name.endswith(suffix) for suffix in hw_suffixes)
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
            if "nvenc" in encoder_name:
                stream.options['tune'] = 'll'
                stream.options['zerolatency'] = '1'
            elif "qsv" in encoder_name:
                if 'rc_mode' not in stream.options: stream.options['rc_mode'] = 'cbr'
            # [New] 对 MF 编码器，强制开启实时/低延迟，帮助初始化
            elif "_mf" in encoder_name:
                # Windows MF 对延迟非常敏感，设置这些有助于尽快输出数据
                if 'profile' not in stream.options: stream.options['profile'] = 'high'
                if 'rc' not in stream.options: stream.options['rc'] = 'cbr'
        if getattr(stream, 'gop_size', -1) == -1: stream.gop_size = 10

def _verify_mux_buffer(buffer: io.BytesIO) -> Tuple[bool, str]:
    """验证写入的内容是否是有效的媒体文件"""
    buffer.seek(0)
    try:
        with av.open(buffer, mode='r') as container:
            for _ in container.demux(): break
        return True, ""
    except Exception as e:
        return False, f"Demux Fail: {str(e)[:60]}"

def test_single_pair(container_name, encoder_name, encoder_type, hw_suffixes, signal_format=None, patch_config=None):
    config = patch_config or {}
    width = config.get("width", 32)
    height = config.get("height", 32)
    rate = config.get("rate", 1)
    bit_rate = config.get("bit_rate", None)
    patch = _get_container_patch(container_name)
    container_opts = {**patch.get("container_options", {}), **config.get("container_options", {})}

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
                        if bit_rate is not None: stream.bit_rate = bit_rate
                        stream_opts = patch.get("stream_options", {})
                        if "thread_count" in stream_opts: stream.thread_count = stream_opts["thread_count"]
                        if "gop_size" in stream_opts: stream.gop_size = stream_opts['gop_size']
                        if "b_frames" in stream_opts: stream.options['bf'] = str(stream_opts['b_frames'])
                        stream_opts_custom = {k: v for k, v in config.items() if k in ["thread_count", "gop_size", "b_frames"]}
                        for k, v in stream_opts_custom.items():
                             setattr(stream, k, v) if k in ['thread_count', 'gop_size'] else stream.options.update({k: str(v)})
                        enc_opts = patch.get("encoder_options", {})
                        for k, v in enc_opts.items(): stream.options[k] = str(v)
                        _apply_encoder_strategy(stream, encoder_name, container_name, hw_suffixes)
                        
                        frame = av.VideoFrame(width=width, height=height, format=signal_format) if signal_format else av.VideoFrame(width=width, height=height)
                        for plane in frame.planes: plane.update(b'\x80' * plane.buffer_size)
                        for packet in stream.encode(frame): container.mux(packet)
                        for packet in stream.encode(None): container.mux(packet)
                        
                    elif encoder_type == "audio":
                        stream.layout = "stereo"
                        stream.rate = 44100
                        enc_opts = patch.get("encoder_options", {})
                        for k, v in enc_opts.items(): stream.options[k] = str(v)
                        frame = av.AudioFrame(format=signal_format, layout="stereo", samples=1024) if signal_format else av.AudioFrame(layout="stereo", samples=1024)
                        frame.rate = 44100
                        for plane in frame.planes: plane.update(b'\x00' * plane.buffer_size)
                        for packet in stream.encode(frame): container.mux(packet)
                        for packet in stream.encode(None): container.mux(packet)
                    
                    is_write_ok = True
                    
                    try:
                        if encoder_type == "video":
                            pix_obj = getattr(stream, 'pix_fmt', None)
                            actual_fmt = str(pix_obj) if pix_obj else None
                        elif encoder_type == "audio":
                            fmt_obj = getattr(stream, 'format', None)
                            actual_fmt = str(fmt_obj) if fmt_obj else None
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

    except Exception as e: error_msg = f"C/S setup failed: {e}"

    return (container_name, encoder_name, encoder_type, is_stream_ok, is_stream_ok and is_write_ok, is_stream_ok and is_write_ok, error_msg, signal_format, actual_fmt)


# 注意：保留此函数定义但不调用，便于未来可能的恢复
def _test_rtsp_realtime(encoder_name, hw_suffixes, patch_config=None):
    def find_free_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("", 0))
            s.listen(1)
            port = s.getsockname()[1]
        return port
    config = patch_config or {}
    width = config.get("width", 32)
    height = config.get("height", 32)
    is_stream_ok = False
    is_write_ok = False
    is_demux_ok = False
    error_msg = ""
    actual_fmt = "yuv420p" 
    server = None

    try:
        av.Codec(encoder_name, 'w')
        port = find_free_port()
        rtsp_url = f"rtsp://127.0.0.1:{port}/stream"
        server_cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-rtsp_flags", "listen", "-i", rtsp_url, "-c", "copy", "-f", "null", "-"]
        server = subprocess.Popen(server_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        atexit.register(lambda: server.terminate() if server.poll() is None else None)
        time.sleep(0.5)
        if server.poll() is not None:
            raise RuntimeError("FFmpeg server exited immediately")
        with av.open(rtsp_url, mode='w', format='rtsp', options={'rtsp_transport': 'tcp'}) as container:
            stream = container.add_stream(encoder_name, rate=1)
            stream.width = width
            stream.height = height
            _apply_encoder_strategy(stream, encoder_name, "rtsp", hw_suffixes)
            is_stream_ok = True
            frame = av.VideoFrame(width=width, height=height, format='yuv420p')
            for p in frame.planes: p.update(b'\x80' * p.buffer_size)
            
            packet_written = False
            
            # [Fix] 正常编码
            for packet in stream.encode(frame):
                container.mux(packet)
                packet_written = True
            
            # [Fix] 显式 Flush 多次，解决 MF 等编码器的 Buffer 问题
            # 有些编码器需要 Flush 两次甚至更多才能吐出首帧数据
            for _ in range(3):
                for packet in stream.encode(None):
                    container.mux(packet)
                    packet_written = True
                    
            if packet_written:
                is_write_ok = True
                is_demux_ok = True
            else:
                error_msg = "Encoder produced no packets (likely MF buffering issue)"
                
    except ValueError as e: error_msg = f"Encoder not found: {e}"
    except Exception as e: error_msg = f"{type(e).__name__}: {e}"
    finally:
        if server and server.poll() is None:
            server.terminate()
            try: server.wait(timeout=1)
            except: pass

    return ("rtsp", encoder_name, "video", is_stream_ok, is_write_ok, is_demux_ok, error_msg, None, actual_fmt)


def test_container_with_all_encoders(container_name_to_test, hw_suffixes, patch_config=None):
    devnull = open(os.devnull, 'w')
    try:
        with redirect_stdout(devnull), redirect_stderr(devnull):
            import av_codecs_detector
            encoders_dict = av_codecs_detector.get_encoders()
    except ImportError:
        encoders_dict = {}
        for codec in av.codec.iter_codecs(decoder=False):
            if codec.name: encoders_dict[codec.name] = {"type": codec.type, "is_encoder": True}
    finally:
        devnull.close()
    results = []
    
    # --- 核心修改：排除 RTSP ---
    if container_name_to_test == "rtsp":
        print("[INFO] Skipping RTSP container test as requested.", file=sys.stderr, flush=True)
        return {"container": container_name_to_test, "tested_encoders": 0, "results": []}
    # ----------------------------
    else:
        for enc_name, enc_obj in encoders_dict.items():
            if not isinstance(enc_obj, dict) or not enc_obj.get("is_encoder"): continue
            enc_type = enc_obj.get("type", "unknown")
            final_type = ("video" if "video" in enc_type.lower() else "audio" if "audio" in enc_type.lower() else "subtitle" if "subtitle" in enc_type.lower() else "unknown")
            result = test_single_pair(container_name_to_test, enc_name, final_type, hw_suffixes, None, patch_config)
            results.append(result)
            
    return {"container": container_name_to_test, "tested_encoders": len(results), "results": results}


def test_single_encoder_formats(container_name, encoder_name, encoder_type, encoders_metadata, hw_suffixes, patch_config=None):
    print(f"    [DEBUG] Testing formats for {container_name}:{encoder_name}", file=sys.stderr)
    
    enc_obj = encoders_metadata.get(encoder_type, {}).get(encoder_name)
    if not enc_obj:
        return {"video_formats": {}, "audio_formats": {}}

    is_encoder_info = enc_obj.get("is_encoder")
    if not isinstance(is_encoder_info, dict):
        return {"video_formats": {}, "audio_formats": {}}
        
    fmt_key = "video_formats" if encoder_type == "video" else "audio_formats"
    formats = is_encoder_info.get(fmt_key, [])
    
    if not formats:
        return {"video_formats": {}, "audio_formats": {}}

    passed_fmts = []
    results_dict = {"video_formats": {}, "audio_formats": {}}
    
    for fmt in formats:
        try:
            res = test_single_pair(container_name, encoder_name, encoder_type, hw_suffixes, fmt, patch_config)
            if res[4] and res[5]: passed_fmts.append(fmt)
        except Exception as e:
            print(f"    [WARN] Format {fmt} test crash for {encoder_name}: {e}", file=sys.stderr)
    
    if passed_fmts:
        results_dict[fmt_key] = {encoder_name: passed_fmts}
        
    return results_dict

# --- CLI 接口部分 ---

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(json.dumps({"error": "Usage: ..."}), file=sys.stderr)
        sys.exit(1)

    mode = sys.argv[1]
    
    try:
        hw_json = sys.argv[3] if mode == "--container-all-encoders" else sys.argv[5]
        patch_json = sys.argv[4] if mode == "--container-all-encoders" else sys.argv[6]
        
        hw_suffixes = json.loads(hw_json)
        patch_config = json.loads(patch_json)
    except json.JSONDecodeError as e:
        print(json.dumps({"error": f"Invalid JSON: {e}"}), file=sys.stderr)
        sys.exit(1)

    if mode == "--container-all-encoders":
        target_name = sys.argv[2]
        result = test_container_with_all_encoders(target_name, hw_suffixes, patch_config)
    
    elif mode == "--single-encoder-format":
        if len(sys.argv) < 8:
            print(json.dumps({"error": "Not enough args"}), file=sys.stderr)
            sys.exit(1)
            
        container_name = sys.argv[2]
        encoder_name = sys.argv[3]
        encoder_type = sys.argv[4]
        metadata_file = sys.argv[7]
        
        try:
            with open(metadata_file, 'r') as f:
                encoders_metadata = json.load(f)
            result = test_single_encoder_formats(container_name, encoder_name, encoder_type, encoders_metadata, hw_suffixes, patch_config)
        except Exception as e:
            print(json.dumps({"error": f"Load/Test Error: {e}"}), file=sys.stderr)
            sys.exit(1)
            
    else:
        print(json.dumps({"error": f"Unknown mode: {mode}"}), file=sys.stderr)
        sys.exit(1)

    print(json.dumps(result))
