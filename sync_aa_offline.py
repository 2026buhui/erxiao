#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
离线版：从 easytv.jpg（接口地址返回的内容）直接提取内嵌 JSON / 解密字段，
定位 spider 字段后的 htrps://xxx.png 链接，归一化为 https://xxx.png（去掉 ;md5; 校验串），
强制下载该 png 覆盖/新建为 aa.png。不依赖嗷呜在线解密接口。

v2 变更（修复 GitHub Actions 403）：
  - 全量改用 requests.Session + 完整浏览器请求头（不再用裸 urllib）
  - 自动重试 + 退避
  - 拉取失败时以退出码 2 退出（可容忍），有别于解析失败的退出码 1
  - 新增 --allow-stale：拉不到新图时保留既有 aa.png，不覆盖

用法:
  python sync_aa_offline.py \
      --src "https://15318.kstore.space/easytv.jpg" \
      --out aa.png --allow-stale
"""
import argparse
import base64
import hashlib
import json
import re
import sys
import time
from typing import Optional

try:
    import requests
    from requests.adapters import HTTPAdapter
except ImportError:  # pragma: no cover
    requests = None

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

DEFAULT_HEADERS = {
    "User-Agent": UA,
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate",
    "Referer": "http://xn--nsr30b.cc/jm/",
    "Origin": "http://xn--nsr30b.cc",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}

# 退出码约定
EXIT_OK = 0
EXIT_FATAL = 1      # 解析类致命错误（不应继续）
EXIT_NET = 2        # 网络/403 类，可容忍（配合 --allow-stale）


# ---------- 网络（requests + 重试） ----------
def _make_session() -> "requests.Session":
    s = requests.Session()
    s.headers.update(DEFAULT_HEADERS)
    try:
        from urllib3.util.retry import Retry
        retry = Retry(total=3, backoff_factor=1.0,
                      status_forcelist=[403, 429, 500, 502, 503, 504],
                      allowed_methods=["GET", "HEAD"])
        ad = HTTPAdapter(max_retries=retry)
        s.mount("https://", ad)
        s.mount("http://", ad)
    except Exception:
        pass
    return s


def http_get(url: str, timeout: int = 30, headers=None,
             session: Optional["requests.Session"] = None) -> bytes:
    """用 requests 拉取；把 HTTPError 转成 RuntimeError(带状态码)，便于上层区分。"""
    if requests is None:
        raise RuntimeError("缺少 requests 库，请先 pip install requests")
    s = session or _make_session()
    h = dict(headers or {})
    last = None
    for attempt in range(3):
        try:
            r = s.get(url, timeout=timeout, headers=h or None, allow_redirects=True)
            if r.status_code >= 400:
                last = RuntimeError(f"HTTP {r.status_code} {r.reason} for {url}")
                if r.status_code in (403, 429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise last
            return r.content
        except requests.exceptions.RequestException as e:
            last = e
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
    raise RuntimeError(f"请求失败(重试3次): {last}")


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
        try:
            return json.loads(s)
        except Exception:
            pass
        m = re.search(r"\{.*\}", s, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return None


def _b64decode_loose(s: str) -> Optional[bytes]:
    s = s.strip()
    pad = s + "=" * (-len(s) % 4)
    try:
        return base64.b64decode(pad, validate=False)
    except Exception:
        return None


def extract_config(raw: bytes) -> dict:
    """从原始返回体里挖出含 spider 的 JSON 配置。"""
    cfg = _try_json(raw)
    if cfg and ("spider" in cfg or "spider" in json.dumps(cfg, ensure_ascii=False)):
        return cfg

    text = raw.decode("utf-8", "ignore")

    dec = _b64decode_loose(text)
    if dec:
        cfg = _try_json(dec)
        if cfg and "spider" in json.dumps(cfg, ensure_ascii=False):
            return cfg
        cfg = _try_json(dec.decode("utf-8", "ignore"))
        if cfg and "spider" in json.dumps(cfg, ensure_ascii=False):
            return cfg

    for m in re.finditer(r"[A-Za-z0-9+/=_-]{40,}", text):
        dec = _b64decode_loose(m.group(0))
        if not dec:
            continue
        cfg = _try_json(dec)
        if cfg and "spider" in json.dumps(cfg, ensure_ascii=False):
            return cfg

    m = re.search(rb"\{.*\}", raw, re.S)
    if m:
        cfg = _try_json(m.group(0))
        if cfg and "spider" in json.dumps(cfg, ensure_ascii=False):
            return cfg

    raise ValueError("未能从返回体中提取到含 spider 的 JSON 配置")


# ---------- spider 链接归一化 ----------
def normalize_spider(raw: str) -> str:
    s = raw.strip()
    s = re.split(r"[;；](?:md5|MD5)", s)[0]
    s = (s.replace("htrps", "https")
           .replace("Htrps", "https")
           .replace("HTRPS", "https")
           .replace("／／", "//")
           .replace("／", "/")
           .replace("：", ":"))
    return s.strip()


def get_spider_url(cfg: dict) -> str:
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
    ap.add_argument("--allow-stale", action="store_true",
                    help="拉取失败时保留既有 aa.png（不视为失败）")
    ap.add_argument("--timeout", type=int, default=30)
    args = ap.parse_args()

    if args.self_test:
        run_self_test()
        return

    headers = {}
    for h in args.header:
        if ":" in h:
            k, v = h.split(":", 1)
            headers[k.strip()] = v.strip()

    session = _make_session() if requests else None

    # 1) 拉接口
    print(f"[1/4] 拉取接口: {args.src}")
    try:
        raw = http_get(args.src, timeout=args.timeout,
                       headers=headers, session=session)
    except Exception as e:
        print(f"      [网络失败] {e}")
        if args.allow_stale:
            import os
            if os.path.exists(args.out):
                print(f"      --allow-stale 已开启：保留既有 {args.out}，本次跳过更新")
                sys.exit(EXIT_OK)
            print(f"      既有 {args.out} 不存在，无法兜底")
        sys.exit(EXIT_NET)
    print(f"      收到 {len(raw)} 字节, 头: {raw[:60]!r}")

    # 2) 解析
    print("[2/4] 提取并解析 JSON 配置 ...")
    try:
        cfg = extract_config(raw)
        sp = get_spider_url(cfg)
    except Exception as e:
        print(f"      [解析失败] {e}")
        sys.exit(EXIT_FATAL)
    print(f"      spider 归一链接: {sp}")

    if not re.match(r"^https?://", sp, re.I):
        print(f"      [解析失败] spider 链接非法（非 http(s)）: {sp}")
        sys.exit(EXIT_FATAL)

    # 3) 下载 png
    print(f"[3/4] 下载 png -> {args.out} (强制覆盖)")
    try:
        png = http_get(sp, timeout=args.timeout, session=session)
    except Exception as e:
        print(f"      [下载失败] {e}")
        if args.allow_stale:
            import os
            if os.path.exists(args.out):
                print(f"      --allow-stale 已开启：保留既有 {args.out}")
                sys.exit(EXIT_OK)
        sys.exit(EXIT_NET)

    if png[:8] != b"\x89PNG\r\n\x1a\n":
        print(f"      [警告] PNG 头校验异常, 前16字节: {png[:16]!r}")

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
