# Face gate demo models

The app uses these unmodified OpenCV Zoo models locally. YuNet detects faces and locates landmarks. SFace takes an aligned crop and produces a feature vector for comparison with registered samples. The camera images and enrolled samples stay on the computer.

| ONNX file | OpenCV Zoo source | SHA-256 | License |
| --- | --- | --- | --- |
| `face_detection_yunet_2023mar.onnx` | [YuNet at f12e1279](https://github.com/opencv/opencv_zoo/blob/f12e12798e8314f7c074a6656816c048dcc95b7a/models/face_detection_yunet/face_detection_yunet_2023mar.onnx) | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` | [MIT](LICENSE.YuNet) |
| `face_recognition_sface_2021dec_int8.onnx` | [SFace int8 at 088c3571](https://github.com/opencv/opencv_zoo/blob/088c3571ec70df15100a5e4c26894d95951e92e9/models/face_recognition_sface/face_recognition_sface_2021dec_int8.onnx) | `2b0e941e6f16cc048c20aee0c8e31f569118f65d702914540f7bfdc14048d78a` | [Apache-2.0](LICENSE.SFace) |
