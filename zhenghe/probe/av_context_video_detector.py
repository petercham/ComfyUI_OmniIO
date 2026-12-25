#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV CodecContext Detector v7.2 - 时间报告优化版
=================================================================
时间报告结构：
1. [CORE] PROBE COMPLETED + Global Top 5
2. 类别统计 [NORMAL/SPECIAL/HW/NVENC] + Top 5
3. DETAILED 细分（按关键字分组）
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

__version__ = "v7.2.0"
_BASE_PREFIX = "av_context_video"


# ============================================================================
# Pre
# ============================================================================

class ContextPre:
    MAX_DEPTH = 6
    SKIP_KEYS = ["codec"]
    DEPENDENCIES = ['omni.object_destructor', 'omni.common_utils', 'av_codec_detector']

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        av_codec_cleaned = av_codec_detector.get_cleaned() if av_codec_detector else {}
        sample_ctx = None
        
        for name, info in list(av_codec_cleaned.items())[:5]:
            if (isinstance(info, dict) and info.get("type") == "video" and 
                info.get("is_encoder") and not isinstance(info.get("is_encoder"), bool)):
                try:
                    sample_ctx = av.CodecContext.create(name, 'w')
                    sample_ctx.open()
                    break
                except:
                    continue
        
        print(f"  [PRE] Structure sample: {'Yes' if sample_ctx else 'No'}")
        
        probe = Destructor(max_depth=cls.MAX_DEPTH)
        analysis = probe.run_analysis([sample_ctx] if sample_ctx else [], skip_keys=cls.SKIP_KEYS)
        
        return {
            'structure': analysis['structure'],
            'raw_data': analysis['raw_data'],
        }


# ============================================================================
# Core
# ============================================================================

