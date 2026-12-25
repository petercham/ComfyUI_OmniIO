import av
import inspect

def explore_pyav_structure():
    # 1. 首先查看顶层模块和函数
    print("av 顶层重要的属性（不含私有方法）:")
    top_level_items = [x for x in dir(av) if not x.startswith('_')]
    for item in sorted(top_level_items):
        obj = getattr(av, item)
        if inspect.ismodule(obj) or inspect.isclass(obj):
            print(f"  - {item} ({'module' if inspect.ismodule(obj) else 'class'})")

    print("\n" + "="*50)

    # 2. 通过工厂函数获取核心对象实例，再查看其类型和属性
    print("通过 av.open() 创建容器实例后探查:")
    # 您可以尝试打开一个示例视频，或者使用 PyAV 自带的示例
    try:
        # 使用 PyAV 自带的测试视频
        example_video = av.datasets.curated('pexels_time_lapse.mp4')
        container = av.open(example_video)

        # 现在探查这个 container 实例的类
        print(f"容器实例的类型: {type(container)}")
        print(f"所在模块: {container.__class__.__module__}")

        # 查看容器实例的方法和属性
        container_attrs = [x for x in dir(container) if not x.startswith('_')]
        print(f"\nContainer 实例的主要方法和属性 (前10个):")
        for attr in sorted(container_attrs)[:10]:
            print(f"  - {attr}")

        container.close()
    except Exception as e:
        print(f"打开示例视频时出错，改为演示模式: {e}")
        # 即使没有视频文件，也可以说明概念
        print("即使无法实际打开文件，`av.open()` 返回的对象也是 `av.container.Container` 类的实例。")

if __name__ == "__main__":
    explore_pyav_structure()