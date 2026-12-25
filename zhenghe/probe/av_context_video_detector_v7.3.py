#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV CodecContext Detector v7.3 - 精简版
=================================================================
架构：Pre(探测) -> Core(测试/分析) -> Post(统计/导出)
"""

import sys
import os
import importlib
import functools
import time
from typing import Dict, Any, List, Tuple, Optional
from collections import defaultdict

import av

_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path:
    sys.path.insert(0, _parent_dir)

pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))
Destructor = pkg.Destructor
import av_codec_detector

__version__ = "v7.3.0"
_BASE_PREFIX = "av_context_video"


# ============================================================================
# Pre - 仅探测原始数据
# ============================================================================

class ContextPre:
    MAX_DEPTH, SKIP_KEYS = 6, ["codec"]
    DEPENDENCIES = ['omni.object_destructor', 'omni.common_utils', 'av_codec_detector']

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        av_codec_cleaned = av_codec_detector.get_cleaned() if av_codec_detector else {}
        sample_ctx = next((av.CodecContext.create(n, 'w') for n, i in list(av_codec_cleaned.items())[:5]
                          if isinstance(i, dict) and i.get("is_encoder") 
                          and not isinstance(i.get("is_encoder"), bool) 
                          and (lambda c: c.open() or c)(av.CodecContext.create(n, 'w'))), None)
        
        print(f"  [PRE] Structure sample: {'Yes' if sample_ctx else 'No'}")
        analysis = Destructor(max_depth=cls.MAX_DEPTH).run_analysis(
            [sample_ctx] if sample_ctx else [], skip_keys=cls.SKIP_KEYS)
        return {k: analysis[k] for k in ['structure', 'raw_data']}


# ============================================================================
# Core - 测试、分析、整合
# ============================================================================

class ContextCore:
    RESOLUTIONS = [(15360, 8640), (10240, 4320), (8192, 4320), (7680, 4320), 
                   (3840, 2160), (2560, 1440), (1920, 1080), (1280, 720), (128, 128), (64, 64), (32, 32)]
    SPECIAL_RESOLUTIONS = {
        'h263': [(1408, 1152), (704, 576), (352, 288), (176, 144), (128, 96)],
        'h261': [(352, 288), (176, 144)],
        'dvvideo': [(720, 576), (720, 480), (608, 576), (512, 480)],
    }
    FRAMERATES = [960, 480, 300, 240, 144, 120, 60, 12, 6, 1]
    DETAILED_TIMING = ['svt', 'jpeg2000', 'vp9', 'nvenc', 'mf', 'qsv']
    
    DNxHD_COMBINATIONS = [
        ('yuv422p', 'dnxhd', (1920, 1080)),
        ('yuv422p', 'dnxhr_lb', (10240, 4320)),
        ('yuv422p', 'dnxhr_sq', (10240, 4320)),
        ('yuv422p', 'dnxhr_hq', (10240, 4320)),
        ('yuv422p10le', 'dnxhr_hqx', (10240, 4320)),
        ('yuv444p10le', 'dnxhr_444', (10240, 4320)),
        ('gbrp10le', 'dnxhr_444', (10240, 4320)),
    ]
    
    DNxHD_BITRATE = {
        'dnxhd': {(1920, 1080): {1: 36000000, 12: 45000000, 24: 90000000, 30: 115000000, 
                                60: 145000000, 120: 220000000, 144: 175000000, 240: 185000000},
                  (1280, 720): {24: 50000000, 30: 65000000, 60: 100000000}},
    }

    @classmethod
    def process(cls, pre: Dict[str, Any]) -> Dict[str, Any]:
        t0, av_codec_cleaned = time.time(), av_codec_detector.get_cleaned() or {}
        video_codecs = {n: i for n, i in av_codec_cleaned.items() 
                       if isinstance(i, dict) and i.get("type") == "video"}
        
        encoders = cls._classify(video_codecs)
        cats = {k: len(v) for k, v in encoders.items()}
        print(f"    [CORE] Total: {sum(cats.values())} (N:{cats['normal']}/S:{cats['special']}/H:{cats['hardware']}/V:{cats['nvenc']})")

        probe_results, all_timings, cat_timings = {}, [], defaultdict(list)
        
        for cat, codec_dict in [('NORMAL', encoders['normal']), ('SPECIAL', encoders['special']), 
                                ('HW', encoders['hardware']), ('NVENC', encoders['nvenc'])]:
            if not codec_dict:
                continue
            cat_t0 = time.time()
            print(f"\n    [CORE] [{cat}] Testing {len(codec_dict)}...")
            
            for idx, name in enumerate(sorted(codec_dict.keys()), 1):
                print(f"      [{cat} {idx:3}/{len(codec_dict)}] {name:25}", end='\r')
                info = codec_dict[name]
                result, detail = (cls._probe_dnxhd(info) if name == 'dnxhd' 
                                 else cls._probe_standard(name, info, cat == 'SPECIAL'))
                probe_results[name] = result
                all_timings.append((name, detail["total_ms"], cat, detail))
                cat_timings[cat].append((name, detail["total_ms"], detail))
            
            print(f"      [{cat}] Done{' '*40}")
            cat_timings[cat].append(("__CAT__", (time.time() - cat_t0) * 1000, {}))

        cls._print_report(all_timings, cat_timings, time.time() - t0)
        return {
            'cleaned': cls._build_cleaned(video_codecs, probe_results),
            '_probe_stats': {
                'total_ms': (time.time() - t0) * 1000,
                'encoder_details': [{n: d} for n, _, _, d in all_timings],
                'category_timings': {k: [(n, m) for n, m, _ in v if n != "__CAT__"] 
                                     for k, v in cat_timings.items()}
            },
            'structure': pre.get('structure'),
            'raw_data': pre.get('raw_data'),
        }

    @classmethod
    def _classify(cls, video_codecs: Dict) -> Dict[str, Dict]:
        result = {k: {} for k in ['normal', 'special', 'hardware', 'nvenc']}
        special = {'dnxhd', 'h263', 'h261', 'dvvideo'}
        
        for name, info in video_codecs.items():
            if not (isinstance(info, dict) and info.get("is_encoder") 
                    and not isinstance(info.get("is_encoder"), bool)):
                continue
            
            lower = name.lower()
            
            # 分类判断（按优先级顺序）
            if '_nvenc' in lower:
                # NVENC 通常有多个配置，不依赖单一 hw_config
                key = 'nvenc'
            elif '_mf' in lower:
                # MediaFoundation 不依赖 hw_config，直接通过
                key = 'hardware'
            elif any(x in lower for x in ['_qsv', '_d3d12va', '_vaapi', '_videotoolbox', '_dxva2', '_cuvid', '_cuda']):
                # 需要 hw_config 的硬件编码器：检查可用配置
                if not cls._has_usable_hw_config(info):
                    print(f"      [WARN] {name}: 无可用硬件配置，跳过测试")
                    continue
                key = 'hardware'
            elif name in special:
                key = 'special'
            else:
                key = 'normal'
                
            result[key][name] = info
        return result

    @classmethod
    def _has_usable_hw_config(cls, info: Dict) -> bool:
        """检查编码器是否有可用的硬件配置（_mf 除外）"""
        encoder_info = info.get('is_encoder', {})
        if not isinstance(encoder_info, dict):
            return False
            
        hw_configs = encoder_info.get('hardware_configs', [])
        if not hw_configs:
            return False
            
        # 检查是否有任何配置标记为 is_supported: true
        for config in hw_configs:
            if not isinstance(config, dict):
                continue
            # 明确支持
            if config.get('is_supported') is True:
                return True
            # 兼容旧版：没有 is_supported 字段但有 device_type，视为可能可用
            if 'is_supported' not in config and config.get('device_type'):
                return True
                
        return False

    @classmethod
    def _is_detailed(cls, name: str) -> bool:
        return any(k in name.lower() for k in cls.DETAILED_TIMING)

    @classmethod
    def _probe_standard(cls, name: str, info: Dict, is_special: bool) -> Tuple[Dict, Dict]:
        formats = info.get('is_encoder', {}).get('video_formats', ['yuv420p'])
        resolutions = cls.SPECIAL_RESOLUTIONS.get(name) if is_special else cls.RESOLUTIONS
        detailed = cls._is_detailed(name)
        
        config_times, t0, errors, valid = ([] if detailed else None), time.perf_counter(), [], {}
        
        for fmt in formats[:3]:
            for w, h in resolutions:
                for fps in cls.FRAMERATES:
                    t1 = time.perf_counter()
                    success, error = cls._try_open(name, fmt, w, h, fps)  # 解包返回值
                    elapsed = (time.perf_counter() - t1) * 1000
                    
                    if success:
                        valid.setdefault(fmt, {}).setdefault(f"{w}x{h}", []).append(fps)
                        if detailed:
                            config_times.append((f"{fmt}@{w}x{h}@{fps}fps", elapsed))
                    else:
                        errors.append(error)  # 收集错误信息！
            
            # 可选：限制错误数量，避免内存爆炸
            if len(errors) > 100:
                errors.append(f"... ({len(errors)} total errors, truncated)")
                break
        
        total_ms = max((time.perf_counter() - t0) * 1000, 0.1)
        
        # 去重并统计错误类型
        from collections import Counter
        error_counts = Counter(errors)
        top_errors = [f"{err} (x{count})" for err, count in error_counts.most_common(10)]
        
        detail = {
            "total_ms": total_ms, 
            "strategy": "special" if is_special else "standard",
            "config_count": sum(len(v) for v in valid.values()),
            "_config_times": config_times if detailed else None,
            "_error_samples": top_errors  # 添加错误样本
        }
        
        if not valid:
            return {
                "failed": True, 
                "probe_errors": top_errors or ["No valid configurations"],  # 现在包含具体错误
            }, detail
        
        return {
            "valid_configs": valid, 
            "max_resolution": cls._max_res(valid), 
        }, detail

    @classmethod
    def _probe_dnxhd(cls, info: Dict) -> Tuple[Dict, Dict]:
        t0 = time.time()
        valid_combos, failed = [], []
        
        for pix_fmt, profile, max_hint in cls.DNxHD_COMBINATIONS:
            test_res = (1920, 1080) if profile == 'dnxhd' else (3840, 2160)
            if cls._test_dnxhd(pix_fmt, profile, *test_res, 24, cls._dnxhd_rate(profile, *test_res, 24)):
                boundary = cls._dnxhd_boundary(pix_fmt, profile, max_hint)
                valid_combos.append({**boundary, 'pixel_format': pix_fmt, 'profile': profile})
            else:
                failed.append(f"{pix_fmt}+{profile}")
        
        total_ms = (time.time() - t0) * 1000
        detail = {"total_ms": total_ms, "strategy": "dnxhd", "valid_combos": len(valid_combos)}
        
        if not valid_combos:
            return {
                "failed": True, 
                "probe_errors": [f"No valid combinations: {', '.join(failed)}"] if failed else ["No valid combinations"]
            }, detail
        
        # 按 "pixel_format+profile" 作为键存储
        valid_configs = {}
        for c in valid_combos:
            fmt, profile = c['pixel_format'], c['profile']
            max_w, max_h = c['max_res']
            min_w, min_h = c['min_res']
            
            # 修正：使用完整的分辨率列表，包含所有测试过的分辨率
            if profile == 'dnxhd':
                # 包含从 max_res 递减到 min_res 的标准分辨率
                all_res = ['1920x1080', '1280x720', '720x480', '720x576', 
                          '640x360', '320x180', '128x128', '64x64', '32x32']
            else:
                all_res = [f'{max_w}x{max_h}', '3840x2160', '1920x1080', 
                          '1280x720', '640x360', '320x180', '128x128', '64x64', '32x32']
            
            # 过滤出实际在边界内的分辨率
            valid_res = {}
            for r in all_res:
                w, h = map(int, r.split('x'))
                if min_w <= w <= max_w and min_h <= h <= max_h:
                    valid_res[r] = c['fps_range']
            
            # 组合键: "pixel_format+profile"
            combo_key = f"{fmt}+{profile}"
            valid_configs[combo_key] = valid_res
        
        return {
            "valid_configs": valid_configs,
            "max_resolution": cls._max_res_dnxhd(valid_combos),
            "combination_details": valid_combos
        }, detail

    @classmethod
    def _max_res_dnxhd(cls, combos: List[Dict]) -> Dict:
        """从 combo 列表计算全局最大分辨率"""
        max_p, result = 0, {"width": 0, "height": 0, "formats": []}
        
        for c in combos:
            w, h = c['max_res']
            p = w * h
            if p > max_p:
                max_p = p
                result = {"width": w, "height": h, "formats": [c['pixel_format']]}
            elif p == max_p and c['pixel_format'] not in result["formats"]:
                result["formats"].append(c['pixel_format'])
        
        return result

    @classmethod
    def _dnxhd_boundary(cls, pix_fmt: str, profile: str, max_hint: Tuple[int, int]) -> Dict:
        test_res = (cls.RESOLUTIONS if max_hint[0] > 1920 else 
                   [(1920, 1080), (1280, 720), (640, 360), (320, 180), (128, 128), (64, 64), (32, 32)])
        
        max_res = next(((w, h) for w, h in test_res 
                       if cls._test_dnxhd(pix_fmt, profile, w, h, 24, cls._dnxhd_rate(profile, w, h, 24))), max_hint)
        min_res = next(((w, h) for w, h in [(32, 32), (64, 64), (128, 128), (320, 180)] 
                       if cls._test_dnxhd(pix_fmt, profile, w, h, 1, cls._dnxhd_rate(profile, w, h, 1))), (32, 32))
        
        return {'max_res': max_res, 'min_res': min_res, 
                'fps_range': (cls.FRAMERATES if max_res[0] >= 1920 else [1, 6, 12, 24, 30, 60])}

    @classmethod
    def _test_dnxhd(cls, pix_fmt: str, profile: str, w: int, h: int, fps: int, bitrate: int) -> bool:
        try:
            ctx = av.CodecContext.create('dnxhd', 'w')
            ctx.pix_fmt, ctx.width, ctx.height, ctx.framerate, ctx.bit_rate = pix_fmt, w, h, fps, bitrate
            if hasattr(ctx, 'options'):
                ctx.options['profile'] = profile
            ctx.open()
            return True
        except:
            return False

    @classmethod
    def _dnxhd_rate(cls, profile: str, w: int, h: int, fps: int) -> int:
        if profile == 'dnxhd':
            tbl = cls.DNxHD_BITRATE.get('dnxhd', {}).get((w, h), {24: w * h * 3})
            return tbl.get(min(tbl.keys(), key=lambda x: abs(x - fps)), w * h * 3)
        base = w * h * 3
        return base // 4 if fps <= 1 else base if fps <= 30 else base * 2 if fps <= 60 else base * 4

    @classmethod
    def _try_open(cls, name: str, fmt: str, w: int, h: int, fps: int) -> Tuple[bool, Optional[str]]:
        """返回 (是否成功, 错误信息)"""
        try:
            ctx = av.CodecContext.create(name, 'w')
            ctx.pix_fmt, ctx.width, ctx.height, ctx.framerate, ctx.bit_rate = fmt, w, h, fps, w * h * 3
            ctx.open()
            return True, None
        except Exception as e:
            # error_msg = f"[{name}] {fmt}@{w}x{h}@{fps}fps: {str(e)}"
            return False, str(e)

    @classmethod
    def _max_res(cls, valid: Dict) -> Dict:
        max_p, result = 0, {"width": 0, "height": 0, "formats": []}
        for fmt, cfgs in valid.items():
            if fmt == 'profiles':
                continue
            for res in (r for r in cfgs.keys() if r != 'profiles'):
                w, h = map(int, res.split('x'))
                p = w * h
                if p > max_p:
                    max_p, result = p, {"width": w, "height": h, "formats": [fmt]}
                elif p == max_p:
                    result["formats"].append(fmt)
        return result

    @classmethod
    def _print_report(cls, all_timings: List, cat_timings: Dict, total_sec: float):
        print(f"\n    [CORE] {'='*60}\n    [CORE] PROBE COMPLETED: {total_sec:.1f}s")
        
        sorted_all = sorted([t for t in all_timings if not t[0].startswith("__")], key=lambda x: -x[1])
        print(f"    [CORE] Global Top 5:\n" + 
              "\n".join(f"      [{c:8}] {n:25}: {m:8.1f}ms" for n, m, c, _ in sorted_all[:5]))
        
        for cat in ["NORMAL", "SPECIAL", "HW", "NVENC"]:
            if cat not in cat_timings:
                continue
            times = [t for t in cat_timings[cat] if not t[0].startswith("__")]
            if not times:
                continue
            total_ms = sum(t[1] for t in times)
            print(f"\n    [CORE] [{cat:8}] {len(times)} enc, {total_ms/1000:.1f}s, avg:{total_ms/len(times):.0f}ms")
            print(f"    [CORE]   [{cat}] Top 5:\n" + 
                  "\n".join(f"      {n:25}: {max(m,0.1):8.1f}ms" for n, m, _ in sorted(times, key=lambda x: -x[1])[:5]))
        
        detailed = [(n, m, d) for n, m, c, d in all_timings if cls._is_detailed(n) and d.get("_config_times")]
        if detailed:
            print(f"\n    [CORE] [DETAILED] {len(detailed)} encoders")
            by_kw = defaultdict(list)
            for n, m, d in detailed:
                by_kw[next(k for k in cls.DETAILED_TIMING if k in n.lower())].append((n, m, d))
            for kw in sorted(by_kw.keys()):
                print(f"    [CORE]   [{kw.upper()}]:")
                for n, m, d in sorted(by_kw[kw], key=lambda x: -x[1]):
                    print(f"      {n}: {max(m,0.1):.1f}ms")
                    for cfg, cms in sorted(d["_config_times"], key=lambda x: -x[1])[:5]:
                        print(f"        {cfg:45}: {max(cms,0.1):6.1f}ms")
        print(f"    [CORE] {'='*60}")

    @classmethod
    def _build_cleaned(cls, video_codecs, probe_results):
        return {
            n: {
                **i, 
                "context": r  # r 已经是纯净的，没有 _timing
            } 
            for n, i in video_codecs.items() 
            if i.get("type") == "video" and (r := probe_results.get(n))
        }


# ============================================================================
# Post - 统计、导出
# ============================================================================

class ContextPost:
    EXPORT_SCHEMA = ["cleaned", "encoders"]

    @classmethod
    def process(cls, core: Dict[str, Any]) -> Dict[str, Any]:
        cleaned = core.get('cleaned', {})
        
        tested = {n: d for n, d in cleaned.items() if 'context' in d and 
                  ('valid_configs' in d['context'] or d['context'].get('failed'))}
        encoders = {n: d for n, d in tested.items() if 'valid_configs' in d.get('context', {})}
        failed = {n: d for n, d in tested.items() if d.get('context', {}).get('failed')}
        
        print(f"  [POST] Tested: {len(tested)}, Success: {len(encoders)}, Failed: {len(failed)}")
        if failed:
            cls._print_failed(failed)
        
        cls._print_stats(encoders, tested)
        return {"cleaned": cleaned, "encoders": encoders, "_export_schema": cls.EXPORT_SCHEMA}

    @classmethod
    def _print_failed(cls, failed: Dict):
        print(f"\n  [POST] Failed ({len(failed)}):")
        for name in sorted(failed.keys()):
            ctx = failed[name].get('context', {})
            errors = ctx.get('probe_errors', [])  # 合并后的错误
            all_errors = ctx.get('all_errors', [])  # 原始所有错误
            
            print(f"\n    {name}:")
            # 打印合并后的错误（带计数）
            for err in errors[:5]:  # 显示前5种不同错误
                print(f"      - {err}")
            
            # 如果有更多不同错误，显示统计
            if len(errors) > 5:
                print(f"      ... and {len(errors) - 5} more error types")
            
            # 显示原始错误总数
            if all_errors:
                print(f"      (Total {len(all_errors)} failed attempts)")

    @classmethod
    def _print_stats(cls, encoders: Dict, all_tested: Dict):
        total, all_res, all_fps = len(all_tested), [f"{w}x{h}" for w, h in ContextCore.RESOLUTIONS], ContextCore.FRAMERATES
        
        # 收集支持数据
        res_support, fps_support = defaultdict(set), defaultdict(set)
        for n, d in encoders.items():
            for fmt, cfgs in d.get('context', {}).get('valid_configs', {}).items():
                if fmt == 'profiles':
                    continue
                for res, fps_list in cfgs.items():
                    if res in all_res:
                        res_support[res].add(n)
                    if isinstance(fps_list, list):
                        for fps in fps_list:
                            if isinstance(fps, int):
                                fps_support[fps].add(n)
        
        print(f"\n  [POST] {'='*60}")
        print(f"\n  [POST] Resolution Support ({len(all_res)} tested, {total} total):")
        for res in all_res:
            uns = sorted(set(all_tested.keys()) - res_support.get(res, set()))
            print(f"    {res:12} : {len(res_support.get(res, []))} supported" + (f"\n                   uns: {uns}" if uns else ""))
        
        # Special
        special = {'h263': [(1408, 1152), (704, 576), (352, 288), (176, 144), (128, 96)],
                   'h261': [(352, 288), (176, 144)], 'dvvideo': [(720, 576), (720, 480), (608, 576), (512, 480)]}
        print(f"\n  [POST] Special Resolutions:")
        for codec, resolutions in special.items():
            if codec not in encoders:
                continue
            valid = encoders[codec].get('context', {}).get('valid_configs', {})
            sup = [f"{w}x{h}" for w, h in resolutions if any(f"{w}x{h}" in c for c in valid.values() if isinstance(c, dict))]
            print(f"    {codec:12} : {sup or 'none'}")

        # DNxHD - 修复后的报告逻辑
        if 'dnxhd' in encoders:
            dnxhd_data = encoders['dnxhd'].get('context', {})
            combos = dnxhd_data.get('combination_details', [])
            valid_configs = dnxhd_data.get('valid_configs', {})
            
            if combos:
                print(f"\n  [POST] DNxHD ({len(combos)} combos):")
                for combo in combos:
                    fmt = combo['pixel_format']
                    profile = combo['profile']
                    max_res = combo['max_res']
                    min_res = combo['min_res']
                    fps_range = combo.get('fps_range', [])
                    
                    # 正确的键名是 "fmt+profile"
                    combo_key = f"{fmt}+{profile}"
                    combo_configs = valid_configs.get(combo_key, {})
                    
                    # 收集该组合支持的分辨率（排除非分辨率键）
                    supported_res = [
                        res for res in combo_configs.keys() 
                        if isinstance(combo_configs[res], list)  # 值应该是fps列表
                    ]
                    
                    print(f"    {fmt}+{profile}: {min_res[0]}x{min_res[1]} to {max_res[0]}x{max_res[1]}")
                    if supported_res:
                        # 按分辨率从大到小排序
                        sorted_res = sorted(
                            supported_res, 
                            key=lambda x: -int(x.split('x')[0])
                        )
                        print(f"      Resolutions: {', '.join(sorted_res)}")
                    if fps_range:
                        print(f"      FPS: {fps_range}")
            else:
                print(f"\n  [POST] DNxHD: No valid combinations")

        # Framerate
        print(f"\n  [POST] Framerate Support ({len(all_fps)} tested):")
        for fps in all_fps:
            uns = sorted(set(all_tested.keys()) - fps_support.get(fps, set()))
            print(f"    {fps:3d} fps : {len(fps_support.get(fps, []))} supported" + (f"\n                   uns: {uns}" if uns else ""))
        
        print(f"\n  [POST] {'='*60}")


# ============================================================================
# API
# ============================================================================

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    return pkg.run_with_meta_check(
        prefix=_BASE_PREFIX,
        func_pre=ContextPre.produce,
        func_core=ContextCore.process,
        func_post=ContextPost.process,
        context_objects=[ContextPre, ContextCore, ContextPost],
        script_version=__version__,
        verbose=True
    )

def get_cleaned(): return _get_cached_pipeline_result()[0].get("cleaned", {})
def get_encoders(): return _get_cached_pipeline_result()[0].get("encoders", {})
def get_meta(): return _get_cached_pipeline_result()[1]

def main():
    print(f"\n{'='*60}\n🚀 AV CodecContext Detector (Video) {__version__}\n{'='*60}")
    data, meta, updated = _get_cached_pipeline_result()
    failed = sum(1 for d in data.get('cleaned', {}).values() if d.get('context', {}).get('failed'))
    print(f"  cleaned: {len(data.get('cleaned', {}))}, encoders: {len(data.get('encoders', {}))}, failed: {failed}")
    if updated:
        pkg.get_export_manager(prefix=_BASE_PREFIX).export_all(data)
    else:
        print("💾 缓存有效，跳过导出")

if __name__ == "__main__":
    main()