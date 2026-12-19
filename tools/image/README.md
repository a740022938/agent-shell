# image/

图像类工具的落点，一个文件一项能力，例如：

- `降噪.py` → 调 SCUNet（`models/scunet/scunet_color_real_psnr.pth`）
- `超分.py` → 调 SUPIR
- `抠图.py` → 调 BiRefNet
- `修复.py` → LaMa 局部重绘

约定：入参只传图片路径与挡位，工具内部自己切 venv / 找模型，把输出路径返回给模型。