class ContextCore:
    RESOLUTIONS = [(15360, 8640), (10240, 4320), (8192, 4320), (7680, 4320), 
                   (3840, 2160), (2560, 1440), (1920, 1080), (1280, 720), 
                   (128, 128), (64, 64), (32, 32)]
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
    
    DNxHD_BITRATE_TABLE = {
        'dnxhd': {
            (1920, 1080): {1: 36000000, 12: 45000000, 24: 90000000, 30: 115000000, 
                          60: 145000000, 120: 220000000, 144: 175000000, 240: 185000000},
            (1280, 720): {24: 50000000, 30: 65000000, 60: 100000000},
        },
    }

    @classmethod
    def process(cls, pre: Dict[str, Any]) -> Dict[str, Any]:
        total_start = time.time()
        
        av_codec_cleaned = av_codec_detector.get_cleaned() if av_codec_detector else {}
        video_codecs = {n: i for n, i in av_codec_cleaned.items() 
                       if isinstance(i, dict) and i.get("type") == "video"}
        
        encoders = cls._classify_encoders(video_codecs)
        total_encoders = sum(len(v) for v in encoders.values())
        print(f"    [CORE] Total: {total_encoders} (Normal: {len(encoders['normal'])}, "
              f"Special: {len(encoders['special'])}, HW: {len(encoders['hardware'])}, "
              f"NVENC: {len(encoders['nvenc'])})")

        probe_results = {}
        all_timings = []  # (name, ms, category, detail)
        category_timings = defaultdict(list)  # category -> [(name, ms, detail)]

        # 1. Normal encoders
        if encoders['normal']:
            print(f"\n    [CORE] [NORMAL] Testing {len(encoders['normal'])} encoders...")
            cat_start = time.time()
            for idx, name in enumerate(sorted(encoders['normal'].keys()), 1):
                info = encoders['normal'][name]
                print(f"      [NORMAL {idx:3}/{len(encoders['normal'])}] {name:25}", end='\r')
                result, detail = cls._probe_standard(name, info, False)
                probe_results[name] = result
                all_timings.append((name, detail["total_ms"], "NORMAL", detail))
                category_timings["NORMAL"].append((name, detail["total_ms"], detail))
            print(f"      [NORMAL] Done{' '*40}")
            category_timings["NORMAL"].append(("__CATEGORY_TIME__", (time.time() - cat_start) * 1000, {}))

        # 2. Special encoders
        if encoders['special']:
            print(f"\n    [CORE] [SPECIAL] Testing {len(encoders['special'])} encoders...")
            cat_start = time.time()
            for idx, name in enumerate(sorted(encoders['special'].keys()), 1):
                info = encoders['special'][name]
                print(f"      [SPECIAL {idx}/{len(encoders['special'])}] {name:20}", end='\r')
                if name == 'dnxhd':
                    result, detail = cls._probe_dnxhd(info)
                else:
                    result, detail = cls._probe_standard(name, info, True)
                probe_results[name] = result
                all_timings.append((name, detail["total_ms"], "SPECIAL", detail))
                category_timings["SPECIAL"].append((name, detail["total_ms"], detail))
            print(f"      [SPECIAL] Done{' '*40}")
            category_timings["SPECIAL"].append(("__CATEGORY_TIME__", (time.time() - cat_start) * 1000, {}))

        # 3. Hardware encoders
        if encoders['hardware']:
            print(f"\n    [CORE] [HW] Testing {len(encoders['hardware'])} encoders...")
            cat_start = time.time()
            for idx, name in enumerate(sorted(encoders['hardware'].keys()), 1):
                info = encoders['hardware'][name]
                print(f"      [HW {idx:3}/{len(encoders['hardware'])}] {name:25}", end='\r')
                result, detail = cls._probe_standard(name, info, False)
                probe_results[name] = result
                all_timings.append((name, detail["total_ms"], "HW", detail))
                category_timings["HW"].append((name, detail["total_ms"], detail))
            print(f"      [HW] Done{' '*40}")
            category_timings["HW"].append(("__CATEGORY_TIME__", (time.time() - cat_start) * 1000, {}))

        # 4. NVENC encoders
        if encoders['nvenc']:
            print(f"\n    [CORE] [NVENC] Testing {len(encoders['nvenc'])} encoders...")
            cat_start = time.time()
            for idx, name in enumerate(sorted(encoders['nvenc'].keys()), 1):
                info = encoders['nvenc'][name]
                print(f"      [NVENC {idx:2}/{len(encoders['nvenc'])}] {name:25}", end='\r')
                result, detail = cls._probe_standard(name, info, True)
                probe_results[name] = result
                all_timings.append((name, detail["total_ms"], "NVENC", detail))
                category_timings["NVENC"].append((name, detail["total_ms"], detail))
            print(f"      [NVENC] Done{' '*40}")
            category_timings["NVENC"].append(("__CATEGORY_TIME__", (time.time() - cat_start) * 1000, {}))

        total_elapsed = time.time() - total_start
        cls._print_timing_report(all_timings, category_timings, total_elapsed)

        cleaned = cls._build_cleaned(video_codecs, probe_results)
        
        return {
            'cleaned': cleaned,
            '_probe_stats': {
                'total_ms': total_elapsed * 1000,
                'encoder_details': [{n: d} for n, _, _, d in all_timings],
                'category_timings': {k: [(n, m) for n, m, _ in v if not n.startswith("__")] 
                                     for k, v in category_timings.items()}
            },
            'structure': pre.get('structure'),
            'raw_data': pre.get('raw_data'),
        }

    @classmethod
    def _classify_encoders(cls, video_codecs: Dict) -> Dict[str, Dict]:
        result = {'normal': {}, 'special': {}, 'hardware': {}, 'nvenc': {}}
        special_names = {'dnxhd', 'h263', 'h261', 'dvvideo'}
        
        for name, info in video_codecs.items():
            if not (isinstance(info, dict) and info.get("is_encoder") and 
                    not isinstance(info.get("is_encoder"), bool)):
                continue
            
            lower = name.lower()
            if '_nvenc' in lower:
                result['nvenc'][name] = info
            elif any(x in lower for x in ['_mf', '_qsv', '_d3d12va', '_vaapi', '_videotoolbox']):
                result['hardware'][name] = info
            elif name in special_names:
                result['special'][name] = info
            else:
                result['normal'][name] = info
        
        return result

    @classmethod
    def _is_detailed_timing(cls, name: str) -> bool:
        """检查是否需要详细计时"""
        return any(k in name.lower() for k in cls.DETAILED_TIMING)

    @classmethod
    def _probe_standard(cls, name: str, info: Dict, is_special: bool) -> Tuple[Dict, Dict]:
        video_formats = info.get('is_encoder', {}).get('video_formats', ['yuv420p'])
        special_res = cls.SPECIAL_RESOLUTIONS.get(name) if is_special else None
        resolutions = special_res if special_res else cls.RESOLUTIONS
        
        detailed = cls._is_detailed_timing(name)
        
        config_times = [] if detailed else None
        t0 = time.perf_counter()  # 使用高精度计时器
        errors, valid = [], {}
        
        for fmt in video_formats[:3]:
            for w, h in resolutions:
                for fps in cls.FRAMERATES:
                    t1 = time.perf_counter()
                    success, error = cls._try_open(name, fmt, w, h, fps)
                    elapsed = (time.perf_counter() - t1) * 1000
                    
                    if success:
                        valid.setdefault(fmt, {}).setdefault(f"{w}x{h}", []).append(fps)
                        if detailed:
                            config_times.append((f"{fmt}@{w}x{h}@{fps}fps", elapsed))
                    elif error and error not in errors:
                        errors.append(error)
        
        total_ms = (time.perf_counter() - t0) * 1000
        # 确保最小显示时间
        display_total = max(total_ms, 0.1)
        
        # 只返回必要信息，config_times 不存入返回数据
        detail = {
            "total_ms": display_total,
            "strategy": "special" if is_special else "standard",
            "config_count": sum(len(v) for v in valid.values()),
        }
        
        # 将 config_times 临时附加，用于打印，但不存入最终数据
        detail["_config_times"] = config_times if detailed else None
        
        if not valid:
            return {"failed": True, "probe_errors": errors or ["No valid configurations"], "_timing": detail}, detail
        
        max_p, max_r = cls._find_max_resolution(valid)
        return {"valid_configs": valid, "max_resolution": max_r, "_timing": detail}, detail

    @classmethod
    def _probe_dnxhd(cls, info: Dict) -> Tuple[Dict, Dict]:
        t0 = time.time()
        valid_combos, failed_combos = [], []
        
        for pix_fmt, profile, max_hint in cls.DNxHD_COMBINATIONS:
            test_res = (1920, 1080) if profile == 'dnxhd' else (3840, 2160)
            bitrate = cls._get_dnxhd_bitrate(profile, test_res[0], test_res[1], 24)
            
            if cls._test_dnxhd_open(pix_fmt, profile, test_res[0], test_res[1], 24, bitrate):
                boundary = cls._probe_dnxhd_boundary(pix_fmt, profile, max_hint)
                valid_combos.append({
                    'pixel_format': pix_fmt,
                    'profile': profile,
                    'max_resolution': boundary['max_res'],
                    'min_resolution': boundary['min_res'],
                    'fps_range': boundary['fps_range'],
                })
            else:
                failed_combos.append({'pixel_format': pix_fmt, 'profile': profile})
        
        total_ms = (time.time() - t0) * 1000
        
        if not valid_combos:
            detail = {
                "total_ms": total_ms,
                "strategy": "dnxhd",
                "valid": 0,
                "failed": len(failed_combos)
            }
            return {
                "failed": True,
                "probe_errors": [f"{c['pixel_format']}+{c['profile']}" for c in failed_combos],
                "_timing": detail,
                "failed_combinations": failed_combos
            }, detail
        
        valid_configs = {}
        for combo in valid_combos:
            fmt, profile = combo['pixel_format'], combo['profile']
            if fmt not in valid_configs:
                valid_configs[fmt] = {}
            
            max_w, max_h = combo['max_resolution']
            resolutions = (['1920x1080', '1280x720', '720x480', '720x576', '640x360', '320x180'] 
                          if profile == 'dnxhd' 
                          else [f'{max_w}x{max_h}', '3840x2160', '1920x1080', '1280x720', '640x360', '320x180'])
            
            for res in resolutions:
                valid_configs[fmt][res] = combo['fps_range']
            
            valid_configs[fmt].setdefault('profiles', []).append(profile)
        
        detail = {
            "total_ms": total_ms,
            "strategy": "dnxhd",
            "valid_combinations": len(valid_combos),
            "combinations": valid_combos
        }
        
        max_p, max_r = cls._find_max_resolution(valid_configs)
        return {
            "valid_configs": valid_configs,
            "max_resolution": max_r,
            "_timing": detail,
            "combination_details": valid_combos
        }, detail

    @classmethod
    def _probe_dnxhd_boundary(cls, pix_fmt: str, profile: str, max_hint: Tuple[int, int]) -> Dict:
        test_resolutions = ([(15360, 8640), (10240, 4320), (8192, 4320), (7680, 4320),
                            (3840, 2160), (2560, 1440), (1920, 1080), (1280, 720),
                            (640, 360), (320, 180), (128, 128), (64, 64), (32, 32)]
                           if max_hint[0] > 1920 else
                           [(1920, 1080), (1280, 720), (640, 360), (320, 180), (128, 128), (64, 64), (32, 32)])
        
        max_res, min_res = None, None
        
        for w, h in test_resolutions:
            bitrate = cls._get_dnxhd_bitrate(profile, w, h, 24)
            if cls._test_dnxhd_open(pix_fmt, profile, w, h, 24, bitrate):
                max_res = (w, h)
                break
        
        if max_res:
            for w, h in [(32, 32), (64, 64), (128, 128), (320, 180)]:
                bitrate = cls._get_dnxhd_bitrate(profile, w, h, 1)
                if cls._test_dnxhd_open(pix_fmt, profile, w, h, 1, bitrate):
                    min_res = (w, h)
                    break
        
        fps_range = [1, 24, 30, 60, 120, 240, 480, 960] if max_res and max_res[0] >= 1920 else [1, 24, 30, 60]
        
        return {
            'max_res': max_res or max_hint,
            'min_res': min_res or (32, 32),
            'fps_range': fps_range
        }

    @classmethod
    def _test_dnxhd_open(cls, pix_fmt: str, profile: str, w: int, h: int, fps: int, bitrate: int) -> bool:
        try:
            ctx = av.CodecContext.create('dnxhd', 'w')
            ctx.pix_fmt, ctx.width, ctx.height = pix_fmt, w, h
            ctx.framerate, ctx.bit_rate = fps, bitrate
            if hasattr(ctx, 'options'):
                ctx.options['profile'] = profile
            ctx.open()
            return True
        except:
            return False

    @classmethod
    def _get_dnxhd_bitrate(cls, profile: str, w: int, h: int, fps: int) -> int:
        if profile == 'dnxhd':
            res_table = cls.DNxHD_BITRATE_TABLE.get('dnxhd', {})
            fps_table = res_table.get((w, h), {24: w * h * 3})
            closest_fps = min(fps_table.keys(), key=lambda x: abs(x - fps))
            return fps_table[closest_fps]
        
        base = w * h * 3
        if fps <= 1:
            return base // 4
        elif fps <= 30:
            return base
        elif fps <= 60:
            return base * 2
        else:
            return base * 4

    @classmethod
    def _try_open(cls, name: str, fmt: str, w: int, h: int, fps: int) -> Tuple[bool, Optional[str]]:
        try:
            ctx = av.CodecContext.create(name, 'w')
            ctx.pix_fmt, ctx.width, ctx.height = fmt, w, h
            ctx.framerate, ctx.bit_rate = fps, w * h * 3
            ctx.open()
            return True, None
        except Exception as e:
            return False, str(e)

    @classmethod
    def _find_max_resolution(cls, valid: Dict) -> Tuple[int, Dict]:
        max_p, max_r = 0, {"width": 0, "height": 0, "formats": []}
        for fmt, cfgs in valid.items():
            if fmt == 'profiles':
                continue
            for res in cfgs.keys():
                if res == 'profiles':
                    continue
                w, h = map(int, res.split('x'))
                p = w * h
                if p > max_p:
                    max_p, max_r = p, {"width": w, "height": h, "formats": [fmt]}
                elif p == max_p:
                    max_r["formats"].append(fmt)
        return max_p, max_r

    @classmethod
    def _print_timing_report(cls, all_timings: List[Tuple[str, float, str, Dict]], 
                            category_timings: Dict[str, List[Tuple[str, float, Dict]]], 
                            total_sec: float):
        """打印时间报告"""
        print(f"\n    [CORE] {'='*60}")
        print(f"    [CORE] PROBE COMPLETED: {total_sec:.1f}s")
        
        # 1. Global Top 5
        sorted_all = sorted([t for t in all_timings if not t[0].startswith("__")], key=lambda x: -x[1])
        print(f"    [CORE] Global Top 5 slowest:")
        for name, ms, cat, _ in sorted_all[:5]:
            print(f"      [{cat:8}] {name:25}: {ms:8.1f}ms")
        
        print(f"    [CORE]")
        
        # 2. 类别统计
        for cat in ["NORMAL", "SPECIAL", "HW", "NVENC"]:
            if cat not in category_timings:
                continue
            
            timings = [t for t in category_timings[cat] if not t[0].startswith("__")]
            cat_time = sum(t[1] for t in category_timings[cat] if t[0] == "__CATEGORY_TIME__")
            
            if not timings:
                continue
            
            total_ms = sum(t[1] for t in timings)
            avg_ms = total_ms / len(timings)
            print(f"    [CORE] [{cat:8}] {len(timings)} encoders, total: {total_ms/1000:.1f}s, avg: {avg_ms:.0f}ms")
            
            # Top 5
            sorted_timings = sorted(timings, key=lambda x: -x[1])
            print(f"    [CORE]   [{cat}] Top 5 slowest:")
            for name, ms, detail in sorted_timings[:5]:
                # 确保最小显示时间
                display_ms = max(ms, 0.1)
                print(f"      {name:25}: {display_ms:8.1f}ms")
        
        # 3. DETAILED 细分（按关键字分组）
        # 从 detail 中获取 _config_times
        detailed_encoders = []
        for name, ms, cat, detail in all_timings:
            if cls._is_detailed_timing(name) and detail.get("_config_times"):
                detailed_encoders.append((name, ms, detail))
        
        if detailed_encoders:
            print(f"    [CORE]")
            print(f"    [CORE] [DETAILED] {len(detailed_encoders)} encoders with config-level timing")
            
            by_keyword = defaultdict(list)
            for name, ms, detail in detailed_encoders:
                for kw in cls.DETAILED_TIMING:
                    if kw in name.lower():
                        by_keyword[kw.upper()].append((name, ms, detail))
                        break
            
            for kw in sorted(by_keyword.keys()):
                encs = by_keyword[kw]
                print(f"    [CORE]   [DETAILED] [{kw}]:")
                for name, ms, detail in sorted(encs, key=lambda x: -x[1]):
                    display_ms = max(ms, 0.1)
                    print(f"      {name}: {display_ms:.1f}ms")
                    config_times = detail.get("_config_times", [])
                    if config_times:
                        sorted_configs = sorted(config_times, key=lambda x: -x[1])[:5]
                        for cfg, cfg_ms in sorted_configs:
                            display_cfg_ms = max(cfg_ms, 0.1)
                            print(f"        {cfg:45}: {display_cfg_ms:6.1f}ms")
        
        print(f"    [CORE] {'='*60}")

    @classmethod
    def _build_cleaned(cls, video_codecs, probe_results):
        cleaned = {}
        for name, info in video_codecs.items():
            if info.get("type") != "video":
                continue
            merged = dict(info)
            context = {}
            if name in probe_results:
                result = probe_results[name]
                
                # 不再提取 timing，直接处理业务数据
                if result.get("failed"):
                    context.update({
                        "failed": True,
                        "probe_errors": result.get("probe_errors", []),
                        # 移除 "_timing": filtered_timing
                    })
                    if "failed_combinations" in result:
                        context["_failed_combinations"] = result["failed_combinations"]
                else:
                    # update 中已经有过滤下划线开头 key 的逻辑，会自动排除 _timing
                    context.update({k: v for k, v in result.items() if not k.startswith("_")})
                    # 移除 context["_timing"] = filtered_timing 这一行
                    
                if "combination_details" in result:
                    context["_combination_details"] = result["combination_details"]
            merged["context"] = context
            cleaned[name] = merged
        return cleaned

