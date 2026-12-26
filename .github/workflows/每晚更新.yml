#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
离线版：从 easytv.jpg（接口地址返回的内容）直接提取内嵌 JSON / 解密字段，
定位 spider 字段后的 htrps://xxx.png 链接，归一化为 https://xxx.png（去掉 ;md5; 校验串），
强制下载该 png 覆盖/新建为 aa.png。不依赖嗷呜在线解密接口。

支持 easytv.jpg（或任意接口返回体）常见三种形态：
  1) 纯 JSON（含 spider 字段）
  2) 图片文件，真实配置藏在：注释 / EXIF / 尾部追加 的 Base64 或明文 JSON
  3) 整段 Base64（解码后是 JSON）

用法:
  python sync_aa_offline.py \
      --src "https://15318.kstore.space/easytv.jpg" \
      --out aa.png
"""
import argparse
import base64
import binascii
import hashlib
import json
import re
import sys
import urllib.request
from typing import Optional

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


# ---------- 网络 ----------
def http_get(url: str, timeout: int = 30, headers=None) -> bytes:
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ---------- 从返回体里榨出 JSON ----------
def _try_json(obj):
    if isinstance(obj, dict):
        return obj
    if isinstance(obj, (bytes, bytearray)):
        try:
            obj = obj.decode("utf-8", "ignore")
        except Exception:
            return None
    if isinstance(obj, str):
        s = obj.strip()
        # 直接是 json
        try:
            return json.loads(s)
        except Exception:
            pass
        # 抓第一个 {...} 块
        m = re.search(r"\{.*\}", s, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return None


def _b64decode_loose(s: str) -> Optional[bytes]:
    s = s.strip()
    # 补齐 padding
    pad = s + "=" * (-len(s) % 4)
    try:
        return base64.b64decode(pad, validate=False)
    except Exception:
        return None


def extract_config(raw: bytes) -> dict:
    """从原始返回体里挖出含 spider 的 JSON 配置。"""
    # 1) 明文 JSON
    cfg = _try_json(raw)
    if cfg and ("spider" in cfg or "spider" in json.dumps(cfg, ensure_ascii=False)):
        return cfg

    text = raw.decode("utf-8", "ignore")

    # 2) 整段 base64 -> json
    dec = _b64decode_loose(text)
    if dec:
        cfg = _try_json(dec)
        if cfg and "spider" in json.dumps(cfg, ensure_ascii=False):
            return cfg
        # base64 解出来还是文本，再挖一次 {...}
        if dec:
            cfg = _try_json(dec.decode("utf-8", "ignore"))
            if cfg and "spider" in json.dumps(cfg, ensure_ascii=False):
                return cfg

    # 3) 在文本里找 base64 片段（长度>40），逐个尝试解码成 JSON
    for m in re.finditer(r"[A-Za-z0-9+/=_-]{40,}", text):
        dec = _b64decode_loose(m.group(0))
        if not dec:
            continue
        cfg = _try_json(dec)
        if cfg and "spider" in json.dumps(cfg, ensure_ascii=False):
            return cfg

    # 4) 图片里追加/尾随的明文 JSON（跳过图片头直接找 {...}）
    m = re.search(rb"\{.*\}", raw, re.S)
    if m:
        cfg = _try_json(m.group(0))
        if cfg and "spider" in json.dumps(cfg, ensure_ascii=False):
            return cfg

    raise ValueError("未能从返回体中提取到含 spider 的 JSON 配置")


# ---------- spider 链接归一化 ----------
def normalize_spider(raw: str) -> str:
    s = raw.strip()
    # 去掉 ;md5;xxx 校验串（保留第一个 ; 之前的主体，除非主体本身含合法 ; 参数）
    s = re.split(r"[;；](?:md5|MD5)", s)[0]
    # 协议/符号归一化
    s = (s.replace("htrps", "https")
           .replace("Htrps", "https")
           .replace("HTRPS", "https")
           .replace("／／", "//")
           .replace("／", "/")
           .replace("：", ":"))
    return s.strip()


def get_spider_url(cfg: dict) -> str:
    # spider 可能是字符串，也可能是 {url, md5} 结构
    sp = cfg.get("spider")
    if isinstance(sp, dict):
        sp = sp.get("url") or sp.get("link") or ""
    if not isinstance(sp, str) or not sp.strip():
        raise ValueError(f"spider 字段缺失或非法: {sp!r}")
    return normalize_spider(sp)


# ---------- 主流程 ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="https://15318.kstore.space/easytv.jpg")
    ap.add_argument("--out", default="aa.png")
    ap.add_argument("--header", action="append", default=[],
                    help="额外请求头 Key:Value，可多次")
    ap.add_argument("--self-test", action="store_true",
                    help="用内置样本自测解析逻辑，不联网")
    args = ap.parse_args()

    if args.self_test:
        run_self_test()
        return

    headers = {}
    for h in args.header:
        if ":" in h:
            k, v = h.split(":", 1)
            headers[k.strip()] = v.strip()

    print(f"[1/4] 拉取接口: {args.src}")
    raw = http_get(args.src, headers=headers)
    print(f"      收到 {len(raw)} 字节, 头: {raw[:60]!r}")

    print("[2/4] 提取并解析 JSON 配置 ...")
    cfg = extract_config(raw)
    sp = get_spider_url(cfg)
    print(f"      spider 归一链接: {sp}")

    if not re.match(r"^https?://", sp, re.I):
        raise ValueError(f"spider 链接非法（非 http(s)）: {sp}")

    print(f"[3/4] 下载 png -> {args.out} (强制覆盖)")
    png = http_get(sp)
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        print(f"      [警告] 下载内容 PNG 头校验异常, 前16字节: {png[:16]!r}")

    with open(args.out, "wb") as f:
        f.write(png)
    md5 = hashlib.md5(png).hexdigest()
    print(f"[4/4] 完成: {args.out} bytes={len(png)} md5={md5}")


# ---------- 自测 ----------
def run_self_test():
    print("== 自测：验证 spider 提取与归一化 ==")
    samples = {
        "明文JSON": json.dumps({
            "title": "x", "spider": "htrps：／／cdn.example.com/pic.png;md5;abc123deadbeef"
        }).encode(),
        "整段Base64": base64.b64encode(json.dumps({
            "spider": "htrps://img.example.com/a.png;md5;xyz"
        }).encode()),
        "图片尾附JSON": b"\x89PNG\r\n\x1a\n" + b"\x00" * 32 +
                     json.dumps({"spider": "htrps：／／h.example.com/s.png;md5;999"}).encode(),
        "dict结构spider": json.dumps({
            "spider": {"url": "htrps：／／d.example.com/q.png", "md5": "abc"}
        }).encode(),
    }
    for name, raw in samples.items():
        cfg = extract_config(raw)
        url = get_spider_url(cfg)
        assert url.startswith("https://"), url
        assert "md5" not in url, url
        assert "；" not in url and ";" not in url, url
        print(f"  [OK] {name}: {url}")
    print("自测全部通过 ✓")


if __name__ == "__main__":
    main()
