#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OIO 基础模块：结构探测器与数据清洗 v68.36
- [CORE] 提供深度对象结构扫描 与 Schema 推断
- [CORE] 提供通用数据清洗工具
- [ARCH] L0 级纯计算工具，不依赖任何 OIO 业务模块
- [OPT] 性能优化：统一容器类型检查
- [FIX] 修复 raw data 提取时的递归调用错误
- [NEW] 支持 __slots__ 类的属性扫描
- [REFACTOR] 重构：统一扫描引擎，消除重复逻辑
"""

import re
import sys
import inspect
from typing import Any, Set, Dict, List, Optional, Union, Tuple
from enum import Enum, EnumMeta
from collections import defaultdict

from .common_utils import SIMPLE_TYPE, clean_nulls

# 模块版本号
__version__ = "v68.36"

# 标准化接口暴露
__all__ = ["Destructor", "clean_nulls"]

# 性能优化：容器类型映射表
_CONTAINER_TYPES = {
    list: "list",
    tuple: "tuple",
    set: "set",
    frozenset: "frozenset"
}


class Destructor:
    """
    通用结构探测器 (OIO 生态系统核心组件)
    """
    
    def __init__(self, max_depth: int = 5):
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

    # --- 基础工具方法 ---

    def _is_custom_class(self, obj: Any) -> bool:
        """判断是否为自定义类对象"""
        if type(obj) in SIMPLE_TYPE: return False
        if isinstance(obj, (list, tuple, dict, set, frozenset)): return False
        return type(obj).__module__ != 'builtins'

    def _print_error(self, msg: str, obj: Any):
        """打印扫描错误信息"""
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
        print(f"  [!] {msg}")

    def _dedup_warn(self, key: str, msg: str):
        """去重警告打印"""
        if key in self._warned_types: return
        self._warned_types.add(key)
        self._print_warn(msg)

    def _get_path_str(self) -> str:
        return ".".join(self._path_stack) if self._path_stack else "root"

    def _get_scannable_attrs(self, obj: Any) -> List[str]:
        """
        获取可扫描的属性列表
        支持 __dict__ 和 __slots__，优先使用 __dict__ 以获取动态属性
        """
        # 1. 尝试从 __dict__ 获取 (常规对象)
        if hasattr(obj, '__dict__'):
            return [k for k in obj.__dict__ if not k.startswith('_')]

        # 2. 尝试从 __slots__ 获取 (节省内存的对象)
        # 需要遍历 MRO (Method Resolution Order) 以获取所有父类的 slots
        if hasattr(type(obj), '__slots__'):
            attrs = set()
            for cls in type(obj).__mro__:
                if hasattr(cls, '__slots__'):
                    for slot in cls.__slots__:
                        if not slot.startswith('_'):
                            attrs.add(slot)
            return list(attrs)

        # 3. 后备方案：使用 dir() (适用于类、枚举、特殊对象)
        return [k for k in dir(obj) if not k.startswith('_')]

    def _ensure_json_serializable(self, obj: Any) -> Any:
        """确保对象是 JSON 可序列化的"""
        if obj is None:
            return None
        if isinstance(obj, (str, int, float, bool)):
            return obj
        if isinstance(obj, set):
            return list(obj)
        if isinstance(obj, frozenset):
            return list(obj)
        if isinstance(obj, tuple):
            return list(obj)
        if isinstance(obj, dict):
            return {k: self._ensure_json_serializable(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._ensure_json_serializable(item) for item in obj]
        if isinstance(obj, bytes):
            try:
                return obj.decode('utf-8', errors='ignore')
            except:
                return str(obj)
        # 其他不可序列化的对象转换为字符串
        try:
            return str(obj)
        except:
            return self._generate_mark("Unserializable", obj)

    def _generate_mark(self, mark_type: str, obj: Any, custom_content: Optional[str] = None) -> str:
        """
        生成统一的标记字符串
        :param mark_type: 标记类型 ('class', 'Circle', 'RootRef', 'MaxDepth', 'Specify', 'Exception', 'Opaque', 'Key', 'Unserializable')
        :param obj: 相关对象
        :param custom_content: 自定义内容（可选）
        :return: 标记字符串
        """
        if mark_type == 'class':
            # 生成 <class Module.ClassName> 格式
            cls = type(obj)
            module_name = cls.__module__
            class_name = cls.__name__
            if module_name == 'builtins':
                return f"<class {class_name}>"
            return f"<class {module_name}.{class_name}>"
        elif mark_type == 'Key':
            # 生成 <Key TypeName> 格式
            return f"<Key_{custom_content or type(obj).__name__}>"
        elif mark_type == 'Unserializable':
            # 生成 <Unserializable TypeName> 格式
            return f"<Unserializable {custom_content or type(obj).__name__}>"
        else:
            # 生成 <Type TypeName> 格式 (Circle, RootRef, MaxDepth, Specify, Exception, Opaque)
            type_name = type(obj).__name__
            return f"<{mark_type} {type_name}>"

    def _get_full_type_str(self, obj: Any) -> str:
        """获取对象的完整类型字符串"""
        return self._generate_mark('class', obj)

    def _check_common_blocks(self, obj: Any, depth: int, skip_types: List[str], 
                            is_attribute: bool = False) -> Optional[Tuple[str, Any]]:
        """
        检查通用阻断条件
        :return: (schema_result, raw_result) 或 None
        """
        t_obj = type(obj)
        t_name = t_obj.__name__
        obj_id = id(obj)

        blocking_type = None

        # 循环引用检查
        if obj_id in self._visited_ids: 
            blocking_type = "Circle"

        # 根引用检查
        elif depth > 0 and obj_id == self._root_id:
            blocking_type = "RootRef"
            self._dedup_warn(f"RootRef-{self._root_type}", f"Root instance detected")

        # 深度检查
        elif depth > self.max_depth: 
            blocking_type = "MaxDepth"
            self._dedup_warn(f"Depth-{t_name}", f"MaxDepth({self.max_depth}) triggered by [{t_name}]")

        # 类型循环检查
        elif self._is_custom_class(obj) and depth > 0 and t_name in self._type_stack:
            blocking_type = "Circle"
            self._dedup_warn(f"TypeLoop-{t_name}", f"Type recursion detected")

        # 类型终止检查
        elif depth > 0 and any(t in t_name for t in skip_types) and not is_attribute:
            blocking_type = "Specify"

        # 统一返回
        if blocking_type:
            return self._generate_mark(blocking_type, obj), obj
        else:
            return None

    def _should_block_attribute(self, attr_name: str, attr_value: Any, 
                            skip_keys: Set[str], skip_types: List[str]) -> Optional[Tuple[str, Any]]:
        """
        检查属性是否应该被阻断
        :return: (schema_result, raw_result) 或 None
        """
        # 键名阻断
        if attr_name in skip_keys:
            return self._generate_mark("Specify", attr_value), attr_value

        # 类型阻断
        val_type_name = type(attr_value).__name__
        if any(t in val_type_name for t in skip_types):
            return self._generate_mark("Specify", attr_value), attr_value

        return None

    # --- 核心分析接口 ---

    @staticmethod
    def get_schema(analysis_result: Dict[str, Any], type_name: Optional[str] = None) -> Union[Dict[str, Any], None]:
        structures = analysis_result.get('structure', {})
        if type_name is None: return structures
        for key in structures.keys():
            if type_name in key: return structures[key]
        return None

    @staticmethod
    def get_raw_data(analysis_result: Dict[str, Any], type_name: Optional[str] = None) -> Union[Dict[int, Dict], Dict[str, Dict[int, Dict]], None]:
        raw_data_map = analysis_result.get('raw_data', {})
        if type_name is None: return raw_data_map
        for key in raw_data_map.keys():
            if type_name in key: return raw_data_map[key]
        return None

    def run_analysis(self, samples: List[Any], 
                     skip_types: Optional[List[str]] = None,
                     skip_keys: Optional[Set[str]] = None,
                     convert_terminations_to_str: bool = False) -> Dict[str, Any]:
        """[核心接口] 执行批量结构分析"""
        skip_types = skip_types or []
        skip_keys = skip_keys or set()
        if not samples: return {"structure": {}, "raw_data": {}}

        samples_by_type = defaultdict(list)
        for sample in samples:
            type_str = self._get_full_type_str(sample)
            samples_by_type[type_str].append(sample)

        results = {"structure": {}, "raw_data": {}}
        print(f"  🧪 正在分析 {len(samples_by_type)} 种不同的类型结构...")

        for type_str, type_samples in samples_by_type.items():
            self._warned_types.clear()
            self._seen_errors.clear()
            self._seen_opaque.clear()

            merged_schema = {}
            type_raw_map: Dict[int, Dict] = {} 

            for sample_idx, sample in enumerate(type_samples):
                self._visited_ids = set()
                self._path_stack = []
                self._type_stack = [] 
                self._root_id = id(sample)
                self._root_type = type(sample).__name__
                
                schema_result, raw_result = self._unified_scan_engine(
                    sample, depth=0, skip_types=skip_types, skip_keys=skip_keys,
                    convert_terminations_to_str=convert_terminations_to_str
                )

                if schema_result: merged_schema = self._merge_schemas(merged_schema, schema_result)
                type_raw_map[sample_idx] = raw_result

            if merged_schema:
                results["structure"][type_str] = merged_schema
                results["raw_data"][type_str] = type_raw_map

        return results

    def _scan_sequence_schema(self, obj: Any, seq_type: str, depth: int, 
                              skip_types: List[str], skip_keys: Set[str],
                              convert_terminations_to_str: bool) -> Dict[str, Any]:
        """扫描序列 的 Schema"""
        if not obj: return {"$type": seq_type, "$items": None}
        item_schemas = []
        for item in iter(obj):
            schema, _ = self._unified_scan_engine(item, depth + 1, skip_types, skip_keys, convert_terminations_to_str)
            if schema: item_schemas.append(schema)
        
        if not item_schemas: return {"$type": seq_type, "$items": None}
        merged_item = item_schemas[0]
        for s in item_schemas[1:]: merged_item = self._merge_schemas(merged_item, s)
        return {"$type": seq_type, "$items": merged_item}

    def _extract_sequence_raw(self, obj: Any, depth: int, 
                              skip_keys: Set[str], skip_types: List[str]) -> List[Any]:
        """提取序列 的原始数据"""
        result = []
        for item in iter(obj):
            _, raw = self._unified_scan_engine(item, depth + 1, skip_types, skip_keys)
            # 确保 set 和 frozenset 转换为 list
            if isinstance(raw, set):
                result.append(list(raw))
            elif isinstance(raw, frozenset):
                result.append(list(raw))
            elif isinstance(raw, tuple):
                result.append(list(raw))
            else:
                result.append(raw)
        return result

    def _unified_scan_engine(self, obj: Any, depth: int,
                        skip_types: List[str], skip_keys: Set[str],
                        convert_terminations_to_str: bool = False) -> Tuple[Union[str, Dict, None], Any]:
        """
        统一扫描引擎：同时生成 Schema 和 Raw Data
        :return: (schema_result, raw_result)
        """
        # 1. 阻断检查
        block_result = self._check_common_blocks(obj, depth, skip_types)
        if block_result is not None:
            return block_result

        t_obj = type(obj)
        t_name = t_obj.__name__

        # 2. 基础类型处理
        if obj is None: 
            return None, None

        if isinstance(obj, Enum):
            val_schema, val_raw = self._unified_scan_engine(obj.value, depth+1, skip_types, skip_keys, convert_terminations_to_str)
            schema_result = {"$type": "Enum", "$value": val_schema}
            raw_result = obj.name
            return schema_result, raw_result

        if isinstance(obj, SIMPLE_TYPE): 
            return t_name, obj

        # 3. 字典处理 - 将字典视为对象来处理，键值对类似属性
        if isinstance(obj, dict):
            if not obj: 
                return {"$type": "dict", "$values": None}, {}

            schema_dict, raw_dict = {}, {}
            scan_error = False

            # 将字典的键值对视为属性来处理
            for key, val in obj.items():
                try:
                    # 将键视为属性名
                    if isinstance(key, (str, int, float, bool)):
                        attr_name = str(key)
                    else:
                        attr_name = self._generate_mark("Key", key)  # [FIX] 使用统一标记

                    # 属性阻断检查
                    attr_block = self._should_block_attribute(attr_name, val, skip_keys, skip_types)
                    if attr_block is not None:
                        schema_dict[attr_name] = attr_block[0]
                        raw_dict[attr_name] = attr_block[1]
                        continue

                    # 属性值阻断检查
                    val_block = self._check_common_blocks(val, depth+1, skip_types, is_attribute=True)
                    if val_block is not None:
                        schema_dict[attr_name] = val_block[0]
                        raw_dict[attr_name] = val_block[1]
                        continue

                    # 递归处理属性值（字典值）
                    attr_schema, attr_raw = self._unified_scan_engine(val, depth+1, skip_types, skip_keys, convert_terminations_to_str)

                    if attr_schema is not None: schema_dict[attr_name] = attr_schema
                    if attr_raw is not None: raw_dict[attr_name] = attr_raw

                except Exception:
                    scan_error = True
                    continue

            # 处理结果
            if schema_dict or raw_dict:
                return schema_dict, raw_dict

            if scan_error:
                return self._generate_mark("Exception", obj), self._get_full_type_str(obj)  # [FIX] 使用统一标记
            else:
                # 空字典
                return {"$type": "dict", "$values": None}, {}

        # 4. 序列处理
        container_type = _CONTAINER_TYPES.get(t_obj)
        if container_type:
            if not obj:
                schema_result = {"$type": container_type, "$items": None}
                raw_result = [] 
                return schema_result, raw_result

            item_schemas, item_raws = [], []
            for item in iter(obj):
                item_schema, item_raw = self._unified_scan_engine(item, depth+1, skip_types, skip_keys, convert_terminations_to_str)
                item_schemas.append(item_schema)
                item_raws.append(item_raw)

            # 构建序列 Schema
            if not item_schemas:
                schema_result = {"$type": container_type, "$items": None}
            else:
                merged_item = item_schemas[0]
                for item_schema in item_schemas[1:]:
                    merged_item = self._merge_schemas(merged_item, item_schema)
                schema_result = {"$type": container_type, "$items": merged_item}

            # 构建 Raw 结果
            raw_result = item_raws

            return schema_result, raw_result

        # 5. 对象处理
        is_class = inspect.isclass(obj)
        is_custom = self._is_custom_class(obj)
        obj_id = id(obj)

        if is_custom: self._type_stack.append(t_name)
        self._visited_ids.add(obj_id)

        try:
            if is_class and issubclass(obj, Enum):
                _, raw_members = self._unified_scan_engine(obj.__members__, depth+1, skip_types, skip_keys, convert_terminations_to_str)
                schema_result = {"$type": "enum_class"}
                raw_result = list(obj.__members__.keys())
                return schema_result, raw_result

            # 使用统一的属性获取方法
            attrs = self._get_scannable_attrs(obj)
            schema_dict, raw_dict = {}, {}
            scan_error = False

            for attr in attrs:
                try:
                    val = getattr(obj, attr)
                    if callable(val): continue

                    # 属性阻断检查
                    attr_block = self._should_block_attribute(attr, val, skip_keys, skip_types)
                    if attr_block is not None:
                        schema_dict[attr] = attr_block[0]
                        raw_dict[attr] = attr_block[1]
                        continue

                    # 属性值阻断检查
                    val_block = self._check_common_blocks(val, depth+1, skip_types, is_attribute=True)
                    if val_block is not None:
                        schema_dict[attr] = val_block[0]
                        raw_dict[attr] = val_block[1]
                        continue

                    # 递归处理属性值
                    attr_schema, attr_raw = self._unified_scan_engine(val, depth+1, skip_types, skip_keys, convert_terminations_to_str)

                    if attr_schema is not None: schema_dict[attr] = attr_schema
                    if attr_raw is not None: raw_dict[attr] = attr_raw

                except Exception:
                    scan_error = True
                    continue

            # 处理结果
            if schema_dict or raw_dict:
                # 确保 raw_dict 中的所有值都是 JSON 可序列化的
                final_raw_dict = {}
                for k, v in raw_dict.items():
                    final_raw_dict[k] = self._ensure_json_serializable(v)
                return schema_dict, final_raw_dict

            if scan_error:
                return self._generate_mark("Exception", obj), self._get_full_type_str(obj)  # [FIX] 使用统一标记
            elif is_class:
                return self._get_full_type_str(obj), self._get_full_type_str(obj)  # [FIX] class 使用统一标记
            else:
                if t_name not in self._seen_opaque:
                    self._seen_opaque.add(t_name)
                    self._print_warn(f"Opaque object detected: {t_name} (No attributes)")
                return self._generate_mark("Opaque", obj), self._get_full_type_str(obj)  # [FIX] 使用统一标记

        finally:
            if obj_id in self._visited_ids: self._visited_ids.remove(obj_id)
            if is_custom: self._type_stack.pop()

    def _deep_scan(self, obj: Any, depth: int, 
                   skip_types: List[str], skip_keys: Set[str],
                   convert_terminations_to_str: bool) -> Union[str, Dict, None]:
        """内部递归扫描逻辑：生成 Schema"""
        schema_result, _ = self._unified_scan_engine(obj, depth, skip_types, skip_keys, convert_terminations_to_str)
        return schema_result

    def _extract_raw_recursive(self, obj: Any, depth: int, skip_keys: Set[str], 
                              skip_types: List[str]) -> Any:
        """内部递归提取逻辑：生成原始数据"""
        _, raw_result = self._unified_scan_engine(obj, depth, skip_types, skip_keys)
        # 确保返回值是 JSON 可序列化的
        return self._ensure_json_serializable(raw_result)

    def _safe_extract(self, obj: Any, skip_keys: Set[str]) -> Dict:
        """降级提取：当深度超限或出错时，只提取简单属性"""
        res = {}
        for attr in dir(obj):
            if attr.startswith('_') or attr in skip_keys: continue
            try:
                val = getattr(obj, attr)
                if callable(val): continue
                if isinstance(val, SIMPLE_TYPE): 
                    res[attr] = val
                else: 
                    res[attr] = str(val)
            except: pass
        return res if res else {"$type": self._get_full_type_str(obj)}

    def _parse_type_str(self, type_str: Optional[str]) -> Set[Optional[str]]:
        """解析类型字符串为集合 (用于 Merge Schema)"""
        if type_str is None: return {None}
        if not isinstance(type_str, str): return {type_str}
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


if __name__ == "__main__":
    print(f"OIO Structure Probe {__version__}")