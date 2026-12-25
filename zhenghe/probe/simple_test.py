#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A64-A64Multi 极小化测试脚本 v1.0
目标：定位 avcodec_open2 失败的根本原因
"""

import av
import io
import sys
import traceback

# ============================================================================
# 测试配置
# ============================================================================

CONTAINER_NAME = "a64"
ENCODER_NAME = "a64multi"
WIDTH, HEIGHT, RATE = 320, 200, 1  # 来自 _get_container_patch
FORMAT = "gray"

# ============================================================================
# 测试版本 1：完全复制原始逻辑
# ============================================================================

def test_v1_original():
    """完全复制原始 test_single_pair 逻辑"""
    print("=" * 60)
    print("测试版本 1：完全复制原始逻辑")
    print("=" * 60)
    
    config = {"width": WIDTH, "height": HEIGHT, "rate": RATE}
    patch = {}  # a64 返回空
    container_opts = {**patch.get("container_options", {}), **config.get("container_options", {})}
    
    print(f"参数: width={WIDTH}, height={HEIGHT}, rate={RATE}")
    print(f"container_opts: {container_opts}")
    print(f"encoder: {ENCODER_NAME}")
    
    try:
        buffer = io.BytesIO()
        with av.open(buffer, mode='w', format=CONTAINER_NAME, options=container_opts) as container:
            print("✓ av.open 成功")
            
            # 原始逻辑：rate 参数在 add_stream 时传入
            stream = container.add_stream(ENCODER_NAME, rate=RATE)
            print(f"✓ add_stream 成功, stream.rate={stream.rate}")
            
            stream.width = WIDTH
            stream.height = HEIGHT
            print(f"✓ 设置尺寸成功")
            
            # 原始逻辑：创建帧
            frame = av.VideoFrame(width=WIDTH, height=HEIGHT, format=FORMAT)
            for plane in frame.planes:
                plane.update(b'\x80' * plane.buffer_size)
            print("✓ 创建帧成功")
            
            # 失败点
            print("→ 开始 encode...")
            for packet in stream.encode(frame):
                container.mux(packet)
            print("✓ encode 成功")
            
            for packet in stream.encode(None):
                container.mux(packet)
            print("✓ flush 成功")
            
        print("✅ V1 测试通过")
        return True
        
    except Exception as e:
        print(f"❌ V1 失败: {type(e).__name__}: {e}")
        traceback.print_exc()
        return False

# ============================================================================
# 测试版本 2：移除 rate 参数
# ============================================================================

def test_v2_no_rate():
    """移除 add_stream 的 rate 参数"""
    print("\n" + "=" * 60)
    print("测试版本 2：移除 rate 参数")
    print("=" * 60)
    
    try:
        buffer = io.BytesIO()
        with av.open(buffer, mode='w', format=CONTAINER_NAME) as container:
            print("✓ av.open 成功")
            
            # 关键修改：不传 rate
            stream = container.add_stream(ENCODER_NAME)
            print(f"✓ add_stream 成功, stream.rate={getattr(stream, 'rate', 'None')}")
            
            stream.width = WIDTH
            stream.height = HEIGHT
            print(f"✓ 设置尺寸成功")
            
            frame = av.VideoFrame(width=WIDTH, height=HEIGHT, format=FORMAT)
            for plane in frame.planes:
                plane.update(b'\x80' * plane.buffer_size)
            print("✓ 创建帧成功")
            
            print("→ 开始 encode...")
            for packet in stream.encode(frame):
                container.mux(packet)
            print("✓ encode 成功")
            
            for packet in stream.encode(None):
                container.mux(packet)
            print("✓ flush 成功")
            
        print("✅ V2 测试通过")
        return True
        
    except Exception as e:
        print(f"❌ V2 失败: {type(e).__name__}: {e}")
        traceback.print_exc()
        return False

# ============================================================================
# 测试版本 3：极简模式（只保留必要操作）
# ============================================================================

def test_v3_minimal():
    """极简模式：只保留最核心操作"""
    print("\n" + "=" * 60)
    print("测试版本 3：极简模式")
    print("=" * 60)
    
    try:
        buffer = io.BytesIO()
        
        # 不传任何 options
        with av.open(buffer, mode='w', format=CONTAINER_NAME) as container:
            print("✓ av.open 成功")
            
            stream = container.add_stream(ENCODER_NAME)
            print(f"✓ add_stream 成功")
            
            # 不设置 width/height，让编码器自己决定
            # stream.width = WIDTH
            # stream.height = HEIGHT
            
            # 创建极简帧
            frame = av.VideoFrame(width=WIDTH, height=HEIGHT, format=FORMAT)
            for plane in frame.planes:
                plane.update(b'\x80' * plane.buffer_size)
            print("✓ 创建帧成功")
            
            print("→ 开始 encode...")
            for packet in stream.encode(frame):
                container.mux(packet)
            print("✓ encode 成功")
            
            for packet in stream.encode(None):
                container.mux(packet)
            print("✓ flush 成功")
            
        print("✅ V3 测试通过")
        return True
        
    except Exception as e:
        print(f"❌ V3 失败: {type(e).__name__}: {e}")
        traceback.print_exc()
        return False

# ============================================================================
# 测试版本 4：验证编码器是否存在
# ============================================================================

def test_v4_codec_availability():
    """验证编码器是否可用"""
    print("\n" + "=" * 60)
    print("测试版本 4：验证编码器可用性")
    print("=" * 60)
    
    try:
        # 直接查询编码器
        codec = av.codec.Codec(ENCODER_NAME, "w")
        print(f"✓ Codec 查询成功: {codec}")
        print(f"  - name: {codec.name}")
        print(f"  - type: {codec.type}")
        print(f"  - id: {codec.id}")
        print(f"  - description: {codec.descriptor}")
        
        # 尝试创建上下文
        context = codec.create()
        print(f"✓ 创建编码器上下文成功: {context}")
        
        return True
        
    except Exception as e:
        print(f"❌ V4 失败: {type(e).__name__}: {e}")
        traceback.print_exc()
        return False


def test_v5_fixed_timebase():
    """修复 time_base 问题"""
    print("\n" + "=" * 60)
    print("测试版本 5：修复 time_base")
    print("=" * 60)
    
    try:
        buffer = io.BytesIO()
        with av.open(buffer, mode='w', format="a64") as container:
            print("✓ av.open 成功")
            
            stream = container.add_stream("a64multi")
            stream.time_base = av.Fraction(1, 5)  # 关键修复！
            stream.width = 320
            stream.height = 200
            print(f"✓ 设置 time_base={stream.time_base}, 尺寸=320x200")
            
            frame = av.VideoFrame(width=320, height=200, format="gray")
            for plane in frame.planes:
                plane.update(b'\x80' * plane.buffer_size)
            print("✓ 创建帧成功")
            
            print("→ 开始 encode...")
            for packet in stream.encode(frame):
                container.mux(packet)
            print("✓ encode 成功")
            
            for packet in stream.encode(None):
                container.mux(packet)
            print("✓ flush 成功")
            
        print("✅ V5 测试通过！")
        return True
        
    except Exception as e:
        print(f"❌ V5 失败: {type(e).__name__}: {e}")
        traceback.print_exc()
        return False

def test_v6_explicit_format():
    """显式使用 gray 格式对象"""
    print("\n" + "=" * 60)
    print("测试版本 6：显式格式对象")
    print("=" * 60)
    
    try:
        # 验证 gray 格式
        gray_fmt = av.VideoFormat('gray')
        print(f"Gray format: {gray_fmt.name}")
        
        buffer = io.BytesIO()
        with av.open(buffer, mode='w', format="a64") as container:
            print("✓ av.open 成功")
            
            stream = container.add_stream("a64multi")
            stream.width = 320
            stream.height = 200
            print("✓ 设置尺寸成功")
            
            # 显式使用格式对象
            frame = av.VideoFrame(width=320, height=200, format=gray_fmt)
            for plane in frame.planes:
                plane.update(b'\x80' * plane.buffer_size)
            print(f"✓ 创建帧成功 (format={frame.format.name})")
            
            print("→ 开始 encode...")
            packets = list(stream.encode(frame))
            for packet in packets:
                container.mux(packet)
            print(f"✓ encode 成功 ({len(packets)} packets)")
            
            flush_packets = list(stream.encode(None))
            for packet in flush_packets:
                container.mux(packet)
            print(f"✓ flush 成功 ({len(flush_packets)} packets)")
            
        print("✅ V6 测试通过！")
        return True
        
    except Exception as e:
        print(f"❌ V6 失败: {type(e).__name__}: {e}")
        traceback.print_exc()
        return False

# ============================================================================
# 主测试流程
# ============================================================================

def main():
    print("容器-编码器 专项测试")
    print(f"测试环境: av={av.__version__}, python={sys.version.split()[0]}")
    print()
    
    results = []
    
    # 先验证编码器是否存在
    results.append(("V6 显示格式对象", test_v6_explicit_format()))
    results.append(("V5 修复时间基准", test_v5_fixed_timebase()))
    results.append(("V4 编码器可用性", test_v4_codec_availability()))
    
    # 从最简到最复杂测试
    results.append(("V3 极简模式", test_v3_minimal()))
    results.append(("V2 无 rate 参数", test_v2_no_rate()))
    results.append(("V1 原始逻辑", test_v1_original()))
    
    # 打印总结
    print("\n" + "=" * 60)
    print("测试总结:")
    print("=" * 60)
    for name, passed in results:
        status = "✅ 通过" if passed else "❌ 失败"
        print(f"{status} {name}")
    
    print("\n分析建议:")
    print("1. 如果 V4 失败 → 编码器未编译或不可用")
    print("2. 如果 V3/V2 通过但 V1 失败 → rate 参数或 container_options 问题")
    print("3. 如果都失败 → 可能是帧数据或格式问题")

if __name__ == "__main__":
    main()