import sys
import os
import winreg
import subprocess
import threading
import ctypes
import sqlite3
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from PIL import Image
from rapidocr_onnxruntime import RapidOCR
import pystray
from pystray import MenuItem as item

APP_NAME = "ImageOCRSearchTool"
REG_RUN_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
REG_SHELL_PATH = r"Directory\shell\ImageOCRSearch"

# 降低进程优先级，保证系统流畅度
try:
    ctypes.windll.kernel32.SetPriorityClass(-1, 0x00004000)
except Exception:
    pass


class ImageTextSearcherGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("图片 OCR 文字检索工具 (数据库加速版)")
        self.ocr_engine = None
        self.ocr_lock = threading.Lock()  # 新增：RapidOCR 引擎专用线程锁
        self.is_searching = False
        # 获取程序根目录（兼容源码运行与 PyInstaller 打包）
        if getattr(sys, 'frozen', False):
            self.app_dir = os.path.dirname(sys.executable)
            self.base_dir = getattr(sys, '_MEIPASS', self.app_dir)
        else:
            self.app_dir = os.path.dirname(os.path.abspath(__file__))
            self.base_dir = self.app_dir

        # 图标路径
        self.icon_path = os.path.join(self.base_dir, "app_v2.ico")
        if os.path.exists(self.icon_path):
            self.root.iconbitmap(self.icon_path)

        # 数据库存储路径及线程锁
        self.db_path = os.path.join(self.app_dir, "ocr_cache.db")
        self.db_lock = threading.Lock()
        self._init_database()

        self.root.geometry("780x580")
        self.root.minsize(680, 480)

        self.style = ttk.Style()
        self.style.theme_use("vista")

        self.tray_icon = None

        self._build_ui()
        self._check_initial_args()
        self._sync_autostart_checkbox()

        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

    def _init_database(self):
        """初始化 SQLite 数据库表架构"""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS ocr_cache (
                    file_path TEXT PRIMARY KEY,
                    mtime REAL,
                    size INTEGER,
                    ocr_text TEXT
                )
            """)
            # 新增 key-value 配置表，用于持久化记忆上一次选中的路径等设置
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS app_config (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)
            conn.commit()

    def _get_config(self, key, default=None):
        """读取持久化配置"""
        with self.db_lock:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT value FROM app_config WHERE key = ?", (key,))
                row = cursor.fetchone()
                return row[0] if row else default

    def _save_config(self, key, value):
        """写入持久化配置"""
        with self.db_lock:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO app_config (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """, (key, str(value)))
                conn.commit()

    def _get_cached_ocr(self, file_path_str, mtime, size):
        """从 SQLite 检索缓存的 OCR 结果"""
        with self.db_lock:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT ocr_text FROM ocr_cache WHERE file_path = ? AND mtime = ? AND size = ?",
                    (file_path_str, mtime, size)
                )
                row = cursor.fetchone()
                return row[0] if row else None

    def _save_cached_ocr(self, file_path_str, mtime, size, ocr_text):
        """保存或更新 OCR 识别结果至 SQLite"""
        with self.db_lock:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO ocr_cache (file_path, mtime, size, ocr_text)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(file_path) DO UPDATE SET
                        mtime = excluded.mtime,
                        size = excluded.size,
                        ocr_text = excluded.ocr_text
                """, (file_path_str, mtime, size, ocr_text))
                conn.commit()

    def _build_ui(self):
        folder_frame = ttk.LabelFrame(self.root, text=" 目录设置 ", padding=10)
        folder_frame.pack(fill="x", padx=10, pady=5)

        self.folder_var = tk.StringVar()
        folder_entry = ttk.Entry(folder_frame, textvariable=self.folder_var, state="readonly")
        folder_entry.pack(side="left", fill="x", expand=True, padx=(0, 5))

        btn_browse = ttk.Button(folder_frame, text="选择文件夹", command=self.browse_folder)
        btn_browse.pack(side="right")

        search_frame = ttk.LabelFrame(self.root, text=" 关键字检索 ", padding=10)
        search_frame.pack(fill="x", padx=10, pady=5)

        self.keyword_var = tk.StringVar()
        search_entry = ttk.Entry(search_frame, textvariable=self.keyword_var)
        search_entry.pack(side="left", fill="x", expand=True, padx=(0, 5))
        search_entry.bind("<Return>", lambda event: self.start_search())

        self.btn_search = ttk.Button(search_frame, text="开始搜索", command=self.start_search)
        self.btn_search.pack(side="right")

        result_frame = ttk.LabelFrame(self.root, text=" 匹配结果 (双击列表项高亮定位文件) ", padding=10)
        result_frame.pack(fill="both", expand=True, padx=10, pady=5)

        columns = ("filename", "path", "preview")
        self.tree = ttk.Treeview(result_frame, columns=columns, show="headings")
        self.tree.heading("filename", text="文件名")
        self.tree.heading("path", text="完整路径")
        self.tree.heading("preview", text="识别出的摘要文本")

        self.tree.column("filename", width=180, anchor="w")
        self.tree.column("path", width=280, anchor="w")
        self.tree.column("preview", width=240, anchor="w")

        scrollbar = ttk.Scrollbar(result_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.tree.bind("<Double-1>", self.on_double_click)

        status_frame = ttk.Frame(self.root, padding=(10, 5))
        status_frame.pack(fill="x")

        self.status_var = tk.StringVar(value="状态: 就绪")
        self.status_label = ttk.Label(status_frame, textvariable=self.status_var)
        self.status_label.pack(side="left")

        self.autostart_var = tk.BooleanVar()
        chk_autostart = ttk.Checkbutton(
            status_frame, text="开机自启", variable=self.autostart_var, command=self.toggle_autostart
        )
        chk_autostart.pack(side="right", padx=(10, 0))

        self.context_menu_var = tk.BooleanVar()
        chk_context = ttk.Checkbutton(
            status_frame, text="添加右键菜单选项", variable=self.context_menu_var, command=self.toggle_context_menu
        )
        chk_context.pack(side="right")

        bottom_frame = ttk.Frame(self.root, padding=10)
        bottom_frame.pack(fill="x")

        btn_locate = ttk.Button(bottom_frame, text="定位到选中文件位置", command=self.locate_selected)
        btn_locate.pack(side="right")

    def create_tray_image(self):
        # 1. 优先读取专门的托盘图标
        tray_ico_path = os.path.join(self.base_dir, "tray.ico")
        if os.path.exists(tray_ico_path):
            return Image.open(tray_ico_path)
        
        # 2. 读取主图标并进行最大化充盈处理
        if os.path.exists(self.icon_path):
            try:
                base_img = Image.open(self.icon_path).convert("RGBA")
                
                # 重新计算 Alpha 通道，忽略微弱边缘，实现绝对紧密的裁切
                alpha = base_img.split()[3]
                threshold_alpha = alpha.point(lambda p: 255 if p > 30 else 0)
                bbox = threshold_alpha.getbbox()
                if bbox:
                    base_img = base_img.crop(bbox)
                
                w, h = base_img.size
                canvas_size = 64
                
                # 扁平图像优化：优先将宽度强制拉满到 64 像素
                scale = canvas_size / w
                nw, nh = canvas_size, max(1, int(h * scale))
                
                # 如果高度溢出才按高度缩放
                if nh > canvas_size:
                    scale = canvas_size / h
                    nw, nh = max(1, int(w * scale)), canvas_size
                
                resized = base_img.resize((nw, nh), Image.Resampling.LANCZOS)
                
                # 创建全透明底座并居中贴合
                tray_canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
                paste_y = (canvas_size - nh) // 2
                tray_canvas.paste(resized, (0, paste_y), resized)
                
                return tray_canvas
            except Exception:
                pass

        # 3. 兜底备用图标
        img = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
        from PIL import ImageDraw
        draw = ImageDraw.Draw(img)
        draw.ellipse([8, 20, 28, 44], fill=(20, 20, 20, 255), outline=(200, 200, 200, 255), width=2)
        draw.ellipse([36, 20, 56, 44], fill=(20, 20, 20, 255), outline=(200, 200, 200, 255), width=2)
        draw.ellipse([42, 26, 50, 34], fill=(255, 0, 0, 255))
        return img
    
    def hide_to_tray(self):
        self.root.withdraw()
        if self.tray_icon is None:
            menu = pystray.Menu(
                item('显示主界面', self.show_from_tray, default=True),
                item('退出软件', self.quit_app)
            )
            image = self.create_tray_image()
            self.tray_icon = pystray.Icon(APP_NAME, image, "图片 OCR 文字检索工具", menu)
            threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def show_from_tray(self, icon=None, item=None):
        if self.tray_icon:
            self.tray_icon.stop()
            self.tray_icon = None
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def quit_app(self, icon=None, item=None):
        if self.tray_icon:
            self.tray_icon.stop()
        self.root.destroy()
        sys.exit(0)

    def _check_initial_args(self):
        # 1. 如果通过右键菜单或命令行传入了参数，最高优先级使用传入路径
        if len(sys.argv) > 1:
            target_path = sys.argv[1]
            if os.path.isdir(target_path):
                self.folder_var.set(target_path)

        # 2. 未传入参数时，尝试从数据库读取上次关机前记录的路径
        if not self.folder_var.get():
            last_folder = self._get_config("last_folder")
            if last_folder and os.path.exists(last_folder):
                self.folder_var.set(last_folder)

        # 3. 既没有参数，也没有历史有效记录时，兜底定位到桌面
        if not self.folder_var.get():
            desktop_path = str(Path.home() / "Desktop")
            if os.path.exists(desktop_path):
                self.folder_var.set(desktop_path)

        self.context_menu_var.set(self._is_context_menu_enabled())

    def _get_execution_cmd(self):
        # 确保开机自启时，不仅指向 exe，还把工作目录锁定在 exe 所在的文件夹
        if getattr(sys, 'frozen', False):
            exe_path = sys.executable
        else:
            pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            exe_path = pythonw if os.path.exists(pythonw) else sys.executable
            
        # 使用 cmd 启动可以完美解决工作目录和路径空格、中文的问题
        # start /d "工作目录" "程序路径"
        work_dir = os.path.dirname(exe_path)
        return f'cmd.exe /c start "" /d "{work_dir}" "{exe_path}"'

    def _sync_autostart_checkbox(self):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_RUN_PATH, 0, winreg.KEY_READ)
            winreg.QueryValueEx(key, APP_NAME)
            winreg.CloseKey(key)
            self.autostart_var.set(True)
        except FileNotFoundError:
            self.autostart_var.set(False)

    def toggle_autostart(self):
        enable = self.autostart_var.get()
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_RUN_PATH, 0, winreg.KEY_ALL_ACCESS)
            if enable:
                cmd = self._get_execution_cmd()
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
        except Exception as e:
            messagebox.showerror("错误", f"修改开机自启状态失败: {e}")
            self.autostart_var.set(not enable)

    def _is_context_menu_enabled(self):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_SHELL_PATH, 0, winreg.KEY_READ)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            return False

    def toggle_context_menu(self):
        enable = self.context_menu_var.get()
        try:
            if enable:
                key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_SHELL_PATH)
                winreg.SetValue(key, "", winreg.REG_SZ, "搜索文件夹中的图片文字内容")
                cmd_key = winreg.CreateKey(key, "command")
                winreg.SetValue(cmd_key, "", winreg.REG_SZ, self._get_execution_cmd())
                winreg.CloseKey(cmd_key)
                winreg.CloseKey(key)
            else:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, f"{REG_SHELL_PATH}\\command")
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_SHELL_PATH)
        except Exception as e:
            messagebox.showerror("错误", f"设置右键菜单失败: {e}")
            self.context_menu_var.set(not enable)

    def browse_folder(self):
        """选择文件夹：记录选中的路径并写入数据库保存"""
        current_path = self.folder_var.get().strip()
        desktop_path = str(Path.home() / "Desktop")

        initial_dir = current_path if (current_path and os.path.exists(current_path)) else desktop_path

        selected = filedialog.askdirectory(
            title="选择存有证件/图片的文件夹",
            initialdir=initial_dir
        )
        if selected:
            self.folder_var.set(selected)
            self._save_config("last_folder", selected)  # 永久持久化存入 SQLite 数据库

    def start_search(self):
        folder = self.folder_var.get().strip()
        keyword = self.keyword_var.get().strip()

        if not folder:
            messagebox.showwarning("提示", "请先选择要检索的文件夹！")
            return

        if not keyword:
            messagebox.showwarning("提示", "请输入搜索关键字！")
            return

        for item in self.tree.get_children():
            self.tree.delete(item)

        self.btn_search.config(state="disabled")
        threading.Thread(target=self._run_ocr_search, args=(folder, keyword), daemon=True).start()

    def _process_single_image(self, img_path, keyword):
        try:
            file_path_str = str(img_path.resolve())
            stat_info = img_path.stat()
            mtime = stat_info.st_mtime
            size = stat_info.st_size

            # 1. 优先查 SQLite 数据库缓存
            full_text = self._get_cached_ocr(file_path_str, mtime, size)

            # 2. 未命中缓存时进行识别
            if full_text is None:
                with Image.open(img_path) as img:
                    img = img.convert("RGB")
                    w, h = img.size
                    max_dim = 1024
                    if max(w, h) > max_dim:
                        scale = max_dim / float(max(w, h))
                        new_size = (int(w * scale), int(h * scale))
                        img = img.resize(new_size, Image.Resampling.LANCZOS)

                    # 加锁调用 OCR 引擎，防止 ONNX Runtime 多线程并发崩溃
                    with self.ocr_lock:
                        if self.ocr_engine is None:
                            self.ocr_engine = RapidOCR()
                        result, _ = self.ocr_engine(img)

                full_text = "".join([line[1] for line in result]) if result else ""
                
                # 只有成功拿到结果或正常结束时才写入数据库
                self._save_cached_ocr(file_path_str, mtime, size, full_text)

            if keyword in full_text:
                return (img_path.name, file_path_str, full_text)

        except Exception as e:
            # 记录异常方便排查
            print(f"识别图片失败 [{img_path.name}]: {e}")
        return None

    def _run_ocr_search(self, folder, keyword):
        try:
            folder_path = Path(folder)
            valid_extensions = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
            image_paths = [p for p in folder_path.rglob("*") if p.suffix.lower() in valid_extensions]
            total = len(image_paths)

            if total == 0:
                self.status_var.set("状态: 选择的文件夹内未找到有效图片")
                self.btn_search.config(state="normal")
                return

            matched_count = 0
            processed = 0

            max_workers = min(4, os.cpu_count() or 2)
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {executor.submit(self._process_single_image, path, keyword): path for path in image_paths}

                for future in as_completed(futures):
                    processed += 1
                    img_path = futures[future]
                    self.status_var.set(f"状态: 检索中 ({processed}/{total}) - {img_path.name}")

                    res = future.result()
                    if res:
                        matched_count += 1
                        self.tree.insert("", "end", values=res)

            self.status_var.set(f"状态: 完成。扫描 {total} 张图片，找到 {matched_count} 张匹配图片")

        except Exception as e:
            self.status_var.set(f"状态: 发生异常 - {e}")
        finally:
            self.btn_search.config(state="normal")

    def locate_selected(self):
        selected_item = self.tree.selection()
        if not selected_item:
            messagebox.showinfo("提示", "请先在列表中选中一张图片")
            return

        item_values = self.tree.item(selected_item[0], "values")
        file_path = item_values[1]
        self.open_in_explorer(file_path)

    def on_double_click(self, event):
        self.locate_selected()

    def open_in_explorer(self, file_path):
        path = Path(file_path)
        if path.exists():
            subprocess.run(f'explorer /select,"{path.resolve()}"', shell=True)
        else:
            messagebox.showerror("错误", "找不到该文件，可能已被移动或删除")


if __name__ == "__main__":
    # 强制将当前工作目录切换到 exe 所在绝对路径，防止后台静默启动时找不到 ocr_cache.db
    if getattr(sys, 'frozen', False):
        os.chdir(os.path.dirname(sys.executable))
    
    root = tk.Tk()
    app = ImageTextSearcherGUI(root)
    root.mainloop()