# ============================================================================
# Post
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
        print(f"\n  [POST] {'='*60}")
        total = len(all_tested)
        
        # 从 Core 同步配置
        all_resolutions = [f"{w}x{h}" for w, h in ContextCore.RESOLUTIONS]
        all_framerates = ContextCore.FRAMERATES
        
        # 分辨率统计（列出所有不支持的编码器）
        res_support = defaultdict(set)
        for name, data in encoders.items():
            for fmt, cfgs in data.get('context', {}).get('valid_configs', {}).items():
                if fmt == 'profiles':
                    continue
                for res in cfgs.keys():
                    if res in all_resolutions:
                        res_support[res].add(name)
        
        print(f"\n  [POST] Resolution Support (all {len(all_resolutions)} tested, total {total} encoders):")
        for res in all_resolutions:
            supported = res_support.get(res, set())
            unsupported = sorted(set(all_tested.keys()) - supported)
            print(f"    {res:12} : {len(supported)} supported")
            if unsupported:
                print(f"                   unsupported: {unsupported}")

        # 特例化分辨率
        special_codecs = {
            'h263': [(1408, 1152), (704, 576), (352, 288), (176, 144), (128, 96)],
            'h261': [(352, 288), (176, 144)], 
            'dvvideo': [(720, 576), (720, 480), (608, 576), (512, 480)]
        }
        print(f"\n  [POST] Special Codec Resolutions:")
        for codec, resolutions in special_codecs.items():
            if codec not in encoders:
                continue
            valid = encoders[codec].get('context', {}).get('valid_configs', {})
            supported = [f"{w}x{h}" for w, h in resolutions 
                        if any(f"{w}x{h}" in cfgs for cfgs in valid.values() if isinstance(cfgs, dict))]
            print(f"    {codec:12} : {supported if supported else 'none'}")

        # DNxHD 详情
        if 'dnxhd' in encoders:
            combos = encoders['dnxhd'].get('context', {}).get('_combination_details', [])
            print(f"\n  [POST] DNxHD Valid Combinations ({len(combos)}):")
            for c in combos:
                max_w, max_h = c['max_resolution']
                min_w, min_h = c['min_resolution']
                fps = c['fps_range']
                print(f"    {c['pixel_format']}+{c['profile']}: {min_w}x{min_h} to {max_w}x{max_h}, fps: {fps[0]}-{fps[-1]}")

        # 帧率统计（列出所有不支持的编码器）
        fps_support = defaultdict(set)
        for name, data in encoders.items():
            for fmt, cfgs in data.get('context', {}).get('valid_configs', {}).items():
                if fmt == 'profiles':
                    continue
                for res, fps_list in cfgs.items():
                    if res == 'profiles' or not isinstance(fps_list, list):
                        continue
                    for fps in fps_list:
                        if isinstance(fps, int):
                            fps_support[fps].add(name)
        
        print(f"\n  [POST] Framerate Support (all {len(all_framerates)} tested):")
        for fps in all_framerates:
            supported = fps_support.get(fps, set())
            unsupported = sorted(set(all_tested.keys()) - supported)
            print(f"    {fps:3d} fps : {len(supported)} supported")
            if unsupported:
                print(f"                   unsupported: {unsupported}")
        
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