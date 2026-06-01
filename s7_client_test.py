#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7 客户端测试脚本
=================
用途：在本地快速验证 s7_server.py 是否正常工作
      也可以作为参考代码，了解如何用 python-snap7 读写 PLC 数据

注意：运行本脚本前，请先启动 s7_server.py
"""

import time
import struct
import snap7
from snap7.client import Client
from snap7.type import Area, WordLen

# PLC 连接参数 (请根据实际环境修改)
PLC_IP = '127.0.0.1'    # 本机测试用 127.0.0.1，连另一台电脑时改为其 IP
RACK = 0
SLOT = 0


def bytes_to_real(data: bytearray, offset: int = 0) -> float:
    """将 4 字节大端数据转换为 REAL"""
    return struct.unpack_from('>f', data, offset)[0]


def bytes_to_int(data: bytearray, offset: int = 0) -> int:
    """将 2 字节大端数据转换为 INT"""
    return struct.unpack_from('>h', data, offset)[0]


def bytes_to_dint(data: bytearray, offset: int = 0) -> int:
    """将 4 字节大端数据转换为 DINT"""
    return struct.unpack_from('>i', data, offset)[0]


def bytes_to_word(data: bytearray, offset: int = 0) -> int:
    """将 2 字节大端数据转换为 WORD"""
    return struct.unpack_from('>H', data, offset)[0]


def test_connect():
    """测试连接"""
    client = Client()
    try:
        client.connect(PLC_IP, RACK, SLOT)
        if client.get_connected():
            print(f"[OK] 连接成功: {PLC_IP}, Rack={RACK}, Slot={SLOT}")
            
            # 读取 CPU 状态
            status = client.get_cpu_state()
            print(f"[Info] PLC CPU 状态: {status}")
            
            # 读取 PLC 时间
            try:
                plc_time = client.get_dttm()
                print(f"[Info] PLC 时间: {plc_time}")
            except Exception as e:
                print(f"[Warn] 读取 PLC 时间失败: {e}")
                
            return client
        else:
            print("[FAIL] 连接失败")
            return None
    except Exception as e:
        print(f"[FAIL] 连接异常: {e}")
        return None


def test_db_read(client: Client):
    """测试 DB 块读取"""
    print("\n--- DB1 过程数据读取 ---")
    
    # 读取 DB1 前 32 字节
    db1_data = client.db_read(1, 0, 32)
    
    # 解析布尔量 (字节0)
    byte0 = db1_data[0]
    print(f"DB1.DBX0.0 系统运行: {bool(byte0 & 0x01)}")
    print(f"DB1.DBX0.1 自动模式: {bool(byte0 & 0x02)}")
    print(f"DB1.DBX0.2 故障标志: {bool(byte0 & 0x04)}")
    
    # 解析 REAL (偏移 2, 6, 10, 14, 18)
    print(f"DB1.DBD2  温度设定值: {bytes_to_real(db1_data, 2):.2f} C")
    print(f"DB1.DBD6  温度实际值: {bytes_to_real(db1_data, 6):.2f} C")
    print(f"DB1.DBD10 压力设定值: {bytes_to_real(db1_data, 10):.3f} MPa")
    print(f"DB1.DBD14 压力实际值: {bytes_to_real(db1_data, 14):.3f} MPa")
    print(f"DB1.DBD18 流量瞬时值: {bytes_to_real(db1_data, 18):.2f} m3/h")
    
    # 解析 DINT/INT
    print(f"DB1.DBD22 累积流量: {bytes_to_dint(db1_data, 22)}")
    print(f"DB1.DBW26 电机转速: {bytes_to_int(db1_data, 26)} rpm")
    print(f"DB1.DBD28 产品计数: {bytes_to_dint(db1_data, 28)}")


def test_db_write(client: Client):
    """测试 DB 块写入"""
    print("\n--- DB4 写入测试 (配方/参数区) ---")
    
    # 向 DB4 写入一些数据
    # 偏移 0: REAL  参数1 = 3.14
    # 偏移 4: REAL  参数2 = 2.718
    # 偏移 8: DINT  参数3 = 1000
    # 偏移 12: INT  参数4 = 500
    
    write_buf = bytearray(16)
    write_buf[0:4] = struct.pack('>f', 3.14159)
    write_buf[4:8] = struct.pack('>f', 2.71828)
    write_buf[8:12] = struct.pack('>i', 1000)
    write_buf[12:14] = struct.pack('>h', 500)
    
    client.db_write(4, 0, write_buf)
    print("[OK] 已写入 DB4 偏移 0-15")
    
    # 读回验证
    read_back = client.db_read(4, 0, 16)
    print(f"读回验证: REAL1={bytes_to_real(read_back, 0):.5f}, "
          f"REAL2={bytes_to_real(read_back, 4):.5f}, "
          f"DINT={bytes_to_dint(read_back, 8)}, INT={bytes_to_int(read_back, 12)}")


def test_mk_area(client: Client):
    """测试 M 区读写"""
    print("\n--- M区读取 ---")
    
    # 读取 M 区前 2 字节
    mk_data = client.read_area(Area.MK, 0, 0, 2)
    print(f"M0.0 自动模式: {bool(mk_data[0] & 0x01)}")
    print(f"M0.1 手动模式: {bool(mk_data[0] & 0x02)}")
    print(f"M0.2 故障脉冲: {bool(mk_data[0] & 0x04)}")
    print(f"M0.3 运行中:   {bool(mk_data[0] & 0x08)}")
    
    # 写入 M 区测试 (写 M10.0 = True)
    print("\n--- M区写入测试 ---")
    m_write = bytearray([0x01])  # M10.0 = 1
    client.write_area(Area.MK, 0, 10, m_write)
    print("[OK] 已写入 M10.0 = True")
    
    # 读回验证
    m_read = client.read_area(Area.MK, 0, 10, 1)
    print(f"读回 M10.0: {bool(m_read[0] & 0x01)}")


def test_pe_pa_area(client: Client):
    """测试 I/Q 区读取"""
    print("\n--- I/Q区读取 ---")
    
    pe_data = client.read_area(Area.PE, 0, 0, 1)
    pa_data = client.read_area(Area.PA, 0, 0, 1)
    
    print(f"I0.0 启动按钮: {bool(pe_data[0] & 0x01)}")
    print(f"I0.1 停止按钮: {bool(pe_data[0] & 0x02)}")
    print(f"Q0.0: {bool(pa_data[0] & 0x01)}")
    print(f"Q0.1: {bool(pa_data[0] & 0x02)}")


def test_continuous_read(client: Client, duration_sec: int = 5):
    """连续读取，观察数据动态变化"""
    print(f"\n--- 连续读取 {duration_sec} 秒 (观察动态数据) ---")
    
    start = time.time()
    count = 0
    while time.time() - start < duration_sec:
        db1 = client.db_read(1, 0, 32)
        temp = bytes_to_real(db1, 6)
        press = bytes_to_real(db1, 14)
        flow = bytes_to_real(db1, 18)
        count_val = bytes_to_dint(db1, 28)
        
        print(f"\r[{count:3d}] 温度={temp:6.2f}C  压力={press:5.3f}MPa  "
              f"流量={flow:5.2f}m3/h  计数={count_val:5d}", end='', flush=True)
        
        count += 1
        time.sleep(0.5)
    
    print()  # 换行


def run_all_tests():
    """运行全部测试"""
    print("=" * 60)
    print(" S7 客户端测试脚本")
    print("=" * 60)
    print(f"目标 PLC: {PLC_IP}:102 (Rack={RACK}, Slot={SLOT})")
    print("=" * 60)
    
    client = test_connect()
    if not client:
        print("\n[Error] 无法连接到 PLC，请检查:")
        print("  1. s7_server.py 是否已启动")
        print("  2. IP 地址是否正确")
        print("  3. 防火墙是否放行了 102 端口")
        return
    
    try:
        test_db_read(client)
        test_db_write(client)
        test_mk_area(client)
        test_pe_pa_area(client)
        test_continuous_read(client, duration_sec=5)
        
        print("\n" + "=" * 60)
        print(" 全部测试通过!")
        print("=" * 60)
        
    except Exception as e:
        print(f"\n[Error] 测试过程中出现异常: {e}")
        import traceback
        traceback.print_exc()
    finally:
        client.disconnect()
        client.destroy()
        print("[Info] 连接已关闭")


if __name__ == '__main__':
    run_all_tests()
