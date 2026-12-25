#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# ============================================================================
# 防御性导入与执行追踪
# ============================================================================

import sys
import os

# 强制刷新缓冲区，确保输出立即显示
sys.stdout.reconfigure(line_buffering=True)
sys.stderr.reconfigure(line_buffering=True)

# 在导入任何模块前就先打印
print("=" * 60, file=sys.stderr)
print("DEBUG: 脚本开始执行", file=sys.stderr)
print(f"Python 版本: {sys.version}", file=sys.stderr)
print(f"命令行参数: {sys.argv}", file=sys.stderr)
print("=" * 60, file=sys.stderr)

# ============================================================================
# 导入模块
# ============================================================================

try:
    print("正在导入 av...", file=sys.stderr)
    import av
    print(f"✓ av 导入成功: {av.__version__}", file=sys.stderr)
except Exception as e:
    print(f"❌ av 导入失败: {e}", file=sys.stderr)
    import traceback
    traceback.print_exc(file=sys.stderr)
    sys.exit(1)

try:
    print("正在导入其他模块...", file=sys.stderr)
    import io
    import tempfile
    import subprocess
    import traceback
    print("✓ 所有模块导入成功", file=sys.stderr)
except Exception as e:
    print(f"❌ 模块导入失败: {e}", file=sys.stderr)
    traceback.print_exc(file=sys.stderr)
    sys.exit(1)

# ============================================================================
# 测试配置
# ============================================================================

print("正在设置测试配置...", file=sys.stderr)
CONTAINER_NAME = "webm"
ENCODER_NAME = "opus"
SAMPLE_RATE = 48000
LAYOUT = "stereo"
print(f"✓ 配置: {CONTAINER_NAME} + {ENCODER_NAME}", file=sys.stderr)

# ============================================================================
# 测试函数
# ============================================================================

def test_opus_clean():
    """纯净模式测试"""
    print("\n" + "=" * 60, file=sys.stderr)
    print("执行: test_opus_clean()", file=sys.stderr)
    
    try:
        buffer = io.BytesIO()
        print("  → av.open...", file=sys.stderr)
        container = av.open(buffer, mode='w', format=CONTAINER_NAME)
        print("  ✓ av.open 成功", file=sys.stderr)
        
        print("  → add_stream...", file=sys.stderr)
        stream = container.add_stream(ENCODER_NAME)
        print(f"  ✓ add_stream: {stream}", file=sys.stderr)
        
        print("  → 设置参数...", file=sys.stderr)
        stream.rate = SAMPLE_RATE
        stream.layout = LAYOUT
        print("  ✓ 参数设置成功", file=sys.stderr)
        
        print("  → 创建帧...", file=sys.stderr)
        frame = av.AudioFrame(format="s16", layout=LAYOUT, samples=960)
        frame.rate = SAMPLE_RATE
        for plane in frame.planes:
            plane.update(b'\x00' * plane.buffer_size)
        print("  ✓ 帧创建成功", file=sys.stderr)
        
        print("  → encode...", file=sys.stderr)
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
        print("  ✓ encode 成功", file=sys.stderr)
        
        container.close()
        print("  ✅ 测试通过", file=sys.stderr)
        return True
        
    except Exception as e:
        print(f"  ❌ 测试失败: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return False

def test_ffmpeg_opus():
    """FFmpeg 对比测试"""
    print("\n" + "=" * 60, file=sys.stderr)
    print("执行: test_ffmpeg_opus()", file=sys.stderr)
    
    try:
        # 创建测试数据
        samples = SAMPLE_RATE * 1
        audio_data = b'\x00' * (samples * 2 * 2)  # s16 stereo
        
        print("  → 创建临时文件...", file=sys.stderr)
        with tempfile.NamedTemporaryFile(suffix='.raw', delete=False) as f:
            f.write(audio_data)
            raw_file = f.name
        print(f"  ✓ 临时文件: {raw_file}", file=sys.stderr)
        
        try:
            output = "NUL" if sys.platform == "win32" else "/dev/null"
            cmd = [
                "ffmpeg", "-y", "-v", "quiet",
                "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "2",
                "-i", raw_file,
                "-c:a", ENCODER_NAME,
                "-f", CONTAINER_NAME,
                output
            ]
            
            print(f"  → 执行 FFmpeg: {' '.join(cmd)}", file=sys.stderr)
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            print(f"  → FFmpeg 返回码: {result.returncode}", file=sys.stderr)
            
            if result.returncode == 0:
                print("  ✓ FFmpeg 成功", file=sys.stderr)
                return True
            else:
                print(f"  ❌ FFmpeg 失败: {result.stderr[:200]}", file=sys.stderr)
                return False
                
        finally:
            print("  → 清理临时文件...", file=sys.stderr)
            os.unlink(raw_file)
            
    except Exception as e:
        print(f"  ❌ 异常: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return False

# ============================================================================
# 主函数
# ============================================================================

def main():
    print("\n" + "=" * 60, file=sys.stderr)
    print("DEBUG: main() 函数开始", file=sys.stderr)
    print("=" * 60, file=sys.stderr)
    
    results = []
    
    print("\n测试 1: FFmpeg CLI", file=sys.stderr)
    results.append(("FFmpeg CLI", test_ffmpeg_opus()))
    
    print("\n测试 2: PyAV Clean", file=sys.stderr)
    results.append(("PyAV Clean", test_opus_clean()))
    
    # 打印总结
    print("\n" + "=" * 60, file=sys.stderr)
    print("最终总结:", file=sys.stderr)
    for name, passed in results:
        status = "✅ 通过" if passed else "❌ 失败"
        print(f"{status} {name}", file=sys.stderr)
    
    return results

# ============================================================================
# 入口点
# ============================================================================

print("准备调用 main()...", file=sys.stderr)
if __name__ == "__main__":
    try:
        main()
        print("\nDEBUG: 脚本正常退出", file=sys.stderr)
    except Exception as e:
        print(f"\nCRITICAL: main() 崩溃: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)