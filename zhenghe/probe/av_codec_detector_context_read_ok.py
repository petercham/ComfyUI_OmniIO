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
    SKIP_KEYS = ["codec"]
    CANDIDATE_LAYOUT_NAMES = [
        "mono", "stereo", "2.1", "2_1", "3.0", "3.0(back)", "4.0", "quad", "4.1",
        "5.0", "5.0(side)", "5.1", "5.1(side)", "5.1(back)", "6.0", "6.0(front)",
        "6.1", "6.1(back)", "6.1(front)", "7.0", "7.0(front)", "7.1", "7.1(wide)",
        "7.1(wide-side)", "7.1(wide-back)", "octagonal", "hexadecagonal"
    ]

    @classmethod
    def produce(cls) -> Dict[str, Any]:
        """[PRE] 输出原始 Payload"""
        samples, layout_results = cls._prepare_all()
        probe = Destructor(max_depth=cls.MAX_DEPTH)
        analysis = probe.run_analysis(samples, skip_keys=cls.SKIP_KEYS)
        return {
            'structure': analysis['structure'],
            'raw_data': analysis['raw_data'],
            'probe_audio_layouts': layout_results
        }

    @classmethod
    def _prepare_all(cls) -> tuple[List[Any], Dict[str, Dict]]:
        samples, layout_results = [], {}
        stats = {"codec": 0, "r_codec": 0, "w_codec": 0, "audio": 0, "video": 0, "subtitle": 0, "unknown": 0, "ctx": 0, "open_ok": 0, "open_fail": 0}

        for name in sorted(av.codecs_available):
            layout_info = {}
            try:
                w_codec = av.Codec(name, 'w')
                if w_codec.type == 'audio':
                    layout_info = {'audio_rates': w_codec.audio_rates, 'audio_formats': w_codec.audio_formats}
            except: pass

            for mode in ('w', 'r'):
                try:
                    codec = av.Codec(name, mode)
                    samples.append(codec)
                    stats["codec"] += 1
                    stats["w_codec" if mode == "w" else "r_codec"] += 1
                    if hasattr(codec, 'type'):
                        t = codec.type
                        if t in stats: stats[t] += 1
                        else: stats["unknown"] += 1
                except: pass

                try:
                    ctx = av.CodecContext.create(name, mode)
                    stats["ctx"] += 1
                    try:
                        ctx.open()
                        samples.append(ctx); stats["open_ok"] += 1
                    except:
                        samples.append(ctx); stats["open_fail"] += 1
                except: pass

            if layout_info:
                layout_results[name] = {"probe_layouts": cls._probe_one(name, layout_info)}

        print(f"    [PRE] Samples: {stats}")
        return samples, layout_results

    @classmethod
    def _probe_one(cls, name: str, info: Dict) -> List[str]:
        """探测单个编码器的 Layouts"""
        if name in ['anull', 'g726', 'g726le', 'roq_dpcm', 'libopencore_amrnb']: return []
        rate = info.get('audio_rates', [])[-1] if info.get('audio_rates') else 48000
        formats = info.get('audio_formats', [])
        candidates = [formats[0]] if formats else []
        try:
            s16 = av.AudioFormat('s16')
            if s16 not in candidates: candidates.append(s16)
        except: pass
        
        successful_layouts = []
        for fmt in candidates:
            if not fmt: continue
            for layout_name in cls.CANDIDATE_LAYOUT_NAMES:
                try:
                    ctx = av.CodecContext.create(name, 'w')
                    ctx.layout = layout_name; ctx.sample_rate = rate; ctx.format = fmt
                    ctx.open()
                    successful_layouts.append(layout_name)
                except: continue
            if successful_layouts: break
        return successful_layouts

# ============================================================================
# 2. Core 层：核心加工者
# ============================================================================

