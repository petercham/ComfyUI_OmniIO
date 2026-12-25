#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 registry.py 提取硬编码字典并生成 JSON 文件
核心特点：不导入任何模块，直接解析源码字符串，绝对避免循环导入
"""

import json
import re
from pathlib import Path
from datetime import datetime

def extract_dict_from_source(file_path: Path, dict_name: str) -> dict:
    """从源文件中提取字典"""
    content = file_path.read_text("utf-8", errors="ignore")
    
    # 查找字典定义
    pattern = rf"^{dict_name}\s*=\s*\{{"  # 匹配 "DICT_NAME = {"
    match = re.search(pattern, content, re.MULTILINE)
    if not match:
        # 尝试宽松匹配
        pattern = rf"{dict_name}\s*=\s*\{{"
        match = re.search(pattern, content)
        if not match:
            raise ValueError(f"找不到字典 '{dict_name}'")
    
    start = match.start()
    depth = 0
    in_string = False
    string_char = None
    escape_next = False
    
    # 从找到的位置开始解析
    for i in range(start, len(content)):
        char = content[i]
        
        if escape_next:
            escape_next = False
            continue
            
        if char == '\\':
            escape_next = True
            continue
        
        # 字符串处理
        if not in_string and char in ('"', "'"):
            in_string = True
            string_char = char
        elif in_string and char == string_char:
            in_string = False
        
        # 括号计数（非字符串状态）
        elif not in_string:
            if char == '{':
                if depth == 0:
                    dict_start = i  # 记录字典开始位置
                depth += 1
            elif char == '}':
                depth -= 1
                if depth == 0:
                    # 找到完整字典
                    dict_source = content[dict_start:i+1]
                    break
    
    if depth != 0:
        raise ValueError(f"字典 '{dict_name}' 括号不匹配")
    
    # 转换 Enum 为可序列化值
    dict_str = dict_source
    
    # MediaType.IMAGE → "image"
    dict_str = re.sub(
        r'MediaType\.(\w+)',
        lambda m: f'"{m.group(1).lower()}"',
        dict_str
    )
    
    # HifiLevel.CONSUMER → 0
    dict_str = re.sub(
        r'HifiLevel\.(\w+)',
        lambda m: str(HIFI_LEVEL_VALUES.get(m.group(1), 0)),
        dict_str
    )
    
    # 安全执行字典表达式
    safe_env = {
        '__builtins__': {
            'True': True, 'False': False, 'None': None,
            'dict': dict, 'list': list, 'tuple': tuple,
        }
    }
    
    try:
        result = eval(dict_str, safe_env)
        return result
    except Exception as e:
        raise ValueError(f"字典求值失败: {e}")

# HifiLevel 值映射（与 models.py 保持一致）
HIFI_LEVEL_VALUES = {
    'CONSUMER': 0,
    'PROFESSIONAL': 1,
    'STUDIO': 2,
    'ARCHIVAL': 3,
    'MASTER': 4
}

def main():
    core_dir = Path(__file__).parent
    registry_path = core_dir / "registry.py"
    
    if not registry_path.exists():
        raise FileNotFoundError(f"找不到 {registry_path}")
    
    output_dir = core_dir / "data"
    output_dir.mkdir(exist_ok=True)
    
    timestamp = datetime.now().strftime("%Y%m%d")
    
    print("📦 提取 CODECS...")
    codecs = extract_dict_from_source(registry_path, "_REGISTERED_CODECS")
    
    codecs_path = output_dir / f"codecs_{timestamp}.json"
    codecs_path.write_text(
        json.dumps(codecs, indent=2, ensure_ascii=False),
        encoding='utf-8'
    )
    print(f"✅ 已保存: {codecs_path} ({len(codecs)} 个)")
    
    print("\n📦 提取 PACKAGE_FORMATS...")
    containers = extract_dict_from_source(registry_path, "_PACKAGING_FORMATS")
    
    containers_path = output_dir / f"package_formats_{timestamp}.json"
    containers_path.write_text(
        json.dumps(containers, indent=2, ensure_ascii=False),
        encoding='utf-8'
    )
    print(f"✅ 已保存: {containers_path} ({len(containers)} 个)")
    
    print("\n📋 后续步骤:")
    print("  1. 重命名 JSON 文件（删除时间戳）")
    print("  2. 备份 registry.py")
    print("  3. 更新 registry.py 导入语句：from .models import")
    print("  4. 删除 registry.py 中的硬编码字典")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        print(f"❌ 失败: {e}")
        traceback.print_exc()
        exit(1)