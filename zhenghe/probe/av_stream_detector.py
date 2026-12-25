#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 输出容器探测器 v113.0 (Omni Sample Factory - 实例化版)
- [FIX] 修正样本生成逻辑：返回真实的 PyAV Container 实例集合
- [ARCH] 每个实例内部已通过 Dry Run 创建了对应的 Outputs
- [FLOW] 解构器接收 Container 实例，进行深度分析和解构
"""

import sys
import os
import importlib
import copy
import functools
import collections
import av
import io

from typing import Any, Dict, List, Tuple

# ============================================================================
# 0. 标准头部
# ============================================================================

# [STD HEADER] 这 5 行是全项目业务模块的标准配置，请勿删除
_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path: sys.path.insert(0, _parent_dir)
pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))

# 导入业务依赖模块
import av_codec_detector
import av_container_detector

# 从动态包中获取工具和管理器
Destructor = pkg.Destructor
clean_nulls = pkg.clean_nulls

# ============================================================================
# 1. 核心业务
# ============================================================================

class OutputsCoreProducer:
    """[CORE] 负责数据生产"""
    
    PROTOCOL_CONTAINERS = {}
    
    DEPENDENCIES = [
        'av_container_detector',
        'av_codec_detector',
        'omni.object_destructor',
        'omni.common_utils'
    ]

    MAX_DEPTH = 6
    TERMINATE_KEYS = ["codec"]
    TERMINATE_TYPES = ["ContainerFormat", "OutputContainer"]

    @classmethod
    def _prepare_samples(cls) -> List[Any]:
        """
        [PREP] 生产者：生成真实的 PyAV Container 实例集合 (包含 r 和 w 模式)
        """
        print(f"  [PREP] Preparing Real Container Instances (Input & Output)...")

        try:
            # 确保先加载容器列表，这里可能会触发依赖检查
            containers_dict = av_container_detector.get_cleaned()
        except Exception as e:
            print(f"  [PREP] Error loading dependencies: {e}")
            return []

        samples = []
        
        for name in containers_dict.keys():
            if name in cls.PROTOCOL_CONTAINERS: continue
            
            # 1. OutputContainer (w 模式)
            try:
                # 必须使用独立 buffer
                buffer_w = io.BytesIO()
                out_container = av.open(buffer_w, mode='w', format=name)
                samples.append(out_container)
            except Exception as e:
                # 打印错误以便调试，而不是静默忽略
                print(f"  [PREP] Skip {name} (W): {e}")
                pass 

            # 2. InputContainer (r 模式)
            try:
                # 必须使用独立 buffer
                buffer_r = io.BytesIO()
                # [CRITICAL FIX] 必须显式指定 format，否则空 buffer 会导致 "Document is empty" 错误
                in_container = av.open(buffer_r, mode='r', format=name)
                samples.append(in_container)
            except Exception as e:
                # 打印错误
                print(f"  [PREP] Skip {name} (R): {e}")
                pass

        print(f"  [PREP] Done. Generated {len(samples)} instances.")
        return samples


    @classmethod
    def produce(cls) -> Dict[str, Any]:
        """
        [CORE] 生产者：调度样本生成与解构测试
        """
        print(f"  [CORE] Starting Outputs Sample Factory Pipeline...")
        
        # 1. 准备原材料
        sample_instances = cls._prepare_samples()
        
        if not sample_instances:
            print(f"  [CORE] No samples generated.")
            return {"raw": {}}

        # 2. 执行解构测试
        probe = Destructor(max_depth=cls.MAX_DEPTH)
        
        try:
            analysis_result = probe.run_analysis(sample_instances, 
                                skip_types=cls.TERMINATE_TYPES, 
                                skip_keys=cls.TERMINATE_KEYS,
                                convert_terminations_to_str=True)
        except Exception as e:
            print(f"  [CORE] Error during analysis: {e}")
            analysis_result = {'raw_data': {}, 'structure': {}}

        # 3. [FIX] 提取并展开 Raw Data，去掉类名根键
        raw_data_map = analysis_result.get('raw_data', {})
        structure_map = analysis_result.get('structure', {})
        
        # 寻找目标类型：OutputContainer 或 InputContainer
        # 因为我们混入了两种类型，所以这里需要逻辑判断
        # 简单起见，我们可以把所有类型的 raw_data 合并，或者只提取特定的
        
        # 方案 A: 合并所有找到的容器数据 (推荐，因为它统一了索引)
        final_raw_map = {}
        # 这里的 key 是类名字符串，value 是 {0: data, 1: data}
        for type_key, idx_map in raw_data_map.items():
            if 'Container' in type_key: # 简单的过滤器
                # 将 idx_map 的值合并到 final_raw_map
                # 注意：需要处理潜在的 id 冲突，或者直接 extend 列表
                # 这里简单假设 idx 是 0, 1, 2... 我们可以直接合并字典
                final_raw_map.update(idx_map)
        
        print(f"  [CORE] Factory Complete. Extracted {len(final_raw_map)} samples.")
        
        return {
            "raw": final_raw_map, # <--- 这里直接返回展开后的字典
            "structure": structure_map
        }


# ============================================================================
# 2. 后处理业务
# ============================================================================

class OutputsDataProcessor:
    """[PROC] 负责数据处理 (对应二级缓存)"""

    EXPORT_SCHEMA = ["raw", "cleaned", "structure"]

    @classmethod
    def process(cls, factory_payload: Dict[str, Any]) -> Dict[str, Any]:
        print(f"  [PROC] Processing Outputs Data...")
        
        raw_data = factory_payload.get("raw", {})
        structure = factory_payload.get("structure", {})
        
        # [CLEAN] 只使用 common_utils.clean_nulls
        try:
            cleaned_data = clean_nulls(raw_data)
        except Exception as e:
            print(f"  [PROC] Warning: clean_nulls failed: {e}")
            cleaned_data = raw_data

        result = {
            "raw": raw_data,
            "cleaned": cleaned_data,
            "structure": structure,
            "_export_schema": cls.EXPORT_SCHEMA
        }
        
        print(f"  [PROC] Processing finished.")
        return result

# ============================================================================
# 3. 特例化提取业务
# ============================================================================

class OutputsDataExtractor:
    """[EXTRACT] 负责特例化数据提取"""
    
    @staticmethod
    def get_cleaned(cleaned_data: Dict) -> Dict:
        return cleaned_data or {}

    @staticmethod
    def get_structure(structure: Dict) -> Dict:
        return structure or {}

# ============================================================================
# 4. 通用 API 层
# ============================================================================

__version__ = "v113.0"

_BASE_PREFIX = "av_stream"
_CACHE_PREFIX = f"{_BASE_PREFIX}"
_CURRENT_DEPTH = OutputsCoreProducer.MAX_DEPTH
_CACHE_PREFIX = f"{_BASE_PREFIX}_depth{_CURRENT_DEPTH}"

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    """
    [STD] 标准接入点
    """
    return pkg.run_with_meta_check(
        prefix=_CACHE_PREFIX,
        func_pre=OutputsCoreProducer.produce,
        func_core=OutputsDataProcessor.process,
        script_version=__version__,
        verbose=True
    )

def get_raw(): return _get_cached_pipeline_result()[0].get("raw")
def get_cleaned(): return _get_cached_pipeline_result()[0].get("cleaned")
def get_structure(): return _get_cached_pipeline_result()[0].get("structure")
def get_meta(): return _get_cached_pipeline_result()[1]
def is_updated(): return _get_cached_pipeline_result()[2]

# ============================================================================
# 5. 业务 API 层
# ============================================================================

def get_streams() -> Dict:
    """[BIZ] 获取所有流数据 (Cleaned)"""
    return get_cleaned()

# ============================================================================
# 6. CLI 入口
# ============================================================================

def main():
    print(f"\n{'='*60}\n🚀 AV Outputs Sample Factory {__version__}\n{'='*60}")

    data, meta, is_updated_flag = _get_cached_pipeline_result()

    raw_data = data.get("raw", {})
    cleaned_data = data.get("cleaned", {})
    structure = data.get("structure", {})

    print("-" * 60)
    print("📊 Data Summary:")
    print(f"  Raw Keys: {len(raw_data)}")
    print(f"  Cleaned Keys: {len(cleaned_data)}")
    print(f"  Structure Keys: {len(structure)}")
    print("-" * 60)

    if is_updated_flag:
        print("正在导出数据文件...")
        mgr = pkg.get_export_manager(prefix=_BASE_PREFIX)
        mgr.export_all(data, meta)
    else:
        print("💾 数据未变化，跳过导出。")

    print("\n✅ 任务完成！")

if __name__ == "__main__":
    main()