class CodecCore:
    """[CORE] 负责数据处理：清洗、转换、注入 (Context + Layouts)"""
    
    COMMON_CODEC_FIELDS = {'id', 'type', 'name', 'canonical_name', 'long_name', 'properties', 'intra_only', 'lossless', 'lossy', 'bitmap_sub', 'text_sub'}
    OPTION_FILTER_KEYS = {'is_audio_param', 'is_encoding_param', 'is_decoding_param', 'is_video_param'}
    IMPORTANT = {'b', 'bitrate', 'crf', 'preset', 'profile', 'tune', 'quality', 'lossless'}

    @classmethod
    def process(cls, pre_payload: Dict[str, Any]) -> Dict[str, Any]:
        """[CORE] 输出清洗后的 Payload (raw, cleaned, structure)"""
        print(f"  [CORE] Processing...")
        raw_data_map = pre_payload['raw_data']
        structure = pre_payload['structure']

        target_name = next((n for n in structure.keys() if 'Codec' in n and 'Context' not in n), None)
        raw_data = raw_data_map.get(target_name, {}) if target_name else {}

        processed = cls._simplify_formats_recursive(cls._process_raw_data(raw_data))
        if processed is None: processed = {}

        for name, item in processed.items():
            if isinstance(item, dict):
                if '__temp_encoder' in item: item['is_encoder'] = item.pop('__temp_encoder')
                if '__temp_decoder' in item: item['is_decoder'] = item.pop('__temp_decoder')

        # 1. 注入 Context
        cls._inject_context_data(processed, raw_data_map.get('<class av.audio.codeccontext.AudioCodecContext>', {}))
        cls._inject_context_data(processed, raw_data_map.get('<class av.video.codeccontext.VideoCodecContext>', {}))
        cls._inject_context_data(processed, raw_data_map.get('<class av.subtitles.codeccontext.SubtitleCodecContext>', {}))

        # 2. 注入 Layouts (只注入原始探测结果，不做额外计算)
        cls._inject_layouts_data(processed, pre_payload.get('probe_audio_layouts', {}))

        processed = clean_nulls(processed)
        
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
            merged = {"id": base.get('id'), "type": base.get('type'), "name": name, "canonical_name": base.get('canonical_name'), "long_name": base.get('long_name')}
            for f in CodecCore.COMMON_CODEC_FIELDS:
                if f in base: merged[f] = base[f]

            BASE_SKIP_KEYS = CodecCore.COMMON_CODEC_FIELDS | {'name', 'mode'}
            for item in items:
                mode = item.get('mode')
                is_enc = (mode == 'w')
                is_dec = (mode == 'r')

                if is_enc or is_dec:
                    if is_enc: merged['is_encoder'] = True
                    if is_dec: merged['is_decoder'] = True

                    src_data = copy.deepcopy(item)
                    desc = src_data.get('descriptor')
                    if isinstance(desc, dict):
                        opts = desc.get('options')
                        if opts: desc['options'] = CodecCore._transform_options(opts)
                        src_data['descriptor'] = desc

                    # 清理 is_encoder/is_decoder 布尔值，避免重复
                    specific = {k: v for k, v in src_data.items() 
                               if k not in BASE_SKIP_KEYS and k not in ('is_encoder', 'is_decoder')}
                    temp_key = '__temp_encoder' if is_enc else '__temp_decoder'
                    if specific: merged[temp_key] = specific
                    elif not merged.get(temp_key): merged[temp_key] = True

            final_result[name] = merged
        return final_result

    @staticmethod
    def _transform_options(options_list: List[Dict]) -> Dict[str, Dict]:
        if not isinstance(options_list, list): return options_list
        result = {}
        for opt in options_list:
            if not isinstance(opt, dict): continue
            name = opt.get('name'); opt_type = opt.get('type', 'UNKNOWN')
            if not name or name not in CodecCore.IMPORTANT: continue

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
                if k != 'name' and k != 'choices' and k not in CodecCore.OPTION_FILTER_KEYS: new_opt[k] = v
            if new_opt: result[name] = new_opt
        return result

    @staticmethod
    def _inject_context_data(processed: Dict, single_context_raw: Dict) -> None:
        VALUABLE_KEYS = ('gop_size', "colorspace", 'bit_rate', 'rate', 'sample_rate', 'framerate', 'qmin', 'qmax', 'profiles', 'width', 'height', 'coded_width', 'coded_height')
        for item in single_context_raw.values():
            if not isinstance(item, dict): continue
            name = item.get('name')
            if not name:
                codec_str = item.get('codec')
                if isinstance(codec_str, str):
                    m = re.search(r"<av\.Codec (\w+) mode='([wr])'>", codec_str)
                    if m: name = m.group(1)
            if not name: continue

            if name not in processed: processed[name] = {"name": name}

            attrs = {k: v for k, v in item.items() if k in VALUABLE_KEYS and v is not None}
            if not attrs: continue

            is_open = item.get("is_open", False)
            ctx_path = processed[name].setdefault('context', {})
            if is_open and item.get("is_encoder", False):
                if 'open_encoder' not in ctx_path: ctx_path['open_encoder'] = attrs
            elif is_open and item.get("is_decoder", False):
                if 'open_decoder' not in ctx_path: ctx_path['open_decoder'] = attrs
            else:
                if 'open_failed' not in ctx_path: ctx_path['open_failed'] = attrs

    @staticmethod
    def _inject_layouts_data(processed: Dict, layouts_map: Dict) -> None:
        """[CORE] 注入 Layouts 数据到对应的 context 子键下
        
        Layouts 是通过 av.CodecContext.create(name, 'w') 探测获得的编码器数据，
        根据探测时的 open 状态，注入到：
        - open 成功 → context.open_encoder.layouts
        - open 失败 → context.open_failed.layouts
        """
        for name, layout_data in layouts_map.items():
            if name not in processed:
                continue
            
            layouts = layout_data.get('probe_layouts', [])
            if not layouts:
                continue
            
            ctx = processed[name].setdefault('context', {})
            
            # 判断该编码器在 context 中的状态
            # 优先检查 open_encoder 是否存在
            if 'open_encoder' in ctx:
                ctx['open_encoder']['layouts'] = layouts
            elif 'open_failed' in ctx:
                ctx['open_failed']['layouts'] = layouts
            else:
                # 如果 context 中还没有该编码器的数据，创建 open_encoder
                ctx['open_encoder'] = {'layouts': layouts}

    @staticmethod
    def _simplify_formats_recursive(data: Any) -> Any:
        if isinstance(data, dict):
            new_dict = {}
            for k, v in data.items():
                if k in ('video_formats', 'audio_formats') and isinstance(v, list):
                    new_list = []
                    for i in v:
                        if isinstance(i, dict) and 'name' in i: new_list.append(i['name'])
                        else: new_list.append(i)
                    new_dict[k] = new_list
                elif k == 'hardware_configs' and isinstance(v, list):
                    new_list = []
                    for c in v:
                        if isinstance(c, dict):
                            nc = c.copy()
                            if 'format' in nc and isinstance(nc['format'], dict):
                                fmt = nc['format']
                                if 'name' in fmt: nc['format'] = fmt['name']
                            new_list.append(nc)
                    new_dict[k] = new_list
                else: new_dict[k] = CodecCore._simplify_formats_recursive(v)
            return new_dict
        elif isinstance(data, list):
            return [CodecCore._simplify_formats_recursive(i) for i in data]
        return data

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

