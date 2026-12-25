{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "AV Codec Cleaned Data Schema",
  "description": "Pattern definition for dictionary structure of organized and cleaned AV codec detection results. Based on real-world data analysis.",
  "type": "object",
  "patternProperties": {
    ".*": {
      "$ref": "#/definitions/CodecItem"
    }
  },
  "additionalProperties": false,
  "definitions": {
    "CodecItem": {
      "type": "object",
      "properties": {
        "id": {
          "type": "integer",
          "description": "FFmpeg Codec ID"
        },
        "type": {
          "type": "string",
          "enum": ["video", "audio", "subtitle"]
        },
        "name": {
          "type": "string"
        },
        "canonical_name": {
          "type": "string"
        },
        "long_name": {
          "type": "string"
        },
        "properties": {
          "type": "integer",
          "description": "FFmpeg properties bitmask. Note: While most codecs use integers, some edge cases in raw data might use lists, but this schema validates the cleaned integer form."
        },
        "intra_only": {
          "type": "boolean"
        },
        "lossless": {
          "type": "boolean"
        },
        "lossy": {
          "type": "boolean"
        },
        "bitmap_sub": {
          "type": "boolean"
        },
        "text_sub": {
          "type": "boolean"
        },
        "is_encoder": {
          "$ref": "#/definitions/EncoderDecoder",
          "description": "Encoder configuration. Can be a boolean (usually 'true' for simple codecs like subtitles) or a detailed object."
        },
        "is_decoder": {
          "$ref": "#/definitions/EncoderDecoder",
          "description": "Decoder configuration. Can be a boolean (usually 'true' for simple codecs like subtitles) or a detailed object."
        }
      },
      "required": ["id", "type", "name", "canonical_name", "long_name"],
      "additionalProperties": false
    },
    "EncoderDecoder": {
      "oneOf": [
        {
          "type": "boolean",
          "description": "Simple flag indicating presence. In cleaned data, 'true' is used for simple encoders/decoders (e.g., subtitles) without detailed capabilities. 'false' is theoretically possible but rare."
        },
        {
          "type": "object",
          "description": "Detailed configuration object containing capabilities, formats, and options.",
          "properties": {
            "capabilities": {
              "type": "integer",
              "description": "FFmpeg capabilities bitmask"
            },
            "delay": {
              "type": "boolean"
            },
            "reorder": {
              "type": "boolean"
            },
            "descriptor": {
              "$ref": "#/definitions/Descriptor"
            },
            "video_formats": {
              "type": "array",
              "items": {
                "type": "string",
                "description": "Video pixel format name string."
              }
            },
            "audio_formats": {
              "type": "array",
              "items": {
                "type": "string",
                "description": "Audio sample format name string."
              }
            },
            "audio_rates": {
              "type": "array",
              "items": {
                "type": "integer",
                "description": "Sampling rate in Hz."
              }
            },
            "hardware_configs": {
              "type": "array",
              "items": {
                "$ref": "#/definitions/HardwareConfig"
              }
            }
          },
          "additionalProperties": false
        }
      ]
    },
    "Descriptor": {
      "type": "object",
      "properties": {
        "name": {
          "type": "string"
        },
        "options": {
          "type": "object",
          "patternProperties": {
            ".*": {
              "$ref": "#/definitions/OptionItem"
            }
          }
        }
      },
      "additionalProperties": false
    },
    "OptionItem": {
      "type": "object",
      "properties": {
        "name": {
          "type": "string"
        },
        "help": {
          "type": "string"
        },
        "type": {
          "type": "string",
          "enum": ["INT", "FLOAT", "STRING", "BOOL", "FLAGS"]
        },
        "default": {
          "type": "any",
          "description": "Default value for the option. Can be int, float, string, or boolean depending on 'type'."
        },
        "choices": {
          "type": "object",
          "patternProperties": {
            ".*": {
              "$ref": "#/definitions/ChoiceItem"
            }
          }
        },
        "min": {
          "type": "integer"
        },
        "max": {
          "type": "integer"
        },
        "flags": {
          "type": "integer"
        },
        "offset": {
          "type": "integer"
        }
      },
      "required": ["name", "type"],
      "additionalProperties": false
    },
    "ChoiceItem": {
      "type": "object",
      "properties": {
        "name": {
          "type": "string"
        },
        "help": {
          "type": "string"
        },
        "is_default": {
          "type": "boolean"
        }
      },
      "required": ["name"],
      "additionalProperties": false
    },
    "HardwareConfig": {
      "type": "object",
      "properties": {
        "device_type": {
          "type": "string",
          "enum": ["dxva2", "d3d11va", "d3d12va", "cuda", "none"]
        },
        "format": {
          "type": "string"
        },
        "is_supported": {
          "type": "boolean"
        },
        "methods": {
          "type": "string",
          "enum": ["hw_frame_ctx", "hw_device_ctx", "ad_hoc"]
        }
      },
      "additionalProperties": false
    }
  }
}
