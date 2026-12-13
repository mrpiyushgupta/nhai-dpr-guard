"""YOLO11n / YOLOv8n + OpenCV visual inspector and document-validity gate for captured images.

Priority order:
1. Ultralytics YOLO11n / YOLOv8n (.pt) if `ultralytics` is installed and weights exist
2. ONNXRuntime YOLO11n / YOLOv8n (.onnx) via `onnxruntime` + `cv2` (supports both raw
   [1, 4+nc, N] and NMS-fused [1, K, 6] exports with aspect-preserving letterboxing)
3. Deterministic OpenCV (cv2) document/drawing validity gate & structural region detector
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np


MODELS_DIR = Path(__file__).resolve().parents[2] / "models"

COCO_CLASSES = [
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck",
    "boat", "traffic light", "fire hydrant", "stop sign", "parking meter", "bench",
    "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra",
    "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove",
    "skateboard", "surfboard", "tennis racket", "bottle", "wine glass", "cup",
    "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse",
    "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier",
    "toothbrush",
]

NON_DPR_OBJECTS = {
    "person", "cat", "dog", "bird", "mouse", "keyboard", "laptop", "cell phone",
    "cup", "bottle", "wine glass", "bowl", "fork", "knife", "spoon", "chair",
    "couch", "bed", "dining table", "toilet", "tv", "remote", "teddy bear",
    "apple", "banana", "orange", "pizza", "sandwich", "cake",
}


def _find_onnx_model() -> Optional[Path]:
    for name in ("yolo11n.onnx", "yolov8n.onnx", "yolo11s.onnx", "yolov8s.onnx"):
        candidate = MODELS_DIR / name
        if candidate.exists():
            return candidate
    return None


def _letterbox(img_bgr: np.ndarray, new_size: int = 640) -> Tuple[np.ndarray, float, int, int]:
    """Resizes image with aspect-ratio preservation + gray padding for accurate YOLO inference."""
    h, w = img_bgr.shape[:2]
    scale = min(new_size / h, new_size / w)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = cv2.resize(img_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    pad_w = new_size - nw
    pad_h = new_size - nh
    top, left = pad_h // 2, pad_w // 2
    padded = cv2.copyMakeBorder(
        resized,
        top,
        pad_h - top,
        left,
        pad_w - left,
        cv2.BORDER_CONSTANT,
        value=(114, 114, 114),
    )
    return padded, scale, left, top


def _run_onnx_yolo(
    img_bgr: np.ndarray,
    onnx_path: Path,
    conf_thres: float = 0.25,
    iou_thres: float = 0.45,
) -> List[Dict[str, Any]]:
    import onnxruntime as ort

    orig_h, orig_w = img_bgr.shape[:2]
    inp_size = 640
    lb_bgr, scale, pad_x, pad_y = _letterbox(img_bgr, inp_size)
    img_rgb = cv2.cvtColor(lb_bgr, cv2.COLOR_BGR2RGB)
    blob = (img_rgb.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    input_name = sess.get_inputs()[0].name
    outputs = sess.run(None, {input_name: blob})[0]

    detections: List[Dict[str, Any]] = []

    # Handle end-to-end NMS-fused exports: shape (1, K, 6) -> [x1, y1, x2, y2, conf, cls]
    if outputs.ndim == 3 and outputs.shape[-1] == 6:
        for row in outputs[0]:
            x1, y1, x2, y2, conf, cid = row[:6]
            if float(conf) < conf_thres:
                continue
            bx1 = int(max(0, min(orig_w, (x1 - pad_x) / scale)))
            by1 = int(max(0, min(orig_h, (y1 - pad_y) / scale)))
            bx2 = int(max(0, min(orig_w, (x2 - pad_x) / scale)))
            by2 = int(max(0, min(orig_h, (y2 - pad_y) / scale)))
            c_idx = int(cid)
            label = COCO_CLASSES[c_idx] if c_idx < len(COCO_CLASSES) else f"class_{c_idx}"
            detections.append({"label": label, "confidence": round(float(conf), 3), "bbox": [bx1, by1, bx2, by2]})
        return detections

    # Standard raw Ultralytics ONNX export: shape (1, 4+nc, N)
    preds = np.squeeze(outputs, axis=0)
    if preds.shape[0] < preds.shape[1]:
        preds = preds.T  # (N, 4+nc)

    boxes: List[List[int]] = []
    scores: List[float] = []
    class_ids: List[int] = []

    for row in preds:
        cls_scores = row[4:]
        cls_id = int(np.argmax(cls_scores))
        conf = float(cls_scores[cls_id])
        if conf < conf_thres:
            continue
        cx, cy, w, h = row[:4]
        x1 = int((cx - w / 2 - pad_x) / scale)
        y1 = int((cy - h / 2 - pad_y) / scale)
        bw = int(w / scale)
        bh = int(h / scale)
        boxes.append([x1, y1, bw, bh])
        scores.append(conf)
        class_ids.append(cls_id)

    if boxes:
        indices = cv2.dnn.NMSBoxes(boxes, scores, conf_thres, iou_thres)
        for idx in np.array(indices).flatten():
            x, y, w, h = boxes[int(idx)]
            cid = class_ids[int(idx)]
            label = COCO_CLASSES[cid] if cid < len(COCO_CLASSES) else f"class_{cid}"
            detections.append(
                {
                    "label": label,
                    "confidence": round(scores[int(idx)], 3),
                    "bbox": [max(0, x), max(0, y), min(orig_w, x + w), min(orig_h, y + h)],
                }
            )
    return detections


def _detect_cad_regions_opencv(img_bgr: np.ndarray) -> List[Dict[str, Any]]:
    """Deterministic OpenCV contour detector for drawing frames, tables, and title blocks."""
    h, w = img_bgr.shape[:2]
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blur, 40, 140)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    dilated = cv2.dilate(edges, kernel, iterations=2)
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_area = 0.015 * (h * w)
    max_area = 0.92 * (h * w)
    regions: List[Dict[str, Any]] = []

    for cnt in sorted(contours, key=cv2.contourArea, reverse=True)[:10]:
        area = cv2.contourArea(cnt)
        if area < min_area or area > max_area:
            continue
        x, y, bw, bh = cv2.boundingRect(cnt)
        rect_extent = area / max(1, bw * bh)
        if rect_extent < 0.55:
            continue
        aspect = bw / max(1, bh)
        if y > h * 0.65 and x > w * 0.45 and aspect > 1.2:
            label = "Title Block"
        elif aspect > 2.2:
            label = "Schedule / Elevation"
        else:
            label = "Drawing Frame"
        regions.append(
            {
                "label": label,
                "confidence": round(min(0.98, 0.65 + 0.3 * rect_extent), 2),
                "bbox": [x, y, x + bw, y + bh],
            }
        )
    return regions


def _assess_document_image_validity(
    img_bgr: np.ndarray,
    yolo_detections: List[Dict[str, Any]],
    cad_regions: List[Dict[str, Any]],
) -> Tuple[bool, str]:
    """Determines whether a captured image is a valid DPR document/drawing vs unrelated photo."""
    non_doc_hits = [d["label"] for d in yolo_detections if d["label"].lower() in NON_DPR_OBJECTS]
    if non_doc_hits:
        return False, f"Detected non-DPR object(s): {', '.join(sorted(set(non_doc_hits)))}."

    small = cv2.resize(img_bgr, (480, 480))
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

    mean_sat = float(np.mean(hsv[:, :, 1]))
    # Use CLAHE-normalized luminance to tolerate warm indoor lighting on paper sheets
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    norm_gray = clahe.apply(gray)
    bright_paper_ratio = float(np.mean(norm_gray >= 165))
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    edges = cv2.Canny(gray, 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=70, minLineLength=45, maxLineGap=8)
    line_count = 0 if lines is None else len(lines)

    if sharpness < 30.0:
        return False, "Image is too blurry to read drawing or schedule text."

    is_paper_like = bright_paper_ratio >= 0.35 and mean_sat <= 65.0
    has_structure = len(cad_regions) >= 1 or line_count >= 12

    if not is_paper_like and len(cad_regions) == 0:
        return (
            False,
            "Image does not resemble a DPR drawing, CAD sheet, or printed schedule (rejected before processing).",
        )
    if not has_structure and bright_paper_ratio < 0.50:
        return (
            False,
            "No CAD frames, table grids, or technical linework detected in image (rejected before processing).",
        )

    return True, "Valid DPR drawing / document image."


def inspect_captured_image(
    image_path: str | Path,
    model_choice: str = "yolo11n",
) -> Tuple[Dict[str, Any], bytes]:
    """Validates and inspects a captured camera image.

    Returns (summary_dict, annotated_png_bytes). Wrong/non-DPR images are marked
    `is_valid_dpr_image=False` and excluded from audit processing.
    """
    path = Path(image_path)
    img_bgr = cv2.imread(str(path))
    if img_bgr is None:
        raise ValueError(f"Could not decode image: {path.name}")

    yolo_dets: List[Dict[str, Any]] = []
    backend_used = "OpenCV"

    try:
        from ultralytics import YOLO  # type: ignore

        pt_file = MODELS_DIR / f"{model_choice}.pt"
        if pt_file.exists():
            model = YOLO(str(pt_file))
            res = model.predict(str(path), conf=0.25, verbose=False)[0]
            backend_used = model_choice.upper()
            for b in res.boxes:
                xyxy = [int(v) for v in b.xyxy[0].tolist()]
                cls_id = int(b.cls[0])
                yolo_dets.append(
                    {
                        "label": res.names.get(cls_id, str(cls_id)),
                        "confidence": round(float(b.conf[0]), 3),
                        "bbox": xyxy,
                    }
                )
    except Exception:
        pass

    if not yolo_dets:
        onnx_path = _find_onnx_model()
        if onnx_path is not None:
            try:
                yolo_dets = _run_onnx_yolo(img_bgr, onnx_path)
                backend_used = onnx_path.stem.upper()
            except Exception:
                yolo_dets = []

    cad_regions = _detect_cad_regions_opencv(img_bgr)
    is_valid, reason = _assess_document_image_validity(img_bgr, yolo_dets, cad_regions)

    detections = yolo_dets if yolo_dets else (cad_regions if is_valid else [])

    annotated = img_bgr.copy()
    if is_valid:
        for det in detections:
            x1, y1, x2, y2 = det["bbox"]
            cv2.rectangle(annotated, (x1, y1), (x2, y2), (18, 50, 91), 3)
            cv2.putText(
                annotated,
                det["label"],
                (x1, max(22, y1 - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (18, 50, 91),
                2,
                cv2.LINE_AA,
            )

    ok, enc = cv2.imencode(".png", annotated)
    png_bytes = enc.tobytes() if ok else path.read_bytes()

    summary = {
        "filename": path.name,
        "is_valid_dpr_image": is_valid,
        "status": "Valid Document / Drawing" if is_valid else "Rejected (Wrong / Non-DPR Image)",
        "reason": reason,
        "backend": backend_used,
        "regions_detected": len(detections),
        "detections": detections,
    }
    return summary, png_bytes
