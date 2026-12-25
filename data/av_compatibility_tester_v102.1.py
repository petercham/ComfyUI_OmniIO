# av_compatibility_tester.py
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
from typing import Tuple, Optional

# --- 核心逻辑部分 ---

def _get_container_patch(container_name: str) -> dict:
    if container_name in ["rtp", "udp", "srt"]:
        return {
            "container_options": {"flush_packets": "1"},
            "stream_options": {"thread_count": 1, "gop_size": 10, "b_frames": 0},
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
        if getattr(stream, 'gop_size', -1) == -1: stream.gop_size = 10


def test_single_pair(container_name, encoder_name, encoder_type, hw_suffixes, patch_config=None):
    """
    测试普通的本地容器 (基于 Buffer 的快速测试)
    """
    config = patch_config or {}
    width = config.get("width", 64)
    height = config.get("height", 64)
    rate = config.get("rate", 1)
    bit_rate = config.get("bit_rate", None)
    
    patch = _get_container_patch(container_name)
    container_opts = {**patch.get("container_options", {}), **config.get("container_options", {})}

    is_stream_ok = False
    is_mux_ok = False
    error_msg = ""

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
                        frame = av.VideoFrame(width=width, height=height, format='yuv420p')
                        for plane in frame.planes: plane.update(b'\x80' * plane.buffer_size)
                        for packet in stream.encode(frame): container.mux(packet)
                        for packet in stream.encode(None): container.mux(packet)
                    elif encoder_type == "audio":
                        stream.layout = "stereo"
                        stream.rate = 44100
                        enc_opts = patch.get("encoder_options", {})
                        for k, v in enc_opts.items(): stream.options[k] = str(v)
                        frame = av.AudioFrame(format="s16", layout="stereo", samples=1024)
                        frame.rate = 44100
                        for plane in frame.planes: plane.update(b'\x00' * plane.buffer_size)
                        for packet in stream.encode(frame): container.mux(packet)
                        for packet in stream.encode(None): container.mux(packet)
                    is_mux_ok = True
                except Exception as e: error_msg = f"E/M failed: {e}"

            if encoder_type in ["subtitle", "unknown"]: is_mux_ok = True
            container.close()
    except Exception as e: error_msg = f"C/S setup failed: {e}"

    return (container_name, encoder_name, encoder_type, is_stream_ok, is_mux_ok, error_msg)


def _test_rtsp_realtime(encoder_name, hw_suffixes, patch_config=None):
    """
    整合了 test_rtsp_light.py 的真实 RTSP 测试
    """
    # --- 辅助函数 ---
    def find_free_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("", 0))
            s.listen(1)
            port = s.getsockname()[1]
        return port
    
    config = patch_config or {}
    width = config.get("width", 64)
    height = config.get("height", 64)
    
    is_stream_ok = False
    is_mux_ok = False
    error_msg = ""

    server = None

    try:
        # 1. 快速检查编码器
        av.Codec(encoder_name, 'w')

        port = find_free_port()
        rtsp_url = f"rtsp://127.0.0.1:{port}/stream"
        
        # 2. 启动 FFmpeg 服务器
        server_cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-rtsp_flags", "listen", "-i", rtsp_url,
            "-c", "copy", "-f", "null", "-"
        ]
        
        server = subprocess.Popen(server_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        atexit.register(lambda: server.terminate() if server.poll() is None else None)
        
        # 等待服务器启动
        time.sleep(1.0)
        if server.poll() is not None:
            raise RuntimeError("FFmpeg server exited immediately")

        # 3. 推流测试
        with av.open(rtsp_url, mode='w', format='rtsp', options={'rtsp_transport': 'tcp'}) as container:
            stream = container.add_stream(encoder_name, rate=1)
            stream.width = width
            stream.height = height
            
            # 应用策略 (与 test_single_pair 保持一致)
            _apply_encoder_strategy(stream, encoder_name, "rtsp", hw_suffixes)

            is_stream_ok = True # 成功创建流

            # 生成测试帧
            frame = av.VideoFrame(width=width, height=height, format='yuv420p')
            for p in frame.planes: p.update(b'\x80' * p.buffer_size)

            # 推送 3 帧 (3秒) 
            for _ in range(3):
                for packet in stream.encode(frame):
                    container.mux(packet)
                time.sleep(1)
            
            # 刷新编码器
            for packet in stream.encode(None):
                container.mux(packet)

            is_mux_ok = True # 成功 Mux

    except ValueError as e:
        error_msg = f"Encoder not found: {e}"
    except Exception as e:
        error_msg = f"{type(e).__name__}: {e}"
    finally:
        if server and server.poll() is None:
            server.terminate()
            try: server.wait(timeout=1)
            except: pass

    return ("rtsp", encoder_name, "video", is_stream_ok, is_mux_ok, error_msg)


def test_encoder_across_containers(encoder_name_to_test, hw_suffixes, patch_config=None):
    """测试单个编码器在所有容器下的表现"""
    devnull = open(os.devnull, 'w')
    try:
        with redirect_stdout(devnull), redirect_stderr(devnull):
            import av_container_detector
            containers_meta = av_container_detector.get_cleaned("is_output")
    except ImportError:
        containers_meta = {name: {} for name in av.container.iterate_all_names()}
    finally:
        devnull.close()

    PROTOCOL_CONTAINERS = {"rtsp"} 
    containers_list = []
    for name, c_info in containers_meta.items():
        if name in PROTOCOL_CONTAINERS: continue
        descriptor = c_info.get("descriptor", "").lower()
        if "device" in descriptor or "grab" in descriptor: continue
        containers_list.append(name)

    results = []
    print(f"Testing encoder '{encoder_name_to_test}' across {len(containers_list)} containers...", file=sys.stderr)

    for container_name in containers_list:
        try:
            enc_type_guess = "video" if any(x in encoder_name_to_test.lower() for x in ['h264', 'hevc', 'vp8', 'vp9', 'av1', 'mpeg2', 'mpeg4']) else "audio"
            result = test_single_pair(container_name, encoder_name_to_test, enc_type_guess, hw_suffixes, patch_config)
            results.append(result)
        except Exception as e:
            results.append((container_name, encoder_name_to_test, "unknown", False, False, f"Check failed: {e}"))

    # 添加 RTSP 真实测试
    print(f"Testing encoder '{encoder_name_to_test}' with RTSP (Realtime test, may take ~3s)...", file=sys.stderr)
    enc_type_guess = "video" if any(x in encoder_name_to_test.lower() for x in ['h264', 'hevc', 'vp8', 'vp9', 'av1', 'mpeg2', 'mpeg4']) else "audio"
    rtsp_result = _test_rtsp_realtime(encoder_name_to_test, hw_suffixes, patch_config)
    results.append(rtsp_result)

    return {
        "encoder": encoder_name_to_test,
        "tested_containers": len(results),
        "results": results
    }


def test_container_with_all_encoders(container_name_to_test, hw_suffixes, patch_config=None):
    """测试单个容器支持的所有编码器"""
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
    
    # 如果是 RTSP，使用真实测试
    if container_name_to_test == "rtsp":
        print(f"Testing RTSP container (Realtime test mode)... Warning: This is slow (~3s per encoder).", file=sys.stderr)
        for enc_name, enc_obj in encoders_dict.items():
            if not isinstance(enc_obj, dict) or not enc_obj.get("is_encoder"): continue
            # RTSP 通常只测视频
            enc_type = enc_obj.get("type", "unknown")
            if "video" not in enc_type.lower(): continue
            
            print(f"  Testing {enc_name}...", file=sys.stderr)
            result = _test_rtsp_realtime(enc_name, hw_suffixes, patch_config)
            results.append(result)
    else:
        # 其他容器使用快速测试
        print(f"Testing container '{container_name_to_test}'...", file=sys.stderr)
        for enc_name, enc_obj in encoders_dict.items():
            if not isinstance(enc_obj, dict) or not enc_obj.get("is_encoder"): continue
            enc_type = enc_obj.get("type", "unknown")
            final_type = ("video" if "video" in enc_type.lower() else
                          "audio" if "audio" in enc_type.lower() else
                          "subtitle" if "subtitle" in enc_type.lower() else "unknown")
            
            result = test_single_pair(container_name_to_test, enc_name, final_type, hw_suffixes, patch_config)
            results.append(result)

    return {
        "container": container_name_to_test,
        "tested_encoders": len(results),
        "results": results
    }

# --- CLI 接口部分 ---

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(json.dumps({"error": "Usage: ..."}), file=sys.stderr)
        sys.exit(1)

    mode = sys.argv[1]
    target_name = sys.argv[2]
    hw_suffixes_json = sys.argv[3] if len(sys.argv) > 3 else "[]"
    patch_config_json = sys.argv[4] if len(sys.argv) > 4 else "null"

    try:
        hw_suffixes = json.loads(hw_suffixes_json)
        patch_config = json.loads(patch_config_json)
    except json.JSONDecodeError as e:
        print(json.dumps({"error": f"Invalid JSON: {e}"}), file=sys.stderr)
        sys.exit(1)

    if mode == "--encoder-all-containers":
        result = test_encoder_across_containers(target_name, hw_suffixes, patch_config)
    elif mode == "--container-all-encoders":
        result = test_container_with_all_encoders(target_name, hw_suffixes, patch_config)
    else:
        print(json.dumps({"error": f"Unknown mode: {mode}"}), file=sys.stderr)
        sys.exit(1)

    print(json.dumps(result))
