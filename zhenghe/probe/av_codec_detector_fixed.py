#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys, os, importlib, copy, re, functools
from typing import Any, Dict, List
import av

# ============================================================================
# 0. 标准头部
# ============================================================================

_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path: sys.path.insert(0, _parent_dir)
pkg = importlib.import_module(os.path.basename(os.path.dirname(os.path.abspath(__file__))))

# 确保 pkg 中包含必要的工具类
if not hasattr(pkg, 'Destructor') or not hasattr(pkg, 'clean_nulls'):
    print("错误: 依赖的 pkg 模块缺少必要的工具类")
    sys.exit(1)

Destructor = pkg.Destructor
clean_nulls = pkg.clean_nulls
SIMPLE_TYPE = pkg.common_utils.SIMPLE_TYPE

# ============================================================================
# 1. Pre 层：生产者
# ============================================================================

class CodecPre:
    """[PRE] 负责数据生产：静态扫描 + 动态 Layouts 探测"""

    MAX_DEPTH = 6
    DEPENDENCIES = ['omni.object_destructor', 'omni.common_utils']

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        """[PRE] 输出原始 Payload"""
        samples, layout_results = cls._prepare_all()

        probe = Destructor(max_depth=cls.MAX_DEPTH)
        analysis = probe.run_analysis(samples)

        return {
            'structure': analysis['structure'],
            'raw_data': analysis['raw_data'],
            'probe_audio_layouts': layout_results
        }

    @classmethod
    def _prepare_all(cls) -> tuple[List[Any], Dict[str, Dict]]:
        samples, layout_results = [], {}

        r_mode = 0
        w_mode = 0
        for codec_name in sorted(av.codecs_available):
            try: 
                samples.append(av.Codec(codec_name, 'w'))
                w_mode += 1
            except: 
                pass
            try: 
                samples.append(av.Codec(codec_name, 'r'))
                r_mode += 1
            except: 
                pass

        print(f"    [PRE] Total Samples: {len(samples)}, R mode: {r_mode}, W mode: {w_mode}")
        return samples, layout_results

# ============================================================================
# 2. Core 层：核心加工者
# ============================================================================

class CodecCore:
    """[CORE] 负责数据处理：清洗、转换、注入"""
    
    COMMON_CODEC_FIELDS = {'id', 'type', 'name', 'canonical_name', 'long_name', 'properties', 'intra_only', 'lossless', 'lossy', 'bitmap_sub', 'text_sub'}
    OPTION_FILTER_KEYS = {'is_audio_param', 'is_encoding_param', 'is_decoding_param', 'is_video_param'}
    IMPORTANT = {'b', 'bitrate', 'crf', 'preset', 'profile', 'tune', 'quality', 'lossless'}

    @classmethod
    def process(cls, pre_payload: Dict[str, Any]) -> Dict[str, Any]:
        """[CORE] 输出清洗后的 Payload (raw, cleaned, structure)"""
        print(f"  [CORE] Processing...")
        raw_data_map = pre_payload['raw_data']
        structure = pre_payload['structure']
        print(f"    [CORE] raw_data length: {len(raw_data_map.keys())}")

        target_name = next((n for n in structure.keys() if 'Codec' in n and 'Context' not in n), None)
        raw_data = raw_data_map.get(target_name, {}) if target_name else {}

        processed = cls._process_raw_data(raw_data)
        processed = cls._simplify_formats_recursive(processed)
        processed = clean_nulls(processed)

        if processed is None: processed = {}

        for name, item in processed.items():
            if isinstance(item, dict):
                if '__temp_encoder' in item: item['is_encoder'] = item.pop('__temp_encoder')
                if '__temp_decoder' in item: item['is_decoder'] = item.pop('__temp_decoder')


        # 在 clean_nulls 后添加：
        print(f"    [DEBUG] After clean_nulls: encoders={sum(1 for v in processed.values() if v.get('is_encoder'))}, "
              f"decoders={sum(1 for v in processed.values() if v.get('is_decoder'))}")
        return {
            "raw": raw_data_map,
            "cleaned": processed,
            "structure": structure
        }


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
            for field in CodecCore.COMMON_CODEC_FIELDS:
                val = base.get(field)
                if val is not None: merged[field] = val

            encoder_item = None; decoder_item = None
            for item in items:
                mode = item.get('mode')
                if mode == 'w': encoder_item = item
                elif mode == 'r': decoder_item = item

            BASE_SKIP_KEYS = CodecCore.COMMON_CODEC_FIELDS | {'name', 'mode'}
            if encoder_item:
                merged['is_encoder'] = True
                enc_data = copy.deepcopy(encoder_item)
                descriptor = enc_data.get('descriptor')
                if isinstance(descriptor, dict):
                    options = descriptor.get('options')
                    if options: descriptor['options'] = CodecCore._transform_options(options)
                    enc_data['descriptor'] = descriptor
                enc_specific = {k:v for k,v in enc_data.items() if k not in BASE_SKIP_KEYS and k != 'is_encoder'}
                if enc_specific: merged['__temp_encoder'] = enc_specific

            if decoder_item:
                merged['is_decoder'] = True
                dec_data = copy.deepcopy(decoder_item)
                descriptor = dec_data.get('descriptor')
                if isinstance(descriptor, dict):
                    options = descriptor.get('options')
                    if options: descriptor['options'] = CodecCore._transform_options(options)
                    dec_data['descriptor'] = descriptor
                dec_specific = {k:v for k,v in dec_data.items() if k not in BASE_SKIP_KEYS and k != 'is_decoder'}
                if dec_specific: merged['__temp_decoder'] = dec_specific

            final_result[name] = merged
        # 在 _process_raw_data 返回前添加：
        print(f"    [DEBUG] Before return: encoders={sum(1 for v in final_result.values() if v.get('__temp_encoder') or v.get('is_encoder'))}, "
              f"decoders={sum(1 for v in final_result.values() if v.get('__temp_decoder') or v.get('is_decoder'))}")

        return final_result

    @staticmethod
    def _transform_options(options_list: List[Dict]) -> Dict[str, Dict]:
        if not isinstance(options_list, list): return options_list
        result = {}
        for opt in options_list:
            if not isinstance(opt, dict): continue
            name = opt.get('name'); opt_type = opt.get('type', 'UNKNOWN')
            if not name: continue
            if name not in CodecCore.IMPORTANT: continue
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
                if k == 'name' or k == 'choices' or k in CodecCore.OPTION_FILTER_KEYS: continue 
                new_opt[k] = v
            if new_opt: result[name] = new_opt
        return result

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
                else: new_dict[key] = CodecCore._simplify_formats_recursive(value)
            return new_dict
        elif isinstance(data, list): return [CodecCore._simplify_formats_recursive(item) for item in data]
        elif isinstance(data, SIMPLE_TYPE): return data
        else: return data


