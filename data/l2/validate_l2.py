#!/usr/bin/env python3
import json
import sys
from pathlib import Path
from jsonschema import validate, ValidationError

def main():
    l2_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("l2_codec_registry_v1.5.0.json")
    schema_path = Path("schemas/l2_schema_v1.5.json")
    
    l2_data = json.loads(l2_path.read_text(encoding="utf-8"))
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    
    try:
        validate(instance=l2_data, schema=schema)
        print("✅ L2 校验通过，符合 V1.5 规范")
        sys.exit(0)
    except ValidationError as e:
        print(f"❌ L2 校验失败: {e.message}")
        print(f"   路径: {' -> '.join(map(str, e.path))}")
        sys.exit(1)

if __name__ == "__main__":
    main()