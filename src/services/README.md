# src/services

Pure helpers with no state and no I/O beyond the bytes they are given.

| File | Role |
| :--- | :--- |
| `image_compressor.py` | `crop_jpeg` cuts every upload photo to a 16:9 region (around the Argus vehicle box plus padding, or the frame's centre) and encodes it once at JPEG quality 85 |

Both return their input unchanged when the image cannot be decoded.
