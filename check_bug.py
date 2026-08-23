import sys
sys.path.insert(0, "backend")

import numpy as np
from backend.ocr.providers.paddle_provider import PaddleOCRProvider

fake_image = np.zeros((100, 100, 3), dtype=np.uint8)

provider = PaddleOCRProvider()
print("Provider ban gaya. Ab extract_text call karte hain...")

text = provider.extract_text(fake_image, "image")
print("Text mila:", text)