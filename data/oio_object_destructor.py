#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OIO 基础模块：结构探测器与数据清洗 v68.33
- [CORE] 提供深度对象结构扫描 与 Schema 推断
- [CORE] 提供通用数据清洗工具 (clean_nulls)
- [ARCH] L0 级纯计算工具，不依赖任何 OIO 业务模块，确保零循环依赖
"""

import re
import sys
import inspect
from typing import Any, Set, Dict, List, Optional, Union
from enum import Enum, EnumMeta
from collections import defaultdict

# 模块版本号
__version__ = "v68.33"

# 标准化接口暴露
__all__ = ["Destructor", "clean_nulls"]

_SIMPLE_TYPE = (str, int, float, complex, bool, bytes, type(None))

class Destructor:
    """
    通用结构探测器 (OIO 生态系统核心组件)
    
    职责：
    1. 深度扫描任意 Python 对象的属性结构
    2. 自动推断数据 Schema (处理 Union, List 等复杂类型)
    3. 提取原始快照数据
    4. 处理循环引用、最大深度限制等边界情况
    """
    
    def __init__(self, max_depth: int = 5):
        """
        初始化探测器
        
        :param max_depth: 最大递归深度，防止无限递归
        """
        self.max_depth = max_depth
        self._visited_ids: Set[int] = set()
        self._path_stack: List[str] = []
        self._type_stack: List[str] = []
        self._root_id: Optional[int] = None
        self._root_type: Optional[str] = None
        
        # 去重与调试辅助集合
        self._warned_types: Set[str] = set() 
        self._seen_errors: Set[str] = set()
        self._seen_opaque: Set[str] = set() 
        self._debug_printed: Set[str] = set() 

    def _get_full_type_str(self, obj: Any) -> str:
        """获取对象的完整类型字符串 (包含模块名)"""
        cls = type(obj)
        module_name = cls.__module__
        class_name = cls.__name__
        if module_name == 'builtins':
            return f"<class {class_name}>"
        else:
            return f"<class {module_name}.{class_name}>"

    def _is_custom_class(self, obj: Any) -> bool:
        """判断是否为自定义类对象 (非内置类型)"""
        if type(obj) in _SIMPLE_TYPE: return False
        if isinstance(obj, (list, tuple, dict, set, frozenset)): return False
        return type(obj).__module__ != 'builtins'

    def _print_error(self, msg: str, obj: Any):
        """打印扫描错误信息 (去重)"""
        if obj is None: return
        obj_type = type(obj)
        type_str = str(obj_type)
        obj_repr = str(obj)
        preview = (obj_repr[:100] + '...') if len(obj_repr) > 100 else obj_repr
        err_key = f"{obj_type.__name__}"
        if err_key not in self._seen_errors:
            self._seen_errors.add(err_key)
            print(f"  [❌ Unhandled Object] {msg}")
            print(f"     Type: {type_str}")
            print(f"     Value: {preview}")

    def _print_warn(self, msg: str):
        """打印警告信息"""
        print(f"  [!] {msg}")

    def _get_path_str(self) -> str:
        """获取当前扫描路径的字符串表示"""
        return ".".join(self._path_stack) if self._path_stack else "root"

    @staticmethod
    def get_schema(analysis_result: Dict[str, Any], type_name: Optional[str] = None) -> Union[Dict[str, Any], None]:
        """
        从分析结果中提取指定类型的 Schema
        
        :param analysis_result: run_analysis 的返回结果
        :param type_name: 类型名称 (如 'Codec')，为 None 时返回所有
        """
        structures = analysis_result.get('structure', {})
        if type_name is None: return structures
        for key in structures.keys():
            if type_name in key: return structures[key]
        return None

    @staticmethod
    def get_raw_data(analysis_result: Dict[str, Any], type_name: Optional[str] = None) -> Union[Dict[int, Dict], Dict[str, Dict[int, Dict]], None]:
        """
        从分析结果中提取指定类型的原始数据
        
        :param analysis_result: run_analysis 的返回结果
        :param type_name: 类型名称，为 None 时返回所有
        """
        raw_data_map = analysis_result.get('raw_data', {})
        if type_name is None: return raw_data_map
        for key in raw_data_map.keys():
            if type_name in key: return raw_data_map[key]
        return None

    def _scan_sequence_schema(self, obj: Any, type_name: str, depth: int, 
                              terminate_types: List[str], skip_keys: Set[str],
                              convert_terminations_to_str: bool) -> Dict[str, Any]:
        """扫描序列 (list/tuple/set) 的 Schema"""
        if not obj: return {"$type": type_name, "$items": None}
        item_schemas = []
        for item in iter(obj):
            item_schema = self._deep_scan(item, depth + 1, terminate_types, skip_keys, convert_terminations_to_str)
            if item_schema: item_schemas.append(item_schema)
        if not item_schemas: return {"$type": type_name, "$items": None}
        merged_item = item_schemas[0]
        for s in item_schemas[1:]: merged_item = self._merge_schemas(merged_item, s)
        return {"$type": type_name, "$items": merged_item}

    def _extract_sequence_raw(self, obj: Any, depth: int, 
                              skip_keys: Set[str], terminate_types: List[str]) -> List[Any]:
        """提取序列 (list/tuple/set) 的原始数据"""
        result = []
        for item in iter(obj):
            try:
                result.append(self._extract_raw_recursive(item, depth + 1, skip_keys, terminate_types))
            except: pass
        return result

    def run_analysis(self, samples: List[Any], 
                     terminate_types: Optional[List[str]] = None,
                     skip_keys: Optional[Set[str]] = None,
                     convert_terminations_to_str: bool = False) -> Dict[str, Any]:
        """
        [核心接口] 执行批量结构分析
        
        :param samples: 待分析的对象列表
        :param terminate_types: 遇到这些类型名称时停止深度扫描
        :param skip_keys: 扫描对象属性时跳过的属性名
        :param convert_terminations_to_str: 是否将终止类型转换为字符串
        :return: 包含 'structure' (Schema) 和 'raw_data' (原始数据) 的字典
        """
        terminate_types = terminate_types or []
        skip_keys = skip_keys or set()
        if not samples: return {"structure": {}, "raw_data": {}}

        samples_by_type = defaultdict(list)
        for sample in samples:
            type_str = self._get_full_type_str(sample)
            samples_by_type[type_str].append(sample)

        results = {"structure": {}, "raw_data": {}}
        print(f"  🧪 正在分析 {len(samples_by_type)} 种不同的类型结构...")

        for type_str, type_samples in samples_by_type.items():
            # 重置扫描状态
            self._warned_types.clear()
            self._seen_errors.clear()
            self._seen_opaque.clear()
            self._debug_printed.clear()
            
            merged_schema = {}
            type_raw_map: Dict[int, Dict] = {} 
            
            for sample_idx, sample in enumerate(type_samples):
                self._visited_ids = set()
                self._path_stack = []
                self._type_stack = [] 
                
                self._root_id = id(sample)
                self._root_type = type(sample).__name__
                
                curr_schema = self._deep_scan(sample, depth=0, 
                                              terminate_types=terminate_types, 
                                              skip_keys=skip_keys,
                                              convert_terminations_to_str=convert_terminations_to_str)
                if curr_schema: merged_schema = self._merge_schemas(merged_schema, curr_schema)
                
                type_raw_map[sample_idx] = self._extract_raw_recursive(sample, depth=0, skip_keys=skip_keys, terminate_types=terminate_types)
            
            if merged_schema:
                results["structure"][type_str] = merged_schema
                results["raw_data"][type_str] = type_raw_map

        return results

    def infer_structure(self, samples: List[Any], 
                        terminate_types: Optional[List[str]] = None,
                        skip_keys: Optional[Set[str]] = None,
                        convert_terminations_to_str: bool = False) -> Dict:
        """[废弃] 仅保留 run_analysis 作为统一入口，此方法保留以防兼容性风险"""
        terminate_types = terminate_types or []
        skip_keys = skip_keys or set()
        all_schemas = []
        for sample in samples:
            self._visited_ids = set()
            self._path_stack = []
            self._type_stack = []
            self._seen_errors.clear()
            self._seen_opaque.clear()
            self._debug_printed.clear()
            schema = self._deep_scan(sample, depth=0, 
                                     terminate_types=terminate_types, 
                                     skip_keys=skip_keys,
                                     convert_terminations_to_str=convert_terminations_to_str)
            if schema: all_schemas.append(schema)
        if not all_schemas: return {}
        final_schema = all_schemas[0]
        for schema in all_schemas[1:]: final_schema = self._merge_schemas(final_schema, schema)
        return final_schema

    def _extract_batch_raw_data(self, samples: List[Any], skip_keys: Set[str], terminate_types: List[str]) -> Dict[int, Dict]:
        """[废弃] 批量提取接口已整合进 run_analysis"""
        return {}

    def _deep_scan(self, obj: Any, depth: int, 
                   terminate_types: List[str], skip_keys: Set[str],
                   convert_terminations_to_str: bool) -> Union[str, Dict, None]:
        """内部递归扫描逻辑：生成 Schema"""
        t_obj = type(obj)
        t_name = t_obj.__name__
        t_mod = t_obj.__module__
        
        if depth > self.max_depth: return f"<MaxDepth {t_name}>"
        if obj is None: return None
        
        # 修正 1: 优先判断枚举
        if isinstance(obj, Enum):
            val_schema = self._deep_scan(obj.value, depth+1, terminate_types, skip_keys, convert_terminations_to_str)
            return {"$type": "Enum", "$value": val_schema}
        
        if isinstance(obj, _SIMPLE_TYPE): return t_name
        
        # 容器处理
        if isinstance(obj, (list, tuple)):
            seq_type = "list" if isinstance(obj, list) else "tuple"
            return self._scan_sequence_schema(obj, seq_type, depth, terminate_types, skip_keys, convert_terminations_to_str)
        if isinstance(obj, (set, frozenset)):
            set_type = "set" if isinstance(obj, set) else "frozenset"
            return self._scan_sequence_schema(obj, set_type, depth, terminate_types, skip_keys, convert_terminations_to_str)
        if isinstance(obj, dict):
            if not obj: return {"$type": "dict", "$values": None}
            key_schemas, value_schemas = [], []
            for key, val in obj.items():
                if isinstance(key, str) and key.startswith('_'): continue
                key_schema = self._deep_scan(key, depth+1, terminate_types, skip_keys, convert_terminations_to_str)
                val_schema = self._deep_scan(val, depth+1, terminate_types, skip_keys, convert_terminations_to_str)
                if key_schema: key_schemas.append(key_schema)
                if val_schema: value_schemas.append(val_schema)
            if not value_schemas: return {"$type": "dict", "$values": None}
            else:
                merged_key = key_schemas[0] if key_schemas else "unknown"
                for k in key_schemas[1:]: merged_key = self._merge_schemas(merged_key, k)
                merged_val = value_schemas[0]
                for v in value_schemas[1:]: merged_val = self._merge_schemas(merged_val, v)
                return {"$type": "dict", "$keys": merged_key, "$values": merged_val}

        # 对象与类
        full_type_str = self._get_full_type_str(obj)
        is_class = inspect.isclass(obj)
        is_custom = self._is_custom_class(obj)
        
        matched_terminator = next((t for t in terminate_types if t in t_name), None) if depth > 0 else None
        if matched_terminator: return f"<Specify {t_name}>"
        
        obj_id = id(obj)
        if obj_id in self._visited_ids: return f"<Circle {t_name}>"
        
        if is_custom and depth > 0 and t_name in self._type_stack:
            if f"TypeLoop-Schema-{t_name}" not in self._warned_types:
                self._warned_types.add(f"TypeLoop-Schema-{t_name}")
                self._print_warn(f"Type recursion detected in SCHEMA: {t_name}")
            return f"<Circle {t_name}>"

        if is_custom: self._type_stack.append(t_name)
        self._visited_ids.add(obj_id)
        
        scan_error = False
        try:
            schema = {}
            if is_class and issubclass(obj, Enum):
                schema = self._deep_scan(obj.__members__, depth+1, terminate_types, skip_keys, convert_terminations_to_str)
                if schema: schema["$type"] = "enum_class"
                return schema

            for attr in dir(obj):
                if attr.startswith('_') or attr in skip_keys: continue
                try:
                    val = getattr(obj, attr)
                    if callable(val): continue
                    val_schema = self._deep_scan(val, depth+1, terminate_types, skip_keys, convert_terminations_to_str)
                    if val_schema: schema[attr] = val_schema
                except Exception:
                    scan_error = True
                    continue
            
            if schema: return schema
            if scan_error:
                self._print_error(f"Scanning failed for object at path {self._get_path_str()}", obj)
                return f"<Exception {t_name}>"
            elif is_class:
                return full_type_str
            else:
                if t_name not in self._seen_opaque:
                    self._seen_opaque.add(t_name)
                    self._print_warn(f"Opaque object detected: {t_name} (No attributes)")
                return f"<Opaque {t_name}>"
        finally:
            if obj_id in self._visited_ids: self._visited_ids.remove(obj_id)
            if is_custom: self._type_stack.pop()

    def _extract_raw_recursive(self, obj: Any, depth: int, skip_keys: Set[str], terminate_types: List[str]) -> Any:
        """内部递归提取逻辑：生成原始数据"""
        if obj is None: return None
        
        # 修正 2: Raw Data 中也优先判断枚举
        if isinstance(obj, Enum): return obj.name
        
        if type(obj) in _SIMPLE_TYPE: return obj
        
        t_name = type(obj).__name__
        obj_id = id(obj)
        path_str = self._get_path_str()
        is_custom = self._is_custom_class(obj)
        is_class = inspect.isclass(obj)

        if depth > self.max_depth:
            if f"Depth-{t_name}" not in self._warned_types:
                self._warned_types.add(f"Depth-{t_name}")
                self._print_warn(f"MaxDepth({self.max_depth}) triggered by [{t_name}]")
            return self._safe_extract(obj, skip_keys)
        if depth > 0 and obj_id == self._root_id:
            if f"RootRef-{self._root_type}" not in self._warned_types:
                self._warned_types.add(f"RootRef-{self._root_type}")
                self._print_warn(f"Root instance detected at [{path_str}] -> Blocking self-reference.")
            return str(obj)
        
        if is_custom and depth > 0 and t_name in self._type_stack:
            if f"TypeLoop-Raw-{t_name}" not in self._warned_types:
                self._warned_types.add(f"TypeLoop-Raw-{t_name}")
                self._print_warn(f"Type recursion detected in RAW: {t_name}")
            return str(obj)

        if obj_id in self._visited_ids:
            if f"IdLoop-{obj_id}" not in self._warned_types:
                self._warned_types.add(f"IdLoop-{obj_id}")
                self._print_warn(f"SameID recursion detected at [{path_str}]")
            return str(obj)

        is_terminated = any(t in t_name for t in terminate_types) if depth > 0 and terminate_types else False
        if is_terminated:
            if f"Term-{t_name}" not in self._warned_types:
                self._warned_types.add(f"Term-{t_name}")
                self._print_warn(f"Terminated by keyword at [{path_str}]")
            return str(obj)

        if is_custom: self._type_stack.append(t_name)
        self._visited_ids.add(obj_id)

        scan_error = False
        try:
            if isinstance(obj, (list, tuple, set, frozenset)):
                return self._extract_sequence_raw(obj, depth, skip_keys, terminate_types)
            if isinstance(obj, dict):
                result = {}
                for key, val in obj.items():
                    if isinstance(key, str) and key.startswith('_'): continue
                    try:
                        str_key = str(key)
                        self._path_stack.append(str_key)
                        val_res = self._extract_raw_recursive(val, depth+1, skip_keys, terminate_types)
                        self._path_stack.pop()
                        result[str_key] = val_res
                    except: pass
                return result
            
            if is_class and issubclass(obj, Enum): return list(obj.__members__.keys())

            result = {}
            for attr in dir(obj):
                if attr.startswith('_') or attr in skip_keys: continue
                try:
                    val = getattr(obj, attr)
                    if callable(val): continue
                    self._path_stack.append(attr)
                    val_res = self._extract_raw_recursive(val, depth+1, skip_keys, terminate_types)
                    self._path_stack.pop()
                    result[attr] = val_res
                except Exception:
                    scan_error = True
                    continue
            
            if result: return result
            if is_class: return str(obj)
            else:
                if t_name not in self._seen_opaque:
                    self._seen_opaque.add(t_name)
                    self._print_warn(f"Opaque object detected: {t_name} (No attributes)")
                return f"<Opaque {t_name}>"
        finally:
            if obj_id in self._visited_ids: self._visited_ids.remove(obj_id)
            if is_custom: self._type_stack.pop()

    def _safe_extract(self, obj: Any, skip_keys: Set[str]) -> Dict:
        """降级提取：当深度超限或出错时，只提取简单属性"""
        res = {}
        for attr in dir(obj):
            if attr.startswith('_') or attr in skip_keys: continue
            try:
                val = getattr(obj, attr)
                if callable(val): continue
                if isinstance(val, _SIMPLE_TYPE): res[attr] = val
                else: res[attr] = str(val)
            except: pass
        return res if res else {"$type": self._get_full_type_str(obj)}

    def _parse_type_str(self, type_str: Optional[str]) -> Set[Optional[str]]:
        """解析类型字符串为集合 (用于 Merge Schema)"""
        if type_str is None: return {None}
        if not isinstance(type_str, str): return {type_str}
        # 修正 3: 修复缺失的冒号
        if type_str.startswith("<class"): return {type_str}
        if type_str.startswith("List["):
            inner = type_str[5:-1]
            inner_types = self._parse_type_str(inner)
            return {f"List[{t}]" for t in inner_types}
        if type_str.startswith("Union["):
            content = type_str[6:-1]
            parts, balance, current = [], 0, []
            for char in content:
                if char == '[': balance += 1
                elif char == ']': balance -= 1
                elif char == ',' and balance == 0:
                    parts.append(''.join(current).strip())
                    current = []
                else: current.append(char)
            parts.append(''.join(current).strip())
            s = set()
            for p in parts: s.update(self._parse_type_str(p))
            return s
        return {type_str}

    def _merge_type_strings(self, t1: Optional[str], t2: Optional[str]) -> Optional[str]:
        """合并两个类型字符串 (处理 Union)"""
        if t1 is None: return t2
        if t2 is None: return t1
        if isinstance(t1, str) and t1.startswith("<") and t1.endswith(">"): return t1
        if isinstance(t2, str) and t2.startswith("<") and t2.endswith(">"): return t2
        
        s1 = self._parse_type_str(t1)
        s2 = self._parse_type_str(t2)
        s3 = s1 | s2
        actual_types = {t for t in s3 if t is not None and t != "NoneType"}
        if not actual_types: return None
        list_items, non_list = [], set()
        for t in actual_types:
            if isinstance(t, str) and t.startswith("List["):
                match = re.match(r'List\[(.*)\]$', t)
                if match: list_items.append(match.group(1))
            else: non_list.add(t)
        if list_items:
            merged_inner = list_items[0]
            for inner in list_items[1:]: merged_inner = self._merge_type_strings(merged_inner, inner)
            non_list.add("List[" + merged_inner + "]")
        if not non_list: return None
        if len(non_list) == 1: return non_list.pop()
        return "Union[" + ', '.join(sorted(list(non_list))) + "]"

    def _merge_schemas(self, s1: Any, s2: Any) -> Any:
        """递归合并两个 Schema"""
        if s1 is None: return s2
        if s2 is None: return s1
        if isinstance(s1, dict) and isinstance(s2, dict):
            res = {}
            all_keys = set(s1.keys()) | set(s2.keys())
            for k in all_keys: res[k] = self._merge_schemas(s1.get(k), s2.get(k))
            return res
        if isinstance(s1, str) and isinstance(s2, str): return self._merge_type_strings(s1, s2)
        if isinstance(s1, dict) and isinstance(s2, str): return s1
        if isinstance(s1, str) and isinstance(s2, dict): return s2
        return self._merge_type_strings(str(s1), str(s2))

def clean_nulls(val: Any, exceptions: Optional[List[str]] = None) -> Any:
    """
    [通用工具] 清洗无效数据
    
    清理规则：
    - None -> None
    - False -> None
    - 0 (int/float) -> None
    - "" (empty str) -> None
    - [] -> None
    - {} -> None
    
    :param val: 待清洗的值
    :param exceptions: 白名单键名列表，这些键名对应的值不会被清洗
    """
    if val is None: return None
    
    # 清理 False
    if isinstance(val, bool) and not val: return None 
    
    # 清理 0 (int/float)
    if isinstance(val, (int, float)) and val == 0: return None
    
    # 清理 "" (str)
    if isinstance(val, str) and not val: return None
    
    # 清理空容器
    if isinstance(val, (list, dict)): 
        if not val: return None    
        
    if isinstance(val, _SIMPLE_TYPE): return val    
    
    if isinstance(val, list):
        new_list = [clean_nulls(x) for x in val]
        new_list = [x for x in new_list if x is not None]
        return new_list if new_list else None
        
    if isinstance(val, dict):
        new_dict = {}
        for k, v in val.items():
            # 检查白名单
            if exceptions and k in exceptions:
                new_dict[k] = v
                continue
                
            res = clean_nulls(v, exceptions)
            if res is not None:
                new_dict[k] = res
        return new_dict if new_dict else None
    return val

if __name__ == "__main__":
    print(f"OIO Structure Probe {__version__}")
