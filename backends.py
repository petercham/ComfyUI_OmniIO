"""
backends/__init__.py
ImageIO\PyAV 后端，整体支持性、路由策略
"""

import imageio.v3 as iio
import av

# 所有音频\视频编码器格式，用于查询，灵活自定义写入格式
_SUPPORTED_VIDEO_ENCODER = []
_SUPPORTED_AUDIO_ENCODER = []
_SUPPORTED_VIDEO_DECODER = []
_SUPPORTED_AUDIO_DECODER = []

def _init_supported_codecs():
    """初始化支持的编码器列表"""
    for codec_name in av.codecs_available:
        try:
            # 检查编码器
            encoder = av.Codec(codec_name, 'w')
            if encoder.type == 'video':
                _SUPPORTED_VIDEO_ENCODER.add(codec_name)
            elif encoder.type == 'audio':
                _SUPPORTED_AUDIO_ENCODER.add(codec_name)
            
            # 检查解码器
            decoder = av.Codec(codec_name, 'r')
            if decoder.type == 'video':
                _SUPPORTED_VIDEO_DECODER.add(codec_name)
            elif decoder.type == 'audio':
                _SUPPORTED_AUDIO_DECODER.add(codec_name)
        except Exception:
            continue

# 初始化音视频编解码器列表
_init_supported_codecs()

import imageio.config.extensions as ext_module
import json
import importlib
import tempfile
import os
import numpy as np

# ==================== 核心功能 ====================

def get_backend_caps():
    """获取所有后端能力"""
    caps = {'pillow': {}, 'pyav': {}, 'legacy': {}, 'available': {}}
    
    # 后端可用性
    backends = {'pillow': 'PIL.Image', 'pyav': 'av', 'opencv': 'cv2', 
                'tifffile': 'tifffile', 'rawpy': 'rawpy'}
    for name, mod in backends.items():
        try:
            importlib.import_module(mod)
            caps['available'][name] = True
        except:
            caps['available'][name] = False
    
    # Pillow读写能力
    if caps['available']['pillow']:
        try:
            from PIL import Image
            for ext, fmt in Image.registered_extensions().items():
                ext = ext.lower()
                in_open = fmt in Image.OPEN
                can_read = in_open and isinstance(Image.OPEN[fmt], tuple) and Image.OPEN[fmt][1] is not None
                can_write = (fmt in Image.SAVE) or (fmt in Image.SAVE_ALL)
                caps['pillow'][ext] = (can_read, can_write)
        except:
            caps['pillow'] = {}
    
    # PyAV编解码器 - 直接获取编码器/解码器集合
    if caps['available']['pyav']:
        try:
            import av
            caps['pyav']['encoders'] = set()
            caps['pyav']['decoders'] = set()
            for codec_name in av.codecs_available:
                try:
                    encoder = av.Codec(codec_name, 'w')
                    decoder = av.Codec(codec_name, 'r')
                    if encoder.type == 'video':
                        caps['pyav']['encoders'].add(codec_name.lower())
                    if decoder.type == 'video':
                        caps['pyav']['decoders'].add(codec_name.lower())
                except:
                    continue
        except Exception as e:
            print(f"PyAV初始化失败: {e}")
            caps['pyav'] = {}
    
    # Legacy编解码器
    from imageio.config import known_plugins
    for name, config in known_plugins.items():
        if config.is_legacy and config.format:
            modes = config.format.modes
            caps['legacy'][name] = ('i' in modes or 'I' in modes, 'v' in modes or 'V' in modes)
    
    return caps

def test_opencv(ext):
    """测试OpenCV扩展名"""
    if not hasattr(test_opencv, '_cv2'):
        try:
            test_opencv._cv2 = __import__('cv2')
        except:
            return False, False
    
    try:
        img = np.zeros((50, 50, 3), np.uint8)
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as f:
            path = f.name
        success = test_opencv._cv2.imwrite(path, img)
        if success:
            read = test_opencv._cv2.imread(path) is not None
            os.unlink(path)
            return True, read
        return False, False
    except:
        return False, False

def get_media_type(ext, prio, videos):
    """确定媒体类型 - 按指定优先级"""
    # 1. 视频类（最高优先级）
    if ext in videos:
        return '视频类'
    
    # 2. 科学医学类
    for p in prio:
        if any(k in p.upper() for k in ['ITK', 'DICOM', 'FEI', 'FITS', 'GDAL', 'SPE', "TIFFFILE"]):
            return '科学医学类'
    
    # 3. RAW相机类
    for p in prio:
        if 'RAW' in p or 'LYTRO' in p or 'rawpy' in p:
            return 'RAW相机类'
    
    # 4. Pillow类
    for p in prio:
        if 'PIL' in p or p == 'pillow':
            return '图像类 (PIL/pillow)'
    
    # 5. FreeImage类
    for p in prio:
        if '-FI' in p or p == 'freeimage':
            return '图像类 (FreeImage)'
    
    # 6. OpenCV类
    for p in prio:
        if p == 'opencv':
            return '图像类 (OpenCV)'
    
    # 7. 其他类
    return '其他类'

# ==================== 主分析 ====================

def analyze():
    """分析所有扩展名"""
    caps = get_backend_caps()
    videos = {e.extension if hasattr(e, 'extension') else e for e in ext_module.video_extensions}
    
    # 初始化结果字典，按指定顺序
    results = {
        '视频类': {'read': [], 'write': [], 'total': 0},
        '科学医学类': {'read': [], 'write': [], 'total': 0},
        'RAW相机类': {'read': [], 'write': [], 'total': 0},
        '图像类 (PIL/pillow)': {'read': [], 'write': [], 'total': 0},
        '图像类 (FreeImage)': {'read': [], 'write': [], 'total': 0},
        '图像类 (OpenCV)': {'read': [], 'write': [], 'total': 0},
        '其他类': {'read': [], 'write': [], 'total': 0}
    }
    
    for ext, exts in ext_module.known_extensions.items():
        if not exts:
            continue
        prio = exts[0].priority
        
        # 找第一个可用后端
        read, write, backend = False, False, None
        for p in prio:
            if p in caps['legacy']:
                read, write = caps['legacy'][p]
                backend = p
                break
            elif p in caps['available'] and caps['available'][p]:
                if p in ['pillow', 'PIL']:
                    if ext.lower() in caps['pillow']:
                        read, write = caps['pillow'][ext.lower()]
                        backend = 'pillow'
                        break
                elif p == 'pyav' and caps['pyav']:
                    # 简单粗暴: 去掉点号直接查询
                    codec_name = ext.lstrip('.').lower()
                    
                    # 只在编解码器集合中查询（按你要求，不用映射表）
                    can_read = codec_name in caps['pyav']['decoders']
                    can_write = codec_name in caps['pyav']['encoders']
                    
                    # 对于常见视频格式，如果pyav可用但未找到对应编解码器，保守假设支持
                    common_video_ext = {'.mp4', '.avi', '.mov', '.mkv', '.webm', '.flv', '.mpeg', '.mpg', '.wmv'}
                    if not can_read and not can_write and ext in common_video_ext:
                        read, write = True, True
                    else:
                        read, write = can_read, can_write
                    
                    backend = 'pyav'
                    break
                elif p == 'opencv':
                    read, write = test_opencv(ext)
                    backend = 'opencv'
                    break
                else:
                    read = write = True
                    backend = p
                    break
        
        # 分类存储
        media_type = get_media_type(ext, prio, videos)
        results[media_type]['total'] += 1
        if read:
            results[media_type]['read'].append(ext)
        if write:
            results[media_type]['write'].append(ext)
    
    return results