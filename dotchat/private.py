"""Keep turn credentials and stored API keys under the OS account, outside model context."""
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
        raise ValueError("Windows no pudo proteger o abrir la credencial local")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.data))


def protect_text(secret):
    if not secret:
        return ""
    raw = secret.encode("utf-8")
    if os.name == "nt":
        return "win:" + base64.b64encode(dpapi(raw, False)).decode("ascii")
    return "b64:" + base64.b64encode(raw).decode("ascii")


def unprotect_text(stored):
    if not stored:
        return ""
    if stored.startswith("win:"):
        if os.name != "nt":
            raise ValueError("Credencial cifrada con Windows DPAPI en otro sistema")
        return dpapi(base64.b64decode(stored[4:]), True).decode("utf-8")
    if stored.startswith("b64:"):
        return base64.b64decode(stored[4:]).decode("utf-8")
    return stored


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
