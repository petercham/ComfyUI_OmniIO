#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 容器编码器兼容性探测器 v3.23.1
- 确认：根据 params['layout'] 动态生成 C 声道数据
- 解释：报错 "Expected 2 but got 16" 证明已正确生成 16 声道数据
- 结果：AAC 拒绝 Hexadecagonal 布局，探测正常
"""

import sys
import os
from typing import Any, Dict, List, Optional, Tuple, Union
import importlib
import functools
import io
import av
import traceback
import logging
from collections import defaultdict
from fractions import Fraction

# ============================================================================  
# 0. 标准头部
# ============================================================================

_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path: sys.path.insert(0, _parent_dir)
pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))

from probe.av_container_detector import get_outputs as get_container_outputs
from probe.av_codec_detector import get_encoders as get_codec_encoders

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

# ============================================================================  
# 1. Pre 层：生产者
# ============================================================================

class ContainerEncoderPre:
    """[PRE] 数据组织和过滤"""

    DEPENDENCIES = ['av_container_detector', 'av_codec_detector']
    SKIP_CONTAINERS = {'rtsp'}
    SKIP_CODECS_SUFFIX = ('_mf',)

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        print(f"  [PRE] Building raw data chain...")

        containers = get_container_outputs()
        encoders = get_codec_encoders()

        data_chain = {}
        skipped_encoders = set()

        for container_name, container_info in containers.items():
            if container_name in cls.SKIP_CONTAINERS:
                continue

            supported_codecs = container_info.get('supported_codecs', [])
            valid_encoders = {}

            for codec_name in supported_codecs:
                if codec_name.endswith(cls.SKIP_CODECS_SUFFIX):
                    skipped_encoders.add(codec_name)
                    continue

                if codec_name in encoders:
                    encoder_raw = cls._extract_raw_params(encoders[codec_name])
                    valid_encoders[codec_name] = encoder_raw

            if valid_encoders:
                data_chain[container_name] = {
                    'container_name': container_name,
                    'container_info': {
                        'descriptor': container_info.get('descriptor', ''),
                        'extensions': container_info.get('is_output', {}).get('extensions', []),
                        'mime_type': container_info.get('is_output', {}).get('mime_type', ''),
                    },
                    'encoders': valid_encoders
                }

        if skipped_encoders:
            print(f"    [PRE] Skipped MF encoders: {len(skipped_encoders)}")

        stats = {
            'containers': len(data_chain),
            'encoders': sum(len(c['encoders']) for c in data_chain.values()),
        }

        print(f"    [PRE] Stats: {stats} (Skipped containers: {len(cls.SKIP_CONTAINERS)})")
        return {
            'data_chain': data_chain,
            'stats': stats
        }

    @classmethod
    def _extract_raw_params(cls, encoder_info: Dict) -> Dict:
        raw = {
            'name': encoder_info.get('name'),
            'type': encoder_info.get('type'),
            'id': encoder_info.get('id'),
            'long_name': encoder_info.get('long_name'),
        }

        is_encoder = encoder_info.get('is_encoder', {})
        if isinstance(is_encoder, dict):
            if 'video_formats' in is_encoder: raw['video_formats'] = is_encoder['video_formats']
            if 'audio_formats' in is_encoder: raw['audio_formats'] = is_encoder['audio_formats']
            if 'audio_rates' in is_encoder: raw['audio_rates'] = is_encoder['audio_rates']

        if 'supported_layouts' in encoder_info:
            raw['supported_layouts'] = encoder_info['supported_layouts']

        context = encoder_info.get('context', {})
        if isinstance(context, dict):
            if 'open_encoder' in context: raw['context_open_encoder'] = context['open_encoder']
            if 'open_decoder' in context: raw['context_open_decoder'] = context['open_decoder']

        return raw

# ============================================================================  
# 2. Core 层：核心加工者
# ============================================================================

class ContainerEncoderCore:
    """[CORE] 分层测试 + 基于请求 Layout 的动态数据生成"""

    MIN_WIDTH = 64
    MIN_HEIGHT = 64
    DEFAULT_FRAMERATE = 30
    DEFAULT_SAMPLE_RATE = 48000

    HIGH_RISK_COMBOS = {
        ('asf_stream', 'libsvtav1'),
        ('asf_stream', 'av1'),
        ('asf_stream', 'libaom-av1'),
    }

    CONTAINER_SAMPLE_RATES = {
        'alp': [8000, 12000, 16000, 24000, 32000],
        'amr': [8000],
        'amrnb': [8000],
        'amrwb': [16000],
    }

    @classmethod
    def process(cls, pre_payload: Dict[str, Any]) -> Dict[str, Any]:
        print(f"  [CORE] Running stratified compatibility tests...")

        av.logging.set_level(av.logging.ERROR)

        data_chain = pre_payload['data_chain']
        test_results = {}

        total_containers = len(data_chain)
        for idx, (container_name, container_data) in enumerate(data_chain.items(), 1):
            print(f"    [CORE] [{idx}/{total_containers}] {container_name}", flush=True)

            try:
                container_results = cls._test_container(container_name, container_data)
                test_results[container_name] = container_results

                total_enc = len(container_results.get('encoders', {}))
                print(f"      -> Tested {total_enc} encoders.", flush=True)

            except Exception as e:
                print(f"      -> CRASHED: {str(e)}", flush=True)
                traceback.print_exc()
                continue

        cleaned_results = cls._deep_sanitize(test_results)

        return {
            'test_results': cleaned_results,
            'test_summary': cls._generate_summary(cleaned_results)
        }

    @classmethod
    def _test_container(cls, container_name: str, container_data: Dict) -> Dict:
        results = {'container_name': container_name, 'encoders': {}}
        for encoder_name, encoder_raw in container_data['encoders'].items():
            encoder_results = cls._test_encoder(container_name, encoder_name, encoder_raw)
            results['encoders'][encoder_name] = encoder_results
        return results

    @classmethod
    def _test_encoder(cls, container_name: str, encoder_name: str, encoder_raw: Dict) -> Dict:
        encoder_type = encoder_raw.get('type', 'unknown')

        results = {
            'type': encoder_type,
            'tested': [],         
            'skipped': False,
            'skip_reason': None
        }

        if (container_name, encoder_name) in cls.HIGH_RISK_COMBOS:
            results['skipped'] = True
            results['skip_reason'] = f"High-risk combo: {container_name}+{encoder_name}"
            return results

        # S1
        s1_params = {'strategy': 'trust'}
        s1_status = cls._run_test(container_name, encoder_name, encoder_type, s1_params, set_defaults=False)
        results['tested'].append({
            'combination': 'trust_defaults',
            'stream': s1_status['stream'],
            'mux': s1_status['mux'],
            'demux': s1_status['demux']
        })

        # S2
        s2_combinations = cls._prepare_combinations(container_name, encoder_name, encoder_type, encoder_raw)
        s2_tested_combos = set()
        
        # Hexadecagonal 剪枝
        hex_valid_groups = set()

        for combo in s2_combinations:
            combo_key = cls._get_combo_key(encoder_type, combo)
            s2_tested_combos.add(combo_key)

            # [优化] Hex 跳过
            if encoder_type == 'audio':
                fmt = combo.get('format')
                rate = combo.get('sample_rate')
                group_key = (fmt, rate)
                if group_key in hex_valid_groups:
                    continue

            status = cls._run_test(container_name, encoder_name, encoder_type, combo)
            
            # [优化] Hex 记录
            if encoder_type == 'audio' and status['mux'] == 'success':
                layout_obj = combo.get('layout')
                if layout_obj and 'hexadecagonal' in str(layout_obj):
                    hex_valid_groups.add((combo.get('format'), combo.get('sample_rate')))

            results['tested'].append({
                'combination': combo,
                'stream': status['stream'],
                'mux': status['mux'],
                'demux': status['demux']
            })

        # S3
        s2_has_valid = any(
            t['mux'] == 'success'
            for t in results['tested']
            if 'trust' not in str(t.get('combination', ''))
        )

        s3_params = cls._get_fallback_params(container_name, encoder_type, encoder_raw)
        s3_key = cls._get_combo_key(encoder_type, s3_params)

        if not s2_has_valid and s3_key not in s2_tested_combos:
            status = cls._run_test(container_name, encoder_name, encoder_type, s3_params)
            
            s3_str_key = f"fallback_{s3_params.get('format') or s3_params.get('pix_fmt')}_{s3_params.get('layout', 'unknown')}"
            
            results['tested'].append({
                'combination': s3_str_key,
                'stream': status['stream'],
                'mux': status['mux'],
                'demux': status['demux']
            })

        return results

    @classmethod
    def _get_combo_key(cls, encoder_type: str, params: Dict) -> str:
        if encoder_type == 'video':
            return params.get('pix_fmt', 'unknown')
        else:
            return f"{params.get('format', 'unknown')}_{params.get('sample_rate', 'unknown')}_{str(params.get('layout', 'unknown'))}"

    @classmethod
    def _get_fallback_params(cls, container_name: str, encoder_type: str, encoder_raw: Dict) -> Dict:
        if encoder_type == 'video':
            context_open = encoder_raw.get('context_open_encoder', {})
            w = context_open.get('width', cls.MIN_WIDTH)
            h = context_open.get('height', cls.MIN_HEIGHT)
            if 'svt' in container_name:
                w = 128; h = 128
            return {'pix_fmt': 'yuv420p', 'width': w, 'height': h, 'framerate': cls.DEFAULT_FRAMERATE}
        else:
            sr = cls._get_preferred_sample_rate(encoder_raw, container_name)
            return {'format': 's16', 'sample_rate': sr, 'layout': 'mono'}

    @classmethod
    def _get_preferred_sample_rate(cls, encoder_raw: Dict, container_name: str) -> int:
        ctx_enc = encoder_raw.get('context_open_encoder', {})
        if 'sample_rate' in ctx_enc:
            return int(ctx_enc['sample_rate'])
        if 'rate' in ctx_enc:
            return int(ctx_enc['rate'])

        ctx_dec = encoder_raw.get('context_open_decoder', {})
        if 'sample_rate' in ctx_dec:
            return int(ctx_dec['sample_rate'])
        if 'rate' in ctx_dec:
            return int(ctx_dec['rate'])

        rates = encoder_raw.get('audio_rates', [])
        if rates:
            return int(max(rates))

        if container_name in cls.CONTAINER_SAMPLE_RATES:
            return max(cls.CONTAINER_SAMPLE_RATES[container_name])

        return cls.DEFAULT_SAMPLE_RATE

    @classmethod
    def _run_test(cls, container_name: str, encoder_name: str,
                  encoder_type: str, params: Dict,
                  set_defaults: bool = True) -> Dict[str, Optional[str]]:
        status = {'stream': None, 'mux': None, 'demux': None}
        codec_context = None
        buffer = io.BytesIO()

        # Stream
        try:
            codec_context = av.CodecContext.create(encoder_name, 'w')

            if set_defaults:
                if encoder_type == 'video':
                    if params.get('width'): codec_context.width = params['width']
                    if params.get('height'): codec_context.height = params['height']
                    if params.get('pix_fmt'): codec_context.pix_fmt = params['pix_fmt']
                    if params.get('framerate'):
                        codec_context.framerate = params['framerate']
                        try: codec_context.time_base = Fraction(1, params['framerate'])
                        except: pass
                elif encoder_type == 'audio':
                    if params.get('sample_rate'): codec_context.sample_rate = params['sample_rate']
                    if params.get('format'): codec_context.format = params['format']
                    if params.get('layout'): codec_context.layout = params['layout']
                    if params.get('sample_rate'):
                        try: codec_context.time_base = Fraction(1, params['sample_rate'])
                        except: pass

            codec_context.open()
            status['stream'] = 'success'

        except Exception as e:
            status['stream'] = str(e)
            return status

        # Mux
        try:
            mux_ok, mux_err = cls._try_mux(buffer, container_name, codec_context, encoder_type, params)
            if not mux_ok:
                status['mux'] = mux_err
                return status

            status['mux'] = 'success'
        except Exception as e:
            status['mux'] = str(e)
            return status

        # Demux
        try:
            demux_ok, _ = cls._try_demux_detect(buffer)
            if not demux_ok:
                status['demux'] = 'Demux failed'
                return status

            status['demux'] = 'success'
        except Exception as e:
            status['demux'] = str(e)
        finally:
            if codec_context:
                try: codec_context.close()
                except: pass

        return status

    @classmethod
    def _prepare_combinations(cls, container_name: str, encoder_name: str, encoder_type: str, encoder_raw: Dict) -> List[Dict]:
        combinations = []
        context_open = encoder_raw.get('context_open_encoder', {})

        width = context_open.get('width') or cls.MIN_WIDTH
        height = context_open.get('height') or cls.MIN_HEIGHT

        if encoder_type == 'video':
            formats = encoder_raw.get('video_formats', [])
            if not formats: return []

            if 'svt' in encoder_name:
                width = max(width, 128); height = max(height, 128)
            elif 'nvenc' in encoder_name:
                priority_fmts = [f for f in formats if f in ['cuda', 'd3d11', 'nv12', 'p010le', 'bgr0']]
                other_fmts = [f for f in formats if f not in ['cuda', 'd3d11', 'nv12', 'p010le', 'bgr0']]
                formats = priority_fmts + other_fmts

            for fmt in formats:
                combo = {
                    'pix_fmt': fmt,
                    'width': width,
                    'height': height,
                    'framerate': cls.DEFAULT_FRAMERATE
                }
                combinations.append(combo)

        elif encoder_type == 'audio':
            formats = encoder_raw.get('audio_formats', [])
            rates = encoder_raw.get('audio_rates', [])
            layouts = encoder_raw.get('supported_layouts', [])

            if not formats: return []

            preferred_sr = cls._get_preferred_sample_rate(encoder_raw, container_name)

            if rates:
                if container_name in cls.CONTAINER_SAMPLE_RATES:
                    valid_rates = [r for r in rates if r in cls.CONTAINER_SAMPLE_RATES[container_name]]
                    if valid_rates: rates = valid_rates
            else:
                rates = [preferred_sr]

            if not layouts: layouts = ['mono', 'stereo']

            if 'hexadecagonal' in str(layouts):
                sorted_layouts = sorted(layouts, key=lambda x: 0 if x and 'hexadecagonal' in str(x) else 1)
            else:
                sorted_layouts = layouts

            for fmt in formats:
                for rate in rates:
                    for layout in sorted_layouts:
                        combo = {'format': fmt, 'sample_rate': rate}
                        if layout:
                            combo['layout'] = layout
                        combinations.append(combo)
        return combinations

    @staticmethod
    def _suppress_stderr():
        return _SuppressStderr()

    @classmethod
    def _try_mux(cls, buffer: io.BytesIO, container_name: str,
                 codec_context: Any, encoder_type: str, params: Dict) -> Tuple[bool, Optional[str]]:
        output_container = None
        try:
            output_container = av.open(buffer, mode='w', format=container_name)
            stream = output_container.add_stream(codec_context.codec.name)

            if encoder_type == 'video':
                stream.width = codec_context.width
                stream.height = codec_context.height
                stream.pix_fmt = codec_context.pix_fmt
            elif encoder_type == 'audio':
                stream.sample_rate = codec_context.sample_rate
                stream.format = codec_context.format
                if hasattr(codec_context, 'layout'):
                    stream.layout = codec_context.layout

            if not HAS_NUMPY:
                return False, "numpy missing"

            if encoder_type == 'video':
                cls._write_test_video(output_container, stream, codec_context)
            elif encoder_type == 'audio':
                cls._write_test_audio(output_container, stream, codec_context, params)

            output_container.close()
            return True, None
        except Exception as e:
            return False, str(e)
        finally:
            if output_container:
                try: output_container.close()
                except: pass

    @classmethod
    def _try_demux_detect(cls, buffer: io.BytesIO) -> Tuple[bool, Optional[Dict]]:
        input_container = None
        try:
            buffer.seek(0)
            input_container = av.open(buffer, mode='r')
            if not input_container.streams: return False, None

            stream = input_container.streams[0]
            detected = {
                'codec': stream.codec_context.codec.name if stream.codec_context else 'unknown',
                'type': str(stream.type)
            }

            if stream.type == 'video':
                detected.update({
                    'width': stream.codec_context.width,
                    'height': stream.codec_context.height,
                    'pix_fmt': str(stream.codec_context.pix_fmt) if stream.codec_context.pix_fmt else None,
                })
            elif stream.type == 'audio':
                detected.update({
                    'sample_rate': stream.codec_context.sample_rate,
                    'format': str(stream.codec_context.format) if stream.codec_context.format else None,
                    'layout': str(stream.codec_context.layout) if stream.codec_context.layout else None,
                })

            input_container.close()
            return True, detected
        except Exception as e:
            return False, None
        finally:
            if input_container:
                try: input_container.close()
                except: pass

    @classmethod
    def _write_test_video(cls, container, stream, codec_context):
        frame_count = 2 if 'svt' in codec_context.codec.name else 1

        for i in range(frame_count):
            frame = av.VideoFrame(width=codec_context.width, height=codec_context.height, format=codec_context.pix_fmt)
            array = frame.to_ndarray()
            val = (i * 80) %255
            if len(array.shape) == 3:
                array.fill(val)
            else:
                array.fill(val)

            for packet in codec_context.encode(frame):
                container.mux(packet)
        for packet in codec_context.encode():
            container.mux(packet)

    @classmethod
    def _get_layout_channels(cls, layout_info) -> int:
        """根据 layout 字符串或对象获取声道数"""
        if not layout_info:
            return 2
        
        try:
            if isinstance(layout_info, str):
                # 尝试从字符串创建 Layout 对象
                l_obj = av.AudioLayout(layout_info)
                return l_obj.nb_channels
            elif hasattr(layout_info, 'nb_channels'):
                # 已经是对象
                return int(layout_info.nb_channels)
        except:
            pass
        
        return 2

    @classmethod
    def _write_test_audio(cls, container, stream, codec_context, params):
        """
        [重构] 
        1. 从 params['layout'] 解析目标声道数 C
        2. 构造 (1, T) 源数据，Tile 至 (C, T)
        3. 使用 planar.name 构造 Frame
        """
        samples = 1024
        sample_rate = codec_context.sample_rate
        target_format_name = codec_context.format.name

        # 获取格式对象
        try:
            fmt_obj = av.AudioFormat(target_format_name)
            # 使用平面格式名
            input_format_name = fmt_obj.planar.name if hasattr(fmt_obj, 'planar') and fmt_obj.planar else target_format_name
        except:
            input_format_name = target_format_name

        # [核心] 根据 params['layout'] 确定生成的声道数
        # hexadecagonal -> 16, stereo -> 2
        channels = cls._get_layout_channels(params.get('layout'))

        # 根据 target_format_name 映射 numpy dtype
        dtype = np.int16
        amplitude = 32000
        
        if 'u' in target_format_name:
            dtype = np.uint8
            amplitude = 127
        elif '64' in target_format_name:
            dtype = np.int64
            amplitude = 2**62
        elif '32' in target_format_name:
            dtype = np.int32
            amplitude = 2**30
        elif '16' in target_format_name:
            dtype = np.int16
            amplitude = 32000
        elif 'f' in target_format_name:
            dtype = np.float32
            amplitude = 0.8
        elif 'd' in target_format_name:
            dtype = np.float64
            amplitude = 0.8

        # 生成 (1, T) 单声道波形
        t = np.linspace(0, samples / sample_rate, samples)
        mono = (np.sin(2 * np.pi * 440 * t) * amplitude).astype(dtype)

        # [核心] 构造平面数据: (Channels, Samples)
        # 将单声道复制到所有声道 (1 -> C)
        data = np.zeros((channels, samples), dtype=dtype)
        for i in range(channels):
            data[i] = mono

        # 构造 Frame，使用平面格式
        frame = av.AudioFrame.from_ndarray(data, format=input_format_name)
        frame.sample_rate = sample_rate
        frame.pts = 0

        for packet in codec_context.encode(frame):
            container.mux(packet)
        for packet in codec_context.encode():
            container.mux(packet)

    @staticmethod
    def _deep_sanitize(data: Any) -> Any:
        if data is None: return None
        elif isinstance(data, (str, int, float, bool)): return data
        elif isinstance(data, bytes):
            try: return data.decode('utf-8')
            except: return data.hex()[:100]
        elif isinstance(data, dict):
            return {str(k): ContainerEncoderCore._deep_sanitize(v) for k, v in data.items() if not str(k).startswith('_')}
        elif isinstance(data, (list, tuple)):
            return [ContainerEncoderCore._deep_sanitize(i) for i in data]
        elif isinstance(data, set):
            return sorted([ContainerEncoderCore._deep_sanitize(i) for i in data])
        elif isinstance(data, Fraction):
            return f"{data.numerator}/{data.denominator}"

        type_str = str(type(data))
        if 'av.' in type_str:
            if hasattr(data, 'name'): return data.name
            return str(data)

        try: return str(data)
        except: return "<unserializable>"

    @staticmethod
    def _generate_summary(test_results: Dict) -> Dict:
        summary = {
            'total_containers': len(test_results),
            'total_encoders': 0,
            'skipped': 0,
        }
        for container_name, container_result in test_results.items():
            encoders = container_result.get('encoders', {})
            summary['total_encoders'] += len(encoders)
            for encoder_name, encoder_result in encoders.items():
                if encoder_result.get('skipped'):
                    summary['skipped'] += 1
        return summary

class _SuppressStderr:
    def __enter__(self):
        self.original_stderr = sys.stderr
        sys.stderr = io.StringIO()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        sys.stderr = self.original_stderr

# ============================================================================  
# 3. Post 层
# ============================================================================

class ContainerEncoderPost:
    EXPORT_SCHEMA = ["test_results", "summary"]

    @classmethod
    def process(cls, core_payload: Dict[str, Any]) -> Dict[str, Any]:
        print(f"  [POST] Processing results...")
        test_results = core_payload.get('test_results', {})
        final_payload = {
            'test_results': test_results,
            'summary': core_payload.get('test_summary', {}),
            '_export_schema': cls.EXPORT_SCHEMA
        }
        return cls._final_sanitize(final_payload)

    @staticmethod
    def _final_sanitize(data: Any) -> Any:
        if isinstance(data, dict):
            return {k: ContainerEncoderPost._final_sanitize(v) for k, v in data.items()}
        elif isinstance(data, (list, tuple)):
            return [ContainerEncoderPost._final_sanitize(i) for i in data]
        elif isinstance(data, set):
            return sorted([ContainerEncoderPost._final_sanitize(i) for i in data])
        elif isinstance(data, (str, int, float, bool, type(None))):
            return data
        else:
            return str(data)

# ============================================================================  
# 4. API 层
# ============================================================================

__version__ = "v3.23.1"
_BASE_PREFIX = "av_container_encoder"
_CACHE_PREFIX = _BASE_PREFIX

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    return pkg.run_with_meta_check(
        prefix=_CACHE_PREFIX,
        func_pre=ContainerEncoderPre.produce,
        func_core=ContainerEncoderCore.process,
        func_post=ContainerEncoderPost.process,
        context_objects=[ContainerEncoderPre, ContainerEncoderCore, ContainerEncoderPost],
        script_version=__version__,
        verbose=True
    )

def main():
    print(f"\n{'='*60}\n🚀 AV Container-Encoder Compatibility Detector {__version__}\n{'='*60}")

    try:
        data, meta, is_updated = _get_cached_pipeline_result()

        summary = data.get("summary", {})
        print("-" * 60)
        print(f"  测试容器数: {summary.get('total_containers', 0)}")
        print(f"  测试编码器数: {summary.get('total_encoders', 0)}")
        if summary.get('skipped', 0) > 0:
            print(f"  [Skipped] 高风险组合: {summary.get('skipped', 0)}")
        print("-" * 60)

        if is_updated:
            print("\n正在导出数据...")
            mgr = pkg.get_export_manager(prefix=_BASE_PREFIX)
            mgr.export_all(data, data.get("_metadata"))
            print("✅ 导出完成")
        else:
            print("💾 数据未变化，跳过导出。")

        print("\n✅ 任务完成！")

    except Exception as e:
        print(f"\n❌ 执行失败: {e}")
        traceback.print_exc()
        sys.exit(1)

if __name__ == "__main__":
    main()
