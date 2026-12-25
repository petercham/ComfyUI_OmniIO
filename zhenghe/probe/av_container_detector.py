#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 容器格式探测器 v132.0 
- [PRE] 生产者：扫描 ContainerFormat 和 OutputContainer 样本
- [CORE] 加工者：清洗数据、转换 Options、注入 Capability (OutputContainer能力)
- [POST] 后处理：提取 outputs、生成反向映射、构建索引
"""

import sys
import os
from typing import Any, Dict, List, Optional, Tuple, Union
import importlib
import copy
import functools
import av
import io
import collections

# ============================================================================
# 0. 标准头部
# ============================================================================

_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path: sys.path.insert(0, _parent_dir)
pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))
Destructor = pkg.Destructor
clean_nulls = pkg.clean_nulls
SIMPLE_TYPE = (str, int, float, complex, bool, bytes)

# ============================================================================
# 1. Pre 层：生产者
# ============================================================================

class ContainerPre:
    """[PRE] 负责数据生产：样本生成"""

    MAX_DEPTH = 6
    DEPENDENCIES = ['omni.object_destructor', 'omni.common_utils']

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        """[PRE] 输出原始 Payload"""
        samples = cls._prepare_samples()
        print(f"  [PRE] Running deep scan (Depth: {cls.MAX_DEPTH}) on {len(samples)} samples...")

        probe = Destructor(max_depth=cls.MAX_DEPTH)
        analysis_result = probe.run_analysis(samples)

        return {
            'structure': analysis_result.get('structure'),
            'raw_data': analysis_result.get('raw_data')
        }

    @staticmethod
    def _prepare_samples() -> List[Any]:
        """[PRE] 混合样本生成"""
        samples = []
        try:
            source_list = []
            if hasattr(av, 'formats_available'): source_list = av.formats_available
            elif hasattr(av.format, 'Formats') and hasattr(av.format.Formats, 'available'): 
                source_list = av.format.Formats.available

            if not source_list: return []

            for fmt_name in sorted(source_list):
                # 1. ContainerFormat (w/r)
                try: samples.append(av.ContainerFormat(fmt_name, 'w'))
                except: pass
                try: samples.append(av.ContainerFormat(fmt_name, 'r'))
                except: pass

                # 2. OutputContainer
                try:
                    buffer = io.BytesIO()
                    samples.append(av.open(buffer, mode='w', format=fmt_name))
                except: pass
        except Exception as e:
            pass
        return samples

# ============================================================================
# 2. Core 层：核心加工者
# ============================================================================

class ContainerCore:
    """[CORE] 负责数据处理：清洗、转换、注入 Capability"""

    OPTION_FILTER_KEYS = {'flags', 'offset', 'unit'}

    @classmethod
    def process(cls, raw_payload: Dict[str, Any]) -> Dict[str, Any]:
        """[CORE] 输出清洗后的 Payload"""
        print(f"  [CORE] Processing container data (Cleaning & Merging)...")

        raw_data_map = raw_payload['raw_data']
        structure = raw_payload['structure']

        # 1. 提取 ContainerFormat 数据
        target_type_name = None
        for t_name in structure.keys():
            if 'ContainerFormat' in t_name and 'Output' not in t_name:
                target_type_name = t_name
                break

        container_format_data = raw_data_map.get(target_type_name, {}) if target_type_name else {}

        # 2. 提取 OutputContainer 数据
        output_container_data = raw_data_map.get('<class av.container.output.OutputContainer>', {})

        # 3. 处理 ContainerFormat
        processed = cls._process_raw_data(container_format_data)

        # 4. 注入 OutputContainer 能力数据 (增加统计)
        count_injected = 0
        count_skipped = 0
        if output_container_data:
            print(f"  [CORE] Injecting capabilities from OutputContainer ({len(output_container_data)} items)...")
            count_injected, count_skipped = cls._inject_capabilities(processed, output_container_data)

            # [NEW] 输出统计
            print(f"  [CORE] Injection Stats: +{count_injected} injected, {count_skipped} skipped (empty).")

        # 5. 清洗数据
        clean_exceptions = ['min', 'max', 'default', 'plane']
        processed = clean_nulls(processed, exceptions=clean_exceptions)
        if processed is None: processed = {}

        return {
            "raw": raw_data_map,
            "cleaned": processed,
            "structure": structure
        }

    @staticmethod
    def _inject_capabilities(processed: Dict, output_raw: Dict) -> tuple[int, int]:
        """[CORE] 将 OutputContainer 的数据注入到 processed 顶层
        Returns: (injected_count, skipped_count)
        """
        injected = 0
        skipped = 0

        for idx, item in output_raw.items():
            if not isinstance(item, dict): continue

            fmt = item.get('format', {})
            if not isinstance(fmt, dict): continue

            fmt_name = fmt.get('name')
            if not fmt_name: continue

            if fmt_name not in processed:
                processed[fmt_name] = {"name": fmt_name, "is_input": {}, "is_output": {}}

            # 统计 supported_codecs
            supported_codecs = item.get('supported_codecs', [])
            if supported_codecs and isinstance(supported_codecs, list):
                processed[fmt_name]['supported_codecs'] = supported_codecs
                injected += 1
            else:
                skipped += 1

            default_keys = ['default_audio_codec', 'default_subtitle_codec', 'default_video_codec']
            for key in default_keys:
                val = item.get(key)
                if val and val != "none":
                    processed[fmt_name][key] = val

        return injected, skipped

    @staticmethod
    def _transform_options(options_list: List[Dict]) -> Dict[str, Dict]:
        if not isinstance(options_list, list): return {}
        result = {}
        for opt in options_list:
            if not isinstance(opt, dict): continue
            name = opt.get('name'); opt_type = opt.get('type', 'UNKNOWN')
            if not name: continue
            new_opt = {}
            choices = opt.get('choices')
            if choices and isinstance(choices, list):
                processed_choices = {}
                for choice in choices:
                    if not isinstance(choice, dict): continue
                    c_name = choice.get('name'); c_val = choice.get('value')
                    c_help = choice.get('help'); c_is_default = choice.get('is_default')
                    choice_key = None
                    if opt_type in ('INT', 'FLOAT', 'DOUBLE', 'FLAGS') and c_val is not None: 
                        choice_key = str(c_val)
                    elif c_name: choice_key = c_name
                    if choice_key:
                        choice_data = {}
                        if c_name: choice_data['name'] = c_name
                        if c_help: choice_data['help'] = c_help
                        if c_is_default: choice_data['is_default'] = c_is_default
                        processed_choices[choice_key] = choice_data
                if processed_choices: new_opt['choices'] = processed_choices
            for k, v in opt.items():
                if k == 'name' or k == 'choices' or k in ContainerCore.OPTION_FILTER_KEYS: continue 
                new_opt[k] = v
            if new_opt: result[name] = new_opt
        return result

    @staticmethod
    def _extract_common(target: Dict, item: Dict) -> None:
        """[CORE] 公共提取逻辑"""
        extracted = {}
        skip_keys = {'name', 'descriptor', 'is_input', 'is_output', 'flags'}

        raw_options = item.get('options')
        if raw_options: extracted['options'] = ContainerCore._transform_options(raw_options)

        for k, v in item.items():
            if k not in skip_keys and k != 'options': extracted[k] = v

        descriptor_obj = item.get('descriptor')
        if isinstance(descriptor_obj, dict):
            desc_name = descriptor_obj.get('name')
            if desc_name: extracted['descriptor'] = desc_name

        target.update(extracted)

    @staticmethod
    def _process_raw_data(raw_data: Dict[int, Dict]) -> Dict[str, Dict]:
        """[CORE] 数据处理逻辑"""
        final_result = {}
        for idx, item in raw_data.items():
            if not isinstance(item, dict): continue
            name = item.get('name')
            if not name: continue
            if name not in final_result:
                final_result[name] = {"name": name, "is_input": {}, "is_output": {}}

            is_in = item.get('is_input', False); is_out = item.get('is_output', False)

            if is_in:
                ContainerCore._extract_common(final_result[name]['is_input'], item)
                final_result[name]['input'] = final_result[name]['is_input'].pop('input', None)
            elif is_out:
                ContainerCore._extract_common(final_result[name]['is_output'], item)
                final_result[name]['output'] = final_result[name]['is_output'].pop('output', None)

        return final_result

# ============================================================================
# 3. Post 层：后处理/导出者
# ============================================================================

class ContainerPost:
    """[POST] 负责后处理：提取 outputs、反向映射、索引构建"""

    EXPORT_SCHEMA = ["raw", "cleaned", "structure", "index", "outputs", "reverse_mapping"]

    @classmethod
    def process(cls, intermediate_payload: Dict[str, Any]) -> Dict[str, Any]:
        """[POST] 接收 Core 的输出，生成最终导出数据"""
        print(f"  [POST] Processing (Extracting & Indexing)...")

        cleaned = intermediate_payload.get('cleaned', {})

        # 1. 提取输出容器
        outputs = cls._extract_outputs(cleaned)

        # 2. 生成反向映射
        reverse_mapping = cls._generate_reverse_mapping(cleaned)

        # 3. 生成索引
        output_keys = list(outputs.keys())
        index_data = {
            "all_outputs": output_keys,
            "video_containers": [k for k, v in outputs.items() if 'video' in v.get('descriptor', '').lower()],
            "audio_containers": [k for k, v in outputs.items() if 'audio' in v.get('descriptor', '').lower()],
            "subtitle_containers": [k for k, v in outputs.items() if 'subtitle' in v.get('descriptor', '').lower()],
        }

        # 4. 汇总最终 Payload
        final_payload = intermediate_payload.copy()
        final_payload.update({
            "outputs": outputs,
            "index": index_data,
            "reverse_mapping": reverse_mapping,
            "_export_schema": cls.EXPORT_SCHEMA
        })

        return final_payload

    @staticmethod
    def _extract_outputs(processed: Dict) -> Dict[str, Dict]:
        """[POST] 提取输出容器并移除 is_input 键"""
        outputs = {}
        for name, item in processed.items():
            if item.get('is_output'):
                item_copy = copy.deepcopy(item)
                item_copy.pop('is_input', None)
                outputs[name] = item_copy
        return outputs

    @classmethod
    def _safe_process_extensions(cls, source_dict, map_key, fmt_name, mapping):
        """[HELPER] 安全提取并处理扩展名：含字典检查、清洗、映射"""
        # 1. 安全检查与提取
        if isinstance(source_dict, dict):
            extensions = source_dict.get('extensions', [])
            
            # 2. 清洗与写入逻辑 (原 _process_extensions_list)
            for ext in extensions:
                if ext:
                    # 发现异常扩展名 (含空格且含大写)
                    if " " in ext and not ext.islower():
                        print(f"[WARN] 发现异常扩展名: '{ext}' (容器: {fmt_name}) -> 正在清洗 (去空格转小写)...")
                        ext = ext.replace(" ", "").lower()
                    
                    # 写入映射
                    if ext:
                        mapping[map_key][ext].add(fmt_name)

    @classmethod
    def _generate_reverse_mapping(cls, processed: Dict) -> Dict[str, Dict[str, List[str]]]:
        # 1. 修改为 Set，利用集合的特性自动去重
        mapping = collections.defaultdict(lambda: collections.defaultdict(set))
        
        for fmt_name, data in processed.items():
            # 主逻辑极其精简：只负责取数据，剩下的全交给辅助方法
            cls._safe_process_extensions(data.get('is_input'), 'Input', fmt_name, mapping)
            cls._safe_process_extensions(data.get('is_output'), 'Output', fmt_name, mapping)
        
        # 2. 返回前将 Set 转回 List，并排序以保证导出顺序稳定
        return {
            k: {ext: sorted(list(fmts)) for ext, fmts in v.items()} 
            for k, v in mapping.items()
        }

# ============================================================================
# 4. API 层
# ============================================================================

__version__ = "v132.0"
_BASE_PREFIX = "av_container"
_CURRENT_DEPTH = ContainerPre.MAX_DEPTH
_CACHE_PREFIX = f"{_BASE_PREFIX}_depth{_CURRENT_DEPTH}"

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    return pkg.run_with_meta_check(
        prefix=_CACHE_PREFIX,
        func_pre=ContainerPre.produce,
        func_core=ContainerCore.process,
        func_post=ContainerPost.process,
        context_objects=[ContainerPre, ContainerCore, ContainerPost],
        script_version=__version__,
        verbose=True
    )

def get_raw(): return _get_cached_pipeline_result()[0].get("raw")
def get_cleaned(): return _get_cached_pipeline_result()[0].get("cleaned")
def get_structure(): return _get_cached_pipeline_result()[0].get("structure")
def get_indice(): return _get_cached_pipeline_result()[0].get("index")
def get_reverse_mapping(): return _get_cached_pipeline_result()[0].get("reverse_mapping")

def get_formats() -> Dict: 
    """[BIZ] 获取所有格式数据"""
    return _get_cached_pipeline_result()[0].get("cleaned")

def get_outputs() -> Dict: 
    """[BIZ] 获取输出容器数据"""
    return _get_cached_pipeline_result()[0].get("outputs")

def main():
    print(f"\n{'='*60}\n🚀 AV Container Detector {__version__}\n{'='*60}")
    data, meta, is_updated = _get_cached_pipeline_result()
    formats = data.get("cleaned", {})

    stats = {
        "总计": len(formats),
        "输出": sum(1 for v in formats.values() if v.get("is_output")),
        "输入": sum(1 for v in formats.values() if v.get("is_input"))
    }
    print("-" * 60)
    for k, v in stats.items(): print(f"  {k}: {v} 个")
    print("-" * 60)

    if is_updated:
        print("正在导出数据文件...")
        mgr = pkg.get_export_manager(prefix=_BASE_PREFIX)
        mgr.export_all(data, data.get("_metadata"))
    else:
        print("💾 数据未变化，跳过导出。")
    print("\n✅ 任务完成！")

if __name__ == "__main__":
    main()
