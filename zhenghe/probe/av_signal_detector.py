#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AV 信号格式探测器 v105.5 (Omni 标准化架构 - 修复报错与精简数据)
- [FIX] 修复 NameError: name 'outputs_formats' is not defined
- [FEAT] cleaned 数据移除冗余字段 (flags, nb_components, bit_depths)
"""

import sys
import os
import importlib
import copy
import functools
import subprocess
from typing import Any, Dict, List, Optional, Set, Tuple, Union

# ============================================================================
# 0. 标准头部
# ============================================================================

# [STD HEADER] 这 5 行是全项目业务模块的标准配置，请勿删除
_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path: sys.path.insert(0, _parent_dir)
pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))

# 从动态包中获取工具和管理器
Destructor = pkg.Destructor
clean_nulls = pkg.clean_nulls
common_utils = pkg.common_utils

# 标准库
import av

# ============================================================================
# 1. 核心业务
# ============================================================================

class SignalCoreProducer:
    """[CORE] 负责数据生产：获取 FFmpeg CLI 数据并扫描 PyAV 对象"""
    
    MAX_DEPTH = 4
    DEPENDENCIES = [
        'omni.object_destructor',
        'omni.common_utils'
    ]

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        """生产原始探测数据"""
        # 1. 获取 FFmpeg CLI 数据
        print(f"  [CORE] Fetching FFmpeg CLI data...")
        cli_data = cls._fetch_cli_data()
        
        # 2. 构建 PyAV 样本
        samples = cls._prepare_pyav_samples(cli_data)
        print(f"  [CORE] Running deep scan (Depth: {cls.MAX_DEPTH}) on {len(samples)} samples...")
        
        # 3. 深度扫描
        probe = Destructor(max_depth=cls.MAX_DEPTH)
        analysis_result = probe.run_analysis(samples)
        
        all_schemas = Destructor.get_schema(analysis_result)
        all_raw_data = Destructor.get_raw_data(analysis_result)
        
        if not all_schemas:
            print(f"  [CORE] No schema found.")
            return {'structure': {}, 'raw_data': {}, 'cli_data': cli_data}
        
        print(f"  [CORE] Identified {len(all_raw_data)} raw scan results.")
        
        return {
            'structure': all_schemas,
            'raw_data': all_raw_data,
            'cli_data': cli_data
        }

    @staticmethod
    def _run_ffmpeg(args: List[str]) -> str:
        """运行 FFmpeg 命令并返回输出"""
        try:
            env = {k: v for k, v in os.environ.items() 
                   if k in ["PATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"]}
            result = subprocess.run(
                ['ffmpeg'] + args,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='ignore',
                timeout=15,
                env=env
            )
            return result.stdout
        except Exception:
            return ""

    @staticmethod
    def _fetch_cli_data() -> Dict[str, Dict]:
        """
        从 FFmpeg CLI 获取格式列表
        [STD] 使用 v105 有效逻辑: Name=1, Nb=2, BPP=3
        """
        cli_data = {'video': {}, 'audio': {}}
        
        # 1. 获取像素格式
        pix_output = SignalCoreProducer._run_ffmpeg(['-hide_banner', '-pix_fmts'])
        if pix_output:
            lines = pix_output.split('\n')
            parsing = False
            for line in lines:
                if not parsing:
                    if '---' in line: parsing = True
                    continue
                if not line.strip(): continue
                
                parts = line.split()
                if len(parts) >= 4:
                    name = parts[1]
                    if not any(c.isalpha() for c in name): continue
                    try:
                        cli_data['video'][name] = {
                            'flags': parts[0],
                            'nb_components': int(parts[2]),
                            'bits_per_pixel': int(parts[3])
                        }
                    except ValueError: pass

        # 2. 获取采样格式
        sample_output = SignalCoreProducer._run_ffmpeg(['-hide_banner', '-sample_fmts'])
        if sample_output:
            lines = sample_output.strip().split('\n')
            for i, line in enumerate(lines):
                if i == 0: continue
                if not line.strip(): continue
                
                parts = line.split()
                if len(parts) >= 2:
                    name = parts[0]
                    if name == 'NAME': continue
                    cli_data['audio'][name] = {'depth_str': parts[1]}
        
        return cli_data

    @staticmethod
    def _prepare_pyav_samples(cli_data: Dict) -> List[Any]:
        """基于 CLI 列表构建 PyAV 对象"""
        samples = []
        for name in cli_data['video'].keys():
            try: samples.append(av.VideoFormat(name))
            except: pass
        for name in cli_data['audio'].keys():
            try: samples.append(av.AudioFormat(name))
            except: pass
        return samples

# ============================================================================
# 2. 后处理业务
# ============================================================================

class SignalDataProcessor:
    """[PROC] 负责数据处理：合并(核对) -> 清洗(精简) -> 输出 -> 索引"""
    
    EXPORT_SCHEMA = ["structure", "raw", "cleaned", "outputs", "index"]
    
    @classmethod
    def process(cls, raw_payload: Dict[str, Any]) -> Dict[str, Any]:
        """完整处理流程"""
        print(f"  [PROC] Processing signal data (With Validation)...")
        
        # 阶段 1：合并数据 + 核对
        merged_data = cls._process_merged_data(raw_payload)
        
        # 阶段 2：清理数据 + 移除冗余字段
        cleaned_formats = cls._process_cleaned_data(merged_data)
        
        # 阶段 3：生成输出数据（筛选 is_output=True）
        outputs_formats = cls._process_outputs_data(cleaned_formats)
        
        # 阶段 4：生成索引
        index_data = cls._process_index_data(cleaned_formats, outputs_formats)
        
        result = {
            "structure": raw_payload.get("structure"),
            "raw": raw_payload.get("raw_data"),
            "cleaned": cleaned_formats,
            "outputs": outputs_formats,
            "index": index_data,
            "formats": cleaned_formats,
            "_export_schema": cls.EXPORT_SCHEMA
        }
        print(f"  [PROC] Processing finished.")
        return result

    @staticmethod
    def _validate_data_integrity(name: str, pyav_item: Dict, cli_item: Dict):
        """核对 PyAV 和 CLI 数据的一致性"""
        # 1. 核对 BPP
        pyav_bpp = pyav_item.get('bits_per_pixel')
        cli_bpp = cli_item.get('bits_per_pixel')
        
        if pyav_bpp is not None and cli_bpp is not None:
            if pyav_bpp != cli_bpp:
                print(f"  [WARN] {name}: BPP mismatch! PyAV={pyav_bpp}, CLI={cli_bpp}")
        
        # 2. 核对 Nb Components
        pyav_comps = pyav_item.get('components')
        pyav_nb = len(pyav_comps) if isinstance(pyav_comps, list) else (len(pyav_comps) if isinstance(pyav_comps, dict) else 0)
        cli_nb = cli_item.get('nb_components')
        if pyav_nb > 0 and cli_nb is not None:
            if pyav_nb != cli_nb:
                print(f"  [WARN] {name}: Nb Components mismatch! PyAV={pyav_nb}, CLI={cli_nb}")

        # 3. 核对 is_bit_stream
        pyav_bs = pyav_item.get('is_bit_stream')
        cli_flags = cli_item.get('flags', '')
        cli_bs = 'B' in cli_flags
        if pyav_bs is not None:
            if pyav_bs != cli_bs:
                print(f"  [WARN] {name}: BitStream flag mismatch! PyAV={pyav_bs}, CLI(has B)={cli_bs}")

    @classmethod
    def _process_merged_data(cls, raw_payload: Dict[str, Any]) -> Dict[str, Dict]:
        """[L1-1] 核心合并逻辑：将 CLI 数据合并进 PyAV 数据，并进行一致性核对"""
        print(f"  [PROC] Stage 1: Merging & Validating...")
        
        raw_map = raw_payload.get('raw_data', {})
        cli_data = raw_payload.get('cli_data', {})
        
        final_result = {}
        
        for class_type, instances in raw_map.items():
            if isinstance(instances, dict):
                for idx, item in instances.items():
                    if not isinstance(item, dict): continue
                    name = item.get('name')
                    if not name: continue
                    
                    merged_item = dict(item)
                    
                    # 1. 推断 Type
                    fmt_type = 'unknown'
                    if name in cli_data['video']: fmt_type = 'video'
                    elif name in cli_data['audio']: fmt_type = 'audio'
                    merged_item['type'] = fmt_type
                    
                    # 2. 获取 CLI 补充信息
                    cli_info = {}
                    if fmt_type == 'video': cli_info = cli_data.get('video', {}).get(name, {})
                    elif fmt_type == 'audio': cli_info = cli_data.get('audio', {}).get(name, {})
                    
                    if not cli_info:
                        final_result[name] = merged_item
                        continue

                    # 3. 数据一致性核对
                    if fmt_type == 'video':
                        SignalDataProcessor._validate_data_integrity(name, merged_item, cli_info)
                        
                        # 4. 合并 CLI 关键字段
                        merged_item.update({
                            'flags': cli_info.get('flags'),
                            'nb_components': cli_info.get('nb_components'),
                            'bits_per_pixel': cli_info.get('bits_per_pixel')
                        })
                        
                        # 推断 bit_depths
                        components = merged_item.get('components')
                        bit_depths = []
                        if isinstance(components, list):
                            bit_depths = [c.get('bits') for c in components if c.get('bits') is not None]
                        elif isinstance(components, dict):
                            bit_depths = [c.get('bits') for c in components.values() if isinstance(c, dict) and c.get('bits') is not None]
                        
                        if bit_depths:
                            merged_item['bit_depths'] = bit_depths

                        # 5. 补全布尔标记
                        flags = cli_info.get('flags', '')
                        if not merged_item.get('is_input'): merged_item['is_input'] = 'I' in flags
                        if not merged_item.get('is_output'): merged_item['is_output'] = 'O' in flags
                        if not merged_item.get('is_hwaccel'): merged_item['is_hwaccel'] = 'H' in flags
                        if not merged_item.get('is_paletted'): merged_item['is_paletted'] = 'P' in flags
                        if not merged_item.get('is_bit_stream'): merged_item['is_bit_stream'] = 'B' in flags

                        SignalDataProcessor._post_process_components(merged_item)
                        
                        # 推断布局和色彩空间
                        layout = 'packed'
                        color_space = 'OTHER'
                        
                        if components and not merged_item.get('is_paletted') and not merged_item.get('is_hwaccel'):
                            comp_list = list(components.values()) if isinstance(components, dict) else components
                            planes = [c.get('plane', 0) for c in comp_list if isinstance(c, dict)]
                            unique_planes = set(planes)
                            
                            if len(unique_planes) == 1: layout = 'packed'
                            elif len(unique_planes) == 2: layout = 'semi-planar'
                            elif len(unique_planes) >= 3: layout = 'planar'
                            
                            if 'xyz' in name: color_space = 'XYZ'
                            elif len(comp_list) <= 2: color_space = 'GRAY'
                            else:
                                has_luma = any(c.get('is_luma', False) for c in comp_list if isinstance(c, dict))
                                color_space = 'YUV' if has_luma else 'RGB'
                        
                        merged_item['layout'] = layout
                        merged_item['color_space'] = color_space

                    final_result[name] = merged_item
        
        print(f"  [PROC] Stage 1 finished ({len(final_result)} formats merged & validated).")
        return final_result

    @staticmethod
    def _post_process_components(item: Dict):
        """处理 Video 的 Components 结构"""
        if 'components' not in item: return
        raw_comps = item['components']
        if not raw_comps:
            del item['components']
            return

        if isinstance(raw_comps, dict):
            raw_comps = list(raw_comps.values())

        new_comps = {}
        all_planes_zero = True
        for comp in raw_comps:
            if not isinstance(comp, dict): continue
            idx_val = comp.get('index')
            idx_key = idx_val if idx_val is not None else len(new_comps)
            if comp.get('plane', 0) != 0: all_planes_zero = False
            new_comp = dict(comp)
            if 'index' in new_comp: del new_comp['index']
            new_comps[str(idx_key)] = new_comp

        if all_planes_zero:
            for comp in new_comps.values():
                if 'plane' in comp: del comp['plane']
        item['components'] = new_comps

    @staticmethod
    def _process_cleaned_data(merged_formats: Dict[str, Dict]) -> Dict[str, Dict]:
        """[L1-2] 清理数据（移除冗余字段）"""
        print(f"  [PROC] Stage 2: Cleaning data (Removing redundant fields)...")
        
        cleaned_result = {}
        for name, item in merged_formats.items():
            item_copy = copy.deepcopy(item)
            
            # [FEAT] 移除冗余字段: flags, nb_components, bit_depths
            # 这些信息已转换为布尔值或包含在 components 结构中
            item_copy.pop('flags', None)
            item_copy.pop('nb_components', None)
            item_copy.pop('bit_depths', None)
            
            clean_item = clean_nulls(
                item_copy, 
                exceptions=['default', 'min', 'max', 'depth_str', 'plane']
            )
            if clean_item: cleaned_result[name] = clean_item
        
        print(f"  [PROC] Stage 2 finished ({len(cleaned_result)} formats).")
        return cleaned_result

    @staticmethod
    def _process_outputs_data(cleaned_formats: Dict[str, Dict]) -> Dict[str, Dict]:
        """[L1-3] 生成输出数据（筛选 is_output=True，保留 is_input）"""
        print(f"  [PROC] Stage 3: Filtering outputs...")
        
        outputs_result = {}
        for name, item in cleaned_formats.items():
            if not item.get('is_output'): continue
            
            item_copy = copy.deepcopy(item)
            # 移除临时推理字段
            temp_fields = ['is_hwaccel', 'is_paletted', 'is_bit_stream']
            for field in temp_fields:
                item_copy.pop(field, None)
            
            outputs_result[name] = item_copy
        
        # [FIX] 修正变量名: outputs_formats -> outputs_result
        print(f"  [PROC] Stage 3 finished ({len(outputs_result)} formats).")
        return outputs_result

    @staticmethod
    def _process_index_data(cleaned_formats: Dict, outputs_formats: Dict) -> Dict:
        """[L1-4] 生成索引（包含色彩空间和布局分类）"""
        print(f"  [PROC] Stage 4: Generating Indexes...")
        
        indices = {
            "all": list(cleaned_formats.keys()),
            "outputs": list(outputs_formats.keys()),
            "video_formats": [],
            "audio_formats": [],
            "yuv": [],
            "rgb": [],
            "gray": [],
            "planar": [],
            "packed": [],
            "semi_planar": [],
            "hwaccel": [],
            "bit_stream": []
        }
        
        for name, info in cleaned_formats.items():
            if info.get('type') == 'video':
                indices['video_formats'].append(name)
                
                cs = info.get('color_space', '').upper()
                if 'YUV' in cs: indices['yuv'].append(name)
                elif 'RGB' in cs or 'XYZ' in cs: indices['rgb'].append(name)
                elif 'GRAY' in cs: indices['gray'].append(name)
                
                layout = info.get('layout', '')
                if layout == 'planar': indices['planar'].append(name)
                elif layout == 'packed': indices['packed'].append(name)
                elif layout == 'semi-planar': indices['semi_planar'].append(name)
                
                if info.get('is_hwaccel'): indices['hwaccel'].append(name)
                if info.get('is_bit_stream'): indices['bit_stream'].append(name)
                
            elif info.get('type') == 'audio':
                indices['audio_formats'].append(name)
        
        for k in indices:
            if isinstance(indices[k], list): indices[k].sort()
        
        return indices

# ============================================================================
# 3. 通用 API 层
# ============================================================================

__version__ = "v105.5"

_BASE_PREFIX = "av_signal"

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    """
    内部缓存函数
    """
    return pkg.run_with_meta_check(
        prefix=_BASE_PREFIX, 
        func_pre=SignalCoreProducer.produce,
        func_core=SignalDataProcessor.process,
        func_post=None,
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

def get_raw_data() -> Dict: 
    """[BIZ] 获取原始格式数据"""
    return _get_cached_pipeline_result()[0].get("cleaned")

def get_outputs() -> Dict: 
    """[BIZ] 获取输出格式数据"""
    return _get_cached_pipeline_result()[0].get("outputs")

# ============================================================================
# 5. CLI 入口
# ============================================================================

def main():
    print(f"\n{'='*60}\n🚀 AV Signal Detector {__version__}\n{'='*60}")
    
    # 1. 获取数据和状态
    data, meta, is_updated = _get_cached_pipeline_result()
    
    # 2. 统计
    cleaned_formats = data.get("cleaned", {})
    outputs_formats = data.get("outputs", {})
    
    stats = {
        "Cleaned": len(cleaned_formats),
        "Outputs": len(outputs_formats),
        "Video": sum(1 for v in cleaned_formats.values() if v.get('type') == 'video'),
        "Audio": sum(1 for v in cleaned_formats.values() if v.get('type') == 'audio'),
    }
    print("-" * 60)
    print("📊 数据统计简报:")
    for k, v in stats.items(): print(f"  {k}: {v} 个")
    print("-" * 60)
    
    # 3. 导出逻辑
    if is_updated:
        print("正在导出数据文件...")
        mgr = pkg.get_export_manager(prefix=_BASE_PREFIX)
        mgr.export_all(data, data.get("_metadata"))
    else:
        print("💾 数据未变化 (Hash Unchanged)，跳过导出。")
    
    print("\n✅ 任务完成！")

if __name__ == "__main__":
    main()