# ============================================================================
# 3. Post 层：后处理者
# ============================================================================

class CodecFamilyClassifier:
    """[POST-HELPER] 内部辅助类：家族分类逻辑"""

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

class CodecPost:
    """[POST] 负责后处理：家族分类、索引构建、筛选导出"""
    
    EXPORT_SCHEMA = ["raw", "cleaned", "structure", "index", "encoders", "families", "contexts"]

    @classmethod
    def process(cls, core_payload: Dict[str, Any]) -> Dict[str, Any]:
        """[POST] 接收 Core 的输出，生成最终导出数据"""
        print(f"  [POST] Processing...")

        cleaned = core_payload.get('cleaned', {})

        # 1. 家族分类
        classifier = CodecFamilyClassifier()
        for name, info in cleaned.items():
            family = classifier.classify(name, info)
            classifier._update_family(family, name, info)
        families = classifier._finalize_families()

        # 2. 提取编码器
        encoders = {}
        for name, info in cleaned.items():
            if info.get("is_encoder"):
                enc = copy.deepcopy(info)
                enc.pop("is_decoder", None)
                encoders[name] = enc

        # 3. 构建索引
        index_data = {
            "video": sorted([k for k, v in cleaned.items() if v.get("type") == "video"]),
            "audio": sorted([k for k, v in cleaned.items() if v.get("type") == "audio"]),
            "subtitle": sorted([k for k, v in cleaned.items() if v.get("type") == "subtitle"]),
            "all": sorted(cleaned.keys()), "families": sorted(families.keys())
        }

        # 4. 汇总最终 Payload
        final_payload = core_payload.copy() 
        final_payload.update({
            "index": index_data,
            "families": families,
            "encoders": encoders,
            "_export_schema": cls.EXPORT_SCHEMA
        })

        return final_payload

# ============================================================================
# 4. API 层
# ============================================================================

__version__ = "v102.3"
_BASE_PREFIX = "av_codec"
_CACHE_PREFIX = f"{_BASE_PREFIX}_depth{CodecPre.MAX_DEPTH}"

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    return pkg.run_with_meta_check(
        prefix=_CACHE_PREFIX,
        func_pre=CodecPre.produce,
        func_core=CodecCore.process,
        func_post=CodecPost.process,
        context_objects=[CodecPre, CodecCore, CodecPost],
        script_version=__version__,
        verbose=True
    )

def get_raw(): return _get_cached_pipeline_result()[0].get("raw")
def get_cleaned(): return _get_cached_pipeline_result()[0].get("cleaned")
def get_structure(): return _get_cached_pipeline_result()[0].get("structure")
def get_indice(): return _get_cached_pipeline_result()[0].get("index")
def get_meta(): return _get_cached_pipeline_result()[1]
def get_encoders() -> Dict: return _get_cached_pipeline_result()[0].get("encoders")
def get_families() -> Dict: return _get_cached_pipeline_result()[0].get("families")

def main():
    print(f"\n{'='*60}\n🚀 AV Codecs Detector {__version__}\n{'='*60}")
    data, meta, is_updated = _get_cached_pipeline_result()
    codecs = data.get("cleaned", {})

    # 【修正】移除了多余的括号
    stats = {
        "总计": len(codecs), 
        "编码": sum(1 for v in codecs.values() if v.get("is_encoder")),
        "解码": sum(1 for v in codecs.values() if v.get("is_decoder")), 
        "视频": sum(1 for v in codecs.values() if v.get("type") == "video"),
        "音频": sum(1 for v in codecs.values() if v.get("type") == "audio"), 
        "字幕": sum(1 for v in codecs.values() if v.get("type") == "subtitle"),
        "家族": len(data.get("families", {}))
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
