# src/services

Pure helpers with no state and no I/O beyond the bytes they are given.

| File | Role |
| :--- | :--- |
| `image_compressor.py` | `compress_image_bytes` downscales and re-encodes a snapshot before upload; `crop_image_bytes` cuts an ANPR frame down to the vehicle box Argus reported |

Both return their input unchanged when the image cannot be decoded.
