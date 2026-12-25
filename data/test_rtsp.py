#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RTSP Mux 测试器 v1.0
- 启动本地 FFmpeg RTSP 服务器
- 使用 PyAV 推送测试流
- 测试编码器的 RTSP Mux 兼容性
"""

import sys
import subprocess
import time
import threading
import socket
import av
import io
from typing import Optional, Tuple
from fractions import Fraction



def find_free_port(start_port: int = 8554) -> int:
    """查找一个可用的端口"""
    port = start_port
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("localhost", port))
                return port
            except OSError:
                port += 1
                if port > start_port + 100:  # 尝试最多100个端口
                    raise RuntimeError(f"Could not find free port starting from {start_port}")


def start_rtsp_server(rtsp_url: str, encoder_name: str, width: int = 64, height: int = 64) -> Optional[subprocess.Popen]:
    """启动 FFmpeg RTSP 服务器 (监听模式)"""
    server_cmd = [
        "ffmpeg",
        "-hide_banner",
        "-rtsp_flags", "listen",  # ✅ 必须显式声明监听模式
        "-i", rtsp_url,
        "-c", "copy",  # ✅ 直接转发流，不解码
        "-f", "null", "-"
    ]

    print(f"[RTSP Server] Starting Listener on: {rtsp_url}")
    
    try:
        # 使用 PIPE 捕获输出以便后续检查错误
        server_process = subprocess.Popen(
            server_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        time.sleep(1.5)
        
        if server_process.poll() is not None:
            # 如果启动就退出了，打印错误
            _, stderr_data = server_process.communicate()
            print(f"[RTSP Server] FAILED to start or exited immediately.")
            print(f"[RTSP Server] Log: {stderr_data.decode('utf-8', errors='ignore')}")
            return None

        print(f"[RTSP Server] Listening (PID: {server_process.pid})...")
        return server_process

    except Exception as e:
        print(f"[RTSP Server] Exception: {e}")
        return None


def test_rtsp_mux_with_pyav(rtsp_url: str, encoder_name: str, width: int = 64, height: int = 64, duration: int = 5) -> Tuple[bool, str]:
    container_options = {
        "rtsp_transport": "tcp",
        "timeout": "10000000"
    }

    print(f"[PyAV Mux] Connecting to: {rtsp_url}")
    
    try:
        with av.open(rtsp_url, mode='w', format='rtsp', options=container_options) as container:
            # 设置帧率为 1
            stream = container.add_stream(encoder_name, rate=1)
            
            # --- 关键修改：移除手动设置 time_base ---
            # stream.time_base = Fraction(1, 90000) 
            # 让 PyAV 和 FFmpeg 自动根据 rate=1 协商时间基。
            # RTSP 协议通常使用 90kHz 时钟，但 PyAV 会处理这个转换。
            
            if hasattr(stream, 'width'):
                stream.width = width
            if hasattr(stream, 'height'):
                stream.height = height

            # 创建测试帧
            frame = av.VideoFrame(width=width, height=height, format='yuv420p')
            for plane in frame.planes:
                plane.update(b'\x80' * plane.buffer_size)

            print(f"[PyAV Mux] Connected! Encoding and muxing for {duration} seconds...")
            
            start_time = time.time()
            packet_count = 0

            for i in range(duration):
                for packet in stream.encode(frame):
                    container.mux(packet)
                    packet_count += 1
                time.sleep(1 - (time.time() - start_time) % 1)

            for packet in stream.encode(None):
                container.mux(packet)
                packet_count += 1

            print(f"[PyAV Mux] Success! Sent {packet_count} packets.")
            return True, ""

    except Exception as e:
        error_msg = f"Error: {type(e).__name__}: {e}"
        print(f"[PyAV Mux] {error_msg}")
        return False, error_msg


def main():
    if len(sys.argv) < 2:
        print("Usage: python rtsp_mux_tester.py <encoder_name>")
        sys.exit(1)

    encoder_name = sys.argv[1]
    width = int(sys.argv[2]) if len(sys.argv) > 2 else 64
    height = int(sys.argv[3]) if len(sys.argv) > 3 else 64
    duration = int(sys.argv[4]) if len(sys.argv) > 4 else 5

    print(f"Testing RTSP Mux with encoder: {encoder_name}\n")

    rtsp_port = find_free_port()
    rtsp_url = f"rtsp://localhost:{rtsp_port}/test_stream"

    server_process = None
    try:
        server_process = start_rtsp_server(rtsp_url, encoder_name, width, height)
        if not server_process:
            return
        
        success, error_msg = test_rtsp_mux_with_pyav(rtsp_url, encoder_name, width, height, duration)

        if success:
            print("\n✅ RTSP Mux Test PASSED!")
        else:
            print(f"\n❌ RTSP Mux Test FAILED: {error_msg}")

    except KeyboardInterrupt:
        print("\n[Main] Interrupted.")
    finally:
        if server_process and server_process.poll() is None:
            print("\n[Cleanup] Terminating server...")
            server_process.terminate()
            try:
                # --- 关键修改：等待 1 秒，让 FFmpeg 刷新日志缓冲区 ---
                time.sleep(1) 
                
                stdout_data, stderr_data = server_process.communicate(timeout=5)
                print("=" * 60)
                print("FFmpeg Server Log (stderr):")
                print("=" * 60)
                if stderr_data: 
                    log = stderr_data.decode('utf-8', errors='ignore')
                    print(log)
                    
                    # 简单的日志检查辅助
                    if "Timeout" in log: print(">> 提示：FFmpeg 侧发生了超时")
                    if "404" in log: print(">> 提示：FFmpeg 返回 404 Not Found (URL错误)")
                    if "Connection refused" in log: print(">> 提示：连接被拒绝")
                    if "rtsp://localhost" in log and "200 OK" in log:
                        print(">> 提示：RTSP 握手成功！问题可能出在随后的数据传输阶段")
                else:
                    print("(No stderr output)")
                print("=" * 60)
            except subprocess.TimeoutExpired:
                server_process.kill()
                server_process.wait()

    print("Test completed.")



if __name__ == "__main__":
    main()