__version__ = "v102.1"
_BASE_PREFIX = "av_codec"
_CACHE_PREFIX = f"{_BASE_PREFIX}_depth{CodecPre.MAX_DEPTH}"

@functools.lru_cache(maxsize=None)
def _get_cached_pipeline_result():
    return pkg.run_with_meta_check(
        prefix=_CACHE_PREFIX,
        func_pre=CodecPre.produce,
        func_core=CodecCore.process,
        func_post=CodecPost.process,
        context_objects=[CodecPre, CodecCore, CodecPost, CodecFamilyClassifier],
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

def get_contexts() -> Dict[str, Dict]:
    raw_data = get_raw()
    contexts = {}
    contexts['audio'] = raw_data.get('<class av.audio.codeccontext.AudioCodecContext>', {})
    contexts['video'] = raw_data.get('<class av.video.codeccontext.VideoCodecContext>', {})
    contexts['subtitle'] = raw_data.get('<class av.subtitles.codeccontext.SubtitleCodecContext>', {})
    return contexts

def get_total_context_count() -> int:
    contexts = get_contexts()
    return sum(len(v) for v in contexts.values())

def main():
    print(f"\n{'='*60}\n🚀 AV Codecs Detector {__version__}\n{'='*60}")
    data, meta, is_updated = _get_cached_pipeline_result()
    codecs = data.get("cleaned", {})

    stats = {
        "总计": len(codecs), "编码": sum(1 for v in codecs.values() if v.get("is_encoder")),
        "解码": sum(1 for v in codecs.values() if v.get("is_decoder")), "视频": sum(1 for v in codecs.values() if v.get("type") == "video"),
        "音频": sum(1 for v in codecs.values() if v.get("type") == "audio"), "字幕": sum(1 for v in codecs.values() if v.get("type") == "subtitle"),
        "家族": len(data.get("families", {})), 
        "上下文": get_total_context_count() 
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
