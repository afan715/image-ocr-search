图片 OCR 本地文字检索工具（SQLite 缓存版）该脚本是一个基于 Tkinter 开发的桌面 GUI 工具，用于批量扫描指定文件夹下的图片（如证件、截图），并通过 OCR 提取其中的文字进行关键字检索。

  核心功能与实现模块：SQLite 本地识别缓存机制 (_init_database, _get_cached_ocr, _save_cached_ocr)：首次识别后，将图片路径、修改时间 (mtime)、文件大小与 OCR 识别文本存入本地 SQLite 数据库 (ocr_cache.db)。

后续再次检索同一图片时直接命中缓存，大幅提升二次搜索速度。  图像预处理与 RapidOCR 识别 (_process_single_image)：使用 RapidOCR 离线识别引擎。在识别前对超大尺寸图片进行 Lanczos 采样等比例缩放（最大边限制为 1024 像素），在保障识别率的同时优化处理性能。  

多线程并行扫描 (ThreadPoolExecutor)：引入 concurrent.futures.ThreadPoolExecutor 线程池并发处理图片识别，结合数据库锁 (threading.Lock) 确保多线程读写 SQLite 时不发生死锁。  

桌面交互与快速定位 (ImageTextSearcherGUI)：提供可视化界面展示扫描进度与匹配结果。双击列表项即可调用 explorer /select 命令，直接在 Windows 资源管理器中高亮定位对应文件。  

系统集成与托盘管理 (toggle_context_menu, hide_to_tray)：支持开机自启设置，并可通过注册表为 Windows 文件夹右键菜单添加“搜索文件夹中的图片文字内容”选项。主窗口关闭时自动缩至系统托盘常驻。