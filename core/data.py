
from .types import MediaType, HifiLevel


# 延迟导入防循环：
# - 不导入任何其他core子模块
# 编解码器能力注册表
#    type 分为 visual / audio / combo 三种
#    alpha 只有 type 为 visual 的编解码器才需要显示定义。用来区分是否支持透明通道
#    parsed 统一按 (visual_codec, audio_codec) 的元组结构定义
#    hifi 当 type 为 combo 时，显示定义为 vcodec 和 acodec 两者中的较小值
#    dtype 当 type 为 combo 时，不显示定义，即为 None，需要按 vcodec 和 acodec 分别查询
#    licensor 全部显示定义，free 为完全免费，expired 为专利已过期，需要授权的显示定义为授权方名称
#    features 当 type 不是 combo 时，先完整标注编解码器的规范名称/别称，再定义其他内容。
_REGISTERED_CODEC_FAMILIES = {
    # ==================== 图像类视觉编解码器 ====================
    "bmp": {
        "type": "visual",
        "alpha": False,      # 位图格式不支持透明通道
        "parsed": ("bmp", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "licensor": "free",
        "features": "Bitmap，Windows 位图格式（BMP），无压缩 RLE 算法，文件体积大但解码速度极快，适合嵌入式系统和老旧设备。支持 1-bit 到 32-bit 颜色深度，无透明度支持。"
    },
    "exr": {
        "type": "visual",
        "alpha": True,       # OpenEXR 原生支持 alpha 通道
        "parsed": ("exr", None),
        "hifi": HifiLevel.MASTER,
        "dtype": ["float16", "float32"],
        "licensor": "free",
        "features": "OpenEXR，工业级高动态范围（HDR）图像格式，由 Industrial Light & Magic 开发。支持 16-bit/32-bit 浮点通道、多层深度、任意元数据，是电影 VFX 合成、3D 渲染输出和科研可视化的标准。"
    },
    "gif": {
        "type": "visual",
        "alpha": False,      # GIF 仅支持透明索引，不是真正的 alpha 通道
        "parsed": ("gif", None),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["uint8"],
        "licensor": "free",
        "features": "Graphics Interchange Format，8-bit 色索引动画格式，支持透明索引（非 alpha 通道），文件体积小，网页动画兼容性极佳。"
    },
    "jpeg": {
        "type": "visual",
        "alpha": False,      # JPEG 标准不支持 alpha 通道
        "parsed": ("jpeg", None),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["uint8"],
        "licensor": "free",
        "features": "Joint Photographic Experts Group，有损 DCT 压缩，8-bit 限制，4:2:0 色度抽样，适合照片和网页。专利 1991-2007 已过期，全球免费使用。"
    },
    "jpeg2000": {
        "type": "visual",
        "alpha": True,       # JPEG2000 标准支持 alpha 通道
        "parsed": ("jpeg2000", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8", "uint16"],
        "licensor": "free",
        "features": "Joint Photographic Experts Group 2000，支持小波压缩、16-bit 深度、渐进式传输、感兴趣区域（ROI）编码，用于医疗影像（DICOM）、卫星图像和数字档案馆。DCI（Digital Cinema Initiatives）数字电影发行标准。"
    },
    "png": {
        "type": "visual",
        "alpha": True,       # PNG 标准支持 alpha 通道
        "parsed": ("png", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8", "uint16"],
        "licensor": "free",
        "features": "Portable Network Graphics，W3C 标准。无损 DEFLATE 压缩，完全透明度（alpha 通道），网页标准格式，专利免费。"
    },
    "tiff": {
        "type": "visual",
        "alpha": True,       # TIFF 格式支持 alpha 通道
        "parsed": ("tiff", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8", "uint16", "uint32", "float32"],
        "licensor": "free",
        "features": "Tagged Image File Format，Adobe 主导。无损多页、多层、Tile 分块、LZW/DEFLATE/JPEG 压缩，印刷、扫描、遥感的专业标准，支持 alpha 通道。"
    },
    "webp": {
        "type": "visual",
        "alpha": True,       # WebP 格式支持 alpha 通道
        "parsed": ("webp", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "licensor": "free",
        "features": "Google WebP，开放格式。同时支持有损（VP8 压缩）和无损模式，比 JPEG 小 30%，支持透明度（alpha 通道），现代网页推荐格式。"
    },

    # ==================== 视频类视觉编解码器 ====================
    "av1": {
        "type": "visual",
        "alpha": True,       # AV1 编码标准支持 alpha 通道
        "parsed": ("av1", None),
        "max_hifi": HifiLevel.PROFESSIONAL, # 由注册表程序遍历所有可用编码器的 hifi 属性中的最高级别填充
        "dtype": ["uint8"], # 由注册表程序分析 pix_fmt 覆盖的全部 dtype 类型填充
        "encoder": {    # 由注册表程序查询环境中可用编码器对应的像素格式填充，需按环境可用编码器分组，因为不同编码器支持的像素格式不同
            # 当前以下编码是手动查询开发环境中实际可用编码器，及其支持的像素格式填充的示例
            "libaom-av1": { # 需要辅助工具，从 codec_families 和 codec_cap 知识库中提取 “品质编码优化器” 需要的数据填充
                "hifi": HifiLevel.PROFESSIONAL, # 由注册表程序分析 pix_fmt 匹配 HifiLevel 约束条件的最高级别填充，此处只是示意
                "max_bit_depth": 12, # 由注册表程序分析 pix_fmt 匹配 bit_depth 约束条件的最大值填充，此处只是示意
                # TODO: 其他需要提取的指标参数，如 channels、 max_bpp（像素格式） 和 max_bps(采样格式) 填充
                # TODO: 需要提取指标参数同时负责把包含 2/4 的 channels 的编码器标记为 supports_alpha: True
                # 以下是从 codec_cap 知识库中提取的示例数据
                "is_hwaccel": False,
                "capabilities": 4227106,
                "cap_flags": [
                "dr1",
                "subframes",
                "lossless",
                "UNKNOWN_BIT_22"
                ],
                "options": {
                "crf": {
                    "type": "INT",
                    "help": "Select the quality for constant quality mode",
                    "default": -1,
                    "min": -1.0,
                    "max": 63.0
                }
                },
                "pix_fmt": [
                "yuv420p",
                "yuv422p",
                "yuv444p",
                "gbrp",
                "yuv420p10le",
                "yuv422p10le",
                "yuv444p10le",
                "yuv420p12le",
                "yuv422p12le",
                "yuv444p12le",
                "gbrp10le",
                "gbrp12le",
                "gray",
                "gray10le",
                "gray12le"
                ],
            },
            "librav1e": {
                "hifi": HifiLevel.PROFESSIONAL, 
                "pix_fmt": ["yuv420p", "yuvj420p", "yuv420p10le", "yuv420p12le", "yuv422p", "yuvj422p", "yuv422p10le", "yuv422p12le", "yuv444p", "yuvj444p", "yuv444p10le", "yuv444p12le",],
            },
            "av1_nvenc": {
                "hifi": HifiLevel.PROFESSIONAL, 
                "pix_fmt": ["yuv420p", "nv12", "p010le", "yuv444p", "p016le", "yuv444p16le", "bgr0", "bgra", "rgb0", "rgba", "x2rgb10le", "x2bgr10le", "gbrp", "gbrp16le", "cuda", "d3d11",],
            },
            "av1_qsv": {
                "hifi": HifiLevel.PROFESSIONAL, 
                "pix_fmt": ["nv12", "p010le", "qsv",],
            },
            "av1_amf": {
                "hifi": HifiLevel.PROFESSIONAL, 
                "pix_fmt": ["nv12", "yuv420p", "d3d11", "dxva2_vld",],
            },
            "av1_vaapi": {
                "hifi": HifiLevel.PROFESSIONAL, 
                "pix_fmt": ["vaapi",],
            },
        },
        # 手动预配置
        "licensor": "free",
        "features": "Alliance for Open Media AV1，AOMedia 开放标准。免版税，压缩效率比 HEVC 高 50%，支持 10/12-bit、HDR、屏幕内容编码、alpha 通道。Netflix、YouTube、腾讯视频主力编码，Chrome/Firefox 原生解码。"
    },
    "cfhd": {
        "type": "visual",
        "alpha": True,       # CineForm 专业中间编码支持 alpha 通道
        "parsed": ("cfhd", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder cfhd [GoPro CineForm HD]:
            "yuv422p10le", "gbrp12le", "gbrap12le"
            ],
        "licensor": "free",
        "features": "GoPro CineForm HD，12-bit 全帧 Wavelet 压缩。4:4:4/4:2:2 色彩，原生 Alpha 通道支持，适合专业中间编码、VFX 合成、Adobe Premiere 原生支持。"
    },
    "ffv1": {
        "type": "visual",
        "alpha": True,       # FFV1 无损编码支持 alpha 通道
        "parsed": ("ffv1", None),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder ffv1 [FFmpeg video codec #1]:
            "yuv420p", "yuva420p", "yuva422p", "yuv444p", "yuva444p", "yuv440p", "yuv422p", "yuv411p", "yuv410p", "bgr0", "bgra", "yuv420p16le", "yuv422p16le", "yuv444p16le", "yuv444p9le", "yuv422p9le", "yuv420p9le", "yuv420p10le", "yuv422p10le", "yuv444p10le", "yuv420p12le", "yuv422p12le", "yuv444p12le", "yuva444p16le", "yuva422p16le", "yuva420p16le", "yuva444p12le", "yuva422p12le", "yuva444p10le", "yuva422p10le", "yuva420p10le", "yuva444p9le", "yuva422p9le", "yuva420p9le", "gray16le", "gray", "gbrp9le", "gbrp10le", "gbrp12le", "gbrp14le", "gbrap14le", "gbrap10le", "gbrap12le", "ya8", "gray10le", "gray12le", "gray14le", "gbrp16le", "rgb48le", "gbrap16le", "rgba64le", "gray9le", "yuv420p14le", "yuv422p14le", "yuv444p14le", "yuv440p10le", "yuv440p12le"
            ],
        "licensor": "free",
        "features": "FFmpeg video codec #1，开源无损压缩。Golomb-Rice 编码，压缩比 2:1-3:1，快速解码，支持 alpha 通道，适合长期存档、科研录像、数字馆藏。"
    },
    "h264": {
        "type": "visual",
        "alpha": True,       # H.264 通过特定 Profile 支持 alpha 通道（如 Hi444PP）
        "parsed": ("h264", None),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder libx264 [libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10]:
            "yuv420p", "yuvj420p", "yuv422p", "yuvj422p", "yuv444p", "yuvj444p", "nv12", "nv16", "nv21", "yuv420p10le", "yuv422p10le", "yuv444p10le", "nv20le", "gray", "gray10le",
            # Encoder libx264rgb [libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 RGB]:
            "bgr0", "bgr24", "rgb24",
            # Encoder h264_amf [AMD AMF H.264 Encoder]:
            "nv12", "yuv420p", "d3d11", "dxva2_vld",
            # Encoder h264_mf [H264 via MediaFoundation]:
            "nv12", "yuv420p",
            # Encoder h264_nvenc [NVIDIA NVENC H.264 encoder]:
            "yuv420p", "nv12", "p010le", "yuv444p", "p016le", "yuv444p16le", "bgr0", "bgra", "rgb0", "rgba", "x2rgb10le", "x2bgr10le", "gbrp", "gbrp16le", "cuda", "d3d11",
            # Encoder h264_qsv [H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 (Intel Quick Sync Video acceleration)]:
            "nv12", "qsv",
            # Encoder h264_vaapi [H.264/AVC (VAAPI)]:
            "vaapi"
            ],
        "licensor": "MPEG LA",
        "features": "H.264/AVC (Advanced Video Coding)，ISO/IEC 14496-10。8-bit 限制，4:2:0 色彩，全平台兼容，支持 alpha 通道（Hi444PP Profile），专利 1991-2027，企业需授权。"
    },
    "hevc": {
        "type": "visual",
        "alpha": True,       # HEVC 支持 alpha 通道编码
        "parsed": ("hevc", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder libx265 [libx265 H.265 / HEVC]:
            "yuv420p", "yuvj420p", "yuv422p", "yuvj422p", "yuv444p", "yuvj444p", "gbrp", "yuv420p10le", "yuv422p10le", "yuv444p10le", "gbrp10le", "yuv420p12le", "yuv422p12le", "yuv444p12le", "gbrp12le", "gray", "gray10le", "gray12le",
            # Encoder hevc_amf [AMD AMF HEVC encoder]:
            "nv12", "yuv420p", "d3d11", "dxva2_vld",
            # Encoder hevc_mf [HEVC via MediaFoundation]:
            "nv12", "yuv420p",
            # Encoder hevc_nvenc [NVIDIA NVENC hevc encoder]:
            "yuv420p", "nv12", "p010le", "yuv444p", "p016le", "yuv444p16le", "bgr0", "bgra", "rgb0", "rgba", "x2rgb10le", "x2bgr10le", "gbrp", "gbrp16le", "cuda", "d3d11",
            # Encoder hevc_qsv [HEVC (Intel Quick Sync Video acceleration)]:
            "nv12", "p010le", "p012le", "yuyv422", "y210le", "qsv", "bgra", "x2rgb10le", "vuyx", "xv30le",
            # Encoder hevc_vaapi [H.265/HEVC (VAAPI)]:
            "vaapi"
            ],
        "licensor": "MPEG LA",
        "features": "H.265/HEVC (High Efficiency Video Coding)，ISO/IEC 23008-2。10-bit 支持，比 H.264 省 50% 码率，支持 4:2:2/4:4:4、alpha 通道、4K/8K 广播标准，专利池管理。"
    },
    "mpeg4": {
        "type": "visual",
        "alpha": True,       # MPEG-4 Part 2 支持 alpha 通道
        "parsed": ("mpeg4", None),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder mpeg4 [MPEG-4 part 2]:
            "yuv420p"
            ],
        "licensor": "MPEG LA",
        "features": "MPEG-4 Part 2，ASP (Advanced Simple Profile)，DivX/XviD 时代编码。支持 alpha 通道，已被 H.264 淘汰，现仅用于老旧设备兼容和考古用途。"
    },
    "rawvideo": {
        "type": "visual",
        "alpha": True,       # 原始视频数据天然支持 alpha 通道
        "parsed": ("rawvideo", None),
        "hifi": HifiLevel.MASTER,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder rawvideo [raw video]: 没有 pixel formats
            ],
        "licensor": "free",
        "features": "Raw Video 原始未压缩视频，YUV/RGB/RGBA 平面格式，无压缩伪影，原生支持 alpha 通道。最高质量、最大文件，用于专业采集卡、高端摄像机录制、科研直接成像。"
    },
    "vp9": {
        "type": "visual",
        "alpha": True,       # VP9 编码标准支持 alpha 通道
        "parsed": ("vp9", None),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["uint8"],
        "pix_fmt": [
            # Encoder libvpx-vp9 [libvpx VP9]:
            "yuv420p", "yuva420p", "yuv422p", "yuv440p", "yuv444p", "yuv420p10le", "yuv422p10le", "yuv440p10le", "yuv444p10le", "yuv420p12le", "yuv422p12le", "yuv440p12le", "yuv444p12le", "gbrp gbrp10le", "gbrp12le", 
            # Encoder vp9_vaapi [VP9 (VAAPI)]:
            "vaapi", 
            # Encoder vp9_qsv [VP9 video (Intel Quick Sync Video acceleration)]:
            "nv12", "p010le", "vuyx", "qsv", "xv30le"
            ],
        "licensor": "free",
        "features": "Google VP9 (Video Processor 9)，WebM 容器主力。免版税，压缩效率接近 HEVC，支持 10-bit、HDR、屏幕内容优化、alpha 通道。YouTube 4K 主力编码，Chrome/Firefox 原生解码。"
    },

    # ==================== 音频编解码器 ====================
    "aac": {
        "type": "audio",
        "parsed": (None, "aac"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int16"],
        "sample_rate": [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350],   # 列表枚举所有支持的固定值
        "sample_fmt": ["fltp"], 
        "channel": (1,48),  # 元组表示取值范围内任意整数均可。理论上最多 48 通道，ffmpeg 未标注
        "licensor": "MPEG LA",
        "features": "Advanced Audio Coding，ISO/IEC 13818-7。移动端标准，比 MP3 高效 30%，支持 8-96kHz 采样、48 通道，全平台兼容。"
    },
    "alac": {
        "type": "audio",
        "parsed": (None, "alac"),
        "hifi": HifiLevel.PROFESSIONAL,
        "dtype": ["int24"],
        "sample_rate": (1, 384000),     # ALAC 支持 1Hz - 384kHz，ffmpeg 未标注
        "sample_fmt": ["s32p", "s16p"], 
        "channel": ["mono", "stereo", "3.0", "4.0", "5.0", "5.1", "6.1(back)", "7.1(wide)"],
        "licensor": "free",
        "features": "Apple Lossless Audio Codec，iTunes/iOS 无损格式，压缩比 40-60%，Apple 生态无缝集成。"
    },
    "amr_nb": {
        "type": "audio",
        "parsed": (None, "amr_nb"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int16"],
        "sample_rate": [8000],      # 固定 8kHz，ffmpeg 未标注
        "sample_fmt": ["s16p"],
        "channel": [1],             # 只支持单声道，ffmpeg 未标注
        "licensor": "MPEG LA",
        "features": "Adaptive Multi-Rate Narrowband，电话语音质量，3G/4G 语音通话标准。"
    },
    "amr_wb": {
        "type": "audio",
        "parsed": (None, "amr_wb"),
        "hifi": HifiLevel.CONSUMER,
        "dtype": ["int16"],
        "sample_rate": [16000],     # 固定 16kHz，ffmpeg 未标注
        "sample_fmt": ["s16p"],
        "channel": [1],             # 只支持单声道，ffmpeg 未标注
        "licensor": "MPEG LA",
        "features": "Adaptive Multi-Rate Wideband，高清语音质量，VoIP、微信语音、VoLTE 通话编码。"
    },
    "flac": {
        "type": "audio",
        "parsed": (None, "flac"),
        "hifi": HifiLevel.ARCHIVAL,
        "dtype": ["int24"],
        "sample_rate": (1, 655350),             # FLAC 支持 1Hz - 655350Hz，ffmpeg 未标注
        "sample_fmt": ["s32p", "s16p"],  
        "channel": [1, 2, 3, 4, 5, 6, 7, 8],    # FLAC 支持最多 8 个通道，ffmpeg 未标注
        "licensor": "free",
        "features": "Free Lossless Audio Codec，Hi-Res 音乐归档和发烧友母带存储的事实标准。"
    },
    "mp3": {
        "type": "audio",
        "parsed": (None, "mp3"),
        "decoder": ["mp3float", "mp3"],
        "encoder": ["libmp3lame", "libshine", "mp3_mf"],
        "licensor": "free",
        "features": "MPEG Audio Layer III，专利 2017 年过期，消费级音乐分发的终极遗产格式。"
    },
    "opus": {
        "type": "audio",
        "parsed": (None, "opus"),
        "decoder": ["opus", "libopus"],
        "encoder": ["opus", "libopus"],
        "licensor": "free",
        "features": "Opus Interactive Audio Codec，WebRTC 和 VoIP 标准，现代流媒体首选。"
    },
    "pcm_s": {
        "type": "audio",
        "parsed": (None, "pcm"),
        "decoder": ["pcm_s32le", "pcm_s24le", "pcm_s16le"],
        "encoder": ["pcm_s32le", "pcm_s24le", "pcm_s16le"],
        "licensor": "free",
        "features": "PCM 32/24/16-bit Little-Endian，是标准的 PCM 核心格式，PCM 是最基础的无压缩音频格式。"
    },
    "vorbis": {
        "type": "audio",
        "parsed": (None, "vorbis"),
        "decoder": ["vorbis", "libvorbis"],
        "encoder": ["vorbis", "libvorbis"],
        "features": "Ogg Vorbis，Xiph.Org 开放有损编码，现已被 Opus 取代。"
    },
    "wavpack": {
        "type": "audio",
        "parsed": (None, "wavpack"),
        "decoder": ["wavpack"],
        "encoder": ["wavpack"],
        "licensor": "free",
        "features": "WavPack Hybrid Lossless，内置 MD5 校验和纠错码（ECC），适合长期归档。"
    },

    # ==================== 视觉+音频组合编解码器 ====================
    # 消费级组合
    "h264:aac": {
        "type": "combo",
        "parsed": ("h264", "aac"),
        "hifi": HifiLevel.CONSUMER,
        "licensor": "MPEG LA",
        "features": "H.264/AVC + AAC-LC，流媒体黄金标准，全平台硬解支持，企业商用需授权。"
    },
    "h264:mp3": {
        "type": "combo",
        "parsed": ("h264", "mp3"),
        "hifi": HifiLevel.CONSUMER,
        "licensor": "MPEG LA",
        "features": "H.264 + MP3，老旧设备兼容组合，仅用于极度兼容性场景。"
    },
    "mpeg4:mp3": {
        "type": "combo",
        "parsed": ("mpeg4", "mp3"),
        "hifi": HifiLevel.CONSUMER,
        "licensor": "MPEG LA",
        "features": "MPEG-4 Part 2 + MP3，21 世纪初遗产，仅用于考古和极度老旧设备回放。"
    },

    # 专业级组合
    "hevc:aac": {
        "type": "combo",
        "parsed": ("hevc", "aac"),
        "hifi": HifiLevel.PROFESSIONAL,
        "licensor": "MPEG LA",
        "features": "HEVC/H.265 + AAC，4K/8K 广播标准，现代电视、手机、专业设备主力。"
    },
    "av1:opus": {
        "type": "combo",
        "parsed": ("av1", "opus"),
        "hifi": HifiLevel.PROFESSIONAL,
        "licensor": "free",
        "features": "AV1 + Opus，开放免版税组合，YouTube、Netflix 主力编码。"
    },
    "vp9:opus": {
        "type": "combo",
        "parsed": ("vp9", "opus"),
        "hifi": HifiLevel.PROFESSIONAL,
        "licensor": "free",
        "features": "VP9 + Opus，WebM 标准组合，YouTube 4K 编码，开放生态。"
    },
    "h264:alac": {
        "type": "combo",
        "parsed": ("h264", "alac"),
        "hifi": HifiLevel.PROFESSIONAL,
        "licensor": "MPEG LA",
        "features": "H.264 + ALAC，高质量存储组合，Apple 生态无缝。"
    },

    # 工作室级组合
    "h264:flac": {
        "type": "combo",
        "parsed": ("h264", "flac"),
        "hifi": HifiLevel.STUDIO,
        "licensor": "MPEG LA",
        "features": "H.264 + FLAC，视频存档组合，适合独立制作和工作室预览。"
    },
    "hevc:flac": {
        "type": "combo",
        "parsed": ("hevc", "flac"),
        "hifi": HifiLevel.STUDIO,
        "licensor": "MPEG LA",
        "features": "HEVC + FLAC，4K 存档组合，适合专业工作室和独立电影人。"
    },
    
    # 存档级组合
    "ffv1:flac": {
        "type": "combo",
        "parsed": ("ffv1", "flac"),
        "hifi": HifiLevel.ARCHIVAL,
        "licensor": "free",
        "features": "FFV1 + FLAC，无损视频音频组合，适合长期存档和数字馆藏。"
    },
    "ffv1:pcm_s24le": {
        "type": "combo",
        "parsed": ("ffv1", "pcm_s24le"),
        "hifi": HifiLevel.ARCHIVAL,
        "licensor": "free",
        "features": "FFV1 + PCM 24bit，广播级母带存档，适合影视后期 ADR 素材归档。"
    },
    "av1:flac": {
        "type": "combo",
        "parsed": ("av1", "flac"),
        "hifi": HifiLevel.ARCHIVAL,
        "licensor": "free",
        "features": "AV1 + FLAC，开放免版税存档，适合 4K HDR 母带归档和博物馆数字化。"
    },
    
    # 母带级组合
    "rawvideo:pcm_s32le": {
        "type": "combo",
        "parsed": ("rawvideo", "pcm_s32le"),
        "hifi": HifiLevel.MASTER,
        "licensor": "free",
        "features": "RawVideo + PCM 32bit，未压缩最高质量组合，用于专业采集和科研成像。"
    },
    "cfhd:pcm_s24le": {
        "type": "combo",
        "parsed": ("cfhd", "pcm_s24le"),
        "hifi": HifiLevel.MASTER,
        "licensor": "free",
        "features": "CineForm + PCM 24bit，电影拍摄现场录制，适合现场 DIT 备份和 VFX 元素采集。"
    },
    "av1:pcm_s16le": {
        "type": "combo",
        "parsed": ("av1", "pcm_s16le"),
        "hifi": HifiLevel.STUDIO,
        "licensor": "free",
        "features": "Matroska 专用 AV1 + PCM 16bit，工作室级别，适合独立制作和教育视频。"
    },
    "ffv1:pcm_s32le": {
        "type": "combo",
        "parsed": ("ffv1", "pcm_s32le"),
        "hifi": HifiLevel.MASTER,
        "licensor": "free",
        "features": "Matroska 专用 FFV1 + PCM 32bit，终极质量组合，用于视效合成和 Archival Master。"
    },
}

# 媒体格式注册表
#    1、键名是 packaging，包括去掉.前缀的扩展名（如 mp4），或纯流式数据的协议（如 hls）
#    2、media_type：本系统中特殊定义的 SEQUENCE 媒体类型，用于区分单帧图像和包含多帧数据的纯视觉数据封装。所以 packaging 中标注原始格式类型 media_type。
#       当视频类型 packaging 指定单独封装视觉数据时 FormatInfo 中应转为 SEQUENCE；而 SEQUENCE 类型的图像格式在指定按单帧策略写入时，FormatInfo 中应转为 IMAGE。
#    3、extension：非空表示当前 packaging 是表达文件型 IO 的包装，扩展名就是 "." + packaging 名；
#       如果是 STREAM 类型的 packaging，extension 表达为 None。
#    4、container：图像、序列原始类型对应 pillow 库的 format；音频、视频原始类型对应 pyav（ffmpeg） 中的 muxer 名。
#       包括大小写格式都和相应后端名称规范严格对应。
#    5、codecs：标注 packaging 当前已经支持的所有 vcodec 或 acodec 或 v+a 组合。
#       可以直接对应 _REGISTERED_CODECS 字典中的键，而无需额外解析
#    6、alpha：单纯指 container 对 alpha 通道的支持性，实际格式是否支持还受到 vcodec 的影响
#    7、hifi：这里仅根据 codec 的枚举，是否支持 hifi 能力的编解码器作为判定条件，直接声明支持性。
#       具体 hifi 级别信息及具体的数据类型，需要解析为 FormatInfo 后，分别对 v\a 进一步到 _REGISTERED_CODECS 中查询
#    8、notes：对 packaging 的总述
_PACKAGING_FORMATS = {
    # 图像格式（静态图像）
    "bmp": {
        "media_type": MediaType.IMAGE,
        "extension": ".bmp",
        "container": "BMP",
        "codecs": ["bmp"],
        "alpha": False,      # bmp 编解码器 alpha=False
        "hifi": False,
        "notes": "无损位图格式，文件较大，兼容性好。"
    },
    "exr": {
        "media_type": MediaType.IMAGE,
        "extension": ".exr",
        "container": "EXR",
        "codecs": ["exr"],
        "alpha": True,       # exr 编解码器 alpha=True
        "hifi": True,
        "notes": "OpenEXR 高动态范围（HDR）图像格式，用于电影制作和专业渲染。"
    },
    "icns": {
        "media_type": MediaType.IMAGE,
        "extension": ".icns",
        "container": "ICNS",
        "codecs": ["png"],
        "alpha": True,       # 使用 png 编码（alpha=True）
        "hifi": True,
        "notes": "Apple Icon Image format，macOS 应用图标容器，使用 PNG 编码支持透明度。"
    },
    "ico": {
        "media_type": MediaType.IMAGE,
        "extension": ".ico",
        "container": "ICO",
        "codecs": ["png"],
        "alpha": True,       # 使用 png 编码（alpha=True）
        "hifi": True,
        "notes": "Windows Icon，图标容器格式，使用 PNG 编码支持透明度。"
    },
    "jfif": {
        "media_type": MediaType.IMAGE,
        "extension": ".jfif",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "JPEG File Interchange Format，跨平台兼容的消费级格式。"
    },
    "jif": {
        "media_type": MediaType.IMAGE,
        "extension": ".jif",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "非标准扩展名，通常视为 .jpeg 的别名。"
    },
    "jpe": {
        "media_type": MediaType.IMAGE,
        "extension": ".jpe",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "8.3 文件名时代的罕见缩写，与 .jpg/.jpeg 内容相同。"
    },
    "jpeg": {
        "media_type": MediaType.IMAGE,
        "extension": ".jpeg",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "Joint Photographic Experts Group 标准。"
    },
    "jpg": {
        "media_type": MediaType.IMAGE,
        "extension": ".jpg",
        "container": "JPEG",
        "codecs": ["jpeg"],
        "alpha": False,      # jpeg 编解码器 alpha=False
        "hifi": False,
        "notes": "JPEG 最常见缩写，事实标准扩展名。"
    },
    "j2c": {
        "media_type": MediaType.IMAGE,
        "extension": ".j2c",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 原始码流别名，与 .j2k 字节级相同。"
    },
    "j2k": {
        "media_type": MediaType.IMAGE,
        "extension": ".j2k",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 原始码流格式（Code Stream）。"
    },
    "jp2": {
        "media_type": MediaType.IMAGE,
        "extension": ".jp2",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 标准扩展名（JP2 Box 格式），档案馆数字化首选。"
    },
    "jpc": {
        "media_type": MediaType.IMAGE,
        "extension": ".jpc",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 原始码流别名，较少使用。"
    },
    "jpf": {
        "media_type": MediaType.IMAGE,
        "extension": ".jpf",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 官方别名，实际应用罕见。"
    },
    "jpx": {
        "media_type": MediaType.IMAGE,
        "extension": ".jpx",
        "container": "JPEG2000",
        "codecs": ["jpeg2000"],
        "alpha": True,       # jpeg2000 编解码器 alpha=True
        "hifi": True,
        "notes": "JPEG 2000 高级扩展容器格式（JPX），支持多码流和透明度。"
    },
    "png": {
        "media_type": MediaType.IMAGE,
        "extension": ".png",
        "container": "PNG",
        "codecs": ["png"],
        "alpha": True,       # png 编解码器 alpha=True
        "hifi": True,
        "notes": "Portable Network Graphics，支持完全透明度（alpha 通道）。"
    },
    "tif": {
        "media_type": MediaType.IMAGE,
        "extension": ".tif",
        "container": "TIFF",
        "codecs": ["tiff"],
        "alpha": True,       # tiff 编解码器 alpha=True
        "hifi": True,
        "notes": "tiff 的 8.3 兼容命名版本，单帧图像专用。"
    },

    # 序列图像格式（动画/多帧）
    "apng": {
        "media_type": MediaType.SEQUENCE,
        "extension": ".apng",
        "container": "PNG",
        "codecs": ["png"],
        "alpha": True,       # png 编解码器 alpha=True
        "hifi": True,
        "notes": "Animated Portable Network Graphics，支持 alpha 的动画格式。"
    },
    "avif": {
        "media_type": MediaType.SEQUENCE,
        "extension": ".avif",
        "container": "AVIF",
        "codecs": ["av1"],
        "alpha": True,       # av1 编解码器 alpha=True
        "hifi": True,
        "notes": "基于 AV1 的高效图像格式，支持动画、HDR 和 alpha 通道。"
    },
    "gif": {
        "media_type": MediaType.SEQUENCE,
        "extension": ".gif",
        "container": "GIF",
        "codecs": ["gif"],
        "alpha": False,      # gif 编解码器 alpha=False（仅透明索引）
        "hifi": False,
        "notes": "支持动画的序列格式，颜色数有限（最多 256色），仅支持透明索引。"
    },
    "tiff": {
        "media_type": MediaType.SEQUENCE,
        "extension": ".tiff",
        "container": "TIFF",
        "codecs": ["tiff"],
        "alpha": True,       # tiff 编解码器 alpha=True
        "hifi": True,
        "notes": "Tagged Image File Format，支持多页、多层、Tile 分块，专业印刷标准。"
    },
    "webp": {
        "media_type": MediaType.SEQUENCE,
        "extension": ".webp",
        "container": "WEBP",
        "codecs": ["webp"],
        "alpha": True,       # webp 编解码器 alpha=True
        "hifi": True,
        "notes": "Google WebP，支持有损/无损压缩和透明度（alpha 通道）。"
    },

    # 音频格式
    "ape": {
        "media_type": MediaType.AUDIO,
        "extension": ".ape",
        "container": "ape",
        "codecs": ["ape"],
        "alpha": False,
        "hifi": True,
        "notes": "无损音频压缩格式，压缩率高但兼容性一般。"
    },
    "flac": {
        "media_type": MediaType.AUDIO,
        "extension": ".flac",
        "container": "flac",
        "codecs": ["flac"],
        "alpha": False,
        "hifi": True,
        "notes": "开源无损音频格式，音质与原始文件一致。"
    },
    "gsm": {
        "media_type": MediaType.AUDIO,
        "extension": ".gsm",
        "container": "gsm",
        "codecs": ["gsm"],
        "alpha": False,
        "hifi": True,
        "notes": "电话音频压缩格式，适用于语音通信。"
    },
    "m4a": {
        "media_type": MediaType.AUDIO,
        "extension": ".m4a",
        "container": "mov",
        "codecs": ["alac", "aac"],
        "alpha": False,
        "hifi": True,
        "notes": "通常封装 AAC 或 ALAC 音频，广泛用于苹果设备。"
    },
    "mp2": {
        "media_type": MediaType.AUDIO,
        "extension": ".mp2",
        "container": "mp2",
        "codecs": ["mp2"],
        "alpha": False,
        "hifi": True,
        "notes": "MP2 (MPEG audio layer 2)，数字广播和 DVD 音频。"
    },
    "mp3": {
        "media_type": MediaType.AUDIO,
        "extension": ".mp3",
        "container": "mp3",
        "codecs": ["mp3"],
        "alpha": False,
        "hifi": True,
        "notes": "MP3 (MPEG audio layer 3)，兼容性极佳但效率低于现代编码器。"
    },
    "ogg": {
        "media_type": MediaType.AUDIO,
        "extension": ".ogg",
        "container": "ogg",
        "codecs": ["opus", "vorbis"],
        "alpha": False,
        "hifi": True,
        "notes": "Ogg Vorbis/Opus 容器，Xiph.Org 开放格式。"
    },
    "wav": {
        "media_type": MediaType.AUDIO,
        "extension": ".wav",
        "container": "wav",
        "codecs": ["pcm_s16le", "pcm_s32le", "pcm_s24le"],
        "alpha": False,
        "hifi": True,
        "notes": "无损音频格式，通常为 PCM 编码。"
    },
    "wv": {
        "media_type": MediaType.AUDIO,
        "extension": ".wv",
        "container": "wv",
        "codecs": ["wavpack"],
        "alpha": False,
        "hifi": True,
        "notes": "raw WavPack，混合无损压缩格式。"
    },
    "3gp": {
        "media_type": MediaType.AUDIO,
        "extension": ".3gp",
        "container": "3gp",
        "codecs": ["amr_nb", "amr-wb"],
        "alpha": False,
        "hifi": True,
        "notes": "移动设备音频容器，支持 AMR 编码。"
    },

    # 视频容器格式
    "mp4": {
        "media_type": MediaType.VIDEO,
        "extension": ".mp4",
        "container": "mp4",
        "codecs": ["h264:aac", "hevc:aac", "h264", "hevc"],
        "alpha": True,  # MP4 容器原生支持 alpha 通道（需编码器 Hi444PP Profile 等专业配置支持）
        "hifi": True,
        "notes": "MPEG-4 Part 14，通用多媒体容器。支持 H.264/HEVC 视频编码。"
    },
    "mkv": {
        "media_type": MediaType.VIDEO,
        "extension": ".mkv",
        "container": "matroska",
        "codecs": [
            "av1:opus", "av1:flac", "av1:pcm_s16le", "av1:pcm_s24le", "av1:pcm_s32le", 
            "ffv1:pcm_s32le", "ffv1:pcm_s24le", "ffv1:pcm_s16le", "ffv1:flac", 
            "vp9:opus", "vp9:mp3", 
            "h264:aac", "h264:alac", 
            "hevc:aac", "hevc:alac",
            "av1", "ffv1", "vp9", "h264", "hevc",
        ],
        "alpha": True,       # 包含 av1, ffv1, vp9, h264, hevc 等支持 alpha 的编解码器
        "hifi": True,
        "notes": "Matroska 开放标准万能容器，支持多轨道、字幕和 alpha 通道。"
    },
    "webm": {
        "media_type": MediaType.VIDEO,
        "extension": ".webm",
        "container": "webm",
        "codecs": ["vp9:opus", "av1:opus", "vp9", "av1"],
        "alpha": True,       # vp9 和 av1 编解码器 alpha=True
        "hifi": True,
        "notes": "Matroska 的子集，支持 VP9/AV1 视频编码和 alpha 通道。"
    },
    "mxf": {
        "media_type": MediaType.VIDEO,
        "extension": ".mxf",
        "container": "mxf",
        "codecs": ["cfhd:flac"],
        "alpha": True,       # cfhd 编解码器 alpha=True
        "hifi": True,
        "notes": "MXF (Material eXchange Format)，专业视频格式，支持 alpha 通道。"
    },
    "nut": {
        "media_type": MediaType.VIDEO,
        "extension": ".nut",
        "container": "nut",
        "codecs": ["rawvideo:pcm_s16le", "rawvideo:pcm_s24le", "rawvideo:pcm_s32le", "pcm_s16le", "pcm_s24le", "pcm_s32le"],
        "alpha": True,       # rawvideo 编解码器 alpha=True
        "hifi": True,
        "notes": "开放的多媒体容器，支持原始视频/音频编码和 alpha 通道。"
    },
    "mov": {
        "media_type": MediaType.VIDEO,
        "extension": ".mov",
        "container": "mov",
        "codecs": ["h264:aac", "hevc:aac", "h264", "hevc"],
        "alpha": True,       # h264 和 hevc 编解码器 alpha=True
        "hifi": True,
        "notes": "QuickTime / MOV，苹果公司的多媒体容器，支持 alpha 通道。"
    },
    "ts": {
        "media_type": MediaType.VIDEO,
        "extension": ".ts",
        "container": "mpegts",
        "codecs": ["h264:aac"],
        "alpha": False,      # MPEG-TS 主要用于广播，较少使用 alpha 通道
        "hifi": True,
        "notes": "MPEG Transport Stream，流媒体容器，用于数字电视广播。"
    },
    "avi": {
        "media_type": MediaType.VIDEO,
        "extension": ".avi",
        "container": "avi",
        "codecs": ["mpeg4:mp3"],
        "alpha": True,       # mpeg4 编解码器 alpha=True
        "hifi": False,
        "notes": "AVI (Audio Video Interleaved)，老旧容器但支持 alpha 通道。"
    },

    # 流式视频容器（不支持文件封装）
    "dash": {
        "media_type": MediaType.STREAM,
        "extension": None,
        "container": "dash",
        "codecs": ["h264:aac", "hevc:aac", "av1:opus", "vp9:opus"],
        "hifi": False,
        "alpha": True,  # av1/vp9 支持 alpha
        "notes": "MPEG-DASH 自适应流媒体协议，支持 alpha 通道的视频流。"
    },
    "hls": {
        "media_type": MediaType.STREAM,
        "extension": None,
        "container": "hls",
        "codecs": ["h264:aac", "hevc:aac", "h264:mp3"],
        "hifi": False,
        "alpha": False,
        "notes": "HTTP Live Streaming，苹果公司的直播协议，alpha 支持有限。"
    },
    "mpegts": {
        "media_type": MediaType.STREAM,
        "extension": None,
        "container": "mpegts",
        "codecs": ["h264:aac", "mpeg2:mp2", "h264:mp3", "hevc:aac"],
        "hifi": False,
        "alpha": False,  # 广播标准，不支持 alpha
        "notes": "MPEG Transport Stream，数字电视广播实时传输标准。"
    },
    "rtp": {
        "media_type": MediaType.STREAM,
        "extension": None,
        "container": "rtp",
        "codecs": ["h264:aac", "opus", "vp9:opus", "mpeg4:mp3", "pcm_s16le"],
        "hifi": False,
        "alpha": True,  # vp9 支持 alpha
        "notes": "Real-time Transport Protocol，实时音视频传输协议，支持 alpha（vp9）。"
    },
    "rtsp": {
        "media_type": MediaType.STREAM,
        "extension": None,
        "container": "rtsp",
        "codecs": ["h264:aac", "hevc:aac", "mpeg4:mp3"],
        "hifi": False,
        "alpha": True,  # hevc 支持 alpha
        "notes": "Real Time Streaming Protocol，流媒体控制协议，支持 alpha 通道的编码传输。"
    }
}


# configs/hifi_standards.py
"""HiFi分级行业标准定义"""

from dataclasses import dataclass
from typing import Dict, Optional
from ..core.types import HifiLevel, MediaType

@dataclass(frozen=True)
class LevelRequirement:
    """
    最小准入门槛（单一min，无max）
    对标行业认证标准思想
    """
    level: HifiLevel
    name: str
    description: str
    
    # --- 视觉最低要求 ---
    min_pixel_resolution: int         # 最低分辨率 (如: 1920*1080)
    min_pixel_bit_depth: int          # 最低位深 (如: 8)
    min_pixel_dtype: str              # 最低数据类型 (如: "uint8")
    
    # --- 音频最低要求 ---
    min_sample_bit_depth: int         # 最低采样位深
    min_sample_dtype: str             # 最低采样数据类型
    min_sample_rate: int              # 最低采样率 (Hz)
    
    # --- 视频码率最低要求 (Mbps) ---
    min_vbr_mbps: Dict[str, float]    # 分辨率->最低VBR
    
    # --- 色彩/动态范围推荐标准 ---
    color_space: str                  # 推荐色彩空间
    transfer_function: str            # 推荐传递函数
    dynamic_range: str                # 推荐动态范围
    
    def matches_media_params(
        self,
        pixel_bit_depth: Optional[int] = None,
        sample_bit_depth: Optional[int] = None,
        sample_rate: Optional[int] = None,
        **kwargs
    ) -> bool:
        """
        检查媒体参数是否满足此级别最低要求
        用于从上至下匹配最高级别
        """
        # 视觉检查
        if pixel_bit_depth is not None:
            if pixel_bit_depth < self.min_pixel_bit_depth:
                return False
        
        # 音频检查
        if sample_bit_depth is not None:
            if sample_bit_depth < self.min_sample_bit_depth:
                return False
        
        if sample_rate is not None:
            if sample_rate < self.min_sample_rate:
                return False
        
        return True
    
    def describe(self) -> str:
        """生成认证标准描述"""
        rate_khz = self.min_sample_rate // 1000
        
        standards = {
            HifiLevel.CONSUMER: "视觉： 720p + 8bitCD标准: 44.1kHz/16-bit",
            HifiLevel.PROFESSIONAL: "专业音频: 48kHz/24-bit",
            HifiLevel.STUDIO: f"Hi-Res小金标: ≥{rate_khz}kHz/24-bit",
            HifiLevel.ARCHIVAL: f"档案级: ≥{rate_khz}kHz/32-bit",
            HifiLevel.MASTER: f"母带级: ≥{rate_khz}kHz/64-bit Float",
        }
        
        return (
            f"【{self.name} | {standards[self.level]}】\n"
            f"  视觉: ≥{self.min_pixel_bit_depth}-bit ({self.min_pixel_dtype})\n"
            f"  音频: ≥{self.min_sample_bit_depth}-bit ≥{rate_khz}kHz ({self.min_sample_dtype})\n"
            f"  标准: {self.color_space} / {self.transfer_function} / {self.dynamic_range}"
        )

# ==================== 分级标准定义 ====================

# 消费级: 对标CD/流媒体基础标准
CONSUMER = LevelRequirement(
    level=HifiLevel.CONSUMER,
    name="消费级",
    description="适合网页、移动设备、流媒体基础质量",
    # 视觉: 720p + 8-bit
    min_resolution=1280*720,
    min_pixel_bit_depth=8,
    min_pixel_dtype="uint8",
    # 码率: 最高支持4K
    min_vbr_mbps={
        "1080p": 2.0,
        "2k": 5.0,
        "4k": 10.0,
        # ✅ 无8k定义，8k不属于消费级内容，不做限制
    },
    # 音频: CD标准 44.1kHz/16-bit
    min_sample_bit_depth=16,
    min_sample_dtype="int16",
    min_sample_rate=44100,
    # 以下非硬性，仅参考
    # 色彩: sRGB是消费级设备事实标准
    color_space="sRGB",  # ✅ 默认sRGB而非bt709
    transfer_function="gamma_2.2",
    dynamic_range="SDR",
)

# 专业级: 对标专业制作标准
PROFESSIONAL = LevelRequirement(
    level=HifiLevel.PROFESSIONAL,
    name="专业级",
    description="专业制作、印刷、高质量流媒体",
    min_pixel_bit_depth=10,
    min_pixel_dtype="uint16",
    # 音频: 专业标准 48kHz/24-bit
    min_sample_bit_depth=24,
    min_sample_dtype="int24",
    min_sample_rate=48000,
    min_vbr_mbps={
        "1080p": 5.0,
        "2k": 12.0,
        "4k": 25.0,
        "8k": 50.0,  # 8k从专业级开始
    },
    color_space="bt709",  # 专业监视器标准
    transfer_function="gamma_2.4",
    dynamic_range="SDR",
)

# 工作室级: 对标Hi-Res小金标
STUDIO = LevelRequirement(
    level=HifiLevel.STUDIO,
    name="工作室级",
    description="录音棚、专业摄影、广播级制作",
    min_pixel_bit_depth=16,
    min_pixel_dtype="uint16",
    # 音频: Hi-Res小金标 ≥96kHz/24-bit
    min_sample_bit_depth=24,
    min_sample_dtype="int24",
    min_sample_rate=96000,  # ✅ Hi-Res标准
    min_vbr_mbps={
        "1080p": 15.0,
        "2k": 30.0,
        "4k": 60.0,
        "8k": 120.0,
    },
    color_space="bt2020",
    transfer_function="pq",
    dynamic_range="HDR10",  # HDR10是工作室级内容的基础
)

# 存档级
ARCHIVAL = LevelRequirement(
    level=HifiLevel.ARCHIVAL,
    name="存档级",
    description="长期存档、博物馆数字化、科研数据",
    min_pixel_bit_depth=32,
    min_pixel_dtype="float32",
    min_sample_bit_depth=32,
    min_sample_dtype="float32",
    min_sample_rate=192000,
    min_vbr_mbps={
        "1080p": 30.0,
        "2k": 60.0,
        "4k": 120.0,
        "8k": 240.0,
    },
    color_space="bt2020",
    transfer_function="hlg",
    dynamic_range="HDR10/HLG",  # HLG更适合广播/存档
)

# 母带级
MASTER = LevelRequirement(
    level=HifiLevel.MASTER,
    name="母带级",
    description="电影母带、科学研究、极限质量",
    min_pixel_bit_depth=64,
    min_pixel_dtype="float64",
    min_sample_bit_depth=64,
    min_sample_dtype="float64",
    min_sample_rate=384000,
    min_vbr_mbps={
        "1080p": 50.0,
        "2k": 100.0,
        "4k": 200.0,
        "8k": 400.0,
    },
    color_space="linear",  # 线性空间保留最大动态
    transfer_function="linear",
    dynamic_range="HDR10+/Dolby Vision",
)

# 分级映射表
LEVEL_REQUIREMENTS: Dict[HifiLevel, LevelRequirement] = {
    HifiLevel.CONSUMER: CONSUMER,
    HifiLevel.PROFESSIONAL: PROFESSIONAL,
    HifiLevel.STUDIO: STUDIO,
    HifiLevel.ARCHIVAL: ARCHIVAL,
    HifiLevel.MASTER: MASTER,
}