#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
语音输入工具 v2.0 - 基于阿里云语音识别API
=========================================
原理：按下快捷键 → 录音 → 阿里云语音识别 → 自动输入当前文本框
开发：Python 3.12, tkinter, keyboard, sounddevice, pystray

使用方法：
  1. 运行程序，在设置界面填写阿里云凭证
  2. 设置快捷键（默认 Ctrl+Alt+V）
  3. 保存并启动 → 程序最小化到系统托盘
  4. 在任何应用按下快捷键 → 开始录音 → 再按一次 → 自动识别并输入
"""

import os
import sys
import json
import time
import threading
import io
import wave
import winsound
import logging
import traceback
from pathlib import Path
import tkinter as tk
import tkinter.messagebox as mb

# -----------------------------------------------------------------------
# 路径与日志
# -----------------------------------------------------------------------
if getattr(sys, 'frozen', False):
    APP_DIR = Path(sys.executable).parent
else:
    APP_DIR = Path(__file__).parent

# 修复 Tcl/Tk 库路径（部分 Python 安装需要）
# 当打包为 exe 后 PyInstaller 会自动处理，不需此配置
if not getattr(sys, 'frozen', False):
    _py_root = Path(sys.executable).parent  # e.g. .../Python314/
    for _tcl_path in [
        _py_root / "tcl" / "tcl8.6",
        _py_root / "tcl",
        _py_root / "Lib" / "tcl8.6",
    ]:
        if _tcl_path.exists():
            os.environ["TCL_LIBRARY"] = str(_tcl_path)
            os.environ["TK_LIBRARY"] = str(_tcl_path.parent / "tk8.6" if "tcl8.6" in _tcl_path.name else _tcl_path.parent / "tcl" / "tk8.6")
            break

CONFIG_FILE = APP_DIR / "config.json"
LOG_FILE   = APP_DIR / "voice_input.log"

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE, encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    "hotkey": "ctrl+alt+v",
    "aliyun": {
        "access_key_id": "",
        "access_key_secret": "",
        "app_key": ""
    },
    "settings": {
        "sound_enabled": True,
        "input_device": None       # None = 系统默认, 否则为设备ID
    }
}


# ====================================================================
#  配置管理
# ====================================================================
class ConfigManager:
    def __init__(self):
        self._config = {}
        self._load()

    def _load(self):
        try:
            if CONFIG_FILE.exists():
                with open(CONFIG_FILE, encoding='utf-8') as f:
                    loaded = json.load(f)
                self._config = self._deep_merge(DEFAULT_CONFIG.copy(), loaded)
            else:
                self._config = DEFAULT_CONFIG.copy()
                self.save()
        except Exception as e:
            logger.warning(f"加载配置失败: {e}")
            self._config = DEFAULT_CONFIG.copy()

    def _deep_merge(self, base, override):
        for k, v in override.items():
            if k in base and isinstance(base[k], dict) and isinstance(v, dict):
                self._deep_merge(base[k], v)
            else:
                base[k] = v
        return base

    def save(self):
        try:
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(self._config, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            logger.error(f"保存配置失败: {e}")
            return False

    def get(self, key_path, default=None):
        keys = key_path.split('.')
        val = self._config
        for k in keys:
            if isinstance(val, dict):
                val = val.get(k)
                if val is None:
                    return default
            else:
                return default
        return val

    def set(self, key_path, value):
        keys = key_path.split('.')
        val = self._config
        for k in keys[:-1]:
            if k not in val or not isinstance(val[k], dict):
                val[k] = {}
            val = val[k]
        val[keys[-1]] = value
        return self.save()

    def is_configured(self):
        ak  = self.get('aliyun.access_key_id', '').strip()
        sk  = self.get('aliyun.access_key_secret', '').strip()
        app = self.get('aliyun.app_key', '').strip()
        return bool(ak and sk and app)


# ====================================================================
#  麦克风权限检测
# ====================================================================
def check_mic_permission():
    """检查 Windows 桌面应用的麦克风权限，返回 (allowed, message)"""
    try:
        import winreg
        # 检查系统级总开关
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone")
            val, _ = winreg.QueryValueEx(key, "Value")
            winreg.CloseKey(key)
            if val == "Deny":
                return False, ("系统已禁止所有应用访问麦克风。\n\n"
                               "请打开：设置 → 隐私与安全性 → 麦克风\n"
                               "→ 开启「麦克风访问权限」总开关")
        except Exception:
            pass

        # 检查用户级总开关
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone")
            val, _ = winreg.QueryValueEx(key, "Value")
            winreg.CloseKey(key)
            if val == "Deny":
                return False, ("当前用户已禁止应用访问麦克风。\n\n"
                               "请打开：设置 → 隐私与安全性 → 麦克风\n"
                               "→ 开启「麦克风访问权限」")
        except Exception:
            pass

        # 检查桌面应用（NonPackaged）开关 — 这是最常见的被禁止原因
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged")
            val, _ = winreg.QueryValueEx(key, "Value")
            winreg.CloseKey(key)
            if val == "Deny":
                return False, ("Windows 已禁止桌面应用访问麦克风。\n\n"
                               "请打开：设置 → 隐私与安全性 → 麦克风\n"
                               "→ 向下滚动找到「让桌面应用访问你的麦克风」\n"
                               "→ 开启该选项\n\n"
                               "设置路径：ms-settings:privacy-microphone")
        except Exception:
            pass

        return True, "麦克风权限正常"
    except Exception as e:
        logger.warning(f"检查麦克风权限失败: {e}")
        return True, "无法检测权限状态"


# ====================================================================
#  录音模块（Windows 原生 waveIn API，无第三方依赖）
# ====================================================================
import ctypes
import ctypes.wintypes as _wt
import struct as _struct

# ---- Windows Multimedia 常量与结构 ----
_WAVE_FORMAT_PCM = 1
_CALLBACK_NULL   = 0x00000000
_CALLBACK_EVENT  = 0x00050000
_WAVE_MAPPER     = 0xFFFFFFFF
_WHDR_DONE       = 0x00000001
_MAXPNAMELEN     = 32

_winmm   = ctypes.windll.winmm
_kernel32 = ctypes.windll.kernel32

class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag",      _wt.WORD),
        ("nChannels",       _wt.WORD),
        ("nSamplesPerSec",  _wt.DWORD),
        ("nAvgBytesPerSec", _wt.DWORD),
        ("nBlockAlign",     _wt.WORD),
        ("wBitsPerSample",  _wt.WORD),
        ("cbSize",          _wt.WORD),
    ]

class _WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData",          ctypes.c_char_p),
        ("dwBufferLength",  _wt.DWORD),
        ("dwBytesRecorded", _wt.DWORD),
        ("dwUser",          ctypes.POINTER(_wt.DWORD)),
        ("dwFlags",         _wt.DWORD),
        ("dwLoops",         _wt.DWORD),
        ("lpNext",          ctypes.c_void_p),
        ("reserved",        ctypes.POINTER(_wt.DWORD)),
    ]

class _WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid",        _wt.WORD),
        ("wPid",        _wt.WORD),
        ("vDriverVersion", _wt.UINT),
        ("szPname",     ctypes.c_wchar * _MAXPNAMELEN),
        ("dwFormats",   _wt.DWORD),
        ("wChannels",   _wt.WORD),
        ("wReserved1",  _wt.WORD),
    ]


class Recorder:
    """基于 Windows 原生 waveIn API 的录音器，无需 sounddevice / PyAudio"""

    SAMPLERATE = 16000
    CHANNELS   = 1
    BITS       = 16
    # 每个录音缓冲区时长（秒），使用多缓冲轮转
    _BUF_SECS  = 2

    def __init__(self, device_id=None):
        self._device_id = device_id   # None = WAVE_MAPPER（系统默认）
        self._recording = False
        self._chunks = []             # 存放录音数据 (bytes)
        self._hwi = None
        self._hdrs = []
        self._bufs = []
        self._lock = threading.Lock()
        self._poll_thread = None
        self._actual_samplerate = self.SAMPLERATE

    @property
    def device_id(self):
        return self._device_id

    @device_id.setter
    def device_id(self, val):
        self._device_id = val

    # ---- 设备枚举 ----

    @staticmethod
    def list_input_devices():
        """列出所有可用的输入（麦克风）设备"""
        num = _winmm.waveInGetNumDevs()
        devices = []
        for i in range(num):
            caps = _WAVEINCAPSW()
            if _winmm.waveInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                devices.append({
                    'id': i,
                    'name': caps.szPname,
                    'channels': caps.wChannels,
                    'samplerate': 44100.0,  # waveIn 不直接报告采样率
                })
        return devices

    @staticmethod
    def _try_open(dev_id, sr, ch):
        """尝试以指定参数打开设备，成功返回True并立即关闭"""
        wfx = _WAVEFORMATEX()
        wfx.wFormatTag = _WAVE_FORMAT_PCM
        wfx.nChannels = ch
        wfx.nSamplesPerSec = sr
        wfx.wBitsPerSample = 16
        wfx.nBlockAlign = ch * 2
        wfx.nAvgBytesPerSec = sr * ch * 2
        wfx.cbSize = 0

        hwi = _wt.HANDLE()
        result = _winmm.waveInOpen(
            ctypes.byref(hwi), ctypes.c_uint(dev_id),
            ctypes.byref(wfx), 0, 0, _CALLBACK_NULL
        )
        if result == 0:
            _winmm.waveInClose(hwi)
            return True
        return False

    def find_working_device(self):
        """尝试找到一个可用的输入设备，返回 (device_id, samplerate, channels) 或 None"""
        candidates = []

        # 1. 用户指定的设备优先
        if self._device_id is not None:
            candidates.append(self._device_id)

        # 2. 加入 WAVE_MAPPER（系统默认）
        candidates.append(_WAVE_MAPPER)

        # 3. 遍历所有设备
        num = _winmm.waveInGetNumDevs()
        for i in range(num):
            if i not in candidates:
                candidates.append(i)

        # 尝试多种采样率和通道数
        configs = [
            (16000, 1), (44100, 1), (48000, 1),
            (16000, 2), (44100, 2), (48000, 2),
        ]

        for dev_id in candidates:
            for sr, ch in configs:
                if self._try_open(dev_id, sr, ch):
                    return dev_id, sr, ch

        return None

    # ---- 录音控制 ----

    def start(self):
        """开始录音"""
        # 先检查麦克风权限
        allowed, msg = check_mic_permission()
        if not allowed:
            raise Exception(msg)

        # 查找可用设备
        result = self.find_working_device()
        if result is None:
            raise Exception(
                "未检测到可用麦克风，请检查：\n"
                "1. 麦克风是否已连接\n"
                "2. 设置 → 隐私与安全性 → 麦克风 → 允许桌面应用访问\n"
                "3. 声音设置中是否有启用的输入设备"
            )

        dev_id, sr, ch = result
        self._actual_samplerate = sr

        # 获取设备名称
        dev_name = "系统默认"
        if dev_id != _WAVE_MAPPER:
            caps = _WAVEINCAPSW()
            if _winmm.waveInGetDevCapsW(dev_id, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                dev_name = caps.szPname
        logger.info(f"使用录音设备 [{dev_id}]: {dev_name} (sr={sr}, ch={ch})")

        # 构造 WAVEFORMATEX
        wfx = _WAVEFORMATEX()
        wfx.wFormatTag = _WAVE_FORMAT_PCM
        wfx.nChannels = ch
        wfx.nSamplesPerSec = sr
        wfx.wBitsPerSample = self.BITS
        wfx.nBlockAlign = ch * self.BITS // 8
        wfx.nAvgBytesPerSec = sr * wfx.nBlockAlign
        wfx.cbSize = 0

        hwi = _wt.HANDLE()
        err = _winmm.waveInOpen(
            ctypes.byref(hwi), ctypes.c_uint(dev_id),
            ctypes.byref(wfx), 0, 0, _CALLBACK_NULL
        )
        if err != 0:
            # 二次检查权限
            allowed2, msg2 = check_mic_permission()
            if not allowed2:
                raise Exception(msg2)
            raise Exception(
                f"无法打开麦克风 (错误码: {err})，请检查：\n"
                "1. 麦克风是否被其他应用独占\n"
                "2. 尝试重新插拔麦克风\n"
                "3. 在声音设置中检查默认输入设备"
            )

        self._hwi = hwi
        self._recording = True
        self._chunks = []
        self._hdrs = []
        self._bufs = []
        self._ch = ch

        # 准备多个缓冲区（双缓冲）
        buf_size = sr * ch * (self.BITS // 8) * self._BUF_SECS
        for _ in range(3):
            buf = ctypes.create_string_buffer(buf_size)
            hdr = _WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
            hdr.dwBufferLength = buf_size
            hdr.dwFlags = 0

            _winmm.waveInPrepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
            _winmm.waveInAddBuffer(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
            self._hdrs.append(hdr)
            self._bufs.append(buf)

        # 启动录音
        _winmm.waveInStart(hwi)
        logger.info(f"录音开始 [设备:{dev_id}]")

        # 启动轮询线程，检查已完成的缓冲区并回收
        self._poll_thread = threading.Thread(target=self._poll_buffers, daemon=True)
        self._poll_thread.start()

    def _poll_buffers(self):
        """轮询缓冲区，将已完成的缓冲区数据取出，并重新提交"""
        while self._recording and self._hwi:
            try:
                for i, hdr in enumerate(self._hdrs):
                    if hdr.dwFlags & _WHDR_DONE:
                        recorded = hdr.dwBytesRecorded
                        if recorded > 0:
                            data = self._bufs[i].raw[:recorded]
                            with self._lock:
                                self._chunks.append(data)

                        # 重置并重新提交
                        hdr.dwBytesRecorded = 0
                        hdr.dwFlags = 0
                        _winmm.waveInUnprepareHeader(
                            self._hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                        _winmm.waveInPrepareHeader(
                            self._hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                        _winmm.waveInAddBuffer(
                            self._hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
            except Exception as e:
                logger.warning(f"轮询缓冲区异常: {e}")
                break
            time.sleep(0.05)

    def stop(self):
        """停止录音，返回 WAV 字节 或 None"""
        self._recording = False

        if self._hwi:
            try:
                _winmm.waveInStop(self._hwi)
                _winmm.waveInReset(self._hwi)
                time.sleep(0.1)

                # 收集最后的缓冲区数据
                for i, hdr in enumerate(self._hdrs):
                    recorded = hdr.dwBytesRecorded
                    if recorded > 0:
                        data = self._bufs[i].raw[:recorded]
                        with self._lock:
                            self._chunks.append(data)

                # 清理
                for hdr in self._hdrs:
                    try:
                        _winmm.waveInUnprepareHeader(
                            self._hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                    except Exception:
                        pass

                _winmm.waveInClose(self._hwi)
            except Exception as e:
                logger.warning(f"停止录音异常: {e}")
            finally:
                self._hwi = None
                self._hdrs = []
                self._bufs = []

        if self._poll_thread:
            self._poll_thread.join(timeout=1)
            self._poll_thread = None

        with self._lock:
            if not self._chunks:
                return None
            raw = b''.join(self._chunks)
            self._chunks = []

        sr = self._actual_samplerate
        ch = getattr(self, '_ch', 1)
        bytes_per_sample = self.BITS // 8
        num_samples = len(raw) // bytes_per_sample
        duration = num_samples / (sr * ch)
        logger.info(f"录音时长: {duration:.1f}s (sr={sr}, ch={ch})")

        if duration < 0.3:
            return None
        if duration > 60:
            max_bytes = 60 * sr * ch * bytes_per_sample
            raw = raw[:max_bytes]

        # 如果是双通道，转为单通道（取左声道）
        if ch == 2:
            samples = _struct.unpack(f'<{len(raw)//2}h', raw)
            mono = samples[0::2]  # 左声道
            raw = _struct.pack(f'<{len(mono)}h', *mono)

        # 如果采样率不是 16000，进行简单重采样
        if sr != self.SAMPLERATE:
            raw = self._resample(raw, sr, self.SAMPLERATE)

        buf = io.BytesIO()
        with wave.open(buf, 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.SAMPLERATE)
            wf.writeframes(raw)
        return buf.getvalue()

    @staticmethod
    def _resample(raw_data, src_rate, dst_rate):
        """简单线性插值重采样"""
        samples = _struct.unpack(f'<{len(raw_data)//2}h', raw_data)
        ratio = dst_rate / src_rate
        new_len = int(len(samples) * ratio)
        resampled = []
        for i in range(new_len):
            src_pos = i / ratio
            idx = int(src_pos)
            frac = src_pos - idx
            if idx + 1 < len(samples):
                val = samples[idx] * (1 - frac) + samples[idx + 1] * frac
            else:
                val = samples[min(idx, len(samples) - 1)]
            resampled.append(int(max(-32768, min(32767, val))))
        return _struct.pack(f'<{len(resampled)}h', *resampled)


# ====================================================================
#  阿里云语音识别（RESTful API）
# ====================================================================
class AliyunASR:
    ASR_API   = "https://nls-gateway.{region}.aliyuncs.com/stream/v1/asr"

    def __init__(self, ak_id, ak_secret, app_key, region="cn-shanghai"):
        self.ak_id = ak_id
        self.ak_secret = ak_secret
        self.app_key = app_key
        self.region = region
        self._token = None
        self._expire = 0
        self._lock = threading.Lock()

    def _get_token(self):
        now = time.time()
        if self._token and now < self._expire - 120:
            return self._token
        with self._lock:
            if self._token and now < self._expire - 120:
                return self._token

            import requests
            import urllib.parse
            import hmac
            import hashlib
            import base64
            import datetime
            import uuid

            # 阿里云 POP API 签名逻辑
            def aliyun_encode(s):
                res = urllib.parse.quote(str(s), safe='')
                return res.replace('+', '%20').replace('*', '%2a').replace('%7E', '~')

            params = {
                'AccessKeyId': self.ak_id,
                'Action': 'CreateToken',
                'Format': 'JSON',
                'RegionId': self.region,
                'SignatureMethod': 'HMAC-SHA1',
                'SignatureNonce': str(uuid.uuid4()),
                'SignatureVersion': '1.0',
                'Timestamp': datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
                'Version': '2019-02-28'
            }

            sorted_params = sorted(params.items())
            canonicalized_query_string = '&'.join([f"{aliyun_encode(k)}={aliyun_encode(v)}" for k, v in sorted_params])
            
            string_to_sign = 'GET&' + aliyun_encode('/') + '&' + aliyun_encode(canonicalized_query_string)
            
            key = (self.ak_secret + '&').encode('utf-8')
            signature = base64.b64encode(hmac.new(key, string_to_sign.encode('utf-8'), hashlib.sha1).digest()).decode('utf-8')
            
            params['Signature'] = signature
            
            url = f"https://nls-meta.{self.region}.aliyuncs.com/?" + urllib.parse.urlencode(params)
            
            try:
                resp = requests.get(url, timeout=10)
                resp.raise_for_status()
                data = resp.json()
            except requests.Timeout:
                raise Exception("获取Token超时，请检查网络")
            except requests.ConnectionError:
                raise Exception("无法连接阿里云，请检查网络")
            except Exception as e:
                raise Exception(f"Token请求失败: {e}")

            token_data = data.get("Token")
            if not token_data:
                err_msg = data.get('Message') or data.get('StatusText') or "未知错误"
                raise Exception(f"阿里云认证失败: {err_msg}")
            
            self._token = token_data.get("Id")
            self._expire = token_data.get("ExpireTime", now + 3600)
            return self._token

    def recognize(self, audio_bytes):
        import requests
        token = self._get_token()
        url = self.ASR_API.format(region=self.region)
        params = dict(appkey=self.app_key, format="wav",
                      sample_rate=16000, enable_punctuation_prediction=True)
        headers = {"X-NLS-Token": token, "Content-Type": "audio/wav"}

        try:
            resp = requests.post(url, params=params, data=audio_bytes,
                                 headers=headers, timeout=60)
            resp.raise_for_status()
            data = resp.json()
        except requests.Timeout:
            raise Exception("识别请求超时")
        except requests.ConnectionError:
            raise Exception("无法连接阿里云")
        except Exception as e:
            raise Exception(f"识别请求失败: {e}")

        if data.get("status") != 20000000:
            raise Exception(f"识别失败: {data.get('status_text') or data.get('error_msg')}")
        return data.get("result", "")


# ====================================================================
#  全局热键
# ====================================================================
class HotkeyManager:
    def __init__(self):
        self._hotkey = None

    def register(self, hotkey_str, callback):
        import keyboard
        self.unregister()
        self._hotkey = hotkey_str
        if hotkey_str and callback:
            try:
                keyboard.add_hotkey(hotkey_str, callback)
                logger.info(f"热键已注册: {hotkey_str}")
            except Exception as e:
                self._hotkey = None
                raise

    def unregister(self):
        import keyboard
        if self._hotkey:
            try:
                keyboard.remove_hotkey(self._hotkey)
            except Exception:
                pass
            self._hotkey = None


# ====================================================================
#  文字输入（剪贴板 + Ctrl+V 支持中文）
# ====================================================================
class TextTyper:
    @staticmethod
    def type_text(text):
        if not text:
            return False
        try:
            import pyperclip, pyautogui
            original = pyperclip.paste()
            pyperclip.copy(text)
            time.sleep(0.05)
            pyautogui.hotkey('ctrl', 'v')
            time.sleep(0.05)
            try:
                pyperclip.copy(original)
            except Exception:
                pass
            logger.info(f"已输入: {text[:50]}")
            return True
        except Exception as e:
            logger.error(f"输入失败: {e}")
            return False


# ====================================================================
#  设置窗口（Toplevel）
# ====================================================================
class SettingsWindow:
    def __init__(self, master, config, on_save=None):
        self.master = master
        self.config = config
        self.on_save_cb = on_save
        self.window = None
        self._capturing = False

    def show(self):
        import tkinter as tk
        from tkinter import ttk
        if self.window is not None:
            try:
                self.window.deiconify()
                self.window.lift()
                self.window.focus_force()
                return
            except tk.TclError:
                self.window = None

        w = self.window = tk.Toplevel(self.master)
        w.title("语音输入 设置")
        w.geometry("580x620")
        w.resizable(False, False)
        w.protocol("WM_DELETE_WINDOW", self._hide)

        # 居中
        w.update_idletasks()
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        x, y = (sw - 580) // 2, (sh - 620) // 2
        w.geometry(f"+{x}+{y}")

        f_title = ('Microsoft YaHei', 12, 'bold')
        f_label = ('Microsoft YaHei', 10)
        f_entry = ('Microsoft YaHei', 10)

        # ==== 标题 ====
        tk.Label(w, text="🎤 语音输入设置",
                 font=('Microsoft YaHei', 16, 'bold'), fg='#1a73e8').pack(pady=(15, 2))
        tk.Label(w, text="按下快捷键开始录音，再次按下停止并自动输入",
                 font=f_label, fg='gray').pack(pady=(0, 12))

        frame = tk.Frame(w, padx=30)
        frame.pack(fill='both', expand=True)

        # ---- 快捷键 ----
        tk.Label(frame, text="⌨️ 快捷键", font=f_title, anchor='w').pack(fill='x', pady=(0, 5))
        hk_frame = tk.Frame(frame)
        hk_frame.pack(fill='x', pady=(0, 5))

        self.hk_var = tk.StringVar(value=self.config.get('hotkey', 'ctrl+alt+v'))
        tk.Entry(hk_frame, textvariable=self.hk_var, font=f_entry,
                 width=22, justify='center', relief='solid', bd=1).pack(side='left', padx=(0, 8))
        tk.Button(hk_frame, text="🎯 捕获", command=self._start_capture,
                  font=f_label, bg='#f0f0f0', relief='solid', bd=1,
                  cursor='hand2').pack(side='left')
        sep1 = tk.Frame(frame, height=1, bg='#ddd')
        sep1.pack(fill='x', pady=8)

        # ---- 阿里云 ----
        tk.Label(frame, text="☁️ 阿里云配置", font=f_title, anchor='w').pack(fill='x', pady=(0, 5))

        tk.Label(frame, text="AccessKey ID", font=f_label, anchor='w').pack(fill='x')
        self.ak_var = tk.StringVar(value=self.config.get('aliyun.access_key_id', ''))
        tk.Entry(frame, textvariable=self.ak_var, font=f_entry,
                 relief='solid', bd=1).pack(fill='x', pady=(2, 6))

        tk.Label(frame, text="AccessKey Secret", font=f_label, anchor='w').pack(fill='x')
        sf = tk.Frame(frame)
        sf.pack(fill='x', pady=(2, 6))
        self.sk_var = tk.StringVar(value=self.config.get('aliyun.access_key_secret', ''))
        self.sk_entry = tk.Entry(sf, textvariable=self.sk_var, font=f_entry,
                                 show='*', relief='solid', bd=1)
        self.sk_entry.pack(side='left', fill='x', expand=True)
        tk.Button(sf, text="显示", command=self._toggle_sk_show,
                  font=f_label, bg='#f0f0f0', relief='solid', bd=1,
                  cursor='hand2').pack(side='left', padx=(5, 0))

        tk.Label(frame, text="AppKey（智能语音交互项目ID）", font=f_label, anchor='w').pack(fill='x')
        self.app_var = tk.StringVar(value=self.config.get('aliyun.app_key', ''))
        tk.Entry(frame, textvariable=self.app_var, font=f_entry,
                 relief='solid', bd=1).pack(fill='x', pady=(2, 6))

        guide = ("📖 使用指引：\n"
                 "1. 登录阿里云 → 开通「智能语音交互」服务\n"
                 "2. 创建项目 → 获取 AppKey\n"
                 "3. RAM访问控制 → 创建 AccessKey")
        tk.Label(frame, text=guide, font=('Microsoft YaHei', 8),
                 fg='#666', justify='left').pack(fill='x', pady=(3, 5))
        sep2 = tk.Frame(frame, height=1, bg='#ddd')
        sep2.pack(fill='x', pady=8)

        # ---- 选项 ----
        tk.Label(frame, text="⚙️ 选项", font=f_title, anchor='w').pack(fill='x', pady=(0, 5))

        self.sound_var = tk.BooleanVar(value=self.config.get('settings.sound_enabled', True))
        tk.Checkbutton(frame, text="启用提示音", variable=self.sound_var,
                       font=f_label).pack(anchor='w', pady=(0, 3))

        # 麦克风选择
        mic_frame = tk.Frame(frame)
        mic_frame.pack(fill='x', pady=(3, 5))
        tk.Label(mic_frame, text="麦克风:", font=f_label).pack(side='left')
        self.mic_var = tk.StringVar()

        self.mic_combo = ttk.Combobox(
            mic_frame, textvariable=self.mic_var,
            values=[], state='readonly',
            font=f_label, width=35
        )
        self.mic_combo.pack(side='left', padx=(5, 5))
        self._refresh_mic_list()

        tk.Button(mic_frame, text="🔄", command=self._refresh_mic_list,
                  font=f_label, bg='#f0f0f0', relief='solid', bd=1,
                  cursor='hand2').pack(side='left')

        # 测试麦克风按钮
        tk.Button(frame, text="🎤 测试麦克风", command=self._test_mic,
                  font=f_label, bg='#f0f0f0', relief='solid', bd=1,
                  cursor='hand2').pack(anchor='w', pady=(0, 5))

        # ---- 状态 & 按钮 ----
        self.status_var = tk.StringVar()
        tk.Label(frame, textvariable=self.status_var, font=f_label,
                 fg='green').pack(fill='x', pady=(8, 2))

        btn_frame = tk.Frame(frame)
        btn_frame.pack(fill='x', pady=(10, 0))
        tk.Button(btn_frame, text="💾 保存并启动",
                  command=self._save_and_start,
                  font=('Microsoft YaHei', 11, 'bold'), bg='#1a73e8',
                  fg='white', relief='flat', bd=0, cursor='hand2',
                  padx=20, pady=5).pack(side='left', padx=(0, 10))
        tk.Button(btn_frame, text="仅保存", command=self._save_only,
                  font=f_label, bg='#f0f0f0', relief='solid', bd=1,
                  cursor='hand2', padx=15, pady=5).pack(side='left', padx=(0, 10))
        tk.Button(btn_frame, text="退出程序", command=self._quit_app,
                  font=f_label, bg='#f0f0f0', relief='solid', bd=1,
                  cursor='hand2', padx=15, pady=5).pack(side='right')

        w.transient(self.master)
        w.grab_set()
        w.focus_force()

    # ---- 麦克风设备管理 ----

    def _refresh_mic_list(self):
        """刷新麦克风设备列表"""
        try:
            devices = Recorder.list_input_devices()
        except Exception:
            devices = []

        self._mic_devices = devices
        self._mic_names = []
        selected_idx = self.config.get('settings.input_device', None)
        selected_name = None

        # 默认设备
        self._mic_names.append("🖥️ 系统默认")
        self._mic_id_map = {0: None}  # 索引0对应None(默认)

        for i, dev in enumerate(devices):
            name = f"🎤 {dev['name']}"
            self._mic_names.append(name)
            self._mic_id_map[i + 1] = dev['id']  # +1因为索引0是系统默认
            if selected_idx is not None and dev['id'] == selected_idx:
                selected_name = name

        if self._mic_names:
            if selected_name:
                self.mic_var.set(selected_name)
            else:
                self.mic_var.set(self._mic_names[0])
        else:
            self._mic_names = ["❌ 未检测到麦克风"]
            self.mic_var.set(self._mic_names[0])

        if hasattr(self, 'mic_combo') and self.mic_combo:
            try:
                self.mic_combo['values'] = self._mic_names
            except Exception:
                pass

    def _get_selected_mic_id(self):
        """获取当前选中的麦克风设备ID"""
        if not hasattr(self, 'mic_combo') or not self.mic_combo:
            return None
        idx = self.mic_combo.current()
        if idx < 0:
            return None
        return self._mic_id_map.get(idx, None)

    def _test_mic(self):
        """测试麦克风录音（使用原生 waveIn API）"""
        import tkinter.messagebox as mb
        import threading as th
        import math

        # 先检查权限
        allowed, perm_msg = check_mic_permission()
        if not allowed:
            self.status_var.set("❌ 麦克风权限被拒绝")
            result = mb.askyesno("麦克风权限", f"{perm_msg}\n\n是否打开系统麦克风设置？")
            if result:
                try:
                    os.startfile("ms-settings:privacy-microphone")
                except Exception:
                    pass
            return

        # 获取当前选中的设备
        dev_id = self._get_selected_mic_id()
        if dev_id is None:
            dev_id_for_test = _WAVE_MAPPER
        else:
            dev_id_for_test = dev_id

        self.status_var.set("🎤 正在测试录音(3秒)...")
        self.window.update()

        def test():
            try:
                recorder = Recorder(device_id=dev_id)
                result = recorder.find_working_device()
                if result is None:
                    raise Exception("未找到可用的麦克风配置")

                test_dev, sr, ch = result
                duration = 3

                # 构造 WAVEFORMATEX
                wfx = _WAVEFORMATEX()
                wfx.wFormatTag = _WAVE_FORMAT_PCM
                wfx.nChannels = ch
                wfx.nSamplesPerSec = sr
                wfx.wBitsPerSample = 16
                wfx.nBlockAlign = ch * 2
                wfx.nAvgBytesPerSec = sr * ch * 2
                wfx.cbSize = 0

                hwi = _wt.HANDLE()
                err = _winmm.waveInOpen(
                    ctypes.byref(hwi), ctypes.c_uint(test_dev),
                    ctypes.byref(wfx), 0, 0, _CALLBACK_NULL
                )
                if err != 0:
                    raise Exception(f"无法打开麦克风 (错误码: {err})")

                buf_size = sr * ch * 2 * duration
                buf = ctypes.create_string_buffer(buf_size)
                hdr = _WAVEHDR()
                hdr.lpData = ctypes.cast(buf, ctypes.c_char_p)
                hdr.dwBufferLength = buf_size
                hdr.dwFlags = 0

                _winmm.waveInPrepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                _winmm.waveInAddBuffer(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                _winmm.waveInStart(hwi)

                time.sleep(duration)

                _winmm.waveInStop(hwi)
                _winmm.waveInReset(hwi)
                time.sleep(0.1)

                recorded = hdr.dwBytesRecorded
                _winmm.waveInUnprepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                _winmm.waveInClose(hwi)

                if recorded > 0:
                    samples = _struct.unpack(f'<{recorded // 2}h', buf.raw[:recorded])
                    peak = max(abs(s) for s in samples)
                    volume_db = 20 * math.log10(max(peak / 32768, 0.0001))

                    if peak < 50:
                        msg = (f"⚠️ 几乎没声音 (峰值: {volume_db:.0f}dB)\n"
                               f"请检查麦克风是否开启，或换个设备试试")
                    elif peak < 1000:
                        msg = (f"🔉 声音较小 (峰值: {volume_db:.0f}dB)\n"
                               f"建议在系统设置中提高麦克风音量")
                    else:
                        msg = (f"✅ 麦克风正常 (峰值: {volume_db:.0f}dB)\n"
                               f"录音效果良好！")
                else:
                    msg = "⚠️ 未录到数据，请检查麦克风连接"

                self.window.after(0, lambda: self.status_var.set(msg))
                self.window.after(0, lambda: mb.showinfo("测试结果", msg))

            except Exception as e:
                err_msg = f"❌ 麦克风测试失败: {e}"
                logger.error(err_msg)
                self.window.after(0, lambda: self.status_var.set(err_msg))
                self.window.after(0, lambda: mb.showerror("测试失败", err_msg))

        th.Thread(target=test, daemon=True).start()

    def _hide(self):
        if self.window:
            self.window.withdraw()
            if self.master:
                self.master.after(100, lambda: self.master.focus_force() if self.master else None)

    def _toggle_sk_show(self):
        if self.sk_entry.cget('show') == '*':
            self.sk_entry.config(show='')
        else:
            self.sk_entry.config(show='*')

    def _start_capture(self):
        if self._capturing:
            return
        self._capturing = True
        import keyboard as kb

        label = tk.Label(self.window, text="请按下快捷键...（3秒内）",
                         fg='red', font=('Microsoft YaHei', 9))
        label.pack()

        def capture():
            import keyboard as kb2
            pressed = set()
            result = [None]
            start = time.time()

            def on_key(e):
                if time.time() - start > 3:
                    return False
                name = e.name.lower().replace('left ', '').replace('right ', '')
                if e.event_type == 'down':
                    pressed.add(name)
                elif e.event_type == 'up':
                    if name in pressed:
                        pressed.discard(name)
                    # 所有键都释放了
                    if not pressed and len([x for x in pressed if x]) >= 0:
                        # 收集所有 pressed 过的非修饰符
                        all_keys = []
                        # 从记录的 down events 构建组合
                        return False

            # 更简单的方案：记录一整套按下-释放序列
            seq = []

            def hook_fn(e):
                if time.time() - start > 3:
                    return False
                name = e.name.lower().replace('left ', '').replace('right ', '')
                if e.event_type == 'down':
                    seq.append(('down', name))
                elif e.event_type == 'up':
                    seq.append(('up', name))
                    # 检查是否所有按下的键都已释放
                    down_set = {n for t, n in seq if t == 'down'}
                    up_set = {n for t, n in seq if t == 'up'}
                    if down_set and down_set == up_set:
                        # 提取组合键
                        mods = {'ctrl', 'alt', 'shift', 'windows'}
                        keys = []
                        for t, n in seq:
                            if t == 'down' and n not in keys:
                                keys.append(n)
                        # 去重
                        uniq = []
                        for k in keys:
                            if k not in uniq:
                                uniq.append(k)
                        if len(uniq) >= 1:
                            result[0] = '+'.join(uniq)
                            return False

            hook = kb2.hook(hook_fn)
            while result[0] is None and time.time() - start < 3:
                time.sleep(0.05)
            kb2.unhook(hook)

            self.window.after(0, lambda: self._on_captured(result[0], label))

        threading.Thread(target=capture, daemon=True).start()

    def _on_captured(self, hotkey, label):
        self._capturing = False
        if hotkey:
            self.hk_var.set(hotkey)
            label.config(text=f"✅ 已捕获: {hotkey}", fg='green')
        else:
            label.config(text="⏰ 超时，请重试", fg='red')
        self.window.after(1500, label.destroy)

    def _collect(self):
        return {
            "hotkey": self.hk_var.get().strip().lower(),
            "aliyun": {
                "access_key_id": self.ak_var.get().strip(),
                "access_key_secret": self.sk_var.get().strip(),
                "app_key": self.app_var.get().strip(),
            },
            "settings": {
                "sound_enabled": self.sound_var.get(),
                "input_device": self._get_selected_mic_id(),
            }
        }

    def _save_and_start(self):
        import tkinter.messagebox as mb
        if not self.hk_var.get().strip():
            mb.showwarning("提示", "请设置快捷键")
            return
        if not all([self.ak_var.get().strip(), self.sk_var.get().strip(), self.app_var.get().strip()]):
            mb.showwarning("提示", "请填写完整的阿里云配置信息")
            return

        cfg = self._collect()
        for k, v in cfg.items():
            self.config.set(k, v)

        self.status_var.set("✅ 已保存，热键已生效")
        if self.on_save_cb:
            self.on_save_cb()
        self.window.after(800, self._hide)

    def _save_only(self):
        import tkinter.messagebox as mb
        if not self.hk_var.get().strip():
            mb.showwarning("提示", "请设置快捷键")
            return
        if not all([self.ak_var.get().strip(), self.sk_var.get().strip(), self.app_var.get().strip()]):
            mb.showwarning("提示", "请填写完整的阿里云配置信息")
            return

        cfg = self._collect()
        for k, v in cfg.items():
            self.config.set(k, v)

        self.status_var.set("✅ 已保存")
        if self.on_save_cb:
            self.on_save_cb()

    def _quit_app(self):
        import tkinter.messagebox as mb
        if mb.askokcancel("退出", "确定要退出吗？"):
            self._really_quit()

    def _really_quit(self):
        if self.window:
            try:
                self.window.destroy()
            except Exception:
                pass
            self.window = None
        if self.master:
            try:
                self.master.quit()
                self.master.destroy()
            except Exception:
                pass
        os._exit(0)


# ====================================================================
#  主应用
# ====================================================================
class VoiceInputApp:
    def __init__(self):
        self.config   = ConfigManager()
        self.recorder = Recorder(
            device_id=self.config.get('settings.input_device', None)
        )
        self.asr      = None
        self.hk_mgr   = HotkeyManager()
        self.typer    = TextTyper()
        self.settings = None
        self.tray     = None
        self.root     = None

        self._recording  = False
        self._processing = False
        self._tray_ok    = False

        if self.config.is_configured():
            self._init_asr()

    # ---- ASR ----
    def _init_asr(self):
        try:
            self.asr = AliyunASR(
                self.config.get('aliyun.access_key_id', ''),
                self.config.get('aliyun.access_key_secret', ''),
                self.config.get('aliyun.app_key', ''),
            )
            return True
        except Exception as e:
            logger.error(f"初始化ASR失败: {e}")
            return False

    # ---- 热键 ----
    def _register_hotkey(self):
        hk = self.config.get('hotkey', 'ctrl+alt+v')
        try:
            self.hk_mgr.register(hk, self.toggle_recording)
        except Exception as e:
            logger.error(f"注册热键失败: {e}")
            self._popup(f"热键注册失败: {e}\n请以管理员身份运行")

    # ---- 录音 ----
    def toggle_recording(self):
        if self._processing:
            self._beep('blocked')
            return
        if not self.config.is_configured():
            self._popup("请先设置阿里云凭证")
            self.show_settings()
            return
        if not self.asr:
            if not self._init_asr():
                self._popup("阿里云配置无效")
                self.show_settings()
                return

        if self._recording:
            self._stop()
        else:
            self._start()

    def _start(self):
        try:
            self.recorder.start()
            self._recording = True
            self._beep('start')
            logger.info("🎤 录音中...")
        except Exception as e:
            logger.error(f"录音失败: {e}")
            self._popup(f"录音失败: {e}")
            self._beep('error')

    def _stop(self):
        self._recording = False
        self._processing = True

        try:
            audio = self.recorder.stop()
            if audio is None:
                self._processing = False
                self._beep('empty')
                return
            self._beep('processing')
            threading.Thread(target=self._process, args=(audio,), daemon=True).start()
        except Exception as e:
            logger.error(f"停止录音失败: {e}")
            self._beep('error')
            self._processing = False

    def _process(self, audio):
        try:
            text = self.asr.recognize(audio)
            if text and text.strip():
                logger.info(f"📝 {text}")
                self.typer.type_text(text)
                self._beep('success')
            else:
                self._beep('empty')
        except Exception as e:
            logger.error(f"识别失败: {e}")
            self._popup(str(e))
            self._beep('error')
        finally:
            self._processing = False

    # ---- 音效 ----
    def _beep(self, kind):
        if not self.config.get('settings.sound_enabled', True):
            return
        tbl = dict(start=(800,150), processing=(600,100), success=(1200,100),
                   error=(200,400), empty=(400,200), blocked=(300,100))
        try:
            f, d = tbl.get(kind, (500, 200))
            winsound.Beep(f, d)
        except Exception:
            pass

    # ---- 弹窗 ----
    def _popup(self, msg):
        logger.info(f"通知: {msg}")
        if self.root:
            self.root.after(0, lambda: self._do_popup(msg))

    def _do_popup(self, msg):
        import tkinter.messagebox as mb
        try:
            mb.showinfo("语音输入", msg)
        except Exception:
            pass

    # ---- 设置窗口 ----
    def show_settings(self):
        if self.settings is None:
            self.settings = SettingsWindow(self.root, self.config, self._on_config_saved)
        self.settings.show()

    def _on_config_saved(self):
        self._register_hotkey()
        self._init_asr()
        self._update_tray_tip()
        # 更新录音设备
        dev_id = self.config.get('settings.input_device', None)
        self.recorder.device_id = dev_id

    # ---- 系统托盘 ----
    def _init_tray(self):
        try:
            from PIL import Image, ImageDraw
            import pystray

            size = 64
            img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.ellipse([20, 8, 44, 32], fill='#1a73e8')
            draw.rectangle([24, 28, 40, 44], fill='#1a73e8')
            draw.rectangle([18, 42, 46, 48], fill='#1a73e8')

            hk = self.config.get('hotkey', 'ctrl+alt+v')

            def on_show(icon, item):
                self.show_settings()

            def on_quit(icon, item):
                icon.stop()
                os._exit(0)

            menu = pystray.Menu(
                pystray.MenuItem("设置", on_show, default=True),
                pystray.MenuItem("退出", on_quit),
            )

            self.tray = pystray.Icon("voice_input", img, f"语音输入 [{hk}]", menu)
            t = threading.Thread(target=self.tray.run, daemon=True)
            t.start()
            self._tray_ok = True
            logger.info("系统托盘已启动")
            return True
        except Exception as e:
            logger.warning(f"系统托盘不可用: {e}")
            return False

    def _update_tray_tip(self):
        if self.tray:
            try:
                hk = self.config.get('hotkey', 'ctrl+alt+v')
                self.tray.title = f"语音输入 [{hk}]"
            except Exception:
                pass

    # ---- 主入口 ----
    def run(self):
        logger.info("=" * 40)
        logger.info("语音输入工具 启动")
        logger.info(f"目录: {APP_DIR}")
        logger.info("=" * 40)

        # 热键
        self._register_hotkey()

        # 隐藏主窗口
        import tkinter as tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.protocol("WM_DELETE_WINDOW", lambda: (self.root.quit(), os._exit(0)))

        # 托盘
        tray_ok = self._init_tray()

        # 首次启动引导
        if not self.config.is_configured():
            self.root.after(300, self.show_settings)
        elif not tray_ok:
            self.root.after(300, self.show_settings)

        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            pass
        finally:
            self._cleanup()

    def _cleanup(self):
        try:
            self.hk_mgr.unregister()
        except Exception:
            pass
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass


# ====================================================================
#  入口（单例互斥）
# ====================================================================
def main():
    try:
        import ctypes
        ctypes.windll.kernel32.CreateMutexW(None, False, "VoiceInputApp_Uniq")
        if ctypes.windll.kernel32.GetLastError() == 183:
            import tkinter.messagebox as mb
            mb.showwarning("语音输入", "程序已在运行中！")
            return
    except Exception:
        pass

    app = VoiceInputApp()
    app.run()


if __name__ == '__main__':
    main()
