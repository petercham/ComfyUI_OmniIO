#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
简易工具：提取 JSON 文件的顶层键 (v1.2 强制输出版)
- 直接打印所有键到控制台
- 直接保存为 text 文件，不询问
"""

import json
import sys
import os

def find_json_file(target_name):
    """智能查找 JSON 文件"""
    # 1. 检查当前工作目录
    current_dir = os.getcwd()
    path = os.path.join(current_dir, target_name)
    if os.path.exists(path):
        return path

    # 2. 检查脚本所在目录
    script_dir = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(script_dir, target_name)
    if os.path.exists(path):
        return path

    # 3. 智能猜测：test -> data
    if script_dir.endswith('test'):
        parent_dir = os.path.dirname(script_dir)
        data_dir = os.path.join(parent_dir, 'data')
        path = os.path.join(data_dir, target_name)
        if os.path.exists(path):
            return path

    return None

def main():
    print(">>> Extract Top Keys Tool v1.2 Started...")
    
    target_name = "container_encoder_mapping_clean.json"
    if len(sys.argv) > 1:
        target_name = sys.argv[1]
        print(f">>> Target specified: {target_name}")
    else:
        print(f">>> Target defaulting to: {target_name}")

    # 查找文件
    found_path = find_json_file(target_name)
    
    if not found_path:
        print(f">>> [ERROR] File not found: {target_name}")
        print(f">>> Current Directory: {os.getcwd()}")
        print(f">>> Script Directory: {os.path.dirname(os.path.abspath(__file__))}")
        return

    print(f">>> Reading: {found_path}")
    
    try:
        with open(found_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        if isinstance(data, dict):
            top_keys = [k for k in data.keys() if not k.startswith('_')]
            print(f">>> Found {len(top_keys)} keys.")
            print(f">>> Printing FULL LIST below:")
            print("=" * 60)
            
            # 直接打印所有键
            for key in sorted(top_keys):
                print(key)
            
            print("=" * 60)
            
            # 保存到文件
            script_dir = os.path.dirname(os.path.abspath(__file__))
            output_file = os.path.join(script_dir, "extracted_keys_list.txt")
            print(f">>> Saving to file: {output_file}")
            
            # 显式写入并捕获错误
            try:
                with open(output_file, 'w', encoding='utf-8') as out_f:
                    for key in sorted(top_keys):
                        out_f.write(f"{key}\n")
                print(f">>> [SUCCESS] File saved! ({len(top_keys)} lines)")
            except IOError as e:
                print(f">>> [ERROR] Failed to write file: {e}")

        else:
            print(f">>> [ERROR] JSON root is not a dictionary.")

    except json.JSONDecodeError as e:
        print(f">>> [ERROR] Invalid JSON: {e}")
    except Exception as e:
        print(f">>> [ERROR] Unknown error: {e}")

if __name__ == "__main__":
    main()
