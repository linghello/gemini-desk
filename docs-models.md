# 可选的离线画面描述

从 [Florence-2 Base FT ONNX](https://huggingface.co/onnx-community/Florence-2-base-ft/tree/e88a44eaf3791a35eae0c5a47b3dbcd36e67eb6f) 下载 `preprocessor_config.json`、`tokenizer.json` 和 `onnx/` 里的以下四个文件，平铺到 `app/vision/model/`。

- `vision_encoder_quantized.onnx`
- `embed_tokens_quantized.onnx`
- `encoder_model_quantized.onnx`
- `decoder_model_merged_quantized.onnx`

模型在 CPU 上运行。Windows OCR 使用已安装的系统语言包。
