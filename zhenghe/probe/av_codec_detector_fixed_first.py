#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 编解码器探测器 v101.1 (增量升级版 - CodecContext 支持 - 修复版)
- [UPGRADE] 参考 av_container_detector 结构
- [UPGRADE] 添加 CodecContext 对象实例样本集
- [UPGRADE] 增量注入 CodecContext 原始数据
- [FIX] 修复 context 类型提取逻辑，支持 AudioCodecContext 和 VideoCodecContext
- [STD] 标准头部 + 动态包加载
- [STD] 统一通用 API
- [STD] 导出 Schema 逻辑迁移至 Processor
- [FIX] 导出文件名固定 (av_codec_raw.json)，缓存文件名带深度
"""

import sys
import os
import importlib
import copy
import re
import functools

# ============================================================================
# 0. 标准头部
# ============================================================================

# [STD HEADER] 这 5 行是全项目业务模块的标准配置，请勿删除
_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path: sys.path.insert(0, _parent_dir)
pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))

# 从动态包中获取工具和管理器 (避免硬编码)
Destructor = pkg.Destructor  # omni.object_destructor
clean_nulls = pkg.clean_nulls  # omni.common_utils.clean_nulls
SIMPLE_TYPE = pkg.common_utils.SIMPLE_TYPE  # omni.common_utils.SIMPLE_TYPE

# 标准库
from typing import Any, Dict, List
import av

# ============================================================================
# 1. 核心业务
# ============================================================================

class CodecCoreProducer:
    """[CORE] 负责数据生产"""

    MAX_DEPTH = 6
    DEPENDENCIES = [
        'omni.object_destructor',
        'omni.common_utils'
    ]

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        """[CORE] 生产者：混合样本生成（Codec + CodecContext）"""
        samples = cls._prepare_samples()
        print(f"  [CORE] Running deep scan (Depth: {cls.MAX_DEPTH}) on {len(samples)} samples...")

        probe = Destructor(max_depth=cls.MAX_DEPTH)
        analysis_result = probe.run_analysis(samples)

        structure_map = analysis_result.get('structure')
        raw_data_map = analysis_result.get('raw_data')
        
        raw_payload = {
            'structure': structure_map,
            'raw_data': raw_data_map
        }
        print(f"  [CORE] Scan finished.")
        return raw_payload

    @staticmethod
    def _prepare_samples() -> List[Any]:
        """[PREP] 生产者：混合样本（Codec + CodecContext）"""
        samples = []
        
        # 1. 保留原有的 Codec 样本
        for codec_name in sorted(av.codecs_available):
            try:
                try: samples.append(av.Codec(codec_name, 'w'))
                except: pass
                try: samples.append(av.Codec(codec_name, 'r'))
                except: pass
            except: pass
        
        # 2. [UPGRADE] 新增：CodecContext 实例样本
        # 为每个可用的编解码器创建 CodecContext 实例
        codec_context_count = 0
        audio_context_count = 0
        video_context_count = 0
        
        for codec_name in sorted(av.codecs_available):
            try:
                # 尝试创建编码器上下文
                try:
                    ctx = av.CodecContext.create(codec_name, 'w')
                    samples.append(ctx)
                    codec_context_count += 1
                    if hasattr(ctx, 'type'):
                        if ctx.type == 'audio':
                            audio_context_count += 1
                        elif ctx.type == 'video':
                            video_context_count += 1
                except:
                    pass
                
                # 尝试创建解码器上下文
                try:
                    ctx = av.CodecContext.create(codec_name, 'r')
                    samples.append(ctx)
                    codec_context_count += 1
                    if hasattr(ctx, 'type'):
                        if ctx.type == 'audio':
                            audio_context_count += 1
                        elif ctx.type == 'video':
                            video_context_count += 1
                except:
                    pass
            except:
                pass
        
        print(f"    [CORE] Added {codec_context_count} CodecContext samples "
              f"(Audio: {audio_context_count}, Video: {video_context_count})")
        return samples

# ============================================================================
# 2. 后处理业务
# ============================================================================

class CodecDataProcessor:
    """[PROC] 负责数据处理"""

    COMMON_CODEC_FIELDS = {'id', 'type', 'name', 'canonical_name', 'long_name', 'properties', 'intra_only', 'lossless', 'lossy', 'bitmap_sub', 'text_sub'}
    OPTION_FILTER_KEYS = {'is_audio_param', 'is_encoding_param', 'is_decoding_param', 'is_video_param'}
    IMPORTANT = {'b', 'bitrate', 'crf', 'preset', 'profile', 'tune', 'quality', 'lossless'}

    EXPORT_SCHEMA = ["raw", "cleaned", "structure", "index", "encoders", "families", "contexts"]

    @classmethod
    def process(cls, raw_payload: Dict[str, Any]) -> Dict[str, Any]:
        """[PROC] 处理 Codec 数据 + 增量注入 CodecContext 数据"""
        print(f"  [PROC] Processing codec data (Cleaning & Classification + Context Injection)...")

        raw_data_map = raw_payload['raw_data']
        structure = raw_payload['structure']
        
        # 1. 提取 Codec 数据（原有逻辑）
        target_type_name = None
        for t_name in structure.keys():
            if 'Codec' in t_name and 'Context' not in t_name:
                target_type_name = t_name
                break
        
        raw_data = raw_data_map.get(target_type_name, {}) if target_type_name else {}
        
        # 2. [FIX] 正确提取 CodecContext 数据（修复版本）
        # AudioCodecContext 和 VideoCodecContext 是两个不同的类型
        audio_context_data = raw_data_map.get('av.audio.codeccontext.AudioCodecContext', {})
        video_context_data = raw_data_map.get('av.video.codeccontext.VideoCodecContext', {})
        
        # 合并所有 context 数据
        context_raw_data = {}
        context_raw_data.update(audio_context_data)
        context_raw_data.update(video_context_data)
        
        print(f"    [PROC] Found {len(audio_context_data)} audio contexts and {len(video_context_data)} video contexts")
        
        # 3. 处理 Codec 数据（原有逻辑）
        processed = cls._process_raw_data(raw_data)
        processed = cls._simplify_formats_recursive(processed)
        processed = clean_nulls(processed)

        if processed is None: processed = {}

        for name, item in processed.items():
            if not isinstance(item, dict): continue
            if '__temp_encoder' in item: item['is_encoder'] = item.pop('__temp_encoder')
            if '__temp_decoder' in item: item['is_decoder'] = item.pop('__temp_decoder')

        # 4. [UPGRADE] 增量注入 CodecContext 原始数据
        if context_raw_data:
            print(f"  [PROC] Injecting raw CodecContext data ({len(context_raw_data)} items)...")
            cls._inject_context_data(processed, context_raw_data)
        
        # 5. [UPGRADE] 提取并清理 Context 数据（原样输出结构）
        contexts = cls._extract_contexts(audio_context_data, video_context_data)
        if contexts:
            contexts = clean_nulls(contexts, exceptions=['min', 'max', 'default', 'plane'])
            if contexts is None: contexts = {}

        # 6. 分类逻辑（原有）
        classifier = CodecFamilyClassifier()
        for name, info in processed.items():
            family = classifier.classify(name, info)
            classifier._update_family(family, name, info)
        families = classifier._finalize_families()

        # 7. 提取编码器（原有）
        encoders_data = {}
        for name, info in processed.items():
            if info.get("is_encoder"):
                enc_info = copy.deepcopy(info)
                enc_info.pop("is_decoder", None)
                encoders_data[name] = enc_info

        # 8. 生成索引（原有）
        video_list = sorted([k for k, v in processed.items() if v.get("type") == "video"])
        audio_list = sorted([k for k, v in processed.items() if v.get("type") == "audio"])
        subtitle_list = sorted([k for k, v in processed.items() if v.get("type") == "subtitle"])
        all_list = sorted(list(processed.keys()))
        family_list = sorted(list(families.keys()))

        index_data = {
            "video": video_list,
            "audio": audio_list,
            "subtitle": subtitle_list,
            "all": all_list,
            "families": family_list
        }

        # 9. 组装结果
        result = {
            "raw": raw_data_map,
            "cleaned": processed,
            "structure": structure,
            "index": index_data,
            "families": families,
            "encoders": encoders_data,
            "contexts": contexts,  # [UPGRADE] 新增上下文数据
            "_export_schema": cls.EXPORT_SCHEMA
        }
        print(f"  [PROC] Processing finished (Including Context Injection).")
        return result

    @staticmethod
    def _inject_context_data(processed: Dict, context_raw: Dict) -> None:
        """[UPGRADE] 将 CodecContext 的原始数据注入到 processed 顶层
        暂时不做合并整理，直接将 context_raw 的数据注入到对应的 codec 条目中
        """
        for idx, item in context_raw.items():
            if not isinstance(item, dict): continue
            
            # 从 context 对象中提取 codec name
            # CodecContext 对象有 codec 属性，它指向 Codec 对象
            codec_obj = item.get('codec')
            codec_name = None
            
            if isinstance(codec_obj, dict):
                codec_name = codec_obj.get('name')
            elif hasattr(codec_obj, 'name'):
                codec_name = codec_obj.name
            
            if not codec_name:
                # 尝试其他方式获取 codec 名称
                codec_name = item.get('name')
            
            if not codec_name:
                continue
            
            # 确保 codec 存在于 processed 中
            if codec_name not in processed:
                processed[codec_name] = {"name": codec_name}
            
            # [UPGRADE] 原样注入 context 数据到 __temp_context 键
            # 暂时不做合并整理，保留完整的原始结构
            processed[codec_name]['__temp_context'] = item

    @staticmethod
    def _extract_contexts(audio_context_raw: Dict, video_context_raw: Dict) -> Dict:
        """[UPGRADE] 提取并整理 Context 数据用于导出
        返回按 codec name 分组的 context 数据
        """
        contexts = {}
        
        # 合并 audio 和 video context
        all_context_raw = {}
        all_context_raw.update(audio_context_raw)
        all_context_raw.update(video_context_raw)
        
        if not all_context_raw:
            return contexts
        
        for idx, item in all_context_raw.items():
            if not isinstance(item, dict):
                continue
            
            # 提取 codec name
            codec_obj = item.get('codec')
            codec_name = None
            
            if isinstance(codec_obj, dict):
                codec_name = codec_obj.get('name')
            elif hasattr(codec_obj, 'name'):
                codec_name = codec_obj.name
            
            if not codec_name:
                codec_name = item.get('name')
            
            if not codec_name:
                continue
            
            if codec_name not in contexts:
                contexts[codec_name] = {"name": codec_name, "contexts": []}
            
            # 简化一些嵌套结构，但保留主要信息
            context_copy = copy.deepcopy(item)
            
            # 移除一些循环引用或过大的对象
            if 'codec' in context_copy and isinstance(context_copy['codec'], dict):
                codec_dict = context_copy['codec']
                # 只保留 codec 的关键信息
                if 'name' in codec_dict:
                    context_copy['codec_name'] = codec_dict['name']
                if 'type' in codec_dict:
                    context_copy['codec_type'] = codec_dict['type']
                # 移除原始 codec 对象以避免循环引用
                context_copy.pop('codec', None)
            
            contexts[codec_name]['contexts'].append(context_copy)
        
        return contexts

    @staticmethod
    def _transform_options(options_list: List[Dict]) -> Dict[str, Dict]:
        if not isinstance(options_list, list): return options_list
        result = {}
        for opt in options_list:
            if not isinstance(opt, dict): continue
            name = opt.get('name'); opt_type = opt.get('type', 'UNKNOWN')
            if not name: continue
            if name not in CodecDataProcessor.IMPORTANT: continue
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
                if k == 'name' or k == 'choices' or k in CodecDataProcessor.OPTION_FILTER_KEYS: continue 
                new_opt[k] = v
            if new_opt: result[name] = new_opt
        return result

    @staticmethod
    def _process_raw_data(raw_data: Dict[int, Dict]) -> Dict[str, Dict]:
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
            for field in CodecDataProcessor.COMMON_CODEC_FIELDS:
                val = base.get(field)
                if val is not None: merged[field] = val

            encoder_item = None; decoder_item = None
            for item in items:
                mode = item.get('mode')
                if mode == 'w': encoder_item = item
                elif mode == 'r': decoder_item = item

            BASE_SKIP_KEYS = CodecDataProcessor.COMMON_CODEC_FIELDS | {'name', 'mode'}
            if encoder_item:
                merged['is_encoder'] = True
                enc_data = copy.deepcopy(encoder_item)
                descriptor = enc_data.get('descriptor')
                if isinstance(descriptor, dict):
                    options = descriptor.get('options')
                    if options: descriptor['options'] = CodecDataProcessor._transform_options(options)
                    enc_data['descriptor'] = descriptor
                enc_specific = {k:v for k,v in enc_data.items() if k not in BASE_SKIP_KEYS and k != 'is_encoder'}
                if enc_specific: merged['__temp_encoder'] = enc_specific

            if decoder_item:
                merged['is_decoder'] = True
                dec_data = copy.deepcopy(decoder_item)
                descriptor = dec_data.get('descriptor')
                if isinstance(descriptor, dict):
                    options = descriptor.get('options')
                    if options: descriptor['options'] = CodecDataProcessor._transform_options(options)
                    dec_data['descriptor'] = descriptor
                dec_specific = {k:v for k,v in dec_data.items() if k not in BASE_SKIP_KEYS and k != 'is_decoder'}
                if dec_specific: merged['__temp_decoder'] = dec_specific

            final_result[name] = merged
        return final_result

    @staticmethod
    def _simplify_formats_recursive(data: Any) -> Any:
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
                else: new_dict[key] = CodecDataProcessor._simplify_formats_recursive(value)
            return new_dict
        elif isinstance(data, list): return [CodecDataProcessor._simplify_formats_recursive(item) for item in data]
        elif isinstance(data, SIMPLE_TYPE): return data
        else: return data


class CodecFamilyClassifier:
    """[PROC] 内部辅助类：家族分类逻辑"""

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
        (r'.*rle$|aasc', 'rle'), (r'^dsd', 'dsd'), (r'^rv[1-9]0?', 'realv'), 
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
        if canonical: self.id_cache[codec_id] = canonical; return canonical
        return name

    def _update_family(self, family: str, name: str, info: dict):
        codec_id = info.get("id")
        if codec_id: self.id_cache[codec_id] = family
        if codec_id and not isinstance(codec_id, (int, str)): codec_id = str(codec_id)
        if family not in self.families:
            self.families[family] = {"encoders": [], "decoders": [], "codec_ids": set(), "type": info.get("type", "unknown")}
        canonical = info.get("canonical_name")
        is_canonical = (name == canonical)
        is_enc = info.get("is_encoder"); is_dec = info.get("is_decoder")
        if is_enc:
            target = self.families[family]["encoders"]
            if name not in target: target.insert(0, name) if is_canonical else target.append(name)
        if is_dec:
            target = self.families[family]["decoders"]
            if name not in target: target.insert(0, name) if is_canonical else target.append(name)
        if isinstance(codec_id, (int, str)): self.families[family]["codec_ids"].add(codec_id)

    def _finalize_families(self) -> dict:
        result = {}
        for family, data in list(self.families.items()):
            encoders = data["encoders"]; decoders = data["decoders"]
            codec_ids = sorted({id_ for id_ in data["codec_ids"] if id_ is not None})
            total_members = len(set(encoders + decoders))
            if total_members < 2: continue
            is_multi_id = len(codec_ids) > 1
            result[family] = {
                "type": data["type"], "ffmpeg_id": codec_ids[0], "primary_id": codec_ids[0],
                "encoders": encoders, "decoders": decoders,
            }
            if is_multi_id: result[family]["codec_ids"] = codec_ids; result[family].pop("ffmpeg_id")
            elif codec_ids: result[family].pop("primary_id")
        return result

# ============================================================================
# 3. 通用 API 层
# ============================================================================

__version__ = "v101.1"

# 定义两个 Prefix：
# 1. BASE_PREFIX: 用于导出文件 (固定路径)
_BASE_PREFIX = "av_codec"
# 2. CACHE_PREFIX: 用于缓存文件 (包含深度信息)
_CURRENT_DEPTH = CodecCoreProducer.MAX_DEPTH
_CACHE_PREFIX = f"{_BASE_PREFIX}_depth{_CURRENT_DEPTH}"

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    """
    内部缓存函数，返回。
    使用包含深度的 _CACHE_PREFIX，确保深度变更时缓存失效。
    """
    return pkg.run_with_meta_check(
        prefix=_CACHE_PREFIX, # <--- 缓存使用 depth
        func_pre=CodecCoreProducer.produce,
        func_core=CodecDataProcessor.process,
        func_post=None,
        context_objects=[CodecCoreProducer, CodecDataProcessor], # <--- 加入执行脚本的上下文对象
        script_version=__version__,
        verbose=True
    )

def get_raw(): return _get_cached_pipeline_result()[0].get("raw")
def get_cleaned(): return _get_cached_pipeline_result()[0].get("cleaned")
def get_structure(): return _get_cached_pipeline_result()[0].get("structure")
def get_indice(): return _get_cached_pipeline_result()[0].get("index")
def get_meta(): return _get_cached_pipeline_result()[1]

# ============================================================================
# 4. 业务 API 层
# ============================================================================

def get_encoders() -> Dict: 
    return _get_cached_pipeline_result()[0].get("encoders")

def get_families() -> Dict: 
    return _get_cached_pipeline_result()[0].get("families")

# [UPGRADE] 新增：获取 CodecContext 数据
def get_contexts() -> Dict:
    """[BIZ] 获取所有 CodecContext 原始数据"""
    return _get_cached_pipeline_result()[0].get("contexts")

# ============================================================================
# 5. CLI 入口
# ============================================================================

def main():
    print(f"\n{'='*60}\n🚀 AV Codecs Detector {__version__}\n{'='*60}")

    # 1. 获取数据和状态 (行为与 API 调用一致)
    data, meta, is_updated = _get_cached_pipeline_result()
    codecs = data.get("cleaned", {})
    contexts = data.get("contexts", {})
    
    # 2. 统计
    stats = {
        "总计": len(codecs),
        "编码": sum(1 for v in codecs.values() if v.get("is_encoder")),
        "解码": sum(1 for v in codecs.values() if v.get("is_decoder")),
        "视频": sum(1 for v in codecs.values() if v.get("type") == "video"),
        "音频": sum(1 for v in codecs.values() if v.get("type") == "audio"),
        "字幕": sum(1 for v in codecs.values() if v.get("type") == "subtitle"),
        "家族": len(data.get("families", {})),
        "上下文": len(contexts)  # [UPGRADE] 新增统计
    }
    print("-" * 60)
    for k, v in stats.items(): print(f"  {k}: {v} 个")
    print("-" * 60)
    
    # 3. 导出逻辑 (使用固定路径)
    if is_updated:
        print("正在导出数据文件...")
        # [FIX] 导出使用 _BASE_PREFIX，不带 depth，路径固定
        mgr = pkg.get_export_manager(prefix=_BASE_PREFIX)
        mgr.export_all(data, data.get("_metadata"))
    else:
        print("💾 数据未变化 (Hash Unchanged)，跳过导出。")
    
    print("\n✅ 任务完成！")

if __name__ == "__main__":
    main()
