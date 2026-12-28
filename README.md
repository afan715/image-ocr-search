# 图片 OCR 本地文字检索工具（SQLite 缓存版）

基于 **Tkinter + RapidOCR + SQLite** 的 Windows 桌面检索工具，用于批量扫描文件夹中的图片（证件、截图等）并按关键字检索文字，支持增量缓存加速与系统级快捷定位。

> 本地离线识别，不上传云端；使用前请注意证件隐私与合规要求。

## 核心功能
- **SQLite 缓存加速**：记录文件路径、`mtime`、文件大小与识别文本，二次检索直接命中缓存。
- **离线 OCR 与预处理**：基于 `RapidOCR` 识别，超大图片先等比缩放到最大边 `1024px`。
- **并发与锁保护**：`ThreadPoolExecutor` 多线程扫描，配合线程锁降低 ONNX Runtime 与 SQLite 冲突风险。
- **系统集成**：双击结果在资源管理器高亮定位，支持托盘常驻、开机自启与文件夹右键菜单。

## 文件说明
- `图片内容搜索.py`：主程序与 GUI 逻辑
- `app_v2.ico`：窗口与托盘图标
- `图片内容搜索.spec`：PyInstaller 打包配置
- `requirements.txt`：Python 依赖清单

<img width="782" height="612" alt="图片OCR文字检索工具(_2026-12-28" src="https://github.com/user-attachments/assets/de064be2-59c9-4c1c-a2b3-ffb024585325" />

## 快速开始
```bash
pip install -r requirements.txt
python 图片内容搜索.py
```

打包可选：
```bash
pyinstaller 图片内容搜索.spec
```

## 性能与缓存说明
- **本地 SQLite 缓存**：程序会在同级目录生成 `ocr_cache.db`，按文件路径、修改时间（`mtime`）与文件大小缓存识别结果及上次选择的目录。
- **首次扫描较慢**：当目标文件夹图片较多（如数百至上千张）时，首次全量扫描需要逐张执行离线 OCR 推理，耗时较长属于正常现象[cite: 10, 11]。
- **二次检索加速**：未修改的历史图片会直接命中缓存，跳过重复识别；仅新增或修改过的图片才会重新扫描[cite: 10, 11]。
- **清理与迁移提示**：如需释放空间或更换电脑，可连同 `ocr_cache.db` 一并备份或删除（删除后会触发重新建库与全量识别）[cite: 10, 11]。



