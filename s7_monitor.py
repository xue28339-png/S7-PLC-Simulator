#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7-1500 PLC 模拟器监控界面
===========================
基于 Python 内置 tkinter，无需额外安装 GUI 库。

功能:
  - 启动/停止 S7 模拟服务器
  - 实时监控 DB1/DB2/M区/I区/Q区 数据
  - 双击数据点可手动修改数值（测试上位机写功能）
  - 显示本机网络信息，方便笔记本B配置连接
  - 客户端连接日志

作者: AI Assistant
"""

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import threading
import time
import struct
import random
import math
import socket
import sys

import snap7
from snap7.server import Server, SrvArea, CPUState

# =============================================================================
# 配置与辅助函数 (复用 s7_server.py 逻辑)
# =============================================================================

AREA_CONFIG = {
    'DB': {1: 1024, 2: 512, 3: 256, 4: 1024},
    'MK': 512,
    'PE': 256,
    'PA': 256,
    'TM': 64,
    'CT': 64,
}

UPDATE_INTERVAL = 0.5

# --- S7 数据类型辅助函数 ---
def set_bool(data: bytearray, byte_index: int, bit_index: int, value: bool):
    if value:
        data[byte_index] |= (1 << bit_index)
    else:
        data[byte_index] &= ~(1 << bit_index)

def get_bool(data: bytearray, byte_index: int, bit_index: int) -> bool:
    return bool(data[byte_index] & (1 << bit_index))

def set_int(data: bytearray, byte_index: int, value: int):
    data[byte_index:byte_index + 2] = struct.pack('>h', value)

def get_int(data: bytearray, byte_index: int) -> int:
    return struct.unpack_from('>h', data, byte_index)[0]

def set_dint(data: bytearray, byte_index: int, value: int):
    data[byte_index:byte_index + 4] = struct.pack('>i', value)

def get_dint(data: bytearray, byte_index: int) -> int:
    return struct.unpack_from('>i', data, byte_index)[0]

def set_real(data: bytearray, byte_index: int, value: float):
    data[byte_index:byte_index + 4] = struct.pack('>f', value)

def get_real(data: bytearray, byte_index: int) -> float:
    return struct.unpack_from('>f', data, byte_index)[0]

def set_word(data: bytearray, byte_index: int, value: int):
    data[byte_index:byte_index + 2] = struct.pack('>H', value)

def set_dword(data: bytearray, byte_index: int, value: int):
    data[byte_index:byte_index + 4] = struct.pack('>I', value)


# =============================================================================
# 数据模拟线程
# =============================================================================

class DataSimulator:
    def __init__(self, areas: dict, log_callback=None):
        self.areas = areas
        self.running = False
        self.thread = None
        self.tick = 0
        self.log = log_callback or (lambda x: None)
        self.db1_auto = True  # DB1 是否自动模拟变化

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        self.log("[Simulator] 数据模拟线程已启动")

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        self.log("[Simulator] 数据模拟线程已停止")

    def _loop(self):
        while self.running:
            try:
                self._update_db1()
                self._update_db2()
                self._update_pe()
                self._update_mk()
                self.tick += 1
                time.sleep(UPDATE_INTERVAL)
            except Exception as e:
                self.log(f"[Simulator] 更新异常: {e}")

    def _update_db1(self):
        if not self.db1_auto:
            return
        db1 = self.areas['DB'][1]
        # Bool 位（DBX0.0 ~ DBX0.7）完全留给用户/上位机控制，Simulator 不覆盖
        # 只更新模拟量（温度、压力、流量、转速、计数）
        set_real(db1, 2, 25.0)
        set_real(db1, 6, 25.0 + 5.0 * math.sin(self.tick * 0.1))
        set_real(db1, 10, 1.0)
        set_real(db1, 14, 1.0 + random.uniform(-0.1, 0.1))
        set_real(db1, 18, 12.5 + random.uniform(-0.5, 0.5))
        set_dint(db1, 22, int(self.tick * 2.3) % 100000)
        set_int(db1, 26, 1500 if self.tick % 40 < 30 else 0)
        set_dint(db1, 28, (self.tick // 5) % 10000)

    def _update_db2(self):
        db2 = self.areas['DB'][2]
        status = 2 if self.tick % 20 < 15 else 1
        if self.tick % 100 == 0:
            status = 3
        set_word(db2, 0, status)
        set_dint(db2, 2, self.tick)
        set_dint(db2, 6, 0x1001 if status == 3 else 0)
        set_dint(db2, 10, (self.tick // 200) + 1000)

    def _update_pe(self):
        pe = self.areas['PE']
        set_bool(pe, 0, 0, self.tick % 10 < 5)
        set_bool(pe, 0, 1, self.tick % 10 >= 5)
        set_bool(pe, 0, 2, self.tick % 20 < 2)
        set_bool(pe, 0, 3, self.tick % 8 == 0)
        set_bool(pe, 0, 4, True)
        set_bool(pe, 0, 5, self.tick % 50 > 45)

    def _update_mk(self):
        mk = self.areas['MK']
        set_bool(mk, 0, 0, self.tick % 20 < 15)
        set_bool(mk, 0, 1, self.tick % 20 >= 15)
        set_bool(mk, 0, 2, self.tick % 100 < 2)
        set_bool(mk, 0, 3, self.tick % 40 < 20)


# =============================================================================
# 服务器后台线程
# =============================================================================

class S7ServerThread:
    def __init__(self, log_callback=None):
        self.server = Server()
        self.areas = {
            'DB': {},
            'MK': bytearray(AREA_CONFIG['MK']),
            'PE': bytearray(AREA_CONFIG['PE']),
            'PA': bytearray(AREA_CONFIG['PA']),
            'TM': bytearray(AREA_CONFIG['TM']),
            'CT': bytearray(AREA_CONFIG['CT']),
        }
        self.simulator = None
        self.running = False
        self.thread = None
        self.log = log_callback or (lambda x: None)
        self.lock = threading.Lock()

    def start(self):
        if self.running:
            return
        # 重新创建 Server 对象（避免 destroy 后无法重用）
        self.server = Server()

        # 清空并初始化所有区域为 0 / False
        for db_num, size in AREA_CONFIG['DB'].items():
            self.areas['DB'][db_num] = bytearray(size)
        for key in ['MK', 'PE', 'PA', 'TM', 'CT']:
            self.areas[key] = bytearray(len(self.areas[key]))

        # 注册区域
        for db_num, size in AREA_CONFIG['DB'].items():
            buf = self.areas['DB'][db_num]
            self.server.register_area(SrvArea.DB, db_num, buf)

        self.server.register_area(SrvArea.MK, 0, self.areas['MK'])
        self.server.register_area(SrvArea.PE, 0, self.areas['PE'])
        self.server.register_area(SrvArea.PA, 0, self.areas['PA'])
        self.server.register_area(SrvArea.TM, 0, self.areas['TM'])
        self.server.register_area(SrvArea.CT, 0, self.areas['CT'])

        self.server.set_cpu_status(CPUState.RUN.value)
        self.server.start(tcp_port=102)

        self.running = True
        self.thread = threading.Thread(target=self._server_loop, daemon=True)
        self.thread.start()
        self.log("[Server] S7-1500 模拟服务器已启动，监听端口 102")

    def _server_loop(self):
        """服务器已在外部线程中运行，此处只需保持存活"""
        while self.running:
            time.sleep(0.5)

    def stop(self):
        if not self.running:
            return
        self.running = False
        if self.simulator:
            self.simulator.stop()
        try:
            self.server.stop()
            self.server.destroy()
        except Exception as e:
            self.log(f"[Server] 停止时异常: {e}")
        self.log("[Server] 服务器已停止")


# =============================================================================
# 主界面
# =============================================================================

class S7MonitorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("S7-1500 PLC 模拟器监控台")
        self.root.geometry("1100x750")
        self.root.minsize(900, 600)

        # 样式配置
        self.bg_color = "#f0f2f5"
        self.accent_color = "#2196f3"
        self.ok_color = "#4caf50"
        self.warn_color = "#ff9800"
        self.error_color = "#f44336"
        self.text_color = "#333333"

        self.root.configure(bg=self.bg_color)
        self.style = ttk.Style()
        self.style.theme_use('clam')
        self.style.configure("TFrame", background=self.bg_color)
        self.style.configure("TLabel", background=self.bg_color, foreground=self.text_color, font=("Microsoft YaHei", 10))
        self.style.configure("TButton", font=("Microsoft YaHei", 10))
        self.style.configure("Header.TLabel", font=("Microsoft YaHei", 14, "bold"), foreground=self.accent_color)
        self.style.configure("StatusRun.TLabel", font=("Microsoft YaHei", 11, "bold"), foreground=self.ok_color)
        self.style.configure("StatusStop.TLabel", font=("Microsoft YaHei", 11, "bold"), foreground=self.error_color)

        self.server_thread = None
        self.ui_update_id = None

        self._build_ui()
        self._get_network_info()
        self._schedule_ui_update()

    # -------------------------------------------------------------------------
    # UI 构建
    # -------------------------------------------------------------------------
    def _build_ui(self):
        # 顶部标题栏
        header = ttk.Frame(self.root)
        header.pack(fill=tk.X, padx=15, pady=10)

        ttk.Label(header, text="S7-1500 PLC 模拟器监控台", style="Header.TLabel").pack(side=tk.LEFT)

        self.btn_start = ttk.Button(header, text="▶ 启动服务器", command=self._on_start)
        self.btn_start.pack(side=tk.RIGHT, padx=5)

        self.btn_stop = ttk.Button(header, text="⏹ 停止服务器", command=self._on_stop, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.RIGHT, padx=5)

        # 自动模拟功能已移除，所有数据由用户/上位机手动控制

        # 状态栏
        status_bar = ttk.Frame(self.root)
        status_bar.pack(fill=tk.X, padx=15, pady=(0, 10))

        self.lbl_status = ttk.Label(status_bar, text="状态: 已停止", style="StatusStop.TLabel")
        self.lbl_status.pack(side=tk.LEFT)

        # 主内容区 (左右分栏)
        main_pane = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        main_pane.pack(fill=tk.BOTH, expand=True, padx=15, pady=5)

        # 左侧面板
        left_frame = ttk.Frame(main_pane)
        main_pane.add(left_frame, weight=3)

        # 网络信息卡片
        self._build_network_card(left_frame)
        # PLC 参数卡片
        self._build_plc_params_card(left_frame)
        # 网线直连配置提示
        self._build_direct_link_card(left_frame)
        # DB1 关键数据卡片
        self._build_live_data_card(left_frame)

        # 右侧面板
        right_frame = ttk.Frame(main_pane)
        main_pane.add(right_frame, weight=5)

        # 数据明细 (Notebook 标签页)
        self._build_data_notebook(right_frame)
        # 日志区域
        self._build_log_area(right_frame)

    def _build_network_card(self, parent):
        card = tk.LabelFrame(parent, text=" 网络信息 ", bg=self.bg_color, fg=self.accent_color,
                             font=("Microsoft YaHei", 10, "bold"), padx=10, pady=8)
        card.pack(fill=tk.X, pady=(0, 10))

        self.net_labels = {}

        # 主机名
        row = ttk.Frame(card)
        row.pack(fill=tk.X, pady=2)
        ttk.Label(row, text="主机名:", width=12).pack(side=tk.LEFT)
        lbl = ttk.Label(row, text="", font=("Microsoft YaHei", 10, "bold"))
        lbl.pack(side=tk.LEFT)
        self.net_labels["hostname"] = lbl

        # IP 列表容器
        row = ttk.Frame(card)
        row.pack(fill=tk.X, pady=2)
        ttk.Label(row, text="本机 IP:", width=12).pack(side=tk.LEFT)
        self.ip_list_frame = ttk.Frame(card)
        self.ip_list_frame.pack(fill=tk.X, pady=(0, 2))

        # 端口
        row = ttk.Frame(card)
        row.pack(fill=tk.X, pady=2)
        ttk.Label(row, text="监听端口:", width=12).pack(side=tk.LEFT)
        lbl = ttk.Label(row, text="102", font=("Microsoft YaHei", 10, "bold"))
        lbl.pack(side=tk.LEFT)
        self.net_labels["port"] = lbl

    def _build_plc_params_card(self, parent):
        card = tk.LabelFrame(parent, text=" PLC 连接参数 (笔记本B填写) ", bg=self.bg_color, fg=self.accent_color,
                             font=("Microsoft YaHei", 10, "bold"), padx=10, pady=8)
        card.pack(fill=tk.X, pady=(0, 10))

        params = [
            ("IP 地址", "等待启动..."),
            ("Rack", "0"),
            ("Slot", "0"),
            ("机种", "S7-1500"),
            ("端口", "102"),
        ]
        self.param_labels = {}
        for name, val in params:
            row = ttk.Frame(card)
            row.pack(fill=tk.X, pady=2)
            ttk.Label(row, text=f"{name}:", width=12).pack(side=tk.LEFT)
            lbl = ttk.Label(row, text=val, font=("Microsoft YaHei", 10, "bold"), foreground=self.ok_color)
            lbl.pack(side=tk.LEFT)
            self.param_labels[name] = lbl

    def _build_direct_link_card(self, parent):
        card = tk.LabelFrame(parent, text=" 网线直连配置提示 ", bg=self.bg_color, fg=self.warn_color,
                             font=("Microsoft YaHei", 10, "bold"), padx=10, pady=8)
        card.pack(fill=tk.X, pady=(0, 10))

        tips = [
            ("运行脚本", "setup_direct_link.ps1 (管理员)"),
            ("本机IP", "192.168.10.1 / 255.255.255.0"),
            ("笔记本B", "192.168.10.2 / 255.255.255.0"),
            ("HTTP网关", "http://192.168.10.1:8080"),
        ]
        for name, val in tips:
            row = ttk.Frame(card)
            row.pack(fill=tk.X, pady=2)
            ttk.Label(row, text=f"{name}:", width=10).pack(side=tk.LEFT)
            ttk.Label(row, text=val, font=("Microsoft YaHei", 9, "bold"), foreground=self.warn_color).pack(side=tk.LEFT)

    def _build_live_data_card(self, parent):
        card = tk.LabelFrame(parent, text=" DB1 实时过程数据 ", bg=self.bg_color, fg=self.accent_color,
                             font=("Microsoft YaHei", 10, "bold"), padx=10, pady=8)
        card.pack(fill=tk.X, pady=(0, 10))

        self.live_labels = {}
        live_items = [
            ("temp_pv", "温度实际值", "--", "°C"),
            ("press_pv", "压力实际值", "--", "MPa"),
            ("flow_pv", "流量瞬时值", "--", "m³/h"),
            ("speed", "电机转速", "--", "rpm"),
            ("count", "产品计数", "--", ""),
            ("batch", "当前批次", "--", ""),
        ]
        for key, name, val, unit in live_items:
            row = ttk.Frame(card)
            row.pack(fill=tk.X, pady=3)
            ttk.Label(row, text=f"{name}:", width=14).pack(side=tk.LEFT)
            lbl = ttk.Label(row, text=val, font=("Consolas", 11, "bold"), width=10)
            lbl.pack(side=tk.LEFT)
            self.live_labels[key] = lbl
            if unit:
                ttk.Label(row, text=unit, foreground="#666").pack(side=tk.LEFT)

    def _build_data_notebook(self, parent):
        card = tk.LabelFrame(parent, text=" 数据区域明细 (双击可修改) ", bg=self.bg_color, fg=self.accent_color,
                             font=("Microsoft YaHei", 10, "bold"), padx=5, pady=5)
        card.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        self.notebook = ttk.Notebook(card)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        # DB1 页
        self.tree_db1 = self._create_data_tree(self.notebook, "DB1 - 过程数据", [
            ("地址", 100), ("类型", 80), ("当前值", 120), ("描述", 250)
        ])
        self._fill_db1_items()

        # DB2 页
        self.tree_db2 = self._create_data_tree(self.notebook, "DB2 - 设备状态", [
            ("地址", 100), ("类型", 80), ("当前值", 120), ("描述", 250)
        ])
        self._fill_db2_items()

        # M区页
        self.tree_mk = self._create_data_tree(self.notebook, "M区 - 标志位", [
            ("地址", 100), ("类型", 80), ("当前值", 120), ("描述", 250)
        ])
        self._fill_mk_items()

        # I区页
        self.tree_pe = self._create_data_tree(self.notebook, "I区 - 输入", [
            ("地址", 100), ("类型", 80), ("当前值", 120), ("描述", 250)
        ])
        self._fill_pe_items()

        # Q区页
        self.tree_pa = self._create_data_tree(self.notebook, "Q区 - 输出", [
            ("地址", 100), ("类型", 80), ("当前值", 120), ("描述", 250)
        ])
        self._fill_pa_items()

        # 绑定双击编辑事件
        for tree in [self.tree_db1, self.tree_db2, self.tree_mk, self.tree_pe, self.tree_pa]:
            tree.bind("<Double-1>", lambda e, t=tree: self._on_double_click(e, t))

    def _create_data_tree(self, parent, title, columns):
        frame = ttk.Frame(parent)
        self.notebook.add(frame, text=title)

        cols = [c[0] for c in columns]
        tree = ttk.Treeview(frame, columns=cols, show="headings", height=12)
        for name, width in columns:
            tree.heading(name, text=name)
            tree.column(name, width=width, anchor=tk.CENTER)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        return tree

    def _fill_db1_items(self):
        self.db1_items = [
            ("DB1.DBX0.0", "Bool", "--", "系统运行标志"),
            ("DB1.DBX0.1", "Bool", "--", "自动模式标志"),
            ("DB1.DBX0.2", "Bool", "--", "故障标志"),
            ("DB1.DBD2", "REAL", "--", "温度设定值 (°C)"),
            ("DB1.DBD6", "REAL", "--", "温度实际值 (°C)"),
            ("DB1.DBD10", "REAL", "--", "压力设定值 (MPa)"),
            ("DB1.DBD14", "REAL", "--", "压力实际值 (MPa)"),
            ("DB1.DBD18", "REAL", "--", "流量瞬时值 (m³/h)"),
            ("DB1.DBD22", "DINT", "--", "累积流量"),
            ("DB1.DBW26", "INT", "--", "电机转速 (rpm)"),
            ("DB1.DBD28", "DINT", "--", "产品计数"),
        ]
        self.db1_item_ids = []
        for item in self.db1_items:
            item_id = self.tree_db1.insert("", tk.END, values=item)
            self.db1_item_ids.append(item_id)

    def _fill_db2_items(self):
        self.db2_items = [
            ("DB2.DBW0", "WORD", "--", "设备状态字 (0=停止,1=待机,2=运行,3=故障)"),
            ("DB2.DBD2", "DINT", "--", "运行时间 (秒)"),
            ("DB2.DBD6", "DINT", "--", "故障代码"),
            ("DB2.DBD10", "DINT", "--", "当前批次号"),
        ]
        for item in self.db2_items:
            self.tree_db2.insert("", tk.END, values=item)

    def _fill_mk_items(self):
        self.mk_items = [
            ("M0.0", "Bool", "--", "自动模式"),
            ("M0.1", "Bool", "--", "手动模式"),
            ("M0.2", "Bool", "--", "故障脉冲"),
            ("M0.3", "Bool", "--", "运行中"),
        ]
        for item in self.mk_items:
            self.tree_mk.insert("", tk.END, values=item)

    def _fill_pe_items(self):
        self.pe_items = [
            ("I0.0", "Bool", "--", "启动按钮"),
            ("I0.1", "Bool", "--", "停止按钮"),
            ("I0.2", "Bool", "--", "急停信号"),
            ("I0.3", "Bool", "--", "物料到位"),
            ("I0.4", "Bool", "--", "安全门关闭"),
            ("I0.5", "Bool", "--", "气压低报警"),
        ]
        for item in self.pe_items:
            self.tree_pe.insert("", tk.END, values=item)

    def _fill_pa_items(self):
        self.pa_items = [
            ("Q0.0", "Bool", "--", "电机运行输出"),
            ("Q0.1", "Bool", "--", "报警指示灯"),
            ("Q0.2", "Bool", "--", "电磁阀1"),
            ("Q0.3", "Bool", "--", "电磁阀2"),
        ]
        for item in self.pa_items:
            self.tree_pa.insert("", tk.END, values=item)

    def _build_log_area(self, parent):
        card = tk.LabelFrame(parent, text=" 连接日志 ", bg=self.bg_color, fg=self.accent_color,
                             font=("Microsoft YaHei", 10, "bold"), padx=5, pady=5)
        card.pack(fill=tk.X, pady=(0, 5))

        self.txt_log = tk.Text(card, height=6, state=tk.DISABLED, bg="#1e1e1e", fg="#d4d4d4",
                               font=("Consolas", 9), insertbackground="white")
        self.txt_log.pack(fill=tk.BOTH, expand=True)

        # 添加初始提示
        self._append_log("[Info] 请点击右上角 [启动服务器] 按钮开始模拟\n")
        self._append_log("[Info] 启动后，笔记本B的上位机可连接本机IP进行S7通信测试\n")

    # -------------------------------------------------------------------------
    # 事件处理
    # -------------------------------------------------------------------------
    def _on_start(self):
        if self.server_thread and self.server_thread.running:
            return
        try:
            self.server_thread = S7ServerThread(log_callback=self._append_log)
            self.server_thread.start()
            self.btn_start.config(state=tk.DISABLED)
            self.btn_stop.config(state=tk.NORMAL)
            # 自动模拟功能已移除
            self.lbl_status.config(text="状态: 运行中", style="StatusRun.TLabel")

            # 更新 PLC 参数中的 IP（优先用 192.168.10.1）
            ips = self._get_all_ips()
            preferred = [ip for ip in ips if ip.startswith('192.168.10.')]
            if preferred:
                self.param_labels["IP 地址"].config(text=preferred[0])
            elif ips:
                self.param_labels["IP 地址"].config(text=ips[0])
        except Exception as e:
            messagebox.showerror("启动失败", f"无法启动服务器:\n{e}")

    def _on_stop(self):
        if not self.server_thread:
            return
        self.server_thread.stop()
        self.server_thread = None
        self.btn_start.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        # 自动模拟功能已移除
        self.lbl_status.config(text="状态: 已停止", style="StatusStop.TLabel")
        self.param_labels["IP 地址"].config(text="等待启动...")

    def _on_double_click(self, event, tree):
        """双击编辑数据值"""
        if not self.server_thread or not self.server_thread.running:
            messagebox.showwarning("提示", "请先启动服务器")
            return

        row_id = tree.identify_row(event.y)
        if not row_id:
            return

        values = tree.item(row_id, "values")
        addr, dtype, cur_val, desc = values

        new_val = simpledialog.askstring("修改数值", f"地址: {addr}\n类型: {dtype}\n描述: {desc}\n\n请输入新值:",
                                          initialvalue=cur_val)
        if new_val is None:
            return

        try:
            self._write_value(addr, dtype, new_val)
            self._append_log(f"[Manual] 手动修改 {addr} = {new_val}")
            # 直接更新被修改行的显示，无需等待定时器
            cur_values = list(tree.item(row_id, "values"))
            cur_values[2] = new_val
            tree.item(row_id, values=tuple(cur_values))
            self.root.update_idletasks()
            # 同时刷新整个界面
            self._update_ui_data()
        except Exception as e:
            messagebox.showerror("写入失败", str(e))

    def _write_value(self, addr: str, dtype: str, value: str):
        """根据地址和数据类型写入值"""
        areas = self.server_thread.areas
        value = value.strip()

        if dtype == "Bool":
            val = value.lower() in ("true", "1", "yes", "on")
            # 解析地址，例如 DB1.DBX0.0 或 M0.0
            if addr.startswith("DB"):
                # DB1.DBX0.0  → parts = ["DB1", "DBX0", "0"]
                parts = addr.split(".")
                db_num = int(parts[0][2:])
                b = parts[1][3:] if len(parts) > 1 else "0"   # 从 "DBX0" 取字节 "0"
                bit = parts[2] if len(parts) > 2 else "0"      # 从 parts[2] 取位号
                byte_idx = int(b)
                bit_idx = int(bit)
                before = areas['DB'][db_num][byte_idx]
                set_bool(areas['DB'][db_num], byte_idx, bit_idx, val)
                after = areas['DB'][db_num][byte_idx]
                self._append_log(f"[Debug] {addr}: byte before=0x{before:02X}, after=0x{after:02X}, bit={bit_idx}, val={val}")
            elif addr.startswith("M"):
                b, bit = addr[1:].split(".")
                set_bool(areas['MK'], int(b), int(bit), val)
            elif addr.startswith("I"):
                b, bit = addr[1:].split(".")
                set_bool(areas['PE'], int(b), int(bit), val)
            elif addr.startswith("Q"):
                b, bit = addr[1:].split(".")
                set_bool(areas['PA'], int(b), int(bit), val)

        elif dtype == "INT":
            val = int(value)
            if addr.startswith("DB"):
                db_num = int(addr[2:addr.find(".")])
                offset = int(addr.split("W")[-1])
                set_int(areas['DB'][db_num], offset, val)

        elif dtype == "DINT" or dtype == "WORD":
            val = int(value)
            if addr.startswith("DB"):
                db_num = int(addr[2:addr.find(".")])
                if dtype == "DINT":
                    offset = int(addr.split("D")[-1])
                    set_dint(areas['DB'][db_num], offset, val)
                else:  # WORD
                    offset = int(addr.split("W")[-1])
                    set_word(areas['DB'][db_num], offset, val)

        elif dtype == "REAL":
            val = float(value)
            if addr.startswith("DB"):
                db_num = int(addr[2:addr.find(".")])
                offset = int(addr.split("D")[-1])
                set_real(areas['DB'][db_num], offset, val)

    # -------------------------------------------------------------------------
    # 数据刷新
    # -------------------------------------------------------------------------
    def _schedule_ui_update(self):
        self._update_ui_data()
        self.ui_update_id = self.root.after(500, self._schedule_ui_update)

    def _update_ui_data(self):
        if not self.server_thread or not self.server_thread.running:
            return

        areas = self.server_thread.areas

        # 更新左侧实时卡片
        db1 = areas['DB'][1]
        db2 = areas['DB'][2]
        self.live_labels["temp_pv"].config(text=f"{get_real(db1, 6):.2f}")
        self.live_labels["press_pv"].config(text=f"{get_real(db1, 14):.3f}")
        self.live_labels["flow_pv"].config(text=f"{get_real(db1, 18):.2f}")
        self.live_labels["speed"].config(text=f"{get_int(db1, 26)}")
        self.live_labels["count"].config(text=f"{get_dint(db1, 28)}")
        self.live_labels["batch"].config(text=f"{get_dint(db2, 10)}")

        # 更新 DB1 Treeview
        self._update_tree_item(self.tree_db1, 0, 2, f"{get_bool(db1, 0, 0)}")
        self._update_tree_item(self.tree_db1, 1, 2, f"{get_bool(db1, 0, 1)}")
        self._update_tree_item(self.tree_db1, 2, 2, f"{get_bool(db1, 0, 2)}")
        self._update_tree_item(self.tree_db1, 3, 2, f"{get_real(db1, 2):.2f}")
        self._update_tree_item(self.tree_db1, 4, 2, f"{get_real(db1, 6):.2f}")
        self._update_tree_item(self.tree_db1, 5, 2, f"{get_real(db1, 10):.3f}")
        self._update_tree_item(self.tree_db1, 6, 2, f"{get_real(db1, 14):.3f}")
        self._update_tree_item(self.tree_db1, 7, 2, f"{get_real(db1, 18):.2f}")
        self._update_tree_item(self.tree_db1, 8, 2, f"{get_dint(db1, 22)}")
        self._update_tree_item(self.tree_db1, 9, 2, f"{get_int(db1, 26)}")
        self._update_tree_item(self.tree_db1, 10, 2, f"{get_dint(db1, 28)}")

        # 更新 DB2 Treeview
        db2 = areas['DB'][2]
        self._update_tree_item(self.tree_db2, 0, 2,
                               f"{get_int(db2, 0)} ({self._status_text(get_int(db2, 0))})")
        self._update_tree_item(self.tree_db2, 1, 2,
                               f"{get_dint(db2, 2)}")
        self._update_tree_item(self.tree_db2, 2, 2,
                               f"0x{get_dint(db2, 6):04X}")
        self._update_tree_item(self.tree_db2, 3, 2,
                               f"{get_dint(db2, 10)}")

        # 更新 M区
        mk = areas['MK']
        self._update_tree_item(self.tree_mk, 0, 2, f"{get_bool(mk, 0, 0)}")
        self._update_tree_item(self.tree_mk, 1, 2, f"{get_bool(mk, 0, 1)}")
        self._update_tree_item(self.tree_mk, 2, 2, f"{get_bool(mk, 0, 2)}")
        self._update_tree_item(self.tree_mk, 3, 2, f"{get_bool(mk, 0, 3)}")

        # 更新 I区
        pe = areas['PE']
        self._update_tree_item(self.tree_pe, 0, 2, f"{get_bool(pe, 0, 0)}")
        self._update_tree_item(self.tree_pe, 1, 2, f"{get_bool(pe, 0, 1)}")
        self._update_tree_item(self.tree_pe, 2, 2, f"{get_bool(pe, 0, 2)}")
        self._update_tree_item(self.tree_pe, 3, 2, f"{get_bool(pe, 0, 3)}")
        self._update_tree_item(self.tree_pe, 4, 2, f"{get_bool(pe, 0, 4)}")
        self._update_tree_item(self.tree_pe, 5, 2, f"{get_bool(pe, 0, 5)}")

        # 更新 Q区 (显示 PA 区域内容)
        pa = areas['PA']
        self._update_tree_item(self.tree_pa, 0, 2, f"{get_bool(pa, 0, 0)}")
        self._update_tree_item(self.tree_pa, 1, 2, f"{get_bool(pa, 0, 1)}")
        self._update_tree_item(self.tree_pa, 2, 2, f"{get_bool(pa, 0, 2)}")
        self._update_tree_item(self.tree_pa, 3, 2, f"{get_bool(pa, 0, 3)}")

    def _update_tree_item(self, tree, row_index, col_index, new_value):
        """更新 Treeview 中指定行指定列的值（通过 row_index）"""
        children = tree.get_children()
        if row_index < len(children):
            item_id = children[row_index]
            col_name = tree.heading(f"#{col_index + 1}")['text']
            tree.set(item_id, col_name, new_value)

    def _status_text(self, code: int) -> str:
        return {0: "停止", 1: "待机", 2: "运行", 3: "故障"}.get(code, "未知")

    # -------------------------------------------------------------------------
    # 网络信息
    # -------------------------------------------------------------------------
    def _get_all_ips(self):
        """通过 ipconfig 获取所有非回环 IPv4 地址"""
        import subprocess
        import re
        try:
            result = subprocess.run(['ipconfig'], capture_output=True)
            # 尝试多种编码解析
            for enc in ['utf-8', 'gbk', 'gb2312', 'cp936']:
                try:
                    output = result.stdout.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                output = result.stdout.decode('utf-8', errors='ignore')
        except Exception:
            return []
        # 用正则精确提取 IPv4 地址
        ips = []
        for line in output.split('\n'):
            m = re.search(r'IPv4.*?[:：]\s*(\d+\.\d+\.\d+\.\d+)', line)
            if m:
                ip = m.group(1).strip()
                if ip and not ip.startswith('127.') and ip not in ips:
                    ips.append(ip)
        return ips

    def _get_network_info(self):
        hostname = socket.gethostname()
        self.net_labels["hostname"].config(text=hostname)
        ips = self._get_all_ips()

        # 清空旧 IP 列表
        for widget in self.ip_list_frame.winfo_children():
            widget.destroy()

        if ips:
            for ip in ips:
                row = ttk.Frame(self.ip_list_frame)
                row.pack(fill=tk.X, pady=1)
                if ip.startswith('192.168.10.'):
                    ttk.Label(row, text=f"  → {ip}", font=("Microsoft YaHei", 9, "bold"),
                              foreground=self.ok_color).pack(side=tk.LEFT)
                    ttk.Label(row, text=" (推荐)", font=("Microsoft YaHei", 9),
                              foreground=self.ok_color).pack(side=tk.LEFT)
                else:
                    ttk.Label(row, text=f"  → {ip}", font=("Microsoft YaHei", 9)).pack(side=tk.LEFT)
        else:
            ttk.Label(self.ip_list_frame, text="  (未能获取，请使用 ipconfig 查看)",
                      foreground="#999").pack(side=tk.LEFT)

    # -------------------------------------------------------------------------
    # 日志
    # -------------------------------------------------------------------------
    def _append_log(self, msg: str):
        timestamp = time.strftime("%H:%M:%S")
        full_msg = f"[{timestamp}] {msg}\n"
        self.txt_log.config(state=tk.NORMAL)
        self.txt_log.insert(tk.END, full_msg)
        self.txt_log.see(tk.END)
        self.txt_log.config(state=tk.DISABLED)

    # -------------------------------------------------------------------------
    # 关闭处理
    # -------------------------------------------------------------------------
    def on_closing(self):
        if self.ui_update_id:
            self.root.after_cancel(self.ui_update_id)
        if self.server_thread:
            self.server_thread.stop()
        self.root.destroy()


# =============================================================================
# 入口
# =============================================================================

def main():
    root = tk.Tk()
    app = S7MonitorApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.mainloop()


if __name__ == '__main__':
    main()
