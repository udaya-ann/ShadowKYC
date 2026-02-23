try:
    from deepface import DeepFace
    import cv2
    import numpy as np
    print("DeepFace imported successfully")
    
    # Create a dummy image
    img = np.zeros((224, 224, 3), dtype=np.uint8)
    cv2.putText(img, "Test", (50, 50), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
    
    # Try represent
    print("Testing represent...")
    res = DeepFace.represent(img, model_name="VGG-Face", enforce_detection=False)
    print(f"Embedding size: {len(res[0]['embedding'])}")
    print("DeepFace test passed")
except Exception as e:
    print(f"DeepFace test failed: {e}")
