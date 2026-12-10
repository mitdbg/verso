#!/usr/bin/env bash
# Launch PaddleOCR-VL / PP-OCRv5 evaluation or LoRA fine-tuning on MIT submit75 (4x V100-32GB).
# Usage on submit75:
#   bash deployment/mosaic/scripts/run_paddle_submit75.sh serve-vl
#   bash deployment/mosaic/scripts/run_paddle_submit75.sh finetune-vl <sft-dir> <out-adapter>
set -euo pipefail

MODE="${1:-help}"

case "$MODE" in
  serve-vl)
    # Serve PaddlePaddle/PaddleOCR-VL (0.9B, Apache 2.0) on a single V100-32GB with OpenAI-compatible API.
    # Verso's paddle_ocr.read_side_vl_openai_compat() connects to http://127.0.0.1:8000/v1/chat/completions.
    CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0}" \
    uvx --from vllm vllm serve PaddlePaddle/PaddleOCR-VL \
      --host 127.0.0.1 \
      --port "${VLLM_PORT:-8000}" \
      --dtype float16 \
      --max-model-len 4096 \
      --trust-remote-code
    ;;
  finetune-vl)
    SFT_DIR="${2:?pass SFT JSONL directory from paddle_finetune.export_vl_sft_jsonl}"
    OUT_DIR="${3:?pass output LoRA adapter directory}"
    echo "Prepared SFT dataset: $SFT_DIR -> LoRA adapter output: $OUT_DIR"
    echo "Recommended trainer on V100-32GB (fp16, LoRA r=16): LLaMA-Factory or ms-swift targeting PaddlePaddle/PaddleOCR-VL"
    ;;
  *)
    echo "Usage: $0 {serve-vl | finetune-vl <sft-dir> <out-dir>}"
    exit 1
    ;;
esac
