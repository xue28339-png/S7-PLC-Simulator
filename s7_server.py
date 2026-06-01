#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7-1500 PLC 模拟服务器 (基于 Snap7)
========================================
功能说明:
- 模拟一台 S7-1500 PLC，支持 S7 协议通信
- 提供 DB块、M区、I区、Q区 的数据读写
- 支持数据动态变化（计数器、随机数、正弦波），模拟真实 PLC 运行状态
- 支持多客户端同时连接

适用场景:
- 无实物 PLC 时，测试上位机软件的 S7 通信功能
- 两台笔记本组网测试（本机作为 PLC 端）

连接参数:
- Rack: 0
- Slot: 0  (S7-1500 默认)
- 端口: 102 (S7 协议标准端口)
- 机种/系列: S7-1500
"""

import sys
import time
import struct
import random
import math
import threading
import argparse
import socket

import snap7
from snap7.server import Server, SrvArea

# =============================================================================
# 配置区域定义
# =============================================================================

# 数据区域大小配置 (字节)
AREA_CONFIG = {
    'DB': {
        1: 1024,   # DB1: 通用过程数据 (温度、压力、流量等模拟量)
        2: 512,    # DB2: 设备状态与控制字
        3: 256,    # DB3: 报警与事件记录
        4: 1024,   # DB4: 配方/参数数据
    },
    'MK': 512,     # M区 (标志位/中间继电器)
    'PE': 256,     # I区 (输入映像区)
    'PA': 256,     # Q区 (输出映像区)
    'TM': 64,      # 定时器区
    'CT': 64,      # 计数器区
}

# 动态数据更新间隔 (秒)
UPDATE_INTERVAL = 0.5


# =============================================================================
# S7 数据类型辅助函数 (大端序)
# =============================================================================

def set_bool(data: bytearray, byte_index: int, bit_index: int, value: bool):
    """在指定字节/位写入布尔值 (0-7)"""
    if value:
        data[byte_index] |= (1 << bit_index)
    else:
        data[byte_index] &= ~(1 << bit_index)


def get_bool(data: bytearray, byte_index: int, bit_index: int) -> bool:
    """读取指定字节/位的布尔值"""
    return bool(data[byte_index] & (1 << bit_index))


def set_int(data: bytearray, byte_index: int, value: int):
    """写入有符号16位整数 (INT)"""
    data[byte_index:byte_index + 2] = struct.pack('>h', value)


def get_int(data: bytearray, byte_index: int) -> int:
    """读取有符号16位整数 (INT)"""
    return struct.unpack_from('>h', data, byte_index)[0]


def set_dint(data: bytearray, byte_index: int, value: int):
    """写入有符号32位整数 (DINT)"""
    data[byte_index:byte_index + 4] = struct.pack('>i', value)


def get_dint(data: bytearray, byte_index: int) -> int:
    """读取有符号32位整数 (DINT)"""
    return struct.unpack_from('>i', data, byte_index)[0]


def set_real(data: bytearray, byte_index: int, value: float):
    """写入32位浮点数 (REAL)"""
    data[byte_index:byte_index + 4] = struct.pack('>f', value)


def get_real(data: bytearray, byte_index: int) -> float:
    """读取32位浮点数 (REAL)"""
    return struct.unpack_from('>f', data, byte_index)[0]


def set_word(data: bytearray, byte_index: int, value: int):
    """写入无符号16位字 (WORD)"""
    data[byte_index:byte_index + 2] = struct.pack('>H', value)


def set_dword(data: bytearray, byte_index: int, value: int):
    """写入无符号32位双字 (DWORD)"""
    data[byte_index:byte_index + 4] = struct.pack('>I', value)


# =============================================================================
# 数据动态更新线程
# =============================================================================

class DataSimulator:
    """
    模拟 PLC 内部数据变化，使上位机测试更贴近真实场景
    """

    def __init__(self, areas: dict):
        self.areas = areas
        self.running = False
        self.thread = None
        self.tick = 0

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        print("[Simulator] 数据模拟线程已启动")

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        print("[Simulator] 数据模拟线程已停止")

    def _loop(self):
        """主循环：周期性更新各区域数据"""
        while self.running:
            try:
                self._update_db1_process_data()
                self._update_db2_status()
                self._update_pe_inputs()
                self._update_mk_flags()
                self.tick += 1
                time.sleep(UPDATE_INTERVAL)
            except Exception as e:
                print(f"[Simulator] 更新异常: {e}")

    def _update_db1_process_data(self):
        """
        DB1: 过程数据区
        偏移定义 (建议上位机对应读取):
          +0.0  : 系统运行标志 (Bool)
          +0.1  : 自动模式标志 (Bool)
          +0.2  : 故障标志 (Bool)
          +2    : 温度设定值 REAL
          +6    : 温度实际值 REAL  (动态正弦波)
          +10   : 压力设定值 REAL
          +14   : 压力实际值 REAL  (动态随机波动)
          +18   : 流量瞬时值 REAL
          +22   : 累积流量 DINT
          +26   : 电机转速 INT
          +28   : 产品计数 DINT
        """
        db1 = self.areas['DB'][1]

        # 基础状态位
        set_bool(db1, 0, 0, True)           # 系统运行中
        set_bool(db1, 0, 1, self.tick % 20 < 15)  # 自动模式，偶尔切换
        set_bool(db1, 0, 2, self.tick % 100 == 0)  # 偶发故障脉冲

        # 温度 (正弦波模拟: 25 + 5*sin(t))
        temp_sp = 25.0
        temp_pv = 25.0 + 5.0 * math.sin(self.tick * 0.1)
        set_real(db1, 2, temp_sp)
        set_real(db1, 6, temp_pv)

        # 压力 (随机波动: 1.0 +- 0.1)
        press_sp = 1.0
        press_pv = 1.0 + random.uniform(-0.1, 0.1)
        set_real(db1, 10, press_sp)
        set_real(db1, 14, press_pv)

        # 流量 (缓慢递增后重置，模拟批次)
        flow = 12.5 + random.uniform(-0.5, 0.5)
        total_flow = int(self.tick * 2.3) % 100000
        set_real(db1, 18, flow)
        set_dint(db1, 22, total_flow)

        # 电机转速 (阶梯变化)
        speed = 1500 if self.tick % 40 < 30 else 0
        set_int(db1, 26, speed)

        # 产品计数
        product_count = (self.tick // 5) % 10000
        set_dint(db1, 28, product_count)

    def _update_db2_status(self):
        """
        DB2: 设备状态区
          +0    : 设备状态字 WORD (0=停止, 1=待机, 2=运行, 3=故障)
          +2    : 运行时间 DINT (秒)
          +6    : 故障代码 DINT
          +10   : 当前批次号 DINT
        """
        db2 = self.areas['DB'][2]

        status = 2 if self.tick % 20 < 15 else 1
        if self.tick % 100 == 0:
            status = 3  # 偶发故障
        set_word(db2, 0, status)

        run_time = self.tick
        set_dint(db2, 2, run_time)

        fault_code = 0x1001 if status == 3 else 0
        set_dint(db2, 6, fault_code)

        batch = (self.tick // 200) + 1000
        set_dint(db2, 10, batch)

    def _update_pe_inputs(self):
        """I区: 模拟传感器输入信号"""
        pe = self.areas['PE']
        # 模拟一些开关量输入循环变化
        set_bool(pe, 0, 0, self.tick % 10 < 5)   # 启动按钮
        set_bool(pe, 0, 1, self.tick % 10 >= 5)  # 停止按钮
        set_bool(pe, 0, 2, self.tick % 20 < 2)   # 急停
        set_bool(pe, 0, 3, self.tick % 8 == 0)   # 物料到位
        set_bool(pe, 0, 4, True)                 # 安全门关闭
        set_bool(pe, 0, 5, self.tick % 50 > 45)  # 气压低报警

    def _update_mk_flags(self):
        """M区: 中间继电器/标志位"""
        mk = self.areas['MK']
        set_bool(mk, 0, 0, self.tick % 20 < 15)  # 自动模式M0.0
        set_bool(mk, 0, 1, self.tick % 20 >= 15) # 手动模式M0.1
        set_bool(mk, 0, 2, self.tick % 100 < 2)  # 故障脉冲M0.2
        set_bool(mk, 0, 3, self.tick % 40 < 20)  # 运行中M0.3


# =============================================================================
# 服务器主控
# =============================================================================

class S7PlcEmulator:
    """
    S7-1500 PLC 模拟器主类
    """

    def __init__(self, host: str = '0.0.0.0', port: int = 102):
        self.host = host
        self.port = port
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
        self._shutdown_event = threading.Event()

    def _setup_areas(self):
        """注册所有数据区域到 Snap7 服务器"""
        # 注册 DB 块
        for db_num, size in AREA_CONFIG['DB'].items():
            buf = bytearray(size)
            self.areas['DB'][db_num] = buf
            self.server.register_area(SrvArea.DB, db_num, buf)
            print(f"  [Area] DB{db_num} 已注册, 大小={size} 字节")

        # 注册其他区域
        self.server.register_area(SrvArea.MK, 0, self.areas['MK'])
        print(f"  [Area] M区 已注册, 大小={len(self.areas['MK'])} 字节")

        self.server.register_area(SrvArea.PE, 0, self.areas['PE'])
        print(f"  [Area] I区 已注册, 大小={len(self.areas['PE'])} 字节")

        self.server.register_area(SrvArea.PA, 0, self.areas['PA'])
        print(f"  [Area] Q区 已注册, 大小={len(self.areas['PA'])} 字节")

        self.server.register_area(SrvArea.TM, 0, self.areas['TM'])
        print(f"  [Area] 定时器区 已注册, 大小={len(self.areas['TM'])} 字节")

        self.server.register_area(SrvArea.CT, 0, self.areas['CT'])
        print(f"  [Area] 计数器区 已注册, 大小={len(self.areas['CT'])} 字节")

    def _print_server_info(self):
        """打印服务器网络信息"""
        print("\n" + "=" * 60)
        print(" S7-1500 PLC 模拟服务器已启动")
        print("=" * 60)

        # 获取本机所有 IP 地址
        hostname = socket.gethostname()
        try:
            addrs = socket.getaddrinfo(hostname, None, socket.AF_INET)
            ips = sorted({addr[4][0] for addr in addrs})
        except Exception:
            ips = []

        print(f"主机名: {hostname}")
        print("本机 IPv4 地址:")
        if ips:
            for ip in ips:
                print(f"  -> {ip}")
        else:
            print("  (未能自动获取，请使用 ipconfig 查看)")

        print(f"\n监听端口: {self.port} (S7 协议)")
        print("PLC 连接参数:")
        print(f"  Rack : 0")
        print(f"  Slot : 0")
        print(f"  机型 : S7-1500")
        print("=" * 60)
        print("\n提示: 按 Ctrl+C 停止服务器\n")

    def run(self):
        """启动服务器并进入主循环"""
        print("[Init] 正在初始化 S7-1500 PLC 模拟服务器...")

        self._setup_areas()

        # 设置 CPU 状态为运行
        from snap7.server import CPUState
        self.server.set_cpu_status(CPUState.RUN.value)

        # 启动服务器
        if self.host == '0.0.0.0':
            self.server.start(tcp_port=self.port)
        else:
            self.server.start_to(self.host, tcp_port=self.port)

        self._print_server_info()

        # 启动数据模拟
        self.simulator = DataSimulator(self.areas)
        self.simulator.start()

        # 主循环：保持运行并处理事件
        try:
            while not self._shutdown_event.is_set():
                # 可以在这里处理服务器事件日志
                # event = self.server.pick_event()
                # if event:
                #     print(self.server.event_text(event))
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n[Signal] 收到中断信号，正在关闭...")
        finally:
            self.shutdown()

    def shutdown(self):
        """优雅关闭"""
        self._shutdown_event.set()
        if self.simulator:
            self.simulator.stop()
        self.server.stop()
        self.server.destroy()
        print("[Shutdown] 服务器已关闭")


# =============================================================================
# 命令行入口
# =============================================================================

def main():
    parser = argparse.ArgumentParser(
        description='S7-1500 PLC 模拟服务器 (Snap7)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python s7_server.py                    # 默认监听 0.0.0.0:102
  python s7_server.py -p 2000            # 监听 102 以外的端口（一般不建议）
  python s7_server.py -i 192.168.1.10    # 绑定到指定网卡
"""
    )
    parser.add_argument('-i', '--ip', default='0.0.0.0',
                        help='绑定 IP 地址 (默认: 0.0.0.0 监听所有网卡)')
    parser.add_argument('-p', '--port', type=int, default=102,
                        help='监听端口 (默认: 102)')
    args = parser.parse_args()

    emulator = S7PlcEmulator(host=args.ip, port=args.port)
    emulator.run()


if __name__ == '__main__':
    main()
