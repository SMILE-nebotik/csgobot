import os
import argparse
from pathlib import Path
from ultralytics import YOLO

def export_model(weights_path: str, imgsz):
    """
    Export YOLOv8 model to ONNX format.

    imgsz is the fixed input shape baked into the ONNX graph - either a
    single int for a square input (e.g. 640, 960) or a (height, width)
    pair for a rectangular one matching your screen's actual aspect ratio
    (e.g. (1088, 1920) for a 1920x1080 full-screen capture, rounded to a
    multiple of 32) - rectangular avoids wasting compute on letterbox
    padding bars that a square shape would need for a 16:9 frame.
    The detector always resizes each captured frame to this exact size, so
    a larger imgsz lets you capture a wider region (or full screen) while
    keeping far/small targets big enough to detect - at higher inference
    cost.
    """
    if not os.path.exists(weights_path):
        print(f"Error: Weights file '{weights_path}' not found!")
        return

    print(f"Loading model: {weights_path}")
    model = YOLO(weights_path)

    print("\nStarting ONNX export...")
    print(f"Using half precision (FP16) for speed and reduced VRAM.")
    print(f"Input resolution (imgsz): {imgsz}")

    # Export parameters for optimal inference
    export_result = model.export(
        format="onnx",
        half=True,           # Use FP16 for faster inference and 50% less VRAM
        dynamic=False,       # Fixed image size is faster than dynamic
        simplify=True,       # Simplify ONNX graph
        imgsz=imgsz,         # Input resolution (see docstring)
        device=0             # Use first GPU
    )

    print(f"\nExport complete!")
    print(f"New ONNX model saved at: {export_result}")
    print("Point YOLO_WEIGHTS in run.py at this file to use it.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export YOLOv8 to ONNX")
    parser.add_argument("--weights", type=str, default="../vision/yolov8/cs2_yolov8m_640_augmented_v4.pt", help="Path to .pt weights file")
    parser.add_argument("--imgsz", type=str, default="640",
                         help="Fixed input shape: a single number for square (640/960/1280), "
                              "or 'H,W' for rectangular matching your screen (e.g. 1088,1920 "
                              "for full 1920x1080). Bigger/wider = slower.")

    args = parser.parse_args()

    if "," in args.imgsz:
        h, w = (int(v) for v in args.imgsz.split(","))
        imgsz = [h, w]
    else:
        imgsz = int(args.imgsz)

    # Resolve relative path if run from tools directory
    script_dir = Path(__file__).parent.absolute()
    weights_abs = script_dir / args.weights

    export_model(str(weights_abs.resolve()), imgsz=imgsz)
