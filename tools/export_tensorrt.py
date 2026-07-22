import os
import argparse
from pathlib import Path
from ultralytics import YOLO

def export_model(weights_path: str, workspace_gb: float = 2.0):
    """
    Export YOLOv8 model to TensorRT (.engine) format for massive performance boost.
    """
    if not os.path.exists(weights_path):
        print(f"Error: Weights file '{weights_path}' not found!")
        return

    print(f"Loading model: {weights_path}")
    model = YOLO(weights_path)
    
    print("\nStarting TensorRT export...")
    print(f"Using half precision (FP16) for speed and reduced VRAM.")
    print(f"Max VRAM workspace during export: {workspace_gb} GB")
    
    # Export parameters for optimal inference
    export_result = model.export(
        format="engine",
        half=True,           # Use FP16 for faster inference and 50% less VRAM
        dynamic=False,       # Fixed image size (640) is faster than dynamic
        simplify=True,       # Simplify ONNX graph before TRT conversion
        workspace=workspace_gb, # VRAM limit for builder
        imgsz=640,           # Standard resolution for your model
        device=0             # Use first GPU
    )
    
    print(f"\nExport complete!")
    print(f"New TensorRT model saved at: {export_result}")
    
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export YOLOv8 to TensorRT")
    parser.add_argument("--weights", type=str, default="../vision/yolov8/cs2_yolov8m_640_augmented_v4.pt", help="Path to .pt weights file")
    parser.add_argument("--workspace", type=float, default=2.0, help="Max workspace size in GB for TRT builder")
    
    args = parser.parse_args()
    
    # Resolve relative path if run from tools directory
    script_dir = Path(__file__).parent.absolute()
    weights_abs = script_dir / args.weights
    
    export_model(str(weights_abs.resolve()), args.workspace)
