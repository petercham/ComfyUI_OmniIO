#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 编解码器探测器 v89.0 (校验逻辑证明版)
- [PROVE] 明确标注 env_hash 的来源和校验路径
- [USE] 依赖 oio_env_detector 提供的 brief.env_hash 进行缓存校验
- [FIX] 修复 process_raw_data 避免使用空字典替换 is_encoder、is_decoder
"""

import av
import json
import sys
import os
import re
import copy
from typing import Any, Dict, List, Optional, Set, Tuple, Union

# --- OIO 基础模块导入 ---
import oio_object_destructor
import oio_hash_cacher
import oio_env_detector

clean_nulls = oio_object_destructor.clean_nulls

_SIMPLE_TYPE = (str, int, float, complex, bool, bytes)

# --- 模块配置 ---
SCRIPT_NAME = "av_codecs_detector"
SCRIPT_VERSION = "v89.0"
REQUIRED_PROBE_VERSION = "v68.32"
OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_DEPTH = 6

# 输出文件名
OUTPUT_FILENAME = "av_codec_cleaned_encoders.json"
OUTPUT_INDEX_FILENAME = "av_codec_index.json"

def print_flush(msg):
    print(msg)
    if hasattr(sys.stdout, 'flush'):
        sys.stdout.flush()

# ============================================================================
# 1. 核心业务逻辑常量与函数 (保持不变)
# ============================================================================
COMMON_CODEC_FIELDS = {
    'id', 'type', 'name', 'canonical_name', 'long_name', 
    'properties', 'intra_only', 'lossless', 'lossy', 
    'bitmap_sub', 'text_sub'
}

OPTION_FILTER_KEYS = {
    'is_audio_param', 'is_encoding_param', 'is_decoding_param', 'is_video_param'
}

IMPORTANT = {'b', 'bitrate', 'crf', 'preset', 'profile', 'tune', 'quality', 'lossless'}

def prepare_samples() -> List[Any]:
    samples = []
    for codec_name in sorted(av.codecs_available):
        try:
            try: c_enc = av.Codec(codec_name, 'w'); samples.append(c_enc)
            except: pass
            try: c_dec = av.Codec(codec_name, 'r'); samples.append(c_dec)
            except: pass
        except: pass
    return samples

def transform_options(options_list: List[Dict]) -> Dict[str, Dict]:
    if not isinstance(options_list, list): return options_list
    result = {}
    for opt in options_list:
        if not isinstance(opt, dict): continue
        name = opt.get('name'); opt_type = opt.get('type', 'UNKNOWN')
        if not name: continue
        if name not in IMPORTANT: continue
        new_opt = {}
        choices = opt.get('choices')
        if choices and isinstance(choices, list):
            processed_choices = {}
            for choice in choices:
                if not isinstance(choice, dict): continue
                c_name = choice.get('name'); c_val = choice.get('value')
                c_help = choice.get('help'); c_is_default = choice.get('is_default')
                choice_key = None
                if opt_type in ('INT', 'FLOAT', 'DOUBLE', 'FLAGS') and c_val is not None: choice_key = str(c_val)
                elif c_name: choice_key = c_name
                if choice_key:
                    choice_data = {}
                    if c_name: choice_data['name'] = c_name
                    if c_help: choice_data['help'] = c_help
                    if c_is_default: choice_data['is_default'] = c_is_default
                    processed_choices[choice_key] = choice_data
            if processed_choices: new_opt['choices'] = processed_choices
        for k, v in opt.items():
            if k == 'name' or k == 'choices' or k in OPTION_FILTER_KEYS: continue 
            new_opt[k] = v
        if new_opt: result[name] = new_opt
    return result

def process_raw_data(raw_data: Dict[int, Dict]) -> Dict[str, Dict]:
    grouped = {} 
    for idx, item in raw_data.items():
        name = item.get('name')
        if not name: continue
        if name not in grouped: grouped[name] = []
        grouped[name].append(item)
    
    final_result = {}
    for name, items in grouped.items():
        base = items[0]
        merged = {
            "id": base.get('id'), "type": base.get('type'), "name": name,
            "canonical_name": base.get('canonical_name'), "long_name": base.get('long_name'),
        }
        for field in COMMON_CODEC_FIELDS:
            val = base.get(field)
            if val is not None: merged[field] = val
        
        encoder_item = None; decoder_item = None
        for item in items:
            mode = item.get('mode')
            if mode == 'w': encoder_item = item
            elif mode == 'r': decoder_item = item
        
        BASE_SKIP_KEYS = COMMON_CODEC_FIELDS | {'name', 'mode'}

        if encoder_item:
            # 1. 先确立编码器身份 (设定基础值)
            merged['is_encoder'] = True
            
            enc_data = copy.deepcopy(encoder_item)
            descriptor = enc_data.get('descriptor')
            if isinstance(descriptor, dict):
                options = descriptor.get('options')
                if options: descriptor['options'] = transform_options(options)
                enc_data['descriptor'] = descriptor
            enc_specific = {k:v for k,v in enc_data.items() if k not in BASE_SKIP_KEYS and k != 'is_encoder'}
            
            # 2. 将详细参数放入临时键，等待 clean_nulls 审判
            if enc_specific:
                merged['__temp_encoder'] = enc_specific
        
        if decoder_item:
            # 1. 先确立解码器身份
            merged['is_decoder'] = True
            
            dec_data = copy.deepcopy(decoder_item)
            descriptor = dec_data.get('descriptor')
            if isinstance(descriptor, dict):
                options = descriptor.get('options')
                if options: descriptor['options'] = transform_options(options)
                dec_data['descriptor'] = descriptor
            dec_specific = {k:v for k,v in dec_data.items() if k not in BASE_SKIP_KEYS and k != 'is_decoder'}
            
            # 2. 将详细参数放入临时键
            if dec_specific:
                merged['__temp_decoder'] = dec_specific
        
        final_result[name] = merged
    return final_result

def simplify_formats_recursive(data: Any) -> Any:
    if isinstance(data, dict):
        new_dict = {}
        for key, value in data.items():
            if key in ('video_formats', 'audio_formats') and isinstance(value, list):
                new_list = []
                for item in value:
                    if isinstance(item, dict) and 'name' in item: new_list.append(item['name'])
                    else: new_list.append(item)
                new_dict[key] = new_list
            elif key == 'hardware_configs' and isinstance(value, list):
                new_list = []
                for cfg in value:
                    if isinstance(cfg, dict):
                        new_cfg = cfg.copy()
                        if 'format' in new_cfg and isinstance(new_cfg['format'], dict):
                            fmt = new_cfg['format']
                            if 'name' in fmt: new_cfg['format'] = fmt['name']
                        new_list.append(new_cfg)
                new_dict[key] = new_list
            else: new_dict[key] = simplify_formats_recursive(value)
        return new_dict
    elif isinstance(data, list): return [simplify_formats_recursive(item) for item in data]
    else: return data

class FamilyClassifier:
    RULES = [
        (r'^(h264|h265|hevc|vp8|vp9|av1)_(nvenc|nvdec|cuvid|qsv|vaapi|amf|mf)$', r'\1'),
        (r'^.*mp3', 'mp3'), (r'^.*(?:mp2|two|mp1)', 'mpx'),
        (r'^lib[a-z]*264', 'h264'), (r'^lib[a-z]*265', 'hevc'), 
        (r'.*vp9', 'vp9'), (r'^(?:libvpx$|.*vp8)', 'vp8'), (r'^.*vp[0-7]', 'vpx'),
        (r'^lib[a-z-]*av1', 'av1'), (r'^a64m', 'a64m'), (r'^8svx', '8svx'),
        (r'^adpcm_ea.*$', 'adpcm_ea'), (r'^adpcm_ima.*$', 'adpcm_ima'), (r'^adpcm_.*$', 'adpcm_x'), 
        (r'^pcm_(s|u|f)[a-z0-9_]*$', r'pcm_\1'), (r'^pcm_.*$', 'pcm_x'), (r'.*dpcm$', 'dpcm'),
        (r'^(rawvideo|v210|v210x|v308|v408|v410|r210|y41p|yuv4|012v|avui|frwu|m101)$', 'raw'),
        (r'^ffv', 'ffv'), (r'.*amr', 'amr'), (r'.*aac', 'aac'), (r'msmpeg', 'msm'),
        (r'^wma', 'wma'), (r'^wmv', 'wmv'), (r'^(?:dirac|vc2|vc1(?:_cuvid)?|vc1image)$', 'vc'), (r'.*pix$', 'pix'),
        (r'^(?!pcm)p[a-z]m', 'pxm'), (r'^(c93)$', 'interplayvideo'), (r'^mace', 'mace'), 
        (r'^svq', 'svq'), (r'^indeo', 'indeo'), (r'^mvc', 'mvc'), (r'^mv', 'mv'), 
        (r'.*rle$|aasc', 'rle'), (r'^dsd', 'dsd'), (r'^rv[1-9]0', 'realv'), 
        (r'^(?:real_[0-9]*|cook|ralf|sipr)$', 'reala'), (r'^xma', 'xma'), (r'^targa', 'targa'), 
        (r'^truemotion', 'tmo'), (r'^(?:camtasia|flashsv2?|fmvc|lscr|m(?:ts2|sa1|s[sc]|wsc)|r(?:asc|scc)|sc(?:pr|eenpresso)|srgc|tscc2?|vmnc)$', 'screen'),
        (r'^(wrapped_avframe|vnull)$', 'internal'), (r'^lib(.*?)(?:_[a-z0-9_]+)?$', r'\1'),
    ]
    def __init__(self):
        self.compiled_rules = [(re.compile(p), r) for p, r in self.RULES]
        self.id_cache = {}
        self.families = {} 

    def classify(self, name: str, codec_info: dict) -> str:
        codec_id = codec_info.get("id")
        if codec_id in self.id_cache: return self.id_cache[codec_id]
        for pattern, repl in self.compiled_rules:
            if pattern.match(name):
                result = pattern.sub(repl, name) if '\\' in repl else repl
                self.id_cache[codec_id] = result
                return result
        if codec_id in range(69600, 69700): return "adpcm_x"
        canonical = codec_info.get("canonical_name")
        if canonical:
            self.id_cache[codec_id] = canonical
            return canonical
        return name

    def _update_family(self, family: str, name: str, info: dict):
        codec_id = info.get("id")
        if codec_id: self.id_cache[codec_id] = family
        if codec_id and not isinstance(codec_id, (int, str)): codec_id = str(codec_id)
        if family not in self.families:
            self.families[family] = {"encoder": [], "decoder": [], "codec_ids": set(), "type": info.get("type", "unknown")}
        canonical = info.get("canonical_name")
        is_canonical = (name == canonical)
        is_enc = info.get("is_encoder"); is_dec = info.get("is_decoder")
        if is_enc:
            target = self.families[family]["encoder"]
            if name not in target:
                target.insert(0, name) if is_canonical else target.append(name)
        if is_dec:
            target = self.families[family]["decoder"]
            if name not in target:
                target.insert(0, name) if is_canonical else target.append(name)
        if isinstance(codec_id, (int, str)): self.families[family]["codec_ids"].add(codec_id)

    def _finalize_families(self) -> dict:
        result = {}
        for family, data in list(self.families.items()):
            encoders = data["encoder"]; decoders = data["decoder"]
            codec_ids = sorted({id_ for id_ in data["codec_ids"] if id_ is not None})
            total_members = len(set(encoders + decoders))
            if total_members < 2: continue
            is_multi_id = len(codec_ids) > 1
            result[family] = {
                "type": data["type"], "ffmpeg_id": codec_ids[0], "primary_id": codec_ids[0],
                "encoder": encoders, "decoder": decoders,
            }
            if is_multi_id:
                result[family]["codec_ids"] = codec_ids; result[family].pop("ffmpeg_id")
            elif codec_ids: result[family].pop("primary_id")
        return result

# ============================================================================
# 2. 流水线业务层
# ============================================================================

def _produce_core_scan() -> Dict[str, Any]:
    """[L2 Producer] 核心数据生产者"""
    samples = prepare_samples()
    print_flush(f"  [L2] Running deep scan (Depth: {MAX_DEPTH}) on {len(samples)} samples...")
    probe = oio_object_destructor.Destructor(max_depth=MAX_DEPTH)
    SCAN_ARGS = {}
    analysis_result = probe.run_analysis(samples, **SCAN_ARGS)
    
    structure_map = analysis_result.get('structure')
    raw_data_map = analysis_result.get('raw_data')
    
    target_type_name = None
    for t_name in structure_map.keys():
        if 'Codec' in t_name: target_type_name = t_name; break
    
    raw_payload = {
        'structure': structure_map,
        'raw_data': { 'Codec': raw_data_map.get(target_type_name, {}) if target_type_name else {} }
    }
    print_flush(f"  [L2] Scan finished.")
    return raw_payload

def _process_scan_result(raw_payload: Dict[str, Any]) -> Dict[str, Any]:
    """[L1 Processor] 数据后处理器"""
    print_flush(f"  [L1] Processing data (Cleaning & Classification)...")
    
    raw_data = raw_payload['raw_data'].get('Codec', {})
    structure = raw_payload['structure']
    
    processed = process_raw_data(raw_data)
    processed = simplify_formats_recursive(processed)
    
    # 执行清理
    processed = clean_nulls(processed)
    if processed is None: processed = {}
    
    # [关键步骤] 策略：只有字典非空（幸存）时，才执行替换
    for name, item in processed.items():
        if not isinstance(item, dict): continue
        
        # 如果 __temp_encoder 键存在，说明有详细数据被保留下来，执行替换
        if '__temp_encoder' in item:
            item['is_encoder'] = item.pop('__temp_encoder')
        # 否则，不触碰 is_encoder，它保持为 True
        
        if '__temp_decoder' in item:
            item['is_decoder'] = item.pop('__temp_decoder')
    
    classifier = FamilyClassifier()
    for name, info in processed.items():
        family = classifier.classify(name, info)
        classifier._update_family(family, name, info)
    families = classifier._finalize_families()
    
    result = {
        "codecs": processed,
        "families": families,
        "structure": structure,
        "raw": raw_data
    }
    print_flush(f"  [L1] Processing finished.")
    return result

# ============================================================================
# 3. 公共 API
# ============================================================================

_MEMORY_CACHE: Optional[Dict[str, Any]] = None

def get_raw(force_update: bool = False) -> Dict[str, Any]:
    """[API] 获取原始完整数据"""
    global _MEMORY_CACHE
    if _MEMORY_CACHE is not None and not force_update:
        return _MEMORY_CACHE

    # 1. 最低版本校验
    current_probe_version = oio_object_destructor.__version__
    parts_req = list(map(int, REQUIRED_PROBE_VERSION.replace('v', '').split('.')))
    parts_curr = list(map(int, current_probe_version.replace('v', '').split('.')))
    is_valid = True
    for r, c in zip(parts_req, parts_curr):
        if c < r: is_valid = False; break
    if not is_valid:
        raise RuntimeError(f"依赖模块版本过低 (当前: {current_probe_version}, 需要: {REQUIRED_PROBE_VERSION})")

    # 2. 获取环境完整包
    print_flush("Step 1: Checking Environment Context...")
    env_detector = oio_env_detector.EnvironmentDetector()
    full_env_pkg = env_detector.get_brief()

    # 3. 显式提取元数据和简报
    env_meta = full_env_pkg.get("_meta")
    env_brief = full_env_pkg.get("brief")
    
    # [PROOF] 这里的 env_hash 直接从 brief 中提取，包含了环境变化和探测器脚本变化
    # 它被用作 CacheManager 校验的关键依赖
    env_hash = env_brief.get("env_hash") if env_brief else None

    # 4. 初始化缓存管理器
    cache_mgr = oio_hash_cacher.get_cache_manager(cache_dir=OUTPUT_DIR)

    # 5. 构建 PipelineConfig
    config = oio_hash_cacher.PipelineConfig(
        core_ns='av_codecs_core', core_id='deep_scan_v1', core_ver='scan_v1.0',
        final_ns='av_codecs_detector', final_id='main_result', final_ver=f'res_{SCRIPT_VERSION}',
        core_producer=_produce_core_scan,
        post_processor=_process_scan_result,
        script_name=SCRIPT_NAME,
        script_path=os.path.abspath(__file__),
        script_version=SCRIPT_VERSION,
        modules_map={
            "oio_object_destructor": oio_object_destructor,
            "oio_hash_cacher": oio_hash_cacher
        },
        env_hash=env_hash,  # [PROOF] 传入的是 brief.env_hash，即完整指纹
        env_brief=env_brief,
        env_meta=env_meta,
        core_deps_modifier=lambda deps: {k:v for k,v in deps.items() if k != 'script_hash'},
        verbose=True
    )

    # 6. 执行流水线
    print_flush("Step 2: Running Pipeline (Cache Check / Regeneration)...")
    result = cache_mgr.get_or_run_pipeline(config)
    
    _MEMORY_CACHE = result
    return result

def get_cleaned(filter_key: str, filter_value: Any = None) -> Dict[str, Dict]:
    data = get_raw().get("codecs", {})
    result = {}
    for name, item in data.items():
        if filter_key not in item: continue
        val = item[filter_key]
        if filter_value is None:
            if val: result[name] = item
        else:
            if val == filter_value: result[name] = item
    return result

def get_encoders() -> Dict[str, Dict]:
    return get_cleaned('is_encoder')

def get_families() -> Dict[str, Dict]:
    return get_raw()['families']

def get_raw_data() -> Dict[int, Dict]:
    return get_raw()['raw']

def get_structure() -> Dict[str, Any]:
    return get_raw()['structure']

def save_json_with_meta(filename: str, data: Any, full_result: Dict):
    full_path = os.path.join(OUTPUT_DIR, filename)
    final_data = {"_meta_data": full_result.get("_meta_data")}
    if isinstance(data, dict): final_data.update(data)
    elif isinstance(data, list): final_data["payload"] = data
    else: final_data["payload"] = data
    with open(full_path, "w", encoding="utf-8") as f:
        json.dump(final_data, f, indent=2, ensure_ascii=False)

# ============================================================================
# 4. CLI 入口
# ============================================================================

def main():
    print_flush("\n" + "="*60)
    print_flush(f"🚀 {SCRIPT_NAME} {SCRIPT_VERSION}")
    print_flush("="*60)
    
    full_cache = get_raw()
    metadata = full_cache.get("_meta_data", {})
    
    print_flush("-" * 60)
    print_flush("📊 数据统计简报:")
    codecs = full_cache.get("codecs", {})
    
    total_count = len(codecs)
    encoder_count = sum(1 for v in codecs.values() if v.get("is_encoder"))
    decoder_count = sum(1 for v in codecs.values() if v.get("is_decoder"))
    video_count = sum(1 for v in codecs.values() if v.get("type") == "video")
    audio_count = sum(1 for v in codecs.values() if v.get("type") == "audio")
    sub_count = sum(1 for v in codecs.values() if v.get("type") == "subtitle")
    
    print_flush(f"  总计:   {total_count} 个")
    print_flush(f"  编码:   {encoder_count} 个")
    print_flush(f"  解码:   {decoder_count} 个")
    print_flush(f"  视频:   {video_count} 个")
    print_flush(f"  音频:   {audio_count} 个")
    print_flush(f"  字幕:   {sub_count} 个")
    print_flush("-" * 60)

    print_flush("正在导出数据文件...")
    save_json_with_meta("av_codec_structure.json", full_cache.get('structure'), full_cache)
    save_json_with_meta("av_codec_raw.json", full_cache.get('raw'), full_cache)
    save_json_with_meta("av_codec_cleaned.json", full_cache.get('codecs'), full_cache)
    save_json_with_meta(OUTPUT_FILENAME, get_encoders(), full_cache)
    save_json_with_meta("av_codec_families.json", full_cache.get('families'), full_cache)
    
    print_flush("  📊 正在生成高频查询索引...")
    index_data = {
        "video_encoders": [k for k, v in get_cleaned('is_encoder').items() if v.get('type') == 'video'],
        "audio_encoders": [k for k, v in get_cleaned('is_encoder').items() if v.get('type') == 'audio'],
        "subtitle_encoders": [k for k, v in get_cleaned('is_encoder').items() if v.get('type') == 'subtitle'],
        "all_encoders": list(get_encoders().keys()),
        "all_families": list(get_families().keys())
    }
    save_json_with_meta(OUTPUT_INDEX_FILENAME, index_data, full_cache)
    
    print_flush("\n✅ 任务完成！")

if __name__ == "__main__":
    main()
