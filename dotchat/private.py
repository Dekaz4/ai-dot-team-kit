"""Keep turn credentials under the OS account, outside model context."""
import base64
import ctypes
import json
import os


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def dpapi(data, decrypt=False):
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buf, ctypes.c_void_p))
    target = Blob()
    api = ctypes.windll.crypt32
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ValueError("Windows no pudo proteger o abrir la credencial de turno")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.data))


def pack(room):
    value = json.loads(json.dumps(room))
    if os.name == "nt":
        for req in requests(value):
            for key in ("secret", "token"):
                if key in req:
                    req[key] = "win:" + base64.b64encode(dpapi(req[key].encode())).decode()
    return json.dumps(value)


def requests(value):
    if value.get("pending"):
        yield value["pending"][1]
    if (value.get("work") or {}).get("turn"):
        yield value["work"]["turn"]


def unpack(row):
    value = json.loads(row)
    for req in requests(value):
        for key in ("secret", "token"):
            if req.get(key, "").startswith("win:"):
                req[key] = dpapi(base64.b64decode(req[key][4:]), True).decode()
    return value
